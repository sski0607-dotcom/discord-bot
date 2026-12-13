# -*- coding: utf-8 -*-
"""채널 설정(COUNTER/WELCOME/VERIFY_ADMIN/VOICE) 복원 검증.

    python -m pytest -q            (discord-bot/)
    python -m unittest tests.test_config_restore -v

지키려는 것
- DB 로그 채널 기록이 5,000개를 넘어도 예전에 저장한 설정을 재시작 때 되살린다(limit=None).
- 고정(pin)된 설정 메시지만으로도 복원된다(기록 전체 스캔이 실패해도).
- 같은 설정이 여러 번 기록됐으면 '가장 최신' 값이 이긴다.
- 설정 로그를 남길 때 새 메시지를 고정하고, 같은 종류의 예전 고정은 해제한다.
- 고정 권한이 없어도(Forbidden) 설정 저장(메모리·로그)은 그대로 된다.
- 인원 카운터 채널 이름 변경 실패는 조용히 넘어가지 않고 원인을 남긴다.
"""
import asyncio
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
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
BASE_TIME = datetime(2026, 12, 1, 0, 0, tzinfo=B.KST)


# ---------------------------------------------------------------- 대역 객체
def forbidden():
    return discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "Missing Permissions")


class FakeEmbed:
    def __init__(self, footer_text=None):
        self.footer = SimpleNamespace(text=footer_text) if footer_text else None


class FakeMessage:
    """DB 로그 메시지 — footer.텍스트가 곧 저장된 JSON 한 줄이다."""

    _next_id = 1000

    def __init__(self, created_at, prefix=None, payload=None, channel=None, author_id=BOT_USER_ID):
        FakeMessage._next_id += 1
        self.id = FakeMessage._next_id
        self.created_at = created_at
        self.author = SimpleNamespace(id=author_id)
        self.channel = channel
        self.pinned = False
        self.unpin_calls = 0
        if prefix is not None:
            self.embeds = [FakeEmbed(prefix + json.dumps(payload or {}, ensure_ascii=False))]
        else:
            self.embeds = []

    async def pin(self, reason=None):
        if self.channel is not None and self.channel.pin_error is not None:
            raise self.channel.pin_error
        self.pinned = True
        if self.channel is not None and self not in self.channel.messages:
            self.channel.messages.append(self)

    async def unpin(self, reason=None):
        self.unpin_calls += 1
        self.pinned = False


class FakeLogChannel:
    """DB 로그 채널. messages 는 최신→과거(oldest_first=False) 순서로 둔다."""

    def __init__(self, cid=CHANNEL_ID, messages=None):
        self.id = cid
        self.messages = list(messages or [])
        self.history_limits = []
        self.pinned_by_pin_call = []
        self.pin_error = None
        self.history_error = None

    def add(self, message):
        message.channel = self
        self.messages.insert(0, message)  # 최신이 앞
        return message

    def history(self, limit=None, oldest_first=False):
        self.history_limits.append(limit)
        window = list(self.messages)
        if limit is not None:
            window = window[:limit]  # 디스코드와 같이 '최신 N개'만 준다
        if oldest_first:
            window = list(reversed(window))
        error = self.history_error

        async def gen():
            if error is not None:
                raise error
            for message in window:
                yield message

        return gen()

    async def pins(self):
        return [m for m in self.messages if m.pinned]

    async def send(self, content=None, embed=None, **kwargs):
        footer_text = None
        if embed is not None and getattr(embed, "footer", None) is not None:
            footer_text = getattr(embed.footer, "text", None)
        prefix, payload = None, None
        if footer_text and ":" in footer_text:
            prefix, raw = footer_text.split(":", 1)
            prefix += ":"
            try:
                payload = json.loads(raw)
            except Exception:
                payload = None
        message = FakeMessage(datetime.now(B.KST), prefix=prefix, payload=payload)
        message.embeds = [embed] if embed is not None else []
        self.add(message)
        return message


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


class FakeBot:
    def __init__(self, guild):
        self._guild = guild
        self.guilds = [guild]
        self.user = SimpleNamespace(id=BOT_USER_ID)

    async def fetch_channel(self, cid):
        return self._guild.get_channel(cid)


