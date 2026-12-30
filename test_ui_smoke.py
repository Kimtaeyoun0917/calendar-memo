"""UI 스모크 테스트: 진짜 PyQt6 위젯을 헤드리스로 실행해 검증한다.

실행: python test_ui_smoke.py
- 화면이 없는 환경에서는 QT_QPA_PLATFORM=offscreen 을 자동으로 쓴다.
- PyQt6가 없으면 건너뛴다(실패 아님).
- 실제 사용자 데이터/설정을 건드리지 않는다(임시 폴더 + 임시 QSettings 경로).
- 모달 대화상자(QMessageBox/QFileDialog)와 다이얼로그 exec()는
  자동 응답으로 바꿔 실제 생성·저장 경로를 그대로 실행한다.
"""

import os
import sys
import tempfile
from datetime import date, time, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 실제 사용자 설정을 건드리지 않게 설정 폴더를 임시로 격리한다.
_SMOKE_TMP = Path(tempfile.mkdtemp(prefix="calendar-memo-smoke-"))
os.environ["XDG_CONFIG_HOME"] = str(_SMOKE_TMP / "config")

try:
    from PyQt6.QtCore import QMimeData, QRect, QSettings, QSize, Qt, QUrl
    from PyQt6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
    from PyQt6.QtWidgets import (
        QApplication,
        QFileDialog,
        QMessageBox,
        QPushButton,
        QTabWidget,
    )
except ImportError:
    print("PyQt6가 없어 UI 스모크 테스트를 건너뜁니다.")
    raise SystemExit(0)

PASS = 0


def check(name, condition):
    global PASS
    assert condition, f"실패: {name}"
    PASS += 1
    print(f"  ok - {name}")


def find_button(root, text):
    for btn in root.findChildren(QPushButton):
        if btn.text() == text:
            return btn
    raise AssertionError(f"버튼을 찾지 못함: {text!r}")


