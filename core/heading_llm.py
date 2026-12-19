"""LLM-assisted repair for headings local rules cannot resolve.

The local heading pass (:mod:`core.heading_fix`) is deterministic, free and
deliberately refuses ambiguous cases.  This module takes exactly those
leftovers and asks the configured model -- with *only the heading text* as
context -- to repair obvious OCR damage.

Two guards keep a chatty model from rewriting the book:

* a heading token is sent only when it carries an OCR signal (mixed case,
  an embedded digit, or a dictionary-valid confusion candidate); a heading
  whose capitalisation is clearly inconsistent is also sent,
* a returned change is applied only at a flagged token, at a pure
  capitalisation slip, or at an exact split/join of two words; it must keep
  the token count, punctuation and capitalisation class, pass the shared
  Levenshtein safety guard and (when a detector is available) be a valid
  Turkish word.

Inline markup (``<i>``, ``<span>`` …) is preserved: replacements are written
through the same character-span helper the body pass uses.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from core.chapter_engine import (
    _chapter_number,
    _content_children,
    _find_body,
    _is_page_number,
    _nice_title,
)
from core.corrector import apply_block_replacements, is_safe_fix, levenshtein_distance
from core.epub_io import EpubBook, parse_xhtml, write_xhtml
from core.heading_fix import _looks_mixed
from core.llm_adapter import LLMAdapter, extract_json_payload
from core.models import (
    AppConfig,
    ChapterCandidate,
    JobCancelled,
    JobStats,
    effective_concurrency,
)
from core.ocr_confusions import candidates as confusion_candidates
from core.ocr_confusions import case_class, count_digits, same_case_class
from core.spell_detector import TurkishSpellDetector, tr_lower

# Characters that may wrap a heading token.  They are kept outside the core
# word so the model cannot silently change the punctuation of a heading.
_AFFIX_CHARS = ".,;:!?\"'“”‘’()[]{}…—–-"
_WORD_RE = re.compile(r"\S+")

HEADING_SYSTEM_PROMPT = """Sen bir Türkçe OCR başlık düzeltme uzmanısın.
Sana JSON listesi olarak başlık metinleri verilecek. Her kayıtta "id" ve
"heading" alanları vardır.

Görevin YALNIZCA OCR (optik karakter tanıma) kaynaklı bariz harf hatalarını
düzeltmektir. Cümleyi yeniden yazma, üslubu değiştirme.

Özellikle şu Türkçe ABBYY OCR hatalarına dikkat et:
- Noktalı/noktasız harf: ı <-> i, ş <-> s, ğ <-> g, ö <-> o, ü <-> u, ç <-> c
- Dikey çizgi ailesi: I <-> 1 <-> l <-> | ; İ <-> I
- Şekil benzerliği: F <-> J, e <-> r, t <-> ı, l <-> i, 0 <-> O, 5 <-> S, 8 <-> B, 6 <-> G
- 'r' ve 'ı' yan yana iken 'n' veya 'm' okunması (rı/rn <-> n/m)
- 't' ve 'ı' yan yana iken 'h' okunması (tı <-> h)
- Kelime içine kaçmış rakam: k1tap -> kitap, B1R -> BİR, KAD1N -> KADIN

