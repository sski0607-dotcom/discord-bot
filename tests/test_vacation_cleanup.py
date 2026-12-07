# -*- coding: utf-8 -*-
"""휴가 현황 정리 검증 — 관리진·서버 탈퇴자 제외, 봇의 휴가 자동 삭제.

    python -m unittest discover -s tests -v

- 길드 사이트(/guild) 휴가 현황: 지금 서버에 없거나 관리진인 멤버의 휴가는 표시하지 않는다.
- 봇: on_member_remove 에서 그 멤버의 휴가를 지우고 WARN_LOG_CHANNEL_ID 에 VOICE_EXEMPT remove 로그를 남긴다.
- 봇: 기동/복원 뒤 서버에 없는 멤버의 휴가를 정리하되, 길드 캐시가 덜 찼을 때는 건드리지 않는다.
"""
import asyncio
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

os.environ.setdefault("DISCORD_TOKEN", "dummy-token")
os.environ.setdefault("MINIAPP_API_TOKEN", "test-token-0123456789abcdef0123456789")
os.environ.setdefault("GUILD_ID", "42")
os.environ["GUILD_ADMIN_PIN"] = "7788"
os.environ["WEB_SESSION_SECRET"] = "test-session-secret-0123456789abcdefghijklmn"

from flask import Flask  # noqa: E402

import bot as B  # noqa: E402
import discord  # noqa: E402
import guild_web as GW  # noqa: E402

CHANNEL_ID = B.WARN_LOG_CHANNEL_ID
BOT_USER_ID = 999
GUILD_ID = 42


# ---------------------------------------------------------------- 대역 객체
class FakePerms:
    def __init__(self, administrator=False, manage_guild=False, moderate_members=False, kick_members=False):
        self.administrator = administrator
        self.manage_guild = manage_guild
        self.moderate_members = moderate_members
        self.kick_members = kick_members


class FakeRole:
    def __init__(self, name):
        self.name = name


class FakeMember:
    def __init__(self, uid, name, roles=(), perms=None, bot=False):
        self.id = uid
        self.name = name
        self.display_name = name
        self.bot = bot
        self.roles = [FakeRole(role) for role in roles]
        self.guild_permissions = perms or FakePerms()
        self.voice = None
        self.joined_at = None
        self.created_at = None
        self.guild = None

    def __str__(self):
        return self.display_name


class FakeChannel:
    def __init__(self, cid=CHANNEL_ID):
        self.id = cid
        self.sent = []

    async def send(self, content=None, embed=None, **kwargs):
        self.sent.append({"content": content, "embed": embed})
        return SimpleNamespace(id=len(self.sent))

    def history(self, limit=5000, oldest_first=False):
        messages = [
            SimpleNamespace(
                author=SimpleNamespace(id=BOT_USER_ID),
                embeds=[item["embed"]],
                created_at=datetime(2026, 12, 7, 9, 0, tzinfo=GW.KST) + timedelta(seconds=index),
            )
            for index, item in enumerate(self.sent)
            if item.get("embed") is not None
        ]

        async def gen():
            for message in reversed(messages):
                yield message

        return gen()


class FakeGuild:
    def __init__(self, gid=GUILD_ID, members=(), channel=None, member_count=None):
        self.id = gid
        self.name = "라스트 트래블러 : 월영 · 영월"
        self.members = list(members)
        # 캐시(self.members)와 별개로 '길드에 실제로 있는 사람' 목록 — fetch_member 가 본다.
        self.all_members = list(members)
        self.member_count = len(self.members) if member_count is None else member_count
        self._channel = channel

    def get_channel(self, cid):
        return self._channel

    def get_member(self, uid):
        for member in self.members:
            if member.id == uid:
                return member
        return None

    async def fetch_member(self, uid):
        for member in self.all_members:
            if member.id == uid:
                return member
        raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Member")

    async def fetch_user(self, uid):
        return None


class FakeBot:
    def __init__(self, guild):
        self._guild = guild
        self.guilds = [guild]
        self.user = SimpleNamespace(id=BOT_USER_ID)
        self.loop = None

    def get_guild(self, gid):
        return self._guild if int(gid) == int(self._guild.id) else None

    def is_ready(self):
        return True

    def get_user(self, uid):
        return None

    async def fetch_channel(self, cid):
        return self._guild.get_channel(cid)


async def _noop(*args, **kwargs):
    return None


def ex(until_days=3, reason="휴가", start=None):
    today = datetime.now(GW.KST).date()
    return {"start": start or today.strftime("%Y-%m-%d"),
            "until": (today + timedelta(days=until_days)).strftime("%Y-%m-%d"),
            "reason": reason}


def footers(channel, prefix):
    out = []
    for item in channel.sent:
        embed = item.get("embed")
        text = str(getattr(getattr(embed, "footer", None), "text", "") or "")
        if text.startswith(prefix):
            out.append(json.loads(text[len(prefix):]))
    return out


