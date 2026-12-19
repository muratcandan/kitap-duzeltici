from __future__ import annotations

import sys
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QWidget

ACCENT = "#2563EB"
ACCENT_DARK = "#3B82F6"
ACCENT_HOVER = "#1D4ED8"
ACCENT_SOFT = "#EFF6FF"
SUCCESS = "#16A34A"
WARNING = "#D97706"
DANGER = "#DC2626"

MODE_SYSTEM = "system"
MODE_LIGHT = "light"
MODE_DARK = "dark"
THEME_MODES = (MODE_SYSTEM, MODE_LIGHT, MODE_DARK)
THEME_LABELS = {
    MODE_SYSTEM: "Sistemle aynı",
    MODE_LIGHT: "Açık tema",
    MODE_DARK: "Koyu tema",
}
_forced_mode = MODE_SYSTEM
_font_scale = 1.0

_FONT_STACK = '-apple-system, "SF Pro Text", "SF Pro Display", "Helvetica Neue", "Segoe UI", sans-serif'

_LIGHT = """
* {
    font-family: %(font_stack)s;
    font-size: %(base_font)s;
}
QWidget { background: #F3F5F9; color: #0F172A; }
QMainWindow, QDialog { background: #F3F5F9; }
QScrollArea#main_scroll { border: none; background: transparent; }
QLabel { background: transparent; }

QLabel#title { font-size: 20px; font-weight: 700; color: #0F172A; letter-spacing: -0.2px; }
QLabel#hero_title { font-size: 25px; font-weight: 700; color: #0F172A; letter-spacing: -0.4px; }
QLabel#eyebrow {
    color: %(accent)s;
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 1.4px;
}
QLabel#subtitle { font-size: 12.5px; color: #475569; }
QLabel#status { color: #334155; font-weight: 500; }
QLabel#hint { color: #64748B; font-size: 12px; }
QLabel#section_label { color: #0F172A; font-size: 12.5px; font-weight: 600; }

QFrame#hero {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:1,
        stop:0 #FFFFFF,
        stop:0.65 #F8FAFF,
        stop:1 #EEF4FF
    );
    border: 1px solid rgba(37, 99, 235, 0.16);
    border-radius: 16px;
}
QFrame#status_bar {
    background: rgba(255, 255, 255, 0.94);
    border: 1px solid rgba(15, 23, 42, 0.08);
    border-radius: 12px;
}
QLabel#status_dot { font-size: 11px; }

QGroupBox {
    background: #FFFFFF;
    border: 1px solid rgba(15, 23, 42, 0.08);
    border-radius: 14px;
    margin-top: 14px;
    padding: 16px 14px 14px 14px;
    font-weight: 600;
}
QGroupBox#card, QFrame#card {
    background: #FFFFFF;
    border: 1px solid rgba(15, 23, 42, 0.09);
    border-radius: 14px;
}
QLabel#card_title {
    color: #0F172A;
    font-size: 13.5px;
    font-weight: 700;
}

QFrame#workflow_pill {
    background: rgba(15, 23, 42, 0.045);
    border: 1px solid rgba(15, 23, 42, 0.06);
    border-radius: 12px;
    padding: 3px;
}
QLabel#workflow_step {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    color: #64748B;
    padding: 6px 12px;
    font-weight: 600;
    font-size: 12px;
}
QLabel#workflow_step[state="active"] {
    background: #FFFFFF;
    border-color: rgba(37, 99, 235, 0.22);
    color: %(accent)s;
}
QLabel#workflow_step[state="done"] {
    background: #ECFDF5;
    border-color: rgba(22, 163, 74, 0.28);
    color: #15803D;
}
QGroupBox#card::title { color: #0F172A; }
QGroupBox::title {
    subcontrol-origin: margin;
    left: 14px;
    top: 2px;
    padding: 0 6px;
    color: #334155;
    background: transparent;
}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {
    background: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 10px;
    padding: 7px 11px;
    selection-background-color: %(accent_soft)s;
    selection-color: #0F172A;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {
    border: 2px solid %(accent)s;
}
QLineEdit[dropActive="true"] {
    border: 2px dashed %(accent)s;
    background: %(accent_soft)s;
}
QLineEdit:read-only { background: #F8FAFC; color: #334155; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
    background: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 10px;
    padding: 4px;
    selection-background-color: %(accent_soft)s;
    selection-color: #0F172A;
    outline: none;
}

QPushButton {
    background: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 10px;
    padding: 7px 15px;
    color: #0F172A;
    font-weight: 500;
    min-height: 18px;
}
QPushButton:hover { background: #F8FAFC; border-color: #94A3B8; }
QPushButton:pressed { background: #E2E8F0; }
QPushButton:focus { border: 2px solid %(accent)s; }
QPushButton:disabled { color: #94A3B8; background: #F1F5F9; border-color: #E2E8F0; }
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #3B82F6, stop:1 %(accent)s);
    border: 1px solid %(accent)s;
    color: #FFFFFF;
    font-weight: 600;
    padding: 8px 20px;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 %(accent)s, stop:1 %(accent_hover)s);
    border-color: %(accent_hover)s;
}
QPushButton#primary:disabled { background: #93C5FD; border-color: #93C5FD; color: #FFFFFF; }
QPushButton#secondary {
    background: #F8FAFC;
    border: 1px solid #CBD5E1;
    color: #0F172A;
}
QPushButton#secondary:hover { background: #EFF6FF; border-color: rgba(37, 99, 235, 0.35); color: #1D4ED8; }
QPushButton#ghost {
    background: transparent;
    border: 1px solid transparent;
    color: #475569;
    padding: 6px 10px;
}
QPushButton#ghost:hover { background: rgba(15, 23, 42, 0.06); color: #0F172A; }
QPushButton#pill_nav {
    background: rgba(255, 255, 255, 0.9);
    border: 1px solid rgba(15, 23, 42, 0.11);
    border-radius: 16px;
    padding: 5px 13px;
    color: #0F172A;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#pill_nav:hover { background: #FFFFFF; border-color: %(accent)s; color: %(accent)s; }
QPushButton#engine_badge {
    background: rgba(37, 99, 235, 0.08);
    border: 1px solid rgba(37, 99, 235, 0.22);
    border-radius: 15px;
    padding: 4px 12px;
    color: #1D4ED8;
    font-size: 11.5px;
    font-weight: 600;
}
QPushButton#engine_badge:hover {
    background: rgba(37, 99, 235, 0.14);
    border-color: %(accent)s;
}

QPushButton#option_toggle {
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 11px;
    padding: 8px 13px;
    text-align: left;
    color: #334155;
    font-weight: 500;
}
QPushButton#option_toggle:hover { background: #F1F5F9; border-color: #CBD5E1; }
QPushButton#option_toggle:checked {
    background: %(accent_soft)s;
    border: 1px solid rgba(37, 99, 235, 0.45);
    color: #1D4ED8;
    font-weight: 600;
}
QPushButton#option_toggle:disabled {
    color: #94A3B8;
    background: #F1F5F9;
    border-color: #E2E8F0;
}

QPlainTextEdit#log {
    background: #FFFFFF;
    border: 1px solid rgba(15, 23, 42, 0.08);
    border-radius: 12px;
    padding: 10px 12px;
    color: #1E293B;
    selection-background-color: %(accent_soft)s;
    selection-color: #0F172A;
}

QProgressBar {
    background: #E2E8F0;
    border: none;
    border-radius: 4px;
    height: 7px;
    text-align: center;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3B82F6, stop:1 #2563EB);
    border-radius: 4px;
}

QStatusBar { background: transparent; }
QSplitter::handle { background: transparent; width: 8px; }
QListWidget {
    background: #FFFFFF;
    border: 1px solid rgba(15, 23, 42, 0.09);
    border-radius: 12px;
    padding: 5px;
    outline: none;
}
QListWidget#smart_list {
    background: #F8FAFF;
    border: 1px solid rgba(37, 99, 235, 0.16);
}
QListWidget::item { padding: 7px 9px; border-radius: 8px; }
QListWidget::item:hover { background: rgba(15, 23, 42, 0.04); }
QListWidget::item:selected { background: %(accent_soft)s; color: #1D4ED8; font-weight: 600; }

QTableWidget, QTableView {
    background: #FFFFFF;
    alternate-background-color: #F8FAFC;
    border: 1px solid rgba(15, 23, 42, 0.09);
    border-radius: 12px;
    gridline-color: #F1F5F9;
    selection-background-color: %(accent_soft)s;
    selection-color: #0F172A;
    outline: none;
}
QTableWidget::item, QTableView::item { padding: 6px 8px; }
QHeaderView::section {
    background: #F8FAFC;
    color: #475569;
    border: none;
    border-bottom: 1px solid #E2E8F0;
    padding: 8px 10px;
    font-weight: 600;
    font-size: 12px;
}
QTabWidget::pane {
    border: 1px solid rgba(15, 23, 42, 0.09);
    border-radius: 12px;
    background: #FFFFFF;
    top: -1px;
}
QTabBar::tab {
    background: transparent;
    color: #64748B;
    padding: 8px 14px;
    border: none;
}
QTabBar::tab:selected {
    color: %(accent)s;
    border-bottom: 2px solid %(accent)s;
    font-weight: 600;
}
QTextBrowser {
    background: #FFFFFF;
    border: 1px solid rgba(15, 23, 42, 0.09);
    border-radius: 12px;
    padding: 10px;
}
QRadioButton { background: transparent; spacing: 8px; }
QRadioButton::indicator {
    width: 16px; height: 16px;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    background: #FFFFFF;
}
QRadioButton::indicator:checked { background: %(accent)s; border-color: %(accent)s; }
QCheckBox { background: transparent; spacing: 8px; min-height: 24px; }
QCheckBox::indicator {
    width: 16px; height: 16px;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    background: #FFFFFF;
}
QCheckBox::indicator:checked { background: %(accent)s; border-color: %(accent)s; }
QToolTip {
    background: #0F172A;
    color: #FFFFFF;
    border: none;
    padding: 6px 10px;
    border-radius: 8px;
}
QScrollBar:vertical { background: transparent; width: 9px; margin: 4px 2px; }
QScrollBar::handle:vertical { background: rgba(15, 23, 42, 0.20); border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: rgba(15, 23, 42, 0.34); }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }

/* ---- Studio Sidebar & Bento Components (Light) ---- */
QFrame#sidebar {
    background: #EAEEF5;
    border-right: 1px solid rgba(15, 23, 42, 0.08);
}
QLabel#brand_title {
    font-size: 14.5px;
    font-weight: 700;
    color: #0F172A;
    letter-spacing: -0.2px;
}
QLabel#brand_sub {
    font-size: 10.5px;
    font-weight: 600;
    color: %(accent)s;
    letter-spacing: 0.8px;
}
QLabel#sidebar_section {
    font-size: 10.5px;
    font-weight: 700;
    color: #64748B;
    letter-spacing: 0.9px;
    padding: 4px 8px 2px 8px;
}
QPushButton#nav_btn {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 8px 11px;
    text-align: left;
    color: #334155;
    font-weight: 600;
    font-size: 12.5px;
}
QPushButton#nav_btn:hover {
    background: rgba(15, 23, 42, 0.055);
    color: #0F172A;
}
QPushButton#nav_btn:checked {
    background: #FFFFFF;
    border: 1px solid rgba(37, 99, 235, 0.22);
    color: %(accent)s;
}
QPushButton#sidebar_tool {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 6px 10px;
    text-align: left;
    color: #475569;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#sidebar_tool:hover {
    background: rgba(15, 23, 42, 0.06);
    color: #0F172A;
}
QFrame#drop_card {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:1,
        stop:0 #FFFFFF,
        stop:0.7 #F8FAFF,
        stop:1 #EFF5FF
    );
    border: 1px solid rgba(37, 99, 235, 0.16);
    border-radius: 16px;
}
QFrame#drop_card[dropActive="true"] {
    background: #EFF6FF;
    border: 2px dashed %(accent)s;
}
QLabel#cover_box {
    background: #EEF2FA;
    border: 1px solid rgba(15, 23, 42, 0.09);
    border-radius: 10px;
}
QLabel#book_title {
    font-size: 18px;
    font-weight: 700;
    color: #0F172A;
    letter-spacing: -0.3px;
}
QLabel#soft_pill {
    background: rgba(37, 99, 235, 0.09);
    color: #1D4ED8;
    border-radius: 10px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}
QFrame#kpi_card {
    background: #FFFFFF;
    border: 1px solid rgba(15, 23, 42, 0.08);
    border-radius: 14px;
}
QLabel#kpi_label {
    font-size: 11.5px;
    font-weight: 600;
    color: #64748B;
}
QLabel#kpi_value {
    font-size: 24px;
    font-weight: 700;
    color: #0F172A;
    letter-spacing: -0.5px;
}
QFrame#preset_tile {
    background: #FFFFFF;
    border: 1px solid rgba(15, 23, 42, 0.10);
    border-radius: 13px;
}
QFrame#preset_tile:hover {
    background: #F8FAFF;
    border: 1px solid rgba(37, 99, 235, 0.40);
}
QFrame#preset_tile[selected="true"] {
    background: #EFF6FF;
    border: 2px solid %(accent)s;
}
QLabel#preset_title {
    font-size: 13px;
    font-weight: 700;
    color: #0F172A;
}
QLabel#preset_badge {
    background: rgba(37, 99, 235, 0.10);
    color: #1D4ED8;
    border-radius: 7px;
    padding: 2px 7px;
    font-size: 10px;
    font-weight: 700;
}
QFrame#action_dock {
    background: #FFFFFF;
    border: 1px solid rgba(15, 23, 42, 0.09);
    border-radius: 14px;
}
QFrame#palette_frame {
    background: #FFFFFF;
    border: 1px solid rgba(15, 23, 42, 0.14);
    border-radius: 16px;
}
QLabel#kbd_hint {
    color: #64748B;
    font-size: 11px;
    background: rgba(15, 23, 42, 0.045);
    border-radius: 7px;
    padding: 4px 10px;
}
"""

