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
        self.assertEqual(self.member.dms, [])  # 환영 DM은 입장 때가 아니라 승인 때 간다
        self.assertEqual(self.errors, [])

    def test_missing_channel_logs_error(self):
        self.join()
        self.assertEqual(self.channel.sent, [])
        self.assertIn("가입 인증 안내 실패", self.errors)

    def test_welcome_dm_sent_on_role_grant(self):
        role = SimpleNamespace(name="길드원", mention="<@&1>", id=1)
        ok = asyncio.run(B.send_welcome_dm(self.member, role))
        self.assertTrue(ok)
        self.assertEqual(len(self.member.dms), 1)
        content = self.member.dms[0]["content"]
        self.assertIn("새멤버", content)
        self.assertIn("부여된 역할: **길드원**", content)

    def test_verification_feature_off_skips_channel_post(self):
        B.set_guild_setting(GUILD_ID, "welcome_channel_id", WELCOME_ID)
        B.set_guild_setting(GUILD_ID, "feature:verification", False)
        self.join()
        self.assertEqual(self.channel.sent, [])
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()


class FakeApplicant(discord.Member):
    id = 0  # 부모의 읽기 전용 속성을 일반 값으로 덮는다
    nick = None

    def __init__(self, uid, display_name, fail=False):  # 부모 생성자를 부르지 않는 대역
        self.id = uid
        self._display = display_name
        self.nick = None
        self.fail = fail
        self.edits = []

    @property
    def display_name(self):
        return self.nick or self._display

    @property
    def mention(self):
        return f"<@{self.id}>"

    async def edit(self, **kwargs):
        if self.fail:
            raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "missing perms")
        self.edits.append(kwargs)
        self.nick = kwargs.get("nick")


class FakeReviewChannel(FakeTextChannel):
    def permissions_for(self, member):
        return SimpleNamespace(view_channel=True, send_messages=True, embed_links=True)


class FakeFollowup:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append(content)


class ApplySubmitNicknameTest(unittest.TestCase):
    REVIEW_ID = 6001

    def setUp(self):
        use_fresh_db(B)
        self.review = FakeReviewChannel(self.REVIEW_ID)
        self.guild = SimpleNamespace(id=GUILD_ID, name="테스트길드", me=object(), get_channel={self.REVIEW_ID: self.review}.get)
        self.review.guild = self.guild
        B.set_guild_setting(GUILD_ID, "verify_admin_channel_id", self.REVIEW_ID)

    def submit(self, user):
        modal = B.ApplyModal(GUILD_ID)
        modal.name_input._value = "쨈"
        modal.mc_name_input._value = "JamMain"
        for _, _, text_input in modal.custom_inputs:
            text_input._value = "지인 추천"
        followup = FakeFollowup()

        async def defer(**kwargs):
            return None

        interaction = SimpleNamespace(guild=self.guild, user=user, followup=followup,
                                      response=SimpleNamespace(defer=defer))
        asyncio.run(modal.on_submit(interaction))
        return followup.sent[-1]

    def test_nickname_changes_right_after_submit(self):
        user = FakeApplicant(888, "newbie")
        reply = self.submit(user)
        self.assertEqual(user.nick, "쨈 / JamMain / 지인 추천")  # 기본값: 3번 질문은 닉네임에 포함
        self.assertEqual(len(self.review.sent), 1)
        self.assertIn("변경되었습니다", reply)

    def test_nickname_failure_still_submits(self):
        user = FakeApplicant(889, "newbie", fail=True)
        reply = self.submit(user)
        self.assertIsNone(user.nick)
        self.assertEqual(len(self.review.sent), 1)
        self.assertIn("승인 시 다시 시도", reply)
