"""알람 팝업 창과 주기적 알람 검사."""

from __future__ import annotations

from datetime import date

from PyQt6.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from crashlog import log_exception, run_guarded
from db import Alarm, Event, Store
from hotkeys import bring_to_front
from textutil import format_clock, linkify_html
from theme import DARK, LIGHT, scaled

CHECK_INTERVAL_MS = 15_000  # 15초마다 검사
# 알람 미루기 선택지(분)
SNOOZE_CHOICES = (5, 10, 30)
# 알람 표시 방식 설정값
DISPLAY_POPUP = "popup"    # 최상단 팝업, 닫을 때까지 유지
DISPLAY_TOAST = "toast"    # 오른쪽 아래 알림창, 몇 초 뒤 사라짐
DEFAULT_TOAST_SECONDS = 10


def alarm_label_text(alarm: Alarm, event: Event) -> str:
    """알람 종류를 사람이 읽는 한 줄로 만든다."""
    if alarm.offset_minutes is not None:
        if alarm.offset_minutes == 0:
            text = "⏰ 일정 시작 시간입니다"
        elif alarm.offset_minutes >= 1440:
            text = "⏰ 일정 하루 전 알람"
        elif alarm.offset_minutes >= 60:
            text = f"⏰ 일정 {alarm.offset_minutes // 60}시간 전 알람"
        else:
            text = f"⏰ 일정 {alarm.offset_minutes}분 전 알람"
        if event.start_time:
            text += f" (시작 {format_clock(event.start_time)})"
        return text
    return f"⏰ {format_clock(alarm.alarm_time)} 알람"


def _snooze_buttons(on_snooze) -> tuple[QHBoxLayout, dict]:
    """'5분 뒤 / 10분 뒤 / 30분 뒤' 미루기 버튼 줄을 만든다."""
    row = QHBoxLayout()
    row.addWidget(QLabel("미루기:"))
    buttons = {}
    for minutes in SNOOZE_CHOICES:
        btn = QPushButton(f"{minutes}분 뒤")
        btn.setToolTip(f"{minutes}분 뒤에 다시 알립니다")
        btn.clicked.connect(
            lambda _checked=False, m=minutes: on_snooze(m))
        buttons[minutes] = btn
        row.addWidget(btn)
    return row, buttons


class AlarmPopup(QDialog):
    """메모처럼 떠서 보이는 알람 창. 항상 위에 표시된다.

    사용자가 확인하거나 미루기를 누르기 전까지 닫히지 않는다.
    """

    confirmed = pyqtSignal(int, date)        # alarm_id, occurrence
    snoozed = pyqtSignal(int, date, int)     # alarm_id, occurrence, 분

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

        time_label = QLabel(alarm_label_text(alarm, event))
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

        snooze_row, self.snooze_buttons = _snooze_buttons(
            self._on_snooze)
        layout.addLayout(snooze_row)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.confirm_btn = QPushButton("확인")
        self.confirm_btn.setDefault(True)
        self.confirm_btn.clicked.connect(self._on_confirm)
        buttons.addWidget(self.confirm_btn)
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
        run_guarded("알람 작업표시줄 알림",
                    lambda: QApplication.alert(self, 0))

    def _finish(self, signal, *args) -> None:
        self._handled = True
        self._top_timer.stop()
        run_guarded("알람 확인/스누즈 기록",
                    lambda: signal.emit(self.alarm.id,
                                        self.occurrence, *args))

    def _on_confirm(self) -> None:
        self._finish(self.confirmed)
        self.accept()

    def _on_snooze(self, minutes: int) -> None:
        # 미루기를 누르면 팝업은 닫히고 지정한 시간 뒤 다시 울린다.
        self._finish(self.snoozed, int(minutes))
        self.accept()

    def closeEvent(self, event):  # noqa: N802
        # X 로 닫으면 확인한 것으로 처리해 다시 울리지 않게 한다.
        self._top_timer.stop()
        if not self._handled:
            self._finish(self.confirmed)
        super().closeEvent(event)


