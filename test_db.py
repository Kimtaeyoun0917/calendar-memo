"""db.py 단독 테스트 (PyQt6 불필요). 실행: python test_db.py"""

import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path

from db import (Alarm, Event, Store, alarm_due_on, due_occurrence,
                event_from_dict, event_to_dict, next_occurrence, occurs_on)

PASS = 0


def check(name, condition):
    global PASS
    assert condition, f"실패: {name}"
    PASS += 1
    print(f"  ok - {name}")


def make_alarm(repeat, start, end=None, alarm_time=time(9, 0),
               created=None, enabled=True):
    return Alarm(id=1, event_id=1, alarm_time=alarm_time,
                 repeat_type=repeat, start_date=start, end_date=end,
                 enabled=enabled, created_at=created)


def test_alarm_due_on():
    print("[alarm_due_on]")
    d = date(2026, 12, 16)
    check("once: 그날만", alarm_due_on(make_alarm("once", d), d))
    check("once: 다음날 아님",
          not alarm_due_on(make_alarm("once", d), d + timedelta(days=1)))
    check("daily: 시작 전 아님",
          not alarm_due_on(make_alarm("daily", d), d - timedelta(days=1)))
    check("daily: 시작일", alarm_due_on(make_alarm("daily", d), d))
    check("daily: 한 달 뒤도",
          alarm_due_on(make_alarm("daily", d), d + timedelta(days=30)))
    check("daily+종료일: 종료 후 아님",
          not alarm_due_on(make_alarm("daily", d, d + timedelta(days=2)),
                           d + timedelta(days=3)))
    check("period: 기간 안",
          alarm_due_on(make_alarm("period", d, d + timedelta(days=4)),
                       d + timedelta(days=2)))
    check("period: 마지막 날",
          alarm_due_on(make_alarm("period", d, d + timedelta(days=4)),
                       d + timedelta(days=4)))
    check("period: 기간 후 아님",
          not alarm_due_on(make_alarm("period", d, d + timedelta(days=4)),
                           d + timedelta(days=5)))
    check("비활성 알람은 안 울림",
          not alarm_due_on(make_alarm("daily", d, enabled=False), d))


def test_due_occurrence():
    print("[due_occurrence]")
    from db import AlarmFire
    today = date(2026, 12, 16)
    alarm = make_alarm("daily", today - timedelta(days=10),
                       created=datetime(2026, 12, 1, 12, 0))

    check("시각 전에는 안 울림",
          due_occurrence(alarm, datetime(2026, 12, 16, 8, 59), []) is None)
    check("시각 되면 울림",
          due_occurrence(alarm, datetime(2026, 12, 16, 9, 0), []) == today)
    check("늦게 켜도 그날은 울림",
          due_occurrence(alarm, datetime(2026, 12, 16, 21, 30), []) == today)

    fired = [AlarmFire(1, today, fired_at=datetime(2026, 12, 16, 9, 0),
                       acknowledged=True)]
    check("이미 울린 날은 중복 방지",
          due_occurrence(alarm, datetime(2026, 12, 16, 10, 0), fired)
          is None)

    snoozed = [AlarmFire(1, today, fired_at=datetime(2026, 12, 16, 9, 0),
                         snooze_until=datetime(2026, 12, 16, 9, 10))]
    check("스누즈 시간 전에는 안 울림",
          due_occurrence(alarm, datetime(2026, 12, 16, 9, 5), snoozed)
          is None)
    check("스누즈 시간 되면 다시 울림",
          due_occurrence(alarm, datetime(2026, 12, 16, 9, 10), snoozed)
          == today)

    # 자정을 넘긴 스누즈
    late = [AlarmFire(1, today, fired_at=datetime(2026, 12, 16, 23, 55),
                      snooze_until=datetime(2026, 12, 17, 0, 5))]
    check("자정 넘긴 스누즈도 울림",
          due_occurrence(alarm, datetime(2026, 12, 17, 0, 6), late)
          == today)

    # 만든 시각보다 이른 occurrence 방지
    new_alarm = make_alarm("daily", today,
                           created=datetime(2026, 12, 16, 15, 0))
    check("오늘 만든 매일 알람이 만들자마자 안 울림",
          due_occurrence(new_alarm, datetime(2026, 12, 16, 15, 1), [])
          is None)
    check("내일은 정상적으로 울림",
          due_occurrence(new_alarm, datetime(2026, 12, 17, 9, 0), [])
          == date(2026, 12, 17))

    # 기간 알람 종료 후
    period = make_alarm("period", today, today + timedelta(days=2),
                        created=datetime(2026, 12, 1, 12, 0))
    check("기간 끝나면 안 울림",
          due_occurrence(period, datetime(2026, 12, 19, 9, 30), []) is None)
    check("기간 마지막 날 울림",
          due_occurrence(period, datetime(2026, 12, 18, 9, 30), [])
          == date(2026, 12, 18))


