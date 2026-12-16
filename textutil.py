"""텍스트 안의 URL 감지와 링크 변환 (UI 비의존, 테스트 가능)."""

from __future__ import annotations

import html
import re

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