_DARK = """
* {
    font-family: %(font_stack)s;
    font-size: %(base_font)s;
}
QWidget { background: #111318; color: #F1F5F9; }
QMainWindow, QDialog { background: #111318; }
QScrollArea#main_scroll { border: none; background: transparent; }
QLabel { background: transparent; }

QLabel#title { font-size: 20px; font-weight: 700; color: #FFFFFF; letter-spacing: -0.2px; }
QLabel#hero_title { font-size: 25px; font-weight: 700; color: #FFFFFF; letter-spacing: -0.4px; }
QLabel#eyebrow {
    color: #60A5FA;
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 1.4px;
}
QLabel#subtitle { font-size: 12.5px; color: #94A3B8; }
QLabel#status { color: #CBD5E1; font-weight: 500; }
QLabel#hint { color: #94A3B8; font-size: 12px; }
QLabel#section_label { color: #F1F5F9; font-size: 12.5px; font-weight: 600; }

QFrame#hero {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:1,
        stop:0 #1A1D24,
        stop:0.65 #1B202C,
        stop:1 #1A2438
    );
    border: 1px solid rgba(96, 165, 250, 0.22);
    border-radius: 16px;
}
QFrame#status_bar {
    background: #1A1D24;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
}
QLabel#status_dot { font-size: 11px; }

QGroupBox {
    background: #1A1D24;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 14px;
    margin-top: 14px;
    padding: 16px 14px 14px 14px;
    font-weight: 600;
}
QGroupBox#card, QFrame#card {
    background: #1A1D24;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 14px;
}
QLabel#card_title {
    color: #F8FAFC;
    font-size: 13.5px;
    font-weight: 700;
}

QFrame#workflow_pill {
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 12px;
    padding: 3px;
}
QLabel#workflow_step {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    color: #94A3B8;
    padding: 6px 12px;
    font-weight: 600;
    font-size: 12px;
}
QLabel#workflow_step[state="active"] {
    background: #232936;
    border-color: rgba(59, 130, 246, 0.45);
    color: #93C5FD;
}
QLabel#workflow_step[state="done"] {
    background: rgba(34, 197, 94, 0.14);
    border-color: rgba(34, 197, 94, 0.35);
    color: #86EFAC;
}
QGroupBox#card::title { color: #F1F5F9; }
QGroupBox::title {
    subcontrol-origin: margin;
    left: 14px;
    top: 2px;
    padding: 0 6px;
    color: #94A3B8;
    background: transparent;
}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {
    background: #222630;
    border: 1px solid #333947;
    border-radius: 10px;
    padding: 7px 11px;
    selection-background-color: %(accent_soft)s;
    selection-color: #FFFFFF;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {
    border: 2px solid %(accent)s;
}
QLineEdit[dropActive="true"] {
    border: 2px dashed %(accent)s;
    background: %(accent_soft)s;
}
QLineEdit:read-only { background: #171A21; color: #CBD5E1; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
    background: #222630;
    border: 1px solid #333947;
    border-radius: 10px;
    padding: 4px;
    selection-background-color: %(accent_soft)s;
    selection-color: #FFFFFF;
    outline: none;
}

QPushButton {
    background: #222630;
    border: 1px solid #333947;
    border-radius: 10px;
    padding: 7px 15px;
    color: #F1F5F9;
    font-weight: 500;
    min-height: 18px;
}
QPushButton:hover { background: #2B3140; border-color: #475569; }
QPushButton:pressed { background: #333B4D; }
QPushButton:focus { border: 2px solid %(accent)s; }
QPushButton:disabled { color: #64748B; background: #191C22; border-color: #262A34; }
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #60A5FA, stop:1 %(accent)s);
    border: 1px solid %(accent)s;
    color: #FFFFFF;
    font-weight: 600;
    padding: 8px 20px;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #93C5FD, stop:1 #60A5FA);
    border-color: #60A5FA;
}
QPushButton#primary:disabled { background: #1E3A5F; border-color: #1E3A5F; color: #94A3B8; }
QPushButton#secondary { background: #222630; border: 1px solid #333947; }
QPushButton#secondary:hover { background: #293244; border-color: rgba(96, 165, 250, 0.45); color: #93C5FD; }
QPushButton#ghost {
    background: transparent;
    border: 1px solid transparent;
    color: #94A3B8;
    padding: 6px 10px;
}
QPushButton#ghost:hover { background: rgba(255, 255, 255, 0.08); color: #FFFFFF; }
QPushButton#pill_nav {
    background: rgba(255, 255, 255, 0.07);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 16px;
    padding: 5px 13px;
    color: #F1F5F9;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#pill_nav:hover {
    background: rgba(59, 130, 246, 0.22);
    border-color: %(accent)s;
    color: #FFFFFF;
}
QPushButton#engine_badge {
    background: rgba(59, 130, 246, 0.16);
    border: 1px solid rgba(96, 165, 250, 0.35);
    border-radius: 15px;
    padding: 4px 12px;
    color: #93C5FD;
    font-size: 11.5px;
    font-weight: 600;
}
QPushButton#engine_badge:hover {
    background: rgba(59, 130, 246, 0.26);
    border-color: #60A5FA;
    color: #FFFFFF;
}

QPushButton#option_toggle {
    background: #20242E;
    border: 1px solid #303644;
    border-radius: 11px;
    padding: 8px 13px;
    text-align: left;
    color: #CBD5E1;
    font-weight: 500;
}
QPushButton#option_toggle:hover { background: #272C38; border-color: #475569; }
QPushButton#option_toggle:checked {
    background: rgba(59, 130, 246, 0.18);
    border: 1px solid rgba(96, 165, 250, 0.65);
    color: #93C5FD;
    font-weight: 600;
}
QPushButton#option_toggle:disabled {
    color: #64748B;
    background: #181B21;
    border-color: #252932;
}

QPlainTextEdit#log {
    background: #14171D;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
    padding: 10px 12px;
    color: #CBD5E1;
    selection-background-color: %(accent_soft)s;
    selection-color: #FFFFFF;
}

QProgressBar {
    background: #222630;
    border: none;
    border-radius: 4px;
    height: 7px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #60A5FA, stop:1 #3B82F6);
    border-radius: 4px;
}

QStatusBar { background: transparent; }
QSplitter::handle { background: transparent; width: 8px; }
QListWidget {
    background: #1A1D24;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 12px;
    padding: 5px;
    outline: none;
}
QListWidget#smart_list {
    background: #1B2130;
    border: 1px solid rgba(96, 165, 250, 0.24);
}
QListWidget::item { padding: 7px 9px; border-radius: 8px; }
QListWidget::item:hover { background: rgba(255, 255, 255, 0.06); }
QListWidget::item:selected { background: %(accent_soft)s; color: #FFFFFF; font-weight: 600; }

QTableWidget, QTableView {
    background: #1A1D24;
    alternate-background-color: #1E222B;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 12px;
    gridline-color: #262B36;
    selection-background-color: %(accent_soft)s;
    selection-color: #FFFFFF;
    outline: none;
}
QTableWidget::item, QTableView::item { padding: 6px 8px; }
QHeaderView::section {
    background: #222630;
    color: #CBD5E1;
    border: none;
    border-bottom: 1px solid #303644;
    padding: 8px 10px;
    font-weight: 600;
    font-size: 12px;
}
QTabWidget::pane {
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 12px;
    background: #1A1D24;
    top: -1px;
}
QTabBar::tab {
    background: transparent;
    color: #94A3B8;
    padding: 8px 14px;
    border: none;
}
QTabBar::tab:selected {
    color: #60A5FA;
    border-bottom: 2px solid %(accent)s;
    font-weight: 600;
}
QTextBrowser {
    background: #1A1D24;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 12px;
    padding: 10px;
    color: #F1F5F9;
}
QRadioButton { background: transparent; spacing: 8px; }
QRadioButton::indicator {
    width: 16px; height: 16px;
    border: 1px solid #475569;
    border-radius: 8px;
    background: #222630;
}
QRadioButton::indicator:checked { background: %(accent)s; border-color: %(accent)s; }
QCheckBox { background: transparent; spacing: 8px; min-height: 24px; }
QCheckBox::indicator {
    width: 16px; height: 16px;
    border: 1px solid #475569;
    border-radius: 5px;
    background: #222630;
}
QCheckBox::indicator:checked { background: %(accent)s; border-color: %(accent)s; }
QToolTip {
    background: #222630;
    color: #FFFFFF;
    border: 1px solid #333947;
    padding: 6px 10px;
    border-radius: 8px;
}
QScrollBar:vertical { background: transparent; width: 9px; margin: 4px 2px; }
QScrollBar::handle:vertical { background: rgba(255, 255, 255, 0.22); border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: rgba(255, 255, 255, 0.36); }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }

/* ---- Studio Sidebar & Bento Components (Dark) ---- */
QFrame#sidebar {
    background: #0D0F14;
    border-right: 1px solid rgba(255, 255, 255, 0.07);
}
QLabel#brand_title {
    font-size: 14.5px;
    font-weight: 700;
    color: #F8FAFC;
    letter-spacing: -0.2px;
}
QLabel#brand_sub {
    font-size: 10.5px;
    font-weight: 600;
    color: #60A5FA;
    letter-spacing: 0.8px;
}
QLabel#sidebar_section {
    font-size: 10.5px;
    font-weight: 700;
    color: #64748B;
    letter-spacing: 0.9px;
    padding: 4px 8px 2px 8px;
}
QPushButton#nav_btn {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 8px 11px;
    text-align: left;
    color: #94A3B8;
    font-weight: 600;
    font-size: 12.5px;
}
QPushButton#nav_btn:hover {
    background: rgba(255, 255, 255, 0.055);
    color: #F8FAFC;
}
QPushButton#nav_btn:checked {
    background: rgba(59, 130, 246, 0.16);
    border: 1px solid rgba(96, 165, 250, 0.34);
    color: #93C5FD;
}
QPushButton#sidebar_tool {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 6px 10px;
    text-align: left;
    color: #94A3B8;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#sidebar_tool:hover {
    background: rgba(255, 255, 255, 0.06);
    color: #F8FAFC;
}
QFrame#drop_card {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:1,
        stop:0 #181C24,
        stop:0.65 #1A202D,
        stop:1 #1B263B
    );
    border: 1px solid rgba(96, 165, 250, 0.22);
    border-radius: 16px;
}
QFrame#drop_card[dropActive="true"] {
    background: rgba(59, 130, 246, 0.16);
    border: 2px dashed #60A5FA;
}
QLabel#cover_box {
    background: #141820;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 10px;
}
QLabel#book_title {
    font-size: 18px;
    font-weight: 700;
    color: #FFFFFF;
    letter-spacing: -0.3px;
}
QLabel#soft_pill {
    background: rgba(59, 130, 246, 0.18);
    color: #93C5FD;
    border-radius: 10px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}
QFrame#kpi_card {
    background: #1A1D24;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 14px;
}
QLabel#kpi_label {
    font-size: 11.5px;
    font-weight: 600;
    color: #94A3B8;
}
QLabel#kpi_value {
    font-size: 24px;
    font-weight: 700;
    color: #FFFFFF;
    letter-spacing: -0.5px;
}
QFrame#preset_tile {
    background: #1A1D24;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 13px;
}
QFrame#preset_tile:hover {
    background: #202531;
    border: 1px solid rgba(96, 165, 250, 0.42);
}
QFrame#preset_tile[selected="true"] {
    background: rgba(59, 130, 246, 0.16);
    border: 2px solid #60A5FA;
}
QLabel#preset_title {
    font-size: 13px;
    font-weight: 700;
    color: #F8FAFC;
}
QLabel#preset_badge {
    background: rgba(59, 130, 246, 0.22);
    color: #93C5FD;
    border-radius: 7px;
    padding: 2px 7px;
    font-size: 10px;
    font-weight: 700;
}
QFrame#action_dock {
    background: #1A1D24;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 14px;
}
QFrame#palette_frame {
    background: #1A1D24;
    border: 1px solid rgba(96, 165, 250, 0.28);
    border-radius: 16px;
}
QLabel#kbd_hint {
    color: #94A3B8;
    font-size: 11px;
    background: rgba(255, 255, 255, 0.06);
    border-radius: 7px;
    padding: 4px 10px;
}
"""