def test_store():
    print("[Store CRUD]")
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp))
        day = date(2026, 12, 16)

        ev = Event(None, "회의", day, time(10, 0), time(11, 0),
                   False, "자료 준비")
        store.add_event(ev)
        check("일정 추가 후 id 부여", ev.id is not None)
        check("날짜별 조회", len(store.events_on(day)) == 1)
        check("다른 날짜엔 없음",
              len(store.events_on(day + timedelta(days=1))) == 0)

        ev2 = Event(None, "종일 행사", day, all_day=True)
        store.add_event(ev2)
        events = store.events_on(day)
        check("종일 일정이 먼저 정렬", events[0].title == "종일 행사")

        ev.title = "회의(변경)"
        store.update_event(ev)
        check("일정 수정", store.get_event(ev.id).title == "회의(변경)")

        between = store.events_between(date(2026, 12, 1), date(2026, 12, 31))
        check("월 단위 조회", len(between[day]) == 2)

        # 첨부파일
        src = Path(tmp) / "캡처.png"
        src.write_bytes(b"\x89PNG fake")
        att = store.add_attachment(ev.id, src)
        check("이미지 첨부 판정", att.is_image)
        check("첨부파일 복사됨", store.attachment_path(att).exists())
        doc = Path(tmp) / "문서.pdf"
        doc.write_bytes(b"%PDF fake")
        att2 = store.add_attachment(ev.id, doc)
        check("일반 파일 첨부", not att2.is_image)
        check("첨부 목록 2개", len(store.list_attachments(ev.id)) == 2)

        store.delete_attachment(att2.id)
        check("첨부 삭제 시 실물도 삭제",
              not store.attachment_path(att2).exists())

        # 알람 저장/교체/삭제
        alarm = Alarm(None, ev.id, time(9, 30), "period",
                      day, day + timedelta(days=6))
        store.set_alarm(alarm)
        loaded = store.get_alarm(ev.id)
        check("알람 저장", loaded is not None
              and loaded.repeat_type == "period"
              and loaded.alarm_time == time(9, 30))

        store.set_alarm(Alarm(None, ev.id, time(8, 0), "daily", day))
        loaded = store.get_alarm(ev.id)
        check("알람 교체(일정당 1개)",
              loaded.alarm_time == time(8, 0)
              and len(store.list_alarms()) == 1)

        # due_alarms 통합: created_at 을 과거로 돌려 오늘 울리게 한다
        store.conn.execute(
            "UPDATE alarms SET created_at='2026-12-01T00:00:00'")
        store.conn.commit()
        due = store.due_alarms(datetime(2026, 12, 16, 8, 5))
        check("울릴 알람 감지", len(due) == 1 and due[0][1] == day)

        store.record_fire(due[0][0].id, day, datetime(2026, 12, 16, 8, 5))
        check("기록 후 중복 감지 없음",
              store.due_alarms(datetime(2026, 12, 16, 8, 6)) == [])

        store.snooze(due[0][0].id, day, minutes=10)
        fires = store.list_fires(due[0][0].id)
        check("스누즈 기록", fires[0].snooze_until is not None)
        # 스누즈 만료 시점 이후로 검사 (실제 현재 시각 기준 +11분)
        later = datetime.now() + timedelta(minutes=11)
        due2 = store.due_alarms(later)
        check("스누즈 만료 후 재감지", len(due2) == 1)

        store.acknowledge(due[0][0].id, day)
        # 매일 알람이라 검사 시점이 다음 날이면 그날 발생분이 잡힐 수
        # 있다. 확인한 발생일(day)이 다시 잡히지 않는지만 본다.
        check("확인 후 재감지 없음",
              all(occ != day
                  for _alarm, occ in store.due_alarms(later)))

        # 삭제는 휴지통 이동 (첨부·알람 유지, 목록에서만 사라짐)
        stored = store.attachment_path(att)
        store.delete_event(ev.id)
        check("삭제하면 휴지통으로", store.get_event(ev.id) is not None
              and store.get_event(ev.id).deleted_at is not None)
        check("휴지통 항목은 날짜 목록에 없음",
              all(e.id != ev.id for e in store.events_on(day)))
        check("휴지통에서도 첨부 실물 유지", stored.exists())
        check("휴지통 일정의 알람은 안 울림",
              store.due_alarms(datetime(2026, 12, 16, 8, 5)) == [])
        check("휴지통 목록", [e.id for e in store.list_trash()] == [ev.id])

        store.restore_event(ev.id)
        check("복원하면 다시 보임",
              any(e.id == ev.id for e in store.events_on(day)))
        check("복원 후 휴지통 비어 있음", store.list_trash() == [])

        # 영구 삭제 시 첨부·알람 함께 삭제
        store.delete_event(ev.id)
        store.purge_event(ev.id)
        check("영구 삭제", store.get_event(ev.id) is None)
        check("영구 삭제 시 첨부 실물 제거", not stored.exists())
        check("영구 삭제 시 알람 제거", store.get_alarm(ev.id) is None)
        store.close()


