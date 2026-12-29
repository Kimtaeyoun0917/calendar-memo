"""일정 추가/수정 대화상자.

메모, 이미지·파일 첨부(드래그&드롭 포함), 반복과 알람을 한 영역에서
설정하는 통합 섹션(요약 문장 표시), 공유(HTML/텍스트),
제목 시간 자동 인식·충돌 경고를 지원한다.
새 일정 알람 기본값은 시작 정시이며, 반복·알람 기본값은
설정(옵션)에서 바꿀 수 있다.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QDate, Qt
from PyQt6.QtGui import (
    QColor,
    QIcon,
    QKeySequence,
    QPixmap,
    QSyntaxHighlighter,
    QTextCharFormat,
)
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from db import IMAGE_EXTENSIONS, Alarm, Attachment, Event, Store, event_to_dict
from share import build_share_html, build_share_text
from smart import (
    DEFAULT_MEETING_KEYWORDS,
    MEETING_OFFSETS,
    default_start_time,
    detect_title_time,
    find_conflicts,
    has_keyword,
)
from textutil import find_urls, format_clock, title_from_memo
from theme import current as current_theme
from time_picker import TimePicker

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

# 반복 프리셋 (라벨, 키) — 매일 기본
REPEAT_PRESETS = [
    ("반복 없음", "none"),
    ("매일", "daily"),
    ("평일만", "weekdays"),
    ("매주", "weekly"),
    ("격주", "biweekly"),
    ("매월", "monthly"),
    ("매년", "yearly"),
    ("사용자 지정", "custom"),
]

FREQ_LABELS = [
    ("매일", "daily"),
    ("평일만", "weekdays"),
    ("매주", "weekly"),
    ("매월", "monthly"),
    ("매년", "yearly"),
]

WEEKDAY_LABELS = ["월", "화", "수", "목", "금", "토", "일"]

ALARM_REPEAT_LABELS = [
    ("한 번만", "once"),
    ("매일", "daily"),
    ("기간 동안 매일", "period"),
]

OFFSET_CHOICES = [
    ("정시", 0),
    ("10분 전", 10),
    ("30분 전", 30),
    ("1시간 전", 60),
    ("1일 전", 1440),
]


class UrlHighlighter(QSyntaxHighlighter):
    """메모 안 URL을 파란 밑줄로 표시한다 (편집 중에도 링크로 인식)."""

    def highlightBlock(self, text):  # noqa: N802 (Qt 이름)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor("#1e6fd9"))
        fmt.setFontUnderline(True)
        for start, end, _href in find_urls(text):
            self.setFormat(start, end - start, fmt)


@dataclass
class PendingAttachment:
    """아직 저장되지 않은 첨부 (새 일정 작성 중)."""
    source_path: Path
    display_name: str
    is_image: bool


class EventDialog(QDialog):
    """일정을 만들거나 고치는 창.

    저장하면 result_event / result_alarms / pending_attachments /
    removed_attachment_ids 에 결과가 담긴다. DB 반영은 main이 한다.
    settings(QSettings)가 있으면 옵션(자동 인식 등)을 따른다.
    prefill: 자연어 등록 등에서 미리 채울 값 dict
             (memo, title, start_time, end_time, all_day)
    """

    def __init__(self, store: Store, day: date,
                 event: Optional[Event] = None, parent=None,
                 settings=None, prefill: Optional[dict] = None):
        super().__init__(parent)
        self.store = store
        self.event = event
        self.settings = settings
        self.prefill = prefill or {}
        self.pending_attachments: list[PendingAttachment] = []
        self.removed_attachment_ids: list[int] = []
        self.result_event: Optional[Event] = None
        self.result_alarms: list[Alarm] = []
        self.result_alarm: Optional[Alarm] = None  # 호환용 (첫 알람)
        self._programmatic = False
        self._start_touched = False
        self._alarm_touched = False
        self._color_touched = False

        self.setWindowTitle("일정 수정" if event else "일정 추가")
        # 창 순서: 미니 달력(항상 위) < 일정 편집 창 < 알람 팝업.
        # 편집 창도 최상단으로 올려 미니 달력이 가리지 않게 하고,
        # 알람 팝업은 자체 타이머로 계속 다시 올라와 이 창 위에 뜬다.
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        # 메인 창만 막는 창 모달: 미니 달력은 편집 중에도 드래그로
        # 옮길 수 있고, 알람 팝업도 눌러서 확인할 수 있다.
        # (앱 전체 모달이면 미니 달력·알람 조작까지 막힌다.)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(660)
        self.setAcceptDrops(True)

        chosen = event.date if event else day
        layout = QVBoxLayout(self)

        # 화면 순서: 메모 → 시간(날짜·종일 포함) → 색상 → 반복·알람 → 첨부파일
        # 제목 입력칸은 없고, 메모 첫 줄(앞부분)이 달력에 제목으로 표시된다.
        memo_form = QFormLayout()
        initial_memo = (event.memo if event else
                        (self.prefill.get("memo")
                         or self.prefill.get("title", "")))
        self.memo_edit = QTextEdit(initial_memo)
        self.memo_edit.setPlaceholderText(
            "일정 내용을 적으세요. 첫 줄이 달력에 제목으로 표시됩니다.\n"
            "(예: 09시 30분 회의 — 첫 줄의 시간이 자동 인식돼요)\n"
            "캡처 이미지는 Ctrl+V, 파일은 이 창에 드래그, "
            "링크는 Ctrl+클릭으로 열 수 있어요.")
        self.memo_edit.setMinimumHeight(100)
        memo_form.addRow("메모", self.memo_edit)
        self._url_highlighter = UrlHighlighter(self.memo_edit.document())
        self.memo_edit.viewport().installEventFilter(self)
        layout.addLayout(memo_form)

        # -- 시간(날짜·종일·시작~종료)과 색상 --------------------------------
        form = QFormLayout()

        # -- 분류 (체크로 하나 선택, 분류 색이 일정 색으로 연동) --------------
        category_row = QHBoxLayout()
        self.category_grid_widget = QWidget()
        self.category_grid = QGridLayout(self.category_grid_widget)
        self.category_grid.setContentsMargins(0, 0, 0, 0)
        self.category_grid.setHorizontalSpacing(12)
        self.category_grid.setVerticalSpacing(4)
        category_row.addWidget(self.category_grid_widget, stretch=1)
        self.category_edit_btn = QPushButton("분류 편집")
        self.category_edit_btn.setToolTip(
            "분류 이름·색을 추가·수정·삭제합니다")
        self.category_edit_btn.clicked.connect(self._open_category_manager)
        category_row.addWidget(self.category_edit_btn)
        form.addRow("분류", category_row)
        self._category_checks: dict[str, QCheckBox] = {}
        initial_category = (event.category if event is not None
                            else self.prefill.get("category", ""))
        self._refresh_category_checks(initial_category)

        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd (ddd)")
        self.date_edit.setDate(QDate(chosen.year, chosen.month, chosen.day))
        form.addRow("날짜", self.date_edit)

        self.all_day_check = QCheckBox("종일")
        self.all_day_check.setChecked(
            bool(event.all_day) if event
            else bool(self.prefill.get("all_day")))
        form.addRow("", self.all_day_check)

        # 시간 기본값: 현재 +10분, 종료는 시작 시간과 같음
        default_start = default_start_time()
        if event and event.start_time:
            start_value = event.start_time
        elif self.prefill.get("start_time"):
            start_value = self.prefill["start_time"]
        else:
            start_value = default_start
        if event and event.end_time:
            end_value = event.end_time
        elif self.prefill.get("end_time"):
            end_value = self.prefill["end_time"]
        else:
            # 시작 시간만 정하면 종료 시간도 시작 시간과 같게 둔다.
            end_value = start_value

        time_row = QHBoxLayout()
        self._hour_format = self._saved_hour_format()
        self.start_picker = TimePicker(
            start_value, hour_format=self._hour_format)
        self.end_picker = TimePicker(
            end_value, hour_format=self._hour_format)
        self.start_picker.timeChanged.connect(self._on_start_changed)
        time_row.addWidget(self.start_picker)
        time_row.addWidget(QLabel("~"))
        time_row.addWidget(self.end_picker)
        # 24시간제(기본)/12시간제 선택. 고른 값은 저장되어 유지된다.
        self.hour_format_combo = QComboBox()
        self.hour_format_combo.addItem("24시간제", 24)
        self.hour_format_combo.addItem("12시간제", 12)
        self._set_combo_data(self.hour_format_combo, self._hour_format)
        self.hour_format_combo.setToolTip(
            "시간 표시 방식 (선택하면 다음에도 유지됩니다)")
        self.hour_format_combo.currentIndexChanged.connect(
            self._on_hour_format_changed)
        time_row.addWidget(self.hour_format_combo)
        time_row.addStretch(1)
        form.addRow("시간", time_row)
        self.all_day_check.toggled.connect(self._sync_time_enabled)
        self._sync_time_enabled(self.all_day_check.isChecked())

        self.color_combo = QComboBox()
        for label, value in EVENT_COLORS:
            self.color_combo.addItem(label, value)
        if event is not None:
            self._set_color(event.color or "")
            self._color_touched = bool(event.color)
        self.color_combo.currentIndexChanged.connect(
            lambda _i: setattr(self, "_color_touched", True)
            if not self._programmatic else None)
        form.addRow("색상", self.color_combo)
        layout.addLayout(form)

        # -- 반복·알람 ------------------------------------------------------
        layout.addWidget(self._build_repeat_alarm_group(chosen))

        # -- 첨부파일 ------------------------------------------------------
        layout.addWidget(QLabel(
            "<b>첨부파일</b> (파일 드래그&드롭, 캡처 이미지는 Ctrl+V)"))
        self.attachment_list = QListWidget()
        self.attachment_list.setMinimumHeight(88)
        from PyQt6.QtCore import QSize
        self.attachment_list.setIconSize(QSize(48, 48))
        self.attachment_list.setAcceptDrops(True)
        self.attachment_list.viewport().setAcceptDrops(True)
        # 목록 자체의 내부 드래그/재배열이 파일 드롭을 가로채지 않게 한다.
        from PyQt6.QtWidgets import QAbstractItemView
        self.attachment_list.setDragEnabled(False)
        self.attachment_list.setDragDropMode(
            QAbstractItemView.DragDropMode.DropOnly)
        self._attachment_drag_active = False
        self.attachment_list.installEventFilter(self)
        self.attachment_list.viewport().installEventFilter(self)
        self.attachment_list.itemDoubleClicked.connect(self._open_selected)
        layout.addWidget(self.attachment_list)

        attach_buttons = QHBoxLayout()
        add_image_btn = QPushButton("이미지 추가")
        add_file_btn = QPushButton("파일 추가")
        open_btn = QPushButton("열기")
        remove_btn = QPushButton("삭제")
        share_btn = QPushButton("🔗 공유")
        add_image_btn.clicked.connect(self._add_images)
        add_file_btn.clicked.connect(self._add_files)
        open_btn.clicked.connect(self._open_selected)
        remove_btn.clicked.connect(self._remove_selected)
        share_btn.clicked.connect(self._share_menu)
        for btn in (add_image_btn, add_file_btn, open_btn, remove_btn):
            attach_buttons.addWidget(btn)
        attach_buttons.addStretch(1)
        attach_buttons.addWidget(share_btn)
        layout.addLayout(attach_buttons)

        if event is not None:
            for att in store.list_attachments(event.id):
                self._append_existing_item(att)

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

        self.memo_edit.installEventFilter(self)
        self.memo_edit.setFocus()

    # -- 옵션 ---------------------------------------------------------------

    def _opt(self, key: str, default):
        if self.settings is None:
            return default
        if isinstance(default, bool):
            return self.settings.value(key, default, type=bool)
        return self.settings.value(key, default, type=type(default))

    def _saved_hour_format(self) -> int:
        """저장된 시간제 (기본 24시간제)."""
        try:
            value = int(self._opt("hour_format", 24))
        except (TypeError, ValueError):
            value = 24
        return 12 if value == 12 else 24

    def _on_hour_format_changed(self, *_args) -> None:
        self._hour_format = self.hour_format_combo.currentData()
        for picker in (self.start_picker, self.end_picker,
                       getattr(self, "alarm_time_picker", None)):
            if picker is not None:
                picker.set_hour_format(self._hour_format)
        if self.settings is not None:
            self.settings.setValue("hour_format", self._hour_format)
            self.settings.sync()

    # -- 반복·알람 통합 UI ------------------------------------------------------

    def _build_repeat_alarm_group(self, chosen: date) -> QWidget:
        """반복과 알람을 한 영역에 나란히 놓고 요약을 보여준다."""
        group = QGroupBox("🔁 반복 · ⏰ 알람")
        outer = QVBoxLayout(group)

        theme = current_theme()
        self.repeat_alarm_summary = QLabel("")
        self.repeat_alarm_summary.setWordWrap(True)
        self.repeat_alarm_summary.setStyleSheet(
            f"background:{theme.selected_bg}; color:{theme.text};"
            f" border:1px solid {theme.border}; border-radius:8px;"
            " padding:6px 10px; font-weight:bold;")
        outer.addWidget(self.repeat_alarm_summary)

        columns = QHBoxLayout()
        columns.setSpacing(14)
        columns.addWidget(self._build_repeat_section(chosen), stretch=1)
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setStyleSheet(f"color:{theme.border};")
        columns.addWidget(divider)
        columns.addWidget(self._build_alarm_section(chosen), stretch=1)
        outer.addLayout(columns)

        # 무엇이 바뀌든 요약 문장을 바로 갱신한다.
        update = self._update_repeat_alarm_summary
        self.repeat_none_radio.toggled.connect(update)
        self.repeat_on_radio.toggled.connect(update)
        self.repeat_preset.currentIndexChanged.connect(update)
        self.freq_combo.currentIndexChanged.connect(update)
        self.interval_spin.valueChanged.connect(update)
        for check in self.weekday_checks:
            check.toggled.connect(update)
        self.monthly_mode.currentIndexChanged.connect(update)
        self.nth_combo.currentIndexChanged.connect(update)
        self.monthly_weekday.currentIndexChanged.connect(update)
        self.end_type.currentIndexChanged.connect(update)
        self.repeat_until_edit.dateChanged.connect(update)
        self.repeat_count_spin.valueChanged.connect(update)
        self.alarm_check.toggled.connect(update)
        self.alarm_mode_absolute.toggled.connect(update)
        self.alarm_mode_offset.toggled.connect(update)
        for check in self.offset_checks.values():
            check.toggled.connect(update)
        self.alarm_repeat_combo.currentIndexChanged.connect(update)
        self.alarm_time_picker.timeChanged.connect(update)
        self.period_start.dateChanged.connect(update)
        self.period_end.dateChanged.connect(update)
        self.date_edit.dateChanged.connect(update)
        self.start_picker.timeChanged.connect(update)
        self._update_repeat_alarm_summary()
        return group

    def _repeat_summary_text(self) -> str:
        rule = self._build_rule()
        if rule is None:
            return "반복 없음"
        freq = rule["freq"]
        interval = int(rule.get("interval") or 1)
        chosen = self._chosen_date()
        if freq == "daily":
            text = "매일 반복" if interval == 1 else f"{interval}일마다 반복"
        elif freq == "weekdays":
            text = ("평일마다 반복" if interval == 1
                    else f"{interval}주마다 평일 반복")
        elif freq == "weekly":
            days = "·".join(
                f"{WEEKDAY_LABELS[i]}요일"
                for i in sorted(rule.get("weekdays") or []))
            if interval == 1:
                text = f"매주 {days} 반복"
            elif interval == 2:
                text = f"격주 {days} 반복"
            else:
                text = f"{interval}주마다 {days} 반복"
        elif freq == "monthly":
            prefix = "매월" if interval == 1 else f"{interval}개월마다"
            if rule.get("monthly_mode") == "nth":
                nth_label = {1: "첫째", 2: "둘째", 3: "셋째", 4: "넷째",
                             5: "다섯째", -1: "마지막"}.get(
                                 int(rule.get("nth", 1)), "첫째")
                weekday = WEEKDAY_LABELS[int(rule.get("weekday", 0))]
                text = f"{prefix} {nth_label} {weekday}요일 반복"
            else:
                text = f"{prefix} {chosen.day}일 반복"
        elif freq == "yearly":
            prefix = "매년" if interval == 1 else f"{interval}년마다"
            text = f"{prefix} {chosen.month}월 {chosen.day}일 반복"
        else:
            text = "반복"
        if rule.get("end_type") == "until" and rule.get("until"):
            until = date.fromisoformat(rule["until"])
            text += f" ({until.year}년 {until.month}월 {until.day}일까지)"
        elif rule.get("end_type") == "count" and rule.get("count"):
            text += f" ({rule['count']}회)"
        return text

    def _alarm_summary_text(self) -> str:
        if not self.alarm_check.isChecked():
            return "알람 없음"
        if self.alarm_mode_offset.isChecked():
            labels = [label for label, minutes in OFFSET_CHOICES
                      if self.offset_checks[minutes].isChecked()]
            if not labels:
                return "알람 시간 선택 필요"
            return f"시작 {'·'.join(labels)} 알람"
        when = format_clock(self.alarm_time_picker.time_value())
        repeat_type = self.alarm_repeat_combo.currentData()
        if repeat_type == "daily":
            return f"매일 {when} 알람"
        if repeat_type == "period":
            return f"기간 동안 매일 {when} 알람"
        return f"{when} 한 번 알람"

    def _update_repeat_alarm_summary(self, *_args) -> None:
        # 반복 영역이 알람 영역보다 먼저 만들어지므로, 알람
        # 위젯이 아직 없을 때는 요약을 건너뛴다.
        if not hasattr(self, "repeat_alarm_summary") \
                or not hasattr(self, "alarm_check"):
            return
        self.repeat_alarm_summary.setText(
            f"🔁 {self._repeat_summary_text()}"
            f"  ·  ⏰ {self._alarm_summary_text()}")

    def _default_alarm_offset(self) -> int:
        """설정의 새 일정 기본 알람 시점 (분, 기본 정시=0)."""
        value = self._opt("default_alarm_offset", 0)
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = 0
        return value if value in dict(
            (minutes, label) for label, minutes in OFFSET_CHOICES) else 0

    def _build_repeat_section(self, chosen: date) -> QWidget:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel("<b>🔁 반복</b>")
        layout.addWidget(heading)

        # 반복 사용 여부 체크란 (라디오). 기본은 '반복 없음'이며,
        # 새 일정에서 고른 선택은 저장되어 다음 새 일정에도 유지된다.
        radio_row = QHBoxLayout()
        self.repeat_none_radio = QRadioButton("반복 없음")
        self.repeat_on_radio = QRadioButton("반복")
        self.repeat_none_radio.setChecked(True)
        self._repeat_radio_group = QButtonGroup(self)
        self._repeat_radio_group.addButton(self.repeat_none_radio)
        self._repeat_radio_group.addButton(self.repeat_on_radio)
        radio_row.addWidget(self.repeat_none_radio)
        radio_row.addWidget(self.repeat_on_radio)
        radio_row.addStretch(1)
        layout.addLayout(radio_row)

        preset_row = QHBoxLayout()
        self.repeat_preset = QComboBox()
        for label, key in REPEAT_PRESETS:
            if key != "none":
                self.repeat_preset.addItem(label, key)
        preset_row.addWidget(self.repeat_preset)
        preset_row.addStretch(1)
        self.repeat_preset_row = QWidget()
        self.repeat_preset_row.setLayout(preset_row)
        layout.addWidget(self.repeat_preset_row)

        self.repeat_detail = QWidget()
        detail = QFormLayout(self.repeat_detail)
        self.repeat_detail_form = detail
        detail.setContentsMargins(0, 4, 0, 0)

        self.freq_combo = QComboBox()
        for label, key in FREQ_LABELS:
            self.freq_combo.addItem(label, key)
        freq_row = QHBoxLayout()
        freq_row.addWidget(self.freq_combo)
        freq_row.addWidget(QLabel("간격"))
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(1, 99)
        self.interval_spin.setValue(1)
        self.interval_suffix = QLabel("일마다")
        freq_row.addWidget(self.interval_spin)
        freq_row.addWidget(self.interval_suffix)
        freq_row.addStretch(1)
        detail.addRow("주기", freq_row)

        weekday_row = QHBoxLayout()
        self.weekday_checks = []
        for i, name in enumerate(WEEKDAY_LABELS):
            check = QCheckBox(name)
            self.weekday_checks.append(check)
            weekday_row.addWidget(check)
        weekday_row.addStretch(1)
        self.weekday_row_widget = QWidget()
        self.weekday_row_widget.setLayout(weekday_row)
        detail.addRow("요일", self.weekday_row_widget)

        monthly_row = QHBoxLayout()
        self.monthly_mode = QComboBox()
        self.monthly_mode.addItem("날짜 기준 (예: 매월 15일)", "date")
        self.monthly_mode.addItem("몇째 주 요일 (예: 둘째 화요일)", "nth")
        monthly_row.addWidget(self.monthly_mode)
        self.nth_combo = QComboBox()
        for label, value in [("첫째", 1), ("둘째", 2), ("셋째", 3),
                             ("넷째", 4), ("다섯째", 5), ("마지막", -1)]:
            self.nth_combo.addItem(label, value)
        monthly_row.addWidget(self.nth_combo)
        self.monthly_weekday = QComboBox()
        for i, name in enumerate(WEEKDAY_LABELS):
            self.monthly_weekday.addItem(f"{name}요일", i)
        monthly_row.addWidget(self.monthly_weekday)
        monthly_row.addStretch(1)
        self.monthly_row_widget = QWidget()
        self.monthly_row_widget.setLayout(monthly_row)
        detail.addRow("매월 방식", self.monthly_row_widget)

        end_row = QHBoxLayout()
        self.end_type = QComboBox()
        self.end_type.addItem("계속 반복", "never")
        self.end_type.addItem("날짜까지", "until")
        self.end_type.addItem("횟수까지", "count")
        end_row.addWidget(self.end_type)
        self.repeat_until_edit = QDateEdit()
        self.repeat_until_edit.setCalendarPopup(True)
        self.repeat_until_edit.setDisplayFormat("yyyy-MM-dd")
        until = chosen + timedelta(days=90)
        self.repeat_until_edit.setDate(
            QDate(until.year, until.month, until.day))
        end_row.addWidget(self.repeat_until_edit)
        self.repeat_count_spin = QSpinBox()
        self.repeat_count_spin.setRange(1, 9999)
        self.repeat_count_spin.setValue(10)
        self.repeat_count_spin.setSuffix("회")
        end_row.addWidget(self.repeat_count_spin)
        end_row.addStretch(1)
        detail.addRow("종료", end_row)

        layout.addWidget(self.repeat_detail)

        self.repeat_on_radio.toggled.connect(
            self._on_repeat_toggled)
        self.repeat_preset.currentIndexChanged.connect(
            self._on_preset_changed)
        self.freq_combo.currentIndexChanged.connect(
            self._sync_repeat_detail)
        self.monthly_mode.currentIndexChanged.connect(
            self._sync_repeat_detail)
        self.end_type.currentIndexChanged.connect(
            self._sync_repeat_detail)

        layout.addStretch(1)
        self._load_repeat(chosen)
        return section

    def _load_repeat(self, chosen: date) -> None:
        event = self.event
        rule = None
        if event is not None:
            if event.repeat_rule:
                rule = event.repeat_rule
            elif event.repeat_type in ("weekly", "monthly", "yearly"):
                rule = {"freq": event.repeat_type, "interval": 1,
                        "weekdays": [event.date.weekday()],
                        "monthly_mode": "date",
                        "end_type": "until" if event.repeat_until
                        else "never",
                        "until": event.repeat_until.isoformat()
                        if event.repeat_until else None,
                        "count": None}
        if rule:
            # 기존 반복 일정: 실제 반복 상태를 표시한다.
            self._set_preset("custom")
            self._apply_rule_to_detail(rule, chosen)
        elif event is None:
            # 새 일정: 저장된 반복 선택을 따른다. 저장된 선택이
            # 없으면 기본은 '반복 없음'이다.
            if self._opt("repeat_enabled", False):
                saved_rule = self._saved_repeat_rule()
                if saved_rule:
                    self._set_preset("custom")
                    self._apply_rule_to_detail(saved_rule, chosen)
                else:
                    default = self._opt("default_repeat", "daily")
                    if default not in dict(REPEAT_PRESETS).values() \
                            or default == "none":
                        default = "daily"
                    self._set_preset(default)
                    self._on_preset_changed()
            else:
                self._set_preset("none")
                self._on_preset_changed()
        else:
            self._set_preset("none")
            self._on_preset_changed()

    def _saved_repeat_rule(self) -> Optional[dict]:
        """저장된 반복 상세 설정 (없거나 깨졌으면 None)."""
        raw = self._opt("default_repeat_rule", "")
        if not raw:
            return None
        try:
            rule = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return rule if isinstance(rule, dict) and rule.get("freq") \
            else None

    def _persist_repeat_choice(self) -> None:
        """새 일정에서 고른 반복 선택을 다음 새 일정용으로 저장한다."""
        if self.settings is None or self.event is not None:
            return
        enabled = self.repeat_on_radio.isChecked()
        self.settings.setValue("repeat_enabled", enabled)
        if enabled:
            self.settings.setValue(
                "default_repeat", self.repeat_preset.currentData())
            rule = self._build_rule()
            if rule:
                self.settings.setValue(
                    "default_repeat_rule",
                    json.dumps(rule, ensure_ascii=False))
        else:
            self.settings.setValue("default_repeat", "none")
        self.settings.sync()

    def _set_preset(self, key: str) -> None:
        self._programmatic = True
        if key == "none":
            self.repeat_none_radio.setChecked(True)
        else:
            self.repeat_on_radio.setChecked(True)
            for i in range(self.repeat_preset.count()):
                if self.repeat_preset.itemData(i) == key:
                    self.repeat_preset.setCurrentIndex(i)
                    break
        self._programmatic = False
        self._sync_repeat_visibility()

    def _preset_key(self) -> str:
        if not self.repeat_on_radio.isChecked():
            return "none"
        return self.repeat_preset.currentData()

    def _sync_repeat_visibility(self) -> None:
        enabled = self.repeat_on_radio.isChecked()
        self.repeat_preset_row.setVisible(enabled)
        self.repeat_detail.setVisible(enabled)

    def _on_repeat_toggled(self, checked: bool) -> None:
        self._sync_repeat_visibility()
        if checked and not self._programmatic:
            # 반복을 다시 켜면 마지막 반복 설정을 되살린다.
            saved_rule = self._saved_repeat_rule() \
                if self.event is None else None
            if saved_rule:
                self._set_preset("custom")
                self._apply_rule_to_detail(
                    saved_rule, self._chosen_date())
            else:
                self._on_preset_changed()
        self._update_repeat_alarm_summary()

    def _on_preset_changed(self, *_args) -> None:
        key = self._preset_key()
        chosen = self._chosen_date()
        if key == "none":
            self._sync_repeat_visibility()
            return
        self._sync_repeat_visibility()
        if key == "custom" or self._programmatic:
            self._sync_repeat_detail()
            return
        # 프리셋을 상세 컨트롤에 반영
        freq = {"daily": "daily", "weekdays": "weekdays",
                "weekly": "weekly", "biweekly": "weekly",
                "monthly": "monthly", "yearly": "yearly"}[key]
        self._set_combo_data(self.freq_combo, freq)
        self.interval_spin.setValue(2 if key == "biweekly" else 1)
        for i, check in enumerate(self.weekday_checks):
            check.setChecked(i == chosen.weekday())
        self._set_combo_data(self.monthly_mode, "date")
        self._sync_repeat_detail()

    def _apply_rule_to_detail(self, rule: dict, chosen: date) -> None:
        self._sync_repeat_visibility()
        self._set_combo_data(self.freq_combo, rule.get("freq", "daily"))
        self.interval_spin.setValue(int(rule.get("interval") or 1))
        weekdays = rule.get("weekdays") or [chosen.weekday()]
        for i, check in enumerate(self.weekday_checks):
            check.setChecked(i in weekdays)
        self._set_combo_data(self.monthly_mode,
                             rule.get("monthly_mode", "date"))
        self._set_combo_data(self.nth_combo, int(rule.get("nth", 1)))
        self._set_combo_data(self.monthly_weekday,
                             int(rule.get("weekday", chosen.weekday())))
        self._set_combo_data(self.end_type, rule.get("end_type", "never"))
        if rule.get("until"):
            until = date.fromisoformat(rule["until"])
            self.repeat_until_edit.setDate(
                QDate(until.year, until.month, until.day))
        if rule.get("count"):
            self.repeat_count_spin.setValue(int(rule["count"]))
        self._sync_repeat_detail()

    @staticmethod
    def _set_combo_data(combo: QComboBox, value) -> None:
        for i in range(combo.count()):
            if combo.itemData(i) == value:
                combo.setCurrentIndex(i)
                return

    def _sync_repeat_detail(self, *_args) -> None:
        freq = self.freq_combo.currentData()
        suffix = {"daily": "일마다", "weekdays": "주마다",
                  "weekly": "주마다", "monthly": "개월마다",
                  "yearly": "년마다"}.get(freq, "")
        self.interval_suffix.setText(suffix)
        # 해당 없는 행은 라벨까지 숨겨 한눈에 보이게 한다.
        form = getattr(self, "repeat_detail_form", None)
        for widget, visible in (
                (self.weekday_row_widget, freq == "weekly"),
                (self.monthly_row_widget, freq == "monthly")):
            widget.setVisible(visible)
            if form is not None and hasattr(form, "setRowVisible"):
                form.setRowVisible(widget, visible)
        nth_mode = self.monthly_mode.currentData() == "nth"
        self.nth_combo.setEnabled(nth_mode)
        self.monthly_weekday.setEnabled(nth_mode)
        end = self.end_type.currentData()
        self.repeat_until_edit.setVisible(end == "until")
        self.repeat_count_spin.setVisible(end == "count")

    def _build_rule(self) -> Optional[dict]:
        if self._preset_key() == "none":
            return None
        freq = self.freq_combo.currentData()
        rule = {
            "freq": freq,
            "interval": self.interval_spin.value(),
            "weekdays": [i for i, c in enumerate(self.weekday_checks)
                         if c.isChecked()],
            "monthly_mode": self.monthly_mode.currentData(),
            "nth": self.nth_combo.currentData(),
            "weekday": self.monthly_weekday.currentData(),
            "end_type": self.end_type.currentData(),
            "until": None,
            "count": None,
        }
        if freq == "weekly" and not rule["weekdays"]:
            rule["weekdays"] = [self._chosen_date().weekday()]
        if rule["end_type"] == "until":
            qd = self.repeat_until_edit.date()
            rule["until"] = date(qd.year(), qd.month(), qd.day()).isoformat()
        elif rule["end_type"] == "count":
            rule["count"] = self.repeat_count_spin.value()
        return rule

    def _chosen_date(self) -> date:
        qd = self.date_edit.date()
        return date(qd.year(), qd.month(), qd.day())

    # -- 알람 UI --------------------------------------------------------------

    def _build_alarm_section(self, chosen: date) -> QWidget:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("<b>⏰ 알람</b>"))

        self.alarm_check = QCheckBox("알람 사용")
        layout.addWidget(self.alarm_check)

        mode_row = QHBoxLayout()
        self.alarm_mode_offset = QRadioButton("일정 시작 기준")
        self.alarm_mode_absolute = QRadioButton("지정 시각")
        # 기본은 일정 시작 기준(정시)이다.
        self.alarm_mode_offset.setChecked(True)
        mode_row.addWidget(self.alarm_mode_offset)
        mode_row.addWidget(self.alarm_mode_absolute)
        mode_row.addStretch(1)
        layout.addLayout(mode_row)

        # 지정 시각 모드
        self.absolute_widget = QWidget()
        abs_form = QFormLayout(self.absolute_widget)
        abs_form.setContentsMargins(0, 0, 0, 0)
        self.alarm_time_picker = TimePicker(
            default_start_time(), hour_format=self._hour_format)
        self.alarm_time_picker.timeChanged.connect(
            lambda _t: setattr(self, "_alarm_touched", True)
            if not self._programmatic else None)
        abs_form.addRow("알람 시각", self.alarm_time_picker)

        self.alarm_repeat_combo = QComboBox()
        for label, key in ALARM_REPEAT_LABELS:
            self.alarm_repeat_combo.addItem(label, key)
        self._set_combo_data(self.alarm_repeat_combo, "daily")  # 매일 기본
        abs_form.addRow("반복", self.alarm_repeat_combo)

        period_row = QHBoxLayout()
        self.period_start = QDateEdit()
        self.period_end = QDateEdit()
        for edit in (self.period_start, self.period_end):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("yyyy-MM-dd")
            edit.setDate(QDate(chosen.year, chosen.month, chosen.day))
            period_row.addWidget(edit)
        period_row.insertWidget(1, QLabel("~"))
        abs_form.addRow("기간", period_row)
        layout.addWidget(self.absolute_widget)

        # 시작 전 오프셋 모드
        self.offset_widget = QWidget()
        offset_layout = QGridLayout(self.offset_widget)
        offset_layout.setContentsMargins(0, 0, 0, 0)
        self.offset_checks: dict[int, QCheckBox] = {}
        for i, (label, minutes) in enumerate(OFFSET_CHOICES):
            check = QCheckBox(label)
            self.offset_checks[minutes] = check
            offset_layout.addWidget(check, i // 3, i % 3)
        layout.addWidget(self.offset_widget)

        layout.addStretch(1)
        self.alarm_check.toggled.connect(self._sync_alarm_enabled)
        self.alarm_mode_absolute.toggled.connect(
            self._sync_alarm_enabled)
        self.alarm_mode_offset.toggled.connect(
            self._sync_alarm_enabled)
        self.alarm_repeat_combo.currentIndexChanged.connect(
            self._sync_alarm_enabled)
        self._load_alarm()
        self._sync_alarm_enabled()
        return section

    def _sync_alarm_enabled(self, *_args) -> None:
        enabled = self.alarm_check.isChecked()
        absolute = self.alarm_mode_absolute.isChecked()
        self.alarm_mode_absolute.setEnabled(enabled)
        self.alarm_mode_offset.setEnabled(enabled)
        self.absolute_widget.setVisible(absolute)
        self.offset_widget.setVisible(not absolute)
        self.absolute_widget.setEnabled(enabled)
        self.offset_widget.setEnabled(enabled)
        is_period = self.alarm_repeat_combo.currentData() == "period"
        self.period_start.setEnabled(enabled and is_period)
        self.period_end.setEnabled(enabled and is_period)
        self._update_repeat_alarm_summary()

    def _load_alarm(self) -> None:
        if self.event is None:
            # 새 일정: 알람 기본 켜짐 + 시작 기준 정시가 기본.
            # 사용 여부와 시점은 설정에서 바꿀 수 있다.
            self.alarm_check.setChecked(
                self._opt("alarm_default_on", True))
            self.alarm_mode_offset.setChecked(True)
            default_offset = self._default_alarm_offset()
            for minutes, check in self.offset_checks.items():
                check.setChecked(minutes == default_offset)
            return
        alarms = self.store.get_alarms(self.event.id)
        if not alarms:
            self.alarm_check.setChecked(False)
            return
        self.alarm_check.setChecked(any(a.enabled for a in alarms))
        offsets = [a for a in alarms if a.offset_minutes is not None]
        absolutes = [a for a in alarms if a.offset_minutes is None]
        if offsets:
            self.alarm_mode_offset.setChecked(True)
            for alarm in offsets:
                check = self.offset_checks.get(alarm.offset_minutes)
                if check is not None:
                    check.setChecked(True)
        if absolutes:
            alarm = absolutes[0]
            self._programmatic = True
            self.alarm_time_picker.set_time(alarm.alarm_time)
            self._programmatic = False
            self._set_combo_data(self.alarm_repeat_combo,
                                 alarm.repeat_type)
            if alarm.start_date:
                self.period_start.setDate(QDate(
                    alarm.start_date.year, alarm.start_date.month,
                    alarm.start_date.day))
            if alarm.end_date:
                self.period_end.setDate(QDate(
                    alarm.end_date.year, alarm.end_date.month,
                    alarm.end_date.day))
            if not offsets:
                self.alarm_mode_absolute.setChecked(True)

    def _build_alarms(self, day: date) -> Optional[list[Alarm]]:
        """UI에서 알람 목록을 만든다. 오류면 None (경고 표시됨)."""
        if not self.alarm_check.isChecked():
            return []
        event_id = self.event.id if self.event else 0
        if self.alarm_mode_offset.isChecked():
            chosen = [m for m, c in self.offset_checks.items()
                      if c.isChecked()]
            if not chosen:
                QMessageBox.warning(
                    self, "알람 확인",
                    "시작 전 알림 시간을 하나 이상 선택하세요.")
                return None
            return [
                Alarm(id=None, event_id=event_id,
                      alarm_time=self.start_picker.time_value(),
                      repeat_type="once", start_date=day, end_date=day,
                      enabled=True, offset_minutes=minutes)
                for minutes in sorted(chosen, reverse=True)
            ]
        repeat_type = self.alarm_repeat_combo.currentData()
        alarm_time = self.alarm_time_picker.time_value()
        if repeat_type == "period":
            ps = self.period_start.date()
            pe = self.period_end.date()
            start_date = date(ps.year(), ps.month(), ps.day())
            end_date = date(pe.year(), pe.month(), pe.day())
            if end_date < start_date:
                QMessageBox.warning(
                    self, "기간 확인", "종료일이 시작일보다 빠릅니다.")
                return None
        elif repeat_type == "daily":
            start_date, end_date = day, None
        else:
            start_date, end_date = day, day
        return [Alarm(id=None, event_id=event_id, alarm_time=alarm_time,
                      repeat_type=repeat_type, start_date=start_date,
                      end_date=end_date, enabled=True)]

    # -- 제목 스마트 인식 -------------------------------------------------------

    # -- 분류 -----------------------------------------------------------------

    def _refresh_category_checks(self, checked_name: str = "") -> None:
        """분류 체크박스를 저장소의 분류 목록으로 다시 그린다."""
        while self.category_grid.count():
            item = self.category_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._category_checks = {}
        was_programmatic = self._programmatic
        self._programmatic = True
        try:
            categories = self.store.list_categories()
            for i, cat in enumerate(categories):
                check = QCheckBox(cat.name)
                check.setToolTip(f"{cat.name} · 색 {cat.color}")
                pixmap = QPixmap(14, 14)
                pixmap.fill(QColor(cat.color or "#dbeafe"))
                check.setIcon(QIcon(pixmap))
                check.setChecked(bool(checked_name)
                                 and cat.name == checked_name)
                check.toggled.connect(
                    lambda checked, name=cat.name:
                    self._on_category_toggled(name, checked))
                self.category_grid.addWidget(check, i // 4, i % 4)
                self._category_checks[cat.name] = check
            self.category_grid_widget.setVisible(bool(categories))
        finally:
            self._programmatic = was_programmatic

    def _selected_category(self) -> str:
        for name, check in getattr(self, "_category_checks", {}).items():
            if check.isChecked():
                return name
        return ""

    def _on_category_toggled(self, name: str, checked: bool) -> None:
        """분류는 하나만 체크된다. 고른 분류의 색을 일정 색으로 연동한다."""
        if self._programmatic or not checked:
            return
        was_programmatic = self._programmatic
        self._programmatic = True
        try:
            for other_name, check in self._category_checks.items():
                if other_name != name:
                    check.setChecked(False)
            color = self.store.category_colors().get(name, "")
            if color:
                self._set_color(color, f"분류 색 ({name})")
        finally:
            self._programmatic = was_programmatic
        # 분류를 고르면 분류 색이 일정 색이 된다. 그 뒤에 색을 직접
        # 바꾸면 일정별 색이 우선한다.
        self._color_touched = False

    def _open_category_manager(self) -> None:
        from extra_dialogs import CategoryManagerDialog
        current_id = None
        current = self._selected_category()
        if current:
            cat = self.store.get_category_by_name(current)
            current_id = cat.id if cat else None
        dialog = CategoryManagerDialog(self.store, parent=self)
        dialog.exec()
        name = ""
        if current_id is not None:
            still = self.store.get_category(current_id)
            name = still.name if still else ""
        self._refresh_category_checks(name)

    def _set_color(self, hex_value: str, label: str = "") -> None:
        index = -1
        for i in range(self.color_combo.count()):
            if self.color_combo.itemData(i) == hex_value:
                index = i
                break
        if index < 0 and hex_value:
            # 팔레트에 없는 색(분류 색 등)은 항목으로 추가한다.
            self.color_combo.addItem(label or f"색 {hex_value}", hex_value)
            index = self.color_combo.count() - 1
        if index >= 0:
            was_programmatic = self._programmatic
            self._programmatic = True
            self.color_combo.setCurrentIndex(index)
            self._programmatic = was_programmatic

    def _on_start_changed(self, qtime) -> None:
        if not self._programmatic:
            self._start_touched = True
        # 시작 시간을 정하거나 바꾸면 끝나는 시간도 시작 시간과 같게 맞춘다.
        # 사용자가 나중에 끝나는 시간을 따로 고치면 그 값은 그대로 둔다
        # (시작 시간을 다시 바꾸면 다시 같게 맞춘다).
        if not self.all_day_check.isChecked() \
                and self.end_picker.time() != qtime:
            was_programmatic = self._programmatic
            self._programmatic = True
            self.end_picker.set_time(qtime)
            self._programmatic = was_programmatic

    def _apply_title_smart(self) -> None:
        # 제목 입력칸이 없으므로 메모 첫 줄을 제목 삼아 시간·키워드를 인식한다.
        title = title_from_memo(self.memo_edit.toPlainText())
        if not title:
            return
        # 제목 속 시간 -> 일정 시간·알람 자동 설정
        if self._opt("opt_title_time", True):
            detected = detect_title_time(title)
            if detected is not None:
                if not self._start_touched and not self.all_day_check.isChecked():
                    self._programmatic = True
                    self.start_picker.set_time(detected)
                    self.end_picker.set_time(detected)
                    self._programmatic = False
                if not self._alarm_touched:
                    # 알람은 일정 시작 기준(기본 정시)으로 맞춘다.
                    self.alarm_check.setChecked(True)
                    self.alarm_mode_offset.setChecked(True)
                    default_offset = self._default_alarm_offset()
                    for minutes, check in self.offset_checks.items():
                        check.setChecked(minutes == default_offset)
                    self._sync_alarm_enabled()
        # 회의 등 키워드 -> 정시/10분/30분/1시간 전 알람
        if self._opt("opt_meeting_alarm", True) and not self._alarm_touched:
            keywords = self._meeting_keywords()
            if has_keyword(title, keywords):
                self.alarm_check.setChecked(True)
                self.alarm_mode_offset.setChecked(True)
                for minutes, check in self.offset_checks.items():
                    check.setChecked(minutes in MEETING_OFFSETS)
                self._sync_alarm_enabled()

    def _meeting_keywords(self) -> list[str]:
        raw = self._opt("meeting_keywords", "")
        if raw:
            words = [w.strip() for w in raw.replace("\n", ",").split(",")
                     if w.strip()]
            if words:
                return words
        return DEFAULT_MEETING_KEYWORDS

    # -- 드래그&드롭 / 붙여넣기 -------------------------------------------------

    def _local_drop_paths(self, event):
        """드롭 데이터에서 로컬 파일/폴더 경로를 나눈다(확장자 제한 없음)."""
        mime = event.mimeData() if hasattr(event, "mimeData") else None
        files, folders = [], []
        if mime is None or not mime.hasUrls():
            return files, folders
        for url in mime.urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.is_dir():
                folders.append(path)
            elif path.is_file():
                files.append(path)
        return files, folders

    def _set_attachment_highlight(self, active: bool) -> None:
        self._attachment_drag_active = active
        if active:
            self.attachment_list.setStyleSheet(
                "QListWidget { border: 2px dashed #2563eb; "
                "background: rgba(37, 99, 235, 0.08); }")
        else:
            self.attachment_list.setStyleSheet("")

    def _accept_file_drag(self, event) -> bool:
        files, folders = self._local_drop_paths(event)
        if not files and not folders:
            return False
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self._set_attachment_highlight(True)
        return True

    def dragEnterEvent(self, event):  # noqa: N802
        if not self._accept_file_drag(event):
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802
        # DragMove를 받아들이지 않으면 목록 위에서 금지 커서가 되고
        # Drop 이벤트 자체가 오지 않는다.
        if not self._accept_file_drag(event):
            event.ignore()

    def dragLeaveEvent(self, event):  # noqa: N802
        self._set_attachment_highlight(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):  # noqa: N802
        self._set_attachment_highlight(False)
        self._handle_drop(event)

    def _handle_drop(self, event) -> bool:
        self._set_attachment_highlight(False)
        files, folders = self._local_drop_paths(event)
        for path in files:
            self._append_pending_item(PendingAttachment(
                path, path.name,
                path.suffix.lower() in IMAGE_EXTENSIONS))
        if folders:
            names = ", ".join(path.name for path in folders[:3])
            if len(folders) > 3:
                names += f" 외 {len(folders) - 3}개"
            box = QMessageBox(
                QMessageBox.Icon.Information, "폴더는 첨부할 수 없음",
                f"폴더는 첨부되지 않았습니다: {names}\n"
                "폴더 안의 파일을 직접 끌어다 놓아 주세요.",
                QMessageBox.StandardButton.Ok, self)
            box.setModal(False)
            box.show()
            self._folder_drop_notice = box
        if files or folders:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        return bool(files)

    def eventFilter(self, watched, event):  # noqa: N802
        from PyQt6.QtCore import QEvent
        # 첨부 목록/뷰포트와 메모 영역 모두 같은 방식으로 받는다.
        # 특히 DragMove를 여기서 받아야 QListWidget/QTextEdit 기본
        # 처리가 드롭을 거부하거나 메모에 경로를 삽입하지 않는다.
        if event.type() in (QEvent.Type.DragEnter,
                            QEvent.Type.DragMove):
            if self._accept_file_drag(event):
                return True
            if watched in (self.attachment_list,
                           self.attachment_list.viewport()):
                event.ignore()
                return True
            # 텍스트 드래그는 메모/제목 기본 동작을 그대로 둔다.
        if event.type() == QEvent.Type.DragLeave:
            if self._attachment_drag_active:
                self._set_attachment_highlight(False)
                return True
        if event.type() == QEvent.Type.Drop:
            files, folders = self._local_drop_paths(event)
            if files or folders:
                self._handle_drop(event)
                return True
            if watched in (self.attachment_list,
                           self.attachment_list.viewport()):
                event.ignore()
                return True
        if watched is self.memo_edit and event.type() == QEvent.Type.FocusOut:
            self._apply_title_smart()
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

    def keyPressEvent(self, event):  # noqa: N802
        if event.matches(QKeySequence.StandardKey.Paste):
            if self._try_paste_image():
                return
        super().keyPressEvent(event)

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

    # -- 공유 -----------------------------------------------------------------

    def _current_event_dict(self) -> Optional[dict]:
        memo = self.memo_edit.toPlainText().strip()
        title = title_from_memo(memo)
        if not memo or not title:
            QMessageBox.warning(self, "내용 없음", "메모를 입력하세요.")
            return None
        day = self._chosen_date()
        all_day = self.all_day_check.isChecked()
        ev = Event(
            id=self.event.id if self.event else None,
            title=title, date=day,
            start_time=None if all_day else self.start_picker.time_value(),
            end_time=None if all_day else self.end_picker.time_value(),
            all_day=all_day,
            memo=memo,
            color=self.color_combo.currentData() or "",
            category=self._selected_category(),
            repeat_rule=self._build_rule(),
        )
        return event_to_dict(ev)

    def _share_attachments(self) -> list[dict]:
        result = []
        if self.event is not None:
            for att in self.store.list_attachments(self.event.id):
                if att.id in self.removed_attachment_ids:
                    continue
                result.append({
                    "filename": att.filename,
                    "path": str(self.store.attachment_path(att)),
                    "is_image": att.is_image,
                })
        for pending in self.pending_attachments:
            result.append({
                "filename": pending.display_name,
                "path": str(pending.source_path),
                "is_image": pending.is_image,
            })
        return result

    def _share_menu(self) -> None:
        from PyQt6.QtWidgets import QMenu
        menu = QMenu(self)
        html_action = menu.addAction("HTML 파일로 내보내기 (첨부 포함)")
        text_action = menu.addAction("텍스트 요약 복사")
        chosen = menu.exec(self.mapToGlobal(self.rect().center()))
        if chosen is html_action:
            self._share_html()
        elif chosen is text_action:
            self._share_text()

    def _share_html(self) -> None:
        data = self._current_event_dict()
        if data is None:
            return
        alarms = self._build_alarms(date.fromisoformat(data["date"]))
        if alarms is None:
            return
        html, warnings = build_share_html(
            data, self._share_attachments(), alarms)
        safe_title = "".join(
            c for c in data["title"] if c not in '\\/:*?"<>|').strip()
        default = f"{safe_title or '일정'}.html"
        path, _ = QFileDialog.getSaveFileName(
            self, "공유 HTML 저장", default, "HTML 파일 (*.html)")
        if not path:
            return
        Path(path).write_text(html, encoding="utf-8")
        message = (f"공유 파일을 만들었습니다.\n{path}\n"
                   "프로그램이 없는 사람도 브라우저로 열 수 있어요.")
        if warnings:
            message += "\n\n주의:\n" + "\n".join(warnings)
        QMessageBox.information(self, "공유 완료", message)

    def _share_text(self) -> None:
        data = self._current_event_dict()
        if data is None:
            return
        QApplication.clipboard().setText(build_share_text(data))
        QMessageBox.information(
            self, "복사 완료", "일정 요약을 클립보드에 복사했습니다.")

    # -- 저장 ----------------------------------------------------------------

    def _sync_time_enabled(self, all_day: bool) -> None:
        self.start_picker.setEnabled(not all_day)
        self.end_picker.setEnabled(not all_day)

    def _on_save(self) -> None:
        memo = self.memo_edit.toPlainText().strip()
        if not memo:
            QMessageBox.warning(self, "내용 없음", "메모를 입력하세요.")
            self.memo_edit.setFocus()
            return

        # 메모를 쓰고 포커스 이동 없이 바로 저장해도
        # 첫 줄 시간·키워드 자동 인식이 적용되게 한다.
        self._apply_title_smart()
        memo = self.memo_edit.toPlainText().strip()
        title = title_from_memo(memo)

        day = self._chosen_date()
        all_day = self.all_day_check.isChecked()
        start = None if all_day else self.start_picker.time_value()
        end = None if all_day else self.end_picker.time_value()
        if start and end and end < start:
            QMessageBox.warning(
                self, "시간 확인", "종료 시간이 시작 시간보다 빠릅니다.")
            return

        rule = self._build_rule()
        if rule and rule.get("end_type") == "until" and rule.get("until"):
            if date.fromisoformat(rule["until"]) < day:
                QMessageBox.warning(
                    self, "반복 종료일 확인",
                    "반복 종료일이 일정 날짜보다 빠릅니다.")
                return

        # 같은 시간대 일정 알림 (차단하지 않고 한 번 알린 뒤 허용)
        if self._opt("opt_conflict_warn", True):
            same_day = self.store.events_on(day)
            conflicts = find_conflicts(
                same_day, day, start, end,
                exclude_id=self.event.id if self.event else None)
            if conflicts:
                lines = "\n".join(
                    f"· {format_clock(c.start_time) if c.start_time else ''}"
                    f" {c.title}" for c in conflicts)
                answer = QMessageBox.question(
                    self, "같은 시간대 일정 알림",
                    f"이 시간에 이미 다른 일정이 있습니다.\n{lines}\n\n"
                    "같은 시간에 다른 일정도 추가할 수 있습니다. "
                    "그래도 저장할까요?")
                if answer != QMessageBox.StandardButton.Yes:
                    return

        alarms = self._build_alarms(day)
        if alarms is None:
            return

        self.result_event = Event(
            id=self.event.id if self.event else None,
            title=title,
            date=day,
            start_time=start,
            end_time=end,
            all_day=all_day,
            memo=memo,
            color=self.color_combo.currentData() or "",
            category=self._selected_category(),
            repeat_type="none",
            repeat_until=None,
            repeat_rule=rule,
        )
        self.result_alarms = alarms
        self.result_alarm = alarms[0] if alarms else None
        # 새 일정에서 고른 반복 선택은 다음 새 일정에도 유지한다.
        self._persist_repeat_choice()
        self.accept()
