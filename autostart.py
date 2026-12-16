"""윈도우 시작 시 자동 실행 (HKCU Run 키) 관리.

UI에 의존하지 않는다. 윈도우가 아닌 환경에서는 조회는 False,
변경은 실패 사유를 돌려준다.
"""

from __future__ import annotations

import ntpath
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "CalendarMemo"
MINIMIZED_ARG = "--minimized"


def build_autostart_command(executable: str, script_path: str | None = None,
                            frozen: bool = False) -> str:
    """자동 실행 레지스트리에 넣을 명령 문자열을 만든다.

    exe(PyInstaller frozen)면 exe 자체를, 스크립트 실행이면 콘솔 창이
    뜨지 않도록 pythonw로 main.py를 실행한다. 둘 다 트레이로만
    시작하도록 --minimized를 붙인다.
    """
    if frozen or not script_path:
        return f'"{executable}" {MINIMIZED_ARG}'
    directory, basename = ntpath.split(executable)
    if basename.lower() == "python.exe":
        executable = ntpath.join(directory, "pythonw.exe")
    return f'"{executable}" "{script_path}" {MINIMIZED_ARG}'


def _current_command() -> str:
    frozen = bool(getattr(sys, "frozen", False))
    script = str(Path(__file__).resolve().with_name("main.py"))
    return build_autostart_command(sys.executable, script, frozen=frozen)


def is_autostart_enabled() -> bool:
    """레지스트리에 자동 실행 항목이 있는지 확인한다."""
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
    except OSError:
        return False
    return bool(value)


def set_autostart(enabled: bool) -> tuple[bool, str]:
    """자동 실행을 켜거나 끈다. (성공 여부, 실패 사유)를 돌려준다.

    켤 때마다 현재 exe/스크립트 경로로 다시 써서, 파일을 옮긴 뒤에도
    다음 실행에서 경로가 스스로 고쳐지게 한다.
    """
    if sys.platform != "win32":
        return False, "윈도우에서만 사용할 수 있습니다."
    import winreg

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ,
                                  _current_command())
            else:
                try:
                    winreg.DeleteValue(key, VALUE_NAME)
                except FileNotFoundError:
                    pass
    except OSError as exc:
        return False, str(exc)
    return True, ""


# ---------------------------------------------------------------------------
# 공유 파일(.cmemo) 연결: 더블클릭하면 앱이 열리며 가져오기를 시작한다
# ---------------------------------------------------------------------------

FILE_ASSOC_EXT = ".cmemo"
FILE_ASSOC_PROGID = "CalendarMemo.ShareFile"


def build_open_command(executable: str, script_path: str | None = None,
                       frozen: bool = False) -> str:
    """파일 연결에 넣을 명령 문자열. %1 자리에 파일 경로가 들어간다."""
    if frozen or not script_path:
        return f'"{executable}" "%1"'
    directory, basename = ntpath.split(executable)
    if basename.lower() == "python.exe":
        executable = ntpath.join(directory, "pythonw.exe")
    return f'"{executable}" "{script_path}" "%1"'


def register_file_association() -> tuple[bool, str]:
    """HKCU에 .cmemo 연결을 등록한다(관리자 권한 불필요).

    실행할 때마다 현재 exe 경로로 다시 써서 파일을 옮겨도 고쳐진다.
    윈도우가 아니면 조용히 실패를 돌려준다.
    """
    if sys.platform != "win32":
        return False, "윈도우에서만 사용할 수 있습니다."
    import winreg

    frozen = bool(getattr(sys, "frozen", False))
    script = str(Path(__file__).resolve().with_name("main.py"))
    command = build_open_command(sys.executable, script, frozen=frozen)
    try:
        with winreg.CreateKey(
                winreg.HKEY_CURRENT_USER,
                rf"Software\Classes\{FILE_ASSOC_EXT}") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ,
                              FILE_ASSOC_PROGID)
        with winreg.CreateKey(
                winreg.HKEY_CURRENT_USER,
                rf"Software\Classes\{FILE_ASSOC_PROGID}") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ,
                              "CalendarMemo 공유 일정")
        with winreg.CreateKey(
                winreg.HKEY_CURRENT_USER,
                rf"Software\Classes\{FILE_ASSOC_PROGID}"
                r"\shell\open\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
    except OSError as exc:
        return False, str(exc)
    return True, ""
