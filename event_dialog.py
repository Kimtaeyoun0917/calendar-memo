"""일정 추가/수정 대화상자 — 메모, 이미지·파일 첨부, 알람 설정."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QDate, Qt, QTime
from PyQt6.QtGui import (
    QColor,
    QKeySequence,
    QPixmap,
    QSyntaxHighlighter,
    QTextCharFormat,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QTimeEdit,
    QVBoxLayout,
)

from db import IMAGE_EXTENSIONS, Alarm, Attachment, Event, Store
from textutil import find_urls

# 일정 색상 팔레트 (이름, 달력 라벨 배경색)
EVENT_COLORS = [
    ("파랑 (기본)", ""),
    ("노랑", "#fde68a"),
    ("초록", "#bbf7d0"),
    ("분홍", "#fbcfe8"),
    ("주황", "#fed7aa"),
    ("보라", "#ddd6fe"),
    ("회색", "#e5e7eb"),
    ("빨강", "#fecaca"),
]

EVENT_REPEATS = [
    ("반복 없음", "none"),
    ("매주", "weekly"),
    ("매월", "monthly"),
    ("매년", "yearly"),
]


class UrlHighlighter(QSyntaxHighlighter):
    """메모 안 URL을 파란 밑줄로 표시한다 (편집 중에도 링크로 인식)."""

    def highlightBlock(self, text):  # noqa: N802 (Qt 이름)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor("#1e6fd9"))
        fmt.setFontUnderline(True)
        for start, end, _href in find_urls(text):
            self.setFormat(start, end - start, fmt)


REPEAT_LABELS = [
    ("한 번만", "once"),
    ("매일", "daily"),
    ("기간 동안 매일", "period"),
]


@dataclass
class PendingAttachment:
    """아직 저장되지 않은 첨부 (새 일정 작성 중)."""
    source_path: Path
    display_name: str
    is_image: bool


class EventDialog(QDialog):
    """일정을 만들거나 고치는 창.

    저장(확인)을 누르면 self.result_event / self.result_alarm /
    self.pending_attachments / self.removed_attachment_ids 에 결과가 담긴다.
    실제 DB 반영은 호출한 쪽(main)이 한다.
    """

    def __init__(self, store: Store, day: date,
                 event: Optional[Event] = None, parent=None):
        super().__init__(parent)
        self.store = store
        self.event = event
        self.pending_attachments: list[PendingAttachment] = []
        self.removed_attachment_ids: list[int] = []
        self.result_event: Optional[Event] = None
        self.result_alarm: Optional[Alarm] = None  # None이면 알람 없음

        self.setWindowTitle("일정 수정" if event else "일정 추가")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.title_edit = QLineEdit(event.title if event else "")
        self.title_edit.setPlaceholderText("일정 제목")
        form.addRow("제목", self.title_edit)

        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd (ddd)")
        chosen = event.date if event else day
        self.date_edit.setDate(QDate(chosen.year, chosen.month, chosen.day))
        form.addRow("날짜", self.date_edit)

        self.all_day_check = QCheckBox("종일")
        self.all_day_check.setChecked(bool(event and event.all_day))
        form.addRow("", self.all_day_check)

        time_row = QHBoxLayout()
        self.start_edit = QTimeEdit()
        self.end_edit = QTimeEdit()
        for edit, value in (
            (self.start_edit, event.start_time if event else time(9, 0)),
            (self.end_edit, event.end_time if event else time(10, 0)),
        ):
            edit.setDisplayFormat("HH:mm")
            edit.setTime(QTime(value.hour, value.minute))
            time_row.addWidget(edit)
        time_row.insertWidget(1, QLabel("~"))
        form.addRow("시간", time_row)
        self.all_day_check.toggled.connect(self._sync_time_enabled)
        self._sync_time_enabled(self.all_day_check.isChecked())

        self.color_combo = QComboBox()
        for label, value in EVENT_COLORS:
            self.color_combo.addItem(label)
            if event is not None and (event.color or "") == value:
                self.color_combo.setCurrentIndex(
                    self.color_combo.count() - 1)
        form.addRow("색상", self.color_combo)

        repeat_row = QHBoxLayout()
        self.event_repeat_combo = QComboBox()
        for label, value in EVENT_REPEATS:
            self.event_repeat_combo.addItem(label)
            if event is not None and event.repeat_type == value:
                self.event_repeat_combo.setCurrentIndex(
                    self.event_repeat_combo.count() - 1)
        repeat_row.addWidget(self.event_repeat_combo)
        self.repeat_until_check = QCheckBox("종료일")
        self.repeat_until_edit = QDateEdit()
        self.repeat_until_edit.setCalendarPopup(True)
        self.repeat_until_edit.setDisplayFormat("yyyy-MM-dd")
        until = (event.repeat_until if event and event.repeat_until
                 else chosen)
        self.repeat_until_edit.setDate(
            QDate(until.year, until.month, until.day))
        self.repeat_until_check.setChecked(
            bool(event and event.repeat_until))
        repeat_row.addWidget(self.repeat_until_check)
        repeat_row.addWidget(self.repeat_until_edit)
        form.addRow("일정 반복", repeat_row)
        self.event_repeat_combo.currentIndexChanged.connect(
            self._sync_repeat_enabled)
        self.repeat_until_check.toggled.connect(
            self._sync_repeat_enabled)
        self._sync_repeat_enabled()

        self.memo_edit = QTextEdit(event.memo if event else "")
        self.memo_edit.setPlaceholderText(
            "자세한 내용을 적으세요. 캡처 이미지는 Ctrl+V, "
            "링크는 Ctrl+클릭으로 열 수 있어요.")
        self.memo_edit.setMinimumHeight(110)
        form.addRow("메모", self.memo_edit)
        self._url_highlighter = UrlHighlighter(self.memo_edit.document())
        self.memo_edit.viewport().installEventFilter(self)
        layout.addLayout(form)

        # -- 첨부파일 ------------------------------------------------------
        layout.addWidget(QLabel(
            "<b>첨부파일</b> (캡처 이미지는 이 창에서 Ctrl+V)"))
        self.attachment_list = QListWidget()
        self.attachment_list.setMinimumHeight(96)
        from PyQt6.QtCore import QSize
        self.attachment_list.setIconSize(QSize(48, 48))
        self.attachment_list.itemDoubleClicked.connect(self._open_selected)
        layout.addWidget(self.attachment_list)

        attach_buttons = QHBoxLayout()
        add_image_btn = QPushButton("이미지 추가")
        add_file_btn = QPushButton("파일 추가")
        open_btn = QPushButton("열기")
        remove_btn = QPushButton("삭제")
        add_image_btn.clicked.connect(self._add_images)
        add_file_btn.clicked.connect(self._add_files)
        open_btn.clicked.connect(self._open_selected)
        remove_btn.clicked.connect(self._remove_selected)
        for btn in (add_image_btn, add_file_btn, open_btn, remove_btn):
            attach_buttons.addWidget(btn)
        attach_buttons.addStretch(1)
        layout.addLayout(attach_buttons)

        if event is not None:
            for att in store.list_attachments(event.id):
                self._append_existing_item(att)

        # -- 알람 ------------------------------------------------------------
        layout.addWidget(QLabel("<b>알람</b>"))
        alarm_form = QFormLayout()
        self.alarm_check = QCheckBox("알람 사용")
        alarm_form.addRow("", self.alarm_check)

        self.alarm_time_edit = QTimeEdit()
        self.alarm_time_edit.setDisplayFormat("HH:mm")
        self.alarm_time_edit.setTime(QTime(9, 0))
        alarm_form.addRow("알람 시각", self.alarm_time_edit)

        self.repeat_combo = QComboBox()
        for label, _value in REPEAT_LABELS:
            self.repeat_combo.addItem(label)
        alarm_form.addRow("반복", self.repeat_combo)

        period_row = QHBoxLayout()
        self.period_start = QDateEdit()
        self.period_end = QDateEdit()
        for edit in (self.period_start, self.period_end):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("yyyy-MM-dd")
            edit.setDate(QDate(chosen.year, chosen.month, chosen.day))
            period_row.addWidget(edit)
        period_row.insertWidget(1, QLabel("~"))
        alarm_form.addRow("기간", period_row)
        layout.addLayout(alarm_form)

        self.alarm_check.toggled.connect(self._sync_alarm_enabled)
        self.repeat_combo.currentIndexChanged.connect(
            self._sync_alarm_enabled)
        self._load_alarm(event)
        self._sync_alarm_enabled()

        # -- 버튼 ------------------------------------------------------------
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(
            QDialogButtonBox.StandardButton.Save).setText("저장")
        buttons.button(
            QDialogButtonBox.StandardButton.Cancel).setText("취소")
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.title_edit.setFocus()
        # 메모/제목 칸에 포커스가 있어도 Ctrl+V 이미지 붙여넣기가 되도록
        self.memo_edit.installEventFilter(self)
        self.title_edit.installEventFilter(self)

    def eventFilter(self, watched, event):  # noqa: N802
        from PyQt6.QtCore import QEvent
        if event.type() == QEvent.Type.KeyPress and event.matches(
                QKeySequence.StandardKey.Paste):
            if self._try_paste_image():
                return True
        # 메모에서 Ctrl+클릭하면 링크를 브라우저로 연다.
        if (watched is self.memo_edit.viewport()
                and event.type() == QEvent.Type.MouseButtonPress
                and event.modifiers()
                & Qt.KeyboardModifier.ControlModifier):
            cursor = self.memo_edit.cursorForPosition(
                event.position().toPoint())
            pos = cursor.position()
            for start, end, href in find_urls(
                    self.memo_edit.toPlainText()):
                if start <= pos <= end:
                    from PyQt6.QtCore import QUrl
                    from PyQt6.QtGui import QDesktopServices
                    QDesktopServices.openUrl(QUrl(href))
                    return True
        return super().eventFilter(watched, event)

    def _sync_repeat_enabled(self, *_args) -> None:
        repeats = EVENT_REPEATS[
            self.event_repeat_combo.currentIndex()][1] != "none"
        self.repeat_until_check.setEnabled(repeats)
        self.repeat_until_edit.setEnabled(
            repeats and self.repeat_until_check.isChecked())

    def _try_paste_image(self) -> bool:
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        if mime is None or not mime.hasImage():
            return False
        image = clipboard.image()
        if image.isNull():
            return False
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        tmp = Path(tempfile.gettempdir()) / f"캡처_{stamp}.png"
        if not image.save(str(tmp), "PNG"):
            return False
        self._append_pending_item(PendingAttachment(tmp, tmp.name, True))
        return True

    # -- 상태 동기화 ---------------------------------------------------------

    def _sync_time_enabled(self, all_day: bool) -> None:
        self.start_edit.setEnabled(not all_day)
        self.end_edit.setEnabled(not all_day)

    def _sync_alarm_enabled(self, *_args) -> None:
        enabled = self.alarm_check.isChecked()
        self.alarm_time_edit.setEnabled(enabled)
        self.repeat_combo.setEnabled(enabled)
        is_period = REPEAT_LABELS[self.repeat_combo.currentIndex()][1] \
            == "period"
        self.period_start.setEnabled(enabled and is_period)
        self.period_end.setEnabled(enabled and is_period)

    def _load_alarm(self, event: Optional[Event]) -> None:
        if event is None:
            return
        alarm = self.store.get_alarm(event.id)
        if alarm is None:
            return
        self.alarm_check.setChecked(alarm.enabled)
        self.alarm_time_edit.setTime(
            QTime(alarm.alarm_time.hour, alarm.alarm_time.minute))
        for i, (_label, value) in enumerate(REPEAT_LABELS):
            if value == alarm.repeat_type:
                self.repeat_combo.setCurrentIndex(i)
        if alarm.start_date:
            self.period_start.setDate(QDate(
                alarm.start_date.year, alarm.start_date.month,
                alarm.start_date.day))
        if alarm.end_date:
            self.period_end.setDate(QDate(
                alarm.end_date.year, alarm.end_date.month,
                alarm.end_date.day))

    # -- 첨부파일 ------------------------------------------------------------

    def _append_existing_item(self, att: Attachment) -> None:
        item = QListWidgetItem(att.filename)
        item.setData(Qt.ItemDataRole.UserRole, ("existing", att))
        if att.is_image:
            pixmap = QPixmap(str(self.store.attachment_path(att)))
            if not pixmap.isNull():
                from PyQt6.QtGui import QIcon
                item.setIcon(QIcon(pixmap.scaled(
                    48, 48, Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)))
        self.attachment_list.addItem(item)

    def _append_pending_item(self, pending: PendingAttachment) -> None:
        item = QListWidgetItem(pending.display_name)
        item.setData(Qt.ItemDataRole.UserRole, ("pending", pending))
        if pending.is_image:
            pixmap = QPixmap(str(pending.source_path))
            if not pixmap.isNull():
                from PyQt6.QtGui import QIcon
                item.setIcon(QIcon(pixmap.scaled(
                    48, 48, Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)))
        self.attachment_list.addItem(item)
        self.pending_attachments.append(pending)

    def _add_images(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "이미지 선택", "",
            "이미지 파일 (*.png *.jpg *.jpeg *.gif *.bmp *.webp)")
        for path in paths:
            self._append_pending_item(PendingAttachment(
                Path(path), Path(path).name, True))

    def _add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "파일 선택", "")
        for path in paths:
            p = Path(path)
            self._append_pending_item(PendingAttachment(
                p, p.name, p.suffix.lower() in IMAGE_EXTENSIONS))

    def _open_selected(self, *_args) -> None:
        item = self.attachment_list.currentItem()
        if item is None:
            return
        kind, payload = item.data(Qt.ItemDataRole.UserRole)
        if kind == "existing":
            path = self.store.attachment_path(payload)
        else:
            path = payload.source_path
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _remove_selected(self) -> None:
        row = self.attachment_list.currentRow()
        if row < 0:
            return
        item = self.attachment_list.takeItem(row)
        kind, payload = item.data(Qt.ItemDataRole.UserRole)
        if kind == "existing":
            self.removed_attachment_ids.append(payload.id)
        else:
            self.pending_attachments.remove(payload)

    def keyPressEvent(self, event):  # noqa: N802
        # 클립보드에 이미지가 있으면 Ctrl+V 로 첨부한다.
        if event.matches(QKeySequence.StandardKey.Paste):
            if self._try_paste_image():
                return
        super().keyPressEvent(event)

    # -- 저장 ----------------------------------------------------------------

    def _on_save(self) -> None:
        title = self.title_edit.text().strip()
        if not title:
            QMessageBox.warning(self, "제목 없음", "일정 제목을 입력하세요.")
            self.title_edit.setFocus()
            return

        qdate = self.date_edit.date()
        day = date(qdate.year(), qdate.month(), qdate.day())
        all_day = self.all_day_check.isChecked()
        start = None if all_day else time(
            self.start_edit.time().hour(), self.start_edit.time().minute())
        end = None if all_day else time(
            self.end_edit.time().hour(), self.end_edit.time().minute())
        if start and end and end < start:
            QMessageBox.warning(
                self, "시간 확인", "종료 시간이 시작 시간보다 빠릅니다.")
            return

        repeat_type = EVENT_REPEATS[
            self.event_repeat_combo.currentIndex()][1]
        repeat_until = None
        if repeat_type != "none" and self.repeat_until_check.isChecked():
            qu = self.repeat_until_edit.date()
            repeat_until = date(qu.year(), qu.month(), qu.day())
            if repeat_until < day:
                QMessageBox.warning(
                    self, "반복 종료일 확인",
                    "반복 종료일이 일정 날짜보다 빠릅니다.")
                return
        self.result_event = Event(
            id=self.event.id if self.event else None,
            title=title,
            date=day,
            start_time=start,
            end_time=end,
            all_day=all_day,
            memo=self.memo_edit.toPlainText().strip(),
            color=EVENT_COLORS[self.color_combo.currentIndex()][1],
            repeat_type=repeat_type,
            repeat_until=repeat_until,
        )

        if self.alarm_check.isChecked():
            repeat_type = REPEAT_LABELS[
                self.repeat_combo.currentIndex()][1]
            alarm_time = time(self.alarm_time_edit.time().hour(),
                              self.alarm_time_edit.time().minute())
            if repeat_type == "period":
                ps = self.period_start.date()
                pe = self.period_end.date()
                start_date = date(ps.year(), ps.month(), ps.day())
                end_date = date(pe.year(), pe.month(), pe.day())
                if end_date < start_date:
                    QMessageBox.warning(
                        self, "기간 확인",
                        "종료일이 시작일보다 빠릅니다.")
                    return
            elif repeat_type == "daily":
                start_date, end_date = day, None
            else:  # once
                start_date, end_date = day, day
            self.result_alarm = Alarm(
                id=None,
                event_id=self.event.id if self.event else 0,
                alarm_time=alarm_time,
                repeat_type=repeat_type,
                start_date=start_date,
                end_date=end_date,
                enabled=True,
            )
        else:
            self.result_alarm = None

        self.accept()
