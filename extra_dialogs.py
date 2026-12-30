"""설정·휴지통·검색 대화상자."""

from __future__ import annotations

import html
import threading
from datetime import date, timedelta
from pathlib import Path

from PyQt6.QtCore import QDate, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QKeySequence, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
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

import updater
from autostart import is_autostart_enabled
from db import Store
from textutil import format_clock


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    from theme import current as _theme
    label.setStyleSheet(
        f"color:{_theme().muted}; font-size:11px;")
    label.setWordWrap(True)
    return label


class CategoryManagerWidget(QWidget):
    """분류 추가·이름 변경·색 변경·삭제.

    변경은 바로 Store(DB)에 저장되므로 앱을 다시 켜도 유지되고
    백업에도 함께 들어간다.
    """

    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store = store
        self.new_color = ""
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "일정의 분류입니다. 분류마다 색을 정할 수 있고, 일정에서 "
            "분류를 체크하면 그 색이 일정 색으로 쓰입니다."))
        self.list_widget = QListWidget()
        self.list_widget.setMinimumHeight(180)
        layout.addWidget(self.list_widget, stretch=1)

        edit_row = QHBoxLayout()
        self.color_button = QPushButton("색 바꾸기")
        self.color_button.setToolTip("선택한 분류의 색을 바꿉니다")
        self.color_button.clicked.connect(self._change_color)
        self.rename_button = QPushButton("이름 바꾸기")
        self.rename_button.clicked.connect(self._rename)
        self.delete_button = QPushButton("삭제")
        self.delete_button.clicked.connect(self._delete_selected)
        for btn in (self.color_button, self.rename_button,
                    self.delete_button):
            edit_row.addWidget(btn)
        edit_row.addStretch(1)
        layout.addLayout(edit_row)

        add_row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("새 분류 이름 (예: 기념일, 출장)")
        self.name_edit.returnPressed.connect(self._add)
        self.new_color_button = QPushButton("색 선택")
        self.new_color_button.setToolTip(
            "새 분류에 쓸 색 (고르지 않으면 색을 자동으로 정합니다)")
        self.new_color_button.clicked.connect(self._pick_new_color)
        self.add_button = QPushButton("분류 추가")
        self.add_button.clicked.connect(self._add)
        add_row.addWidget(self.name_edit, stretch=1)
        add_row.addWidget(self.new_color_button)
        add_row.addWidget(self.add_button)
        layout.addLayout(add_row)
        self._update_new_color_button()
        self.reload()

    @staticmethod
    def _swatch(color: str, size: int = 16) -> QPixmap:
        pixmap = QPixmap(size, size)
        pixmap.fill(QColor(color or "#dbeafe"))
        return pixmap

    def _update_new_color_button(self) -> None:
        self.new_color_button.setIcon(
            QIcon(self._swatch(self.new_color)) if self.new_color else QIcon())

    def reload(self) -> None:
        self.list_widget.clear()
        for cat in self.store.list_categories():
            item = QListWidgetItem(cat.name)
            item.setIcon(QIcon(self._swatch(cat.color)))
            item.setData(Qt.ItemDataRole.UserRole, cat.id)
            item.setToolTip(f"{cat.name} · 색 {cat.color}")
            self.list_widget.addItem(item)
        if self.list_widget.count():
            self.list_widget.setCurrentRow(0)

    def _selected_category(self):
        item = self.list_widget.currentItem()
        if item is None:
            return None
        return self.store.get_category(item.data(Qt.ItemDataRole.UserRole))

    def _pick_new_color(self) -> None:
        color = QColorDialog.getColor(
            QColor(self.new_color or "#bfdbfe"), self, "새 분류 색")
        if color.isValid():
            self.new_color = color.name()
            self._update_new_color_button()

    def _add(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "분류 추가", "분류 이름을 입력하세요.")
            self.name_edit.setFocus()
            return
        try:
            self.store.add_category(name, self.new_color)
        except ValueError as exc:
            QMessageBox.warning(self, "분류 추가", str(exc))
            return
        self.name_edit.clear()
        self.new_color = ""
        self._update_new_color_button()
        self.reload()
        for i in range(self.list_widget.count()):
            if self.list_widget.item(i).text() == name:
                self.list_widget.setCurrentRow(i)
                break

    def _change_color(self) -> None:
        cat = self._selected_category()
        if cat is None:
            return
        color = QColorDialog.getColor(
            QColor(cat.color or "#bfdbfe"), self, f"{cat.name} 색")
        if color.isValid():
            self.set_color(cat.id, color.name())

    def set_color(self, category_id: int, color: str) -> None:
        self.store.set_category_color(category_id, color)
        self.reload()

    def _rename(self) -> None:
        cat = self._selected_category()
        if cat is None:
            return
        text, ok = QInputDialog.getText(
            self, "분류 이름 바꾸기", "새 이름:", text=cat.name)
        if ok:
            self.rename(cat.id, text)

    def rename(self, category_id: int, new_name: str) -> bool:
        try:
            self.store.update_category(category_id, name=new_name)
        except ValueError as exc:
            QMessageBox.warning(self, "분류 이름 바꾸기", str(exc))
            return False
        self.reload()
        return True

    def _delete_selected(self) -> None:
        cat = self._selected_category()
        if cat is None:
            return
        answer = QMessageBox.question(
            self, "분류 삭제",
            f"'{cat.name}' 분류를 삭제할까요?\n"
            "이 분류를 쓰던 일정은 분류만 비워지고 일정과 색은 "
            "그대로 남습니다.")
        if answer == QMessageBox.StandardButton.Yes:
            self.delete(cat.id)

    def delete(self, category_id: int) -> None:
        self.store.delete_category(category_id)
        self.reload()


