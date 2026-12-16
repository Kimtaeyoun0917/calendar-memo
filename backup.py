"""백업·복원과 통째로 백업(설치 exe) 로직. UI(PyQt6)에 의존하지 않는다.

데이터 백업 zip 구성
--------------------
- ``manifest.json``: 백업 일시, 앱 버전, 일정/첨부 개수,
  파일별 크기·SHA-256 (복원 전 무결성 검사에 사용)
- ``calendar.db``: SQLite 스냅샷
- ``attachments/...``: 첨부파일 복사본
- ``settings.json``: QSettings 값 (타입 태그 포함 JSON)
- ``holidays_cache.json`` / ``weather_cache.json``: 있으면 포함

통째로 백업
-----------
현재 실행 중인 ``CalendarMemo.exe`` + 데이터 백업 zip + 설치 스크립트
(``install.ps1``)를 윈도우 내장 IExpress(iexpress.exe)로 자기완결
설치 exe 하나로 묶는다. 다른 컴퓨터에서 실행하면
``%LOCALAPPDATA%\\CalendarMemo`` 에 설치하고 데이터를
``%APPDATA%\\CalendarMemo`` 에 복원한 뒤 바로가기를 만든다.
IExpress를 쓸 수 없거나 실패하면 exe+데이터+설치 스크립트가 든
zip으로 폴백한다.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

APP_NAME = "CalendarMemo"
APP_VERSION = "1.0.0"
BACKUP_FORMAT = "calendarmemo-backup"
BACKUP_FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"
SETTINGS_NAME = "settings.json"
PENDING_SETTINGS_NAME = "pending_settings.json"
CACHE_FILES = ("holidays_cache.json", "weather_cache.json")
AUTO_BACKUP_DIRNAME = "auto-backups"


class BackupError(Exception):
    """백업이 손상됐거나 복원할 수 없을 때 (이유는 한국어 메시지)."""


class FullBackupUnavailable(BackupError):
    """통째로 백업을 만들 수 없는 상태 (개발 모드 등)."""


@dataclass
class BackupInfo:
    path: Path
    created_at: Optional[datetime]
    app_version: str
    event_count: int
    trash_count: int
    attachment_count: int
    legacy: bool = False          # 매니페스트 없는 옛 백업
    has_settings: bool = False
    manifest: dict = field(default_factory=dict)

    def summary(self) -> str:
        when = (self.created_at.strftime("%Y-%m-%d %H:%M")
                if self.created_at else "알 수 없음 (옛 형식 백업)")
        lines = [
            f"백업 일시: {when}",
            f"앱 버전: {self.app_version or '알 수 없음'}",
            f"일정: {self.event_count}개"
            + (f" (휴지통 {self.trash_count}개 포함)"
               if self.trash_count else ""),
            f"첨부파일: {self.attachment_count}개",
            "설정 포함: " + ("예" if self.has_settings else "아니요"),
        ]
        return "\n".join(lines)


@dataclass
class RestoreResult:
    info: BackupInfo
    auto_backup_path: Optional[Path]   # 복원 직전 현재 데이터 백업본
    settings: Optional[dict]           # 복원된 설정 (디코딩 완료)


@dataclass
class FullBackupResult:
    path: Path
    method: str                        # "iexpress" | "zip-fallback"
    reason: str = ""                   # 폴백 사유


# ---------------------------------------------------------------------------
# 설정 직렬화 (QSettings 값 <-> JSON)
# ---------------------------------------------------------------------------

def encode_settings(settings: dict) -> dict:
    """설정 dict를 타입 태그가 붙은 JSON 가능 dict로 바꾼다."""
    encoded = {}
    for key, value in (settings or {}).items():
        encoded[str(key)] = _encode_value(value)
    return encoded


def _encode_value(value):
    if isinstance(value, bool):
        return {"type": "bool", "value": value}
    if isinstance(value, int):
        return {"type": "int", "value": value}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, str):
        return {"type": "str", "value": value}
    if isinstance(value, (bytes, bytearray)):
        return {"type": "bytes",
                "value": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, (list, tuple)):
        return {"type": "list",
                "value": [_encode_value(v) for v in value]}
    if value is None:
        return {"type": "none", "value": None}
    # 그 외 타입은 문자열로 (QSettings에 남는 값은 대부분 위 타입이다)
    return {"type": "str", "value": str(value)}


def decode_settings(encoded: dict) -> dict:
    if not isinstance(encoded, dict):
        raise BackupError("백업 안의 설정 형식이 올바르지 않습니다.")
    return {str(k): _decode_value(v) for k, v in encoded.items()}


def _decode_value(item):
    if not isinstance(item, dict) or "type" not in item:
        # 태그 없는 값은 그대로 (관대한 처리)
        return item
    kind, value = item["type"], item.get("value")
    if kind == "bool":
        return bool(value)
    if kind == "int":
        return int(value)
    if kind == "float":
        return float(value)
    if kind == "str":
        return str(value)
    if kind == "bytes":
        return base64.b64decode(str(value).encode("ascii"))
    if kind == "list":
        return [_decode_value(v) for v in value]
    if kind == "none":
        return None
    raise BackupError(f"알 수 없는 설정 타입입니다: {kind}")


def apply_settings(qsettings, settings: dict,
                   data_dir_value: Optional[str] = None) -> None:
    """디코딩된 설정을 QSettings에 적용한다 (기존 설정은 지우고 교체).

    ``data_dir`` 은 백업 당시 컴퓨터의 경로라 그대로 복원하면 복원한
    데이터가 안 보일 수 있어, 현재 데이터 폴더 기준으로 다시 정한다.
    ``data_dir_value`` 가 None이면 기본 폴더를 쓰도록 지운다.
    """
    for key in list(qsettings.allKeys()):
        qsettings.remove(key)
    for key, value in (settings or {}).items():
        if key == "data_dir":
            continue
        qsettings.setValue(key, value)
    if data_dir_value:
        qsettings.setValue("data_dir", data_dir_value)
    qsettings.sync()


# ---------------------------------------------------------------------------
# 데이터 백업 생성
# ---------------------------------------------------------------------------

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _event_counts(conn: sqlite3.Connection) -> tuple[int, int]:
    total = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    trash = conn.execute(
        "SELECT COUNT(*) FROM events WHERE deleted_at IS NOT NULL"
    ).fetchone()[0]
    return int(total), int(trash)


def create_backup_zip(store, dest: Path,
                      settings: Optional[dict] = None) -> BackupInfo:
    """일정·첨부·설정·공휴일 캐시를 매니페스트 포함 zip으로 백업한다."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    created_at = datetime.now()
    payload: dict[str, bytes] = {}

    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "calendar.db"
        target = sqlite3.connect(str(snapshot))
        try:
            store.conn.backup(target)
        finally:
            target.close()
        payload["calendar.db"] = snapshot.read_bytes()

    if store.attachments_dir.is_dir():
        for path in sorted(store.attachments_dir.iterdir()):
            if path.is_file():
                payload[f"attachments/{path.name}"] = path.read_bytes()
    for name in CACHE_FILES:
        cache = store.data_dir / name
        if cache.is_file():
            payload[name] = cache.read_bytes()
    if settings is not None:
        payload[SETTINGS_NAME] = json.dumps(
            encode_settings(settings), ensure_ascii=False,
            indent=1).encode("utf-8")

    event_count, trash_count = _event_counts(store.conn)
    attachment_count = sum(1 for name in payload
                           if name.startswith("attachments/"))
    manifest = {
        "format": BACKUP_FORMAT,
        "format_version": BACKUP_FORMAT_VERSION,
        "app": APP_NAME,
        "app_version": APP_VERSION,
        "created_at": created_at.isoformat(timespec="seconds"),
        "event_count": event_count,
        "trash_count": trash_count,
        "attachment_count": attachment_count,
        "files": [
            {"path": name, "size": len(data), "sha256": _sha256(data)}
            for name, data in sorted(payload.items())
        ],
    }
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MANIFEST_NAME, json.dumps(
            manifest, ensure_ascii=False, indent=1))
        for name, data in sorted(payload.items()):
            zf.writestr(name, data)
    return BackupInfo(
        path=dest, created_at=created_at, app_version=APP_VERSION,
        event_count=event_count, trash_count=trash_count,
        attachment_count=attachment_count,
        has_settings=settings is not None, manifest=manifest)


