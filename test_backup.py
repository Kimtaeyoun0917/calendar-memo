"""백업·복원·통째로 백업 테스트 (UI 비의존).

실행: python test_backup.py
"""

import json
import tempfile
import zipfile
from datetime import date, time
from pathlib import Path

from backup import (
    BackupError,
    FullBackupUnavailable,
    apply_settings,
    build_full_backup_exe,
    build_install_script,
    build_sed_text,
    create_backup_zip,
    decode_settings,
    encode_settings,
    inspect_backup,
    restore_backup,
)
from db import Event, Store

PASS = 0


def check(name, condition):
    global PASS
    assert condition, f"실패: {name}"
    PASS += 1
    print(f"  ok - {name}")


def make_store(folder: Path) -> Store:
    store = Store(folder)
    ev_id = store.add_event(Event(
        id=None, title="백업 테스트 회의", date=date(2026, 12, 20),
        start_time=time(9, 30), end_time=time(10, 30),
        memo="메모 내용", category="업무"))
    src = folder / "원본첨부.txt"
    src.write_text("첨부 내용", encoding="utf-8")
    store.add_attachment(ev_id, src, "원본첨부.txt")
    trash_id = store.add_event(Event(
        id=None, title="휴지통 일정", date=date(2026, 12, 21)))
    store.delete_event(trash_id)
    (folder / "holidays_cache.json").write_text(
        '{"holidays": {}}', encoding="utf-8")
    return store


SETTINGS = {
    "font_pt": 14,
    "theme_mode": "dark",
    "opt_weather": False,
    "weather_lat": 36.35,
    "mini_geometry": b"\x01\x02\x03",
    "splitter_sizes": [320, 420],
    "data_dir": "D:\\동기화\\CalendarMemo",
}


def test_roundtrip(tmp: Path):
    print("[백업 생성 → 검사 → 복원 왕복]")
    store = make_store(tmp / "data1")
    backup_path = tmp / "백업.zip"
    info = create_backup_zip(store, backup_path, settings=SETTINGS)
    check("백업 파일 생성", backup_path.is_file())
    check("일정 개수 기록", info.event_count == 2 and info.trash_count == 1)
    check("첨부 개수 기록", info.attachment_count == 1)
    with zipfile.ZipFile(backup_path) as zf:
        names = zf.namelist()
        manifest = json.loads(zf.read("manifest.json"))
    check("매니페스트 포함", "manifest.json" in names
          and manifest["format"] == "calendarmemo-backup"
          and manifest["app_version"]
          and manifest["created_at"])
    check("DB·첨부·설정·공휴일 캐시 포함",
          "calendar.db" in names and "settings.json" in names
          and "holidays_cache.json" in names
          and any(n.startswith("attachments/") for n in names))
    check("매니페스트 해시 목록",
          all(e["sha256"] and e["size"] >= 0
              for e in manifest["files"]))

    inspected = inspect_backup(backup_path)
    check("검사 통과·요약", inspected.event_count == 2
          and inspected.has_settings
          and "일정: 2개" in inspected.summary())

    # 다른 폴더(다른 컴퓨터 가정)에 복원
    store2 = Store(tmp / "data2")
    store2.add_event(Event(id=None, title="기존 일정",
                           date=date(2026, 1, 1)))
    result = restore_backup(store2, backup_path,
                            current_settings={"font_pt": 10})
    titles = [e.title for e in store2.list_all_events(include_trash=True)]
    check("복원 후 일정 교체",
          "백업 테스트 회의" in titles and "기존 일정" not in titles
          and "휴지통 일정" in titles)
    ev = [e for e in store2.list_all_events()
          if e.title == "백업 테스트 회의"][0]
    atts = store2.list_attachments(ev.id)
    check("첨부 복원", len(atts) == 1
          and (store2.attachments_dir / atts[0].stored_name)
          .read_text(encoding="utf-8") == "첨부 내용")
    check("공휴일 캐시 복원",
          (tmp / "data2" / "holidays_cache.json").is_file())
    check("설정 디코딩 동일성",
          result.settings["font_pt"] == 14
          and result.settings["theme_mode"] == "dark"
          and result.settings["opt_weather"] is False
          and result.settings["mini_geometry"] == b"\x01\x02\x03"
          and result.settings["splitter_sizes"] == [320, 420])
    check("복원 전 자동 백업 남음",
          result.auto_backup_path is not None
          and result.auto_backup_path.is_file()
          and "복원전" in result.auto_backup_path.name)
    auto_info = inspect_backup(result.auto_backup_path)
    check("자동 백업으로 되돌리기 가능", auto_info.event_count == 1)
    store.close()
    store2.close()


