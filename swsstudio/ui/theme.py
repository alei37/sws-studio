"""主题（深色 / 浅色）：色板 + QSS + palette。

设计原则：
- 低饱和背景 + 单色强调；表格/按钮层级用亮度差而不是边框堆叠；
- 判定的三种颜色只用在「判定」列 / 判定按钮上；
- **主题可运行时切换**：``apply_theme(app, mode)`` 同时更新模块级颜色常量（新建控件用）
  与 QSS/palette（已有 Qt 控件用）。pyqtgraph 画布不受 QSS 管辖，由
  ``WaveformPanel.restyle()`` / ``ResultPanel.restyle()`` 重新上色。
"""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

# --------------------------------------------------------------------- 色板
DARK: dict[str, str] = {
    "ACCENT": "#4fc3f7",
    "ACCENT_DIM": "#2b7a9b",
    "BG0": "#11151a",
    "BG1": "#171d24",
    "BG2": "#1f272f",
    "BG3": "#2a353f",
    "HOVER": "#34424e",
    "PRESSED": "#26313a",
    "DISABLED": "#5d6a76",
    "FG": "#d7dee6",
    "FG_DIM": "#8b98a5",
    "SEL_TEXT": "#ffffff",
    "OK": "#66bb6a",
    "BAD": "#ef5350",
    "WARN": "#ffb74d",
    "GRID": "#2e3a44",
    "COLOR_E": "#4fc3f7",
    "COLOR_N": "#ffb74d",
    "COLOR_Z": "#9ccc65",
    "COLOR_FAST": "#4dd0e1",
    "COLOR_SLOW": "#f06292",
    "OK_BG": "#2e5b33",
    "BAD_BG": "#6b2b2b",
    "WARN_BG": "#6b5526",
    "PRIMARY_TEXT": "#eaf7ff",
    "PRIMARY_HOVER_TEXT": "#06222e",
}

LIGHT: dict[str, str] = {
    "ACCENT": "#0288d1",
    "ACCENT_DIM": "#0277bd",
    "BG0": "#eef1f5",
    "BG1": "#ffffff",
    "BG2": "#f7f9fc",
    "BG3": "#e6ebf1",
    "HOVER": "#dbe4ee",
    "PRESSED": "#cbd7e4",
    "DISABLED": "#a3adb8",
    "FG": "#1b2530",
    "FG_DIM": "#5d6b7a",
    "SEL_TEXT": "#ffffff",
    "OK": "#2e7d32",
    "BAD": "#c62828",
    "WARN": "#ef6c00",
    "GRID": "#d3dce6",
    "COLOR_E": "#0277bd",
    "COLOR_N": "#ef6c00",
    "COLOR_Z": "#2e7d32",
    "COLOR_FAST": "#00838f",
    "COLOR_SLOW": "#c2185b",
    "OK_BG": "#dcedc8",
    "BAD_BG": "#ffcdd2",
    "WARN_BG": "#ffe0b2",
    "PRIMARY_TEXT": "#ffffff",
    "PRIMARY_HOVER_TEXT": "#ffffff",
}

THEMES: dict[str, dict[str, str]] = {"dark": DARK, "light": LIGHT}
DEFAULT_THEME = "light"

# 模块级颜色常量（向后兼容；apply_theme 会就地更新）
for _k, _v in DARK.items():
    globals()[_k] = _v
del _k, _v

CURRENT = "dark"

_QSS_TEMPLATE = """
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
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:pressed {{ background: {PRESSED}; }}
QPushButton:disabled {{ color: {DISABLED}; background: {BG2}; }}
QPushButton#primary {{ background: {ACCENT_DIM}; border-color: {ACCENT}; color: {PRIMARY_TEXT}; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT}; color: {PRIMARY_HOVER_TEXT}; }}
QPushButton#ok {{ background: {OK_BG}; border-color: {OK}; }}
QPushButton#ok:hover {{ background: {OK}; color: #ffffff; }}
QPushButton#bad {{ background: {BAD_BG}; border-color: {BAD}; }}
QPushButton#bad:hover {{ background: {BAD}; color: #ffffff; }}
QPushButton#warn {{ background: {WARN_BG}; border-color: {WARN}; }}
QPushButton#warn:hover {{ background: {WARN}; color: #ffffff; }}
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

QTableWidget, QTableView {{
    background: {BG1};
    alternate-background-color: {BG2};
    gridline-color: {GRID};
    border: 1px solid {GRID};
    border-radius: 6px;
    selection-background-color: {ACCENT_DIM};
    selection-color: {SEL_TEXT};
}}
QHeaderView::section {{
    background: {BG3};
    color: {FG_DIM};
    border: none;
    padding: 5px 6px;
    font-weight: 600;
}}
QTableWidget::item, QTableView::item {{ padding: 3px 6px; }}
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

QSS = _QSS_TEMPLATE.format_map(DARK)


def theme_colors(mode: str | None = None) -> dict[str, str]:
    """返回某主题的色板（None = 当前主题）。"""
    name = mode or CURRENT
    return THEMES.get(name, THEMES[DEFAULT_THEME])


def set_current(mode: str) -> str:
    """切换当前主题并就地更新模块级颜色常量与 ``QSS``（新建控件用）。"""
    global CURRENT, QSS
    mode = mode if mode in THEMES else DEFAULT_THEME
    CURRENT = mode
    colors = THEMES[mode]
    globals().update(colors)
    QSS = _QSS_TEMPLATE.format_map(colors)
    return mode


def palette(mode: str | None = None) -> QPalette:
    c = theme_colors(mode)
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(c["BG1"]))
    pal.setColor(QPalette.WindowText, QColor(c["FG"]))
    pal.setColor(QPalette.Base, QColor(c["BG2"]))
    pal.setColor(QPalette.AlternateBase, QColor(c["BG1"]))
    pal.setColor(QPalette.Text, QColor(c["FG"]))
    pal.setColor(QPalette.Button, QColor(c["BG3"]))
    pal.setColor(QPalette.ButtonText, QColor(c["FG"]))
    pal.setColor(QPalette.Highlight, QColor(c["ACCENT_DIM"]))
    pal.setColor(QPalette.HighlightedText, QColor(c["SEL_TEXT"]))
    pal.setColor(QPalette.ToolTipBase, QColor(c["BG3"]))
    pal.setColor(QPalette.ToolTipText, QColor(c["FG"]))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor(c["DISABLED"]))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(c["DISABLED"]))
    return pal


def dark_palette() -> QPalette:      # 兼容旧名
    return palette("dark")


def light_palette() -> QPalette:     # 兼容旧名
    return palette("light")


def apply_theme(app: QApplication, mode: str | None = None) -> str:
    """应用主题（QSS + palette + 模块颜色常量），返回实际生效的主题名。

    注意：pyqtgraph 画布不吃 QSS，调用方还要调各面板的 ``restyle()``。
    """
    name = set_current(mode or CURRENT)
    # setStyle 会重新 polish 所有控件（实测一次 ~130 ms）；只设一次即可
    if app.property("_sws_fusion") is not True:
        app.setStyle("Fusion")
        app.setProperty("_sws_fusion", True)
    app.setPalette(palette(name))
    app.setStyleSheet(QSS)
    return name
