# -*- coding: utf-8 -*-
"""휴가(VOICE_EXEMPTIONS) 일수별 주간 목표 시간 자동 차감 검증 — Discord 연결 없이 오프라인 실행.

    python -m unittest discover -s tests -v

- 휴가 0일: 기존 목표(기본 11시간) 그대로
- 휴가 1~6일: 하루 1시간씩 차감, 0초 밑으로는 내려가지 않음
- 휴가 7일(월~일 전부): 0초 + "휴가 7일(전액 면제)" 사유
- 주 경계를 넘는 휴가: 각 주와 겹치는 일수만 반영
- 시작일 없는(구버전) 휴가 기록: 종료일 하루만 휴가로 계산
- /통화목표설정 개별 목표(VOICE_CUSTOM_GOALS): 수동 오버라이드이므로 차감 없이 그대로
- 정기 요일 제외 + 휴가: 비례 감면 후 휴가 일수 차감
- is_voice_exempt: 시작일 이전에는 면제 아님
"""
import os
import sys
import unittest
from datetime import datetime, timedelta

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
USER_ID = 7001
HOUR = 3600
DEFAULT_GOAL = B.DEFAULT_WEEKLY_GOAL_SEC  # 39600 (11시간)

# 2026-12-07(월) ~ 2026-12-13(일) 이 기준 주간
WEEK_MONDAY = "2026-12-07"
WEEK_SUNDAY = "2026-12-13"


