"""스마트 입력 보조 로직: 시간 감지, 키워드 분류, 자연어 일정 파싱.

UI(PyQt6)에 의존하지 않는 순수 파이썬 모듈이라 단독으로 테스트할 수 있다.

규칙 요약
---------
- 시간 표현에 오전/오후 같은 구분이 없으면 24시간제로 해석한다.
  (예: "9시" -> 09:00, "15시" -> 15:00, "3시 반" -> 03:30)
- "3월 5일", "12/25"처럼 연도가 없는 날짜는 다가오는 그 날짜로 해석한다.
  올해 그 날짜가 이미 지났으면 내년으로 넘긴다.
- 요일만 적으면 오늘을 포함해 다가오는 그 요일이다.
  "이번주 X요일"은 이번 주(월~일)의 그 요일이라 이미 지났을 수도 있고,
  "다음주 X요일"은 다음 주의 그 요일이다.
"""

import re
from datetime import date, datetime, time, timedelta
from typing import NamedTuple, Optional

__all__ = [
    "default_start_time",
    "detect_title_time",
    "DEFAULT_MEETING_KEYWORDS",
    "MEETING_OFFSETS",
    "has_keyword",
    "DEFAULT_CATEGORY_RULES",
    "CATEGORY_COLORS",
    "classify",
    "parse_natural",
    "find_conflicts",
]


# ---------------------------------------------------------------------------
# 기본 시작 시간
# ---------------------------------------------------------------------------

def default_start_time(now: datetime | None = None) -> time:
    """현재 시간 + 10분. 자정을 넘으면 23:59로 캡한다. (분 단위)"""
    moment = (now or datetime.now()).replace(second=0, microsecond=0)
    later = moment + timedelta(minutes=10)
    if later.date() != moment.date():
        return time(23, 59)
    return later.time()


# ---------------------------------------------------------------------------
# 제목 속 시간 감지
# ---------------------------------------------------------------------------

# 시간대 구분 단어. "저녁 7시"처럼 숫자 바로 앞에 붙을 때만 적용된다.
_PERIOD_WORDS = ("오전", "오후", "아침", "저녁", "밤", "새벽", "낮")

_TIME_RE = re.compile(
    r"(?<![0-9:])"
    r"(?:"
    r"(?P<special>정오|자정)"
    r"|(?:(?P<period>" + "|".join(_PERIOD_WORDS) + r")\s*)?"
    r"(?:"
    # "9시", "09시 30분", "9시30분", "9시 반"  ("3시간"의 시는 제외)
    r"(?P<hour>[0-9]{1,2})\s*시(?!간|리즈)"
    r"(?:\s*(?P<minute>[0-9]{1,2})\s*분"
    r"|\s*(?P<half>반)(?=에|에서|부터|까지|쯤|경|(?![가-힣])))?"
    # "15:30", "오후 3:30"
    r"|(?P<chour>[0-9]{1,2}):(?P<cminute>[0-9]{2})(?![0-9])"
    r")"
    r")"
)


def _apply_period(hour: int, minute: int,
                  period: Optional[str]) -> Optional[time]:
    """구분 단어(오전/오후 등)를 반영해 time으로 바꾼다. 말이 안 되면 None."""
    if minute > 59:
        return None
    if period is None:
        if hour == 24 and minute == 0:
            return time(0, 0)
        if hour > 23:
            return None
        return time(hour, minute)
    if period in ("오전", "아침", "새벽"):
        # 오전 12시 = 0시. "오전 15시" 같은 모순 표현은 시간으로 보지 않는다.
        if hour == 12:
            hour = 0
        elif hour > 12:
            return None
    elif period == "밤":
        # 밤 12시 = 0시, 밤 1시 = 01:00, 밤 10시 = 22:00
        if hour == 12:
            hour = 0
        elif 6 <= hour <= 11:
            hour += 12
        elif hour > 23:
            return None
    else:  # 오후, 저녁, 낮
        # 오후 12시 = 12시, 오후 3시 = 15시. "오후 15시"는 이미 24시간제라 그대로.
        if 1 <= hour <= 11:
            hour += 12
        elif hour == 0 or hour > 23:
            return None
    return time(hour, minute)