def test_recurrence():
    print("[반복 일정]")
    base = Event(None, "주간 회의", date(2026, 12, 16),
                 repeat_type="weekly")  # 수요일
    check("매주: 같은 요일", occurs_on(base, date(2026, 12, 23)))
    check("매주: 다른 요일 아님", not occurs_on(base, date(2026, 12, 24)))
    check("매주: 시작 전 아님", not occurs_on(base, date(2026, 12, 9)))

    monthly = Event(None, "월급날", date(2026, 1, 31),
                    repeat_type="monthly")
    check("매월: 31일 있는 달", occurs_on(monthly, date(2026, 3, 31)))
    check("매월: 31일 없는 달은 건너뜀",
          not occurs_on(monthly, date(2026, 2, 28)))

    yearly = Event(None, "생일", date(2020, 2, 29), repeat_type="yearly")
    check("매년: 윤년 2/29", occurs_on(yearly, date(2028, 2, 29)))
    check("매년: 평년엔 없음", not occurs_on(yearly, date(2027, 2, 28)))

    limited = Event(None, "기간 반복", date(2026, 12, 16),
                    repeat_type="weekly",
                    repeat_until=date(2026, 12, 31))
    check("종료일 지나면 없음", not occurs_on(limited, date(2027, 1, 6)))
    check("다음 발생일", next_occurrence(base, date(2026, 12, 17))
          == date(2026, 12, 23))
    check("종료 후 다음 발생일 없음",
          next_occurrence(limited, date(2027, 1, 1)) is None)

    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp))
        ev = Event(None, "수영 강습", date(2026, 12, 16), time(15, 0),
                   repeat_type="weekly", color="#bbf7d0")
        store.add_event(ev)
        check("색상·반복 저장", store.get_event(ev.id).color == "#bbf7d0"
              and store.get_event(ev.id).repeat_type == "weekly")
        between = store.events_between(date(2026, 12, 1),
                                       date(2026, 12, 31))
        days = sorted(d for d, evs in between.items()
                      if any(e.id == ev.id for e in evs))
        check("월 조회에 반복 확장 (12/16, 23, 30)",
              days == [date(2026, 12, 16), date(2026, 12, 23),
                       date(2026, 12, 30)])
        check("발생일 날짜로 표시",
              store.events_on(date(2026, 12, 23))[0].date
              == date(2026, 12, 23))
        store.close()


def test_delete_occurrence():
    print("[반복 일정 삭제: 이 일정만 / 이후 모두 / 전체]")
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp))
        ev = Event(None, "매일 약", date(2026, 12, 16),
                   repeat_rule={"freq": "daily", "interval": 1,
                                "end_type": "never"})
        store.add_event(ev)
        check("시작일 발생",
              occurs_on(store.get_event(ev.id), date(2026, 12, 16)))

        # 1) 이 일정만 삭제 (건너뛰기)
        store.delete_occurrence(ev.id, date(2026, 12, 18), "one")
        reloaded = store.get_event(ev.id)
        check("이 일정만 삭제: 그 날짜만 빠짐",
              not occurs_on(reloaded, date(2026, 12, 18))
              and occurs_on(reloaded, date(2026, 12, 17))
              and occurs_on(reloaded, date(2026, 12, 19)))
        check("이 일정만 삭제: 건너뛴 날짜 기록",
              reloaded.excluded_dates == ["2026-12-18"])
        check("이 일정만 삭제: 휴지통 아님", reloaded.deleted_at is None)
        check("이 일정만 삭제: 월 조회에서도 빠짐",
              not any(e.id == ev.id for e in
                      store.events_on(date(2026, 12, 18))))
        check("이 일정만 삭제: 다음 날은 그대로",
              any(e.id == ev.id for e in
                  store.events_on(date(2026, 12, 19))))

        # 2) 이 일정 이후 모두 삭제
        store.delete_occurrence(ev.id, date(2026, 12, 20), "following")
        reloaded = store.get_event(ev.id)
        check("이후 모두 삭제: 그 전날까지 유지",
              occurs_on(reloaded, date(2026, 12, 19))
              and not occurs_on(reloaded, date(2026, 12, 20))
              and not occurs_on(reloaded, date(2027, 1, 10)))
        check("이후 모두 삭제: 종료 조건이 날짜까지로 바뀜",
              reloaded.repeat_rule.get("end_type") == "until"
              and reloaded.repeat_rule.get("until") == "2026-12-19")

        # 3) 횟수(count) 규칙: 남는 횟수로 다시 계산
        ev2 = Event(None, "3일마다 5회", date(2026, 12, 16),
                    repeat_rule={"freq": "daily", "interval": 3,
                                 "end_type": "count", "count": 5})
        store.add_event(ev2)
        # 발생일: 12/16, 19, 22, 25, 28
        store.delete_occurrence(ev2.id, date(2026, 12, 22), "following")
        r2 = store.get_event(ev2.id)
        check("count 규칙: 남는 횟수 2회로 조정",
              r2.repeat_rule.get("count") == 2)
        check("count 규칙: 12/19 유지, 12/22부터 없음",
              occurs_on(r2, date(2026, 12, 19))
              and not occurs_on(r2, date(2026, 12, 22))
              and not occurs_on(r2, date(2026, 12, 28)))

        # 4) 첫 회차부터 '이후 모두 삭제' -> 전체 삭제
        ev3 = Event(None, "첫 회차부터", date(2026, 12, 16),
                    repeat_type="weekly")
        store.add_event(ev3)
        store.delete_occurrence(ev3.id, date(2026, 12, 16), "following")
        check("첫 회차부터 이후 삭제 -> 전체 휴지통",
              store.get_event(ev3.id).deleted_at is not None)

        # 5) 구버전 repeat_type 반복
        ev4 = Event(None, "옛 반복", date(2026, 12, 16),
                    repeat_type="weekly")
        store.add_event(ev4)
        store.delete_occurrence(ev4.id, date(2026, 12, 23), "one")
        r4 = store.get_event(ev4.id)
        check("구버전 반복: 한 회차 건너뛰기",
              not occurs_on(r4, date(2026, 12, 23))
              and occurs_on(r4, date(2026, 12, 30)))
        store.delete_occurrence(ev4.id, date(2027, 1, 6), "following")
        r4 = store.get_event(ev4.id)
        check("구버전 반복: 이후 모두 삭제",
              not occurs_on(r4, date(2027, 1, 6))
              and r4.repeat_until == date(2027, 1, 5))

        # 6) 관련 일정 모두 삭제 -> 휴지통
        ev5 = Event(None, "전체 삭제", date(2026, 12, 16),
                    repeat_type="weekly")
        store.add_event(ev5)
        store.delete_occurrence(ev5.id, date(2026, 12, 23), "all")
        check("관련 일정 모두 삭제 -> 휴지통",
              store.get_event(ev5.id).deleted_at is not None)

        # 7) 직렬화(백업·공유 호환) 왕복
        d = event_to_dict(store.get_event(ev.id))
        check("excluded_dates 직렬화 포함",
              d.get("excluded_dates") == ["2026-12-18"])
        roundtrip = event_from_dict(d)
        check("excluded_dates 직렬화 왕복",
              roundtrip.excluded_dates == ["2026-12-18"])
        store.close()


