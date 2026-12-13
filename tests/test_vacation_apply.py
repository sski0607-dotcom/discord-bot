# -*- coding: utf-8 -*-
"""`/휴가신청` 슬래시 명령어 검증 — Discord 연결 없이 오프라인 실행.

    python -m pytest tests/test_vacation_apply.py -q

- 유효한 신청은 VOICE_EXEMPTIONS 에 start/until/사유로 등록되고, 신청 채널에 신청자 멘션 +
  '📅 휴가(미접속) 신청' 임베드(파란색, footer='해당 기간 동안 통화 시간 출결 집계에서 자동으로 면제됩니다.')를 보낸다.
- 등록된 휴가는 주간 목표 시간에서 실제로 차감된다(통화 출결 집계 면제).
- 날짜 형식이 YYYY-MM-DD 가 아니면 임베드를 보내지 않고 ephemeral 오류만 돌려준다.
- 종료일이 시작일보다 빠르면 ephemeral 로 거절하고 등록하지 않는다.
- 관리자 전용 제한(default_permissions)이 없어 모든 길드원이 사용할 수 있다.
- #휴가신청 채널이 따로 있고 다른 채널에서 신청하면 그 채널에도 사본이 남는다.
"""
import asyncio
import os
import sys
import unittest
from datetime import datetime
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

# bot.py 임포트 전에 필요한 환경변수를 채운다 (실제 시크릿 아님).
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")
os.environ.setdefault("MINIAPP_API_TOKEN", "test-token-0123456789abcdef0123456789")
os.environ.setdefault("GUILD_ID", "42")
os.environ.setdefault("GUILD_ADMIN_PIN", "7788")
os.environ.setdefault("WEB_SESSION_SECRET", "test-session-secret-0123456789abcdefghijklmn")

import bot as B  # noqa: E402
import discord  # noqa: E402

# 다른 테스트가 B.bot 을 대역 객체로 바꿔도 영향받지 않도록, 임포트 시점의 명령·트리를 잡아 둔다.
VACATION_COMMAND = B.apply_vacation  # @bot.tree.command 가 함수를 Command 객체로 바꾼다.
IMPORT_TREE = B.bot.tree

GUILD_ID = 4242
USER_ID = 7001
LOG_CHANNEL_ID = B.WARN_LOG_CHANNEL_ID
TODAY = datetime.now(B.KST).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- 대역 객체
class FakePerms:
    def __init__(self, administrator=False):
        self.administrator = administrator
        self.manage_guild = False
        self.moderate_members = False
        self.kick_members = False


class FakeMember:
    def __init__(self, uid=USER_ID, name="겨울달"):
        self.id = uid
        self.name = name
        self.display_name = name
        self.mention = f"<@{uid}>"
        self.bot = False
        self.roles = []
        self.guild_permissions = FakePerms()


class FakeChannel:
    def __init__(self, cid, name="잡담"):
        self.id = cid
        self.name = name
        self.sent = []

    async def send(self, content=None, embed=None, **kwargs):
        self.sent.append({"content": content, "embed": embed, "ephemeral": kwargs.get("ephemeral", False)})
        return None


class FakeGuild:
    def __init__(self, channels=(), members=()):
        self.id = GUILD_ID
        self.name = "라스트 트래블러 : 월영 · 영월"
        self.members = list(members)
        self.text_channels = list(channels)
        self._channels = {ch.id: ch for ch in channels}

    def get_channel(self, cid):
        return self._channels.get(cid)

    def get_member(self, uid):
        for member in self.members:
            if member.id == uid:
                return member
        return None

    async def fetch_channel(self, cid):
        return self._channels.get(cid)


class FakeResponse:
    """interaction.response — defer / send_message 만 기록한다."""

    def __init__(self, interaction):
        self._interaction = interaction
        self.deferred = False
        self.responded = False

    async def defer(self, ephemeral=False, thinking=False):
        self.deferred = True
        self._interaction.response_kind = "defer"

    async def send_message(self, content=None, embed=None, ephemeral=False, **kwargs):
        self.responded = True
        self._interaction.response_kind = "ephemeral" if ephemeral else "public"
        self._interaction.messages.append(
            {"content": content, "embed": embed, "ephemeral": bool(ephemeral), "via": "response"}
        )


class FakeFollowup:
    def __init__(self, interaction):
        self._interaction = interaction

    async def send(self, content=None, embed=None, ephemeral=False, **kwargs):
        self._interaction.messages.append(
            {"content": content, "embed": embed, "ephemeral": bool(ephemeral), "via": "followup"}
        )