class _TimeMatch(NamedTuple):
    start: int
    end: int
    value: time
    period: Optional[str]   # 명시된 구분 단어 (정오/자정은 "정오"/"자정")
    raw_hour: int           # 구분 적용 전 숫자 (범위 종료 시간 추론용)
    raw_minute: int


def _find_times(text: str) -> list[_TimeMatch]:
    """유효한 시간 표현을 등장 순서대로 찾는다. 날짜 속 숫자는 걸리지 않는다."""
    found = []
    for m in _TIME_RE.finditer(text):
        special = m.group("special")
        if special:
            value = time(12, 0) if special == "정오" else time(0, 0)
            found.append(_TimeMatch(m.start(), m.end(), value, special,
                                    value.hour, 0))
            continue
        period = m.group("period")
        if m.group("hour") is not None:
            raw_hour = int(m.group("hour"))
            if m.group("minute") is not None:
                raw_minute = int(m.group("minute"))
            elif m.group("half"):
                raw_minute = 30
            else:
                raw_minute = 0
        else:
            raw_hour = int(m.group("chour"))
            raw_minute = int(m.group("cminute"))
        value = _apply_period(raw_hour, raw_minute, period)
        if value is None:
            continue  # "25시", "9시 70분" 같은 무효 표현은 건너뛴다
        found.append(_TimeMatch(m.start(), m.end(), value, period,
                                raw_hour, raw_minute))
    return found


def detect_title_time(title: str) -> time | None:
    """제목 속 첫 시간 표현을 감지한다. 없으면 None.

    >>> detect_title_time("오후 3시 병원")
    datetime.time(15, 0)
    >>> detect_title_time("3월 5일 회의") is None
    True
    """
    if not title:
        return None
    times = _find_times(title)
    return times[0].value if times else None


# ---------------------------------------------------------------------------
# 회의 키워드 / 카테고리 분류
# ---------------------------------------------------------------------------

DEFAULT_MEETING_KEYWORDS: list[str] = [
    "회의", "미팅", "면담", "보고", "발표", "약속", "진료", "예약",
    "상담", "면접", "인터뷰", "브리핑", "간담회", "설명회",
]

# 회의성 일정에 제안할 알람 오프셋 (분 전)
MEETING_OFFSETS = [60, 30, 10, 0]


def has_keyword(title: str, keywords: list[str]) -> bool:
    """제목에 키워드 중 하나라도 부분 문자열로 들어 있으면 True."""
    if not title or not keywords:
        return False
    lowered = title.lower()
    return any(kw and kw.strip() and kw.strip().lower() in lowered
               for kw in keywords)


# 카테고리 -> 키워드. dict 순서가 곧 분류 우선순위다.
# 구체적인 카테고리(기념일·건강·운동·공부)를 먼저 둬서
# "연아 생일"은 기념일, "연아 학원"은 공부로 분류되게 한다.
DEFAULT_CATEGORY_RULES: dict[str, list[str]] = {
    "기념일": ["생일", "기념일", "결혼기념일", "기일", "돌잔치", "백일"],
    "건강": ["병원", "치과", "진료", "검진", "약국", "한의원", "안과",
             "내과", "정형외과", "예방접종", "백신", "치료", "수술", "입원"],
    "운동": ["운동", "수영", "축구", "헬스", "러닝", "달리기", "등산",
             "요가", "자전거", "배드민턴", "테니스", "골프", "스트레칭",
             "산책"],
    "공부": ["공부", "학원", "강의", "시험", "독서", "수업", "숙제",
             "과제", "영어", "수학", "자격증", "도서관", "받아쓰기"],
    "업무": ["업무", "회의", "미팅", "보고", "출장", "면담", "발표",
             "프로젝트", "마감", "야근", "회식", "워크숍", "세미나"],
    "가족": ["가족", "아이", "연아", "연우", "엄마", "아빠", "부모님",
             "생신", "아내", "남편", "딸", "아들", "할머니", "할아버지",
             "처가", "본가"],
    "개인": ["개인", "휴가", "은행", "미용실", "이발", "쇼핑", "장보기",
             "청소", "빨래", "취미", "영화"],
}

