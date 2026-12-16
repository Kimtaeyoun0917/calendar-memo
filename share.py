"""일정 공유: 텍스트 요약, 자체 완결 HTML, ICS 내보내기/가져오기.

UI(PyQt6)에 의존하지 않는 순수 파이썬(표준 라이브러리만) 모듈이라
단독으로 테스트할 수 있다.

이벤트 dict 형식
----------------
{
    "id": 선택 (int|str),
    "title": str,
    "date": "YYYY-MM-DD" | datetime.date,
    "start_time": "HH:MM" | datetime.time | None,
    "end_time": "HH:MM" | datetime.time | None,
    "all_day": bool,
    "memo": str,
    "location": str,
    "category": str,
    "color": str,               # 예: "#fde68a"
    "repeat_rule": dict | None,  # 아래 반복 규칙 형식
}

반복 규칙 dict 형식
-------------------
{"freq": "daily|weekdays|weekly|monthly|yearly", "interval": int,
 "weekdays": [0..6] (월=0), "monthly_mode": "date|nth",
 "nth": 1..5 또는 -1(마지막), "weekday": 0..6,
 "end_type": "never|until|count",
 "until": "YYYY-MM-DD" | None, "count": int | None}
"""

from __future__ import annotations

import base64
import html
import mimetypes
import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

# 첨부 임베드 용량 제한 (테스트에서 작은 값으로 바꿔 흉내낼 수 있게 모듈 상수로 둔다)
MAX_TOTAL_EMBED_BYTES = 10 * 1024 * 1024    # 전체 임베드 용량: 넘으면 경고
MAX_SINGLE_FILE_BYTES = 25 * 1024 * 1024    # 단일 파일: 넘으면 임베드 생략 + 경고

_WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]
_WEEKDAY_CODE = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
_CODE_WEEKDAY = {code: i for i, code in enumerate(_WEEKDAY_CODE)}
_NTH_KO = {1: "첫째", 2: "둘째", 3: "셋째", 4: "넷째", 5: "다섯째", -1: "마지막"}

_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp",
                     ".svg", ".ico", ".avif"}

_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'()\[\]{}]+", re.IGNORECASE)
_URL_TRAILING = ".,;:!?…"
_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


# ---------------------------------------------------------------------------
# 값 정규화 헬퍼
# ---------------------------------------------------------------------------

def _parse_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_time(value) -> time | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.time().replace(second=0, microsecond=0)
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    return None


def _fmt_time(value: time) -> str:
    return value.strftime("%H:%M")


def _fmt_date_ko(day: date) -> str:
    return f"{day.year}년 {day.month}월 {day.day}일 ({_WEEKDAY_KO[day.weekday()]}요일)"


def _fmt_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def _event_fields(event: dict) -> dict:
    """이벤트 dict를 정규화된 필드로 바꾼다."""
    event = event or {}
    return {
        "id": event.get("id"),
        "title": str(event.get("title") or ""),
        "date": _parse_date(event.get("date")),
        "start_time": _parse_time(event.get("start_time")),
        "end_time": _parse_time(event.get("end_time")),
        "all_day": bool(event.get("all_day")),
        "memo": str(event.get("memo") or ""),
        "location": str(event.get("location") or ""),
        "category": str(event.get("category") or ""),
        "color": str(event.get("color") or ""),
        "repeat_rule": event.get("repeat_rule"),
    }


def _time_label(fields: dict) -> str:
    if fields["all_day"] or fields["start_time"] is None:
        return "종일"
    label = _fmt_time(fields["start_time"])
    if fields["end_time"] is not None:
        label += f" ~ {_fmt_time(fields['end_time'])}"
    return label


