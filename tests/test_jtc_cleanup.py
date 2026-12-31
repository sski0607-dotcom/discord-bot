# -*- coding: utf-8 -*-
"""개인 통화방(JTC v2) 생성·자동 삭제·재시작 복원 검증 — commands/voice.py

    python -m unittest discover -s tests -v

- 방 정보는 서버 설정(jtc_room:{채널ID})에 저장되고, 재시작하면 그 기록으로 방을 다시 알아본다.
- 알아본 시점에 사람이 없으면 바로 지운다. 채널이 이미 없으면 기록만 지운다.
- 트리거 채널에 들어가면 방을 만들고 옮겨 주며, 마지막 사람이 나가면 방을 지운다.
- 방장이 나가고 사람이 남아 있으면 남은 사람에게 방장을 넘긴다.
"""
import asyncio
import inspect
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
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
from tests._db import use_fresh_db  # noqa: E402

BOT_USER_ID = 999
GUILD_ID = 42
TRIGGER_ID = 3001
AFK_ID = 3002
OWNER_ID = 102


# ---------------------------------------------------------------- 대역 객체
class FakeAuthor:
    def __init__(self, uid, bot=False):
        self.id = uid
        self.bot = bot


class FakeMessage:
    def __init__(self, author, content="", embeds=()):
        self.author = author
        self.content = content
        self.embeds = list(embeds)


class FakeCategory:
    def __init__(self, cid, name, voice_channels=()):
        self.id = cid
        self.name = name
        self.voice_channels = list(voice_channels)


class FakeVoiceChannel:
    _next_id = 9000

    def __init__(self, cid, name, category=None, guild=None, members=()):
        self.id = cid
        self.name = name
        self.category = category
        self.guild = guild
        self.members = list(members)
        self.created_at = datetime.now(timezone.utc) - timedelta(hours=1)
        self.overwrites = {}
        self.messages = []
        self.deleted = False
        self.delete_reason = None
        self.history_error = None
        self.sent_panels = 0

    # 패널 전송 — spawn_jtc_room 이 방에 남기는 메시지
    async def send(self, content=None, embed=None, view=None, **kwargs):
        self.messages.append(
            FakeMessage(FakeAuthor(BOT_USER_ID, bot=True), content or "", [embed] if embed is not None else [])
        )
        self.sent_panels += 1
        return SimpleNamespace(id=len(self.messages))

    def history(self, limit=100, **kwargs):
        if self.history_error is not None:
            raise self.history_error
        messages = list(self.messages)[-int(limit):]

        async def gen():
            for message in reversed(messages):
                yield message

        return gen()

    async def delete(self, reason=None):
        self.deleted = True
        self.delete_reason = reason
        for bucket in (self.category.voice_channels if self.category else [], self.guild.voice_channels if self.guild else []):
            if self in bucket:
                bucket.remove(self)


class FakeGuild:
    def __init__(self, gid=GUILD_ID, category=None):
        self.id = gid
        self.name = "라스트 트래블러 : 월영 · 영월"
        self.categories = [category] if category is not None else []
        self.voice_channels = []
        self.afk_channel = None
        self.me = FakeAuthor(BOT_USER_ID, bot=True)
        if category is not None:
            self.voice_channels.extend(category.voice_channels)

    def get_channel(self, cid):
        for channel in list(self.voice_channels) + [c for cat in self.categories for c in cat.voice_channels]:
            if channel.id == cid:
                return channel
        return None

    async def fetch_channel(self, cid):
        channel = self.get_channel(cid)
        if channel is None:
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Channel")
        return channel

    async def create_voice_channel(self, name, category=None, overwrites=None, reason=None):
        channel = FakeVoiceChannel(FakeVoiceChannel._next_id, name, category, self)
        FakeVoiceChannel._next_id += 1
        if category is not None:
            category.voice_channels.append(channel)
        self.voice_channels.append(channel)
        return channel


