# -*- coding: utf-8 -*-
"""휴가 정리 검증 — 서버를 나간 멤버의 휴가를 봇이 지운다.

    python -m unittest discover -s tests -v

- 봇: on_member_remove 에서 그 멤버의 휴가를 지우고 DB에 VOICE_EXEMPT remove 기록을 남긴다.
- 봇: 기동/복원 뒤 서버에 없는 멤버의 휴가를 정리하되, 길드 캐시가 덜 찼을 때는 건드리지 않는다.
"""
import asyncio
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

import bot as B  # noqa: E402
import discord  # noqa: E402
from tests._db import use_fresh_db, events as stored_events  # noqa: E402

CHANNEL_ID = 900001  # 예전 DB 로그 채널 자리 (지금은 SQLite에 저장)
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
                created_at=datetime(2026, 12, 7, 9, 0, tzinfo=B.KST) + timedelta(seconds=index),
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
    today = datetime.now(B.KST).date()
    return {"start": start or today.strftime("%Y-%m-%d"),
            "until": (today + timedelta(days=until_days)).strftime("%Y-%m-%d"),
            "reason": reason}


def footers(prefix):
    """SQLite에 남은 이 서버의 기록 중 prefix(예: "VOICE_EXEMPT:")로 시작하는 것."""
    return stored_events(GUILD_ID, prefix.rstrip(":"))


# ---------------------------------------------------------------- 2. 봇: 나간 멤버 휴가 삭제
class BotCleanupCase(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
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
        logs = footers("VOICE_EXEMPT:")
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["user_id"], 500)
        self.assertEqual(logs[0]["action"], "remove")

    def test_member_without_vacation_writes_nothing(self):
        self.leaving.id = 777
        self.run_remove(self.leaving)
        self.assertEqual(footers("VOICE_EXEMPT:"), [])


class TestPruneDeparted(BotCleanupCase):
    def test_prunes_departed_and_logs(self):
        B.VOICE_EXEMPTIONS[GUILD_ID]["600"] = ex(reason="예전에 나감")
        removed = asyncio.run(B.prune_departed_exemptions(self.guild))
        self.assertEqual(sorted(removed), [500, 600])
        self.assertEqual(list(B.VOICE_EXEMPTIONS[GUILD_ID].keys()), ["102"])
        logs = footers("VOICE_EXEMPT:")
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


if __name__ == "__main__":
    unittest.main()