def _repeat_label(rule) -> str:
    """반복 규칙을 사람이 읽는 한국어 문구로. 반복이 없으면 빈 문자열."""
    if not rule or not isinstance(rule, dict):
        return ""
    freq = str(rule.get("freq") or "").lower()
    if freq not in ("daily", "weekdays", "weekly", "monthly", "yearly"):
        return ""
    try:
        interval = max(1, int(rule.get("interval") or 1))
    except (TypeError, ValueError):
        interval = 1

    if freq == "daily":
        base = "매일" if interval == 1 else f"{interval}일마다"
    elif freq == "weekdays":
        base = "평일마다" if interval == 1 else f"{interval}주마다 평일"
    elif freq == "weekly":
        days = sorted({d for d in (rule.get("weekdays") or [])
                       if isinstance(d, int) and 0 <= d <= 6})
        day_text = "·".join(_WEEKDAY_KO[d] for d in days)
        prefix = "매주" if interval == 1 else f"{interval}주마다"
        base = f"{prefix} {day_text}요일" if day_text else prefix
    elif freq == "monthly":
        prefix = "매월" if interval == 1 else f"{interval}개월마다"
        if str(rule.get("monthly_mode") or "date").lower() == "nth":
            nth = rule.get("nth")
            weekday = rule.get("weekday")
            if nth in _NTH_KO and isinstance(weekday, int) and 0 <= weekday <= 6:
                base = f"{prefix} {_NTH_KO[nth]} {_WEEKDAY_KO[weekday]}요일"
            else:
                base = prefix
        else:
            base = prefix
    else:  # yearly
        base = "매년" if interval == 1 else f"{interval}년마다"

    end_type = str(rule.get("end_type") or "never").lower()
    if end_type == "until":
        until = _parse_date(rule.get("until"))
        if until is not None:
            base += f" ({until.isoformat()}까지)"
    elif end_type == "count":
        try:
            count = int(rule.get("count"))
        except (TypeError, ValueError):
            count = 0
        if count > 0:
            base += f" (총 {count}회)"
    return base + " 반복"


# ---------------------------------------------------------------------------
# 텍스트 공유
# ---------------------------------------------------------------------------

def build_share_text(event: dict) -> str:
    """일정을 사람이 읽는 텍스트 요약으로 만든다."""
    fields = _event_fields(event)
    lines = [fields["title"] or "(제목 없음)"]
    if fields["date"] is not None:
        lines.append(f"날짜: {_fmt_date_ko(fields['date'])}")
    lines.append(f"시간: {_time_label(fields)}")
    repeat = _repeat_label(fields["repeat_rule"])
    if repeat:
        lines.append(f"반복: {repeat}")
    if fields["location"].strip():
        lines.append(f"장소: {fields['location'].strip()}")
    if fields["category"].strip():
        lines.append(f"분류: {fields['category'].strip()}")
    if fields["memo"].strip():
        lines.append("")
        lines.append("메모:")
        lines.append(fields["memo"].strip())
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# HTML 공유 (자체 완결 한 파일)
# ---------------------------------------------------------------------------

def _linkify_html(text: str) -> str:
    """텍스트를 이스케이프하되 URL은 클릭 가능한 링크로 바꾼다."""
    if not text:
        return ""
    parts: list[str] = []
    pos = 0
    for match in _URL_RE.finditer(text):
        url = match.group(0)
        while url and url[-1] in _URL_TRAILING:
            url = url[:-1]
        while url.endswith(")") and url.count("(") < url.count(")"):
            url = url[:-1]
        if not url:
            continue
        start, end = match.start(), match.start() + len(url)
        parts.append(html.escape(text[pos:start]))
        href = url if url.lower().startswith("http") else f"https://{url}"
        parts.append(
            f'<a href="{html.escape(href, quote=True)}" '
            f'target="_blank" rel="noopener noreferrer">'
            f"{html.escape(url)}</a>")
        pos = end
    parts.append(html.escape(text[pos:]))
    return "".join(parts).replace("\r\n", "\n").replace("\n", "<br>\n")


