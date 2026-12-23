"""smart.py 단독 테스트 (PyQt6 불필요). 실행: python3 test_smart.py"""

import sys
from datetime import date, datetime, time
from types import SimpleNamespace

from smart import (
    CATEGORY_COLORS,
    DEFAULT_CATEGORY_RULES,
    DEFAULT_MEETING_KEYWORDS,
    MEETING_OFFSETS,
    classify,
    default_start_time,
    detect_title_time,
    find_conflicts,
    has_keyword,
    parse_natural,
)

TOTAL = 0
FAILURES = []


def check(name, condition):
    global TOTAL
    TOTAL += 1
    if condition:
        print(f"  ok - {name}")
    else:
        FAILURES.append(name)
        print(f"  FAIL - {name}")


# 기준일: 2026-12-16 수요일
TODAY = date(2026, 12, 16)
NOW = datetime(2026, 12, 16, 14, 23, 45)  # 시간 없으면 14:23 사용
CURRENT = time(14, 23)


def parsed(text):
    return parse_natural(text, today=TODAY, now=NOW)


def expect(name, text, day, start, end, title, all_day=False):
    result = parsed(text)
    check(name, result == {
        "date": day, "start_time": start, "end_time": end,
        "title": title, "all_day": all_day,
    })
    if result is None or result["title"] != title or result["date"] != day:
        print(f"       입력={text!r} 결과={result!r}")


def test_parse_natural():
    print("[parse_natural]")
    expect("요일+오후", "금요일 오후 3시 병원",
           date(2026, 12, 18), time(15, 0), None, "병원")
    expect("내일+시분", "내일 9시 30분 회의",
           date(2026, 12, 17), time(9, 30), None, "회의")
    expect("다음주+부터~까지", "다음주 월요일 오전 10시부터 11시까지 업무 보고",
           date(2026, 12, 21), time(10, 0), time(11, 0), "업무 보고")
    expect("오늘 시간 없으면 현재 시각", "오늘 장보기",
           TODAY, CURRENT, None, "장보기")
    expect("모레+저녁", "모레 저녁 7시 가족 식사",
           date(2026, 12, 18), time(19, 0), None, "가족 식사")
    expect("글피+콜론 시간", "글피 15:30 치과",
           date(2026, 12, 19), time(15, 30), None, "치과")
    expect("금욜+오후 시 반", "금욜 오후 3시 반 회의",
           date(2026, 12, 18), time(15, 30), None, "회의")
    expect("다음 주 금요일", "다음 주 금요일 회의",
           date(2026, 12, 25), CURRENT, None, "회의")
    expect("이번주 토요일", "이번주 토요일 수영",
           date(2026, 12, 19), CURRENT, None, "수영")
    expect("이번주 월요일은 지난 월요일", "이번주 월요일 회의",
           date(2026, 12, 14), CURRENT, None, "회의")
    expect("다다음주 월요일", "다다음주 월요일 회의",
           date(2026, 12, 28), CURRENT, None, "회의")
    expect("N월 N일 (지난 날짜는 내년)", "3월 5일 회의",
           date(2027, 3, 5), CURRENT, None, "회의")
    expect("N월N일 붙여쓰기", "12월25일 가족 모임",
           date(2026, 12, 25), CURRENT, None, "가족 모임")
    expect("M/D", "12/25 가족 모임",
           date(2026, 12, 25), CURRENT, None, "가족 모임")
    expect("M/D 내년으로 넘김", "1/5 업무 시작",
           date(2027, 1, 5), CURRENT, None, "업무 시작")
    expect("ISO 날짜+오전", "2027-01-05 오전 9시 업무",
           date(2027, 1, 5), time(9, 0), None, "업무")
    expect("소요시간 1시간", "내일 오후 3시 1시간 회의",
           date(2026, 12, 17), time(15, 0), time(16, 0), "회의")
    expect("소요시간이 앞에", "1시간 회의 오후 3시",
           TODAY, time(15, 0), time(16, 0), "회의")
    expect("소요시간 1시간 30분", "오후 2시 강의 1시간 30분",
           TODAY, time(14, 0), time(15, 30), "강의")
    expect("소요시간 30분", "내일 오전 10시 회의 30분",
           date(2026, 12, 17), time(10, 0), time(10, 30), "회의")
    expect("범위 오후 상속", "오후 3시부터 5시까지 회의",
           TODAY, time(15, 0), time(17, 0), "회의")
    expect("범위 물결표", "15:30~16:30 보고",
           TODAY, time(15, 30), time(16, 30), "보고")
    expect("날짜 없으면 오늘", "오후 3시 병원",
           TODAY, time(15, 0), None, "병원")
    expect("제목이 앞에", "병원 금요일 오후 3시",
           date(2026, 12, 18), time(15, 0), None, "병원")
    expect("내일모레는 모레", "내일모레 회의",
           date(2026, 12, 18), CURRENT, None, "회의")
    expect("오늘 요일은 오늘", "수요일 회의",
           TODAY, CURRENT, None, "회의")
    expect("내일 요일", "목요일 회의",
           date(2026, 12, 17), CURRENT, None, "회의")
    expect("정오", "정오 점심 약속",
           TODAY, time(12, 0), None, "점심 약속")
    expect("자정", "자정 점검",
           TODAY, time(0, 0), None, "점검")
    expect("24시간제 시분", "15시 30분 보고",
           TODAY, time(15, 30), None, "보고")
    expect("조사 떼기", "금요일에 오후 3시에 병원",
           date(2026, 12, 18), time(15, 0), None, "병원")
    expect("날짜·시간 없으면 오늘 현재 시각", "장보기",
           TODAY, CURRENT, None, "장보기")
    expect("날짜만 있으면 그날 현재 시각", "금요일 병원",
           date(2026, 12, 18), CURRENT, None, "병원")
    expect("소요시간만 있으면 현재 시각부터", "내일 1시간 회의",
           date(2026, 12, 17), CURRENT, time(15, 23), "회의")
    check("빈 제목이면 None", parsed("내일 오후 3시") is None)
    check("요일만 있으면 None", parsed("금요일") is None)
    check("빈 문자열이면 None", parsed("") is None)
    check("공백만 있으면 None", parsed("   ") is None)


