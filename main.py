"""달력 + 메모 (CalendarMemo) — 진입점.

실행: python main.py
데이터는 %APPDATA%\\CalendarMemo (Windows) 에 저장된다.
(설정에서 OneDrive/Google Drive 동기화 폴더로 바꿀 수 있다.)
전역 단축키 기본값: Ctrl+Alt+C (달력 열기), Ctrl+Alt+M (미니 달력).
"""

from __future__ import annotations

import sys
import threading
from datetime import date, time
from pathlib import Path

from PyQt6.QtCore import QRectF, QSettings, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QSplitterHandle,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from alarm import AlarmScheduler
from autostart import MINIMIZED_ARG, set_autostart
from calendar_widget import CalendarWidget
from db import Event, Store, event_from_dict, event_to_dict, is_repeating, \
    next_occurrence
from event_dialog import EventDialog
from extra_dialogs import SearchDialog, SettingsDialog, TrashDialog
from holidays import (
    HolidayCache,
    apply_fetched_holidays,
    cache_is_stale,
    default_update_years,
    holiday_cache_path,
    holiday_name,
    load_cached_holidays,
    update_holiday_cache,
)
from hotkeys import GlobalHotkeys, bring_to_front
from ime import KoreanImeHelper
from mini_calendar import MiniCalendar
from share import build_share_html, build_share_text, events_to_ics, \
    parse_ics
from smart import parse_natural
from theme import apply_theme, current as current_theme, event_colors, \
    scaled
from weather import geocode, get_weather, weather_label

WEEKDAY_NAMES = ["월", "화", "수", "목", "금", "토", "일"]
BLUE = "#2563eb"

# 지오코딩이 엉뚱한 동네를 잡는 도시 이름 보정
CITY_ALIASES = {
    "대전": "대전광역시", "서울": "서울특별시", "부산": "부산광역시",
    "대구": "대구광역시", "인천": "인천광역시", "광주": "광주광역시",
    "울산": "울산광역시", "세종": "세종특별자치시",
}
DEFAULT_CITY = "대전"
DEFAULT_LAT_LON = (36.35, 127.38)


