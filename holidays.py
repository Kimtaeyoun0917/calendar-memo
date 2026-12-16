"""대한민국 공휴일 데이터와 정기 업데이트.

기본 동작
---------
- 2026~2027년 공휴일을 내장해 네트워크가 없어도 바로 표시한다.
- 앱 시작 시 캐시가 없거나 30일 이상 오래됐으면 올해와 내년 공휴일을
  백그라운드에서 받아 앱 데이터 폴더의 ``holidays_cache.json`` 에 저장한다.
- 한국 전용 Hyuilmoa JSON을 주 소스로 쓰고, 무료·키 불필요한
  Nager.Date API를 보조 소스로 함께 조회한다.
- 받아온 데이터와 내장 데이터는 합집합으로 병합한다. 따라서 소스에
  선거일이나 원래 공휴일 날짜가 빠져 있어도 내장 항목은 사라지지 않는다.
- 네트워크나 소스 오류가 나면 기존 캐시와 내장 데이터를 그대로 쓴다.

소스 확인 메모 (2026-12-16)
----------------------------
- Hyuilmoa: 원래 날짜와 대체공휴일을 구분해 제공하고 노동절·제헌절도
  포함한다. 현재 공개 범위는 2026~2028년이다.
- Nager.Date: 노동절·제헌절의 대체공휴일 날짜는 제공하지만, 주말과 겹친
  원래 날짜는 대체 날짜로 바꿔 제공하며 선거일·임시공휴일이 빠질 수 있다.
  그래서 단독 소스로 쓰지 않고 보조 소스로만 병합한다.
"""

from __future__ import annotations

import json
import os
import tempfile
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional

CACHE_FILENAME = "holidays_cache.json"
UPDATE_INTERVAL_DAYS = 30
REQUEST_TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 1_000_000

HYUILMOA_URL = "https://hyuilmoa.com/api/holidays/{year}.json"
NAGER_URL = "https://date.nager.at/api/v3/PublicHolidays/{year}/KR"

# 2026~2027년 내장 데이터. 대체공휴일 포함.
# 2026년부터 노동절(5월 1일)과 제헌절(7월 17일)이 공휴일로 지정된 것을
# 반영했다. 임시공휴일은 정부 지정에 따라 달라질 수 있으므로 포함하지
# 않았다(2026년 전국동시지방선거일만 포함).
BUILTIN_HOLIDAYS: dict[date, str] = {
    # ---- 2026년 ----
    date(2026, 1, 1): "신정",
    date(2026, 2, 16): "설날 연휴",
    date(2026, 2, 17): "설날",
    date(2026, 2, 18): "설날 연휴",
    date(2026, 3, 1): "삼일절",
    date(2026, 3, 2): "대체공휴일(삼일절)",
    date(2026, 5, 1): "노동절",
    date(2026, 5, 5): "어린이날",
    date(2026, 5, 24): "부처님오신날",
    date(2026, 5, 25): "대체공휴일(부처님오신날)",
    date(2026, 6, 3): "전국동시지방선거일",
    date(2026, 6, 6): "현충일",
    date(2026, 7, 17): "제헌절",
    date(2026, 8, 15): "광복절",
    date(2026, 8, 17): "대체공휴일(광복절)",
    date(2026, 9, 24): "추석 연휴",
    date(2026, 9, 25): "추석",
    date(2026, 9, 26): "추석 연휴",
    date(2026, 10, 3): "개천절",
    date(2026, 10, 5): "대체공휴일(개천절)",
    date(2026, 10, 9): "한글날",
    date(2026, 12, 25): "성탄절",
    # ---- 2027년 ----
    date(2027, 1, 1): "신정",
    date(2027, 2, 6): "설날 연휴",
    date(2027, 2, 7): "설날",
    date(2027, 2, 8): "설날 연휴",
    date(2027, 2, 9): "대체공휴일(설날)",
    date(2027, 3, 1): "삼일절",
    date(2027, 5, 1): "노동절",
    date(2027, 5, 3): "대체공휴일(노동절)",
    date(2027, 5, 5): "어린이날",
    date(2027, 5, 13): "부처님오신날",
    date(2027, 6, 6): "현충일",
    date(2027, 7, 17): "제헌절",
    date(2027, 7, 19): "대체공휴일(제헌절)",
    date(2027, 8, 15): "광복절",
    date(2027, 8, 16): "대체공휴일(광복절)",
    date(2027, 9, 14): "추석 연휴",
    date(2027, 9, 15): "추석",
    date(2027, 9, 16): "추석 연휴",
    date(2027, 10, 3): "개천절",
    date(2027, 10, 4): "대체공휴일(개천절)",
    date(2027, 10, 9): "한글날",
    date(2027, 10, 11): "대체공휴일(한글날)",
    date(2027, 12, 25): "성탄절",
    date(2027, 12, 27): "대체공휴일(성탄절)",
}