# ---------------------------------------------------------------------------
# 백업 검사 (무결성)
# ---------------------------------------------------------------------------

def _check_entry_name(name: str) -> None:
    parts = Path(name).parts
    if name.startswith(("/", "\\")) or ".." in parts or ":" in name[:3]:
        raise BackupError(f"백업 안에 위험한 파일 경로가 있습니다: {name}")


def _validate_db_bytes(data: bytes) -> tuple[int, int]:
    """DB 바이트가 온전한 CalendarMemo DB인지 검사하고 개수를 돌려준다."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "calendar.db"
        path.write_bytes(data)
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                result = conn.execute(
                    "PRAGMA integrity_check").fetchone()[0]
                if result != "ok":
                    raise BackupError(
                        f"백업 DB가 손상됐습니다 (무결성 검사: {result}).")
                tables = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if "events" not in tables:
                    raise BackupError(
                        "백업 DB에 일정 테이블이 없습니다. "
                        "CalendarMemo 백업 파일이 맞는지 확인하세요.")
                return _event_counts(conn)
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise BackupError(
                f"백업 DB를 열 수 없습니다. 파일이 손상됐을 수 있습니다."
                f"\n({exc})") from exc


def inspect_backup(path: Path) -> BackupInfo:
    """백업 zip을 검사해 정보를 돌려준다. 손상됐으면 BackupError."""
    path = Path(path)
    if not path.is_file():
        raise BackupError(f"백업 파일을 찾을 수 없습니다: {path}")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise BackupError(
            "zip 파일이 아니거나 손상됐습니다. "
            "CalendarMemo 백업 파일(.zip)을 선택하세요.") from exc
    with zf:
        names = zf.namelist()
        for name in names:
            _check_entry_name(name)
        if "calendar.db" not in names:
            raise BackupError(
                "백업 안에 calendar.db가 없습니다. "
                "CalendarMemo 백업 파일이 맞는지 확인하세요.")
        bad = zf.testzip()
        if bad is not None:
            raise BackupError(f"백업 파일이 손상됐습니다: {bad}")

        if MANIFEST_NAME not in names:
            # 매니페스트 없는 옛 형식 백업: DB 무결성만 검사해 허용한다.
            event_count, trash_count = _validate_db_bytes(
                zf.read("calendar.db"))
            return BackupInfo(
                path=path, created_at=None, app_version="",
                event_count=event_count, trash_count=trash_count,
                attachment_count=sum(
                    1 for n in names if n.startswith("attachments/")
                    and not n.endswith("/")),
                legacy=True,
                has_settings=SETTINGS_NAME in names)

        try:
            manifest = json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise BackupError(
                "백업 매니페스트(manifest.json)가 손상됐습니다.") from exc
        if manifest.get("format") != BACKUP_FORMAT:
            raise BackupError(
                "CalendarMemo 백업 파일이 아닙니다 (형식 불일치).")
        if int(manifest.get("format_version", 0)) > BACKUP_FORMAT_VERSION:
            raise BackupError(
                "이 백업은 더 새로운 버전에서 만들어졌습니다. "
                "프로그램을 업데이트한 뒤 복원하세요.")

        listed = {}
        for entry in manifest.get("files", []):
            listed[entry.get("path", "")] = entry
        if "calendar.db" not in listed:
            raise BackupError(
                "백업 매니페스트에 calendar.db가 없습니다. 손상된 백업입니다.")
        for name, entry in listed.items():
            _check_entry_name(name)
            if name not in names:
                raise BackupError(
                    f"백업에 파일이 빠져 있습니다: {name}\n"
                    "손상된 백업이라 복원을 거부합니다.")
            data = zf.read(name)
            if len(data) != entry.get("size"):
                raise BackupError(
                    f"백업 파일 크기가 매니페스트와 다릅니다: {name}\n"
                    "손상된 백업이라 복원을 거부합니다.")
            if _sha256(data) != entry.get("sha256"):
                raise BackupError(
                    f"백업 파일 내용이 손상됐습니다: {name}\n"
                    "손상된 백업이라 복원을 거부합니다.")

        event_count, trash_count = _validate_db_bytes(
            zf.read("calendar.db"))
        created_at = None
        try:
            created_at = datetime.fromisoformat(
                str(manifest.get("created_at", "")))
        except ValueError:
            pass
        return BackupInfo(
            path=path, created_at=created_at,
            app_version=str(manifest.get("app_version", "")),
            event_count=event_count, trash_count=trash_count,
            attachment_count=sum(
                1 for n in listed if n.startswith("attachments/")),
            legacy=False,
            has_settings=SETTINGS_NAME in listed,
            manifest=manifest)


# ---------------------------------------------------------------------------
# 복원
# ---------------------------------------------------------------------------

def restore_backup(store, path: Path,
                   current_settings: Optional[dict] = None) -> RestoreResult:
    """백업을 현재 데이터 폴더에 복원한다.

    복원 직전 현재 데이터를 ``auto-backups`` 폴더에 자동 백업해
    되돌릴 수 있게 남긴다. 설정은 디코딩해 돌려주므로 호출 쪽에서
    QSettings에 적용한다 (``apply_settings`` 참고).
    """
    info = inspect_backup(path)   # 손상 검사를 먼저 끝낸다

    auto_dir = store.data_dir / AUTO_BACKUP_DIRNAME
    auto_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    auto_path = auto_dir / f"CalendarMemo-복원전-{stamp}.zip"
    create_backup_zip(store, auto_path, settings=current_settings)

    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp)
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if name.endswith("/"):
                    continue
                _check_entry_name(name)
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(name))

        settings = None
        settings_file = staging / SETTINGS_NAME
        if settings_file.is_file():
            try:
                settings = decode_settings(json.loads(
                    settings_file.read_text(encoding="utf-8")))
            except (ValueError, UnicodeDecodeError) as exc:
                raise BackupError(
                    "백업 안의 설정(settings.json)이 손상됐습니다."
                ) from exc

        # 기존 첨부 폴더를 잠시 치워 두고 교체한다 (실패 시 되돌리기).
        store.close()
        old_attachments = store.data_dir / f".attachments-old-{stamp}"
        moved_old = False
        try:
            if store.attachments_dir.exists():
                shutil.move(str(store.attachments_dir),
                            str(old_attachments))
                moved_old = True
            new_attachments = staging / "attachments"
            if new_attachments.is_dir():
                shutil.copytree(new_attachments, store.attachments_dir)
            else:
                store.attachments_dir.mkdir(parents=True, exist_ok=True)
            os.replace(staging / "calendar.db", store.db_path)
            for name in CACHE_FILES:
                cached = staging / name
                dest_cache = store.data_dir / name
                if cached.is_file():
                    shutil.copyfile(cached, dest_cache)
                elif dest_cache.exists():
                    dest_cache.unlink()
        except OSError:
            # 되돌리기 시도 후 오류를 그대로 알린다.
            if moved_old and old_attachments.exists():
                shutil.rmtree(store.attachments_dir, ignore_errors=True)
                shutil.move(str(old_attachments),
                            str(store.attachments_dir))
            store.reopen()
            raise
        if moved_old:
            shutil.rmtree(old_attachments, ignore_errors=True)
        store.reopen()

    return RestoreResult(info=info, auto_backup_path=auto_path,
                         settings=settings)


# ---------------------------------------------------------------------------
# 통째로 백업 (프로그램 + 데이터 설치 exe)
# ---------------------------------------------------------------------------

def current_app_exe() -> Optional[Path]:
    """실행 중인 CalendarMemo.exe 경로. 개발 모드면 None."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        if exe.suffix.lower() == ".exe" and exe.is_file():
            return exe
    return None


