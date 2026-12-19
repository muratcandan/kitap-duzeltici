from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.user_dictionary import UserDictionary, save_user_dictionary


class DictionaryDialog(QDialog):
    """Manage the personal dictionary (protected words + fixed replacements)."""

    def __init__(self, dictionary: UserDictionary, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Kişisel sözlük")
        self.resize(620, 460)
        self.dictionary = dictionary
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout()
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("Sözlüğünüz")
        title.setObjectName("title")
        layout.addWidget(title)

        hint = QLabel(
            "Korunan kelimeler şüpheli sayılmaz; sabit düzeltmeler 0 token ile "
            "uygulanır. Özel isimler, terimler ve seri adları için idealdir."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        tabs = QTabWidget()
        tabs.addTab(self._build_protected(), "Korunan kelimeler")
        tabs.addTab(self._build_replacements(), "Sabit düzeltmeler")
        tabs.addTab(self._build_rejected(), "Kara liste")
        layout.addWidget(tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Kaydet")
        buttons.button(QDialogButtonBox.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("Vazgeç")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.setLayout(layout)

    # ---------- protected tab ----------
    def _build_protected(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 12, 10, 8)
        layout.setSpacing(8)

        row = QHBoxLayout()
        self.protected_input = QLineEdit()
        self.protected_input.setPlaceholderText("Örn. Raskolnikov")
        self.protected_input.returnPressed.connect(self._add_protected)
        add = _button("Ekle", self._add_protected)
        row.addWidget(self.protected_input, 1)
        row.addWidget(add)
        layout.addLayout(row)

        self.protected_list = QListWidget()
        self.protected_list.setSelectionMode(QAbstractItemView.SingleSelection)
        for word in self.dictionary.protected:
            self.protected_list.addItem(QListWidgetItem(word))
        layout.addWidget(self.protected_list, 1)

        delete = _button("Seçileni sil", self._delete_protected)
        layout.addWidget(delete, 0, alignment=__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AlignRight)
        return page

    def _add_protected(self) -> None:
        word = self.protected_input.text().strip()
        if self.dictionary.add_protected(word):
            self.protected_list.addItem(QListWidgetItem(word))
            self.protected_input.clear()

    def _delete_protected(self) -> None:
        item = self.protected_list.currentItem()
        if item is None:
            return
        self.dictionary.remove_protected(item.text())
        self.protected_list.takeItem(self.protected_list.row(item))

    # ---------- replacements tab ----------
    def _build_replacements(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 12, 10, 8)
        layout.setSpacing(8)

        row = QHBoxLayout()
        self.wrong_input = QLineEdit()
        self.wrong_input.setPlaceholderText("Yanlış (ör. kıtabı)")
        self.right_input = QLineEdit()
        self.right_input.setPlaceholderText("Doğru (ör. kitabı)")
        self.right_input.returnPressed.connect(self._add_replacement)
        add = _button("Ekle", self._add_replacement)
        row.addWidget(self.wrong_input, 1)
        row.addWidget(self.right_input, 1)
        row.addWidget(add)
        layout.addLayout(row)

        self.repl_table = QTableWidget(0, 2)
        self.repl_table.setHorizontalHeaderLabels(["Yanlış", "Doğru"])
        self.repl_table.verticalHeader().setVisible(False)
        self.repl_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.repl_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.repl_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.repl_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for wrong, right in self.dictionary.replacements:
            self._append_replacement_row(wrong, right)
        layout.addWidget(self.repl_table, 1)

        delete = _button("Seçileni sil", self._delete_replacement)
        layout.addWidget(delete, 0, alignment=__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AlignRight)
        return page

    def _append_replacement_row(self, wrong: str, right: str) -> None:
        row = self.repl_table.rowCount()
        self.repl_table.insertRow(row)
        self.repl_table.setItem(row, 0, QTableWidgetItem(wrong))
        self.repl_table.setItem(row, 1, QTableWidgetItem(right))

    def _add_replacement(self) -> None:
        wrong = self.wrong_input.text().strip()
        right = self.right_input.text().strip()
        if self.dictionary.add_replacement(wrong, right):
            self._append_replacement_row(wrong, right)
            self.wrong_input.clear()
            self.right_input.clear()

    def _delete_replacement(self) -> None:
        row = self.repl_table.currentRow()
        if row < 0:
            return
        wrong = self.repl_table.item(row, 0).text()
        self.dictionary.remove_replacement(wrong)
        self.repl_table.removeRow(row)

    def _build_rejected(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 12, 10, 8)
        layout.setSpacing(8)

        hint = QLabel(
            "Öğrenilen reddedilmiş düzeltmeler. Bir satırı seçip silerseniz o "
            "düzeltme bir sonraki taramada yeniden önerilebilir."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.rejected_list = QListWidget()
        self.rejected_list.setSelectionMode(QAbstractItemView.SingleSelection)
        for original, fixed in self.dictionary.rejected:
            self.rejected_list.addItem(QListWidgetItem(f"{original}  →  {fixed}"))
        layout.addWidget(self.rejected_list, 1)

        delete = _button("Seçileni sil", self._delete_rejected)
        layout.addWidget(delete, 0, alignment=__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AlignRight)
        return page

    def _delete_rejected(self) -> None:
        item = self.rejected_list.currentItem()
        if item is None:
            return
        text = item.text()
        if "  →  " in text:
            original, fixed = text.split("  →  ", 1)
            self.dictionary.remove_rejected(original, fixed)
        self.rejected_list.takeItem(self.rejected_list.row(item))

    def accept(self) -> None:
        save_user_dictionary(self.dictionary)
        super().accept()


def _button(text: str, callback) -> QWidget:
    from PySide6.QtWidgets import QPushButton

    btn = QPushButton(text)
    btn.clicked.connect(callback)
    return btn