class FakeInteraction:
    def __init__(self, guild, channel, user=None):
        self.guild = guild
        self.user = user or FakeMember()
        self.channel = channel
        self.channel_id = channel.id
        self.response = FakeResponse(self)
        self.followup = FakeFollowup(self)
        self.messages = []
        self.response_kind = None

    # 편의: 공개 응답 / ephemeral 응답 분리
    def public(self):
        return [m for m in self.messages if not m["ephemeral"]]

    def ephemeral(self):
        return [m for m in self.messages if m["ephemeral"]]


def run_apply(channel, guild, 시작일, 종료일, 사유="기말고사"):
    interaction = FakeInteraction(guild, channel)
    asyncio.run(B.apply_vacation.callback(interaction, 시작일, 종료일, 사유))
    return interaction


def footer_text(embed):
    return str(getattr(getattr(embed, "footer", None), "text", "") or "")


# ---------------------------------------------------------------- 공통 준비
class VacationApplyBase(unittest.TestCase):
    def setUp(self):
        B.VOICE_EXEMPTIONS.clear()
        self.log_channel = FakeChannel(LOG_CHANNEL_ID, "log")
        self.invoked_channel = FakeChannel(5001, "휴가신청")
        self.guild = FakeGuild(channels=[self.log_channel], members=[FakeMember()])

    def tearDown(self):
        B.VOICE_EXEMPTIONS.clear()

    def registration(self):
        return B.VOICE_EXEMPTIONS.get(GUILD_ID, {}).get(str(USER_ID))


# ---------------------------------------------------------------- 1. 정상 신청
class TestValidApply(VacationApplyBase):
    def test_registers_vacation_and_posts_embed(self):
        interaction = run_apply(self.invoked_channel, self.guild, "2026-12-14", "2026-12-16", "기말고사")

        self.assertEqual(
            self.registration(),
            {"start": "2026-12-14", "until": "2026-12-16", "reason": "기말고사"},
        )

        public = interaction.public()
        self.assertEqual(len(public), 1, interaction.messages)
        message = public[0]
        self.assertEqual(message["content"], fake_mention())
        embed = message["embed"]
        self.assertEqual(embed.title, "📅 휴가(미접속) 신청")
        self.assertIn(f"**신청자:** {fake_mention()}", embed.description)
        self.assertIn("**일정:** `2026-12-14` ~ `2026-12-16`", embed.description)
        self.assertIn("**사유:** 기말고사", embed.description)
        self.assertEqual(footer_text(embed), "해당 기간 동안 통화 시간 출결 집계에서 자동으로 면제됩니다.")
        self.assertEqual(embed.color, discord.Color.blue())
        self.assertIsNotNone(embed.timestamp)

    def test_writes_db_log_entry_so_it_survives_restart(self):
        run_apply(self.invoked_channel, self.guild, "2026-12-14", "2026-12-16", "여행")
        logs = [
            footer_text(item["embed"])
            for item in self.log_channel.sent
            if footer_text(item["embed"]).startswith("VOICE_EXEMPT:")
        ]
        self.assertEqual(len(logs), 1)
        self.assertIn('"action": "add"', logs[0])
        self.assertIn('"until": "2026-12-16"', logs[0])
        self.assertIn('"reason": "여행"', logs[0])

    def test_trims_whitespace_around_dates_and_reason(self):
        run_apply(self.invoked_channel, self.guild, " 2026-12-14 ", "2026-12-16 ", " 기말고사 ")
        self.assertEqual(
            self.registration(),
            {"start": "2026-12-14", "until": "2026-12-16", "reason": "기말고사"},
        )

    def test_single_day_vacation_is_allowed(self):
        interaction = run_apply(self.invoked_channel, self.guild, "2026-12-14", "2026-12-14", "병원")
        self.assertEqual(self.registration()["start"], "2026-12-14")
        self.assertEqual(self.registration()["until"], "2026-12-14")
        self.assertIn("`2026-12-14` ~ `2026-12-14`", interaction.public()[0]["embed"].description)

    def test_registered_vacation_reduces_weekly_voice_goal(self):
        # 2026-12-14(월)~2026-12-20(일) 주에 휴가 3일 → 기본 목표에서 3시간 차감
        run_apply(self.invoked_channel, self.guild, "2026-12-14", "2026-12-16", "기말고사")
        reference = datetime(2026, 12, 15, 12, tzinfo=B.KST)
        sec, reason = B.get_user_weekly_goal(GUILD_ID, USER_ID, reference)
        self.assertEqual(sec, B.DEFAULT_WEEKLY_GOAL_SEC - 3 * 3600)
        self.assertEqual(B.get_vacation_exempt_days(GUILD_ID, USER_ID, reference), 3)
        self.assertIsNotNone(reason)


def fake_mention():
    return f"<@{USER_ID}>"


