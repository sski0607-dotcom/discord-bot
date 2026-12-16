# -*- coding: utf-8 -*-
"""신규 가입 시 인증 안내 채널에 멘션 + 인증 신청 버튼이 자동으로 올라오는지 검증 — momo_app.on_member_join

    python -m unittest tests.test_join_verification -v
"""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace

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

GUILD_ID = 42
WELCOME_ID = 5001


class FakeTextChannel(discord.TextChannel):
    def __init__(self, cid):  # noqa: D401 - 부모 생성자를 부르지 않는 대역
        self.id = cid
        self.sent = []

    @property
    def mention(self):
        return f"<#{self.id}>"

    async def send(self, **kwargs):
        self.sent.append(kwargs)


class FakeMember:
    def __init__(self, guild):
        self.id = 777
        self.bot = False
        self.guild = guild
        self.display_name = "새멤버"
        self.name = "newbie"
        self.mention = "<@777>"
        self.dms = []

    async def send(self, **kwargs):
        self.dms.append(kwargs)

    def __str__(self):
        return self.name


class JoinVerificationTest(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        self.channel = FakeTextChannel(WELCOME_ID)
        self.errors = []
        channels = {WELCOME_ID: self.channel}
        self.guild = SimpleNamespace(id=GUILD_ID, name="테스트길드", icon=None, member_count=10, members=[], get_channel=channels.get)
        self.member = FakeMember(self.guild)

        async def noop(*a, **k):
            return None

        async def record_error(guild, title, detail):
            self.errors.append(title)

        self._orig = {n: getattr(B, n) for n in ("update_member_counter", "send_member_activity_log", "send_error_log", "remember_voice_first_join")}
        for target in (B, sys.modules["momo_app"]) if "momo_app" in sys.modules else (B,):
            target.update_member_counter = noop
            target.send_member_activity_log = noop
            target.send_error_log = record_error
            target.remember_voice_first_join = lambda m: None

    def tearDown(self):
        targets = (B, sys.modules["momo_app"]) if "momo_app" in sys.modules else (B,)
        for target in targets:
            for n, v in self._orig.items():
                setattr(target, n, v)

    def join(self):
        asyncio.run(B.on_member_join(self.member))

    def test_posts_mention_and_apply_button_in_welcome_channel(self):
        B.set_guild_setting(GUILD_ID, "welcome_channel_id", WELCOME_ID)
        self.join()
        self.assertEqual(len(self.channel.sent), 1)
        sent = self.channel.sent[0]
        self.assertEqual(sent["content"], "<@777>")
        self.assertIsInstance(sent["view"], B.ApplyView)
        self.assertIn("인증 신청", sent["embed"].description)
        self.assertEqual(len(self.member.dms), 1)  # 환영 DM도 그대로
        self.assertEqual(self.errors, [])

    def test_missing_channel_logs_error_and_still_sends_dm(self):
        self.join()
        self.assertEqual(self.channel.sent, [])
        self.assertIn("가입 인증 안내 실패", self.errors)
        self.assertEqual(len(self.member.dms), 1)

    def test_verification_feature_off_skips_channel_post(self):
        B.set_guild_setting(GUILD_ID, "welcome_channel_id", WELCOME_ID)
        B.set_guild_setting(GUILD_ID, "feature:verification", False)
        self.join()
        self.assertEqual(self.channel.sent, [])
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
