"""설정·휴지통·검색 대화상자."""

from __future__ import annotations

from datetime import date, timedelta

from PyQt6.QtCore import QDate, Qt
from PyQt6.QtGui import QFont, QKeySequence
from PyQt6.QtWidgets import (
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
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

try:
    from PyQt6.QtWidgets import QKeySequenceEdit
except ImportError:  # pragma: no cover
    QKeySequenceEdit = None

from autostart import is_autostart_enabled
from db import Store


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    from theme import current as _theme
    label.setStyleSheet(
        f"color:{_theme().muted}; font-size:11px;")
    label.setWordWrap(True)
    return label


class SettingsDialog(QDialog):
    """폰트·단축키·표시·스마트 기능·데이터 옵션."""

    def __init__(self, settings, parent=None,
                 holiday_last_updated=None,
                 holiday_update_callback=None,
                 current_data_dir="",
                 backup_callback=None,
                 restore_callback=None,
                 full_backup_callback=None):
        super().__init__(parent)
        self.settings = settings
        self.holiday_update_callback = holiday_update_callback
        self.backup_callback = backup_callback
        self.restore_callback = restore_callback
        self.full_backup_callback = full_backup_callback
        self.setWindowTitle("설정")
        self.setMinimumSize(520, 560)

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(self._scroll(self._general_tab(holiday_last_updated)),
                    "일반")
        tabs.addTab(self._scroll(self._smart_tab()), "스마트 기능")
        tabs.addTab(self._scroll(self._data_tab(current_data_dir)),
                    "데이터·연동")
        layout.addWidget(tabs, stretch=1)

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

    @staticmethod
    def _scroll(widget: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setWidget(widget)
        return area

    def _check(self, label: str, key: str, default: bool) -> QCheckBox:
        check = QCheckBox(label)
        check.setChecked(self.settings.value(key, default, type=bool))
        check.setProperty("settings_key", key)
        return check

    # -- 일반 탭 -------------------------------------------------------------

    def _general_tab(self, holiday_last_updated) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)

        font_row = QHBoxLayout()
        self.font_slider = QSlider(Qt.Orientation.Horizontal)
        self.font_slider.setRange(8, 20)
        self.font_spin = QSpinBox()
        self.font_spin.setRange(8, 20)
        self.font_spin.setSuffix(" pt")
        current_pt = self.settings.value("font_pt", 10, type=int)
        self.font_slider.setValue(current_pt)
        self.font_spin.setValue(current_pt)
        self.font_slider.valueChanged.connect(self.font_spin.setValue)
        self.font_spin.valueChanged.connect(self.font_slider.setValue)
        self.font_spin.valueChanged.connect(self._update_preview)
        font_row.addWidget(self.font_slider, stretch=1)
        font_row.addWidget(self.font_spin)
        form.addRow("폰트 크기", font_row)

        self.preview = QLabel("미리보기: 12월 16일 회의 일정 메모")
        form.addRow("", self.preview)
        self._update_preview(current_pt)

        self.theme_combo = QComboBox()
        for label, key in [("시스템 설정 따르기", "system"),
                           ("라이트", "light"), ("다크", "dark")]:
            self.theme_combo.addItem(label, key)
        current_theme = self.settings.value(
            "theme_mode", "system", type=str)
        for i in range(self.theme_combo.count()):
            if self.theme_combo.itemData(i) == current_theme:
                self.theme_combo.setCurrentIndex(i)
        form.addRow("테마", self.theme_combo)

        self.hotkey_main_edit = self._make_hotkey_edit(
            self.settings.value("hotkey_main", "Ctrl+Alt+C", type=str))
        form.addRow("달력 열기 단축키", self.hotkey_main_edit)
        self.hotkey_mini_edit = self._make_hotkey_edit(
            self.settings.value("hotkey_mini", "Ctrl+Alt+M", type=str))
        form.addRow("미니 달력 단축키", self.hotkey_mini_edit)
        form.addRow("", _hint(
            "단축키 칸을 클릭하고 원하는 키 조합을 누르세요. "
            "비우면 단축키를 사용하지 않습니다."))

        self.tray_check = self._check(
            "창을 닫으면 트레이로 최소화", "minimize_to_tray", True)
        form.addRow("", self.tray_check)
        self.mini_top_check = self._check(
            "미니 달력 항상 위에 표시", "mini_always_top", True)
        form.addRow("", self.mini_top_check)
        self.mini_position_combo = QComboBox()
        for label, key in [("마우스 위치에 표시", "cursor"),
                           ("마지막 위치에 표시", "last")]:
            self.mini_position_combo.addItem(label, key)
        current_mini_pos = self.settings.value(
            "mini_position_mode", "cursor", type=str)
        for i in range(self.mini_position_combo.count()):
            if self.mini_position_combo.itemData(i) == current_mini_pos:
                self.mini_position_combo.setCurrentIndex(i)
        form.addRow("미니 달력 표시 위치", self.mini_position_combo)
        form.addRow("", _hint(
            "단축키로 미니 달력을 불러올 때 마우스 커서 위치에 "
            "띄울지, 마지막으로 둔 위치에 띄울지 정합니다."))
        self.snap_check = self._check(
            "메인 창을 모니터 가장자리에 붙이기 (스냅)",
            "opt_window_snap", True)
        form.addRow("", self.snap_check)
        form.addRow("", _hint(
            "메인 창을 모니터 벽 가까이 가져가면 벽에 붙습니다. "
            "창 위치는 저장되어 다음에 불러와도 그 자리에서 뜹니다."))

        self.autostart_check = QCheckBox(
            "윈도우 시작 시 자동 실행 (트레이로 시작)")
        self.autostart_check.setChecked(is_autostart_enabled())
        import sys
        if sys.platform != "win32":
            self.autostart_check.setEnabled(False)
            self.autostart_check.setToolTip(
                "윈도우에서만 사용할 수 있습니다.")
        form.addRow("", self.autostart_check)

        self.korean_ime_check = self._check(
            "입력칸 포커스 시 한글 입력 모드로 전환 (윈도우)",
            "opt_korean_ime", True)
        self.korean_ime_check.setToolTip(
            "일정 제목·메모·자연어 입력창에 포커스가 가면 "
            "IME를 한글 모드로 바꿉니다.")
        form.addRow("", self.korean_ime_check)

        # 표시 옵션
        form.addRow(QLabel("<b>달력 표시</b>"))
        self.show_count_check = self._check(
            "날짜별 일정 개수 표시", "opt_show_count", True)
        form.addRow("", self.show_count_check)
        self.weather_check = self._check(
            "날씨 표시 (Open-Meteo)", "opt_weather", True)
        form.addRow("", self.weather_check)
        self.weather_city_edit = QLineEdit(
            self.settings.value("weather_city", "대전", type=str))
        self.weather_city_edit.setPlaceholderText("도시 이름 (예: 대전, 서울)")
        form.addRow("날씨 도시", self.weather_city_edit)
        self.natural_check = self._check(
            "자연어 일정 입력창 표시", "opt_natural_input", True)
        form.addRow("", self.natural_check)

        # 새 일정 기본값
        form.addRow(QLabel("<b>새 일정 기본값</b>"))
        self.default_repeat_combo = QComboBox()
        for label, key in [("반복 없음", "none"), ("매일", "daily"),
                           ("평일만", "weekdays"), ("매주", "weekly"),
                           ("격주", "biweekly"), ("매월", "monthly"),
                           ("매년", "yearly")]:
            self.default_repeat_combo.addItem(label, key)
        # 반복 사용 여부가 저장돼 있으면 그 선택을 우선한다.
        # 저장된 선택이 없으면 기본은 '반복 없음'이다.
        if self.settings.contains("repeat_enabled"):
            current_repeat = (
                self.settings.value("default_repeat", "daily", type=str)
                if self.settings.value(
                    "repeat_enabled", False, type=bool) else "none")
        else:
            current_repeat = "none"
        for i in range(self.default_repeat_combo.count()):
            if self.default_repeat_combo.itemData(i) == current_repeat:
                self.default_repeat_combo.setCurrentIndex(i)
        form.addRow("기본 반복", self.default_repeat_combo)
        self.alarm_default_check = self._check(
            "알람 기본 켜짐", "alarm_default_on", True)
        form.addRow("", self.alarm_default_check)
        self.default_alarm_offset_combo = QComboBox()
        for label, minutes in [("시작 정시", 0), ("시작 10분 전", 10),
                               ("시작 30분 전", 30),
                               ("시작 1시간 전", 60),
                               ("시작 1일 전", 1440)]:
            self.default_alarm_offset_combo.addItem(label, minutes)
        current_offset = self.settings.value(
            "default_alarm_offset", 0, type=int)
        for i in range(self.default_alarm_offset_combo.count()):
            if (self.default_alarm_offset_combo.itemData(i)
                    == current_offset):
                self.default_alarm_offset_combo.setCurrentIndex(i)
        form.addRow("기본 알람 시점", self.default_alarm_offset_combo)
        self.hour_format_combo = QComboBox()
        self.hour_format_combo.addItem("24시간제", 24)
        self.hour_format_combo.addItem("12시간제 (오전/오후)", 12)
        current_format = self.settings.value(
            "hour_format", 24, type=int)
        for i in range(self.hour_format_combo.count()):
            if self.hour_format_combo.itemData(i) == current_format:
                self.hour_format_combo.setCurrentIndex(i)
        form.addRow("시간 표시", self.hour_format_combo)
        form.addRow("", _hint(
            "새 일정 시작 시간은 현재 시간 +10분, 알람은 위 시점이 "
            "기본입니다. 일정 추가 창의 반복·알람 영역에서 "
            "일정마다 바꿀 수 있습니다."))

        # 알람 표시 방식
        form.addRow(QLabel("<b>알람 표시 방식</b>"))
        self.alarm_display_combo = QComboBox()
        for label, key in [
                ("팝업창 (최상단, 닫을 때까지 유지)", "popup"),
                ("알림창 (오른쪽 아래, 몇 초 뒤 사라짐)", "toast")]:
            self.alarm_display_combo.addItem(label, key)
        current_display = self.settings.value(
            "alarm_display_mode", "popup", type=str)
        for i in range(self.alarm_display_combo.count()):
            if self.alarm_display_combo.itemData(i) == current_display:
                self.alarm_display_combo.setCurrentIndex(i)
        form.addRow("알람 표시", self.alarm_display_combo)
        self.alarm_toast_spin = QSpinBox()
        self.alarm_toast_spin.setRange(3, 60)
        self.alarm_toast_spin.setSuffix(" 초")
        self.alarm_toast_spin.setValue(self.settings.value(
            "alarm_toast_seconds", 10, type=int))
        form.addRow("알림창 지속 시간", self.alarm_toast_spin)
        form.addRow("", _hint(
            "팝업창은 어떤 창보다 위에 뜨고 확인하거나 미루기(5·10·"
            "30분 뒤)를 누르기 전까지 사라지지 않습니다. 알림창은 "
            "오른쪽 아래에 잠깐 떴다 사라지므로 놓칠 수 있습니다. "
            "미루기를 누르면 창이 닫히고 그 시간 뒤 다시 울립니다."))

        # 일정 우클릭 동작
        form.addRow(QLabel("<b>일정 우클릭</b>"))
        self.right_click_combo = QComboBox()
        for label, key in [("바로 수정 창 열기", "edit"),
                           ("메뉴 열기 (삭제·복제·공유 등)", "menu")]:
            self.right_click_combo.addItem(label, key)
        current_right_click = self.settings.value(
            "right_click_action", "edit", type=str)
        for i in range(self.right_click_combo.count()):
            if self.right_click_combo.itemData(i) == current_right_click:
                self.right_click_combo.setCurrentIndex(i)
        form.addRow("우클릭 동작", self.right_click_combo)
        form.addRow("", _hint(
            "달력 일정과 아래 일정 카드를 우클릭했을 때의 동작입니다. "
            "메뉴를 고르면 삭제·복제·공유 등을 고를 수 있습니다."))

        # 공휴일
        holiday_row = QHBoxLayout()
        self.holiday_status = QLabel()
        self.holiday_status.setWordWrap(True)
        self._set_holiday_status(holiday_last_updated)
        self.holiday_update_btn = QPushButton("공휴일 지금 업데이트")
        self.holiday_update_btn.setEnabled(
            self.holiday_update_callback is not None)
        self.holiday_update_btn.clicked.connect(
            self._request_holiday_update)
        holiday_row.addWidget(self.holiday_status, stretch=1)
        holiday_row.addWidget(self.holiday_update_btn)
        form.addRow("공휴일", holiday_row)
        form.addRow("", _hint(
            "올해·내년 대한민국 공휴일을 30일마다 자동으로 확인합니다. "
            "네트워크가 안 되면 내장·캐시 데이터를 그대로 씁니다."))
        return page

    # -- 스마트 탭 -------------------------------------------------------------

    def _smart_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)

        self.title_time_check = self._check(
            "제목 속 시간 자동 인식 (예: 09시 30분 회의)",
            "opt_title_time", True)
        form.addRow("", self.title_time_check)
        form.addRow("", _hint(
            "제목에 시간이 있으면 일정 시간과 알람 시각을 그 시각으로 "
            "자동 설정합니다. 직접 바꾼 시간은 덮어쓰지 않습니다."))

        self.meeting_check = self._check(
            "회의 등 키워드면 시작 전 알람 자동 추가",
            "opt_meeting_alarm", True)
        form.addRow("", self.meeting_check)
        form.addRow("", _hint(
            "키워드가 있으면 정시·10분 전·30분 전·1시간 전에 알립니다."))
        self.meeting_keywords_edit = QLineEdit(
            self.settings.value("meeting_keywords", "", type=str))
        self.meeting_keywords_edit.setPlaceholderText(
            "비우면 기본값 (회의, 미팅, 면담, 보고, 발표, 약속, 진료, 예약)")
        form.addRow("키워드", self.meeting_keywords_edit)
        form.addRow("", _hint("쉼표로 구분해 입력하세요."))

        self.conflict_check = self._check(
            "같은 시간대 일정이 있으면 저장 시 경고",
            "opt_conflict_warn", True)
        form.addRow("", self.conflict_check)
        return page

    # -- 데이터 탭 -------------------------------------------------------------

    def _data_tab(self, current_data_dir: str) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.addRow(QLabel("<b>데이터 폴더</b>"))
        form.addRow("", _hint(
            f"현재 사용 중: {current_data_dir}"))
        dir_row = QHBoxLayout()
        self.data_dir_edit = QLineEdit(
            self.settings.value("data_dir", "", type=str))
        self.data_dir_edit.setPlaceholderText(
            "비우면 기본 폴더 (%APPDATA%\\CalendarMemo)")
        browse_btn = QPushButton("찾아보기")
        browse_btn.clicked.connect(self._browse_data_dir)
        dir_row.addWidget(self.data_dir_edit, stretch=1)
        dir_row.addWidget(browse_btn)
        form.addRow("폴더", dir_row)
        form.addRow("", _hint(
            "OneDrive·Google Drive 동기화 폴더를 지정하면 다른 PC와 "
            "데이터를 공유할 수 있습니다. 변경은 프로그램 재시작 후 "
            "적용되며, 기존 데이터는 자동으로 옮겨지지 않으니 "
            "백업 zip을 풀어 옮기거나 폴더를 직접 복사하세요. "
            "여러 PC에서 동시에 켜 두면 DB가 깨질 수 있습니다."))
        form.addRow(QLabel("<b>백업·복원</b>"))
        backup_row = QHBoxLayout()
        self.backup_btn = QPushButton("데이터 백업 (zip)")
        self.backup_btn.setEnabled(self.backup_callback is not None)
        if self.backup_callback is not None:
            self.backup_btn.clicked.connect(
                lambda: self.backup_callback())
        backup_row.addWidget(self.backup_btn)
        self.restore_btn = QPushButton("백업에서 복원")
        self.restore_btn.setEnabled(self.restore_callback is not None)
        if self.restore_callback is not None:
            self.restore_btn.clicked.connect(
                lambda: self.restore_callback())
        backup_row.addWidget(self.restore_btn)
        form.addRow("", backup_row)
        self.full_backup_btn = QPushButton(
            "통째로 백업 (설치 exe 만들기)")
        self.full_backup_btn.setEnabled(
            self.full_backup_callback is not None)
        if self.full_backup_callback is not None:
            self.full_backup_btn.clicked.connect(
                lambda: self.full_backup_callback())
        form.addRow("", self.full_backup_btn)
        form.addRow("", _hint(
            "데이터 백업은 일정·첨부파일·설정·공휴일 캐시를 zip 하나로 "
            "저장합니다. 복원하면 현재 데이터는 자동 백업본으로 남고 "
            "프로그램이 다시 시작됩니다. 통째로 백업은 프로그램까지 "
            "설치 exe 하나로 묶어, 다른 컴퓨터에서 실행하면 자동 "
            "설치되면서 데이터까지 복원됩니다."))
        form.addRow(QLabel("<b>PC·모바일 연동</b>"))
        form.addRow("", _hint(
            "옵션 메뉴에서 ICS 파일 내보내기/가져오기를 할 수 있습니다. "
            "내보낸 .ics를 휴대폰 캘린더 앱(구글 캘린더 등)에서 열면 "
            "일정이 들어가고, 반대로 가져올 수도 있습니다. "
            "서버 실시간 동기화는 지원하지 않습니다. "
            "일정 공유 버튼으로는 첨부 포함 HTML 파일을 만들 수 있습니다."))
        return page

    def _browse_data_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "데이터 폴더 선택")
        if path:
            self.data_dir_edit.setText(path)

    # -- 공휴일 ----------------------------------------------------------------

    def _set_holiday_status(self, last_updated) -> None:
        if last_updated:
            text = f"마지막 업데이트: {last_updated:%Y-%m-%d %H:%M}"
        else:
            text = "마지막 업데이트: 아직 없음 (내장 데이터 사용 중)"
        self.holiday_status.setText(text)

    def _request_holiday_update(self) -> None:
        if self.holiday_update_callback is None:
            return
        self.holiday_update_btn.setEnabled(False)
        self.holiday_update_btn.setText("업데이트 중…")
        self.holiday_status.setText("공휴일 데이터를 가져오는 중입니다…")

        def done(success, message, last_updated):
            try:
                self._set_holiday_status(last_updated)
                if not success:
                    self.holiday_status.setText(
                        self.holiday_status.text() + f"\n{message}")
                self.holiday_update_btn.setText("공휴일 지금 업데이트")
                self.holiday_update_btn.setEnabled(True)
            except RuntimeError:
                pass

        self.holiday_update_callback(done)

    def _make_hotkey_edit(self, value: str):
        if QKeySequenceEdit is not None:
            edit = QKeySequenceEdit(QKeySequence(value))
            if hasattr(edit, "setClearButtonEnabled"):
                edit.setClearButtonEnabled(True)
            return edit
        return QLineEdit(value)

    @staticmethod
    def _hotkey_text(edit) -> str:
        if QKeySequenceEdit is not None and isinstance(
                edit, QKeySequenceEdit):
            return edit.keySequence().toString()
        return edit.text().strip()

    def _update_preview(self, pt: int) -> None:
        font = QFont()
        font.setPointSize(pt)
        self.preview.setFont(font)

    def _on_save(self) -> None:
        s = self.settings
        s.setValue("font_pt", self.font_spin.value())
        s.setValue("theme_mode", self.theme_combo.currentData())
        s.setValue("hotkey_main", self._hotkey_text(self.hotkey_main_edit))
        s.setValue("hotkey_mini", self._hotkey_text(self.hotkey_mini_edit))
        s.setValue("autostart", self.autostart_check.isChecked())
        for check in (self.tray_check, self.mini_top_check,
                      self.snap_check, self.korean_ime_check,
                      self.show_count_check, self.weather_check,
                      self.natural_check, self.alarm_default_check,
                      self.title_time_check, self.meeting_check,
                      self.conflict_check):
            s.setValue(check.property("settings_key"), check.isChecked())
        s.setValue("weather_city",
                   self.weather_city_edit.text().strip() or "대전")
        s.setValue("default_repeat",
                   self.default_repeat_combo.currentData())
        s.setValue("repeat_enabled",
                   self.default_repeat_combo.currentData() != "none")
        # 설정에서 고른 기본 반복이 저장된 상세 규칙보다 우선한다.
        s.remove("default_repeat_rule")
        s.setValue("default_alarm_offset",
                   self.default_alarm_offset_combo.currentData())
        s.setValue("hour_format",
                   self.hour_format_combo.currentData())
        s.setValue("right_click_action",
                   self.right_click_combo.currentData())
        s.setValue("mini_position_mode",
                   self.mini_position_combo.currentData())
        s.setValue("alarm_display_mode",
                   self.alarm_display_combo.currentData())
        s.setValue("alarm_toast_seconds",
                   self.alarm_toast_spin.value())
        s.setValue("meeting_keywords",
                   self.meeting_keywords_edit.text().strip())
        s.setValue("data_dir", self.data_dir_edit.text().strip())
        self.accept()