def find_iexpress() -> Optional[Path]:
    if os.name != "nt":
        return None
    root = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = Path(root) / "System32" / "iexpress.exe"
    return candidate if candidate.is_file() else None


def build_install_script() -> str:
    """다른 컴퓨터에서 설치+복원을 수행하는 PowerShell 스크립트."""
    return r'''# CalendarMemo 설치 + 데이터 복원 스크립트
# 통째로 백업 exe(IExpress) 또는 zip 폴백에서 실행됩니다.
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms

function Show-Message($text, $buttons = "OK", $icon = "Information") {
    return [System.Windows.Forms.MessageBox]::Show(
        $text, "CalendarMemo 설치",
        [System.Windows.Forms.MessageBoxButtons]::$buttons,
        [System.Windows.Forms.MessageBoxIcon]::$icon)
}

$sourceDir = $PSScriptRoot
$exeSource = Join-Path $sourceDir "CalendarMemo.exe"
$backupZip = Join-Path $sourceDir "backup.zip"
$installDir = Join-Path $env:LOCALAPPDATA "CalendarMemo"
$dataDir = Join-Path $env:APPDATA "CalendarMemo"
$exeDest = Join-Path $installDir "CalendarMemo.exe"

try {
    if (-not (Test-Path $exeSource) -or -not (Test-Path $backupZip)) {
        throw "설치 파일(CalendarMemo.exe / backup.zip)을 찾을 수 없습니다."
    }

    # 1) 백업 무결성 검사: 임시 폴더에 풀어 매니페스트 해시를 대조한다.
    $staging = Join-Path $env:TEMP ("CalendarMemo-restore-" +
        [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $staging -Force | Out-Null
    Expand-Archive -Path $backupZip -DestinationPath $staging -Force
    $manifestPath = Join-Path $staging "manifest.json"
    if (Test-Path $manifestPath) {
        $manifest = Get-Content $manifestPath -Raw -Encoding UTF8 |
            ConvertFrom-Json
        foreach ($entry in $manifest.files) {
            $file = Join-Path $staging ($entry.path -replace "/", "\")
            if (-not (Test-Path $file)) {
                throw "백업에 파일이 빠져 있습니다: $($entry.path)"
            }
            $hash = (Get-FileHash $file -Algorithm SHA256).Hash.ToLower()
            if ($hash -ne $entry.sha256.ToLower()) {
                throw "백업 파일이 손상됐습니다: $($entry.path)"
            }
        }
    }
    if (-not (Test-Path (Join-Path $staging "calendar.db"))) {
        throw "백업 안에 calendar.db가 없습니다."
    }

    # 2) 이미 설치돼 있으면 덮어쓸지 확인한다.
    $alreadyInstalled = (Test-Path $exeDest) -or
        (Test-Path (Join-Path $dataDir "calendar.db"))
    if ($alreadyInstalled) {
        $answer = Show-Message (
            "이 컴퓨터에 이미 CalendarMemo가 설치돼 있거나 데이터가 있습니다.`n" +
            "프로그램과 일정을 백업 내용으로 덮어쓸까요?`n`n" +
            "기존 데이터는 복원 전 자동 백업으로 남겨 둡니다.") "YesNo" "Question"
        if ($answer -ne "Yes") { exit 0 }
    }

    # 3) 실행 중인 프로그램이 있으면 종료한다 (파일 잠금 방지).
    Get-Process -Name "CalendarMemo" -ErrorAction SilentlyContinue |
        Stop-Process -Force
    Start-Sleep -Milliseconds 500

    # 4) 기존 데이터를 복원 전 자동 백업으로 남긴다.
    if (Test-Path (Join-Path $dataDir "calendar.db")) {
        $autoDir = Join-Path $dataDir "auto-backups"
        New-Item -ItemType Directory -Path $autoDir -Force | Out-Null
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $items = @()
        foreach ($name in @("calendar.db", "attachments",
                            "holidays_cache.json", "weather_cache.json")) {
            $item = Join-Path $dataDir $name
            if (Test-Path $item) { $items += $item }
        }
        if ($items.Count -gt 0) {
            Compress-Archive -Path $items -Force -DestinationPath (
                Join-Path $autoDir "CalendarMemo-복원전-$stamp.zip")
        }
    }

    # 5) 프로그램 설치
    New-Item -ItemType Directory -Path $installDir -Force | Out-Null
    Copy-Item $exeSource $exeDest -Force

    # 6) 데이터 복원
    New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
    Copy-Item (Join-Path $staging "calendar.db") $dataDir -Force
    $attachmentsDest = Join-Path $dataDir "attachments"
    if (Test-Path $attachmentsDest) {
        Remove-Item $attachmentsDest -Recurse -Force
    }
    $attachmentsSource = Join-Path $staging "attachments"
    if (Test-Path $attachmentsSource) {
        Copy-Item $attachmentsSource $attachmentsDest -Recurse -Force
    } else {
        New-Item -ItemType Directory -Path $attachmentsDest -Force |
            Out-Null
    }
    foreach ($name in @("holidays_cache.json", "weather_cache.json")) {
        $cached = Join-Path $staging $name
        $destCache = Join-Path $dataDir $name
        if (Test-Path $cached) {
            Copy-Item $cached $destCache -Force
        } elseif (Test-Path $destCache) {
            Remove-Item $destCache -Force
        }
    }
    # 설정은 프로그램이 첫 실행 때 읽어 적용한다.
    $settingsSource = Join-Path $staging "settings.json"
    if (Test-Path $settingsSource) {
        Copy-Item $settingsSource (
            Join-Path $dataDir "pending_settings.json") -Force
    }

    # 7) 바탕화면·시작메뉴 바로가기
    $shell = New-Object -ComObject WScript.Shell
    $desktop = [Environment]::GetFolderPath("Desktop")
    $startMenu = Join-Path ([Environment]::GetFolderPath("Programs")) ""
    foreach ($folder in @($desktop, $startMenu)) {
        if ($folder -and (Test-Path $folder)) {
            $shortcut = $shell.CreateShortcut(
                (Join-Path $folder "CalendarMemo.lnk"))
            $shortcut.TargetPath = $exeDest
            $shortcut.WorkingDirectory = $installDir
            $shortcut.Description = "달력 메모"
            $shortcut.Save()
        }
    }

    Remove-Item $staging -Recurse -Force -ErrorAction SilentlyContinue

    $answer = Show-Message (
        "설치와 데이터 복원이 완료됐습니다.`n" +
        "설치 위치: $installDir`n데이터 위치: $dataDir`n`n" +
        "지금 CalendarMemo를 실행할까요?") "YesNo"
    if ($answer -eq "Yes") {
        Start-Process $exeDest
    }
} catch {
    Show-Message ("설치·복원에 실패했습니다.`n" + $_.Exception.Message) `
        "OK" "Error" | Out-Null
    exit 1
}
'''


