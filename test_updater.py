"""업데이트·이전 버전 백업·롤백 테스트 (UI 비의존).

실행: python test_updater.py
"""

import hashlib
import json
import socket
import tempfile
import urllib.error
from datetime import datetime
from pathlib import Path

import updater
from updater import (
    MODE_DEV,
    MODE_PORTABLE,
    MODE_SETUP,
    BackupEntry,
    ReleaseAsset,
    ReleaseInfo,
    UpdateError,
)

PASS = 0


def check(name, condition):
    global PASS
    assert condition, f"실패: {name}"
    PASS += 1
    print(f"  ok - {name}")


def expect_error(name, fn, contains=""):
    try:
        fn()
    except UpdateError as exc:
        check(name, contains in str(exc) if contains else True)
        return exc
    raise AssertionError(f"실패(오류가 나야 함): {name}")


class FakeResponse:
    def __init__(self, payload, headers=None):
        if isinstance(payload, bytes):
            self._data = payload
        else:
            self._data = json.dumps(payload).encode("utf-8")
        self.headers = headers or {}

    def read(self, n=-1):
        if n is None or n < 0:
            data, self._data = self._data, b""
            return data
        data, self._data = self._data[:n], self._data[n:]
        return data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def sample_release_json(version="1.2.3", include_setup=True,
                        include_portable=True, digest=True):
    assets = []
    if include_portable:
        payload = b"MZportable"
        assets.append({
            "name": "CalendarMemo.exe",
            "browser_download_url":
                f"https://github.com/x/releases/download/v{version}/"
                "CalendarMemo.exe",
            "size": len(payload),
            "digest": ("sha256:" + hashlib.sha256(payload).hexdigest())
            if digest else "",
        })
    if include_setup:
        payload = b"MZsetup"
        assets.append({
            "name": "CalendarMemo_Setup.exe",
            "browser_download_url":
                f"https://github.com/x/releases/download/v{version}/"
                "CalendarMemo_Setup.exe",
            "size": len(payload),
            "digest": ("sha256:" + hashlib.sha256(payload).hexdigest())
            if digest else "",
        })
    return {
        "tag_name": f"v{version}",
        "name": f"CalendarMemo v{version}",
        "body": f"## v{version} 변경 사항\n- 테스트",
        "html_url": f"https://github.com/x/releases/tag/v{version}",
        "published_at": "2026-12-30T11:40:31Z",
        "assets": assets,
    }


def test_versions():
    print("[버전 비교]")
    check("v 접두사 제거·정규화",
          updater.normalize_version("v1.2.2") == "1.2.2"
          and updater.normalize_version("1.2.2-beta") == "1.2.2"
          and updater.normalize_version("V2.0") == "2.0")
    check("버전 파싱", updater.parse_version("v1.2.2") == (1, 2, 2)
          and updater.parse_version("1.2") == (1, 2))
    check("compare_versions",
          updater.compare_versions("1.2.2", "1.2.1") == 1
          and updater.compare_versions("1.2.1", "1.2.2") == -1
          and updater.compare_versions("v1.2.2", "1.2.2") == 0)
    check("자릿수 비교(1.10.0 > 1.9.9)",
          updater.compare_versions("1.10.0", "1.9.9") == 1
          and updater.compare_versions("2.0", "1.99.99") == 1)
    check("is_newer",
          updater.is_newer("v1.2.3", "1.2.2") is True
          and updater.is_newer("1.2.2", "1.2.2") is False
          and updater.is_newer("1.2.1", "1.2.2") is False)
    check("버전 형식이 아니면 새 버전으로 보지 않음",
          updater.is_newer("latest", "1.2.2") is False)
    expect_error("잘못된 버전 문자열",
                 lambda: updater.parse_version("abc"), "버전 형식")