class FakeVoiceChannel:
    def __init__(self, name="₍₍👥⁾⁾┇ 전체인원: 9명", error=None):
        self.id = 777
        self.name = name
        self.error = error
        self.edits = []

    async def edit(self, name=None, **kwargs):
        if self.error is not None:
            raise self.error
        self.edits.append(name)
        self.name = name


CONFIG_CASES = {
    "VOICE_CONFIG:": "VOICE_NOTICE_CHANNELS",
    "COUNTER_CONFIG:": "MEMBER_COUNTER_CHANNELS",
    "WELCOME_CONFIG:": "WELCOME_CHANNELS",
    "VERIFY_ADMIN_CONFIG:": "VERIFY_ADMIN_CHANNELS",
}


def reset_state():
    for name in CONFIG_CASES.values():
        getattr(B, name).clear()
    B.WARN_CACHE.clear()
    B.WARN_CACHE_LOADED = False


class ConfigRestoreCase(unittest.TestCase):
    def setUp(self):
        reset_state()
        self.channel = FakeLogChannel()
        self.guild = FakeGuild(channel=self.channel)
        self._bot = B.bot
        B.bot = FakeBot(self.guild)

    def tearDown(self):
        B.bot = self._bot
        reset_state()

    def restore(self):
        asyncio.run(B.fetch_database_from_channel(self.guild))