def make_app_icon() -> QIcon:
    """별도 아이콘 파일 없이 간단한 달력 아이콘을 그린다."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    from PyQt6.QtGui import QPainter
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(BLUE))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 8, 56, 52, 8, 8)
    painter.setBrush(QColor("white"))
    painter.drawRoundedRect(4, 22, 56, 38, 8, 8)
    painter.setPen(QColor("#1e3a5f"))
    font = QFont()
    font.setPointSize(22)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter,
                     str(date.today().day))
    painter.end()
    return QIcon(pixmap)


class GripSplitterHandle(QSplitterHandle):
    """눈에 잘 띄는 높이 조절 손잡이.

    얇은 선만 있으면 사용자가 조절 지점을 찾기 어려워, 가운데에
    알약 모양 그립(점 3개)을 그리고 마우스를 올리면 강조색으로
    바뀐다. 드래그하면 달력/일정 영역 높이가 조절된다.
    """

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self._hover = False
        self.setCursor(Qt.CursorShape.SplitVCursor)
        self.setMouseTracking(True)

    def enterEvent(self, event):  # noqa: N802 (Qt 이름)
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):  # noqa: N802
        theme = current_theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        # 손잡이 띠 배경 + 위아래 경계선
        painter.fillRect(rect, QColor(theme.surface_alt))
        painter.setPen(QColor(theme.border))
        painter.drawLine(rect.left(), rect.top(),
                         rect.right(), rect.top())
        painter.drawLine(rect.left(), rect.bottom(),
                         rect.right(), rect.bottom())
        # 가운데 알약 그립
        grip_w = min(96, max(48, rect.width() // 5))
        grip_h = max(7, rect.height() - 3)
        grip = QRectF(rect.center().x() - grip_w / 2,
                      rect.center().y() - grip_h / 2,
                      grip_w, grip_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(
            theme.accent if self._hover else theme.muted))
        painter.drawRoundedRect(grip, grip_h / 2, grip_h / 2)
        # 그립 위 점 3개
        painter.setBrush(QColor(theme.bg))
        dot_r = max(1.2, grip_h * 0.16)
        for i in (-1, 0, 1):
            cx = rect.center().x() + i * grip_w * 0.22
            cy = rect.center().y()
            painter.drawEllipse(
                QRectF(cx - dot_r, cy - dot_r, dot_r * 2, dot_r * 2))
        painter.end()


class GripSplitter(QSplitter):
    """GripSplitterHandle을 쓰는 스플리터."""

    def createHandle(self):  # noqa: N802 (Qt 이름)
        return GripSplitterHandle(self.orientation(), self)


class EventCard(QFrame):
    """일정 카드 한 장. 클릭 선택, 더블클릭 수정, 우클릭 메뉴."""

    clicked = pyqtSignal(int)
    double_clicked = pyqtSignal(int)
    context_requested = pyqtSignal(int, object)

    def __init__(self, event_id: int, parent=None):
        super().__init__(parent)
        self.event_id = event_id
        self._bg = "#dbeafe"
        self._selected = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Preferred)

    def set_colors(self, bg: str, accent: str, font_pt: int) -> None:
        self._bg = bg
        self._accent = accent
        self._font_pt = font_pt
        self._restyle()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self._restyle()

    def _restyle(self) -> None:
        radius = scaled(10, self._font_pt)
        border = (f"border:2px solid {self._accent};"
                  if self._selected else "border:2px solid transparent;")
        self.setStyleSheet(
            f"EventCard {{ background:{self._bg};"
            f" border-radius:{radius}px; {border} }}")

    def mousePressEvent(self, event):  # noqa: N802
        self.clicked.emit(self.event_id)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        self.double_clicked.emit(self.event_id)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):  # noqa: N802
        self.context_requested.emit(self.event_id, event.globalPos())
        event.accept()


class MainWindow(QMainWindow):
    holiday_update_done = pyqtSignal(object)
    weather_update_done = pyqtSignal(object)

    def __init__(self, store: Store):
        super().__init__()
        self.store = store
        self._force_quit = False
        self.settings = QSettings("CalendarMemo", "CalendarMemo")
        self.weather_by_date: dict[date, dict] = {}

        # 공휴일 캐시를 먼저 적용한 뒤 달력을 만든다.
        self.holiday_cache_file = holiday_cache_path(store.data_dir)
        self.holiday_cache = load_cached_holidays(
            self.holiday_cache_file)
        self._holiday_update_in_progress = False
        self._holiday_update_callbacks = []
        self._holiday_manual_requested = False
        self.holiday_update_done.connect(self._on_holiday_update_done)
        self.weather_update_done.connect(self._on_weather_done)

        self.font_pt = self.settings.value("font_pt", 10, type=int)
        self.theme_mode = self.settings.value(
            "theme_mode", "system", type=str)
        app = QApplication.instance()
        self.theme = apply_theme(app, self.theme_mode, self.font_pt) \
            if app is not None else None
        # 입력칸 포커스 시 한글 IME 모드로 기본 전환 (윈도우 전용,
        # 설정에서 끌 수 있음)
        self.ime_helper = KoreanImeHelper(self.settings, self)
        if app is not None:
            app.installEventFilter(self.ime_helper)
        self.setWindowTitle("달력 메모")
        self.setWindowIcon(make_app_icon())
        self.resize(980, 900)

        # 달력을 먼저 만든다. 제목/하단 바가 버튼 연결 시
        # self.calendar를 즉시 참조하므로 순서가 바뀌면 안 된다.
        self.calendar = CalendarWidget(font_pt=self.font_pt,
                                       dark=self.theme.dark)
        self.calendar.set_options(
            show_count=self.settings.value(
                "opt_show_count", True, type=bool),
            show_weather=self.settings.value(
                "opt_weather", True, type=bool))
        view_mode = self.settings.value("view_mode", "month", type=str)
        if view_mode in ("month", "week", "day"):
            self.calendar.set_view_mode(view_mode)

        central = QWidget()
        root = QVBoxLayout(central)
        self.root_layout = root
        root.addLayout(self._build_top_bar())
        root.addLayout(self._build_title_row())

        # 달력(위) / 해당 일 일정(아래) 높이 조절 스플리터
        # 가운데 그립을 드래그해 높이를 조절한다.
        self.splitter = GripSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(True)
        self.splitter.setHandleWidth(scaled(14, self.font_pt))
        self.splitter.addWidget(self.calendar)

        self.day_panel = QWidget()
        panel_layout = QVBoxLayout(self.day_panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        day_header = QHBoxLayout()
        self.day_title = QLabel("")
        day_header.addWidget(self.day_title)
        day_header.addStretch(1)
        self.day_subtitle = QLabel("")
        day_header.addWidget(self.day_subtitle)
        self.collapse_btn = QPushButton("▼ 일정 접기")
        self.collapse_btn.setToolTip(
            "아래 일정 영역을 접어 달력을 크게 봅니다")
        self.collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_btn.clicked.connect(self._toggle_day_panel)
        day_header.addWidget(self.collapse_btn)
        panel_layout.addLayout(day_header)

        # 일정 카드 반응형 그리드 (너비 따라 1/2/3단 자동)
        self.event_scroll = QScrollArea()
        self.event_scroll.setWidgetResizable(True)
        self.event_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.event_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.event_grid_widget = QWidget()
        self.event_grid_widget.setStyleSheet("background:transparent;")
        self.event_scroll.viewport().setStyleSheet(
            "background:transparent;")
        self.event_grid = QGridLayout(self.event_grid_widget)
        self.event_grid.setContentsMargins(0, 0, 0, 0)
        self.event_scroll.setWidget(self.event_grid_widget)
        self.event_scroll.viewport().installEventFilter(self)
        panel_layout.addWidget(self.event_scroll, stretch=1)
        self.event_cards: list[EventCard] = []
        self._day_events: list[Event] = []
        self._selected_event_id_value = None
        self._grid_columns = 1

        self.splitter.addWidget(self.day_panel)
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, True)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.calendar.setMinimumHeight(180)
        self.day_panel.setMinimumHeight(0)
        # 크기 힌트가 스플리터 비율을 임의로 재배분하지 않게 한다
        for widget in (self.calendar, self.day_panel):
            widget.setSizePolicy(QSizePolicy.Policy.Expanding,
                                 QSizePolicy.Policy.Ignored)
        self.splitter.splitterMoved.connect(self._on_splitter_moved)
        handle = self.splitter.handle(1)
        if handle is not None:
            handle.installEventFilter(self)
            handle.setToolTip(
                "드래그해 높이 조절 · 더블클릭하면 일정 영역 접기/펼치기")
        root.addWidget(self.splitter, stretch=1)

        root.addLayout(self._build_bottom_bar())
        self.setCentralWidget(central)
        self._restore_splitter()

        self.calendar.date_selected.connect(self._on_date_selected)
        self.calendar.date_double_clicked.connect(
            lambda day: self._add_event(day))
        self.calendar.hour_double_clicked.connect(
            self._add_event_at_hour)
        self.calendar.range_changed.connect(self.refresh)

        self.mini = MiniCalendar(store, self.settings,
                                 font_pt=self.font_pt,
                                 dark=self.theme.dark)
        self.mini.add_requested.connect(self._add_event)
        self.mini.edit_requested.connect(self._edit_event_by_id)
        self.mini.visibility_changed.connect(
            lambda visible: self.settings.setValue(
                "mini_visible", visible))

        self._build_menu()
        self._build_tray()

        self.hotkeys = GlobalHotkeys(self)
        failures = self._register_hotkeys()
        if failures and self.tray is not None:
            self.tray.showMessage(
                "달력 메모", "\n".join(failures),
                QSystemTrayIcon.MessageIcon.Warning, 6000)

        self.scheduler = AlarmScheduler(
            store, parent=self, on_alarm=self._tray_notify,
            font_pt_provider=lambda: self.font_pt + 1,
            theme_provider=lambda: self.theme.dark)
        self.scheduler.start()

        self.holiday_timer = QTimer(self)
        self.holiday_timer.timeout.connect(self._maybe_update_holidays)
        self.holiday_timer.start(24 * 60 * 60 * 1000)
        QTimer.singleShot(1000, self._maybe_update_holidays)

        # 날씨: 시작 시 + 3시간마다 백그라운드 갱신
        self.weather_timer = QTimer(self)
        self.weather_timer.timeout.connect(self._refresh_weather)
        self.weather_timer.start(3 * 60 * 60 * 1000)
        QTimer.singleShot(1500, self._refresh_weather)

        self._apply_font(self.font_pt)
        self._update_title()
        self.refresh()
        self._on_date_selected(self.calendar.selected)
        if self.settings.value("mini_visible", False, type=bool):
            self.mini.show()

    # -- 상단/제목/하단 바 -----------------------------------------------------

    def _build_top_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        self.app_title = QLabel("📅 MY CALENDAR")
        bar.addWidget(self.app_title)
        bar.addStretch(1)

        self.natural_edit = QLineEdit()
        self.natural_edit.setPlaceholderText(
            "자연어 등록: 금요일 오후 3시 병원")
        self.natural_edit.returnPressed.connect(self._natural_add)
        bar.addWidget(self.natural_edit)
        self.natural_edit.setVisible(self.settings.value(
            "opt_natural_input", True, type=bool))

        self.search_btn = QPushButton("🔍")
        self.search_btn.setToolTip("일정 검색 (Ctrl+F)")
        self.search_btn.clicked.connect(self._open_search)
        bar.addWidget(self.search_btn)
        self.settings_btn = QPushButton("⚙")
        self.settings_btn.setToolTip("설정")
        self.settings_btn.clicked.connect(self._open_settings)
        bar.addWidget(self.settings_btn)
        return bar

    def _build_title_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.month_title = QLabel("")
        row.addWidget(self.month_title)
        row.addStretch(1)

        self.view_buttons = {}
        for label, mode in [("월간", "month"), ("주간", "week"),
                            ("일간", "day")]:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.clicked.connect(
                lambda _checked=False, m=mode: self._set_view_mode(m))
            self.view_buttons[mode] = btn
            row.addWidget(btn)

        self.prev_btn = QPushButton("‹")
        self.next_btn = QPushButton("›")
        for btn, delta in ((self.prev_btn, -1), (self.next_btn, 1)):
            btn.clicked.connect(
                lambda _checked=False, d=delta: self.calendar.move(d))
            row.addWidget(btn)

        self.today_btn = QPushButton("오늘")
        self.today_btn.clicked.connect(self.calendar.go_today)
        row.addWidget(self.today_btn)
        self._sync_view_buttons()
        return row

    def _sync_view_buttons(self) -> None:
        if not hasattr(self, "view_buttons"):
            return
        mode = getattr(self.calendar, "view_mode", "month") \
            if hasattr(self, "calendar") else \
            self.settings.value("view_mode", "month", type=str)
        theme = self.theme
        radius = scaled(8, self.font_pt)
        pad = (f"padding:{scaled(6, self.font_pt)}px"
               f" {scaled(12, self.font_pt)}px;")
        for key, btn in self.view_buttons.items():
            btn.setChecked(key == mode)
            btn.setStyleSheet(
                f"background:{theme.accent}; color:{theme.on_accent};"
                f" font-weight:bold; border:none;"
                f" border-radius:{radius}px; {pad}"
                if key == mode else
                f"background:{theme.surface_alt}; color:{theme.text};"
                f" border:none; border-radius:{radius}px; {pad}")

    def _set_view_mode(self, mode: str) -> None:
        self.settings.setValue("view_mode", mode)
        self.calendar.set_view_mode(mode)
        self._sync_view_buttons()
        self._update_title()
        self.refresh()

    def _update_title(self) -> None:
        self.month_title.setText(self.calendar.title_text())

    def _build_bottom_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        self.bottom_buttons = []
        for label, handler in [
            ("달력", self.calendar.go_today),
            ("검색", self._open_search),
            ("휴지통", self._open_trash),
            ("미니 달력", self._toggle_mini),
            ("설정", self._open_settings),
        ]:
            btn = QPushButton(label)
            btn.clicked.connect(handler)
            self.bottom_buttons.append(btn)
            bar.addWidget(btn)
        self.panel_toggle_btn = QPushButton("▼ 일정 접기")
        self.panel_toggle_btn.setToolTip(
            "아래 일정 영역 접기/펼치기")
        self.panel_toggle_btn.setCursor(
            Qt.CursorShape.PointingHandCursor)
        self.panel_toggle_btn.clicked.connect(self._toggle_day_panel)
        self.bottom_buttons.append(self.panel_toggle_btn)
        bar.addWidget(self.panel_toggle_btn)
        bar.addStretch(1)
        self.add_btn = QPushButton("＋")
        self.add_btn.setToolTip("일정 추가")
        self.add_btn.clicked.connect(
            lambda: self._add_event(self.calendar.selected))
        bar.addWidget(self.add_btn)
        return bar

    # -- 테마·폰트 스케일 ------------------------------------------------------

    def _style_chrome(self) -> None:
        """폰트 크기·테마에 맞춰 상단/하단 바 크기와 색을 다시 입힌다."""
        theme, pt = self.theme, self.font_pt
        margin_h, margin_v = scaled(16, pt), scaled(10, pt)
        self.root_layout.setContentsMargins(
            margin_h, margin_v, margin_h, margin_v)
        self.root_layout.setSpacing(scaled(8, pt))

        title_font = QFont()
        title_font.setPointSize(pt + 5)
        title_font.setBold(True)
        self.app_title.setFont(title_font)
        month_font = QFont()
        month_font.setPointSize(pt + 12)
        month_font.setBold(True)
        self.month_title.setFont(month_font)
        day_font = QFont()
        day_font.setPointSize(pt + 6)
        day_font.setBold(True)
        self.day_title.setFont(day_font)
        self.day_subtitle.setStyleSheet(f"color:{theme.muted};")

        self.natural_edit.setMinimumWidth(scaled(150, pt))
        icon_style = (f"border:none; background:transparent;"
                      f" font-size:{pt + 6}pt;"
                      f" padding:{scaled(4, pt)}px;")
        self.search_btn.setStyleSheet(icon_style)
        self.settings_btn.setStyleSheet(icon_style)

        nav_size = scaled(36, pt)
        for btn in (self.prev_btn, self.next_btn):
            btn.setFixedSize(nav_size, nav_size)
            btn.setStyleSheet(
                f"background:{theme.surface_alt}; color:{theme.text};"
                f" border:none; border-radius:{scaled(8, pt)}px;"
                f" font-size:{pt + 8}pt;")
        self.today_btn.setStyleSheet(
            f"background:{theme.accent}; color:{theme.on_accent};"
            f" font-weight:bold; border:none;"
            f" border-radius:{scaled(8, pt)}px;"
            f" padding:{scaled(8, pt)}px {scaled(16, pt)}px;")
        self._sync_view_buttons()

        for btn in self.bottom_buttons:
            btn.setStyleSheet(
                f"border:none; background:transparent;"
                f" color:{theme.muted}; font-size:{pt + 1}pt;"
                f" padding:{scaled(6, pt)}px {scaled(10, pt)}px;")
        # 일정 접기/펼치기 버튼은 눈에 띄게 강조색 버튼으로
        toggle_style = (
            f"background:{theme.accent}; color:{theme.on_accent};"
            f" font-weight:bold; border:none;"
            f" border-radius:{scaled(8, pt)}px;"
            f" font-size:{pt + 1}pt;"
            f" padding:{scaled(7, pt)}px {scaled(14, pt)}px;")
        self.panel_toggle_btn.setStyleSheet(toggle_style)
        if hasattr(self, "collapse_btn"):
            self.collapse_btn.setStyleSheet(toggle_style)
        add_size = scaled(52, pt)
        self.add_btn.setFixedSize(add_size, add_size)
        self.add_btn.setStyleSheet(
            f"background:{theme.accent}; color:{theme.on_accent};"
            f" font-size:{pt + 14}pt; font-weight:bold; border:none;"
            f" border-radius:{add_size // 2}px;")
        self.event_grid.setSpacing(scaled(8, pt))
        self._update_panel_toggle_text()

    def _apply_appearance(self, font_pt: int) -> None:
        """폰트 크기·테마를 전체 UI에 한 번에 적용한다."""
        self.font_pt = font_pt
        sizes_before = self.splitter.sizes() \
            if hasattr(self, "splitter") and self.isVisible() else None
        self.theme_mode = self.settings.value(
            "theme_mode", "system", type=str)
        app = QApplication.instance()
        if app is not None:
            self.theme = apply_theme(app, self.theme_mode, font_pt)
        self.calendar.set_theme(self.theme.dark)
        self.calendar.set_font_size(font_pt)
        if hasattr(self, "splitter"):
            self.splitter.setHandleWidth(scaled(14, font_pt))
            handle = self.splitter.handle(1)
            if handle is not None:
                handle.update()
        if hasattr(self, "mini"):
            self.mini.apply_theme(self.theme.dark)
            self.mini.apply_font(font_pt)
        self._style_chrome()
        self._render_day_cards()
        self._relayout_cards()
        if sizes_before and sum(sizes_before) > 0:
            # 폰트·테마 변경으로 달력/일정 비율이 초기화되지 않게 유지
            QTimer.singleShot(
                0, lambda: self.splitter.setSizes(sizes_before))

    # -- 달력/일정 영역 높이 조절·접기 ------------------------------------------

    def _restore_splitter(self) -> None:
        sizes = self.settings.value("splitter_sizes", None)
        collapsed = self.settings.value(
            "day_panel_collapsed", False, type=bool)
        self._day_panel_collapsed = collapsed
        self._last_splitter_sizes = None
        if sizes:
            try:
                sizes = [int(v) for v in sizes]
            except (TypeError, ValueError):
                sizes = None
        if sizes and len(sizes) == 2 and sizes[1] > 0:
            self._last_splitter_sizes = sizes
        if collapsed:
            total = sum(sizes) if sizes else 700
            initial = [total, 0]
        elif sizes:
            initial = sizes
        else:
            initial = [720, 200]
        self.splitter.setSizes(initial)
        # 창이 처음 배치될 때 크기 힌트로 덮이지 않게 표시 후 다시 적용
        self._splitter_initial_sizes = initial

    def _on_splitter_moved(self, _pos: int, _index: int) -> None:
        sizes = self.splitter.sizes()
        if sizes[1] <= 0:
            self._day_panel_collapsed = True
            self.settings.setValue("day_panel_collapsed", True)
        else:
            self._day_panel_collapsed = False
            self._last_splitter_sizes = sizes
            self.settings.setValue("splitter_sizes", sizes)
            self.settings.setValue("day_panel_collapsed", False)
        self._update_panel_toggle_text()
        self._relayout_cards()

    def _set_day_panel_collapsed(self, collapsed: bool) -> None:
        sizes = self.splitter.sizes()
        total = sum(sizes) or 700
        if collapsed:
            if sizes[1] > 0:
                self._last_splitter_sizes = sizes
                self.settings.setValue("splitter_sizes", sizes)
            self.splitter.setSizes([total, 0])
        else:
            restore = self._last_splitter_sizes
            if not restore or restore[1] <= 0:
                restore = [int(total * 0.6), int(total * 0.4)]
            self.splitter.setSizes(restore)
        self._day_panel_collapsed = collapsed
        self.settings.setValue("day_panel_collapsed", collapsed)
        self._update_panel_toggle_text()
        self._relayout_cards()

    def _toggle_day_panel(self) -> None:
        self._set_day_panel_collapsed(not self._day_panel_collapsed)

    def _update_panel_toggle_text(self) -> None:
        collapsed = getattr(self, "_day_panel_collapsed", False)
        text = "▲ 일정 펼치기" if collapsed else "▼ 일정 접기"
        if hasattr(self, "panel_toggle_btn"):
            self.panel_toggle_btn.setText(text)
        if hasattr(self, "collapse_btn"):
            self.collapse_btn.setText(text)

    def eventFilter(self, obj, event):  # noqa: N802
        from PyQt6.QtCore import QEvent
        if event.type() == QEvent.Type.MouseButtonDblClick and \
                obj is self.splitter.handle(1):
            self._toggle_day_panel()
            return True
        if event.type() == QEvent.Type.Resize and hasattr(
                self, "event_scroll") and \
                obj is self.event_scroll.viewport():
            self._relayout_cards()
        return super().eventFilter(obj, event)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        initial = getattr(self, "_splitter_initial_sizes", None)
        if initial:
            self._splitter_initial_sizes = None
            QTimer.singleShot(
                0, lambda: self.splitter.setSizes(initial))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "event_scroll"):
            self._relayout_cards()

    # -- 날짜 선택 / 일정 카드 --------------------------------------------------

    def _on_date_selected(self, day: date) -> None:
        self._update_title()
        weekday = WEEKDAY_NAMES[day.weekday()]
        holiday = holiday_name(day)
        self.day_title.setText(f"{day.month}월 {day.day}일 일정")

        events = self.store.events_on(day)
        subtitle = f"{weekday}요일 · 일정 {len(events)}개"
        if holiday:
            subtitle += f" · {holiday}"
        weather = self.weather_by_date.get(day)
        if weather and self.settings.value("opt_weather", True, type=bool):
            subtitle += (f" · {weather.get('icon', '')} "
                         f"{weather.get('label', '')}")
            if weather.get("tmax") is not None:
                subtitle += (f" {round(weather['tmax'])}°/"
                             f"{round(weather['tmin'])}°")
        self.day_subtitle.setText(subtitle)

        self._day_events = events
        if self._selected_event_id_value not in \
                {ev.id for ev in events}:
            self._selected_event_id_value = None
        self._render_day_cards()

    def _render_day_cards(self) -> None:
        """선택한 날 일정 카드를 다시 만든다 (테마·폰트 반영)."""
        if not hasattr(self, "event_grid"):
            return
        while self.event_grid.count():
            item = self.event_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 삭제 대기 중 옛 카드가 화면에 남지 않게 즉시 분리
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.event_cards = []
        if not self._day_events:
            label = QLabel("일정이 없습니다. ＋ 버튼으로 추가하세요.")
            label.setStyleSheet(f"color:{self.theme.muted};")
            self.event_grid.addWidget(label, 0, 0)
            self._grid_columns = 1
            return
        for ev in self._day_events:
            card = self._make_event_card(ev)
            card.clicked.connect(self._select_card)
            card.double_clicked.connect(self._edit_event_by_id)
            card.context_requested.connect(self._event_context_menu)
            card.set_selected(
                ev.id == self._selected_event_id_value)
            self.event_cards.append(card)
        self._relayout_cards(force=True)

    def _card_columns(self) -> int:
        """일정 영역 너비와 폰트 크기로 단 수를 정한다."""
        width = self.event_scroll.viewport().width()
        if width <= 0:
            width = max(320, self.width() - scaled(32, self.font_pt))
        min_card = scaled(250, self.font_pt)
        spacing = scaled(8, self.font_pt)
        return max(1, (width + spacing) // (min_card + spacing))

    def _relayout_cards(self, force: bool = False) -> None:
        """너비에 따라 카드를 1/2/3단으로 재배치한다."""
        if not hasattr(self, "event_grid") or not self.event_cards:
            return
        columns = self._card_columns()
        if not force and columns == self._grid_columns:
            return
        self._grid_columns = columns
        for card in self.event_cards:
            self.event_grid.removeWidget(card)
        for col in range(max(columns, 4)):
            self.event_grid.setColumnStretch(
                col, 1 if col < columns else 0)
        rows = (len(self.event_cards) + columns - 1) // columns
        for row in range(rows + 1):
            self.event_grid.setRowStretch(row, 1 if row == rows else 0)
        for i, card in enumerate(self.event_cards):
            self.event_grid.addWidget(
                card, i // columns, i % columns)
            card.show()

    def _select_card(self, event_id: int) -> None:
        self._selected_event_id_value = event_id
        for card in self.event_cards:
            card.set_selected(card.event_id == event_id)

    def _make_event_card(self, ev: Event) -> EventCard:
        card = EventCard(ev.id)
        bg, fg, accent = event_colors(ev.color, self.theme.dark)
        card.set_colors(bg, accent, self.font_pt)
        card.setMinimumWidth(scaled(220, self.font_pt))
        if ev.memo:
            card.setToolTip(ev.memo)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(
            0, scaled(8, self.font_pt), scaled(12, self.font_pt),
            scaled(8, self.font_pt))
        layout.setSpacing(scaled(10, self.font_pt))
        bar = QFrame()
        bar.setFixedWidth(scaled(4, self.font_pt))
        bar.setStyleSheet(
            f"background:{accent};"
            f" border-radius:{scaled(2, self.font_pt)}px;")
        layout.addWidget(bar)

        texts = QVBoxLayout()
        texts.setSpacing(2)
        if ev.all_day:
            when = "종일"
            range_text = "종일"
        elif ev.start_time:
            when = ev.start_time.strftime("%H:%M")
            range_text = when
            if ev.end_time:
                range_text += f" ~ {ev.end_time.strftime('%H:%M')}"
        else:
            when = ""
            range_text = ""
        marks = ""
        if is_repeating(ev):
            marks += "  🔁"
        attachments = self.store.list_attachments(ev.id)
        if attachments:
            marks += f"  📎{len(attachments)}"
        alarms = [a for a in self.store.get_alarms(ev.id) if a.enabled]
        if alarms:
            marks += "  ⏰"
        title_label = QLabel(f"{when}  {ev.title}{marks}".strip())
        title_label.setStyleSheet(f"color:{fg}; background:transparent;")
        title_label.setWordWrap(True)
        title_font = QFont()
        title_font.setPointSize(self.font_pt + 2)
        title_font.setBold(True)
        title_label.setFont(title_font)
        card.title_label = title_label
        texts.addWidget(title_label)

        sub_parts = [p for p in (range_text, ev.location, ev.category)
                     if p]
        if sub_parts:
            sub = QLabel(" · ".join(sub_parts))
            sub.setStyleSheet(
                f"color:{self.theme.muted}; background:transparent;")
            sub.setWordWrap(True)
            texts.addWidget(sub)
        layout.addLayout(texts, stretch=1)
        return card

    def refresh(self) -> None:
        first, last = self.calendar.visible_range()
        self.calendar.refresh_holidays()
        self.calendar.set_events(self.store.events_between(first, last))
        self._update_title()
        self._on_date_selected(self.calendar.selected)
        if hasattr(self, "mini"):
            self.mini.refresh()
        self._update_tray_tooltip()

    def _update_tray_tooltip(self) -> None:
        if getattr(self, "tray", None) is None:
            return
        today_events = self.store.events_on(date.today())
        if today_events:
            titles = ", ".join(ev.title for ev in today_events[:3])
            self.tray.setToolTip(
                f"달력 메모\n오늘 일정 {len(today_events)}개: {titles}")
        else:
            self.tray.setToolTip("달력 메모\n오늘 일정 없음")

    # -- 일정 추가/수정/삭제 ---------------------------------------------------

    def _add_event(self, day: date, prefill: dict | None = None) -> None:
        dialog = EventDialog(self.store, day, parent=self,
                             settings=self.settings, prefill=prefill)
        if dialog.exec() == EventDialog.DialogCode.Accepted:
            self._apply_dialog(dialog)

    def _add_event_at_hour(self, day: date, start: time) -> None:
        from datetime import datetime, timedelta
        end = (datetime.combine(day, start)
               + timedelta(hours=1)).time()
        self._add_event(day, prefill={"start_time": start,
                                      "end_time": end})

    def _natural_add(self) -> None:
        text = self.natural_edit.text().strip()
        if not text:
            return
        parsed = parse_natural(text)
        if not parsed:
            QMessageBox.information(
                self, "자연어 등록",
                "일정을 이해하지 못했습니다.\n"
                "예: 금요일 오후 3시 병원 / 내일 9시 30분 회의")
            return
        self.natural_edit.clear()
        self._add_event(parsed["date"], prefill={
            "title": parsed.get("title", ""),
            "start_time": parsed.get("start_time"),
            "end_time": parsed.get("end_time"),
            "all_day": parsed.get("all_day", False),
        })

    def _edit_selected(self) -> None:
        event_id = self._selected_event_id()
        if event_id is not None:
            self._edit_event_by_id(event_id)

    def _edit_event_by_id(self, event_id: int) -> None:
        event = self.store.get_event(event_id)
        if event is None or event.deleted_at is not None:
            return
        dialog = EventDialog(self.store, event.date, event=event,
                             parent=self, settings=self.settings)
        if dialog.exec() == EventDialog.DialogCode.Accepted:
            self._apply_dialog(dialog)

    def _delete_selected(self) -> None:
        event_id = self._selected_event_id()
        if event_id is None:
            return
        event = self.store.get_event(event_id)
        answer = QMessageBox.question(
            self, "일정 삭제",
            f"'{event.title}' 일정을 휴지통으로 이동할까요?\n"
            "휴지통에서 복원할 수 있고, 비우기 전까지 영원히 보관됩니다.")
        if answer == QMessageBox.StandardButton.Yes:
            self.store.delete_event(event_id)
            self.refresh()

    def _selected_event_id(self):
        return self._selected_event_id_value

    def _event_context_menu(self, event_id: int, global_pos) -> None:
        self._select_card(event_id)
        menu = QMenu(self)
        edit_action = menu.addAction("수정")
        share_html_action = menu.addAction("공유 HTML 내보내기 (첨부 포함)")
        share_text_action = menu.addAction("텍스트 요약 복사")
        menu.addSeparator()
        delete_action = menu.addAction("삭제 (휴지통으로)")
        chosen = menu.exec(global_pos)
        if chosen is edit_action:
            self._edit_event_by_id(event_id)
        elif chosen is share_html_action:
            self._share_event_html(event_id)
        elif chosen is share_text_action:
            self._share_event_text(event_id)
        elif chosen is delete_action:
            self._delete_selected()

    def _share_event_html(self, event_id: int) -> None:
        event = self.store.get_event(event_id)
        if event is None:
            return
        attachments = [{
            "filename": att.filename,
            "path": str(self.store.attachment_path(att)),
            "is_image": att.is_image,
        } for att in self.store.list_attachments(event_id)]
        html, warnings = build_share_html(
            event_to_dict(event), attachments)
        safe = "".join(c for c in event.title
                       if c not in '\\/:*?"<>|').strip()
        path, _ = QFileDialog.getSaveFileName(
            self, "공유 HTML 저장", f"{safe or '일정'}.html",
            "HTML 파일 (*.html)")
        if not path:
            return
        Path(path).write_text(html, encoding="utf-8")
        message = (f"공유 파일을 만들었습니다.\n{path}\n"
                   "프로그램이 없는 사람도 브라우저로 열 수 있어요.")
        if warnings:
            message += "\n\n주의:\n" + "\n".join(warnings)
        QMessageBox.information(self, "공유 완료", message)

    def _share_event_text(self, event_id: int) -> None:
        event = self.store.get_event(event_id)
        if event is None:
            return
        QApplication.clipboard().setText(
            build_share_text(event_to_dict(event)))
        QMessageBox.information(
            self, "복사 완료", "일정 요약을 클립보드에 복사했습니다.")

    def _apply_dialog(self, dialog: EventDialog) -> None:
        ev = dialog.result_event
        if ev is None:
            return
        if ev.id is None:
            self.store.add_event(ev)
        else:
            self.store.update_event(ev)

        for attachment_id in dialog.removed_attachment_ids:
            self.store.delete_attachment(attachment_id)
        for pending in dialog.pending_attachments:
            self.store.add_attachment(
                ev.id, pending.source_path, pending.display_name)

        self.store.set_alarms(ev.id, dialog.result_alarms)

        target = next_occurrence(ev, date.today()) or ev.date
        self.calendar.select(target, emit=False)
        self.refresh()

    # -- 검색 / 휴지통 / 설정 / 백업 / ICS ---------------------------------------

    def _open_search(self) -> None:
        dialog = SearchDialog(self.store, parent=self)
        if dialog.exec() != SearchDialog.DialogCode.Accepted:
            return
        if dialog.chosen_event_id is None:
            return
        event = self.store.get_event(dialog.chosen_event_id)
        if event is None:
            return
        if event.deleted_at is not None:
            answer = QMessageBox.question(
                self, "휴지통 항목",
                f"'{event.title}' 은(는) 휴지통에 있습니다. 복원할까요?")
            if answer != QMessageBox.StandardButton.Yes:
                return
            self.store.restore_event(event.id)
        self._restore_window()
        target = next_occurrence(event, date.today()) or event.date
        self.calendar.select(target)
        self.refresh()

    def _open_trash(self) -> None:
        dialog = TrashDialog(self.store, parent=self)
        dialog.exec()
        if dialog.changed:
            self.refresh()

    def _open_settings(self) -> None:
        last_updated = (self.holiday_cache.updated_at
                        if self.holiday_cache else None)
        old_city = self.settings.value("weather_city", DEFAULT_CITY,
                                       type=str)
        dialog = SettingsDialog(
            self.settings,
            parent=self,
            holiday_last_updated=last_updated,
            holiday_update_callback=lambda done:
                self._start_holiday_update(
                    manual=True, done_callback=done),
            current_data_dir=str(self.store.data_dir),
        )
        if dialog.exec() != SettingsDialog.DialogCode.Accepted:
            return
        ok, reason = (True, "")
        if sys.platform == "win32":
            ok, reason = set_autostart(
                self.settings.value("autostart", False, type=bool))
        if not ok:
            QMessageBox.warning(
                self, "자동 실행 설정 실패",
                f"윈도우 시작 시 자동 실행을 바꾸지 못했습니다.\n{reason}")
        self._apply_font(
            self.settings.value("font_pt", 10, type=int))
        self.tray_action.setChecked(
            self.settings.value("minimize_to_tray", True, type=bool))
        self.mini.top_check.setChecked(
            self.settings.value("mini_always_top", True, type=bool))
        self.calendar.set_options(
            show_count=self.settings.value(
                "opt_show_count", True, type=bool),
            show_weather=self.settings.value(
                "opt_weather", True, type=bool))
        self.natural_edit.setVisible(self.settings.value(
            "opt_natural_input", True, type=bool))
        new_city = self.settings.value("weather_city", DEFAULT_CITY,
                                       type=str)
        if new_city != old_city:
            self.settings.remove("weather_lat")
            self.settings.remove("weather_lon")
            self.settings.remove("weather_city_resolved")
        self._refresh_weather()
        failures = self._register_hotkeys()
        if failures:
            QMessageBox.warning(
                self, "단축키 등록 실패", "\n".join(failures))
        self.refresh()

    def _backup(self) -> None:
        default = f"CalendarMemo-backup-{date.today():%Y%m%d}.zip"
        path, _ = QFileDialog.getSaveFileName(
            self, "백업 내보내기", default, "zip 파일 (*.zip)")
        if not path:
            return
        try:
            self.store.backup_zip(Path(path))
        except OSError as exc:
            QMessageBox.warning(
                self, "백업 실패", f"백업을 만들지 못했습니다.\n{exc}")
            return
        QMessageBox.information(
            self, "백업 완료",
            f"DB와 첨부파일을 백업했습니다.\n{path}")

    def _export_ics(self) -> None:
        events = self.store.list_all_events()
        if not events:
            QMessageBox.information(
                self, "ICS 내보내기", "내보낼 일정이 없습니다.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "ICS 내보내기",
            f"CalendarMemo-{date.today():%Y%m%d}.ics",
            "ICS 파일 (*.ics)")
        if not path:
            return
        ics = events_to_ics([event_to_dict(ev) for ev in events])
        Path(path).write_text(ics, encoding="utf-8", newline="")
        QMessageBox.information(
            self, "ICS 내보내기 완료",
            f"일정 {len(events)}개를 내보냈습니다.\n{path}\n"
            "휴대폰 캘린더 앱에서 이 파일을 열면 일정이 들어갑니다.")

    def _import_ics(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "ICS 가져오기", "", "ICS 파일 (*.ics)")
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8-sig",
                                         errors="replace")
            parsed = parse_ics(text)
        except OSError as exc:
            QMessageBox.warning(
                self, "가져오기 실패", f"파일을 읽지 못했습니다.\n{exc}")
            return
        if not parsed:
            QMessageBox.information(
                self, "ICS 가져오기", "가져올 일정이 없습니다.")
            return
        answer = QMessageBox.question(
            self, "ICS 가져오기",
            f"일정 {len(parsed)}개를 가져올까요?\n"
            "첨부파일과 알람은 ICS에 없어 가져오지 않습니다.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        for data in parsed:
            self.store.add_event(event_from_dict(data))
        self.refresh()
        QMessageBox.information(
            self, "가져오기 완료", f"일정 {len(parsed)}개를 가져왔습니다.")

    # -- 날씨 -------------------------------------------------------------------

    def _refresh_weather(self) -> None:
        if not self.settings.value("opt_weather", True, type=bool):
            self.weather_by_date = {}
            self.calendar.set_weather({})
            return
        thread = threading.Thread(
            target=self._weather_worker, name="weather", daemon=True)
        thread.start()

    def _weather_worker(self) -> None:
        city = self.settings.value("weather_city", DEFAULT_CITY,
                                   type=str)
        lat = self.settings.value("weather_lat", None)
        lon = self.settings.value("weather_lon", None)
        resolved = self.settings.value(
            "weather_city_resolved", "", type=str)
        if lat is None or lon is None or resolved != city:
            if city == DEFAULT_CITY:
                lat, lon = DEFAULT_LAT_LON
            else:
                found = geocode(CITY_ALIASES.get(city, city))
                if found is None:
                    self.weather_update_done.emit({})
                    return
                lat, lon = found[0], found[1]
            self.settings.setValue("weather_lat", float(lat))
            self.settings.setValue("weather_lon", float(lon))
            self.settings.setValue("weather_city_resolved", city)
        cache_path = self.store.data_dir / "weather_cache.json"
        days = get_weather(float(lat), float(lon), cache_path)
        self.weather_update_done.emit(days)

    def _on_weather_done(self, days: dict) -> None:
        result = {}
        for iso, info in (days or {}).items():
            try:
                day = date.fromisoformat(iso)
            except ValueError:
                continue
            icon, label = weather_label(int(info.get("code", -1)))
            result[day] = {
                "icon": icon, "label": label,
                "tmax": info.get("tmax"), "tmin": info.get("tmin"),
            }
        self.weather_by_date = result
        self.calendar.set_weather(result)
        self._on_date_selected(self.calendar.selected)

    # -- 대한민국 공휴일 정기 업데이트 ----------------------------------------

    def _maybe_update_holidays(self) -> None:
        years = default_update_years()
        if cache_is_stale(self.holiday_cache, years=years):
            self._start_holiday_update(manual=False)

    def _start_holiday_update(self, manual=False, done_callback=None):
        if done_callback is not None:
            self._holiday_update_callbacks.append(done_callback)
        if manual:
            self._holiday_manual_requested = True
        if self._holiday_update_in_progress:
            return False
        self._holiday_update_in_progress = True
        thread = threading.Thread(
            target=self._holiday_update_worker,
            name="holiday-update", daemon=True)
        thread.start()
        return True

    def _holiday_update_worker(self) -> None:
        result = update_holiday_cache(self.holiday_cache_file)
        self.holiday_update_done.emit(result)

    def _on_holiday_update_done(self, result) -> None:
        self._holiday_update_in_progress = False
        callbacks = self._holiday_update_callbacks
        self._holiday_update_callbacks = []
        manual = self._holiday_manual_requested
        self._holiday_manual_requested = False

        if result.success:
            apply_fetched_holidays(result.holidays)
            self.holiday_cache = HolidayCache(
                holidays=result.holidays,
                updated_at=result.updated_at,
                years=result.years,
                sources=result.sources,
            )
            self.refresh()
            years = "·".join(str(year) for year in result.years)
            message = f"{years}년 공휴일 업데이트 완료"
            if result.sources:
                message += f" ({', '.join(result.sources)})"
        else:
            message = ("공휴일 업데이트에 실패해 기존 데이터를 "
                       "그대로 사용합니다.")
            if result.errors:
                message += f"\n{result.errors[0]}"

        last_updated = (self.holiday_cache.updated_at
                        if self.holiday_cache else None)
        for callback in callbacks:
            callback(result.success, message, last_updated)

        if manual and not callbacks:
            if result.success:
                QMessageBox.information(self, "공휴일 업데이트", message)
            else:
                QMessageBox.warning(self, "공휴일 업데이트", message)
        elif manual and self.tray is not None:
            self.tray.showMessage(
                "공휴일 업데이트", message,
                QSystemTrayIcon.MessageIcon.Information, 5000)

    def _apply_font(self, font_pt: int) -> None:
        self._apply_appearance(font_pt)
        self._on_date_selected(self.calendar.selected)

    # -- 단축키 / 미니 달력 -----------------------------------------------------

    def _register_hotkeys(self) -> list[str]:
        failures = []
        for name, key, callback in (
            ("main", "hotkey_main", self._restore_window),
            ("mini", "hotkey_mini", self._toggle_mini),
        ):
            sequence = self.settings.value(
                key,
                "Ctrl+Alt+C" if name == "main" else "Ctrl+Alt+M",
                type=str)
            ok, reason = self.hotkeys.register(name, sequence, callback)
            if not ok and sequence:
                failures.append(reason)
        return failures

    def _toggle_mini(self) -> None:
        if self.mini.isVisible():
            self.mini.hide()
            self.settings.setValue("mini_visible", False)
        else:
            self.mini.show()
            bring_to_front(
                self.mini, topmost=self.mini.top_check.isChecked())
            self.settings.setValue("mini_visible", True)

    # -- 메뉴 / 트레이 ---------------------------------------------------------

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu("옵션")

        add_action = QAction("일정 추가", self)
        add_action.setShortcut("Ctrl+N")
        add_action.triggered.connect(
            lambda: self._add_event(self.calendar.selected))
        menu.addAction(add_action)

        settings_action = QAction("설정 (폰트·단축키·스마트 기능)", self)
        settings_action.triggered.connect(self._open_settings)
        menu.addAction(settings_action)

        search_action = QAction("일정 검색", self)
        search_action.setShortcut("Ctrl+F")
        search_action.triggered.connect(self._open_search)
        menu.addAction(search_action)

        trash_action = QAction("휴지통", self)
        trash_action.triggered.connect(self._open_trash)
        menu.addAction(trash_action)

        mini_action = QAction("미니 달력 켜기/끄기", self)
        mini_action.triggered.connect(self._toggle_mini)
        menu.addAction(mini_action)

        panel_action = QAction("일정 영역 접기/펼치기", self)
        panel_action.triggered.connect(self._toggle_day_panel)
        menu.addAction(panel_action)

        holiday_action = QAction("공휴일 지금 업데이트", self)
        holiday_action.triggered.connect(
            lambda: self._start_holiday_update(manual=True))
        menu.addAction(holiday_action)
        menu.addSeparator()

        export_action = QAction("ICS 내보내기 (모바일 캘린더용)", self)
        export_action.triggered.connect(self._export_ics)
        menu.addAction(export_action)
        import_action = QAction("ICS 가져오기", self)
        import_action.triggered.connect(self._import_ics)
        menu.addAction(import_action)
        menu.addSeparator()

        backup_action = QAction("백업 내보내기 (zip)", self)
        backup_action.triggered.connect(self._backup)
        menu.addAction(backup_action)

        data_action = QAction("데이터 폴더 열기", self)
        data_action.triggered.connect(self._open_data_dir)
        menu.addAction(data_action)
        menu.addSeparator()

        self.tray_action = QAction("창을 닫으면 트레이로 최소화", self)
        self.tray_action.setCheckable(True)
        self.tray_action.setChecked(
            self.settings.value("minimize_to_tray", True, type=bool))
        self.tray_action.toggled.connect(
            lambda checked: self.settings.setValue(
                "minimize_to_tray", checked))
        menu.addAction(self.tray_action)

    def _open_data_dir(self) -> None:
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self.store.data_dir)))

    def _build_tray(self) -> None:
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(make_app_icon(), self)
        self.tray.setToolTip("달력 메모")
        menu = QMenu()
        open_action = QAction("열기", self)
        open_action.triggered.connect(self._restore_window)
        add_action = QAction("일정 추가", self)
        add_action.triggered.connect(
            lambda: self._add_event(date.today()))
        mini_action = QAction("미니 달력", self)
        mini_action.triggered.connect(self._toggle_mini)
        search_action = QAction("검색", self)
        search_action.triggered.connect(self._open_search)
        trash_action = QAction("휴지통", self)
        trash_action.triggered.connect(self._open_trash)
        quit_action = QAction("종료", self)
        quit_action.triggered.connect(self._quit_app)
        for action in (open_action, add_action, mini_action,
                       search_action, trash_action):
            menu.addAction(action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._restore_window()

    def _restore_window(self) -> None:
        """단축키/트레이로 달력을 최상단에 끌어올린다."""
        if self.isMinimized():
            self.showNormal()
        bring_to_front(self, flash=True)

    def _quit_app(self) -> None:
        self._force_quit = True
        self.settings.setValue("mini_geometry",
                               self.mini.saveGeometry())
        self.settings.setValue("mini_visible", self.mini.isVisible())
        self.mini.allow_close = True
        self.hotkeys.unregister_all()
        QApplication.quit()

    def _tray_notify(self, event: Event) -> None:
        if self.tray is not None:
            self.tray.showMessage(
                "⏰ 알람", event.title,
                QSystemTrayIcon.MessageIcon.Information, 10_000)

    def closeEvent(self, event):  # noqa: N802
        minimize = self.settings.value(
            "minimize_to_tray", True, type=bool)
        if (self.tray is not None and minimize
                and not self._force_quit):
            event.ignore()
            self.hide()
            self.tray.showMessage(
                "달력 메모",
                "트레이에서 계속 실행 중입니다. 알람은 그대로 울립니다.",
                QSystemTrayIcon.MessageIcon.Information, 3000)
        else:
            self.settings.setValue("mini_geometry",
                                   self.mini.saveGeometry())
            self.settings.setValue("mini_visible",
                                   self.mini.isVisible())
            self.mini.allow_close = True
            self.mini.close()
            self.hotkeys.unregister_all()
            super().closeEvent(event)
            QApplication.quit()


SINGLE_INSTANCE_NAME = "CalendarMemo-single-instance"


def _claim_single_instance(minimized: bool):
    """이미 실행 중이면 기존 창을 앞으로 부르고 None을 돌려준다.

    중복 실행되면 알람이 두 번 울리고 전역 단축키도 겹치므로,
    두 번째 실행은 기존 인스턴스에 신호만 보내고 종료한다.
    자동 실행(--minimized)으로 뜬 경우에는 창을 띄우지 않는다.
    """
    from PyQt6.QtNetwork import QLocalServer, QLocalSocket

    socket = QLocalSocket()
    socket.connectToServer(SINGLE_INSTANCE_NAME)
    if socket.waitForConnected(300):
        if not minimized:
            socket.write(b"show")
            socket.flush()
            socket.waitForBytesWritten(300)
        socket.disconnectFromServer()
        return None

    server = QLocalServer()
    QLocalServer.removeServer(SINGLE_INSTANCE_NAME)
    if not server.listen(SINGLE_INSTANCE_NAME):
        return server
    return server


def main() -> int:
    minimized = MINIMIZED_ARG in sys.argv[1:]
    app = QApplication(sys.argv)
    app.setApplicationName("CalendarMemo")
    app.setOrganizationName("CalendarMemo")
    app.setQuitOnLastWindowClosed(False)

    server = _claim_single_instance(minimized)
    if server is None:
        return 0

    # 설정에서 데이터 폴더를 바꿨으면 그 폴더를 쓴다 (동기화 폴더 등).
    settings = QSettings("CalendarMemo", "CalendarMemo")
    data_dir = settings.value("data_dir", "", type=str).strip()
    store = Store(Path(data_dir) if data_dir else None)
    window = MainWindow(store)

    def _on_second_launch() -> None:
        connection = server.nextPendingConnection()
        if connection is None:
            return
        connection.waitForReadyRead(300)
        if b"show" in bytes(connection.readAll()):
            window._restore_window()
        connection.disconnectFromServer()

    server.newConnection.connect(_on_second_launch)

    if sys.platform == "win32" and window.settings.value(
            "autostart", False, type=bool):
        set_autostart(True)

    if not minimized or window.tray is None:
        window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