def test_parse_release():
    print("[GitHub 릴리스 응답 파싱]")
    info = updater.parse_release(sample_release_json("1.2.3"))
    check("태그·버전·이름·노트",
          info.tag == "v1.2.3" and info.version == "1.2.3"
          and info.name == "CalendarMemo v1.2.3"
          and "테스트" in info.notes
          and info.html_url.endswith("/v1.2.3")
          and info.published_date() == "2026-12-30")
    check("에셋 2개 파싱·digest",
          len(info.assets) == 2
          and info.asset("CalendarMemo_Setup.exe") is not None
          and info.asset("calendarmemo.exe").name == "CalendarMemo.exe"
          and len(info.asset("CalendarMemo.exe").expected_sha256()) == 64)
    check("setup/portable 파일 선택",
          updater.pick_asset(info, MODE_SETUP).name
          == "CalendarMemo_Setup.exe"
          and updater.pick_asset(info, MODE_PORTABLE).name
          == "CalendarMemo.exe"
          and updater.pick_asset(info, MODE_DEV) is None)
    only_portable = updater.parse_release(
        sample_release_json(include_setup=False))
    check("없는 에셋은 None",
          updater.pick_asset(only_portable, MODE_SETUP) is None)
    expect_error("태그 없음",
                 lambda: updater.parse_release({"assets": []}), "태그")
    expect_error("버전 형식 아닌 태그",
                 lambda: updater.parse_release({"tag_name": "latest"}),
                 "버전으로 읽지")


def test_fetch_latest(monkeypatch_holder=None):
    print("[최신 릴리스 조회 오류 처리]")
    orig = updater._urlopen

    def ok(url, timeout):
        return FakeResponse(sample_release_json("1.2.3"))

    updater._urlopen = ok
    try:
        info = updater.fetch_latest_release()
        check("정상 응답 파싱", info.version == "1.2.3")
    finally:
        updater._urlopen = orig

    def raise_exc(exc):
        def _fake(url, timeout):
            raise exc
        return _fake

    cases = [
        ("404 안내", urllib.error.HTTPError(
            "https://x", 404, "Not Found", {}, None),
         "릴리스 정보를 찾을 수 없습니다"),
        ("403 요청 한도 안내", urllib.error.HTTPError(
            "https://x", 403, "Forbidden",
            {"X-RateLimit-Remaining": "0"}, None),
         "요청 한도를 초과"),
        ("429 요청 한도 안내", urllib.error.HTTPError(
            "https://x", 429, "Too Many Requests", {}, None),
         "요청 한도를 초과"),
        ("500 서버 오류 안내", urllib.error.HTTPError(
            "https://x", 500, "Server Error", {}, None),
         "일시적인 오류"),
        ("연결 실패 안내", urllib.error.URLError("Name or service not known"),
         "연결하지 못했습니다"),
        ("시간 초과 안내", urllib.error.URLError(socket.timeout("timed out")),
         "시간이 초과"),
    ]
    for name, exc, needle in cases:
        updater._urlopen = raise_exc(exc)
        try:
            expect_error(name, updater.fetch_latest_release, needle)
        finally:
            updater._urlopen = orig

    updater._urlopen = lambda url, timeout: FakeResponse(b"not json")
    try:
        expect_error("응답이 JSON이 아니면 안내",
                     updater.fetch_latest_release, "응답을 읽지 못했습니다")
    finally:
        updater._urlopen = orig

    def latest_is_word(url, timeout):
        if url == updater.LATEST_RELEASE_URL:
            return FakeResponse({
                "tag_name": "latest", "name": "최신 빌드", "assets": []})
        return FakeResponse([
            sample_release_json("1.2.1"),
            {"tag_name": "latest", "name": "최신", "assets": []},
            sample_release_json("1.2.0"),
        ])

    updater._urlopen = latest_is_word
    try:
        info = updater.fetch_latest_release()
        check("latest 태그면 릴리스 목록에서 가장 높은 버전",
              info.version == "1.2.1")
    finally:
        updater._urlopen = orig


