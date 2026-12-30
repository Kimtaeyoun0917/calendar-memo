"""달력 + 메모 (CalendarMemo) — 진입점.

실행: python main.py
데이터는 %APPDATA%\\CalendarMemo (Windows) 에 저장된다.
(설정에서 OneDrive/Google Drive 동기화 폴더로 바꿀 수 있다.)
전역 단축키 기본값: Ctrl+Alt+C (달력 열기), Ctrl+Alt+M (미니 달력).
"""

from __future__ import annotations

import base64
import hashlib
import math
import os
import sys
import threading
from datetime import date, datetime, time
from pathlib import Path

from PyQt6.QtCore import (
    QByteArray,
    QProcess,
    QRectF,
    QSettings,
    QTimer,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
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
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QSplitterHandle,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from alarm import DISPLAY_POPUP, AlarmScheduler
from autostart import (
    MINIMIZED_ARG,
    register_file_association,
    set_autostart,
)
from backup import (
    PENDING_SETTINGS_NAME,
    BackupError,
    apply_settings,
    build_full_backup_exe,
    create_backup_zip,
    current_app_exe,
    decode_settings,
    inspect_backup,
    restore_backup,
)
from calendar_widget import CalendarWidget
from crashlog import (
    configure_crash_logging,
    crash_log_path,
    log_exception,
    run_guarded,
)
from db import Alarm, Event, Store, default_data_dir, \
    event_from_dict, \
    event_to_dict, is_repeating, next_occurrence, occurs_on
from event_dialog import EventDialog
from extra_dialogs import (
    EventDetailDialog,
    ImportShareDialog,
    MultiShareDialog,
    SearchDialog,
    SettingsDialog,
    TrashDialog,
)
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
from help_dialog import HelpDialog
from hotkeys import GlobalHotkeys, bring_to_front
from ime import KoreanImeHelper
from mini_calendar import MiniCalendar
from share import (
    build_multi_share_html,
    build_share_html,
    build_share_text,
    events_to_ics,
    parse_ics,
    parse_share_payload,
    payload_entries,
)
from smart import find_conflicts, parse_natural
from textutil import format_clock, set_hour_format
from theme import apply_theme, current as current_theme, event_colors, \
    scaled
import updater
from weather import geocode, get_weather, weather_label
from window_placement import (
    available_screen_rects,
    clamp_rect_to_screen,
    is_rect_visible,
    screen_for_rect,
    snap_rect,
)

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


class SafeApplication(QApplication):
    """Qt 이벤트/슬롯 예외가 프로세스를 abort시키지 않게 막는다.

    PyQt6에서는 타이머나 시그널 슬롯에서 Python 예외가 C++ 경계를
    넘어가면 앱이 종료될 수 있다. 여기서 잡아 crash.log에 남기고
    이벤트 처리는 계속한다. 주기 작업 자체도 별도로 감싸므로,
    이건 마지막 안전망이다.
    """

    def notify(self, receiver, event):  # noqa: N802 (Qt 이름)
        try:
            return super().notify(receiver, event)
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException:
            log_exception("Qt 이벤트/슬롯 처리")
            return True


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


def gather_settings(settings: QSettings) -> dict:
    """QSettings 전체를 백업 가능한 dict로 모은다."""
    result = {}
    for key in settings.allKeys():
        value = settings.value(key)
        if isinstance(value, QByteArray):
            value = bytes(value)
        result[key] = value
    return result


def apply_pending_settings(settings: QSettings,
                           data_dirs) -> bool:
    """통째로 백업 설치가 남긴 pending_settings.json을 적용한다.

    설치 스크립트는 데이터 폴더에 설정 파일을 남기고, 앱이 첫 실행 때
    읽어 QSettings에 적용한 뒤 지운다. 적용했으면 True.
    """
    import json as _json

    for folder in data_dirs:
        if not folder:
            continue
        pending = Path(folder) / PENDING_SETTINGS_NAME
        if not pending.is_file():
            continue
        try:
            decoded = decode_settings(_json.loads(
                pending.read_text(encoding="utf-8")))
        except (OSError, ValueError, BackupError):
            return False
        # 설치 복원은 기본 데이터 폴더로 이뤄지므로 data_dir은 지운다.
        apply_settings(settings, decoded, data_dir_value=None)
        try:
            pending.unlink()
        except OSError:
            pass
        return True
    return False


class MainWindow(QMainWindow):
    holiday_update_done = pyqtSignal(object)
    weather_update_done = pyqtSignal(object)
    update_checked = pyqtSignal(object)

    def __init__(self, store: Store):
        super().__init__()
        self.store = store
        configure_crash_logging(store.data_dir)
        self._force_quit = False
        self.settings = QSettings("CalendarMemo", "CalendarMemo")
        # 시간 표시 형식(24/12시간제)을 달력·카드·공유 등 전체에 적용한다.
        try:
            saved_hour_format = int(self.settings.value(
                "hour_format", 24, type=int))
        except (TypeError, ValueError):
            saved_hour_format = 24
        set_hour_format(saved_hour_format)
        self._hour_format = (12 if saved_hour_format == 12 else 24)
        self.weather_by_date: dict[date, dict] = {}
        self._weather_update_in_progress = False
        self._weather_update_pending = False
        self._last_seen_date = date.today()
        self.updates_dir = updater.default_updates_dir()
        self._settings_dialog = None
        self._quitting_for_update = False
        self._available_update = None
        self.update_checked.connect(self._on_update_checked)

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
        self.setAcceptDrops(True)  # 공유 파일 드래그&드롭 가져오기
        self.setWindowTitle("달력 메모")
        self.setWindowIcon(make_app_icon())
        self.resize(980, 900)
        # 상단 한 줄이 압축 모드로 줄어들 수 있게 최소 너비를 낮게 잡는다
        self.setMinimumWidth(scaled(470, self.font_pt))
        # 사용자가 정한 창 위치·크기를 복원한다. 모니터 구성이 바뀌어
        # 화면 밖에 있으면 주 모니터 안으로 되돌린다.
        self._snapping = False
        self._geometry_save_timer = QTimer(self)
        self._geometry_save_timer.setSingleShot(True)
        self._geometry_save_timer.setInterval(500)
        self._geometry_save_timer.timeout.connect(
            self._save_main_geometry)
        saved_geometry = self.settings.value("main_geometry")
        if saved_geometry is not None:
            run_guarded("메인 창 위치 복원",
                        lambda: self.restoreGeometry(saved_geometry))
            run_guarded("메인 창 화면 안 보정",
                        self._ensure_on_screen)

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
        root.addLayout(self._build_header_row())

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
        self.calendar.event_clicked.connect(self._show_event_detail)
        self.calendar.event_double_clicked.connect(
            lambda event_id, _day: self._edit_event_by_id(event_id))
        self.calendar.event_context_requested.connect(
            lambda event_id, day, pos:
            self._event_context_menu(event_id, pos, occurrence=day))
        self.calendar.event_dropped.connect(self._move_event)

        self.mini = MiniCalendar(store, self.settings,
                                 font_pt=self.font_pt,
                                 dark=self.theme.dark)
        self.mini.add_requested.connect(self._add_event)
        self.mini.edit_requested.connect(self._edit_event_by_id)
        self.mini.context_requested.connect(
            lambda event_id, pos: self._event_context_menu(
                event_id, pos))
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
            theme_provider=lambda: self.theme.dark,
            display_mode_provider=lambda: self.settings.value(
                "alarm_display_mode", DISPLAY_POPUP, type=str),
            toast_seconds_provider=lambda: self.settings.value(
                "alarm_toast_seconds", 10, type=int))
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

        # 자정/절전 복귀 후 날짜가 바뀌면 오늘 표시와 목록을 갱신한다.
        self.date_watch_timer = QTimer(self)
        self.date_watch_timer.timeout.connect(self._check_date_changed)
        self.date_watch_timer.start(30 * 1000)

        self._apply_font(self.font_pt)
        self._update_title()
        self.refresh()
        self._on_date_selected(self.calendar.selected)
        if self.settings.value("mini_visible", False, type=bool):
            self.mini.show()
        if self.settings.value("auto_check_updates", False, type=bool):
            QTimer.singleShot(2500, self._auto_check_updates)

    # -- 상단/제목/하단 바 -----------------------------------------------------

    def _build_header_row(self) -> QHBoxLayout:
        """상단 한 줄: 연월 제목 · 자연어 입력 · 보기 전환 ·
        이전/다음/오늘 · 검색/설정."""
        row = QHBoxLayout()
        self.header_layout = row
        self._header_compact = False
        self._header_narrow = False

        self.app_title = QLabel("📅")
        self.app_title.setToolTip("달력 메모")
        row.addWidget(self.app_title)

        self.month_title = QLabel("")
        self.month_title.setWordWrap(False)
        self.month_title.setSizePolicy(
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)
        row.addWidget(self.month_title)

        self.natural_edit = QLineEdit()
        self.natural_edit.setPlaceholderText(
            "자연어 등록: 금요일 오후 3시 병원")
        self.natural_edit.setToolTip(
            "자연어로 일정 등록 (예: 금요일 오후 3시 병원)")
        self.natural_edit.returnPressed.connect(self._natural_add)
        self.natural_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._natural_enabled = self.settings.value(
            "opt_natural_input", True, type=bool)
        row.addWidget(self.natural_edit, stretch=1)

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
        self.prev_btn.setToolTip("이전")
        self.next_btn = QPushButton("›")
        self.next_btn.setToolTip("다음")
        for btn, delta in ((self.prev_btn, -1), (self.next_btn, 1)):
            btn.clicked.connect(
                lambda _checked=False, d=delta: self.calendar.move(d))
            row.addWidget(btn)

        self.today_btn = QPushButton("오늘")
        self.today_btn.clicked.connect(self.calendar.go_today)
        row.addWidget(self.today_btn)

        self.search_btn = QPushButton("🔍")
        self.search_btn.setToolTip("일정 검색 (Ctrl+F)")
        self.search_btn.clicked.connect(self._open_search)
        row.addWidget(self.search_btn)
        self.settings_btn = QPushButton("⚙")
        self.settings_btn.setToolTip("설정")
        self.settings_btn.clicked.connect(self._open_settings)
        row.addWidget(self.settings_btn)
        self.help_btn = QPushButton("❓")
        self.help_btn.setToolTip("도움말 (F1)")
        self.help_btn.clicked.connect(self._open_help)
        row.addWidget(self.help_btn)

        self._sync_view_buttons()
        self._update_natural_visibility()
        return row

    def _update_natural_visibility(self) -> None:
        """자연어 입력창 표시: 옵션 + 아주 좁은 창에서는 숨긴다."""
        if not hasattr(self, "natural_edit"):
            return
        narrow = self.width() < scaled(620, self.font_pt)
        self.natural_edit.setVisible(
            getattr(self, "_natural_enabled", True) and not narrow)

    def _update_header_compact(self) -> None:
        """창 너비에 따라 상단 한 줄을 압축 모드로 전환한다."""
        compact = self.width() < scaled(840, self.font_pt)
        narrow = self.width() < scaled(620, self.font_pt)
        if (compact != getattr(self, "_header_compact", False)
                or narrow != getattr(self, "_header_narrow", False)):
            self._header_compact = compact
            self._header_narrow = narrow
            if hasattr(self, "month_title"):
                self._style_chrome()
        self._update_natural_visibility()

    def _sync_view_buttons(self) -> None:
        if not hasattr(self, "view_buttons"):
            return
        mode = getattr(self.calendar, "view_mode", "month") \
            if hasattr(self, "calendar") else \
            self.settings.value("view_mode", "month", type=str)
        theme = self.theme
        radius = scaled(8, self.font_pt)
        if getattr(self, "_header_compact", False):
            pad = (f"padding:{scaled(4, self.font_pt)}px"
                   f" {scaled(7, self.font_pt)}px;"
                   f" font-size:{self.font_pt + 1}pt;")
        else:
            pad = (f"padding:{scaled(6, self.font_pt)}px"
                   f" {scaled(10, self.font_pt)}px;"
                   f" font-size:{self.font_pt + 1}pt;")
        for key, btn in self.view_buttons.items():
            btn.setChecked(key == mode)
            if getattr(self, "_header_narrow", False):
                btn.setFixedWidth(scaled(38, self.font_pt))
            elif getattr(self, "_header_compact", False):
                btn.setFixedWidth(scaled(44, self.font_pt))
            else:
                btn.setFixedWidth(scaled(52, self.font_pt))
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
        from PyQt6.QtGui import QFontMetrics
        self.month_title.setMinimumWidth(
            QFontMetrics(self.month_title.font()).horizontalAdvance(
                self.month_title.text()) + scaled(6, self.font_pt))

    def _build_bottom_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        self.bottom_buttons = []
        for label, handler in [
            ("달력", self.calendar.go_today),
            ("검색", self._open_search),
            ("휴지통", self._open_trash),
            ("미니 달력", self._toggle_mini),
            ("설정", self._open_settings),
            ("도움말", self._open_help),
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

        compact = getattr(self, "_header_compact", False)
        narrow = getattr(self, "_header_narrow", False)
        self.app_title.setVisible(not narrow)
        if hasattr(self, "header_layout"):
            self.header_layout.setSpacing(scaled(5 if compact else 7, pt))
        title_font = QFont()
        title_font.setPointSize(pt + 5)
        title_font.setBold(True)
        self.app_title.setFont(title_font)
        self.app_title.setFixedWidth(scaled(28, pt))
        month_font = QFont()
        month_font.setPointSize(
            pt + (4 if narrow else 6 if compact else 9))
        month_font.setBold(True)
        self.month_title.setFont(month_font)
        # 연월 제목이 자연어 입력창에 밀려 잘리지 않게 최소 너비 확보
        from PyQt6.QtGui import QFontMetrics
        self.month_title.setMinimumWidth(
            QFontMetrics(month_font).horizontalAdvance(
                self.month_title.text() or "2026년 12월") + scaled(6, pt))
        day_font = QFont()
        day_font.setPointSize(pt + 6)
        day_font.setBold(True)
        self.day_title.setFont(day_font)
        self.day_subtitle.setStyleSheet(f"color:{theme.muted};")

        self.natural_edit.setMinimumWidth(scaled(70, pt))
        self.natural_edit.setMaximumWidth(
            scaled(190 if compact else 320, pt))
        natural_font = QFont()
        natural_font.setPointSize(pt + 1)
        self.natural_edit.setFont(natural_font)
        icon_style = (f"border:none; background:transparent;"
                      f" font-size:{pt + 5}pt;"
                      f" padding:{scaled(2, pt)}px;")
        icon_size = scaled(28 if narrow else 32, pt)
        for btn in (self.search_btn, self.settings_btn, self.help_btn):
            btn.setFixedSize(icon_size, icon_size)
            btn.setStyleSheet(icon_style)
        # 아주 좁으면 도움말 아이콘은 숨긴다 (F1·메뉴·하단 버튼 유지)
        self.help_btn.setVisible(not narrow)

        nav_size = scaled(28 if narrow else 32, pt)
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
            f" font-size:{pt + 1}pt;"
            f" padding:{scaled(5 if narrow else 6, pt)}px"
            f" {scaled(8 if narrow else 12, pt)}px;")
        self._sync_view_buttons()
        self._update_natural_visibility()

        for btn in self.bottom_buttons:
            btn.setStyleSheet(
                f"border:none; background:transparent;"
                f" color:{theme.muted};"
                f" font-size:{pt if narrow else pt + 1}pt;"
                f" padding:{scaled(4 if narrow else 6, pt)}px"
                f" {scaled(5 if narrow else 10, pt)}px;")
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
        add_size = scaled(44 if narrow else 52, pt)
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
                0, lambda: run_guarded(
                    "스플리터 크기 복원",
                    lambda: self.splitter.setSizes(sizes_before)))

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
                0, lambda: run_guarded(
                    "스플리터 초기 크기",
                    lambda: self.splitter.setSizes(initial)))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "header_layout"):
            self._update_header_compact()
        if hasattr(self, "event_scroll"):
            self._relayout_cards()
        self._schedule_geometry_save()

    # -- 날짜 선택 / 일정 카드 --------------------------------------------------

    def _check_date_changed(self) -> None:
        """자정을 넘기거나 절전에서 깨어난 뒤 오늘 기준을 갱신한다."""
        def _check():
            today = date.today()
            previous = self._last_seen_date
            if today == previous:
                return
            self._last_seen_date = today
            # 어제(이전 오늘)를 보고 있었다면 새 오늘로 따라간다.
            # 다른 날짜를 일부러 보고 있으면 선택을 빼앗지 않는다.
            if self.calendar.selected == previous:
                self.calendar.select(today, emit=False)
            self.refresh()
            self._on_date_selected(self.calendar.selected)
            run_guarded("날짜 변경 후 공휴일 확인",
                        self._maybe_update_holidays)
            run_guarded("날짜 변경 후 날씨 갱신", self._refresh_weather)

        run_guarded("날짜 변경 확인", _check)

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
        if isinstance(weather, dict) and self.settings.value(
                "opt_weather", True, type=bool):
            subtitle += (f" · {weather.get('icon', '')} "
                         f"{weather.get('label', '')}")
            try:
                if weather.get("tmax") is not None and \
                        weather.get("tmin") is not None:
                    subtitle += (f" {round(float(weather['tmax']))}°/"
                                 f"{round(float(weather['tmin']))}°")
            except (TypeError, ValueError):
                pass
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
            when = format_clock(ev.start_time)
            range_text = when
            if ev.end_time:
                range_text += f" ~ {format_clock(ev.end_time)}"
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

        sub_parts = [p for p in (range_text,) if p]
        if ev.category:
            sub_parts.append(f"🏷 {ev.category}")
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

    def _raise_event_dialog(self) -> bool:
        """편집 창이 열려 있으면 앞으로 끌어오고 True를 반환한다.

        창 순서 정리: 미니 달력 < 일정 편집 창 < 알람 팝업/알림창.
        편집 창은 최상단이라 미니 달력에 가려지지 않고, 알람은
        그 위로 다시 올려 편집 중에도 확인할 수 있게 한다.
        """
        dialog = getattr(self, "_event_dialog", None)
        if dialog is None or not dialog.isVisible():
            return False
        dialog.raise_()
        dialog.activateWindow()
        self._raise_alarms()
        return True

    def _raise_alarms(self) -> None:
        """열려 있는 알람 팝업/알림창을 편집 창 위로 올린다."""
        scheduler = getattr(self, "scheduler", None)
        if scheduler is None:
            return
        for popup in list(scheduler.open_popups.values()):
            if popup.isVisible():
                popup.raise_()
        for toast in list(scheduler.open_toasts.values()):
            if toast.isVisible():
                toast.raise_()

    def _open_event_dialog(self, dialog: EventDialog) -> None:
        """일정 추가/수정 창을 연다. 이미 열려 있으면 중복으로 열지 않고
        기존 창을 앞으로 가져온다 (미니 달력이 편집 중에도 조작
        가능해져서 추가 버튼을 또 누를 수 있기 때문)."""
        if self._raise_event_dialog():
            dialog.deleteLater()
            return
        self._event_dialog = dialog
        # 편집 창이 뜬 직후, 이미 떠 있던 알람이 그 아래로 깔리지
        # 않게 한 번 더 위로 올린다 (알람 자체 타이머도 계속 올린다).
        QTimer.singleShot(0, self._raise_alarms)
        try:
            if dialog.exec() == EventDialog.DialogCode.Accepted:
                self._apply_dialog(dialog)
        finally:
            self._event_dialog = None
            dialog.deleteLater()
            self._sync_hour_format()

    def _sync_hour_format(self) -> None:
        """일정 창·설정에서 바꿀 수 있는 24/12시간제를 전체 화면에 반영한다."""
        try:
            value = int(self.settings.value("hour_format", 24, type=int))
        except (TypeError, ValueError):
            value = 24
        value = 12 if value == 12 else 24
        if value != getattr(self, "_hour_format", 24):
            self._hour_format = value
            set_hour_format(value)
            self.refresh()

    def _add_event(self, day: date, prefill: dict | None = None) -> None:
        dialog = EventDialog(self.store, day, parent=self,
                             settings=self.settings, prefill=prefill)
        self._open_event_dialog(dialog)

    def _add_event_at_hour(self, day: date, start: time) -> None:
        # 시작 시간만 채우고, 종료 시간은 시작 시간과 같게 자동으로 맞춘다.
        self._add_event(day, prefill={"start_time": start})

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
        self._open_event_dialog(dialog)

    def _delete_selected(self, occurrence=None) -> None:
        event_id = self._selected_event_id()
        if event_id is None:
            return
        event = self.store.get_event(event_id)
        if event is None or event.deleted_at is not None:
            return
        occ = occurrence or self.calendar.selected
        if is_repeating(event) and occurs_on(event, occ):
            scope = self._ask_repeat_delete(event, occ)
            if scope is None:
                return
            self.store.delete_occurrence(event_id, occ, scope)
            self.refresh()
            return
        answer = QMessageBox.question(
            self, "일정 삭제",
            f"'{event.title}' 일정을 휴지통으로 이동할까요?\n"
            "휴지통에서 복원할 수 있고, 비우기 전까지 영원히 보관됩니다.")
        if answer == QMessageBox.StandardButton.Yes:
            self.store.delete_event(event_id)
            self.refresh()

    def _ask_repeat_delete(self, event, occurrence):
        """반복 일정 삭제 범위 묻기.

        반환값: "one" | "following" | "all" | None(취소)
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("반복 일정 삭제")
        box.setText(
            f"'{event.title}'은(는) 반복 일정입니다.\n"
            f"{occurrence.month}월 {occurrence.day}일 회차를 삭제합니다.")
        box.setInformativeText(
            "· 이 일정만 삭제: 선택한 날짜의 이 회차만 지우고 "
            "나머지 반복은 그대로 둡니다.\n"
            "· 이 일정 이후 모두 삭제: 선택한 날짜 회차부터 그 이후 "
            "반복을 모두 지웁니다.\n"
            "· 관련된 일정 모두 삭제: 반복 전체를 휴지통으로 보냅니다.")
        one_btn = box.addButton(
            "이 일정만 삭제", QMessageBox.ButtonRole.ActionRole)
        following_btn = box.addButton(
            "이 일정 이후 모두 삭제", QMessageBox.ButtonRole.ActionRole)
        all_btn = box.addButton(
            "관련된 일정 모두 삭제", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(one_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is one_btn:
            return "one"
        if clicked is following_btn:
            return "following"
        if clicked is all_btn:
            return "all"
        return None

    def _selected_event_id(self):
        return self._selected_event_id_value

    def _build_event_menu(self, event_id: int, occurrence=None):
        """일정 우클릭 메뉴 (달력 라벨·일정 카드 공용)."""
        if occurrence is None:
            occurrence = self.calendar.selected
        menu = QMenu(self)
        actions = {}
        actions["open"] = menu.addAction("열기 (상세 보기)")
        actions["open"].triggered.connect(
            lambda: self._show_event_detail(event_id, occurrence))
        actions["edit"] = menu.addAction("수정")
        actions["edit"].triggered.connect(
            lambda: self._edit_event_by_id(event_id))
        actions["duplicate"] = menu.addAction("복제")
        actions["duplicate"].triggered.connect(
            lambda: self._duplicate_event(event_id, occurrence))
        menu.addSeparator()
        actions["share_html"] = menu.addAction(
            "공유 HTML 내보내기 (첨부 포함)")
        actions["share_html"].triggered.connect(
            lambda: self._share_event_html(event_id))
        actions["share_text"] = menu.addAction("텍스트 요약 복사")
        actions["share_text"].triggered.connect(
            lambda: self._share_event_text(event_id))
        alarms = self.store.get_alarms(event_id)
        alarm_on = any(a.enabled for a in alarms)
        actions["alarm"] = menu.addAction(
            "알람 끄기" if alarm_on else "알람 켜기")
        actions["alarm"].triggered.connect(
            lambda: self._toggle_event_alarms(event_id))
        menu.addSeparator()
        actions["delete"] = menu.addAction("삭제 (휴지통으로)")
        actions["delete"].triggered.connect(
            lambda: self._delete_event_by_id(event_id, occurrence))
        return menu, actions

    def _event_context_menu(self, event_id: int, global_pos,
                            occurrence=None) -> None:
        """일정 우클릭: 설정에 따라 바로 수정하거나 메뉴를 연다.

        기본은 바로 수정. 설정 → 일반 → 우클릭 동작에서 메뉴로
        바꾸면 삭제·복제·공유 등을 고르는 기존 메뉴가 열린다.
        달력 라벨·일정 카드·미니 달력 목록이 모두 이 경로를 쓴다.
        """
        # 편집 창이 열려 있으면 그 창을 앞으로만 가져온다.
        # (미니 달력은 편집 중에도 조작 가능하지만, 편집 중인 일정을
        #  삭제·복제하는 등 겹치는 조작은 막는다. 드래그 이동은 가능)
        if self._raise_event_dialog():
            return
        # 라벨은 우클릭 press와 contextMenu 이벤트를 모두 보낼 수
        # 있어, 같은 일정의 연속 발화는 한 번만 처리한다.
        now = datetime.now().timestamp()
        last_id, last_at = getattr(self, "_last_context", (None, 0.0))
        if last_id == event_id and now - last_at < 0.6:
            return
        self._last_context = (event_id, now)
        self._selected_event_id_value = event_id
        for card in self.event_cards:
            card.set_selected(card.event_id == event_id)
        action = self.settings.value(
            "right_click_action", "edit", type=str)
        if action != "menu":
            self._edit_event_by_id(event_id)
            return
        menu, _actions = self._build_event_menu(event_id, occurrence)
        menu.exec(global_pos)

    def _show_event_detail(self, event_id: int, occurrence=None) -> None:
        event = self.store.get_event(event_id)
        if event is None or event.deleted_at is not None:
            return
        if occurrence is None:
            occurrence = event.date
        self.calendar.select(occurrence, emit=False)
        self._on_date_selected(occurrence)
        self._select_card(event_id)
        dialog = EventDetailDialog(
            event, occurrence, self.store.list_attachments(event_id),
            self.store.attachment_path,
            alarms_enabled=any(
                a.enabled for a in self.store.get_alarms(event_id)),
            parent=self)
        if dialog.exec() != EventDetailDialog.DialogCode.Accepted:
            return
        if dialog.action == "edit":
            self._edit_event_by_id(event_id)
        elif dialog.action == "duplicate":
            self._duplicate_event(event_id, occurrence)
        elif dialog.action == "share":
            self._share_event_html(event_id)
        elif dialog.action == "delete":
            self._delete_event_by_id(event_id, occurrence)

    def _delete_event_by_id(self, event_id: int, occurrence=None) -> None:
        self._selected_event_id_value = event_id
        self._delete_selected(occurrence)

    def _copy_event(self, event: Event, target_date,
                    target_time=None, keep_repeat: bool = False) -> int:
        """일정을 복제한다 (첨부·알람 포함). 새 일정 id 반환."""
        from dataclasses import replace as _replace
        start, end = event.start_time, event.end_time
        if target_time is not None and start is not None:
            start, end = self._shift_times(start, end, target_time)
        copied = _replace(
            event, id=None, date=target_date, start_time=start,
            end_time=end, deleted_at=None,
            repeat_type=event.repeat_type if keep_repeat else "none",
            repeat_until=event.repeat_until if keep_repeat else None,
            repeat_rule=event.repeat_rule if keep_repeat else None)
        new_id = self.store.add_event(copied)
        for att in self.store.list_attachments(event.id):
            source = self.store.attachment_path(att)
            if source.is_file():
                self.store.add_attachment(new_id, source, att.filename)
        alarms = [self._copy_alarm(a, target_date)
                  for a in self.store.get_alarms(event.id)]
        if alarms:
            self.store.set_alarms(new_id, alarms)
        return new_id

    @staticmethod
    def _copy_alarm(alarm: Alarm, target_date) -> Alarm:
        from dataclasses import replace as _replace
        copied = _replace(alarm, id=None, created_at=None)
        if copied.repeat_type == "once":
            copied.start_date = target_date
            copied.end_date = None
        return copied

    @staticmethod
    def _shift_times(start, end, new_start):
        """시작 시각을 바꾸고 종료 시각은 길이만큼 함께 옮긴다."""
        if end is None:
            return new_start, None
        duration = (end.hour * 60 + end.minute) - \
            (start.hour * 60 + start.minute)
        end_minutes = new_start.hour * 60 + new_start.minute + duration
        if duration <= 0 or end_minutes >= 24 * 60:
            return new_start, None
        return new_start, time(end_minutes // 60, end_minutes % 60)

    def _duplicate_event(self, event_id: int, occurrence=None) -> None:
        event = self.store.get_event(event_id)
        if event is None or event.deleted_at is not None:
            return
        target = occurrence or event.date
        new_id = self._copy_event(event, target)
        copied = self.store.get_event(new_id)
        if copied is not None and not copied.title.endswith("(복제)"):
            copied.title = f"{copied.title} (복제)"
            self.store.update_event(copied)
        self.calendar.select(target, emit=False)
        self.refresh()
        self._select_card(new_id)

    def _toggle_event_alarms(self, event_id: int) -> None:
        event = self.store.get_event(event_id)
        if event is None:
            return
        alarms = self.store.get_alarms(event_id)
        if not alarms:
            # 알람이 없으면 시작 10분 전(종일이면 오전 9시) 알람을 만든다
            if event.start_time and not event.all_day:
                alarms = [Alarm(
                    id=None, event_id=event_id,
                    alarm_time=event.start_time, repeat_type="once",
                    start_date=event.date, offset_minutes=10)]
            else:
                alarms = [Alarm(
                    id=None, event_id=event_id, alarm_time=time(9, 0),
                    repeat_type="once", start_date=event.date)]
        else:
            turn_on = not any(a.enabled for a in alarms)
            for alarm in alarms:
                alarm.enabled = turn_on
        self.store.set_alarms(event_id, alarms)
        self.refresh()

    def _ask_repeat_move(self, event, occurrence, target_date):
        """반복 일정 이동 방식 묻기: "all" | "one" | None(취소)."""
        box = QMessageBox(self)
        box.setWindowTitle("반복 일정 이동")
        box.setText(
            f"'{event.title}'은(는) 반복 일정입니다.\n"
            f"{occurrence} 회차를 {target_date}(으)로 옮깁니다.")
        box.setInformativeText(
            "전체 반복을 옮기면 모든 회차가 함께 이동합니다.\n"
            "이 회차만 옮기면 해당 날짜에 별도 일정으로 복제되고 "
            "원래 회차는 그대로 남습니다.")
        all_btn = box.addButton(
            "전체 반복 이동", QMessageBox.ButtonRole.AcceptRole)
        one_btn = box.addButton(
            "이 회차만 복제해 이동", QMessageBox.ButtonRole.ActionRole)
        box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is all_btn:
            return "all"
        if clicked is one_btn:
            return "one"
        return None

    def _move_event(self, event_id: int, occurrence, target_date,
                    target_time=None) -> None:
        """드래그로 일정을 다른 날짜(일간 보기에서는 시간)로 옮긴다."""
        event = self.store.get_event(event_id)
        if event is None or event.deleted_at is not None:
            return
        if target_date == occurrence and target_time is None:
            return
        if target_time is not None and event.start_time == target_time \
                and target_date == occurrence:
            return

        if is_repeating(event):
            choice = self._ask_repeat_move(event, occurrence, target_date)
            if choice == "one":
                new_id = self._copy_event(
                    event, target_date, target_time)
                self.calendar.select(target_date, emit=False)
                self.refresh()
                self._select_card(new_id)
                return
            if choice != "all":
                return
            delta = target_date - occurrence
            event.date = event.date + delta
            if event.repeat_until:
                event.repeat_until = event.repeat_until + delta
            if event.repeat_rule and \
                    event.repeat_rule.get("until"):
                from datetime import date as _date
                until = _date.fromisoformat(event.repeat_rule["until"])
                event.repeat_rule = dict(
                    event.repeat_rule,
                    until=(until + delta).isoformat())
            alarms = []
            for alarm in self.store.get_alarms(event_id):
                copied = self._copy_alarm(alarm, alarm.start_date)
                if copied.start_date:
                    copied.start_date = copied.start_date + delta
                if copied.end_date:
                    copied.end_date = copied.end_date + delta
                alarms.append(copied)
        else:
            event.date = target_date
            if target_time is not None and event.start_time is not None:
                event.start_time, event.end_time = self._shift_times(
                    event.start_time, event.end_time, target_time)
            alarms = [self._copy_alarm(a, target_date)
                      for a in self.store.get_alarms(event_id)]
        self.store.update_event(event)
        if alarms:
            self.store.set_alarms(event_id, alarms)
        self.calendar.select(target_date, emit=False)
        self.refresh()
        self._select_card(event_id)

    def _share_item(self, event) -> dict:
        """공유 빌더에 넘길 일정 한 건(첨부·알람 포함)을 만든다."""
        return {
            "event": event_to_dict(event),
            "attachments": [{
                "filename": att.filename,
                "path": str(self.store.attachment_path(att)),
                "is_image": att.is_image,
            } for att in self.store.list_attachments(event.id)],
            "alarms": self.store.get_alarms(event.id),
        }

    def _share_item_occurrence(self, event, day,
                               include_attachments: bool = True) -> dict:
        """반복 일정의 한 회차(day)만 떼어낸 공유 항목.

        기간별 공유에서 반복 일정을 펼칠 때 쓴다. 반복 규칙은 빼고
        그 날짜의 일회성 일정으로 만들며, 알람도 그 날짜 기준으로 옮긴다.
        """
        from dataclasses import replace as _replace
        occurrence = _replace(
            event, date=day, repeat_type="none", repeat_until=None,
            repeat_rule=None)
        data = event_to_dict(occurrence)
        # 펼친 회차마다 ICS UID가 겹치지 않게 날짜를 붙인 id를 준다
        # (앱으로 다시 가져올 때는 id를 쓰지 않는다).
        data["id"] = f"{event.id}-{day.isoformat()}"
        alarms = []
        for alarm in self.store.get_alarms(event.id):
            if not alarm.enabled:
                continue
            alarms.append(_replace(
                alarm, id=None, repeat_type="once",
                start_date=day, end_date=day))
        attachments = []
        if include_attachments:
            attachments = [{
                "filename": att.filename,
                "path": str(self.store.attachment_path(att)),
                "is_image": att.is_image,
            } for att in self.store.list_attachments(event.id)]
        return {"event": data,
                "attachments": attachments, "alarms": alarms}

    def _share_event_html(self, event_id: int) -> None:
        event = self.store.get_event(event_id)
        if event is None:
            return
        item = self._share_item(event)
        html, warnings = build_share_html(
            item["event"], item["attachments"], item["alarms"])
        safe = "".join(c for c in event.title
                       if c not in '\\/:*?"<>|').strip()
        path, _ = QFileDialog.getSaveFileName(
            self, "공유 HTML 저장", f"{safe or '일정'}.html",
            "HTML 파일 (*.html)")
        if not path:
            return
        Path(path).write_text(html, encoding="utf-8")
        message = (f"공유 파일을 만들었습니다.\n{path}\n"
                   "받는 사람은 보기만 할 수도 있고, "
                   "\"캘린더에 반영\" 버튼으로 자기 CalendarMemo에 "
                   "추가하거나 ICS로 휴대폰 캘린더에 넣을 수 있어요.\n"
                   "첨부파일은 하나씩 다운로드할 수 있습니다.")
        if warnings:
            message += "\n\n주의:\n" + "\n".join(warnings)
        QMessageBox.information(self, "공유 완료", message)

    def _share_multiple_events(self) -> None:
        """기간·분류를 골라 여러 일정을 한 파일로 공유한다."""
        dialog = MultiShareDialog(
            self.store, self.calendar.selected, parent=self)
        if dialog.exec() != MultiShareDialog.DialogCode.Accepted:
            return
        items = []
        attached_seen: set = set()
        for entry in dialog.selected_entries():
            event = self.store.get_event(entry["event_id"])
            if event is None:
                continue
            if entry.get("one_off"):
                # 반복 일정을 펼친 회차: 첨부는 첫 회차에만 싣는다.
                include = event.id not in attached_seen
                attached_seen.add(event.id)
                items.append(self._share_item_occurrence(
                    event, entry["date"], include_attachments=include))
            else:
                items.append(self._share_item(event))
        if not items:
            return
        first, last = dialog.date_range()
        title = (f"일정 {len(items)}개 공유 "
                 f"({first.isoformat()} ~ {last.isoformat()})")
        html, warnings = build_multi_share_html(items, title=title)
        path, _ = QFileDialog.getSaveFileName(
            self, "여러 일정 공유 HTML 저장",
            f"일정공유-{first:%Y%m%d}-{last:%Y%m%d}.html",
            "HTML 파일 (*.html)")
        if not path:
            return
        Path(path).write_text(html, encoding="utf-8")
        message = (f"일정 {len(items)}개를 한 파일로 공유했습니다.\n"
                   f"{path}\n"
                   "받는 사람은 일정 목록을 보고 전체 반영·"
                   "개별 반영·보기만 하기를 고를 수 있고, "
                   "ICS로 휴대폰 캘린더에도 넣을 수 있어요.")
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

    # -- 공유 파일 가져오기 ---------------------------------------------------

    def _confirm_time_conflicts(self, event: Event) -> bool:
        """같은 시간대 기존 일정이 있으면 한 번 알리고 진행 여부를 묻는다.

        차단하지 않는다. 겹치는 일정 목록을 보여준 뒤 사용자가
        그래도 추가하겠다고 하면 True를 반환한다.
        """
        if not self.settings.value("opt_conflict_warn", True, type=bool):
            return True
        conflicts = find_conflicts(
            self.store.events_on(event.date), event.date,
            None if event.all_day else event.start_time,
            None if event.all_day else event.end_time,
            exclude_id=event.id)
        if not conflicts:
            return True
        lines = "\n".join(
            f"· {format_clock(c.start_time) if c.start_time else '종일'}"
            f" {c.title}" for c in conflicts)
        answer = QMessageBox.question(
            self, "같은 시간대 일정 알림",
            f"이 시간에 이미 다른 일정이 있습니다.\n{lines}\n\n"
            "같은 시간에 다른 일정도 추가할 수 있습니다. "
            "그래도 추가할까요?")
        return answer == QMessageBox.StandardButton.Yes

    @staticmethod
    def _share_entry_summary(entry: dict) -> str:
        event = event_from_dict(entry.get("event") or {})
        time_label = ("종일" if event.all_day or event.start_time is None
                      else format_clock(event.start_time)
                      + (f" ~ {format_clock(event.end_time)}"
                         if event.end_time else ""))
        parts = [f"{event.date.isoformat()} {time_label}  {event.title}"]
        if event.category:
            parts.append(f"🏷 {event.category}")
        attachments = entry.get("attachments") or []
        if attachments:
            parts.append(f"첨부 {len(attachments)}개")
        alarms = entry.get("alarms") or []
        if alarms:
            parts.append(f"알람 {len(alarms)}개")
        return " · ".join(parts)

    def _confirm_import_conflicts(self, events: list) -> bool:
        """가져올 일정들과 겹치는 기존 일정을 한 번에 알린다.

        차단하지 않는다. 겹치는 목록을 보여준 뒤 그래도 반영하겠다고
        하면 True를 반환한다.
        """
        if not self.settings.value("opt_conflict_warn", True, type=bool):
            return True
        lines: list[str] = []
        for event in events:
            conflicts = find_conflicts(
                self.store.events_on(event.date), event.date,
                None if event.all_day else event.start_time,
                None if event.all_day else event.end_time,
                exclude_id=event.id)
            for c in conflicts:
                when = (format_clock(c.start_time)
                        if c.start_time else "종일")
                lines.append(
                    f"· {event.date.isoformat()} {when} {c.title} "
                    f"(가져올 일정: {event.title})")
        if not lines:
            return True
        answer = QMessageBox.question(
            self, "같은 시간대 일정 알림",
            "이 시간에 이미 다른 일정이 있습니다.\n"
            + "\n".join(lines)
            + "\n\n같은 시간에 다른 일정도 추가할 수 있습니다. "
            "그래도 반영할까요?")
        return answer == QMessageBox.StandardButton.Yes

    def _import_one_entry(self, entry: dict) -> int:
        """공유 일정 한 건을 DB에 넣고 새 id를 반환한다.

        첨부가 손상됐으면 ValueError를 던지고 일정을 만들지 않는다.
        """
        event = event_from_dict(entry.get("event") or {})
        attachments = entry.get("attachments") or []
        alarms_data = entry.get("alarms") or []

        # 첨부 데이터를 먼저 검증해, 깨진 파일이면 일정을 만들지 않는다
        decoded: list[tuple[str, bytes]] = []
        for item in attachments:
            if not isinstance(item, dict):
                continue
            filename = Path(str(item.get("filename")
                                or "첨부파일")).name or "첨부파일"
            try:
                data = base64.b64decode(
                    str(item.get("data_base64") or ""), validate=True)
            except (ValueError, TypeError) as exc:
                raise ValueError(
                    f"첨부파일 데이터가 손상됐습니다: {filename}") from exc
            expected = item.get("sha256")
            if expected and hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f"첨부파일이 손상됐습니다: {filename}")
            decoded.append((filename, data))

        new_id = self.store.add_event(event)
        import tempfile
        for filename, data in decoded:
            suffix = Path(filename).suffix
            with tempfile.NamedTemporaryFile(
                    delete=False, suffix=suffix) as tmp_file:
                tmp_file.write(data)
                tmp_path = Path(tmp_file.name)
            try:
                self.store.add_attachment(new_id, tmp_path, filename)
            finally:
                tmp_path.unlink(missing_ok=True)

        alarms: list[Alarm] = []
        for item in alarms_data:
            if not isinstance(item, dict):
                continue
            try:
                alarm_time = time.fromisoformat(
                    str(item.get("alarm_time") or "09:00"))
            except ValueError:
                continue

            def _opt_date(value):
                try:
                    return date.fromisoformat(str(value)) if value else None
                except ValueError:
                    return None

            offset = item.get("offset_minutes")
            alarms.append(Alarm(
                id=None, event_id=new_id, alarm_time=alarm_time,
                repeat_type=str(item.get("repeat_type") or "once"),
                start_date=_opt_date(item.get("start_date"))
                or event.date,
                end_date=_opt_date(item.get("end_date")),
                enabled=bool(item.get("enabled", True)),
                offset_minutes=(int(offset)
                                if isinstance(offset, int) else None),
            ))
        if alarms:
            self.store.set_alarms(new_id, alarms)
        return new_id

    def _import_share_file(self, path=None) -> bool:
        """공유 HTML/가져오기 파일(.cmemo)의 일정을 앱에 추가한다.

        여러 일정이 든 파일이면 반영할 일정을 골라 한 번에 넣는다.
        """
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "공유 파일 가져오기", "",
                "공유 파일 (*.html *.htm *.cmemo *.json);;"
                "모든 파일 (*)")
            if not path:
                return False
        try:
            payload = parse_share_payload(Path(path).read_bytes())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(
                self, "가져오기 실패",
                f"공유 파일을 읽지 못했습니다.\n{exc}")
            return False

        entries = payload_entries(payload)
        if len(entries) == 1:
            entry = entries[0]
            event = event_from_dict(entry.get("event") or {})
            attachments = entry.get("attachments") or []
            alarms_data = entry.get("alarms") or []
            time_label = ("종일" if event.all_day
                          or event.start_time is None
                          else format_clock(event.start_time)
                          + (f" ~ {format_clock(event.end_time)}"
                             if event.end_time else ""))
            summary = [
                f"제목: {event.title}",
                f"날짜: {event.date.isoformat()} {time_label}",
            ]
            if attachments:
                names = ", ".join(
                    str(a.get("filename") or "첨부파일")
                    for a in attachments if isinstance(a, dict))
                summary.append(f"첨부파일 {len(attachments)}개: {names}")
            if alarms_data:
                summary.append(f"알람 {len(alarms_data)}개")
            answer = QMessageBox.question(
                self, "공유 일정 가져오기",
                "\n".join(summary)
                + "\n\n이 일정을 내 달력에 추가할까요?")
            if answer != QMessageBox.StandardButton.Yes:
                return False
            selected = entries
        else:
            dialog = ImportShareDialog(
                [self._share_entry_summary(entry) for entry in entries],
                parent=self)
            if dialog.exec() != ImportShareDialog.DialogCode.Accepted:
                return False
            selected = [entries[i] for i in dialog.selected_indexes()]
            if not selected:
                return False

        events = [event_from_dict(entry.get("event") or {})
                  for entry in selected]
        if not self._confirm_import_conflicts(events):
            return False

        imported_ids: list[int] = []
        for entry in selected:
            try:
                imported_ids.append(self._import_one_entry(entry))
            except ValueError as exc:
                QMessageBox.warning(self, "가져오기 실패", str(exc))
                if not imported_ids:
                    return False
                break

        first_event = events[0]
        self.calendar.select(first_event.date, emit=False)
        self.refresh()
        self._select_card(imported_ids[0])
        if len(imported_ids) == 1:
            message = f"'{first_event.title}' 일정을 추가했습니다."
        else:
            message = f"일정 {len(imported_ids)}개를 추가했습니다."
        QMessageBox.information(self, "가져오기 완료", message)
        return True

    # 공유 파일을 앱 창에 드래그&드롭해 가져오기
    def dragEnterEvent(self, event):  # noqa: N802 (Qt 이름)
        if self._share_drop_paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802 (Qt 이름)
        if self._share_drop_paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):  # noqa: N802 (Qt 이름)
        paths = self._share_drop_paths(event)
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        for path in paths:
            self._import_share_file(str(path))

    @staticmethod
    def _share_drop_paths(event) -> list[Path]:
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            return []
        paths = []
        for url in mime.urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.suffix.lower() in (".html", ".htm", ".cmemo",
                                       ".json") and path.is_file():
                paths.append(path)
        return paths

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

    def _open_help(self) -> None:
        dialog = HelpDialog(parent=self, font_pt=self.font_pt)
        self.help_dialog = dialog
        dialog.exec()

    def _open_settings(self, initial_tab=None) -> None:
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
            backup_callback=self._backup,
            restore_callback=self._restore_backup,
            full_backup_callback=self._full_backup,
            store=self.store,
            updates_dir=self.updates_dir,
            app_version=updater.APP_VERSION,
            install_mode=updater.detect_install_mode(),
            update_exe_path=current_app_exe(),
            update_ready_callback=self._finish_update_apply,
            update_rollback_fn=self._finish_rollback,
            initial_tab=initial_tab if initial_tab == "update" else None,
        )
        self._settings_dialog = dialog
        self._quitting_for_update = False
        result = dialog.exec()
        self._settings_dialog = None
        if self._quitting_for_update:
            return
        if result != SettingsDialog.DialogCode.Accepted:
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
        self.esc_tray_action.setChecked(
            self.settings.value("esc_to_tray", True, type=bool))
        self.mini.top_check.setChecked(
            self.settings.value("mini_always_top", True, type=bool))
        self.calendar.set_options(
            show_count=self.settings.value(
                "opt_show_count", True, type=bool),
            show_weather=self.settings.value(
                "opt_weather", True, type=bool))
        self._natural_enabled = self.settings.value(
            "opt_natural_input", True, type=bool)
        self._update_natural_visibility()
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
        self._sync_hour_format()
        self.refresh()

    def _backup(self) -> None:
        default = f"CalendarMemo-백업-{date.today():%Y%m%d}.zip"
        path, _ = QFileDialog.getSaveFileName(
            self, "데이터 백업", default, "zip 파일 (*.zip)")
        if not path:
            return
        try:
            info = create_backup_zip(
                self.store, Path(path),
                settings=gather_settings(self.settings))
        except OSError as exc:
            QMessageBox.warning(
                self, "백업 실패", f"백업을 만들지 못했습니다.\n{exc}")
            return
        QMessageBox.information(
            self, "백업 완료",
            f"일정 {info.event_count}개, 첨부파일 "
            f"{info.attachment_count}개, 설정과 공휴일 캐시를 "
            f"백업했습니다.\n{path}")

    def _restore_backup(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "백업에서 복원", "", "백업 파일 (*.zip)")
        if not path:
            return
        try:
            info = inspect_backup(Path(path))
        except BackupError as exc:
            QMessageBox.warning(self, "복원할 수 없습니다", str(exc))
            return
        answer = QMessageBox.question(
            self, "백업에서 복원",
            f"{info.summary()}\n\n"
            "현재 일정·첨부파일·설정을 이 백업 내용으로 덮어쓸까요?\n"
            "복원 직전 현재 데이터는 자동 백업본으로 남겨 두어 "
            "되돌릴 수 있습니다.\n"
            "복원 후 프로그램이 다시 시작됩니다.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = restore_backup(
                self.store, Path(path),
                current_settings=gather_settings(self.settings))
        except (BackupError, OSError) as exc:
            QMessageBox.warning(
                self, "복원 실패", f"복원하지 못했습니다.\n{exc}")
            self.refresh()
            return
        if result.settings is not None:
            # 데이터 폴더는 현재 폴더를 유지한다 (복원한 데이터가
            # 바로 보이도록). 기본 폴더면 설정을 비운다.
            current = str(self.store.data_dir)
            apply_settings(
                self.settings, result.settings,
                data_dir_value=None
                if Path(current) == default_data_dir() else current)
        self.holiday_cache = load_cached_holidays(
            self.holiday_cache_file)
        self.refresh()
        QMessageBox.information(
            self, "복원 완료",
            f"일정 {result.info.event_count}개를 복원했습니다.\n"
            f"복원 전 데이터 자동 백업: {result.auto_backup_path}\n"
            "설정을 모두 적용하기 위해 프로그램을 다시 시작합니다.")
        self._restart_app()

    def _full_backup(self) -> None:
        if current_app_exe() is None:
            answer = QMessageBox.question(
                self, "통째로 백업",
                "통째로 백업(설치 exe)은 exe로 실행 중일 때만 "
                "만들 수 있습니다.\n"
                "지금은 개발 모드(python main.py)라 프로그램 파일이 "
                "없습니다.\n\n대신 데이터 백업(zip)을 만들까요?")
            if answer == QMessageBox.StandardButton.Yes:
                self._backup()
            return
        default = f"CalendarMemo-백업-{date.today():%Y%m%d}.exe"
        path, _ = QFileDialog.getSaveFileName(
            self, "통째로 백업 (설치 exe 만들기)", default,
            "실행 파일 (*.exe)")
        if not path:
            return
        if not path.lower().endswith(".exe"):
            path += ".exe"
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = build_full_backup_exe(
                self.store, Path(path),
                settings=gather_settings(self.settings))
        except (BackupError, OSError) as exc:
            QMessageBox.warning(
                self, "통째로 백업 실패",
                f"백업을 만들지 못했습니다.\n{exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        if result.method == "iexpress":
            QMessageBox.information(
                self, "통째로 백업 완료",
                "프로그램과 일정·첨부파일·설정을 설치 exe 하나로 "
                f"백업했습니다.\n{result.path}\n\n"
                "다른 컴퓨터에서 이 exe를 실행하면 자동 설치되면서 "
                "데이터까지 복원됩니다.\n"
                "서명이 없는 파일이라 SmartScreen 경고가 뜨면 "
                "\"추가 정보\" → \"실행\"을 누르세요.")
        else:
            QMessageBox.warning(
                self, "통째로 백업 (zip으로 대체)",
                f"{result.reason}\n"
                "대신 프로그램+데이터+설치 스크립트가 든 zip으로 "
                f"백업했습니다.\n{result.path}\n\n"
                "다른 컴퓨터에서 압축을 풀고 '설치-복원.bat'을 "
                "실행하면 설치와 복원이 진행됩니다.")

    def _restart_app(self) -> None:
        """복원 후 설정을 모두 적용하기 위해 앱을 다시 시작한다."""
        if getattr(sys, "frozen", False):
            program, args = sys.executable, sys.argv[1:]
        else:
            program, args = sys.executable, sys.argv
        started = QProcess.startDetached(program, args)
        if not started:
            QMessageBox.warning(
                self, "다시 시작 필요",
                "자동으로 다시 시작하지 못했습니다. "
                "프로그램을 종료했다가 다시 실행해 주세요.")
            return
        self._force_quit = True
        self.mini.allow_close = True
        self.hotkeys.unregister_all()
        QApplication.quit()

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

    @staticmethod
    def _valid_lat_lon(lat, lon):
        try:
            lat_f, lon_f = float(lat), float(lon)
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(lat_f) and math.isfinite(lon_f)):
            return None
        if not (-90 <= lat_f <= 90 and -180 <= lon_f <= 180):
            return None
        return lat_f, lon_f

    def _refresh_weather(self) -> None:
        """날씨 갱신을 시작한다. 설정값은 GUI 스레드에서만 읽는다.

        이전 구현은 백그라운드 스레드에서 같은 QSettings 객체를
        읽고 썼다. QSettings 객체를 여러 스레드에서 동시에 쓰는 것은
        안전하지 않아, 날씨 스레드에는 불변 값만 넘긴다.
        """
        def _start():
            if not self.settings.value("opt_weather", True, type=bool):
                self.weather_by_date = {}
                self.calendar.set_weather({})
                return
            if self._weather_update_in_progress:
                self._weather_update_pending = True
                return
            city = self.settings.value(
                "weather_city", DEFAULT_CITY, type=str) or DEFAULT_CITY
            resolved = self.settings.value(
                "weather_city_resolved", "", type=str)
            coords = None
            if resolved == city:
                coords = self._valid_lat_lon(
                    self.settings.value("weather_lat", None),
                    self.settings.value("weather_lon", None))
            cache_path = self.store.data_dir / "weather_cache.json"
            self._weather_update_in_progress = True
            thread = threading.Thread(
                target=self._weather_worker,
                args=(city, coords, cache_path),
                name="weather", daemon=True)
            thread.start()

        run_guarded("날씨 갱신 시작", _start)

    def _weather_worker(self, city, coords, cache_path) -> None:
        """백그라운드 날씨 조회. 위젯/QSettings를 건드리지 않는다."""
        result = {"days": {}, "city": city, "coords": coords}
        try:
            if coords is None:
                if city == DEFAULT_CITY:
                    coords = DEFAULT_LAT_LON
                else:
                    found = geocode(CITY_ALIASES.get(city, city))
                    if found is None:
                        return
                    coords = self._valid_lat_lon(found[0], found[1])
                    if coords is None:
                        return
                result["coords"] = coords
            days = get_weather(coords[0], coords[1], cache_path)
            result["days"] = days if isinstance(days, dict) else {}
        except Exception:
            log_exception("날씨 백그라운드 조회")
        finally:
            # 완료 신호 자체가 실패해도(창 종료 중 등) 앱을 죽이지 않는다.
            run_guarded("날씨 완료 신호",
                        lambda: self.weather_update_done.emit(result))

    def _on_weather_done(self, payload) -> None:
        self._weather_update_in_progress = False
        try:
            # 구버전/테스트가 dict를 직접 보내는 경우도 받아들인다.
            if isinstance(payload, dict) and "days" in payload:
                days = payload.get("days") or {}
                city = payload.get("city")
                coords = self._valid_lat_lon(
                    *(payload.get("coords") or (None, None)))
                if city and coords is not None:
                    # 좌표 저장은 GUI 스레드에서만 한다.
                    self.settings.setValue("weather_lat", coords[0])
                    self.settings.setValue("weather_lon", coords[1])
                    self.settings.setValue("weather_city_resolved", city)
            else:
                days = payload or {}

            result = {}
            if isinstance(days, dict):
                for iso, info in days.items():
                    if not isinstance(info, dict):
                        continue
                    try:
                        day = date.fromisoformat(str(iso))
                        code = int(info.get("code", -1))
                    except (TypeError, ValueError):
                        continue
                    icon, label = weather_label(code)
                    clean = {"icon": icon, "label": label,
                             "tmax": None, "tmin": None}
                    for key in ("tmax", "tmin"):
                        try:
                            value = info.get(key)
                            clean[key] = (float(value)
                                          if value is not None else None)
                        except (TypeError, ValueError):
                            clean[key] = None
                    result[day] = clean
            self.weather_by_date = result
            run_guarded("날씨 달력 반영",
                        lambda: self.calendar.set_weather(result))
            run_guarded("날씨 날짜 표시 갱신",
                        lambda: self._on_date_selected(
                            self.calendar.selected))
        except Exception:
            log_exception("날씨 결과 반영")
        finally:
            if self._weather_update_pending:
                self._weather_update_pending = False
                self._refresh_weather()

    # -- 대한민국 공휴일 정기 업데이트 ----------------------------------------

    def _maybe_update_holidays(self) -> None:
        def _check():
            years = default_update_years()
            if cache_is_stale(self.holiday_cache, years=years):
                self._start_holiday_update(manual=False)

        run_guarded("공휴일 업데이트 필요 확인", _check)

    def _start_holiday_update(self, manual=False, done_callback=None):
        if done_callback is not None:
            self._holiday_update_callbacks.append(done_callback)
        if manual:
            self._holiday_manual_requested = True
        if self._holiday_update_in_progress:
            return False
        self._holiday_update_in_progress = True
        try:
            thread = threading.Thread(
                target=self._holiday_update_worker,
                name="holiday-update", daemon=True)
            thread.start()
        except Exception:
            log_exception("공휴일 업데이트 스레드 시작")
            # 시작 실패를 완료 결과로 바꿔 상태/콜백이 영원히 묶이지 않게 한다.
            from holidays import HolidayUpdateResult
            self._on_holiday_update_done(HolidayUpdateResult(
                success=False,
                errors=["공휴일 업데이트를 시작하지 못했습니다."]))
            return False
        return True

    def _holiday_update_worker(self) -> None:
        try:
            result = update_holiday_cache(self.holiday_cache_file)
        except Exception as exc:
            log_exception("공휴일 백그라운드 업데이트")
            from holidays import HolidayUpdateResult
            result = HolidayUpdateResult(
                success=False,
                errors=[f"공휴일 업데이트 실패: {exc}"])
        run_guarded("공휴일 완료 신호",
                    lambda: self.holiday_update_done.emit(result))

    def _on_holiday_update_done(self, result) -> None:
        # 어떤 단계가 실패해도 진행 중 상태와 콜백 목록은 반드시 정리한다.
        self._holiday_update_in_progress = False
        callbacks = self._holiday_update_callbacks
        self._holiday_update_callbacks = []
        manual = self._holiday_manual_requested
        self._holiday_manual_requested = False

        success = bool(getattr(result, "success", False))
        message = "공휴일 업데이트에 실패해 기존 데이터를 그대로 사용합니다."
        try:
            if success:
                holidays = getattr(result, "holidays", {}) or {}
                apply_fetched_holidays(holidays)
                self.holiday_cache = HolidayCache(
                    holidays=holidays,
                    updated_at=getattr(result, "updated_at", None),
                    years=list(getattr(result, "years", []) or []),
                    sources=list(getattr(result, "sources", []) or []),
                )
                run_guarded("공휴일 업데이트 후 달력 새로고침",
                            self.refresh)
                years = "·".join(
                    str(year) for year in self.holiday_cache.years)
                message = f"{years}년 공휴일 업데이트 완료"
                if self.holiday_cache.sources:
                    message += (
                        f" ({', '.join(self.holiday_cache.sources)})")
            else:
                errors = getattr(result, "errors", []) or []
                if errors:
                    message += f"\n{errors[0]}"
        except Exception:
            log_exception("공휴일 결과 반영")
            success = False
            message = ("공휴일 업데이트 결과를 반영하지 못해 "
                       "기존 데이터를 그대로 사용합니다.")

        last_updated = (self.holiday_cache.updated_at
                        if self.holiday_cache else None)
        for callback in callbacks:
            # 설정 창이 이미 닫혔거나 콜백이 깨져도 앱은 계속 산다.
            run_guarded("공휴일 업데이트 콜백", callback,
                        success, message, last_updated)

        if manual and not callbacks:
            if success:
                run_guarded(
                    "공휴일 업데이트 안내",
                    lambda: QMessageBox.information(
                        self, "공휴일 업데이트", message))
            else:
                run_guarded(
                    "공휴일 업데이트 경고",
                    lambda: QMessageBox.warning(
                        self, "공휴일 업데이트", message))
        elif manual and self.tray is not None:
            run_guarded(
                "공휴일 업데이트 트레이 알림",
                lambda: self.tray.showMessage(
                    "공휴일 업데이트", message,
                    QSystemTrayIcon.MessageIcon.Information, 5000))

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
            ok, reason = self.hotkeys.register(
                name, sequence,
                lambda cb=callback, n=name: run_guarded(
                    f"전역 단축키({n})", cb))
            if not ok and sequence:
                failures.append(reason)
        return failures

    def _toggle_mini(self) -> None:
        def _toggle():
            if self.mini.isVisible():
                self.mini.hide()
                self.settings.setValue("mini_visible", False)
            else:
                mode = self.settings.value(
                    "mini_position_mode", "cursor", type=str)
                if mode == "cursor":
                    # 단축키로 불러오면 마우스 커서 위치에 띄운다.
                    self.mini.show_at_cursor()
                else:
                    self.mini.show()
                bring_to_front(
                    self.mini, topmost=self.mini.top_check.isChecked())
                # 편집 창이 열려 있으면 미니 달력보다 위에 남게 한다.
                self._raise_event_dialog()
                self.settings.setValue("mini_visible", True)

        run_guarded("미니 달력 켜기/끄기", _toggle)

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

        self.help_action = QAction("도움말", self)
        self.help_action.setShortcut("F1")
        self.help_action.triggered.connect(self._open_help)
        menu.addAction(self.help_action)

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
        self.share_import_action = QAction("공유 파일 가져오기", self)
        self.share_import_action.setToolTip(
            "공유 HTML 또는 가져오기 파일(.cmemo)의 일정을 추가합니다. "
            "파일을 앱 창에 드래그&드롭해도 됩니다.")
        self.share_import_action.triggered.connect(
            lambda: self._import_share_file())
        menu.addAction(self.share_import_action)
        self.multi_share_action = QAction(
            "여러 일정 한 번에 공유 (날짜 범위)", self)
        self.multi_share_action.setToolTip(
            "날짜 범위를 골라 여러 일정을 한 파일로 공유합니다. "
            "받는 사람은 전체 반영·개별 반영·보기만 하기를 "
            "고를 수 있습니다.")
        self.multi_share_action.triggered.connect(
            self._share_multiple_events)
        menu.addAction(self.multi_share_action)
        menu.addSeparator()

        self.backup_action = QAction("데이터 백업 (zip)", self)
        self.backup_action.triggered.connect(self._backup)
        menu.addAction(self.backup_action)
        self.restore_action = QAction("백업에서 복원", self)
        self.restore_action.triggered.connect(self._restore_backup)
        menu.addAction(self.restore_action)
        self.full_backup_action = QAction(
            "통째로 백업 (설치 exe 만들기)", self)
        self.full_backup_action.triggered.connect(self._full_backup)
        menu.addAction(self.full_backup_action)

        data_action = QAction("데이터 폴더 열기", self)
        data_action.triggered.connect(self._open_data_dir)
        menu.addAction(data_action)
        self.update_action = QAction("업데이트 확인", self)
        self.update_action.setToolTip(
            "GitHub Releases에서 새 버전을 확인하고 설치합니다. "
            "업데이트 전 현재 버전은 자동으로 백업됩니다.")
        self.update_action.triggered.connect(
            lambda: self._open_settings(initial_tab="update"))
        menu.addAction(self.update_action)
        menu.addSeparator()

        self.tray_action = QAction("창을 닫으면 트레이로 최소화", self)
        self.tray_action.setCheckable(True)
        self.tray_action.setChecked(
            self.settings.value("minimize_to_tray", True, type=bool))
        self.tray_action.toggled.connect(
            lambda checked: self.settings.setValue(
                "minimize_to_tray", checked))
        menu.addAction(self.tray_action)

        self.esc_tray_action = QAction("Esc 키로 트레이로 숨기기", self)
        self.esc_tray_action.setCheckable(True)
        self.esc_tray_action.setChecked(
            self.settings.value("esc_to_tray", True, type=bool))
        self.esc_tray_action.toggled.connect(
            lambda checked: self.settings.setValue(
                "esc_to_tray", checked))
        menu.addAction(self.esc_tray_action)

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
        """단축키/트레이로 달력을 최상단에 끌어올린다.

        위치는 사용자가 정해 둔 자리 그대로다(저장된 위치 복원).
        """
        def _restore():
            if self.isMinimized():
                self.showNormal()
            elif not self.isVisible():
                self.show()
            self._ensure_on_screen()
            bring_to_front(self, flash=True)

        run_guarded("달력 창 복원", _restore)

    # -- 창 위치 기억 / 모니터 벽 붙기(스냅) --------------------------------

    def _ensure_on_screen(self) -> None:
        """창이 지금 모니터 구성에서 보이지 않으면 화면 안으로 옮긴다."""
        screens = available_screen_rects()
        frame = self.frameGeometry()
        if not screens or is_rect_visible(frame, screens):
            return
        screen = screen_for_rect(frame, screens) or screens[0]
        clamped = clamp_rect_to_screen(frame, screen)
        self.move(self.pos() + (clamped.topLeft() - frame.topLeft()))

    def _save_main_geometry(self) -> None:
        if self.isMinimized():
            return
        run_guarded(
            "메인 창 위치 저장",
            lambda: self.settings.setValue(
                "main_geometry", self.saveGeometry()))

    def _schedule_geometry_save(self) -> None:
        timer = getattr(self, "_geometry_save_timer", None)
        if timer is not None:
            timer.start()

    def _apply_snap(self) -> None:
        """모니터 가장자리 가까이면 벽에 붙인다(설정에서 끌 수 있음)."""
        if self._snapping or self.isMaximized() or self.isMinimized():
            return
        if not self.settings.value("opt_window_snap", True, type=bool):
            return
        frame = self.frameGeometry()
        snapped = snap_rect(frame, available_screen_rects())
        if snapped.topLeft() == frame.topLeft():
            return
        self._snapping = True
        try:
            self.move(self.pos()
                      + (snapped.topLeft() - frame.topLeft()))
        finally:
            self._snapping = False

    def moveEvent(self, event):  # noqa: N802 (Qt 이름)
        super().moveEvent(event)
        if not self._snapping:
            run_guarded("창 가장자리 스냅", self._apply_snap)
        self._schedule_geometry_save()

    def hideEvent(self, event):  # noqa: N802 (Qt 이름)
        # 트레이로 숨길 때도 위치를 저장해 다음 호출에서 같은 자리에 뜬다.
        self._save_main_geometry()
        super().hideEvent(event)

    def _save_window_state(self) -> None:
        self._save_main_geometry()
        run_guarded(
            "미니 달력 상태 저장",
            lambda: self.settings.setValue(
                "mini_geometry", self.mini.saveGeometry()))
        run_guarded(
            "미니 달력 표시 상태 저장",
            lambda: self.settings.setValue(
                "mini_visible", self.mini.isVisible()))

    def _quit_app(self) -> None:
        self._force_quit = True
        self._save_window_state()
        if hasattr(self, "mini"):
            self.mini.allow_close = True
        if hasattr(self, "hotkeys"):
            run_guarded("전역 단축키 해제",
                        self.hotkeys.unregister_all)
        QApplication.quit()

    def _tray_notify(self, event: Event) -> None:
        if self.tray is not None:
            run_guarded(
                "알람 트레이 알림",
                lambda: self.tray.showMessage(
                    "⏰ 알람", event.title,
                    QSystemTrayIcon.MessageIcon.Information, 10_000))

    def _hide_to_tray(self) -> bool:
        """메인 창을 조용히 트레이로 숨긴다.

        트레이 아이콘이 없는 환경(헤드리스·트레이 비활성화)에서는
        창을 숨기면 다시 열 방법이 없으므로 숨기지 않고 False를
        돌려준다. 숨긴 뒤에도 알람은 그대로 울린다.
        숨길 때 알림(풍선/토스트)은 띄우지 않는다.
        """
        tray = getattr(self, "tray", None)
        if tray is None:
            return False
        self.hide()
        return True

    # -- 업데이트 -------------------------------------------------------------

    def _auto_check_updates(self) -> None:
        """시작 시 업데이트 확인 설정이 켜져 있을 때 조용히 확인한다."""
        def work():
            try:
                result = updater.fetch_latest_release()
            except Exception as exc:  # noqa: BLE001 - 오프라인이면 조용히 넘어간다
                result = exc
            try:
                self.update_checked.emit(result)
            except RuntimeError:
                pass

        threading.Thread(target=work, daemon=True,
                         name="CalendarMemoAutoUpdateCheck").start()

    def _on_update_checked(self, result) -> None:
        if isinstance(result, Exception) or result is None:
            return
        if not isinstance(result, updater.ReleaseInfo):
            return
        if not updater.is_newer(result.version, updater.APP_VERSION):
            return
        self._available_update = result
        run_guarded(
            "업데이트 메뉴 표시",
            lambda: self.update_action.setText(
                f"업데이트 확인 (새 버전 v{result.version})"))
        if self.tray is not None:
            run_guarded(
                "업데이트 알림",
                lambda: self.tray.showMessage(
                    "달력 메모 업데이트",
                    f"새 버전 v{result.version}이(가) 있습니다. "
                    "옵션 → 업데이트 확인에서 설치할 수 있습니다.",
                    QSystemTrayIcon.MessageIcon.Information, 5000))

    def _finish_update_apply(self, plan: dict) -> None:
        try:
            updater.launch_update(
                plan, self.updates_dir, pid=os.getpid())
        except updater.UpdateError as exc:
            self._notify_update_failed(str(exc))
            return
        self._quit_for_update()

    def _finish_rollback(self, entry) -> None:
        try:
            updater.launch_rollback(
                entry, self.updates_dir, pid=os.getpid())
        except updater.UpdateError as exc:
            self._notify_update_failed(str(exc))
            return
        self._quit_for_update()

    def _notify_update_failed(self, message: str) -> None:
        dialog = self._settings_dialog
        widget = getattr(dialog, "update_widget", None)
        if widget is not None:
            run_guarded(
                "업데이트 실패 표시",
                lambda: widget.update_failed(message))
        QMessageBox.warning(
            self, "업데이트 실패",
            f"업데이트를 시작하지 못했습니다.\n{message}")

    def _quit_for_update(self) -> None:
        """업데이트·롤백 스크립트가 파일을 바꿀 수 있게 앱을 닫는다."""
        self._quitting_for_update = True
        if self._settings_dialog is not None:
            run_guarded(
                "설정 창 닫기", self._settings_dialog.reject)
        self._quit_app()

    def _esc_to_tray_enabled(self) -> bool:
        try:
            return self.settings.value("esc_to_tray", True, type=bool)
        except Exception:
            log_exception("Esc 트레이 숨김 설정 읽기")
            return True

    def keyPressEvent(self, event):  # noqa: N802
        # 메인 창에서 Esc를 누르면 설정이 켜져 있을 때 트레이로 숨긴다.
        # 일정 추가·설정 같은 대화상자는 별도 창이라 여기로 오지 않고
        # 평소처럼 Esc로 닫힌다. 텍스트 입력칸에 내용을 입력 중이면
        # 첫 Esc는 입력칸 포커스만 풀고, 다음 Esc에 숨긴다.
        if event.key() == Qt.Key.Key_Escape:
            outcome = self._handle_escape_to_tray()
            if outcome is not None:
                event.accept()
                return
        super().keyPressEvent(event)

    def _handle_escape_to_tray(self) -> Optional[bool]:
        """Esc 처리 결과. None이면 기본 동작, True면 처리함, False면 무시."""
        if getattr(self, "tray", None) is None:
            return None
        if not self._esc_to_tray_enabled():
            return None
        focus = QApplication.focusWidget()
        if focus is not None and focus is not self \
                and self.isAncestorOf(focus):
            has_text = False
            if isinstance(focus, QLineEdit):
                has_text = bool(focus.text())
            elif isinstance(focus, (QPlainTextEdit, QTextEdit)):
                has_text = bool(focus.toPlainText())
            elif isinstance(focus, QAbstractSpinBox):
                has_text = bool(focus.text())
            if has_text:
                focus.clearFocus()
                return True
        self._hide_to_tray()
        return True

    def closeEvent(self, event):  # noqa: N802
        minimize = True
        try:
            minimize = self.settings.value(
                "minimize_to_tray", True, type=bool)
        except Exception:
            log_exception("트레이 최소화 설정 읽기")
        if (getattr(self, "tray", None) is not None and minimize
                and not self._force_quit):
            event.ignore()
            self._hide_to_tray()
            return
        self._save_window_state()
        if hasattr(self, "mini"):
            self.mini.allow_close = True
            run_guarded("미니 달력 닫기", self.mini.close)
        if hasattr(self, "hotkeys"):
            run_guarded("전역 단축키 해제",
                        self.hotkeys.unregister_all)
        super().closeEvent(event)
        QApplication.quit()


SINGLE_INSTANCE_NAME = "CalendarMemo-single-instance"


def _share_path_from_args(argv: list[str]) -> str | None:
    """명령줄 인자에서 공유 파일(.cmemo 등) 경로를 찾는다.

    .cmemo 파일을 더블클릭하면 윈도우가 이 경로를 인자로 넘긴다.
    """
    for arg in argv:
        if arg.startswith("-"):
            continue
        path = Path(arg)
        if path.suffix.lower() in (".cmemo", ".html", ".htm", ".json") \
                and path.is_file():
            return str(path.resolve())
    return None


def _claim_single_instance(minimized: bool, import_path: str | None = None):
    """이미 실행 중이면 기존 창을 앞으로 부르고 None을 돌려준다.

    중복 실행되면 알람이 두 번 울리고 전역 단축키도 겹치므로,
    두 번째 실행은 기존 인스턴스에 신호만 보내고 종료한다.
    공유 파일 경로가 있으면 기존 인스턴스가 가져오기를 시작한다.
    자동 실행(--minimized)으로 뜬 경우에는 창을 띄우지 않는다.
    로컬 소켓 확인이 실패하면 앱을 죽이지 않고 단일 실행 서버 없이
    계속 시작한다(기존 인스턴스를 종료시키는 일은 없다).
    """
    from PyQt6.QtNetwork import QLocalServer, QLocalSocket

    try:
        socket = QLocalSocket()
        socket.connectToServer(SINGLE_INSTANCE_NAME)
        if socket.waitForConnected(300):
            if import_path:
                socket.write(
                    ("import:" + import_path).encode("utf-8"))
            elif not minimized:
                socket.write(b"show")
            socket.flush()
            socket.waitForBytesWritten(300)
            socket.disconnectFromServer()
            return None

        server = QLocalServer()
        QLocalServer.removeServer(SINGLE_INSTANCE_NAME)
        # listen 실패해도 서버 객체를 돌려줘 앱은 계속 실행한다.
        server.listen(SINGLE_INSTANCE_NAME)
        return server
    except Exception:
        log_exception("중복 실행 확인")
        return QLocalServer()


SELF_TEST_ARG = "--self-test"


def _self_test_out_path(argv: list[str]) -> str | None:
    for i, arg in enumerate(argv):
        if arg.startswith("--self-test-out="):
            return arg.split("=", 1)[1]
        if arg == "--self-test-out" and i + 1 < len(argv):
            return argv[i + 1]
    return None


def _run_self_test(argv: list[str]) -> int:
    """빌드된 실행 파일 검증용 내장 자가 진단 (--self-test).

    임시 데이터 폴더와 임시 설정을 써서 사용자 데이터를 건드리지 않고
    저장소·시간 입력·일정 창·메인 창이 정상 동작하는지 확인한 뒤
    결과 JSON을 --self-test-out 파일에 쓴다.
    """
    import json
    import tempfile
    import traceback

    out_path = _self_test_out_path(argv)
    checks: list[str] = []
    error: Optional[str] = None
    tmp_dir = None
    try:
        tmp_dir = tempfile.TemporaryDirectory(prefix="CalendarMemoSelfTest-")
        base = Path(tmp_dir.name)
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat,
                          QSettings.Scope.UserScope, str(base / "config"))
        app = SafeApplication([argv[0] if argv else "CalendarMemo"])
        app.setApplicationName("CalendarMemoSelfTest")
        app.setOrganizationName("CalendarMemoSelfTest")
        app.setQuitOnLastWindowClosed(False)

        store = Store(base / "data")
        ev_id = store.add_event(Event(
            None, "자가 진단", date(2026, 1, 5),
            start_time=time(9, 0), end_time=time(9, 0),
            repeat_rule={"freq": "daily", "interval": 1,
                         "end_type": "never"}))
        if store.get_event(ev_id) is None:
            raise RuntimeError("일정 저장 실패")
        checks.append("store")

        store.delete_occurrence(ev_id, date(2026, 1, 6), "one")
        if occurs_on(store.get_event(ev_id), date(2026, 1, 6)):
            raise RuntimeError("반복 한 회차 삭제 실패")
        store.delete_occurrence(ev_id, date(2026, 1, 8), "following")
        if occurs_on(store.get_event(ev_id), date(2026, 1, 8)):
            raise RuntimeError("반복 이후 삭제 실패")
        checks.append("repeat-delete")

        from time_picker import TimePicker, parse_time_text
        if parse_time_text("1430") != time(14, 30):
            raise RuntimeError("시간 문자열 파싱 실패")
        picker = TimePicker(time(9, 0))
        picker.edit.setText("1430")
        if picker.time_value() != time(14, 30):
            raise RuntimeError("시간 직접 입력 실패")
        checks.append("time-picker")

        from db import DEFAULT_CATEGORIES
        category_names = [c.name for c in store.list_categories()]
        if not all(name in category_names
                   for name, _color in DEFAULT_CATEGORIES):
            raise RuntimeError("기본 분류 초기화 실패")
        cat_colors = store.category_colors()
        checks.append("categories")

        from updater import (
            MODE_PORTABLE, MODE_SETUP, ReleaseAsset, ReleaseInfo,
        )
        if (updater.compare_versions("v1.2.10", "1.2.9") != 1
                or updater.compare_versions("1.2.2", "v1.2.2") != 0
                or updater.is_newer("1.2.2", "1.2.3")):
            raise RuntimeError("업데이트 버전 비교 실패")
        sample = ReleaseInfo(
            tag="v9.9.9", version="9.9.9", name="selftest",
            assets=[
                ReleaseAsset("CalendarMemo_Setup.exe", "https://x/s"),
                ReleaseAsset("CalendarMemo.exe", "https://x/p"),
            ])
        if (updater.pick_asset(sample, MODE_SETUP).name
                != "CalendarMemo_Setup.exe"
                or updater.pick_asset(sample, MODE_PORTABLE).name
                != "CalendarMemo.exe"):
            raise RuntimeError("업데이트 파일 선택 실패")
        checks.append("updater")

        from event_dialog import EventDialog
        dlg = EventDialog(store, date(2026, 1, 5))
        if hasattr(dlg, "title_edit") or hasattr(dlg, "category_combo") \
                or hasattr(dlg, "location_edit"):
            raise RuntimeError("삭제한 입력칸이 남아 있음")
        if "업무" not in dlg._category_checks:
            raise RuntimeError("분류 체크박스 없음")
        dlg._category_checks["업무"].setChecked(True)
        if dlg._selected_category() != "업무" \
                or dlg.color_combo.currentData() != cat_colors["업무"]:
            raise RuntimeError("분류 선택/색 연동 실패")
        if dlg.end_picker.time_value() != dlg.start_picker.time_value():
            raise RuntimeError("기본 종료 시간이 시작 시간과 다름")
        dlg.start_picker.edit.setText("1130")
        if dlg.end_picker.time_value() != time(11, 30):
            raise RuntimeError("시작 시간 변경 시 종료 시간 동기화 실패")
        dlg.memo_edit.setPlainText("자가 진단 일정\n본문")
        dlg.repeat_none_radio.setChecked(True)
        dlg._on_save()
        if dlg.result_event is None \
                or dlg.result_event.title != "자가 진단 일정" \
                or dlg.result_event.category != "업무":
            raise RuntimeError("메모 첫 줄 제목 생성 실패")
        checks.append("event-dialog")
        dlg.close()
        picker.close()

        window = MainWindow(store)
        window.weather_timer.stop()
        window.holiday_timer.stop()
        window.scheduler.timer.stop()
        window.show()
        app.processEvents()
        if not window.isVisible():
            raise RuntimeError("메인 창 표시 실패")
        checks.append("main-window")
        window.mini.allow_close = True
        window._force_quit = True
        window.close()
        app.processEvents()
        store.close()
    except BaseException as exc:  # noqa: BLE001 - 결과 파일에 기록한다
        error = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        try:
            if tmp_dir is not None:
                tmp_dir.cleanup()
        except Exception:
            pass
    payload = {"ok": error is None, "checks": checks, "error": error}
    if out_path:
        try:
            Path(out_path).write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    else:
        print(json.dumps(payload, ensure_ascii=False))
    return 0 if error is None else 1


def main() -> int:
    if SELF_TEST_ARG in sys.argv[1:]:
        return _run_self_test(sys.argv[1:])
    minimized = MINIMIZED_ARG in sys.argv[1:]
    import_path = _share_path_from_args(sys.argv[1:])
    # 데이터 폴더를 알기 전 시작 오류도 기본 폴더 crash.log에 남긴다.
    configure_crash_logging(default_data_dir())
    app = SafeApplication(sys.argv)
    app.setApplicationName("CalendarMemo")
    app.setOrganizationName("CalendarMemo")
    app.setQuitOnLastWindowClosed(False)

    server = _claim_single_instance(minimized, import_path)
    if server is None:
        return 0

    try:
        # 설정에서 데이터 폴더를 바꿨으면 그 폴더를 쓴다 (동기화 폴더 등).
        settings = QSettings("CalendarMemo", "CalendarMemo")
        # 통째로 백업 설치가 남긴 설정이 있으면 먼저 적용한다.
        apply_pending_settings(
            settings,
            [default_data_dir(),
             settings.value("data_dir", "", type=str).strip() or None])
        data_dir = settings.value("data_dir", "", type=str).strip()
        store = Store(Path(data_dir) if data_dir else None)
        configure_crash_logging(store.data_dir)
        window = MainWindow(store)
    except Exception:
        log_exception("프로그램 시작")
        QMessageBox.critical(
            None, "달력 메모 시작 실패",
            "프로그램을 시작하지 못했습니다.\n"
            f"오류 기록: {crash_log_path()}\n"
            "이 파일을 보내주시면 원인을 확인할 수 있습니다.")
        return 1

    def _on_second_launch() -> None:
        def _handle():
            connection = server.nextPendingConnection()
            if connection is None:
                return
            try:
                connection.waitForReadyRead(300)
                data = bytes(connection.readAll())
                if data.startswith(b"import:"):
                    path = data[len(b"import:"):].decode(
                        "utf-8", errors="replace").strip()
                    window._restore_window()
                    if path:
                        window._import_share_file(path)
                elif b"show" in data:
                    window._restore_window()
            finally:
                connection.disconnectFromServer()

        run_guarded("두 번째 실행 신호 처리", _handle)

    server.newConnection.connect(_on_second_launch)

    if sys.platform == "win32":
        run_guarded(
            "자동 실행 등록 확인",
            lambda: set_autostart(True)
            if window.settings.value("autostart", False, type=bool)
            else None)
        # .cmemo 더블클릭으로 앱이 열리며 가져오기를 시작하게 연결한다.
        run_guarded("공유 파일 연결 등록", register_file_association)

    if not minimized or window.tray is None or import_path:
        window.show()
    if import_path:
        QTimer.singleShot(
            300, lambda: run_guarded(
                "공유 파일 인자 가져오기",
                lambda: window._import_share_file(import_path)))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
