# -*- coding: utf-8 -*-
"""목요일 이후 중도 가입자의 주간 음성 결산 자동 면제 검증 — Discord 연결 없이 오프라인 실행.

    python -m unittest discover -s tests -v
    python -m pytest -q

- 수요일 23:59 KST 가입: 면제 아님(정상 검사)
- 목요일 00:00 KST 가입: 면제
- 금·토·일 가입: 면제
- UTC 로 들어온 목요일 00:30 KST(수요일 15:30 UTC)도 KST 기준으로 목요일이라 면제
- 지난주 목요일 가입: 이번 주에는 면제 아님
- 다음 주(기준 주 이후) 가입: 이번 주 결산에는 영향 없음(면제 아님으로 계산되지 않아도 무해)
- joined_at 이 None: 면제 아님, 예외 없음
- 주간 결산: 목요일 이후 가입자는 통화 시간 0분이어도 weekly_failed 에 들어가지 않는다
- 7일 전액 휴가 면제는 기존대로 동작한다
- 길드 웹 통화 순위 payload 에 late_joiner 표시가 실린다
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

# bot.py 임포트 전에 필요한 환경변수를 채운다 (실제 시크릿 아님).
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")
os.environ.setdefault("MINIAPP_API_TOKEN", "test-token-0123456789abcdef0123456789")
os.environ.setdefault("GUILD_ID", "42")
os.environ.setdefault("GUILD_ADMIN_PIN", "7788")
os.environ.setdefault("WEB_SESSION_SECRET", "test-session-secret-0123456789abcdefghijklmn")

import bot as B  # noqa: E402

GUILD_ID = 4242
HOUR = 3600

# 기준 주: 2026-12-07(월) ~ 2026-12-13(일), 목요일은 2026-12-10
WEEK_MONDAY = "2026-12-07"
WEEK_THURSDAY = "2026-12-10"
WEEK_SUNDAY = "2026-12-13"
PAST_7_DAYS = ["2026-12-12", "2026-12-11", "2026-12-10", "2026-12-09", "2026-12-08", "2026-12-07", "2026-12-06"]


def kst(text: str) -> datetime:
    """'2026-12-10 00:00' → KST aware datetime."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=B.KST)


class FakeRole:
    def __init__(self, name):
        self.name = name


class FakeMember:
    def __init__(self, uid, name, joined_at, roles=("길드원",)):
        self.id = uid
        self.name = name
        self.display_name = name
        self.mention = f"<@{uid}>"
        self.joined_at = joined_at
        self.roles = [FakeRole(r) for r in roles]
        self.bot = False
        self.voice = None


class FakeGuild:
    def __init__(self, members):
        self.id = GUILD_ID
        self.members = members


class LateWeekJoinerTestBase(unittest.TestCase):
    def setUp(self):
        B.VOICE_EXEMPTIONS.clear()
        B.VOICE_CUSTOM_GOALS.clear()
        B.VOICE_GLOBAL_GOALS.clear()
        B.VOICE_RECURRING_DAYS.clear()
        B.VOICE_DAILY_CACHE.pop(GUILD_ID, None)

    def tearDown(self):
        B.VOICE_EXEMPTIONS.clear()
        B.VOICE_CUSTOM_GOALS.clear()
        B.VOICE_GLOBAL_GOALS.clear()
        B.VOICE_RECURRING_DAYS.clear()
        B.VOICE_DAILY_CACHE.pop(GUILD_ID, None)