def is_dark_mode() -> bool:
    """Returns the effective theme (forced choice wins over the OS)."""
    if _forced_mode == MODE_DARK:
        return True
    if _forced_mode == MODE_LIGHT:
        return False
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:  # noqa: BLE001 - attribute may not exist on old Qt
        palette = QGuiApplication.palette()
        window = palette.color(QPalette.Window)
        return window.lightness() < 128


def get_theme_mode() -> str:
    return _forced_mode


def set_theme_mode(mode: str) -> None:
    """'system' | 'light' | 'dark'. Does not repaint: call apply_theme()."""
    global _forced_mode
    _forced_mode = mode if mode in (MODE_LIGHT, MODE_DARK) else MODE_SYSTEM


def get_font_scale() -> float:
    return _font_scale


def set_font_scale(scale: float) -> None:
    global _font_scale
    _font_scale = min(1.5, max(0.85, float(scale)))


def stylesheet() -> str:
    dark = is_dark_mode()
    template = _DARK if dark else _LIGHT
    accent = ACCENT_DARK if dark else ACCENT
    return template % {
        "accent": accent,
        "accent_hover": ACCENT_HOVER,
        "accent_soft": "#1E3A5F" if dark else ACCENT_SOFT,
        "base_font": f"{13 * _font_scale:.1f}px",
        "font_stack": _FONT_STACK,
    }