# ---------------------------------------------------------------- 2. 날짜 형식 오류
class TestInvalidDateFormat(VacationApplyBase):
    def assert_rejected_ephemerally(self, interaction):
        self.assertIsNone(self.registration())
        self.assertEqual(interaction.public(), [])
        errors = interaction.ephemeral()
        self.assertEqual(len(errors), 1, interaction.messages)
        self.assertIn("❌ 날짜 형식이 올바르지 않습니다.", errors[0]["content"])
        self.assertIn("반드시 YYYY-MM-DD 형식으로 입력해 주세요.", errors[0]["content"])
        self.assertIn(f"(예: {TODAY})", errors[0]["content"])
        self.assertIsNone(errors[0]["embed"])

    def test_dot_separated_dates(self):
        self.assert_rejected_ephemerally(run_apply(self.invoked_channel, self.guild, "2026.12.01", "2026.12.03"))

    def test_month_day_only(self):
        self.assert_rejected_ephemerally(run_apply(self.invoked_channel, self.guild, "12-01", "12-03"))

    def test_impossible_calendar_date(self):
        self.assert_rejected_ephemerally(run_apply(self.invoked_channel, self.guild, "2026-13-01", "2026-12-03"))

    def test_bad_end_date_still_reports_format_error(self):
        self.assert_rejected_ephemerally(run_apply(self.invoked_channel, self.guild, "2026-12-01", "2026/12/03"))


# ---------------------------------------------------------------- 3. 종료일 < 시작일
class TestEndBeforeStart(VacationApplyBase):
    def test_rejected_ephemerally(self):
        interaction = run_apply(self.invoked_channel, self.guild, "2026-12-16", "2026-12-14", "여행")
        self.assertIsNone(self.registration())
        self.assertEqual(interaction.public(), [])
        errors = interaction.ephemeral()
        self.assertEqual(len(errors), 1, interaction.messages)
        self.assertEqual(errors[0]["content"], "❌ 종료일은 시작일보다 빠를 수 없습니다.")


# ---------------------------------------------------------------- 4. 권한 제한 없음
class TestCommandRegistration(unittest.TestCase):
    def setUp(self):
        self.command = VACATION_COMMAND

    def test_command_exists(self):
        self.assertIsInstance(self.command, discord.app_commands.Command)
        self.assertIs(IMPORT_TREE.get_command("휴가신청"), self.command)
        self.assertEqual(self.command.name, "휴가신청")

    def test_description_matches(self):
        self.assertEqual(
            self.command.description,
            "휴가(미접속) 기간을 신청하여 통화 시간 출결 집계에서 면제받습니다.",
        )

    def test_no_administrator_only_restriction(self):
        # 관리자 전용이면 default_permissions 가 administrator 플래그를 갖는다.
        self.assertIsNone(self.command.default_permissions)
        perms = getattr(self.command, "default_permissions", None)
        self.assertFalse(bool(getattr(perms, "administrator", False)))

    def test_parameters_and_descriptions(self):
        params = {p.name: p.description for p in self.command.parameters}
        self.assertEqual(
            params,
            {
                "시작일": "휴가 시작 날짜 (YYYY-MM-DD 형식, 예: 2026-12-14)",
                "종료일": "휴가 종료 날짜 (YYYY-MM-DD 형식, 예: 2026-12-16)",
                "사유": "휴가 사유 (예: 기말고사, 여행 등)",
            },
        )

    def test_parameters_are_required_strings(self):
        for param in self.command.parameters:
            self.assertTrue(param.required)
            self.assertIs(param.type, discord.AppCommandOptionType.string)


# ---------------------------------------------------------------- 5. #휴가신청 채널 사본
class TestVacationNoticeChannelForwarding(VacationApplyBase):
    def test_forwards_copy_when_invoked_elsewhere(self):
        notice = FakeChannel(6001, "휴가신청")
        with patch.object(B, "_find_vacation_notice_channel", lambda guild: notice):
            run_apply(self.invoked_channel, self.guild, "2026-12-14", "2026-12-16", "여행")
        self.assertEqual(len(self.invoked_channel.sent), 0)  # followup 은 interaction 으로만 간다
        self.assertEqual(len(notice.sent), 1)
        self.assertEqual(notice.sent[0]["content"], fake_mention())
        self.assertEqual(notice.sent[0]["embed"].title, "📅 휴가(미접속) 신청")

    def test_no_duplicate_when_invoked_in_notice_channel(self):
        notice = FakeChannel(6001, "휴가신청")
        self.invoked_channel = notice
        with patch.object(B, "_find_vacation_notice_channel", lambda guild: notice):
            interaction = run_apply(notice, self.guild, "2026-12-14", "2026-12-16", "여행")
        self.assertEqual(len(notice.sent), 0)
        self.assertEqual(len(interaction.public()), 1)


if __name__ == "__main__":
    unittest.main()