def build_sed_text(staging_dir: Path, target_exe: Path,
                   filenames: list[str]) -> str:
    """IExpress SED 파일 내용을 만든다."""
    file_lines = "\n".join(
        f'FILE{i}="{name}"' for i, name in enumerate(filenames))
    source_lines = "\n".join(
        f"%FILE{i}%=" for i in range(len(filenames)))
    staging = str(staging_dir)
    if not staging.endswith("\\"):
        staging += "\\"
    return f"""[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=1
HideExtractAnimation=0
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=%InstallPrompt%
DisplayLicense=%DisplayLicense%
FinishMessage=%FinishMessage%
TargetName=%TargetName%
FriendlyName=%FriendlyName%
AppLaunched=%AppLaunched%
PostInstallCmd=%PostInstallCmd%
AdminQuietInstCmd=%AdminQuietInstCmd%
UserQuietInstCmd=%UserQuietInstCmd%
SourceFiles=SourceFiles
[Strings]
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName={target_exe}
FriendlyName=CalendarMemo Backup Installer
AppLaunched=powershell.exe -NoProfile -ExecutionPolicy Bypass -File install.ps1
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
{file_lines}
[SourceFiles]
SourceFiles0={staging}
[SourceFiles0]
{source_lines}
"""


def _write_fallback_zip(staging: Path, dest_zip: Path) -> Path:
    """IExpress를 못 쓸 때 exe+데이터+설치 스크립트 zip을 만든다."""
    bat = ("@echo off\r\n"
           "powershell.exe -NoProfile -ExecutionPolicy Bypass "
           "-File \"%~dp0install.ps1\"\r\n"
           "pause\r\n")
    readme = (
        "CalendarMemo 통째로 백업 (zip 폴백)\r\n\r\n"
        "이 컴퓨터에서 IExpress로 설치 exe를 만들지 못해 zip으로 "
        "백업했습니다.\r\n"
        "다른 컴퓨터에서 압축을 풀고 '설치-복원.bat'을 실행하면 "
        "프로그램 설치와 데이터 복원이 진행됩니다.\r\n")
    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in ("CalendarMemo.exe", "backup.zip", "install.ps1"):
            zf.write(staging / name, name)
        zf.writestr("설치-복원.bat", bat.encode("cp949", "replace"))
        zf.writestr("읽어보세요.txt", readme.encode("utf-8-sig"))
    return dest_zip