# ---------------------------------------------------------------- 1. 길드 사이트 휴가 현황
class TestVacationListFiltering(unittest.TestCase):
    def setUp(self):
        GW.FORGE_STATE.clear()
        GW._PIN_ATTEMPTS.clear()
        self.channel = FakeChannel()
        self.staff_role = FakeMember(100, "달빛", roles=["길드원", "관리진"])
        self.staff_perm = FakeMember(101, "루나", roles=["길드원"], perms=FakePerms(manage_guild=True))
        self.member_a = FakeMember(102, "겨울달", roles=["길드원"])
        self.member_b = FakeMember(103, "하늘별", roles=["수습생"])
        self.guild = FakeGuild(members=[self.staff_role, self.staff_perm, self.member_a, self.member_b],
                               channel=self.channel)
        self.members = [self.staff_role, self.staff_perm, self.member_a, self.member_b]
        self.b = {
            "GUILD_ID": GUILD_ID,
            "WARN_LOG_CHANNEL_ID": CHANNEL_ID,
            "VOICE_EXEMPTIONS": {GUILD_ID: {
                "100": ex(reason="관리진"),
                "101": ex(reason="관리진"),
                "102": ex(reason="여행"),
                "104": ex(reason="이미 나간 사람"),
                "105": ex(until_days=-1, reason="지난 휴가"),
            }},
            "LEDGER_RECORDS": {},
        }
        self.app = Flask("vacation-cleanup-test",
                         template_folder=os.path.join(REPO, "templates"),
                         static_folder=os.path.join(REPO, "static"))
        self.web = GW.init_guild_web(
            self.app, FakeBot(self.guild), self.b, runner=lambda coro: asyncio.run(coro), testing=True
        )
        self.assertIsNotNone(self.web)
        self.client = self.app.test_client()

    def snapshot(self):
        response = self.client.get("/guild/api/snapshot")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.get_json()

    def test_staff_and_departed_hidden(self):
        ids = [item["user_id"] for item in self.snapshot()["vacations"]]
        self.assertEqual(ids, ["102"])

    def test_empty_member_cache_keeps_rows(self):
        self.guild.members = []
        ids = [item["user_id"] for item in self.snapshot()["vacations"]]
        # 명부가 비어도 '관리진' 사유로 등록된 면제는 숨기고, 나머지는 그대로 둔다.
        self.assertEqual(ids, ["102", "104"])

    def test_bot_provided_staff_checker_is_used(self):
        # 사유가 '관리진'인 행은 사유 규칙에 걸리므로, 판별 함수만 확인하려고 사유를 바꾼다.
        self.b["VOICE_EXEMPTIONS"][GUILD_ID]["100"]["reason"] = "여행"
        self.b["VOICE_EXEMPTIONS"][GUILD_ID]["101"]["reason"] = "여행"
        self.b["is_staff_member"] = lambda member: member.id == 102
        ids = [item["user_id"] for item in self.snapshot()["vacations"]]
        self.assertEqual(ids, ["100", "101"])  # 102 만 관리진으로 판정, 100/101 은 표시

    def test_local_staff_checker_when_bot_has_none(self):
        self.assertNotIn("is_staff_member", self.b)
        self.assertTrue(GW.is_staff_member(self.staff_role))
        self.assertTrue(GW.is_staff_member(self.staff_perm))
        self.assertFalse(GW.is_staff_member(self.member_a))

    def test_operator_role_name_is_staff(self):
        self.b["is_staff_member"] = None  # bot.py 함수가 없을 때의 기본 규칙
        self.member_a.roles = [FakeRole("길드원"), FakeRole("운영진")]
        self.assertTrue(GW.is_staff_member(self.member_a))

    def test_vacation_registered_as_staff_reason_is_hidden(self):
        # 관리진 몫으로 등록된 면제(사유 '관리진')는 역할·권한 판별이 안 걸려도 숨긴다.
        self.member_a.roles = [FakeRole("길드원")]
        self.b["VOICE_EXEMPTIONS"][GUILD_ID]["102"] = ex(reason="관리진")
        ids = [item["user_id"] for item in self.snapshot()["vacations"]]
        self.assertEqual(ids, [])

    def test_staff_checker_catches_operator_role(self):
        member = FakeMember(9, "운영", roles=["길드원", "운영진"], perms=FakePerms())
        self.assertTrue(B.is_staff_member(member))


# ---------------------------------------------------------------- 2. 봇: 나간 멤버 휴가 삭제
class BotCleanupCase(unittest.TestCase):
    def setUp(self):
        B.VOICE_EXEMPTIONS.clear()
        self.channel = FakeChannel()
        self.staying = FakeMember(102, "겨울달", roles=["길드원"])
        self.leaving = FakeMember(500, "나간사람", roles=["길드원"])
        self.guild = FakeGuild(members=[self.staying], channel=self.channel)
        self.leaving.guild = self.guild
        self.staying.guild = self.guild
        B.VOICE_EXEMPTIONS[GUILD_ID] = {
            "102": ex(reason="여행"),
            "500": ex(reason="군대"),
        }


