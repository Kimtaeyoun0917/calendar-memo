"""날씨 예보: Open-Meteo API 조회와 파일 캐시.

UI(PyQt6)에 의존하지 않는 순수 파이썬(표준 라이브러리만) 모듈이라
단독으로 테스트할 수 있다. 네트워크 실패 시 예외를 던지지 않고
빈 결과({} / None)를 반환한다.

날씨 데이터 형식: {"2026-12-16": {"code": int, "tmax": float, "tmin": float}}
캐시 파일 형식:   {"fetched_at": iso 문자열, "lat": float, "lon": float,
                   "days": {날짜: {...}}}
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
_USER_AGENT = "CalendarMemo/1.0 (weather)"

# WMO 날씨 코드 -> (이모지, 한국어 설명)
_WEATHER_LABELS = {
    0: ("☀️", "맑음"),
    1: ("🌤️", "대체로 맑음"),
    2: ("⛅", "부분적으로 흐림"),
    3: ("☁️", "흐림"),
    45: ("🌫️", "안개"),
    48: ("🌫️", "서리 안개"),
    51: ("🌦️", "약한 이슬비"),
    53: ("🌦️", "이슬비"),
    55: ("🌧️", "강한 이슬비"),
    56: ("🌧️", "약한 어는 이슬비"),
    57: ("🌧️", "강한 어는 이슬비"),
    61: ("🌧️", "약한 비"),
    63: ("🌧️", "비"),
    65: ("🌧️", "강한 비"),
    66: ("🌧️", "약한 어는 비"),
    67: ("🌧️", "강한 어는 비"),
    71: ("🌨️", "약한 눈"),
    73: ("🌨️", "눈"),
    75: ("❄️", "강한 눈"),
    77: ("🌨️", "싸락눈"),
    80: ("🌦️", "약한 소나기"),
    81: ("🌧️", "소나기"),
    82: ("🌧️", "강한 소나기"),
    85: ("🌨️", "약한 눈 소나기"),
    86: ("❄️", "강한 눈 소나기"),
    95: ("⛈️", "뇌우"),
    96: ("⛈️", "우박 동반 뇌우"),
    99: ("⛈️", "강한 우박 동반 뇌우"),
}


def weather_label(code: int) -> tuple[str, str]:
    """WMO 날씨 코드를 (이모지, 한국어 설명)으로 바꾼다."""
    try:
        return _WEATHER_LABELS[int(code)]
    except (KeyError, TypeError, ValueError):
        return ("❓", "알 수 없음")


def parse_forecast(payload: dict) -> dict[str, dict]:
    """Open-Meteo forecast 응답을 날짜별 날씨 dict로 바꾼다."""
    if not isinstance(payload, dict):
        return {}
    daily = payload.get("daily")
    if not isinstance(daily, dict):
        return {}
    times = daily.get("time") or []
    codes = daily.get("weather_code") or []
    tmaxes = daily.get("temperature_2m_max") or []
    tmins = daily.get("temperature_2m_min") or []

    days: dict[str, dict] = {}
    for index, day in enumerate(times):
        if not day:
            continue
        code = codes[index] if index < len(codes) else None
        if code is None:
            continue
        tmax = tmaxes[index] if index < len(tmaxes) else None
        tmin = tmins[index] if index < len(tmins) else None
        try:
            days[str(day)] = {
                "code": int(code),
                "tmax": float(tmax) if tmax is not None else None,
                "tmin": float(tmin) if tmin is not None else None,
            }
        except (TypeError, ValueError):
            continue
    return days


def _fetch_json(url: str, timeout: float):
    request = Request(url, headers={"User-Agent": _USER_AGENT})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_forecast(lat: float, lon: float,
                   timeout: float = 8.0) -> dict[str, dict]:
    """Open-Meteo에서 16일 예보를 가져온다. 실패하면 {}."""
    query = urlencode({
        "latitude": lat,
        "longitude": lon,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min",
        "timezone": "Asia/Seoul",
        "forecast_days": 16,
    })
    try:
        payload = _fetch_json(f"{FORECAST_URL}?{query}", timeout)
    except Exception:
        return {}
    return parse_forecast(payload)


def geocode(city: str,
            timeout: float = 8.0) -> tuple[float, float, str] | None:
    """도시 이름으로 (위도, 경도, 표시이름)을 찾는다. 실패하면 None."""
    if not city or not str(city).strip():
        return None
    query = urlencode({
        "name": str(city).strip(),
        "count": 1,
        "language": "ko",
        "format": "json",
    })
    try:
        payload = _fetch_json(f"{GEOCODING_URL}?{query}", timeout)
        results = payload.get("results") or []
        if not results:
            return None
        first = results[0]
        lat = float(first["latitude"])
        lon = float(first["longitude"])
    except Exception:
        return None
    name_parts: list[str] = []
    for key in ("name", "admin1", "country"):
        part = str(first.get(key) or "").strip()
        if part and part not in name_parts:
            name_parts.append(part)
    return lat, lon, ", ".join(name_parts) or str(city).strip()


# ---------------------------------------------------------------------------
# 캐시
# ---------------------------------------------------------------------------

def load_weather_cache(path) -> dict:
    """캐시 파일(JSON)을 로드한다. 없거나 깨졌으면 {}."""
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("days"), dict):
        return {}
    return data


def save_weather_cache(path, days: dict, lat: float, lon: float) -> None:
    """캐시를 원자적으로 저장한다 (임시파일에 쓰고 교체)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "fetched_at": datetime.now(timezone.utc).astimezone().isoformat(
            timespec="seconds"),
        "lat": lat,
        "lon": lon,
        "days": days,
    }
    fd, temp_name = tempfile.mkstemp(dir=str(target.parent),
                                     prefix=target.name + ".",
                                     suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _cache_days(cache: dict) -> dict[str, dict]:
    """캐시의 days를 정규화해 반환한다 (깨진 항목은 버린다)."""
    days: dict[str, dict] = {}
    for day, info in (cache.get("days") or {}).items():
        if not isinstance(info, dict) or info.get("code") is None:
            continue
        try:
            days[str(day)] = {
                "code": int(info["code"]),
                "tmax": (float(info["tmax"])
                         if info.get("tmax") is not None else None),
                "tmin": (float(info["tmin"])
                         if info.get("tmin") is not None else None),
            }
        except (TypeError, ValueError):
            continue
    return days


def _same_location(cache: dict, lat: float, lon: float) -> bool:
    try:
        return (abs(float(cache["lat"]) - float(lat)) <= 0.01
                and abs(float(cache["lon"]) - float(lon)) <= 0.01)
    except (KeyError, TypeError, ValueError):
        return False


def _cache_is_fresh(cache: dict, max_age_hours: float) -> bool:
    fetched_at = cache.get("fetched_at")
    if not fetched_at or max_age_hours <= 0:
        return False
    try:
        moment = datetime.fromisoformat(str(fetched_at).replace("Z", "+00:00"))
    except ValueError:
        return False
    if moment.tzinfo is None:
        moment = moment.astimezone()
    age = datetime.now(timezone.utc) - moment.astimezone(timezone.utc)
    return timedelta(0) <= age <= timedelta(hours=max_age_hours)


def get_weather(lat: float, lon: float, cache_path,
                max_age_hours: float = 6.0) -> dict[str, dict]:
    """캐시가 신선하고 위치가 같으면 캐시를, 아니면 새로 가져온다.

    네트워크 실패 시 오래된 캐시라도(같은 위치면) 그걸 반환하고,
    없으면 {}를 반환한다.
    """
    cache = load_weather_cache(cache_path) if cache_path else {}
    cached_days = _cache_days(cache) if cache else {}
    same_place = bool(cache) and _same_location(cache, lat, lon)

    if same_place and cached_days and _cache_is_fresh(cache, max_age_hours):
        return cached_days

    fetched = fetch_forecast(lat, lon)
    if fetched:
        if cache_path:
            try:
                save_weather_cache(cache_path, fetched, lat, lon)
            except Exception:
                pass  # 캐시 저장 실패가 예보 반환을 막으면 안 된다
        return fetched
    if same_place and cached_days:
        return cached_days
    return {}
