"""share.py / weather.py 단독 테스트 (PyQt6 불필요, 네트워크 불필요).

실행: python3 test_share_weather.py
"""

import base64
import json
import sys
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from unittest import mock

import share
import weather
from share import (build_multi_share_html, build_multi_share_payload,
                   build_share_html, build_share_payload,
                   build_share_text, events_to_ics, parse_ics,
                   parse_share_payload, payload_entries,
                   payload_to_json,
                   repeat_rule_to_rrule, rrule_to_repeat_rule)
from weather import (fetch_forecast, geocode, get_weather, load_weather_cache,
                     parse_forecast, save_weather_cache, weather_label)

PASS = 0


def check(name, condition):
    global PASS
    assert condition, f"실패: {name}"
    PASS += 1
    print(f"  ok - {name}")


def make_event(**overrides):
    event = {
        "id": 7,
        "title": "치과 예약",
        "date": "2026-12-16",
        "start_time": "10:00",
        "end_time": "11:00",
        "all_day": False,
        "memo": "보험증 챙기기",
        "location": "대전 서구",
        "category": "병원",
        "color": "#fde68a",
        "repeat_rule": None,
    }
    event.update(overrides)
    return event


def make_rule(**overrides):
    rule = {
        "freq": "weekly",
        "interval": 1,
        "weekdays": [],
        "monthly_mode": "date",
        "nth": None,
        "weekday": None,
        "end_type": "never",
        "until": None,
        "count": None,
    }
    rule.update(overrides)
    return rule


# ---------------------------------------------------------------------------
# 공유 텍스트 / HTML
# ---------------------------------------------------------------------------

def test_share_text():
    print("[build_share_text]")
    text = build_share_text(make_event(
        date=date(2026, 12, 16), start_time=time(10, 0),
        end_time=time(11, 30)))
    check("제목 포함", "치과 예약" in text)
    check("날짜/요일 포함 (2026-12-16은 수요일)",
          "2026년 12월 16일 (수요일)" in text)
    check("시간 포함", "10:00 ~ 11:30" in text)
    check("장소는 공유 텍스트에서 제외",
          "대전 서구" not in text and "장소:" not in text)
    check("분류 포함 (분류별 공유 복원)", "분류: 병원" in text)
    check("메모 포함", "보험증 챙기기" in text)

    all_day = build_share_text(make_event(all_day=True, start_time=None,
                                          end_time=None, memo=""))
    check("종일 표시", "종일" in all_day)
    check("빈 메모는 생략", "메모:" not in all_day)

    repeat = build_share_text(make_event(repeat_rule=make_rule(
        weekdays=[0, 2], end_type="until", until="2027-01-31")))
    check("반복 설명 포함", "매주 월·수요일" in repeat and "2027-01-31" in repeat)


def test_hour_format_and_category_share():
    print("[12시간제 공유 포맷 / 분류 표시]")
    import textutil
    event = make_event(date=date(2026, 12, 16), start_time=time(14, 30),
                       end_time=time(16, 0))
    text = build_share_text(event)
    check("24시간제 공유 텍스트", "14:30 ~ 16:00" in text)
    document, _ = build_share_html(event, [])
    check("공유 HTML에 분류 표시", "🏷 병원" in document)
    try:
        textutil.set_hour_format(12)
        text12 = build_share_text(event)
        check("12시간제 공유 텍스트 (오전/오후)",
              "오후 2:30 ~ 오후 4:00" in text12)
        document12, _ = build_share_html(event, [])
        check("12시간제 공유 HTML", "오후 2:30 ~ 오후 4:00" in document12)
    finally:
        textutil.set_hour_format(24)
    check("24시간제로 되돌림", "14:30" in build_share_text(event))


# 1x1 투명 PNG
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=")