class FakeMember:
    def __init__(self, uid, name, bot=False):
        self.id = uid
        self.name = name
        self.display_name = name
        self.bot = bot
        self.voice = SimpleNamespace(channel=None, self_deaf=False, deaf=False)
        self.guild = None
        self.mention = f"<@{uid}>"

    async def move_to(self, channel, **kwargs):
        if self.voice.channel is not None:
            self.voice.channel.members = [m for m in self.voice.channel.members if m is not self]
        self.voice.channel = channel
        channel.members.append(self)
        return True


class FakeBot:
    def __init__(self, guild):
        self._guild = guild
        self.guilds = [guild]
        self.user = SimpleNamespace(id=BOT_USER_ID, name="☾ 쨈미나이")


async def _nothing(guild):
    pass


def state(channel):
    return SimpleNamespace(channel=channel)


class JtcCase(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        B.JTC_CREATED_CHANNELS.clear()
        B.JTC_ROOM_OWNERS.clear()

        self.category = FakeCategory(4000, "🌙 달의 회랑")
        self.guild = FakeGuild(GUILD_ID, self.category)
        self.trigger = FakeVoiceChannel(TRIGGER_ID, "➕ 통화방 만들기", self.category, self.guild)
        self.afk = FakeVoiceChannel(AFK_ID, "💤 잠수방", self.category, self.guild)
        self.category.voice_channels.extend([self.trigger, self.afk])
        self.guild.voice_channels.extend([self.trigger, self.afk])
        B.set_guild_setting(GUILD_ID, "jtc_trigger_channel_id", TRIGGER_ID)
        B.set_guild_setting(GUILD_ID, "afk_voice_channel_id", AFK_ID)

        for patcher in (
            patch.object(B, "bot", FakeBot(self.guild)),
            # isinstance(channel, discord.VoiceChannel) 검사를 대역 채널에도 통과시킨다.
            patch.object(discord, "VoiceChannel", FakeVoiceChannel),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    # ------------------------------------------------------------ 도우미
    def add_room(self, cid, humans=(), owner_id=OWNER_ID, registered=True, name="🔊┇ 쨈님의 방"):
        room = FakeVoiceChannel(cid, name, self.category, self.guild, humans)
        for member in humans:
            member.voice.channel = room
            member.guild = self.guild
        self.category.voice_channels.append(room)
        self.guild.voice_channels.append(room)
        if registered:
            B._jtc_save(room, B._jtc_new_state(owner_id))
        return room

    def forget_memory(self):
        """봇 재시작 흉내 — 메모리만 비우고 설정(DB)은 남긴다."""
        B.JTC_CREATED_CHANNELS.clear()
        B.JTC_ROOM_OWNERS.clear()

    def recover(self):
        return asyncio.run(B.recover_jtc_rooms(self.guild))

    def leave(self, member, room):
        """멤버가 방에서 나가면서 on_voice_state_update 가 도는 상황."""
        room.members = [m for m in room.members if m is not member]
        member.voice.channel = None
        asyncio.run(B.handle_jtc_voice(member, state(room), state(None)))


# ---------------------------------------------------------------- 1. 재시작 복원
class TestRecoverAfterRestart(JtcCase):
    def test_restores_room_with_people(self):
        owner = FakeMember(OWNER_ID, "쨈")
        room = self.add_room(5001, humans=[owner])
        self.forget_memory()
        result = self.recover()
        self.assertEqual(result["restored"], [5001])
        self.assertFalse(room.deleted)
        self.assertIn(5001, B.JTC_CREATED_CHANNELS)
        self.assertEqual(B.JTC_ROOM_OWNERS[5001], OWNER_ID)

    def test_deletes_empty_room_right_after_restore(self):
        room = self.add_room(5002)
        self.forget_memory()
        result = self.recover()
        self.assertEqual(result["deleted"], [5002])
        self.assertTrue(room.deleted)
        self.assertIsNone(B.get_guild_setting(GUILD_ID, "jtc_room:5002"))

    def test_bot_only_room_counts_as_empty(self):
        room = self.add_room(5003, humans=[FakeMember(888, "다른봇", bot=True)])
        self.recover()
        self.assertTrue(room.deleted)

    def test_record_of_deleted_channel_is_forgotten(self):
        room = self.add_room(5004)
        self.guild.voice_channels.remove(room)
        self.category.voice_channels.remove(room)
        result = self.recover()
        self.assertEqual(result, {"restored": [], "deleted": []})
        self.assertIsNone(B.get_guild_setting(GUILD_ID, "jtc_room:5004"))

    def test_unregistered_channels_are_ignored(self):
        self.recover()
        self.assertFalse(self.trigger.deleted)
        self.assertFalse(self.afk.deleted)

    def test_on_ready_runs_recovery_for_each_guild(self):
        self.assertIn("recover_jtc_rooms(guild)", inspect.getsource(B.on_ready))


# ---------------------------------------------------------------- 2. 평상시 동작
class TestHandleJtcVoice(JtcCase):
    def test_room_deleted_when_last_human_leaves(self):
        owner = FakeMember(OWNER_ID, "쨈")
        room = self.add_room(5010, humans=[owner])
        self.leave(owner, room)
        self.assertTrue(room.deleted)
        self.assertNotIn(5010, B.JTC_CREATED_CHANNELS)

    def test_room_that_failed_to_delete_is_removed_later(self):
        """디스코드가 막아(429) 못 지운 빈 방은 다음 정리 때 지운다. 사람이 있거나 방금 만든 방은 둔다."""
        owner, guest = FakeMember(OWNER_ID, "쨈"), FakeMember(103, "손님")
        room = self.add_room(5020, humans=[owner])
        busy = self.add_room(5021, humans=[guest])
        new = self.add_room(5022)
        new.created_at = datetime.now(timezone.utc)
        real_delete = room.delete

        async def blocked(reason=None):
            raise discord.HTTPException(SimpleNamespace(status=429, reason="Too Many Requests"), "blocked")
        room.delete = blocked
        self.leave(owner, room)
        self.assertEqual(asyncio.run(B.sweep_empty_jtc_rooms(self.guild)), [])
        self.assertFalse(room.deleted)

        room.delete = real_delete
        with patch.object(B, "update_member_counter", _nothing):
            asyncio.run(B.update_member_counter_loop.coro())
        self.assertTrue(room.deleted)
        self.assertFalse(busy.deleted)
        self.assertFalse(new.deleted)

    def test_room_kept_and_owner_passed_on_when_people_stay(self):
        owner = FakeMember(OWNER_ID, "쨈")
        guest = FakeMember(103, "손님")
        room = self.add_room(5011, humans=[owner, guest])
        self.leave(owner, room)
        self.assertFalse(room.deleted)
        self.assertEqual(B._jtc_state(room)["owner_id"], 103)

    def test_unregistered_room_is_left_alone(self):
        user = FakeMember(104, "누군가")
        room = self.add_room(5012, humans=[user], registered=False)
        self.leave(user, room)
        self.assertFalse(room.deleted)

    def test_trigger_channel_spawns_room(self):
        member = FakeMember(OWNER_ID, "쨈")
        member.guild = self.guild
        member.voice.channel = self.trigger
        self.trigger.members.append(member)
        asyncio.run(B.handle_jtc_voice(member, state(None), state(self.trigger)))

        created = [c for c in self.category.voice_channels if c.id not in (TRIGGER_ID, AFK_ID)]
        self.assertEqual(len(created), 1)
        room = created[0]
        self.assertIs(member.voice.channel, room)
        self.assertEqual(B._jtc_state(room)["owner_id"], OWNER_ID)
        self.assertEqual(room.sent_panels, 1)


if __name__ == "__main__":
    unittest.main()