class CategoryManagerDialog(QDialog):
    """분류 관리 창 (일정 편집 창의 '분류 편집' 버튼)."""

    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("분류 관리")
        self.setMinimumSize(480, 430)
        layout = QVBoxLayout(self)
        self.manager = CategoryManagerWidget(store, self)
        layout.addWidget(self.manager, stretch=1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Close)
        buttons.button(
            QDialogButtonBox.StandardButton.Close).setText("닫기")
        buttons.rejected.connect(self.accept)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)


class UpdateSettingsWidget(QWidget):
    """설정 → 업데이트: 새 버전 확인·설치와 이전 버전 백업·롤백."""

    check_finished = pyqtSignal(object)
    progress_changed = pyqtSignal(int, int)
    prepare_finished = pyqtSignal(object)

    def __init__(self, settings, parent=None, *,
                 updates_dir=None, app_version=None, install_mode=None,
                 exe_path=None, check_fn=None, prepare_fn=None,
                 ready_callback=None, rollback_fn=None):
        super().__init__(parent)
        self.settings = settings
        self.updates_dir = (
            Path(updates_dir) if updates_dir is not None
            else updater.default_updates_dir())
        self.app_version = updater.normalize_version(
            app_version or updater.APP_VERSION)
        self.install_mode = (
            install_mode
            or updater.detect_install_mode(exe_path=exe_path))
        self.exe_path = exe_path
        self._check_fn = check_fn or updater.fetch_latest_release
        self._prepare_fn = prepare_fn
        self._ready_callback = ready_callback
        self._rollback_fn = rollback_fn
        self.latest_release = None
        self._busy = False

        self.check_finished.connect(self._on_check_finished)
        self.progress_changed.connect(self._on_progress)
        self.prepare_finished.connect(self._on_prepare_finished)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        layout.addWidget(QLabel("<b>프로그램 업데이트</b>"))
        info_row = QHBoxLayout()
        self.version_label = QLabel(f"현재 버전: v{self.app_version}")
        self.mode_label = QLabel(
            updater.MODE_LABELS.get(self.install_mode, self.install_mode))
        from theme import current as _theme
        self.mode_label.setStyleSheet(f"color:{_theme().muted};")
        info_row.addWidget(self.version_label)
        info_row.addStretch(1)
        info_row.addWidget(self.mode_label)
        layout.addLayout(info_row)

        layout.addWidget(_hint(
            "GitHub Releases에서 새 버전을 확인하고 내려받아 설치합니다. "
            "업데이트를 설치하기 전에 지금 버전을 자동으로 백업하므로, "
            "문제가 있으면 '이전 버전으로 롤백'으로 되돌릴 수 있습니다. "
            "일정 데이터(%APPDATA%\\CalendarMemo)는 업데이트·롤백 때 "
            "그대로 유지됩니다."))

        self.auto_check = QCheckBox(
            "시작 시 업데이트 확인 (새 버전이 있으면 알려 줌)")
        self.auto_check.setChecked(self.settings.value(
            "auto_check_updates", False, type=bool))
        self.auto_check.setToolTip(
            "프로그램을 시작할 때 한 번 GitHub에서 새 버전이 있는지 "
            "조용히 확인합니다. 인터넷이 없으면 아무 일도 하지 않습니다.")
        layout.addWidget(self.auto_check)

        button_row = QHBoxLayout()
        self.check_btn = QPushButton("업데이트 확인")
        self.check_btn.clicked.connect(self._check_clicked)
        self.apply_btn = QPushButton("다운로드 및 업데이트")
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self._apply_clicked)
        button_row.addWidget(self.check_btn)
        button_row.addWidget(self.apply_btn)
        button_row.addStretch(1)
        layout.addLayout(button_row)

        self.status_label = QLabel(
            "업데이트를 확인하려면 '업데이트 확인'을 누르세요.")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)
        self.progress_label = QLabel("")
        self.progress_label.setWordWrap(True)
        self.progress_label.setVisible(False)
        layout.addWidget(self.progress_label)

        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setMaximumHeight(150)
        self.notes.setVisible(False)
        layout.addWidget(self.notes)
        self.release_link = QLabel("")
        self.release_link.setOpenExternalLinks(True)
        self.release_link.setWordWrap(True)
        self.release_link.setVisible(False)
        layout.addWidget(self.release_link)

        layout.addWidget(QLabel("<b>이전 버전 백업·롤백</b>"))
        self.backup_label = QLabel("")
        self.backup_label.setWordWrap(True)
        layout.addWidget(self.backup_label)
        self.rollback_btn = QPushButton("이전 버전으로 롤백")
        self.rollback_btn.clicked.connect(self._rollback_clicked)
        layout.addWidget(self.rollback_btn)
        self.backup_hint = _hint("")
        layout.addWidget(self.backup_hint)
        layout.addStretch(1)

        if self.install_mode == updater.MODE_DEV:
            self.apply_btn.setToolTip(
                "개발 모드(python main.py)에서는 자동으로 설치 파일을 "
                "바꿀 수 없습니다.")
            self.status_label.setText(
                "개발 모드(python main.py)로 실행 중이라 업데이트 설치는 "
                "지원하지 않습니다. 설치 버전(CalendarMemo_Setup.exe)이나 "
                "포터블 exe로 실행할 때 사용할 수 있습니다.")
        self._reload_backups()

    # -- 상태 표시 ----------------------------------------------------------

    def _reload_backups(self) -> None:
        try:
            backups = updater.list_backups(self.updates_dir)
        except Exception:  # noqa: BLE001 - 백업 정보를 못 읽어도 화면은 뜬다
            backups = []
        if not backups:
            self.backup_label.setText("저장된 백업이 없습니다.")
            self.rollback_btn.setEnabled(False)
            self.backup_hint.setText(
                "업데이트를 설치하면 설치 직전 버전이 자동으로 "
                f"백업됩니다(최근 {updater.MAX_BACKUPS}개 보관). "
                "아직 백업이 없어 되돌릴 수 없습니다.")
            return
        newest = backups[0]
        when = updater.format_timestamp(newest.created_at)
        mode = ("설치 버전" if newest.install_mode == updater.MODE_SETUP
                else "포터블 버전")
        extra = (f" · 이전 백업 {len(backups) - 1}개 더 있음"
                 if len(backups) > 1 else "")
        self.backup_label.setText(
            f"최신 백업: v{newest.version} · {when} · {mode} · "
            f"{updater.human_size(newest.total_size)}{extra}")
        self.backup_hint.setText(
            "롤백하면 프로그램이 백업 시점 버전으로 되돌아가고 다시 "
            "시작됩니다. 일정 데이터는 그대로 남습니다.")
        self.rollback_btn.setEnabled(
            not self._busy and self._rollback_fn is not None)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.check_btn.setEnabled(not busy)
        try:
            has_backup = bool(updater.list_backups(self.updates_dir))
        except Exception:  # noqa: BLE001
            has_backup = False
        self.rollback_btn.setEnabled(
            not busy and has_backup and self._rollback_fn is not None)
        self.apply_btn.setEnabled(
            not busy and self.latest_release is not None
            and updater.is_newer(
                self.latest_release.version, self.app_version)
            and self.install_mode != updater.MODE_DEV)

    def _lock_controls(self) -> None:
        self._busy = True
        self.check_btn.setEnabled(False)
        self.apply_btn.setEnabled(False)
        self.rollback_btn.setEnabled(False)

    # -- 업데이트 확인 -------------------------------------------------------

    def _check_clicked(self) -> None:
        if self._busy:
            return
        self.latest_release = None
        self._set_busy(True)
        self.status_label.setText("최신 버전을 확인하는 중입니다…")
        self.progress.setVisible(False)
        self.progress_label.setVisible(False)
        self.notes.setVisible(False)
        self.release_link.setVisible(False)
        check_fn = self._check_fn

        def work():
            try:
                result = check_fn()
            except Exception as exc:  # noqa: BLE001 - 화면에 이유를 보여 준다
                result = exc
            try:
                self.check_finished.emit(result)
            except RuntimeError:
                pass

        threading.Thread(target=work, daemon=True,
                         name="CalendarMemoUpdateCheck").start()

    def _on_check_finished(self, result) -> None:
        self._set_busy(False)
        if isinstance(result, Exception):
            self.status_label.setText(
                f"업데이트를 확인하지 못했습니다.\n{result}")
            return
        if not isinstance(result, updater.ReleaseInfo):
            self.status_label.setText("업데이트 정보를 읽지 못했습니다.")
            return
        if not updater.is_newer(result.version, self.app_version):
            self.status_label.setText(
                f"최신 버전(v{self.app_version})을 사용 중입니다.")
            return
        self.latest_release = result
        message = (f"새 버전 v{result.version}이(가) 있습니다. "
                   f"(현재 v{self.app_version})")
        if self.install_mode == updater.MODE_DEV:
            message += (
                "\n개발 모드(python main.py)에서는 자동 설치를 할 수 "
                "없습니다.")
        self.status_label.setText(message)
        notes = (result.notes or "").strip()
        if notes:
            self.notes.setPlainText(notes)
            self.notes.setVisible(True)
        if result.html_url:
            self.release_link.setText(
                '<a href="'
                + html.escape(result.html_url, quote=True)
                + '">릴리스 페이지 열기</a>')
            self.release_link.setVisible(True)
        self._set_busy(False)

    # -- 다운로드·적용 -------------------------------------------------------

    def _apply_clicked(self) -> None:
        release = self.latest_release
        if self._busy or release is None:
            return
        if self.install_mode == updater.MODE_DEV:
            self.status_label.setText(
                "개발 모드(python main.py)에서는 자동 업데이트를 설치할 수 "
                "없습니다.")
            return
        answer = QMessageBox.question(
            self, "업데이트 설치",
            f"새 버전 v{release.version}(으)로 업데이트합니다.\n\n"
            f"· 설치 직전 현재 버전(v{self.app_version})은 자동으로 "
            "백업됩니다.\n"
            "· 다운로드가 끝나면 앱이 닫혔다가 새 버전으로 다시 "
            "열립니다.\n"
            "· 일정 데이터는 그대로 유지됩니다.\n\n"
            "지금 다운로드하고 업데이트할까요?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._set_busy(True)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.progress_label.setText("다운로드를 준비하는 중입니다…")
        self.progress_label.setVisible(True)
        self.status_label.setText(f"v{release.version} 다운로드 중…")
        prepare_fn = self._prepare_fn

        def progress_cb(done, total):
            try:
                self.progress_changed.emit(
                    int(done or 0), int(total or 0))
            except RuntimeError:
                pass

        def work():
            try:
                if prepare_fn is not None:
                    plan = prepare_fn(release, progress_cb)
                else:
                    plan = updater.prepare_update(
                        release,
                        install_mode=self.install_mode,
                        exe_path=self.exe_path,
                        current_version=self.app_version,
                        updates_dir=self.updates_dir,
                        progress_cb=progress_cb)
            except Exception as exc:  # noqa: BLE001
                plan = exc
            try:
                self.prepare_finished.emit(plan)
            except RuntimeError:
                pass

        threading.Thread(target=work, daemon=True,
                         name="CalendarMemoUpdateDownload").start()

    def _on_progress(self, done: int, total: int) -> None:
        if total > 0:
            self.progress.setRange(0, 100)
            percent = max(0, min(100, int(done * 100 / total)))
            self.progress.setValue(percent)
            self.progress_label.setText(
                "다운로드 중… "
                f"{updater.human_size(done)} / "
                f"{updater.human_size(total)} ({percent}%)")
        else:
            self.progress.setRange(0, 0)
            self.progress_label.setText(
                f"다운로드 중… {updater.human_size(done)}")

    def _on_prepare_finished(self, plan) -> None:
        if isinstance(plan, Exception):
            self._set_busy(False)
            self.progress.setVisible(False)
            self.progress_label.setVisible(False)
            self.status_label.setText(
                f"업데이트를 준비하지 못했습니다.\n{plan}")
            return
        if not isinstance(plan, dict):
            self._set_busy(False)
            self.progress.setVisible(False)
            self.progress_label.setVisible(False)
            self.status_label.setText("업데이트를 준비하지 못했습니다.")
            return
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.progress_label.setText(
            "다운로드 완료 · 현재 버전을 백업했습니다.")
        self.status_label.setText(
            f"v{plan.get('version', '')} 업데이트를 적용합니다. "
            "앱이 잠시 닫혔다가 다시 열립니다…")
        self._lock_controls()
        self._reload_backups()
        self.rollback_btn.setEnabled(False)
        if self._ready_callback is not None:
            self._ready_callback(plan)
        else:
            self._set_busy(False)
            QMessageBox.information(
                self, "업데이트 준비 완료",
                f"v{plan.get('version', '')} 업데이트 파일을 내려받고 "
                "현재 버전을 백업했습니다.\n"
                "앱을 다시 시작하면 업데이트가 적용됩니다.")

    # -- 롤백 ---------------------------------------------------------------

    def update_failed(self, message: str) -> None:
        """적용 시작 단계에서 실패했을 때 잠긴 버튼을 풀고 이유를 보여 준다."""
        self._set_busy(False)
        self.progress.setVisible(False)
        self.progress_label.setVisible(False)
        self.status_label.setText(
            f"업데이트를 시작하지 못했습니다.\n{message}")

    def _rollback_clicked(self) -> None:
        if self._busy:
            return
        backups = updater.list_backups(self.updates_dir)
        if not backups:
            self._reload_backups()
            return
        entry = backups[0]
        when = updater.format_timestamp(entry.created_at)
        answer = QMessageBox.question(
            self, "이전 버전으로 롤백",
            f"백업해 둔 v{entry.version} ({when}) 버전으로 되돌릴까요?\n\n"
            "· 앱이 닫혔다가 백업 시점 버전으로 다시 열립니다.\n"
            "· 그동안 만든 일정 데이터는 그대로 남습니다.\n"
            "· 프로그램 파일만 이전 버전으로 바뀝니다.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self._rollback_fn is None:
            self.status_label.setText(
                "이 화면에서는 롤백을 시작할 수 없습니다.")
            return
        self._rollback_fn(entry)


class SettingsDialog(QDialog):
    """폰트·단축키·표시·스마트 기능·데이터·업데이트 옵션."""

    def __init__(self, settings, parent=None,
                 holiday_last_updated=None,
                 holiday_update_callback=None,
                 current_data_dir="",
                 backup_callback=None,
                 restore_callback=None,
                 full_backup_callback=None,
                 store=None,
                 updates_dir=None,
                 app_version=None,
                 install_mode=None,
                 update_exe_path=None,
                 update_check_fn=None,
                 update_prepare_fn=None,
                 update_ready_callback=None,
                 update_rollback_fn=None,
                 initial_tab=None):
        super().__init__(parent)
        self.settings = settings
        self.store = store
        self.holiday_update_callback = holiday_update_callback
        self.backup_callback = backup_callback
        self.restore_callback = restore_callback
        self.full_backup_callback = full_backup_callback
        self.setWindowTitle("설정")
        self.setMinimumSize(520, 560)

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        self.tabs = tabs
        tabs.addTab(self._scroll(self._general_tab(holiday_last_updated)),
                    "일반")
        tabs.addTab(self._scroll(self._smart_tab()), "스마트 기능")
        if store is not None:
            self.category_manager = CategoryManagerWidget(store)
            tabs.addTab(self._scroll(self.category_manager), "분류·색상")
        tabs.addTab(self._scroll(self._data_tab(current_data_dir)),
                    "데이터·연동")
        self.update_widget = UpdateSettingsWidget(
            self.settings,
            updates_dir=updates_dir,
            app_version=app_version,
            install_mode=install_mode,
            exe_path=update_exe_path,
            check_fn=update_check_fn,
            prepare_fn=update_prepare_fn,
            ready_callback=update_ready_callback,
            rollback_fn=update_rollback_fn,
        )
        self.update_tab_index = tabs.addTab(
            self._scroll(self.update_widget), "업데이트")
        if initial_tab == "update":
            tabs.setCurrentIndex(self.update_tab_index)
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
        self.esc_to_tray_check = self._check(
            "Esc 키로 트레이로 숨기기", "esc_to_tray", True)
        self.esc_to_tray_check.setToolTip(
            "달력 창에서 Esc 키를 누르면 트레이로 숨깁니다. "
            "일정 추가·설정 같은 대화상자에서는 평소처럼 Esc로 창을 닫습니다.")
        form.addRow("", self.esc_to_tray_check)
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
        for check in (self.tray_check, self.esc_to_tray_check,
                      self.mini_top_check,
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
        s.setValue("auto_check_updates",
                   self.update_widget.auto_check.isChecked())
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
            when += f" · {format_clock(event.start_time)}"
            if event.end_time:
                when += f" ~ {format_clock(event.end_time)}"
        if event.category:
            when += f" · 🏷 {event.category}"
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
    """기간과 분류를 골라 여러 일정을 한 번에 공유할 목록을 정한다.

    - 기간: 오늘 / 이번 주(월~일) / 이번 달 / 직접 기간(시작일~종료일)
    - 분류: 체크한 분류에 속한 일정만 보낸다 (분류 전체 선택/해제 포함)
    - 반복 일정은 기간 안의 회차만 펼쳐서(전개) 공유할 수 있다.
      펼치기를 끄면 반복 규칙 그대로 한 번만 실린다.
    """

    PERIOD_CUSTOM = "custom"
    PERIOD_TODAY = "today"
    PERIOD_WEEK = "week"
    PERIOD_MONTH = "month"

    def __init__(self, store: Store, start: date, parent=None):
        super().__init__(parent)
        self.store = store
        self._entries: list[dict] = []
        self._listed_keys: set = set()
        self._list_built = False
        self.setWindowTitle("여러 일정 한 번에 공유")
        self.setMinimumSize(540, 700)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "공유할 기간과 분류를 고르고, 보낼 일정에 체크하세요. "
            "받는 사람은 전체 반영·개별 반영·보기만 하기를 "
            "고를 수 있습니다."))

        # -- 기간 ----------------------------------------------------------
        period_row = QHBoxLayout()
        self.period_combo = QComboBox()
        for label, key in (("직접 기간", self.PERIOD_CUSTOM),
                           ("오늘", self.PERIOD_TODAY),
                           ("이번 주 (월~일)", self.PERIOD_WEEK),
                           ("이번 달", self.PERIOD_MONTH)):
            self.period_combo.addItem(label, key)
        period_row.addWidget(QLabel("기간"))
        period_row.addWidget(self.period_combo)
        period_row.addStretch(1)
        layout.addLayout(period_row)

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

        # -- 분류별 공유 ---------------------------------------------------
        layout.addWidget(QLabel(
            "<b>분류별 공유</b> — 체크한 분류의 일정만 보냅니다"))
        cat_row = QHBoxLayout()
        self.category_widget = QWidget()
        self.category_grid = QGridLayout(self.category_widget)
        self.category_grid.setContentsMargins(0, 0, 0, 0)
        self.category_grid.setHorizontalSpacing(12)
        self.category_grid.setVerticalSpacing(4)
        cat_row.addWidget(self.category_widget, stretch=1)
        cat_buttons = QVBoxLayout()
        cat_all = QPushButton("분류 전체 선택")
        cat_none = QPushButton("분류 전체 해제")
        cat_all.clicked.connect(lambda: self._set_all_categories(True))
        cat_none.clicked.connect(lambda: self._set_all_categories(False))
        cat_buttons.addWidget(cat_all)
        cat_buttons.addWidget(cat_none)
        cat_row.addLayout(cat_buttons)
        layout.addLayout(cat_row)
        self._category_checks: dict = {}
        self._build_category_checks()

        self.expand_repeat_check = QCheckBox(
            "반복 일정은 이 기간의 회차만 펼쳐서 공유")
        self.expand_repeat_check.setChecked(True)
        self.expand_repeat_check.setToolTip(
            "체크하면 기간 안에 있는 반복 일정의 날짜만 각각 일정으로 "
            "들어갑니다(받는 사람 캘린더에 반복이 계속 생기지 않음). "
            "해제하면 반복 규칙 그대로 한 번만 실립니다.")
        self.expand_repeat_check.toggled.connect(lambda _c: self._reload())
        layout.addWidget(self.expand_repeat_check)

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

        self.period_combo.currentIndexChanged.connect(
            self._on_period_changed)
        self.start_edit.dateChanged.connect(self._on_date_changed)
        self.end_edit.dateChanged.connect(self._on_date_changed)
        self.event_list.itemChanged.connect(lambda _item: self._update_count())
        self._reload()

    # -- 분류 필터 -----------------------------------------------------------

    def _build_category_checks(self) -> None:
        while self.category_grid.count():
            item = self.category_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._category_checks = {}
        entries = [(c.name, c.color) for c in self.store.list_categories()]
        entries.append(("", ""))  # (분류 없음)
        for i, (name, color) in enumerate(entries):
            check = QCheckBox(name or "(분류 없음)")
            if color:
                pixmap = QPixmap(12, 12)
                pixmap.fill(QColor(color))
                check.setIcon(QIcon(pixmap))
            check.setChecked(True)
            check.toggled.connect(
                lambda _c: self._reload())
            self.category_grid.addWidget(check, i // 4, i % 4)
            self._category_checks[name] = check

    def _set_all_categories(self, checked: bool) -> None:
        for check in self._category_checks.values():
            check.blockSignals(True)
            check.setChecked(checked)
            check.blockSignals(False)
        self._reload()

    def selected_categories(self) -> set:
        return {name for name, check in self._category_checks.items()
                if check.isChecked()}

    # -- 기간 ---------------------------------------------------------------

    def date_range(self) -> tuple[date, date]:
        start = self.start_edit.date().toPyDate()
        end = self.end_edit.date().toPyDate()
        return (start, end) if start <= end else (end, start)

    def _set_range(self, first: date, last: date) -> None:
        for edit, value in ((self.start_edit, first),
                            (self.end_edit, last)):
            edit.blockSignals(True)
            edit.setDate(QDate(value.year, value.month, value.day))
            edit.blockSignals(False)
        self._reload()

    def set_period(self, key: str) -> None:
        """기간 프리셋을 고른다 (today / week / month / custom)."""
        for i in range(self.period_combo.count()):
            if self.period_combo.itemData(i) == key:
                self.period_combo.setCurrentIndex(i)
                return

    def _on_period_changed(self, *_args) -> None:
        key = self.period_combo.currentData()
        if key == self.PERIOD_CUSTOM:
            self._reload()
            return
        today = date.today()
        if key == self.PERIOD_TODAY:
            first = last = today
        elif key == self.PERIOD_WEEK:
            first = today - timedelta(days=today.weekday())
            last = first + timedelta(days=6)
        elif key == self.PERIOD_MONTH:
            first = today.replace(day=1)
            next_month = (first.replace(day=28)
                          + timedelta(days=4)).replace(day=1)
            last = next_month - timedelta(days=1)
        else:
            first, last = self.date_range()
        self._set_range(first, last)

    def _on_date_changed(self, *_args) -> None:
        # 날짜를 직접 바꾸면 '직접 기간'으로 바꾼다.
        if self.period_combo.currentData() != self.PERIOD_CUSTOM:
            self.period_combo.blockSignals(True)
            for i in range(self.period_combo.count()):
                if self.period_combo.itemData(i) == self.PERIOD_CUSTOM:
                    self.period_combo.setCurrentIndex(i)
                    break
            self.period_combo.blockSignals(False)
        self._reload()

    # -- 목록 ---------------------------------------------------------------

    def _checked_keys(self) -> set:
        keys = set()
        for i in range(self.event_list.count()):
            item = self.event_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                keys.add((item.data(Qt.ItemDataRole.UserRole),
                          item.data(Qt.ItemDataRole.UserRole + 1)))
        return keys

    def _reload(self) -> None:
        previous_checked = self._checked_keys() if self._list_built else None
        previously_listed = set(self._listed_keys)
        first, last = self.date_range()
        selected_cats = self.selected_categories()
        expand = self.expand_repeat_check.isChecked()
        by_date = self.store.events_between(first, last)
        entries: list[dict] = []
        seen_ids: set = set()
        for day in sorted(by_date):
            for ev in by_date[day]:
                if (ev.category or "") not in selected_cats:
                    continue
                if not expand:
                    # 반복 규칙 그대로 한 번만 싣는다.
                    if ev.id in seen_ids:
                        continue
                    seen_ids.add(ev.id)
                    when_day = ev.date
                else:
                    # 기간 안의 회차를 하나씩 펼쳐 싣는다.
                    when_day = day
                entries.append({
                    "event_id": ev.id,
                    "date": when_day,
                    "when": when_day,
                    "one_off": bool(expand),
                    "sort": (0 if (ev.all_day or not ev.start_time) else 1,
                             ev.start_time.strftime("%H:%M")
                             if ev.start_time else "",
                             ev.id or 0),
                    "all_day": bool(ev.all_day or not ev.start_time),
                    "start_time": ev.start_time,
                    "title": ev.title,
                    "category": ev.category or "",
                })
        entries.sort(key=lambda e: (e["when"], e["sort"]))
        self._entries = entries

        self.event_list.blockSignals(True)
        self.event_list.clear()
        listed: set = set()
        for entry in entries:
            key = (entry["event_id"], entry["when"].isoformat())
            listed.add(key)
            if entry["all_day"]:
                when = "종일"
            else:
                when = format_clock(entry["start_time"])
            category = f"  🏷 {entry['category']}" if entry["category"] else ""
            item = QListWidgetItem(
                f"{entry['when'].isoformat()} {when}  {entry['title']}"
                f"{category}")
            item.setData(Qt.ItemDataRole.UserRole, entry["event_id"])
            item.setData(Qt.ItemDataRole.UserRole + 1,
                         entry["when"].isoformat())
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            if (previous_checked is None or key in previous_checked
                    or key not in previously_listed):
                item.setCheckState(Qt.CheckState.Checked)
            else:
                item.setCheckState(Qt.CheckState.Unchecked)
            self.event_list.addItem(item)
        self.event_list.blockSignals(False)
        self._listed_keys = listed
        self._list_built = True
        self._update_count()

    def _set_all(self, checked: bool) -> None:
        state = (Qt.CheckState.Checked if checked
                 else Qt.CheckState.Unchecked)
        self.event_list.blockSignals(True)
        for i in range(self.event_list.count()):
            self.event_list.item(i).setCheckState(state)
        self.event_list.blockSignals(False)
        self._update_count()

    def selected_entries(self) -> list[dict]:
        """체크된 항목들: [{"event_id", "date", "when", "one_off", ...}]."""
        result = []
        for i in range(self.event_list.count()):
            item = self.event_list.item(i)
            if item.checkState() != Qt.CheckState.Checked:
                continue
            event_id = item.data(Qt.ItemDataRole.UserRole)
            iso = item.data(Qt.ItemDataRole.UserRole + 1)
            for entry in self._entries:
                if (entry["event_id"] == event_id
                        and entry["when"].isoformat() == iso):
                    result.append(dict(entry))
                    break
        return result

    def selected_event_ids(self) -> list[int]:
        return [entry["event_id"] for entry in self.selected_entries()]

    def _update_count(self) -> None:
        self.count_label.setText(
            f"{len(self.selected_event_ids())}개 선택됨")

    def _on_accept(self) -> None:
        if not self.selected_entries():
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