def test_share_html():
    print("[build_share_html]")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        image_path = tmp_path / "photo.png"
        image_path.write_bytes(_PNG_1X1)
        file_path = tmp_path / "자료.txt"
        file_path.write_text("첨부 내용", encoding="utf-8")

        event = make_event(
            title="<script>alert(1)</script> 회의 https://example.com/a?x=1&y=2",
            memo="자료는 www.example.com 참고\n<b>굵게</b> 아님")
        document, warnings = build_share_html(event, [
            {"filename": "photo.png", "path": image_path, "is_image": True},
            {"filename": "자료.txt", "path": str(file_path), "is_image": False},
        ])
        check("경고 없음", warnings == [])
        check("자체 완결 HTML", document.startswith("<!DOCTYPE html>")
              and "<style>" in document)
        check("이미지 data URI 임베드",
              "data:image/png;base64," in document and "<img " in document)
        check("파일 다운로드 링크",
              "data:text/plain;base64," in document
              and 'download="자료.txt"' in document)
        check("제목 이스케이프 (<script> 무력화)",
              "&lt;script&gt;" in document and "<script>alert" not in document)
        check("메모 이스케이프", "&lt;b&gt;" in document)
        check("제목 URL 링크화 (& 이스케이프 포함)",
              'href="https://example.com/a?x=1&amp;y=2"' in document)
        check("www URL 링크화", 'href="https://www.example.com"' in document)
        check("메모 줄바꿈 유지", "<br>" in document)

        # 없는 파일: 경고 + 계속 진행
        document, warnings = build_share_html(make_event(), [
            {"filename": "없는파일.png", "path": tmp_path / "nope.png",
             "is_image": True},
            {"filename": "자료.txt", "path": file_path, "is_image": False},
        ])
        check("없는 파일 경고", len(warnings) == 1 and "없는파일.png" in warnings[0])
        check("없는 파일이 있어도 나머지는 임베드",
              "data:text/plain;base64," in document)

        # 큰 파일: 임계값을 작게 바꿔 흉내낸다 (실제 25MB 파일 불필요)
        big_path = tmp_path / "big.bin"
        big_path.write_bytes(b"x" * 200)
        with mock.patch.object(share, "MAX_SINGLE_FILE_BYTES", 100):
            document, warnings = build_share_html(make_event(), [
                {"filename": "big.bin", "path": big_path, "is_image": False}])
        check("단일 파일 초과 시 경고", len(warnings) == 1 and "big.bin" in warnings[0])
        check("단일 파일 초과 시 임베드 생략",
              base64.b64encode(b"x" * 200).decode() not in document)

        # 전체 용량 초과: 경고하되 임베드는 유지
        with mock.patch.object(share, "MAX_TOTAL_EMBED_BYTES", 10):
            document, warnings = build_share_html(make_event(), [
                {"filename": "자료.txt", "path": file_path, "is_image": False}])
        check("전체 용량 초과 시 경고",
              len(warnings) == 1 and "전체" in warnings[0])
        check("전체 용량 초과여도 임베드는 유지",
              "data:text/plain;base64," in document)

        document, warnings = build_share_html(make_event(), [])
        check("첨부 없음도 정상", warnings == [] and "치과 예약" in document)


def test_share_import_roundtrip():
    print("[공유 첨부 다운로드 / 앱 가져오기 왕복]")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        md_path = tmp_path / "회의록.md"
        md_path.write_text("# 회의록\n내용", encoding="utf-8")
        img_path = tmp_path / "사진.png"
        img_path.write_bytes(_PNG_1X1)
        event = make_event(repeat_rule=make_rule(weekdays=[2]))
        alarms = [{"alarm_time": "10:00", "repeat_type": "once",
                   "start_date": "2026-12-16", "end_date": None,
                   "enabled": True, "offset_minutes": 0}]
        document, warnings = build_share_html(event, [
            {"filename": "회의록.md", "path": md_path, "is_image": False},
            {"filename": "사진.png", "path": img_path, "is_image": True},
        ], alarms)
        check("공유 경고 없음", warnings == [])
        check("MD 파일 개별 다운로드 (원래 파일명 유지)",
              'download="회의록.md"' in document
              and "⬇ 다운로드" in document)
        check("이미지 미리보기와 다운로드 버튼 분리",
              "<img " in document
              and 'download="사진.png"' in document
              and "사진.png 다운로드" in document)
        check("앱에 추가 안내·버튼", "CalendarMemo 앱에 추가하기" in document
              and "cmemo-download" in document)

        payload = parse_share_payload(document)
        check("공유 HTML에서 일정 데이터 복원",
              payload["event"]["title"] == "치과 예약"
              and payload["event"]["repeat_rule"]["weekdays"] == [2])
        check("알람 복원", payload["alarms"][0]["offset_minutes"] == 0)
        atts = {a["filename"]: a for a in payload["attachments"]}
        check("첨부 내용 동일성 (MD)",
              base64.b64decode(atts["회의록.md"]["data_base64"])
              == md_path.read_bytes())
        check("첨부 내용 동일성 (이미지)",
              base64.b64decode(atts["사진.png"]["data_base64"])
              == _PNG_1X1)

        payload2, _ = build_share_payload(event, [
            {"filename": "회의록.md", "path": md_path, "is_image": False},
        ], alarms)
        imported = parse_share_payload(payload_to_json(payload2))
        check("가져오기 파일(.cmemo) 왕복",
              imported["event"]["title"] == "치과 예약"
              and len(imported["attachments"]) == 1)
        try:
            parse_share_payload("<html>그냥 웹페이지</html>")
            raised = False
        except ValueError:
            raised = True
        check("공유 파일이 아니면 거부", raised)