def test_settings_codec(tmp: Path):
    print("[설정 직렬화]")
    encoded = encode_settings(SETTINGS)
    json.dumps(encoded)  # JSON 가능해야 한다
    decoded = decode_settings(encoded)
    check("왕복 동일", decoded == SETTINGS)

    class FakeSettings:
        def __init__(self):
            self.values = {"old": 1, "data_dir": "C:\\old"}

        def allKeys(self):
            return list(self.values)

        def remove(self, key):
            self.values.pop(key, None)

        def setValue(self, key, value):
            self.values[key] = value

        def sync(self):
            pass

    fake = FakeSettings()
    apply_settings(fake, decoded, data_dir_value=None)
    check("적용 시 기존 설정 교체·data_dir 제거",
          "old" not in fake.values and "data_dir" not in fake.values
          and fake.values["font_pt"] == 14)
    apply_settings(fake, decoded, data_dir_value="E:\\현재폴더")
    check("data_dir 현재 폴더로 유지",
          fake.values["data_dir"] == "E:\\현재폴더")


def _rewrite_zip(src: Path, dest: Path, transform):
    with zipfile.ZipFile(src) as zin, \
            zipfile.ZipFile(dest, "w") as zout:
        for name in zin.namelist():
            data = zin.read(name)
            new = transform(name, data)
            if new is not None:
                zout.writestr(name, new)


def test_corrupt(tmp: Path):
    print("[손상 백업 거부]")
    store = make_store(tmp / "data3")
    good = tmp / "good.zip"
    create_backup_zip(store, good, settings=SETTINGS)

    tampered = tmp / "tampered.zip"
    _rewrite_zip(good, tampered, lambda name, data:
                 data + b"x" if name.startswith("attachments/")
                 else data)
    try:
        inspect_backup(tampered)
        check("내용 변조 거부", False)
    except BackupError as exc:
        check("내용 변조 거부", "손상" in str(exc)
              or "다릅니다" in str(exc))

    missing = tmp / "missing.zip"
    _rewrite_zip(good, missing, lambda name, data:
                 None if name.startswith("attachments/") else data)
    try:
        inspect_backup(missing)
        check("파일 누락 거부", False)
    except BackupError as exc:
        check("파일 누락 거부", "빠져" in str(exc))

    bad_manifest = tmp / "bad-manifest.zip"
    _rewrite_zip(good, bad_manifest, lambda name, data:
                 b"{not json" if name == "manifest.json" else data)
    try:
        inspect_backup(bad_manifest)
        check("매니페스트 손상 거부", False)
    except BackupError:
        check("매니페스트 손상 거부", True)

    not_zip = tmp / "not.zip"
    not_zip.write_text("그냥 텍스트", encoding="utf-8")
    try:
        inspect_backup(not_zip)
        check("zip 아님 거부", False)
    except BackupError:
        check("zip 아님 거부", True)

    traversal = tmp / "traversal.zip"
    with zipfile.ZipFile(good) as zin, \
            zipfile.ZipFile(traversal, "w") as zout:
        for name in zin.namelist():
            zout.writestr(name, zin.read(name))
        zout.writestr("../evil.txt", "evil")
    try:
        inspect_backup(traversal)
        check("경로 탈출 거부", False)
    except BackupError:
        check("경로 탈출 거부", True)

    # 손상 백업 복원 시 기존 데이터가 그대로여야 한다
    before = [e.title for e in store.list_all_events(include_trash=True)]
    try:
        restore_backup(store, tampered)
        check("손상 복원 거부", False)
    except BackupError:
        after = [e.title
                 for e in store.list_all_events(include_trash=True)]
        check("손상 복원 거부·기존 데이터 유지", before == after)
    store.close()


def test_legacy(tmp: Path):
    print("[옛 형식 백업]")
    store = make_store(tmp / "data4")
    legacy = tmp / "legacy.zip"
    store.backup_zip(legacy)   # 매니페스트 없는 옛 백업
    info = inspect_backup(legacy)
    check("옛 백업 검사 통과", info.legacy and info.event_count == 2)
    store2 = Store(tmp / "data5")
    result = restore_backup(store2, legacy)
    check("옛 백업 복원", result.settings is None
          and len(store2.list_all_events(include_trash=True)) == 2)
    store.close()
    store2.close()


