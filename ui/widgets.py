"""Modern Studio UI custom widgets (radial health gauge, KPI cards, presets, command palette)."""
from __future__ import annotations

from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.book_inspector import BookInspection
from ui.icons import svg_icon, svg_pixmap
from ui.theme import is_dark_mode, repolish


class ScoreRingWidget(QWidget):
    """Anti-aliased circular OCR Health Score gauge (0–100)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._score: Optional[int] = None
        self.setFixedSize(96, 96)

    def set_score(self, score: Optional[int]) -> None:
        self._score = None if score is None else max(0, min(100, int(score)))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        dark = self.palette().color(QPalette.Window).lightness() < 128 or is_dark_mode()
        w, h = self.width(), self.height()
        margin = 9
        rect = QRectF(margin, margin, w - margin * 2, h - margin * 2)

        track_color = QColor("#272D3D") if dark else QColor("#E2E8F0")
        track_pen = QPen(track_color, 8, Qt.SolidLine, Qt.RoundCap)
        painter.setPen(track_pen)
        painter.drawEllipse(rect)

        if self._score is not None:
            if self._score >= 88:
                arc_color = QColor("#22C55E") if dark else QColor("#16A34A")
            elif self._score >= 68:
                arc_color = QColor("#60A5FA") if dark else QColor("#2563EB")
            elif self._score >= 48:
                arc_color = QColor("#F59E0B") if dark else QColor("#D97706")
            else:
                arc_color = QColor("#F87171") if dark else QColor("#DC2626")

            arc_pen = QPen(arc_color, 8, Qt.SolidLine, Qt.RoundCap)
            painter.setPen(arc_pen)
            span = -int(round((self._score / 100.0) * 360 * 16))
            painter.drawArc(rect, 90 * 16, span)

        # Center text
        fg = QColor("#F8FAFC") if dark else QColor("#0F172A")
        muted = QColor("#94A3B8") if dark else QColor("#64748B")
        painter.setPen(fg)
        num_font = QFont(self.font())
        num_font.setPixelSize(22)
        num_font.setBold(True)
        painter.setFont(num_font)
        label_text = "—" if self._score is None else str(self._score)
        painter.drawText(
            QRectF(0, 20, w, 34),
            Qt.AlignHCenter | Qt.AlignVCenter,
            label_text,
        )

        painter.setPen(muted)
        sub_font = QFont(self.font())
        sub_font.setPixelSize(10)
        sub_font.setWeight(QFont.DemiBold)
        painter.setFont(sub_font)
        painter.drawText(
            QRectF(0, 52, w, 18),
            Qt.AlignHCenter | Qt.AlignVCenter,
            "/ 100",
        )
        painter.end()


class CoverPreviewWidget(QLabel):
    """Displays a crisp rounded EPUB cover thumbnail or a sleek vector placeholder."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(78, 112)
        self.setAlignment(Qt.AlignCenter)
        self.setObjectName("cover_box")
        self._cover_bytes: Optional[bytes] = None
        self.render_placeholder()

    def render_placeholder(self) -> None:
        self._cover_bytes = None
        color = "#60A5FA" if is_dark_mode() else "#2563EB"
        self.setPixmap(svg_pixmap("book", color, size=32, stroke_width=1.6))

    def set_cover_bytes(self, data: Optional[bytes]) -> None:
        self._cover_bytes = data
        if not data:
            self.render_placeholder()
            return
        px = QPixmap()
        if not px.loadFromData(data):
            self.render_placeholder()
            return
        scaled = px.scaled(
            self.width() * 2,
            self.height() * 2,
            Qt.KeepAspectRatioByExpanding,
            Qt.SmoothTransformation,
        )
        # Center crop with rounded corners
        cx = max(0, (scaled.width() - self.width() * 2) // 2)
        cy = max(0, (scaled.height() - self.height() * 2) // 2)
        cropped = scaled.copy(cx, cy, self.width() * 2, self.height() * 2)

        rounded = QPixmap(self.width() * 2, self.height() * 2)
        rounded.setDevicePixelRatio(2)
        rounded.fill(Qt.transparent)
        painter = QPainter(rounded)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, self.width(), self.height()), 8, 8)
        painter.setClipPath(path)
        painter.drawPixmap(QRectF(0, 0, self.width(), self.height()), cropped, QRectF(cropped.rect()))
        painter.end()
        self.setPixmap(rounded)

    def refresh_theme(self) -> None:
        if self._cover_bytes:
            self.set_cover_bytes(self._cover_bytes)
        else:
            self.render_placeholder()


