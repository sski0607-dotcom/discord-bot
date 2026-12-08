# -*- coding: utf-8 -*-
"""JTC 임시 통화방 재시작 복원/자동 삭제 검증 — bot.py

    python -m unittest discover -s tests -v

- 봇이 재시작하면 JTC_CREATED_CHANNELS·JTC_ROOM_OWNERS 가 비므로,
  방에 남은 패널 임베드(footer "JTC_VOICE_ID:{id}")로 방을 다시 알아본다.
- 알아본 시점에 사람이 없으면 바로 지운다.
- 재시작 전에 만들어져 메모리에 없는 방도, 사람이 모두 나가면 패널을 확인해 정리한다(안전장치).
"""
import asyncio
import inspect
import os
import sys
import unittest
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

BOT_USER_ID = 999
GUILD_ID = 42
TRIGGER_ID = B.JTC_TRIGGER_CHANNEL_ID
AFK_ID = B.AFK_VOICE_CHANNEL_ID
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
        self.me = SimpleNamespace(id=BOT_USER_ID)
        if category is not None:
            self.voice_channels.extend(category.voice_channels)

    def get_channel(self, cid):
        for channel in list(self.voice_channels) + [c for cat in self.categories for c in cat.voice_channels]:
            if channel.id == cid:
                return channel
        return None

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


def state(channel):
    return SimpleNamespace(channel=channel)