def test_multi_share():
    print("[여러 일정 공유 / 반영·보기 전용 / ICS]")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        note = tmp_path / "자료.txt"
        note.write_text("자료 내용", encoding="utf-8")
        first = make_event(title="첫 일정", date="2026-12-17")
        second = make_event(id=8, title="둘째 일정", date="2026-12-18",
                            start_time="14:00", end_time="15:00")
        items = [
            {"event": first,
             "attachments": [{"filename": "자료.txt", "path": note,
                              "is_image": False}],
             "alarms": [{"alarm_time": "09:50", "repeat_type": "once",
                         "start_date": "2026-12-17", "end_date": None,
                         "enabled": True, "offset_minutes": 10}]},
            {"event": second, "attachments": [], "alarms": []},
        ]
        payload, warnings = build_multi_share_payload(items)
        check("여러 일정 페이로드 버전·건수",
              payload["version"] == 2 and len(payload["events"]) == 2
              and warnings == [])
        restored = parse_share_payload(payload_to_json(payload))
        entries = payload_entries(restored)
        check("여러 일정 왕복",
              [e["event"]["title"] for e in entries]
              == ["첫 일정", "둘째 일정"]
              and entries[0]["alarms"][0]["offset_minutes"] == 10
              and base64.b64decode(
                  entries[0]["attachments"][0]["data_base64"])
              == note.read_bytes())
        check("이전 버전 호환 필드",
              restored["event"]["title"] == "첫 일정")

        document, warnings = build_multi_share_html(
            items, title="일정 2개 공유")
        check("공유 페이지 일정 목록·전체 반영",
              "일정 목록" in document and "캘린더에 모두 반영" in document
              and "첫 일정" in document and "둘째 일정" in document)
        check("공유 페이지 개별 반영",
              document.count("이 일정만 캘린더에 반영") == 2)
        check("공유 페이지 보기 전용 옵션",
              "보기만 하기" in document and "보기 전용" in document)
        check("공유 페이지 ICS 포함",
              "휴대폰 캘린더용 ICS 받기" in document
              and document.count("BEGIN:VEVENT") == 2)
        check("공유 페이지 첨부 다운로드 유지",
              'download="자료.txt"' in document)
        from_html = parse_share_payload(document)
        check("공유 HTML에서 여러 일정 복원",
              len(payload_entries(from_html)) == 2)

        single, _ = build_share_html(first, [], [])
        check("단일 공유 반영·보기 전용·ICS",
              "캘린더에 반영" in single and "보기만 하기" in single
              and "휴대폰 캘린더용 ICS 받기" in single
              and single.count("BEGIN:VEVENT") == 1)
        check("단일 공유 페이로드 항목 1개",
              len(payload_entries(parse_share_payload(single))) == 1)


# ---------------------------------------------------------------------------
# RRULE 변환
# ---------------------------------------------------------------------------

