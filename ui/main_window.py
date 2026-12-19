"""Desktop UI (Windows + macOS).

Design notes:
* Every long job runs in a QThread; the window never freezes.
* The GUI calls the same `core.pipeline.run_job` the CLI uses, so behaviour is
  identical whether the user prefers buttons or a terminal.
* Chapter confirmation happens *before* the job starts, so no modal dialog is
  ever opened from a worker thread.
* Language is deliberately calm: the user is never told they "failed", only
  what happened and what to check next.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QSize, QThread, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QFontDatabase, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QFrame,
    QScrollArea,
    QStackedWidget,
    QWizard,
    QVBoxLayout,
    QWidget,
)

from core.book_inspector import BookInspection, inspect_epub_fast
from core.chapter_engine import detect_chapters
from core.chapter_engine import chapter_word_counts
from core.chapter_engine import remap_selection
from core.corrector import SECOND_PASS_LEVELS
from core.epub_io import load_epub_dir, unpack_epub
from core.models import AppConfig, ChapterCandidate
from core.pipeline import JobOptions, JobReport, estimate_cost, finish_job, run_job
from core.review import group_proposals_by_chapter
from core.backup import last_record, undo_last
from core.quality import inspect_epub
from core.resume import clear_pending_preview, load_pending_preview, save_pending_preview
from core.batch import find_epubs
from core.heading_fix import fix_heading_text
from core.spell_detector import get_detector, preload_detector
from core.user_dictionary import (
    load_dictionary_for_book,
    save_dictionary_for_book,
)
from core.word_boundaries import repair_joined_words
from ui.chapter_dialog import ChapterPreviewDialog
from ui.config_store import load_config, save_config
from ui.dictionary_dialog import DictionaryDialog
from ui.diff_dialog import DiffDialog
from ui.epub_preview_dialog import EpubPreviewDialog
from ui.history_dialog import HistoryDialog
from ui.online_metadata_dialog import OnlineMetadataDialog
from ui.ollama_wizard import OllamaWizard
from ui.ollama_guide_dialog import OllamaGuideDialog
from ui.proposals_dialog import ProposalsDialog
from ui.profile_store import (
    BUILTIN_PROFILES,
    all_profiles,
    delete_profile,
    load_profiles,
    save_profile,
)
from ui.quality_dialog import QualityDialog
from ui.settings_dialog import SettingsDialog
from ui.icons import svg_icon, svg_pixmap
from ui.widgets import (
    BookHealthCard,
    CommandPaletteDialog,
    CoverPreviewWidget,
    KpiTile,
    PresetTile,
)
from ui.theme import ACCENT, DANGER, SUCCESS, WARNING
from ui.theme import (
    MODE_DARK,
    MODE_LIGHT,
    THEME_LABELS,
    THEME_MODES,
    apply_theme,
    get_theme_mode,
    get_font_scale,
    is_dark_mode,
    set_theme_mode,
    set_font_scale,
    repolish,
)

APP_ROOT = Path(__file__).resolve().parent.parent

MODE_LABELS = [
    ("Ekonomik — hızlı ve ucuz", "economic"),
    ("Derin — anlamlı yanlışlar da denetlenir", "deep"),
]


def reveal_in_file_manager(path: Path) -> None:
    """Opens the OS file manager with *path* selected (best effort)."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
        elif sys.platform.startswith("win"):
            subprocess.Popen(["explorer", f"/select,{path}"])
        else:
            subprocess.Popen(["xdg-open", str(path.parent)])
    except OSError:
        pass


@dataclass
class _PreviewResult:
    candidates: List[ChapterCandidate]


class PreviewThread(QThread):
    progress = Signal(str, float, int)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, epub_path: Path) -> None:
        super().__init__()
        self.epub_path = epub_path

    def run(self) -> None:
        tmp = self.epub_path.parent / f".preview_{self.epub_path.stem}"
        started = time.monotonic()

        def report_progress(message: str, percent: int) -> None:
            # Chapter discovery is the first part of the combined scan flow.
            # Reserve the first quarter of the progress range for it so the
            # following word scan can continue from the same progress bar.
            combined_percent = round(max(0, min(100, percent)) * 0.25)
            self.progress.emit(message, time.monotonic() - started, combined_percent)

        try:
            report_progress("EPUB açılıyor", 5)
            if tmp.exists():
                shutil.rmtree(tmp)
            book = unpack_epub(self.epub_path, tmp)
            report_progress("Metin ve kelime sınırları denetleniyor", 12)
            detector = get_detector(APP_ROOT / "assets" / "dictionaries" / "tr_TR")
            # Apply the same deterministic boundary pass used by the real
            # pipeline to the temporary preview copy. This catches both
            # ``DuygusalSorununu`` and split OCR such as ``Yu kan``.
            repair_joined_words(
                book,
                detector.is_valid_word,
                local_fix=detector.suggest_fix,
                boundary_fix=detector.suggest_boundary_fix,
                apply_local_splits=True,
                progress_cb=lambda done, total: report_progress(
                    f"Metin ve kelime sınırları denetleniyor ({done}/{total})",
                    round(12 + 33 * (done / total if total else 1.0)),
                ),
            )
            report_progress("Bölüm başlıkları algılanıyor", 55)
            candidates = [c for c in detect_chapters(book) if c.level <= 2]
            if candidates:
                # The preview uses the same local heading correction as the
                # real pipeline.  Work only on the temporary unpacked copy so
                # the source EPUB is never changed by this button.
                fix_heading_text(
                    book,
                    candidates=candidates,
                    detector=detector,
                    write=True,
                )
                report_progress("Başlık düzeltmeleri uygulanıyor", 82)
                # A correction can change the visible title, so refresh the
                # candidates before displaying them and before the selection
                # is carried into the actual job.
                candidates = [c for c in detect_chapters(book) if c.level <= 2]
            report_progress("Bölüm kelime sayıları hesaplanıyor", 88)
            counts = chapter_word_counts(
                book,
                candidates,
                progress_cb=lambda done, total: report_progress(
                    f"Bölüm kelime sayıları hesaplanıyor ({done}/{total})",
                    round(88 + 9 * (done / total if total else 1.0)),
                ),
            )
            for c in candidates:
                c.word_count = counts.get(c.id, 0)
            report_progress("Bölüm önizlemesi hazır", 100)
            self.done.emit(_PreviewResult(candidates))
        except Exception as exc:  # noqa: BLE001 - surface any failure to the UI
            self.failed.emit(str(exc))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ConnectionThread(QThread):
    done = Signal(bool, str)

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config

    def run(self) -> None:
        import asyncio

        from core.llm_adapter import LLMAdapter

        try:
            ok, message = asyncio.run(LLMAdapter(self.config).test_connection())
        except Exception as exc:  # noqa: BLE001
            ok, message = False, str(exc)
        self.done.emit(ok, message)


class JobThread(QThread):
    progress = Signal(str, float, int)
    done = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        epub_path: Path,
        config: AppConfig,
        options: JobOptions,
        chosen: Optional[List[ChapterCandidate]],
        preview_candidates: Optional[List[ChapterCandidate]] = None,
    ) -> None:
        super().__init__()
        self.epub_path = epub_path
        self.config = config
        self.options = options
        self.chosen = chosen
        self.preview_candidates = preview_candidates

    def run(self) -> None:
        try:
            def on_chapters(cands: List[ChapterCandidate]) -> List[ChapterCandidate]:
                if self.chosen is None:
                    return cands
                # Titles may have changed between the preview and the actual
                # run (OCR fixes). remap_selection matches by file + title and
                # falls back to position, so the user's choice survives.
                picked = remap_selection(self.chosen, cands, self.preview_candidates)
                picked_ids = {c.id for c in picked}
                for c in cands:
                    c.selected = c.id in picked_ids
                return [c for c in cands if c.selected]

            report = run_job(
                self.epub_path,
                self.config,
                self.options,
                APP_ROOT,
                progress_detail=lambda msg, sec, percent: self.progress.emit(msg, sec, percent),
                on_chapters=on_chapters,
            )
            self.done.emit(report)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class FinishThread(QThread):
    """Second phase of the preview workflow: write what the user approved."""

    progress = Signal(str, float, int)
    done = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        report: JobReport,
        selected_ids: set,
        options: JobOptions,
        chosen: Optional[List[ChapterCandidate]],
        config: Optional[AppConfig] = None,
        preview_candidates: Optional[List[ChapterCandidate]] = None,
    ) -> None:
        super().__init__()
        self.report = report
        self.selected_ids = selected_ids
        self.options = options
        self.chosen = chosen
        self.config = config
        self.preview_candidates = preview_candidates

    def run(self) -> None:
        try:
            def on_chapters(cands: List[ChapterCandidate]) -> List[ChapterCandidate]:
                if self.chosen is None:
                    return cands
                # Titles may have changed between the preview and the actual
                # run (OCR fixes). remap_selection matches by file + title and
                # falls back to position, so the user's choice survives.
                picked = remap_selection(self.chosen, cands, self.preview_candidates)
                picked_ids = {c.id for c in picked}
                for c in cands:
                    c.selected = c.id in picked_ids
                return [c for c in cands if c.selected]

            report = finish_job(
                self.report,
                self.selected_ids,
                self.options,
                APP_ROOT,
                progress_detail=lambda msg, sec, percent: self.progress.emit(msg, sec, percent),
                on_chapters=on_chapters,
                config=self.config,
            )
            self.done.emit(report)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class PreloadThread(QThread):
    done = Signal(bool, str)

    def run(self) -> None:
        try:
            preload_detector(APP_ROOT / "assets" / "dictionaries" / "tr_TR")
            self.done.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.done.emit(False, str(exc))


class InspectThread(QThread):
    done = Signal(object)

    def __init__(self, epub_path: Path) -> None:
        super().__init__()
        self.epub_path = epub_path

    def run(self) -> None:
        info = inspect_epub_fast(self.epub_path)
        self.done.emit(info)