# 카테고리 -> 달력 라벨 배경색 (파스텔)
CATEGORY_COLORS: dict[str, str] = {
    "업무": "#dbeafe",    # 파랑
    "가족": "#fed7aa",    # 주황
    "개인": "#bbf7d0",    # 초록
    "운동": "#ddd6fe",    # 보라
    "건강": "#fbcfe8",    # 분홍
    "공부": "#fde68a",    # 노랑
    "기념일": "#fecaca",  # 빨강
}


def classify(title: str, rules: dict[str, list[str]] | None = None) -> str:
    """제목에 맞는 카테고리 이름. 없으면 "".

    rules를 주면 그 dict의 순서대로 검사한다.
    """
    if not title:
        return ""
    for category, keywords in (rules or DEFAULT_CATEGORY_RULES).items():
        if has_keyword(title, keywords):
            return category
    return ""


# ---------------------------------------------------------------------------
# 자연어 일정 파싱
# ---------------------------------------------------------------------------

_WEEKDAYS = {"월": 0, "화": 1, "수": 2, "목": 3, "금": 4, "토": 5, "일": 6}
_WEEKDAY_RE = r"([월화수목금토일])(?:요일|욜)"

# 날짜/시간 표현 뒤에 붙은 조사는 제목에서 함께 떼어낸다. ("금요일에 회의")
_PARTICLES = ("에서", "부터", "까지", "쯤", "에", "의", "은", "는", "도")


def _consume_particle(text: str, end: int,
                      extra: tuple = ()) -> int:
    for particle in _PARTICLES + extra:
        if text.startswith(particle, end):
            return end + len(particle)
    return end


class _DateMatch(NamedTuple):
    start: int
    end: int
    value: date


def _upcoming_month_day(today: date, month: int, day: int) -> Optional[date]:
    """연도 없는 월/일 -> 다가오는 그 날짜 (지났으면 내년, 2/29는 윤년까지)."""
    for year in range(today.year, today.year + 5):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if candidate >= today:
            return candidate
    return None