def test_trash_search_backup():
    print("[휴지통/검색/백업]")
    import zipfile
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp))
        a = Event(None, "병원 예약", date(2026, 12, 20),
                  memo="진료 링크 https://example.com/a")
        b = Event(None, "병원비 정산", date(2026, 12, 21), memo="영수증")
        c = Event(None, "장보기", date(2026, 12, 22), memo="병원 근처 마트")
        for ev in (a, b, c):
            store.add_event(ev)
        src = Path(tmp) / "사진.png"
        src.write_bytes(b"\x89PNG fake")
        store.add_attachment(a.id, src)

        check("검색: 제목+메모", len(store.search_events("병원")) == 3)
        check("검색: 메모만 일치", len(store.search_events("영수증")) == 1)
        check("검색: 빈 검색어", store.search_events("  ") == [])
        check("검색: %는 와일드카드 아님",
              store.search_events("%") == [])

        store.delete_event(b.id)
        check("검색: 기본은 휴지통 제외",
              len(store.search_events("병원")) == 2)
        check("검색: 휴지통 포함 선택",
              len(store.search_events("병원", include_trash=True)) == 3)

        store.delete_event(c.id)
        check("휴지통 비우기 개수", store.empty_trash() == 2)
        check("비운 뒤 복원 불가", store.get_event(b.id) is None)
        check("남은 일정 유지", store.get_event(a.id) is not None)

        dest = Path(tmp) / "backup.zip"
        store.backup_zip(dest)
        names = zipfile.ZipFile(dest).namelist()
        check("백업 zip에 DB 포함", "calendar.db" in names)
        check("백업 zip에 첨부 포함",
              any(n.startswith("attachments/") for n in names))
        store.close()


def test_holidays_and_links():
    print("[공휴일/링크]")
    from holidays import holiday_name
    from textutil import find_urls, linkify_html
    check("2026 설날", holiday_name(date(2026, 2, 17)) == "설날")
    check("2026 노동절 공휴일", holiday_name(date(2026, 5, 1)) == "노동절")
    check("2026 제헌절 공휴일", holiday_name(date(2026, 7, 17)) == "제헌절")
    check("2027 설날 대체공휴일",
          holiday_name(date(2027, 2, 9)) == "대체공휴일(설날)")
    check("평일은 공휴일 아님", holiday_name(date(2026, 12, 16)) is None)

    urls = find_urls("링크 https://example.com/path. 그리고 www.naver.com 확인")
    check("URL 2개 감지", len(urls) == 2)
    check("문장 끝 마침표 제외", urls[0][2] == "https://example.com/path")
    check("www는 https로", urls[1][2] == "https://www.naver.com")
    html = linkify_html("<b>주의</b> https://example.com\n다음 줄")
    check("HTML 이스케이프", "&lt;b&gt;" in html)
    check("링크 태그 생성", '<a href="https://example.com">' in html)
    check("줄바꿈 변환", "<br>" in html)

    from textutil import title_from_memo
    check("메모 첫 줄이 제목",
          title_from_memo("첫 줄 제목\n둘째 줄 본문") == "첫 줄 제목")
    check("빈 줄은 건너뛴 제목",
          title_from_memo("\n  \n둘째 줄") == "둘째 줄")
    long_title = title_from_memo("가" * 100)
    check("긴 메모는 앞부분만 잘라 제목으로",
          long_title.endswith("…") and len(long_title) == 81)
    check("빈 메모는 빈 제목", title_from_memo("   \n ") == "")