class AlarmToast(QWidget):
    """화면 오른쪽 아래에 잠깐 뜨는 알림창.

    포커스를 빼앗지 않고, 설정한 초가 지나면 스스로 사라진다.
    사라지기 전에 확인/미루기를 누를 수 있다. 시간 초과로 사라지면
    확인한 것으로 처리한다(팝업 방식과 달리 놓칠 수 있음).
    """

    confirmed = pyqtSignal(int, date)
    snoozed = pyqtSignal(int, date, int)
    closed = pyqtSignal(object)   # 자기 자신

    def __init__(self, alarm: Alarm, occurrence: date, event: Event,
                 parent=None, font_pt: int = 11, dark: bool = False,
                 seconds: int = DEFAULT_TOAST_SECONDS):
        super().__init__(parent)
        self.alarm = alarm
        self.occurrence = occurrence
        self.theme = DARK if dark else LIGHT
        self._handled = False
        self.seconds = max(1, int(seconds))
        self.setWindowTitle("알람")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedWidth(scaled(360, font_pt))
        self.setStyleSheet(
            f"AlarmToast {{ background:{self.theme.memo_bg};"
            f" color:{self.theme.text};"
            f" border:1px solid {self.theme.memo_border};"
            f" border-radius:{scaled(10, font_pt)}px; }}")

        layout = QVBoxLayout(self)
        time_label = QLabel(alarm_label_text(alarm, event))
        time_label.setStyleSheet(f"color:{self.theme.muted};")
        layout.addWidget(time_label)

        title = QLabel(linkify_html(event.title))
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setOpenExternalLinks(True)
        title.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction)
        font = QFont()
        font.setPointSize(font_pt + 3)
        font.setBold(True)
        title.setFont(font)
        title.setWordWrap(True)
        layout.addWidget(title)

        if event.memo:
            memo = QLabel(linkify_html(event.memo))
            memo.setTextFormat(Qt.TextFormat.RichText)
            memo.setOpenExternalLinks(True)
            memo.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextBrowserInteraction)
            memo.setWordWrap(True)
            layout.addWidget(memo)

        snooze_row, self.snooze_buttons = _snooze_buttons(
            self._on_snooze)
        layout.addLayout(snooze_row)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.confirm_btn = QPushButton("확인")
        self.confirm_btn.clicked.connect(self._on_confirm)
        buttons.addWidget(self.confirm_btn)
        layout.addLayout(buttons)

        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(self.seconds * 1000)
        self._timeout.timeout.connect(self._on_timeout)

    def show_at(self, bottom_right: QPoint) -> None:
        """오른쪽 아래 모서리를 기준으로 위치를 잡고 표시한다."""
        self.move_to(bottom_right)
        if not self.isVisible():
            self.show()
            self._timeout.start()

    def move_to(self, bottom_right: QPoint) -> None:
        """타이머를 건드리지 않고 위치만 옮긴다(쌓기 재배치용)."""
        self.adjustSize()
        self.move(bottom_right.x() - self.width(),
                  bottom_right.y() - self.height())

    def _finish(self, signal, *args) -> None:
        self._handled = True
        self._timeout.stop()
        run_guarded("알람 확인/스누즈 기록",
                    lambda: signal.emit(self.alarm.id,
                                        self.occurrence, *args))

    def _on_confirm(self) -> None:
        self._finish(self.confirmed)
        self.close()

    def _on_snooze(self, minutes: int) -> None:
        self._finish(self.snoozed, int(minutes))
        self.close()

    def _on_timeout(self) -> None:
        if not self._handled:
            self._finish(self.confirmed)
        self.close()

    def closeEvent(self, event):  # noqa: N802
        self._timeout.stop()
        if not self._handled:
            self._finish(self.confirmed)
        super().closeEvent(event)
        self.closed.emit(self)


class AlarmScheduler:
    """타이머로 주기적으로 DB를 검사해 울릴 알람을 표시한다.

    표시 방식은 설정에 따라 최상단 팝업(닫을 때까지 유지) 또는
    오른쪽 아래 알림창(몇 초 뒤 사라짐) 중 하나다.
    """

    def __init__(self, store: Store, parent=None, on_alarm=None,
                 font_pt_provider=None, theme_provider=None,
                 display_mode_provider=None, toast_seconds_provider=None):
        self.store = store
        self.parent = parent
        self.font_pt_provider = font_pt_provider or (lambda: 11)
        self.theme_provider = theme_provider or (lambda: False)
        self.display_mode_provider = display_mode_provider or (
            lambda: DISPLAY_POPUP)
        self.toast_seconds_provider = toast_seconds_provider or (
            lambda: DEFAULT_TOAST_SECONDS)
        self.on_alarm = on_alarm  # 트레이 알림 등 부가 동작 콜백(event)
        self.open_popups: dict[tuple[int, date], AlarmPopup] = {}
        self.open_toasts: dict[tuple[int, date], AlarmToast] = {}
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
        if key in self.open_popups or key in self.open_toasts:
            return
        event = self.store.get_event(alarm.event_id)
        if event is None:
            return
        mode = run_guarded("알람 표시 방식 읽기",
                           self.display_mode_provider) \
            or DISPLAY_POPUP
        # 창을 먼저 만들어 생성 실패 시 기록이 남지 않게 한다.
        # 부모 창이 트레이로 숨겨져 있어도 보이도록 부모 없이 띄운다.
        if mode == DISPLAY_TOAST:
            seconds = run_guarded("알람창 지속 시간 읽기",
                                  self.toast_seconds_provider) \
                or DEFAULT_TOAST_SECONDS
            toast = AlarmToast(alarm, occurrence, event, None,
                               font_pt=self.font_pt_provider(),
                               dark=self.theme_provider(),
                               seconds=int(seconds))
            toast.confirmed.connect(self._on_confirmed)
            toast.snoozed.connect(self._on_snoozed)
            toast.closed.connect(
                lambda _t, k=key: self._on_toast_closed(k))
            from datetime import datetime
            self.store.record_fire(alarm.id, occurrence, datetime.now())
            self.open_toasts[key] = toast
            self._place_toasts()
            return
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

    def _place_toasts(self) -> None:
        """알림창들을 주 모니터 오른쪽 아래에 아래에서 위로 쌓는다."""
        app = QApplication.instance()
        screen = app.primaryScreen() if app is not None else None
        if screen is None:
            for toast in self.open_toasts.values():
                toast.show_at(QPoint(800, 600))
            return
        area = screen.availableGeometry()
        margin = 12
        bottom = area.bottom() - margin + 1
        for toast in self.open_toasts.values():
            toast.adjustSize()
            toast.show_at(QPoint(area.right() - margin + 1, bottom))
            bottom -= toast.height() + 8

    def _on_toast_closed(self, key) -> None:
        self.open_toasts.pop(key, None)
        run_guarded("알림창 재배치", self._place_toasts)

    def _on_confirmed(self, alarm_id: int, occurrence: date) -> None:
        run_guarded("알람 확인 저장", self.store.acknowledge,
                    alarm_id, occurrence)

    def _on_snoozed(self, alarm_id: int, occurrence: date,
                    minutes: int = 10) -> None:
        run_guarded("알람 스누즈 저장", self.store.snooze,
                    alarm_id, occurrence, minutes=int(minutes))
