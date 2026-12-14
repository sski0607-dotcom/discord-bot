# -*- coding: utf-8 -*-
"""켤 때 슬래시 명령어 동기화를 '바뀐 서버만' 하는지 검증 — momo_app.momo_sync_guild_commands"""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")

import momo_app as B  # noqa: E402
from tests._db import use_fresh_db  # noqa: E402


class CommandSyncTests(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        self.guild = SimpleNamespace(id=777, name="테스트")
        self.sync = AsyncMock(return_value=[object()] * 3)
        self.patches = [
            patch.object(B.bot.tree, "sync", self.sync),
            patch.object(B.bot.tree, "copy_global_to", lambda **kw: None),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def run_sync(self, **kw):
        return asyncio.run(B.momo_sync_guild_commands(self.guild, **kw))

    def test_first_start_syncs_then_skips_when_unchanged(self):
        self.assertEqual(self.run_sync(), 3)
        self.assertIsNone(self.run_sync())
        self.assertEqual(self.sync.await_count, 1)

    def test_changed_commands_sync_again(self):
        self.run_sync()
        B.set_guild_setting(self.guild.id, B.MOMO_COMMAND_SYNC_HASH_KEY, "old")
        self.assertEqual(self.run_sync(), 3)
        self.assertEqual(self.sync.await_count, 2)

    def test_force_always_syncs(self):
        self.run_sync()
        self.assertEqual(self.run_sync(force=True), 3)
        self.assertEqual(self.sync.await_count, 2)

    def test_hash_is_stable(self):
        self.assertEqual(B.momo_command_tree_hash(), B.momo_command_tree_hash())


if __name__ == "__main__":
    unittest.main()