def test_holiday_updates():
    print("[공휴일 자동 업데이트]")
    import holidays as holiday_module
    from holidays import (
        HolidayCache,
        apply_fetched_holidays,
        cache_is_stale,
        load_cached_holidays,
        merge_holidays,
        parse_hyuilmoa_payload,
        parse_nager_payload,
        read_holiday_cache,
        reset_holidays,
        update_holiday_cache,
        write_holiday_cache,
    )

    # 2026-12-16에 실제 Hyuilmoa 2027 응답에서 확인한 항목들이다.
    hyuilmoa_sample = {
        "country": "KR",
        "checkedAt": "2026-11-05",
        "year": 2027,
        "holidays": [
            {"date": "2027-01-01", "name": "신정", "type": "public"},
            {"date": "2027-02-06", "name": "설날 연휴", "type": "public"},
            {"date": "2027-02-07", "name": "설날", "type": "public"},
            {"date": "2027-02-08", "name": "설날 연휴", "type": "public"},
            {"date": "2027-02-09", "name": "대체공휴일(설날)",
             "type": "substitute"},
            {"date": "2027-03-01", "name": "3·1절", "type": "public"},
            {"date": "2027-05-01", "name": "노동절", "type": "public"},
            {"date": "2027-05-03", "name": "대체공휴일(노동절)",
             "type": "substitute"},
            {"date": "2027-05-05", "name": "어린이날", "type": "public"},
            {"date": "2027-05-13", "name": "부처님오신날",
             "type": "public"},
            {"date": "2027-06-06", "name": "현충일", "type": "public"},
            {"date": "2027-07-17", "name": "제헌절", "type": "public"},
            {"date": "2027-07-19", "name": "대체공휴일(제헌절)",
             "type": "substitute"},
        ],
    }
    parsed_hyuilmoa = parse_hyuilmoa_payload(hyuilmoa_sample, 2027)
    check("Hyuilmoa 실제 응답 파싱",
          parsed_hyuilmoa[date(2027, 2, 7)] == "설날"
          and parsed_hyuilmoa[date(2027, 5, 3)]
          == "대체공휴일(노동절)")
    check("Hyuilmoa 3·1절 이름 정규화",
          parsed_hyuilmoa[date(2027, 3, 1)] == "삼일절")

    # 2026-12-16에 실제 Nager.Date 2027/KR 응답에서 확인한 항목들이다.
    # 원래 날짜(5/1, 7/17 등)가 빠지고 대체 날짜에 원래 이름이 붙는다.
    nager_sample = [
        {"date": "2027-01-01", "localName": "새해",
         "name": "New Year's Day", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-02-06", "localName": "설날",
         "name": "Lunar New Year", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-02-09", "localName": "설날",
         "name": "Lunar New Year", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-02-08", "localName": "설날",
         "name": "Lunar New Year", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-03-01", "localName": "3·1절",
         "name": "Independence Movement Day", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-05-03", "localName": "노동절",
         "name": "Labour Day", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-05-05", "localName": "어린이날",
         "name": "Children's Day", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-05-13", "localName": "부처님 오신 날",
         "name": "Buddha's Birthday", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-06-06", "localName": "현충일",
         "name": "Memorial Day", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-07-19", "localName": "제헌절",
         "name": "Constitution Day", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-08-16", "localName": "광복절",
         "name": "Liberation Day", "countryCode": "KR",
         "global": True, "types": ["Public"]},
        {"date": "2027-12-27", "localName": "크리스마스",
         "name": "Christmas Day", "countryCode": "KR",
         "global": True, "types": ["Public"]},
    ]
    parsed_nager = parse_nager_payload(nager_sample, 2027)
    check("Nager 실제 응답 파싱·이름 정규화",
          parsed_nager[date(2027, 1, 1)] == "신정"
          and parsed_nager[date(2027, 5, 13)] == "부처님오신날")
    check("Nager 고정 공휴일 대체일 추론",
          parsed_nager[date(2027, 5, 3)] == "대체공휴일(노동절)"
          and parsed_nager[date(2027, 7, 19)] == "대체공휴일(제헌절)"
          and parsed_nager[date(2027, 12, 27)] == "대체공휴일(성탄절)")

    merged = merge_holidays({
        date(2028, 1, 1): "신정",
        date(2026, 6, 3): "온라인 이름",
    })
    check("병합: 온라인 미래 연도 추가",
          merged[date(2028, 1, 1)] == "신정")
    check("병합: 내장 선거일 유지",
          merged[date(2026, 6, 3)] == "전국동시지방선거일")

    now = datetime(2027, 1, 15, 9, 0)
    fresh = HolidayCache(
        holidays={date(2027, 1, 1): "신정"},
        updated_at=now - timedelta(days=29),
        years=[2027, 2028],
    )
    old = HolidayCache(
        holidays={date(2027, 1, 1): "신정"},
        updated_at=now - timedelta(days=30),
        years=[2027, 2028],
    )
    check("캐시 신선도: 29일은 유지",
          not cache_is_stale(fresh, now=now, years=[2027, 2028]))
    check("캐시 신선도: 30일은 업데이트",
          cache_is_stale(old, now=now, years=[2027, 2028]))
    check("캐시 신선도: 필요한 연도 누락",
          cache_is_stale(fresh, now=now, years=[2027, 2029]))
    check("캐시 신선도: 캐시 없음",
          cache_is_stale(None, now=now, years=[2027, 2028]))

    with tempfile.TemporaryDirectory() as tmp:
        cache_path = Path(tmp) / "holidays_cache.json"

        def fake_fetcher(url):
            if "hyuilmoa.com" in url:
                return hyuilmoa_sample
            raise OSError("network down")

        result = update_holiday_cache(
            cache_path,
            years=[2027],
            fetcher=fake_fetcher,
            now=now,
            apply=True,
        )
        check("한 소스 실패해도 다른 소스로 업데이트", result.success)
        check("업데이트 소스 기록", result.sources == ["Hyuilmoa"])
        check("캐시 파일 저장", cache_path.exists())
        loaded = read_holiday_cache(cache_path)
        check("캐시 다시 읽기", loaded is not None
              and loaded.updated_at == now
              and loaded.holidays[date(2027, 7, 17)] == "제헌절")
        check("업데이트 후에도 내장 선거일 유지",
              holiday_module.holiday_name(date(2026, 6, 3))
              == "전국동시지방선거일")

        before = cache_path.read_bytes()

        def failing_fetcher(_url):
            raise OSError("offline")

        failed = update_holiday_cache(
            cache_path,
            years=[2027],
            fetcher=failing_fetcher,
            now=now + timedelta(days=40),
        )
        check("네트워크 실패 시 실패 결과 반환", not failed.success)
        check("네트워크 실패 시 기존 캐시 보존",
              cache_path.read_bytes() == before)
        check("네트워크 실패 시 기존 표시 데이터 유지",
              holiday_module.holiday_name(date(2027, 7, 19))
              == "대체공휴일(제헌절)")

        # 깨진 캐시는 앱을 죽이지 않고 내장 데이터로 폴백한다.
        cache_path.write_text("{broken", encoding="utf-8")
        check("깨진 캐시는 무시", load_cached_holidays(cache_path) is None)
        check("깨진 캐시 후 내장 데이터 폴백",
              holiday_module.holiday_name(date(2026, 5, 1)) == "노동절")

        # 직접 쓴 캐시도 적용할 수 있다.
        write_holiday_cache(cache_path, HolidayCache(
            holidays={date(2028, 5, 1): "노동절"},
            updated_at=now,
            years=[2028],
            sources=["test"],
        ))
        apply_fetched_holidays({date(2028, 5, 1): "노동절"})
        check("미래 연도 공휴일 적용",
              holiday_module.holiday_name(date(2028, 5, 1)) == "노동절")
        reset_holidays()


