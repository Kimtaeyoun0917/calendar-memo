"""라이트/다크 테마와 폰트 크기 비례 스케일.

- 테마 모드: "system"(윈도우 설정 따르기) / "light" / "dark"
- apply_theme()가 앱 전체 스타일시트와 팔레트를 적용하고,
  개별 위젯은 current()로 현재 테마 색상을 읽어 자기 스타일을 만든다.
- 폰트 크기가 바뀌면 여백·버튼·카드 크기도 비례해 커지도록
  scaled() 헬퍼를 제공한다. (기준 폰트 10pt)
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QGuiApplication, QPalette

BASE_FONT_PT = 10


@dataclass(frozen=True)
class Theme:
    dark: bool
    bg: str           # 창 배경
    surface: str      # 카드/입력 배경
    surface_alt: str  # 버튼 등 옅은 배경
    text: str
    muted: str        # 보조 글자
    border: str
    accent: str
    on_accent: str
    sunday: str
    saturday: str
    other_month: str       # 전월·익월 날짜 숫자 (흐리게)
    other_month_bg: str    # 전월·익월 칸 배경 (이번 달과 구분)
    count_bg: str          # 날짜별 일정 개수 배지 배경 (진하게)
    count_fg: str          # 일정 개수 배지 글자
    marked_bg: str         # 미니 달력 일정 있는 날 배경
    selected_bg: str
    hover: str
    memo_bg: str
    memo_border: str
    chip_text: str    # 일정 라벨 글자 (밝은 색 배경 위)


LIGHT = Theme(
    dark=False,
    bg="#ffffff",
    surface="#ffffff",
    surface_alt="#eef2f7",
    text="#1c2430",
    muted="#5a6577",
    border="#c3cedd",
    accent="#2563eb",
    on_accent="#ffffff",
    sunday="#d92d20",
    saturday="#175cd3",
    other_month="#98a2b3",
    other_month_bg="#e9edf2",
    count_bg="#1e293b",
    count_fg="#ffffff",
    marked_bg="#b9d6fe",
    selected_bg="#d6e6fd",
    hover="#e8eef7",
    memo_bg="#fff4d6",
    memo_border="#e8c96a",
    chip_text="#1e3a5f",
)

DARK = Theme(
    dark=True,
    bg="#161a21",
    surface="#1f242e",
    surface_alt="#2a303c",
    text="#e8ecf3",
    muted="#9aa5b5",
    border="#39414f",
    accent="#4c8dff",
    on_accent="#ffffff",
    sunday="#ff7a72",
    saturday="#6db3ff",
    other_month="#4b5462",
    other_month_bg="#0f1218",
    count_bg="#e8ecf3",
    count_fg="#161a21",
    marked_bg="#33507e",
    selected_bg="#26334a",
    hover="#2c3542",
    memo_bg="#3a3220",
    memo_border="#8a7330",
    chip_text="#eaf1ff",
)

_current: Theme = LIGHT


def current() -> Theme:
    return _current


def resolve_dark(mode: str) -> bool:
    """테마 모드를 실제 다크 여부로 바꾼다. system이면 OS 설정을 따른다."""
    if mode == "dark":
        return True
    if mode == "light":
        return False
    app = QGuiApplication.instance()
    if app is not None:
        hints = app.styleHints()
        if hasattr(hints, "colorScheme"):
            return hints.colorScheme() == Qt.ColorScheme.Dark
    return False


def scaled(base_px: float, font_pt: int) -> int:
    """기준(10pt) 픽셀 값을 폰트 크기에 비례해 환산한다."""
    return max(1, round(base_px * font_pt / BASE_FONT_PT))


def mix_colors(color_a: str, color_b: str, ratio_b: float) -> str:
    """두 색을 섞는다. ratio_b가 클수록 color_b에 가까워진다."""
    a, b = QColor(color_a), QColor(color_b)
    if not a.isValid():
        return color_b
    if not b.isValid():
        return color_a
    r = min(1.0, max(0.0, ratio_b))
    return QColor(
        round(a.red() * (1 - r) + b.red() * r),
        round(a.green() * (1 - r) + b.green() * r),
        round(a.blue() * (1 - r) + b.blue() * r),
    ).name()


def event_colors(hex_color: str, dark: bool,
                 strong: bool = False) -> tuple[str, str, str]:
    """일정 색상에서 (배경, 글자, 강조 바) 색을 만든다.

    저장된 색상은 밝은 파스텔이라 그대로 쓰면 달력에서 눈에 잘
    안 띈다. strong=True(달력 라벨·칩·목록)는 채도를 올리고
    명도를 낮춰 진한 배경 + 흰 글자로 만들고, 카드용은 배경을
    조금만 진하게 하고 글자를 같은 색 계열의 진한 색으로 만든다.
    """
    color = QColor(hex_color or "#dbeafe")
    if not color.isValid():
        color = QColor("#dbeafe")
    hue, sat, _val, _alpha = color.getHsvF()
    gray = sat < 0.08
    if not dark:
        if strong:
            if gray:
                return "#5b6472", "#ffffff", "#374151"
            bg = QColor.fromHsvF(hue, 0.78, 0.66)
            accent = QColor.fromHsvF(hue, 0.88, 0.52)
            return bg.name(), "#ffffff", accent.name()
        if gray:
            return "#e2e8f0", "#1f2937", "#64748b"
        bg = QColor.fromHsvF(hue, min(0.48, sat + 0.24), 0.97)
        fg = QColor.fromHsvF(hue, 0.78, 0.27)
        accent = QColor.fromHsvF(hue, 0.85, 0.62)
        return bg.name(), fg.name(), accent.name()
    if strong:
        if gray:
            return "#4b5563", "#ffffff", "#9ca3af"
        bg = QColor.fromHsvF(hue, min(0.78, sat + 0.38), 0.50)
        fg = QColor.fromHsvF(hue, 0.12, 1.0)
        accent = QColor.fromHsvF(hue, 0.85, 0.92)
        return bg.name(), fg.name(), accent.name()
    if gray:
        return "#333a46", "#e8ecf3", "#9ca3af"
    bg = QColor.fromHsvF(hue, min(0.62, sat + 0.32), 0.38)
    fg = QColor.fromHsvF(hue, 0.18, 0.98)
    accent = QColor.fromHsvF(hue, 0.85, 0.9)
    return bg.name(), fg.name(), accent.name()


def _stylesheet(theme: Theme, font_pt: int) -> str:
    pad_v = scaled(5, font_pt)
    pad_h = scaled(12, font_pt)
    radius = scaled(8, font_pt)
    return f"""
    QMainWindow, QDialog, QWidget {{ background: {theme.bg};
        color: {theme.text}; }}
    QLabel {{ background: transparent; }}
    QMenuBar {{ background: {theme.bg}; color: {theme.text}; }}
    QMenuBar::item:selected {{ background: {theme.hover}; }}
    QMenu {{ background: {theme.surface}; color: {theme.text};
        border: 1px solid {theme.border}; }}
    QMenu::item:selected {{ background: {theme.hover}; }}
    QPushButton {{ background: {theme.surface_alt}; color: {theme.text};
        border: 1px solid {theme.border}; border-radius: {radius}px;
        padding: {pad_v}px {pad_h}px; }}
    QPushButton:hover {{ background: {theme.hover}; }}
    QPushButton:checked {{ background: {theme.accent};
        color: {theme.on_accent}; border-color: {theme.accent};
        font-weight: bold; }}
    QPushButton:disabled {{ color: {theme.other_month}; }}
    QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox,
    QDateEdit, QTimeEdit, QKeySequenceEdit {{
        background: {theme.surface}; color: {theme.text};
        border: 1px solid {theme.border}; border-radius: {radius}px;
        padding: {pad_v}px {scaled(8, font_pt)}px; }}
    QComboBox QAbstractItemView {{ background: {theme.surface};
        color: {theme.text}; selection-background-color: {theme.hover}; }}
    QListWidget {{ background: {theme.surface}; color: {theme.text};
        border: 1px solid {theme.border}; border-radius: {radius}px; }}
    QListWidget::item:selected {{ background: {theme.selected_bg};
        color: {theme.text}; }}
    QTabWidget::pane {{ border: 1px solid {theme.border};
        border-radius: {radius}px; background: {theme.bg}; }}
    QTabBar::tab {{ background: {theme.surface_alt};
        color: {theme.muted}; border: 1px solid {theme.border};
        border-bottom: none; padding: {pad_v}px {pad_h}px;
        border-top-left-radius: {radius}px;
        border-top-right-radius: {radius}px; }}
    QTabBar::tab:selected {{ background: {theme.bg};
        color: {theme.text}; font-weight: bold; }}
    QScrollArea {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent;
        width: {scaled(10, font_pt)}px; }}
    QScrollBar::handle:vertical {{ background: {theme.border};
        border-radius: {scaled(5, font_pt)}px;
        min-height: {scaled(28, font_pt)}px; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0; }}
    QSplitter::handle {{ background: transparent; }}
    QSplitter::handle:vertical {{ height: {scaled(12, font_pt)}px; }}
    QToolTip {{ background: {theme.surface}; color: {theme.text};
        border: 1px solid {theme.border}; }}
    QCheckBox, QRadioButton {{ background: transparent;
        spacing: {scaled(6, font_pt)}px; }}
    QCalendarWidget QWidget {{ background: {theme.surface};
        color: {theme.text}; }}
    QCalendarWidget QAbstractItemView {{ background: {theme.surface};
        color: {theme.text};
        selection-background-color: {theme.accent};
        selection-color: {theme.on_accent}; }}
    """


def apply_theme(app, mode: str, font_pt: int) -> Theme:
    """앱 전체에 테마와 폰트 크기를 적용하고 현재 테마를 돌려준다."""
    global _current
    _current = DARK if resolve_dark(mode) else LIGHT
    theme = _current

    font = app.font()
    font.setPointSize(font_pt)
    app.setFont(font)

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(theme.bg))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Base, QColor(theme.surface))
    palette.setColor(QPalette.ColorRole.AlternateBase,
                     QColor(theme.surface_alt))
    palette.setColor(QPalette.ColorRole.Text, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Button,
                     QColor(theme.surface_alt))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(theme.accent))
    palette.setColor(QPalette.ColorRole.HighlightedText,
                     QColor(theme.on_accent))
    palette.setColor(QPalette.ColorRole.PlaceholderText,
                     QColor(theme.muted))
    app.setPalette(palette)
    app.setStyleSheet(_stylesheet(theme, font_pt))
    return theme