def test_install_mode(root: Path):
    print("[실행 방식 감지]")
    setup_dir = root / "setup_install"
    (setup_dir / "_internal").mkdir(parents=True)
    setup_exe = setup_dir / "CalendarMemo.exe"
    setup_exe.write_bytes(b"MZsetup")
    check("--onedir 설치는 setup",
          updater.detect_install_mode(setup_exe, frozen=True) == MODE_SETUP)
    portable_exe = root / "portable" / "CalendarMemo.exe"
    portable_exe.parent.mkdir(parents=True)
    portable_exe.write_bytes(b"MZportable")
    check("--onefile 단일 exe는 portable",
          updater.detect_install_mode(portable_exe, frozen=True)
          == MODE_PORTABLE)
    check("frozen 아님 → dev",
          updater.detect_install_mode(setup_exe, frozen=False) == MODE_DEV)
    check("current_executable: frozen 만 경로 반환",
          updater.current_executable(frozen=True, exe_path=setup_exe)
          == setup_exe
          and updater.current_executable(
              frozen=False, exe_path=setup_exe) is None)
    check("기본 업데이트 폴더는 updates 하위",
          updater.default_updates_dir().name == "updates"
          and updater.downloads_dir(root).name == "downloads"
          and updater.backups_dir(root).name == "backups")


def test_verify_and_download(root: Path):
    print("[다운로드 검증]")
    folder = root / "verify"
    folder.mkdir()
    empty = folder / "empty.exe"
    empty.write_bytes(b"")
    expect_error("빈 파일 거부",
                 lambda: updater.verify_downloaded_file(
                     empty, min_size=0, verify_pe=False), "비어")
    small = folder / "small.exe"
    small.write_bytes(b"MZ" + b"\0" * 10)
    expect_error("최소 크기 미만 거부",
                 lambda: updater.verify_downloaded_file(
                     small, min_size=100, verify_pe=False), "너무 작")
    expect_error("크기 불일치 거부",
                 lambda: updater.verify_downloaded_file(
                     small, expected_size=999, min_size=0,
                     verify_pe=False), "크기가 올바르지")
    not_pe = folder / "notpe.exe"
    not_pe.write_bytes(b"PK" + b"\0" * 100)
    expect_error("PE(MZ) 아님 거부",
                 lambda: updater.verify_downloaded_file(
                     not_pe, min_size=0, verify_pe=True),
                 "Windows 실행 파일")
    good = folder / "good.exe"
    payload = b"MZ" + b"\x01" * 200
    good.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    expect_error("SHA-256 불일치 거부",
                 lambda: updater.verify_downloaded_file(
                     good, expected_size=len(payload), min_size=0,
                     expected_sha256="0" * 64),
                 "무결성 검사")
    updater.verify_downloaded_file(
        good, expected_size=len(payload), min_size=0,
        expected_sha256="sha256:" + digest.upper(), verify_pe=True)
    check("정상 파일 통과", True)

    print("[에셋 다운로드·진행률]")
    payload = b"MZ" + b"\x02" * 5000
    asset = ReleaseAsset(
        "CalendarMemo_Setup.exe", "https://example.invalid/setup.exe",
        size=len(payload),
        digest="sha256:" + hashlib.sha256(payload).hexdigest())

    def opener(url, timeout):
        return FakeResponse(payload, {"Content-Length": str(len(payload))})

    progress = []
    downloaded = updater.download_asset(
        asset, root / "dl", dest_name="CalendarMemo_Setup_v1.2.3.exe",
        progress_cb=lambda done, total: progress.append((done, total)),
        urlopen_fn=opener, min_size=0)
    check("내려받기 성공·내용 일치",
          downloaded.is_file()
          and downloaded.read_bytes() == payload
          and downloaded.name == "CalendarMemo_Setup_v1.2.3.exe"
          and not downloaded.with_name(
              downloaded.name + ".part").exists())
    check("진행률 콜백(0 → 전체)",
          progress[0] == (0, len(payload))
          and progress[-1] == (len(payload), len(payload)))

    bad_asset = ReleaseAsset(
        "CalendarMemo_Setup.exe", "https://example.invalid/setup.exe",
        size=len(payload), digest="sha256:" + "f" * 64)
    expect_error("해시 불일치 다운로드 거부",
                 lambda: updater.download_asset(
                     bad_asset, root / "dl2", urlopen_fn=opener,
                     min_size=0), "무결성 검사")
    check("실패 시 받은 파일·임시 파일 남지 않음",
          not (root / "dl2" / "CalendarMemo_Setup.exe").exists()
          and not (root / "dl2" / "CalendarMemo_Setup.exe.part").exists())

    def http_404(url, timeout):
        raise urllib.error.HTTPError("https://x", 404, "Not Found", {}, None)

    expect_error("다운로드 404 안내",
                 lambda: updater.download_asset(
                     asset, root / "dl3", urlopen_fn=http_404, min_size=0),
                 "내려받지 못했습니다")

    def url_fail(url, timeout):
        raise urllib.error.URLError("connection refused")

    expect_error("다운로드 연결 실패 안내",
                 lambda: updater.download_asset(
                     asset, root / "dl4", urlopen_fn=url_fail, min_size=0),
                 "내려받지 못했습니다")

    def not_pe(url, timeout):
        return FakeResponse(b"not an exe", {})

    expect_error("PE 아닌 다운로드 거부",
                 lambda: updater.download_asset(
                     ReleaseAsset("CalendarMemo.exe", "https://x/p.exe"),
                     root / "dl5", urlopen_fn=not_pe, min_size=0),
                 "Windows 실행 파일")

    def too_short(url, timeout):
        return FakeResponse(b"MZ12", {})

    expect_error("크기 불일치 다운로드 거부",
                 lambda: updater.download_asset(
                     asset, root / "dl6", urlopen_fn=too_short, min_size=0),
                 "크기가 올바르지")


