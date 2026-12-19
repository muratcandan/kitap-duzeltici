from __future__ import annotations

import re
import threading
from collections import Counter
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

from lxml import etree

from core.epub_io import EpubBook, parse_xhtml
from core.fast_hunspell import load_dictionary
from core.models import ScanMode, SuspectItem
from core.ocr_confusions import case_class
from core.ocr_confusions import candidates as confusion_candidates
from core.ocr_confusions import local_fix as confusion_local_fix
from core.ocr_confusions import local_split_fix
from core.ocr_confusions import real_word_confusion_candidates
from core.tr_context import context_score
from core.tr_frequency import known_valid_words, word_frequency
from core.user_dictionary import UserDictionary

TR_WORD_RE = re.compile(
    r"[A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû]+(?:['’][A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû]+)*"
)
# Same alphabet plus digits, used to catch "B1R" / "Y1L" / "k1tap": ABBYY likes
# to read the capital dotless I as the digit one inside words.
ALNUM_WORD_RE = re.compile(
    r"[A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû0-9]+(?:['’][A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû0-9]+)*"
)
ROMAN_NUMERAL_RE = re.compile(r"^[IVXLCDM]+$")
MIXED_CASE_OCR_RE = re.compile(r"^[a-zçğıöşü]+[A-ZÇĞİÖŞÜ][a-zçğıöşüA-ZÇĞİÖŞÜ]*$")

BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "td", "th"}

# Turkish lowercase helper (handles İ->i, I->ı properly)
def tr_lower(s: str) -> str:
    return s.replace("İ", "i").replace("I", "ı").lower()


def _proper_noun_stem(word: str) -> str:
    """'Raskolnikov'un' -> 'Raskolnikov' so suffixed mentions count toward the same name."""
    return re.split(r"['’]", word, maxsplit=1)[0]


# Very common Turkish words that must never be flagged as OCR confusions.
# They are frequent in every book; flagging them would waste tokens and risk
# changing correct text.
COMMON_WORD_STOPLIST: Set[str] = {
    "ayrıca", "ancak", "ama", "fakat", "çünkü", "eğer", "şimdi", "sonra", "önce",
    "kadar", "gibi", "için", "üzere", "hakkında", "birlikte", "üzerine", "altında",
    "üstünde", "yanında", "önünde", "arkasında", "arasında", "içinde", "dışında",
    "kendi", "kendisi", "böyle", "şöyle", "öyle", "hangi", "hangi", "nasıl", "neden",
    "niçin", "nerede", "nereye", "nereden", "zaman", "her", "bir", "iki", "üç",
    "daha", "en", "çok", "az", "bile", "dahi", "yine", "gene", "artık", "henüz",
    "hala", "halen", "sanki", "belki", "elbette", "tabii", "tabi", "yani", "meğer",
    "madem", "keşke", "eğer", "ise", "değil", "var", "yok", "olan", "oldu", "oldular",
    "kadın", "erkek", "çocuk", "adam", "insan", "herkes", "kimse", "biri", "birçok",
    "birkaç", "bütün", "tüm", "her", "hiç", "hep", "yine", "sen", "ben", "biz", "siz",
    "onlar", "onun", "benim", "senin", "bizim", "sizin", "onların", "bunu", "şunu",
    "onu", "bunlar", "şunlar", "onları", "beni", "seni", "bizi", "sizi", "bana",
    "sana", "bize", "size", "onda", "bunda", "şunda",
}


def tr_capitalize(s: str) -> str:
    if not s:
        return s
    first = s[0]
    if first == "i":
        first = "İ"
    elif first == "ı":
        first = "I"
    else:
        first = first.upper()
    return first + tr_lower(s[1:])


