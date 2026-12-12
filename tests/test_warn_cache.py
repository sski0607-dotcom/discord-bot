# -*- coding: utf-8 -*-
"""경고 명령어 캐시 검증 — DB 로그 채널을 매번 다시 훑지 않는다.

    python -m unittest discover -s tests -v

- log_warning_action(add/remove/clear) 은 채널에 WARN_DATA 로그를 남기고 메모리 WARN_CACHE 도 같이 맞춘다.
- 캐시는 DB 채널을 다시 읽은 결과와 같아야 한다(재시작 복원과 어긋나지 않게).
- get_warnings_cached 는 WARN_CACHE_LOADED 가 True 면 fetch_database_from_channel 을 부르지 않는다.
- /경고 · /경고차감 은 캐시로 응답하고, 채널 공지가 실패해도 followup 응답은 남긴다.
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
os.environ.setdefault("GUILD_ADMIN_PIN", "7788")
os.environ.setdefault("WEB_SESSION_SECRET", "test-session-secret-0123456789abcdefghijklmn")

import bot as B  # noqa: E402
import discord  # noqa: E402

CHANNEL_ID = B.WARN_LOG_CHANNEL_ID
BOT_USER_ID = 999
GUILD_ID = 42


# ---------------------------------------------------------------- 대역 객체
class FakePerms:
    def __init__(self, administrator=False, manage_guild=False):
        self.administrator = administrator
        self.manage_guild = manage_guild
        self.moderate_members = False
        self.kick_members = False


class FakeRole:
    def __init__(self, name):
        self.name = name


class FakeMember:
    def __init__(self, uid, name, roles=(), perms=None, bot=False):
        self.id = uid
        self.name = name
        self.display_name = name
        self.mention = f"<@{uid}>"
        self.bot = bot
        self.roles = [FakeRole(role) for role in roles]
        self.guild_permissions = perms or FakePerms(administrator=True)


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
                created_at=datetime(2026, 12, 12, 9, 0, tzinfo=B.KST) + timedelta(seconds=index),
            )
            for index, item in enumerate(self.sent)
            if item.get("embed") is not None
        ]

        async def gen():
            for message in reversed(messages):
                yield message

        return gen()


class BrokenChannel(FakeChannel):
    """메시지 보내기 권한이 없는 채널 — send 가 계속 실패한다."""

    async def send(self, content=None, embed=None, **kwargs):
        raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "Missing Permissions")


class FakeGuild:
    def __init__(self, gid=GUILD_ID, members=(), channel=None):
        self.id = gid
        self.name = "라스트 트래블러 : 월영 · 영월"
        self.members = list(members)
        self._channel = channel

    def get_channel(self, cid):
        if self._channel is not None and int(cid) == int(self._channel.id):
            return self._channel
        return None

    def get_member(self, uid):
        for member in self.members:
            if member.id == uid:
                return member
        return None

    async def fetch_member(self, uid):
        raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Member")


class FakeBot:
    def __init__(self, guild):
        self._guild = guild
        self.guilds = [guild]
        self.user = SimpleNamespace(id=BOT_USER_ID)

    def get_guild(self, gid):
        return self._guild if int(gid) == int(self._guild.id) else None

    async def fetch_channel(self, cid):
        return self._guild.get_channel(cid)


class FakeInteraction:
    def __init__(self, guild, user, channel=None):
        self.guild = guild
        self.user = user
        self.channel = channel or FakeChannel(cid=1234)
        self.deferred = False
        self.followups = []
        self.response = SimpleNamespace(defer=self._defer)
        self.followup = SimpleNamespace(send=self._followup)

    async def _defer(self, **kwargs):
        self.deferred = True

    async def _followup(self, content=None, embed=None, **kwargs):
        self.followups.append(content if content is not None else embed)


def warn_footers(channel):
    out = []
    for item in channel.sent:
        embed = item.get("embed")
        text = str(getattr(getattr(embed, "footer", None), "text", "") or "")
        if text.startswith("WARN_DATA:"):
            out.append(json.loads(text[len("WARN_DATA:"):]))
    return out


class WarnCacheCase(unittest.TestCase):
    def setUp(self):
        B.WARN_CACHE.clear()
        B.WARN_CACHE_LOADED = False
        self.channel = FakeChannel()
        self.target = FakeMember(7, "겨울달", roles=["길드원"])
        self.actor = FakeMember(100, "달빛", roles=["길드원", "관리진"])
        self.guild = FakeGuild(members=[self.actor, self.target], channel=self.channel)
        self._bot = B.bot
        B.bot = FakeBot(self.guild)

    def tearDown(self):
        B.bot = self._bot
        B.WARN_CACHE.clear()
        B.WARN_CACHE_LOADED = False


# ---------------------------------------------------------------- 1. 캐시 갱신
class TestLogWarningUpdatesCache(WarnCacheCase):
    def test_add(self):
        asyncio.run(B.log_warning_action(self.guild, 7, "add", {
            "reason": "욕설", "moderator": "달빛", "date": "2026-12-12 23:30"}))
        self.assertEqual(B.WARN_CACHE["7"], [
            {"reason": "욕설", "moderator": "달빛", "date": "2026-12-12 23:30"}])
        self.assertEqual(warn_footers(self.channel)[-1]["action"], "add")

    def test_add_twice_and_remove(self):
        run = lambda action, data: asyncio.run(B.log_warning_action(self.guild, 7, action, data))
        run("add", {"reason": "1", "moderator": "달빛", "date": "2026-12-12 23:30"})
        run("add", {"reason": "2", "moderator": "달빛", "date": "2026-12-12 23:31"})
        run("add", {"reason": "3", "moderator": "달빛", "date": "2026-12-12 23:32"})
        run("remove", {"count": 2})
        self.assertEqual([w["reason"] for w in B.WARN_CACHE["7"]], ["1"])

    def test_remove_more_than_count_leaves_empty(self):
        asyncio.run(B.log_warning_action(self.guild, 7, "add", {
            "reason": "1", "moderator": "달빛", "date": "2026-12-12 23:30"}))
        asyncio.run(B.log_warning_action(self.guild, 7, "remove", {"count": 5}))
        self.assertEqual(B.WARN_CACHE["7"], [])

    def test_remove_unknown_user_does_not_create_entry(self):
        asyncio.run(B.log_warning_action(self.guild, 555, "remove", {"count": 1}))
        self.assertNotIn("555", B.WARN_CACHE)

    def test_clear(self):
        asyncio.run(B.log_warning_action(self.guild, 7, "add", {
            "reason": "1", "moderator": "달빛", "date": "2026-12-12 23:30"}))
        asyncio.run(B.log_warning_action(self.guild, 7, "clear", {}))
        self.assertEqual(B.WARN_CACHE["7"], [])

    def test_cache_matches_reload_from_channel(self):
        # 캐시로 만든 상태가, DB 채널을 처음부터 다시 읽은 결과와 같아야 한다(재시작 복원 일치).
        run = lambda action, data: asyncio.run(B.log_warning_action(self.guild, 7, action, data))
        run("add", {"reason": "1", "moderator": "달빛", "date": "2026-12-12 23:30"})
        run("add", {"reason": "2", "moderator": "달빛", "date": "2026-12-12 23:31"})
        run("remove", {"count": 1})
        asyncio.run(B.log_warning_action(self.guild, 8, "add", {
            "reason": "3", "moderator": "달빛", "date": "2026-12-12 23:32"}))
        run("clear", {})
        run("add", {"reason": "4", "moderator": "달빛", "date": "2026-12-12 23:33"})
        cached = {uid: [dict(w) for w in recs] for uid, recs in B.WARN_CACHE.items()}

        B.WARN_CACHE.clear()
        B.WARN_CACHE_LOADED = False
        warnings, _ = asyncio.run(B.fetch_database_from_channel(self.guild))
        self.assertEqual(warnings, cached)
        self.assertEqual(B.WARN_CACHE, cached)


# ---------------------------------------------------------------- 2. 캐시 조회
class TestGetWarningsCached(WarnCacheCase):
    def test_falls_back_to_fetch_once(self):
        asyncio.run(B.log_warning_action(self.guild, 7, "add", {
            "reason": "욕설", "moderator": "달빛", "date": "2026-12-12 23:30"}))
        self.assertFalse(B.WARN_CACHE_LOADED)
        B.WARN_CACHE.clear()

        calls = []
        real = B.fetch_database_from_channel

        async def counting(guild):
            calls.append(guild)
            return await real(guild)

        with patch.object(B, "fetch_database_from_channel", counting):
            first = asyncio.run(B.get_warnings_cached(self.guild))
            second = asyncio.run(B.get_warnings_cached(self.guild))

        self.assertEqual(len(calls), 1)
        self.assertTrue(B.WARN_CACHE_LOADED)
        self.assertEqual(len(first["7"]), 1)
        self.assertIs(second, B.WARN_CACHE)

    def test_does_not_fetch_when_loaded(self):
        B.WARN_CACHE_LOADED = True
        B.WARN_CACHE["7"] = [{"reason": "이전", "moderator": "달빛", "date": "2026-12-01 10:00"}]

        async def boom(guild):
            raise AssertionError("캐시가 있는데 DB 채널을 다시 읽었다")

        with patch.object(B, "fetch_database_from_channel", boom):
            warnings = asyncio.run(B.get_warnings_cached(self.guild))
        self.assertEqual(warnings["7"][0]["reason"], "이전")

    def test_failed_scan_keeps_previous_cache(self):
        B.WARN_CACHE["7"] = [{"reason": "남아야 함", "moderator": "달빛", "date": "2026-12-01 10:00"}]
        B.WARN_CACHE_LOADED = True

        def broken_history(limit=5000, oldest_first=False):
            async def gen():
                raise RuntimeError("Discord API 오류")
                yield  # pragma: no cover
            return gen()

        self.channel.history = broken_history
        with patch.object(B, "send_error_log", _async_noop):
            asyncio.run(B.fetch_database_from_channel(self.guild))
        self.assertEqual(B.WARN_CACHE["7"][0]["reason"], "남아야 함")
        self.assertTrue(B.WARN_CACHE_LOADED)


async def _async_noop(*args, **kwargs):
    return None


# ---------------------------------------------------------------- 3. 명령어
class TestWarnCommands(WarnCacheCase):
    def _loaded(self):
        B.WARN_CACHE_LOADED = True
        B.WARN_CACHE["7"] = [{"reason": "이전", "moderator": "달빛", "date": "2026-12-01 10:00"}]

    def test_warn_user_uses_cache(self):
        self._loaded()
        interaction = FakeInteraction(self.guild, self.actor)

        async def boom(guild):
            raise AssertionError("캐시가 있는데 /경고 가 DB 채널을 다시 읽었다")

        with patch.object(B, "fetch_database_from_channel", boom):
            asyncio.run(B.warn_user.callback(interaction, self.target, "지각"))

        self.assertEqual(len(B.WARN_CACHE["7"]), 2)
        self.assertIn("누적: 2회", interaction.followups[-1])
        self.assertEqual(warn_footers(self.channel)[-1]["user_id"], 7)

    def test_warn_user_responds_even_if_channel_send_fails(self):
        self._loaded()
        interaction = FakeInteraction(self.guild, self.actor, channel=BrokenChannel(cid=1234))

        async def boom(guild):
            raise AssertionError("캐시가 있는데 DB 채널을 다시 읽었다")

        with patch.object(B, "fetch_database_from_channel", boom):
            asyncio.run(B.warn_user.callback(interaction, self.target, "지각"))

        self.assertIn("경고를 부여했습니다", interaction.followups[-1])
        self.assertEqual(len(B.WARN_CACHE["7"]), 2)

    def test_remove_warn_reports_remaining_count(self):
        self._loaded()
        B.WARN_CACHE["7"] = [
            {"reason": "1", "moderator": "달빛", "date": "2026-12-01 10:00"},
            {"reason": "2", "moderator": "달빛", "date": "2026-12-02 10:00"},
            {"reason": "3", "moderator": "달빛", "date": "2026-12-03 10:00"},
        ]
        interaction = FakeInteraction(self.guild, self.actor)

        async def boom(guild):
            raise AssertionError("캐시가 있는데 /경고차감 이 DB 채널을 다시 읽었다")

        with patch.object(B, "fetch_database_from_channel", boom):
            asyncio.run(B.remove_warn.callback(interaction, self.target, 2))

        self.assertEqual(len(B.WARN_CACHE["7"]), 1)
        self.assertIn("현재: **1회**", interaction.followups[-1])

    def test_check_and_list_use_cache(self):
        self._loaded()
        interaction = FakeInteraction(self.guild, self.actor)

        async def boom(guild):
            raise AssertionError("캐시가 있는데 DB 채널을 다시 읽었다")

        with patch.object(B, "fetch_database_from_channel", boom):
            asyncio.run(B.check_warnings.callback(interaction, self.target))
            asyncio.run(B.show_all_warnings.callback(interaction))

        self.assertEqual(len(interaction.followups), 2)


if __name__ == "__main__":
    unittest.main()