def build_full_backup_exe(
        store, dest: Path, settings: Optional[dict] = None,
        app_exe: Optional[Path] = None,
        iexpress_path: Optional[Path] = None,
        runner: Optional[Callable[[list[str]], int]] = None,
        is_windows: Optional[bool] = None) -> FullBackupResult:
    """프로그램+데이터를 담은 자기완결 설치 exe를 만든다.

    개발 모드(python main.py)에서는 exe가 없어 FullBackupUnavailable.
    IExpress가 없거나 실패하면 zip 폴백을 만들고 사유를 함께 돌려준다.
    """
    dest = Path(dest)
    if app_exe is None:
        app_exe = current_app_exe()
    if app_exe is None or not Path(app_exe).is_file():
        raise FullBackupUnavailable(
            "통째로 백업은 exe로 실행 중일 때만 만들 수 있습니다.\n"
            "지금은 개발 모드(python main.py)라 프로그램 파일이 없습니다.\n"
            "데이터 백업(zip)만 만들 수 있습니다.")
    app_exe = Path(app_exe)
    if is_windows is None:
        is_windows = os.name == "nt"
    if runner is None:
        def runner(cmd: list[str]) -> int:
            return subprocess.run(cmd, check=False).returncode

    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp) / "pkg"
        staging.mkdir()
        shutil.copyfile(app_exe, staging / "CalendarMemo.exe")
        create_backup_zip(store, staging / "backup.zip",
                          settings=settings)
        # PowerShell 5.1이 한글을 읽도록 UTF-8 BOM으로 쓴다.
        (staging / "install.ps1").write_text(
            build_install_script(), encoding="utf-8-sig")

        reason = ""
        if not is_windows:
            reason = "윈도우가 아니어서 IExpress를 쓸 수 없습니다."
        else:
            iexpress = iexpress_path or find_iexpress()
            if iexpress is None or not Path(iexpress).is_file():
                reason = "윈도우 내장 IExpress(iexpress.exe)를 찾지 못했습니다."
            else:
                # 목적지 파일명에 한글이 있어도 되도록 임시 이름으로
                # 먼저 만들고 옮긴다. SED는 한국어 윈도우 기준 cp949.
                built = Path(tmp) / "CalendarMemo-backup-installer.exe"
                sed_path = Path(tmp) / "package.sed"
                sed_text = build_sed_text(
                    staging, built,
                    ["CalendarMemo.exe", "backup.zip", "install.ps1"])
                try:
                    sed_path.write_text(sed_text, encoding="cp949")
                except UnicodeEncodeError:
                    sed_path.write_text(sed_text, encoding="utf-8")
                try:
                    returncode = runner(
                        [str(iexpress), "/N", "/Q", str(sed_path)])
                except OSError as exc:
                    returncode = -1
                    reason = f"IExpress 실행 실패: {exc}"
                if returncode == 0 and built.is_file() \
                        and built.stat().st_size > 0:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(built), str(dest))
                    return FullBackupResult(path=dest, method="iexpress")
                if not reason:
                    reason = (f"IExpress 빌드가 실패했습니다 "
                              f"(종료 코드 {returncode}).")

        fallback = dest.with_suffix(".zip")
        _write_fallback_zip(staging, fallback)
        return FullBackupResult(path=fallback, method="zip-fallback",
                                reason=reason)