def test_manifest(root: Path):
    print("[백업 매니페스트 읽기·쓰기]")
    udir = root / "manifest_updates"
    check("매니페스트 없으면 빈 목록", updater.read_manifest(udir) == [])
    entry = BackupEntry(
        path="v1.2.1_20261230-200000", version="1.2.1",
        install_mode=MODE_SETUP, exe_path="/tmp/Install/CalendarMemo.exe",
        created_at="2026-12-30T20:00:00", file_count=5, total_size=1234,
        sha256="a" * 64)
    updater.write_manifest(udir, [entry])
    loaded = updater.read_manifest(udir)
    check("매니페스트 왕복",
          len(loaded) == 1 and loaded[0].to_dict() == entry.to_dict()
          and not updater.manifest_path(udir).with_name(
              updater.MANIFEST_NAME + ".tmp").exists())
    bad = [{"path": ""}, {"path": "x", "version": "1", "install_mode": "??",
                          "exe_path": "e", "created_at": "t"},
           "garbage"]
    updater.manifest_path(udir).write_text(
        json.dumps({"format": 1, "backups": [entry.to_dict()] + bad}),
        encoding="utf-8")
    loaded = updater.read_manifest(udir)
    check("손상된 항목은 건너뛰고 유효한 항목만",
          len(loaded) == 1 and loaded[0].path == entry.path)
    updater.manifest_path(udir).write_text("{broken", encoding="utf-8")
    check("깨진 매니페스트 파일은 빈 목록으로",
          updater.read_manifest(udir) == []
          and updater.list_backups(udir) == [])

    # 백업 폴더가 없는 매니페스트 항목은 목록에서 빠진다.
    updater.write_manifest(udir, [entry])
    check("실제 폴더 없는 항목 제외", updater.list_backups(udir) == []
          and updater.latest_backup(udir) is None)


def make_setup_install(folder: Path, marker: bytes = b"MZold") -> Path:
    (folder / "_internal").mkdir(parents=True, exist_ok=True)
    exe = folder / "CalendarMemo.exe"
    exe.write_bytes(marker)
    (folder / "_internal" / "data.txt").write_text("old-data",
                                                    encoding="utf-8")
    (folder / "unins000.exe").write_bytes(b"MZuninst")
    return exe