def test_migration():
    print("[옛 DB 마이그레이션]")
    import sqlite3
    with tempfile.TemporaryDirectory() as tmp:
        conn = sqlite3.connect(str(Path(tmp) / "calendar.db"))
        conn.executescript("""
            CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL, date TEXT NOT NULL,
                start_time TEXT, end_time TEXT,
                all_day INTEGER NOT NULL DEFAULT 0,
                memo TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            INSERT INTO events(title, date, created_at, updated_at)
            VALUES ('옛 일정', '2026-12-16', '2026-12-01', '2026-12-01');
        """)
        conn.commit()
        conn.close()
        store = Store(Path(tmp))
        events = store.events_on(date(2026, 12, 16))
        check("옛 일정 그대로 조회", len(events) == 1
              and events[0].title == "옛 일정")
        check("새 열 기본값", events[0].color == ""
              and events[0].repeat_type == "none"
              and events[0].deleted_at is None)
        store.close()


def test_autostart():
    print("[autostart]")
    import sys

    from autostart import (build_autostart_command, is_autostart_enabled,
                           set_autostart)

    check("exe 자동 실행 명령 (공백 경로 따옴표)",
          build_autostart_command(
              r"C:\Users\me\My Apps\CalendarMemo.exe", frozen=True)
          == r'"C:\Users\me\My Apps\CalendarMemo.exe" --minimized')
    check("스크립트 실행은 pythonw로",
          build_autostart_command(
              r"C:\Python312\python.exe",
              r"C:\apps\calendar-memo\main.py")
          == r'"C:\Python312\pythonw.exe" '
             r'"C:\apps\calendar-memo\main.py" --minimized')
    check("이미 pythonw면 그대로",
          build_autostart_command(
              r"C:\Python312\pythonw.exe", r"C:\apps\main.py")
          .startswith(r'"C:\Python312\pythonw.exe"'))
    if sys.platform != "win32":
        check("윈도우 아니면 자동 실행 조회 False",
              is_autostart_enabled() is False)
        ok, reason = set_autostart(True)
        check("윈도우 아니면 변경 실패 사유 반환", not ok and bool(reason))