# 현재 화면에 적용 중인 공휴일. 캐시/업데이트 결과가 병합되어 교체된다.
HOLIDAYS: dict[date, str] = dict(BUILTIN_HOLIDAYS)

_NAME_ALIASES = {
    "새해": "신정",
    "3·1절": "삼일절",
    "부처님 오신 날": "부처님오신날",
    "크리스마스": "성탄절",
    "근로자의날": "노동절",
    "근로자의 날": "노동절",
}

# Nager.Date는 대체공휴일에도 원래 공휴일 이름을 그대로 붙인다.
# 고정 날짜 공휴일은 원래 날짜와 다르면 대체공휴일로 표시할 수 있다.
_FIXED_HOLIDAY_DATES = {
    "신정": (1, 1),
    "삼일절": (3, 1),
    "노동절": (5, 1),
    "어린이날": (5, 5),
    "현충일": (6, 6),
    "제헌절": (7, 17),
    "광복절": (8, 15),
    "개천절": (10, 3),
    "한글날": (10, 9),
    "성탄절": (12, 25),
}

JsonFetcher = Callable[[str], object]


@dataclass
class HolidayCache:
    """디스크에 저장된 온라인 공휴일 캐시."""

    holidays: dict[date, str]
    updated_at: Optional[datetime]
    years: list[int] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)


@dataclass
class HolidayUpdateResult:
    """공휴일 업데이트 시도 결과. 실패해도 예외 대신 이 객체를 반환한다."""

    success: bool
    holidays: dict[date, str] = field(default_factory=dict)
    updated_at: Optional[datetime] = None
    years: list[int] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def holiday_name(day: date) -> str | None:
    """해당 날짜가 공휴일이면 이름을, 아니면 None 을 반환한다."""
    return HOLIDAYS.get(day)


def merge_holidays(
    fetched: Mapping[date, str],
    builtin: Mapping[date, str] = BUILTIN_HOLIDAYS,
) -> dict[date, str]:
    """받아온 데이터와 내장 데이터를 합집합으로 병합한다.

    같은 날짜의 이름이 다르면 검수된 내장 이름을 우선한다. 온라인
    데이터에만 있는 임시공휴일·선거일·미래 연도 공휴일은 그대로 추가된다.
    """
    merged = dict(fetched)
    merged.update(builtin)
    return merged


def apply_fetched_holidays(fetched: Mapping[date, str]) -> dict[date, str]:
    """받아온/캐시된 공휴일을 현재 표시 데이터에 반영한다."""
    global HOLIDAYS
    HOLIDAYS = merge_holidays(fetched)
    return HOLIDAYS


def reset_holidays() -> dict[date, str]:
    """표시 데이터를 내장 공휴일만으로 되돌린다."""
    global HOLIDAYS
    HOLIDAYS = dict(BUILTIN_HOLIDAYS)
    return HOLIDAYS


def holiday_cache_path(data_dir: Path) -> Path:
    return Path(data_dir) / CACHE_FILENAME


def _normalize_name(name: object) -> str:
    text = str(name or "").strip()
    return _NAME_ALIASES.get(text, text)


