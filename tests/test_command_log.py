# -*- coding: utf-8 -*-
"""명령어 사용 로그: /설정의 명령어 로그 채널로 예전 쨈미나이봇과 같은 모양의 임베드를 보낸다."""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")

import discord  # noqa: E402
import momo_app as B  # noqa: E402
from tests._db import use_fresh_db  # noqa: E402

LOGS = sys.modules["features.server_logs"]
GID = 88


class FakeText(discord.TextChannel):
    def __init__(self, cid):  # noqa: D401  discord.TextChannel 초기화를 건너뛴다
        self.id = cid
        self.sent = []

    async def send(self, **kwargs):
        self.sent.append(kwargs)


class CommandLogTests(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        self.log = FakeText(500)
        self.guild = SimpleNamespace(id=GID, name="g", get_channel=lambda cid: self.log if cid == 500 else None)

    def run_log(self):
        interaction = SimpleNamespace(
            guild=self.guild,
            user=SimpleNamespace(mention="<@1>", display_name="[길마] 쨈"),
            channel=SimpleNamespace(mention="<#9>"),
            data={"options": [{"name": "지역", "value": "서울"}]},
        )
        command = SimpleNamespace(qualified_name="날씨")
        asyncio.run(LOGS.momo_command_usage_log(interaction, command))

    def test_logs_when_channel_set(self):
        B.set_guild_setting(GID, "command_log_channel_id", 500)
        self.run_log()
        text = self.log.sent[0]["embed"].description
        self.assertIn("[명령어 사용 로그]", text)
        self.assertIn("/날씨` (`지역: 서울`)", text)
        self.assertIn("<#9>", text)

    def test_nothing_without_setting(self):
        self.run_log()
        self.assertEqual(self.log.sent, [])

    def test_management_falls_back_to_member_log(self):
        B.set_guild_setting(GID, "member_log_channel_id", 500)
        guild = SimpleNamespace(id=GID, get_channel=lambda cid: self.log if cid == 500 else None)
        self.assertIs(LOGS._momo_log_channel(guild, "management_log_channel_id"), self.log)
        B.set_guild_setting(GID, "management_log_channel_id", 600)
        self.assertIsNone(LOGS._momo_log_channel(guild, "management_log_channel_id"))


if __name__ == "__main__":
    unittest.main()