def test_backup_and_restore(root: Path):
    print("[설치 버전 백업·정리]")
    install = root / "InstallSetup"
    exe = make_setup_install(install)
    udir = root / "backup_updates"
    entries = []
    for second in (1, 2, 3, 4):
        entry = updater.create_backup(
            "1.2.2", exe, MODE_SETUP, udir,
            now=datetime(2026, 12, 30, 21, 0, second))
        entries.append(entry)
    backups = updater.list_backups(udir)
    check("최근 3개만 보관(오래된 것 정리)",
          len(backups) == 3
          and [b.path for b in backups]
          == [entries[3].path, entries[2].path, entries[1].path])
    bdir = updater.backups_dir(udir)
    check("정리된 백업 폴더 삭제",
          (bdir / entries[3].path).is_dir()
          and not (bdir / entries[0].path).exists())
    newest = backups[0]
    snap = bdir / newest.path
    check("설치 폴더 전체 스냅샷·매니페스트 정보",
          (snap / "CalendarMemo.exe").read_bytes() == b"MZold"
          and (snap / "_internal" / "data.txt").read_text(
              encoding="utf-8") == "old-data"
          and newest.version == "1.2.2"
          and newest.install_mode == MODE_SETUP
          and newest.exe_path == str(exe)
          and newest.file_count == 3
          and len(newest.sha256) == 64
          and newest.sha256 == hashlib.sha256(b"MZold").hexdigest())

    print("[설치 버전 롤백 복원(임시 폴더)]")
    exe.write_bytes(b"MZnew")
    (install / "_internal" / "data.txt").write_text("new-data",
                                                    encoding="utf-8")
    (install / "_internal" / "extra_new.dll").write_bytes(b"new")
    (install / "new_tool.exe").write_bytes(b"MZtool")
    restored = updater.restore_backup_now(newest, udir)
    check("설치 폴더가 백업 시점과 같아짐",
          restored == exe
          and exe.read_bytes() == b"MZold"
          and (install / "_internal" / "data.txt").read_text(
              encoding="utf-8") == "old-data"
          and not (install / "_internal" / "extra_new.dll").exists()
          and not (install / "new_tool.exe").exists()
          and (install / "unins000.exe").is_file())
    expect_error("백업 없는 항목 복원 거부",
                 lambda: updater.restore_backup_now(
                     BackupEntry("missing", "1.0", MODE_SETUP,
                                 str(exe), "2026-01-01T00:00:00"),
                     udir),
                 "찾지 못했습니다")

    print("[포터블 백업·롤백]")
    port_dir = root / "PortableBackup"
    port_dir.mkdir(parents=True, exist_ok=True)
    port_exe = port_dir / "CalendarMemo.exe"
    port_exe.write_bytes(b"MZportable1")
    pentry = updater.create_backup(
        "1.2.2", port_exe, MODE_PORTABLE, udir,
        now=datetime(2026, 12, 30, 22, 0, 0))
    check("포터블은 exe 파일 하나만 백업",
          pentry.file_count == 1
          and pentry.total_size == len(b"MZportable1")
          and (updater.backups_dir(udir) / pentry.path
               / "CalendarMemo.exe").read_bytes() == b"MZportable1"
          and updater.latest_backup(udir).path == pentry.path)
    port_exe.write_bytes(b"MZportable2-new")
    target = updater.restore_backup_now(pentry, udir)
    check("포터블 exe 복원",
          target == port_exe
          and port_exe.read_bytes() == b"MZportable1"
          and not port_exe.with_name(
              port_exe.name + ".rollback.tmp").exists())
    expect_error("없는 파일 백업 거부",
                 lambda: updater.create_backup(
                     "1.2.2", port_dir / "nope.exe", MODE_PORTABLE, udir),
                 "찾지 못했습니다")
    expect_error("dev 모드 백업 거부",
                 lambda: updater.create_backup(
                     "1.2.2", port_exe, MODE_DEV, udir),
                 "백업할 수 없습니다")