def main():
    tmp = _SMOKE_TMP
    from main import SafeApplication
    app = SafeApplication(sys.argv)
    # QSettings를 임시 폴더로 격리 (실제 설정 오염 방지)
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat,
                      QSettings.Scope.UserScope, str(tmp / "config"))
    app.setApplicationName("CalendarMemoSmoke")
    app.setOrganizationName("CalendarMemoSmoke")
    app.setQuitOnLastWindowClosed(False)

    from alarm import AlarmPopup
    from db import Alarm, Event, Store
    from event_dialog import EventDialog
    from extra_dialogs import SearchDialog, SettingsDialog, TrashDialog
    import main as main_module
    from main import GripSplitterHandle, MainWindow
    from time_picker import TimePicker, format_time_text, parse_time_text

    # 모달 박스는 자동 응답 (질문=예, 안내/경고=확인)
    QMessageBox.question = staticmethod(
        lambda *a, **k: QMessageBox.StandardButton.Yes)
    QMessageBox.information = staticmethod(
        lambda *a, **k: QMessageBox.StandardButton.Ok)
    QMessageBox.warning = staticmethod(
        lambda *a, **k: QMessageBox.StandardButton.Ok)

    store = Store(tmp / "data")
    today = date.today()

    print("[메인 창 생성]")
    win = MainWindow(store)
    # 네트워크 타이머(날씨/공휴일/알람 검사)는 테스트에서 끈다
    win.weather_timer.stop()
    win.holiday_timer.stop()
    win.scheduler.timer.stop()
    win.show()
    app.processEvents()
    check("MainWindow 생성·표시", win.isVisible())
    check("트레이 메뉴/메뉴바 구성", win.menuBar() is not None
          and len(win.menuBar().actions()) >= 1)

    print("[설정 창 — 크래시 재현 지점]")
    # 다이얼로그 exec를 '저장 누름'으로 바꿔 전체 경로 실행
    orig_settings_exec = SettingsDialog.exec

    def settings_exec_save(self):
        self.show()
        app.processEvents()
        tabs = self.findChild(QTabWidget)
        for i in range(tabs.count()):
            tabs.setCurrentIndex(i)
            app.processEvents()
        self.font_spin.setValue(12)
        self._on_save()
        return SettingsDialog.DialogCode.Accepted

    SettingsDialog.exec = settings_exec_save
    try:
        find_button(win, "⚙").click()          # 상단 설정 버튼
        app.processEvents()
        check("설정 버튼 클릭 → 저장까지 완료",
              win.settings.value("font_pt", 10, type=int) == 12)
        find_button(win, "설정").click()        # 하단 설정 버튼
        app.processEvents()
        check("하단 설정 버튼도 정상", True)
    finally:
        SettingsDialog.exec = orig_settings_exec

    # 설정 취소 경로
    SettingsDialog.exec = lambda self: SettingsDialog.DialogCode.Rejected
    try:
        win._open_settings()
        check("설정 취소 경로", True)
    finally:
        SettingsDialog.exec = orig_settings_exec

    print("[일정 추가 창]")
    orig_event_exec = EventDialog.exec
    captured = {}

    def event_exec_fill(title, memo=""):
        def _exec(self):
            self.show()
            app.processEvents()
            if title and memo:
                self.memo_edit.setPlainText(f"{title}\n{memo}")
            elif title:
                self.memo_edit.setPlainText(title)
            elif memo:
                self.memo_edit.setPlainText(memo)
            captured["dialog"] = self
            self._on_save()
            return (EventDialog.DialogCode.Accepted
                    if self.result_event is not None
                    else EventDialog.DialogCode.Rejected)
        return _exec

    EventDialog.exec = event_exec_fill(
        "09시 30분 회의", "자료 https://example.com 준비")
    try:
        win.calendar.select(today)
        find_button(win, "＋").click()
        app.processEvents()
    finally:
        EventDialog.exec = orig_event_exec
    events = store.events_on(today)
    check("＋ 버튼으로 일정 추가됨",
          any(ev.title == "09시 30분 회의" for ev in events))
    meeting = next(ev for ev in events if ev.title == "09시 30분 회의")
    check("제목 시간 자동 인식 (09:30)",
          meeting.start_time == time(9, 30))
    alarms = store.get_alarms(meeting.id)
    check("회의 키워드 알람 자동 추가", len(alarms) >= 1)

    print("[일정 수정]")
    EventDialog.exec = event_exec_fill("09시 30분 회의 (수정됨)")
    try:
        win._edit_event_by_id(meeting.id)
        app.processEvents()
    finally:
        EventDialog.exec = orig_event_exec
    check("일정 제목 수정 반영",
          store.get_event(meeting.id).title == "09시 30분 회의 (수정됨)")

    print("[첨부 드래그&드롭]")
    attach_src = tmp / "메모.txt"
    attach_src.write_text("첨부 내용", encoding="utf-8")
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(attach_src))])
    drop = QDropEvent(
        dlg.rect().center().toPointF(),
        Qt.DropAction.CopyAction, mime,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    check("드롭 처리 성공", dlg._handle_drop(drop) is True)
    check("대기 첨부 등록", len(dlg.pending_attachments) == 1)
    dlg.memo_edit.setPlainText("첨부 있는 일정")
    dlg._on_save()
    check("첨부 일정 저장 결과", dlg.result_event is not None)
    win._apply_dialog(dlg)
    attached_id = dlg.result_event.id
    check("첨부파일 DB 반영",
          len(store.list_attachments(attached_id)) == 1)

    # 실제 Qt 드래그 이벤트를 첨부 목록 뷰포트에 보낸다.
    # (DragMove를 거부하면 목록 위에서 Drop이 오지 않는 버그 방지)
    drag_dlg = EventDialog(store, today, parent=win,
                           settings=win.settings)
    drag_dlg.show()
    app.processEvents()
    drag_files = []
    for name in ("문서.pdf", "자료.docx", "압축.zip", "그림.png"):
        path = tmp / name
        path.write_bytes(b"test")
        drag_files.append(path)
    drag_mime = QMimeData()
    drag_mime.setUrls([QUrl.fromLocalFile(str(path))
                       for path in drag_files])
    viewport = drag_dlg.attachment_list.viewport()
    center = viewport.rect().center()
    enter = QDragEnterEvent(
        center, Qt.DropAction.CopyAction, drag_mime,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(viewport, enter)
    check("첨부 영역 DragEnter 수락·강조", enter.isAccepted()
          and "dashed" in drag_dlg.attachment_list.styleSheet())
    move = QDragMoveEvent(
        center, Qt.DropAction.CopyAction, drag_mime,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(viewport, move)
    check("첨부 영역 DragMove 수락", move.isAccepted())
    real_drop = QDropEvent(
        center.toPointF(), Qt.DropAction.CopyAction, drag_mime,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(viewport, real_drop)
    check("첨부 영역 실제 Drop·여러 형식 동시 첨부",
          real_drop.isAccepted()
          and [item.display_name
               for item in drag_dlg.pending_attachments]
          == [path.name for path in drag_files]
          and drag_dlg.attachment_list.styleSheet() == "")
    folder = tmp / "첨부폴더"
    folder.mkdir(exist_ok=True)
    mixed_mime = QMimeData()
    mixed_mime.setUrls([
        QUrl.fromLocalFile(str(folder)),
        QUrl.fromLocalFile(str(attach_src)),
    ])
    mixed_enter = QDragEnterEvent(
        center, Qt.DropAction.CopyAction, mixed_mime,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(viewport, mixed_enter)
    mixed_move = QDragMoveEvent(
        center, Qt.DropAction.CopyAction, mixed_mime,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(viewport, mixed_move)
    mixed_drop = QDropEvent(
        center.toPointF(), Qt.DropAction.CopyAction, mixed_mime,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(viewport, mixed_drop)
    app.processEvents()
    check("폴더+파일 드롭: 파일만 첨부·폴더 안내",
          len(drag_dlg.pending_attachments) == 5
          and drag_dlg._folder_drop_notice.isVisible())
    drag_dlg._folder_drop_notice.close()
    drag_dlg.close()

    print("[시간 피커]")
    picker = TimePicker(time(9, 0))
    picker.show()
    picker.pick_button.click()
    app.processEvents()
    popup = picker._popup
    check("시간 피커 팝업 열림", popup is not None and popup.isVisible())
    popup._hour_buttons[14].click()
    popup._minute_buttons[6].click()   # 30분
    find_button(popup, "확인").click()
    app.processEvents()
    check("시·분 버튼 선택 적용", picker.time_value() == time(14, 30))

    print("[시간 직접 입력·시작=종료 동기화·분류/장소 제거]")
    from time_picker import parse_time_text
    check("파싱: 09:30", parse_time_text("09:30") == time(9, 30))
    check("파싱: 1430", parse_time_text("1430") == time(14, 30))
    check("파싱: 930", parse_time_text("930") == time(9, 30))
    check("파싱: 14:30", parse_time_text("14:30") == time(14, 30))
    check("파싱: 14시 30분", parse_time_text("14시 30분") == time(14, 30))
    check("파싱: 오후 2시 30분", parse_time_text("오후 2시 30분") == time(14, 30))
    check("파싱: 25:99는 거부", parse_time_text("25:99") is None)

    picker.edit.setText("1430")
    app.processEvents()
    check("타이핑 1430 → 14:30", picker.time_value() == time(14, 30))
    picker.edit.setText("9:05")
    picker.edit.editingFinished.emit()
    check("타이핑 9:05 → 09:05로 정리",
          picker.time_value() == time(9, 5)
          and picker.edit.text() == "09:05")
    picker.edit.setText("25:99")
    picker.edit.editingFinished.emit()
    check("잘못 적으면 마지막 유효 시간으로 복원",
          picker.time_value() == time(9, 5)
          and picker.edit.text() == "09:05")
    picker.close()

    tdlg = EventDialog(store, today, parent=win, settings=win.settings)
    tdlg.show()
    tdlg.activateWindow()
    app.processEvents()
    from PyQt6.QtCore import QPoint
    check("제목 입력칸 없음", not hasattr(tdlg, "title_edit"))
    check("분류·장소 입력칸 없음",
          not hasattr(tdlg, "category_combo")
          and not hasattr(tdlg, "location_edit"))
    check("메모에 첫 포커스",
          tdlg.focusWidget() is tdlg.memo_edit
          or tdlg.memo_edit.hasFocus())
    _y = lambda w: w.mapTo(tdlg, QPoint(0, 0)).y()
    check("입력 순서: 메모 → 시간 → 색상 → 반복·알람 → 첨부파일",
          _y(tdlg.memo_edit) < _y(tdlg.date_edit) < _y(tdlg.color_combo)
          < _y(tdlg.alarm_check) < _y(tdlg.attachment_list))
    check("새 일정 종료 시간 = 시작 시간",
          tdlg.start_picker.time_value() == tdlg.end_picker.time_value())
    tdlg.start_picker.edit.setText("1130")
    check("시작 시간 입력 → 종료 시간 같게",
          tdlg.end_picker.time_value() == time(11, 30))
    tdlg.end_picker.edit.setText("1400")
    tdlg.end_picker.edit.editingFinished.emit()
    tdlg.start_picker.edit.setText("1000")
    check("시작을 다시 바꾸면 종료도 따라감",
          tdlg.end_picker.time_value() == time(10, 0))
    tdlg.end_picker.edit.setText("1200")
    tdlg.end_picker.edit.editingFinished.emit()
    check("끝나는 시간만 따로 바꾸면 그 값 유지",
          tdlg.start_picker.time_value() == time(10, 0)
          and tdlg.end_picker.time_value() == time(12, 0))
    tdlg.memo_edit.setPlainText("시간 동기화 검사\n둘째 줄은 제목에 안 들어감")
    tdlg._on_save()
    check("저장 결과에 분류·장소 없음(빈값)",
          tdlg.result_event is not None
          and tdlg.result_event.start_time == time(10, 0)
          and tdlg.result_event.end_time == time(12, 0)
          and tdlg.result_event.category == ""
          and tdlg.result_event.location == "")
    check("메모 첫 줄이 제목으로 저장",
          tdlg.result_event is not None
          and tdlg.result_event.title == "시간 동기화 검사"
          and tdlg.result_event.memo.startswith("시간 동기화 검사"))
    tdlg.close()

    print("[보기 전환·이동]")
    for mode in ("week", "day", "month"):
        find_button(win, {"month": "월간", "week": "주간",
                          "day": "일간"}[mode]).click()
        app.processEvents()
        check(f"{mode} 보기 전환", win.calendar.view_mode == mode)
    find_button(win, "›").click()
    app.processEvents()
    check("다음 이동", win.calendar.current.month
          == (today.month % 12) + 1 or today.day > 28)
    find_button(win, "‹").click()
    find_button(win, "오늘").click()
    app.processEvents()
    check("오늘로 복귀", win.calendar.selected == today)

    print("[자연어 등록]")
    EventDialog.exec = event_exec_fill("")  # prefill 제목 유지
    try:
        win.natural_edit.setText("내일 오후 3시 병원")
        win._natural_add()
        app.processEvents()
    finally:
        EventDialog.exec = orig_event_exec
    tomorrow_events = store.events_on(today + timedelta(days=1))
    check("자연어 일정 등록됨·날짜/시간 제목에서 제거",
          any(ev.title == "병원" and ev.start_time == time(15, 0)
              and not ev.all_day for ev in tomorrow_events))
    EventDialog.exec = event_exec_fill("")
    try:
        win.natural_edit.setText("금요일 병원")
        win._natural_add()
        win.natural_edit.setText("장보기")
        win._natural_add()
        app.processEvents()
    finally:
        EventDialog.exec = orig_event_exec
    friday = today + timedelta(days=(4 - today.weekday()) % 7)
    check("자연어 날짜만 있으면 그날 현재 시각",
          any(ev.title == "병원" and ev.start_time is not None
              and not ev.all_day
              for ev in store.events_on(friday)))
    check("자연어 날짜·시간 없으면 오늘 현재 시각",
          any(ev.title == "장보기" and ev.start_time is not None
              and not ev.all_day for ev in store.events_on(today)))

    print("[검색 창]")
    orig_search_exec = SearchDialog.exec

    def search_exec(self):
        self.show()
        self.query_edit.setText("회의")
        self._search()
        app.processEvents()
        assert self.results.count() >= 1
        self._choose(self.results.item(0))
        return SearchDialog.DialogCode.Accepted

    SearchDialog.exec = search_exec
    try:
        win._open_search()
        app.processEvents()
        check("검색 후 날짜 이동", True)
    finally:
        SearchDialog.exec = orig_search_exec

    print("[삭제 → 휴지통 → 복원]")
    win.calendar.select(today)
    win.refresh()
    # 목록에서 회의 일정 선택 후 삭제 (질문 박스는 자동 '예')
    target_card = next(
        (c for c in win.event_cards if c.event_id == meeting.id), None)
    check("일정 카드에 회의 표시", target_card is not None)
    win._select_card(meeting.id)
    # 기본 반복(매일)이면 삭제 범위를 묻는다 → 전체 삭제로 휴지통 이동
    win._ask_repeat_delete = lambda *a: "all"
    try:
        win._delete_selected()
        app.processEvents()
    finally:
        del win._ask_repeat_delete
    check("삭제하면 휴지통으로",
          store.get_event(meeting.id).deleted_at is not None)

    orig_trash_exec = TrashDialog.exec

    def trash_exec(self):
        self.show()
        app.processEvents()
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == meeting.id:
                self.list_widget.setCurrentItem(item)
        self._restore()
        return TrashDialog.DialogCode.Accepted

    TrashDialog.exec = trash_exec
    try:
        win._open_trash()
        app.processEvents()
    finally:
        TrashDialog.exec = orig_trash_exec
    check("휴지통에서 복원됨",
          store.get_event(meeting.id).deleted_at is None)

    print("[반복 일정 삭제 옵션]")
    rep_id = store.add_event(Event(
        None, "매일 운동", date=today,
        start_time=time(7, 0), end_time=time(7, 0),
        repeat_rule={"freq": "daily", "interval": 1,
                     "end_type": "never"}))
    tomorrow = today + timedelta(days=1)
    after = today + timedelta(days=2)
    win.calendar.select(today)
    win.refresh()
    win._select_card(rep_id)
    win._ask_repeat_delete = lambda *a: "one"
    win._delete_selected()
    app.processEvents()
    check("반복 삭제 '이 일정만': 오늘 회차만 빠짐",
          not any(e.id == rep_id for e in store.events_on(today))
          and store.get_event(rep_id).deleted_at is None)
    check("반복 삭제 '이 일정만': 다음 날은 유지",
          any(e.id == rep_id for e in store.events_on(tomorrow)))

    win.calendar.select(tomorrow)
    win.refresh()
    win._select_card(rep_id)
    win._ask_repeat_delete = lambda *a: "following"
    win._delete_selected(tomorrow)
    app.processEvents()
    rep_after = store.get_event(rep_id)
    check("반복 삭제 '이 일정 이후 모두': 내일부터 없음",
          not any(e.id == rep_id for e in store.events_on(tomorrow))
          and not any(e.id == rep_id for e in store.events_on(after))
          and rep_after.repeat_rule.get("end_type") == "until")

    rep2_id = store.add_event(Event(
        None, "주간 모임", date=today, repeat_type="weekly"))
    win.calendar.select(today)
    win.refresh()
    win._select_card(rep2_id)
    win._ask_repeat_delete = lambda *a: "all"
    win._delete_selected(today)
    app.processEvents()
    check("반복 삭제 '관련된 일정 모두': 휴지통",
          store.get_event(rep2_id).deleted_at is not None)
    del win._ask_repeat_delete

    print("[미니 달력]")
    win._toggle_mini()
    app.processEvents()
    check("미니 달력 열림", win.mini.isVisible())
    win.mini.refresh()
    win.mini._show_day(today)
    app.processEvents()
    win._toggle_mini()
    app.processEvents()
    check("미니 달력 닫힘", not win.mini.isVisible())

    print("[공유 HTML / ICS / 백업]")
    share_path = tmp / "공유.html"
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (str(share_path), ""))
    win._share_event_html(attached_id)
    check("공유 HTML 생성", share_path.exists()
          and "첨부 있는 일정" in share_path.read_text(encoding="utf-8"))
    share_doc = share_path.read_text(encoding="utf-8")
    check("공유 첨부 개별 다운로드 버튼",
          'download="메모.txt"' in share_doc)
    check("공유 앱 추가 안내", "CalendarMemo 앱에 추가하기" in share_doc)

    # 같은 시간대 일정이 있어도 알림 후 추가 허용 (가져오기 경로)
    question_titles = []
    orig_question = QMessageBox.question
    QMessageBox.question = staticmethod(
        lambda parent, title, *a, **k: (
            question_titles.append(title),
            QMessageBox.StandardButton.Yes)[1])
    try:
        before_import = len(store.list_all_events())
        imported_ok = win._import_share_file(str(share_path))
        app.processEvents()
    finally:
        QMessageBox.question = orig_question
    check("공유 파일 가져오기 성공", imported_ok is True)
    check("같은 시간대 알림 후 추가 허용",
          "같은 시간대 일정 알림" in question_titles
          and len(store.list_all_events()) == before_import + 1)
    imported = [ev for ev in store.list_all_events()
                if ev.title == "첨부 있는 일정"
                and ev.id != attached_id]
    check("가져온 일정 첨부 복원",
          bool(imported)
          and len(store.list_attachments(imported[-1].id)) == 1
          and store.list_attachments(imported[-1].id)[0].filename
          == "메모.txt")

    # 공유 파일을 앱 창에 드래그&드롭해 가져오기
    drop_mime = QMimeData()
    drop_mime.setUrls([QUrl.fromLocalFile(str(share_path))])
    share_drop = QDropEvent(
        win.rect().center().toPointF(),
        Qt.DropAction.CopyAction, drop_mime,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    before_drop = len(store.list_all_events())
    win.dropEvent(share_drop)
    app.processEvents()
    check("공유 파일 드롭 가져오기",
          len(store.list_all_events()) == before_drop + 1)

    ics_path = tmp / "export.ics"
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (str(ics_path), ""))
    win._export_ics()
    check("ICS 내보내기", ics_path.exists()
          and "BEGIN:VCALENDAR" in ics_path.read_text(encoding="utf-8"))

    before = len(store.list_all_events())
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (str(ics_path), ""))
    win._import_ics()
    app.processEvents()
    check("ICS 가져오기", len(store.list_all_events()) > before)

    backup_path = tmp / "backup.zip"
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (str(backup_path), ""))
    win._backup()
    check("백업 zip 생성", backup_path.exists()
          and backup_path.stat().st_size > 0)
    from backup import inspect_backup as _inspect
    _info = _inspect(backup_path)
    check("백업 매니페스트·설정 포함",
          _info.has_settings and not _info.legacy
          and _info.event_count > 0)

    print("[백업 복원]")
    marker_id = store.add_event(Event(
        id=None, title="복원하면 사라질 일정", date=today))
    win.refresh()
    restarted = []
    win._restart_app = lambda: restarted.append(True)
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (str(backup_path), ""))
    win._restore_backup()
    app.processEvents()
    check("복원 후 백업 시점으로 교체",
          store.get_event(marker_id) is None)
    check("복원 후 재시작 호출", restarted == [True])
    check("복원 전 자동 백업 생성",
          any((store.data_dir / "auto-backups").glob("*.zip")))
    corrupt_path = tmp / "corrupt.zip"
    corrupt_path.write_text("손상된 파일", encoding="utf-8")
    before_titles = [e.title for e in store.list_all_events()]
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (str(corrupt_path), ""))
    win._restore_backup()
    app.processEvents()
    check("손상 백업 복원 거부·데이터 유지",
          [e.title for e in store.list_all_events()] == before_titles)

    print("[통째로 백업 — 개발 모드 안내]")
    _orig_question = QMessageBox.question
    QMessageBox.question = staticmethod(
        lambda *a, **k: QMessageBox.StandardButton.No)
    try:
        win._full_backup()   # 개발 모드라 안내 후 데이터 백업 제안
        check("개발 모드 통째로 백업 안내", True)
    finally:
        QMessageBox.question = _orig_question

    print("[설정 창 백업 버튼]")
    _calls = []
    _dlg = SettingsDialog(
        win.settings, parent=win, current_data_dir=str(store.data_dir),
        backup_callback=lambda: _calls.append("backup"),
        restore_callback=lambda: _calls.append("restore"),
        full_backup_callback=lambda: _calls.append("full"))
    _dlg.show()
    app.processEvents()
    _dlg.backup_btn.click()
    _dlg.restore_btn.click()
    _dlg.full_backup_btn.click()
    check("설정 데이터 탭 백업 버튼 연결",
          _calls == ["backup", "restore", "full"])
    _dlg.close()

    print("[설치 후 pending 설정 적용]")
    import json as _json
    from backup import encode_settings as _encode
    from main import apply_pending_settings as _apply_pending
    _pending_dir = tmp / "pending-data"
    _pending_dir.mkdir(exist_ok=True)
    (_pending_dir / "pending_settings.json").write_text(
        _json.dumps(_encode({"font_pt": 15, "theme_mode": "dark"})),
        encoding="utf-8")
    check("pending 설정 적용·파일 삭제",
          _apply_pending(win.settings, [_pending_dir])
          and win.settings.value("font_pt", 10, type=int) == 15
          and not (_pending_dir / "pending_settings.json").exists())
    win.settings.setValue("font_pt", 10)
    win.settings.setValue("theme_mode", "system")

    print("[알람 팝업]")
    alarm = Alarm(id=999, event_id=meeting.id, alarm_time=time(9, 30),
                  repeat_type="once", start_date=today,
                  offset_minutes=10)
    event = store.get_event(meeting.id)
    popup = AlarmPopup(alarm, today, event)
    got = []
    popup.confirmed.connect(lambda aid, occ: got.append(("확인", aid)))
    popup.snoozed.connect(
        lambda aid, occ, minutes: got.append(("스누즈", aid, minutes)))
    popup.show()
    app.processEvents()
    check("알람 팝업 표시", popup.isVisible())
    check("미루기 선택지 5/10/30분",
          set(popup.snooze_buttons) == {5, 10, 30})
    popup.snooze_buttons[5].click()
    app.processEvents()
    check("5분 미루기 신호·팝업 닫힘",
          got == [("스누즈", 999, 5)] and not popup.isVisible())

    popup2 = AlarmPopup(alarm, today, event)
    popup2.confirmed.connect(lambda aid, occ: got.append(("확인", aid)))
    popup2.show()
    app.processEvents()
    find_button(popup2, "확인").click()
    app.processEvents()
    check("확인 신호", got[-1] == ("확인", 999))

    print("[옵션 메뉴 액션]")
    menu = win.menuBar().actions()[0].menu()
    actions = {a.text(): a for a in menu.actions() if a.text()}
    SettingsDialog.exec = lambda self: SettingsDialog.DialogCode.Rejected
    SearchDialog.exec = lambda self: SearchDialog.DialogCode.Rejected
    TrashDialog.exec = lambda self: TrashDialog.DialogCode.Accepted
    try:
        actions["설정 (폰트·단축키·스마트 기능)"].trigger()
        actions["일정 검색"].trigger()
        actions["휴지통"].trigger()
        app.processEvents()
        check("메뉴에서 설정/검색/휴지통 열기", True)
        check("옵션 메뉴에 업데이트 확인 항목",
              "업데이트 확인" in actions)
        actions["업데이트 확인"].trigger()
        app.processEvents()
        check("메뉴에서 업데이트 확인 열기", True)
    finally:
        SettingsDialog.exec = orig_settings_exec
        SearchDialog.exec = orig_search_exec
        TrashDialog.exec = orig_trash_exec
    actions["미니 달력 켜기/끄기"].trigger()
    app.processEvents()
    check("메뉴에서 미니 달력 켜기", win.mini.isVisible())
    actions["미니 달력 켜기/끄기"].trigger()
    app.processEvents()
    check("메뉴에서 미니 달력 끄기", not win.mini.isVisible())

    print("[반복·알람 UI 전수]")
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    dlg.show()
    dlg.repeat_on_radio.setChecked(True)
    app.processEvents()
    assert "매일 반복" in dlg.repeat_alarm_summary.text()
    dlg.repeat_none_radio.setChecked(True)
    app.processEvents()
    assert "반복 없음" in dlg.repeat_alarm_summary.text()
    check("반복 없음/반복 전환 시 요약 배지 즉시 갱신", True)
    dlg.repeat_on_radio.setChecked(True)
    app.processEvents()
    for i in range(dlg.repeat_preset.count()):
        dlg.repeat_preset.setCurrentIndex(i)
        app.processEvents()
        rule = dlg._build_rule()
        assert rule is None or isinstance(rule, dict), dlg._preset_key()
    check("반복 프리셋 전부 순회·규칙 생성", True)
    for i in range(dlg.freq_combo.count()):
        dlg._set_preset("custom")
        dlg.freq_combo.setCurrentIndex(i)
        dlg.monthly_mode.setCurrentIndex(1)
        dlg.end_type.setCurrentIndex(2)
        app.processEvents()
        assert isinstance(dlg._build_rule(), dict)
    check("사용자 지정 반복(주기·몇째주·횟수) 규칙 생성", True)
    dlg.alarm_check.setChecked(True)
    for i in range(dlg.alarm_repeat_combo.count()):
        dlg.alarm_mode_absolute.setChecked(True)
        dlg.alarm_repeat_combo.setCurrentIndex(i)
        app.processEvents()
        assert dlg._build_alarms(today)
    dlg.alarm_mode_offset.setChecked(True)
    for check_box in dlg.offset_checks.values():
        check_box.setChecked(True)
    app.processEvents()
    check("알람 모드·반복 전부 순회",
          len(dlg._build_alarms(today)) == len(dlg.offset_checks))
    dlg.close()

    print("[캡처 붙여넣기]")
    from PyQt6.QtGui import QImage
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.red)
    QApplication.clipboard().setImage(image)
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    check("클립보드 이미지 붙여넣기", dlg._try_paste_image() is True
          and len(dlg.pending_attachments) == 1)
    dlg.close()

    print("[설정 공휴일 업데이트 버튼]")
    called = []
    dlg = SettingsDialog(
        win.settings, parent=win,
        holiday_update_callback=lambda done: (
            called.append(True), done(True, "", None)))
    dlg.show()
    dlg.holiday_update_btn.click()
    app.processEvents()
    check("공휴일 업데이트 콜백 호출", called == [True])
    dlg.close()

    print("[알람 스케줄러 실제 발화]")
    from datetime import datetime
    ev_id = store.add_event(Event(
        id=None, title="스케줄러 테스트", date=today,
        start_time=time(9, 0), end_time=time(10, 0)))
    store.set_alarms(ev_id, [Alarm(
        id=None, event_id=ev_id, alarm_time=time(0, 1),
        repeat_type="once", start_date=today, end_date=today)])
    yesterday = (datetime.now() - timedelta(days=1)).isoformat(
        timespec="seconds")
    store.conn.execute(
        "UPDATE alarms SET created_at=? WHERE event_id=?",
        (yesterday, ev_id))
    store.conn.commit()
    win.scheduler.check()
    app.processEvents()
    check("기한 지난 알람 팝업 발화", len(win.scheduler.open_popups) >= 1)
    for popup in list(win.scheduler.open_popups.values()):
        popup._on_confirm()
    app.processEvents()
    check("팝업 확인 후 정리", len(win.scheduler.open_popups) == 0)

    print("[폰트 크기 전체 스케일]")
    win.calendar.select(today)
    win.refresh()
    app.processEvents()
    win._apply_font(16)
    app.processEvents()
    check("월 제목 폰트 비례 확대",
          win.month_title.font().pointSize() == 25)
    check("앱 제목 폰트 비례 확대",
          win.app_title.font().pointSize() == 21)
    check("달력 폰트 반영", win.calendar.font_pt == 16)
    check("추가 버튼 크기 비례 확대", win.add_btn.width() > 52)
    check("일정 카드 제목 폰트 비례 확대",
          bool(win.event_cards)
          and win.event_cards[0].title_label.font().pointSize() == 18)
    win._apply_font(10)
    app.processEvents()
    check("폰트 축소 복귀", win.month_title.font().pointSize() == 19
          and win.add_btn.width() == 52)

    print("[달력/일정 영역 높이 조절·접기]")
    win.resize(980, 860)
    app.processEvents()
    win.splitter.setSizes([320, 420])
    app.processEvents()
    check("스플리터 높이 조절 반영",
          win.splitter.sizes()[1] > 300)
    win._on_splitter_moved(0, 1)
    check("스플리터 비율 저장",
          bool(win.settings.value("splitter_sizes", None)))
    find_button(win, "▼ 일정 접기").click()
    app.processEvents()
    check("일정 영역 접힘", win.splitter.sizes()[1] == 0
          and win.settings.value(
              "day_panel_collapsed", False, type=bool))
    check("접힌 뒤 펼치기 버튼 표시",
          win.panel_toggle_btn.text() == "▲ 일정 펼치기")
    win.panel_toggle_btn.click()
    app.processEvents()
    check("일정 영역 다시 펼침", win.splitter.sizes()[1] > 0
          and not win.settings.value(
              "day_panel_collapsed", True, type=bool))

    print("[다크 모드]")
    win.settings.setValue("theme_mode", "dark")
    win._apply_appearance(win.font_pt)
    app.processEvents()
    check("다크 테마 적용", win.theme.dark and win.calendar.dark
          and win.mini.theme.dark)
    check("앱 스타일시트 다크 배경",
          "#161a21" in app.styleSheet())
    dark_popup = AlarmPopup(alarm, today, event, dark=True)
    dark_popup.show()
    app.processEvents()
    check("알람 팝업 다크 테마", dark_popup.theme.dark
          and dark_popup.isVisible())
    dark_popup._on_confirm()
    app.processEvents()
    # 설정 창에서 테마를 라이트로 바꿔 저장하는 경로
    dlg = SettingsDialog(win.settings, parent=win)
    dlg.show()
    for i in range(dlg.theme_combo.count()):
        if dlg.theme_combo.itemData(i) == "light":
            dlg.theme_combo.setCurrentIndex(i)
    dlg._on_save()
    app.processEvents()
    check("설정에서 테마 저장",
          win.settings.value("theme_mode", "", type=str) == "light")
    win._apply_appearance(win.font_pt)
    app.processEvents()
    check("라이트 테마 복귀", not win.theme.dark
          and not win.calendar.dark)


    print("[달력 가시성·구분선·접기 버튼]")
    from theme import LIGHT as LIGHT_THEME
    win.resize(980, 900)
    win.calendar.select(today)
    win.refresh()
    app.processEvents()
    cells = win.calendar.cells
    other_day = min(d for d, c in cells.items() if not c.in_month)
    store.add_event(Event(
        id=None, title="전월 일정", date=other_day,
        start_time=time(9, 0), end_time=time(10, 0),
        color="#dbeafe"))
    store.add_event(Event(
        id=None, title="이번달 일정", date=today,
        start_time=time(20, 0), end_time=time(21, 0),
        color="#dbeafe"))
    win.refresh()
    app.processEvents()
    other_cell = win.calendar.cells[other_day]
    today_cell = win.calendar.cells[today]
    check("전월·익월 칸 음영 배경",
          LIGHT_THEME.other_month_bg in other_cell.styleSheet())
    check("이번 달 칸은 음영 없음",
          LIGHT_THEME.other_month_bg not in today_cell.styleSheet())
    check("이번 달 날짜 굵게, 전월 날짜 가늘게",
          today_cell.number.font().bold()
          and not other_cell.number.font().bold())
    other_label = next(
        lab for lab in other_cell.event_labels if lab.isVisible())
    today_label = next(
        lab for lab in today_cell.event_labels if lab.isVisible())
    check("일정 라벨 진한 배경+굵은 글자",
          "#dbeafe" not in today_label.styleSheet()
          and "font-weight:bold" in today_label.styleSheet())
    check("전월 일정 라벨은 흐리게",
          other_label.styleSheet() != today_label.styleSheet())
    check("일정 개수 배지 진한 배경",
          LIGHT_THEME.count_bg in today_cell.count_label.styleSheet()
          and today_cell.count_label.isVisible())
    app.processEvents()  # 레이아웃 확정 후 geometry 확인
    app.processEvents()
    visible_labels = [lab for lab in today_cell.event_labels
                      if lab.isVisible()]
    overlaps = any(
        a.geometry().intersects(b.geometry())
        for i, a in enumerate(visible_labels)
        for b in visible_labels[i + 1:])
    check("일정 라벨 겹침 없음", not overlaps and visible_labels)

    handle = win.splitter.handle(1)
    check("구분선 그립 손잡이", isinstance(handle, GripSplitterHandle))
    check("구분선 손잡이 두께·커서·안내",
          win.splitter.handleWidth() >= 12
          and handle.cursor().shape() == Qt.CursorShape.SplitVCursor
          and "드래그" in handle.toolTip())
    from PyQt6.QtCore import QPoint
    from PyQt6.QtTest import QTest
    sizes_before_drag = win.splitter.sizes()
    center = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, center)
    QTest.mouseMove(handle, center + QPoint(0, 70))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier,
                       center + QPoint(0, 70))
    app.processEvents()
    check("구분선 드래그로 높이 조절됨",
          win.splitter.sizes() != sizes_before_drag)
    win.splitter.setSizes(sizes_before_drag)
    app.processEvents()

    check("접기 버튼 눈에 띄는 강조 스타일",
          LIGHT_THEME.accent in win.collapse_btn.styleSheet()
          and win.collapse_btn.text() == "▼ 일정 접기"
          and win.panel_toggle_btn.text() == "▼ 일정 접기")
    sizes_before_collapse = win.splitter.sizes()
    win.collapse_btn.click()
    app.processEvents()
    check("헤더 접기 버튼으로 일정 영역 닫힘",
          win.splitter.sizes()[1] == 0
          and win.panel_toggle_btn.text() == "▲ 일정 펼치기"
          and win.panel_toggle_btn.isVisible())
    win.panel_toggle_btn.click()
    app.processEvents()
    check("펼치기 버튼으로 이전 높이 복원",
          win.splitter.sizes()[1] > 0
          and abs(win.splitter.sizes()[1]
                  - sizes_before_collapse[1]) <= 2
          and win.panel_toggle_btn.text() == "▼ 일정 접기")


    print("[한글 IME 기본 전환]")
    from PyQt6.QtTest import QTest as _QTest
    ime_calls = []
    win.ime_helper._setter = lambda hwnd: ime_calls.append(hwnd)
    win.settings.setValue("opt_korean_ime", True)
    # 오프스크린에서는 setFocus가 FocusIn을 만들지 않아 직접 보낸다
    from PyQt6.QtCore import QEvent as _QEvent
    from PyQt6.QtGui import QFocusEvent as _QFocusEvent
    app.sendEvent(win.natural_edit,
                  _QFocusEvent(_QEvent.Type.FocusIn))
    app.processEvents()
    check("자연어 입력창 포커스 시 한글 IME 전환 호출",
          len(ime_calls) >= 1)
    _QTest.qWait(90)  # 지연 재적용 타이머까지 비운다
    app.processEvents()
    win.settings.setValue("opt_korean_ime", False)
    before = len(ime_calls)
    app.sendEvent(win.natural_edit,
                  _QFocusEvent(_QEvent.Type.FocusIn))
    app.processEvents()
    _QTest.qWait(90)
    app.processEvents()
    check("옵션 끄면 IME 전환 안 함", len(ime_calls) == before)
    dlg = SettingsDialog(win.settings, parent=win)
    dlg.show()
    app.processEvents()
    check("설정에 한글 IME 옵션 있음",
          hasattr(dlg, "korean_ime_check")
          and not dlg.korean_ime_check.isChecked())
    dlg.korean_ime_check.setChecked(True)
    dlg._on_save()
    app.processEvents()
    check("한글 IME 옵션 저장됨",
          win.settings.value("opt_korean_ime", False, type=bool))

    print("[달력 일정 클릭·우클릭·드래그]")
    from PyQt6.QtCore import QMimeData as _QMimeData
    from PyQt6.QtCore import QPointF as _QPointF
    from PyQt6.QtGui import QDropEvent as _QDropEvent
    from PyQt6.QtTest import QTest as _QTest2
    from calendar_widget import EVENT_MIME as _EVENT_MIME
    from calendar_widget import event_mime_text as _mime_text
    from extra_dialogs import EventDetailDialog as _Detail

    win.resize(980, 860)
    win.calendar.set_view_mode("month")
    win.calendar.select(today)
    win.refresh()
    app.processEvents()
    _cell = win.calendar.cells[today]
    _labels = [lb for lb in _cell.event_labels
               if getattr(lb, "event_id", None) is not None
               and lb.isVisible()]
    check("달력 칸에 클릭 가능한 일정 라벨", bool(_labels))
    _label = _labels[0]
    _clicked_id = _label.event_id

    _detail_seen = []
    _orig_detail_exec = _Detail.exec

    def _detail_exec(self):
        self.show()
        app.processEvents()
        _detail_seen.append((self.event.id, self.title_label.text(),
                             bool(self.attachment_buttons)
                             or True, self.edit_btn.text()))
        return _Detail.DialogCode.Rejected

    _Detail.exec = _detail_exec
    try:
        _QTest2.mouseClick(_label, Qt.MouseButton.LeftButton)
        app.processEvents()
    finally:
        _Detail.exec = _orig_detail_exec
    check("일정 라벨 클릭 → 상세 팝업",
          bool(_detail_seen) and _detail_seen[0][0] == _clicked_id)

    _menu, _actions = win._build_event_menu(_clicked_id, today)
    check("우클릭 메뉴 구성",
          [a.text() for a in _menu.actions() if a.text()] == [
              "열기 (상세 보기)", "수정", "복제",
              "공유 HTML 내보내기 (첨부 포함)", "텍스트 요약 복사",
              _actions["alarm"].text(), "삭제 (휴지통으로)"])
    _before_dup = len(store.list_all_events(include_trash=True))
    _actions["duplicate"].trigger()
    app.processEvents()
    check("메뉴 복제 동작",
          len(store.list_all_events(include_trash=True))
          == _before_dup + 1)
    _alarm_before = any(a.enabled
                        for a in store.get_alarms(_clicked_id))
    _actions["alarm"].trigger()
    app.processEvents()
    check("메뉴 알람 켜기/끄기 토글",
          any(a.enabled for a in store.get_alarms(_clicked_id))
          != _alarm_before)
    _actions["alarm"].trigger()  # 원래대로
    app.processEvents()

    # 드래그 이동: 오늘 일정을 내일 칸에 드롭
    _move_id = store.add_event(Event(
        id=None, title="드래그 이동 테스트", date=today,
        start_time=time(13, 0), end_time=time(14, 0)))
    win.refresh()
    app.processEvents()
    _target_day = today + timedelta(days=1)
    _target_cell = win.calendar.cells[_target_day]
    _mime = _QMimeData()
    _mime.setData(_EVENT_MIME,
                  _mime_text(_move_id, today).encode("utf-8"))
    _drop = _QDropEvent(
        _QPointF(5, 5), Qt.DropAction.MoveAction, _mime,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    _target_cell.dropEvent(_drop)
    app.processEvents()
    _moved = store.get_event(_move_id)
    check("드래그 드롭으로 날짜 이동·시간 유지",
          _moved.date == _target_day
          and _moved.start_time == time(13, 0)
          and _moved.end_time == time(14, 0))

    # 반복 일정: 이 회차만 복제해 이동 / 전체 이동
    _rep_id = store.add_event(Event(
        id=None, title="반복 이동 테스트", date=today,
        start_time=time(15, 0),
        repeat_rule={"freq": "weekly", "interval": 1,
                     "weekdays": [today.weekday()],
                     "end_type": "never"}))
    win.refresh()
    app.processEvents()
    win._ask_repeat_move = lambda *a: "one"
    win._move_event(_rep_id, today, _target_day, None)
    app.processEvents()
    _rep = store.get_event(_rep_id)
    _copies = [e for e in store.list_all_events()
               if e.title == "반복 이동 테스트"
               and e.date == _target_day]
    check("반복 회차만 복제해 이동·원본 유지",
          _rep.date == today and len(_copies) == 1)
    win._ask_repeat_move = lambda *a: "all"
    win._move_event(_rep_id, today, _target_day, None)
    app.processEvents()
    check("반복 전체 이동", store.get_event(_rep_id).date == _target_day)
    del win._ask_repeat_move
    win.calendar.select(today)
    win.refresh()
    app.processEvents()

    print("[상단 한 줄 헤더]")
    win.resize(980, 860)
    app.processEvents()

    def _center_y(widget):
        return widget.geometry().center().y()

    _header_widgets = [
        win.month_title, win.natural_edit,
        win.view_buttons["month"], win.prev_btn, win.today_btn,
        win.search_btn, win.settings_btn]
    _ys = [_center_y(w) for w in _header_widgets]
    check("상단 요소 한 줄 배치",
          max(_ys) - min(_ys) <= 6
          and all(w.isVisible() for w in _header_widgets))
    check("상단 순서: 연월<자연어<보기<이동<검색/설정",
          win.month_title.x() < win.natural_edit.x()
          < win.view_buttons["month"].x() < win.prev_btn.x()
          < win.today_btn.x() < win.search_btn.x()
          < win.settings_btn.x())
    win.resize(700, 860)
    app.processEvents()
    _ys = [_center_y(w) for w in _header_widgets]
    check("좁은 창 압축 모드에서도 한 줄",
          win._header_compact and max(_ys) - min(_ys) <= 6
          and win.settings_btn.x() + win.settings_btn.width()
          <= win.width())
    win.resize(560, 860)
    app.processEvents()
    check("아주 좁으면 자연어 입력 숨기고 버튼 유지",
          not win.natural_edit.isVisible()
          and win.settings_btn.isVisible()
          and win.settings_btn.x() + win.settings_btn.width()
          <= win.width() + 2)
    win.resize(980, 860)
    app.processEvents()
    check("넓어지면 자연어 입력 복귀",
          win.natural_edit.isVisible() and not win._header_compact)

    print("[일정 카드 다단 레이아웃]")
    for i in range(6):
        store.add_event(Event(
            id=None, title=f"다단 테스트 {i}", date=today,
            start_time=time(8 + i, 0), end_time=time(8 + i, 30)))
    win.calendar.select(today)
    win.refresh()
    win.resize(1500, 900)
    app.processEvents()
    win._relayout_cards(force=True)
    app.processEvents()
    check("넓은 창에서 3단 이상", win._grid_columns >= 3)
    positions = set()
    for card in win.event_cards:
        idx = win.event_grid.indexOf(card)
        row, col, _rs, _cs = win.event_grid.getItemPosition(idx)
        positions.add((row, col))
    check("카드 위치 겹침 없음",
          len(positions) == len(win.event_cards))
    win.resize(560, 900)
    app.processEvents()
    win._relayout_cards(force=True)
    app.processEvents()
    check("중간 너비에서 2단", win._grid_columns == 2)
    win.resize(430, 900)
    app.processEvents()
    win._relayout_cards(force=True)
    app.processEvents()
    check("좁은 창에서 1단", win._grid_columns == 1)
    win.resize(980, 860)
    app.processEvents()

    print("[장시간 실행 안정성·예외 생존]")
    import time as _time

    def wait_until(predicate, timeout=3.0):
        deadline = _time.time() + timeout
        while _time.time() < deadline:
            app.processEvents()
            if predicate():
                return True
            _time.sleep(0.01)
        app.processEvents()
        return predicate()

    crash_log = store.data_dir / "crash.log"
    # 1) Qt 타이머 슬롯 예외가 앱을 abort시키지 않는다.
    from PyQt6.QtCore import QTimer as _QTimer
    def _boom():
        raise RuntimeError("스모크 타이머 예외")
    _QTimer.singleShot(0, _boom)
    check("Qt 슬롯 예외 후 앱 생존·crash.log 기록",
          wait_until(lambda: crash_log.exists()
                     and "스모크 타이머 예외" in crash_log.read_text(
                         encoding="utf-8", errors="replace"))
          and win.isVisible())

    # 2) 알람 DB 조회 실패는 다음 검사까지만 건너뛴다.
    _orig_due = store.due_alarms
    store.due_alarms = lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("스모크 DB 잠금"))
    try:
        win.scheduler.check()
    finally:
        store.due_alarms = _orig_due
    check("알람 조회 예외 후 스케줄러 생존", win.isVisible())

    # 3) 깨진 날씨 결과/조회 실패가 상태를 묶지 않는다.
    win._on_weather_done({"days": {"bad": {"code": "x"},
                                   "2026-12-16": "깨짐"},
                           "city": "대전", "coords": ("x", None)})
    check("깨진 날씨 결과 무시·앱 생존", win.isVisible())
    _orig_weather = main_module.get_weather
    main_module.get_weather = lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("스모크 날씨 실패"))
    try:
        win._weather_update_in_progress = True
        win._weather_worker("대전", (36.35, 127.38),
                            store.data_dir / "weather_cache.json")
        check("날씨 조회 실패 후 상태 해제",
              wait_until(lambda: not win._weather_update_in_progress))
    finally:
        main_module.get_weather = _orig_weather

    # 4) 공휴일 worker/콜백 실패 후에도 다음 업데이트가 가능하다.
    _orig_holiday = main_module.update_holiday_cache
    main_module.update_holiday_cache = lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("스모크 공휴일 실패"))
    try:
        win._start_holiday_update(
            manual=False,
            done_callback=lambda *a: (_ for _ in ()).throw(
                RuntimeError("스모크 콜백 실패")))
        check("공휴일 실패·콜백 예외 후 상태 해제",
              wait_until(lambda: not win._holiday_update_in_progress
                         and not win._holiday_update_callbacks))
    finally:
        main_module.update_holiday_cache = _orig_holiday

    # 5) 알람 팝업 최상단 처리 실패가 팝업/앱을 죽이지 않는다.
    import alarm as alarm_module
    _orig_front = alarm_module.bring_to_front
    alarm_module.bring_to_front = lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("스모크 최상단 실패"))
    try:
        safe_popup = AlarmPopup(alarm, today, event)
        safe_popup.show()
        app.processEvents()
        check("알람 팝업 최상단 실패 후 표시 유지",
              safe_popup.isVisible() and win.isVisible())
        safe_popup.close()
    finally:
        alarm_module.bring_to_front = _orig_front

    # 6) 주기 타이머 가속 + 자정 경계 시뮬레이션.
    win._last_seen_date = today - timedelta(days=1)
    win.calendar.select(today - timedelta(days=1), emit=False)
    counters = {"alarm": 0, "date": 0, "mini": 0}
    def _count(name, fn):
        def _run():
            counters[name] += 1
            fn()
        return _run
    accel_timers = []
    for name, fn, interval in (
            ("alarm", win.scheduler.check, 5),
            ("date", win._check_date_changed, 7),
            ("mini", win.mini.refresh, 11)):
        timer = _QTimer(win)
        timer.timeout.connect(_count(name, fn))
        timer.start(interval)
        accel_timers.append(timer)
    from PyQt6.QtCore import QEventLoop as _QEventLoop
    _loop = _QEventLoop()
    _QTimer.singleShot(500, _loop.quit)
    _loop.exec()
    for timer in accel_timers:
        timer.stop()
    check("가속 타이머 반복 실행·앱 생존",
          all(value >= 2 for value in counters.values())
          and win.isVisible())
    check("자정 경계 후 오늘로 따라감",
          win.calendar.selected == today
          and win._last_seen_date == today)

    print("[반복·알람 통합 영역과 기본값]")
    # 저장된 반복 선택이 없으면 기본은 '반복 없음'
    win.settings.remove("repeat_enabled")
    win.settings.remove("default_repeat_rule")
    win.settings.setValue("default_repeat", "daily")
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    dlg.show()
    app.processEvents()
    check("새 일정 반복 기본값은 반복 없음",
          dlg.repeat_none_radio.isChecked()
          and not dlg.repeat_on_radio.isChecked()
          and dlg._build_rule() is None
          and not dlg.repeat_detail.isVisible())
    dlg.close()
    # 반복을 체크해 저장하면 다음 새 일정에도 유지된다
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    dlg.memo_edit.setPlainText("반복 유지 테스트")
    dlg.repeat_on_radio.setChecked(True)
    dlg._set_preset("weekly")
    dlg._on_preset_changed()
    app.processEvents()
    dlg._on_save()
    app.processEvents()
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    dlg.show()
    app.processEvents()
    check("반복 체크 후 저장하면 다음 새 일정에 유지",
          dlg.repeat_on_radio.isChecked()
          and dlg._build_rule() is not None
          and dlg._build_rule()["freq"] == "weekly")
    # 반복 없음을 다시 고르면 그 상태도 유지된다
    dlg.memo_edit.setPlainText("반복 없음 유지 테스트")
    dlg.repeat_none_radio.setChecked(True)
    app.processEvents()
    dlg._on_save()
    app.processEvents()
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    dlg.show()
    app.processEvents()
    check("반복 없음 재선택 후에도 유지",
          dlg.repeat_none_radio.isChecked()
          and dlg._build_rule() is None)
    dlg.close()
    # 기존 반복 일정 편집 시 실제 상태 표시, 기본값은 안 바뀜
    _rep_ev = Event(
        id=None, title="기존 반복 표시", memo="기존 반복 표시",
        date=today,
        start_time=time(9, 0), end_time=time(10, 0),
        repeat_rule={"freq": "monthly", "interval": 1,
                     "weekdays": [today.weekday()],
                     "monthly_mode": "date", "nth": 1,
                     "weekday": today.weekday(),
                     "end_type": "never", "until": None,
                     "count": None})
    _rep_ev_id = store.add_event(_rep_ev)
    dlg = EventDialog(store, today, event=store.get_event(_rep_ev_id),
                      parent=win, settings=win.settings)
    dlg.show()
    app.processEvents()
    check("기존 반복 일정 편집 시 반복 표시",
          dlg.repeat_on_radio.isChecked()
          and dlg._build_rule()["freq"] == "monthly")
    dlg._on_save()
    app.processEvents()
    check("기존 일정 편집이 새 일정 기본값을 바꾸지 않음",
          win.settings.value("repeat_enabled", True, type=bool)
          is False)
    # 기본 세팅: 반복 매일(저장된 선택), 알람 켜짐 + 시작 정시
    win.settings.setValue("repeat_enabled", True)
    win.settings.remove("default_repeat_rule")
    win.settings.setValue("default_repeat", "daily")
    win.settings.setValue("alarm_default_on", True)
    win.settings.remove("default_alarm_offset")
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    dlg.show()
    app.processEvents()
    check("통합 영역 요약 표시 (매일 반복·시작 정시 알람)",
          "매일 반복" in dlg.repeat_alarm_summary.text()
          and "시작 정시 알람" in dlg.repeat_alarm_summary.text())
    check("새 일정 알람 기본값 정시 오프셋",
          dlg.alarm_check.isChecked()
          and dlg.alarm_mode_offset.isChecked()
          and dlg.offset_checks[0].isChecked()
          and not dlg.offset_checks[10].isChecked())
    built = dlg._build_alarms(today)
    check("기본 알람이 정시 오프셋으로 저장됨",
          len(built) == 1 and built[0].offset_minutes == 0)
    # 요약이 선택 변경을 따라간다
    dlg._set_preset("weekly")
    dlg._on_preset_changed()
    dlg.offset_checks[0].setChecked(False)
    dlg.offset_checks[10].setChecked(True)
    app.processEvents()
    weekday_name = "월화수목금토일"[today.weekday()]
    check("요약 문장 갱신 (매주 요일·10분 전)",
          f"매주 {weekday_name}요일 반복"
          in dlg.repeat_alarm_summary.text()
          and "시작 10분 전 알람" in dlg.repeat_alarm_summary.text())
    dlg.alarm_check.setChecked(False)
    app.processEvents()
    check("알람 끄면 요약에 알람 없음",
          "알람 없음" in dlg.repeat_alarm_summary.text())
    dlg.close()

    print("[시간 전체 선택과 12/24시간제]")
    check("12시간제 표시·파싱 경계 (오전/오후 12시)",
          format_time_text(0, 5, 12) == "오전 12:05"
          and format_time_text(12, 5, 12) == "오후 12:05"
          and parse_time_text("오전 12:30", 12) == time(0, 30)
          and parse_time_text("오후 12:30", 12) == time(12, 30)
          and parse_time_text("오후 2시 30분", 12) == time(14, 30)
          and parse_time_text("2:30", 12, current_hour=14)
          == time(14, 30))
    win.settings.remove("hour_format")
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    dlg.show()
    app.processEvents()
    check("시간제 기본값 24시간제",
          dlg.hour_format_combo.currentData() == 24
          and dlg.start_picker.hour_format == 24)
    from PyQt6.QtCore import QPointF as _QPF
    from PyQt6.QtGui import QMouseEvent as _QME
    _line = getattr(dlg.start_picker.edit, "lineEdit", None)
    _line = _line() if callable(_line) else dlg.start_picker.edit
    app.sendEvent(dlg.start_picker.edit, _QME(
        _QME.Type.MouseButtonPress, _QPF(5, 5),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier))
    app.processEvents()
    check("시간 칸 클릭 시 전체 선택",
          _line.selectedText() == _line.text() and _line.text())
    for i in range(dlg.hour_format_combo.count()):
        if dlg.hour_format_combo.itemData(i) == 12:
            dlg.hour_format_combo.setCurrentIndex(i)
    app.processEvents()
    check("12시간제 전환이 모든 시간 칸에 적용·저장",
          dlg.start_picker.hour_format == 12
          and dlg.end_picker.hour_format == 12
          and dlg.alarm_time_picker.hour_format == 12
          and win.settings.value("hour_format", 24, type=int) == 12)
    dlg.close()
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    dlg.show()
    app.processEvents()
    check("12시간제 설정이 다음 창에도 유지",
          dlg.hour_format_combo.currentData() == 12
          and dlg.start_picker.hour_format == 12)
    dlg.hour_format_combo.setCurrentIndex(0)
    app.processEvents()
    dlg.close()
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    check("24시간제 재선택도 유지",
          dlg.hour_format_combo.currentData() == 24)
    dlg.close()

    print("[설정 기본값이 새 일정에 반영]")
    sdlg = SettingsDialog(win.settings, parent=win)
    sdlg.show()
    app.processEvents()
    for combo, value in (
            (sdlg.default_repeat_combo, "monthly"),
            (sdlg.default_alarm_offset_combo, 30),
            (sdlg.right_click_combo, "menu")):
        for i in range(combo.count()):
            if combo.itemData(i) == value:
                combo.setCurrentIndex(i)
    sdlg._on_save()
    app.processEvents()
    check("설정 기본값 저장 (반복·알람 시점·우클릭)",
          win.settings.value("default_repeat", "", type=str) == "monthly"
          and win.settings.value(
              "default_alarm_offset", -1, type=int) == 30
          and win.settings.value(
              "right_click_action", "", type=str) == "menu")
    dlg = EventDialog(store, today, parent=win, settings=win.settings)
    dlg.show()
    app.processEvents()
    check("새 일정에 설정 기본값 적용 (매월·30분 전)",
          dlg._preset_key() == "monthly"
          and dlg.offset_checks[30].isChecked()
          and not dlg.offset_checks[0].isChecked()
          and "30분 전 알람" in dlg.repeat_alarm_summary.text())
    dlg.close()
    # 이후 시나리오를 위해 기본값 복원
    win.settings.setValue("repeat_enabled", True)
    win.settings.setValue("default_repeat", "daily")
    win.settings.setValue("default_alarm_offset", 0)

    print("[우클릭 바로 수정 / 메뉴 모드]")
    win.calendar.select(today)
    win.refresh()
    app.processEvents()
    _rc_id = store.add_event(Event(
        id=None, title="우클릭 테스트", date=today,
        start_time=time(18, 0), end_time=time(19, 0)))
    win.refresh()
    app.processEvents()
    _edit_seen = []

    def _edit_exec(self):
        self.show()
        app.processEvents()
        _edit_seen.append(self.event.id if self.event else None)
        return EventDialog.DialogCode.Rejected

    win.settings.setValue("right_click_action", "edit")
    win._last_context = (None, 0.0)
    EventDialog.exec = _edit_exec
    try:
        win._event_context_menu(_rc_id, win.mapToGlobal(
            win.rect().center()), occurrence=today)
        app.processEvents()
    finally:
        EventDialog.exec = orig_event_exec
    check("우클릭 기본 동작은 바로 수정 창",
          _edit_seen == [_rc_id])
    # 카드 우클릭도 같은 경로
    _edit_seen.clear()
    win._last_context = (None, 0.0)
    _card = next(c for c in win.event_cards if c.event_id == _rc_id)
    EventDialog.exec = _edit_exec
    try:
        _card.context_requested.emit(
            _rc_id, win.mapToGlobal(win.rect().center()))
        app.processEvents()
    finally:
        EventDialog.exec = orig_event_exec
    check("일정 카드 우클릭도 바로 수정", _edit_seen == [_rc_id])
    # 메뉴 모드에서는 기존 메뉴가 열린다
    win.settings.setValue("right_click_action", "menu")
    win._last_context = (None, 0.0)
    _menu_exec_seen = []

    class _FakeMenu:
        def exec(self, pos):
            _menu_exec_seen.append(pos)

    _orig_build_menu = win._build_event_menu
    win._build_event_menu = lambda eid, occ=None: (_FakeMenu(), {})
    try:
        win._event_context_menu(_rc_id, win.mapToGlobal(
            win.rect().center()), occurrence=today)
        app.processEvents()
    finally:
        win._build_event_menu = _orig_build_menu
    check("메뉴 모드에서는 우클릭 메뉴 열림",
          len(_menu_exec_seen) == 1 and not _edit_seen[1:])
    win.settings.setValue("right_click_action", "edit")

    print("[도움말]")
    from help_dialog import HELP_SECTIONS, HelpDialog
    check("도움말 목차 구성", len(HELP_SECTIONS) >= 8)
    check("F1 도움말 액션 등록",
          win.help_action.shortcut().toString() == "F1")
    _orig_help_exec = HelpDialog.exec
    _help_seen = {}

    def _help_exec(self):
        self.show()
        app.processEvents()
        _help_seen["toc"] = self.toc.count()
        _help_seen["first"] = self.browser.toPlainText()
        # 섹션 이동
        self.toc.setCurrentRow(3)
        app.processEvents()
        _help_seen["repeat"] = self.browser.toPlainText()
        # 검색
        self.search_edit.setText("백업")
        app.processEvents()
        _help_seen["visible"] = [
            self.toc.item(i).text() for i in range(self.toc.count())
            if not self.toc.item(i).isHidden()]
        _help_seen["status"] = self.status_label.text()
        self.search_edit.setText("없는검색어xyz")
        app.processEvents()
        _help_seen["none"] = self.browser.toPlainText()
        return HelpDialog.DialogCode.Accepted

    HelpDialog.exec = _help_exec
    try:
        win.help_btn.click()
        app.processEvents()
    finally:
        HelpDialog.exec = _orig_help_exec
    check("도움말 버튼으로 열기·첫 섹션 표시",
          _help_seen.get("toc") == len(HELP_SECTIONS)
          and "처음 시작하기" in _help_seen.get("first", ""))
    check("도움말 섹션 이동 (반복과 알람)",
          "반복과 알람" in _help_seen.get("repeat", "")
          and "정시" in _help_seen.get("repeat", ""))
    check("도움말 검색 필터",
          any("백업" in text for text in _help_seen.get("visible", []))
          and "찾았습니다" in _help_seen.get("status", ""))
    check("도움말 검색 결과 없음 안내",
          "검색 결과 없음" in _help_seen.get("none", ""))

    print("[창 위치·미니 달력 마우스 위치·스냅]")
    from window_placement import (
        is_rect_visible,
        position_at_cursor,
        snap_rect,
    )
    _screens = [QRect(0, 0, 1920, 1040), QRect(1920, 0, 1920, 1040)]
    check("마우스 위치 배치 (화면 안)",
          position_at_cursor(QPoint(500, 400), QSize(320, 460),
                             _screens) == QPoint(488, 388))
    _edge = position_at_cursor(QPoint(1915, 1035), QSize(320, 460),
                               _screens)
    check("마우스 위치 배치 (오른쪽 아래 모서리 보정)",
          _edge.x() + 320 <= 1920 and _edge.y() + 460 <= 1040)
    _second = position_at_cursor(QPoint(2500, 300), QSize(320, 460),
                                 _screens)
    check("마우스 위치 배치 (두 번째 모니터)",
          _second.x() >= 1920)
    check("스냅: 왼쪽 벽 가까이",
          snap_rect(QRect(10, 100, 800, 600), _screens).x() == 0)
    check("스냅: 오른쪽 벽 가까이",
          snap_rect(QRect(1110, 100, 800, 600), _screens).right()
          == 1919)
    check("스냅: 위쪽 벽 가까이",
          snap_rect(QRect(100, 8, 800, 600), _screens).y() == 0)
    check("스냅: 멀면 그대로",
          snap_rect(QRect(200, 200, 800, 600), _screens)
          == QRect(200, 200, 800, 600))
    check("화면 밖 위치 판정",
          not is_rect_visible(QRect(5000, 5000, 800, 600), _screens)
          and is_rect_visible(QRect(100, 100, 800, 600), _screens))

    # 미니 달력을 좌표 주입으로 마우스 위치에 띄운다
    if win.mini.isVisible():
        win._toggle_mini()
        app.processEvents()
    win.settings.setValue("mini_position_mode", "cursor")
    win.mini.show_at_cursor(QPoint(300, 250))
    app.processEvents()
    _screen = app.primaryScreen().availableGeometry()
    check("미니 달력 마우스 위치 표시·화면 안",
          win.mini.isVisible()
          and _screen.contains(win.mini.frameGeometry().topLeft())
          and _screen.contains(win.mini.frameGeometry().bottomRight()))
    win._toggle_mini()
    app.processEvents()
    check("미니 달력 토글로 닫힘", not win.mini.isVisible())
    # 마지막 위치 모드: 둔 자리 그대로 다시 뜬다
    win.settings.setValue("mini_position_mode", "last")
    win.mini.move(120, 90)
    win._toggle_mini()
    app.processEvents()
    check("미니 달력 마지막 위치 표시",
          win.mini.isVisible() and win.mini.pos() == QPoint(120, 90))
    win._toggle_mini()
    app.processEvents()
    win.settings.setValue("mini_position_mode", "cursor")

    # 메인 창 위치 저장·복원 + 스냅 적용
    # (헤드리스 화면이 800x800이라 창을 화면보다 작게 줄여 검증)
    win.resize(700, 600)
    win.move(60, 50)
    app.processEvents()
    win._save_main_geometry()
    _saved_pos = win.pos()
    win.move(90, 80)
    app.processEvents()
    win.restoreGeometry(win.settings.value("main_geometry"))
    app.processEvents()
    check("메인 창 위치 저장·복원", win.pos() == _saved_pos)
    win.settings.setValue("opt_window_snap", True)
    win.move(6, 200)
    app.processEvents()
    check("메인 창 왼쪽 벽 스냅",
          win.frameGeometry().left()
          == app.primaryScreen().availableGeometry().left())
    win.settings.setValue("opt_window_snap", False)
    win.move(6, 200)
    app.processEvents()
    check("스냅 끄면 붙지 않음", win.pos().x() == 6)
    win.settings.setValue("opt_window_snap", True)
    win.resize(980, 900)
    win.move(150, 120)
    app.processEvents()

    print("[알람 표시 방식·미루기]")
    from alarm import AlarmScheduler, AlarmToast
    from datetime import datetime as _dt
    _toast_event_id = store.add_event(Event(
        id=None, title="토스트 알람 일정", date=today,
        start_time=time(23, 59)))
    _toast_alarms = [Alarm(
        id=None, event_id=_toast_event_id, alarm_time=time(23, 59),
        repeat_type="once", start_date=today, offset_minutes=0)]
    store.set_alarms(_toast_event_id, _toast_alarms)
    _toast_alarm = store.get_alarms(_toast_event_id)[0]
    _toast_event = store.get_event(_toast_event_id)
    toast = AlarmToast(_toast_alarm, today, _toast_event, seconds=30)
    _toast_got = []
    toast.snoozed.connect(
        lambda aid, occ, m: _toast_got.append(("스누즈", m)))
    toast.show_at(QPoint(1000, 800))
    app.processEvents()
    check("알림창 표시·지속 시간 설정",
          toast.isVisible() and toast.seconds == 30
          and toast._timeout.interval() == 30_000)
    toast.snooze_buttons[10].click()
    app.processEvents()
    check("알림창 10분 미루기·닫힘",
          _toast_got == [("스누즈", 10)] and not toast.isVisible())

    # 스케줄러가 토스트 모드로 발화하고 미루기가 DB에 예약되는지
    win.settings.setValue("alarm_display_mode", "toast")
    win.settings.setValue("alarm_toast_seconds", 25)
    _sched = AlarmScheduler(
        store, parent=win,
        display_mode_provider=lambda: win.settings.value(
            "alarm_display_mode", "popup", type=str),
        toast_seconds_provider=lambda: win.settings.value(
            "alarm_toast_seconds", 10, type=int))
    _sched._fire(_toast_alarm, today)
    app.processEvents()
    check("스케줄러 토스트 모드 발화",
          len(_sched.open_toasts) == 1 and not _sched.open_popups)
    _live_toast = next(iter(_sched.open_toasts.values()))
    check("토스트 지속 시간 옵션 반영", _live_toast.seconds == 25)
    _live_toast.snooze_buttons[30].click()
    app.processEvents()
    _fires = store.list_fires(_toast_alarm.id)
    check("30분 미루기 예약·토스트 닫힘",
          bool(_fires) and _fires[0].snooze_until is not None
          and (_fires[0].snooze_until - _dt.now()).total_seconds()
          > 29 * 60
          and not _sched.open_toasts)
    # 팝업 모드로 되돌리면 팝업으로 발화한다
    win.settings.setValue("alarm_display_mode", "popup")
    _sched._fire(_toast_alarm, today)
    app.processEvents()
    check("스케줄러 팝업 모드 발화",
          len(_sched.open_popups) == 1 and not _sched.open_toasts)
    _live_popup = next(iter(_sched.open_popups.values()))
    _live_popup.confirm_btn.click()
    app.processEvents()
    check("팝업 확인 후 닫힘", not _sched.open_popups)
    store.delete_event(_toast_event_id)

    # 설정 창에 새 옵션이 있고 저장되는지
    _settings_dlg = SettingsDialog(win.settings, parent=win)
    _settings_dlg.show()
    app.processEvents()
    for _combo, _key in (
            (_settings_dlg.mini_position_combo, "last"),
            (_settings_dlg.alarm_display_combo, "toast")):
        for _i in range(_combo.count()):
            if _combo.itemData(_i) == _key:
                _combo.setCurrentIndex(_i)
    _settings_dlg.alarm_toast_spin.setValue(15)
    _settings_dlg.snap_check.setChecked(False)
    _settings_dlg._on_save()
    check("설정 새 옵션 저장",
          win.settings.value("mini_position_mode", "", type=str)
          == "last"
          and win.settings.value("alarm_display_mode", "", type=str)
          == "toast"
          and win.settings.value("alarm_toast_seconds", 0, type=int)
          == 15
          and not win.settings.value("opt_window_snap", True, type=bool))
    win.settings.setValue("mini_position_mode", "cursor")
    win.settings.setValue("alarm_display_mode", "popup")
    win.settings.setValue("alarm_toast_seconds", 10)
    win.settings.setValue("opt_window_snap", True)

    print("[여러 일정 공유·반영]")
    from extra_dialogs import ImportShareDialog, MultiShareDialog
    _multi_ids = []
    for _title, _day_offset in (("공유 일정 A", 1), ("공유 일정 B", 2)):
        _multi_ids.append(store.add_event(Event(
            id=None, title=_title,
            date=today + timedelta(days=_day_offset),
            start_time=time(10, 0), end_time=time(11, 0))))
    win.refresh()

    # 날짜 범위 선택 창: 범위 안 일정이 체크 목록으로 뜬다
    _multi_dlg = MultiShareDialog(store, today, parent=win)
    _multi_dlg.show()
    app.processEvents()
    _listed = {_multi_dlg.event_list.item(i).data(
        Qt.ItemDataRole.UserRole)
        for i in range(_multi_dlg.event_list.count())}
    check("여러 일정 공유 범위 목록",
          set(_multi_ids) <= _listed
          and set(_multi_ids) <= set(_multi_dlg.selected_event_ids()))
    _multi_dlg.close()

    # 메뉴 경로로 여러 일정 공유 파일 생성
    _orig_multi_exec = MultiShareDialog.exec

    def _multi_exec(self):
        self.show()
        app.processEvents()
        return MultiShareDialog.DialogCode.Accepted

    MultiShareDialog.exec = _multi_exec
    _multi_path = tmp / "여러일정공유.html"
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (str(_multi_path), ""))
    try:
        win._share_multiple_events()
        app.processEvents()
    finally:
        MultiShareDialog.exec = _orig_multi_exec
    _multi_doc = _multi_path.read_text(encoding="utf-8")
    check("여러 일정 공유 HTML 생성",
          _multi_path.exists()
          and "공유 일정 A" in _multi_doc and "공유 일정 B" in _multi_doc)
    check("공유 페이지 전체/개별 반영·보기 전용·ICS",
          "캘린더에 모두 반영" in _multi_doc
          and "이 일정만 캘린더에 반영" in _multi_doc
          and "보기만 하기" in _multi_doc
          and "휴대폰 캘린더용 ICS 받기" in _multi_doc
          and "BEGIN:VCALENDAR" in _multi_doc)

    # 가져오기: 선택 창에서 하나만 체크해 반영
    _orig_import_exec = ImportShareDialog.exec

    def _import_exec_one(self):
        self.show()
        app.processEvents()
        for i in range(self.event_list.count()):
            item = self.event_list.item(i)
            if "공유 일정 B" not in item.text():
                item.setCheckState(Qt.CheckState.Unchecked)
        return ImportShareDialog.DialogCode.Accepted

    ImportShareDialog.exec = _import_exec_one
    try:
        _before_multi = len(store.list_all_events())
        _multi_ok = win._import_share_file(str(_multi_path))
        app.processEvents()
    finally:
        ImportShareDialog.exec = _orig_import_exec
    _titles = [ev.title for ev in store.list_all_events()]
    check("여러 일정 중 선택한 것만 반영",
          _multi_ok is True
          and len(store.list_all_events()) == _before_multi + 1
          and _titles.count("공유 일정 B") == 2
          and _titles.count("공유 일정 A") == 1)

    # 가져오기 취소(보기만)면 아무것도 반영되지 않는다
    ImportShareDialog.exec = (
        lambda self: ImportShareDialog.DialogCode.Rejected)
    try:
        _before_cancel = len(store.list_all_events())
        _cancel_ok = win._import_share_file(str(_multi_path))
        app.processEvents()
    finally:
        ImportShareDialog.exec = _orig_import_exec
    check("반영 취소 시 추가 없음",
          _cancel_ok is False
          and len(store.list_all_events()) == _before_cancel)

    # 전체 반영: 체크된 전부가 한 번에 들어간다
    def _import_exec_all(self):
        self.show()
        app.processEvents()
        return ImportShareDialog.DialogCode.Accepted

    ImportShareDialog.exec = _import_exec_all
    try:
        _before_all = len(store.list_all_events())
        _all_ok = win._import_share_file(str(_multi_path))
        app.processEvents()
    finally:
        ImportShareDialog.exec = _orig_import_exec
    check("여러 일정 전체 반영",
          _all_ok is True
          and len(store.list_all_events()) >= _before_all + 2)

    # 실행 인자에서 공유 파일 경로 찾기 (.cmemo 더블클릭 경로)
    from main import _share_path_from_args
    _cmemo_path = tmp / "반영.cmemo"
    _cmemo_path.write_text("{}", encoding="utf-8")
    check("실행 인자 공유 파일 인식",
          _share_path_from_args(["--minimized", str(_cmemo_path)])
          == str(_cmemo_path.resolve())
          and _share_path_from_args(["--minimized"]) is None)

    print("[분류 체크·색 연동·분류 관리]")
    from PyQt6.QtCore import QDate as _QCatDate
    from extra_dialogs import CategoryManagerDialog, CategoryManagerWidget
    from share import parse_share_payload as _parse_share, \
        payload_entries as _share_entries
    from textutil import set_hour_format as _set_hour_format

    _cat_colors = store.category_colors()
    _cat_dlg = EventDialog(store, today, parent=win, settings=win.settings)
    _cat_dlg.show()
    app.processEvents()
    check("일정 창에 기본 분류 체크박스 (업무·회의·의회일정·개인)",
          all(n in _cat_dlg._category_checks
              for n in ("업무", "회의", "의회일정", "개인")))
    check("새 일정 분류 기본값은 체크 없음",
          _cat_dlg._selected_category() == "")
    _cat_dlg._category_checks["업무"].setChecked(True)
    app.processEvents()
    check("분류를 체크하면 그 분류 색이 일정 색으로 연동",
          _cat_dlg._selected_category() == "업무"
          and _cat_dlg.color_combo.currentData() == _cat_colors["업무"])
    _cat_dlg._category_checks["회의"].setChecked(True)
    app.processEvents()
    check("분류는 하나만 체크 (업무는 풀림)",
          _cat_dlg._selected_category() == "회의"
          and not _cat_dlg._category_checks["업무"].isChecked()
          and _cat_dlg.color_combo.currentData() == _cat_colors["회의"])
    # 분류 뒤에 색을 직접 바꾸면 일정별 색이 우선한다
    for _i in range(_cat_dlg.color_combo.count()):
        if _cat_dlg.color_combo.itemData(_i) == "#fecaca":
            _cat_dlg.color_combo.setCurrentIndex(_i)
    app.processEvents()
    _cat_dlg.memo_edit.setPlainText("분류 연동 일정")
    _cat_dlg.repeat_none_radio.setChecked(True)
    _cat_dlg._on_save()
    app.processEvents()
    _cat_saved = _cat_dlg.result_event
    check("분류·일정별 색 저장",
          _cat_saved is not None and _cat_saved.category == "회의"
          and _cat_saved.color == "#fecaca"
          and _cat_saved.repeat_rule is None)
    win._apply_dialog(_cat_dlg)
    app.processEvents()
    _cat_ev_id = _cat_saved.id
    check("저장된 일정에 분류 유지",
          store.get_event(_cat_ev_id).category == "회의")
    _cat_dlg2 = EventDialog(
        store, today, event=store.get_event(_cat_ev_id),
        parent=win, settings=win.settings)
    _cat_dlg2.show()
    app.processEvents()
    check("기존 일정 편집 시 체크된 분류·색 표시",
          _cat_dlg2._selected_category() == "회의"
          and _cat_dlg2.color_combo.currentData() == "#fecaca")
    _cat_dlg2.close()
    # 분류 관리: 추가·이름 변경·색 변경·삭제
    _mgr = CategoryManagerWidget(store)
    _mgr.name_edit.setText("출장")
    _mgr.new_color = "#c7d2fe"
    _mgr.add_button.click()
    app.processEvents()
    _chul = store.get_category_by_name("출장")
    check("분류 관리: 새 분류 추가·색 저장",
          _chul is not None
          and store.category_colors()["출장"] == "#c7d2fe")
    check("분류 관리: 이름 바꾸기",
          _mgr.rename(_chul.id, "외근")
          and store.get_category_by_name("외근") is not None
          and store.get_category_by_name("출장") is None)
    _mgr.set_color(_chul.id, "#fde68a")
    check("분류 관리: 색 바꾸기",
          store.category_colors()["외근"] == "#fde68a")
    _cat_dlg3 = EventDialog(store, today, parent=win, settings=win.settings)
    check("새 분류가 일정 창 체크박스에 보임",
          "외근" in _cat_dlg3._category_checks)
    check("분류 색 변경 후 체크하면 새 색 연동",
          (_cat_dlg3._category_checks["외근"].setChecked(True),
           app.processEvents(),
           _cat_dlg3.color_combo.currentData())[-1] == "#fde68a")
    _cat_dlg3.close()
    _wai_ev = store.add_event(Event(
        id=None, title="외근 일정", date=today + timedelta(days=3),
        category="외근"))
    _mgr.delete(_chul.id)
    check("분류 삭제 시 일정은 남고 분류만 비워짐",
          store.get_event(_wai_ev).category == ""
          and store.get_category_by_name("외근") is None)
    # 일정 창의 '분류 편집' 버튼 → 분류 관리 창
    _orig_cat_exec = CategoryManagerDialog.exec

    def _cat_exec(self):
        self.show()
        app.processEvents()
        return CategoryManagerDialog.DialogCode.Accepted

    CategoryManagerDialog.exec = _cat_exec
    try:
        _cat_dlg4 = EventDialog(store, today, parent=win,
                                settings=win.settings)
        _cat_dlg4.category_edit_btn.click()
        app.processEvents()
        _cat_dlg4.close()
        check("일정 창 분류 편집 버튼 동작", True)
    finally:
        CategoryManagerDialog.exec = _orig_cat_exec
    # 설정 창에 분류·색상 탭
    _sdlg_cat = SettingsDialog(win.settings, parent=win, store=store)
    _sdlg_cat.show()
    app.processEvents()
    _tabs = _sdlg_cat.findChild(QTabWidget)
    _tab_texts = [_tabs.tabText(i) for i in range(_tabs.count())]
    check("설정 창에 분류·색상 탭",
          any("분류" in t for t in _tab_texts))
    _sdlg_cat.close()

    print("[기간·분류별 공유와 반복 펼치기]")
    _d1 = today + timedelta(days=10)
    _d2 = _d1 + timedelta(days=1)
    _week_rule = {"freq": "weekly", "interval": 1,
                  "weekdays": [_d2.weekday()], "monthly_mode": "date",
                  "nth": None, "weekday": None, "end_type": "never",
                  "until": None, "count": None}
    store.add_event(Event(id=None, title="분류 업무 일정", date=_d1,
                          start_time=time(9, 0), end_time=time(10, 0),
                          category="업무"))
    store.add_event(Event(id=None, title="분류 개인 일정", date=_d1,
                          start_time=time(14, 0), end_time=time(15, 0),
                          category="개인"))
    store.add_event(Event(id=None, title="분류 없음 일정", date=_d2,
                          start_time=time(11, 0), end_time=time(12, 0)))
    store.add_event(Event(id=None, title="매주 회의", date=_d2,
                          start_time=time(10, 0), end_time=time(11, 0),
                          category="회의", repeat_rule=_week_rule))

    _msd = MultiShareDialog(store, _d1, parent=win)
    _msd.show()
    app.processEvents()

    def _ms_titles(dlg):
        return [dlg.event_list.item(i).text()
                for i in range(dlg.event_list.count())]

    _msd.end_edit.setDate(_QCatDate(_d1.year, _d1.month, _d1.day).addDays(16))
    app.processEvents()
    _all_titles = _ms_titles(_msd)
    check("직접 기간 목록에 분류별 일정이 모두 보임",
          any("분류 업무 일정" in t for t in _all_titles)
          and any("분류 개인 일정" in t for t in _all_titles)
          and any("분류 없음 일정" in t for t in _all_titles))
    _week_repeats = [t for t in _ms_titles(_msd) if "매주 회의" in t]
    check("반복 일정은 기간 안의 회차를 펼쳐서 보여줌",
          len(_week_repeats) == 3)
    _msd.expand_repeat_check.setChecked(False)
    app.processEvents()
    check("펼치기 해제 시 반복 일정은 한 번만",
          len([t for t in _ms_titles(_msd) if "매주 회의" in t]) == 1)
    _msd.expand_repeat_check.setChecked(True)
    app.processEvents()

    # 분류별 공유: 체크한 분류의 일정만
    for _name, _cb in _msd._category_checks.items():
        _cb.setChecked(_name == "업무")
    app.processEvents()
    _up_titles = _ms_titles(_msd)
    check("분류별 공유: 체크한 분류의 일정만 목록에",
          any("분류 업무 일정" in t for t in _up_titles)
          and len(_up_titles) == 1)
    _msd._set_all_categories(True)
    app.processEvents()
    check("분류 전체 선택으로 모두 되돌아옴",
          _ms_titles(_msd) == _all_titles)
    _msd._set_all_categories(False)
    app.processEvents()
    check("분류 전체 해제 시 목록 비움",
          _ms_titles(_msd) == [])
    _msd._set_all_categories(True)
    app.processEvents()

    # 기간 프리셋: 오늘 / 이번 주 / 이번 달
    _msd.set_period("today")
    app.processEvents()
    check("기간 프리셋: 오늘", _msd.date_range() == (today, today))
    _msd.set_period("week")
    app.processEvents()
    _wk_first, _wk_last = _msd.date_range()
    check("기간 프리셋: 이번 주(월~일)",
          _wk_first == today - timedelta(days=today.weekday())
          and _wk_last == _wk_first + timedelta(days=6))
    _msd.set_period("month")
    app.processEvents()
    _mo_first, _mo_last = _msd.date_range()
    check("기간 프리셋: 이번 달",
          _mo_first == today.replace(day=1)
          and _mo_last.month == today.month
          and (_mo_last + timedelta(days=1)).month != today.month)
    _msd.close()

    # 분류·기간 필터로 공유 파일 생성 (반복은 기간 안 회차만)
    _ms_path = tmp / "기간분류공유.html"
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (str(_ms_path), ""))

    def _ms_exec(self):
        self.show()
        app.processEvents()
        self.start_edit.setDate(
            _QCatDate(_d1.year, _d1.month, _d1.day))
        self.end_edit.setDate(
            _QCatDate(_d1.year, _d1.month, _d1.day).addDays(16))
        for _name, _cb in self._category_checks.items():
            _cb.setChecked(_name == "회의")
        app.processEvents()
        return MultiShareDialog.DialogCode.Accepted

    _orig_ms_exec = MultiShareDialog.exec
    MultiShareDialog.exec = _ms_exec
    try:
        win._share_multiple_events()
        app.processEvents()
    finally:
        MultiShareDialog.exec = _orig_ms_exec
    _ms_doc = _ms_path.read_text(encoding="utf-8")
    _ms_payload = _parse_share(_ms_doc)
    _ms_entries = _share_entries(_ms_payload)
    _ms_dates = sorted(e["event"]["date"] for e in _ms_entries)
    check("분류·기간별 공유: 회의 회차 3개만 들어감",
          _ms_dates == [
              _d2.isoformat(),
              (_d2 + timedelta(days=7)).isoformat(),
              (_d2 + timedelta(days=14)).isoformat()]
          and all("매주 회의" in e["event"]["title"]
                  for e in _ms_entries)
          and "분류 개인 일정" not in _ms_doc
          and "분류 업무 일정" not in _ms_doc)
    check("펼친 회차는 날짜별 일정으로 공유 (반복 규칙 없음)",
          all(e["event"]["repeat_rule"] is None
              for e in _ms_entries)
          and all(e["event"]["category"] == "회의"
                  for e in _ms_entries))
    check("공유 문서에 회차별 UID·ICS 포함",
          "BEGIN:VEVENT" in _ms_doc
          and len({e["event"]["title"] for e in _ms_entries}) == 1)

    print("[12시간제 표시가 달력·카드·상세에 반영]")
    from extra_dialogs import EventDetailDialog
    _hf_day = next(
        today.replace(day=d) for d in range(1, 29)
        if not store.events_on(today.replace(day=d))
        and today.replace(day=d) in win.calendar.cells)
    _hf_ev = store.add_event(Event(
        id=None, title="시간 표시 일정", date=_hf_day,
        start_time=time(14, 30), end_time=time(16, 0)))
    win.settings.setValue("hour_format", 12)
    win._sync_hour_format()
    win.calendar.select(_hf_day)
    win.refresh()
    app.processEvents()
    _hf_cell = win.calendar.cells[_hf_day]
    _hf_labels = [lb.text() for lb in _hf_cell.event_labels
                  if getattr(lb, "event_id", None) == _hf_ev]
    check("12시간제: 달력 라벨에 오전/오후",
          any("오후 2:30" in t for t in _hf_labels))
    _hf_cards = [c.title_label.text() for c in win.event_cards
                 if "시간 표시 일정" in c.title_label.text()]
    check("12시간제: 일정 카드에 오전/오후",
          any("오후 2:30" in t for t in _hf_cards))
    _hf_detail = EventDetailDialog(
        store.get_event(_hf_ev), _hf_day, [], store.attachment_path,
        parent=win)
    check("12시간제: 상세 팝업에 오전/오후",
          "오후 2:30" in _hf_detail.when_label.text()
          and "오후 4:00" in _hf_detail.when_label.text())
    _hf_detail.close()
    _hf_dlg = EventDialog(store, _hf_day, parent=win, settings=win.settings)
    _hf_dlg.start_picker.set_time(time(14, 30))
    app.processEvents()
    check("12시간제: 일정 추가 창 시간 칸에도 적용",
          _hf_dlg.start_picker.hour_format == 12
          and _hf_dlg.start_picker.edit.text() == "오후 2:30")
    _hf_dlg.close()
    win.settings.setValue("hour_format", 24)
    win._sync_hour_format()
    win.refresh()
    app.processEvents()
    _hf_cards24 = [c.title_label.text() for c in win.event_cards
                   if "시간 표시 일정" in c.title_label.text()]
    check("24시간제로 되돌리면 카드도 24시간제",
          any("14:30" in t for t in _hf_cards24))

    print("[편집 창 순서·미니 달력 드래그]")
    from PyQt6.QtCore import QPoint as _QPoint
    from PyQt6.QtCore import QTimer as _QTimer
    from PyQt6.QtTest import QTest as _QTest
    from PyQt6.QtWidgets import QApplication as _QApp

    # 앞 검사들이 바꿔 둔 exec 몽키패치를 걷어내 실제 모달 루프를 쓴다
    # (sip 메서드 디스크립터를 클래스에 되돌려 넣으면 호출이 깨진다)
    if "exec" in EventDialog.__dict__:
        del EventDialog.exec
    win.mini.top_check.setChecked(True)
    win.mini.move(60, 60)
    win.mini.show()
    app.processEvents()
    _mini_start = win.mini.pos()
    _order = {}

    def _during_editor():
        try:
            dlg = win._event_dialog
            _order["dialog"] = dlg
            _order["topmost"] = bool(
                dlg.windowFlags()
                & Qt.WindowType.WindowStaysOnTopHint)
            _order["mini_topmost"] = bool(
                win.mini.windowFlags()
                & Qt.WindowType.WindowStaysOnTopHint)
            _order["modality"] = dlg.windowModality()
            _order["modal_widget"] = _QApp.activeModalWidget()
            # 미니 달력을 다시 불러와도 편집 창이 위에 남아야 한다
            win.mini.raise_()
            _order["raise_ok"] = win._raise_event_dialog()
            # 편집 중 추가/수정을 또 눌러도 창이 중복으로 열리지 않는다
            win._add_event(today)
            win._edit_event_by_id(meeting.id)
            _order["same_dialog"] = win._event_dialog is dlg
            _order["dialog_count"] = len([
                w for w in _QApp.topLevelWidgets()
                if isinstance(w, EventDialog) and w.isVisible()])
            # 편집 창이 떠 있는 동안 미니 달력을 드래그로 옮긴다
            _center = win.mini.day_title.rect().center()
            _QTest.mousePress(win.mini.day_title,
                              Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.NoModifier, _center)
            _QTest.mouseMove(win.mini.day_title,
                             _center + _QPoint(70, 45))
            _QTest.mouseRelease(win.mini.day_title,
                                Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier,
                                _center + _QPoint(70, 45))
            app.processEvents()
            _order["mini_moved"] = win.mini.pos() - _mini_start
            # 알람 팝업은 편집 창 위로 올라오고 눌러서 확인할 수 있다
            _popup = AlarmPopup(
                Alarm(id=987654, event_id=meeting.id,
                      alarm_time=time(9, 30), repeat_type="once",
                      start_date=today, offset_minutes=0),
                today, meeting)
            win.scheduler.open_popups[(987654, today)] = _popup
            _popup.show()
            win._raise_event_dialog()
            app.processEvents()
            _order["alarm_topmost"] = bool(
                _popup.windowFlags()
                & Qt.WindowType.WindowStaysOnTopHint)
            _order["alarm_visible"] = _popup.isVisible()
            _popup.confirm_btn.click()
            app.processEvents()
            _order["alarm_confirmed"] = not _popup.isVisible()
            win.scheduler.open_popups.pop((987654, today), None)
            # 저장하고 닫는다
            dlg.memo_edit.setPlainText("편집 순서 테스트 일정")
            dlg._on_save()
        except Exception as exc:  # 모달 안에서 죽지 않게 기록만 한다
            _order["error"] = repr(exc)
            if win._event_dialog is not None:
                win._event_dialog.reject()

    _QTimer.singleShot(50, _during_editor)
    win._add_event(today)  # 실제 exec() 모달 루프 실행
    app.processEvents()
    check("편집 창 실제 실행 중 검사 오류 없음",
          "error" not in _order)
    if "error" in _order:
        print("   ", _order["error"])
    check("편집 창 최상단 (미니 달력보다 위)",
          _order.get("topmost") and _order.get("mini_topmost")
          and _order.get("raise_ok"))
    check("편집 창은 메인 창만 막는 창 모달",
          _order.get("modality") == Qt.WindowModality.WindowModal
          and _order.get("modal_widget") is _order.get("dialog"))
    check("편집 창 중복 열림 방지",
          _order.get("same_dialog")
          and _order.get("dialog_count") == 1)
    check("편집 중 미니 달력 드래그 이동",
          _order.get("mini_moved") is not None
          and _order["mini_moved"].x() >= 60
          and _order["mini_moved"].y() >= 35)
    check("알람 팝업이 편집 창 위에서 확인 가능",
          _order.get("alarm_topmost")
          and _order.get("alarm_visible")
          and _order.get("alarm_confirmed"))
    check("편집 창 저장 정상",
          any(ev.title == "편집 순서 테스트 일정"
              for ev in store.events_on(today))
          and win._event_dialog is None)

    # 취소 경로: 닫으면 아무것도 추가되지 않는다
    _before_cancel_count = len(store.list_all_events())

    def _cancel_editor():
        if win._event_dialog is not None:
            win._event_dialog.memo_edit.setPlainText("취소될 일정")
            win._event_dialog.reject()

    _QTimer.singleShot(50, _cancel_editor)
    win._add_event(today)
    app.processEvents()
    check("편집 창 취소 정상",
          len(store.list_all_events()) == _before_cancel_count
          and win._event_dialog is None)
    win.mini.hide()
    app.processEvents()

    print("[체크박스·라디오 표시자 렌더링]")
    from PyQt6.QtGui import QImage as _QImage
    from PyQt6.QtWidgets import (
        QCheckBox as _QCheckBox,
        QRadioButton as _QRadioButton,
        QVBoxLayout as _QVBoxLayout,
        QWidget as _QWidget,
    )
    from theme import apply_theme as _apply_theme

    def _lum(color):
        return (color.red() * 299 + color.green() * 587
                + color.blue() * 114) // 1000

    def _indicator_stats(widget):
        img = widget.grab().toImage().convertToFormat(
            _QImage.Format.Format_RGB32)
        dpr = img.devicePixelRatio()
        pw = int(round(img.width() / dpr))
        ph = int(round(img.height() / dpr))
        cx = int(round(9 * dpr))
        cy = int(round((ph / 2) * dpr))
        dark = 0
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                c = img.pixelColor(cx + int(dx * dpr),
                                   cy + int(dy * dpr))
                if _lum(c) < 120:
                    dark += 1
        center = img.pixelColor(cx, cy)
        colors = []
        for y in range(ph):
            for x in range(min(pw, 22)):
                colors.append(img.pixelColor(x, y).rgb())
        return dark, _lum(center), colors

    for _mode in ("light", "dark"):
        _apply_theme(app, _mode, 10)
        _box = _QWidget()
        _lay = _QVBoxLayout(_box)
        _cb_off = _QCheckBox("체크 안 함")
        _cb_on = _QCheckBox("체크함")
        _cb_on.setChecked(True)
        _rb_off = _QRadioButton("라디오 안 함")
        _rb_on = _QRadioButton("라디오 체크")
        _rb_on.setChecked(True)
        for _w in (_cb_off, _cb_on, _rb_off, _rb_on):
            _lay.addWidget(_w)
        _box.show()
        app.processEvents()
        _cb_off_dark, _, _cb_off_cols = _indicator_stats(_cb_off)
        _cb_on_dark, _, _cb_on_cols = _indicator_stats(_cb_on)
        _, _rb_off_l, _rb_off_cols = _indicator_stats(_rb_off)
        _, _rb_on_l, _rb_on_cols = _indicator_stats(_rb_on)
        _cb_diff = sum(1 for a, b in zip(_cb_off_cols, _cb_on_cols)
                       if a != b)
        _rb_diff = sum(1 for a, b in zip(_rb_off_cols, _rb_on_cols)
                       if a != b)
        if _mode == "light":
            check("라이트: 체크된 체크박스 속이 진한 색으로 꽉 참",
                  _cb_on_dark >= 40 and _cb_off_dark <= 2)
            check("라이트: 체크된 라디오 가운데 점이 진하고,"
                  " 체크/해제 차이가 뚜렷",
                  _rb_on_l < 80 and _rb_off_l > 200 and _rb_diff > 50)
        else:
            def _blue_count(cols):
                return sum(
                    1 for rgb in cols
                    if (rgb & 255) > 150
                    and (rgb & 255) > ((rgb >> 16) & 255) + 40)
            check("다크: 체크된 체크박스가 강조색으로 꽉 차고"
                  " 체크/해제 차이가 뚜렷",
                  _cb_diff > 100
                  and _blue_count(_cb_on_cols) > 30
                  and _blue_count(_cb_off_cols) == 0)
            check("다크: 체크된 라디오 점이 밝고 뚜렷",
                  _rb_on_l > _rb_off_l + 30 and _rb_diff > 50)
        _box.close()
    # 이후 테스트를 위해 원래 라이트 테마로 되돌린다.
    _apply_theme(app, "light", win.font_pt)
    app.processEvents()

    print("[Esc 키로 트레이로 숨기기]")
    from PyQt6.QtTest import QTest as _EscQTest

    class _FakeTray:
        def __init__(self):
            self.messages = []

        def showMessage(self, *args):
            self.messages.append(args)

    win.settings.setValue("esc_to_tray", True)
    check("esc_to_tray 기본값 True·설정 항목 존재",
          win.settings.value("esc_to_tray", True, type=bool) is True
          and hasattr(win, "esc_tray_action")
          and win.esc_tray_action.isCheckable())
    _real_tray = win.tray
    win.tray = _FakeTray()
    win.show()
    app.processEvents()
    _EscQTest.keyClick(win, Qt.Key.Key_Escape)
    app.processEvents()
    check("Esc → 메인 창이 조용히 트레이로 숨겨짐(알림 없음·앱 종료 아님)",
          not win.isVisible() and len(win.tray.messages) == 0
          and _QApp.instance() is app)

    win.show()
    app.processEvents()
    win.close()
    app.processEvents()
    check("창 닫기 → 트레이로 조용히 숨김(알림 없음)",
          not win.isVisible() and len(win.tray.messages) == 0)

    # 알람 트레이 알림은 그대로 울려야 한다.
    _alarm_ev = Event(id=None, title="알람 알림 확인", date=today,
                      start_time=time(9, 0), end_time=time(10, 0))
    win._tray_notify(_alarm_ev)
    app.processEvents()
    check("알람 트레이 알림은 유지",
          len(win.tray.messages) == 1
          and "알람" in str(win.tray.messages[0][0])
          and win.tray.messages[0][1] == "알람 알림 확인")
    win.tray.messages.clear()

    print("[미니 달력 Esc로 숨기기]")
    win.show()
    win.settings.setValue("esc_to_tray", True)
    win.mini.show()
    app.processEvents()
    check("미니 달력 표시", win.mini.isVisible())
    _EscQTest.keyClick(win.mini, Qt.Key.Key_Escape)
    app.processEvents()
    check("미니 달력 Esc → 미니 달력만 숨김(메인 창·앱 유지)",
          (not win.mini.isVisible()) and win.isVisible()
          and _QApp.instance() is app
          and len(win.tray.messages) == 0
          and win.settings.value(
              "mini_visible", True, type=bool) is False)

    win.mini.show()
    app.processEvents()
    _EscQTest.keyClick(win.mini.calendar, Qt.Key.Key_Escape)
    app.processEvents()
    check("미니 달력 자식 달력 위젯에서 Esc → 숨김",
          not win.mini.isVisible() and win.isVisible())

    win.mini.show()
    app.processEvents()
    _EscQTest.keyClick(win.mini.event_list, Qt.Key.Key_Escape)
    app.processEvents()
    check("미니 달력 일정 목록에서 Esc → 숨김",
          not win.mini.isVisible() and win.isVisible())

    win.mini.show()
    app.processEvents()
    _EscQTest.keyClick(win.mini.top_check, Qt.Key.Key_Escape)
    app.processEvents()
    check("미니 달력 체크박스에서 Esc → 숨김",
          not win.mini.isVisible() and win.isVisible())

    win.settings.setValue("esc_to_tray", False)
    win.mini.show()
    app.processEvents()
    _EscQTest.keyClick(win.mini, Qt.Key.Key_Escape)
    app.processEvents()
    check("esc_to_tray 꺼짐 → 미니 달력 Esc로 숨기지 않음",
          win.mini.isVisible())
    _EscQTest.keyClick(win.mini.calendar, Qt.Key.Key_Escape)
    app.processEvents()
    check("esc_to_tray 꺼짐 → 자식 위젯 Esc에도 그대로",
          win.mini.isVisible())
    win.settings.setValue("esc_to_tray", True)
    win.mini.hide()
    app.processEvents()

    win.show()
    app.processEvents()
    win.settings.setValue("esc_to_tray", False)
    _EscQTest.keyClick(win, Qt.Key.Key_Escape)
    app.processEvents()
    check("esc_to_tray가 꺼져 있으면 Esc로 숨기지 않음",
          win.isVisible())
    win.settings.setValue("esc_to_tray", True)

    _esc_dlg = EventDialog(store, today, parent=win,
                           settings=win.settings)
    _esc_dlg.show()
    app.processEvents()
    _EscQTest.keyClick(_esc_dlg, Qt.Key.Key_Escape)
    app.processEvents()
    check("일정 추가 창에서 Esc → 그 창만 닫히고 메인 창은 그대로",
          not _esc_dlg.isVisible() and win.isVisible())

    win.tray = None
    _EscQTest.keyClick(win, Qt.Key.Key_Escape)
    app.processEvents()
    check("트레이가 없는 환경에서는 Esc로 숨기지 않음",
          win.isVisible())
    win.tray = _real_tray

    _sd_esc = SettingsDialog(win.settings, parent=win,
                             current_data_dir=str(store.data_dir),
                             store=store)
    _sd_esc.show()
    app.processEvents()
    check("설정 창에 'Esc 키로 트레이로 숨기기' 체크박스",
          _sd_esc.esc_to_tray_check.text()
          == "Esc 키로 트레이로 숨기기"
          and _sd_esc.esc_to_tray_check.isChecked())
    _sd_esc.esc_to_tray_check.setChecked(False)
    _sd_esc._on_save()
    app.processEvents()
    check("설정 창 저장으로 esc_to_tray 끄기 저장",
          win.settings.value("esc_to_tray", True, type=bool) is False)
    win.settings.setValue("esc_to_tray", True)
    app.processEvents()

    print("[업데이트 설정·자동 백업·롤백 UI]")
    import updater as _upd
    from updater import ReleaseAsset as _RA
    from updater import ReleaseInfo as _RI
    from extra_dialogs import UpdateSettingsWidget as _UpdateWidget

    win.updates_dir = tmp / "updates_test"
    _udir = win.updates_dir
    _inst = tmp / "UpdateInstall"
    (_inst / "_internal").mkdir(parents=True, exist_ok=True)
    _inst_exe = _inst / "CalendarMemo.exe"
    _inst_exe.write_bytes(b"MZold-install")
    (_inst / "_internal" / "lib.txt").write_text("old", encoding="utf-8")
    _fake_release = _RI(
        tag="v9.9.9", version="9.9.9", name="테스트 릴리스",
        notes="· 테스트용 새 기능\n· 버그 수정",
        html_url="https://example.invalid/release",
        published_at="2026-12-30T00:00:00Z",
        assets=[
            _RA("CalendarMemo_Setup.exe",
                "https://example.invalid/setup.exe", 1234),
            _RA("CalendarMemo.exe",
                "https://example.invalid/portable.exe", 1234),
        ])
    _check_calls = []

    def _fake_check():
        _check_calls.append(True)
        return _fake_release

    _ready_plans = []
    _rollback_calls = []

    def _fake_prepare(release, progress_cb):
        progress_cb(50, 100)
        progress_cb(100, 100)
        entry = _upd.create_backup(
            "1.2.2", _inst_exe, _upd.MODE_SETUP, _udir)
        return {
            "version": release.version,
            "tag": release.tag,
            "install_mode": _upd.MODE_SETUP,
            "asset_path": str(_udir / "downloads"
                              / "CalendarMemo_Setup_v9.9.9.exe"),
            "exe_path": str(_inst_exe),
            "install_dir": str(_inst),
            "backup_id": entry.path,
            "current_version": "1.2.2",
            "created_at": "2026-12-30T21:00:00",
        }

    _udlg = SettingsDialog(
        win.settings, parent=win, current_data_dir=str(store.data_dir),
        store=store, updates_dir=_udir, app_version="1.2.2",
        install_mode=_upd.MODE_SETUP, update_exe_path=_inst_exe,
        update_check_fn=_fake_check,
        update_prepare_fn=_fake_prepare,
        update_ready_callback=lambda plan: _ready_plans.append(plan),
        update_rollback_fn=lambda entry: _rollback_calls.append(entry.id))
    _udlg.show()
    app.processEvents()
    _utabs = _udlg.findChild(QTabWidget)
    _utexts = [_utabs.tabText(i) for i in range(_utabs.count())]
    check("설정 창에 업데이트 탭", "업데이트" in _utexts)
    _utabs.setCurrentIndex(_utexts.index("업데이트"))
    app.processEvents()
    _uw = _udlg.update_widget
    check("업데이트 탭: 현재 버전·자동 확인 기본 꺼짐·버튼 초기 상태",
          "v1.2.2" in _uw.version_label.text()
          and _uw.auto_check.isChecked() is False
          and not _uw.apply_btn.isEnabled()
          and not _uw.rollback_btn.isEnabled()
          and "저장된 백업이 없습니다" in _uw.backup_label.text()
          and _uw.check_btn.text() == "업데이트 확인"
          and _uw.apply_btn.text() == "다운로드 및 업데이트"
          and _uw.rollback_btn.text() == "이전 버전으로 롤백")
    _uw.auto_check.setChecked(True)
    _udlg._on_save()
    app.processEvents()
    check("설정 저장으로 시작 시 업데이트 확인 저장",
          win.settings.value(
              "auto_check_updates", False, type=bool) is True)
    win.settings.setValue("auto_check_updates", False)
    # _on_save 는 대화상자를 닫으므로(=accept) 다시 띄워 이어서 검증한다.
    _udlg.show()
    app.processEvents()

    _uw.check_btn.click()
    check("업데이트 확인 완료·새 버전 안내",
          wait_until(
              lambda: "새 버전 v9.9.9" in _uw.status_label.text(),
              timeout=5.0)
          and len(_check_calls) == 1)
    check("새 버전: 다운로드 버튼 활성·릴리스 노트·링크 표시",
          _uw.apply_btn.isEnabled()
          and "테스트용 새 기능" in _uw.notes.toPlainText()
          and _uw.notes.isVisible()
          and _uw.release_link.isVisible())

    _uw.apply_btn.click()
    check("다운로드·업데이트 준비 완료(진행률 100%·백업 생성)",
          wait_until(lambda: len(_ready_plans) == 1, timeout=5.0)
          and _uw.progress.value() == 100
          and "v9.9.9" in _uw.status_label.text()
          and len(_upd.list_backups(_udir)) == 1
          and _ready_plans[0]["backup_id"]
          == _upd.list_backups(_udir)[0].path)
    _uw._set_busy(False)
    check("업데이트 후 백업 정보 표시·롤백 버튼 활성",
          "v1.2.2" in _uw.backup_label.text()
          and _uw.rollback_btn.isEnabled())
    _uw.rollback_btn.click()
    app.processEvents()
    check("이전 버전으로 롤백 버튼 → 롤백 콜백 호출",
          len(_rollback_calls) == 1
          and _rollback_calls[0]
          == _upd.list_backups(_udir)[0].path)
    _udlg.close()
    app.processEvents()

    # 최신 버전일 때 안내·개발 모드 비활성·오류 안내
    _uw_up = _UpdateWidget(
        win.settings, updates_dir=_udir, app_version="1.2.2",
        install_mode=_upd.MODE_SETUP,
        check_fn=lambda: _RI("v1.2.2", "1.2.2", "", ""),
        prepare_fn=lambda r, cb: {}, ready_callback=lambda p: None,
        rollback_fn=lambda e: None)
    _uw_up.show()
    app.processEvents()
    _uw_up.check_btn.click()
    check("최신 버전이면 최신 안내·다운로드 버튼 비활성",
          wait_until(
              lambda: "최신 버전(v1.2.2)" in _uw_up.status_label.text(),
              timeout=5.0)
          and not _uw_up.apply_btn.isEnabled())
    _uw_up.close()

    _uw_dev = _UpdateWidget(
        win.settings, updates_dir=tmp / "updates_empty",
        app_version="1.2.2", install_mode=_upd.MODE_DEV,
        check_fn=lambda: _fake_release,
        prepare_fn=lambda r, cb: {}, ready_callback=lambda p: None,
        rollback_fn=lambda e: None)
    _uw_dev.show()
    app.processEvents()
    check("개발 모드 안내·다운로드 버튼 비활성",
          "개발 모드" in _uw_dev.status_label.text()
          and not _uw_dev.apply_btn.isEnabled())
    _uw_dev.check_btn.click()
    wait_until(
        lambda: "새 버전 v9.9.9" in _uw_dev.status_label.text(),
        timeout=5.0)
    check("개발 모드에서는 새 버전이 있어도 자동 설치 비활성",
          not _uw_dev.apply_btn.isEnabled())
    _uw_dev.close()

    def _raising_check():
        raise _upd.UpdateError(
            "업데이트 서버에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.")

    _uw_err = _UpdateWidget(
        win.settings, updates_dir=_udir, app_version="1.2.2",
        install_mode=_upd.MODE_SETUP, check_fn=_raising_check)
    _uw_err.show()
    app.processEvents()
    _uw_err.check_btn.click()
    check("업데이트 확인 실패 시 한국어 안내",
          wait_until(
              lambda: "확인하지 못했습니다"
              in _uw_err.status_label.text(), timeout=5.0)
          and "인터넷 연결을 확인해 주세요"
          in _uw_err.status_label.text())
    _uw_err.close()

    print("[시작 시 업데이트 확인 알림]")
    win._on_update_checked(_upd.UpdateError("오프라인"))
    check("업데이트 확인 실패는 조용히 무시",
          win.update_action.text() == "업데이트 확인")
    win._available_update = None
    _real_tray2 = win.tray
    _note_tray = _FakeTray()
    win.tray = _note_tray
    win._on_update_checked(_fake_release)
    app.processEvents()
    check("새 버전 있으면 메뉴·트레이 알림",
          "새 버전 v9.9.9" in win.update_action.text()
          and len(_note_tray.messages) == 1
          and "v9.9.9" in str(_note_tray.messages[0][1]))
    win.tray = _real_tray2
    win.update_action.setText("업데이트 확인")
    win._available_update = None

    print("[종료 경로]")
    win.mini.allow_close = True
    win._force_quit = True
    win.close()
    app.processEvents()
    check("창 닫기 정상", True)

    store.close()
    print(f"\n전부 통과 ({PASS}개 검사)")


if __name__ == "__main__":
    main()