def _build_palette(dark: bool) -> QPalette:
    """Palette for parts Qt draws itself (menus, message boxes, title bars)."""
    window = QColor("#1C1C1E") if dark else QColor("#F5F5F7")
    base = QColor("#2C2C2E") if dark else QColor("#FFFFFF")
    text = QColor("#F5F5F7") if dark else QColor("#1D1D1F")
    muted = QColor("#98989D") if dark else QColor("#6E6E73")
    button = QColor("#2C2C2E") if dark else QColor("#FFFFFF")
    highlight = QColor(ACCENT_DARK if dark else ACCENT)

    palette = QPalette()
    palette.setColor(QPalette.Window, window)
    palette.setColor(QPalette.WindowText, text)
    palette.setColor(QPalette.Base, base)
    palette.setColor(QPalette.AlternateBase, QColor("#242426") if dark else QColor("#F9F9FB"))
    palette.setColor(QPalette.Text, text)
    palette.setColor(QPalette.Button, button)
    palette.setColor(QPalette.ButtonText, text)
    palette.setColor(QPalette.ToolTipBase, QColor("#2C2C2E") if dark else QColor("#1D1D1F"))
    palette.setColor(QPalette.ToolTipText, QColor("#FFFFFF"))
    palette.setColor(QPalette.Highlight, highlight)
    palette.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
    palette.setColor(QPalette.Link, QColor("#64A8FF") if dark else highlight)
    palette.setColor(QPalette.PlaceholderText, muted)
    palette.setColor(QPalette.BrightText, QColor("#FFFFFF"))

    for role in (
        QPalette.WindowText,
        QPalette.Text,
        QPalette.ButtonText,
    ):
        palette.setColor(QPalette.Disabled, role, muted)
    palette.setColor(QPalette.Disabled, QPalette.Highlight, QColor("#3A3A3C") if dark else QColor("#C7C7CC"))
    palette.setColor(QPalette.Disabled, QPalette.HighlightedText, text)
    return palette