def test_detect_title_time():
    print("[detect_title_time]")
    cases = [
        ("09시 30분 회의", time(9, 30)),
        ("9시30분 회의", time(9, 30)),
        ("오후 3시 병원", time(15, 0)),
        ("오전 11시 반 회의", time(11, 30)),
        ("15:30 보고", time(15, 30)),
        ("9시 반 회의", time(9, 30)),
        ("저녁 7시 식사", time(19, 0)),
        ("밤 10시 점검", time(22, 0)),
        ("새벽 1시 출발", time(1, 0)),
        ("정오 약속", time(12, 0)),
        ("자정 점검", time(0, 0)),
        ("15시 보고", time(15, 0)),
        ("9시 회의", time(9, 0)),
        ("오전 12시 점검", time(0, 0)),
        ("오후 12시 점심", time(12, 0)),
        ("오후 3:30 병원", time(15, 30)),
        ("3월 5일 9시 회의", time(9, 0)),
        ("3월 5일 회의", None),
        ("12/25 모임", None),
        ("시간 없는 제목", None),
        ("3시간 회의", None),
        ("25시 회의", None),
        ("9시 70분 회의", None),
        ("", None),
    ]
    for title, expected in cases:
        check(f"{title!r} -> {expected}",
              detect_title_time(title) == expected)


def test_keywords_and_classify():
    print("[has_keyword / classify]")
    check("회의 키워드 감지", has_keyword("주간 회의", DEFAULT_MEETING_KEYWORDS))
    check("예약 키워드 감지", has_keyword("병원 예약", DEFAULT_MEETING_KEYWORDS))
    check("키워드 없음", not has_keyword("장보기", DEFAULT_MEETING_KEYWORDS))
    check("빈 키워드 목록", not has_keyword("회의", []))
    check("기본 키워드에 필수 항목 포함",
          {"회의", "미팅", "면담", "보고", "발표", "약속", "진료", "예약"}
          <= set(DEFAULT_MEETING_KEYWORDS))
    check("MEETING_OFFSETS", MEETING_OFFSETS == [60, 30, 10, 0])

    check("업무 분류", classify("주간 회의") == "업무")
    check("가족 분류", classify("엄마 생신") == "가족")
    check("개인 분류", classify("장보기") == "개인")
    check("운동 분류", classify("수영 강습") == "운동")
    check("건강 분류", classify("치과 진료") == "건강")
    check("공부 분류", classify("연아 학원") == "공부")
    check("기념일 분류", classify("연아 생일 파티") == "기념일")
    check("결혼기념일 분류", classify("결혼기념일") == "기념일")
    check("매칭 없으면 빈 문자열", classify("아무 일정") == "")
    check("빈 제목이면 빈 문자열", classify("") == "")
    check("사용자 규칙 적용",
          classify("회의", {"중요": ["회의"]}) == "중요")
    check("필수 카테고리 존재",
          {"업무", "가족", "개인", "운동", "건강", "공부", "기념일"}
          <= set(DEFAULT_CATEGORY_RULES))
    check("카테고리 색상",
          CATEGORY_COLORS == {
              "업무": "#dbeafe", "가족": "#fed7aa", "개인": "#bbf7d0",
              "운동": "#ddd6fe", "건강": "#fbcfe8", "공부": "#fde68a",
              "기념일": "#fecaca",
          })


