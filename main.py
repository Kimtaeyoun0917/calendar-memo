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

from PyQt6.QtCore import QSettings, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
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
from mini_calendar import MiniCalendar
from share import build_share_html, build_share_text, events_to_ics, \
    parse_ics
from smart import parse_natural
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


def _lighten(hex_color: str) -> str:
    """카드 배경용으로 색을 옅게 만든다."""
    color = QColor(hex_color or "#dbeafe")
    if not color.isValid():
        color = QColor("#dbeafe")
    return color.lighter(135).name()


def _accent(hex_color: str) -> str:
    color = QColor(hex_color or BLUE)
    if not color.isValid():
        return BLUE
    return color.darker(160).name()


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
        self.setWindowTitle("달력 메모")
        self.setWindowIcon(make_app_icon())
        self.resize(980, 860)
        self.setStyleSheet("QMainWindow { background: white; }")

        # 달력을 먼저 만든다. 제목/하단 바가 버튼 연결 시
        # self.calendar를 즉시 참조하므로 순서가 바뀌면 안 된다.
        self.calendar = CalendarWidget(font_pt=self.font_pt)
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
        root.setContentsMargins(16, 10, 16, 10)
        root.setSpacing(8)
        root.addLayout(self._build_top_bar())
        root.addLayout(self._build_title_row())
        root.addWidget(self.calendar, stretch=3)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setStyleSheet("color:#e5e9f0;")
        root.addWidget(divider)

        day_header = QHBoxLayout()
        self.day_title = QLabel("")
        day_header.addWidget(self.day_title)
        day_header.addStretch(1)
        self.day_subtitle = QLabel("")
        self.day_subtitle.setStyleSheet("color:#8a94a6;")
        day_header.addWidget(self.day_subtitle)
        root.addLayout(day_header)

        self.event_list = QListWidget()
        self.event_list.setStyleSheet(
            "QListWidget { border:none; background:transparent; }"
            "QListWidget::item { border:none; padding:2px 0; }")
        self.event_list.itemDoubleClicked.connect(
            lambda _item: self._edit_selected())
        self.event_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.event_list.customContextMenuRequested.connect(
            self._event_context_menu)
        root.addWidget(self.event_list, stretch=2)

        root.addLayout(self._build_bottom_bar())
        self.setCentralWidget(central)

        self.calendar.date_selected.connect(self._on_date_selected)
        self.calendar.date_double_clicked.connect(
            lambda day: self._add_event(day))
        self.calendar.hour_double_clicked.connect(
            self._add_event_at_hour)
        self.calendar.range_changed.connect(self.refresh)

        self.mini = MiniCalendar(store, self.settings,
                                 font_pt=self.font_pt)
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
            font_pt_provider=lambda: self.font_pt + 1)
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
        title = QLabel("📅 MY CALENDAR")
        font = QFont()
        font.setPointSize(15)
        font.setBold(True)
        title.setFont(font)
        bar.addWidget(title)
        bar.addStretch(1)

        self.natural_edit = QLineEdit()
        self.natural_edit.setPlaceholderText(
            "자연어 등록: 금요일 오후 3시 병원")
        self.natural_edit.setMinimumWidth(260)
        self.natural_edit.returnPressed.connect(self._natural_add)
        bar.addWidget(self.natural_edit)
        self.natural_edit.setVisible(self.settings.value(
            "opt_natural_input", True, type=bool))

        search_btn = QPushButton("🔍")
        search_btn.setToolTip("일정 검색 (Ctrl+F)")
        search_btn.setStyleSheet("border:none; font-size:16px;")
        search_btn.clicked.connect(self._open_search)
        bar.addWidget(search_btn)
        settings_btn = QPushButton("⚙")
        settings_btn.setToolTip("설정")
        settings_btn.setStyleSheet("border:none; font-size:16px;")
        settings_btn.clicked.connect(self._open_settings)
        bar.addWidget(settings_btn)
        return bar

    def _build_title_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.month_title = QLabel("")
        font = QFont()
        font.setPointSize(22)
        font.setBold(True)
        self.month_title.setFont(font)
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

        prev_btn = QPushButton("‹")
        next_btn = QPushButton("›")
        for btn, delta in ((prev_btn, -1), (next_btn, 1)):
            btn.setFixedSize(36, 36)
            btn.setStyleSheet(
                "background:#eef2f7; border:none; border-radius:8px;"
                " font-size:18px;")
            btn.clicked.connect(
                lambda _checked=False, d=delta: self.calendar.move(d))
            row.addWidget(btn)

        today_btn = QPushButton("오늘")
        today_btn.setStyleSheet(
            f"background:{BLUE}; color:white; font-weight:bold;"
            " border:none; border-radius:8px; padding:8px 16px;")
        today_btn.clicked.connect(self.calendar.go_today)
        row.addWidget(today_btn)
        self._sync_view_buttons()
        return row

    def _sync_view_buttons(self) -> None:
        if not hasattr(self, "view_buttons"):
            return
        mode = getattr(self.calendar, "view_mode", "month") \
            if hasattr(self, "calendar") else \
            self.settings.value("view_mode", "month", type=str)
        for key, btn in self.view_buttons.items():
            btn.setChecked(key == mode)
            btn.setStyleSheet(
                f"background:{BLUE}; color:white; font-weight:bold;"
                " border:none; border-radius:8px; padding:6px 12px;"
                if key == mode else
                "background:#eef2f7; border:none; border-radius:8px;"
                " padding:6px 12px;")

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
        for label, handler in [
            ("달력", self.calendar.go_today),
            ("검색", self._open_search),
            ("휴지통", self._open_trash),
            ("미니 달력", self._toggle_mini),
            ("설정", self._open_settings),
        ]:
            btn = QPushButton(label)
            btn.setStyleSheet(
                "border:none; color:#5a6577; font-size:14px;"
                " padding:6px 10px;")
            btn.clicked.connect(handler)
            bar.addWidget(btn)
        bar.addStretch(1)
        add_btn = QPushButton("＋")
        add_btn.setFixedSize(52, 52)
        add_btn.setToolTip("일정 추가")
        add_btn.setStyleSheet(
            f"background:{BLUE}; color:white; font-size:24px;"
            " font-weight:bold; border:none; border-radius:26px;")
        add_btn.clicked.connect(
            lambda: self._add_event(self.calendar.selected))
        bar.addWidget(add_btn)
        return bar

    # -- 날짜 선택 / 일정 카드 --------------------------------------------------

    def _on_date_selected(self, day: date) -> None:
        self._update_title()
        weekday = WEEKDAY_NAMES[day.weekday()]
        holiday = holiday_name(day)
        self.day_title.setText(f"{day.month}월 {day.day}일 일정")
        title_font = QFont()
        title_font.setPointSize(self.font_pt + 6)
        title_font.setBold(True)
        self.day_title.setFont(title_font)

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

        self.event_list.clear()
        if not events:
            item = QListWidgetItem("일정이 없습니다. ＋ 버튼으로 추가하세요.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            item.setForeground(QColor("#8a94a6"))
            self.event_list.addItem(item)
            return
        for ev in events:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, ev.id)
            if ev.memo:
                item.setToolTip(ev.memo)
            card = self._make_event_card(ev)
            item.setSizeHint(card.sizeHint())
            self.event_list.addItem(item)
            self.event_list.setItemWidget(item, card)

    def _make_event_card(self, ev: Event) -> QWidget:
        card = QFrame()
        bg = _lighten(ev.color)
        accent = _accent(ev.color)
        card.setStyleSheet(
            f"QFrame {{ background:{bg}; border-radius:10px; }}")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(0, 8, 12, 8)
        layout.setSpacing(10)
        bar = QFrame()
        bar.setFixedWidth(4)
        bar.setStyleSheet(f"background:{accent}; border-radius:2px;")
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
        title_font = QFont()
        title_font.setPointSize(self.font_pt + 2)
        title_font.setBold(True)
        title_label.setFont(title_font)
        texts.addWidget(title_label)

        sub_parts = [p for p in (range_text, ev.location, ev.category)
                     if p]
        if sub_parts:
            sub = QLabel(" · ".join(sub_parts))
            sub.setStyleSheet("color:#5a6577;")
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
        item = self.event_list.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _event_context_menu(self, pos) -> None:
        item = self.event_list.itemAt(pos)
        if item is None or item.data(Qt.ItemDataRole.UserRole) is None:
            return
        self.event_list.setCurrentItem(item)
        event_id = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        edit_action = menu.addAction("수정")
        share_html_action = menu.addAction("공유 HTML 내보내기 (첨부 포함)")
        share_text_action = menu.addAction("텍스트 요약 복사")
        menu.addSeparator()
        delete_action = menu.addAction("삭제 (휴지통으로)")
        chosen = menu.exec(self.event_list.mapToGlobal(pos))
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
        self.font_pt = font_pt
        app = QApplication.instance()
        if app is not None:
            font = app.font()
            font.setPointSize(font_pt)
            app.setFont(font)
        self.calendar.set_font_size(font_pt)
        if hasattr(self, "mini"):
            self.mini.apply_font(font_pt)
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