# ------------------------------------------------- 1. 5,000개 초과 기록에서 복원
class TestRestoreBeyondFiveThousand(ConfigRestoreCase):
    def _fill(self, count):
        """설정 메시지 뒤에 잡음 로그를 count 개 쌓는다(가장 오래된 4개가 설정)."""
        old = [
            FakeMessage(BASE_TIME + timedelta(seconds=1), "VOICE_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 1001}),
            FakeMessage(BASE_TIME + timedelta(seconds=2), "COUNTER_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 1002}),
            FakeMessage(BASE_TIME + timedelta(seconds=3), "WELCOME_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 1003}),
            FakeMessage(BASE_TIME + timedelta(seconds=4), "VERIFY_ADMIN_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 1004}),
        ]
        self.channel.messages = list(old)  # 오래된 것이 먼저
        for index in range(count):
            self.channel.add(FakeMessage(BASE_TIME + timedelta(minutes=10 + index), "NOISE_LOG:", {"i": index}))
        return old

    def test_configs_older_than_5000_messages_are_restored(self):
        self._fill(5400)
        self.assertGreater(len(self.channel.messages), 5000)
        # limit=5000 창(최신 5,000개) 안에는 설정 로그가 없다 → 예전 코드가 놓치던 상황
        window = self.channel.messages[:5000]
        self.assertFalse(any(m.created_at <= BASE_TIME + timedelta(seconds=5) for m in window))

        self.restore()

        self.assertEqual(self.channel.history_limits[-1], None)  # limit=None 으로 읽었다
        self.assertEqual(B.VOICE_NOTICE_CHANNELS[GUILD_ID], 1001)
        self.assertEqual(B.MEMBER_COUNTER_CHANNELS[GUILD_ID], 1002)
        self.assertEqual(B.WELCOME_CHANNELS[GUILD_ID], 1003)
        self.assertEqual(B.VERIFY_ADMIN_CHANNELS[GUILD_ID], 1004)

    def test_noise_only_log_is_ignored(self):
        self._fill(3)
        self.restore()
        self.assertEqual(len(B.MEMBER_COUNTER_CHANNELS), 1)


# ------------------------------------------------- 2. 고정(pin)만으로 복원
class TestRestoreFromPins(ConfigRestoreCase):
    def test_pinned_config_survives_empty_history(self):
        pinned = FakeMessage(BASE_TIME, "COUNTER_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 2222})
        pinned.pinned = True
        self.channel.messages = [pinned]

        self.restore()

        self.assertEqual(B.MEMBER_COUNTER_CHANNELS[GUILD_ID], 2222)

    def test_pinned_config_survives_failed_history_scan(self):
        pinned = FakeMessage(BASE_TIME, "WELCOME_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 3333})
        pinned.pinned = True
        self.channel.messages = [pinned]
        self.channel.history_error = RuntimeError("Discord API 오류")
        # 기존 메모리 상태(장부)는 반쯤 읽은 결과로 덮이지 않아야 한다.
        B.LEDGER_RECORDS[GUILD_ID] = {7: {"id": 7, "item": "다이아 64개", "status": "active"}}

        with patch.object(B, "send_error_log", _async_noop):
            self.restore()

        self.assertEqual(B.WELCOME_CHANNELS[GUILD_ID], 3333)
        self.assertEqual(B.LEDGER_RECORDS[GUILD_ID][7]["item"], "다이아 64개")

    def test_pin_already_in_history_is_applied_once(self):
        message = FakeMessage(BASE_TIME, "VOICE_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 4444})
        message.pinned = True
        self.channel.messages = [message]

        self.restore()

        self.assertEqual(B.VOICE_NOTICE_CHANNELS[GUILD_ID], 4444)


# ------------------------------------------------- 3. 최신값 우선
class TestNewestWins(ConfigRestoreCase):
    def test_latest_counter_config_wins(self):
        old = FakeMessage(BASE_TIME + timedelta(days=1), "COUNTER_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 111})
        new = FakeMessage(BASE_TIME + timedelta(days=3), "COUNTER_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 333})
        self.channel.messages = [new, old]  # 최신이 앞 (oldest_first=False)

        self.restore()

        self.assertEqual(B.MEMBER_COUNTER_CHANNELS[GUILD_ID], 333)

    def test_old_pinned_config_does_not_override_newer_history_config(self):
        pinned_old = FakeMessage(BASE_TIME + timedelta(days=1), "WELCOME_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 111})
        pinned_old.pinned = True
        newer = FakeMessage(BASE_TIME + timedelta(days=4), "WELCOME_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 444})
        self.channel.messages = [newer, pinned_old]  # 최신이 앞, 고정된 것은 오래된 것

        self.restore()

        self.assertEqual(B.WELCOME_CHANNELS[GUILD_ID], 444)

    def test_newer_pinned_config_wins_over_older_history_config(self):
        recent = FakeMessage(BASE_TIME + timedelta(days=5), "VERIFY_ADMIN_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 555})
        recent.pinned = True
        older = FakeMessage(BASE_TIME + timedelta(days=1), "VERIFY_ADMIN_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 111})
        self.channel.messages = [recent, older]

        self.restore()

        self.assertEqual(B.VERIFY_ADMIN_CHANNELS[GUILD_ID], 555)

    def test_same_timestamp_breaks_tie_by_message_id(self):
        first = FakeMessage(BASE_TIME, "COUNTER_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 111})
        second = FakeMessage(BASE_TIME, "COUNTER_CONFIG:", {"guild_id": GUILD_ID, "channel_id": 222})
        self.channel.messages = [second, first]

        self.restore()

        self.assertEqual(B.MEMBER_COUNTER_CHANNELS[GUILD_ID], 222)


# ------------------------------------------------- 4. 설정 로그 저장 + 고정
class TestLogConfigPins(ConfigRestoreCase):
    def _pinned(self, prefix, channel_id, pinned=True):
        message = FakeMessage(BASE_TIME, prefix, {"guild_id": GUILD_ID, "channel_id": channel_id})
        message.pinned = pinned
        self.channel.add(message)
        return message

    def test_counter_config_is_pinned(self):
        asyncio.run(B.log_counter_config(self.guild, 1201))
        self.assertEqual(B.MEMBER_COUNTER_CHANNELS[GUILD_ID], 1201)
        saved = [m for m in self.channel.messages if m.embeds and m.embeds[0].footer.text.startswith("COUNTER_CONFIG:")]
        self.assertEqual(len(saved), 1)
        self.assertTrue(saved[0].pinned)

    def test_old_same_prefix_pin_is_unpinned_and_other_prefix_kept(self):
        old_counter = self._pinned("COUNTER_CONFIG:", 1100)
        old_welcome = self._pinned("WELCOME_CONFIG:", 1300)

        asyncio.run(B.log_counter_config(self.guild, 1202))

        self.assertFalse(old_counter.pinned)
        self.assertEqual(old_counter.unpin_calls, 1)
        self.assertTrue(old_welcome.pinned)  # 다른 종류의 고정은 건드리지 않는다
        self.assertEqual(old_welcome.unpin_calls, 0)

    def test_newest_config_remains_pinned(self):
        self._pinned("WELCOME_CONFIG:", 1301)
        asyncio.run(B.log_welcome_config(self.guild, 1302))
        pinned = [m for m in self.channel.pins.__self__.messages if m.pinned and m.embeds and
                  m.embeds[0].footer.text.startswith("WELCOME_CONFIG:")]
        self.assertEqual(len(pinned), 1)
        self.assertIn('"channel_id": 1302', pinned[0].embeds[0].footer.text)

    def test_pin_forbidden_still_saves_setting(self):
        self.channel.pin_error = forbidden()
        with redirect_stdout(io.StringIO()) as out:
            asyncio.run(B.log_verify_admin_config(self.guild, 1401))

        self.assertEqual(B.VERIFY_ADMIN_CHANNELS[GUILD_ID], 1401)
        self.assertIn("고정 권한이 없습니다", out.getvalue())
        self.assertTrue(any(m.embeds and m.embeds[0].footer.text.startswith("VERIFY_ADMIN_CONFIG:")
                            for m in self.channel.messages))

    def test_pin_http_error_still_saves_setting(self):
        self.channel.pin_error = discord.HTTPException(SimpleNamespace(status=500, reason="Server Error"), "boom")
        with redirect_stdout(io.StringIO()):
            asyncio.run(B.log_voice_config(self.guild, 1501))
        self.assertEqual(B.VOICE_NOTICE_CHANNELS[GUILD_ID], 1501)

    def test_restored_config_matches_what_was_logged(self):
        # 저장(로그)과 복원이 어긋나지 않는다 — 재시작 뒤에도 같은 채널을 본다.
        asyncio.run(B.log_counter_config(self.guild, 1203))
        asyncio.run(B.log_welcome_config(self.guild, 1303))
        asyncio.run(B.log_voice_config(self.guild, 1503))
        asyncio.run(B.log_verify_admin_config(self.guild, 1403))

        reset_state()
        self.restore()

        self.assertEqual(B.MEMBER_COUNTER_CHANNELS[GUILD_ID], 1203)
        self.assertEqual(B.WELCOME_CHANNELS[GUILD_ID], 1303)
        self.assertEqual(B.VOICE_NOTICE_CHANNELS[GUILD_ID], 1503)
        self.assertEqual(B.VERIFY_ADMIN_CHANNELS[GUILD_ID], 1403)


# ------------------------------------------------- 5. 인원 카운터
class TestMemberCounter(ConfigRestoreCase):
    def test_rename(self):
        voice = FakeVoiceChannel(name="옛 이름")
        B.MEMBER_COUNTER_CHANNELS[GUILD_ID] = voice.id
        self.guild.members = [SimpleNamespace(id=1, bot=False), SimpleNamespace(id=2, bot=False),
                              SimpleNamespace(id=3, bot=True)]
        with patch.object(B.discord, "VoiceChannel", FakeVoiceChannel):
            self.guild.get_channel = lambda cid: voice
            asyncio.run(B.update_member_counter(self.guild))
        self.assertEqual(voice.name, "₍₍👥⁾⁾┇ 전체인원: 2명")

    def test_edit_forbidden_logs_warning_without_crashing(self):
        voice = FakeVoiceChannel(name="옛 이름", error=forbidden())
        B.MEMBER_COUNTER_CHANNELS[GUILD_ID] = voice.id
        self.guild.members = [SimpleNamespace(id=1, bot=False)]
        with patch.object(B.discord, "VoiceChannel", FakeVoiceChannel):
            self.guild.get_channel = lambda cid: voice
            with redirect_stdout(io.StringIO()) as out:
                asyncio.run(B.update_member_counter(self.guild))
        self.assertIn("채널 이름 변경 권한이 없습니다", out.getvalue())
        self.assertEqual(voice.edits, [])

    def test_edit_http_error_logs_warning(self):
        voice = FakeVoiceChannel(name="옛 이름", error=discord.HTTPException(
            SimpleNamespace(status=500, reason="Server Error"), "boom"))
        B.MEMBER_COUNTER_CHANNELS[GUILD_ID] = voice.id
        self.guild.members = [SimpleNamespace(id=1, bot=False)]
        with patch.object(B.discord, "VoiceChannel", FakeVoiceChannel):
            self.guild.get_channel = lambda cid: voice
            with redirect_stdout(io.StringIO()) as out:
                asyncio.run(B.update_member_counter(self.guild))
        self.assertIn("채널 이름 변경 실패", out.getvalue())


async def _async_noop(*args, **kwargs):
    return None


if __name__ == "__main__":
    unittest.main()