def test_complex_repeat():
    print("[complex repeat]")
    from db import rule_occurs_on
    start = date(2026, 12, 16)  # 수요일
    # 매일, 3회까지
    rule = {"freq": "daily", "interval": 1, "end_type": "count",
            "count": 3}
    check("매일 3회: 1일차", rule_occurs_on(rule, start, start))
    check("매일 3회: 3일차", rule_occurs_on(
        rule, start, start + timedelta(days=2)))
    check("매일 3회: 4일차 없음", not rule_occurs_on(
        rule, start, start + timedelta(days=3)))
    # 이틀마다
    rule = {"freq": "daily", "interval": 2, "end_type": "never"}
    check("이틀마다: 다음날 없음", not rule_occurs_on(
        rule, start, start + timedelta(days=1)))
    check("이틀마다: 모레 있음", rule_occurs_on(
        rule, start, start + timedelta(days=2)))
    # 평일만 (2026-12-19 토, 20 일, 21 월)
    rule = {"freq": "weekdays", "interval": 1, "end_type": "never"}
    check("평일만: 토요일 없음",
          not rule_occurs_on(rule, start, date(2026, 12, 19)))
    check("평일만: 월요일 있음",
          rule_occurs_on(rule, start, date(2026, 12, 21)))
    # 매주 월·수
    rule = {"freq": "weekly", "interval": 1, "weekdays": [0, 2],
            "end_type": "never"}
    check("매주 월수: 다음 월요일",
          rule_occurs_on(rule, start, date(2026, 12, 21)))
    check("매주 월수: 화요일 없음",
          not rule_occurs_on(rule, start, date(2026, 12, 22)))
    # 격주 수요일
    rule = {"freq": "weekly", "interval": 2, "weekdays": [2],
            "end_type": "never"}
    check("격주: 다음 주 수요일 없음",
          not rule_occurs_on(rule, start, date(2026, 12, 23)))
    check("격주: 2주 뒤 수요일 있음",
          rule_occurs_on(rule, start, date(2026, 12, 30)))
    # 매월 둘째 화요일 (2027-01-12)
    rule = {"freq": "monthly", "interval": 1, "monthly_mode": "nth",
            "nth": 2, "weekday": 1, "end_type": "never"}
    check("매월 둘째 화요일",
          rule_occurs_on(rule, date(2026, 12, 8), date(2027, 1, 12)))
    check("매월 둘째 화요일 아님",
          not rule_occurs_on(rule, date(2026, 12, 8), date(2027, 1, 5)))
    # 매월 마지막 금요일 (2027-01-29)
    rule = {"freq": "monthly", "interval": 1, "monthly_mode": "nth",
            "nth": -1, "weekday": 4, "end_type": "never"}
    check("매월 마지막 금요일",
          rule_occurs_on(rule, date(2026, 12, 25), date(2027, 1, 29)))
    # until 종료
    rule = {"freq": "daily", "interval": 1, "end_type": "until",
            "until": "2026-12-18"}
    check("until: 종료일 포함",
          rule_occurs_on(rule, start, date(2026, 12, 18)))
    check("until: 종료일 다음 없음",
          not rule_occurs_on(rule, start, date(2026, 12, 19)))


def test_offset_alarms_and_fields():
    print("[offset alarms / category / location]")
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp))
        ev = Event(id=None, title="회의", date=date.today(),
                   start_time=time(23, 59), end_time=time(23, 59),
                   category="업무", location="회의실",
                   repeat_rule={"freq": "daily", "interval": 1,
                                "end_type": "never"})
        store.add_event(ev)
        loaded = store.get_event(ev.id)
        check("카테고리 저장", loaded.category == "업무")
        check("장소 저장", loaded.location == "회의실")
        check("반복 규칙 저장",
              loaded.repeat_rule and loaded.repeat_rule["freq"] == "daily")
        check("검색: 장소로 찾기",
              any(e.id == ev.id for e in store.search_events("회의실")))
        check("list_all_events", len(store.list_all_events()) == 1)

        # 오프셋 알람: 시작 23:59, 10분 전이면 23:49에 울려야 함.
        # created_at을 과거로 돌려 판정만 검증한다.
        store.set_alarms(ev.id, [
            Alarm(id=None, event_id=ev.id, alarm_time=time(23, 59),
                  offset_minutes=10),
            Alarm(id=None, event_id=ev.id, alarm_time=time(23, 59),
                  offset_minutes=0),
        ])
        alarms = store.get_alarms(ev.id)
        check("오프셋 알람 2개 저장", len(alarms) == 2)
        for alarm in alarms:
            store.conn.execute(
                "UPDATE alarms SET created_at=? WHERE id=?",
                ("2020-01-01T00:00:00", alarm.id))
        store.conn.commit()
        today = date.today()
        due = store.due_alarms(
            datetime.combine(today, time(23, 50)))
        check("10분 전 알람만 울림",
              len(due) == 1 and due[0][0].offset_minutes == 10)
        # 기록하면 중복으로 울리지 않는다
        store.record_fire(due[0][0].id, due[0][1],
                          datetime.combine(today, time(23, 50)))
        due2 = store.due_alarms(
            datetime.combine(today, time(23, 55)))
        check("기록 후 중복 없음", due2 == [])
        store.close()


