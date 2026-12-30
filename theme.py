"""라이트/다크 테마와 폰트 크기 비례 스케일.

- 테마 모드: "system"(윈도우 설정 따르기) / "light" / "dark"
- apply_theme()가 앱 전체 스타일시트와 팔레트를 적용하고,
  개별 위젯은 current()로 현재 테마 색상을 읽어 자기 스타일을 만든다.
- 폰트 크기가 바뀌면 여백·버튼·카드 크기도 비례해 커지도록
  scaled() 헬퍼를 제공한다. (기준 폰트 10pt)
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QGuiApplication,
    QPainter,
    QPalette,
    QPen,
    QPolygonF,
)
from PyQt6.QtWidgets import QProxyStyle, QStyle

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
_current_font_pt: int = BASE_FONT_PT
_style_owner = None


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
    QCalendarWidget QWidget {{ background: {theme.surface};
        color: {theme.text}; }}
    QCalendarWidget QAbstractItemView {{ background: {theme.surface};
        color: {theme.text};
        selection-background-color: {theme.accent};
        selection-color: {theme.on_accent}; }}
    """


class IndicatorProxyStyle(QProxyStyle):
    """체크박스·라디오 버튼 표시자(indicator)를 직접 그리는 스타일.

    윈도우 11 + PyQt6에서 앱 전체 스타일시트가 QCheckBox/QRadioButton의
    표시자를 건드리면 네이티브 표시자가 깨져(체크된 라디오의 점이 사라지고
    체크박스가 흐린 ✓만 보임) 렌더링이 망가진다. 여기서 표시자를
    QPainter로 직접 그려 OS·테마·해상도에 상관없이 똑같이 보이게 한다.
    외부 이미지 파일을 쓰지 않으므로 PyInstaller 실행 파일에서도 깨지지
    않는다.
    """

    def pixelMetric(self, metric, option=None, widget=None):  # noqa: N802
        pm = QStyle.PixelMetric
        if metric in (pm.PM_IndicatorWidth, pm.PM_IndicatorHeight,
                      pm.PM_ExclusiveIndicatorWidth,
                      pm.PM_ExclusiveIndicatorHeight):
            return scaled(17, _current_font_pt)
        if metric in (pm.PM_CheckBoxLabelSpacing,
                      pm.PM_RadioButtonLabelSpacing):
            return scaled(7, _current_font_pt)
        return super().pixelMetric(metric, option, widget)

    def drawPrimitive(self, element, option, painter, widget=None):  # noqa: N802
        pe = QStyle.PrimitiveElement
        if element == pe.PE_IndicatorCheckBox:
            self._draw_check_box(option, painter)
            return
        if element == pe.PE_IndicatorRadioButton:
            self._draw_radio_button(option, painter)
            return
        super().drawPrimitive(element, option, painter, widget)

    # -- 도우미 -------------------------------------------------------------

    @staticmethod
    def _center_square(option) -> QRectF:
        rect = QRectF(option.rect)
        side = min(rect.width(), rect.height())
        return QRectF(rect.center().x() - side / 2,
                      rect.center().y() - side / 2, side, side)

    @staticmethod
    def _state(option) -> tuple[bool, bool, bool, bool, bool]:
        st = QStyle.StateFlag
        state = option.state
        enabled = bool(state & st.State_Enabled)
        hovered = bool(state & st.State_MouseOver)
        checked = bool(state & st.State_On)
        partial = bool(state & st.State_NoChange)
        has_focus = bool(state & st.State_HasFocus)
        return enabled, hovered, checked, partial, has_focus

    @staticmethod
    def _with_alpha(color: str, alpha: int) -> QColor:
        c = QColor(color)
        c.setAlpha(alpha)
        return c

    def _draw_focus_ring(self, painter: QPainter, rect: QRectF,
                         theme: Theme) -> None:
        pen = QPen(self._with_alpha(theme.accent, 110))
        pen.setWidthF(max(1.5, rect.width() * 0.10))
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(-1.5, -1.5, 1.5, 1.5),
                                rect.width() * 0.30,
                                rect.width() * 0.30)

    def _draw_check_box(self, option, painter: QPainter) -> None:
        theme = _current
        enabled, hovered, checked, partial, has_focus = self._state(option)
        rect = self._center_square(option)
        pen_w = max(1.5, rect.width() * 0.10)
        rect = rect.adjusted(pen_w / 2, pen_w / 2, -pen_w / 2, -pen_w / 2)
        radius = max(2.5, rect.width() * 0.24)

        if not enabled:
            fill = theme.surface_alt
            border = theme.border
            mark = theme.other_month
            if checked or partial:
                fill = mix_colors(theme.surface_alt, theme.text, 0.35)
                mark = theme.bg
        elif checked or partial:
            if theme.dark:
                fill = theme.accent
                border = theme.accent
                mark = theme.on_accent
            else:
                fill = theme.text
                border = theme.text
                mark = theme.surface
        else:
            fill = theme.surface_alt if hovered else theme.surface
            border = theme.accent if hovered else theme.muted
            mark = theme.on_accent

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if has_focus and enabled:
            focus = QRectF(option.rect)
            focus_side = min(focus.width(), focus.height())
            frect = QRectF(focus.center().x() - focus_side / 2,
                           focus.center().y() - focus_side / 2,
                           focus_side, focus_side)
            self._draw_focus_ring(painter, frect, theme)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(rect, radius, radius)

        pen = QPen(QColor(border))
        pen.setWidthF(pen_w)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen)
        painter.drawRoundedRect(rect, radius, radius)

        if partial:
            pen = QPen(QColor(mark))
            pen.setWidthF(max(2.0, rect.width() * 0.15))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            y = rect.center().y()
            painter.drawLine(QPointF(rect.left() + rect.width() * 0.25, y),
                             QPointF(rect.right() - rect.width() * 0.25, y))
        elif checked:
            pen = QPen(QColor(mark))
            pen.setWidthF(max(2.0, rect.width() * 0.155))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            x, y = rect.left(), rect.top()
            w, h = rect.width(), rect.height()
            painter.drawPolyline(QPolygonF([
                QPointF(x + w * 0.24, y + h * 0.52),
                QPointF(x + w * 0.43, y + h * 0.71),
                QPointF(x + w * 0.77, y + h * 0.30),
            ]))
        painter.restore()

    def _draw_radio_button(self, option, painter: QPainter) -> None:
        theme = _current
        enabled, hovered, checked, _partial, has_focus = self._state(option)
        rect = self._center_square(option)
        pen_w = max(1.6, rect.width() * 0.105)
        rect = rect.adjusted(pen_w / 2, pen_w / 2, -pen_w / 2, -pen_w / 2)

        if not enabled:
            fill = theme.surface_alt
            border = theme.border
            dot = theme.other_month
        elif checked:
            fill = theme.surface
            if theme.dark:
                border = theme.accent
                dot = theme.accent
            else:
                border = theme.text
                dot = theme.text
        else:
            fill = theme.surface_alt if hovered else theme.surface
            border = theme.accent if hovered else theme.muted
            dot = theme.accent

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if has_focus and enabled:
            focus = QRectF(option.rect)
            side = min(focus.width(), focus.height())
            frect = QRectF(focus.center().x() - side / 2,
                           focus.center().y() - side / 2, side, side)
            self._draw_focus_ring(painter, frect, theme)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(fill))
        painter.drawEllipse(rect)

        pen = QPen(QColor(border))
        pen.setWidthF(pen_w)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen)
        painter.drawEllipse(rect)

        if checked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(dot))
            dot_size = rect.width() * 0.52
            dot_rect = QRectF(rect.center().x() - dot_size / 2,
                              rect.center().y() - dot_size / 2,
                              dot_size, dot_size)
            painter.drawEllipse(dot_rect)
        painter.restore()


def ensure_indicator_style(app) -> None:
    """앱 스타일이 IndicatorProxyStyle을 거치도록 한 번만 설치한다."""
    global _style_owner
    if _style_owner is app:
        return
    if not isinstance(app.style(), IndicatorProxyStyle):
        app.setStyle(IndicatorProxyStyle())
    _style_owner = app


def current() -> Theme:
    return _current


def apply_theme(app, mode: str, font_pt: int) -> Theme:
    """앱 전체에 테마와 폰트 크기를 적용하고 현재 테마를 돌려준다."""
    global _current, _current_font_pt
    _current = DARK if resolve_dark(mode) else LIGHT
    _current_font_pt = font_pt
    theme = _current
    ensure_indicator_style(app)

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