class IsLateWeekJoinerTest(LateWeekJoinerTestBase):
    def ref_saturday(self):
        return kst("2026-12-12 12:00")

    def test_wednesday_2359_not_exempt(self):
        member = FakeMember(1, "수요가입", kst("2026-12-09 23:59"))
        self.assertFalse(B.is_late_week_joiner(member, self.ref_saturday()))

    def test_thursday_midnight_exempt(self):
        member = FakeMember(2, "목요가입", kst("2026-12-10 00:00"))
        self.assertTrue(B.is_late_week_joiner(member, self.ref_saturday()))

    def test_thursday_in_utc_exempt_after_kst_conversion(self):
        # 목요일 00:30 KST == 수요일 15:30 UTC. UTC 날짜(수)로 보면 틀리므로 KST 변환이 핵심.
        joined_utc = datetime(2026, 12, 9, 15, 30, tzinfo=timezone.utc)
        member = FakeMember(3, "목요가입UTC", joined_utc)
        self.assertTrue(B.is_late_week_joiner(member, self.ref_saturday()))

    def test_friday_saturday_sunday_exempt(self):
        for idx, stamp in enumerate(("2026-12-11 09:00", "2026-12-12 18:00", "2026-12-13 23:50"), start=10):
            with self.subTest(stamp=stamp):
                member = FakeMember(idx, "주말가입", kst(stamp))
                self.assertTrue(B.is_late_week_joiner(member, self.ref_saturday()))

    def test_monday_tuesday_not_exempt(self):
        for idx, stamp in enumerate(("2026-12-07 10:00", "2026-12-08 21:00"), start=20):
            with self.subTest(stamp=stamp):
                member = FakeMember(idx, "월화가입", kst(stamp))
                self.assertFalse(B.is_late_week_joiner(member, self.ref_saturday()))

    def test_previous_week_thursday_not_exempt_this_week(self):
        member = FakeMember(30, "지난주목", kst("2026-12-03 12:00"))
        self.assertFalse(B.is_late_week_joiner(member, self.ref_saturday()))

    def test_join_week_only_exemption_next_week_normal(self):
        member = FakeMember(31, "지난주목", kst("2026-12-10 12:00"))
        self.assertTrue(B.is_late_week_joiner(member, self.ref_saturday()))
        # 다음 주(12-14 월 ~ 12-20 일)에는 목요일이 12-17 이므로 정상 검사 대상이다.
        next_week_ref = kst("2026-12-19 12:00")
        self.assertFalse(B.is_late_week_joiner(member, next_week_ref))

    def test_joined_at_none_not_exempt_without_error(self):
        member = FakeMember(40, "가입일모름", None)
        self.assertFalse(B.is_late_week_joiner(member, self.ref_saturday()))
        self.assertFalse(B.is_late_week_joiner(member))

    def test_missing_joined_at_attribute_not_exempt(self):
        member = FakeMember(41, "구버전대역", None)
        del member.joined_at
        self.assertFalse(B.is_late_week_joiner(member, self.ref_saturday()))

    def test_naive_datetimes_do_not_crash(self):
        naive_join = datetime(2026, 12, 10, 9, 0)
        naive_ref = datetime(2026, 12, 12, 12, 0)
        member = FakeMember(42, "naive", naive_join)
        self.assertTrue(B.is_late_week_joiner(member, naive_ref))

    def test_sunday_reference_boundary(self):
        # 결산은 월요일 00시에 '어제(일요일)'를 기준으로 돈다.
        ref = kst("2026-12-13 23:59")
        thursday = FakeMember(50, "목", kst("2026-12-10 00:00"))
        wednesday = FakeMember(51, "수", kst("2026-12-09 23:59"))
        self.assertTrue(B.is_late_week_joiner(thursday, ref))
        self.assertFalse(B.is_late_week_joiner(wednesday, ref))


