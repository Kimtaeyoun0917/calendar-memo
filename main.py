"""달력 + 메모 (CalendarMemo) — 진입점.

실행: python main.py
데이터는 %APPDATA%\\CalendarMemo (Windows) 에 저장된다.
전역 단축키 기본값: Ctrl+Alt+C (달력 열기), Ctrl+Alt+M (미니 달력).
"""

from __future__ import annotations

import sys
import threading
from datetime import date

from PyQt6.QtCore import QSettings, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QBrush, QColor, QFont, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from alarm import AlarmScheduler
from calendar_widget import CalendarWidget
from db import Event, Store, next_occurrence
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

WEEKDAY_NAMES = ["월", "화", "수", "목", "금", "토", "일"]


def make_app_icon() -> QIcon:
    """별도 아이콘 파일 없이 간단한 달력 아이콘을 그린다."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    from PyQt6.QtGui import QPainter
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#1e6fd9"))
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


class MainWindow(QMainWindow):
    holiday_update_done = pyqtSignal(object)

    def __init__(self, store: Store):
        super().__init__()
        self.store = store
        self._force_quit = False
        self.settings = QSettings("CalendarMemo", "CalendarMemo")

        # 공휴일 캐시를 먼저 적용한 뒤 달력을 만든다. 캐시가 없거나
        # 깨졌으면 내장 2026~2027년 데이터로 시작한다.
        self.holiday_cache_file = holiday_cache_path(store.data_dir)
        self.holiday_cache = load_cached_holidays(
            self.holiday_cache_file)
        self._holiday_update_in_progress = False
        self._holiday_update_callbacks = []
        self._holiday_manual_requested = False
        self.holiday_update_done.connect(self._on_holiday_update_done)
        self.font_pt = self.settings.value("font_pt", 10, type=int)
        self.setWindowTitle("달력 메모")
        self.setWindowIcon(make_app_icon())
        self.resize(1180, 760)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.calendar = CalendarWidget(font_pt=self.font_pt)
        splitter.addWidget(self.calendar)
        splitter.addWidget(self._build_side_panel())
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        self.setCentralWidget(splitter)

        self.calendar.date_selected.connect(self._on_date_selected)
        self.calendar.date_double_clicked.connect(
            lambda day: self._add_event(day))
        self.calendar.month_changed.connect(self.refresh)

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

        # 트레이에 오래 상주해도 공휴일이 정기적으로 갱신되게 하루에
        # 한 번 캐시 신선도를 확인한다. 실제 네트워크 요청은 캐시가
        # 30일 이상 오래됐거나 올해·내년 데이터가 없을 때만 한다.
        self.holiday_timer = QTimer(self)
        self.holiday_timer.timeout.connect(self._maybe_update_holidays)
        self.holiday_timer.start(24 * 60 * 60 * 1000)
        QTimer.singleShot(1000, self._maybe_update_holidays)

        self._apply_font(self.font_pt)
        self.refresh()
        self._on_date_selected(self.calendar.selected)
        if self.settings.value("mini_visible", False, type=bool):
            self.mini.show()

    # -- 오른쪽 패널 ---------------------------------------------------------

    def _build_side_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 12, 12, 12)

        tools = QHBoxLayout()
        search_btn = QPushButton("🔍 검색")
        trash_btn = QPushButton("🗑 휴지통")
        mini_btn = QPushButton("미니 달력")
        search_btn.clicked.connect(self._open_search)
        trash_btn.clicked.connect(self._open_trash)
        mini_btn.clicked.connect(self._toggle_mini)
        for btn in (search_btn, trash_btn, mini_btn):
            tools.addWidget(btn)
        layout.addLayout(tools)

        self.side_title = QLabel("")
        layout.addWidget(self.side_title)

        self.event_list = QListWidget()
        self.event_list.itemDoubleClicked.connect(
            lambda _item: self._edit_selected())
        layout.addWidget(self.event_list, stretch=1)

        buttons = QHBoxLayout()
        add_btn = QPushButton("＋ 일정 추가")
        edit_btn = QPushButton("수정")
        delete_btn = QPushButton("삭제")
        add_btn.clicked.connect(
            lambda: self._add_event(self.calendar.selected))
        edit_btn.clicked.connect(self._edit_selected)
        delete_btn.clicked.connect(self._delete_selected)
        for btn in (add_btn, edit_btn, delete_btn):
            buttons.addWidget(btn)
        layout.addLayout(buttons)

        hint = QLabel("날짜를 더블클릭하면 바로 일정을 추가할 수 있어요. "
                      "삭제한 일정은 휴지통에 보관됩니다.")
        hint.setStyleSheet("color:#8a94a6; font-size:11px;")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return panel

    def _on_date_selected(self, day: date) -> None:
        weekday = WEEKDAY_NAMES[day.weekday()]
        holiday = holiday_name(day)
        suffix = f" · {holiday}" if holiday else ""
        self.side_title.setText(
            f"{day.month}월 {day.day}일 ({weekday}) 일정{suffix}")
        self.event_list.clear()
        events = self.store.events_on(day)
        if not events:
            item = QListWidgetItem("일정이 없습니다.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.event_list.addItem(item)
            return
        for ev in events:
            if ev.all_day:
                when = "종일"
            elif ev.start_time and ev.end_time:
                when = (f"{ev.start_time.strftime('%H:%M')}~"
                        f"{ev.end_time.strftime('%H:%M')}")
            elif ev.start_time:
                when = ev.start_time.strftime("%H:%M")
            else:
                when = ""
            attachments = self.store.list_attachments(ev.id)
            alarm = self.store.get_alarm(ev.id)
            marks = ""
            if ev.repeat_type != "none":
                marks += "  🔁"
            if attachments:
                marks += f"  📎{len(attachments)}"
            if alarm is not None and alarm.enabled:
                marks += f"  ⏰{alarm.alarm_time.strftime('%H:%M')}"
            item = QListWidgetItem(f"{when}  {ev.title}{marks}")
            item.setData(Qt.ItemDataRole.UserRole, ev.id)
            if ev.color:
                item.setBackground(QBrush(QColor(ev.color)))
            if ev.memo:
                item.setToolTip(ev.memo)
            self.event_list.addItem(item)

    def refresh(self) -> None:
        first, last = self.calendar.visible_range()
        self.calendar.refresh_holidays()
        self.calendar.set_events(self.store.events_between(first, last))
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

    def _add_event(self, day: date) -> None:
        dialog = EventDialog(self.store, day, parent=self)
        if dialog.exec() == EventDialog.DialogCode.Accepted:
            self._apply_dialog(dialog)

    def _edit_selected(self) -> None:
        event_id = self._selected_event_id()
        if event_id is not None:
            self._edit_event_by_id(event_id)

    def _edit_event_by_id(self, event_id: int) -> None:
        event = self.store.get_event(event_id)
        if event is None or event.deleted_at is not None:
            return
        dialog = EventDialog(self.store, event.date, event=event,
                             parent=self)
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

        if dialog.result_alarm is not None:
            alarm = dialog.result_alarm
            alarm.event_id = ev.id
            self.store.set_alarm(alarm)
        else:
            self.store.delete_alarm(ev.id)

        # 저장한 날짜(반복이면 다음 발생일)로 달력을 맞춘다.
        target = next_occurrence(ev, date.today()) or ev.date
        self.calendar.select(target, emit=False)
        self.refresh()

    # -- 검색 / 휴지통 / 설정 / 백업 -------------------------------------------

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
        dialog = SettingsDialog(
            self.settings,
            parent=self,
            holiday_last_updated=last_updated,
            holiday_update_callback=lambda done:
                self._start_holiday_update(
                    manual=True, done_callback=done),
        )
        if dialog.exec() != SettingsDialog.DialogCode.Accepted:
            return
        self._apply_font(
            self.settings.value("font_pt", 10, type=int))
        self.tray_action.setChecked(
            self.settings.value("minimize_to_tray", True, type=bool))
        self.mini.top_check.setChecked(
            self.settings.value("mini_always_top", True, type=bool))
        failures = self._register_hotkeys()
        if failures:
            QMessageBox.warning(
                self, "단축키 등록 실패", "\n".join(failures))

    def _backup(self) -> None:
        default = f"CalendarMemo-backup-{date.today():%Y%m%d}.zip"
        path, _ = QFileDialog.getSaveFileName(
            self, "백업 내보내기", default, "zip 파일 (*.zip)")
        if not path:
            return
        try:
            self.store.backup_zip(path)
        except OSError as exc:
            QMessageBox.warning(
                self, "백업 실패", f"백업을 만들지 못했습니다.\n{exc}")
            return
        QMessageBox.information(
            self, "백업 완료",
            f"DB와 첨부파일을 백업했습니다.\n{path}")

    # -- 대한민국 공휴일 정기 업데이트 ----------------------------------------

    def _maybe_update_holidays(self) -> None:
        """캐시가 오래됐을 때만 백그라운드 업데이트를 시작한다."""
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
            name="holiday-update",
            daemon=True,
        )
        thread.start()
        return True

    def _holiday_update_worker(self) -> None:
        # 네트워크 요청과 캐시 저장은 UI 스레드 밖에서 한다.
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
            # 실패해도 기존 캐시/내장 데이터는 그대로 유지된다.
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
        title_font = QFont()
        title_font.setPointSize(font_pt + 5)
        title_font.setBold(True)
        self.side_title.setFont(title_font)
        list_font = QFont()
        list_font.setPointSize(font_pt)
        self.event_list.setFont(list_font)
        if hasattr(self, "mini"):
            self.mini.apply_font(font_pt)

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

        settings_action = QAction("설정 (폰트·단축키)", self)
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
        mini_action = QAction("미니 달력", self)
        mini_action.triggered.connect(self._toggle_mini)
        search_action = QAction("검색", self)
        search_action.triggered.connect(self._open_search)
        trash_action = QAction("휴지통", self)
        trash_action.triggered.connect(self._open_trash)
        quit_action = QAction("종료", self)
        quit_action.triggered.connect(self._quit_app)
        for action in (open_action, mini_action, search_action,
                       trash_action):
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


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("CalendarMemo")
    app.setOrganizationName("CalendarMemo")
    # 트레이 상주 앱이라 창을 닫아도 종료되지 않게 한다.
    app.setQuitOnLastWindowClosed(False)

    store = Store()
    window = MainWindow(store)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