def test_prepare_update(root: Path):
    print("[업데이트 준비(다운로드 + 자동 백업)]")
    install = root / "InstallPrepare"
    exe = make_setup_install(install, b"MZoldVersion")
    udir = root / "prepare_updates"
    updater.downloads_dir(udir).mkdir(parents=True)
    stale = updater.downloads_dir(udir) / "CalendarMemo_Setup_v1.0.0.exe"
    stale.write_bytes(b"MZstale")

    setup_payload = b"MZnewSetup" * 100
    portable_payload = b"MZnewPortable"
    release_data = {
        "tag_name": "v1.2.3",
        "name": "v1.2.3",
        "body": "새 버전",
        "html_url": "https://github.com/x/releases/tag/v1.2.3",
        "published_at": "2026-12-31T00:00:00Z",
        "assets": [
            {"name": "CalendarMemo_Setup.exe",
             "browser_download_url": "https://example.invalid/setup.exe",
             "size": len(setup_payload),
             "digest": "sha256:" + hashlib.sha256(
                 setup_payload).hexdigest()},
            {"name": "CalendarMemo.exe",
             "browser_download_url": "https://example.invalid/portable.exe",
             "size": len(portable_payload),
             "digest": "sha256:" + hashlib.sha256(
                 portable_payload).hexdigest()},
        ],
    }
    release = updater.parse_release(release_data)

    def opener(url, timeout):
        if url.endswith("/setup.exe"):
            return FakeResponse(setup_payload, {
                "Content-Length": str(len(setup_payload))})
        return FakeResponse(portable_payload, {
            "Content-Length": str(len(portable_payload))})

    progress = []
    plan = updater.prepare_update(
        release, install_mode=MODE_SETUP, exe_path=exe,
        current_version="1.2.2", updates_dir=udir,
        progress_cb=lambda d, t: progress.append((d, t)),
        urlopen_fn=opener, min_size=0)
    check("계획에 버전·경로·백업 정보",
          plan["version"] == "1.2.3"
          and plan["install_mode"] == MODE_SETUP
          and plan["exe_path"] == str(exe)
          and plan["install_dir"] == str(install)
          and plan["current_version"] == "1.2.2"
          and (updater.backups_dir(udir) / plan["backup_id"]).is_dir())
    downloaded = Path(plan["asset_path"])
    check("버전 이름으로 내려받기·내용 일치",
          downloaded.name == "CalendarMemo_Setup_v1.2.3.exe"
          and downloaded.read_bytes() == setup_payload
          and progress and progress[-1] == (
              len(setup_payload), len(setup_payload)))
    check("지난 다운로드 파일 정리", not stale.exists())
    backups = updater.list_backups(udir)
    check("업데이트 전 현재 버전 자동 백업",
          len(backups) == 1
          and backups[0].path == plan["backup_id"]
          and backups[0].version == "1.2.2"
          and backups[0].install_mode == MODE_SETUP
          and (updater.backups_dir(udir) / backups[0].path
               / "CalendarMemo.exe").read_bytes() == b"MZoldVersion")

    expect_error("이미 최신이면 거부",
                 lambda: updater.prepare_update(
                     release, install_mode=MODE_SETUP, exe_path=exe,
                     current_version="1.2.3", updates_dir=udir,
                     urlopen_fn=opener, min_size=0), "이미 최신")
    expect_error("개발 모드에서는 자동 설치 거부",
                 lambda: updater.prepare_update(
                     release, install_mode=MODE_DEV, exe_path=None,
                     current_version="1.2.2", updates_dir=udir),
                 "개발 모드")
    no_setup = updater.parse_release({
        "tag_name": "v1.2.3", "assets": release_data["assets"][1:]})
    expect_error("필요한 에셋이 없으면 안내",
                 lambda: updater.prepare_update(
                     no_setup, install_mode=MODE_SETUP, exe_path=exe,
                     current_version="1.2.2", updates_dir=udir,
                     urlopen_fn=opener, min_size=0), "필요한 파일")

    # 다운로드 실패(PE 아님) 시 백업은 늘지 않는다.
    def bad_opener(url, timeout):
        return FakeResponse(b"broken-not-pe".ljust(len(setup_payload), b"x"),
                            {"Content-Length": str(len(setup_payload))})

    backup_count = len(updater.list_backups(udir))
    expect_error("손상 다운로드는 업데이트 준비 실패",
                 lambda: updater.prepare_update(
                     release, install_mode=MODE_SETUP, exe_path=exe,
                     current_version="1.2.2", updates_dir=udir,
                     urlopen_fn=bad_opener, min_size=0),
                 "Windows 실행 파일")
    check("실패한 다운로드는 새 백업을 만들지 않음",
          len(updater.list_backups(udir)) == backup_count)

    # 포터블 모드: CalendarMemo.exe 에셋을 쓰고 exe 한 개만 백업한다.
    port_dir = root / "PortablePrepare"
    port_dir.mkdir()
    port_exe = port_dir / "CalendarMemo.exe"
    port_exe.write_bytes(b"MZportOld")
    port_plan = updater.prepare_update(
        release, install_mode=MODE_PORTABLE, exe_path=port_exe,
        current_version="1.2.2", updates_dir=udir,
        urlopen_fn=opener, min_size=0)
    check("포터블 계획·파일 이름",
          port_plan["install_mode"] == MODE_PORTABLE
          and Path(port_plan["asset_path"]).name
          == "CalendarMemo_v1.2.3.exe"
          and Path(port_plan["asset_path"]).read_bytes()
          == portable_payload)
    pentry = updater.list_backups(udir)[0]
    check("포터블 자동 백업", pentry.path == port_plan["backup_id"]
          and pentry.install_mode == MODE_PORTABLE
          and pentry.version == "1.2.2")