class WeeklySettlementTest(LateWeekJoinerTestBase):
    def ref_sunday(self):
        return kst("2026-12-13 23:59")

    def test_thursday_joiner_with_zero_time_not_in_failed(self):
        member = FakeMember(100, "목요가입", kst("2026-12-10 10:00"))
        entry = B.build_weekly_settlement_entry(GUILD_ID, member, {}, PAST_7_DAYS, self.ref_sunday())
        self.assertIsNone(entry)

    def test_wednesday_joiner_with_zero_time_is_failed(self):
        member = FakeMember(101, "수요가입", kst("2026-12-09 23:59"))
        entry = B.build_weekly_settlement_entry(GUILD_ID, member, {}, PAST_7_DAYS, self.ref_sunday())
        self.assertIsNotNone(entry)
        self.assertTrue(entry["failed"])
        self.assertIn("<@101>", entry["line"])
        self.assertEqual(entry["spent_sec"], 0)
        self.assertEqual(entry["goal_sec"], B.DEFAULT_WEEKLY_GOAL_SEC)

    def test_thursday_joiner_exempt_even_with_short_time(self):
        member = FakeMember(102, "목요가입", kst("2026-12-10 10:00"))
        guild_data = {"2026-12-11": {"102": 2 * HOUR}}
        entry = B.build_weekly_settlement_entry(GUILD_ID, member, guild_data, PAST_7_DAYS, self.ref_sunday())
        self.assertIsNone(entry)

    def test_monday_joiner_still_checked_and_achieved_member_passes(self):
        monday = FakeMember(103, "월요가입", kst("2026-12-07 09:00"))
        guild_data = {day: {"103": 2 * HOUR} for day in PAST_7_DAYS}
        entry = B.build_weekly_settlement_entry(GUILD_ID, monday, guild_data, PAST_7_DAYS, self.ref_sunday())
        self.assertIsNotNone(entry)
        self.assertFalse(entry["failed"])
        self.assertEqual(entry["spent_sec"], 14 * HOUR)

    def test_full_week_vacation_still_exempt(self):
        B.VOICE_EXEMPTIONS.setdefault(GUILD_ID, {})["104"] = {
            "start": WEEK_MONDAY, "until": WEEK_SUNDAY, "reason": "휴가"
        }
        member = FakeMember(104, "휴가자", kst("2026-12-01 10:00"))
        entry = B.build_weekly_settlement_entry(GUILD_ID, member, {}, PAST_7_DAYS, self.ref_sunday())
        self.assertIsNone(entry)

    def test_weekly_failed_list_includes_only_wednesday_joiner(self):
        """daily_voice_check 의 주간 결산 루프와 같은 방식으로 모은 명단 검증."""
        wednesday = FakeMember(200, "수요가입", kst("2026-12-09 23:59"))
        thursday = FakeMember(201, "목요가입", kst("2026-12-10 00:00"))
        friday = FakeMember(202, "금요가입", kst("2026-12-11 12:00"))
        monday = FakeMember(203, "월요가입", kst("2026-12-07 12:00"))
        guild_data = {"2026-12-08": {"203": B.DEFAULT_WEEKLY_GOAL_SEC}}

        weekly_failed = []
        weekly_pings = []
        for member in (wednesday, thursday, friday, monday):
            entry = B.build_weekly_settlement_entry(GUILD_ID, member, guild_data, PAST_7_DAYS, self.ref_sunday())
            if not entry:
                continue
            if entry["failed"]:
                weekly_failed.append(entry["line"])
                weekly_pings.append(member.mention)

        self.assertEqual(len(weekly_failed), 1)
        self.assertEqual(weekly_pings, ["<@200>"])
        self.assertIn("수요가입", weekly_failed[0])

    def test_join_week_exemption_does_not_leak_into_next_week(self):
        thursday_member = FakeMember(210, "목요가입", kst("2026-12-10 00:00"))
        next_week_days = ["2026-12-19", "2026-12-18", "2026-12-17", "2026-12-16", "2026-12-15", "2026-12-14", "2026-12-13"]
        entry = B.build_weekly_settlement_entry(
            GUILD_ID, thursday_member, {}, next_week_days, kst("2026-12-20 23:59")
        )
        self.assertIsNotNone(entry)
        self.assertTrue(entry["failed"])


class GuildWebVoicePayloadTest(LateWeekJoinerTestBase):
    def _payload(self, members):
        import guild_web as GW

        web = GW.GuildWeb.__new__(GW.GuildWeb)
        web.b = {
            "VOICE_DAILY_CACHE": B.VOICE_DAILY_CACHE,
            "VOICE_ACTIVE_SESSIONS": {},
            "get_user_weekly_goal": B.get_user_weekly_goal,
            "is_voice_exempt": B.is_voice_exempt,
            "is_late_week_joiner": B.is_late_week_joiner,
            "is_target_member": B.is_target_member,
            "DEFAULT_WEEKLY_GOAL_SEC": B.DEFAULT_WEEKLY_GOAL_SEC,
        }
        return web._voice_payload(FakeGuild(members))

    def test_site_payload_marks_late_joiner(self):
        # 기준 주가 '지금'이므로 이번 주 목요일 이후 가입자를 만든다.
        now = datetime.now(B.KST)
        this_monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        thursday = this_monday + timedelta(days=3)
        if thursday > now:
            self.skipTest("이번 주 목요일이 아직 오지 않아 사이트 표시 검증을 건너뜁니다.")
        late = FakeMember(300, "목요가입", thursday, roles=("길드원",))
        early = FakeMember(301, "월요가입", this_monday, roles=("길드원",))

        payload = self._payload([late, early])
        rows = {item["id"]: item for item in payload["members"]}
        self.assertTrue(rows["300"]["late_joiner"])
        self.assertFalse(rows["301"]["late_joiner"])


if __name__ == "__main__":
    unittest.main()
