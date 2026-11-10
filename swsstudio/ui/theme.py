"""深色主题（QSS + palette）。

原则：低饱和背景 + 单色强调（青蓝）；表格/按钮层级用亮度差而不是边框堆叠；
选中行用强调色半透明，判定的三种颜色只在「判定」列使用。
"""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

ACCENT = "#4fc3f7"
ACCENT_DIM = "#2b7a9b"
BG0 = "#11151a"
BG1 = "#171d24"
BG2 = "#1f272f"
BG3 = "#2a353f"
FG = "#d7dee6"
FG_DIM = "#8b98a5"
OK = "#66bb6a"
BAD = "#ef5350"
WARN = "#ffb74d"
GRID = "#2e3a44"

COLOR_E = "#4fc3f7"
COLOR_N = "#ffb74d"
COLOR_Z = "#9ccc65"
COLOR_FAST = "#4dd0e1"
COLOR_SLOW = "#f06292"

QSS = f"""
QWidget {{
    background: {BG1};
    color: {FG};
    font-family: "Inter", "Noto Sans CJK SC", "WenQuanYi Micro Hei", "DejaVu Sans";
    font-size: 12px;
}}
QMainWindow, QDialog {{ background: {BG0}; }}
QToolBar {{
    background: {BG0};
    border: none;
    padding: 4px 8px;
    spacing: 6px;
}}
QToolBar QLabel {{ color: {FG_DIM}; }}
QStatusBar {{ background: {BG0}; color: {FG_DIM}; }}
QMenuBar {{ background: {BG0}; }}
QMenuBar::item:selected, QMenu::item:selected {{ background: {BG3}; }}
QMenu {{ background: {BG2}; border: 1px solid {GRID}; }}

QSplitter::handle {{ background: {BG0}; }}
QFrame#panel, QWidget#panel {{
    background: {BG1};
    border: 1px solid {GRID};
    border-radius: 6px;
}}
QLabel#title {{ color: {FG}; font-weight: 600; font-size: 13px; }}
QLabel#dim {{ color: {FG_DIM}; }}

QPushButton {{
    background: {BG3};
    border: 1px solid {GRID};
    border-radius: 5px;
    padding: 5px 12px;
}}
QPushButton:hover {{ background: #34424e; }}
QPushButton:pressed {{ background: #26313a; }}
QPushButton:disabled {{ color: #5d6a76; background: {BG2}; }}
QPushButton#primary {{ background: {ACCENT_DIM}; border-color: {ACCENT}; color: #eaf7ff; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT}; color: #06222e; }}
QPushButton#ok {{ background: #2e5b33; border-color: {OK}; }}
QPushButton#ok:hover {{ background: {OK}; color: #10200f; }}
QPushButton#bad {{ background: #6b2b2b; border-color: {BAD}; }}
QPushButton#bad:hover {{ background: {BAD}; color: #2a0d0d; }}
QPushButton#warn {{ background: #6b5526; border-color: {WARN}; }}
QPushButton#warn:hover {{ background: {WARN}; color: #2a1f08; }}
QPushButton:checked {{ border-color: {ACCENT}; color: {ACCENT}; }}

QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background: {BG2};
    border: 1px solid {GRID};
    border-radius: 4px;
    padding: 4px 6px;
    selection-background-color: {ACCENT_DIM};
}}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {BG2}; border: 1px solid {GRID}; }}
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT_DIM}; }}

QTableWidget {{
    background: {BG1};
    alternate-background-color: {BG2};
    gridline-color: {BG0};
    border: 1px solid {GRID};
    border-radius: 6px;
    selection-background-color: {ACCENT_DIM};
    selection-color: #ffffff;
}}
QHeaderView::section {{
    background: {BG3};
    color: {FG_DIM};
    border: none;
    padding: 5px 6px;
    font-weight: 600;
}}
QTableWidget::item {{ padding: 3px 6px; }}
QTabWidget::pane {{ border: 1px solid {GRID}; border-radius: 6px; background: {BG1}; }}
QTabBar::tab {{
    background: {BG0};
    color: {FG_DIM};
    padding: 6px 14px;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
}}
QTabBar::tab:selected {{ background: {BG1}; color: {ACCENT}; border: 1px solid {GRID}; border-bottom: none; }}
QTextEdit, QPlainTextEdit {{ background: {BG2}; border: 1px solid {GRID}; border-radius: 4px; }}
QScrollBar:vertical {{ background: {BG0}; width: 10px; }}
QScrollBar::handle:vertical {{ background: {BG3}; border-radius: 5px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QProgressBar {{ background: {BG2}; border: 1px solid {GRID}; border-radius: 4px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT_DIM}; border-radius: 3px; }}
QGroupBox {{ border: 1px solid {GRID}; border-radius: 6px; margin-top: 8px; padding-top: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; color: {FG_DIM}; }}

QToolTip {{
    background: {BG3};
    color: {FG};
    border: 1px solid {GRID};
    padding: 4px 6px;
}}
"""


def dark_palette() -> QPalette:
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(BG1))
    pal.setColor(QPalette.WindowText, QColor(FG))
    pal.setColor(QPalette.Base, QColor(BG2))
    pal.setColor(QPalette.AlternateBase, QColor(BG1))
    pal.setColor(QPalette.Text, QColor(FG))
    pal.setColor(QPalette.Button, QColor(BG3))
    pal.setColor(QPalette.ButtonText, QColor(FG))
    pal.setColor(QPalette.Highlight, QColor(ACCENT_DIM))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ToolTipBase, QColor(BG3))
    pal.setColor(QPalette.ToolTipText, QColor(FG))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor("#5d6a76"))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#5d6a76"))
    return pal


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    app.setStyleSheet(QSS)
