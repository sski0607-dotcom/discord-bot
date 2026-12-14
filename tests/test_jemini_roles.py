# -*- coding: utf-8 -*-
"""쨈미나이봇 역할(이름 기준)이 모모봇 /설정 역할 칸으로 옮겨지는지."""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")

import momo_app as B  # noqa: E402
from tests._db import use_fresh_db  # noqa: E402

GID = 77
CHANNEL_ID = int(os.environ["LEGACY_WARN_LOG_CHANNEL_ID"])


class FakeRole:
    def __init__(self, rid, name, default=False):
        self.id = rid
        self.name = name
        self._default = default
        self.managed = False

    def is_default(self):
        return self._default


class RoleMappingTests(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        channel = SimpleNamespace(id=CHANNEL_ID)
        self.guild = SimpleNamespace(
            id=GID,
            roles=[FakeRole(1, "@everyone", True), FakeRole(2, "길드원"), FakeRole(3, "수습생"),
                   FakeRole(4, "커뮤니티"), FakeRole(5, "길드장"), FakeRole(6, "부길드장"), FakeRole(7, "음악")],
            get_channel=lambda cid: channel if cid == CHANNEL_ID else None,
        )
        channel.guild = self.guild

    def test_roles_filled_when_empty(self):
        asyncio.run(B.apply_legacy_settings(self.guild))
        self.assertEqual(B.get_guild_setting(GID, "guild_member_role_ids"), [2])
        self.assertEqual(B.get_guild_setting(GID, "probation_role_ids"), [3])
        self.assertEqual(B.get_guild_setting(GID, "community_role_ids"), [4])
        self.assertEqual(B.get_guild_setting(GID, "staff_role_ids"), [5, 6])
        self.assertEqual(B.get_tracked_role_ids(GID), {2, 3})

    def test_settings_value_wins(self):
        B.set_guild_setting(GID, "guild_member_role_ids", [7])
        asyncio.run(B.apply_legacy_settings(self.guild))
        self.assertEqual(B.get_guild_setting(GID, "guild_member_role_ids"), [7])


if __name__ == "__main__":
    unittest.main()
