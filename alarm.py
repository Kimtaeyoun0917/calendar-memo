"""알람 팝업 창과 주기적 알람 검사."""

from __future__ import annotations

from datetime import date

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from crashlog import log_exception, run_guarded
from db import Alarm, Event, Store
from hotkeys import bring_to_front
from textutil import linkify_html
from theme import DARK, LIGHT, scaled

CHECK_INTERVAL_MS = 15_000  # 15초마다 검사


class AlarmPopup(QDialog):
    """메모처럼 떠서 보이는 알람 창. 항상 위에 표시된다."""

    confirmed = pyqtSignal(int, date)   # alarm_id, occurrence
    snoozed = pyqtSignal(int, date)     # alarm_id, occurrence

    def __init__(self, alarm: Alarm, occurrence: date, event: Event,
                 parent=None, font_pt: int = 11, dark: bool = False):
        super().__init__(parent)
        self.alarm = alarm
        self.occurrence = occurrence
        self.theme = DARK if dark else LIGHT
        self._handled = False
        self.setWindowTitle("알람")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint)
        self.setMinimumWidth(scaled(360, font_pt))

        layout = QVBoxLayout(self)

        if alarm.offset_minutes is not None:
            if alarm.offset_minutes == 0:
                label_text = "⏰ 일정 시작 시간입니다"
            elif alarm.offset_minutes >= 1440:
                label_text = "⏰ 일정 하루 전 알람"
            elif alarm.offset_minutes >= 60:
                label_text = (f"⏰ 일정 {alarm.offset_minutes // 60}시간 "
                              "전 알람")
            else:
                label_text = f"⏰ 일정 {alarm.offset_minutes}분 전 알람"
            if event.start_time:
                label_text += f" (시작 {event.start_time.strftime('%H:%M')})"
        else:
            label_text = f"⏰ {alarm.alarm_time.strftime('%H:%M')} 알람"
        time_label = QLabel(label_text)
        time_label.setStyleSheet(f"color:{self.theme.muted};")
        layout.addWidget(time_label)

        title = QLabel(linkify_html(event.title))
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setOpenExternalLinks(True)
        title.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction)
        font = QFont()
        font.setPointSize(font_pt + 5)
        font.setBold(True)
        title.setFont(font)
        title.setWordWrap(True)
        layout.addWidget(title)

        if event.memo:
            # 메모 안 URL은 클릭하면 기본 브라우저로 열린다.
            memo = QLabel(linkify_html(event.memo))
            memo.setTextFormat(Qt.TextFormat.RichText)
            memo.setOpenExternalLinks(True)
            memo.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextBrowserInteraction)
            memo_font = QFont()
            memo_font.setPointSize(font_pt)
            memo.setFont(memo_font)
            memo.setWordWrap(True)
            memo.setStyleSheet(
                f"background:{self.theme.memo_bg};"
                f" color:{self.theme.text};"
                f" border:1px solid {self.theme.memo_border};"
                f" border-radius:{scaled(8, font_pt)}px;"
                f" padding:{scaled(10, font_pt)}px;")
            layout.addWidget(memo)

        buttons = QHBoxLayout()
        snooze_btn = QPushButton("10분 뒤 다시 알림")
        confirm_btn = QPushButton("확인")
        confirm_btn.setDefault(True)
        snooze_btn.clicked.connect(self._on_snooze)
        confirm_btn.clicked.connect(self._on_confirm)
        buttons.addWidget(snooze_btn)
        buttons.addWidget(confirm_btn)
        layout.addLayout(buttons)

        # 다른 창이 위로 올라와도 계속 최상단을 유지한다.
        self._top_timer = QTimer(self)
        self._top_timer.setInterval(2000)
        self._top_timer.timeout.connect(self._keep_on_top)
        self._top_timer.start()

    def _keep_on_top(self) -> None:
        run_guarded(
            "알람 팝업 최상단 유지",
            lambda: bring_to_front(self, topmost=True, flash=False,
                                   activate=False))

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        # 항상 최상단 + 포커스 + 작업표시줄 깜빡임. 실패해도 팝업/앱은 산다.
        run_guarded(
            "알람 팝업 표시",
            lambda: bring_to_front(self, topmost=True, flash=True))
        from PyQt6.QtWidgets import QApplication
        run_guarded("알람 작업표시줄 알림",
                    lambda: QApplication.alert(self, 0))

    def _finish(self, signal) -> None:
        self._handled = True
        self._top_timer.stop()
        run_guarded("알람 확인/스누즈 기록",
                    lambda: signal.emit(self.alarm.id, self.occurrence))

    def _on_confirm(self) -> None:
        self._finish(self.confirmed)
        self.accept()

    def _on_snooze(self) -> None:
        self._finish(self.snoozed)
        self.accept()

    def closeEvent(self, event):  # noqa: N802
        # X 로 닫으면 확인한 것으로 처리해 다시 울리지 않게 한다.
        self._top_timer.stop()
        if not self._handled:
            self._finish(self.confirmed)
        super().closeEvent(event)


