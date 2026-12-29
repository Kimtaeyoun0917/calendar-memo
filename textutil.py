"""텍스트 안의 URL 감지와 링크 변환, 시간 표시 형식 (UI 비의존, 테스트 가능)."""

from __future__ import annotations

import html
import re

# 현재 시간 표시 형식 (24 또는 12). 설정의 hour_format 값이 앱 시작 시
# set_hour_format()으로 들어온다. 기본은 24시간제.
_current_hour_format = 24


def set_hour_format(value) -> None:
    """앱 전체 시간 표시를 24시간제/12시간제로 바꾼다."""
    global _current_hour_format
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = 24
    _current_hour_format = 12 if parsed == 12 else 24


def get_hour_format() -> int:
    return _current_hour_format


def format_time_text(hour: int, minute: int,
                     hour_format: int | None = None) -> str:
    """시간을 표시 문자열로. 12시간제는 오전/오후를 붙인다.

    hour_format을 생략하면 현재 앱 설정(기본 24시간제)을 따른다.
    """
    if hour_format is None:
        fmt = _current_hour_format
    else:
        fmt = 12 if int(hour_format) == 12 else 24
    if fmt == 12:
        meridiem = "오전" if hour < 12 else "오후"
        hour12 = hour % 12 or 12
        return f"{meridiem} {hour12}:{minute:02d}"
    return f"{hour:02d}:{minute:02d}"


def format_clock(value, hour_format: int | None = None) -> str:
    """datetime.time(또는 None)을 현재 시간 표시 형식의 문자열로."""
    if value is None:
        return ""
    return format_time_text(value.hour, value.minute, hour_format)

# http(s):// 또는 www. 로 시작하는 URL
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'()\[\]{}]+", re.IGNORECASE)
_TRAILING = ".,;:!?…"


def _trim(url: str) -> str:
    """문장 끝 부호가 URL에 붙은 경우 떼어낸다."""
    while url and url[-1] in _TRAILING:
        url = url[:-1]
    # 짝이 안 맞는 닫는 괄호 제거
    while url.endswith(")") and url.count("(") < url.count(")"):
        url = url[:-1]
    return url


def find_urls(text: str) -> list[tuple[int, int, str]]:
    """(시작, 끝, href) 목록. href 는 클릭 시 열 실제 주소다."""
    result = []
    for match in _URL_RE.finditer(text or ""):
        url = _trim(match.group(0))
        if not url:
            continue
        href = url if url.lower().startswith("http") else f"https://{url}"
        result.append((match.start(), match.start() + len(url), href))
    return result


def linkify_html(text: str) -> str:
    """일반 텍스트를 URL이 클릭 가능한 HTML로 바꾼다 (QLabel용)."""
    if not text:
        return ""
    parts: list[str] = []
    pos = 0
    for start, end, href in find_urls(text):
        parts.append(html.escape(text[pos:start]))
        shown = html.escape(text[start:end])
        parts.append(
            f'<a href="{html.escape(href, quote=True)}">{shown}</a>')
        pos = end
    parts.append(html.escape(text[pos:]))
    return "".join(parts).replace("\n", "<br>")


def title_from_memo(memo: str, limit: int = 80) -> str:
    """메모 내용의 첫 줄(앞부분)을 일정 제목으로 쓴다.

    제목 입력칸이 없어졌으므로 달력·알람·공유 등에서 일정을
    보여 줄 이름이 필요할 때 메모의 첫 비어 있지 않은 줄을 쓴다.
    공백은 한 칸으로 정리하고, limit자를 넘으면 ‘…’를 붙여 줄인다.
    """
    if not memo:
        return ""
    for raw_line in str(memo).splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue
        if len(line) > limit:
            return line[:limit].rstrip() + "…"
        return line
    return ""