_HTML_CSS = """
* { box-sizing: border-box; }
body { margin: 0; padding: 24px 16px; background: #f3f4f6;
  font-family: "Malgun Gothic", "Apple SD Gothic Neo", "Noto Sans KR",
    sans-serif; color: #111827; line-height: 1.6; }
.card { max-width: 640px; margin: 0 auto; background: #ffffff;
  border-radius: 16px; box-shadow: 0 4px 24px rgba(0,0,0,.10);
  overflow: hidden; }
.accent { height: 8px; }
.body { padding: 24px 28px 28px; }
h1 { font-size: 24px; margin: 0 0 4px; word-break: break-word; }
h1 a { color: inherit; }
.chip { display: inline-block; padding: 1px 10px; border-radius: 999px;
  background: #eef2ff; color: #3730a3; font-size: 13px; margin-bottom: 12px; }
dl { margin: 16px 0 0; display: grid; grid-template-columns: 64px 1fr;
  row-gap: 8px; }
dt { color: #6b7280; font-weight: 600; }
dd { margin: 0; word-break: break-word; }
.memo { margin-top: 20px; padding: 16px; background: #f9fafb;
  border: 1px solid #e5e7eb; border-radius: 12px; word-break: break-word; }
.memo h2, .attachments h2 { font-size: 15px; margin: 0 0 8px; color: #374151; }
.attachments { margin-top: 20px; }
figure { margin: 0 0 16px; }
figure img { max-width: 100%; height: auto; border-radius: 12px;
  border: 1px solid #e5e7eb; display: block; }
figcaption { font-size: 13px; color: #6b7280; margin-top: 6px; }
.file { display: block; padding: 12px 16px; margin-bottom: 8px;
  border: 1px solid #e5e7eb; border-radius: 12px; background: #f9fafb;
  color: #1d4ed8; text-decoration: none; word-break: break-all; }
.file:hover { background: #eff6ff; }
.file .size { color: #6b7280; font-size: 13px; }
.warnings { margin-top: 20px; padding: 12px 16px; border-radius: 12px;
  background: #fffbeb; border: 1px solid #fde68a; color: #92400e;
  font-size: 14px; }
.warnings ul { margin: 4px 0 0; padding-left: 18px; }
footer { max-width: 640px; margin: 16px auto 0; text-align: center;
  color: #9ca3af; font-size: 12px; }
a { color: #1d4ed8; }
""".strip()