def test_rrule_roundtrip():
    print("[RRULE 변환 왕복]")
    start = date(2026, 12, 16)  # 수요일
    cases = [
        ("weekly 요일 복수", make_rule(weekdays=[0, 2])),
        ("격주 weekly", make_rule(interval=2, weekdays=[1, 3])),
        ("평일 반복", make_rule(freq="weekdays", weekdays=[0, 1, 2, 3, 4])),
        ("매일", make_rule(freq="daily")),
        ("3일마다", make_rule(freq="daily", interval=3)),
        ("매월 같은 날짜", make_rule(freq="monthly")),
        ("매월 둘째 화요일", make_rule(freq="monthly", monthly_mode="nth",
                                    nth=2, weekday=1)),
        ("매월 마지막 금요일", make_rule(freq="monthly", monthly_mode="nth",
                                     nth=-1, weekday=4)),
        ("매년", make_rule(freq="yearly")),
        ("until 종료", make_rule(weekdays=[2], end_type="until",
                                 until="2027-01-31")),
        ("count 종료", make_rule(freq="daily", end_type="count", count=10)),
    ]
    for name, rule in cases:
        rrule = repeat_rule_to_rrule(rule, start)
        back = rrule_to_repeat_rule(rrule, start)
        check(f"{name}: {rrule}", back == rule)

    check("예시 형식과 일치",
          repeat_rule_to_rrule(
              make_rule(interval=2, weekdays=[0, 2], end_type="until",
                        until="2027-01-31"), start)
          == "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;UNTIL=20270131")
    check("monthly nth 형식",
          repeat_rule_to_rrule(make_rule(freq="monthly", monthly_mode="nth",
                                         nth=2, weekday=1), start)
          == "FREQ=MONTHLY;BYDAY=2TU")
    check("monthly 마지막 형식",
          repeat_rule_to_rrule(make_rule(freq="monthly", monthly_mode="nth",
                                         nth=-1, weekday=4), start)
          == "FREQ=MONTHLY;BYDAY=-1FR")
    check("weekdays 형식",
          repeat_rule_to_rrule(make_rule(freq="weekdays"), start)
          == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR")
    check("반복 없음 -> None", repeat_rule_to_rrule(None, start) is None)
    check("미지원 FREQ -> None",
          rrule_to_repeat_rule("FREQ=HOURLY;INTERVAL=2", start) is None)
    check("미지원 BYMONTH -> None",
          rrule_to_repeat_rule("FREQ=YEARLY;BYMONTH=1", start) is None)
    check("RRULE: 접두사 허용",
          rrule_to_repeat_rule("RRULE:FREQ=DAILY;COUNT=3", start)
          == make_rule(freq="daily", end_type="count", count=3))


# ---------------------------------------------------------------------------
# ICS 내보내기 / 가져오기
# ---------------------------------------------------------------------------

def test_ics_roundtrip():
    print("[ICS 왕복]")
    memo = "첫 줄, 쉼표; 세미콜론\n둘째 줄 \\ 백슬래시"
    events = [
        make_event(memo=memo, repeat_rule=make_rule(
            interval=2, weekdays=[0, 2], end_type="until",
            until="2027-01-31")),
        make_event(id=8, title="생일", date="2026-12-20", all_day=True,
                   start_time=None, end_time=None, memo="", location="",
                   category="", color="",
                   repeat_rule=make_rule(freq="yearly")),
        make_event(id=None, title="시간만 있는 일정", start_time="09:30",
                   end_time=None),
    ]
    ics = events_to_ics(events)
    check("CRLF 사용", "\r\n" in ics and ics.endswith("\r\n"))
    check("VCALENDAR/VEVENT 구조",
          "BEGIN:VCALENDAR" in ics and ics.count("BEGIN:VEVENT") == 3)
    check("종일은 VALUE=DATE", "DTSTART;VALUE=DATE:20261220" in ics)
    check("종일 DTEND는 다음 날", "DTEND;VALUE=DATE:20261221" in ics)
    check("시간 일정은 floating local", "DTSTART:20261216T100000" in ics)
    check("모든 줄 75옥텟 이하",
          all(len(line.encode("utf-8")) <= 75
              for line in ics.split("\r\n")))

    parsed = parse_ics(ics)
    check("개수 유지", len(parsed) == 3)
    first = parsed[0]
    check("제목 왕복", first["title"] == "치과 예약")
    check("날짜/시간 왕복", first["date"] == "2026-12-16"
          and first["start_time"] == "10:00" and first["end_time"] == "11:00")
    check("메모 줄바꿈/이스케이프 왕복", first["memo"] == memo)
    check("색상 왕복", first["color"] == "#fde68a")
    check("장소는 ICS로 내보내지 않음", "LOCATION:" not in ics)
    check("분류는 ICS CATEGORIES로 내보내고 되돌림",
          "CATEGORIES:" in ics and first["category"] == "병원")
    # 예전에 만든 ICS에 남아 있던 장소·분류도 읽을 때는 오류 없이 받아들인다.
    legacy_ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
                  "BEGIN:VEVENT\r\nDTSTART:20261216T100000\r\n"
                  "SUMMARY:엣날 일정\r\nLOCATION:대전 서구\r\n"
                  "CATEGORIES:병원\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    legacy = parse_ics(legacy_ics)
    check("옛 ICS의 장소/분류도 하위 호환 파싱",
          len(legacy) == 1 and legacy[0]["location"] == "대전 서구"
          and legacy[0]["category"] == "병원")
    check("반복 규칙 왕복", first["repeat_rule"] == events[0]["repeat_rule"])
    check("id 왕복", first["id"] == 7)
    second = parsed[1]
    check("종일 왕복", second["all_day"] is True
          and second["start_time"] is None and second["date"] == "2026-12-20")
    check("매년 반복 왕복", second["repeat_rule"] == make_rule(freq="yearly"))
    check("종료 시간 없음 왕복", parsed[2]["end_time"] is None)

    # 긴 한글 메모: 줄 접기가 UTF-8을 깨지 않고 왕복되는지
    long_memo = "아주 긴 메모입니다. " * 30
    parsed = parse_ics(events_to_ics([make_event(memo=long_memo)]))
    check("긴 메모 줄 접기 왕복", parsed[0]["memo"] == long_memo)


def test_parse_ics_external():
    print("[ICS 외부 형식 파싱]")
    text = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
        "UID:abc-123@google.com\r\n"
        "DTSTART:20261216T010000Z\r\n"          # UTC 01:00 -> KST 10:00
        "DTEND:20261216T020000Z\r\n"
        "SUMMARY:UTC 일정\r\n"
        "END:VEVENT\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:xyz\r\n"
        "DTSTART;TZID=America/New_York:20261216T090000\r\n"  # TZID 무시
        "DURATION:PT1H30M\r\n"
        "SUMMARY:TZID 일정\r\n"
        "RRULE:FREQ=MONTHLY;BYDAY=-1FR;COUNT=6\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n")
    parsed = parse_ics(text)
    check("UTC(Z)는 KST +9 변환", parsed[0]["date"] == "2026-12-16"
          and parsed[0]["start_time"] == "10:00"
          and parsed[0]["end_time"] == "11:00")
    check("외부 UID 유지", parsed[0]["id"] == "abc-123@google.com")
    check("TZID는 현지시간 취급", parsed[1]["start_time"] == "09:00")
    check("DURATION으로 종료 시각 계산", parsed[1]["end_time"] == "10:30")
    check("RRULE -> repeat_rule",
          parsed[1]["repeat_rule"] == make_rule(
              freq="monthly", monthly_mode="nth", nth=-1, weekday=4,
              end_type="count", count=6))
    check("빈 입력 -> []", parse_ics("") == [])


