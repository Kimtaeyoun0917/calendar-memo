"""데이터 계층: SQLite 저장소와 알람 판정 로직.

UI(PyQt6)에 의존하지 않으므로 단독으로 테스트할 수 있다.

데이터 위치
-----------
- Windows: %APPDATA%\\CalendarMemo\\
- 그 외:   ~/.local/share/CalendarMemo/
- 환경 변수 CALENDAR_MEMO_HOME 이 있으면 그 폴더를 쓴다(테스트용).

폴더 안에 calendar.db(SQLite)와 attachments/(첨부파일 복사본)가 생긴다.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Optional

APP_NAME = "CalendarMemo"

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}


def default_data_dir() -> Path:
    override = os.environ.get("CALENDAR_MEMO_HOME")
    if override:
        return Path(override)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / APP_NAME
    return Path.home() / ".local" / "share" / APP_NAME


# ---------------------------------------------------------------------------
# 모델
# ---------------------------------------------------------------------------

@dataclass
class Event:
    id: Optional[int]
    title: str
    date: date
    start_time: Optional[time] = None
    end_time: Optional[time] = None
    all_day: bool = False
    memo: str = ""
    color: str = ""                       # 달력 라벨 색상 (예: "#fde68a")
    repeat_type: str = "none"             # none | weekly | monthly | yearly (구버전)
    repeat_until: Optional[date] = None   # 반복 종료일 (없으면 무기한)
    deleted_at: Optional[datetime] = None  # 휴지통에 들어간 시각
    category: str = ""                    # 업무/가족/개인/운동 등
    location: str = ""                    # 장소
    # 복잡한 반복 규칙 (있으면 repeat_type보다 우선). 형식:
    # {"freq": "daily|weekdays|weekly|monthly|yearly", "interval": int,
    #  "weekdays": [0..6] (월=0), "monthly_mode": "date|nth",
    #  "nth": 1..5 또는 -1(마지막), "weekday": 0..6,
    #  "end_type": "never|until|count", "until": "YYYY-MM-DD"|None,
    #  "count": int|None}
    repeat_rule: Optional[dict] = None
    # '이 일정만 삭제'로 건너뛴 회차 날짜들 ("YYYY-MM-DD" 목록)
    excluded_dates: Optional[list[str]] = None


# 기본 분류 (이름, 기본 색상). 사용자가 이름·색을 바꾸거나
# 새 분류를 추가·삭제할 수 있다. 분류 목록은 DB(categories)에
# 저장되므로 앱을 다시 켜도 유지되고 백업에도 함께 들어간다.
DEFAULT_CATEGORIES = [
    ("업무", "#bfdbfe"),
    ("회의", "#fde68a"),
    ("의회일정", "#ddd6fe"),
    ("개인", "#bbf7d0"),
    ("기념일", "#fbcfe8"),
    ("기타", "#e5e7eb"),
]

# 목록에 없는 분류 이름(옛 일정에만 쓰이던 값 등)에 자동으로 줄 색 후보
CATEGORY_FALLBACK_COLORS = [
    "#fed7aa", "#bfdbfe", "#bbf7d0", "#fde68a", "#fbcfe8",
    "#ddd6fe", "#fecaca", "#e5e7eb", "#c7d2fe", "#99f6e4",
]


@dataclass
class Category:
    """일정 분류 (예: 업무, 회의, 의회일정, 개인)와 그 색상."""
    id: Optional[int]
    name: str
    color: str = ""
    sort_order: int = 0


@dataclass
class Attachment:
    id: Optional[int]
    event_id: int
    filename: str          # 원래 파일 이름 (표시용)
    stored_name: str       # attachments 폴더 안의 실제 파일 이름
    is_image: bool = False


@dataclass
class Alarm:
    id: Optional[int]
    event_id: int
    alarm_time: time
    # 'once'   : start_date 하루만
    # 'daily'  : start_date 부터 매일 (end_date 가 있으면 그날까지)
    # 'period' : start_date ~ end_date 기간 동안 매일
    repeat_type: str = "once"
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    enabled: bool = True
    created_at: Optional[datetime] = None
    # None이면 alarm_time 절대 시각 알람. 숫자면 일정 시작 N분 전 알람
    # (0=정시). 오프셋 알람은 일정 발생일마다 울린다.
    offset_minutes: Optional[int] = None


# ---------------------------------------------------------------------------
# 알람 판정 로직 (순수 함수 — 테스트 대상)
# ---------------------------------------------------------------------------

def alarm_due_on(alarm: Alarm, day: date) -> bool:
    """이 알람이 해당 날짜에 울려야 하는가."""
    if not alarm.enabled or alarm.start_date is None:
        return False
    if alarm.repeat_type == "once":
        return day == alarm.start_date
    if alarm.repeat_type == "daily":
        if day < alarm.start_date:
            return False
        return alarm.end_date is None or day <= alarm.end_date
    if alarm.repeat_type == "period":
        if alarm.end_date is None:
            return day >= alarm.start_date
        return alarm.start_date <= day <= alarm.end_date
    return False


@dataclass
class AlarmFire:
    """한 번의 알람 발생(occurrence)에 대한 기록."""
    alarm_id: int
    occurrence_date: date
    fired_at: Optional[datetime] = None
    snooze_until: Optional[datetime] = None
    acknowledged: bool = False


def due_occurrence(
    alarm: Alarm,
    now: datetime,
    fires: list[AlarmFire],
) -> Optional[date]:
    """지금 울려야 하면 그 occurrence 날짜를, 아니면 None 을 반환한다.

    규칙
    ----
    - 스누즈: snooze_until 이 지났고 아직 확인(acknowledged)하지 않았으면
      다시 울린다. (날짜가 바뀌어도 스누즈는 유효하다.)
    - 정규 발생: 오늘 울릴 날이고, 알람 시각이 지났고, 오늘 occurrence
      기록이 아직 없으면 울린다.
    - 알람을 만든 시각보다 이른 occurrence 는 울리지 않는다.
      (예: 오늘 15시에 만든 '매일 09시' 알람이 만들자마자 울리는 것 방지)
    - 이미 울린 occurrence 는 다시 울리지 않는다(중복 방지).
    """
    if not alarm.enabled or alarm.alarm_time is None:
        return None

    by_date = {f.occurrence_date: f for f in fires if f.alarm_id == alarm.id}

    # 1) 스누즈 재알림
    for fire in by_date.values():
        if (
            fire.snooze_until is not None
            and fire.snooze_until <= now
            and not fire.acknowledged
        ):
            return fire.occurrence_date

    # 2) 오늘의 정규 발생
    today = now.date()
    if not alarm_due_on(alarm, today):
        return None
    occurrence_dt = datetime.combine(today, alarm.alarm_time)
    if occurrence_dt > now:
        return None
    if alarm.created_at is not None and occurrence_dt < alarm.created_at:
        return None
    if today in by_date:
        return None  # 이미 울렸거나 스누즈 대기 중
    return today


# ---------------------------------------------------------------------------
# 반복 일정 판정 (순수 함수 — 테스트 대상)
# ---------------------------------------------------------------------------

def _rule_matches(rule: dict, start: date, day: date) -> bool:
    """종료 조건을 빼고, 반복 패턴 자체가 day와 맞는가."""
    freq = rule.get("freq", "daily")
    interval = max(1, int(rule.get("interval") or 1))
    if freq == "daily":
        return (day - start).days % interval == 0
    if freq == "weekdays":
        if day.weekday() >= 5:
            return False
        # interval은 주 단위 (격주 평일 등)
        start_monday = start - timedelta(days=start.weekday())
        day_monday = day - timedelta(days=day.weekday())
        return ((day_monday - start_monday).days // 7) % interval == 0
    if freq == "weekly":
        weekdays = rule.get("weekdays") or [start.weekday()]
        if day.weekday() not in weekdays:
            return False
        start_monday = start - timedelta(days=start.weekday())
        day_monday = day - timedelta(days=day.weekday())
        return ((day_monday - start_monday).days // 7) % interval == 0
    if freq == "monthly":
        month_diff = (day.year - start.year) * 12 + (day.month - start.month)
        if month_diff % interval != 0:
            return False
        if rule.get("monthly_mode") == "nth":
            weekday = int(rule.get("weekday", start.weekday()))
            nth = int(rule.get("nth", 1))
            if day.weekday() != weekday:
                return False
            if nth == -1:
                # 그 달의 마지막 해당 요일인가
                return (day + timedelta(days=7)).month != day.month
            return (day.day - 1) // 7 + 1 == nth
        # 날짜 기준: 31일 일정은 31일이 없는 달에는 발생하지 않는다.
        return day.day == start.day
    if freq == "yearly":
        if (day.year - start.year) % interval != 0:
            return False
        return (day.month, day.day) == (start.month, start.day)
    return day == start


def rule_occurs_on(rule: dict, start: date, day: date) -> bool:
    """복잡한 반복 규칙으로 day에 발생하는가 (종료 조건 포함).

    손상된 규칙(잘못된 타입·날짜 등)은 예외 대신 발생하지 않는 것으로
    본다. 한 건의 깨진 데이터가 15초마다 도는 알람 검사를 죽이면 안 된다.
    """
    if not isinstance(rule, dict) or not isinstance(start, date):
        return False
    try:
        return _rule_occurs_on(rule, start, day)
    except (TypeError, ValueError, OverflowError):
        return False


def _rule_occurs_on(rule: dict, start: date, day: date) -> bool:
    if day < start:
        return False
    end_type = rule.get("end_type", "never")
    if end_type == "until" and rule.get("until"):
        if day > date.fromisoformat(rule["until"]):
            return False
    if not _rule_matches(rule, start, day):
        return False
    if end_type == "count" and rule.get("count"):
        # 시작일부터 day까지 몇 번째 발생인지 센다.
        limit = int(rule["count"])
        seen = 0
        cursor = start
        # 무한 루프 방지 상한 (약 100년)
        for _ in range(366 * 100):
            if cursor > day:
                break
            if _rule_matches(rule, start, cursor):
                seen += 1
                if seen > limit:
                    return False
            cursor += timedelta(days=1)
        return seen <= limit
    return True


def occurs_on(event: Event, day: date) -> bool:
    """이 일정이 해당 날짜에 발생하는가 (반복 포함)."""
    if not isinstance(event.date, date) or day < event.date:
        return False
    excluded = getattr(event, "excluded_dates", None)
    if excluded:
        if day.isoformat() in excluded or day in excluded:
            return False
    if event.repeat_rule:
        return rule_occurs_on(event.repeat_rule, event.date, day)
    if event.repeat_until is not None and day > event.repeat_until:
        return False
    if event.repeat_type == "weekly":
        return day.weekday() == event.date.weekday()
    if event.repeat_type == "monthly":
        # 31일 일정은 31일이 없는 달에는 발생하지 않는다.
        return day.day == event.date.day
    if event.repeat_type == "yearly":
        return (day.month, day.day) == (event.date.month, event.date.day)
    return day == event.date


def is_repeating(event: Event) -> bool:
    return bool(event.repeat_rule) or event.repeat_type != "none"


def next_occurrence(event: Event, from_day: date) -> Optional[date]:
    """from_day 이후 첫 발생일. 없으면 None (최대 약 5년 탐색)."""
    day = max(from_day, event.date)
    for _ in range(366 * 5):
        if event.repeat_until is not None and day > event.repeat_until:
            return None
        if occurs_on(event, day):
            return day
        day += timedelta(days=1)
    return None


def count_rule_occurrences(rule: dict, start: date, until: date) -> int:
    """start부터 until까지 반복 규칙과 맞는 날짜 수 (종료 조건은 세지 않음).

    '이 일정 이후 모두 삭제'에서 횟수(count) 종료 규칙의 새 횟수를
    구할 때 쓴다.
    """
    if not isinstance(rule, dict) or not isinstance(start, date) \
            or not isinstance(until, date) or until < start:
        return 0
    count = 0
    day = start
    for _ in range(366 * 100):
        if day > until:
            break
        if _rule_matches(rule, start, day):
            count += 1
        day += timedelta(days=1)
    return count


def _parse_excluded_list(raw) -> Optional[list[str]]:
    """excluded_dates 저장값(JSON 목록 또는 목록)을 날짜 문자열 목록으로."""
    if not raw:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None
    if not isinstance(raw, (list, tuple, set)):
        return None
    dates = []
    for item in raw:
        parsed = _parse_date(item)
        if parsed is not None:
            dates.append(parsed.isoformat())
    return sorted(set(dates)) or None


# ---------------------------------------------------------------------------
# 저장소
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    date       TEXT NOT NULL,             -- YYYY-MM-DD
    start_time TEXT,                      -- HH:MM
    end_time   TEXT,                      -- HH:MM
    all_day    INTEGER NOT NULL DEFAULT 0,
    memo       TEXT NOT NULL DEFAULT '',
    color      TEXT NOT NULL DEFAULT '',
    repeat_type  TEXT NOT NULL DEFAULT 'none',
    repeat_until TEXT,
    deleted_at   TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_date ON events(date);

CREATE TABLE IF NOT EXISTS attachments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    filename    TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    is_image    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alarms (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    alarm_time  TEXT NOT NULL,            -- HH:MM
    repeat_type TEXT NOT NULL DEFAULT 'once',
    start_date  TEXT,                     -- YYYY-MM-DD
    end_date    TEXT,                     -- YYYY-MM-DD
    enabled     INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alarm_fires (
    alarm_id        INTEGER NOT NULL REFERENCES alarms(id) ON DELETE CASCADE,
    occurrence_date TEXT NOT NULL,        -- YYYY-MM-DD
    fired_at        TEXT,
    snooze_until    TEXT,
    acknowledged    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (alarm_id, occurrence_date)
);

CREATE TABLE IF NOT EXISTS categories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    color      TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""


def _fmt_date(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


def _parse_date(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    try:
        return date.fromisoformat(str(s))
    except (TypeError, ValueError):
        return None


def _fmt_time(t: Optional[time]) -> Optional[str]:
    return t.strftime("%H:%M") if t else None


def _parse_time(s: Optional[str]) -> Optional[time]:
    if not s:
        return None
    try:
        hh, mm = str(s).split(":")[:2]
        return time(int(hh), int(mm))
    except (TypeError, ValueError):
        return None


def _fmt_dt(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") if dt else None


def _parse_dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s))
    except (TypeError, ValueError):
        return None


def _connect_db(db_path: Path) -> sqlite3.Connection:
    """동기화 폴더 잠금 같은 일시적 충돌을 잠시 기다리는 연결."""
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


class Store:
    """SQLite 기반 저장소. data_dir 을 주면 그 폴더를 쓴다."""

    def __init__(self, data_dir: Optional[Path] = None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self.attachments_dir = self.data_dir / "attachments"
        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "calendar.db"
        self.conn = _connect_db(self.db_path)
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """옛 버전 DB에 새 열을 추가한다."""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(events)")}
        additions = {
            "color": "TEXT NOT NULL DEFAULT ''",
            "repeat_type": "TEXT NOT NULL DEFAULT 'none'",
            "repeat_until": "TEXT",
            "deleted_at": "TEXT",
            "category": "TEXT NOT NULL DEFAULT ''",
            "location": "TEXT NOT NULL DEFAULT ''",
            "repeat_rule": "TEXT",
            "excluded_dates": "TEXT",
        }
        for name, decl in additions.items():
            if name not in cols:
                self.conn.execute(
                    f"ALTER TABLE events ADD COLUMN {name} {decl}")
        alarm_cols = {r[1] for r in self.conn.execute(
            "PRAGMA table_info(alarms)")}
        if "offset_minutes" not in alarm_cols:
            self.conn.execute(
                "ALTER TABLE alarms ADD COLUMN offset_minutes INTEGER")
        self._migrate_categories()

    def _migrate_categories(self) -> None:
        """기본 분류를 채우고, 옛 일정에 쓰이던 분류 이름을 목록에 넣는다.

        categories 표가 처음 생길 때 한 번만 기본 분류를 넣는다
        (사용자가 전부 지운 경우 다시 채우지 않도록 app_meta로 표시).
        """
        row = self.conn.execute(
            "SELECT value FROM app_meta"
            " WHERE key='categories_seeded'").fetchone()
        if row is None:
            now = _fmt_dt(datetime.now())
            for i, (name, color) in enumerate(DEFAULT_CATEGORIES):
                self.conn.execute(
                    "INSERT OR IGNORE INTO categories"
                    "(name, color, sort_order, created_at)"
                    " VALUES (?,?,?,?)", (name, color, i, now))
            self.conn.execute(
                "INSERT OR REPLACE INTO app_meta(key, value)"
                " VALUES ('categories_seeded', '1')")
        names = [r["name"] for r in self.conn.execute(
            "SELECT name FROM categories ORDER BY sort_order, id")]
        known = set(names)
        rows = self.conn.execute(
            "SELECT DISTINCT category FROM events"
            " WHERE category IS NOT NULL AND TRIM(category) != ''"
        ).fetchall()
        now = _fmt_dt(datetime.now())
        for r in rows:
            name = str(r["category"]).strip()
            if name and name not in known:
                color = CATEGORY_FALLBACK_COLORS[
                    len(names) % len(CATEGORY_FALLBACK_COLORS)]
                self.conn.execute(
                    "INSERT OR IGNORE INTO categories"
                    "(name, color, sort_order, created_at)"
                    " VALUES (?,?,?,?)", (name, color, len(names), now))
                names.append(name)
                known.add(name)

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def reopen(self) -> None:
        """DB 파일을 교체한 뒤(백업 복원) 다시 연결한다."""
        self.close()
        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        self.conn = _connect_db(self.db_path)
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    # -- 일정 ---------------------------------------------------------------

    @staticmethod
    def _rule_json(ev: Event) -> Optional[str]:
        if not ev.repeat_rule:
            return None
        return json.dumps(ev.repeat_rule, ensure_ascii=False)

    @staticmethod
    def _effective_repeat_until(ev: Event) -> Optional[date]:
        """SQL 후보 필터용 종료일 (규칙의 until도 반영)."""
        if ev.repeat_rule and ev.repeat_rule.get("end_type") == "until" \
                and ev.repeat_rule.get("until"):
            return date.fromisoformat(ev.repeat_rule["until"])
        return ev.repeat_until

    @staticmethod
    def _excluded_json(ev: Event) -> Optional[str]:
        dates = _parse_excluded_list(ev.excluded_dates)
        if not dates:
            return None
        return json.dumps(dates, ensure_ascii=False)

    def add_event(self, ev: Event) -> int:
        now = _fmt_dt(datetime.now())
        cur = self.conn.execute(
            "INSERT INTO events(title, date, start_time, end_time, all_day,"
            " memo, color, repeat_type, repeat_until, category, location,"
            " repeat_rule, excluded_dates, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ev.title, _fmt_date(ev.date), _fmt_time(ev.start_time),
             _fmt_time(ev.end_time), int(ev.all_day), ev.memo, ev.color,
             ev.repeat_type,
             _fmt_date(self._effective_repeat_until(ev)),
             ev.category, ev.location, self._rule_json(ev),
             self._excluded_json(ev), now, now),
        )
        self.conn.commit()
        ev.id = cur.lastrowid
        return ev.id

    def update_event(self, ev: Event) -> None:
        assert ev.id is not None
        self.conn.execute(
            "UPDATE events SET title=?, date=?, start_time=?, end_time=?,"
            " all_day=?, memo=?, color=?, repeat_type=?, repeat_until=?,"
            " category=?, location=?, repeat_rule=?, excluded_dates=?,"
            " updated_at=? WHERE id=?",
            (ev.title, _fmt_date(ev.date), _fmt_time(ev.start_time),
             _fmt_time(ev.end_time), int(ev.all_day), ev.memo, ev.color,
             ev.repeat_type,
             _fmt_date(self._effective_repeat_until(ev)),
             ev.category, ev.location, self._rule_json(ev),
             self._excluded_json(ev),
             _fmt_dt(datetime.now()), ev.id),
        )
        self.conn.commit()

    def delete_event(self, event_id: int) -> None:
        """일정을 휴지통으로 이동한다 (바로 지우지 않음).

        휴지통 항목은 자동 삭제되지 않고 영원히 보관되며,
        비우기는 사용자가 수동으로 할 때만 일어난다.
        """
        self.conn.execute(
            "UPDATE events SET deleted_at=? WHERE id=?",
            (_fmt_dt(datetime.now()), event_id))
        self.conn.commit()

    def _set_excluded_dates(self, event_id: int,
                            dates: Optional[list[str]]) -> None:
        dates = _parse_excluded_list(dates)
        self.conn.execute(
            "UPDATE events SET excluded_dates=?, updated_at=? WHERE id=?",
            (json.dumps(dates, ensure_ascii=False) if dates else None,
             _fmt_dt(datetime.now()), event_id))
        self.conn.commit()

    def delete_occurrence(self, event_id: int, occurrence: date,
                          scope: str = "one") -> None:
        """반복 일정의 회차 단위 삭제.

        scope:
          "one"       선택한 회차만 삭제(건너뛰기)
          "following" 선택한 회차부터 그 이후 반복을 끝낸다
          "all"       반복 전체를 휴지통으로 보낸다
        """
        event = self.get_event(event_id)
        if event is None or event.deleted_at is not None:
            return
        if not isinstance(occurrence, date):
            occurrence = _parse_date(occurrence)
        if occurrence is None:
            return
        if scope == "all" or not is_repeating(event):
            self.delete_event(event_id)
            return
        if scope == "one":
            dates = _parse_excluded_list(event.excluded_dates) or []
            iso = occurrence.isoformat()
            if iso not in dates:
                dates.append(iso)
            self._set_excluded_dates(event_id, dates)
            return
        if scope != "following":
            raise ValueError(f"알 수 없는 삭제 범위: {scope}")
        if occurrence <= event.date:
            # 첫 회차부터 지우면 남는 회차가 없다 -> 전체 삭제
            self.delete_event(event_id)
            return
        edge = occurrence - timedelta(days=1)
        if event.repeat_rule:
            rule = dict(event.repeat_rule)
            end_type = rule.get("end_type", "never")
            if end_type == "count":
                kept = count_rule_occurrences(rule, event.date, edge)
                if kept <= 0:
                    self.delete_event(event_id)
                    return
                rule["count"] = kept
            else:
                until = edge
                if end_type == "until" and rule.get("until"):
                    try:
                        existing = date.fromisoformat(str(rule["until"]))
                        if existing < until:
                            until = existing
                    except ValueError:
                        pass
                rule["end_type"] = "until"
                rule["until"] = until.isoformat()
                rule["count"] = None
            event.repeat_rule = rule
        else:
            if event.repeat_until is not None \
                    and event.repeat_until < edge:
                edge = event.repeat_until
            event.repeat_until = edge
        dates = [d for d in (_parse_excluded_list(event.excluded_dates) or [])
                 if d < occurrence.isoformat()]
        event.excluded_dates = dates or None
        self.update_event(event)

    def restore_event(self, event_id: int) -> None:
        """휴지통에서 일정을 복원한다."""
        self.conn.execute(
            "UPDATE events SET deleted_at=NULL WHERE id=?", (event_id,))
        self.conn.commit()

    def purge_event(self, event_id: int) -> None:
        """일정을 영구 삭제한다 (첨부파일 실물 포함)."""
        for att in self.list_attachments(event_id):
            self._remove_stored_file(att.stored_name)
        self.conn.execute("DELETE FROM events WHERE id=?", (event_id,))
        self.conn.commit()

    def empty_trash(self) -> int:
        """휴지통을 비운다 (수동 호출 전용). 지운 개수를 반환한다."""
        ids = [r["id"] for r in self.conn.execute(
            "SELECT id FROM events WHERE deleted_at IS NOT NULL")]
        for event_id in ids:
            self.purge_event(event_id)
        return len(ids)

    def list_trash(self) -> list[Event]:
        """휴지통 항목 (최근에 버린 순)."""
        rows = self.conn.execute(
            "SELECT * FROM events WHERE deleted_at IS NOT NULL"
            " ORDER BY deleted_at DESC, id DESC").fetchall()
        return [ev for r in rows if (ev := self._row_to_event(r)) is not None]

    def search_events(self, query: str,
                      include_trash: bool = False) -> list[Event]:
        """제목·메모에서 검색한다 (반복 일정은 원본 1건으로)."""
        query = query.strip()
        if not query:
            return []
        like = "%" + query.replace("\\", "\\\\").replace(
            "%", "\\%").replace("_", "\\_") + "%"
        sql = ("SELECT * FROM events WHERE (title LIKE ? ESCAPE '\\'"
               " OR memo LIKE ? ESCAPE '\\'"
               " OR location LIKE ? ESCAPE '\\'"
               " OR category LIKE ? ESCAPE '\\')")
        if not include_trash:
            sql += " AND deleted_at IS NULL"
        sql += " ORDER BY date DESC, id DESC"
        rows = self.conn.execute(sql, (like, like, like, like)).fetchall()
        return [ev for r in rows if (ev := self._row_to_event(r)) is not None]

    def list_all_events(self, include_trash: bool = False) -> list[Event]:
        """모든 일정 원본 (반복 확장 없이, ICS 내보내기용)."""
        sql = "SELECT * FROM events"
        if not include_trash:
            sql += " WHERE deleted_at IS NULL"
        sql += " ORDER BY date, id"
        rows = self.conn.execute(sql).fetchall()
        return [ev for r in rows if (ev := self._row_to_event(r)) is not None]

    def get_event(self, event_id: int) -> Optional[Event]:
        row = self.conn.execute(
            "SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        return self._row_to_event(row) if row else None

    def _candidates(self, first: date, last: date) -> list[Event]:
        """기간 안에 발생할 수 있는 일정 (휴지통 제외, 반복 포함)."""
        rows = self.conn.execute(
            "SELECT * FROM events WHERE deleted_at IS NULL AND date <= ?"
            " AND ((repeat_type = 'none' AND repeat_rule IS NULL)"
            "        AND date >= ?"
            "      OR (repeat_type != 'none' OR repeat_rule IS NOT NULL)"
            "         AND (repeat_until IS NULL OR repeat_until >= ?))",
            (_fmt_date(last), _fmt_date(first), _fmt_date(first))).fetchall()
        return [ev for r in rows if (ev := self._row_to_event(r)) is not None]

    @staticmethod
    def _sort_key(ev: Event):
        return (0 if ev.all_day else 1, ev.start_time is None,
                ev.start_time or time(0, 0), ev.id or 0)

    def events_on(self, day: date) -> list[Event]:
        """그날 발생하는 일정 (반복 일정의 발생일은 date가 그날로 바뀜)."""
        result = [replace(ev, date=day)
                  for ev in self._candidates(day, day)
                  if occurs_on(ev, day)]
        result.sort(key=self._sort_key)
        return result

    # -- 분류 ---------------------------------------------------------------

    @staticmethod
    def _row_to_category(row: sqlite3.Row) -> Category:
        return Category(
            id=row["id"], name=row["name"], color=row["color"] or "",
            sort_order=row["sort_order"] or 0)

    def list_categories(self) -> list[Category]:
        """분류 목록 (정해진 순서)."""
        rows = self.conn.execute(
            "SELECT * FROM categories ORDER BY sort_order, id").fetchall()
        return [self._row_to_category(r) for r in rows]

    def get_category(self, category_id: int) -> Optional[Category]:
        row = self.conn.execute(
            "SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
        return self._row_to_category(row) if row else None

    def get_category_by_name(self, name: str) -> Optional[Category]:
        row = self.conn.execute(
            "SELECT * FROM categories WHERE name=?",
            (str(name or "").strip(),)).fetchone()
        return self._row_to_category(row) if row else None

    def category_colors(self) -> dict[str, str]:
        """분류 이름 -> 색상 맵."""
        return {c.name: c.color for c in self.list_categories()}

    def add_category(self, name: str, color: str = "") -> int:
        """새 분류를 추가하고 id를 돌려준다. 이름이 비거나 겹치면 ValueError."""
        name = str(name or "").strip()
        if not name:
            raise ValueError("분류 이름을 입력하세요.")
        if self.get_category_by_name(name) is not None:
            raise ValueError(f"이미 있는 분류입니다: {name}")
        count = self.conn.execute(
            "SELECT COUNT(*) FROM categories").fetchone()[0]
        if not color:
            color = CATEGORY_FALLBACK_COLORS[
                count % len(CATEGORY_FALLBACK_COLORS)]
        cur = self.conn.execute(
            "INSERT INTO categories(name, color, sort_order, created_at)"
            " VALUES (?,?,?,?)",
            (name, color, count, _fmt_dt(datetime.now())))
        self.conn.commit()
        return cur.lastrowid

    def update_category(self, category_id: int,
                        name: Optional[str] = None,
                        color: Optional[str] = None) -> None:
        """분류 이름·색을 바꾼다. 이름을 바꾸면 그 분류를 쓰던 일정에도
        새 이름을 반영한다."""
        cat = self.get_category(category_id)
        if cat is None:
            return
        new_name = cat.name if name is None else str(name).strip()
        new_color = cat.color if color is None else str(color).strip()
        if not new_name:
            raise ValueError("분류 이름을 입력하세요.")
        if new_name != cat.name:
            other = self.get_category_by_name(new_name)
            if other is not None and other.id != category_id:
                raise ValueError(f"이미 있는 분류입니다: {new_name}")
            self.conn.execute(
                "UPDATE events SET category=? WHERE category=?",
                (new_name, cat.name))
        self.conn.execute(
            "UPDATE categories SET name=?, color=? WHERE id=?",
            (new_name, new_color, category_id))
        self.conn.commit()

    def set_category_color(self, category_id: int, color: str) -> None:
        self.conn.execute(
            "UPDATE categories SET color=? WHERE id=?",
            (str(color or "").strip(), category_id))
        self.conn.commit()

    def delete_category(self, category_id: int) -> None:
        """분류를 지운다. 이 분류를 쓰던 일정은 분류만 비우고
        일정·색은 그대로 둔다."""
        cat = self.get_category(category_id)
        if cat is None:
            return
        self.conn.execute(
            "UPDATE events SET category='' WHERE category=?", (cat.name,))
        self.conn.execute(
            "DELETE FROM categories WHERE id=?", (category_id,))
        self.conn.commit()

    # -- 백업 -----------------------------------------------------------------

    def backup_zip(self, dest: Path) -> Path:
        """DB와 첨부파일을 zip 하나로 내보낸다."""
        dest = Path(dest)
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "calendar.db"
            target = sqlite3.connect(str(snapshot))
            try:
                self.conn.backup(target)
            finally:
                target.close()
            with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(snapshot, "calendar.db")
                for path in sorted(self.attachments_dir.iterdir()):
                    if path.is_file():
                        zf.write(path, f"attachments/{path.name}")
        return dest

    def events_between(self, first: date, last: date) -> dict[date, list[Event]]:
        """달력 한 달 분량을 날짜별로 묶어 반환한다 (반복 확장 포함)."""
        result: dict[date, list[Event]] = {}
        for ev in self._candidates(first, last):
            day = max(first, ev.date)
            while day <= last:
                if occurs_on(ev, day):
                    result.setdefault(day, []).append(replace(ev, date=day))
                day += timedelta(days=1)
        for events in result.values():
            events.sort(key=self._sort_key)
        return result

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> Optional[Event]:
        keys = row.keys()
        rule = None
        if "repeat_rule" in keys and row["repeat_rule"]:
            try:
                parsed_rule = json.loads(row["repeat_rule"])
                rule = parsed_rule if isinstance(parsed_rule, dict) else None
            except (ValueError, TypeError):
                rule = None
        event_date = _parse_date(row["date"])
        if event_date is None:
            # 날짜가 깨진 행 하나가 달력/알람 전체를 죽이지 않게 건너뛴다.
            return None
        return Event(
            id=row["id"],
            title=row["title"] or "(제목 없음)",
            date=event_date,
            start_time=_parse_time(row["start_time"]),
            end_time=_parse_time(row["end_time"]),
            all_day=bool(row["all_day"]),
            memo=row["memo"],
            color=row["color"] or "",
            repeat_type=row["repeat_type"] or "none",
            repeat_until=_parse_date(row["repeat_until"]),
            deleted_at=_parse_dt(row["deleted_at"]),
            category=(row["category"] or "") if "category" in keys else "",
            location=(row["location"] or "") if "location" in keys else "",
            repeat_rule=rule,
            excluded_dates=_parse_excluded_list(
                row["excluded_dates"] if "excluded_dates" in keys else None),
        )

    # -- 첨부파일 -------------------------------------------------------------

    def add_attachment(self, event_id: int, source_path: Path,
                       display_name: Optional[str] = None) -> Attachment:
        """파일을 attachments 폴더로 복사해 보관하고 기록한다."""
        source_path = Path(source_path)
        filename = display_name or source_path.name
        ext = Path(filename).suffix.lower()
        stored_name = f"{uuid.uuid4().hex}{ext}"
        shutil.copyfile(source_path, self.attachments_dir / stored_name)
        is_image = ext in IMAGE_EXTENSIONS
        cur = self.conn.execute(
            "INSERT INTO attachments(event_id, filename, stored_name,"
            " is_image, created_at) VALUES (?,?,?,?,?)",
            (event_id, filename, stored_name, int(is_image),
             _fmt_dt(datetime.now())),
        )
        self.conn.commit()
        return Attachment(cur.lastrowid, event_id, filename, stored_name,
                          is_image)

    def list_attachments(self, event_id: int) -> list[Attachment]:
        rows = self.conn.execute(
            "SELECT * FROM attachments WHERE event_id=? ORDER BY id",
            (event_id,)).fetchall()
        return [
            Attachment(r["id"], r["event_id"], r["filename"],
                       r["stored_name"], bool(r["is_image"]))
            for r in rows
        ]

    def delete_attachment(self, attachment_id: int) -> None:
        row = self.conn.execute(
            "SELECT stored_name FROM attachments WHERE id=?",
            (attachment_id,)).fetchone()
        if row:
            self._remove_stored_file(row["stored_name"])
        self.conn.execute("DELETE FROM attachments WHERE id=?",
                          (attachment_id,))
        self.conn.commit()

    def attachment_path(self, att: Attachment) -> Path:
        return self.attachments_dir / att.stored_name

    def _remove_stored_file(self, stored_name: str) -> None:
        try:
            (self.attachments_dir / stored_name).unlink()
        except FileNotFoundError:
            pass

    # -- 알람 ---------------------------------------------------------------

    def set_alarm(self, alarm: Alarm) -> int:
        """일정당 알람 1개를 유지한다(있으면 교체, 없으면 추가).

        교체할 때는 기존 발생 기록을 지워 새 설정 기준으로 다시 판정한다.
        단, created_at 은 지금 시각으로 새로 찍어 과거 occurrence 가
        갑자기 울리지 않게 한다.
        """
        existing = self.get_alarm(alarm.event_id)
        now = datetime.now()
        if existing is not None:
            self.conn.execute(
                "UPDATE alarms SET alarm_time=?, repeat_type=?, start_date=?,"
                " end_date=?, enabled=?, created_at=? WHERE id=?",
                (_fmt_time(alarm.alarm_time), alarm.repeat_type,
                 _fmt_date(alarm.start_date), _fmt_date(alarm.end_date),
                 int(alarm.enabled), _fmt_dt(now), existing.id),
            )
            self.conn.execute("DELETE FROM alarm_fires WHERE alarm_id=?",
                              (existing.id,))
            self.conn.commit()
            alarm.id = existing.id
            alarm.created_at = now
            return existing.id
        cur = self.conn.execute(
            "INSERT INTO alarms(event_id, alarm_time, repeat_type, start_date,"
            " end_date, enabled, created_at) VALUES (?,?,?,?,?,?,?)",
            (alarm.event_id, _fmt_time(alarm.alarm_time), alarm.repeat_type,
             _fmt_date(alarm.start_date), _fmt_date(alarm.end_date),
             int(alarm.enabled), _fmt_dt(now)),
        )
        self.conn.commit()
        alarm.id = cur.lastrowid
        alarm.created_at = now
        return alarm.id

    def set_alarms(self, event_id: int, alarms: list[Alarm]) -> None:
        """일정의 알람 전체를 교체한다 (오프셋 알람 여러 개 포함).

        기존 발생 기록은 지워 새 설정 기준으로 다시 판정한다.
        created_at은 지금으로 찍어 과거 occurrence가 갑자기 울리지 않게 한다.
        """
        now = datetime.now()
        self.conn.execute("DELETE FROM alarms WHERE event_id=?", (event_id,))
        for alarm in alarms:
            cur = self.conn.execute(
                "INSERT INTO alarms(event_id, alarm_time, repeat_type,"
                " start_date, end_date, enabled, created_at, offset_minutes)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (event_id, _fmt_time(alarm.alarm_time), alarm.repeat_type,
                 _fmt_date(alarm.start_date), _fmt_date(alarm.end_date),
                 int(alarm.enabled), _fmt_dt(now), alarm.offset_minutes),
            )
            alarm.id = cur.lastrowid
            alarm.event_id = event_id
            alarm.created_at = now
        self.conn.commit()

    def get_alarms(self, event_id: int) -> list[Alarm]:
        rows = self.conn.execute(
            "SELECT * FROM alarms WHERE event_id=? ORDER BY id",
            (event_id,)).fetchall()
        return [al for r in rows if (al := self._row_to_alarm(r)) is not None]

    def get_alarm(self, event_id: int) -> Optional[Alarm]:
        row = self.conn.execute(
            "SELECT * FROM alarms WHERE event_id=? ORDER BY id LIMIT 1",
            (event_id,)).fetchone()
        return self._row_to_alarm(row) if row else None

    def delete_alarm(self, event_id: int) -> None:
        self.conn.execute("DELETE FROM alarms WHERE event_id=?", (event_id,))
        self.conn.commit()

    def list_alarms(self) -> list[Alarm]:
        rows = self.conn.execute(
            "SELECT alarms.* FROM alarms JOIN events"
            " ON events.id = alarms.event_id"
            " WHERE alarms.enabled=1 AND events.deleted_at IS NULL"
        ).fetchall()
        return [al for r in rows if (al := self._row_to_alarm(r)) is not None]

    @staticmethod
    def _row_to_alarm(row: sqlite3.Row) -> Optional[Alarm]:
        alarm_time = _parse_time(row["alarm_time"])
        if alarm_time is None:
            return None
        return Alarm(
            id=row["id"],
            event_id=row["event_id"],
            alarm_time=alarm_time,
            repeat_type=row["repeat_type"],
            start_date=_parse_date(row["start_date"]),
            end_date=_parse_date(row["end_date"]),
            enabled=bool(row["enabled"]),
            created_at=_parse_dt(row["created_at"]),
            offset_minutes=(row["offset_minutes"]
                            if "offset_minutes" in row.keys() else None),
        )

    # -- 알람 발생 기록 -------------------------------------------------------

    def list_fires(self, alarm_id: int) -> list[AlarmFire]:
        rows = self.conn.execute(
            "SELECT * FROM alarm_fires WHERE alarm_id=?",
            (alarm_id,)).fetchall()
        fires = []
        for r in rows:
            occurrence = _parse_date(r["occurrence_date"])
            if occurrence is None:
                continue
            fires.append(AlarmFire(
                alarm_id=r["alarm_id"],
                occurrence_date=occurrence,
                fired_at=_parse_dt(r["fired_at"]),
                snooze_until=_parse_dt(r["snooze_until"]),
                acknowledged=bool(r["acknowledged"]),
            ))
        return fires

    def record_fire(self, alarm_id: int, occurrence: date,
                    now: datetime) -> None:
        """알람이 울렸음을 기록한다. 스누즈 재알림이면 snooze 를 비운다."""
        self.conn.execute(
            "INSERT INTO alarm_fires(alarm_id, occurrence_date, fired_at)"
            " VALUES (?,?,?)"
            " ON CONFLICT(alarm_id, occurrence_date)"
            " DO UPDATE SET fired_at=excluded.fired_at, snooze_until=NULL",
            (alarm_id, _fmt_date(occurrence), _fmt_dt(now)),
        )
        self.conn.commit()

    def snooze(self, alarm_id: int, occurrence: date,
               minutes: int = 10) -> datetime:
        until = datetime.now() + timedelta(minutes=minutes)
        self.conn.execute(
            "INSERT INTO alarm_fires(alarm_id, occurrence_date, snooze_until)"
            " VALUES (?,?,?)"
            " ON CONFLICT(alarm_id, occurrence_date)"
            " DO UPDATE SET snooze_until=excluded.snooze_until,"
            " acknowledged=0",
            (alarm_id, _fmt_date(occurrence), _fmt_dt(until)),
        )
        self.conn.commit()
        return until

    def acknowledge(self, alarm_id: int, occurrence: date) -> None:
        self.conn.execute(
            "INSERT INTO alarm_fires(alarm_id, occurrence_date, acknowledged)"
            " VALUES (?,?,1)"
            " ON CONFLICT(alarm_id, occurrence_date)"
            " DO UPDATE SET acknowledged=1, snooze_until=NULL",
            (alarm_id, _fmt_date(occurrence)),
        )
        self.conn.commit()

    def _offset_due(self, alarm: Alarm, now: datetime) -> Optional[date]:
        """오프셋 알람(일정 시작 N분 전)이 지금 울려야 하면 발생일 반환."""
        event = self.get_event(alarm.event_id)
        if event is None or event.deleted_at is not None:
            return None
        fires = {f.occurrence_date: f
                 for f in self.list_fires(alarm.id)}
        # 스누즈 재알림 (날짜가 바뀌어도 유효)
        for fire in fires.values():
            if (fire.snooze_until is not None
                    and fire.snooze_until <= now
                    and not fire.acknowledged):
                return fire.occurrence_date
        start_t = event.start_time or time(9, 0)
        # 오프셋이 자정을 넘길 수 있어 오늘~모레 발생일까지 본다.
        for delta in range(0, 3):
            occ_day = now.date() + timedelta(days=delta)
            if not occurs_on(event, occ_day):
                continue
            if occ_day in fires:
                continue
            fire_dt = datetime.combine(occ_day, start_t) - timedelta(
                minutes=alarm.offset_minutes or 0)
            if fire_dt > now:
                continue
            # 오늘 울릴 것만 (어제 놓친 오프셋 알람을 뒤늦게 울리지 않음)
            if fire_dt.date() != now.date():
                continue
            # 알람을 만든 뒤의 발생만 (만들자마자 과거 오프셋이 울리는 것 방지)
            if alarm.created_at is not None and fire_dt < alarm.created_at:
                continue
            return occ_day
        return None

    def due_alarms(self, now: Optional[datetime] = None) -> list[tuple[Alarm, date]]:
        """지금 울려야 하는 (알람, occurrence 날짜) 목록."""
        now = now or datetime.now()
        result = []
        for alarm in self.list_alarms():
            try:
                if alarm.offset_minutes is not None:
                    occurrence = self._offset_due(alarm, now)
                else:
                    occurrence = due_occurrence(
                        alarm, now, self.list_fires(alarm.id))
            except (TypeError, ValueError, OverflowError):
                continue
            if occurrence is not None:
                result.append((alarm, occurrence))
        return result


def event_to_dict(ev: Event) -> dict:
    """공유 HTML·ICS 내보내기용 dict로 변환한다."""
    return {
        "id": ev.id,
        "title": ev.title,
        "date": ev.date.isoformat(),
        "start_time": _fmt_time(ev.start_time),
        "end_time": _fmt_time(ev.end_time),
        "all_day": ev.all_day,
        "memo": ev.memo,
        "location": ev.location,
        "category": ev.category,
        "color": ev.color,
        "repeat_rule": ev.repeat_rule,
        "repeat_type": ev.repeat_type,
        "repeat_until": _fmt_date(ev.repeat_until),
        "excluded_dates": list(ev.excluded_dates or []),
    }


def event_from_dict(data: dict) -> Event:
    """ICS 가져오기 등 dict에서 Event를 만든다."""
    day = data.get("date")
    if isinstance(day, str):
        day = date.fromisoformat(day)
    return Event(
        id=None,
        title=str(data.get("title") or "(제목 없음)"),
        date=day or date.today(),
        start_time=_parse_time(data.get("start_time"))
        if isinstance(data.get("start_time"), str)
        else data.get("start_time"),
        end_time=_parse_time(data.get("end_time"))
        if isinstance(data.get("end_time"), str)
        else data.get("end_time"),
        all_day=bool(data.get("all_day")),
        memo=str(data.get("memo") or ""),
        location=str(data.get("location") or ""),
        category=str(data.get("category") or ""),
        color=str(data.get("color") or ""),
        repeat_rule=data.get("repeat_rule")
        if isinstance(data.get("repeat_rule"), dict) else None,
        repeat_type=str(data.get("repeat_type") or "none")
        if str(data.get("repeat_type") or "none")
        in ("none", "weekly", "monthly", "yearly") else "none",
        repeat_until=_parse_date(data.get("repeat_until"))
        if isinstance(data.get("repeat_until"), str)
        else data.get("repeat_until"),
        excluded_dates=_parse_excluded_list(data.get("excluded_dates")),
    )