def dt(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d").replace(hour=12, tzinfo=B.KST)


class VacationGoalTestBase(unittest.TestCase):
    def setUp(self):
        B.VOICE_EXEMPTIONS.clear()
        B.VOICE_CUSTOM_GOALS.clear()
        B.VOICE_GLOBAL_GOALS.clear()
        B.VOICE_RECURRING_DAYS.clear()

    def tearDown(self):
        B.VOICE_EXEMPTIONS.clear()
        B.VOICE_CUSTOM_GOALS.clear()
        B.VOICE_GLOBAL_GOALS.clear()
        B.VOICE_RECURRING_DAYS.clear()

    def set_vacation(self, start: str, until: str, reason: str = "휴가"):
        B.VOICE_EXEMPTIONS.setdefault(GUILD_ID, {})[str(USER_ID)] = {
            "start": start,
            "until": until,
            "reason": reason,
        }

    def goal(self, reference: str = "2026-12-09"):
        return B.get_user_weekly_goal(GUILD_ID, USER_ID, dt(reference))


class NoVacationTest(VacationGoalTestBase):
    def test_zero_days_keeps_default_goal(self):
        sec, reason = self.goal()
        self.assertEqual(sec, DEFAULT_GOAL)
        self.assertIsNone(reason)

    def test_vacation_outside_week_is_not_counted(self):
        self.set_vacation("2026-11-01", "2026-11-05")
        sec, reason = self.goal()
        self.assertEqual(sec, DEFAULT_GOAL)
        self.assertIsNone(reason)

    def test_exempt_days_helper_returns_zero_without_record(self):
        self.assertEqual(B.get_vacation_exempt_days(GUILD_ID, USER_ID, dt("2026-12-09")), 0)


class PartialVacationTest(VacationGoalTestBase):
    def test_one_day(self):
        self.set_vacation("2026-12-09", "2026-12-09", "병원")
        sec, reason = self.goal()
        self.assertEqual(sec, DEFAULT_GOAL - 1 * HOUR)
        self.assertIn("휴가 1일(-1시간)", reason)
        self.assertNotIn("전액 면제", reason)

    def test_three_days(self):
        self.set_vacation("2026-12-08", "2026-12-10")
        sec, reason = self.goal()
        self.assertEqual(sec, DEFAULT_GOAL - 3 * HOUR)
        self.assertEqual(reason, "휴가 3일(-3시간)")

    def test_six_days(self):
        self.set_vacation("2026-12-08", "2026-12-13")
        sec, reason = self.goal()
        self.assertEqual(sec, DEFAULT_GOAL - 6 * HOUR)
        self.assertIn("휴가 6일(-6시간)", reason)

    def test_deduction_never_goes_negative(self):
        # 전체 목표를 2시간으로 낮춘 주에 6일 휴가 → 0초에서 멈춘다
        B.VOICE_GLOBAL_GOALS[GUILD_ID] = {"week_start": WEEK_MONDAY, "target_sec": 2 * HOUR, "reason": "봇 도입"}
        self.set_vacation(WEEK_MONDAY, "2026-12-12")
        sec, reason = self.goal()
        self.assertEqual(sec, 0)
        self.assertIn("휴가 6일(-6시간)", reason)
        self.assertIn("봇 도입", reason)

    def test_global_goal_is_deducted(self):
        B.VOICE_GLOBAL_GOALS[GUILD_ID] = {"week_start": WEEK_MONDAY, "target_sec": 7 * HOUR, "reason": "전체 감면"}
        self.set_vacation("2026-12-07", "2026-12-09")
        sec, reason = self.goal()
        self.assertEqual(sec, 7 * HOUR - 3 * HOUR)
        self.assertIn("전체 감면", reason)
        self.assertIn("휴가 3일(-3시간)", reason)


class FullWeekVacationTest(VacationGoalTestBase):
    def test_seven_days_is_fully_exempt(self):
        self.set_vacation(WEEK_MONDAY, WEEK_SUNDAY)
        sec, reason = self.goal()
        self.assertEqual(sec, 0)
        self.assertIn("휴가 7일(전액 면제)", reason)

    def test_longer_vacation_covers_week(self):
        self.set_vacation("2026-12-01", "2026-12-20")
        self.assertEqual(B.get_vacation_exempt_days(GUILD_ID, USER_ID, dt("2026-12-09")), 7)
        sec, reason = self.goal()
        self.assertEqual(sec, 0)
        self.assertIn("전액 면제", reason)

    def test_full_week_vacation_meets_goal_with_zero_time(self):
        # 주간 정산 로직: 휴가 7일이면 목표 0초 → 기록 0초로도 달성
        self.set_vacation(WEEK_MONDAY, WEEK_SUNDAY)
        goal_sec, _ = self.goal()
        week_spent = 0
        self.assertFalse(week_spent < goal_sec)


class WeekBoundaryVacationTest(VacationGoalTestBase):
    def test_friday_to_next_tuesday_counts_each_week(self):
        # 금 12-04 ~ 화 12-08: 지난주(11-30~12-06) 3일, 이번주(12-07~12-13) 2일
        self.set_vacation("2026-12-04", "2026-12-08")
        self.assertEqual(B.get_vacation_exempt_days(GUILD_ID, USER_ID, dt("2026-12-02")), 3)
        self.assertEqual(B.get_vacation_exempt_days(GUILD_ID, USER_ID, dt("2026-12-09")), 2)

        last_week_sec, last_week_reason = B.get_user_weekly_goal(GUILD_ID, USER_ID, dt("2026-12-02"))
        this_week_sec, this_week_reason = self.goal()
        self.assertEqual(last_week_sec, DEFAULT_GOAL - 3 * HOUR)
        self.assertEqual(this_week_sec, DEFAULT_GOAL - 2 * HOUR)
        self.assertIn("휴가 3일(-3시간)", last_week_reason)
        self.assertIn("휴가 2일(-2시간)", this_week_reason)

    def test_week_starts_on_monday_boundary(self):
        # 일 12-06 하루 휴가 → 지난주만 1일, 이번주 0일
        self.set_vacation("2026-12-06", "2026-12-06")
        self.assertEqual(B.get_vacation_exempt_days(GUILD_ID, USER_ID, dt("2026-12-06")), 1)
        sec, reason = self.goal()
        self.assertEqual(sec, DEFAULT_GOAL)
        self.assertIsNone(reason)


class LegacyRecordTest(VacationGoalTestBase):
    def test_missing_start_counts_until_day_only(self):
        # 구버전 기록: start 키 없음 → 종료일 하루로 계산
        B.VOICE_EXEMPTIONS.setdefault(GUILD_ID, {})[str(USER_ID)] = {
            "until": "2026-12-10",
            "reason": "휴가",
        }
        self.assertEqual(B.get_vacation_exempt_days(GUILD_ID, USER_ID, dt("2026-12-09")), 1)
        sec, reason = self.goal()
        self.assertEqual(sec, DEFAULT_GOAL - 1 * HOUR)
        self.assertIn("휴가 1일(-1시간)", reason)

    def test_missing_start_outside_week_returns_zero(self):
        B.VOICE_EXEMPTIONS.setdefault(GUILD_ID, {})[str(USER_ID)] = {
            "until": "2026-11-30",
            "reason": "휴가",
        }
        self.assertEqual(B.get_vacation_exempt_days(GUILD_ID, USER_ID, dt("2026-12-09")), 0)


class CustomGoalPriorityTest(VacationGoalTestBase):
    def test_custom_goal_wins_over_vacation_deduction(self):
        B.VOICE_CUSTOM_GOALS[GUILD_ID] = {
            str(USER_ID): {"week_start": WEEK_MONDAY, "target_sec": 6 * HOUR, "reason": "목요일 가입"}
        }
        self.set_vacation(WEEK_MONDAY, "2026-12-11")
        sec, reason = self.goal()
        self.assertEqual(sec, 6 * HOUR)
        self.assertEqual(reason, "목요일 가입")

    def test_custom_goal_of_other_week_falls_back_to_deduction(self):
        B.VOICE_CUSTOM_GOALS[GUILD_ID] = {
            str(USER_ID): {"week_start": "2026-11-30", "target_sec": 6 * HOUR, "reason": "지난주 설정"}
        }
        self.set_vacation("2026-12-08", "2026-12-10")
        sec, reason = self.goal()
        self.assertEqual(sec, DEFAULT_GOAL - 3 * HOUR)
        self.assertIn("휴가 3일(-3시간)", reason)


class RecurringDaysPlusVacationTest(VacationGoalTestBase):
    def test_recurring_exclusion_then_vacation(self):
        # 화·목 제외 → 11시간 * 5/7 = 7.86 → 0.5 단위 반올림 8시간(28800초)
        B.VOICE_RECURRING_DAYS[GUILD_ID] = {
            str(USER_ID): {"days": [1, 3], "reason": "수업"}
        }
        base_sec, base_reason = self.goal()
        self.assertEqual(base_sec, 8 * HOUR)
        self.assertIn("매주 화,목 제외", base_reason)

        self.set_vacation("2026-12-08", "2026-12-09")
        sec, reason = self.goal()
        self.assertEqual(sec, 8 * HOUR - 2 * HOUR)
        self.assertIn("매주 화,목 제외", reason)
        self.assertIn("휴가 2일(-2시간)", reason)

    def test_recurring_exclusion_with_full_week_vacation(self):
        B.VOICE_RECURRING_DAYS[GUILD_ID] = {
            str(USER_ID): {"days": [1, 3], "reason": "수업"}
        }
        self.set_vacation(WEEK_MONDAY, WEEK_SUNDAY)
        sec, reason = self.goal()
        self.assertEqual(sec, 0)
        self.assertIn("휴가 7일(전액 면제)", reason)


class IsVoiceExemptTest(VacationGoalTestBase):
    def test_active_inside_period(self):
        self.set_vacation("2026-12-07", "2026-12-10")
        info = B.is_voice_exempt(GUILD_ID, USER_ID, dt("2026-12-09"))
        self.assertIsNotNone(info)
        self.assertEqual(info["until"], "2026-12-10")

    def test_not_active_before_start(self):
        self.set_vacation("2026-12-07", "2026-12-10")
        self.assertIsNone(B.is_voice_exempt(GUILD_ID, USER_ID, dt("2026-12-02")))

    def test_not_active_after_until(self):
        self.set_vacation("2026-12-07", "2026-12-10")
        self.assertIsNone(B.is_voice_exempt(GUILD_ID, USER_ID, dt("2026-12-11")))

    def test_legacy_record_active_until_date(self):
        B.VOICE_EXEMPTIONS.setdefault(GUILD_ID, {})[str(USER_ID)] = {"until": "2026-12-10", "reason": "휴가"}
        self.assertIsNotNone(B.is_voice_exempt(GUILD_ID, USER_ID, dt("2026-12-09")))
        self.assertIsNone(B.is_voice_exempt(GUILD_ID, USER_ID, dt("2026-12-11")))


class ExemptPeriodParsingTest(unittest.TestCase):
    def test_start_after_until_is_clamped(self):
        period = B.parse_exempt_period({"start": "2026-12-12", "until": "2026-12-10"})
        self.assertIsNotNone(period)
        self.assertEqual(period[0], period[1])

    def test_bad_format_returns_none(self):
        self.assertIsNone(B.parse_exempt_period({"until": "12/10"}))
        self.assertIsNone(B.parse_exempt_period(None))
        self.assertIsNone(B.parse_exempt_period({"reason": "휴가"}))


if __name__ == "__main__":
    unittest.main()