def _find_dates(text: str, today: date) -> list[_DateMatch]:
    found: list[_DateMatch] = []

    def add(m: re.Match, value: Optional[date], extra_particles=(),
            blockers=()):
        if value is None:
            return
        # "오늘날", "금요일마다", "월요일병" 같은 합성어는 날짜 표현이 아니다.
        tail = text[m.end():]
        if any(tail.startswith(b) for b in blockers):
            return
        end = _consume_particle(text, m.end(), extra_particles)
        found.append(_DateMatch(m.start(), end, value))

    # 2027-01-05 / 2027/1/5
    for m in re.finditer(r"(?<![0-9])(\d{4})[-/](\d{1,2})[-/](\d{1,2})"
                         r"(?![0-9])", text):
        try:
            value = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        add(m, value)
    # 2027년 1월 5일
    for m in re.finditer(r"(?<![0-9])(\d{4})\s*년\s*(\d{1,2})\s*월\s*"
                         r"(\d{1,2})\s*일", text):
        try:
            value = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        add(m, value, extra_particles=("날",))
    # 3월 5일 / 3월5일
    for m in re.finditer(r"(?<![0-9])(\d{1,2})\s*월\s*(\d{1,2})\s*일", text):
        add(m, _upcoming_month_day(today, int(m.group(1)),
                                   int(m.group(2))),
            extra_particles=("날",))
    # 12/25
    for m in re.finditer(r"(?<![0-9/])(\d{1,2})/(\d{1,2})(?![0-9/])", text):
        add(m, _upcoming_month_day(today, int(m.group(1)),
                                   int(m.group(2))))
    # 이번주/다음주/다다음주/담주 + 요일 (주는 월요일 시작)
    monday = today - timedelta(days=today.weekday())
    for m in re.finditer(r"(다다음\s*주|다음\s*주|이번\s*주|담주)\s*"
                         + _WEEKDAY_RE, text):
        word = m.group(1).replace(" ", "")
        weeks = {"이번주": 0, "다음주": 1, "담주": 1, "다다음주": 2}[word]
        value = monday + timedelta(weeks=weeks,
                                   days=_WEEKDAYS[m.group(2)])
        add(m, value, extra_particles=("날",), blockers=("마다", "병"))
    # 다음/오는/이번/지난 + 요일
    for m in re.finditer(r"(다음|오는|이번|지난)\s*" + _WEEKDAY_RE, text):
        delta = (_WEEKDAYS[m.group(2)] - today.weekday()) % 7
        if m.group(1) == "다음" and delta == 0:
            delta = 7            # "다음 금요일"이 오늘이면 다음 주 금요일
        elif m.group(1) == "지난":
            delta = delta - 7    # 가장 최근의 그 요일 (오늘 제외)
        add(m, today + timedelta(days=delta),
            extra_particles=("날",), blockers=("마다", "병"))
    # 요일만: 오늘 포함 다가오는 그 요일
    for m in re.finditer(_WEEKDAY_RE, text):
        delta = (_WEEKDAYS[m.group(1)] - today.weekday()) % 7
        add(m, today + timedelta(days=delta),
            extra_particles=("날",), blockers=("마다", "병"))
    # 오늘/내일/모레/글피 (내일모레 = 모레)
    for m in re.finditer(r"내일모레|오늘|내일|모레|글피|어제|그제", text):
        offset = {"오늘": 0, "내일": 1, "모레": 2, "내일모레": 2,
                  "글피": 3, "어제": -1, "그제": -2}[m.group(0)]
        add(m, today + timedelta(days=offset), blockers=("날",))

    return found


_DURATION_RE = re.compile(
    r"(?<![0-9])"
    r"(?:"
    # 1시간, 1시간 30분, 1시간 반  ("1시간표"는 제외)
    r"(?P<hours>[0-9]{1,2})\s*시간(?!표)"
    r"(?:\s*(?:(?P<minutes>[0-9]{1,2})\s*분"
    r"|(?P<half>반)(?=에|에서|부터|까지|쯤|(?![가-힣]))))?"
    # 한 시간, 두시간 반, 반시간
    r"|(?P<korean>한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*시간(?!표)"
    r"(?:\s*(?P<khalf>반)(?=에|에서|부터|까지|쯤|(?![가-힣])))?"
    r"|(?P<half_hour>반)\s*시간(?!표)"
    # 30분 ("30분 전/후/뒤" 같은 상대 표현은 소요시간이 아니다)
    r"|(?P<only_minutes>[0-9]{1,3})\s*분(?!\s*(?:전|후|뒤|이내|이상|이하))"
    r")"
    r"(?:\s*동안|짜리)?"
)

_KOREAN_HOURS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5,
                 "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}


def _find_duration(text: str, taken: list[tuple[int, int]]):
    """소요시간 표현 하나를 찾는다. (시작, 끝, 분) 또는 None."""
    for m in _DURATION_RE.finditer(text):
        if any(m.start() < end and start < m.end() for start, end in taken):
            continue  # 시간 표현 속 "30분" 등과 겹치면 소요시간이 아니다
        if m.group("hours") is not None:
            minutes = int(m.group("hours")) * 60
            if m.group("minutes") is not None:
                if int(m.group("minutes")) > 59:
                    continue
                minutes += int(m.group("minutes"))
            elif m.group("half"):
                minutes += 30
        elif m.group("korean") is not None:
            minutes = _KOREAN_HOURS[m.group("korean")] * 60
            if m.group("khalf"):
                minutes += 30
        elif m.group("half_hour"):
            minutes = 30
        else:
            minutes = int(m.group("only_minutes"))
        if minutes <= 0 or minutes > 24 * 60:
            continue
        return m.start(), m.end(), minutes
    return None


