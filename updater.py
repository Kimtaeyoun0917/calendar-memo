"""프로그램 업데이트·이전 버전 백업·롤백 로직. UI(PyQt6)에 의존하지 않는다.

GitHub Releases API(``/releases/latest``)로 새 버전을 확인하고,
설치 프로그램(Setup, --onedir) 방식과 포터블(단일 exe, --onefile) 방식에
맞게 내려받아 적용한다.

- 업데이트 전에 현재 실행 중인 프로그램(설치 폴더 전체 또는 exe)을
  ``%APPDATA%\\CalendarMemo\\updates\\backups\\`` 에 백업한다(최근 3개 보관).
- 적용/롤백은 실행 중인 exe 가 잠겨 있으므로, 별도의 cmd 배치 파일을
  띄워 프로세스 종료를 기다린 뒤 파일을 바꾸고 다시 실행한다.
- 일정 데이터(``%APPDATA%\\CalendarMemo\\*.db``)는 건드리지 않는다.
- 표준 라이브러리만 사용한다(EXE 크기 증가 방지).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

APP_NAME = "CalendarMemo"
APP_VERSION = "1.2.2"
GITHUB_REPO = "Kimtaeyoun0917/calendar-memo"
LATEST_RELEASE_URL = (
    f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest")
RELEASES_URL = (
    f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=20")
USER_AGENT = f"CalendarMemo-Updater/{APP_VERSION}"

SETUP_ASSET_NAME = "CalendarMemo_Setup.exe"
PORTABLE_ASSET_NAME = "CalendarMemo.exe"
MODE_SETUP = "setup"          # 설치 프로그램(--onedir, _internal 폴더 있음)
MODE_PORTABLE = "portable"    # 포터블 단일 exe(--onefile)
MODE_DEV = "dev"              # python main.py (개발 모드)

MODE_LABELS = {
    MODE_SETUP: "설치 프로그램 버전",
    MODE_PORTABLE: "포터블 버전",
    MODE_DEV: "개발 실행 (자동 설치 불가)",
}

MAX_BACKUPS = 3
MANIFEST_NAME = "backup_manifest.json"
MANIFEST_FORMAT = 1
MIN_DOWNLOAD_SIZE = 500 * 1024      # 500 KB 미만이면 손상으로 본다
DOWNLOAD_CHUNK = 64 * 1024
HTTP_TIMEOUT = 15
DOWNLOAD_TIMEOUT = 120

# Windows 프로세스 생성 플래그 (다른 OS에는 없으므로 상수로 둔다)
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


class UpdateError(Exception):
    """업데이트·백업·롤백이 실패했을 때 (이유는 한국어 메시지)."""


# ---------------------------------------------------------------------------
# 버전 비교
# ---------------------------------------------------------------------------

_VERSION_CORE = re.compile(r"\d+(?:\.\d+)*")


def normalize_version(text: str) -> str:
    """'v1.2.2' / '1.2.2' / '1.2.2-beta' → '1.2.2'."""
    s = str(text or "").strip()
    if s[:1] in ("v", "V"):
        s = s[1:]
    match = _VERSION_CORE.match(s)
    return match.group(0) if match else s


def parse_version(text: str) -> tuple[int, ...]:
    """버전 문자열을 비교 가능한 정수 튜플로 바꾼다."""
    core = normalize_version(text)
    if not _VERSION_CORE.fullmatch(core):
        raise UpdateError(f"버전 형식을 읽지 못했습니다: {text!r}")
    return tuple(int(part) for part in core.split("."))


def compare_versions(a: str, b: str) -> int:
    """a > b 이면 1, 같으면 0, a < b 이면 -1."""
    pa = list(parse_version(a))
    pb = list(parse_version(b))
    width = max(len(pa), len(pb))
    pa += [0] * (width - len(pa))
    pb += [0] * (width - len(pb))
    return (pa > pb) - (pa < pb)


def is_newer(latest: str, current: str) -> bool:
    """latest 가 current 보다 새 버전인지. 버전 형식이 아니면 False."""
    try:
        return compare_versions(latest, current) > 0
    except UpdateError:
        return False


# ---------------------------------------------------------------------------
# GitHub Releases 응답
# ---------------------------------------------------------------------------

@dataclass
class ReleaseAsset:
    name: str
    url: str
    size: int = 0
    digest: str = ""      # GitHub API의 "sha256:<hex>" (없으면 "")

    def expected_sha256(self) -> str:
        value = (self.digest or "").strip().lower()
        if value.startswith("sha256:"):
            return value[len("sha256:"):]
        return ""


@dataclass
class ReleaseInfo:
    tag: str
    version: str
    name: str = ""
    notes: str = ""
    html_url: str = ""
    published_at: str = ""
    assets: list[ReleaseAsset] = field(default_factory=list)

    def asset(self, name: str) -> Optional[ReleaseAsset]:
        wanted = name.strip().lower()
        for asset in self.assets:
            if asset.name.strip().lower() == wanted and asset.url:
                return asset
        return None

    def published_date(self) -> str:
        return (self.published_at or "")[:10]


def parse_release(data: dict) -> ReleaseInfo:
    """GitHub Releases API JSON(dict)을 ReleaseInfo 로 바꾼다."""
    if not isinstance(data, dict):
        raise UpdateError("업데이트 정보 형식이 올바르지 않습니다.")
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        raise UpdateError("업데이트 정보에 버전 태그가 없습니다.")
    version = normalize_version(tag)
    if not _VERSION_CORE.fullmatch(version):
        raise UpdateError(
            f"업데이트 태그를 버전으로 읽지 못했습니다: {tag!r}")
    assets: list[ReleaseAsset] = []
    for raw in data.get("assets") or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        url = str(raw.get("browser_download_url") or "").strip()
        if not name or not url:
            continue
        try:
            size = int(raw.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        assets.append(ReleaseAsset(
            name=name, url=url, size=size,
            digest=str(raw.get("digest") or "")))
    return ReleaseInfo(
        tag=tag,
        version=version,
        name=str(data.get("name") or tag),
        notes=str(data.get("body") or ""),
        html_url=str(data.get("html_url") or ""),
        published_at=str(data.get("published_at") or ""),
        assets=assets,
    )


def _urlopen(url: str, timeout: float):
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    })
    return urllib.request.urlopen(request, timeout=timeout)


def _urlopen_download(url: str, timeout: float):
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(request, timeout=timeout)


def _http_error_message(exc: urllib.error.HTTPError) -> str:
    code = int(getattr(exc, "code", 0) or 0)
    if code == 404:
        return ("공개된 릴리스 정보를 찾을 수 없습니다. "
                "(아직 새 버전이 올라오지 않았을 수 있습니다)")
    if code in (403, 429):
        remaining = ""
        try:
            remaining = str((exc.headers or {}).get(
                "X-RateLimit-Remaining", ""))
        except Exception:  # noqa: BLE001
            remaining = ""
        if code == 429 or remaining == "0":
            return "GitHub 요청 한도를 초과했습니다. 잠시 후 다시 시도해 주세요."
        return f"GitHub 서버가 요청을 거부했습니다. (HTTP {code})"
    if code >= 500:
        return (f"GitHub 서버에 일시적인 오류가 있습니다. (HTTP {code}) "
                "잠시 후 다시 시도해 주세요.")
    return f"업데이트 서버 오류가 발생했습니다. (HTTP {code})"


def _network_error_message(exc: BaseException) -> str:
    reason = getattr(exc, "reason", exc)
    text = str(reason).lower()
    if (isinstance(reason, (socket.timeout, TimeoutError))
            or "timed out" in text or "timeout" in text):
        return "업데이트 서버 연결 시간이 초과됐습니다. 인터넷 연결을 확인해 주세요."
    return "업데이트 서버에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요."


def _read_json(url: str, timeout: float = HTTP_TIMEOUT):
    try:
        with _urlopen(url, timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise UpdateError(_http_error_message(exc)) from exc
    except (urllib.error.URLError, socket.timeout, TimeoutError,
            OSError) as exc:
        raise UpdateError(_network_error_message(exc)) from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise UpdateError("업데이트 서버 응답을 읽지 못했습니다.") from exc


def fetch_latest_release(timeout: float = HTTP_TIMEOUT) -> ReleaseInfo:
    """GitHub Releases의 최신 릴리스를 가져온다."""
    data = _read_json(LATEST_RELEASE_URL, timeout)
    try:
        return parse_release(data)
    except UpdateError:
        # 태그가 'latest' 처럼 버전 형식이 아니면 최근 릴리스 목록에서
        # 가장 높은 버전을 고른다.
        items = _read_json(RELEASES_URL, timeout)
        if not isinstance(items, list):
            raise UpdateError("업데이트 정보를 읽지 못했습니다.")
        candidates: list[ReleaseInfo] = []
        for item in items:
            if not isinstance(item, dict) or item.get("draft"):
                continue
            try:
                release = parse_release(item)
            except UpdateError:
                continue
            candidates.append(release)
        if not candidates:
            raise UpdateError("공개된 릴리스 정보를 찾을 수 없습니다.")
        best = candidates[0]
        for release in candidates[1:]:
            if compare_versions(release.version, best.version) > 0:
                best = release
        return best


def pick_asset(release: ReleaseInfo,
               install_mode: str) -> Optional[ReleaseAsset]:
    """실행 방식에 맞는 내려받기 파일을 고른다."""
    if install_mode == MODE_SETUP:
        return release.asset(SETUP_ASSET_NAME)
    if install_mode == MODE_PORTABLE:
        return release.asset(PORTABLE_ASSET_NAME)
    return None


# ---------------------------------------------------------------------------
# 실행 방식·폴더
# ---------------------------------------------------------------------------

def current_executable(frozen: Optional[bool] = None,
                       exe_path: Optional[Path] = None) -> Optional[Path]:
    """빌드된 exe 로 실행 중이면 그 경로, 개발 모드면 None."""
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        return None
    exe = Path(exe_path) if exe_path is not None else Path(sys.executable)
    if exe.suffix.lower() == ".exe" and exe.is_file():
        return exe
    return None


def detect_install_mode(exe_path: Optional[Path] = None,
                        frozen: Optional[bool] = None) -> str:
    """setup(설치 프로그램 --onedir) / portable(단일 exe) / dev 구분."""
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        return MODE_DEV
    exe = Path(exe_path) if exe_path is not None else Path(sys.executable)
    if (exe.parent / "_internal").is_dir():
        return MODE_SETUP
    return MODE_PORTABLE


def default_updates_dir() -> Path:
    """업데이트 파일·백업 보관 폴더.

    사용자 데이터(calendar.db 등)가 있는 폴더와 같은 곳 아래 ``updates``
    를 쓴다(Windows: ``%APPDATA%\\CalendarMemo\\updates``).
    """
    override = os.environ.get("CALENDAR_MEMO_HOME")
    if override:
        return Path(override) / "updates"
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / APP_NAME / "updates"
    return Path.home() / ".local" / "share" / APP_NAME / "updates"


def downloads_dir(updates_dir) -> Path:
    return Path(updates_dir) / "downloads"


def backups_dir(updates_dir) -> Path:
    return Path(updates_dir) / "backups"


def scripts_dir(updates_dir) -> Path:
    return Path(updates_dir) / "scripts"


def manifest_path(updates_dir) -> Path:
    return backups_dir(updates_dir) / MANIFEST_NAME


# ---------------------------------------------------------------------------
# 백업 매니페스트
# ---------------------------------------------------------------------------

@dataclass
class BackupEntry:
    path: str               # backups 폴더 기준 상대 폴더 이름
    version: str
    install_mode: str
    exe_path: str
    created_at: str
    file_count: int = 0
    total_size: int = 0
    sha256: str = ""

    @property
    def id(self) -> str:
        return self.path

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "version": self.version,
            "install_mode": self.install_mode,
            "exe_path": self.exe_path,
            "created_at": self.created_at,
            "file_count": int(self.file_count),
            "total_size": int(self.total_size),
            "sha256": self.sha256,
        }

    @classmethod
    def from_dict(cls, data) -> Optional["BackupEntry"]:
        if not isinstance(data, dict):
            return None
        try:
            path = str(data.get("path") or "").strip()
            version = str(data.get("version") or "").strip()
            mode = str(data.get("install_mode") or "").strip()
            exe_path = str(data.get("exe_path") or "").strip()
            created_at = str(data.get("created_at") or "").strip()
        except (TypeError, ValueError):
            return None
        if not path or not version or not exe_path or not created_at:
            return None
        if mode not in (MODE_SETUP, MODE_PORTABLE):
            return None
        try:
            file_count = int(data.get("file_count") or 0)
            total_size = int(data.get("total_size") or 0)
        except (TypeError, ValueError):
            file_count, total_size = 0, 0
        return cls(
            path=path, version=version, install_mode=mode,
            exe_path=exe_path, created_at=created_at,
            file_count=file_count, total_size=total_size,
            sha256=str(data.get("sha256") or ""),
        )


def _load_manifest_raw(updates_dir) -> dict:
    path = manifest_path(updates_dir)
    if not path.is_file():
        return {"format": MANIFEST_FORMAT, "backups": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {"format": MANIFEST_FORMAT, "backups": []}
    if not isinstance(data, dict) or not isinstance(
            data.get("backups"), list):
        return {"format": MANIFEST_FORMAT, "backups": []}
    return data


def read_manifest(updates_dir) -> list[BackupEntry]:
    """매니페스트의 백업 목록(최신 순). 손상된 항목은 건너뛴다."""
    data = _load_manifest_raw(updates_dir)
    entries: list[BackupEntry] = []
    for raw in data.get("backups", []):
        entry = BackupEntry.from_dict(raw)
        if entry is not None:
            entries.append(entry)
    return entries


def write_manifest(updates_dir, entries: list[BackupEntry]) -> None:
    """백업 목록을 매니페스트 파일에 원자적으로 저장한다."""
    folder = backups_dir(updates_dir)
    folder.mkdir(parents=True, exist_ok=True)
    payload = {
        "format": MANIFEST_FORMAT,
        "backups": [entry.to_dict() for entry in entries],
    }
    dest = manifest_path(updates_dir)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8")
    os.replace(tmp, dest)


def list_backups(updates_dir) -> list[BackupEntry]:
    """실제 백업 폴더가 남아 있는 항목만 최신 순으로 돌려준다."""
    folder = backups_dir(updates_dir)
    result = []
    for entry in read_manifest(updates_dir):
        if (folder / entry.path).is_dir():
            result.append(entry)
    return result


def latest_backup(updates_dir) -> Optional[BackupEntry]:
    backups = list_backups(updates_dir)
    return backups[0] if backups else None


# ---------------------------------------------------------------------------
# 해시·크기·다운로드 검증
# ---------------------------------------------------------------------------

def sha256_file(path: Path, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _tree_stats(root: Path) -> tuple[int, int]:
    files = 0
    total = 0
    for item in root.rglob("*"):
        try:
            if item.is_file():
                files += 1
                total += item.stat().st_size
        except OSError:
            continue
    return files, total


def verify_downloaded_file(path, *, expected_size=None,
                           expected_sha256: str = "", min_size: int = 0,
                           verify_pe: bool = True) -> None:
    """내려받은 파일이 비어 있지 않고 올바른 exe 인지 확인한다."""
    file_path = Path(path)
    if not file_path.is_file():
        raise UpdateError("다운로드한 파일을 찾지 못했습니다.")
    size = file_path.stat().st_size
    if size <= 0:
        raise UpdateError("다운로드한 파일이 비어 있습니다.")
    if min_size and size < int(min_size):
        raise UpdateError(
            "다운로드한 파일이 너무 작아 손상됐을 수 있습니다. "
            f"({size:,}바이트)")
    if expected_size:
        if size != int(expected_size):
            raise UpdateError(
                "다운로드한 파일 크기가 올바르지 않습니다. "
                f"({size:,} / {int(expected_size):,}바이트)")
    if verify_pe:
        with open(file_path, "rb") as fh:
            head = fh.read(2)
        if head != b"MZ":
            raise UpdateError(
                "다운로드한 파일이 올바른 Windows 실행 파일이 아닙니다.")
    if expected_sha256:
        expected = expected_sha256.strip().lower()
        if expected.startswith("sha256:"):
            expected = expected[len("sha256:"):]
        actual = sha256_file(file_path)
        if actual.lower() != expected:
            raise UpdateError(
                "다운로드한 파일의 무결성 검사(SHA-256)가 맞지 않습니다.")


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def download_asset(asset: ReleaseAsset, dest_dir, *, dest_name=None,
                   progress_cb: Optional[Callable[[int, int], None]] = None,
                   timeout: float = DOWNLOAD_TIMEOUT,
                   urlopen_fn=None, min_size: Optional[int] = None,
                   verify_pe: bool = True) -> Path:
    """릴리스 파일을 내려받아 크기·PE·SHA-256 을 검사한 뒤 저장한다."""
    folder = Path(dest_dir)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / (dest_name or Path(asset.name).name)
    part = dest.with_name(dest.name + ".part")
    opener = urlopen_fn or _urlopen_download
    effective_min = MIN_DOWNLOAD_SIZE if min_size is None else int(min_size)
    total_hint = int(asset.size or 0)
    written = 0
    try:
        with opener(asset.url, timeout) as response:
            header_len = 0
            try:
                header_len = int(response.headers.get("Content-Length") or 0)
            except (AttributeError, TypeError, ValueError):
                header_len = 0
            total = total_hint or header_len
            if progress_cb is not None:
                progress_cb(0, total)
            with open(part, "wb") as out:
                while True:
                    chunk = response.read(DOWNLOAD_CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
                    written += len(chunk)
                    if progress_cb is not None:
                        progress_cb(written, total)
    except urllib.error.HTTPError as exc:
        _safe_unlink(part)
        raise UpdateError(
            "업데이트 파일을 내려받지 못했습니다. "
            + _http_error_message(exc)) from exc
    except (urllib.error.URLError, socket.timeout, TimeoutError,
            OSError) as exc:
        _safe_unlink(part)
        raise UpdateError(
            "업데이트 파일을 내려받지 못했습니다. "
            + _network_error_message(exc)) from exc
    try:
        verify_downloaded_file(
            part,
            expected_size=total_hint or None,
            expected_sha256=asset.expected_sha256(),
            min_size=effective_min,
            verify_pe=verify_pe,
        )
    except UpdateError:
        _safe_unlink(part)
        raise
    try:
        os.replace(part, dest)
    except OSError as exc:
        _safe_unlink(part)
        raise UpdateError(
            f"업데이트 파일을 저장하지 못했습니다: {exc}") from exc
    return dest


# ---------------------------------------------------------------------------
# 백업 생성·정리·복원
# ---------------------------------------------------------------------------

def create_backup(version: str, exe_path, install_mode: str, updates_dir,
                  max_backups: int = MAX_BACKUPS,
                  now: Optional[datetime] = None) -> BackupEntry:
    """현재 실행 중인 프로그램을 백업한다.

    - setup: exe 가 있는 설치 폴더 전체를 스냅샷으로 복사한다.
    - portable: exe 파일 하나를 복사한다.
    """
    exe = Path(exe_path)
    if not exe.is_file():
        raise UpdateError(f"백업할 실행 파일을 찾지 못했습니다: {exe}")
    if install_mode not in (MODE_SETUP, MODE_PORTABLE):
        raise UpdateError("이 실행 방식에서는 이전 버전을 백업할 수 없습니다.")
    folder = backups_dir(updates_dir)
    folder.mkdir(parents=True, exist_ok=True)
    when = now or datetime.now()
    stamp = when.strftime("%Y%m%d-%H%M%S")
    ver = normalize_version(version) or str(version)
    name = f"v{ver}_{stamp}"
    dest = folder / name
    suffix = 2
    while dest.exists():
        name = f"v{ver}_{stamp}_{suffix}"
        dest = folder / name
        suffix += 1
    try:
        if install_mode == MODE_SETUP:
            source_dir = exe.parent
            updates_root = Path(updates_dir).resolve()

            def _ignore(directory, names):
                ignored = set()
                for child in names:
                    try:
                        if (Path(directory) / child).resolve() == updates_root:
                            ignored.add(child)
                    except OSError:
                        continue
                return ignored

            shutil.copytree(source_dir, dest, ignore=_ignore)
        else:
            dest.mkdir(parents=True)
            shutil.copy2(exe, dest / exe.name)
        sha = sha256_file(dest / exe.name)
        file_count, total_size = _tree_stats(dest)
    except OSError as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise UpdateError(
            f"이전 버전을 백업하지 못했습니다: {exc}") from exc
    entry = BackupEntry(
        path=name,
        version=ver,
        install_mode=install_mode,
        exe_path=str(exe),
        created_at=when.isoformat(timespec="seconds"),
        file_count=file_count,
        total_size=total_size,
        sha256=sha,
    )
    entries = [entry] + [
        old for old in read_manifest(updates_dir) if old.path != name]
    if max_backups > 0:
        kept = entries[:max_backups]
    else:
        kept = entries
    dropped = entries[len(kept):]
    try:
        write_manifest(updates_dir, kept)
    except OSError as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise UpdateError(
            f"백업 정보를 저장하지 못했습니다: {exc}") from exc
    for old in dropped:
        shutil.rmtree(folder / old.path, ignore_errors=True)
    return entry


def _sync_dir(snapshot: Path, target: Path) -> None:
    """snapshot 폴더와 똑같이 target 폴더를 맞춘다(불필요한 새 파일 삭제)."""
    snap_names = {item.name for item in snapshot.iterdir()}
    for child in list(target.iterdir()):
        if child.name in snap_names:
            continue
        try:
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        except OSError as exc:
            raise UpdateError(
                "이전 버전으로 되돌리는 중 파일을 지우지 "
                f"못했습니다: {exc}") from exc
    for item in snapshot.iterdir():
        dest = target / item.name
        if item.is_dir():
            if dest.exists() and not dest.is_dir():
                dest.unlink()
            dest.mkdir(parents=True, exist_ok=True)
            _sync_dir(item, dest)
        else:
            if dest.is_dir() and not dest.is_symlink():
                shutil.rmtree(dest)
            shutil.copy2(item, dest)


def restore_backup_now(entry: BackupEntry, updates_dir, *,
                       target_dir=None, target_exe=None) -> Path:
    """백업 내용을 지금 바로 대상 폴더/exe 에 복원한다.

    실제 Windows 롤백은 실행 중 exe 잠금 때문에 배치 스크립트가
    프로세스 종료 후 이와 같은 일을 한다. 이 함수는 테스트와
    비-Windows 환경에서 같은 복원 동작을 수행·검증하는 데 쓴다.
    """
    backup_root = backups_dir(updates_dir) / entry.path
    if not backup_root.is_dir():
        raise UpdateError(
            "백업 파일을 찾지 못했습니다. 백업이 삭제됐을 수 있습니다.")
    exe_name = Path(entry.exe_path).name
    if entry.install_mode == MODE_SETUP:
        target = (Path(target_dir) if target_dir is not None
                  else Path(entry.exe_path).parent)
        if target.resolve() == backup_root.resolve():
            raise UpdateError("백업 폴더 자체에는 복원할 수 없습니다.")
        try:
            target.mkdir(parents=True, exist_ok=True)
            _sync_dir(backup_root, target)
            restored_exe = target / exe_name
            if not restored_exe.is_file():
                raise UpdateError("복원한 폴더에 실행 파일이 없습니다.")
            return restored_exe
        except UpdateError:
            raise
        except OSError as exc:
            raise UpdateError(
                f"이전 버전 파일을 복사하지 못했습니다: {exc}") from exc
    if entry.install_mode == MODE_PORTABLE:
        snapshot = backup_root / exe_name
        if not snapshot.is_file():
            raise UpdateError("백업된 실행 파일을 찾지 못했습니다.")
        target = (Path(target_exe) if target_exe is not None
                  else Path(entry.exe_path))
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".rollback.tmp")
            shutil.copy2(snapshot, tmp)
            os.replace(tmp, target)
        except OSError as exc:
            raise UpdateError(
                f"이전 버전 실행 파일을 복원하지 못했습니다: {exc}") from exc
        return target
    raise UpdateError("이 백업 방식은 롤백을 지원하지 않습니다.")


# ---------------------------------------------------------------------------
# 업데이트 준비(내려받기 + 백업)
# ---------------------------------------------------------------------------

def prepare_update(release: ReleaseInfo, *, install_mode: str,
                   exe_path, current_version: str, updates_dir,
                   progress_cb: Optional[Callable[[int, int], None]] = None,
                   timeout: float = DOWNLOAD_TIMEOUT, urlopen_fn=None,
                   min_size: Optional[int] = None,
                   verify_pe: bool = True) -> dict:
    """새 버전 파일을 내려받고 현재 버전을 백업한 뒤 적용 계획을 돌려준다.

    적용(설치 프로그램 실행·exe 교체)은 호출한 쪽이 앱을 닫으면서
    :func:`launch_update` 로 시작한다.
    """
    if install_mode == MODE_DEV or exe_path is None:
        raise UpdateError(
            "개발 모드(python main.py)에서는 자동 업데이트를 설치할 수 "
            "없습니다. GitHub Releases에서 새 버전을 내려받아 주세요.")
    if install_mode not in (MODE_SETUP, MODE_PORTABLE):
        raise UpdateError("이 실행 방식은 자동 업데이트를 지원하지 않습니다.")
    if not is_newer(release.version, current_version):
        raise UpdateError(
            f"이미 최신 버전(v{normalize_version(current_version)})입니다.")
    asset = pick_asset(release, install_mode)
    if asset is None:
        expected = (SETUP_ASSET_NAME if install_mode == MODE_SETUP
                    else PORTABLE_ASSET_NAME)
        raise UpdateError(
            f"새 버전(v{release.version}) 릴리스에 필요한 파일"
            f"({expected})이 없습니다.")
    exe = Path(exe_path)
    if not exe.is_file():
        raise UpdateError(
            f"실행 중인 프로그램 파일을 찾지 못했습니다: {exe}")
    ver = normalize_version(release.version)
    asset_path = Path(asset.name)
    filename = f"{asset_path.stem}_v{ver}{asset_path.suffix or '.exe'}"
    downloaded = download_asset(
        asset, downloads_dir(updates_dir), dest_name=filename,
        progress_cb=progress_cb, timeout=timeout, urlopen_fn=urlopen_fn,
        min_size=min_size, verify_pe=verify_pe)
    # 지난 업데이트 파일은 정리한다(용량 절약).
    try:
        for old in downloads_dir(updates_dir).iterdir():
            if old.is_file() and old.resolve() != downloaded.resolve():
                _safe_unlink(old)
    except OSError:
        pass
    backup = create_backup(
        current_version, exe, install_mode, updates_dir)
    return {
        "version": ver,
        "tag": release.tag,
        "install_mode": install_mode,
        "asset_path": str(downloaded),
        "exe_path": str(exe),
        "install_dir": str(exe.parent),
        "backup_id": backup.path,
        "current_version": normalize_version(current_version),
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------------
# 적용·롤백 배치 스크립트
# ---------------------------------------------------------------------------

def _bat_quote(path) -> str:
    """배치 파일에 넣을 경로를 큰따옴표로 감싸고 % 를 이스케이프한다."""
    text = str(path)
    if any(ch in text for ch in ('"', "\n", "\r")):
        raise UpdateError("경로에 사용할 수 없는 문자가 들어 있습니다.")
    return '"' + text.replace("%", "%%") + '"'


def _wait_for_pid_block(pid: Optional[int]) -> str:
    """실행 중인 앱(PID)이 끝날 때까지 최대 60초 기다리는 배치 조각."""
    if not pid:
        return ""
    return (
        f'set "WAIT_PID={int(pid)}"\r\n'
        "for /L %%i in (1,1,60) do (\r\n"
        '  tasklist /FI "PID eq %WAIT_PID%" /NH 2>nul '
        '| findstr /C:"%WAIT_PID%" >nul\r\n'
        "  if errorlevel 1 goto :ready\r\n"
        "  ping -n 2 127.0.0.1 >nul\r\n"
        ")\r\n"
        ":ready\r\n"
    )


def build_update_script(plan: dict, pid: Optional[int] = None) -> str:
    """업데이트 적용 배치 파일 내용을 만든다."""
    mode = plan.get("install_mode")
    version = plan.get("version", "")
    try:
        asset_path = plan["asset_path"]
        exe_path = plan["exe_path"]
    except KeyError as exc:
        raise UpdateError(f"업데이트 계획에 필요한 항목이 없습니다: {exc}")
    asset = _bat_quote(asset_path)
    exe = _bat_quote(exe_path)
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        f"rem CalendarMemo v{version} 자동 업데이트",
        _wait_for_pid_block(pid).rstrip("\r\n"),
    ]
    if mode == MODE_SETUP:
        install_dir = _bat_quote(
            plan.get("install_dir") or str(Path(exe_path).parent))
        lines += [
            f"{asset} /SILENT /SUPPRESSMSGBOXES /NORESTART /SP- "
            f"/CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /DIR={install_dir}",
            f"start \"\" {exe}",
        ]
    elif mode == MODE_PORTABLE:
        lines += [
            f"copy /Y {asset} {exe} >nul",
            "if errorlevel 1 (",
            f"  start \"\" {exe}",
            "  exit /b 1",
            ")",
            f"start \"\" {exe}",
        ]
    else:
        raise UpdateError(
            "이 실행 방식에서는 업데이트 스크립트를 만들 수 없습니다.")
    lines += ['del "%~f0" >nul 2>&1', "exit /b 0"]
    return "\r\n".join(line for line in lines if line != "") + "\r\n"


def build_rollback_script(entry: BackupEntry, updates_dir,
                          pid: Optional[int] = None) -> str:
    """이전 버전으로 되돌리는 배치 파일 내용을 만든다."""
    backup_root = backups_dir(updates_dir) / entry.path
    if not backup_root.is_dir():
        raise UpdateError(
            "백업 파일을 찾지 못했습니다. 백업이 삭제됐을 수 있습니다.")
    exe = _bat_quote(entry.exe_path)
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        f"rem CalendarMemo v{entry.version} 롤백",
        _wait_for_pid_block(pid).rstrip("\r\n"),
    ]
    if entry.install_mode == MODE_SETUP:
        snapshot = _bat_quote(backup_root)
        target_dir = _bat_quote(Path(entry.exe_path).parent)
        lines += [
            f"robocopy {snapshot} {target_dir} /MIR /R:3 /W:1 "
            "/NP /NFL /NDL /NJH /NJS >nul",
            f"start \"\" {exe}",
        ]
    elif entry.install_mode == MODE_PORTABLE:
        snapshot_file = backup_root / Path(entry.exe_path).name
        if not snapshot_file.is_file():
            raise UpdateError("백업된 실행 파일을 찾지 못했습니다.")
        lines += [
            f"copy /Y {_bat_quote(snapshot_file)} {exe} >nul",
            f"start \"\" {exe}",
        ]
    else:
        raise UpdateError("이 백업 방식은 롤백을 지원하지 않습니다.")
    lines += ['del "%~f0" >nul 2>&1', "exit /b 0"]
    return "\r\n".join(line for line in lines if line != "") + "\r\n"


def _default_launcher(args: list[str]) -> None:
    if os.name != "nt":
        raise UpdateError("자동 업데이트·롤백 설치는 Windows에서만 사용할 수 있습니다.")
    flags = CREATE_NO_WINDOW | DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(args, creationflags=flags, close_fds=True)
    except OSError as exc:
        raise UpdateError(
            f"업데이트 스크립트를 실행하지 못했습니다: {exc}") from exc


def _write_script(updates_dir, name: str, content: str) -> Path:
    folder = scripts_dir(updates_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    try:
        path.write_text(content, encoding="utf-8", newline="")
    except OSError as exc:
        raise UpdateError(
            f"업데이트 스크립트를 저장하지 못했습니다: {exc}") from exc
    return path


def launch_update(plan: dict, updates_dir, pid: Optional[int] = None,
                  launcher=None) -> Path:
    """업데이트 적용 배치를 만들어 실행한다(앱은 이어서 종료해야 함)."""
    content = build_update_script(plan, pid=pid)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    script = _write_script(
        updates_dir,
        f"update_v{plan.get('version', 'new')}_{stamp}.cmd",
        content,
    )
    (launcher or _default_launcher)(["cmd.exe", "/c", str(script)])
    return script


def launch_rollback(entry: BackupEntry, updates_dir,
                    pid: Optional[int] = None, launcher=None) -> Path:
    """롤백 배치를 만들어 실행한다(앱은 이어서 종료해야 함)."""
    content = build_rollback_script(entry, updates_dir, pid=pid)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    script = _write_script(
        updates_dir,
        f"rollback_v{normalize_version(entry.version)}_{stamp}.cmd",
        content,
    )
    (launcher or _default_launcher)(["cmd.exe", "/c", str(script)])
    return script


# ---------------------------------------------------------------------------
# 표시용 도우미
# ---------------------------------------------------------------------------

def human_size(num: int) -> str:
    value = float(num or 0)
    if value < 1024:
        return f"{int(value)} B"
    for unit in ("KB", "MB", "GB"):
        value /= 1024.0
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}"
    return f"{value:.1f} GB"


def format_timestamp(iso_text: str) -> str:
    try:
        return datetime.fromisoformat(iso_text).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return iso_text or ""