# ---------------------------------------------------------------------------
# 날씨
# ---------------------------------------------------------------------------

_SAMPLE_PAYLOAD = {
    "latitude": 36.35,
    "longitude": 127.38,
    "daily": {
        "time": ["2026-12-16", "2026-12-17", "2026-12-18"],
        "weather_code": [0, 61, 71],
        "temperature_2m_max": [8.5, 6.0, 2.3],
        "temperature_2m_min": [-2.1, 1.0, -4.0],
    },
}


def test_weather_parse_and_label():
    print("[날씨 파싱/라벨]")
    days = parse_forecast(_SAMPLE_PAYLOAD)
    check("샘플 payload 파싱", days == {
        "2026-12-16": {"code": 0, "tmax": 8.5, "tmin": -2.1},
        "2026-12-17": {"code": 61, "tmax": 6.0, "tmin": 1.0},
        "2026-12-18": {"code": 71, "tmax": 2.3, "tmin": -4.0},
    })
    check("깨진 payload -> {}", parse_forecast({}) == {}
          and parse_forecast(None) == {} and parse_forecast({"daily": {}}) == {})

    check("맑음 라벨", weather_label(0) == ("☀️", "맑음"))
    check("흐림 라벨", weather_label(3)[1] == "흐림")
    check("안개 라벨", weather_label(45)[1] == "안개")
    check("비 라벨", "비" in weather_label(63)[1])
    check("눈 라벨", "눈" in weather_label(73)[1])
    check("뇌우 라벨", weather_label(95)[1] == "뇌우")
    check("모르는 코드", weather_label(999)[1] == "알 수 없음")


