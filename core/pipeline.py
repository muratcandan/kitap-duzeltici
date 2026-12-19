"""Single entry point that orchestrates the whole job.

Both the desktop GUI and the CLI call `run_job`, so the behaviour can never
drift apart between the two front-ends.
"""
from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from core.chapter_engine import (
    detect_chapters,
    format_headings,
    rebuild_chapters,
    remap_selection,
)
from core.corrector import (
    apply_proposals,
    collect_proposals,
    second_pass_proposals,
    select_second_pass_targets,
)
from core.epub_io import (
    EpubBook,
    load_epub_dir,
    pack_epub,
    unpack_epub,
    validate_packaged_epub,
)
from core.heading_fix import fix_heading_text
from core.heading_llm import fix_headings_with_llm
from core.link_fix import LinkFixReport, repair_links
from core.metadata import fix_metadata
from core.layout_guard import audit_and_repair_layout
from core.models import (
    AppConfig,
    ChapterCandidate,
    FixProposal,
    JobCancelled,
    JobStats,
    LOCAL_REASONS,
    is_word_level,
)
from core.paths import app_data_dir


def _default_output_path(epub_path: Path) -> Path:
    """Choose a writable default without requiring access to the source folder."""
    filename = f"{epub_path.stem}_fixed.epub"
    if os.access(epub_path.parent, os.W_OK):
        return epub_path.with_name(filename)

    # macOS may grant access to the selected file while denying its folder.
    # Keep the result in the app's own data area in that case.
    return _app_output_path(filename)


def _app_output_path(filename: str) -> Path:
    """Return a path in the app-owned, writable output folder."""
    fallback_dir = app_data_dir() / "outputs"
    fallback_dir.mkdir(parents=True, exist_ok=True)
    return fallback_dir / filename


def _job_storage_path(epub_path: Path) -> Path:
    """Return a writable, stable cache path for model proposals."""
    key = hashlib.sha256(str(epub_path.resolve()).encode("utf-8")).hexdigest()[:16]
    cache_dir = app_data_dir() / "jobs"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{key}.job.db"
from core.reporter import write_reports
from core.backup import backup_existing_output, record_output
from core.sanitizer import sanitize_book
from core.typography import polish_book_typography
from core.spell_detector import TurkishSpellDetector, get_detector
from core.storage import JobStorage, compute_file_hash
from core.user_dictionary import (
    UserDictionary,
    load_dictionary_for_book,
    save_dictionary_for_book,
    save_user_dictionary,
)
from core.word_boundaries import repair_joined_words

ProgressFn = Callable[[str, float], None]
ProgressDetailFn = Callable[[str, float, int], None]


@dataclass
class JobOptions:
    scan_mode: str = "economic"
    dry_run: bool = False
    # Apply only deterministic dictionary/OCR fixes; never contact an LLM.
    local_only: bool = False
    rebuild_chapters: bool = True
    max_chapter_level: int = 2
    # Detect plain-<p> headings, convert them to h1/h2 and make them bold.
    format_headings: bool = True
    # Ask the model about heading words the local rules could not settle.
    heading_llm: bool = False
    # Repair manifest gaps, resource paths and image overflow.
    fix_layout: bool = True
    # Repair broken footnote/endnote anchors and add return links.
    fix_links: bool = True
    # Turkish typographic polish (smart quotes, punctuation spacing, dialogue dashes).
    fix_typography: bool = False
    # Safely rejoin OCR page-break split paragraphs.
    merge_broken_paragraphs: bool = False
    output_path: Optional[Path] = None
    keep_workdir: bool = False
    report_path: Optional[Path] = None
    accept_all_chapters: bool = True
    write_output: bool = True
    # False = only collect the proposals, leave the XHTML untouched and keep
    # the work directory so a preview dialog can choose what to write.
    apply_fixes: bool = True
    # Metadata completion + optional EPUB 2 -> 3 conversion.
    fix_metadata: bool = True
    convert_to_epub3: bool = False
    # Second pass: re-examine untouched words with a wider context window.
    second_pass: bool = False
    second_pass_radius: int = 40
    second_pass_limit: int = 0
    # User dictionary handling
    user_dict: Optional[UserDictionary] = None
    ignore_user_dict: bool = False
    # Report + undo
    write_report: bool = True
    report_dir: Optional[Path] = None
    create_backup: bool = True
    batch_id: str = ""
    # Set from the UI thread to stop a running job cooperatively.
    cancel_event: Optional[threading.Event] = None