class TrashDialog(QDialog):
    """휴지통: 복원, 영구 삭제, 비우기 (자동 삭제 없음)."""

    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store = store
        self.changed = False
        self.setWindowTitle("휴지통")
        self.setMinimumSize(460, 380)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "삭제한 일정은 여기에 영원히 보관됩니다. "
            "비우기는 직접 누를 때만 일어납니다."))
        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, stretch=1)

        buttons = QHBoxLayout()
        restore_btn = QPushButton("복원")
        purge_btn = QPushButton("영구 삭제")
        empty_btn = QPushButton("휴지통 비우기")
        close_btn = QPushButton("닫기")
        restore_btn.clicked.connect(self._restore)
        purge_btn.clicked.connect(self._purge)
        empty_btn.clicked.connect(self._empty)
        close_btn.clicked.connect(self.accept)
        for btn in (restore_btn, purge_btn, empty_btn, close_btn):
            buttons.addWidget(btn)
        layout.addLayout(buttons)
        self._reload()

    def _reload(self) -> None:
        self.list_widget.clear()
        items = self.store.list_trash()
        if not items:
            item = QListWidgetItem("휴지통이 비어 있습니다.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list_widget.addItem(item)
            return
        for ev in items:
            deleted = (ev.deleted_at.strftime("%Y-%m-%d %H:%M")
                       if ev.deleted_at else "")
            item = QListWidgetItem(
                f"{ev.date.isoformat()}  {ev.title}   (삭제: {deleted})")
            item.setData(Qt.ItemDataRole.UserRole, ev.id)
            if ev.memo:
                item.setToolTip(ev.memo)
            self.list_widget.addItem(item)

    def _selected_id(self):
        item = self.list_widget.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _restore(self) -> None:
        event_id = self._selected_id()
        if event_id is None:
            return
        self.store.restore_event(event_id)
        self.changed = True
        self._reload()

    def _purge(self) -> None:
        event_id = self._selected_id()
        if event_id is None:
            return
        answer = QMessageBox.question(
            self, "영구 삭제",
            "이 일정을 영구 삭제할까요? 첨부파일도 함께 지워지며 "
            "되돌릴 수 없습니다.")
        if answer == QMessageBox.StandardButton.Yes:
            self.store.purge_event(event_id)
            self.changed = True
            self._reload()

    def _empty(self) -> None:
        if not self.store.list_trash():
            return
        answer = QMessageBox.question(
            self, "휴지통 비우기",
            "휴지통의 모든 일정을 영구 삭제할까요? 되돌릴 수 없습니다.")
        if answer == QMessageBox.StandardButton.Yes:
            self.store.empty_trash()
            self.changed = True
            self._reload()


class SearchDialog(QDialog):
    """제목·메모 검색. 결과를 고르면 chosen_event_id 에 담긴다."""

    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store = store
        self.chosen_event_id = None
        self.setWindowTitle("일정 검색")
        self.setMinimumSize(500, 420)

        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("제목이나 메모 내용으로 검색")
        self.query_edit.returnPressed.connect(self._search)
        search_btn = QPushButton("검색")
        search_btn.clicked.connect(self._search)
        row.addWidget(self.query_edit, stretch=1)
        row.addWidget(search_btn)
        layout.addLayout(row)

        self.trash_check = QCheckBox("휴지통 포함")
        self.trash_check.toggled.connect(lambda _v: self._search())
        layout.addWidget(self.trash_check)

        self.results = QListWidget()
        self.results.itemDoubleClicked.connect(self._choose)
        layout.addWidget(self.results, stretch=1)

        buttons = QHBoxLayout()
        open_btn = QPushButton("선택한 날짜로 이동")
        close_btn = QPushButton("닫기")
        open_btn.clicked.connect(
            lambda: self._choose(self.results.currentItem()))
        close_btn.clicked.connect(self.reject)
        buttons.addWidget(open_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        self.query_edit.setFocus()

    def _search(self) -> None:
        self.results.clear()
        found = self.store.search_events(
            self.query_edit.text(),
            include_trash=self.trash_check.isChecked())
        if not found:
            item = QListWidgetItem("검색 결과가 없습니다.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.results.addItem(item)
            return
        for ev in found:
            marks = ""
            if ev.deleted_at is not None:
                marks += "  (휴지통)"
            if ev.repeat_type != "none":
                marks += "  (반복)"
            item = QListWidgetItem(
                f"{ev.date.isoformat()}  {ev.title}{marks}")
            item.setData(Qt.ItemDataRole.UserRole, ev.id)
            if ev.memo:
                item.setToolTip(ev.memo)
            self.results.addItem(item)

    def _choose(self, item) -> None:
        if item is None:
            return
        event_id = item.data(Qt.ItemDataRole.UserRole)
        if event_id is None:
            return
        self.chosen_event_id = event_id
        self.accept()


class EventDetailDialog(QDialog):
    """일정 상세 팝업: 제목·날짜/시간·메모·첨부 썸네일·링크.

    버튼을 누르면 ``action`` 에 edit/delete/share/duplicate 가 담기고
    대화상자가 닫힌다. 처리는 메인 창이 한다.
    """

    def __init__(self, event, occurrence, attachments, attachment_path,
                 alarms_enabled: bool = False, parent=None):
        super().__init__(parent)
        self.event = event
        self.occurrence = occurrence
        self.action = None
        self.setWindowTitle("일정 상세")
        self.setMinimumWidth(420)

        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices, QPixmap
        from db import is_repeating
        from textutil import linkify_html

        layout = QVBoxLayout(self)
        title = QLabel(event.title)
        title.setWordWrap(True)
        font = title.font()
        font.setPointSize(font.pointSize() + 6)
        font.setBold(True)
        title.setFont(font)
        self.title_label = title
        layout.addWidget(title)

        weekdays = ["월", "화", "수", "목", "금", "토", "일"]
        when = (f"{occurrence.year}년 {occurrence.month}월 "
                f"{occurrence.day}일 ({weekdays[occurrence.weekday()]})")
        if event.all_day or not event.start_time:
            when += " · 종일"
        else:
            when += f" · {event.start_time.strftime('%H:%M')}"
            if event.end_time:
                when += f" ~ {event.end_time.strftime('%H:%M')}"
        if is_repeating(event):
            when += " · 🔁 반복 일정"
        if alarms_enabled:
            when += " · ⏰ 알람 켜짐"
        self.when_label = QLabel(when)
        layout.addWidget(self.when_label)

        if event.memo:
            memo = QLabel(linkify_html(event.memo))
            memo.setWordWrap(True)
            memo.setTextFormat(Qt.TextFormat.RichText)
            memo.setOpenExternalLinks(True)
            memo.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextBrowserInteraction)
            self.memo_label = memo
            layout.addWidget(memo)

        self.attachment_buttons = []
        if attachments:
            layout.addWidget(QLabel(f"첨부파일 {len(attachments)}개"))
            for att in attachments:
                path = attachment_path(att)
                row = QHBoxLayout()
                if att.is_image and path.is_file():
                    thumb = QLabel()
                    pixmap = QPixmap(str(path))
                    if not pixmap.isNull():
                        thumb.setPixmap(pixmap.scaled(
                            96, 96,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation))
                    row.addWidget(thumb)
                open_btn = QPushButton(f"📎 {att.filename}")
                open_btn.setToolTip("클릭하면 파일이 열립니다")
                open_btn.clicked.connect(
                    lambda _c=False, p=path: QDesktopServices.openUrl(
                        QUrl.fromLocalFile(str(p))))
                self.attachment_buttons.append(open_btn)
                row.addWidget(open_btn, stretch=1)
                layout.addLayout(row)

        buttons = QHBoxLayout()
        self.edit_btn = QPushButton("수정")
        self.duplicate_btn = QPushButton("복제")
        self.share_btn = QPushButton("공유")
        self.delete_btn = QPushButton("삭제")
        close_btn = QPushButton("닫기")
        for btn, action in ((self.edit_btn, "edit"),
                            (self.duplicate_btn, "duplicate"),
                            (self.share_btn, "share"),
                            (self.delete_btn, "delete")):
            btn.clicked.connect(
                lambda _c=False, a=action: self._choose(a))
            buttons.addWidget(btn)
        buttons.addStretch(1)
        close_btn.clicked.connect(self.reject)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

    def _choose(self, action: str) -> None:
        self.action = action
        self.accept()


class MultiShareDialog(QDialog):
    """날짜 범위를 골라 여러 일정을 한 번에 공유할 목록을 정한다.

    범위를 바꾸면 그 기간에 걸치는 일정이 체크 목록으로 다시 뜬다.
    반복 일정은 한 번만 실리고 반복 규칙이 함께 공유된다.
    """

    def __init__(self, store: Store, start: date, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("여러 일정 한 번에 공유")
        self.setMinimumSize(480, 520)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "공유할 날짜 범위를 고르고, 보낼 일정에 체크하세요. "
            "받는 사람은 전체 반영·개별 반영·보기만 하기를 "
            "고를 수 있습니다."))
        range_row = QHBoxLayout()
        self.start_edit = QDateEdit(
            QDate(start.year, start.month, start.day))
        self.start_edit.setCalendarPopup(True)
        self.start_edit.setDisplayFormat("yyyy-MM-dd")
        end = start + timedelta(days=6)
        self.end_edit = QDateEdit(QDate(end.year, end.month, end.day))
        self.end_edit.setCalendarPopup(True)
        self.end_edit.setDisplayFormat("yyyy-MM-dd")
        range_row.addWidget(QLabel("시작"))
        range_row.addWidget(self.start_edit)
        range_row.addWidget(QLabel("끝"))
        range_row.addWidget(self.end_edit)
        range_row.addStretch(1)
        layout.addLayout(range_row)

        self.event_list = QListWidget()
        layout.addWidget(self.event_list, stretch=1)

        select_row = QHBoxLayout()
        all_btn = QPushButton("모두 선택")
        none_btn = QPushButton("모두 해제")
        all_btn.clicked.connect(lambda: self._set_all(True))
        none_btn.clicked.connect(lambda: self._set_all(False))
        select_row.addWidget(all_btn)
        select_row.addWidget(none_btn)
        select_row.addStretch(1)
        self.count_label = QLabel("")
        select_row.addWidget(self.count_label)
        layout.addLayout(select_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(
            QDialogButtonBox.StandardButton.Ok).setText("공유 파일 만들기")
        buttons.button(
            QDialogButtonBox.StandardButton.Cancel).setText("취소")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.start_edit.dateChanged.connect(lambda _d: self._reload())
        self.end_edit.dateChanged.connect(lambda _d: self._reload())
        self.event_list.itemChanged.connect(
            lambda _item: self._update_count())
        self._reload()

    def date_range(self) -> tuple[date, date]:
        start = self.start_edit.date().toPyDate()
        end = self.end_edit.date().toPyDate()
        return (start, end) if start <= end else (end, start)

    def _reload(self) -> None:
        first, last = self.date_range()
        by_date = self.store.events_between(first, last)
        seen: dict[int, object] = {}
        for day in sorted(by_date):
            for ev in by_date[day]:
                if ev.id is not None and ev.id not in seen:
                    seen[ev.id] = ev
        events = sorted(
            seen.values(),
            key=lambda ev: (ev.date, ev.start_time is None,
                            ev.start_time))
        self.event_list.blockSignals(True)
        self.event_list.clear()
        for ev in events:
            when = ("종일" if ev.all_day or not ev.start_time
                    else ev.start_time.strftime("%H:%M"))
            item = QListWidgetItem(
                f"{ev.date.isoformat()} {when}  {ev.title}")
            item.setData(Qt.ItemDataRole.UserRole, ev.id)
            item.setFlags(item.flags()
                          | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.event_list.addItem(item)
        self.event_list.blockSignals(False)
        self._update_count()

    def _set_all(self, checked: bool) -> None:
        state = (Qt.CheckState.Checked if checked
                 else Qt.CheckState.Unchecked)
        for i in range(self.event_list.count()):
            self.event_list.item(i).setCheckState(state)
        self._update_count()

    def selected_event_ids(self) -> list[int]:
        ids = []
        for i in range(self.event_list.count()):
            item = self.event_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                ids.append(item.data(Qt.ItemDataRole.UserRole))
        return ids

    def _update_count(self) -> None:
        self.count_label.setText(
            f"{len(self.selected_event_ids())}개 선택됨")

    def _on_accept(self) -> None:
        if not self.selected_event_ids():
            QMessageBox.warning(
                self, "선택 없음", "공유할 일정을 하나 이상 고르세요.")
            return
        self.accept()


class ImportShareDialog(QDialog):
    """공유 파일의 일정 목록을 보여주고 반영할 것만 고르게 한다."""

    def __init__(self, summaries: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("공유 일정 가져오기")
        self.setMinimumSize(460, 420)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            f"공유받은 일정 {len(summaries)}개입니다. "
            "내 캘린더에 반영할 일정에 체크하세요. "
            "체크를 풀면 그 일정은 반영되지 않습니다."))
        self.event_list = QListWidget()
        for i, summary in enumerate(summaries):
            item = QListWidgetItem(summary)
            item.setData(Qt.ItemDataRole.UserRole, i)
            item.setFlags(item.flags()
                          | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.event_list.addItem(item)
        layout.addWidget(self.event_list, stretch=1)

        select_row = QHBoxLayout()
        all_btn = QPushButton("모두 선택")
        none_btn = QPushButton("모두 해제")
        all_btn.clicked.connect(lambda: self._set_all(True))
        none_btn.clicked.connect(lambda: self._set_all(False))
        select_row.addWidget(all_btn)
        select_row.addWidget(none_btn)
        select_row.addStretch(1)
        layout.addLayout(select_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(
            QDialogButtonBox.StandardButton.Ok).setText("선택한 일정 반영")
        buttons.button(
            QDialogButtonBox.StandardButton.Cancel).setText("반영 안 함")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _set_all(self, checked: bool) -> None:
        state = (Qt.CheckState.Checked if checked
                 else Qt.CheckState.Unchecked)
        for i in range(self.event_list.count()):
            self.event_list.item(i).setCheckState(state)

    def selected_indexes(self) -> list[int]:
        indexes = []
        for i in range(self.event_list.count()):
            item = self.event_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                indexes.append(item.data(Qt.ItemDataRole.UserRole))
        return indexes

    def _on_accept(self) -> None:
        if not self.selected_indexes():
            QMessageBox.warning(
                self, "선택 없음",
                "반영할 일정을 하나 이상 고르거나, "
                "반영하지 않으려면 취소를 누르세요.")
            return
        self.accept()