class JtcCase(unittest.TestCase):
    def setUp(self):
        B.JTC_CREATED_CHANNELS.clear()
        B.JTC_ROOM_OWNERS.clear()

        self.category = FakeCategory(4000, "🌙 달의 회랑")
        self.guild = FakeGuild(GUILD_ID, self.category)
        self.trigger = FakeVoiceChannel(TRIGGER_ID, "➕ 통화방 만들기", self.category, self.guild)
        self.afk = FakeVoiceChannel(AFK_ID, "💤 잠수방", self.category, self.guild)
        self.category.voice_channels.extend([self.trigger, self.afk])
        self.guild.voice_channels.extend([self.trigger, self.afk])

        for patcher in (
            patch.object(B, "bot", FakeBot(self.guild)),
            # isinstance(channel, discord.VoiceChannel) 검사를 대역 채널에도 통과시킨다.
            patch.object(discord, "VoiceChannel", FakeVoiceChannel),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    # ------------------------------------------------------------ 도우미
    def add_room(self, cid, humans=(), panel=True, owner_id=OWNER_ID, footer_id=None,
                 panel_author_id=None, category=None, name="₍₍🔊⁾⁾┇ 쨈님의 정원"):
        category = category or self.category
        room = FakeVoiceChannel(cid, name, category, self.guild, humans)
        for member in humans:
            member.voice.channel = room
        category.voice_channels.append(room)
        self.guild.voice_channels.append(room)
        if panel:
            embed = discord.Embed(
                title=f"🎛️ {name}",
                description=f"**방 주인:** <@{owner_id}>\n• **✏️ 이름/최대인원수 설정**",
            )
            embed.set_footer(text=f"JTC_VOICE_ID:{cid if footer_id is None else footer_id}")
            author_id = BOT_USER_ID if panel_author_id is None else panel_author_id
            room.messages.append(
                FakeMessage(FakeAuthor(author_id, bot=author_id == BOT_USER_ID), f"<@{owner_id}>", [embed])
            )
        return room

    def recover(self):
        return asyncio.run(B.recover_jtc_rooms(self.guild))

    def leave(self, member, room):
        """멤버가 방에서 나가면서 on_voice_state_update 가 도는 상황."""
        room.members = [m for m in room.members if m is not member]
        member.voice.channel = None
        asyncio.run(B.handle_jtc_voice(member, state(room), state(None)))


# ---------------------------------------------------------------- 1. 재시작 복원
class TestRecoverAfterRestart(JtcCase):
    def test_restores_room_and_owner_from_panel(self):
        human = FakeMember(OWNER_ID, "겨울달")
        room = self.add_room(5001, humans=[human])

        result = self.recover()

        self.assertIn(5001, B.JTC_CREATED_CHANNELS)
        self.assertEqual(B.JTC_ROOM_OWNERS[5001], OWNER_ID)
        self.assertEqual(result["restored"], [5001])
        self.assertFalse(room.deleted)

    def test_deletes_empty_room_right_after_restore(self):
        room = self.add_room(5002, humans=[])

        result = self.recover()

        self.assertTrue(room.deleted)
        self.assertEqual(room.delete_reason, "재시작 후 빈 임시 통화방 자동 정리")
        self.assertIn(5002, result["deleted"])
        self.assertNotIn(5002, B.JTC_CREATED_CHANNELS)
        self.assertNotIn(5002, B.JTC_ROOM_OWNERS)

    def test_bot_only_room_counts_as_empty(self):
        room = self.add_room(5003, humans=[FakeMember(777, "쨈미나이", bot=True)])

        self.recover()

        self.assertTrue(room.deleted)

    def test_ignores_voice_channel_without_panel(self):
        # 같은 카테고리의 일반 음성방(회의실 등)은 건드리지 않는다.
        room = self.add_room(5004, panel=False)

        result = self.recover()

        self.assertFalse(room.deleted)
        self.assertNotIn(5004, B.JTC_CREATED_CHANNELS)
        self.assertEqual(result, {"restored": [], "deleted": []})

    def test_ignores_panel_for_another_channel(self):
        room = self.add_room(5005, footer_id=999999)

        result = self.recover()

        self.assertFalse(room.deleted)
        self.assertNotIn(5005, B.JTC_CREATED_CHANNELS)
        self.assertEqual(result["restored"], [])

    def test_ignores_panel_written_by_someone_else(self):
        room = self.add_room(5006, panel_author_id=5555)

        self.recover()

        self.assertFalse(room.deleted)
        self.assertNotIn(5006, B.JTC_CREATED_CHANNELS)

    def test_ignores_trigger_and_afk_channels(self):
        self.add_room(TRIGGER_ID, panel=False)
        afk_with_panel = self.add_room(AFK_ID, panel=True)

        self.recover()

        self.assertFalse(self.trigger.deleted)
        self.assertFalse(afk_with_panel.deleted)

    def test_ignores_rooms_in_other_category(self):
        other = FakeCategory(4100, "🌙 다른 곳")
        self.guild.categories.append(other)
        room = self.add_room(5007, category=other)

        self.recover()

        self.assertFalse(room.deleted)
        self.assertNotIn(5007, B.JTC_CREATED_CHANNELS)

    def test_unreadable_room_is_kept(self):
        room = self.add_room(5008)
        room.history_error = RuntimeError("권한 없음")

        result = self.recover()

        self.assertFalse(room.deleted)
        self.assertEqual(result, {"restored": [], "deleted": []})

    def test_without_jtc_category_does_nothing(self):
        empty_guild = FakeGuild(43)
        result = asyncio.run(B.recover_jtc_rooms(empty_guild))
        self.assertEqual(result, {"restored": [], "deleted": []})

    def test_category_found_by_name_when_trigger_channel_missing(self):
        self.guild.voice_channels = [c for c in self.guild.voice_channels if c.id != TRIGGER_ID]
        self.category.voice_channels = [c for c in self.category.voice_channels if c.id != TRIGGER_ID]

        room = self.add_room(5009)

        self.recover()

        # 이름으로 카테고리를 찾았으니 방도 알아보고, 비어 있어서 바로 정리된다.
        self.assertTrue(room.deleted)

    def test_on_ready_runs_recovery_for_each_guild(self):
        self.assertIn("recover_jtc_rooms(guild)", inspect.getsource(B.on_ready))


# ---------------------------------------------------------------- 2. 평상시 동작 유지
class TestHandleJtcVoice(JtcCase):
    def test_registered_room_deleted_when_last_human_leaves(self):
        human = FakeMember(OWNER_ID, "겨울달")
        room = self.add_room(5101, humans=[human])
        B.JTC_CREATED_CHANNELS.add(5101)
        B.JTC_ROOM_OWNERS[5101] = OWNER_ID

        self.leave(human, room)

        self.assertTrue(room.deleted)
        self.assertEqual(room.delete_reason, "빈 임시 통화방 자동 삭제")
        self.assertNotIn(5101, B.JTC_CREATED_CHANNELS)
        self.assertNotIn(5101, B.JTC_ROOM_OWNERS)

    def test_registered_room_kept_while_people_stay(self):
        staying = FakeMember(201, "하늘별")
        leaving = FakeMember(202, "겨울달")
        room = self.add_room(5102, humans=[staying, leaving])
        B.JTC_CREATED_CHANNELS.add(5102)

        self.leave(leaving, room)

        self.assertFalse(room.deleted)
        self.assertIn(5102, B.JTC_CREATED_CHANNELS)

    def test_trigger_channel_spawns_room(self):
        member = FakeMember(OWNER_ID, "겨울달")
        self.trigger.members.append(member)
        member.voice.channel = self.trigger
        member.guild = self.guild

        asyncio.run(B.handle_jtc_voice(member, state(None), state(self.trigger)))

        created = [c for c in self.category.voice_channels if c.id not in (TRIGGER_ID, AFK_ID)]
        self.assertEqual(len(created), 1)
        room = created[0]
        self.assertEqual(room.name, "₍₍🔊⁾⁾┇ 겨울달님의 정원")
        self.assertIn(room.id, B.JTC_CREATED_CHANNELS)
        self.assertEqual(B.JTC_ROOM_OWNERS[room.id], OWNER_ID)
        self.assertEqual(room.members, [member])


# ---------------------------------------------------------------- 3. 안전장치 (메모리에 없는 방)
class TestUnregisteredRoomSafetyNet(JtcCase):
    def test_deletes_unregistered_empty_room_with_panel(self):
        human = FakeMember(OWNER_ID, "겨울달")
        room = self.add_room(5201, humans=[human])  # 재시작 전에 만들어져 메모리에는 없는 방
        self.assertNotIn(5201, B.JTC_CREATED_CHANNELS)

        self.leave(human, room)

        self.assertTrue(room.deleted)
        self.assertNotIn(5201, B.JTC_CREATED_CHANNELS)

    def test_keeps_unregistered_empty_room_without_panel(self):
        human = FakeMember(OWNER_ID, "겨울달")
        room = self.add_room(5202, humans=[human], panel=False)

        self.leave(human, room)

        self.assertFalse(room.deleted)

    def test_keeps_unregistered_room_when_people_remain(self):
        staying = FakeMember(201, "하늘별")
        leaving = FakeMember(202, "겨울달")
        room = self.add_room(5203, humans=[staying, leaving])

        self.leave(leaving, room)

        self.assertFalse(room.deleted)

    def test_ignores_room_outside_jtc_category(self):
        other = FakeCategory(4100, "다른 카테고리")
        self.guild.categories.append(other)
        human = FakeMember(OWNER_ID, "겨울달")
        room = self.add_room(5204, humans=[human], category=other)

        self.leave(human, room)

        self.assertFalse(room.deleted)

    def test_keeps_room_on_read_error(self):
        human = FakeMember(OWNER_ID, "겨울달")
        room = self.add_room(5205, humans=[human])
        room.history_error = RuntimeError("권한 없음")

        self.leave(human, room)

        self.assertFalse(room.deleted)


# ---------------------------------------------------------------- 4. 신고된 상황 재현
class TestReportedBugReproduction(JtcCase):
    def test_room_created_before_restart_is_cleaned_after_everyone_leaves(self):
        owner = FakeMember(OWNER_ID, "겨울달")
        guild_channel = FakeVoiceChannel(TRIGGER_ID, "➕ 통화방 만들기", self.category, self.guild)
        self.guild.voice_channels = [c for c in self.guild.voice_channels if c.id != TRIGGER_ID] + [guild_channel]
        self.category.voice_channels = [c for c in self.category.voice_channels if c.id != TRIGGER_ID] + [guild_channel]
        guild_channel.members.append(owner)
        owner.voice.channel = guild_channel
        owner.guild = self.guild

        # 1) 트리거 채널로 임시 통화방 생성
        asyncio.run(B.handle_jtc_voice(owner, state(None), state(guild_channel)))
        room = [c for c in self.category.voice_channels if c.id not in (TRIGGER_ID, AFK_ID)][0]
        self.assertIn(room.id, B.JTC_CREATED_CHANNELS)

        # 2) 봇 재시작 — 메모리 초기화 (방은 서버에 그대로 남아 있다)
        B.JTC_CREATED_CHANNELS.clear()
        B.JTC_ROOM_OWNERS.clear()

        # 3) 재시작 사이에 마지막 사람이 나감 → 방은 빈 채로 남는다
        room.members = []
        owner.voice.channel = None

        # 4) 다시 켜진 봇이 방을 알아보고 지운다
        result = self.recover()

        self.assertTrue(room.deleted)
        self.assertEqual(result["deleted"], [room.id])
        self.assertEqual(B.JTC_ROOM_OWNERS, {})
        self.assertEqual(B.JTC_CREATED_CHANNELS, set())


if __name__ == "__main__":
    unittest.main()