def test_categories():
    print("[분류(카테고리) 목록·색·추가·수정·삭제]")
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp))
        names = [c.name for c in store.list_categories()]
        check("기본 분류 포함 (업무·회의·의회일정·개인)",
              all(n in names for n in ("업무", "회의", "의회일정", "개인")))
        colors = store.category_colors()
        check("분류마다 기본색 지정 + 서로 다름",
              all(colors[n].startswith("#")
                  for n in ("업무", "회의", "의회일정", "개인"))
              and len({colors[n]
                       for n in ("업무", "회의", "의회일정", "개인")}) == 4)
        new_id = store.add_category("출장", "#fecaca")
        check("분류 추가",
              store.get_category(new_id).name == "출장"
              and store.category_colors()["출장"] == "#fecaca")
        auto_id = store.add_category("병원")
        check("색 없이 추가하면 기본색 자동 지정",
              bool(store.get_category(auto_id).color))
        for bad in ("출장", "  ", ""):
            raised = False
            try:
                store.add_category(bad)
            except ValueError:
                raised = True
            check(f"잘못된 분류 이름 거부: {bad!r}", raised)
        store.set_category_color(new_id, "#a7f3d0")
        check("분류 색 변경 저장",
              store.category_colors()["출장"] == "#a7f3d0")
        ev_id = store.add_event(Event(
            id=None, title="출장 일정", date=date(2026, 12, 30),
            category="출장"))
        try:
            store.update_category(new_id, name="병원")
            dup_raised = False
        except ValueError:
            dup_raised = True
        check("다른 분류와 같은 이름으로 변경 거부", dup_raised)
        store.update_category(new_id, name="외근", color="#bfdbfe")
        check("분류 이름 변경 → 일정에도 반영",
              store.get_event(ev_id).category == "외근"
              and store.get_category(new_id).name == "외근"
              and store.get_category(new_id).color == "#bfdbfe")
        store.close()
        store = Store(Path(tmp))
        check("분류 설정 재시작 후 유지",
              store.category_colors().get("외근") == "#bfdbfe"
              and store.get_category_by_name("출장") is None)
        store.delete_category(new_id)
        ev = store.get_event(ev_id)
        check("분류 삭제 시 일정은 보존·분류만 비움",
              ev is not None and ev.category == "")
        check("삭제한 분류는 목록에서 빠짐",
              store.get_category_by_name("외근") is None)
        # 전부 지운 뒤 다시 열어도 기본 분류가 되살아나지 않는다
        for cat in store.list_categories():
            store.delete_category(cat.id)
        store.close()
        store = Store(Path(tmp))
        check("전부 지운 분류가 재시작 때 되살아나지 않음",
              store.list_categories() == [])
        store.close()

    # 옛 DB 호환: categories 표가 없던 DB + 옛 일정의 분류 값 보존
    import sqlite3
    with tempfile.TemporaryDirectory() as tmp:
        conn = sqlite3.connect(str(Path(tmp) / "calendar.db"))
        conn.executescript("""
            CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL, date TEXT NOT NULL,
                start_time TEXT, end_time TEXT,
                all_day INTEGER NOT NULL DEFAULT 0,
                memo TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            INSERT INTO events(title, date, category, created_at, updated_at)
            VALUES ('옛 업무', '2026-12-16', '업무', '2026-12-01', '2026-12-01');
            INSERT INTO events(title, date, category, created_at, updated_at)
            VALUES ('옛 가족', '2026-12-17', '가족', '2026-12-01', '2026-12-01');
        """)
        conn.commit()
        conn.close()
        store = Store(Path(tmp))
        names = [c.name for c in store.list_categories()]
        check("옛 DB: 기본 분류가 채워짐", "업무" in names and "회의" in names)
        check("옛 일정의 분류 이름이 분류 목록에 추가됨", "가족" in names)
        check("옛 일정 분류 값 그대로 보존",
              store.events_on(date(2026, 12, 16))[0].category == "업무"
              and store.events_on(date(2026, 12, 17))[0].category == "가족")
        store.close()


if __name__ == "__main__":
    test_alarm_due_on()
    test_due_occurrence()
    test_store()
    test_recurrence()
    test_delete_occurrence()
    test_trash_search_backup()
    test_holidays_and_links()
    test_holiday_updates()
    test_migration()
    test_autostart()
    test_complex_repeat()
    test_offset_alarms_and_fields()
    test_categories()
    print(f"\n전부 통과 ({PASS}개 검사)")