_RANGE_CONNECTOR_RE = re.compile(r"\s*(?:부터|에서|~|-|–|—)\s*")


def _resolve_end(start: _TimeMatch, end: _TimeMatch) -> time:
    """범위 종료 시간 확정. 구분이 없으면 시작의 구분을 물려받는다.

    "오후 3시부터 5시까지" -> 17:00, "정오부터 1시까지" -> 13:00.
    """
    if end.period is None and start.period not in (None, "정오", "자정"):
        inherited = _apply_period(end.raw_hour, end.raw_minute,
                                  start.period)
        if inherited is not None:
            if inherited > start.value:
                return inherited
            if 1 <= end.raw_hour <= 5:
                # "오후 11시부터 1시까지"는 새벽 1시로 본다.
                return time(end.raw_hour, end.raw_minute)
            return inherited
    if (end.period is None and end.value <= start.value
            and 1 <= end.raw_hour <= 11):
        shifted = _apply_period(end.raw_hour, end.raw_minute, "오후")
        if shifted is not None and shifted > start.value:
            return shifted
    return end.value


def _clean_title(text: str, spans: list[tuple[int, int]]) -> str:
    pieces, pos = [], 0
    for start, end in sorted(spans):
        if start > pos:
            pieces.append(text[pos:start])
        pos = max(pos, end)
    pieces.append(text[pos:])
    title = " ".join("".join(pieces).split())
    title = title.replace("()", "").replace("( )", "")
    # 양끝에 남은 구분자와 홀로 남은 조사를 정리한다.
    title = title.strip(" ,·|~-–—:;")
    tokens = title.split(" ")
    particles = {"에", "에서", "의", "은", "는", "도", "부터", "까지"}
    while tokens and tokens[0] in particles:
        tokens.pop(0)
    while tokens and tokens[-1] in particles:
        tokens.pop()
    return " ".join(tokens).strip(" ,·|~-–—:;")


