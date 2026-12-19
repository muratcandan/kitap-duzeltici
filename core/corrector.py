from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict
from dataclasses import replace
from typing import Callable, Dict, List, Optional, Tuple

from lxml import etree

from core.epub_io import EpubBook, parse_xhtml, write_xhtml
from core.llm_adapter import LLMAdapter, extract_json_payload
from core.models import (
    AppConfig,
    FixProposal,
    JobCancelled,
    JobStats,
    SuspectItem,
    effective_concurrency,
    is_word_level,
)
from core.models import LOCAL_REASONS
from core.spell_detector import iter_text_blocks
from core.storage import JobStorage

# İkinci geçiş seviyeleri: (etiket, bağlam yarıçapı [kelime], en fazla kelime)
# Kapalı -> hiç çalışmaz; Kısık/Orta/Geniş hem bağlamı hem kapsamı büyütür.
SECOND_PASS_LEVELS: List[Tuple[str, int, int]] = [
    ("Kapalı", 0, 0),
    ("Kısık", 10, 40),
    ("Orta", 20, 150),
    ("Geniş", 40, 300),
]

SYSTEM_PROMPT = """Sen bir Türkçe OCR metin düzeltme uzmanısın.
Sana JSON listesi olarak cümle parçaları ve içindeki [şüpheli_kelime] verilecek.
Görevin sadece OCR (optik karakter tanıma) kaynaklı bozulmuş kelimeyi cümlenin gidişine göre düzeltmektir.

Özellikle şu Türkçe ABBYY OCR hatalarına dikkat et:
- Noktalı/noktasız harf: ı <-> i, ş <-> s, ğ <-> g, ö <-> o, ü <-> u, ç <-> c, â/a
- Dikey çizgi ailesi: I <-> 1 <-> l <-> | ; i <-> l ; İ <-> I
- Şekil benzerliği: F <-> J, e <-> r, t <-> ı, l <-> i, 0 <-> O, 5 <-> S, 8 <-> B, 6 <-> G
- 'r' ve 'ı' yan yana iken 'n' veya 'm' olarak okunması (veya tersi: n/m <-> rı, rn <-> m, ın <-> m)
- 't' ve 'ı' yanyana iken 'h' olarak okunması (örn: tıbbi -> hbbi, tıraş -> hraş)
- 'cl' <-> 'd', 'vv' <-> 'w'
- Kelime içinde büyük/küçük harf kayması (örn: geIiyor -> geliyor, KitabI -> Kitabı)
- Kelime içine kaçmış rakam (örn: k1tap -> kitap, B1R -> BİR, Y1L -> YIL)

Bazı kayıtlarda "candidates" alanı olabilir: bunlar sözlükten üretilmiş olası doğru yazımlardır.
Bunları kesin doğru kabul etme; cümlenin anlamına hangisi uyuyorsa onu seç, hiçbiri uymuyorsa kendin karar ver.

KESİN KURALLAR:
1. Yazarın üslubunu, eski/Osmanlıca kelimeleri veya argo ifadeleri ASLA günümüz Türkçesine çevirme.
2. Özel isimleri değiştirme (sadece bariz OCR harf hatası varsa düzelt).
3. Kelime bağlama göre zaten doğruysa bu kaydı çıktıya HİÇ EKLEME; yalnızca gerçekten değişen kelimeleri döndür (hiç hata yoksa [] döndür).
4. SADECE geçerli bir JSON dizisi döndür, başka hiçbir açıklama yazma:
[{"id": 1, "fix": "düzeltilmiş_kelime"}]"""


def _prompt_context(item: SuspectItem) -> str:
    """Model için yeterli, fakat gereksiz uzun olmayan bağlam hazırlar."""
    context = (item.context_snippet or "").strip()
    limit = 420 if item.reason == "real_word_confusion" else 180
    if len(context) <= limit:
        return context
    return context[:limit].rsplit(" ", 1)[0] + "…"


def levenshtein_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def is_safe_fix(original: str, fixed: str) -> Tuple[bool, str]:
    fixed = fixed.strip()
    if not fixed:
        return False, "Boş yanıt"
    if len(fixed.split()) > 2:
        return False, "Çoklu kelime halüsinasyonu"
    max_len = max(len(original), len(fixed))
    dist = levenshtein_distance(original.lower(), fixed.lower())
    if max_len > 3 and (dist / max_len) > 0.55:
        return False, f"Düzenleme mesafesi çok yüksek ({dist}/{max_len})"
    return True, ""


