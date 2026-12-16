"""앱이 조용히 죽지 않도록 예외를 crash.log에 남기는 작은 로거.

PyQt6에서는 타이머/시그널 슬롯에서 Python 예외가 새어 나가면
프로세스가 abort될 수 있다. 그래서 주기 작업과 백그라운드 작업은
이 모듈의 ``run_guarded``로 감싸고, 그래도 새어 나간 예외는
``SafeApplication.notify``(main.py)와 전역 훅이 여기서 기록한다.

로그 파일은 데이터 폴더의 ``crash.log``이다. 기본 위치는
``%APPDATA%\\CalendarMemo\\crash.log``이며, 설정에서 데이터 폴더를
바꾼 경우에는 그 폴더를 쓴다.
"""

from __future__ import annotations

import faulthandler
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional, TypeVar

LOG_FILENAME = "crash.log"
MAX_LOG_BYTES = 1_000_000
# 같은 오류가 15초마다 반복돼도 로그가 무한히 커지지 않게 한다.
REPEAT_SUPPRESS_SECONDS = 300.0

_lock = threading.RLock()
_log_path: Optional[Path] = None
_fault_handle = None
_hooks_installed = False
_original_excepthook = sys.excepthook
_original_threading_excepthook = getattr(threading, "excepthook", None)
_last_logged: dict[tuple[str, str, str], float] = {}
_suppressed: dict[tuple[str, str, str], int] = {}

T = TypeVar("T")


def _default_data_dir() -> Path:
    # db.py를 import하면 순환/무거운 의존이 생길 수 있어 같은 규칙만 복제한다.
    import os

    override = os.environ.get("CALENDAR_MEMO_HOME")
    if override:
        return Path(override)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / "CalendarMemo"
    return Path.home() / ".local" / "share" / "CalendarMemo"


def crash_log_path() -> Path:
    """현재 crash.log 경로. 아직 설정 전이면 기본 데이터 폴더 기준."""
    return _log_path or (_default_data_dir() / LOG_FILENAME)


def configure_crash_logging(data_dir: Path | str | None = None) -> Path:
    """crash.log 위치를 정하고 전역 훅/faulthandler를 설치한다.

    여러 번 호출해도 안전하다. 데이터 폴더가 바뀌면 새 위치로 옮긴다.
    로그를 열 수 없어도 앱 시작을 막지 않는다.
    """
    global _log_path, _fault_handle
    target_dir = Path(data_dir) if data_dir else _default_data_dir()
    target = target_dir / LOG_FILENAME
    with _lock:
        if _log_path != target:
            # 이전 faulthandler 파일 핸들을 닫고 새 파일로 교체한다.
            try:
                if faulthandler.is_enabled():
                    faulthandler.disable()
            except Exception:
                pass
            if _fault_handle is not None:
                try:
                    _fault_handle.close()
                except Exception:
                    pass
                _fault_handle = None
            _log_path = target
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                _rotate_if_needed(target)
                _fault_handle = open(target, "a", encoding="utf-8")
                # 네이티브 크래시 때도 Python 스택이 남게 한다.
                faulthandler.enable(file=_fault_handle, all_threads=True)
            except Exception:
                _fault_handle = None
    install_exception_hooks()
    return target


def _rotate_if_needed(path: Path) -> None:
    try:
        if path.is_file() and path.stat().st_size > MAX_LOG_BYTES:
            rotated = path.with_name(path.name + ".1")
            try:
                rotated.unlink()
            except FileNotFoundError:
                pass
            path.replace(rotated)
    except OSError:
        pass


def _write(text: str) -> None:
    """로그 한 덩어리를 append한다. 실패해도 절대 예외를 던지지 않는다."""
    path = crash_log_path()
    with _lock:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # faulthandler 핸들과 같은 파일에 쓰되, 매번 flush해
            # 프로세스가 죽어도 기록이 남게 한다.
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(text)
                if not text.endswith("\n"):
                    handle.write("\n")
                handle.flush()
        except Exception:
            pass


def log_message(context: str, message: str) -> None:
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    _write(f"[{stamp}] [{context}] {message}\n")


def log_exception(context: str, exc_info=None) -> None:
    """예외를 시각·맥락·트레이스백과 함께 기록한다 (반복 오류는 억제)."""
    if exc_info is None:
        exc_info = sys.exc_info()
    exc_type, exc_value, exc_tb = exc_info
    if exc_type is None:
        return
    key = (str(context), exc_type.__name__, str(exc_value))
    now = time.monotonic()
    with _lock:
        last = _last_logged.get(key)
        if last is not None and now - last < REPEAT_SUPPRESS_SECONDS:
            _suppressed[key] = _suppressed.get(key, 0) + 1
            return
        suppressed = _suppressed.pop(key, 0)
        _last_logged[key] = now
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    lines = [f"[{stamp}] [{context}] {exc_type.__name__}: {exc_value}"]
    if suppressed:
        lines.append(
            f"(같은 오류 {suppressed}건은 로그 폭주를 막기 위해 생략됨)")
    lines.extend(
        traceback.format_exception(exc_type, exc_value, exc_tb))
    _write("\n".join(lines) + "\n")


def run_guarded(context: str, callback: Callable[..., T],
                *args, default: Optional[T] = None, **kwargs) -> Optional[T]:
    """콜백을 실행하되 예외는 crash.log에 남기고 default를 반환한다.

    타이머·백그라운드 완료·트레이처럼 실패해도 앱이 계속 살아 있어야
    하는 경로에서 쓴다. KeyboardInterrupt/SystemExit는 삼키지 않는다.
    """
    try:
        return callback(*args, **kwargs)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:
        log_exception(context)
        return default


def install_exception_hooks() -> None:
    """sys/threading 전역 예외 훅을 설치한다 (한 번만)."""
    global _hooks_installed
    with _lock:
        if _hooks_installed:
            return
        _hooks_installed = True

    def _excepthook(exc_type, exc_value, exc_tb):
        if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            log_exception("처리되지 않은 예외",
                          (exc_type, exc_value, exc_tb))
        _original_excepthook(exc_type, exc_value, exc_tb)

    sys.excepthook = _excepthook

    if _original_threading_excepthook is not None:
        def _threading_excepthook(args):
            if not issubclass(args.exc_type,
                              (KeyboardInterrupt, SystemExit)):
                log_exception(
                    f"백그라운드 스레드({args.thread.name if args.thread else '?'})",
                    (args.exc_type, args.exc_value, args.exc_traceback))
            _original_threading_excepthook(args)

        threading.excepthook = _threading_excepthook