class MainWindow(QMainWindow):
    def __init__(self, app=None) -> None:
        super().__init__()
        self._app = app
        self.setWindowTitle("Kitap Düzeltici")
        self.resize(1160, 790)
        self.setMinimumSize(940, 640)
        self.setAcceptDrops(True)
        self.config = load_config()
        set_theme_mode(self.config.theme)
        set_font_scale(self.config.font_scale)
        self.epub_path: Optional[Path] = None
        self._book_inspection: Optional[BookInspection] = None
        self._inspect_thread: Optional[InspectThread] = None
        self.chosen_chapters: Optional[List[ChapterCandidate]] = None
        self._preview_candidates: Optional[List[ChapterCandidate]] = None
        self._thread: Optional[QThread] = None
        self._awaiting_preview = False
        self._job_options: Optional[JobOptions] = None
        self._pending_finish_report: Optional[JobReport] = None
        self._batch_paths: List[Path] = []
        self._batch_queue: List[Path] = []
        self._batch_active = False
        self._batch_preview = True
        self._batch_reports: List[JobReport] = []
        self._batch_id = ""
        self._batch_errors: List[tuple] = []
        self._batch_dry_run = False
        self._finish_quiet = False
        self._last_output: Optional[Path] = None
        self._cancel_event: Optional[threading.Event] = None
        self._pending_resume = None
        self._drag_active = False
        self._continue_after_chapter_preview = False
        self._chapter_scan_active = False
        self._progress_offset = 0
        self._progress_span = 100
        self._progress_last_percent = 0
        self._progress_last_elapsed = 0.0
        self._build()
        self._prepare_pending_resume()
        self._start_preload()

    # ---------- UI ----------
    @staticmethod
    def _shortcut(keys: str) -> QKeySequence:
        """Use Command on macOS and Control elsewhere for custom actions."""
        modifier = "Meta" if sys.platform == "darwin" else "Ctrl"
        return QKeySequence(f"{modifier}+{keys}")

    def _build(self) -> None:
        shell = QWidget()
        shell_layout = QHBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        # ==============================================================
        # LEFT SIDEBAR (Linear / Craft Studio navigation)
        # ==============================================================
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(234)
        sb = QVBoxLayout(sidebar)
        sb.setContentsMargins(14, 18, 14, 14)
        sb.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        self._brand_icon = QLabel()
        self._brand_icon.setFixedSize(32, 32)
        self._brand_icon.setAlignment(Qt.AlignCenter)
        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(1)
        b_title = QLabel("Kitap Düzeltici")
        b_title.setObjectName("brand_title")
        b_sub = QLabel("OCR STÜDYOSU")
        b_sub.setObjectName("brand_sub")
        brand_text.addWidget(b_title)
        brand_text.addWidget(b_sub)
        brand_row.addWidget(self._brand_icon)
        brand_row.addLayout(brand_text, 1)
        sb.addLayout(brand_row)
        sb.addSpacing(12)

        sec_work = QLabel("ÇALIŞMA ALANI")
        sec_work.setObjectName("sidebar_section")
        sb.addWidget(sec_work)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: list[tuple[QPushButton, str]] = []
        for idx, (icon_name, label) in enumerate(
            (
                ("studio", "Stüdyo"),
                ("sliders", "Modüller && Ayarlar"),
                ("activity", "Sonuçlar && Günlük"),
            )
        ):
            btn = QPushButton(f"  {label}")
            btn.setObjectName("nav_btn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setIconSize(QSize(16, 16))
            if idx == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda _c=False, i=idx: self._switch_page(i))
            self._nav_group.addButton(btn, idx)
            self._nav_buttons.append((btn, icon_name))
            sb.addWidget(btn)

        sb.addSpacing(10)
        sec_tools = QLabel("ARAÇLAR")
        sec_tools.setObjectName("sidebar_section")
        sb.addWidget(sec_tools)

        self._sidebar_tools: list[tuple[QPushButton, str]] = []
        for icon_name, label, slot in (
            ("book", "Kişisel sözlük", self.open_dictionary),
            ("globe", "İnternetten metadata", self.open_online_metadata),
            ("history", "İşlem geçmişi", self.open_history),
            ("cpu", "Ollama sihirbazı", self.open_ollama_wizard),
            ("zap", "Bağlantıyı dene", self.test_connection),
            ("settings", "Sağlayıcı ayarları", self.open_settings),
        ):
            tbtn = QPushButton(f"  {label}")
            tbtn.setObjectName("sidebar_tool")
            tbtn.setCursor(Qt.PointingHandCursor)
            tbtn.setIconSize(QSize(15, 15))
            tbtn.clicked.connect(slot)
            self._sidebar_tools.append((tbtn, icon_name))
            sb.addWidget(tbtn)

        sb.addStretch(1)

        self.engine_badge = QPushButton()
        self.engine_badge.setObjectName("engine_badge")
        self.engine_badge.setCursor(Qt.PointingHandCursor)
        self.engine_badge.setToolTip("Etkin düzeltme motoru — değiştirmek için tıklayın.")
        self.engine_badge.clicked.connect(self.open_settings)
        sb.addWidget(self.engine_badge)

        footer_row = QHBoxLayout()
        footer_row.setSpacing(6)
        self.btn_palette = QPushButton("  ⌘K")
        self.btn_palette.setObjectName("secondary")
        self.btn_palette.setCursor(Qt.PointingHandCursor)
        self.btn_palette.setToolTip("Hızlı komut paleti (Cmd/Ctrl+K)")
        self.btn_palette.clicked.connect(self.open_command_palette)
        self.btn_theme_toggle = QPushButton()
        self.btn_theme_toggle.setObjectName("secondary")
        self.btn_theme_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_theme_toggle.setFixedWidth(40)
        self.btn_theme_toggle.setToolTip("Açık / Koyu temayı değiştir")
        self.btn_theme_toggle.clicked.connect(self._toggle_light_dark)
        footer_row.addWidget(self.btn_palette, 1)
        footer_row.addWidget(self.btn_theme_toggle)
        sb.addLayout(footer_row)

        shell_layout.addWidget(sidebar)

        # ==============================================================
        # RIGHT WORKSPACE
        # ==============================================================
        workspace = QWidget()
        ws = QVBoxLayout(workspace)
        ws.setContentsMargins(24, 18, 24, 16)
        ws.setSpacing(14)

        # ---- top workspace header + workflow step indicator ----
        header_row = QHBoxLayout()
        header_row.setSpacing(14)
        header_text = QVBoxLayout()
        header_text.setContentsMargins(0, 0, 0, 0)
        header_text.setSpacing(2)
        self.page_title = QLabel("Kitap Stüdyosu")
        self.page_title.setObjectName("hero_title")
        self.page_subtitle = QLabel(
            "EPUB dosyanızı sürükleyin; anında sağlık analizi alın ve OCR hatalarını güvenle temizleyin."
        )
        self.page_subtitle.setObjectName("subtitle")
        header_text.addWidget(self.page_title)
        header_text.addWidget(self.page_subtitle)
        header_row.addLayout(header_text, 1)

        workflow_pill = QFrame()
        workflow_pill.setObjectName("workflow_pill")
        workflow = QHBoxLayout(workflow_pill)
        workflow.setContentsMargins(2, 2, 2, 2)
        workflow.setSpacing(4)
        self.workflow_labels = {}
        for key, text in (("file", "1  Kitap"), ("scan", "2  Tara"), ("save", "3  Kaydet")):
            label = QLabel(text)
            label.setObjectName("workflow_step")
            label.setAlignment(Qt.AlignCenter)
            label.setProperty("state", "active" if key == "file" else "idle")
            self.workflow_labels[key] = label
            workflow.addWidget(label)
        header_row.addWidget(workflow_pill, 0, Qt.AlignVCenter)
        ws.addLayout(header_row)

        # ---- stacked pages ----
        self.pages = QStackedWidget()
        ws.addWidget(self.pages, 1)

        # --------------------------------------------------------------
        # PAGE 0: STUDIO BENTO DASHBOARD
        # --------------------------------------------------------------
        studio_page = QWidget()
        st = QVBoxLayout(studio_page)
        st.setContentsMargins(0, 0, 0, 0)
        st.setSpacing(14)

        top_bento = QHBoxLayout()
        top_bento.setSpacing(14)

        # Left Bento Card: Book Showcase & Interactive Drop Zone
        self.file_card = QFrame()
        self.file_card.setObjectName("drop_card")
        fc_outer = QHBoxLayout(self.file_card)
        fc_outer.setContentsMargins(20, 18, 20, 18)
        fc_outer.setSpacing(18)

        self.cover_preview = CoverPreviewWidget()
        fc_outer.addWidget(self.cover_preview, 0, Qt.AlignVCenter)

        fc_right = QVBoxLayout()
        fc_right.setSpacing(6)
        self.book_title_lbl = QLabel("Bir EPUB seçin veya buraya sürükleyin")
        self.book_title_lbl.setObjectName("book_title")
        self.book_title_lbl.setWordWrap(True)
        fc_right.addWidget(self.book_title_lbl)

        self.book_author_lbl = QLabel(
            "ABBYY FineReader çıktısı Türkçe kitapları CSS, görsel ve bölümleri koruyarak temizler."
        )
        self.book_author_lbl.setObjectName("subtitle")
        self.book_author_lbl.setWordWrap(True)
        fc_right.addWidget(self.book_author_lbl)

        # Keep path_edit (compact read-only) for compatibility & drag highlight
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Henüz dosya seçilmedi…")
        self.path_edit.setReadOnly(True)
        self.path_edit.setVisible(False)
        fc_right.addWidget(self.path_edit)

        self.file_hint = QLabel("Sürükle-bırak desteklenir · Tek kitap veya klasör")
        self.file_hint.setObjectName("hint")
        self.file_hint.setWordWrap(True)
        fc_right.addWidget(self.file_hint)

        file_btn_row = QHBoxLayout()
        file_btn_row.setSpacing(8)
        self.btn_browse = QPushButton("  EPUB Seç…")
        self.btn_browse.setObjectName("secondary")
        self.btn_browse.setCursor(Qt.PointingHandCursor)
        self.btn_browse.clicked.connect(self.choose_file)
        self.btn_folder = QPushButton("  Klasör…")
        self.btn_folder.setObjectName("secondary")
        self.btn_folder.setCursor(Qt.PointingHandCursor)
        self.btn_folder.setToolTip("Klasördeki tüm EPUB'ları sırayla işler.")
        self.btn_folder.clicked.connect(self.choose_folder)
        self.btn_read = QPushButton("  Oku")
        self.btn_read.setObjectName("secondary")
        self.btn_read.setCursor(Qt.PointingHandCursor)
        self.btn_read.setToolTip("Kitabı uygulama içinde aç ve göz at.")
        self.btn_read.setEnabled(False)
        self.btn_read.clicked.connect(self.open_preview)
        file_btn_row.addWidget(self.btn_browse)
        file_btn_row.addWidget(self.btn_folder)
        file_btn_row.addWidget(self.btn_read)
        file_btn_row.addStretch(1)
        fc_right.addLayout(file_btn_row)

        self.btn_resume = QPushButton("Bekleyen önizlemeyi sürdür")
        self.btn_resume.setObjectName("secondary")
        self.btn_resume.setVisible(False)
        self.btn_resume.clicked.connect(self._resume_pending_preview)
        fc_right.addWidget(self.btn_resume)

        fc_outer.addLayout(fc_right, 1)
        top_bento.addWidget(self.file_card, 6)

        # Right Bento Card: Live OCR Health Gauge
        self.health_card = BookHealthCard()
        top_bento.addWidget(self.health_card, 4)
        st.addLayout(top_bento)

        # Middle Bento Section: Quick Preset Cards (2x2)
        presets_header = QHBoxLayout()
        presets_title = QLabel("Hızlı düzeltme modu")
        presets_title.setObjectName("section_label")
        presets_more = QPushButton("Tüm modülleri özelleştir →")
        presets_more.setObjectName("ghost")
        presets_more.setCursor(Qt.PointingHandCursor)
        presets_more.clicked.connect(lambda: self._switch_page(1))
        presets_header.addWidget(presets_title)
        presets_header.addStretch(1)
        presets_header.addWidget(presets_more)
        st.addLayout(presets_header)

        preset_grid = QGridLayout()
        preset_grid.setSpacing(12)
        self._preset_tiles: dict[str, PresetTile] = {}
        preset_specs = [
            (
                "Hızlı ücretsiz",
                "zap",
                "Hızlı ücretsiz",
                "Ekonomik tarama · yüksek hızda yerel model",
                "HIZLI",
            ),
            (
                "Dengeli",
                "sparkles",
                "Dengeli",
                "Bağlam denetimi + başlık ve dipnot onarımı",
                "ÖNERİLEN",
            ),
            (
                "En isabetli",
                "target",
                "En isabetli",
                "Derin tarama + ikinci geçiş + başlık yapay zekâ",
                "KALİTE",
            ),
            (
                "__local_only__",
                "shield",
                "Yalnızca sözlük",
                "0 LLM çağrısı · saniyeler içinde kesin yerel onarım",
                "ANLIK",
            ),
        ]
        for idx, (pkey, icon_n, title_t, sub_t, badge_t) in enumerate(preset_specs):
            tile = PresetTile(pkey, icon_n, title_t, sub_t, badge=badge_t)
            tile.clicked.connect(lambda k=pkey: self._apply_quick_preset(k))
            self._preset_tiles[pkey] = tile
            preset_grid.addWidget(tile, idx // 2, idx % 2)
        st.addLayout(preset_grid)

        self.batch_preview = QCheckBox("Toplu işlemde her kitap için onay penceresini göster")
        self.batch_preview.setChecked(True)
        self.batch_preview.setToolTip(
            "Toplu işlemde her kitap için düzeltmeleri onay penceresinde gösterir. "
            "Kapatırsanız tüm öneriler otomatik uygulanır."
        )
        self.batch_preview.setVisible(False)
        st.addWidget(self.batch_preview)

        st.addStretch(1)
        self.pages.addWidget(studio_page)

        # --------------------------------------------------------------
        # PAGE 1: MODULES & FINE-GRAINED SETTINGS
        # --------------------------------------------------------------
        opts_scroll = QScrollArea()
        opts_scroll.setObjectName("main_scroll")
        opts_scroll.setWidgetResizable(True)
        opts_scroll.setFrameShape(QFrame.NoFrame)
        opts_container = QWidget()
        oc = QVBoxLayout(opts_container)
        oc.setContentsMargins(0, 0, 4, 0)
        oc.setSpacing(14)

        def make_card(title_text: str):
            card = QFrame()
            card.setObjectName("card")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(18, 15, 18, 15)
            card_layout.setSpacing(10)
            card_title = QLabel(title_text)
            card_title.setObjectName("card_title")
            card_layout.addWidget(card_title)
            content = QVBoxLayout()
            content.setContentsMargins(0, 0, 0, 0)
            content.setSpacing(8)
            card_layout.addLayout(content)
            return card, content

        scan_card, scan_layout = make_card("Tarama, ikinci geçiş ve profiller")
        mode_row = QHBoxLayout()
        mode_row.setSpacing(10)
        mode_row.addWidget(QLabel("Tarama:"))
        self.mode_combo = QComboBox()
        for label, value in MODE_LABELS:
            self.mode_combo.addItem(label, value)
        index = self.mode_combo.findData(self.config.scan_mode)
        self.mode_combo.setCurrentIndex(max(0, index))
        self.mode_combo.setToolTip(
            "Ekonomik: sadece sözlükte olmayan kelimeler (hızlı, ucuz)\n"
            "Derin: r/ı ↔ n/m gibi anlamlı ama yanlış kelimeleri de denetler"
        )
        self.mode_combo.currentIndexChanged.connect(self._update_mode_hint)

        self.chapters_combo = QComboBox()
        self.chapters_combo.addItems(["Bölümleme: otomatik", "Bölümleme: kapalı"])
        self.chapters_combo.setCurrentIndex(0 if self.config.rebuild_chapters else 1)
        self.chapters_combo.setToolTip(
            "Otomatik: başlıkları bulur ve Kindle'ın 'bölümde kalan süre' "
            "göstergesi için içindekiler tablosunu yeniden kurar."
        )
        mode_row.addWidget(self.mode_combo, 2)
        mode_row.addWidget(self.chapters_combo, 1)
        scan_layout.addLayout(mode_row)

        self.mode_hint = QLabel()
        self.mode_hint.setObjectName("hint")
        self.mode_hint.setWordWrap(True)
        scan_layout.addWidget(self.mode_hint)

        second_row = QHBoxLayout()
        second_row.setSpacing(10)
        second_row.addWidget(QLabel("İkinci geçiş:"))
        self.second_pass_combo = QComboBox()
        for level_index, (level_label, level_radius, level_limit) in enumerate(SECOND_PASS_LEVELS):
            if level_index == 0:
                text = "Kapalı (ek istek yok)"
            else:
                text = f"{level_label} — {level_radius} kelime bağlam, en fazla {level_limit} kelime"
            self.second_pass_combo.addItem(text, level_index)
        self.second_pass_combo.setCurrentIndex(0)
        self.second_pass_combo.currentIndexChanged.connect(self._update_second_pass_hint)
        second_row.addWidget(self.second_pass_combo, 1)
        scan_layout.addLayout(second_row)

        self.second_pass_hint = QLabel()
        self.second_pass_hint.setObjectName("hint")
        self.second_pass_hint.setWordWrap(True)
        scan_layout.addWidget(self.second_pass_hint)

        profile_row = QHBoxLayout()
        profile_row.setSpacing(8)
        profile_row.addWidget(QLabel("Profil:"))
        self.profile_combo = QComboBox()
        self.profile_combo.addItem("Genel", "")
        custom_names = [name for name in sorted(load_profiles()) if name not in BUILTIN_PROFILES]
        for name in list(BUILTIN_PROFILES) + custom_names:
            self.profile_combo.addItem(name, name)
        self.profile_combo.currentIndexChanged.connect(self._profile_selected)
        profile_row.addWidget(self.profile_combo, 1)
        profile_save = QPushButton("Profili kaydet")
        profile_save.setObjectName("secondary")
        profile_save.clicked.connect(self._save_profile)
        profile_delete = QPushButton("Sil")
        profile_delete.setObjectName("ghost")
        profile_delete.clicked.connect(self._delete_profile)
        profile_row.addWidget(profile_save)
        profile_row.addWidget(profile_delete)
        scan_layout.addLayout(profile_row)
        oc.addWidget(scan_card)

        modules_card, modules_layout = make_card("Onarım ve tipografi modülleri")

        def option_toggle(text: str) -> QPushButton:
            button = QPushButton(text)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setObjectName("option_toggle")
            return button

        self.fix_metadata = option_toggle("Metadata tamamla (başlık, yazar, dil, kapak)")
        self.fix_metadata.setChecked(True)
        self.format_headings = option_toggle("Başlıkları algıla ve kalınlaştır")
        self.format_headings.setChecked(self.config.format_headings)
        self.heading_llm = option_toggle("Başlıklarda yapay zeka onarımı")
        self.heading_llm.setChecked(self.config.heading_llm)
        self.heading_llm.setEnabled(self.format_headings.isChecked())
        self.format_headings.toggled.connect(
            lambda checked: self.heading_llm.setEnabled(
                checked and not self.local_only.isChecked()
            )
        )
        self.fix_layout = option_toggle("Görselleri ve düzeni koru")
        self.fix_layout.setChecked(self.config.fix_layout)
        self.fix_links = option_toggle("Dipnot ve iç bağlantıları onar")
        self.fix_links.setChecked(self.config.fix_links)
        self.fix_typography = option_toggle("Türkçe tipografi (akıllı tırnak, noktalama, tire)")
        self.fix_typography.setChecked(self.config.fix_typography)
        self.fix_typography.setToolTip(
            "Noktalama öncesi fazla boşlukları temizler, düz tırnakları dengeli "
            "“…” tırnaklarına ve üç noktayı (…) karakterine çevirir (0 token)."
        )
        self.merge_broken_paragraphs = option_toggle("Kırık OCR paragraflarını birleştir")
        self.merge_broken_paragraphs.setChecked(self.config.merge_broken_paragraphs)
        self.merge_broken_paragraphs.setToolTip(
            "Sayfa sonunda cümle bitmeden bölünen bitişik paragrafları güvenle birleştirir (0 token)."
        )
        self.convert_epub3 = option_toggle("EPUB 3'e dönüştür (deneysel)")
        self.local_only = option_toggle("Yalnızca sözlükle düzelt (LLM yok)")
        self.local_only.toggled.connect(self._local_only_changed)

        advanced_grid = QGridLayout()
        advanced_grid.setHorizontalSpacing(14)
        advanced_grid.setVerticalSpacing(9)
        advanced_grid.setColumnStretch(0, 1)
        advanced_grid.setColumnStretch(1, 1)
        advanced_grid.addWidget(self.fix_metadata, 0, 0)
        advanced_grid.addWidget(self.format_headings, 0, 1)
        advanced_grid.addWidget(self.heading_llm, 1, 0)
        advanced_grid.addWidget(self.fix_layout, 1, 1)
        advanced_grid.addWidget(self.fix_links, 2, 0)
        advanced_grid.addWidget(self.fix_typography, 2, 1)
        advanced_grid.addWidget(self.merge_broken_paragraphs, 3, 0)
        advanced_grid.addWidget(self.convert_epub3, 3, 1)
        advanced_grid.addWidget(self.local_only, 4, 0, 1, 2)
        modules_layout.addLayout(advanced_grid)
        oc.addWidget(modules_card)
        oc.addStretch(1)
        opts_scroll.setWidget(opts_container)
        self.pages.addWidget(opts_scroll)

        # --------------------------------------------------------------
        # PAGE 2: RESULTS BENTO KPI & LIVE LOG
        # --------------------------------------------------------------
        results_page = QWidget()
        rp = QVBoxLayout(results_page)
        rp.setContentsMargins(0, 0, 0, 0)
        rp.setSpacing(14)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        self.kpi_words = KpiTile("Taranan Kelime", ACCENT)
        self.kpi_local = KpiTile("Yerel (0 Token)", SUCCESS)
        self.kpi_llm = KpiTile("Model & Önbellek", "#8B5CF6")
        self.kpi_time = KpiTile("Süre & Bölüm", WARNING)
        for tile in (self.kpi_words, self.kpi_local, self.kpi_llm, self.kpi_time):
            kpi_row.addWidget(tile, 1)
        rp.addLayout(kpi_row)

        post_bar = QHBoxLayout()
        post_bar.setSpacing(8)
        for icon_n, lbl, slot in (
            ("book_open", "EPUB önizle", self.open_preview),
            ("diff", "Fark görünümü", self.open_diff),
            ("shield", "Kalite raporu", self.open_quality_report),
            ("folder", "Klasörde göster", self.reveal_output),
            ("undo", "Son işlemi geri al", self.undo_last),
        ):
            b = QPushButton(f"  {lbl}")
            b.setObjectName("secondary")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(slot)
            self._sidebar_tools.append((b, icon_n))
            post_bar.addWidget(b)
        post_bar.addStretch(1)
        rp.addLayout(post_bar)

        log_header = QHBoxLayout()
        log_title = QLabel("İşlem günlüğü")
        log_title.setObjectName("section_label")
        clear_log_btn = QPushButton("Temizle")
        clear_log_btn.setObjectName("ghost")
        clear_log_btn.clicked.connect(lambda: self.log.clear())
        log_header.addWidget(log_title)
        log_header.addStretch(1)
        log_header.addWidget(clear_log_btn)
        rp.addLayout(log_header)

        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        rp.addWidget(self.log, 1)
        self.pages.addWidget(results_page)

        # ==============================================================
        # PERSISTENT BOTTOM ACTION DOCK (always reachable on every tab)
        # ==============================================================
        dock = QFrame()
        dock.setObjectName("action_dock")
        dock_layout = QVBoxLayout(dock)
        dock_layout.setContentsMargins(16, 12, 16, 12)
        dock_layout.setSpacing(8)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(7)
        self.progress.setAccessibleName("İşlem ilerlemesi")
        self.progress.setVisible(False)
        dock_layout.addWidget(self.progress)

        self.progress_label = QLabel()
        self.progress_label.setObjectName("hint")
        self.progress_label.setVisible(False)
        dock_layout.addWidget(self.progress_label)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self.status_dot = QLabel("●")
        self.status_dot.setObjectName("status_dot")
        self.status_dot.setStyleSheet(f"color: {SUCCESS};")
        self.status = QLabel("Hazır")
        self.status.setObjectName("status")
        action_row.addWidget(self.status_dot)
        action_row.addWidget(self.status, 1)

        self.btn_stop = QPushButton("Durdur")
        self.btn_stop.setToolTip("Çalışan işlemi durdurur; kitap değiştirilmeden kalır.")
        self.btn_stop.setVisible(False)
        self.btn_stop.clicked.connect(self._stop_job)
        action_row.addWidget(self.btn_stop)

        # Hidden legacy widgets kept for handler compatibility
        self.btn_preview = QPushButton("Bölümleri önizle")
        self.btn_preview.setEnabled(False)
        self.btn_preview.clicked.connect(self.preview_chapters)
        self.btn_preview.setVisible(False)
        self.btn_undo = QPushButton("Geri al")
        self.btn_undo.setVisible(False)
        self.btn_undo.clicked.connect(self.undo_last)
        self.btn_undo.setEnabled(last_record() is not None)

        self.btn_scan = QPushButton("  Tara (bölümler dahil)")
        self.btn_scan.setObjectName("secondary")
        self.btn_scan.setCursor(Qt.PointingHandCursor)
        self.btn_scan.setEnabled(False)
        self.btn_scan.setToolTip(
            "Bölüm başlıklarını ve şüpheli kelimeleri birlikte tarar; "
            "sonuçları kitaba yazmaz."
        )
        self.btn_scan.clicked.connect(lambda: self.start_job(dry_run=True))

        self.btn_run = QPushButton("  Düzelt ve kaydet")
        self.btn_run.setObjectName("primary")
        self.btn_run.setCursor(Qt.PointingHandCursor)
        self.btn_run.setEnabled(False)
        self.btn_run.setDefault(True)
        self.btn_run.clicked.connect(lambda: self.start_job(dry_run=False))

        action_row.addWidget(self.btn_scan)
        action_row.addWidget(self.btn_run)
        dock_layout.addLayout(action_row)
        ws.addWidget(dock)

        shell_layout.addWidget(workspace, 1)
        self.setCentralWidget(shell)

        self._build_menus()
        self._update_mode_hint()
        self._update_second_pass_hint()
        self._update_engine_badge()
        self._refresh_icons()
        self._set_workflow_step("file")

    def _switch_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        btn = self._nav_group.button(index)
        if btn is not None:
            btn.setChecked(True)
        titles = [
            (
                "Kitap Stüdyosu",
                "EPUB dosyanızı sürükleyin; anında sağlık analizi alın ve OCR hatalarını güvenle temizleyin.",
            ),
            (
                "Modüller & Ayarlar",
                "Tarama derinliğini, ikinci geçişi, Türkçe tipografiyi ve yapısal onarım adımlarını özelleştirin.",
            ),
            (
                "Sonuçlar & Günlük",
                "Tarama istatistiklerini, fark görünümünü, kalite raporunu ve canlı işlem günlüğünü inceleyin.",
            ),
        ]
        if 0 <= index < len(titles):
            self.page_title.setText(titles[index][0])
            self.page_subtitle.setText(titles[index][1])
        self._refresh_icons()

    def _apply_quick_preset(self, key: str) -> None:
        for pkey, tile in self._preset_tiles.items():
            tile.setChecked(pkey == key)
        if key == "__local_only__":
            self.local_only.setChecked(True)
            self.log_line("Hızlı mod: Yalnızca yerel sözlük (LLM yok).")
            return
        if self.local_only.isChecked():
            self.local_only.setChecked(False)
        values = all_profiles().get(key)
        if values:
            self._apply_profile_state(values)
            idx = self.profile_combo.findData(key)
            if idx >= 0:
                self.profile_combo.blockSignals(True)
                self.profile_combo.setCurrentIndex(idx)
                self.profile_combo.blockSignals(False)
            self._update_engine_badge()
            self.log_line(f"Hızlı profil uygulandı: {key}")

    def _toggle_light_dark(self) -> None:
        self._set_theme(MODE_LIGHT if is_dark_mode() else MODE_DARK)

    def _refresh_icons(self) -> None:
        dark = is_dark_mode()
        accent = "#60A5FA" if dark else "#2563EB"
        muted = "#94A3B8" if dark else "#475569"
        self._brand_icon.setPixmap(svg_pixmap("sparkles", accent, size=24, stroke_width=2.0))
        for btn, icon_name in self._nav_buttons:
            btn.setIcon(svg_icon(icon_name, accent if btn.isChecked() else muted, size=16))
        for btn, icon_name in self._sidebar_tools:
            btn.setIcon(svg_icon(icon_name, muted, size=15))
        self.btn_browse.setIcon(svg_icon("upload", accent, size=15))
        self.btn_folder.setIcon(svg_icon("folder", muted, size=15))
        self.btn_read.setIcon(svg_icon("book_open", muted, size=15))
        self.btn_scan.setIcon(svg_icon("search", accent, size=15))
        self.btn_run.setIcon(svg_icon("play", "#FFFFFF", size=15))
        self.btn_palette.setIcon(svg_icon("command", muted, size=14))
        self.btn_theme_toggle.setIcon(svg_icon("sun" if dark else "moon", accent, size=15))
        self.cover_preview.refresh_theme()
        for tile in self._preset_tiles.values():
            tile.refresh_theme()
        self.health_card.ring.update()

    def open_command_palette(self) -> None:
        actions = [
            ("upload", "EPUB aç…", "Tek bir EPUB dosyası seç", self.choose_file),
            ("folder", "Klasör aç…", "Toplu işlem için klasör seç", self.choose_folder),
            ("play", "Düzelt ve kaydet", "Seçili kitabı onar ve önizle", lambda: self.start_job(dry_run=False)),
            ("search", "Tara (bölümler dahil)", "Yazmadan önizleme taraması yap", lambda: self.start_job(dry_run=True)),
            ("book_open", "EPUB önizle", "Kitabı uygulama içinde oku", self.open_preview),
            ("diff", "Fark görünümü", "Orijinal ve düzeltilmiş metni karşılaştır", self.open_diff),
            ("book", "Kişisel sözlük", "Korunan kelimeler, sabit düzeltmeler ve kara liste", self.open_dictionary),
            ("settings", "Sağlayıcı ayarları", "Ollama / Gemini / Claude / OpenAI / DeepSeek", self.open_settings),
            ("cpu", "Ollama sihirbazı", "Yerel model kurulumu ve model seçimi", self.open_ollama_wizard),
            ("globe", "İnternetten metadata ara", "Kapak ve kitap bilgisi tamamla", self.open_online_metadata),
            ("history", "İşlem geçmişi", "Önceki düzeltmeleri görüntüle", self.open_history),
            ("undo", "Son işlemi geri al", "Son kaydedilen EPUB değişikliğini geri al", self.undo_last),
            ("sun", "Açık / Koyu tema değiştir", "Görünümü anında değiştir", self._toggle_light_dark),
            ("zap", "Profil: Hızlı ücretsiz", "Ekonomik mod · hızlı yerel model", lambda: self._apply_quick_preset("Hızlı ücretsiz")),
            ("sparkles", "Profil: Dengeli", "Derin bağlam denetimi", lambda: self._apply_quick_preset("Dengeli")),
            ("target", "Profil: En isabetli", "Derin mod + ikinci geçiş + başlık LLM", lambda: self._apply_quick_preset("En isabetli")),
            ("shield", "Mod: Yalnızca yerel sözlük", "0 LLM çağrısı ile anlık onarım", lambda: self._apply_quick_preset("__local_only__")),
            ("studio", "Sekme: Stüdyo", "Ana kitap çalışma alanı", lambda: self._switch_page(0)),
            ("sliders", "Sekme: Modüller & Ayarlar", "Detaylı onarım modülleri", lambda: self._switch_page(1)),
            ("activity", "Sekme: Sonuçlar & Günlük", "KPI özeti ve işlem günlüğü", lambda: self._switch_page(2)),
        ]
        CommandPaletteDialog(actions, self).exec()

    def _start_preload(self) -> None:
        thread = PreloadThread()
        thread.done.connect(self._preload_done)
        thread.start()
        self._preload_thread = thread

    def _preload_done(self, ok: bool, message: str) -> None:
        if not ok:
            self.log_line(f"Uyarı: sözlük yüklenemedi: {message}")

    def _build_menus(self) -> None:
        menubar = self.menuBar()
        # Dosya
        file_menu = menubar.addMenu("Dosya")
        open_action = QAction("EPUB aç…", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self.choose_file)
        file_menu.addAction(open_action)

        folder_action = QAction("Klasör aç…", self)
        folder_action.triggered.connect(self.choose_folder)
        file_menu.addAction(folder_action)

        reveal_action = QAction("Çıktıyı klasörde göster", self)
        reveal_action.setShortcut(self._shortcut("Shift+R"))
        reveal_action.triggered.connect(self.reveal_output)
        file_menu.addAction(reveal_action)

        file_menu.addSeparator()
        quit_action = QAction("Çıkış", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        # Düzen
        edit_menu = menubar.addMenu("Düzen")
        palette_action = QAction("Hızlı komut paleti…", self)
        palette_action.setShortcut(self._shortcut("K"))
        palette_action.triggered.connect(self.open_command_palette)
        edit_menu.addAction(palette_action)
        edit_menu.addSeparator()
        settings_action = QAction("Ayarlar…", self)
        settings_action.setShortcut(QKeySequence.StandardKey.Preferences)
        settings_action.triggered.connect(self.open_settings)
        edit_menu.addAction(settings_action)

        dict_action = QAction("Kişisel sözlük…", self)
        dict_action.triggered.connect(self.open_dictionary)
        edit_menu.addAction(dict_action)

        online_action = QAction("İnternetten metadata ara…", self)
        online_action.triggered.connect(self.open_online_metadata)
        edit_menu.addAction(online_action)

        edit_menu.addSeparator()
        undo_action = QAction("Son işlemi geri al", self)
        undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        undo_action.triggered.connect(self.undo_last)
        edit_menu.addAction(undo_action)

        history_action = QAction("İşlem geçmişi…", self)
        history_action.triggered.connect(self.open_history)
        edit_menu.addAction(history_action)

        # Görünüm
        view_menu = menubar.addMenu("Görünüm")
        preview_action = QAction("EPUB önizleme…", self)
        preview_action.setShortcut(self._shortcut("P"))
        preview_action.triggered.connect(self.open_preview)
        view_menu.addAction(preview_action)

        diff_action = QAction("Fark görünümü…", self)
        diff_action.triggered.connect(self.open_diff)
        view_menu.addAction(diff_action)

        quality_action = QAction("EPUB kalite raporu…", self)
        quality_action.triggered.connect(self.open_quality_report)
        view_menu.addAction(quality_action)

        view_menu.addSeparator()
        theme_menu = view_menu.addMenu("Tema")
        self.theme_group = QActionGroup(self)
        self.theme_group.setExclusive(True)
        self.theme_actions = {}
        for mode in THEME_MODES:
            action = QAction(THEME_LABELS[mode], self)
            action.setCheckable(True)
            action.setChecked(get_theme_mode() == mode)
            action.triggered.connect(lambda _checked=False, m=mode: self._set_theme(m))
            self.theme_group.addAction(action)
            theme_menu.addAction(action)
            self.theme_actions[mode] = action

        font_menu = view_menu.addMenu("Yazı boyutu")
        self.font_actions = {}
        for label, scale in (("Küçük (%90)", 0.90), ("Normal (%100)", 1.0), ("Büyük (%110)", 1.10), ("Çok büyük (%125)", 1.25)):
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(abs(get_font_scale() - scale) < 0.01)
            action.triggered.connect(lambda _checked=False, s=scale: self._set_font_scale(s))
            font_menu.addAction(action)
            self.font_actions[scale] = action

        # Yardım
        help_menu = menubar.addMenu("Yardım")
        about_action = QAction("Hakkında", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

        # macOS: put Ayarlar into the application menu (top-left) via PreferencesRole
        prefs_action = QAction("Ayarlar…", self)
        prefs_action.setMenuRole(QAction.PreferencesRole)
        prefs_action.triggered.connect(self.open_settings)
        menubar.addAction(prefs_action)

    def reveal_output(self) -> None:
        target = self._last_output if self._last_output and self._last_output.exists() else None
        if target is None:
            record = last_record()
            if record and record.get("output"):
                candidate = Path(record["output"])
                if candidate.exists():
                    target = candidate
        if target is None:
            QMessageBox.information(
                self, "Çıktı yok", "Henüz kaydedilmiş bir EPUB dosyası yok."
            )
            return
        reveal_in_file_manager(target)

    def _set_theme(self, mode: str) -> None:
        set_theme_mode(mode)
        app = QApplication.instance()
        if app is not None:
            apply_theme(app)
        action = getattr(self, "theme_actions", {}).get(mode)
        if action is not None:
            action.setChecked(True)
        self.config.theme = mode
        save_config(self.config)
        self._refresh_icons()

    def _set_font_scale(self, scale: float) -> None:
        set_font_scale(scale)
        app = QApplication.instance()
        if app is not None:
            apply_theme(app)
        for value, action in getattr(self, "font_actions", {}).items():
            action.setChecked(abs(value - scale) < 0.01)
        self.config.font_scale = scale
        save_config(self.config)

    def _set_workflow_step(self, current: str) -> None:
        order = {"file": 0, "scan": 1, "save": 2}
        for key, label in getattr(self, "workflow_labels", {}).items():
            index = order[key]
            label.setProperty("state", "done" if index < order[current] else "active" if key == current else "idle")
            repolish(label)

    def _profile_state(self) -> dict:
        return {
            "provider": self.config.provider,
            "model": self.config.model,
            "fast_model": self.config.fast_model,
            "cloud_send_context": self.config.cloud_send_context,
            "cloud_token_limit": self.config.cloud_token_limit,
            "base_url": self.config.base_url,
            "scan_mode": self.mode_combo.currentData(),
            "batch_size": self.config.batch_size,
            "max_concurrency": self.config.max_concurrency,
            "rebuild_chapters": self.chapters_combo.currentIndex() == 0,
            "second_pass": self.second_pass_combo.currentData(),
            "fix_metadata": self.fix_metadata.isChecked(),
            "format_headings": self.format_headings.isChecked(),
            "heading_llm": self.heading_llm.isChecked(),
            "fix_layout": self.fix_layout.isChecked(),
            "fix_links": self.fix_links.isChecked(),
            "fix_typography": self.fix_typography.isChecked(),
            "merge_broken_paragraphs": self.merge_broken_paragraphs.isChecked(),
            "convert_epub3": self.convert_epub3.isChecked(),
        }

    def _apply_profile_state(self, values: dict) -> None:
        if values.get("provider"):
            self.config.provider = values["provider"]
        if "model" in values:
            self.config.model = str(values.get("model") or "")
        if "fast_model" in values:
            self.config.fast_model = str(values.get("fast_model") or "")
        if "cloud_send_context" in values:
            self.config.cloud_send_context = bool(values["cloud_send_context"])
        if "cloud_token_limit" in values:
            self.config.cloud_token_limit = max(0, int(values["cloud_token_limit"]))
        if "base_url" in values:
            self.config.base_url = str(values.get("base_url") or "")
        if "batch_size" in values:
            self.config.batch_size = max(5, min(60, int(values["batch_size"])))
        if "max_concurrency" in values:
            self.config.max_concurrency = max(1, min(12, int(values["max_concurrency"])))
        index = self.mode_combo.findData(values.get("scan_mode"))
        if index >= 0:
            self.mode_combo.setCurrentIndex(index)
        self.chapters_combo.setCurrentIndex(0 if values.get("rebuild_chapters", True) else 1)
        second = int(values.get("second_pass", 0) or 0)
        self.second_pass_combo.setCurrentIndex(max(0, min(second, self.second_pass_combo.count() - 1)))
        for name in (
            "fix_metadata",
            "format_headings",
            "heading_llm",
            "fix_layout",
            "fix_links",
            "fix_typography",
            "merge_broken_paragraphs",
            "convert_epub3",
        ):
            if name in values:
                getattr(self, name).setChecked(bool(values[name]))
        try:
            save_config(self.config)
        except OSError as exc:
            self.log_line(f"Profil ayarları kaydedilemedi: {exc}")

    def _profile_selected(self, index: int) -> None:
        name = self.profile_combo.itemData(index)
        if name:
            self._apply_profile_state(all_profiles().get(name, {}))
            self._update_engine_badge()
            self.log_line(f"Profil uygulandı: {name}")

    def _save_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "Profil kaydet", "Profil adı:")
        name = name.strip()
        if not ok or not name:
            return
        if name in BUILTIN_PROFILES:
            QMessageBox.information(
                self,
                "Yerleşik profil",
                "Bu ad uygulamanın yerleşik profiline ait. Farklı bir ad seçin.",
            )
            return
        save_profile(name, self._profile_state())
        if self.profile_combo.findData(name) < 0:
            self.profile_combo.addItem(name, name)
        self.profile_combo.setCurrentIndex(self.profile_combo.findData(name))
        self.log_line(f"Profil kaydedildi: {name}")

    def _delete_profile(self) -> None:
        name = self.profile_combo.currentData()
        if not name:
            return
        delete_profile(name)
        index = self.profile_combo.findData(name)
        self.profile_combo.removeItem(index)
        self.profile_combo.setCurrentIndex(0)
        self.log_line(f"Profil silindi: {name}")

    def _set_drag_active(self, active: bool) -> None:
        self._drag_active = active
        self.path_edit.setProperty("dropActive", active)
        repolish(self.path_edit)
        if hasattr(self, "file_card"):
            self.file_card.setProperty("dropActive", active)
            repolish(self.file_card)
        if active:
            self.file_hint.setText("EPUB’u buraya bırakın — anında analiz için hazır")
        elif self.epub_path is None:
            self.file_hint.setText("Sürükle-bırak desteklenir · Tek kitap veya klasör")

    def _show_about(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.information(
            self,
            "Hakkında",
            "Kitap Düzeltici\n\n"
            "ABBYY FineReader çıktısındaki Türkçe OCR hatalarını, kitabın yapısını "
            "bozmadan düzelten masaüstü uygulaması.\n\n"
            "Yerel sözlük + OCR karışıklık modeli + isteğe bağlı LLM.",
        )

    def _update_mode_hint(self) -> None:
        mode = self.mode_combo.currentData()
        if mode == "deep":
            self.mode_hint.setText(
                "Derin mod, sözlükte doğru görünen ama bağlamda yanlış olan "
                "kelimeleri de denetler. Daha isabetli, biraz daha pahalı."
            )
        else:
            self.mode_hint.setText(
                "Ekonomik mod yalnızca sözlükte bulunmayan kelimelere bakar. "
                "300 sayfalık bir kitap saniyeler içinde taranır."
            )

    def _update_engine_badge(self) -> None:
        if hasattr(self, "local_only") and self.local_only.isChecked():
            self.engine_badge.setText("Yerel sözlük · LLM yok")
            return
        provider = (self.config.provider or "ollama").strip()
        model = (self.config.model or "otomatik").strip()
        self.engine_badge.setText(f"{provider} · {model}")

    def _local_only_changed(self, enabled: bool) -> None:
        self.heading_llm.setEnabled(self.format_headings.isChecked() and not enabled)
        if enabled:
            self.heading_llm.setChecked(False)
            self.second_pass_combo.setCurrentIndex(0)
            self.second_pass_combo.setEnabled(False)
            self.mode_hint.setText(
                "Yerel mod: yalnızca sözlük ve kesin OCR düzeltmeleri uygulanır; "
                "belirsiz öneriler atlanır ve hiçbir LLM çağrısı yapılmaz."
            )
        else:
            self.second_pass_combo.setEnabled(True)
            self._update_mode_hint()
        self._update_engine_badge()

    def _update_second_pass_hint(self) -> None:
        level = self.second_pass_combo.currentData()
        hints = {
            0: "Kapalı: ilk geçişin sonucu kullanılır. Çoğu kitap için yeterli, "
               "ek istek yok.",
            1: "Kısık: yalnızca en olası 40 kelime, 10 kelimelik bağlam (~2 istek). "
               "Hızlı bir güvenlik kontrolü.",
            2: "Orta: en olası 150 kelime, 20 kelimelik bağlam (~11 istek). "
               "Dengeli seçenek.",
            3: "Geniş: en olası 300 kelime, 40 kelimelik (paragraf) bağlam (~43 istek). "
               "En isabetli; yerel modelde yavaş olabilir.",
        }
        self.second_pass_hint.setText(hints.get(level, ""))

    # ---------- drag & drop ----------
    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                local = url.toLocalFile()
                p = Path(local)
                if local.lower().endswith(".epub") or p.is_dir():
                    self._set_drag_active(True)
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._set_drag_active(False)
        event.accept()

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt naming
        try:
            for url in event.mimeData().urls():
                path = Path(url.toLocalFile())
                if path.suffix.lower() == ".epub":
                    self._set_file(path)
                    event.acceptProposedAction()
                    return
                if path.is_dir():
                    paths = find_epubs(path)
                    if paths:
                        self._batch_paths = paths
                        self.epub_path = paths[0]
                        self.path_edit.setText(str(path))
                        self.chosen_chapters = None
                        self._preview_candidates = None
                        self.book_title_lbl.setText(f"Toplu klasör: {path.name}")
                        self.book_author_lbl.setText(f"{len(paths)} EPUB sırayla işlenecek")
                        self.file_hint.setText(f"{len(paths)} kitap bulundu · ilk: {paths[0].name}")
                        self._start_book_inspection(paths[0])
                        self._set_workflow_step("scan")
                        for widget in (self.btn_preview, self.btn_scan, self.btn_run, self.btn_read):
                            widget.setEnabled(True)
                        self.batch_preview.setVisible(True)
                        self._update_batch_ui()
                        event.acceptProposedAction()
                        return
            event.ignore()
        finally:
            self._set_drag_active(False)

    # ---------- actions ----------
    def choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "EPUB seç", str(Path.home()), "EPUB (*.epub)")
        if path:
            self._set_file(Path(path))

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "EPUB klasörü seç", str(Path.home()))
        if not folder:
            return
        paths = find_epubs(Path(folder))
        if not paths:
            QMessageBox.information(
                self,
                "Kitap bulunamadı",
                "Seçilen klasörde EPUB dosyası yok (daha önce üretilen "
                "`_fixed.epub` dosyaları atlanır).",
            )
            return
        self._batch_paths = paths
        self.epub_path = paths[0]
        self.path_edit.setText(str(folder))
        self.chosen_chapters = None
        self._preview_candidates = None
        self.book_title_lbl.setText(f"Toplu klasör: {Path(folder).name}")
        self.book_author_lbl.setText(f"{len(paths)} EPUB sırayla işlenecek")
        self.file_hint.setText(f"{len(paths)} kitap bulundu · ilk: {paths[0].name}")
        self._start_book_inspection(paths[0])
        self._set_workflow_step("scan")
        self.log_line(f"Toplu işlem: {len(paths)} kitap sırayla işlenecek.")
        for widget in (self.btn_preview, self.btn_scan, self.btn_run, self.btn_read):
            widget.setEnabled(True)
        self.batch_preview.setVisible(True)
        self._update_batch_ui()

    def _clear_batch(self) -> None:
        self._batch_paths = []
        self._batch_active = False
        self._batch_queue = []
        self._batch_reports = []
        self._batch_errors = []
        self._batch_id = ""
        self.batch_preview.setVisible(False)
        self._update_batch_ui()

    def _update_batch_ui(self) -> None:
        is_batch = bool(self._batch_paths)
        self.batch_preview.setVisible(is_batch)

    def open_dictionary(self) -> None:
        from core.user_dictionary import load_user_dictionary

        dictionary = load_user_dictionary()
        dialog = DictionaryDialog(dictionary, self)
        if dialog.exec():
            self.log_line(f"Sözlük kaydedildi: {dictionary.summary()}")

    def open_online_metadata(self) -> None:
        if not self.epub_path:
            QMessageBox.information(self, "EPUB seçin", "Önce bir EPUB seçin.")
            return
        dialog = OnlineMetadataDialog(self.epub_path, self)
        if dialog.exec():
            self.log_line("İnternetten metadata uygulandı.")

    def open_preview(self) -> None:
        if not self.epub_path:
            QMessageBox.information(self, "EPUB seçin", "Önce bir EPUB seçin.")
            return
        variants = [("Orijinal", self.epub_path)]
        output = self._last_output
        if output is None or not output.exists():
            record = last_record()
            if record and record.get("output"):
                candidate = Path(record["output"])
                if candidate.exists():
                    output = candidate
        if output is not None and output.exists():
            try:
                if output.resolve() != self.epub_path.resolve():
                    variants.append(("Düzeltilmiş", output))
            except OSError:
                variants.append(("Düzeltilmiş", output))
        try:
            dialog = EpubPreviewDialog(variants, self)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Önizleme açılamadı", str(exc))
            return
        dialog.exec()

    def open_diff(self) -> None:
        if not self.epub_path:
            QMessageBox.information(self, "EPUB seçin", "Önce bir EPUB seçin.")
            return
        corrected = self._last_output
        if corrected is None or not corrected.exists():
            path, _ = QFileDialog.getOpenFileName(
                self, "Düzeltilmiş EPUB seç", str(self.epub_path.parent), "EPUB (*.epub)"
            )
            if not path:
                return
            corrected = Path(path)
        if corrected.resolve() == self.epub_path.resolve():
            QMessageBox.information(
                self,
                "Aynı dosya",
                "Orijinal ve düzeltilmiş dosya aynı. Önce 'Düzelt ve kaydet' çalıştırın.",
            )
            return
        try:
            dialog = DiffDialog(self.epub_path, corrected, self)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Fark görünümü açılamadı", str(exc))
            return
        dialog.exec()

    def open_ollama_guide(self) -> None:
        dialog = OllamaGuideDialog(self)
        dialog.exec()

    def open_ollama_wizard(self) -> None:
        wizard = OllamaWizard(self)
        if wizard.exec() == QWizard.Accepted:
            self.config.provider = "ollama"
            self.config.base_url = wizard.base_url
            self.config.model = wizard.chosen_model_name()
            self.config.api_key = ""
            try:
                save_config(self.config)
            except OSError as exc:
                self.log_line(f"Ayarlar kaydedilemedi: {exc}")
            # sync UI
            index = self.mode_combo.findData(self.config.scan_mode)
            if index >= 0:
                self.mode_combo.setCurrentIndex(index)
            self.log_line(
                f"Ollama ayarlandı: {self.config.model} ({self.config.base_url})"
            )
            QMessageBox.information(
                self,
                "Ollama hazır",
                f"Sağlayıcı: Ollama\nModel: {self.config.model}\n"
                "Artık 'Düzelt ve kaydet' ile yerel model kullanabilirsiniz.",
            )

    def undo_last(self) -> None:
        try:
            results = undo_last()
        except ValueError as exc:
            QMessageBox.information(self, "Geri alınacak işlem yok", str(exc))
            return
        self._refresh_undo_button()
        lines = []
        for item in results:
            action = item["action"]
            label = {
                "restored": "eski sürüm geri yüklendi",
                "deleted": "üretilen dosya silindi",
                "missing": "dosya zaten yoktu",
            }.get(action, action)
            lines.append(f"{Path(item['output']).name}: {label}")
        QMessageBox.information(
            self, "Geri alındı", "İşlem geri alındı.\n\n" + "\n".join(lines)
        )
        self.log_line("Geri alma: " + "; ".join(lines))

    def _refresh_undo_button(self) -> None:
        self.btn_undo.setEnabled(last_record() is not None)

    def _start_book_inspection(self, path: Path) -> None:
        prev = getattr(self, "_inspect_thread", None)
        if prev is not None and prev.isRunning():
            prev.requestInterruption()
            prev.quit()
            prev.wait(500)
        thread = InspectThread(path)
        thread.done.connect(self._inspection_done)
        self._inspect_thread = thread
        thread.start()

    def _inspection_done(self, info: BookInspection) -> None:
        if self.epub_path is None or str(self.epub_path) != info.path:
            return
        self._book_inspection = info
        self.cover_preview.set_cover_bytes(info.cover_bytes)
        self.book_title_lbl.setText(info.title or self.epub_path.stem)
        author_line = info.author or "Yazar belirtilmemiş"
        lang_tag = f" · {info.language.upper()}" if info.language else ""
        self.book_author_lbl.setText(f"{author_line}{lang_tag}")
        self.file_hint.setText(
            f"{info.word_count:,} kelime · {info.reading_label} · "
            f"{info.spine_count} parça · {info.size_label}"
        )
        self.health_card.set_inspection(info)

    def _set_file(self, path: Path) -> None:
        self._clear_batch()
        clear_pending_preview()
        self._pending_resume = None
        if hasattr(self, "btn_resume"):
            self.btn_resume.setVisible(False)
        self.epub_path = path
        self.path_edit.setText(str(path))
        self.chosen_chapters = None
        self._preview_candidates = None
        for widget in (self.btn_preview, self.btn_scan, self.btn_run, self.btn_read):
            widget.setEnabled(True)
        size_mb = path.stat().st_size / (1024 * 1024) if path.exists() else 0
        self.book_title_lbl.setText(path.stem)
        self.book_author_lbl.setText("Kitap analiz ediliyor…")
        self.file_hint.setText(f"{path.name} • {size_mb:.1f} MB • hazır")
        self._set_drag_active(False)
        self._set_workflow_step("scan")
        self._start_book_inspection(path)
        self.log_line(f"Seçilen dosya: {path}")

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.config, self)
        if dialog.exec():
            self.config = dialog.apply_to_config()
            try:
                save_config(self.config)
            except OSError as exc:
                self.log_line(f"Ayarlar kaydedilemedi: {exc}")
            index = self.mode_combo.findData(self.config.scan_mode)
            if index >= 0:
                self.mode_combo.setCurrentIndex(index)
            self._update_engine_badge()
            self.log_line(
                f"Ayarlar güncellendi: {self.config.provider} / "
                f"{self.config.model or 'otomatik model'}"
            )

    def test_connection(self) -> None:
        if (
            self.config.provider not in ("ollama", "custom")
            and not self.config.api_key
            and not self.local_only.isChecked()
        ):
            QMessageBox.warning(
                self,
                "Anahtar bekleniyor",
                "Ayarlar bölümünden API anahtarınızı girin. "
                "Yerel bir model kullanacaksanız sağlayıcı olarak Ollama'yı seçin.",
            )
            return
        self._busy(True, "Bağlantı deneniyor…")
        thread = ConnectionThread(self.config)
        thread.done.connect(self._connection_done)
        self._thread = thread
        thread.start()

    def _connection_done(self, ok: bool, message: str) -> None:
        self._busy(False, "Hazır")
        if ok:
            self.log_line(f"Bağlantı tamam: {message}")
            QMessageBox.information(self, "Bağlantı tamam", message)
        else:
            self.log_line(f"Bağlantı kurulamadı: {message}")
            QMessageBox.warning(
                self,
                "Bağlantı kurulamadı",
                "Anahtar veya sunucu şu anda yanıt vermiyor.\n\n"
                f"{message}",
            )

    def preview_chapters(self, continue_to_scan: bool = False) -> None:
        if not self.epub_path:
            return
        self._continue_after_chapter_preview = continue_to_scan
        self._busy(True, "Bölümler taranıyor…")
        thread = PreviewThread(self.epub_path)
        thread.progress.connect(self._on_progress)
        thread.done.connect(self._preview_done)
        thread.failed.connect(self._failed)
        self._thread = thread
        thread.start()

    def _preview_done(self, result: _PreviewResult) -> None:
        self._busy(False, "Hazır")
        candidates = result.candidates
        self._preview_candidates = list(candidates)
        if not candidates:
            continue_to_scan = self._continue_after_chapter_preview
            self._continue_after_chapter_preview = False
            QMessageBox.information(
                self,
                "Bölüm başlığı bulunamadı",
                "Başlık tespit edilemedi. Bölümleme yapılmadan devam edilecek; "
                "Kindle'ın 'bölümde kalan süre' göstergesi dosya bazında çalışır.",
            )
            self.chosen_chapters = []
            if continue_to_scan and self.epub_path:
                self._run_single(self.epub_path, dry_run=True)
            return

        dialog = ChapterPreviewDialog(candidates, self)
        if dialog.exec():
            self.chosen_chapters = dialog.selected_candidates()
            self.log_line(f"{len(self.chosen_chapters)} bölüm onaylandı.")
            if self._continue_after_chapter_preview and self.epub_path:
                self._continue_after_chapter_preview = False
                self._run_single(self.epub_path, dry_run=True)
        else:
            self.chosen_chapters = []
            self.log_line("Bölümleme atlandı.")
            self._continue_after_chapter_preview = False

    def start_job(self, dry_run: bool) -> None:
        if not self.epub_path:
            return

        if self.config.provider not in ("ollama", "custom") and not self.config.api_key:
            QMessageBox.warning(
                self,
                "Anahtar bekleniyor",
                "Ayarlar bölümünden API anahtarınızı girin veya yerel model (Ollama) seçin.",
            )
            return

        if self._batch_paths:
            self._batch_active = True
            self._batch_queue = list(self._batch_paths)
            self._batch_reports = []
            self._batch_id = f"batch-{uuid.uuid4().hex[:12]}"
            self._batch_preview = self.batch_preview.isChecked()
            self._batch_dry_run = dry_run
            self.log.clear()
            self._start_next_batch(dry_run)
            return

        # A free scan now includes chapter discovery and confirmation. This
        # keeps the user's chapter choices attached to the same scan result.
        if dry_run and self.chapters_combo.currentIndex() == 0:
            self._chapter_scan_active = True
            self.preview_chapters(continue_to_scan=True)
            return

        self._run_single(self.epub_path, dry_run)

    def _run_single(self, path: Path, dry_run: bool) -> None:
        self._cancel_event = threading.Event()
        level_index = int(self.second_pass_combo.currentData() or 0)
        _level_label, level_radius, level_limit = SECOND_PASS_LEVELS[level_index]
        options = JobOptions(
            scan_mode=self.mode_combo.currentData(),
            dry_run=dry_run,
            rebuild_chapters=self.chapters_combo.currentIndex() == 0,
            format_headings=self.format_headings.isChecked(),
            heading_llm=self.heading_llm.isChecked() and not self.local_only.isChecked(),
            fix_layout=self.fix_layout.isChecked(),
            fix_links=self.fix_links.isChecked(),
            fix_typography=self.fix_typography.isChecked(),
            merge_broken_paragraphs=self.merge_broken_paragraphs.isChecked(),
            write_output=not dry_run,
            batch_id=self._batch_id,
            second_pass=level_index > 0,
            second_pass_radius=level_radius,
            second_pass_limit=level_limit,
            fix_metadata=self.fix_metadata.isChecked(),
            convert_to_epub3=self.convert_epub3.isChecked(),
            local_only=self.local_only.isChecked(),
            cancel_event=self._cancel_event,
        )
        self.config.scan_mode = options.scan_mode  # type: ignore[assignment]
        self.config.rebuild_chapters = options.rebuild_chapters
        self.config.format_headings = options.format_headings
        self.config.heading_llm = options.heading_llm
        self.config.fix_layout = options.fix_layout
        self.config.fix_links = options.fix_links
        self.config.fix_typography = options.fix_typography
        self.config.merge_broken_paragraphs = options.merge_broken_paragraphs

        self.log.clear()
        combined_chapter_scan = dry_run and self._chapter_scan_active
        self._progress_offset = 25 if combined_chapter_scan else 0
        self._progress_span = 75 if combined_chapter_scan else 100
        self._busy(True, "Çalışıyor…")
        self._job_options = options
        phase1 = options
        if dry_run:
            self._awaiting_preview = False
        else:
            phase1 = replace(
                options, apply_fixes=False, write_output=False, keep_workdir=True
            )
            self._awaiting_preview = True
        thread = JobThread(
            path,
            self.config,
            phase1,
            self.chosen_chapters,
            self._preview_candidates,
        )
        thread.progress.connect(self._on_progress)
        thread.done.connect(self._job_done)
        thread.failed.connect(self._failed)
        self._thread = thread
        thread.start()

    def _start_next_batch(self, dry_run: bool) -> None:
        if not self._batch_queue:
            self._finish_batch()
            return
        path = self._batch_queue.pop(0)
        self.epub_path = path
        self.chosen_chapters = None
        self._preview_candidates = None
        self.path_edit.setText(str(path))
        self.file_hint.setText(
            f"Toplu işlem: {path.name} ({len(self._batch_queue)} kitap kaldı)"
        )
        self.log_line("")
        self.log_line(f"=== {path.name} ===")
        if dry_run and self.chapters_combo.currentIndex() == 0:
            self._chapter_scan_active = True
            self.preview_chapters(continue_to_scan=True)
            return
        self._run_single(path, dry_run)

    def _on_progress(self, msg: str, elapsed: float, percent: int = 0) -> None:
        if not self._is_current_thread():
            return
        self.status.setText(msg)
        raw_percent = max(0, min(100, int(percent)))
        # The pipeline reports phase-local percentages. During the combined
        # chapter + word scan, map that second phase into 25..100.
        if self._progress_offset:
            percent = self._progress_offset + round(
                self._progress_span * raw_percent / 100
            )
        else:
            percent = raw_percent
        percent = max(self._progress_last_percent, min(100, percent))
        self._progress_last_percent = percent
        self.progress.setValue(percent)
        eta_text = ""
        # Recalculate ETA only when progress advances. Recomputing from the
        # total elapsed time while a model request is still on the same
        # percentage makes the remaining time appear to grow indefinitely.
        previous_percent = getattr(self, "_progress_eta_percent", 0)
        previous_elapsed = getattr(self, "_progress_eta_elapsed", 0.0)
        if percent > previous_percent:
            delta_percent = percent - previous_percent
            delta_elapsed = max(0.0, elapsed - previous_elapsed)
            if percent >= 3 and elapsed >= 1.0 and delta_elapsed > 0:
                raw_eta = delta_elapsed / delta_percent * (100 - percent)
                previous_eta = getattr(self, "_progress_eta_seconds", None)
                eta = raw_eta if previous_eta is None else previous_eta * 0.72 + raw_eta * 0.28
                self._progress_eta_seconds = max(0.0, eta)
            self._progress_eta_percent = percent
            self._progress_eta_elapsed = elapsed
        eta = getattr(self, "_progress_eta_seconds", None)
        if eta is not None and 3 <= percent < 100:
            if eta < 90:
                eta_text = f" · yaklaşık {max(1, round(eta))} sn kaldı"
            else:
                eta_text = f" · yaklaşık {max(1, round(eta / 60))} dk kaldı"
        self.progress_label.setText(
            f"{msg} · %{percent} tamamlandı · %{100 - percent} kaldı{eta_text}"
        )
        self.log_line(f"[{elapsed:6.1f}s] {msg}")

    def _job_done(self, report: JobReport) -> None:
        if not self._is_current_thread():
            return
        if self._awaiting_preview and report.work_dir:
            self._awaiting_preview = False
            save_pending_preview(
                report,
                self._job_options or JobOptions(),
                self.chosen_chapters,
                self._preview_candidates,
            )
            if self._batch_active and not self._batch_preview:
                selected = {
                    p.suspect_id
                    for p in report.proposals_detail
                    if p.status != "rejected"
                }
                self._finish_selected(report, selected)
                return
            self._open_proposals(report)
            return
        self._awaiting_preview = False
        self._chapter_scan_active = False
        self._progress_offset = 0
        self._progress_span = 100
        if self._batch_active:
            self._batch_reports.append(report)
            self._refresh_undo_button()
            self._start_next_batch(self._batch_dry_run)
            return
        self._job_finished(report)

    def _finish_selected(self, report: JobReport, selected: set, quiet: bool = False) -> None:
        self._finish_quiet = quiet or self._batch_active
        if self._batch_active:
            # Batch mode can skip the review dialog; still learn explicitly
            # accepted model/cache pairs for this book.
            dictionary = load_dictionary_for_book(Path(report.source))
            learned = sum(
                1
                for p in report.proposals_detail
                if p.suspect_id in selected
                and p.status in {"accepted", "cached"}
                and p.original_word != p.fixed_word
                and dictionary.add_replacement(p.original_word, p.fixed_word)
            )
            if learned:
                try:
                    save_dictionary_for_book(dictionary, Path(report.source))
                except OSError:
                    pass
                self.log_line(f"Kitap sözlüğü: {learned} onaylanan düzeltme öğrenildi.")
        self.log_line(f"{len(selected)} düzeltme onaylandı, kitaba yazılıyor…")
        self._busy(True, "Onaylananlar uygulanıyor…")
        self._pending_finish_report = report
        base = self._job_options or JobOptions()
        options = replace(base, apply_fixes=True, write_output=True)
        thread = FinishThread(
            report,
            selected,
            options,
            self.chosen_chapters,
            self.config,
            self._preview_candidates,
        )
        thread.progress.connect(self._on_progress)
        thread.done.connect(self._finish_done)
        thread.failed.connect(self._finish_failed)
        self._thread = thread
        thread.start()

    # ---------- preview (phase 1 -> dialog -> phase 2) ----------
    def _open_proposals(self, report: JobReport) -> None:
        usable = [p for p in report.proposals_detail if p.status != "unchanged"]
        if not usable:
            clear_pending_preview()
            self._discard_workdir(report)
            if self._batch_active:
                self.log_line(f"{Path(report.source).name}: uygulanacak düzeltme yok, atlandı.")
                self._start_next_batch(self._batch_dry_run)
                return
            self._job_finished(report, show_message=False)
            QMessageBox.information(
                self,
                "Düzeltme gerekmedi",
                "Uygulanacak düzeltme önerisi yok. Kitap olduğu gibi bırakıldı.",
            )
            return

        self._busy(False, "Onay bekleniyor")
        initial_checked = {p.suspect_id for p in usable if p.status != "rejected"}

        groups = None
        work_dir = Path(report.work_dir) if report.work_dir else None
        if work_dir is not None and work_dir.exists():
            try:
                work_book = load_epub_dir(work_dir)
                max_level = (self._job_options or JobOptions()).max_chapter_level
                candidates = [
                    c for c in detect_chapters(work_book) if c.level <= max_level
                ]
                groups = group_proposals_by_chapter(work_book, usable, candidates)
            except Exception as exc:  # noqa: BLE001
                self.log_line(f"Bölüm gruplaması yapılamadı: {exc}")

        dialog = ProposalsDialog(usable, groups, self)
        if not dialog.exec():
            clear_pending_preview()
            self._discard_workdir(report)
            self.log_line("Vazgeçildi — kitap değiştirilmedi.")
            self._set_status("Vazgeçildi", ACCENT)
            if self._batch_active:
                self._start_next_batch(self._batch_dry_run)
            return

        selected = dialog.selected_ids()
        protected_new = dialog.protected_words()
        fixed_new = dialog.fixed_pairs()
        # Learn the user's rejections and dictionary additions so they persist.
        rejected_ids = initial_checked - selected
        learned_pairs = [
            (p.original_word, p.fixed_word)
            for p in usable
            if p.suspect_id in selected
            and p.status in {"accepted", "cached"}
            and p.original_word != p.fixed_word
        ]
        if rejected_ids or protected_new or fixed_new or learned_pairs:
            dictionary = load_dictionary_for_book(Path(report.source))
            learned = 0
            for p in usable:
                if p.suspect_id in rejected_ids and p.status != "rejected":
                    if p.original_word in protected_new:
                        continue
                    if dictionary.add_rejected(p.original_word, p.fixed_word):
                        learned += 1
            added_prot = sum(1 for w in protected_new if dictionary.add_protected(w))
            added_fixed = sum(
                1 for orig, fx in fixed_new.items() if dictionary.add_replacement(orig, fx)
            )
            auto_learned = sum(
                1 for orig, fx in learned_pairs if dictionary.add_replacement(orig, fx)
            )
            if learned or added_prot or added_fixed or auto_learned:
                try:
                    save_dictionary_for_book(dictionary, Path(report.source))
                except OSError:
                    pass
                if learned:
                    self.log_line(
                        f"Kara liste: {learned} düzeltme öğrenildi, bir daha önerilmeyecek."
                    )
                if added_prot or added_fixed:
                    self.log_line(
                        f"Kişisel sözlük güncellendi: {added_prot} korunan kelime, "
                        f"{added_fixed} sabit düzeltme eklendi."
                    )
                if auto_learned:
                    self.log_line(
                        f"Kitap sözlüğü: {auto_learned} onaylanan düzeltme öğrenildi."
                    )
        if not selected:
            clear_pending_preview()
            self._discard_workdir(report)
            self.log_line("Hiçbir düzeltme seçilmedi — kitap değiştirilmedi.")
            self._set_status("Vazgeçildi", ACCENT)
            if self._batch_active:
                self._start_next_batch(self._batch_dry_run)
            return

        self.log_line("")
        self.log_line(f"{len(selected)} düzeltme onaylandı, kitaba yazılıyor…")
        self._finish_selected(report, selected)

    def _finish_done(self, report: JobReport) -> None:
        if not self._is_current_thread():
            return
        self._pending_finish_report = None
        clear_pending_preview()
        if report.output:
            self._last_output = Path(report.output)
            self._set_workflow_step("save")
            try:
                quality = inspect_epub(Path(report.output))
                if quality["valid"]:
                    self.log_line(
                        f"Kalite kontrolü: başarılı · {quality['files']} dosya · "
                        f"{quality['images']} görsel"
                    )
                else:
                    self.log_line(f"Kalite kontrolü: {len(quality['errors'])} uyarı")
            except Exception as exc:  # noqa: BLE001
                self.log_line(f"Kalite kontrolü atlandı: {exc}")
        quiet = getattr(self, "_finish_quiet", False)
        self._finish_quiet = False
        if self._batch_active:
            self._batch_reports.append(report)
            self._refresh_undo_button()
            self._start_next_batch(self._batch_dry_run)
            return
        self._job_finished(report, show_message=not quiet)

    def _finish_failed(self, message: str) -> None:
        if not self._is_current_thread():
            return
        report = self._pending_finish_report
        self._pending_finish_report = None
        if self._cancel_event is not None and self._cancel_event.is_set():
            if report is not None:
                self._discard_workdir(report)
            self._handle_cancelled()
            return
        if report is not None and self._batch_active:
            self._batch_errors.append((Path(report.source), message))
            self.log_line(f"Uyarı: {Path(report.source).name}: {message}")
            self._start_next_batch(self._batch_dry_run)
            return
        if report is not None:
            self._discard_workdir(report)
        self._failed(message)

    @staticmethod
    def _discard_workdir(report: JobReport) -> None:
        if report.work_dir:
            shutil.rmtree(report.work_dir, ignore_errors=True)
            report.work_dir = ""

    def _prepare_pending_resume(self) -> None:
        pending = load_pending_preview()
        if pending is None:
            return
        report, options, chosen, preview_candidates = pending
        self._pending_resume = pending
        self.epub_path = Path(report.source)
        self._job_options = options
        self.chosen_chapters = chosen
        self._preview_candidates = preview_candidates
        self.path_edit.setText(str(self.epub_path))
        self.file_hint.setText(f"{self.epub_path.name} • onay bekleyen önizleme")
        for widget in (self.btn_preview, self.btn_scan, self.btn_run, self.btn_read):
            widget.setEnabled(True)
        self.btn_resume.setVisible(True)
        self.log_line("Önceki oturumdan onay bekleyen bir önizleme bulundu.")

    def _resume_pending_preview(self) -> None:
        if self._pending_resume is None:
            return
        pending = self._pending_resume
        self._pending_resume = None
        self.btn_resume.setVisible(False)
        report, options, chosen, preview_candidates = pending
        self._job_options = options
        self.chosen_chapters = chosen
        self._preview_candidates = preview_candidates
        self._awaiting_preview = True
        self._open_proposals(report)

    def _job_finished(self, report: JobReport, show_message: bool = True) -> None:
        self._busy(False, "Bitti")
        s = report.stats
        llm_fixes = max(0, s.accepted_fixes - s.local_fixes)
        applied = report.applied_fixes

        # Update Bento KPI cards on the Results tab
        self.kpi_words.set_metric(
            f"{s.total_words:,}",
            f"{s.unique_words:,} benzersiz · {s.suspect_count:,} şüpheli",
        )
        self.kpi_local.set_metric(
            f"{s.local_fixes:,}",
            "0 token sözlük & OCR modeli",
        )
        self.kpi_llm.set_metric(
            f"{llm_fixes:,}",
            f"{s.llm_calls:,} istek · {s.cached_hits:,} önbellek",
        )
        elapsed_label = (
            f"{report.elapsed_seconds:.1f} sn"
            if report.elapsed_seconds < 60
            else f"{int(report.elapsed_seconds // 60)} dk {int(report.elapsed_seconds % 60)} sn"
        )
        self.kpi_time.set_metric(
            elapsed_label,
            f"{s.chapter_count} bölüm · {applied:,} yazılan",
        )

        self.log_line("")
        self.log_line("=== ÖZET ===")
        self.log_line(
            f"Kelime: {s.total_words:,} | Şüpheli: {s.suspect_count:,} | "
            f"Modelden geçen: {s.unique_suspect_contexts:,}"
        )
        if s.local_fixes:
            self.log_line(
                f"Yerel düzeltme: {s.local_fixes:,} kelime — sözlük ve OCR modeliyle, "
                "hiç token harcamadan"
            )
        self.log_line(
            f"Düzeltilen: {s.accepted_fixes:,} | Model: {llm_fixes:,} | "
            f"Önbellek: {s.cached_hits:,} | Reddedilen: {s.rejected_fixes:,}"
        )
        if report.output:
            self._last_output = Path(report.output)
        if report.metadata_changes:
            self.log_line("Metadata:")
            for change in report.metadata_changes:
                self.log_line(f"  • {change}")
        self.log_line(
            f"Model çağrısı: {s.llm_calls:,} | Token: {s.tokens_in:,} giriş / "
            f"{s.tokens_out:,} çıkış"
        )
        if s.checkpoint_hits:
            self.log_line(
                f"Önceki işlemden devam edilen model adayı: {s.checkpoint_hits:,}"
            )
        if s.ollama_load_ms or s.ollama_prompt_ms or s.ollama_eval_ms:
            self.log_line(
                "Ollama süreleri: "
                f"yükleme {s.ollama_load_ms / 1000:.1f} sn | "
                f"prompt {s.ollama_prompt_ms / 1000:.1f} sn | "
                f"üretim {s.ollama_eval_ms / 1000:.1f} sn"
            )
        if s.llm_calls == 0 and s.suspect_count:
            self.log_line("Bu taramada model çağrısı gerekmedi — maliyet yok.")
        elif s.suspect_count and s.unique_suspect_contexts:
            forecast = estimate_cost(
                s.suspect_count, s.unique_suspect_contexts, self.config.batch_size
            )
            self.log_line(f"Planlanan iş: {forecast['batches']} istek")
        if s.chapter_count:
            self.log_line(f"Kindle bölüm sayısı: {s.chapter_count}")
        if s.heading_count:
            self.log_line(f"Düzenlenen başlık: {s.heading_count} (kalın + hiyerarşi)")
        heading_fixes = report.heading_fixes or {}
        heading_words_fixed = int(heading_fixes.get("words_fixed") or 0)
        if heading_words_fixed:
            self.log_line(
                f"Başlıklarda {heading_words_fixed} kelime yerel kurarla düzeltildi "
                f"({heading_fixes.get('headings_fixed', 0)} başlık)"
            )
        heading_llm = report.heading_llm or {}
        heading_llm_words = int(heading_llm.get("words_fixed") or 0)
        if heading_llm_words:
            self.log_line(
                f"Başlıklarda {heading_llm_words} kelime modelle düzeltildi "
                f"({heading_llm.get('headings_fixed', 0)} başlık)"
            )
        link_fixes = report.link_fixes or {}
        links_repaired = int(link_fixes.get("links_repaired") or 0)
        backlinks_added = int(link_fixes.get("backlinks_added") or 0)
        if links_repaired or backlinks_added:
            self.log_line(
                f"Bağlantı onarımı: {links_repaired} bağlantı, "
                f"{backlinks_added} dipnot dönüş bağlantısı"
            )
        if s.layout_fixes:
            self.log_line(f"Düzen onarımı: {s.layout_fixes} (görsel/CSS/manifest)")
        if self.config.model:
            self.log_line(f"Kullanılan model: {self.config.model}")

        for warning in s.warnings[:10]:
            self.log_line(f"Uyarı: {warning}")
        for error in report.errors[:10]:
            self.log_line(f"Uyarı: {error}")

        if report.output:
            self.log_line(f"Çıktı: {report.output}")
            self._set_status("Kaydedildi", SUCCESS)
            if show_message:
                box = QMessageBox(self)
                box.setWindowTitle("Kitap hazır")
                box.setIcon(QMessageBox.Information)
                box.setText("Yeni EPUB kaydedildi.")
                box.setInformativeText(str(report.output))
                reveal_btn = box.addButton("Klasörde göster", QMessageBox.ActionRole)
                box.addButton("Tamam", QMessageBox.AcceptRole)
                box.exec()
                if box.clickedButton() is reveal_btn:
                    reveal_in_file_manager(Path(report.output))
        elif not report.errors:
            self._set_status("Tarama bitti", ACCENT)
            if s.local_fixes:
                text = (
                    f"{s.suspect_count:,} şüpheli kelime bulundu ve "
                    f"{s.local_fixes:,} tanesi yerel olarak düzeltilebilir."
                )
            else:
                text = f"{s.suspect_count:,} şüpheli kelime bulundu."
            if show_message:
                QMessageBox.information(self, "Tarama bitti", text)
        else:
            self._set_status("Uyarılarla bitti", WARNING)

    def _failed(self, message: str) -> None:
        if not self._is_current_thread():
            return
        if self._cancel_event is not None and self._cancel_event.is_set():
            self._handle_cancelled()
            return
        if self._batch_active:
            self._batch_errors.append((self.epub_path, message))
            self.log_line(f"Uyarı: {self.epub_path.name if self.epub_path else ''}: {message}")
            self._start_next_batch(self._batch_dry_run)
            return
        if self._awaiting_preview:
            # Phase 1 never wrote the book, so throwing the scratch copy away
            # is always safe.
            self._awaiting_preview = False
            if self.epub_path:
                shutil.rmtree(
                    self.epub_path.parent / f".work_{self.epub_path.stem}",
                    ignore_errors=True,
                )
        self._busy(False, "Tamamlanamadı")
        self.log_line(f"Uyarı: {message}")
        self._set_status("Tamamlanamadı", DANGER)
        QMessageBox.warning(
            self,
            "İşlem tamamlanamadı",
            "Beklenmeyen bir durum oluştu. Ayrıntılar günlükte.\n\n"
            f"{message}",
        )

    # ---------- cancellation ----------
    def _is_current_thread(self) -> bool:
        sender = self.sender()
        return sender is None or self._thread is None or sender is self._thread

    def _stop_job(self) -> None:
        if self._cancel_event is None or self._cancel_event.is_set():
            return
        self._cancel_event.set()
        self.btn_stop.setEnabled(False)
        self.btn_stop.setText("Durduruluyor…")
        self.status.setText("Durduruluyor…")
        self.log_line("Durdurma isteği gönderildi…")

    def _handle_cancelled(self) -> None:
        report = self._pending_finish_report
        self._pending_finish_report = None
        if report is not None:
            self._discard_workdir(report)
        if self.epub_path:
            shutil.rmtree(
                self.epub_path.parent / f".work_{self.epub_path.stem}",
                ignore_errors=True,
            )
        self._awaiting_preview = False
        self._busy(False, "Durduruldu")
        self._set_status("Durduruldu", WARNING)
        self.log_line("")
        self.log_line(
            "İşlem durduruldu — kitap değiştirilmedi. "
            "Yeni bir dosya veya ayar seçip yeniden başlatabilirsiniz."
        )
        if self._batch_active:
            self._batch_queue.clear()
            self._finish_batch(cancelled=True)

    def _finish_batch(self, cancelled: bool = False) -> None:
        self._batch_active = False
        self._busy(False, "Durduruldu" if cancelled else "Bitti")
        n = len(self._batch_reports)
        errs = len(self._batch_errors)
        if cancelled:
            summary = f"Toplu işlem durduruldu: {n} kitap işlendi"
        else:
            summary = f"Toplu işlem tamamlandı: {n} kitap işlendi"
        if errs:
            summary += f", {errs} kitapta hata"
        if self._batch_reports:
            summary += "\n\n" + "\n".join(
                Path(r.output).name for r in self._batch_reports if r.output
            )
        if self._batch_errors:
            summary += "\n\nHatalar:\n" + "\n".join(
                f"{Path(p).name}: {m}" for p, m in self._batch_errors
            )
        QMessageBox.information(self, "Toplu işlem bitti", summary)
        self.log_line(summary)
        self._refresh_undo_button()
        self._clear_batch()

    # ---------- helpers ----------
    def _set_status(self, text: str, color: str) -> None:
        self.status.setText(text)
        self.status_dot.setStyleSheet(f"color: {color};")

    def _busy(self, busy: bool, status: str) -> None:
        self.status.setText(status)
        if busy:
            self._set_workflow_step(
                "save" if any(word in status.lower() for word in ("uygulan", "kaydet")) else "scan"
            )
        self.progress.setVisible(busy)
        self.progress_label.setVisible(busy)
        if busy:
            self._progress_eta_seconds = None
            self._progress_eta_percent = 0
            self._progress_eta_elapsed = 0.0
            self._progress_last_percent = 0
            self.progress.setRange(0, 100)
            start_percent = max(0, min(100, int(getattr(self, "_progress_offset", 0))))
            self.progress.setValue(start_percent)
            self._progress_last_percent = start_percent
            self.progress_label.setText(
                f"{status} · %{start_percent} tamamlandı · %{100 - start_percent} kaldı"
            )
        self.btn_stop.setVisible(busy)
        self.btn_stop.setEnabled(busy)
        self.btn_stop.setText("Durdur")
        for widget in (self.btn_run, self.btn_scan, self.btn_preview):
            widget.setEnabled(not busy and self.epub_path is not None)

    def open_history(self) -> None:
        HistoryDialog(self).exec()

    def open_quality_report(self) -> None:
        target = self._last_output if self._last_output and self._last_output.exists() else None
        if target is None:
            record = last_record()
            if record and Path(record.get("output", "")).exists():
                target = Path(record["output"])
        if target is None:
            QMessageBox.information(self, "Rapor yok", "Önce bir EPUB çıktısı oluşturun.")
            return
        QualityDialog(target, self).exec()

    def log_line(self, text: str) -> None:
        self.log.appendPlainText(text)
        bar = self.log.verticalScrollBar()
        bar.setValue(bar.maximum())

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        """Let worker threads finish before Qt destroys the window."""
        threads = []
        for name in ("_thread", "_preload_thread", "_inspect_thread"):
            thread = getattr(self, name, None)
            if thread is not None and thread.isRunning():
                threads.append(thread)

        if threads:
            if self._cancel_event is not None:
                self._cancel_event.set()
            for thread in threads:
                thread.requestInterruption()
                thread.quit()

            still_running = [thread for thread in threads if not thread.wait(2500)]
            if still_running:
                # Keep the window alive until a non-cancellable network or
                # worker operation has emitted finished; this avoids Qt's
                # "QThread: Destroyed while thread is still running" crash.
                event.ignore()
                for thread in still_running:
                    thread.finished.connect(self.close)
                return

        super().closeEvent(event)


__all__ = ["MainWindow"]