def _iter_text_slots(el: etree._Element) -> List[Tuple[etree._Element, str]]:
    """Returns ordered list of (element, 'text'|'tail') slots contributing to el.itertext()."""
    slots: List[Tuple[etree._Element, str]] = []

    def _walk(node: etree._Element, is_root: bool) -> None:
        if node.text is not None:
            slots.append((node, "text"))
        for child in node:
            _walk(child, is_root=False)
        if not is_root and node.tail is not None:
            slots.append((node, "tail"))

    _walk(el, is_root=True)
    return slots


def _replace_span(
    block_el: etree._Element,
    start: int,
    end: int,
    new_word: str,
) -> None:
    """Rewrites one word range, keeping inline markup boundaries intact."""
    slots = _iter_text_slots(block_el)
    pieces: List[Tuple[etree._Element, str, int, int]] = []
    cursor = 0
    for node, attr in slots:
        val: str = getattr(node, attr) or ""
        seg_start = cursor
        seg_end = cursor + len(val)
        cursor = seg_end
        if seg_end <= start or seg_start >= end:
            continue
        local_start = max(0, start - seg_start)
        local_end = min(len(val), end - seg_start)
        pieces.append((node, attr, local_start, local_end))

    if not pieces:
        return

    # Spread the corrected word over the *original* character positions, so
    # 'k1ta<span>bı</span>' becomes 'kita<span>bı</span>' instead of
    # 'kitabı<span></span>'. The last piece absorbs any length difference.
    remaining = new_word
    last = len(pieces) - 1
    for i, (node, attr, local_start, local_end) in enumerate(pieces):
        val: str = getattr(node, attr) or ""
        if i == last:
            chunk = remaining
        else:
            size = local_end - local_start
            chunk = remaining[:size]
            remaining = remaining[size:]
        setattr(node, attr, val[:local_start] + chunk + val[local_end:])


def apply_block_replacements(
    block_el: etree._Element,
    replacements: List[Tuple[int, int, str]],
) -> None:
    """
    Replaces character ranges [start, end) in block_el's itertext() with new_word,
    preserving inline XML elements (<i>, <b>, <span>, etc.).
    """
    # Apply from end to start so earlier offsets remain valid
    for start, end, new_word in sorted(replacements, key=lambda x: x[0], reverse=True):
        _replace_span(block_el, start, end, new_word)


async def _cancellable(awaitable, should_stop: Optional[Callable[[], bool]]):
    """Awaits *awaitable* but aborts it within ~0.4 s when the user stops."""
    if should_stop is None:
        return await awaitable
    task = asyncio.ensure_future(awaitable)
    while True:
        done, _ = await asyncio.wait({task}, timeout=0.4)
        if done:
            return task.result()
        if should_stop():
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001 - cancellation is expected
                pass
            raise JobCancelled("İşlem kullanıcı tarafından durduruldu.")