KESİN KURALLAR:
1. Başlığın kelime sayısını, kelime sırasını ve noktalamasını KORU.
2. Özel isimleri, marka adlarını, kısaltmaları ve yabancı kelimeleri DEĞİŞTİRME.
3. Şüpheli kelime zaten doğruysa aynen bırak.
4. Emin değilsen başlığı olduğu gibi döndür.
5. SADECE geçerli bir JSON dizisi döndür, başka hiçbir açıklama yazma:
[{"id": 1, "fix": "düzeltilmiş başlık"}]"""


@dataclass
class HeadingLLMFix:
    """One heading the model repaired (before -> after)."""

    file_href: str
    before: str
    after: str
    changes: List[str] = field(default_factory=list)


@dataclass
class HeadingLLMReport:
    headings_scanned: int = 0
    headings_asked: int = 0
    headings_fixed: int = 0
    words_fixed: int = 0
    fixes: List[HeadingLLMFix] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "headings_scanned": self.headings_scanned,
            "headings_asked": self.headings_asked,
            "headings_fixed": self.headings_fixed,
            "words_fixed": self.words_fixed,
            "fixes": [
                {
                    "file": fix.file_href,
                    "before": fix.before,
                    "after": fix.after,
                    "changes": list(fix.changes),
                }
                for fix in self.fixes
            ],
            "warnings": list(self.warnings),
        }


def llm_ready(config: Optional[AppConfig]) -> bool:
    """True when the configuration can plausibly reach a model."""
    if config is None:
        return False
    provider = config.provider
    if provider in {"gemini", "openai", "claude", "deepseek"} and not config.api_key.strip():
        return False
    if provider == "custom" and not config.base_url.strip():
        return False
    return True


def _split_affixes(token: str) -> Tuple[str, str, str]:
    """Splits a token into (leading punctuation, core, trailing punctuation)."""
    start = 0
    end = len(token)
    while start < end and token[start] in _AFFIX_CHARS:
        start += 1
    while end > start and token[end - 1] in _AFFIX_CHARS:
        end -= 1
    return token[:start], token[start:end], token[end:]


def needs_llm(token: str, detector: Optional[TurkishSpellDetector]) -> bool:
    """True when a heading token looks like OCR damage worth asking about.

    The filter is intentionally narrow: a heading full of proper nouns should
    not turn into a stream of model questions.  A token qualifies only when it
    has a concrete OCR signal, not merely because the dictionary lacks it.
    """
    _pre, core, _post = _split_affixes(token)
    if len(core) < 3 or not any(ch.isalpha() for ch in core):
        return False
    if _is_page_number(core) or _chapter_number(core) is not None:
        return False
    if _looks_mixed(core):
        return True
    has_digit = any(ch.isdigit() for ch in core)
    # Two digits in an ALL-CAPS token usually mean a real code ('F16', 'B12').
    if has_digit and case_class(core) == "upper" and count_digits(core) >= 2:
        return False
    if has_digit:
        return True
    if detector is None or detector.is_valid_word(core):
        return False
    found = confusion_candidates(
        core,
        detector.is_valid_word,
        limit=8,
        max_edits=2,
        max_double_len=24,
    )
    return bool(found)


_TURKISH_LETTERS = frozenset(
    "abcçdefgğhıijklmnoöprsştuüvyzABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ"
)


def _plausible_turkish_word(word: str) -> bool:
    """True for a letter-only token made of Turkish characters."""
    if len(word) < 3:
        return False
    return all(ch in _TURKISH_LETTERS for ch in word)


def _heading_case_signal(words: Sequence[str]) -> bool:
    """True for a title-cased heading with a lowercase word after the first.

    That pattern ('... Değiştirmeye istekli Ol') is an OCR casing slip, not a
    reason to rewrite the heading.  It is enough to send the heading to the
    model, while the application guard still only accepts tiny changes.
    """
    alpha = [word for word in words if any(ch.isalpha() for ch in word)]
    if len(alpha) < 2:
        return False
    capitalized = sum(
        1 for word in alpha if word[0].isupper() or word[0].isdigit()
    )
    if capitalized < max(2, len(alpha) - 1):
        return False
    return any(word[0].islower() for word in alpha[1:])


def _accept_change(
    original: str,
    fixed: str,
    detector: Optional[TurkishSpellDetector],
    flagged: bool = True,
) -> Tuple[bool, str]:
    """Validates one model-proposed heading word replacement.

    *flagged* words came from :func:`needs_llm` and may use the digit-aware
    repair path.  Other words may only be corrected when the change is a pure
    case fix or a single edit between two dictionary words -- enough for
    'istekli' -> 'İstekli' and 'ilişkinden' -> 'İlişkiden', not for a rewrite.
    """
    old_pre, old_core, old_post = _split_affixes(original)
    new_pre, new_core, new_post = _split_affixes(fixed)
    if not new_core:
        return False, "boş kelime"
    if len(fixed.split()) != 1:
        return False, "çoklu kelime"
    if (old_pre, old_post) != (new_pre, new_post):
        return False, "noktalama değişti"
    if old_core == new_core:
        return False, "değişmedi"
    old_has_digit = any(ch.isdigit() for ch in old_core)
    if not old_has_digit and any(ch.isdigit() for ch in new_core):
        return False, "kelimeye rakam eklendi"

    if not flagged:
        if tr_lower(old_core) == tr_lower(new_core):
            return True, ""
        if detector is not None and not (
            detector.is_valid_word(old_core) and detector.is_valid_word(new_core)
        ):
            return False, "sözlükte yok"
        if levenshtein_distance(tr_lower(old_core), tr_lower(new_core)) > 1:
            return False, "değişiklik çok büyük"
        return True, ""

    if not same_case_class(old_core, new_core):
        return False, "büyük/küçük harf sınıfı değişti"

    safe, note = is_safe_fix(old_core, new_core)
    if safe:
        if detector is not None and not detector.is_valid_word(new_core):
            # Modern compounds ('farkındalık') and some inflections may be
            # missing from Hunspell.  A digit-scarred original is already
            # unambiguous OCR damage, so a letter-only repair is safe.
            if old_has_digit and _plausible_turkish_word(new_core):
                return True, ""
            return False, "sözlükte yok"
        return True, ""

    # The shared distance guard is tuned for prose.  Digit-heavy OCR tokens
    # can legitimately change length a lot ('S1n1No1' -> 'Sınırların'), so a
    # bounded, letter-only repair is allowed for them.
    if old_has_digit and _plausible_turkish_word(new_core):
        if abs(len(new_core) - len(old_core)) <= 5:
            return True, ""
        return False, "uzunluk farkı çok yüksek"
    return False, note


@dataclass
class _Target:
    uid: int
    href: str
    candidate: ChapterCandidate
    elements: List[object]
    words: List[str]
    spans: List[Tuple[int, int, int]]  # (element_index, start, end)
    flagged: Dict[int, bool]
    before: str


def _build_targets(
    book: EpubBook,
    candidates: Sequence[ChapterCandidate],
    detector: Optional[TurkishSpellDetector],
    report: HeadingLLMReport,
) -> Tuple[List[_Target], Dict[str, Tuple[object, object]]]:
    by_file: Dict[str, List[ChapterCandidate]] = defaultdict(list)
    for cand in candidates:
        if cand.title_index >= 0:
            by_file[cand.file_href].append(cand)

    targets: List[_Target] = []
    trees: Dict[str, Tuple[object, object]] = {}
    uid = 1

    for href, file_candidates in by_file.items():
        report.headings_scanned += len(file_candidates)
        path = book.resolve_href(href)
        if not path.exists():
            continue
        try:
            tree = parse_xhtml(path)
        except Exception as exc:  # noqa: BLE001
            report.warnings.append(f"Başlık dosyası okunamadı ({href}): {exc}")
            continue
        body = _find_body(tree.getroot())
        if body is None:
            continue
        top_children, _container = _content_children(body)
        trees[href] = (path, tree)

        for cand in sorted(file_candidates, key=lambda c: c.top_index, reverse=True):
            if cand.title_index >= len(top_children):
                continue
            end = min(cand.title_end_index, len(top_children) - 1)
            if end < cand.title_index:
                continue
            elements = [top_children[i] for i in range(cand.title_index, end + 1)]

            words: List[str] = []
            spans: List[Tuple[int, int, int]] = []
            flagged: Dict[int, bool] = {}
            for element_index, element in enumerate(elements):
                raw = "".join(element.itertext())
                for match in _WORD_RE.finditer(raw):
                    token = match.group(0)
                    index = len(words)
                    words.append(token)
                    spans.append((element_index, match.start(), match.end()))
                    if needs_llm(token, detector):
                        flagged[index] = True

            if not flagged and not _heading_case_signal(words):
                continue
            targets.append(
                _Target(
                    uid=uid,
                    href=href,
                    candidate=cand,
                    elements=elements,
                    words=words,
                    spans=spans,
                    flagged=flagged,
                    before=" ".join(words),
                )
            )
            uid += 1

    return targets, trees


def _parse_fixes(parsed: object) -> Dict[int, str]:
    entries: List[object] = []
    if isinstance(parsed, list):
        entries = parsed
    elif isinstance(parsed, dict):
        for value in parsed.values():
            if isinstance(value, list):
                entries = value
                break
        else:
            entries = [parsed] if "id" in parsed else []

    result: Dict[int, str] = {}
    for entry in entries:
        if not isinstance(entry, dict) or "id" not in entry:
            continue
        value = (
            entry.get("fix")
            if "fix" in entry
            else entry.get("heading", entry.get("text"))
        )
        if not isinstance(value, str):
            continue
        try:
            result[int(entry["id"])] = value.strip()
        except (ValueError, TypeError):
            continue
    return result


async def _complete(
    adapter: LLMAdapter,
    payload: List[Dict[str, object]],
    should_stop: Optional[Callable[[], bool]],
):
    from core.corrector import _cancellable

    return await _cancellable(
        adapter.complete(
            HEADING_SYSTEM_PROMPT,
            json.dumps(payload, ensure_ascii=False),
        ),
        should_stop,
    )


async def fix_headings_with_llm(
    book: EpubBook,
    candidates: Sequence[ChapterCandidate],
    config: AppConfig,
    stats: Optional[JobStats] = None,
    detector: Optional[TurkishSpellDetector] = None,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> HeadingLLMReport:
    """Repairs ambiguous heading tokens with the configured model.

    Returns a report even when the model is unavailable; failures are recorded
    as warnings so a missing key or offline Ollama never breaks the whole job.
    """
    report = HeadingLLMReport()
    if not llm_ready(config):
        report.warnings.append(
            "Başlık ikinci geçişi atlandı: model/anahtar yapılandırılmamış."
        )
        return report

    targets, trees = _build_targets(book, candidates, detector, report)
    report.headings_asked = len(targets)
    if not targets:
        return report

    adapter = LLMAdapter(config)
    batch_size = max(1, min(config.batch_size, 20))
    batches: List[List[_Target]] = [
        targets[i : i + batch_size] for i in range(0, len(targets), batch_size)
    ]
    total_batches = len(batches)
    completed = 0
    sem = asyncio.Semaphore(effective_concurrency(config))
    fixes_by_uid: Dict[int, str] = {}

    async def process_batch(batch: List[_Target]) -> None:
        nonlocal completed
        if should_stop is not None and should_stop():
            raise JobCancelled("İşlem kullanıcı tarafından durduruldu.")
        payload = [{"id": target.uid, "heading": target.before} for target in batch]
        try:
            async with sem:
                if should_stop is not None and should_stop():
                    raise JobCancelled("İşlem kullanıcı tarafından durduruldu.")
                resp = await _complete(adapter, payload, should_stop)
        except JobCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            report.warnings.append(f"Başlık ikinci geçişi paketi atlandı: {exc}")
            completed += 1
            if progress_cb:
                progress_cb(
                    completed,
                    total_batches,
                    f"Başlık ikinci geçişi {completed}/{total_batches}",
                )
            return

        if stats is not None:
            stats.llm_calls += 1
            stats.tokens_in += resp.tokens_in
            stats.tokens_out += resp.tokens_out

        try:
            parsed = extract_json_payload(resp.text)
            fixes_by_uid.update(_parse_fixes(parsed))
        except Exception as exc:  # noqa: BLE001
            report.warnings.append(f"Başlık yanıtı çözümlenemedi: {exc}")

        completed += 1
        if progress_cb:
            progress_cb(
                completed,
                total_batches,
                f"Başlık ikinci geçişi {completed}/{total_batches} tamamlandı",
            )

    tasks = [asyncio.ensure_future(process_batch(batch)) for batch in batches]
    try:
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            raise
    finally:
        await adapter.aclose()

    changed_files: set[str] = set()
    for target in targets:
        fixed_heading = fixes_by_uid.get(target.uid)
        if not fixed_heading or fixed_heading == target.before:
            continue

        fixed_words = fixed_heading.split()
        matcher = difflib.SequenceMatcher(
            None, target.words, fixed_words, autojunk=False
        )
        replacements: Dict[int, List[Tuple[int, int, str]]] = defaultdict(list)
        changes: List[str] = []

        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag != "replace":
                # Pure word insertions/deletions are usually model noise.
                continue

            old_count = i2 - i1
            new_count = j2 - j1

            # 'DuygusalSorununu' -> 'Duygusal Sorununu': a pure space
            # insertion.  This is safe and common in OCR running text.
            if old_count == 1 and new_count > 1:
                index = i1
                old_word = target.words[index]
                new_words = fixed_words[j1:j2]
                old_core = _split_affixes(old_word)[1]
                joined = "".join(_split_affixes(word)[1] for word in new_words)
                is_split = tr_lower(joined) == tr_lower(old_core)
                if is_split and (
                    index in target.flagged or _looks_mixed(old_core)
                ) and all(
                    _plausible_turkish_word(_split_affixes(word)[1])
                    or (detector is not None and detector.is_valid_word(word))
                    for word in new_words
                ):
                    element_index, start, end = target.spans[index]
                    replacements[element_index].append(
                        (start, end, " ".join(new_words))
                    )
                    changes.append(f"{old_word} → {' '.join(new_words)}")
                continue

            # 'Yu kan' -> 'Yukan': the reverse, only for an exact join.
            if old_count > 1 and new_count == 1:
                old_words = target.words[i1:i2]
                new_word = fixed_words[j1]
                joined = "".join(_split_affixes(word)[1] for word in old_words)
                if tr_lower(joined) != tr_lower(_split_affixes(new_word)[1]):
                    continue
                if not any(idx in target.flagged for idx in range(i1, i2)):
                    continue
                spans = [target.spans[idx] for idx in range(i1, i2)]
                if len({span[0] for span in spans}) != 1:
                    continue
                element_index = spans[0][0]
                replacements[element_index].append(
                    (spans[0][1], spans[-1][2], new_word)
                )
                changes.append(f"{' '.join(old_words)} → {new_word}")
                continue

            if old_count != new_count:
                continue

            for offset in range(old_count):
                index = i1 + offset
                old_word = target.words[index]
                new_word = fixed_words[j1 + offset]
                if old_word == new_word:
                    continue
                flagged = index in target.flagged
                ok, note = _accept_change(
                    old_word, new_word, detector, flagged=flagged
                )
                if not ok:
                    if flagged:
                        report.warnings.append(
                            "Başlık düzeltmesi elendi: "
                            f"{old_word} → {new_word} ({note})"
                        )
                    continue
                element_index, start, end = target.spans[index]
                replacements[element_index].append((start, end, new_word))
                changes.append(f"{old_word} → {new_word}")

        if not changes:
            continue

        for element_index, reps in replacements.items():
            apply_block_replacements(target.elements[element_index], reps)

        changed_files.add(target.href)
        report.headings_fixed += 1
        report.words_fixed += len(changes)

        # Keep the detected candidate title in sync for the chapter/TOC step.
        rebuilt = " ".join(
            " ".join("".join(element.itertext()).split())
            for element in target.elements
            if "".join(element.itertext()).strip()
        )
        target.candidate.title = _nice_title(rebuilt)
        report.fixes.append(
            HeadingLLMFix(
                file_href=target.href,
                before=target.before,
                after=rebuilt,
                changes=changes,
            )
        )

    for href in changed_files:
        path, tree = trees[href]
        write_xhtml(path, tree)

    return report