def test_scripts(root: Path):
    print("[업데이트·롤백 배치 스크립트]")
    install = root / "ScriptInstall"
    exe = make_setup_install(install)
    udir = root / "script_updates"
    entry = updater.create_backup("1.2.2", exe, MODE_SETUP, udir)
    plan = {
        "version": "1.2.3",
        "install_mode": MODE_SETUP,
        "asset_path": str(root / "dl" / "CalendarMemo_Setup_v1.2.3.exe"),
        "exe_path": str(exe),
        "install_dir": str(install),
        "backup_id": entry.path,
    }
    script = updater.build_update_script(plan, pid=4321)
    check("설치 업데이트 스크립트: PID 대기·무음 설치·재실행",
          'set "WAIT_PID=4321"' in script
          and "tasklist" in script and "goto :ready" in script
          and "ping -n 2 127.0.0.1" in script
          and "/SILENT" in script and "/SUPPRESSMSGBOXES" in script
          and "/NORESTART" in script
          and f'/DIR="{install}"' in script
          and f'start "" "{exe}"' in script
          and 'del "%~f0"' in script
          and "\r\n" in script)
    check("스크립트가 UTF-8 코드페이지 설정",
          script.startswith("@echo off\r\nchcp 65001 >nul"))
    portable_plan = dict(plan, install_mode=MODE_PORTABLE,
                         asset_path=str(root / "dl" / "CalendarMemo_v1.2.3.exe"))
    pscript = updater.build_update_script(portable_plan, pid=99)
    check("포터블 업데이트 스크립트: 종료 대기 후 exe 교체·재실행",
          f'copy /Y "{portable_plan["asset_path"]}" "{exe}"' in pscript
          and 'set "WAIT_PID=99"' in pscript
          and f'start "" "{exe}"' in pscript
          and "if errorlevel 1" in pscript)
    pct = updater.build_update_script(
        dict(plan, asset_path=str(root / "100%완료" / "setup.exe")))
    check("경로의 % 문자를 배치용으로 이스케이프",
          "100%%완료" in pct)
    expect_error("따옴표 들어간 경로 거부",
                 lambda: updater.build_update_script(
                     dict(plan, asset_path='C:\\bad"path.exe')),
                 "사용할 수 없는 문자")
    expect_error("dev 모드 스크립트 거부",
                 lambda: updater.build_update_script(
                     dict(plan, install_mode=MODE_DEV)),
                 "만들 수 없습니다")

    rscript = updater.build_rollback_script(entry, udir, pid=555)
    backup_root = updater.backups_dir(udir) / entry.path
    check("설치 롤백 스크립트: PID 대기 후 robocopy /MIR 복원·재실행",
          'set "WAIT_PID=555"' in rscript
          and f'robocopy "{backup_root}" "{install}" /MIR' in rscript
          and f'start "" "{exe}"' in rscript
          and 'del "%~f0"' in rscript)

    port_dir = root / "ScriptPortable"
    port_dir.mkdir()
    port_exe = port_dir / "CalendarMemo.exe"
    port_exe.write_bytes(b"MZport1")
    pentry = updater.create_backup("1.2.2", port_exe, MODE_PORTABLE, udir)
    prscript = updater.build_rollback_script(pentry, udir, pid=777)
    check("포터블 롤백 스크립트: 백업 exe 복사 후 재실행",
          f'copy /Y "{updater.backups_dir(udir) / pentry.path / "CalendarMemo.exe"}" '
          f'"{port_exe}"' in prscript
          and f'start "" "{port_exe}"' in prscript)

    print("[스크립트 실행(런처 주입)]")
    launched = []
    script_path = updater.launch_update(
        plan, udir, pid=111, launcher=lambda args: launched.append(args))
    check("launch_update: 스크립트 저장·cmd 실행 위임",
          script_path.is_file()
          and script_path.parent == updater.scripts_dir(udir)
          and script_path.name.startswith("update_v1.2.3_")
          and script_path.read_bytes().decode("utf-8") ==
          updater.build_update_script(plan, pid=111)
          and launched == [["cmd.exe", "/c", str(script_path)]])
    launched.clear()
    rb_path = updater.launch_rollback(
        entry, udir, pid=222, launcher=lambda args: launched.append(args))
    check("launch_rollback: 스크립트 저장·cmd 실행 위임",
          rb_path.is_file()
          and rb_path.name.startswith("rollback_v1.2.2_")
          and "robocopy" in rb_path.read_text(encoding="utf-8")
          and launched == [["cmd.exe", "/c", str(rb_path)]])
    if updater.os.name != "nt":
        expect_error("비-Windows 기본 런처는 안내",
                     lambda: updater.launch_update(plan, udir, pid=1),
                     "Windows에서만")