def build_share_html(event: dict,
                     attachments: list[dict]) -> tuple[str, list[str]]:
    """자체 완결 HTML 한 파일과 경고 목록을 반환한다.

    첨부 이미지는 <img>로, 일반 파일은 다운로드 링크로 base64 임베드한다.
    파일이 없거나 읽기 실패하면 경고에 넣고 계속 진행한다.
    전체 임베드 용량(base64 인코딩 후)이 MAX_TOTAL_EMBED_BYTES(10MB)를
    넘으면 경고하고, 단일 파일이 MAX_SINGLE_FILE_BYTES(25MB)를 넘으면
    그 파일은 임베드를 생략하고 경고한다.
    """
    fields = _event_fields(event)
    warnings: list[str] = []

    attachment_html: list[str] = []
    total_embedded = 0  # base64 인코딩 후 바이트 수 합계
    for item in attachments or []:
        item = item or {}
        path = item.get("path")
        filename = str(item.get("filename") or
                       (Path(path).name if path else "") or "첨부파일")
        is_image = item.get("is_image")
        if is_image is None:
            is_image = Path(filename).suffix.lower() in _IMAGE_EXTENSIONS

        if not path:
            warnings.append(f"첨부 파일 경로가 없어 포함하지 못했습니다: {filename}")
            continue
        file_path = Path(path)
        try:
            size = file_path.stat().st_size
        except OSError:
            warnings.append(f"첨부 파일을 찾을 수 없어 포함하지 못했습니다: {filename}")
            continue
        if size > MAX_SINGLE_FILE_BYTES:
            warnings.append(
                f"첨부 파일이 너무 커서({_fmt_size(size)}, "
                f"제한 {_fmt_size(MAX_SINGLE_FILE_BYTES)}) "
                f"포함하지 못했습니다: {filename}")
            continue
        try:
            data = file_path.read_bytes()
        except OSError:
            warnings.append(f"첨부 파일을 읽을 수 없어 포함하지 못했습니다: {filename}")
            continue

        mime = (mimetypes.guess_type(filename)[0]
                or mimetypes.guess_type(file_path.name)[0]
                or ("image/png" if is_image else "application/octet-stream"))
        encoded = base64.b64encode(data).decode("ascii")
        total_embedded += len(encoded)
        data_uri = f"data:{mime};base64,{encoded}"
        safe_name = html.escape(filename)
        if is_image:
            attachment_html.append(
                f'<figure><img src="{data_uri}" alt="{html.escape(filename, quote=True)}">'
                f"<figcaption>{safe_name} ({_fmt_size(len(data))})</figcaption>"
                f"</figure>")
        else:
            attachment_html.append(
                f'<a class="file" href="{data_uri}" '
                f'download="{html.escape(filename, quote=True)}">'
                f'📎 {safe_name} <span class="size">({_fmt_size(len(data))})</span></a>')

    if total_embedded > MAX_TOTAL_EMBED_BYTES:
        warnings.append(
            f"전체 첨부 임베드 용량이 {_fmt_size(total_embedded)}로 "
            f"{_fmt_size(MAX_TOTAL_EMBED_BYTES)}를 넘습니다. "
            f"파일이 커서 전송이 어려울 수 있습니다.")

    title = fields["title"] or "(제목 없음)"
    accent = fields["color"] if _COLOR_RE.match(fields["color"]) else "#4f46e5"

    rows: list[str] = []
    if fields["date"] is not None:
        rows.append(f"<dt>날짜</dt><dd>{html.escape(_fmt_date_ko(fields['date']))}</dd>")
    rows.append(f"<dt>시간</dt><dd>{html.escape(_time_label(fields))}</dd>")
    repeat = _repeat_label(fields["repeat_rule"])
    if repeat:
        rows.append(f"<dt>반복</dt><dd>{html.escape(repeat)}</dd>")
    if fields["location"].strip():
        rows.append(
            f"<dt>장소</dt><dd>{_linkify_html(fields['location'].strip())}</dd>")

    chip = ""
    if fields["category"].strip():
        chip = f'<span class="chip">{html.escape(fields["category"].strip())}</span>'

    memo_html = ""
    if fields["memo"].strip():
        memo_html = (f'<section class="memo"><h2>메모</h2>'
                     f"<div>{_linkify_html(fields['memo'].strip())}</div></section>")

    attachments_html = ""
    if attachment_html:
        attachments_html = ('<section class="attachments"><h2>첨부파일</h2>'
                            + "".join(attachment_html) + "</section>")

    warnings_html = ""
    if warnings:
        items = "".join(f"<li>{html.escape(w)}</li>" for w in warnings)
        warnings_html = (f'<section class="warnings">'
                         f"일부 첨부파일을 포함하지 못했습니다.<ul>{items}</ul></section>")

    document = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
{_HTML_CSS}
</style>
</head>
<body>
<main class="card">
<div class="accent" style="background:{accent}"></div>
<div class="body">
{chip}
<h1>{_linkify_html(title)}</h1>
<dl>
{chr(10).join(rows)}
</dl>
{memo_html}
{attachments_html}
{warnings_html}
</div>
</main>
<footer>달력 메모(CalendarMemo)에서 공유한 일정입니다.</footer>
</body>
</html>
"""
    return document, warnings


# ---------------------------------------------------------------------------
# 반복 규칙 <-> RRULE
# ---------------------------------------------------------------------------

def _empty_rule(freq: str) -> dict:
    return {
        "freq": freq,
        "interval": 1,
        "weekdays": [],
        "monthly_mode": "date",
        "nth": None,
        "weekday": None,
        "end_type": "never",
        "until": None,
        "count": None,
    }


def repeat_rule_to_rrule(rule: dict | None, start_date) -> str | None:
    """반복 규칙 dict를 ICS RRULE 값 문자열로 바꾼다. 반복이 없으면 None."""
    if not rule or not isinstance(rule, dict):
        return None
    freq = str(rule.get("freq") or "").lower()
    if freq not in ("daily", "weekdays", "weekly", "monthly", "yearly"):
        return None
    start = _parse_date(start_date)
    try:
        interval = max(1, int(rule.get("interval") or 1))
    except (TypeError, ValueError):
        interval = 1

    parts: list[str] = []
    if freq == "daily":
        parts.append("FREQ=DAILY")
    elif freq == "weekdays":
        parts.append("FREQ=WEEKLY")
    elif freq == "weekly":
        parts.append("FREQ=WEEKLY")
    elif freq == "monthly":
        parts.append("FREQ=MONTHLY")
    else:
        parts.append("FREQ=YEARLY")

    if interval > 1:
        parts.append(f"INTERVAL={interval}")

    if freq == "weekdays":
        parts.append("BYDAY=MO,TU,WE,TH,FR")
    elif freq == "weekly":
        days = sorted({d for d in (rule.get("weekdays") or [])
                       if isinstance(d, int) and 0 <= d <= 6})
        if days:
            parts.append("BYDAY=" + ",".join(_WEEKDAY_CODE[d] for d in days))
    elif freq == "monthly" and \
            str(rule.get("monthly_mode") or "date").lower() == "nth":
        nth = rule.get("nth")
        weekday = rule.get("weekday")
        if weekday is None and start is not None:
            weekday = start.weekday()
        if nth in (1, 2, 3, 4, 5, -1) and \
                isinstance(weekday, int) and 0 <= weekday <= 6:
            parts.append(f"BYDAY={nth}{_WEEKDAY_CODE[weekday]}")

    end_type = str(rule.get("end_type") or "never").lower()
    if end_type == "until":
        until = _parse_date(rule.get("until"))
        if until is not None:
            parts.append(f"UNTIL={until.strftime('%Y%m%d')}")
    elif end_type == "count":
        try:
            count = int(rule.get("count"))
        except (TypeError, ValueError):
            count = 0
        if count > 0:
            parts.append(f"COUNT={count}")
    return ";".join(parts)


def _parse_rrule_until(value: str) -> date | None:
    """UNTIL 값(날짜 또는 날짜시간, Z 가능)을 날짜로 바꾼다."""
    value = value.strip().upper()
    if re.fullmatch(r"\d{8}", value):
        try:
            return datetime.strptime(value, "%Y%m%d").date()
        except ValueError:
            return None
    match = re.fullmatch(r"(\d{8}T\d{6})(Z)?", value)
    if match:
        try:
            moment = datetime.strptime(match.group(1), "%Y%m%dT%H%M%S")
        except ValueError:
            return None
        if match.group(2):  # UTC -> KST(+9)
            moment += timedelta(hours=9)
        return moment.date()
    return _parse_date(value)


def rrule_to_repeat_rule(rrule: str, start_date) -> dict | None:
    """RRULE 값 문자열을 반복 규칙 dict로 바꾼다.

    지원하지 않는 규칙(시간 단위 반복, BYMONTH 등)이면 None을 반환한다.
    """
    if not rrule:
        return None
    text = str(rrule).strip()
    if text.upper().startswith("RRULE:"):
        text = text[len("RRULE:"):]
    start = _parse_date(start_date)

    params: dict[str, str] = {}
    for chunk in text.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            return None
        key, value = chunk.split("=", 1)
        params[key.strip().upper()] = value.strip().upper()

    freq_name = params.pop("FREQ", "")
    if freq_name not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        return None

    rule = _empty_rule(freq_name.lower())

    if "INTERVAL" in params:
        try:
            interval = int(params.pop("INTERVAL"))
        except ValueError:
            return None
        if interval < 1:
            return None
        rule["interval"] = interval

    # 종료 조건 (UNTIL과 COUNT가 둘 다 있으면 UNTIL을 우선한다)
    until_value = params.pop("UNTIL", None)
    count_value = params.pop("COUNT", None)
    if until_value is not None:
        until = _parse_rrule_until(until_value)
        if until is None:
            return None
        rule["end_type"] = "until"
        rule["until"] = until.isoformat()
    elif count_value is not None:
        try:
            count = int(count_value)
        except ValueError:
            return None
        if count < 1:
            return None
        rule["end_type"] = "count"
        rule["count"] = count

    params.pop("WKST", None)  # 주 시작 요일은 우리 규칙에 영향이 없어 무시
    byday = params.pop("BYDAY", None)
    bymonthday = params.pop("BYMONTHDAY", None)
    if params:  # BYMONTH, BYSETPOS, BYHOUR 등 미지원 키가 남아 있으면 포기
        return None

    # BYDAY 항목 파싱: "MO", "2TU", "-1FR" 등
    byday_entries: list[tuple[int | None, int]] = []
    if byday:
        for entry in byday.split(","):
            match = re.fullmatch(r"([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)",
                                 entry.strip())
            if not match:
                return None
            nth = int(match.group(1)) if match.group(1) else None
            byday_entries.append((nth, _CODE_WEEKDAY[match.group(2)]))

    if freq_name == "DAILY":
        if bymonthday:
            return None
        if byday_entries:
            days = sorted(d for nth, d in byday_entries if nth is None)
            if len(days) != len(byday_entries) or days != [0, 1, 2, 3, 4]:
                return None
            rule["freq"] = "weekdays"
            rule["weekdays"] = [0, 1, 2, 3, 4]
    elif freq_name == "WEEKLY":
        if bymonthday:
            return None
        if any(nth is not None for nth, _ in byday_entries):
            return None
        if byday_entries:
            days = sorted({d for _, d in byday_entries})
            if days == [0, 1, 2, 3, 4]:
                # 평일 반복은 WEEKLY+BYDAY=MO..FR 로 표현하기로 했으므로 역변환도 맞춘다
                rule["freq"] = "weekdays"
            rule["weekdays"] = days
        elif start is not None:
            rule["weekdays"] = [start.weekday()]
    elif freq_name == "MONTHLY":
        if byday_entries and bymonthday:
            return None
        if byday_entries:
            if len(byday_entries) != 1:
                return None
            nth, weekday = byday_entries[0]
            if nth not in (1, 2, 3, 4, 5, -1):
                return None
            rule["monthly_mode"] = "nth"
            rule["nth"] = nth
            rule["weekday"] = weekday
        elif bymonthday:
            values = bymonthday.split(",")
            if len(values) != 1:
                return None
            try:
                month_day = int(values[0])
            except ValueError:
                return None
            # 우리 규칙은 시작일과 같은 날짜 반복만 표현할 수 있다
            if start is not None and month_day != start.day:
                return None
            rule["monthly_mode"] = "date"
    else:  # YEARLY
        if byday_entries or bymonthday:
            return None
    return rule


# ---------------------------------------------------------------------------
# ICS 내보내기 / 가져오기 (RFC 5545)
# ---------------------------------------------------------------------------

def _ics_escape(text: str) -> str:
    return (str(text)
            .replace("\\", "\\\\")
            .replace("\r\n", "\\n")
            .replace("\n", "\\n")
            .replace("\r", "\\n")
            .replace(";", "\\;")
            .replace(",", "\\,"))


def _ics_unescape(text: str) -> str:
    result: list[str] = []
    i = 0
    while i < len(text):
        char = text[i]
        if char == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            result.append("\n" if nxt in ("n", "N") else nxt)
            i += 2
        else:
            result.append(char)
            i += 1
    return "".join(result)


def _fold_line(line: str) -> list[str]:
    """75옥텟 기준으로 줄을 접는다 (UTF-8 문자를 쪼개지 않음)."""
    if len(line.encode("utf-8")) <= 75:
        return [line]
    chunks: list[str] = []
    current = ""
    current_bytes = 0
    limit = 75
    for char in line:
        char_bytes = len(char.encode("utf-8"))
        if current_bytes + char_bytes > limit:
            chunks.append(current)
            current = " " + char        # 이어지는 줄은 공백으로 시작
            current_bytes = 1 + char_bytes
            limit = 75
        else:
            current += char
            current_bytes += char_bytes
    if current:
        chunks.append(current)
    return chunks


def events_to_ics(events: list[dict]) -> str:
    """이벤트 목록을 RFC 5545 ICS 문자열(CRLF)로 만든다."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//CalendarMemo//Share//KO",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    dtstamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for event in events or []:
        fields = _event_fields(event)
        day = fields["date"]
        if day is None:
            continue
        lines.append("BEGIN:VEVENT")
        event_id = fields["id"]
        if event_id is None or str(event_id) == "":
            uid = f"{uuid.uuid4().hex}@calendar-memo.local"
        elif "@" in str(event_id):
            uid = str(event_id)
        else:
            uid = f"{event_id}@calendar-memo.local"
        lines.append(f"UID:{uid}")
        lines.append(f"DTSTAMP:{dtstamp}")

        if fields["all_day"] or fields["start_time"] is None:
            lines.append(f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}")
            # 종일 일정의 DTEND는 다음 날(배타적)이 표준이다
            lines.append(
                f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}")
        else:
            start_dt = datetime.combine(day, fields["start_time"])
            lines.append(f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%S')}")
            if fields["end_time"] is not None:
                end_dt = datetime.combine(day, fields["end_time"])
                if end_dt <= start_dt:  # 자정을 넘기는 일정
                    end_dt += timedelta(days=1)
                lines.append(f"DTEND:{end_dt.strftime('%Y%m%dT%H%M%S')}")

        rrule = repeat_rule_to_rrule(fields["repeat_rule"], day)
        if rrule:
            lines.append(f"RRULE:{rrule}")
        lines.append(f"SUMMARY:{_ics_escape(fields['title'])}")
        if fields["memo"]:
            lines.append(f"DESCRIPTION:{_ics_escape(fields['memo'])}")
        if fields["location"]:
            lines.append(f"LOCATION:{_ics_escape(fields['location'])}")
        if fields["category"]:
            lines.append(f"CATEGORIES:{_ics_escape(fields['category'])}")
        if _COLOR_RE.match(fields["color"]):
            lines.append(f"COLOR:{fields['color']}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")

    folded: list[str] = []
    for line in lines:
        folded.extend(_fold_line(line))
    return "\r\n".join(folded) + "\r\n"


def _parse_ics_datetime(value: str) -> tuple[date, time | None] | None:
    """DTSTART/DTEND 값을 (날짜, 시각|None)으로. Z(UTC)는 KST(+9)로 변환.

    TZID 파라미터는 호출 쪽에서 무시하므로 여기서는 현지시간으로 취급한다.
    """
    value = value.strip()
    if re.fullmatch(r"\d{8}", value):
        try:
            return datetime.strptime(value, "%Y%m%d").date(), None
        except ValueError:
            return None
    match = re.fullmatch(r"(\d{8}T\d{4}(?:\d{2})?)(?:\.\d+)?(Z)?", value,
                         re.IGNORECASE)
    if not match:
        return None
    stamp = match.group(1).upper()
    fmt = "%Y%m%dT%H%M%S" if len(stamp) == 15 else "%Y%m%dT%H%M"
    try:
        moment = datetime.strptime(stamp, fmt)
    except ValueError:
        return None
    if match.group(2):  # UTC -> KST
        moment += timedelta(hours=9)
    return moment.date(), moment.time().replace(second=0, microsecond=0)


def _parse_ics_duration(value: str) -> timedelta | None:
    """DURATION 값(예: PT1H30M, P1D)을 timedelta로."""
    match = re.fullmatch(
        r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?"
        r"(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?",
        value.strip().upper())
    if not match or not any(match.groups()[1:]):
        return None
    sign = -1 if match.group(1) == "-" else 1
    weeks, days, hours, minutes, seconds = (
        int(g) if g else 0 for g in match.groups()[1:])
    return sign * timedelta(weeks=weeks, days=days, hours=hours,
                            minutes=minutes, seconds=seconds)


def parse_ics(text: str) -> list[dict]:
    """ICS 문자열의 VEVENT를 이벤트 dict 목록으로 파싱한다."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8-sig", errors="replace")
    if not text:
        return []

    # 줄 접기 해제: 공백/탭으로 시작하는 줄은 앞 줄의 연속이다
    logical: list[str] = []
    for raw in re.split(r"\r\n|\r|\n", text):
        if raw[:1] in (" ", "\t") and logical:
            logical[-1] += raw[1:]
        elif raw.strip():
            logical.append(raw)

    events: list[dict] = []
    current: dict | None = None
    for line in logical:
        if ":" not in line:
            continue
        head, value = line.split(":", 1)
        segments = head.split(";")
        name = segments[0].strip().upper()
        # 파라미터(TZID 등)는 단순 처리: 무시하고 현지시간으로 취급한다

        if name == "BEGIN" and value.strip().upper() == "VEVENT":
            current = {
                "id": None, "title": "", "date": None,
                "start_time": None, "end_time": None, "all_day": False,
                "memo": "", "location": "", "category": "", "color": "",
                "repeat_rule": None, "_rrule": None, "_duration": None,
            }
            continue
        if name == "END" and value.strip().upper() == "VEVENT":
            if current is not None and current["date"] is not None:
                if current["_rrule"]:
                    current["repeat_rule"] = rrule_to_repeat_rule(
                        current["_rrule"], current["date"])
                if current["end_time"] is None and \
                        current["_duration"] is not None and \
                        current["start_time"] is not None:
                    end_dt = (datetime.combine(current["date"],
                                               current["start_time"])
                              + current["_duration"])
                    current["end_time"] = end_dt.time()
                del current["_rrule"], current["_duration"]
                current["date"] = current["date"].isoformat()
                current["start_time"] = (
                    _fmt_time(current["start_time"])
                    if current["start_time"] else None)
                current["end_time"] = (
                    _fmt_time(current["end_time"])
                    if current["end_time"] else None)
                events.append(current)
            current = None
            continue
        if current is None:
            continue

        if name == "UID":
            uid = value.strip()
            if uid.endswith("@calendar-memo.local"):
                raw_id = uid[: -len("@calendar-memo.local")]
                current["id"] = int(raw_id) if raw_id.isdigit() else raw_id
            else:
                current["id"] = uid or None
        elif name == "DTSTART":
            parsed = _parse_ics_datetime(value)
            if parsed is not None:
                current["date"], current["start_time"] = parsed
                current["all_day"] = current["start_time"] is None
        elif name == "DTEND":
            parsed = _parse_ics_datetime(value)
            if parsed is not None and parsed[1] is not None:
                current["end_time"] = parsed[1]
            # 종일 일정의 DTEND(다음 날)는 종료 시각이 아니므로 무시
        elif name == "DURATION":
            current["_duration"] = _parse_ics_duration(value)
        elif name == "SUMMARY":
            current["title"] = _ics_unescape(value)
        elif name == "DESCRIPTION":
            current["memo"] = _ics_unescape(value)
        elif name == "LOCATION":
            current["location"] = _ics_unescape(value)
        elif name == "CATEGORIES":
            first = re.split(r"(?<!\\),", value)[0]
            current["category"] = _ics_unescape(first)
        elif name == "COLOR":
            current["color"] = value.strip()
        elif name == "RRULE":
            current["_rrule"] = value.strip()
    return events