def _local_name(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def iter_text_blocks(root: etree._Element) -> List[Tuple[int, etree._Element, str]]:
    blocks: List[Tuple[int, etree._Element, str]] = []
    body = None
    for el in root.iter():
        if _local_name(el.tag) == "body":
            body = el
            break
    if body is None:
        return blocks

    idx = 0
    for el in body.iter():
        if _local_name(el.tag) in BLOCK_TAGS:
            # Skip container blocks that have nested block children
            has_nested_block = any(
                _local_name(child.tag) in BLOCK_TAGS for child in el.iterdescendants()
            )
            if has_nested_block:
                continue
            text = "".join(el.itertext())
            if text.strip():
                blocks.append((idx, el, text))
                idx += 1
    return blocks


def iter_word_matches(text: str) -> List[re.Match]:
    """Letter words plus digit-mixed tokens, in reading order.

    The second pass is what catches 'B1R' or 'Y1L': the plain word regex stops
    at the digit, so those tokens would otherwise be invisible. Letter-only
    matches that sit *inside* such a token ('MP' inside 'MP3') are dropped, so
    a single region is never corrected twice.
    """
    mixed: List[re.Match] = []
    spans: List[Tuple[int, int]] = []
    for m in ALNUM_WORD_RE.finditer(text):
        token = m.group(0)
        letters = sum(1 for ch in token if ch.isalpha())
        has_digits = any(ch.isdigit() for ch in token)
        # Real OCR damage looks like 'B1R' / '1ki' / 'k1tabı': letters on both
        # sides. 'MP3', 'F16', '4K' and 'A4' are codes, so they are left alone.
        if has_digits and letters >= 2 and token[-1].isalpha():
            mixed.append(m)
            spans.append((m.start(), m.end()))

    matches: List[re.Match] = []
    for m in TR_WORD_RE.finditer(text):
        if any(m.start() >= start and m.end() <= end for start, end in spans):
            continue
        matches.append(m)

    matches.extend(mixed)
    matches.sort(key=lambda m: m.start())
    return matches


class TurkishSpellDetector:
    def __init__(self, dict_base_path: Path) -> None:
        self.dictionary = load_dictionary(Path(dict_base_path))
        # O(1) fast-path set of Hunspell-verified Turkish words (~42k words from
        # tr_freq.tsv + built-ins). Covers ~85-90% of book tokens in ~30 ns.
        self._fast_valid: frozenset[str] = known_valid_words()
        self._lookup_cache: Dict[str, bool] = {}
        self._fix_cache: Dict[str, Optional[str]] = {}
        self._boundary_fix_cache: Dict[str, Optional[str]] = {}
        self._candidate_cache: Dict[str, List[str]] = {}

    def is_valid_word(self, word: str) -> bool:
        if len(word) <= 1:
            return True
        if ROMAN_NUMERAL_RE.match(word):
            return True

        # Handle apostrophe suffixes: e.g. "Ankara'da", "kitabın'da"
        if "'" in word or "’" in word:
            stem = re.split(r"['’]", word, maxsplit=1)[0]
            if not stem:
                return True
            return self.is_valid_word(stem)

        # Mixed case inside a word like "geIiyor" is an immediate OCR error
        if MIXED_CASE_OCR_RE.match(word):
            return False

        cached = self._lookup_cache.get(word)
        if cached is not None:
            return cached

        lowered = tr_lower(word)
        if lowered in self._fast_valid:
            self._lookup_cache[word] = True
            return True

        if lowered != word:
            lower_cached = self._lookup_cache.get(lowered)
            if lower_cached is True:
                self._lookup_cache[word] = True
                return True

        ok = self.dictionary.lookup(word)
        if not ok and lowered != word:
            ok = self.dictionary.lookup(lowered)
        if not ok:
            cap = tr_capitalize(word)
            if cap != word:
                ok = self.dictionary.lookup(cap)

        self._lookup_cache[word] = ok
        if ok and lowered != word:
            self._lookup_cache[lowered] = True
        return ok

    def _has_ri_nm_confusion_candidate(self, word: str) -> bool:
        """
        Checks if a valid word could actually be an OCR confusion of 'rı' <-> 'n'/'m'
        or 'rn' <-> 'm' (e.g., 'kan' <-> 'karı', 'kam' <-> 'karı', 'kanarmıştı' <-> 'kararmıştı').

        Skips pure word-final 1-char m<->n and n<->r swaps because Turkish 1st/2nd
        person suffixes (-im/-in, -dim/-din) and participles (-an/-ar) differ only
        by that final letter and would otherwise flood deep mode with thousands of
        valid words.
        """
        lw = tr_lower(word)
        if len(lw) < 3:
            return False
        found = confusion_candidates(
            lw, self.is_valid_word, limit=4, max_edits=1, families={"ri_nm"}
        )
        for cand in found:
            cw = tr_lower(cand.word)
            # Ignore pure last-character m<->n or n<->r inflectional suffix pairs
            if (
                len(cw) == len(lw)
                and cw[:-1] == lw[:-1]
                and {lw[-1], cw[-1]} <= {"m", "n", "r"}
            ):
                continue
            return True
        return False

    def _has_real_word_confusion_candidate(self, word: str) -> bool:
        """Include curated valid-word pairs as deep-scan review candidates."""
        if real_word_confusion_candidates(word, self.is_valid_word):
            return True
        return self._has_ri_nm_confusion_candidate(word)

    def suggest_fix(
        self,
        word: str,
        frequency: Optional[Counter[str]] = None,
        cache: Optional[Dict[str, Optional[str]]] = None,
    ) -> Optional[str]:
        """Book-wide cached: the same broken word repeats hundreds of times."""
        if frequency is not None:
            if cache is not None and word in cache:
                return cache[word]

            def _freq(candidate: str) -> int:
                lw = tr_lower(candidate)
                return frequency.get(lw, 0) * 20 + word_frequency(lw)

            cand = confusion_local_fix(
                word,
                self.is_valid_word,
                frequency=_freq,
            )
            if cand is None:
                cand = local_split_fix(word, self.is_valid_word, frequency=_freq)
            result = cand.word if cand else None
            if cache is not None:
                cache[word] = result
            return result
        if word not in self._fix_cache:
            cand = confusion_local_fix(
                word,
                self.is_valid_word,
                frequency=word_frequency,
            )
            if cand is None:
                cand = local_split_fix(word, self.is_valid_word, frequency=word_frequency)
            self._fix_cache[word] = cand.word if cand else None
        return self._fix_cache[word]

    def suggest_boundary_fix(
        self, word: str, frequency: Optional[Counter[str]] = None
    ) -> Optional[str]:
        """Suggest a fix while repairing a suspicious word boundary.

        A word formed by joining two OCR fragments can need a reverse
        multi-letter confusion as well, e.g. ``Yu kan`` -> ``Yukan`` ->
        ``Yukarı`` (``n`` was read for ``rı``).  This path is used only after
        a boundary candidate is found, so it may accept the otherwise weak
        ``n → rı`` glyph rule when the dictionary leaves one candidate.
        """
        if frequency is None and word in self._boundary_fix_cache:
            return self._boundary_fix_cache[word]
        if frequency is not None:
            def _freq(candidate: str) -> int:
                lw = tr_lower(candidate)
                return frequency.get(lw, 0) * 20 + word_frequency(lw)
        else:
            _freq = word_frequency

        cand = confusion_local_fix(
            word,
            self.is_valid_word,
            min_weight=0.25,
            frequency=_freq,
        )
        if cand is not None and " " not in cand.word and word_frequency(cand.word) < 1000:
            # Boundary mode may use a weaker reverse glyph rule, but its
            # result must still be a reasonably common Turkish word. This
            # blocks false joins such as ``kam alanında`` -> ``kanalarında``.
            cand = None
        if cand is None:
            cand = local_split_fix(word, self.is_valid_word, frequency=_freq)
        result = cand.word if cand else None
        if frequency is None:
            self._boundary_fix_cache[word] = result
        return result

    def suggest_candidates(self, word: str, limit: int = 8) -> List[str]:
        if word not in self._candidate_cache:
            found = confusion_candidates(word, self.is_valid_word, limit=limit)
            curated = real_word_confusion_candidates(word, self.is_valid_word)
            merged = curated + [c.word for c in found]
            self._candidate_cache[word] = list(dict.fromkeys(merged))[:limit]
        return self._candidate_cache[word]

    def scan_book(
        self,
        book: EpubBook,
        scan_mode: ScanMode = "economic",
        user_dict: Optional[UserDictionary] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Tuple[List[SuspectItem], Dict[str, int]]:
        # Pass 1: Collect word frequencies, bigrams & proper-noun candidates
        cap_counts: Counter[str] = Counter()
        word_freq: Counter[str] = Counter()
        book_bigrams: Counter[Tuple[str, str]] = Counter()
        total_words = 0
        unique_words: Set[str] = set()

        file_blocks: List[Tuple[str, List[Tuple[int, str, List[re.Match]]]]] = []
        total_word_units = 0
        for href in book.spine_hrefs():
            path = book.resolve_href(href)
            if not path.exists():
                continue
            tree = parse_xhtml(path)
            parsed_blocks: List[Tuple[int, str, List[re.Match]]] = []
            for b_idx, _el, text in iter_text_blocks(tree.getroot()):
                matches = iter_word_matches(text)
                parsed_blocks.append((b_idx, text, matches))
                total_word_units += max(1, len(matches))
            file_blocks.append((href, parsed_blocks))

        total_units = max(1, total_word_units * 2)
        completed_units = 0
        last_reported_percent = -1

        def notify_progress() -> None:
            nonlocal last_reported_percent
            if progress_cb is None:
                return
            percent = completed_units * 100 // total_units
            if percent != last_reported_percent or completed_units >= total_units:
                last_reported_percent = percent
                progress_cb(completed_units, total_units)

        if progress_cb:
            progress_cb(0, total_units)

        # Pass 1: collect the frequency/context corpus.
        for href, blocks in file_blocks:
            for _, _, matches in blocks:
                prev_lw = ""
                for m in matches:
                    w = m.group(0)
                    lw = tr_lower(w)
                    total_words += 1
                    unique_words.add(lw)
                    word_freq[lw] += 1
                    if prev_lw:
                        book_bigrams[(prev_lw, lw)] += 1
                    prev_lw = lw
                    if (
                        len(w) >= 3
                        and w[0].isupper()
                        and not any(ch.isdigit() for ch in w)
                        and not MIXED_CASE_OCR_RE.match(w)
                    ):
                        # Normalize "Raskolnikov'un" -> "Raskolnikov" so suffixes count together
                        stem = _proper_noun_stem(w)
                        cap_counts[stem] += 1
                    completed_units += 1
                notify_progress()

        # Words appearing capitalized 2+ times are likely proper nouns (character/place names)
        proper_noun_whitelist: Set[str] = {
            w for w, cnt in cap_counts.items() if cnt >= 2
        }
        # Frequent proper nouns (3+ mentions, len >= 5) act as a zero-token
        # self-consistency lexicon to repair OCR-damaged variants like
        # "RaskoInikov" -> "Raskolnikov" locally without calling the LLM.
        strong_proper_nouns: Set[str] = {
            w for w, cnt in cap_counts.items() if cnt >= 3 and len(w) >= 5
        }
        if user_dict is not None:
            for pw in user_dict.protected:
                if len(pw) >= 5 and pw[0].isupper():
                    strong_proper_nouns.add(_proper_noun_stem(pw))
        proper_noun_fix_cache: Dict[str, Optional[str]] = {}

        def _match_proper_noun(token: str) -> Optional[str]:
            if not strong_proper_nouns or not token or not token[0].isupper():
                return None
            if token in proper_noun_fix_cache:
                return proper_noun_fix_cache[token]
            stem = _proper_noun_stem(token)
            if len(stem) < 5:
                proper_noun_fix_cache[token] = None
                return None
            hits = confusion_candidates(
                token,
                lambda cand: _proper_noun_stem(cand) in strong_proper_nouns,
                limit=2,
                max_edits=1,
            )
            fix = hits[0].word if len(hits) == 1 and hits[0].weight >= 0.45 else None
            proper_noun_fix_cache[token] = fix
            return fix

        # Pass 2: Identify suspects & build context windows
        suspects: List[SuspectItem] = []
        suspect_id = 1
        book_fix_cache: Dict[str, Optional[str]] = {}

        for href, blocks in file_blocks:
            for block_idx, text, matches in blocks:
                skip_next = False
                for wi, m in enumerate(matches):
                    if skip_next:
                        skip_next = False
                        completed_units += 1
                        notify_progress()
                        continue
                    word = m.group(0)
                    if _proper_noun_stem(word) in proper_noun_whitelist:
                        completed_units += 1
                        notify_progress()
                        continue

                    # Check if a broken space split one valid word in two
                    # (e.g. "ka dın" -> "kadın", "öğret men" -> "öğretmen").
                    if wi + 1 < len(matches):
                        m2 = matches[wi + 1]
                        w2 = m2.group(0)
                        gap = text[m.end() : m2.start()]
                        if (
                            gap == " "
                            and word.isalpha()
                            and w2.isalpha()
                            and _proper_noun_stem(w2) not in proper_noun_whitelist
                            and (not self.is_valid_word(word) or not self.is_valid_word(w2))
                            and (len(word) <= 3 or len(w2) <= 3 or (not self.is_valid_word(word) and not self.is_valid_word(w2)))
                        ):
                            merged = word + w2
                            if len(merged) >= 4 and self.is_valid_word(merged):
                                start_wi = max(0, wi - 8)
                                end_wi = min(len(matches), wi + 10)
                                snippet_parts: List[str] = []
                                k = start_wi
                                while k < end_wi:
                                    if k == wi:
                                        snippet_parts.append(f"[{word} {w2}]")
                                        k += 2
                                    else:
                                        snippet_parts.append(matches[k].group(0))
                                        k += 1
                                suspects.append(
                                    SuspectItem(
                                        id=suspect_id,
                                        file_href=href,
                                        block_index=block_idx,
                                        word_index_in_block=wi,
                                        char_start=m.start(),
                                        char_end=m2.end(),
                                        original_word=f"{word} {w2}",
                                        context_snippet=" ".join(snippet_parts),
                                        reason="ocr_confusion_auto",
                                        suggested_fix=merged,
                                        candidates=[merged],
                                    )
                                )
                                suspect_id += 1
                                skip_next = True
                                completed_units += 1
                                notify_progress()
                                continue

                    # User dictionary wins over everything else: protected
                    # words are never flagged, fixed pairs are applied free.
                    user_fixed: Optional[str] = None
                    if user_dict is not None:
                        if user_dict.is_protected(word):
                            completed_units += 1
                            notify_progress()
                            continue
                        user_fixed = user_dict.replacement_for(word)

                    reason: Optional[str] = None
                    suggested_fix: Optional[str] = None
                    cand_list: List[str] = []

                    if user_fixed is not None and user_fixed != word:
                        reason = "user_dict"
                        suggested_fix = user_fixed
                    elif MIXED_CASE_OCR_RE.match(word):
                        # 'geIiyor' is unambiguous: the dictionary settles it.
                        local = self.suggest_fix(word, word_freq, cache=book_fix_cache)
                        if local is not None and not (
                            user_dict is not None
                            and user_dict.is_rejected(word, local)
                        ):
                            reason = "ocr_confusion_auto"
                            suggested_fix = local
                        else:
                            reason = "ocr_pattern"
                            cand_list = self.suggest_candidates(word)
                    elif not self.is_valid_word(word):
                        # A one-off ALL-CAPS token ('NATO', 'TBMM', 'THY') is an
                        # abbreviation, not OCR damage. Books printed entirely in
                        # caps repeat such words, so the frequency guard keeps
                        # them in scope.
                        stem_only = _proper_noun_stem(word)
                        if (
                            2 <= len(stem_only) <= 6
                            and case_class(stem_only) == "upper"
                            and not any(ch.isdigit() for ch in stem_only)
                            and word_freq.get(tr_lower(word), 1) <= 1
                        ):
                            completed_units += 1
                            notify_progress()
                            continue
                        # Local, dictionary-backed decision first: it costs
                        # nothing and removes the most obvious ABBYY noise.
                        local = self.suggest_fix(word, word_freq, cache=book_fix_cache)
                        if local is None:
                            local = _match_proper_noun(word)
                        if local is not None and not (
                            user_dict is not None
                            and user_dict.is_rejected(word, local)
                        ):
                            reason = "ocr_confusion_auto"
                            suggested_fix = local
                        else:
                            cand_list = self.suggest_candidates(word)
                            reason = "ocr_confusion" if cand_list else "not_in_dict"
                    elif (
                        scan_mode == "deep"
                        and tr_lower(word) not in COMMON_WORD_STOPLIST
                        and word_freq.get(tr_lower(word), 1) <= 2
                        and self._has_real_word_confusion_candidate(word)
                    ):
                        # Real-word errors are sporadic; try local bigram/context
                        # disambiguation first so obvious collocations need 0 LLM calls.
                        prev_w = matches[wi - 1].group(0) if wi > 0 else ""
                        next_w = matches[wi + 1].group(0) if wi + 1 < len(matches) else ""
                        orig_ctx = context_score(prev_w, word, next_w, book_bigrams)
                        cand_list = self.suggest_candidates(word, limit=5)
                        if orig_ctx >= 50:
                            completed_units += 1
                            notify_progress()
                            # Already strongly supported by its neighbors.
                            continue
                        if orig_ctx == 0 and cand_list:
                            scored_cands = sorted(
                                (
                                    (context_score(prev_w, c, next_w, book_bigrams), c)
                                    for c in cand_list
                                ),
                                reverse=True,
                            )
                            best_ctx, best_cand = scored_cands[0]
                            second_ctx = scored_cands[1][0] if len(scored_cands) > 1 else 0
                            if (
                                best_ctx >= 50
                                and best_ctx >= second_ctx * 3
                                and not (
                                    user_dict is not None
                                    and user_dict.is_rejected(word, best_cand)
                                )
                            ):
                                reason = "ocr_confusion_auto"
                                suggested_fix = best_cand
                        if reason is None:
                            reason = "real_word_confusion"

                    if reason is not None:
                        start_wi = max(0, wi - 8)
                        end_wi = min(len(matches), wi + 9)
                        snippet_parts: List[str] = []
                        for k in range(start_wi, end_wi):
                            tok = matches[k].group(0)
                            if k == wi:
                                snippet_parts.append(f"[{tok}]")
                            else:
                                snippet_parts.append(tok)
                        snippet = " ".join(snippet_parts)

                        suspects.append(
                            SuspectItem(
                                id=suspect_id,
                                file_href=href,
                                block_index=block_idx,
                                word_index_in_block=wi,
                                char_start=m.start(),
                                char_end=m.end(),
                                original_word=word,
                                context_snippet=snippet,
                                reason=reason,
                                suggested_fix=suggested_fix,
                                candidates=cand_list,
                            )
                        )
                        suspect_id += 1
                    completed_units += 1
                notify_progress()

        completed_units = total_units
        notify_progress()

        stats = {
            "total_words": total_words,
            "unique_words": len(unique_words),
            "whitelist_size": len(proper_noun_whitelist),
            "suspect_count": len(suspects),
            "local_auto": sum(1 for s in suspects if s.reason == "ocr_confusion_auto"),
            "digit_tokens": sum(
                1 for s in suspects if any(ch.isdigit() for ch in s.original_word)
            ),
        }
        return suspects, stats


# ---------------------------------------------------------------------------
# Shared, lazily loaded detector (3 s Hunspell load happens once, in the
# background if the caller asks for it).
# ---------------------------------------------------------------------------
_DETECTOR_CACHE: Dict[str, "TurkishSpellDetector"] = {}
_DETECTOR_LOCK = threading.Lock()


def get_detector(dict_base_path: Path) -> TurkishSpellDetector:
    key = str(Path(dict_base_path).resolve())
    with _DETECTOR_LOCK:
        detector = _DETECTOR_CACHE.get(key)
        if detector is None:
            detector = TurkishSpellDetector(Path(dict_base_path))
            _DETECTOR_CACHE[key] = detector
        return detector


def preload_detector(dict_base_path: Path) -> TurkishSpellDetector:
    return get_detector(dict_base_path)