def _parse_holiday_entries(
    entries: object,
    year: int,
    *,
    name_key: str,
    infer_substitute: bool = False,
) -> dict[date, str]:
    if not isinstance(entries, list):
        raise ValueError("공휴일 목록 형식이 아닙니다")

    holidays: dict[date, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        # Nager.Date의 지역 공휴일/비공휴일 유형은 제외한다.
        if entry.get("global") is False:
            continue
        types = entry.get("types")
        if isinstance(types, list) and types and "Public" not in types:
            continue
        country = entry.get("countryCode") or entry.get("country")
        if country and str(country).upper() != "KR":
            continue
        try:
            day = date.fromisoformat(str(entry.get("date", "")))
        except ValueError:
            continue
        if day.year != year:
            continue
        name = _normalize_name(entry.get(name_key) or entry.get("name"))
        if not name:
            continue
        if infer_substitute:
            fixed = _FIXED_HOLIDAY_DATES.get(name)
            if fixed and (day.month, day.day) != fixed:
                name = f"대체공휴일({name})"
        # 같은 날짜가 중복되면 먼저 나온 이름을 유지한다.
        holidays.setdefault(day, name)

    # 대한민국 공휴일은 보통 17~24일이다. 지나치게 적으면 부분 응답이나
    # 잘못된 국가 데이터로 보고 소스 전체를 버린다.
    if len(holidays) < 10:
        raise ValueError(f"{year}년 공휴일이 {len(holidays)}개뿐입니다")
    return holidays


def parse_hyuilmoa_payload(payload: object, year: int) -> dict[date, str]:
    """Hyuilmoa JSON 응답을 날짜→이름 dict로 변환한다."""
    if not isinstance(payload, dict):
        raise ValueError("Hyuilmoa 응답 형식이 아닙니다")
    country = payload.get("country")
    if country and str(country).upper() != "KR":
        raise ValueError("Hyuilmoa 응답 국가가 KR이 아닙니다")
    payload_year = payload.get("year")
    if payload_year is not None and int(payload_year) != year:
        raise ValueError("Hyuilmoa 응답 연도가 요청과 다릅니다")
    return _parse_holiday_entries(payload.get("holidays"), year,
                                  name_key="name")


def parse_nager_payload(payload: object, year: int) -> dict[date, str]:
    """Nager.Date JSON 응답을 날짜→이름 dict로 변환한다."""
    return _parse_holiday_entries(
        payload, year, name_key="localName", infer_substitute=True)


def fetch_json(url: str) -> object:
    """공개 JSON API를 호출한다. 개인정보는 보내지 않는다."""
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "CalendarMemo/1.0 (Korean public holidays)",
        },
    )
    with urllib.request.urlopen(
            request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("공휴일 응답이 너무 큽니다")
    return json.loads(body.decode("utf-8"))


def fetch_year_holidays(
    year: int,
    fetcher: JsonFetcher = fetch_json,
) -> tuple[dict[date, str], list[str], list[str]]:
    """한 해 공휴일을 두 소스에서 받아 병합한다.

    반환값은 (공휴일, 성공한 소스, 오류 목록)이다. 한 소스가 실패해도
    다른 소스가 성공하면 그 결과를 쓴다.
    """
    fetched: dict[date, str] = {}
    sources: list[str] = []
    errors: list[str] = []

    # 보조 소스를 먼저 넣고 한국 전용 소스 이름으로 덮어쓴다.
    for source, url, parser in (
        ("Nager.Date", NAGER_URL.format(year=year), parse_nager_payload),
        ("Hyuilmoa", HYUILMOA_URL.format(year=year),
         parse_hyuilmoa_payload),
    ):
        try:
            parsed = parser(fetcher(url), year)
        except Exception as exc:  # 네트워크/HTTP/JSON/검증 오류 모두 폴백
            errors.append(f"{source} {year}: {exc}")
            continue
        fetched.update(parsed)
        sources.append(source)

    return fetched, sources, errors


def fetch_holidays(
    years: Iterable[int],
    fetcher: JsonFetcher = fetch_json,
) -> tuple[dict[date, str], list[str], list[str]]:
    """여러 해 공휴일을 받는다. 어느 한 해라도 전부 실패하면 실패로 본다."""
    year_list = sorted(set(int(year) for year in years))
    fetched: dict[date, str] = {}
    sources: list[str] = []
    errors: list[str] = []

    for year in year_list:
        year_holidays, year_sources, year_errors = fetch_year_holidays(
            year, fetcher=fetcher)
        errors.extend(year_errors)
        if not year_sources:
            errors.append(f"{year}년 공휴일을 가져오지 못했습니다")
            return {}, sources, errors
        fetched.update(year_holidays)
        for source in year_sources:
            if source not in sources:
                sources.append(source)

    return fetched, sources, errors


def _as_naive_local(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone().replace(tzinfo=None)


def cache_is_stale(
    cache: HolidayCache | None,
    *,
    now: datetime | None = None,
    years: Iterable[int] | None = None,
    max_age_days: int = UPDATE_INTERVAL_DAYS,
) -> bool:
    """캐시가 없거나, 오래됐거나, 필요한 연도가 빠져 있으면 True."""
    if cache is None or cache.updated_at is None or not cache.holidays:
        return True
    current = _as_naive_local(now or datetime.now().astimezone())
    updated = _as_naive_local(cache.updated_at)
    if updated > current + timedelta(days=1):
        return True
    if current - updated >= timedelta(days=max_age_days):
        return True
    if years is not None:
        required = {int(year) for year in years}
        if not required.issubset(set(cache.years)):
            return True
    return False


def read_holiday_cache(path: Path) -> HolidayCache | None:
    """캐시 파일을 읽는다. 없거나 깨졌으면 None을 반환한다."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        raw_holidays = payload.get("holidays")
        if not isinstance(raw_holidays, dict) or not raw_holidays:
            return None
        holidays: dict[date, str] = {}
        for raw_day, raw_name in raw_holidays.items():
            day = date.fromisoformat(str(raw_day))
            name = _normalize_name(raw_name)
            if name:
                holidays[day] = name
        if not holidays:
            return None

        updated_at = None
        raw_updated = payload.get("updated_at")
        if raw_updated:
            updated_at = datetime.fromisoformat(str(raw_updated))

        raw_years = payload.get("years") or []
        years = sorted({int(year) for year in raw_years})
        if not years:
            years = sorted({day.year for day in holidays})
        raw_sources = payload.get("sources") or []
        sources = [str(source) for source in raw_sources if str(source)]
        return HolidayCache(holidays=holidays, updated_at=updated_at,
                            years=years, sources=sources)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def write_holiday_cache(path: Path, cache: HolidayCache) -> None:
    """캐시를 임시 파일에 쓴 뒤 원자적으로 교체한다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "country": "KR",
        "updated_at": (cache.updated_at.isoformat()
                       if cache.updated_at else None),
        "years": cache.years,
        "sources": cache.sources,
        "holidays": {
            day.isoformat(): name
            for day, name in sorted(cache.holidays.items())
        },
    }
    fd, temp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def load_cached_holidays(path: Path) -> HolidayCache | None:
    """캐시가 있으면 표시 데이터에 적용하고, 없으면 내장 데이터만 쓴다."""
    cache = read_holiday_cache(path)
    if cache is None:
        reset_holidays()
        return None
    apply_fetched_holidays(cache.holidays)
    return cache


def default_update_years(now: datetime | None = None) -> list[int]:
    current = now or datetime.now().astimezone()
    return [current.year, current.year + 1]


def update_holiday_cache(
    path: Path,
    *,
    years: Iterable[int] | None = None,
    fetcher: JsonFetcher = fetch_json,
    now: datetime | None = None,
    apply: bool = False,
) -> HolidayUpdateResult:
    """올해·내년 공휴일을 받아 캐시에 저장한다.

    실패하면 기존 캐시 파일을 건드리지 않고 success=False를 반환한다.
    UI에서는 백그라운드 스레드에서 호출하고, 완료 후 메인 스레드에서
    apply_fetched_holidays(result.holidays)를 호출하는 것을 권장한다.
    """
    current = now or datetime.now().astimezone()
    year_list = (sorted(set(int(year) for year in years))
                 if years is not None else default_update_years(current))
    fetched, sources, errors = fetch_holidays(year_list, fetcher=fetcher)
    if not fetched:
        return HolidayUpdateResult(
            success=False, years=year_list, sources=sources, errors=errors)

    cache = HolidayCache(
        holidays=fetched,
        updated_at=current,
        years=year_list,
        sources=sources,
    )
    try:
        write_holiday_cache(path, cache)
    except Exception as exc:
        return HolidayUpdateResult(
            success=False,
            years=year_list,
            sources=sources,
            errors=[*errors, f"캐시 저장 실패: {exc}"],
        )

    if apply:
        apply_fetched_holidays(fetched)
    return HolidayUpdateResult(
        success=True,
        holidays=fetched,
        updated_at=current,
        years=year_list,
        sources=sources,
        errors=errors,
    )
