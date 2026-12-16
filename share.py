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
import hashlib
import html
import json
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
.file-row { display: flex; align-items: center; gap: 12px;
  padding: 12px 16px; margin-bottom: 8px; border: 1px solid #e5e7eb;
  border-radius: 12px; background: #f9fafb; }
.file-row .name { flex: 1; word-break: break-all; font-weight: 600; }
.file-row .size { color: #6b7280; font-size: 13px; font-weight: 400; }
.download { display: inline-block; padding: 7px 14px; border-radius: 999px;
  background: #2563eb; color: #ffffff !important; text-decoration: none;
  font-size: 14px; font-weight: 700; white-space: nowrap; border: 0;
  cursor: pointer; }
.download:hover { background: #1d4ed8; }
figure .download { margin-top: 8px; }
.attach-note { font-size: 13px; color: #92400e; background: #fffbeb;
  border: 1px solid #fde68a; border-radius: 10px; padding: 10px 12px; }
.app-import { margin-top: 24px; padding: 18px; border-radius: 14px;
  background: #eff6ff; border: 1px solid #bfdbfe; }
.app-import h2 { font-size: 16px; margin: 0 0 8px; color: #1e3a8a; }
.app-import p { margin: 0 0 12px; font-size: 14px; color: #374151; }
.warnings { margin-top: 20px; padding: 12px 16px; border-radius: 12px;
  background: #fffbeb; border: 1px solid #fde68a; color: #92400e;
  font-size: 14px; }
.warnings ul { margin: 4px 0 0; padding-left: 18px; }
.card + .card { margin-top: 20px; }
.actions { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 4px; }
.secondary { display: inline-block; padding: 7px 14px;
  border-radius: 999px; background: #ffffff; color: #1d4ed8;
  border: 1px solid #93c5fd; font-size: 14px; font-weight: 700;
  white-space: nowrap; cursor: pointer; }
.secondary:hover { background: #dbeafe; }
.view-only-note { display: none; margin-top: 16px; padding: 12px 16px;
  border-radius: 12px; background: #f9fafb; border: 1px solid #e5e7eb;
  color: #374151; font-size: 14px; }
.event-apply { margin-top: 16px; }
.summary-list { margin: 8px 0 0; padding-left: 20px; color: #374151; }
footer { max-width: 640px; margin: 16px auto 0; text-align: center;
  color: #9ca3af; font-size: 12px; }
a { color: #1d4ed8; }
""".strip()


SHARE_FORMAT = "calendarmemo-share"
SHARE_VERSION = 1          # 일정 하나
SHARE_MULTI_VERSION = 2    # 여러 일정 (events 목록)
# 이보다 큰 첨부는 공유 페이지에서 브라우저 다운로드 주의 문구를 띄운다
LARGE_ATTACHMENT_BYTES = 5 * 1024 * 1024


def _alarm_to_dict(alarm) -> dict | None:
    """알람 dict/객체를 공유용 dict로 정규화한다."""
    if alarm is None:
        return None
    get = (lambda k: alarm.get(k)) if isinstance(alarm, dict) \
        else (lambda k: getattr(alarm, k, None))
    alarm_time = _parse_time(get("alarm_time"))
    if alarm_time is None:
        return None
    start = _parse_date(get("start_date"))
    end = _parse_date(get("end_date"))
    offset = get("offset_minutes")
    try:
        offset = None if offset is None else int(offset)
    except (TypeError, ValueError):
        offset = None
    return {
        "alarm_time": _fmt_time(alarm_time),
        "repeat_type": str(get("repeat_type") or "once"),
        "start_date": start.isoformat() if start else None,
        "end_date": end.isoformat() if end else None,
        "enabled": bool(get("enabled")) if get("enabled") is not None
        else True,
        "offset_minutes": offset,
    }


def build_share_payload(event: dict, attachments: list[dict],
                        alarms: list | None = None,
                        ) -> tuple[dict, list[str]]:
    """앱 가져오기용 일정 데이터(JSON 직렬화 가능)와 경고를 반환한다.

    첨부파일은 base64로 포함한다. 파일이 없거나 너무 크면 경고에 넣고
    그 파일만 제외한다. 전체 임베드 용량이 제한을 넘으면 경고한다.
    """
    fields = _event_fields(event)
    warnings: list[str] = []
    payload_attachments: list[dict] = []
    total_embedded = 0
    for item in attachments or []:
        item = item or {}
        path = item.get("path")
        filename = str(item.get("filename") or
                       (Path(path).name if path else "") or "첨부파일")
        is_image = item.get("is_image")
        if is_image is None:
            is_image = Path(filename).suffix.lower() in _IMAGE_EXTENSIONS
        if not path:
            # 이미 base64 데이터를 가진 항목(가져오기 파일 재공유 등)도 허용
            encoded = item.get("data_base64")
            if not encoded:
                warnings.append(
                    f"첨부 파일 경로가 없어 포함하지 못했습니다: {filename}")
                continue
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError):
                warnings.append(
                    f"첨부 파일 데이터를 읽을 수 없어 포함하지 "
                    f"못했습니다: {filename}")
                continue
        else:
            file_path = Path(path)
            try:
                size = file_path.stat().st_size
            except OSError:
                warnings.append(
                    f"첨부 파일을 찾을 수 없어 포함하지 못했습니다: "
                    f"{filename}")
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
                warnings.append(
                    f"첨부 파일을 읽을 수 없어 포함하지 못했습니다: "
                    f"{filename}")
                continue
            encoded = base64.b64encode(data).decode("ascii")
        if len(data) > MAX_SINGLE_FILE_BYTES:
            warnings.append(
                f"첨부 파일이 너무 커서({_fmt_size(len(data))}, "
                f"제한 {_fmt_size(MAX_SINGLE_FILE_BYTES)}) "
                f"포함하지 못했습니다: {filename}")
            continue
        total_embedded += len(encoded)
        mime = (mimetypes.guess_type(filename)[0]
                or ("image/png" if is_image
                    else "application/octet-stream"))
        payload_attachments.append({
            "filename": filename,
            "is_image": bool(is_image),
            "mime": mime,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "data_base64": encoded,
        })
    if total_embedded > MAX_TOTAL_EMBED_BYTES:
        warnings.append(
            f"전체 첨부 임베드 용량이 {_fmt_size(total_embedded)}로 "
            f"{_fmt_size(MAX_TOTAL_EMBED_BYTES)}를 넘습니다. "
            f"파일이 커서 전송이 어려울 수 있습니다.")

    event_dict = {
        "title": fields["title"],
        "date": fields["date"].isoformat() if fields["date"] else None,
        "start_time": (_fmt_time(fields["start_time"])
                       if fields["start_time"] else None),
        "end_time": (_fmt_time(fields["end_time"])
                     if fields["end_time"] else None),
        "all_day": fields["all_day"],
        "memo": fields["memo"],
        "location": fields["location"],
        "category": fields["category"],
        "color": fields["color"],
        "repeat_rule": fields["repeat_rule"],
        # 구버전 반복 표현도 잃지 않게 함께 싣는다
        "repeat_type": str((event or {}).get("repeat_type") or "none"),
        "repeat_until": (str((event or {}).get("repeat_until"))
                         if (event or {}).get("repeat_until") else None),
    }
    payload = {
        "format": SHARE_FORMAT,
        "version": SHARE_VERSION,
        "event": event_dict,
        "alarms": [a for a in (_alarm_to_dict(x) for x in alarms or [])
                   if a is not None],
        "attachments": payload_attachments,
    }
    return payload, warnings


def build_multi_share_payload(items: list[dict],
                              ) -> tuple[dict, list[str]]:
    """여러 일정을 한 번에 공유하는 payload(버전 2)를 만든다.

    items: [{"event": dict, "attachments": [...], "alarms": [...]}, ...]
    """
    entries: list[dict] = []
    warnings: list[str] = []
    for item in items or []:
        item = item or {}
        single, item_warnings = build_share_payload(
            item.get("event") or {}, item.get("attachments") or [],
            item.get("alarms"))
        entries.append({
            "event": single["event"],
            "alarms": single["alarms"],
            "attachments": single["attachments"],
        })
        title = single["event"].get("title") or "(제목 없음)"
        warnings.extend(f"[{title}] {w}" for w in item_warnings)
    payload = {
        "format": SHARE_FORMAT,
        "version": SHARE_MULTI_VERSION,
        "events": entries,
    }
    return payload, warnings


def payload_entries(payload: dict) -> list[dict]:
    """payload에서 일정 항목 목록을 꺼낸다(버전 1·2 공통).

    각 항목은 {"event":..., "alarms":[...], "attachments":[...]}.
    """
    entries = payload.get("events")
    if isinstance(entries, list) and entries:
        return entries
    if isinstance(payload.get("event"), dict):
        return [{
            "event": payload.get("event") or {},
            "alarms": payload.get("alarms") or [],
            "attachments": payload.get("attachments") or [],
        }]
    return []


def payload_to_json(payload: dict) -> str:
    """가져오기용 파일(.cmemo) 내용을 만든다."""
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _validate_payload(payload) -> dict:
    if not isinstance(payload, dict) \
            or payload.get("format") != SHARE_FORMAT:
        raise ValueError(
            "CalendarMemo 공유 파일이 아닙니다. "
            "공유 HTML 또는 가져오기 파일(.cmemo)을 선택하세요.")
    try:
        version = int(payload.get("version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version < 1 or version > SHARE_MULTI_VERSION:
        raise ValueError(
            f"지원하지 않는 공유 파일 버전입니다: {payload.get('version')}")
    entries = payload_entries(payload)
    if not entries:
        raise ValueError("공유 파일에 일정이 없습니다.")
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("공유 파일 형식이 올바르지 않습니다.")
        event = entry.get("event")
        if not isinstance(event, dict) \
                or _parse_date(event.get("date")) is None:
            raise ValueError("공유 파일에 일정 날짜가 없습니다.")
        if not isinstance(entry.get("attachments") or [], list) \
                or not isinstance(entry.get("alarms") or [], list):
            raise ValueError("공유 파일 형식이 올바르지 않습니다.")
    # 호출 쪽이 버전과 무관하게 쓸 수 있게 정규화한다.
    payload["events"] = entries
    first = entries[0]
    payload.setdefault("event", first.get("event") or {})
    payload.setdefault("alarms", first.get("alarms") or [])
    payload.setdefault("attachments", first.get("attachments") or [])
    return payload


_PAYLOAD_SCRIPT_RE = re.compile(
    r'<script[^>]*id="calendarmemo-share"[^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL)


def parse_share_payload(data) -> dict:
    """공유 HTML 또는 가져오기 파일(.cmemo/JSON)에서 일정 데이터를 읽는다.

    형식이 맞지 않으면 ValueError를 던진다.
    """
    if isinstance(data, (bytes, bytearray)):
        text = bytes(data).decode("utf-8-sig", errors="replace")
    else:
        text = str(data or "")
    text = text.strip()
    if not text:
        raise ValueError("빈 파일입니다.")
    # 1) 가져오기용 JSON 파일 그대로
    try:
        return _validate_payload(json.loads(text))
    except (ValueError, TypeError):
        pass
    # 2) 공유 HTML 안에 심어 둔 JSON
    match = _PAYLOAD_SCRIPT_RE.search(text)
    if match:
        try:
            return _validate_payload(json.loads(match.group(1).strip()))
        except (ValueError, TypeError) as exc:
            raise ValueError(
                f"공유 HTML 안의 일정 데이터를 읽지 못했습니다: {exc}"
            ) from exc
    raise ValueError(
        "CalendarMemo 공유 파일이 아닙니다. "
        "공유 HTML 또는 가져오기 파일(.cmemo)을 선택하세요.")


def _attachment_html(entry: dict) -> tuple[str, bool]:
    """첨부 목록 HTML과 큰 파일 존재 여부를 반환한다."""
    parts: list[str] = []
    has_large = False
    for item in entry.get("attachments") or []:
        filename = item["filename"]
        data_uri = f"data:{item['mime']};base64,{item['data_base64']}"
        safe_name = html.escape(filename)
        download_attr = html.escape(filename, quote=True)
        size_label = _fmt_size(item["size"])
        if item["size"] > LARGE_ATTACHMENT_BYTES:
            has_large = True
        if item["is_image"]:
            parts.append(
                f'<figure><img src="{data_uri}" '
                f'alt="{download_attr}">'
                f"<figcaption>{safe_name} ({size_label})</figcaption>"
                f'<a class="download" href="{data_uri}" '
                f'download="{download_attr}">⬇ {safe_name} 다운로드</a>'
                f"</figure>")
        else:
            parts.append(
                f'<div class="file-row">'
                f'<span class="name">📎 {safe_name} '
                f'<span class="size">({size_label})</span></span>'
                f'<a class="download" href="{data_uri}" '
                f'download="{download_attr}">⬇ 다운로드</a></div>')
    if not parts:
        return "", False
    note = ""
    if has_large:
        note = ('<p class="attach-note">큰 첨부파일이 있습니다. '
                '브라우저에서 다운로드가 느리거나 실패할 수 있으니, '
                '안 되면 파일을 컴퓨터로 옮겨 열어 보세요.</p>')
    return ('<section class="attachments"><h2>첨부파일</h2>'
            "<p>파일마다 다운로드 버튼을 누르면 원래 파일명 그대로 "
            "저장됩니다.</p>"
            + "".join(parts) + note + "</section>"), has_large


def _event_card_html(entry: dict, index: int, multi: bool) -> str:
    """일정 하나의 카드 HTML. multi면 '이 일정만 반영' 버튼 포함."""
    fields = _event_fields(entry.get("event") or {})
    title = fields["title"] or "(제목 없음)"
    accent = fields["color"] if _COLOR_RE.match(fields["color"]) \
        else "#4f46e5"

    rows: list[str] = []
    if fields["date"] is not None:
        rows.append(
            f"<dt>날짜</dt><dd>"
            f"{html.escape(_fmt_date_ko(fields['date']))}</dd>")
    rows.append(f"<dt>시간</dt><dd>{html.escape(_time_label(fields))}</dd>")
    repeat = _repeat_label(fields["repeat_rule"])
    if repeat:
        rows.append(f"<dt>반복</dt><dd>{html.escape(repeat)}</dd>")
    if fields["location"].strip():
        rows.append(
            f"<dt>장소</dt><dd>{_linkify_html(fields['location'].strip())}</dd>")
    alarm_labels = []
    for alarm in entry.get("alarms") or []:
        if not alarm.get("enabled"):
            continue
        if alarm.get("offset_minutes") is not None:
            offset = alarm["offset_minutes"]
            alarm_labels.append(
                "시작 정시" if offset == 0 else f"시작 {offset}분 전")
        else:
            alarm_labels.append(str(alarm.get("alarm_time") or ""))
    if alarm_labels:
        rows.append(
            f"<dt>알람</dt><dd>{html.escape(', '.join(alarm_labels))}</dd>")

    chip = ""
    if fields["category"].strip():
        chip = (f'<span class="chip">'
                f'{html.escape(fields["category"].strip())}</span>')

    memo_html = ""
    if fields["memo"].strip():
        memo_html = (f'<section class="memo"><h2>메모</h2>'
                     f"<div>{_linkify_html(fields['memo'].strip())}</div>"
                     f"</section>")

    attachments_html, _large = _attachment_html(entry)

    apply_html = ""
    if multi:
        apply_html = (
            '<div class="event-apply app-import-action">'
            f'<button class="secondary cmemo-one" type="button" '
            f'data-index="{index}">📅 이 일정만 캘린더에 반영</button>'
            "</div>")

    return f"""<main class="card">
<div class="accent" style="background:{accent}"></div>
<div class="body">
{chip}
<h1>{_linkify_html(title)}</h1>
<dl>
{chr(10).join(rows)}
</dl>
{memo_html}
{attachments_html}
{apply_html}
</div>
</main>"""


def _share_document(payload: dict, warnings: list[str],
                    doc_title: str, import_name: str) -> str:
    """공유 HTML 문서 전체를 만든다(단일·여러 일정 공용).

    받는 사람은 보기만 할 수도 있고, '캘린더에 반영'으로
    CalendarMemo 앱에 추가하거나 ICS로 휴대폰 캘린더에 넣을 수 있다.
    """
    entries = payload_entries(payload)
    multi = len(entries) > 1

    cards = "\n".join(
        _event_card_html(entry, i, multi)
        for i, entry in enumerate(entries))

    summary_html = ""
    if multi:
        items = []
        for entry in entries:
            fields = _event_fields(entry.get("event") or {})
            when = (_fmt_date_ko(fields["date"])
                    if fields["date"] is not None else "")
            items.append(
                f"<li>{html.escape(fields['title'] or '(제목 없음)')} "
                f"— {html.escape(when)} "
                f"{html.escape(_time_label(fields))}</li>")
        summary_html = (
            f'<main class="card"><div class="body">'
            f"<h1>{html.escape(doc_title)}</h1>"
            f"<p>일정 목록 ({len(entries)}개) — 아래에서 전체 반영, "
            f"개별 반영, 보기만 하기를 고를 수 있어요.</p>"
            f'<ul class="summary-list">{"".join(items)}</ul>'
            f"</div></main>\n")

    warnings_html = ""
    if warnings:
        items = "".join(f"<li>{html.escape(w)}</li>" for w in warnings)
        warnings_html = (f'<main class="card"><div class="body">'
                         f'<section class="warnings">'
                         f"일부 첨부파일을 포함하지 못했습니다."
                         f"<ul>{items}</ul></section>"
                         f"</div></main>")

    # 앱 가져오기용 데이터. </script> 등으로 깨지지 않게 <, >, &를
    # JSON 유니코드 이스케이프로 바꿔 심는다.
    payload_json = (json.dumps(payload, ensure_ascii=False)
                    .replace("<", "\\u003c")
                    .replace(">", "\\u003e")
                    .replace("&", "\\u0026"))
    # 앱이 없는 사람용 ICS(휴대폰 캘린더 추가)
    ics_text = events_to_ics(
        [entry.get("event") or {} for entry in entries])
    # 제목에 <script>가 있어도 페이지가 깨지지 않게 이스케이프
    ics_json = (json.dumps(ics_text, ensure_ascii=False)
                .replace("<", "\\u003c").replace(">", "\\u003e")
                .replace("&", "\\u0026"))
    safe_import = "".join(
        c for c in import_name if c not in '\\/:*?"<>|').strip() or "일정"
    apply_label = "📅 캘린더에 모두 반영" if multi else "📅 캘린더에 반영"

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(doc_title)}</title>
<style>
{_HTML_CSS}
</style>
</head>
<body>
{summary_html}{cards}
<main class="card"><div class="body">
<section class="app-import" id="app-import">
<h2>📅 CalendarMemo 앱에 추가하기</h2>
<p>이 페이지는 <b>보기만 해도 됩니다.</b> 내 캘린더에 넣고 싶을
때만 아래 버튼을 누르세요. 반영 파일을 받은 뒤 열면 CalendarMemo가
가져오기를 시작합니다. 앱이 이미 실행 중이어도 됩니다.
파일을 앱 창에 <b>드래그&드롭</b>하거나 앱에서
<b>옵션 → 공유 파일 가져오기</b>로 열어도 됩니다.</p>
<div class="actions">
<button class="download" id="cmemo-download" type="button">
{apply_label}</button>
<button class="secondary" id="view-only" type="button">
👀 보기만 하기</button>
<button class="secondary" id="ics-download" type="button">
📱 휴대폰 캘린더용 ICS 받기</button>
</div>
<p>CalendarMemo 앱이 없어도 위 일정과 첨부파일은 이 페이지에서
그대로 보고 내려받을 수 있고, ICS 파일로 휴대폰 캘린더에
추가할 수 있습니다.</p>
</section>
<div class="view-only-note" id="view-only-note">
보기 전용으로 열람 중입니다. 캘린더에는 아무것도 반영되지
않았습니다. 반영하려면 페이지를 새로고침해
"캘린더에 반영" 버튼을 누르세요.
</div>
</div></main>
{warnings_html}
<footer>달력 메모(CalendarMemo)에서 공유한 일정입니다.</footer>
<script type="application/json" id="calendarmemo-share">
{payload_json}
</script>
<script>
var ICS_TEXT = {ics_json};
function downloadBlob(blob, filename) {{
  var a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(function () {{ URL.revokeObjectURL(a.href); }}, 4000);
}}
function sharePayload() {{
  return JSON.parse(
    document.getElementById("calendarmemo-share").textContent);
}}
function downloadCmemo(payload, filename) {{
  downloadBlob(new Blob([JSON.stringify(payload, null, 2)],
    {{type: "application/json"}}), filename);
}}
document.getElementById("cmemo-download").addEventListener("click",
  function () {{
    downloadCmemo(sharePayload(),
      {json.dumps(safe_import + ".cmemo", ensure_ascii=False)});
  }});
document.querySelectorAll(".cmemo-one").forEach(function (btn) {{
  btn.addEventListener("click", function () {{
    var entry = sharePayload().events[Number(btn.dataset.index)];
    var single = {{format: "calendarmemo-share", version: 1,
      event: entry.event, alarms: entry.alarms,
      attachments: entry.attachments}};
    var name = (entry.event.title || "일정")
      .replace(/[\\\\/:*?"<>|]/g, "").trim() || "일정";
    downloadCmemo(single, name + ".cmemo");
  }});
}});
document.getElementById("ics-download").addEventListener("click",
  function () {{
    downloadBlob(new Blob([ICS_TEXT],
      {{type: "text/calendar;charset=utf-8"}}),
      {json.dumps(safe_import + ".ics", ensure_ascii=False)});
  }});
document.getElementById("view-only").addEventListener("click",
  function () {{
    document.getElementById("app-import").style.display = "none";
    document.querySelectorAll(".app-import-action").forEach(
      function (el) {{ el.style.display = "none"; }});
    document.getElementById("view-only-note").style.display = "block";
  }});
</script>
</body>
</html>
"""


def build_share_html(event: dict, attachments: list[dict],
                     alarms: list | None = None,
                     ) -> tuple[str, list[str]]:
    """자체 완결 HTML 한 파일과 경고 목록을 반환한다.

    첨부 이미지는 미리보기와 다운로드 버튼을 따로 보여주고, 일반 파일은
    원래 파일명·확장자 그대로 개별 다운로드할 수 있게 한다.
    일정 데이터(JSON, 첨부 base64 포함)도 파일 안에 심어 두어,
    받는 사람이 보기만 하거나 CalendarMemo 앱에 그대로 추가하거나
    ICS로 휴대폰 캘린더에 넣을 수 있다.
    """
    fields = _event_fields(event)
    payload, warnings = build_share_payload(event, attachments, alarms)
    title = fields["title"] or "(제목 없음)"
    return _share_document(payload, warnings, title, title), warnings


def build_multi_share_html(items: list[dict],
                           title: str | None = None,
                           ) -> tuple[str, list[str]]:
    """여러 일정을 한 파일로 공유하는 HTML과 경고 목록을 반환한다.

    items: [{"event": dict, "attachments": [...], "alarms": [...]}, ...]
    공유 페이지에 일정 목록이 보이고, 전체 반영/개별 반영/보기만
    하기/ICS 다운로드를 고를 수 있다.
    """
    payload, warnings = build_multi_share_payload(items)
    count = len(payload["events"])
    doc_title = title or f"일정 {count}개 공유"
    return _share_document(payload, warnings, doc_title, doc_title), warnings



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