@dataclass
class JobReport:
    source: str = ""
    output: str = ""
    title: str = ""
    stats: JobStats = field(default_factory=JobStats)
    sanitizer: Dict[str, int] = field(default_factory=dict)
    chapters: List[Dict[str, str]] = field(default_factory=list)
    proposals: List[Dict[str, str]] = field(default_factory=list)
    proposals_detail: List[FixProposal] = field(default_factory=list)
    work_dir: str = ""
    applied_fixes: int = 0
    metadata_changes: List[str] = field(default_factory=list)
    headings: Dict[str, int] = field(default_factory=dict)
    heading_fixes: Dict[str, object] = field(default_factory=dict)
    heading_llm: Dict[str, object] = field(default_factory=dict)
    link_fixes: Dict[str, object] = field(default_factory=dict)
    layout: Dict[str, object] = field(default_factory=dict)
    report_html: str = ""
    report_csv: str = ""
    batch_id: str = ""
    elapsed_seconds: float = 0.0
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "source": self.source,
            "output": self.output,
            "title": self.title,
            "stats": self.stats.__dict__,
            "sanitizer": self.sanitizer,
            "chapters": self.chapters,
            "proposals": self.proposals,
            "applied_fixes": self.applied_fixes,
            "metadata_changes": self.metadata_changes,
            "headings": self.headings,
            "heading_fixes": self.heading_fixes,
            "heading_llm": self.heading_llm,
            "link_fixes": self.link_fixes,
            "layout": self.layout,
            "report_html": self.report_html,
            "report_csv": self.report_csv,
            "elapsed_seconds": round(self.elapsed_seconds, 2),
            "errors": self.errors,
        }