class AlarmScheduler:
    """타이머로 주기적으로 DB를 검사해 울릴 알람을 팝업으로 띄운다."""

    def __init__(self, store: Store, parent=None, on_alarm=None,
                 font_pt_provider=None, theme_provider=None):
        self.store = store
        self.parent = parent
        self.font_pt_provider = font_pt_provider or (lambda: 11)
        self.theme_provider = theme_provider or (lambda: False)
        self.on_alarm = on_alarm  # 트레이 알림 등 부가 동작 콜백(event)
        self.open_popups: dict[tuple[int, date], AlarmPopup] = {}
        self.timer = QTimer(parent)
        self.timer.setInterval(CHECK_INTERVAL_MS)
        self.timer.timeout.connect(self.check)

    def start(self) -> None:
        self.timer.start()
        # 시작 직후에도 한 번 검사한다(놓친 알람 포함).
        QTimer.singleShot(1000, self.check)

    def check(self) -> None:
        """15초마다 도는 검사. 어떤 실패도 앱을 종료시키면 안 된다.

        DB 잠금(동기화 폴더), 깨진 일정 행, 팝업 생성 실패가 있어도
        crash.log에 남기고 다음 검사에서 다시 시도한다.
        """
        try:
            due = self.store.due_alarms()
        except Exception:
            log_exception("알람 검사")
            return
        for alarm, occurrence in due or []:
            try:
                self._fire(alarm, occurrence)
            except Exception:
                log_exception(
                    f"알람 발화(alarm_id={getattr(alarm, 'id', '?')})")

    def _fire(self, alarm: Alarm, occurrence: date) -> None:
        key = (alarm.id, occurrence)
        if key in self.open_popups:
            return
        event = self.store.get_event(alarm.event_id)
        if event is None:
            return
        # 팝업을 먼저 만들어 생성 실패 시 기록이 남지 않게 한다.
        # 부모 창이 트레이로 숨겨져 있어도 팝업이 보이도록 부모 없이 띄운다.
        popup = AlarmPopup(alarm, occurrence, event, None,
                           font_pt=self.font_pt_provider(),
                           dark=self.theme_provider())
        popup.confirmed.connect(self._on_confirmed)
        popup.snoozed.connect(self._on_snoozed)
        popup.finished.connect(
            lambda _result, k=key: self.open_popups.pop(k, None))
        # 표시 직전에 기록해 중복 팝업을 막는다. 기록 실패 시에는
        # 팝업을 띄우지 않고 다음 검사에서 다시 시도한다.
        from datetime import datetime
        self.store.record_fire(alarm.id, occurrence, datetime.now())
        self.open_popups[key] = popup
        popup.show()
        run_guarded(
            "알람 팝업 최상단",
            lambda: bring_to_front(popup, topmost=True, flash=True))
        if self.on_alarm is not None:
            run_guarded("알람 트레이 알림", self.on_alarm, event)

    def _on_confirmed(self, alarm_id: int, occurrence: date) -> None:
        run_guarded("알람 확인 저장", self.store.acknowledge,
                    alarm_id, occurrence)

    def _on_snoozed(self, alarm_id: int, occurrence: date) -> None:
        run_guarded("알람 스누즈 저장", self.store.snooze,
                    alarm_id, occurrence, minutes=10)