def test_helpers():
    print("[표시 도우미]")
    check("human_size",
          updater.human_size(512) == "512 B"
          and updater.human_size(2048) == "2.0 KB"
          and updater.human_size(5 * 1024 * 1024) == "5.0 MB"
          and updater.human_size(0) == "0 B")
    check("format_timestamp",
          updater.format_timestamp("2026-12-30T21:05:09")
          == "2026-12-30 21:05"
          and updater.format_timestamp("잘못된값") == "잘못된값")


def test_version_consistency():
    print("[버전 문자열 일치]")
    root = Path(__file__).resolve().parent
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    check("VERSION 파일 = 1.2.2", version == "1.2.2")
    check("updater.APP_VERSION 일치", updater.APP_VERSION == version)
    backup_text = (root / "backup.py").read_text(encoding="utf-8")
    check("backup.py APP_VERSION 일치",
          f'APP_VERSION = "{version}"' in backup_text)
    iss = (root / "installer" / "CalendarMemo.iss").read_text(
        encoding="utf-8")
    check("installer MyAppVersion 일치",
          f'#define MyAppVersion "{version}"' in iss
          and "UsePreviousTasks=yes" in iss)
    verify = (root / "packaging" / "verify_release.ps1").read_text(
        encoding="utf-8")
    check("verify_release.ps1 기본 버전 일치",
          f'[string]$Version = "{version}"' in verify)
    build = (root / "packaging" / "build_release.ps1").read_text(
        encoding="utf-8")
    check("build_release.ps1 기본 버전·test_updater 포함",
          f'$Version = "{version}"' in build
          and "test_updater.py" in build)
    spec = (root / "packaging" / "CalendarMemo.spec").read_text(
        encoding="utf-8")
    check("spec 문서 버전 표시",
          f"v{version}" in spec)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        test_versions()
        test_parse_release()
        test_fetch_latest()
        test_install_mode(root)
        test_verify_and_download(root)
        test_manifest(root)
        test_backup_and_restore(root)
        test_prepare_update(root)
        test_scripts(root)
        test_helpers()
        test_version_consistency()
    print(f"\n전부 통과 ({PASS}개 검사)")


if __name__ == "__main__":
    main()