def parse_natural(text: str, today: date | None = None,
                  now: datetime | None = None) -> dict | None:
    """한국어 자연어 일정을 파싱한다.

    반환 dict: date, start_time, end_time, title, all_day.
    날짜 표현이 없으면 today, 시간 표현이 없으면 현재 시각(now의
    시:분)을 시작 시간으로 쓴다. 날짜만 말했으면 그 날짜의 현재
    시각이다. 날짜/시간 표현은 제목에서 제거한다.
    날짜/시간 표현을 떼고 남은 제목이 비면 None.

    >>> parse_natural("금요일 오후 3시 병원", today=date(2026, 12, 16))
    {'date': datetime.date(2026, 12, 18), 'start_time': datetime.time(15, 0), 'end_time': None, 'title': '병원', 'all_day': False}
    """
    if not text or not text.strip():
        return None
    text = text.strip()
    moment = now or datetime.now()
    if today is None:
        today = moment.date()

    spans: list[tuple[int, int]] = []

    # 날짜: 가장 앞에 나온 표현이 기준. 같은 날짜를 가리키는 다른 표현
    # ("내일 목요일"처럼)도 제목에서 함께 떼어낸다.
    day = today
    dates = _find_dates(text, today)
    if dates:
        primary = min(dates, key=lambda d: (d.start, -(d.end - d.start)))
        day = primary.value
        spans.append((primary.start, primary.end))
        for other in dates:
            if other.value != day:
                continue
            if any(other.start < end and start < other.end
                   for start, end in spans):
                continue
            spans.append((other.start, other.end))

    # 시간: 첫 표현이 시작. 바로 뒤에 "~부터 ~까지" 범위가 이어지면 종료까지.
    start_time: Optional[time] = None
    end_time: Optional[time] = None
    times = _find_times(text)
    if times:
        first = times[0]
        start_time = first.value
        span_end = first.end
        if len(times) > 1:
            second = times[1]
            between = text[first.end:second.start]
            if _RANGE_CONNECTOR_RE.fullmatch(between):
                end_time = _resolve_end(first, second)
                span_end = second.end
        span_end = _consume_particle(text, span_end, extra=("경", "분"))
        spans.append((first.start, span_end))

    # 소요시간: 종료가 아직 없을 때만 시작+소요시간으로 종료를 정한다.
    duration = _find_duration(text, spans)
    duration_minutes = None
    if duration is not None:
        d_start, d_end, duration_minutes = duration
        spans.append((d_start, d_end))

    # 시간을 말하지 않았으면 종일이 아니라 현재 시각으로 넣는다.
    # (날짜만 말했으면 그 날짜의 현재 시각, 날짜도 없으면 오늘 현재 시각)
    if start_time is None:
        start_time = moment.time().replace(second=0, microsecond=0)
    if duration_minutes is not None and end_time is None:
        end_minutes = (start_time.hour * 60 + start_time.minute
                       + duration_minutes)
        end_minutes = min(end_minutes, 23 * 60 + 59)  # 자정 넘으면 캡
        end_time = time(end_minutes // 60, end_minutes % 60)

    title = _clean_title(text, spans)
    if not title:
        return None
    return {
        "date": day,
        "start_time": start_time,
        "end_time": end_time,
        "title": title,
        "all_day": False,
    }


# ---------------------------------------------------------------------------
# 일정 충돌 검사
# ---------------------------------------------------------------------------

def _event_field(event, name):
    if isinstance(event, dict):
        return event.get(name)
    return getattr(event, name, None)


def _minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def _span_minutes(start: time, end: Optional[time]) -> tuple[int, int]:
    """(시작 분, 종료 분). 종료가 없으면 시작+1시간, 자정을 넘기면 24시 이후로."""
    start_min = _minutes(start)
    if end is None:
        return start_min, start_min + 60
    end_min = _minutes(end)
    if end_min < start_min:
        end_min += 24 * 60  # "22시부터 6시까지" 같은 밤샘 일정
    if end_min == start_min:
        # 시작=종료(기본값)인 일정도 그 시각을 1분 차지하는 것으로 보고
        # 같은 시각 일정과 겹침을 알려 준다.
        end_min += 1
    return start_min, end_min


def find_conflicts(events, day: date, start_time: time | None,
                   end_time: time | None, exclude_id=None) -> list:
    """같은 날 시간대가 겹치는 일정을 반환한다.

    - events: date/start_time/end_time/all_day/id 속성을 가진 객체 목록
    - 종일 일정끼리는 충돌이 아니다. 종일 일정과 시간 일정은 충돌로 본다.
    - end_time이 None이면 시작+1시간으로 간주한다 (기존 일정도 마찬가지).
    - 끝나는 시각과 시작하는 시각이 맞닿는 경우는 충돌이 아니다.
    - exclude_id와 같은 id의 일정은 제외한다 (수정 중인 자기 자신 등).
    """
    conflicts = []
    candidate_all_day = start_time is None
    if not candidate_all_day:
        cand_start, cand_end = _span_minutes(start_time, end_time)

    for event in events:
        if exclude_id is not None and _event_field(event, "id") == exclude_id:
            continue
        event_day = _event_field(event, "date")
        if isinstance(event_day, datetime):
            event_day = event_day.date()
        if event_day != day:
            continue
        event_start = _event_field(event, "start_time")
        event_all_day = bool(_event_field(event, "all_day")) \
            or event_start is None
        if candidate_all_day and event_all_day:
            continue
        if candidate_all_day or event_all_day:
            conflicts.append(event)
            continue
        ev_start, ev_end = _span_minutes(
            event_start, _event_field(event, "end_time"))
        if cand_start < ev_end and ev_start < cand_end:
            conflicts.append(event)
    return conflicts