class _FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_weather_fetch():
    print("[날씨 조회 (네트워크 흉내)]")
    captured = {}

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        return _FakeResponse(_SAMPLE_PAYLOAD)

    with mock.patch.object(weather, "urlopen", fake_urlopen):
        days = fetch_forecast(36.35, 127.38)
    check("fetch 성공 시 파싱 결과", days["2026-12-16"]["code"] == 0)
    check("요청 URL 형식", "api.open-meteo.com/v1/forecast" in captured["url"]
          and "latitude=36.35" in captured["url"]
          and "daily=weather_code" in captured["url"]
          and "timezone=Asia%2FSeoul" in captured["url"]
          and "forecast_days=16" in captured["url"])

    # 잘못된 좌표/주소 흉내: 서버 오류/연결 실패 시 예외 없이 {}
    with mock.patch.object(weather, "urlopen",
                           side_effect=OSError("연결 실패")):
        check("fetch 실패 시 {}", fetch_forecast(999.0, 999.0) == {})
        check("geocode 실패 시 None", geocode("없는도시") is None)

    geo_payload = {"results": [{
        "name": "대전광역시", "latitude": 36.3511, "longitude": 127.385,
        "admin1": "대전광역시", "country": "대한민국"}]}
    with mock.patch.object(weather, "urlopen",
                           lambda request, timeout=None:
                           _FakeResponse(geo_payload)):
        result = geocode("대전")
    check("geocode 결과", result == (36.3511, 127.385, "대전광역시, 대한민국"))

    with mock.patch.object(weather, "urlopen",
                           lambda request, timeout=None: _FakeResponse({})):
        check("geocode 결과 없음 -> None", geocode("없는도시") is None)


def test_weather_cache():
    print("[날씨 캐시]")
    days = parse_forecast(_SAMPLE_PAYLOAD)
    with tempfile.TemporaryDirectory() as tmp:
        cache_path = Path(tmp) / "sub" / "weather.json"
        check("없는 캐시 -> {}", load_weather_cache(cache_path) == {})

        save_weather_cache(cache_path, days, 36.35, 127.38)
        loaded = load_weather_cache(cache_path)
        check("캐시 저장/로드 왕복", loaded["days"] == days
              and loaded["lat"] == 36.35 and loaded["lon"] == 127.38
              and "fetched_at" in loaded)
        check("임시파일이 남지 않음",
              list(cache_path.parent.glob("*.tmp")) == [])

        cache_path.write_text("{깨진 json", encoding="utf-8")
        check("깨진 캐시 -> {}", load_weather_cache(cache_path) == {})

        # 신선한 캐시: 네트워크를 타지 않는다
        save_weather_cache(cache_path, days, 36.35, 127.38)
        with mock.patch.object(weather, "fetch_forecast",
                               side_effect=AssertionError("호출되면 안 됨")):
            check("신선한 캐시 사용", get_weather(36.35, 127.38, cache_path)
                  == days)

        # 오래된 캐시 + fetch 성공: 새 값으로 교체하고 캐시도 갱신
        stale = {
            "fetched_at": (datetime.now(timezone.utc)
                           - timedelta(hours=24)).isoformat(),
            "lat": 36.35, "lon": 127.38,
            "days": {"2026-12-15": {"code": 3, "tmax": 1.0, "tmin": -1.0}},
        }
        cache_path.write_text(json.dumps(stale), encoding="utf-8")
        with mock.patch.object(weather, "fetch_forecast", return_value=days):
            check("오래된 캐시는 새로 조회",
                  get_weather(36.35, 127.38, cache_path) == days)
        check("조회 후 캐시 갱신", load_weather_cache(cache_path)["days"] == days)

        # 오래된 캐시 + fetch 실패: 오래된 캐시라도 반환
        cache_path.write_text(json.dumps(stale), encoding="utf-8")
        with mock.patch.object(weather, "fetch_forecast", return_value={}):
            check("fetch 실패 시 오래된 캐시 반환",
                  get_weather(36.35, 127.38, cache_path) == stale["days"])
            check("위치가 다르면 오래된 캐시도 안 씀",
                  get_weather(37.56, 126.97, cache_path) == {})

        # 캐시 없음 + fetch 실패: {}
        missing = Path(tmp) / "none.json"
        with mock.patch.object(weather, "fetch_forecast", return_value={}):
            check("캐시 없고 fetch 실패 -> {}",
                  get_weather(36.35, 127.38, missing) == {})


def main():
    test_share_text()
    test_hour_format_and_category_share()
    test_share_html()
    test_share_import_roundtrip()
    test_multi_share()
    test_rrule_roundtrip()
    test_ics_roundtrip()
    test_parse_ics_external()
    test_weather_parse_and_label()
    test_weather_fetch()
    test_weather_cache()
    print(f"\n전부 통과: {PASS}개 검사")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
