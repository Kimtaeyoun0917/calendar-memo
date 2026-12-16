"""설정·휴지통·검색 대화상자."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QKeySequence
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
)

try:
    from PyQt6.QtWidgets import QKeySequenceEdit
except ImportError:  # pragma: no cover
    QKeySequenceEdit = None

from db import Store


class SettingsDialog(QDialog):
    """폰트 크기, 전역 단축키, 트레이/미니 달력 옵션."""

    def __init__(self, settings, parent=None,
                 holiday_last_updated=None,
                 holiday_update_callback=None):
        super().__init__(parent)
        self.settings = settings
        self.holiday_update_callback = holiday_update_callback
        self.setWindowTitle("설정")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        # 폰트 크기 (슬라이더 + 숫자)
        font_row = QHBoxLayout()
        self.font_slider = QSlider(Qt.Orientation.Horizontal)
        self.font_slider.setRange(8, 20)
        self.font_spin = QSpinBox()
        self.font_spin.setRange(8, 20)
        self.font_spin.setSuffix(" pt")
        current_pt = settings.value("font_pt", 10, type=int)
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

        # 전역 단축키
        self.hotkey_main_edit = self._make_hotkey_edit(
            settings.value("hotkey_main", "Ctrl+Alt+C", type=str))
        form.addRow("달력 열기 단축키", self.hotkey_main_edit)
        self.hotkey_mini_edit = self._make_hotkey_edit(
            settings.value("hotkey_mini", "Ctrl+Alt+M", type=str))
        form.addRow("미니 달력 단축키", self.hotkey_mini_edit)
        hint = QLabel("단축키 칸을 클릭하고 원하는 키 조합을 누르세요. "
                      "비우면 단축키를 사용하지 않습니다.")
        hint.setStyleSheet("color:#8a94a6; font-size:11px;")
        hint.setWordWrap(True)
        form.addRow("", hint)

        self.tray_check = QCheckBox("창을 닫으면 트레이로 최소화")
        self.tray_check.setChecked(
            settings.value("minimize_to_tray", True, type=bool))
        form.addRow("", self.tray_check)

        self.mini_top_check = QCheckBox("미니 달력 항상 위에 표시")
        self.mini_top_check.setChecked(
            settings.value("mini_always_top", True, type=bool))
        form.addRow("", self.mini_top_check)

        # 대한민국 공휴일 정기 업데이트
        holiday_row = QHBoxLayout()
        self.holiday_status = QLabel()
        self.holiday_status.setWordWrap(True)
        self._set_holiday_status(holiday_last_updated)
        self.holiday_update_btn = QPushButton("공휴일 지금 업데이트")
        self.holiday_update_btn.setEnabled(
            holiday_update_callback is not None)
        self.holiday_update_btn.clicked.connect(
            self._request_holiday_update)
        holiday_row.addWidget(self.holiday_status, stretch=1)
        holiday_row.addWidget(self.holiday_update_btn)
        form.addRow("공휴일", holiday_row)
        holiday_hint = QLabel(
            "올해·내년 대한민국 공휴일을 30일마다 자동으로 확인합니다. "
            "네트워크가 안 되면 내장·캐시 데이터를 그대로 씁니다.")
        holiday_hint.setStyleSheet("color:#8a94a6; font-size:11px;")
        holiday_hint.setWordWrap(True)
        form.addRow("", holiday_hint)
        layout.addLayout(form)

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
            # 설정 창이 이미 닫혔어도 콜백이 오류를 내지 않게 한다.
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
        self.settings.setValue("font_pt", self.font_spin.value())
        self.settings.setValue(
            "hotkey_main", self._hotkey_text(self.hotkey_main_edit))
        self.settings.setValue(
            "hotkey_mini", self._hotkey_text(self.hotkey_mini_edit))
        self.settings.setValue(
            "minimize_to_tray", self.tray_check.isChecked())
        self.settings.setValue(
            "mini_always_top", self.mini_top_check.isChecked())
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