def estimate_cost(suspect_count: int, unique_contexts: int, batch_size: int = 25) -> Dict[str, float]:
    """Rough forecast so the user can decide before spending money.

    Numbers are deliberately conservative: ~90 input tokens per suspect
    (word + context sentence) and ~12 output tokens, plus batch overhead.
    """
    batches = 0 if unique_contexts <= 0 else -(-unique_contexts // max(1, batch_size))
    tokens_in = unique_contexts * 90 + batches * 120
    tokens_out = unique_contexts * 12 + batches * 30
    return {
        "batches": batches,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
    }


def _dictionary_path(root: Path) -> Path:
    return root / "assets" / "dictionaries" / "tr_TR"


def _write_output(
    report: JobReport,
    options: JobOptions,
    work_dir: Path,
    output_path: Path,
    _p: Callable[[str], None],
    backup_source: Path,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> Tuple[str, str, str]:
    def write_once(target: Path) -> Tuple[str, str, str]:
        backup_path = None
        if options.create_backup:
            backup_path = backup_existing_output(target)

        _p("Yeni EPUB paketleniyor")
        # Write to a sibling temp file and swap it in atomically. Besides
        # avoiding half-written books, a new inode makes Finder/Explorer show
        # today's date even when an older _fixed.epub is being replaced.
        tmp_path = target.with_name(target.name + ".part")
        pack_errors: List[str] = []
        try:
            pack_epub(work_dir, tmp_path, progress_cb=progress_cb)
            _p("Paketlenen dosya doğrulanıyor")
            pack_errors = validate_packaged_epub(tmp_path)
            os.replace(tmp_path, target)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        if pack_errors:
            report.errors.extend(pack_errors)

        if not report.title:
            report.title = backup_source.stem

        if options.write_report:
            report.report_html, report.report_csv = write_reports(
                report, target, options.report_dir
            )

        record_output(
            source=backup_source,
            output=target,
            backup=backup_path,
            title=report.title,
            batch_id=options.batch_id,
            report_html=report.report_html,
            report_csv=report.report_csv,
        )

        return str(target), report.report_html, report.report_csv

    try:
        return write_once(output_path)
    except OSError as exc:
        # A macOS TCC denial can pass os.access() and only appear at the real
        # write/replace operation. Retry once in the app-owned output folder.
        if not isinstance(exc, PermissionError) and exc.errno != errno.EPERM:
            raise
        fallback = _app_output_path(f"{backup_source.stem}_fixed.epub")
        if output_path.resolve() == fallback.resolve():
            raise
        _p(
            f"Kaydetme izni yok: {output_path.parent}. "
            "Çıktı uygulamanın güvenli klasörüne yönlendiriliyor."
        )
        return write_once(fallback)


def _merge_link_fix_dict(
    existing: Dict[str, object], fresh: LinkFixReport
) -> Dict[str, object]:
    """Keeps phase-one counts while adding post-split repairs."""
    if not existing:
        return fresh.to_dict()
    if not (fresh.links_repaired or fresh.ids_added or fresh.backlinks_added):
        return existing
    merged: Dict[str, object] = dict(existing)
    for key in (
        "files_scanned",
        "links_scanned",
        "broken_links",
        "links_repaired",
        "ids_added",
        "backlinks_added",
    ):
        merged[key] = int(existing.get(key) or 0) + int(getattr(fresh, key))
    merged["fixes"] = list(existing.get("fixes") or []) + list(fresh.to_dict()["fixes"])
    merged["warnings"] = list(existing.get("warnings") or []) + list(fresh.warnings)
    return merged


def _repair_book_links(
    book: EpubBook,
    options: JobOptions,
    report: JobReport,
    _p: Callable[[str], None],
    _check_cancel: Callable[[], None],
) -> None:
    if not options.fix_links:
        return
    _check_cancel()
    _p("Dipnot ve iç bağlantılar denetleniyor")
    try:
        link_report = repair_links(book)
    except Exception as exc:  # noqa: BLE001
        report.stats.warnings.append(f"Bağlantı onarımı atlandı: {exc}")
        return
    report.link_fixes = _merge_link_fix_dict(report.link_fixes, link_report)
    if link_report.links_repaired or link_report.ids_added:
        _p(
            f"Bağlantı onarımı: {link_report.links_repaired} bağlantı, "
            f"{link_report.ids_added} kimlik eklendi"
        )
    for warning in link_report.warnings[:8]:
        report.stats.warnings.append(warning)


def _restructure_book(
    book: EpubBook,
    options: JobOptions,
    on_chapters: Optional[Callable[[List[ChapterCandidate]], List[ChapterCandidate]]],
    report: JobReport,
    _p: Callable[[str], None],
    _check_cancel: Callable[[], None],
    detector: Optional[TurkishSpellDetector] = None,
    config: Optional[AppConfig] = None,
) -> None:
    """Formats headings, splits chapters and repairs layout in one place.

    Both job phases share this, so the desktop app and the CLI always produce
    the same structure.  Heading repair runs first: the free local rules settle
    unambiguous OCR damage, then (optionally) the model re-examines only the
    headings that still carry an OCR signal.  Heading formatting follows: it
    merges OCR-split titles and converts plain ``<p>`` headings to
    ``h1``/``h2``.  Because that changes block indices, the selection is
    re-mapped onto a fresh detection before the split.
    """
    if not (
        options.format_headings
        or options.rebuild_chapters
        or options.fix_layout
        or options.fix_links
    ):
        return

    candidates: List[ChapterCandidate] = []
    chosen: List[ChapterCandidate] = []
    if options.format_headings or options.rebuild_chapters:
        candidates = [
            c for c in detect_chapters(book) if c.level <= options.max_chapter_level
        ]
        if on_chapters is not None:
            chosen = [c for c in on_chapters(candidates) if c.selected]
        else:
            chosen = [c for c in candidates if c.selected]

    if options.format_headings and candidates:
        _check_cancel()
        _p("Başlıklarda OCR hatası düzeltiliyor")
        heading_report = fix_heading_text(book, candidates=candidates, detector=detector)
        report.heading_fixes = heading_report.to_dict()
        if heading_report.words_fixed:
            _p(
                f"Başlık onarımı: {heading_report.headings_fixed} başlık, "
                f"{heading_report.words_fixed} kelime düzeltildi"
            )
            report.stats.warnings.append(
                f"Başlıklarda {heading_report.words_fixed} kelime yerel kurarla düzeltildi"
            )

        if options.heading_llm and config is not None and not options.local_only:
            _check_cancel()
            _p("Başlıklar yapay zeka ile denetleniyor")

            def _llm_progress(done: int, total: int, message: str) -> None:
                _p(f"{message} (paket {done}/{total})")

            try:
                llm_report = asyncio.run(
                    fix_headings_with_llm(
                        book,
                        candidates,
                        config,
                        report.stats,
                        detector=detector,
                        progress_cb=_llm_progress,
                        should_stop=lambda: bool(
                            options.cancel_event is not None
                            and options.cancel_event.is_set()
                        ),
                    )
                )
            except JobCancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                report.stats.warnings.append(
                    f"Başlık ikinci geçişi atlandı: {exc}"
                )
            else:
                report.heading_llm = llm_report.to_dict()
                for warning in llm_report.warnings:
                    report.stats.warnings.append(warning)
                if llm_report.words_fixed:
                    _p(
                        f"Başlık ikinci geçişi: {llm_report.headings_fixed} başlık, "
                        f"{llm_report.words_fixed} kelime modelle düzeltildi"
                    )

        _p("Başlıklar algılanıyor ve kalınlaştırılıyor")
        stats = format_headings(book, candidates)
        report.stats.heading_count = stats.get("chapters", 0) + stats.get(
            "sections", 0
        )
        if options.rebuild_chapters:
            fresh = [
                c for c in detect_chapters(book) if c.level <= options.max_chapter_level
            ]
            chosen = remap_selection(chosen, fresh)

    if options.rebuild_chapters:
        _check_cancel()
        if chosen:
            _p(f"{len(chosen)} bölüm bulundu, Kindle yapısı kuruluyor")
            result = rebuild_chapters(book, chosen)
            report.chapters = [
                {"href": c.href, "title": c.title} for c in result.chapters
            ]
            report.stats.chapter_count = len(result.chapters)
        else:
            if candidates:
                report.stats.warnings.append(
                    "Bölümleme atlandı; başlıklar kalınlaştırıldı ama dosyalara "
                    "bölünmedi."
                )
            else:
                report.stats.warnings.append(
                    "Bölüm başlığı tespit edilemedi; Kindle 'bölümde kalan süre' "
                    "özelliği sınırı dosya bazında çalışacak."
                )

    if options.fix_layout:
        _check_cancel()
        _p("Görseller, CSS ve manifest denetleniyor")
        layout = audit_and_repair_layout(book)
        report.layout = layout.to_dict()
        report.stats.layout_fixes = layout.total_fixes
        for warning in layout.warnings[:8]:
            report.stats.warnings.append(warning)

    _repair_book_links(book, options, report, _p, _check_cancel)


def run_job(
    epub_path: Path,
    config: AppConfig,
    options: JobOptions,
    root: Path,
    progress: Optional[ProgressFn] = None,
    on_chapters: Optional[Callable[[List[ChapterCandidate]], List[ChapterCandidate]]] = None,
    on_proposals: Optional[Callable[[List[FixProposal]], None]] = None,
    progress_detail: Optional[ProgressDetailFn] = None,
) -> JobReport:
    started = time.time()
    report = JobReport(source=str(epub_path))
    # Keep scratch files outside the source folder.  On macOS the user may
    # grant access to a single EPUB but deny folder access; placing the
    # unpacked book beside the source then makes even a read-only scan fail.
    # The system temp directory is writable and is cleaned up with the normal
    # report lifecycle below.
    work_dir = Path(tempfile.mkdtemp(prefix="kitap_duzeltici_"))
    last_percent = 0

    def _p(msg: str, percent: Optional[int] = None) -> None:
        nonlocal last_percent
        if percent is not None:
            # A later structural stage can report a phase-local value (for
            # example 82 after proposal preparation reached 90). Never let
            # the user-facing progress bar move backwards.
            last_percent = max(last_percent, max(0, min(100, percent)))
        if progress:
            progress(msg, time.time() - started)
        if progress_detail is not None:
            progress_detail(
                msg,
                time.time() - started,
                last_percent,
            )

    def _check_cancel() -> None:
        if options.cancel_event is not None and options.cancel_event.is_set():
            raise JobCancelled("İşlem kullanıcı tarafından durduruldu.")

    _check_cancel()
    _p("EPUB açılıyor", 3)
    book: EpubBook = unpack_epub(epub_path, work_dir)
    report.title = getattr(book, "title", "") or epub_path.stem
    _p("EPUB açıldı", 10)

    if options.fix_metadata:
        _check_cancel()
        _p("Metadata tamamlanıyor", 15)
        try:
            report.metadata_changes = fix_metadata(book, convert_to_epub3=options.convert_to_epub3)
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"Metadata tamamlanamadı: {exc}")

    _check_cancel()
    _p("Metin temizleniyor (tireleme, sayfa numaraları, etiket birleştirme)", 25)
    report.sanitizer = sanitize_book(
        book,
        fix_hyphenation=config.fix_hyphenation,
        strip_page_numbers=config.strip_page_numbers,
    )
    if options.fix_typography or options.merge_broken_paragraphs:
        _check_cancel()
        _p("Türkçe tipografi ve paragraf akışı düzenleniyor", 29)
        typo_stats = polish_book_typography(
            book,
            fix_typography=options.fix_typography,
            merge_broken_paragraphs=options.merge_broken_paragraphs,
        )
        report.sanitizer.update(typo_stats)

    if not options.dry_run:
        _repair_book_links(book, options, report, _p, _check_cancel)

    _check_cancel()
    _p("Şüpheli kelimeler taranıyor (yerel sözlük)", 38)
    detector = get_detector(_dictionary_path(root))
    user_dict = options.user_dict
    if user_dict is None and not options.ignore_user_dict:
        user_dict = load_dictionary_for_book(epub_path)

    # Repair unambiguously joined OCR words before collecting offsets for the
    # spell scan. Only a unique two-word dictionary split is accepted.
    def _boundary_progress(done: int, total: int) -> None:
        ratio = done / total if total else 1.0
        _p(
            f"Kelime sınırları denetleniyor ({done}/{total})",
            round(38 + 7 * ratio),
        )

    boundary_fixes = repair_joined_words(
        book,
        detector.is_valid_word,
        local_fix=detector.suggest_fix,
        boundary_fix=detector.suggest_boundary_fix,
        progress_cb=_boundary_progress,
    )
    if boundary_fixes:
        report.sanitizer["joined_words_fixed"] = boundary_fixes
        _p(f"Birleşik kelime onarımı: {boundary_fixes} kelime", 48)

    def _scan_progress(done: int, total: int) -> None:
        ratio = done / total if total else 1.0
        _p(
            f"Şüpheli kelimeler taranıyor ({done}/{total})",
            round(45 + 13 * ratio),
        )

    suspects, scan_stats = detector.scan_book(
        book,
        scan_mode=options.scan_mode,
        user_dict=user_dict,  # type: ignore[arg-type]
        progress_cb=_scan_progress,
    )
    report.stats.total_words = scan_stats["total_words"]
    report.stats.unique_words = scan_stats["unique_words"]
    report.stats.suspect_count = len(suspects)

    if suspects:
        _p(f"{len(suspects)} şüpheli kelime bulundu", 58)
    else:
        _p("Şüpheli kelime yok", 58)

    # Unique work items = what the model will actually be asked about.
    # Locally decidable fixes (dictionary + OCR confusion model) cost nothing,
    # so they are excluded from the forecast.
    unique_keys = {
        (s.original_word, "*") if is_word_level(s.reason) else (s.original_word, s.context_snippet)
        for s in suspects
        if not (s.reason in LOCAL_REASONS and s.suggested_fix)
    }
    report.stats.unique_suspect_contexts = len(unique_keys)
    report.stats.local_fixes = sum(
        1 for s in suspects if s.reason in LOCAL_REASONS and s.suggested_fix
    )

    proposals: List[FixProposal] = []
    if not options.dry_run and suspects:
        correction_suspects = suspects
        if options.local_only:
            correction_suspects = [
                s for s in suspects
                if s.reason in LOCAL_REASONS and s.suggested_fix
            ]
            skipped = len(suspects) - len(correction_suspects)
            if skipped:
                report.stats.warnings.append(
                    f"Yerel modda {skipped} belirsiz öneri atlandı; LLM kullanılmadı."
                )
        storage = JobStorage(_job_storage_path(epub_path))
        try:
            _check_cancel()
            if options.local_only:
                ai_label = "Yerel sözlük düzeltmeleri uygulanıyor (LLM yok)"
            else:
                ai_label = (
                    "Yapay zeka düzeltmesi başlıyor (Ollama düşünme kapalı)"
                    if config.provider == "ollama"
                    else "Yapay zeka düzeltmesi başlıyor"
                )
            forecast = estimate_cost(
                report.stats.suspect_count,
                report.stats.unique_suspect_contexts,
                config.batch_size,
            )
            if not options.local_only and forecast["batches"]:
                _p(
                    "Planlanan model işi: "
                    f"yaklaşık {int(forecast['batches'])} istek, "
                    f"{int(forecast['tokens_in'] + forecast['tokens_out']):,} token",
                    60,
                )
                limit = int(getattr(config, "cloud_token_limit", 0) or 0)
                estimated_tokens = int(forecast["tokens_in"] + forecast["tokens_out"])
                if config.provider != "ollama" and limit > 0 and estimated_tokens > limit:
                    raise RuntimeError(
                        "Tahmini bulut kullanımı token sınırını aşıyor: "
                        f"{estimated_tokens:,} > {limit:,}. "
                        "Ayarlar bölümünden sınırı artırın veya yerel modeli seçin."
                    )
            _p(ai_label, 62)
            progress_start = 62
            progress_end = 78

            def _progress_cb(done: int, total: int, msg: str) -> None:
                ratio = done / total if total else 1.0
                _p(
                    f"{msg} (paket {done}/{total})",
                    round(progress_start + (progress_end - progress_start) * ratio),
                )

            proposals = asyncio.run(
                collect_proposals(
                    book,
                    compute_file_hash(epub_path),
                    correction_suspects,
                    config,
                    storage,
                    report.stats,
                    user_dict=user_dict,
                    progress_cb=_progress_cb,
                    should_stop=lambda: bool(
                        options.cancel_event is not None and options.cancel_event.is_set()
                    ),
                )
            )
        finally:
            storage.close()

        report.proposals_detail = proposals
        if on_proposals:
            on_proposals(proposals)
        report.proposals = [
            {
                "original": p.original_word,
                "fixed": p.fixed_word,
                "status": p.status,
                "note": p.note,
                "file": p.file_href,
            }
            for p in proposals
            if p.status != "unchanged"
        ]

        # Optional context-rich second pass: re-examine words the first pass
        # left untouched, using a wider window. Opt-in (costs extra tokens).
        if options.second_pass and not options.local_only:
            _check_cancel()
            eligible = select_second_pass_targets(
                suspects, proposals, limit=options.second_pass_limit
            )
            total = len(eligible)
            _p(
                "İkinci geçiş: daha geniş bağlamla yeniden değerlendirme "
                f"({total} kelime)",
                80,
            )
            progress_start = 80
            progress_end = 88
            proposals = asyncio.run(
                second_pass_proposals(
                    book,
                    suspects,
                    proposals,
                    config,
                    report.stats,
                    progress_cb=_progress_cb,
                    radius=options.second_pass_radius,
                    limit=options.second_pass_limit,
                    should_stop=lambda: bool(
                        options.cancel_event is not None and options.cancel_event.is_set()
                    ),
                )
            )
            report.proposals_detail = proposals
            if on_proposals:
                on_proposals(proposals)
            report.proposals = [
                {
                    "original": p.original_word,
                    "fixed": p.fixed_word,
                    "status": p.status,
                    "note": p.note,
                    "file": p.file_href,
                }
                for p in proposals
                if p.status != "unchanged"
            ]

        if options.apply_fixes and not options.dry_run:
            report.applied_fixes = apply_proposals(book, proposals)
        else:
            _p(f"{len(proposals)} düzeltme önerisi hazır — onay bekleniyor", 90)
            report.work_dir = str(work_dir)

    if user_dict is not None and options.user_dict is None:
        try:
            # Keep the historical global blacklist behavior while also making
            # learned fixes portable with the book.
            save_user_dictionary(user_dict)
            save_dictionary_for_book(user_dict, epub_path)
        except OSError:
            pass

    # Chapter restructure happens after text fixes so offsets are already applied
    if options.apply_fixes and not options.dry_run:
        def _structure_progress(message: str) -> None:
            lower = message.lower()
            percent = 82
            if "bölüm" in lower or "kindle" in lower:
                percent = 87
            elif "görsel" in lower or "css" in lower or "manifest" in lower:
                percent = 91
            elif "bağlant" in lower or "dipnot" in lower:
                percent = 93
            _p(message, percent)

        _restructure_book(
            book,
            options,
            on_chapters,
            report,
            _structure_progress,
            _check_cancel,
            detector=detector,
            config=config,
        )

    output_path = options.output_path or _default_output_path(epub_path)

    if options.write_output and options.apply_fixes:
        _check_cancel()
        report.output, report.report_html, report.report_csv = _write_output(
            report,
            options,
            work_dir,
            output_path,
            lambda message: _p(
                message,
                98 if "doğrulan" in message.lower() else 93,
            ),
            backup_source=epub_path,
            progress_cb=lambda done, total: _p(
                "EPUB paketleniyor",
                94 + round(3 * (done / total if total else 1.0)),
            ),
        )

    if not options.keep_workdir and options.apply_fixes:
        shutil.rmtree(work_dir, ignore_errors=True)
        report.work_dir = ""

    report.elapsed_seconds = time.time() - started

    if options.report_path:
        options.report_path.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    _p("Bitti", 100)
    return report


def finish_job(
    report: JobReport,
    selected_ids: Optional[set],
    options: JobOptions,
    root: Path,
    progress: Optional[ProgressFn] = None,
    on_chapters: Optional[Callable[[List[ChapterCandidate]], List[ChapterCandidate]]] = None,
    config: Optional[AppConfig] = None,
    progress_detail: Optional[ProgressDetailFn] = None,
) -> JobReport:
    """Second phase of the preview workflow.

    *selected_ids* contains the ``FixProposal.suspect_id`` values the user
    approved. ``None`` means "everything the pipeline accepted". The work
    directory from phase 1 is reopened, the chosen replacements are written,
    chapters are rebuilt and the EPUB is packaged.
    """
    if not report.work_dir:
        raise ValueError(
            "Bu iş için hazırlık dizini yok. Önce apply_fixes=False ile çalıştırın."
        )

    started = time.time()
    work_dir = Path(report.work_dir)
    last_percent = 0

    def _p(msg: str, percent: Optional[int] = None) -> None:
        nonlocal last_percent
        if percent is not None:
            last_percent = max(last_percent, max(0, min(100, percent)))
        if progress:
            progress(msg, time.time() - started)
        if progress_detail is not None:
            progress_detail(
                msg,
                time.time() - started,
                last_percent,
            )

    def _check_cancel() -> None:
        if options.cancel_event is not None and options.cancel_event.is_set():
            raise JobCancelled("İşlem kullanıcı tarafından durduruldu.")

    detector = get_detector(_dictionary_path(root))

    if selected_ids is None:
        selected = report.proposals_detail
    else:
        selected = [p for p in report.proposals_detail if p.suspect_id in selected_ids]

    _check_cancel()
    _p("Seçilen düzeltmeler uygulanıyor", 10)
    book = load_epub_dir(work_dir)
    if not report.title:
        report.title = getattr(book, "title", "") or Path(report.source).stem
    report.applied_fixes = apply_proposals(book, selected)

    if (
        options.rebuild_chapters
        or options.format_headings
        or options.fix_layout
        or options.fix_links
    ):
        def _structure_progress(message: str) -> None:
            lower = message.lower()
            percent = 40
            if "bölüm" in lower or "kindle" in lower:
                percent = 58
            elif "görsel" in lower or "css" in lower or "manifest" in lower:
                percent = 72
            elif "bağlant" in lower or "dipnot" in lower:
                percent = 78
            _p(message, percent)

        _restructure_book(
            book,
            options,
            on_chapters,
            report,
            _structure_progress,
            _check_cancel,
            detector=detector,
            config=config,
        )

    output_path = (
        options.output_path or _default_output_path(Path(report.source))
    )

    if options.write_output:
        _check_cancel()
        report.output, report.report_html, report.report_csv = _write_output(
            report,
            options,
            work_dir,
            output_path,
            lambda message: _p(
                message,
                98 if "doğrulan" in message.lower() else 93,
            ),
            backup_source=Path(report.source),
            progress_cb=lambda done, total: _p(
                "EPUB paketleniyor",
                94 + round(3 * (done / total if total else 1.0)),
            ),
        )

    _p("Öneriler uygulandı", 98)

    if not options.keep_workdir:
        shutil.rmtree(work_dir, ignore_errors=True)
        report.work_dir = ""

    report.elapsed_seconds = time.time() - started

    if options.report_path:
        options.report_path.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    _p("Bitti", 100)
    return report