async def collect_proposals(
    book: EpubBook,
    book_hash: str,
    suspects: List[SuspectItem],
    config: AppConfig,
    storage: JobStorage,
    stats: JobStats,
    user_dict=None,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> List[FixProposal]:
    """Produces the list of proposed fixes without touching the XHTML files.

    Splitting this from :func:`apply_proposals` is what makes the preview
    dialog possible: the user sees exactly what would change, then the caller
    decides which proposals to write.
    """
    if not suspects:
        return []

    # The pipeline pre-fills stats.local_fixes with an estimate; recount it here
    # so the report shows what was actually accepted.
    stats.local_fixes = 0

    # 1. Split off fixes the OCR model already decided locally (0 tokens),
    #    then deduplicate the rest to minimise LLM calls.
    local_groups: Dict[Tuple[str, str], List[SuspectItem]] = defaultdict(list)
    unique_groups: Dict[Tuple[str, str], List[SuspectItem]] = defaultdict(list)
    for s in suspects:
        if s.reason in LOCAL_REASONS and s.suggested_fix:
            local_groups[(s.original_word, "*")].append(s)
            continue
        if is_word_level(s.reason):
            key = (s.original_word, "*")
        else:
            key = (s.original_word, s.context_snippet)
        unique_groups[key].append(s)

    stats.unique_suspect_contexts = len(unique_groups)

    resolved_by_key: Dict[Tuple[str, str], Tuple[str, str]] = {}  # key -> (fix, source)
    to_query: List[Tuple[int, Tuple[str, str], SuspectItem, str]] = []

    primary_model = config.model or ""
    fast_model: Optional[str] = None
    if config.provider == "ollama" and any(
        marker in primary_model.lower()
        for marker in ("7b", "8b", "9b", "13b", "14b", "32b", "34b", "70b", "72b")
    ):
        # The small model handles ordinary OCR candidates; context-sensitive
        # real-word confusions stay on the user's selected larger model.
        fast_model = (config.fast_model or "qwen3.5:4b").strip()
        if fast_model == primary_model:
            fast_model = None

    adapters: Dict[str, LLMAdapter] = {primary_model: LLMAdapter(config)}
    if fast_model and fast_model != primary_model:
        try:
            available = await adapters[primary_model].list_models()
            if fast_model not in available:
                fast_model = None
        except Exception:
            # A failed catalogue lookup must not prevent the primary model
            # from running; cascade is an optional speed optimization.
            fast_model = None
        if fast_model:
            adapters[fast_model] = LLMAdapter(replace(config, model=fast_model))

    for key, items in local_groups.items():
        resolved_by_key[key] = (items[0].suggested_fix or items[0].original_word, "local")

    next_qid = 1
    for key, items in unique_groups.items():
        rep = items[0]
        model = (
            fast_model
            if fast_model and rep.reason != "real_word_confusion"
            else primary_model
        )
        model_hash = f"{book_hash}:{model}"
        cached = storage.get_cached_fix(
            model_hash, rep.original_word, rep.context_snippet, rep.reason
        )
        if cached is not None and not (
            user_dict is not None and user_dict.is_rejected(rep.original_word, cached)
        ):
            stats.cached_hits += len(items)
            resolved_by_key[key] = (cached, "cached")
        else:
            to_query.append((next_qid, key, rep, model))
            next_qid += 1

    # 2. Batch remaining unique items & call LLM concurrently with checkpoints
    def batch_limit(model: str) -> int:
        """Büyük modellerde prompt başına işi sınırlayıp kuyruğu hızlandırır."""
        configured = max(1, int(config.batch_size))
        low = model.lower()
        if config.provider == "ollama" and any(x in low for x in ("7b", "8b", "9b", "13b", "14b", "32b", "34b", "70b", "72b")):
            return min(configured, 30)
        return configured

    def _estimate_item_tokens(rep: SuspectItem) -> int:
        ctx_len = len(_prompt_context(rep)) if (config.provider == "ollama" or config.cloud_send_context) else 0
        cand_len = sum(len(c) + 4 for c in rep.candidates[:8])
        # ~3.2 chars/token for Turkish + JSON framing overhead
        return max(18, int((len(rep.original_word) + ctx_len + cand_len) / 3.0) + 14)

    def _pack_model_batches(
        model: str,
        model_items: List[Tuple[int, Tuple[str, str], SuspectItem, str]],
    ) -> List[List[Tuple[int, Tuple[str, str], SuspectItem, str]]]:
        max_items = batch_limit(model)
        if config.provider != "ollama":
            return [
                model_items[i : i + max_items]
                for i in range(0, len(model_items), max_items)
            ]
        # Keep every Ollama batch safely inside num_ctx (reserving room for
        # SYSTEM_PROMPT + JSON output) so large batches never silently truncate.
        num_ctx = max(2048, int(config.ollama_num_ctx or 4096))
        token_budget = max(900, min(2200, int(num_ctx * 0.50)))
        packed: List[List[Tuple[int, Tuple[str, str], SuspectItem, str]]] = []
        current: List[Tuple[int, Tuple[str, str], SuspectItem, str]] = []
        used_tokens = 0
        for entry in model_items:
            est = _estimate_item_tokens(entry[2])
            if current and (len(current) >= max_items or used_tokens + est > token_budget):
                packed.append(current)
                current = []
                used_tokens = 0
            current.append(entry)
            used_tokens += est
        if current:
            packed.append(current)
        return packed

    by_model: Dict[str, List[Tuple[int, Tuple[str, str], SuspectItem, str]]] = defaultdict(list)
    for item in to_query:
        by_model[item[3]].append(item)

    # Order model groups deterministically: fast_model first, then primary_model,
    # and execute each model phase sequentially on Ollama so weights are never
    # evicted and reloaded mid-job.
    model_order: List[str] = []
    if fast_model and fast_model in by_model:
        model_order.append(fast_model)
    for m in by_model:
        if m not in model_order:
            model_order.append(m)

    batches_by_phase: List[List[Tuple[int, List[Tuple[int, Tuple[str, str], SuspectItem, str]]]]] = []
    global_b_idx = 0
    for m in model_order:
        packed = _pack_model_batches(m, by_model[m])
        phase: List[Tuple[int, List[Tuple[int, Tuple[str, str], SuspectItem, str]]]] = []
        for b in packed:
            phase.append((global_b_idx, b))
            global_b_idx += 1
        if phase:
            batches_by_phase.append(phase)

    total_batches = global_b_idx
    completed_batches = 0
    llm_started = time.monotonic()
    sem = asyncio.Semaphore(effective_concurrency(config))

    async def process_batch(
        b_idx: int,
        batch: List[Tuple[int, Tuple[str, str], SuspectItem, str]],
    ) -> None:
        nonlocal completed_batches
        if should_stop is not None and should_stop():
            raise JobCancelled("İşlem kullanıcı tarafından durduruldu.")
        model = batch[0][3]
        batch_key = f"{model}_b_{b_idx:04d}_{batch[0][0]}_{batch[-1][0]}"
        ckpt = storage.get_batch_checkpoint(book_hash, batch_key)

        if ckpt is None:
            payload = []
            for qid, _, rep, _model in batch:
                item: Dict[str, object] = {
                    "id": qid,
                    "word": rep.original_word,
                    "context": (
                        _prompt_context(rep)
                        if config.provider == "ollama" or config.cloud_send_context
                        else ""
                    ),
                }
                if rep.candidates:
                    item["candidates"] = rep.candidates[:8]
                payload.append(item)
            user_prompt = json.dumps(payload, ensure_ascii=False)
            async with sem:
                if should_stop is not None and should_stop():
                    raise JobCancelled("İşlem kullanıcı tarafından durduruldu.")
                resp = await _cancellable(
                    adapters[model].complete(SYSTEM_PROMPT, user_prompt), should_stop
                )
            stats.llm_calls += 1
            stats.tokens_in += resp.tokens_in
            stats.tokens_out += resp.tokens_out
            stats.ollama_load_ms += resp.load_ms
            stats.ollama_prompt_ms += resp.prompt_eval_ms
            stats.ollama_eval_ms += resp.eval_ms

            parsed = extract_json_payload(resp.text)
            entries: List[object] = []
            if isinstance(parsed, list):
                entries = parsed
            elif isinstance(parsed, dict):
                # Some models wrap the array: {"fixes": [...]}
                for value in parsed.values():
                    if isinstance(value, list):
                        entries = value
                        break
                else:
                    entries = [parsed] if "id" in parsed and "fix" in parsed else []

            ckpt = {}
            for entry in entries:
                if isinstance(entry, dict) and "id" in entry and "fix" in entry:
                    try:
                        ckpt[int(entry["id"])] = str(entry["fix"]).strip()
                    except (ValueError, TypeError):
                        continue
            storage.save_batch_checkpoint(book_hash, batch_key, ckpt, commit=False)
        else:
            stats.checkpoint_hits += len(batch)

        model_hash = f"{book_hash}:{model}"
        for qid, key, rep, _model in batch:
            fixed = ckpt.get(qid, rep.original_word)
            storage.save_cached_fix(
                model_hash,
                rep.original_word,
                rep.context_snippet,
                rep.reason,
                fixed,
                commit=False,
            )
            resolved_by_key[key] = (fixed, "llm")
        storage.commit()

        completed_batches += 1
        if progress_cb:
            elapsed = max(0.1, time.monotonic() - llm_started)
            remaining_batches = max(0, total_batches - completed_batches)
            eta_sec = int(round((elapsed / completed_batches) * remaining_batches))
            speed_note = ""
            if stats.ollama_eval_ms > 0 and stats.tokens_out > 0:
                tps = stats.tokens_out / (stats.ollama_eval_ms / 1000.0)
                speed_note = f" · {tps:.0f} tok/sn"
            eta_note = ""
            if remaining_batches > 0 and completed_batches >= 1 and eta_sec >= 2:
                if eta_sec >= 60:
                    m, s = divmod(eta_sec, 60)
                    eta_note = f" · kalan ~{m} dk {s} sn"
                else:
                    eta_note = f" · kalan ~{eta_sec} sn"
            progress_cb(
                completed_batches,
                total_batches,
                f"Yapay zeka paketi {completed_batches}/{total_batches}{speed_note}{eta_note}",
            )

    try:
        for phase in batches_by_phase:
            tasks = [
                asyncio.ensure_future(process_batch(b_idx, b)) for b_idx, b in phase
            ]
            try:
                await asyncio.gather(*tasks)
            except BaseException:
                for task in tasks:
                    task.cancel()
                raise
    finally:
        for adapter in adapters.values():
            await adapter.aclose()

    # 3. Build FixProposals & validate with Levenshtein safety guard
    proposals: List[FixProposal] = []
    replacements_by_file: Dict[str, Dict[int, List[Tuple[int, int, str]]]] = defaultdict(
        lambda: defaultdict(list)
    )

    for key, items in list(local_groups.items()) + list(unique_groups.items()):
        fixed_word, source = resolved_by_key[key]
        for s in items:
            if fixed_word == s.original_word:
                proposals.append(
                    FixProposal(
                        suspect_id=s.id,
                        file_href=s.file_href,
                        block_index=s.block_index,
                        char_start=s.char_start,
                        char_end=s.char_end,
                        original_word=s.original_word,
                        fixed_word=fixed_word,
                        context_snippet=s.context_snippet,
                        status="unchanged",
                        reason=s.reason,
                    )
                )
                continue

            safe, note = is_safe_fix(s.original_word, fixed_word)
            if not safe:
                stats.rejected_fixes += 1
                if user_dict is not None:
                    user_dict.add_rejected(s.original_word, fixed_word)
                proposals.append(
                    FixProposal(
                        suspect_id=s.id,
                        file_href=s.file_href,
                        block_index=s.block_index,
                        char_start=s.char_start,
                        char_end=s.char_end,
                        original_word=s.original_word,
                        fixed_word=fixed_word,
                        context_snippet=s.context_snippet,
                        status="rejected",
                        note=note,
                        reason=s.reason,
                    )
                )
                continue

            # Learned rejections: never apply a fix the user (or safety) rejected.
            if user_dict is not None and user_dict.is_rejected(s.original_word, fixed_word):
                stats.rejected_fixes += 1
                proposals.append(
                    FixProposal(
                        suspect_id=s.id,
                        file_href=s.file_href,
                        block_index=s.block_index,
                        char_start=s.char_start,
                        char_end=s.char_end,
                        original_word=s.original_word,
                        fixed_word=s.original_word,
                        context_snippet=s.context_snippet,
                        status="unchanged",
                        note="kara listede",
                        reason=s.reason,
                    )
                )
                continue

            if source == "local":
                status = "auto"
                stats.local_fixes += 1
                # Tag user-dictionary fixes so the preview/report can name them.
                if s.reason == "user_dict":
                    note_for_proposal = "kişisel sözlük"
                else:
                    note_for_proposal = ""
            elif source == "cached":
                status = "cached"
                note_for_proposal = ""
            else:
                status = "accepted"
                note_for_proposal = ""
            stats.accepted_fixes += 1
            proposals.append(
                FixProposal(
                    suspect_id=s.id,
                    file_href=s.file_href,
                    block_index=s.block_index,
                    char_start=s.char_start,
                    char_end=s.char_end,
                    original_word=s.original_word,
                    fixed_word=fixed_word,
                    context_snippet=s.context_snippet,
                    status=status,
                    note=note_for_proposal,
                    reason=s.reason,
                )
            )

    return proposals


APPLY_STATUSES = ("accepted", "cached", "auto")


def apply_proposals(
    book: EpubBook,
    proposals: List[FixProposal],
    statuses: Tuple[str, ...] = APPLY_STATUSES,
) -> int:
    """Writes the chosen proposals into the XHTML files.

    Returns the number of applied replacements. Proposals whose status is not
    in *statuses* are silently skipped, which is how the preview dialog vetoes
    a fix without teaching the cache anything.
    """
    replacements_by_file: Dict[str, Dict[int, List[Tuple[int, int, str]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for p in proposals:
        if p.status not in statuses:
            continue
        if p.fixed_word == p.original_word:
            continue
        replacements_by_file[p.file_href][p.block_index].append(
            (p.char_start, p.char_end, p.fixed_word)
        )

    applied = 0
    for href, block_map in replacements_by_file.items():
        path = book.resolve_href(href)
        if not path.exists():
            continue
        tree = parse_xhtml(path)
        blocks = iter_text_blocks(tree.getroot())
        block_lookup = {b_idx: el for b_idx, el, _ in blocks}

        for b_idx, reps in block_map.items():
            el = block_lookup.get(b_idx)
            if el is not None:
                apply_block_replacements(el, reps)
                applied += len(reps)

        write_xhtml(path, tree)

    return applied


def select_second_pass_targets(
    suspects: List[SuspectItem],
    proposals: List[FixProposal],
    limit: int = 0,
) -> List[SuspectItem]:
    """Select only unchanged suspects that benefit from wider context.

    A second pass is valuable for real-word OCR confusions and for OCR
    candidates where the local detector already has alternatives. A one-off
    dictionary miss with no candidates is usually a proper name or a rare
    word; asking the model again adds latency without improving reliability.
    """
    by_id = {p.suspect_id: p for p in proposals}
    targets = [
        s
        for s in suspects
        if by_id.get(s.id) is not None
        and by_id[s.id].status == "unchanged"
        and (
            s.reason == "real_word_confusion"
            or s.reason in {"ocr_confusion", "ocr_pattern", "not_in_dict"}
            and bool(s.candidates)
        )
    ]
    order = {
        "real_word_confusion": 0,
        "ocr_confusion": 1,
        "ocr_pattern": 1,
        "not_in_dict": 2,
    }
    targets.sort(key=lambda s: order.get(s.reason, 3))
    if limit and limit > 0:
        targets = targets[:limit]
    return targets


async def second_pass_proposals(
    book: EpubBook,
    suspects: List[SuspectItem],
    proposals: List[FixProposal],
    config: AppConfig,
    stats: JobStats,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    radius: int = 40,
    limit: int = 0,
    should_stop: Optional[Callable[[], bool]] = None,
) -> List[FixProposal]:
    """Optional, context-rich second pass.

    The first pass sends a short (≈17 word) window. This pass re-examines the
    words the first pass left untouched, using a much larger window (the whole
    paragraph, capped at *radius* words each side), and asks the model to
    decide again. It costs extra tokens, so it is opt-in.

    *limit* caps how many eligible words are re-examined. The batch size is
    derived from the radius so one request never carries more than ~240 words
    of context.
    """
    by_id = {p.suspect_id: p for p in proposals}
    targets = select_second_pass_targets(suspects, proposals, limit=limit)
    if not targets:
        return proposals

    # The second pass may examine dozens or hundreds of words from the same
    # XHTML file. Parsing that file for every word turns an otherwise
    # CPU-bound operation into repeated disk/XML work. Keep only the immutable
    # block text needed for context construction; no tree is modified here.
    block_texts_by_file: Dict[str, Dict[int, str]] = {}
    failed_context_files: set[str] = set()

    def block_text_for(s: SuspectItem) -> Optional[str]:
        if s.file_href in failed_context_files:
            return None
        cached = block_texts_by_file.get(s.file_href)
        if cached is None:
            path = book.resolve_href(s.file_href)
            if not path.exists():
                failed_context_files.add(s.file_href)
                return None
            try:
                tree = parse_xhtml(path)
            except Exception:  # noqa: BLE001
                failed_context_files.add(s.file_href)
                return None
            cached = {
                idx: text for idx, _el, text in iter_text_blocks(tree.getroot())
            }
            block_texts_by_file[s.file_href] = cached
        return cached.get(s.block_index)

    def large_context(s: SuspectItem) -> str:
        if config.provider != "ollama" and not config.cloud_send_context:
            return ""
        text = block_text_for(s)
        if text is None or s.char_end > len(text):
            return s.context_snippet
        marked = text[: s.char_start] + "[" + s.original_word + "]" + text[s.char_end :]
        words = marked.split()
        target_i = next((i for i, w in enumerate(words) if "[" in w), None)
        if target_i is None:
            return s.context_snippet
        lo = max(0, target_i - radius)
        hi = min(len(words), target_i + radius + 1)
        return " ".join(words[lo:hi])

    adapter = LLMAdapter(config)
    # Keep each request around one page of context at most, whatever the
    # configured (first-pass) batch size is.
    per_batch = max(2, 600 // max(1, 2 * radius + 1))
    batch_size = max(1, min(config.batch_size, per_batch))
    items = [(i + 1, s) for i, s in enumerate(targets)]
    batches: List[List[Tuple[int, SuspectItem]]] = [
        items[i : i + batch_size] for i in range(0, len(items), batch_size)
    ]

    total_batches = len(batches)
    completed = 0
    sem = asyncio.Semaphore(effective_concurrency(config))

    async def process_batch(batch: List[Tuple[int, SuspectItem]]) -> Dict[int, str]:
        nonlocal completed
        if should_stop is not None and should_stop():
            raise JobCancelled("İşlem kullanıcı tarafından durduruldu.")
        payload = [
            {"id": qid, "word": s.original_word, "context": large_context(s)}
            for qid, s in batch
        ]
        user_prompt = json.dumps(payload, ensure_ascii=False)
        try:
            async with sem:
                if should_stop is not None and should_stop():
                    raise JobCancelled("İşlem kullanıcı tarafından durduruldu.")
                resp = await _cancellable(
                    adapter.complete(SYSTEM_PROMPT, user_prompt), should_stop
                )
        except JobCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            stats.warnings.append(f"İkinci geçiş paketi atlandı: {exc}")
            completed += 1
            if progress_cb:
                progress_cb(completed, total_batches, f"İkinci geçiş paketi {completed}/{total_batches}")
            return {}
        stats.llm_calls += 1
        stats.tokens_in += resp.tokens_in
        stats.tokens_out += resp.tokens_out

        parsed = extract_json_payload(resp.text)
        entries: List[object] = []
        if isinstance(parsed, list):
            entries = parsed
        elif isinstance(parsed, dict):
            for value in parsed.values():
                if isinstance(value, list):
                    entries = value
                    break
            else:
                entries = [parsed] if "id" in parsed and "fix" in parsed else []

        result: Dict[int, str] = {}
        for entry in entries:
            if isinstance(entry, dict) and "id" in entry and "fix" in entry:
                try:
                    result[int(entry["id"])] = str(entry["fix"]).strip()
                except (ValueError, TypeError):
                    continue

        completed += 1
        if progress_cb:
            progress_cb(
                completed,
                total_batches,
                f"İkinci geçiş paketi {completed}/{total_batches} tamamlandı",
            )
        return result

    gathered: List[Dict[int, str]] = []
    try:
        if batches:
            tasks = [asyncio.ensure_future(process_batch(b)) for b in batches]
            try:
                gathered = await asyncio.gather(*tasks)
            except BaseException:
                for task in tasks:
                    task.cancel()
                raise
    finally:
        await adapter.aclose()

    qid_to_suspect = {qid: s for qid, s in items}
    merged: Dict[int, str] = {}
    for r in gathered:
        merged.update(r)


    accepted_now = 0
    for qid, fixed in merged.items():
        s = qid_to_suspect.get(qid)
        if s is None:
            continue
        proposal = by_id.get(s.id)
        if proposal is None or fixed == s.original_word:
            continue
        safe, _note = is_safe_fix(s.original_word, fixed)
        if not safe:
            continue
        # Only upgrade if this is actually a change vs. the first pass.
        if fixed == proposal.fixed_word:
            continue
        proposal.fixed_word = fixed
        proposal.status = "accepted"
        proposal.note = "ikinci geçiş"
        stats.accepted_fixes += 1
        accepted_now += 1

    if accepted_now:
        stats.warnings.append(
            f"İkinci geçiş: {accepted_now} kelime daha geniş bağlamla yeniden "
            "değerlendirildi ve değiştirildi."
        )
    return proposals

async def run_correction_pipeline(
    book: EpubBook,
    book_hash: str,
    suspects: List[SuspectItem],
    config: AppConfig,
    storage: JobStorage,
    stats: JobStats,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> List[FixProposal]:
    """Collect + apply in one go (used by the CLI and by the tests)."""
    proposals = await collect_proposals(
        book, book_hash, suspects, config, storage, stats, progress_cb
    )
    apply_proposals(book, proposals)
    return proposals