class KpiTile(QFrame):
    """Modular Bento KPI card with big tabular number and subtle accent label."""

    def __init__(self, title: str, accent: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("kpi_card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 13, 16, 13)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color: {accent}; font-size: 9px;")
        self.title_label = QLabel(title)
        self.title_label.setObjectName("kpi_label")
        top.addWidget(self.dot)
        top.addWidget(self.title_label, 1)
        layout.addLayout(top)

        self.value_label = QLabel("—")
        self.value_label.setObjectName("kpi_value")
        layout.addWidget(self.value_label)

        self.sub_label = QLabel("Henüz veri yok")
        self.sub_label.setObjectName("hint")
        layout.addWidget(self.sub_label)

    def set_metric(self, value: str, subtitle: str) -> None:
        self.value_label.setText(value)
        self.sub_label.setText(subtitle)


class PresetTile(QFrame):
    """Clickable Studio preset card (Hızlı, Dengeli, En İsabetli, Sadece Sözlük)."""

    clicked = Signal()

    def __init__(
        self,
        key: str,
        icon_name: str,
        title: str,
        subtitle: str,
        badge: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.preset_key = key
        self._icon_name = icon_name
        self._checked = False
        self.setObjectName("preset_tile")
        self.setProperty("selected", False)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(82)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 12, 15, 12)
        layout.setSpacing(5)

        top = QHBoxLayout()
        top.setSpacing(8)
        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(18, 18)
        self._title_lbl = QLabel(title)
        self._title_lbl.setObjectName("preset_title")
        top.addWidget(self._icon_lbl)
        top.addWidget(self._title_lbl, 1)
        if badge:
            badge_lbl = QLabel(badge)
            badge_lbl.setObjectName("preset_badge")
            top.addWidget(badge_lbl)
        layout.addLayout(top)

        self._sub_lbl = QLabel(subtitle)
        self._sub_lbl.setObjectName("hint")
        self._sub_lbl.setWordWrap(True)
        layout.addWidget(self._sub_lbl)
        self.refresh_theme()

    def isChecked(self) -> bool:  # noqa: N802 - Qt naming parity
        return self._checked

    def setChecked(self, checked: bool) -> None:  # noqa: N802 - Qt naming parity
        self._checked = bool(checked)
        self.setProperty("selected", self._checked)
        repolish(self)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def refresh_theme(self) -> None:
        color = "#60A5FA" if is_dark_mode() else "#2563EB"
        self._icon_lbl.setPixmap(svg_pixmap(self._icon_name, color, size=16))


class BookHealthCard(QFrame):
    """Bento card showing the animated OCR Health Score ring and diagnostic pills."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("OCR Sağlık Karnesi")
        title.setObjectName("card_title")
        self.grade_pill = QLabel("Kitap bekleniyor")
        self.grade_pill.setObjectName("soft_pill")
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.grade_pill)
        layout.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        self.ring = ScoreRingWidget()
        body.addWidget(self.ring, 0, Qt.AlignVCenter)

        stats_col = QVBoxLayout()
        stats_col.setSpacing(5)
        self.detail_line1 = QLabel("Bir EPUB seçtiğinizde anlık OCR analizi yapılır.")
        self.detail_line1.setObjectName("hint")
        self.detail_line1.setWordWrap(True)
        self.detail_line2 = QLabel("")
        self.detail_line2.setObjectName("hint")
        self.detail_line2.setWordWrap(True)
        self.detail_line3 = QLabel("")
        self.detail_line3.setObjectName("hint")
        self.detail_line3.setWordWrap(True)
        stats_col.addWidget(self.detail_line1)
        stats_col.addWidget(self.detail_line2)
        stats_col.addWidget(self.detail_line3)
        stats_col.addStretch(1)
        body.addLayout(stats_col, 1)
        layout.addLayout(body)

    def clear_inspection(self) -> None:
        self.ring.set_score(None)
        self.grade_pill.setText("Kitap bekleniyor")
        self.detail_line1.setText("Bir EPUB seçtiğinizde anlık OCR analizi yapılır.")
        self.detail_line2.setText("")
        self.detail_line3.setText("")

    def set_inspection(self, info: BookInspection) -> None:
        self.ring.set_score(info.health_score)
        self.grade_pill.setText(info.health_grade)
        self.detail_line1.setText(
            f"Rakam/harf hatası: {info.digit_ocr_hits:,}  ·  Büyük/küçük kayma: {info.mixed_case_hits:,}"
        )
        self.detail_line2.setText(
            f"Satır tireleri: {info.hyphen_hits:,}  ·  Boş sayfa no: {info.stray_page_hits:,}"
        )
        self.detail_line3.setText(
            f"Tipografi/boşluk sinyali: {info.typography_hits:,}  ·  EPUB {info.epub_version}"
        )


class CommandPaletteDialog(QDialog):
    """Linear/Raycast-style Cmd+K quick action palette."""

    def __init__(
        self,
        actions: List[Tuple[str, str, str, Callable[[], None]]],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Hızlı Komut Paleti")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setMinimumWidth(520)
        self.setMaximumHeight(420)
        self._actions = actions
        self._filtered: List[Tuple[str, str, str, Callable[[], None]]] = list(actions)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = QFrame()
        frame.setObjectName("palette_frame")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(10)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Komut veya işlem ara… (ESC ile kapat)")
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._run_selected)
        layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.itemActivated.connect(lambda _item: self._run_selected())
        layout.addWidget(self.list, 1)

        hint = QLabel("↑↓ gezin  ·  Enter çalıştır  ·  Esc kapat")
        hint.setObjectName("hint")
        layout.addWidget(hint)
        outer.addWidget(frame)
        self._filter("")
        self.search.setFocus()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if event.key() == Qt.Key_Down:
            row = min(self.list.count() - 1, self.list.currentRow() + 1)
            self.list.setCurrentRow(row)
            return
        if event.key() == Qt.Key_Up:
            row = max(0, self.list.currentRow() - 1)
            self.list.setCurrentRow(row)
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._run_selected()
            return
        super().keyPressEvent(event)

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        self.list.clear()
        self._filtered = []
        icon_color = "#93C5FD" if is_dark_mode() else "#2563EB"
        for icon_name, label, hint, callback in self._actions:
            if needle and needle not in f"{label} {hint}".lower():
                continue
            self._filtered.append((icon_name, label, hint, callback))
            item = QListWidgetItem(f"{label}   —   {hint}")
            item.setIcon(svg_icon(icon_name, icon_color, size=16))
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _run_selected(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self._filtered):
            cb = self._filtered[row][3]
            self.accept()
            cb()