class TestMemberRemoveCleanup(BotCleanupCase):
    def run_remove(self, member):
        with patch.object(B, "update_member_counter", new=_noop), \
             patch.object(B, "send_member_activity_log", new=_noop):
            asyncio.run(B.on_member_remove(member))

    def test_removes_vacation_and_writes_db_log(self):
        self.run_remove(self.leaving)
        self.assertNotIn("500", B.VOICE_EXEMPTIONS[GUILD_ID])
        self.assertIn("102", B.VOICE_EXEMPTIONS[GUILD_ID])
        logs = footers(self.channel, "VOICE_EXEMPT:")
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["user_id"], 500)
        self.assertEqual(logs[0]["action"], "remove")

    def test_member_without_vacation_writes_nothing(self):
        self.leaving.id = 777
        self.run_remove(self.leaving)
        self.assertEqual(footers(self.channel, "VOICE_EXEMPT:"), [])


class TestPruneDeparted(BotCleanupCase):
    def test_prunes_departed_and_logs(self):
        B.VOICE_EXEMPTIONS[GUILD_ID]["600"] = ex(reason="예전에 나감")
        removed = asyncio.run(B.prune_departed_exemptions(self.guild))
        self.assertEqual(sorted(removed), [500, 600])
        self.assertEqual(list(B.VOICE_EXEMPTIONS[GUILD_ID].keys()), ["102"])
        logs = footers(self.channel, "VOICE_EXEMPT:")
        self.assertEqual(sorted(item["user_id"] for item in logs), [500, 600])
        self.assertTrue(all(item["action"] == "remove" for item in logs))

    def test_empty_cache_does_not_delete_present_members(self):
        # 캐시가 비어 있어도 길드에 물어봐서 있으면 지우지 않는다.
        self.guild.members = []
        removed = asyncio.run(B.prune_departed_exemptions(self.guild))
        self.assertEqual(removed, [500])  # 102 는 fetch 로 확인되어 유지, 500 은 없는 멤버
        self.assertIn("102", B.VOICE_EXEMPTIONS[GUILD_ID])

    def test_keeps_member_when_fetch_confirms_they_exist(self):
        # 캐시에는 없지만 길드에 실제로 있는 멤버(부분 캐시)는 지우지 않는다.
        present = FakeMember(600, "캐시에 없던 사람", roles=["길드원"])

        async def fetch_member(uid):
            if uid == 600:
                return present
            found = self.guild.get_member(uid)
            if found is not None:
                return found
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Member")

        self.guild.fetch_member = fetch_member
        B.VOICE_EXEMPTIONS[GUILD_ID]["600"] = ex(reason="여행")
        self.guild.members = [self.staying]
        removed = asyncio.run(B.prune_departed_exemptions(self.guild))
        self.assertEqual(removed, [500])
        self.assertIn("102", B.VOICE_EXEMPTIONS[GUILD_ID])
        self.assertIn("600", B.VOICE_EXEMPTIONS[GUILD_ID])

    def test_keeps_member_when_fetch_fails(self):
        async def broken_fetch(uid):
            raise discord.HTTPException(SimpleNamespace(status=500, reason="Server Error"), "boom")

        self.guild.fetch_member = broken_fetch
        removed = asyncio.run(B.prune_departed_exemptions(self.guild))
        self.assertEqual(removed, [])
        self.assertIn("500", B.VOICE_EXEMPTIONS[GUILD_ID])


class TestRestoreDoesNotRevive(BotCleanupCase):
    def test_restore_after_remove_keeps_it_gone(self):
        # DB 채널에 add → remove 가 차례로 남아 있으면 복원 결과에 휴가가 없어야 한다.
        asyncio.run(B.log_voice_exempt_action(self.guild, 102, "add",
                                              {"start": ex()["start"], "until": ex()["until"], "reason": "여행"}))
        asyncio.run(B.log_voice_exempt_action(self.guild, 500, "add",
                                              {"start": ex()["start"], "until": ex()["until"], "reason": "군대"}))
        asyncio.run(B.clear_voice_exemption(self.guild, 500, "서버 퇴장"))

        fake_bot = FakeBot(self.guild)
        with patch.object(B, "bot", fake_bot):
            asyncio.run(B.fetch_database_from_channel(self.guild))
        self.assertNotIn("500", B.VOICE_EXEMPTIONS[GUILD_ID])
        self.assertIn("102", B.VOICE_EXEMPTIONS[GUILD_ID])

    def test_staff_checker_restored(self):
        member = FakeMember(1, "관리", roles=["길드원", "관리자"], perms=FakePerms())
        self.assertTrue(B.is_staff_member(member))
        member2 = FakeMember(2, "일반", roles=["길드원"], perms=FakePerms())
        self.assertFalse(B.is_staff_member(member2))


if __name__ == "__main__":
    unittest.main()
