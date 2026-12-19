"""Bölüm ve kitap geneli değişiklik önizlemesi ve onayı.

Kullanıcı, kitabına yazılmadan önce her düzeltmeyi görür. Sol panelde iki alan
vardır:
  * Akıllı görünümler: "En çok tekrarlayanlar (tüm kitap)", "Dikkat
    gerektirenler" ve "Tüm kitap". Tekrarlayan OCR hataları tek satırdan tüm
    kitapta onaylanabilir, reddedilebilir veya satır içinde düzenlenebilir.
  * Bölümler: Her bölüm ayrı ayrı incelenip tek tıkla seçilebilir.

Alt bağlam panelinde aynı hatanın kitaptaki tüm örnekleri arasında
Önceki / Sonraki düğmeleriyle gezilebilir.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Sequence, Set, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from core.models import FixProposal
from core.review import ChapterGroup, render_proposal_diff
from ui.theme import is_dark_mode

STATUS_LABELS = {
    "auto": "yerel",
    "cached": "önbellek",
    "accepted": "model",
    "rejected": "elendi",
    "unchanged": "değişmedi",
}

REASON_LABELS = {
    "real_word_confusion": "bağlam",
    "ocr_confusion": "OCR adayı",
    "ocr_pattern": "OCR biçimi",
    "not_in_dict": "sözlük dışı",
    "ocr_confusion_auto": "kesin OCR",
    "user_dict": "kişisel sözlük",
    "": "belirsiz",
}

SMART_FREQUENT = "__frequent__"
SMART_RISK = "__risk__"
SMART_ALL = "__all__"


def _reason_category(reason: str) -> str:
    if reason == "real_word_confusion":
        return "context"
    if reason in {"ocr_confusion", "ocr_pattern", "not_in_dict"}:
        return "ocr"
    if reason in {"ocr_confusion_auto", "user_dict"}:
        return "local"
    return "other"


@dataclass
class _Row:
    original: str
    fixed: str
    labels: str
    count: int
    ids: List[int]
    enabled: bool
    context: str
    status: str
    proposal: FixProposal
    review_priority: float
    reasons: Set[str]
    proposals: List[FixProposal] = field(default_factory=list)
    chapter_count: int = 1


class ProposalsDialog(QDialog):
    """Shows proposed fixes with book-wide smart views and per-chapter lists."""

    def __init__(
        self,
        proposals: Sequence[FixProposal],
        groups: Optional[Sequence[ChapterGroup]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Düzeltmeleri gözden geçir")
        self.resize(1120, 720)
        self.proposals: List[FixProposal] = [
            p for p in proposals if p.status != "unchanged"
        ]
        self._checked: Set[int] = {
            p.suspect_id for p in self.proposals if p.status != "rejected"
        }
        self._rows: List[_Row] = []
        self._grouping = True
        self._protected_words: Set[str] = set()
        self._fixed_pairs: Dict[str, str] = {}
        self._active_smart_view: Optional[str] = None
        self._example_index: int = 0
        self._groups: List[ChapterGroup] = self._prepare_groups(groups)
        if not self._groups:
            self._groups = [
                ChapterGroup(
                    key="all",
                    title="Kitap",
                    file_href="",
                    start_top=0,
                    proposals=list(self.proposals),
                )
            ]
        # Map each proposal's suspect_id -> chapter title for multi-chapter badges
        self._proposal_chapter: Dict[int, str] = {}
        for g in self._groups:
            for p in g.proposals:
                self._proposal_chapter[p.suspect_id] = g.title
        self._build()

    # ---------- setup ----------
    def _prepare_groups(
        self, groups: Optional[Sequence[ChapterGroup]]
    ) -> List[ChapterGroup]:
        if not groups:
            return []
        prepared: List[ChapterGroup] = []
        for group in groups:
            usable = [p for p in group.proposals if p.status != "unchanged"]
            if not usable:
                continue
            prepared.append(
                ChapterGroup(
                    key=group.key,
                    title=group.title,
                    file_href=group.file_href,
                    start_top=group.start_top,
                    is_chapter=group.is_chapter,
                    proposals=usable,
                )
            )
        return prepared

    def _valid_ids(self, group: ChapterGroup) -> Set[int]:
        return {
            p.suspect_id for p in group.proposals if p.status != "rejected"
        }

    def _all_ids(self) -> Set[int]:
        return {p.suspect_id for p in self.proposals if p.status != "rejected"}

    def _recurring_pair_count(self) -> int:
        counts: Dict[Tuple[str, str], int] = {}
        for p in self.proposals:
            if p.status == "rejected":
                continue
            key = (p.original_word, p.fixed_word)
            counts[key] = counts.get(key, 0) + 1
        return sum(1 for c in counts.values() if c >= 2)

    # ---------- UI ----------
    def _build(self) -> None:
        layout = QVBoxLayout()
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("Kitaba yazılmadan önce gözden geçirin")
        title.setObjectName("title")
        layout.addWidget(title)

        local = sum(1 for p in self.proposals if p.status == "auto")
        cached = sum(1 for p in self.proposals if p.status == "cached")
        model = sum(1 for p in self.proposals if p.status == "accepted")
        rejected = sum(1 for p in self.proposals if p.status == "rejected")
        recurring = self._recurring_pair_count()

        parts = [
            f"{len(self.proposals)} düzeltme, {len(self._groups)} bölüm: "
            f"{local} yerel (ücretsiz), {cached} önbellekten, {model} modelden."
        ]
        if recurring:
            parts.append(f"{recurring} farklı hata kitap genelinde birden fazla kez tekrarlıyor.")
        if rejected:
            parts.append(f"{rejected} tanesi güvenlik kontrolünde elendi.")
        self.summary = QLabel(" ".join(parts))
        self.summary.setObjectName("hint")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Kelime veya bölüm ara…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)
        self.group_toggle = QCheckBox("Aynı düzeltmeleri tek satırda topla")
        self.group_toggle.setChecked(True)
        self.group_toggle.setToolTip(
            "Aynı OCR hatası kaç kez geçerse geçsin tek satırda görünür; "
            "işaret kaldırınca tüm tekrarları birden atlanır."
        )
        self.group_toggle.stateChanged.connect(self._toggle_grouping)
        top.addWidget(self.search, 1)

        self.confidence_filter = QComboBox()
        self.confidence_filter.addItem("Tüm güven düzeyleri", 1.01)
        self.confidence_filter.addItem("Orta ve düşük (%70 altı)", 0.70)
        self.confidence_filter.addItem("Yalnızca düşük (%50 altı)", 0.50)
        self.confidence_filter.setToolTip("Öncelikle daha fazla insan kontrolü gerektiren önerileri gösterir.")
        self.confidence_filter.currentIndexChanged.connect(
            lambda _index: self._apply_filter(self.search.text())
        )
        top.addWidget(self.confidence_filter)

        self.reason_filter = QComboBox()
        self.reason_filter.addItem("Tüm hata türleri", "")
        self.reason_filter.addItem("Bağlam kararı gerekenler", "context")
        self.reason_filter.addItem("Belirsiz OCR / sözlük", "ocr")
        self.reason_filter.addItem("Kesin yerel düzeltmeler", "local")
        self.reason_filter.currentIndexChanged.connect(
            lambda _index: self._apply_filter(self.search.text())
        )
        self.reason_filter.setToolTip("Önerileri neden işaretlendiklerine göre süzer.")
        top.addWidget(self.reason_filter)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Sıra: okuma sırası", "reading")
        self.sort_combo.addItem("En çok tekrarlayanlar", "freq")
        self.sort_combo.addItem("En fazla dikkat gerektirenler", "risk")
        self.sort_combo.addItem("Önce en güvenli düzeltmeler", "safe")
        self.sort_combo.setToolTip(
            "Listeyi tekrar sayısına, risk düzeyine veya okuma sırasına göre dizer."
        )
        self.sort_combo.currentIndexChanged.connect(self._sort_changed)
        top.addWidget(self.sort_combo)
        top.addWidget(self.group_toggle)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        smart_label = QLabel("Kitap geneli görünümler")
        smart_label.setObjectName("section_label")
        left_layout.addWidget(smart_label)

        self.smart_list = QListWidget()
        self.smart_list.setObjectName("smart_list")
        self.smart_list.setMinimumWidth(260)
        self.smart_list.setMaximumHeight(124)
        self.smart_list.setAlternatingRowColors(False)
        for key, label, tip in (
            (
                SMART_FREQUENT,
                f"En çok tekrarlayanlar  ·  {recurring} grup",
                "Tüm kitapta birden fazla kez geçen hataları en sıktan aza sıralar; tek tıkla toplu düzeltin.",
            ),
            (
                SMART_RISK,
                "Önce kontrol edilmesi gerekenler",
                "Model kaynaklı ve bağlam kararı gerektiren tüm önerileri kitap genelinde toplar.",
            ),
            (
                SMART_ALL,
                f"Tüm kitap  ·  {len(self._all_ids())} düzeltme",
                "Kitaptaki tüm düzeltmeleri tek listede gösterir.",
            ),
        ):
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, key)
            item.setToolTip(tip)
            self.smart_list.addItem(item)
        self.smart_list.currentRowChanged.connect(self._smart_view_changed)
        left_layout.addWidget(self.smart_list)

        left_label = QLabel("Bölümler")
        left_label.setObjectName("section_label")
        left_layout.addWidget(left_label)
        self.chapter_list = QListWidget()
        self.chapter_list.setMinimumWidth(260)
        self.chapter_list.setAlternatingRowColors(False)
        self.chapter_list.currentRowChanged.connect(self._chapter_changed)
        self.chapter_list.itemChanged.connect(self._chapter_toggled)
        left_layout.addWidget(self.chapter_list, 1)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.chapter_title = QLabel()
        self.chapter_title.setObjectName("card_title")
        title_row.addWidget(self.chapter_title, 1)
        edit_hint = QLabel("İpucu: 'Sonra' hücresine çift tıklayarak düzeltmeyi düzenleyebilirsiniz.")
        edit_hint.setObjectName("hint")
        title_row.addWidget(edit_hint)
        right_layout.addLayout(title_row)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["", "Önce", "Sonra", "Kaynak", "Tekrar"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 34)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.currentCellChanged.connect(self._row_selected)
        self.table.cellDoubleClicked.connect(self._cell_double_clicked)
        right_layout.addWidget(self.table, 1)

        # Multi-example context navigator bar
        ctx_bar = QHBoxLayout()
        ctx_bar.setSpacing(8)
        self.ctx_meta = QLabel("Bağlam önizlemesi")
        self.ctx_meta.setObjectName("hint")
        self.btn_prev_example = QPushButton("◀ Önceki")
        self.btn_prev_example.setObjectName("ghost")
        self.btn_prev_example.setEnabled(False)
        self.btn_prev_example.clicked.connect(lambda: self._step_example(-1))
        self.btn_next_example = QPushButton("Sonraki ▶")
        self.btn_next_example.setObjectName("ghost")
        self.btn_next_example.setEnabled(False)
        self.btn_next_example.clicked.connect(lambda: self._step_example(1))
        ctx_bar.addWidget(self.ctx_meta, 1)
        ctx_bar.addWidget(self.btn_prev_example)
        ctx_bar.addWidget(self.btn_next_example)
        right_layout.addLayout(ctx_bar)

        self.context = QTextBrowser()
        self.context.setOpenExternalLinks(False)
        self.context.setFixedHeight(148)
        self.context.setPlaceholderText("Bağlamı görmek için bir satır seçin.")
        right_layout.addWidget(self.context)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([285, 800])
        layout.addWidget(splitter, 1)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        self.counter = QLabel()
        self.counter.setObjectName("hint")
        self.btn_edit_fix = QPushButton("Düzeltmeyi düzenle")
        self.btn_edit_fix.setObjectName("secondary")
        self.btn_edit_fix.setToolTip(
            "Seçili satırın önerilen doğru kelimesini değiştirir ve tüm eşleşen tekrarlara uygular."
        )
        self.btn_edit_fix.setEnabled(False)
        self.btn_edit_fix.clicked.connect(self._edit_selected_fix)

        self.btn_protect = QPushButton("Kelimeyi koru")
        self.btn_protect.setObjectName("secondary")
        self.btn_protect.setToolTip(
            "Seçili satırdaki kelimeyi korunan kelimelere ekler ve tüm kitaptaki işaretini kaldırır."
        )
        self.btn_protect.setEnabled(False)
        self.btn_protect.clicked.connect(self._protect_selected_word)

        self.btn_always_fix = QPushButton("Sabit düzeltme yap")
        self.btn_always_fix.setObjectName("secondary")
        self.btn_always_fix.setToolTip(
            "Seçili önce → sonra dönüşümünü kişisel sözlüğe sabit düzeltme olarak ekler."
        )
        self.btn_always_fix.setEnabled(False)
        self.btn_always_fix.clicked.connect(self._save_fixed_pair)

        btn_all = QPushButton("Tümünü seç")
        btn_all.setObjectName("ghost")
        btn_all.clicked.connect(lambda: self._set_all(True))
        btn_none = QPushButton("Hiçbirini seçme")
        btn_none.setObjectName("ghost")
        btn_none.clicked.connect(lambda: self._set_all(False))
        button_row.addWidget(self.counter)
        button_row.addStretch(1)
        button_row.addWidget(self.btn_edit_fix)
        button_row.addWidget(self.btn_protect)
        button_row.addWidget(self.btn_always_fix)
        button_row.addWidget(btn_all)
        button_row.addWidget(btn_none)
        layout.addLayout(button_row)

        kbd_bar = QLabel(
            "Klavye triyaj:  Space Onayla/Kaldır  ·  E Düzenle  ·  P Koru  ·  "
            "F Sabit düzeltme  ·  ← / → Diğer örnekler  ·  / Ara"
        )
        kbd_bar.setObjectName("kbd_hint")
        layout.addWidget(kbd_bar)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        ok = self.buttons.button(QDialogButtonBox.Ok)
        ok.setText("Seçilenleri uygula")
        ok.setObjectName("primary")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Vazgeç")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.setLayout(layout)
        self._rebuild_chapters()
        # Start on "En çok tekrarlayanlar" if there are recurring book-wide errors,
        # otherwise start on the first chapter.
        if recurring > 0 and len(self._groups) > 1:
            self.smart_list.setCurrentRow(0)
        elif self.chapter_list.count():
            self.chapter_list.setCurrentRow(0)
            self._chapter_changed(0)
        self._update_counter()

    # ---------- chapters & smart views ----------
    def _rebuild_chapters(self) -> None:
        self.chapter_list.blockSignals(True)
        self.chapter_list.clear()
        for index, group in enumerate(self._groups):
            count = len(self._valid_ids(group))
            kind = "" if group.is_chapter else "  ·  başlık"
            item = QListWidgetItem(
                f"{group.title}   ·   {count} değişiklik{kind}"
            )
            item.setData(Qt.UserRole, index)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            item.setToolTip(group.file_href)
            self.chapter_list.addItem(item)
        self.chapter_list.blockSignals(False)
        self._sync_chapter_states()

    def _current_group(self) -> Optional[ChapterGroup]:
        row = self.chapter_list.currentRow()
        if row < 0 or row >= len(self._groups):
            return None
        return self._groups[row]

    def _priority_global(self) -> bool:
        if self._active_smart_view is not None:
            return True
        return self.sort_combo.currentData() in {"risk", "safe", "freq"}

    def _global_group(self) -> ChapterGroup:
        return ChapterGroup(
            key="all",
            title="Tüm kitap",
            file_href="",
            start_top=0,
            proposals=list(self.proposals),
        )

    def _active_table_group(self) -> Optional[ChapterGroup]:
        if self._priority_global():
            return self._global_group()
        return self._current_group()

    def _smart_view_changed(self, row: int) -> None:
        if row < 0:
            return
        item = self.smart_list.item(row)
        if item is None:
            return
        view_key = str(item.data(Qt.UserRole) or "")
        self._active_smart_view = view_key
        # Clear chapter selection visually without losing checkboxes
        self.chapter_list.blockSignals(True)
        self.chapter_list.setCurrentRow(-1)
        self.chapter_list.blockSignals(False)

        self.sort_combo.blockSignals(True)
        if view_key == SMART_FREQUENT:
            idx = self.sort_combo.findData("freq")
            if idx >= 0:
                self.sort_combo.setCurrentIndex(idx)
            if not self.group_toggle.isChecked():
                self.group_toggle.blockSignals(True)
                self.group_toggle.setChecked(True)
                self.group_toggle.blockSignals(False)
            self.chapter_title.setText(
                f"En çok tekrarlayan hatalar — tüm kitap ({len(self._all_ids())} düzeltme)"
            )
        elif view_key == SMART_RISK:
            idx = self.sort_combo.findData("risk")
            if idx >= 0:
                self.sort_combo.setCurrentIndex(idx)
            self.chapter_title.setText(
                f"Önce kontrol edilmesi gerekenler — tüm kitap ({len(self._all_ids())} düzeltme)"
            )
        else:
            idx = self.sort_combo.findData("reading")
            if idx >= 0:
                self.sort_combo.setCurrentIndex(idx)
            self.chapter_title.setText(
                f"Tüm kitap — {len(self._all_ids())} düzeltme"
            )
        self.sort_combo.blockSignals(False)
        self._rebuild_table(self._global_group())

    def _chapter_changed(self, row: int) -> None:
        if row < 0 or row >= len(self._groups):
            if self._active_smart_view is not None:
                return
            self.chapter_title.setText("")
            self.table.setRowCount(0)
            self.context.clear()
            return
        self._active_smart_view = None
        self.smart_list.blockSignals(True)
        self.smart_list.setCurrentRow(-1)
        self.smart_list.blockSignals(False)
        # Switch sort back to reading if user clicked a specific chapter
        if self.sort_combo.currentData() in {"risk", "safe", "freq"}:
            self.sort_combo.blockSignals(True)
            idx = self.sort_combo.findData("reading")
            if idx >= 0:
                self.sort_combo.setCurrentIndex(idx)
            self.sort_combo.blockSignals(False)
        group = self._groups[row]
        self.chapter_title.setText(
            f"{group.title} — {len(self._valid_ids(group))} düzeltme"
        )
        self._rebuild_table(group)

    def _chapter_toggled(self, item: QListWidgetItem) -> None:
        index = item.data(Qt.UserRole)
        if index is None or index < 0 or index >= len(self._groups):
            return
        group = self._groups[index]
        ids = self._valid_ids(group)
        state = item.checkState()
        if state == Qt.Checked:
            self._checked.update(ids)
        elif state == Qt.Unchecked:
            self._checked.difference_update(ids)
        self._sync_chapter_states()
        active = self._active_table_group()
        if active is not None:
            self._rebuild_table(active)
        self._update_counter()

    def _sync_chapter_states(self) -> None:
        self.chapter_list.blockSignals(True)
        for index, group in enumerate(self._groups):
            item = self.chapter_list.item(index)
            if item is None:
                continue
            ids = self._valid_ids(group)
            chosen = ids & self._checked
            if not ids or not chosen:
                state = Qt.Unchecked
            elif chosen == ids:
                state = Qt.Checked
            else:
                state = Qt.PartiallyChecked
            item.setCheckState(state)
        self.chapter_list.blockSignals(False)

    # ---------- rows ----------
    def _make_rows(self, group: ChapterGroup, grouped: bool) -> List[_Row]:
        rows: List[_Row] = []
        usable = [p for p in group.proposals if p.status != "rejected"]
        if not grouped:
            for p in usable:
                rows.append(
                    _Row(
                        original=p.original_word,
                        fixed=p.fixed_word,
                        labels=STATUS_LABELS.get(p.status, p.status),
                        count=1,
                        ids=[p.suspect_id],
                        enabled=True,
                        context=p.context_snippet,
                        status=p.status,
                        proposal=p,
                        review_priority=self._review_priority(p),
                        reasons={p.reason},
                        proposals=[p],
                        chapter_count=1,
                    )
                )
            return self._sort_rows(rows)

        groups: Dict[Tuple[str, str], List[FixProposal]] = {}
        for p in usable:
            groups.setdefault((p.original_word, p.fixed_word), []).append(p)

        for (original, fixed), items in groups.items():
            statuses = {p.status for p in items}
            if len(statuses) == 1:
                label = STATUS_LABELS.get(items[0].status, items[0].status)
            else:
                label = "karışık"
            chapters = {
                self._proposal_chapter.get(p.suspect_id, p.file_href) for p in items
            }
            rows.append(
                _Row(
                    original=original,
                    fixed=fixed,
                    labels=label,
                    count=len(items),
                    ids=[p.suspect_id for p in items],
                    enabled=True,
                    context=items[0].context_snippet,
                    status="mixed" if len(statuses) > 1 else items[0].status,
                    proposal=items[0],
                    review_priority=min(self._review_priority(p) for p in items),
                    reasons={p.reason for p in items},
                    proposals=list(items),
                    chapter_count=len(chapters),
                )
            )
        return self._sort_rows(rows)

    def _sort_rows(self, rows: List[_Row]) -> List[_Row]:
        mode = self.sort_combo.currentData() if hasattr(self, "sort_combo") else "reading"
        if mode == "freq":
            return sorted(
                rows,
                key=lambda row: (-row.count, -row.chapter_count, row.review_priority, row.proposal.suspect_id),
            )
        if mode == "risk":
            return sorted(rows, key=lambda row: (row.review_priority, -row.count, row.proposal.suspect_id))
        if mode == "safe":
            return sorted(rows, key=lambda row: (-row.review_priority, -row.count, row.proposal.suspect_id))
        return sorted(rows, key=lambda row: row.proposal.suspect_id)

    @staticmethod
    def _review_priority(proposal: FixProposal) -> float:
        """Lower score means "check first"."""
        source_weight = {
            "accepted": 0.20,
            "cached": 0.42,
            "auto": 0.82,
        }.get(proposal.status, 0.55)
        reason_weight = {
            "real_word_confusion": -0.16,
            "ocr_confusion": 0.00,
            "ocr_pattern": 0.02,
            "not_in_dict": 0.06,
            "user_dict": 0.18,
        }.get(proposal.reason, 0.04)
        similarity = SequenceMatcher(
            None, proposal.original_word.lower(), proposal.fixed_word.lower()
        ).ratio()
        edit_weight = (1.0 - similarity) * 0.18
        return source_weight + reason_weight + edit_weight

    def _sort_changed(self) -> None:
        mode = self.sort_combo.currentData()
        if mode == "freq" and not self.group_toggle.isChecked():
            self.group_toggle.blockSignals(True)
            self.group_toggle.setChecked(True)
            self.group_toggle.blockSignals(False)
        group = self._active_table_group()
        if group is not None:
            if self._priority_global():
                label = (
                    "En çok tekrarlayan hatalar — tüm kitap"
                    if mode == "freq"
                    else f"Tüm kitap — {len(self._all_ids())} düzeltme · bölüm sırasından bağımsız"
                )
                self.chapter_title.setText(label)
            self._rebuild_table(group)

    def _rebuild_table(self, group: ChapterGroup) -> None:
        self.table.setRowCount(0)
        self._rows = self._make_rows(group, self.group_toggle.isChecked())
        is_global = self._priority_global()
        for row_index, row in enumerate(self._rows):
            self.table.insertRow(row_index)

            check = QCheckBox()
            check.setChecked(bool(set(row.ids) & self._checked))
            check.setStyleSheet("background: transparent;")
            check.stateChanged.connect(
                lambda state, r=row_index: self._row_toggled(r, state)
            )
            holder = QHBoxLayout()
            holder.setContentsMargins(6, 0, 0, 0)
            holder.addWidget(check)
            holder.addStretch(1)
            wrapper = QWidget()
            wrapper.setStyleSheet("background: transparent;")
            wrapper.setLayout(holder)
            self.table.setCellWidget(row_index, 0, wrapper)

            before = QTableWidgetItem(row.original)
            after = QTableWidgetItem(row.fixed)
            reason_text = ", ".join(
                sorted({REASON_LABELS.get(reason, reason or "belirsiz") for reason in row.reasons})
            )
            source = QTableWidgetItem(
                f"{row.labels} · {reason_text} · %{round(row.proposal.confidence * 100)}"
            )
            dark = is_dark_mode()
            if row.status == "auto":
                source.setForeground(QColor("#4ADE80" if dark else "#15803D"))
            elif row.status == "cached":
                source.setForeground(QColor("#60A5FA" if dark else "#1D4ED8"))
            elif row.status == "accepted":
                source.setForeground(QColor("#FBBF24" if dark else "#B45309"))
            bold_font = QFont(self.font())
            bold_font.setBold(True)
            after.setFont(bold_font)
            after.setForeground(QColor("#93C5FD" if dark else "#1D4ED8"))
            if row.count == 1:
                count_text = "1"
            elif is_global and row.chapter_count > 1:
                count_text = f"{row.count}× ({row.chapter_count} böl.)"
            else:
                count_text = f"{row.count}×"
            count = QTableWidgetItem(count_text)
            count.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if row.context:
                before.setToolTip(row.context)
                after.setToolTip(f"{row.context}\n\nDüzenlemek için çift tıklayın.")
            source.setToolTip(
                "Karışık: aynı düzeltmenin bir kısmı yerel, bir kısmı modelden."
                if row.status == "mixed"
                else ""
            )
            self.table.setItem(row_index, 1, before)
            self.table.setItem(row_index, 2, after)
            self.table.setItem(row_index, 3, source)
            self.table.setItem(row_index, 4, count)

        self._apply_filter(self.search.text())
        self._update_counter()
        if self._rows:
            self.table.setCurrentCell(0, 1)
            self._row_selected(0, 1, -1, -1)

    def _checkbox_at(self, row: int) -> Optional[QCheckBox]:
        wrapper = self.table.cellWidget(row, 0)
        if wrapper is None:
            return None
        return wrapper.findChild(QCheckBox)

    def _row_toggled(self, row_index: int, state: int) -> None:
        if row_index < 0 or row_index >= len(self._rows):
            return
        row = self._rows[row_index]
        if state:
            self._checked.update(row.ids)
        else:
            self._checked.difference_update(row.ids)
        self._sync_chapter_states()
        self._update_counter()

    def _render_active_example(self, row: _Row) -> None:
        examples = row.proposals or [row.proposal]
        total = len(examples)
        self._example_index = max(0, min(self._example_index, total - 1))
        active = examples[self._example_index]
        chapter_name = self._proposal_chapter.get(active.suspect_id, active.file_href)
        if total > 1:
            self.ctx_meta.setText(
                f"Örnek {self._example_index + 1} / {total}  ·  {chapter_name}"
            )
        else:
            self.ctx_meta.setText(f"Bağlam  ·  {chapter_name}")
        self.btn_prev_example.setEnabled(total > 1 and self._example_index > 0)
        self.btn_next_example.setEnabled(total > 1 and self._example_index < total - 1)
        self.context.setHtml(render_proposal_diff(active, dark=is_dark_mode()))

    def _step_example(self, delta: int) -> None:
        row = self._current_row_obj()
        if row is None:
            return
        self._example_index += delta
        self._render_active_example(row)

    def _row_selected(
        self, current_row: int, _current_col: int, _prev_row: int, _prev_col: int
    ) -> None:
        if current_row < 0 or current_row >= len(self._rows):
            self.btn_edit_fix.setEnabled(False)
            self.btn_protect.setEnabled(False)
            self.btn_always_fix.setEnabled(False)
            self.btn_prev_example.setEnabled(False)
            self.btn_next_example.setEnabled(False)
            self.ctx_meta.setText("Bağlam önizlemesi")
            return
        row = self._rows[current_row]
        self._example_index = 0
        self.btn_edit_fix.setEnabled(True)
        self.btn_protect.setEnabled(True)
        self.btn_always_fix.setEnabled(bool(row.fixed and row.fixed != row.original))
        self._render_active_example(row)

    def _cell_double_clicked(self, row_index: int, col: int) -> None:
        if col == 2 and 0 <= row_index < len(self._rows):
            self.table.setCurrentCell(row_index, col)
            self._edit_selected_fix()

    def _edit_selected_fix(self) -> None:
        row = self._current_row_obj()
        if row is None:
            return
        # Count how many matching occurrences exist across the whole book
        book_matches = [
            p
            for p in self.proposals
            if p.original_word == row.original
            and p.fixed_word == row.fixed
            and p.status != "rejected"
        ]
        prompt = (
            f"'{row.original}' kelimesi için yeni düzeltmeyi yazın.\n"
            f"Kitap genelinde {len(book_matches)} eşleşen yere uygulanır:"
        )
        new_text, ok = QInputDialog.getText(
            self,
            "Düzeltmeyi düzenle",
            prompt,
            QLineEdit.Normal,
            row.fixed,
        )
        if not ok:
            return
        cleaned = new_text.strip()
        if not cleaned or cleaned == row.fixed:
            return
        for p in book_matches:
            p.fixed_word = cleaned
            self._checked.add(p.suspect_id)
        self._sync_chapter_states()
        group = self._active_table_group()
        if group is not None:
            self._rebuild_table(group)
        self._update_counter()

    def _current_row_obj(self) -> Optional[_Row]:
        idx = self.table.currentRow()
        if idx < 0 or idx >= len(self._rows):
            return None
        return self._rows[idx]

    def _protect_selected_word(self) -> None:
        row = self._current_row_obj()
        if row is None:
            return
        word = row.original.strip()
        if not word:
            return
        self._protected_words.add(word)
        matching_ids = {
            p.suspect_id
            for p in self.proposals
            if p.original_word.lower() == word.lower()
        }
        self._checked.difference_update(matching_ids)
        self._sync_chapter_states()
        group = self._active_table_group()
        if group is not None:
            self._rebuild_table(group)
        self._update_counter()

    def _save_fixed_pair(self) -> None:
        row = self._current_row_obj()
        if row is None or not row.fixed or row.fixed == row.original:
            return
        self._fixed_pairs[row.original] = row.fixed
        matching_ids = {
            p.suspect_id
            for p in self.proposals
            if p.original_word == row.original
            and p.fixed_word == row.fixed
            and p.status != "rejected"
        }
        self._checked.update(matching_ids)
        self._sync_chapter_states()
        group = self._active_table_group()
        if group is not None:
            self._rebuild_table(group)
        self._update_counter()

    def _toggle_grouping(self) -> None:
        group = self._active_table_group()
        if group is not None:
            self._rebuild_table(group)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if self.search.hasFocus():
            if event.key() == Qt.Key_Escape:
                self.table.setFocus()
                return
            super().keyPressEvent(event)
            return
        key = event.key()
        if key == Qt.Key_Slash:
            self.search.setFocus()
            self.search.selectAll()
            return
        row_idx = self.table.currentRow()
        if 0 <= row_idx < len(self._rows):
            if key == Qt.Key_Space:
                cb = self._checkbox_at(row_idx)
                if cb is not None:
                    cb.setChecked(not cb.isChecked())
                return
            if key == Qt.Key_E:
                self._edit_selected_fix()
                return
            if key == Qt.Key_P:
                self._protect_selected_word()
                return
            if key == Qt.Key_F:
                self._save_fixed_pair()
                return
            if key in (Qt.Key_Left, Qt.Key_BracketLeft):
                self._step_example(-1)
                return
            if key in (Qt.Key_Right, Qt.Key_BracketRight):
                self._step_example(1)
                return
        super().keyPressEvent(event)

    # ---------- selection ----------
    def _set_all(self, checked: bool) -> None:
        if checked:
            self._checked.update(self._all_ids())
        else:
            self._checked.clear()
        self._sync_chapter_states()
        group = self._active_table_group()
        if group is not None:
            self._rebuild_table(group)
        self._update_counter()

    def _update_counter(self) -> None:
        total = len(self._all_ids())
        selected = len(self._checked & self._all_ids())
        chapter_total = len(self._groups)
        chapter_selected = sum(
            1 for g in self._groups if self._valid_ids(g) & self._checked
        )
        self.counter.setText(
            f"{selected} / {total} düzeltme seçili · "
            f"{chapter_selected} / {chapter_total} bölümde seçim var"
        )
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(selected > 0)

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().lower()
        maximum = float(self.confidence_filter.currentData() or 1.01)
        reason_category = str(self.reason_filter.currentData() or "")
        # Filter the chapter list first; hide chapters with no matching change.
        self.chapter_list.blockSignals(True)
        for index, group in enumerate(self._groups):
            item = self.chapter_list.item(index)
            if item is None:
                continue
            if self._priority_global():
                item.setHidden(False)
                continue
            matches = not needle or needle in group.title.lower()
            if not matches:
                for p in group.proposals:
                    if p.confidence > maximum:
                        continue
                    if reason_category and _reason_category(p.reason) != reason_category:
                        continue
                    if needle in p.original_word.lower() or needle in p.fixed_word.lower():
                        matches = True
                        break
            if not needle:
                matches = any(
                    p.confidence <= maximum
                    and (not reason_category or _reason_category(p.reason) == reason_category)
                    for p in group.proposals
                )
            item.setHidden(not matches)
        self.chapter_list.blockSignals(False)

        current = self.chapter_list.currentRow()
        item = self.chapter_list.item(current) if current >= 0 else None
        if needle and item is not None and item.isHidden() and self._active_smart_view is None:
            for index in range(self.chapter_list.count()):
                if not self.chapter_list.item(index).isHidden():
                    self.chapter_list.setCurrentRow(index)
                    break

        for index, row in enumerate(self._rows):
            haystack = f"{row.original} {row.fixed}".lower()
            reason_matches = not reason_category or any(
                _reason_category(reason) == reason_category for reason in row.reasons
            )
            self.table.setRowHidden(
                index,
                row.proposal.confidence > maximum
                or not reason_matches
                or (bool(needle) and needle not in haystack),
            )

    # ---------- result ----------
    def selected_ids(self) -> Set[int]:
        return set(self._checked & self._all_ids())

    def protected_words(self) -> Set[str]:
        return set(self._protected_words)

    def fixed_pairs(self) -> Dict[str, str]:
        return dict(self._fixed_pairs)