def _apply_native_appearance(dark: Optional[bool]) -> None:
    """macOS: make the title bar / native menus follow the chosen theme."""
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSAppearance, NSApplication

        if dark is None:  # follow the OS
            NSApplication.sharedApplication().setAppearance_(None)
            return
        name = "NSAppearanceNameDarkAqua" if dark else "NSAppearanceNameAqua"
        NSApplication.sharedApplication().setAppearance_(
            NSAppearance.appearanceNamed_(name)
        )
    except Exception:  # noqa: BLE001 - pyobjc is optional
        pass


def apply_theme(app: QApplication) -> None:
    # In "system" mode make sure no earlier override is still in effect.
    if _forced_mode == MODE_SYSTEM:
        try:
            app.styleHints().setColorScheme(Qt.ColorScheme.Unknown)
        except Exception:  # noqa: BLE001 - Qt < 6.8
            pass
    dark = is_dark_mode()
    # Qt 6.8+ can report the scheme to the platform plugin as well.
    try:
        hint = Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light
        app.styleHints().setColorScheme(hint)
    except Exception:  # noqa: BLE001
        pass
    app.setPalette(_build_palette(dark))
    app.setStyleSheet(stylesheet())
    _apply_native_appearance(None if _forced_mode == MODE_SYSTEM else dark)


def repolish(widget: QWidget) -> None:
    """Re-applies the stylesheet after a dynamic property change."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


__all__ = [
    "ACCENT",
    "ACCENT_DARK",
    "ACCENT_SOFT",
    "DANGER",
    "MODE_DARK",
    "MODE_LIGHT",
    "MODE_SYSTEM",
    "get_font_scale",
    "set_font_scale",
    "SUCCESS",
    "THEME_LABELS",
    "THEME_MODES",
    "WARNING",
    "apply_theme",
    "get_theme_mode",
    "is_dark_mode",
    "repolish",
    "set_theme_mode",
    "stylesheet",
]