def test_full_backup(tmp: Path):
    print("[통째로 백업]")
    store = make_store(tmp / "data6")
    fake_exe = tmp / "CalendarMemo.exe"
    fake_exe.write_bytes(b"MZ fake exe")

    # 개발 모드: exe 없음
    try:
        build_full_backup_exe(store, tmp / "out.exe", app_exe=None,
                              is_windows=True)
        check("개발 모드 안내", False)
    except FullBackupUnavailable as exc:
        check("개발 모드 안내", "개발 모드" in str(exc))

    # IExpress 성공 경로 (가짜 실행기로 흉내)
    captured = {}

    def fake_runner(cmd):
        sed_path = Path(cmd[-1])
        captured["cmd"] = cmd
        captured["sed"] = sed_path.read_bytes().decode("cp949")
        staging = Path(captured["sed"].split("SourceFiles0=")[1]
                       .splitlines()[0].rstrip("\\"))
        captured["staging_files"] = sorted(
            p.name for p in staging.iterdir())
        script = (staging / "install.ps1").read_bytes()
        captured["script_bom"] = script.startswith(b"\xef\xbb\xbf")
        captured["script"] = script.decode("utf-8-sig")
        with zipfile.ZipFile(staging / "backup.zip") as zf:
            captured["backup_names"] = zf.namelist()
        strings = captured["sed"].split("[Strings]", 1)[1]
        target = Path(strings.split("TargetName=", 1)[1]
                      .splitlines()[0])
        target.write_bytes(b"MZ installer")
        return 0

    (tmp / "iexpress.exe").write_bytes(b"MZ")
    dest = tmp / "CalendarMemo-백업-20261216.exe"
    result = build_full_backup_exe(
        store, dest, settings=SETTINGS, app_exe=fake_exe,
        iexpress_path=tmp / "iexpress.exe", runner=fake_runner,
        is_windows=True)
    check("IExpress 설치 exe 생성",
          result.method == "iexpress" and dest.is_file())
    check("SED에 파일·실행 명령 포함",
          'FILE0="CalendarMemo.exe"' in captured["sed"]
          and "install.ps1" in captured["sed"]
          and "powershell.exe" in captured["sed"])
    check("패키지 구성", captured["staging_files"] == [
        "CalendarMemo.exe", "backup.zip", "install.ps1"])
    check("데이터 백업 포함", "manifest.json"
          in captured["backup_names"])
    check("설치 스크립트 BOM·복원 경로",
          captured["script_bom"]
          and "LOCALAPPDATA" in captured["script"]
          and "pending_settings.json" in captured["script"]
          and "Get-FileHash" in captured["script"]
          and "CreateShortcut" in captured["script"])

    # IExpress 실패 → zip 폴백
    result2 = build_full_backup_exe(
        store, tmp / "폴백.exe", settings=SETTINGS, app_exe=fake_exe,
        iexpress_path=tmp / "iexpress.exe",
        runner=lambda cmd: 1, is_windows=True)
    check("실패 시 zip 폴백",
          result2.method == "zip-fallback"
          and result2.path.suffix == ".zip"
          and result2.path.is_file() and result2.reason)
    with zipfile.ZipFile(result2.path) as zf:
        names = zf.namelist()
    check("폴백 zip 구성",
          "CalendarMemo.exe" in names and "backup.zip" in names
          and "install.ps1" in names and "설치-복원.bat" in names)

    # 윈도우 아님 → zip 폴백
    result3 = build_full_backup_exe(
        store, tmp / "리눅스.exe", settings=SETTINGS,
        app_exe=fake_exe, is_windows=False)
    check("비윈도우 zip 폴백", result3.method == "zip-fallback")
    store.close()


def test_script_and_sed():
    print("[설치 스크립트·SED 생성]")
    script = build_install_script()
    check("덮어쓰기 확인 포함", "덮어쓸까요" in script)
    check("복원 전 자동 백업 포함", "auto-backups" in script)
    check("바로가기 생성 포함", "Desktop" in script
          and "Programs" in script)
    sed = build_sed_text(Path("C:\\staging"), Path("C:\\out\\setup.exe"),
                         ["CalendarMemo.exe", "backup.zip",
                          "install.ps1"])
    check("SED 형식", "[Version]" in sed and "Class=IEXPRESS" in sed
          and "TargetName=C:\\out\\setup.exe" in sed
          and "%FILE2%=" in sed)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        test_roundtrip(root)
        test_settings_codec(root)
        test_corrupt(root)
        test_legacy(root)
        test_full_backup(root)
        test_script_and_sed()
    print(f"\n전부 통과 ({PASS}개 검사)")


if __name__ == "__main__":
    main()