def make_event(event_id, day, start=None, end=None, all_day=False):
    return SimpleNamespace(id=event_id, date=day, start_time=start,
                           end_time=end, all_day=all_day)


def test_find_conflicts():
    print("[find_conflicts]")
    day = TODAY
    events = [
        make_event(1, day, time(10, 0), time(11, 0)),
        make_event(2, day, time(11, 0), time(12, 0)),
        make_event(3, day, all_day=True),
        make_event(4, date(2026, 12, 17), time(10, 30), time(11, 30)),
        make_event(5, day, time(14, 0)),  # 종료 없음 -> 15:00까지로 간주
    ]
    ids = lambda found: [e.id for e in found]

    check("겹치는 일정+종일 일정",
          ids(find_conflicts(events, day, time(10, 30), time(11, 30)))
          == [1, 2, 3])
    check("맞닿으면 충돌 아님 (종일만)",
          ids(find_conflicts(events, day, time(12, 0), time(13, 0))) == [3])
    check("다른 날 일정 제외",
          4 not in ids(find_conflicts(events, day, time(10, 30),
                                      time(11, 30))))
    check("exclude_id 제외",
          ids(find_conflicts(events, day, time(10, 30), time(11, 30),
                             exclude_id=1)) == [2, 3])
    check("후보 종료 없으면 시작+1시간",
          ids(find_conflicts(events, day, time(9, 30), None)) == [1, 3])
    check("기존 종료 없으면 시작+1시간",
          ids(find_conflicts(events, day, time(14, 30), time(15, 30)))
          == [3, 5])
    check("기존 종료+1시간과 맞닿으면 충돌 아님",
          ids(find_conflicts(events, day, time(15, 0), time(16, 0))) == [3])
    check("종일 후보는 시간 일정과만 충돌",
          ids(find_conflicts(events, day, None, None)) == [1, 2, 5])
    check("종일끼리는 충돌 아님",
          find_conflicts([make_event(9, day, all_day=True)],
                         day, None, None) == [])
    check("빈 목록", find_conflicts([], day, time(10, 0), None) == [])
    # 시작=종료인 일정끼리도 같은 시각이면 충돌로 본다
    check("시작=종료 일정 같은 시각 충돌",
          ids(find_conflicts([make_event(10, day, time(9, 0), time(9, 0))],
                             day, time(9, 0), time(9, 0))) == [10])
    check("시작=종료 일정이라도 다른 시각은 충돌 아님",
          find_conflicts([make_event(10, day, time(9, 0), time(9, 0))],
                         day, time(9, 1), time(9, 1)) == [])


def test_default_start_time():
    print("[default_start_time]")
    check("현재+10분",
          default_start_time(datetime(2026, 12, 16, 10, 0)) == time(10, 10))
    check("초는 버림",
          default_start_time(datetime(2026, 12, 16, 10, 0, 45))
          == time(10, 10))
    check("23:49 -> 23:59",
          default_start_time(datetime(2026, 12, 16, 23, 49)) == time(23, 59))
    check("자정 넘으면 23:59 캡",
          default_start_time(datetime(2026, 12, 16, 23, 55)) == time(23, 59))


if __name__ == "__main__":
    test_parse_natural()
    test_detect_title_time()
    test_keywords_and_classify()
    test_find_conflicts()
    test_default_start_time()
    if FAILURES:
        print(f"\n실패 {len(FAILURES)}/{TOTAL}개 검사: {FAILURES}")
        sys.exit(1)
    print(f"\n전부 통과 ({TOTAL}개 검사)")
