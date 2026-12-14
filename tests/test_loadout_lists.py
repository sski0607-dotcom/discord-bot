# -*- coding: utf-8 -*-
"""무기·직업 목록을 서버마다 정하는 기능 검증 — commands/loadout.py, commands/settings.py"""
import asyncio
import os
import re
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")

import discord  # noqa: E402
import momo_app as B  # noqa: E402
from tests._db import use_fresh_db  # noqa: E402

GID = 555


class LoadoutListTests(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)

    def test_default_lists_until_set(self):
        self.assertEqual(B.loadout_weapons(GID), B.WEAPONS)
        self.assertEqual(B.loadout_jobs(GID), B.JOBS)

    def test_save_and_reset_per_server(self):
        B.set_loadout_lists(GID, weapons=["탱커", "딜러"], jobs=[])
        self.assertEqual(B.loadout_weapons(GID), ["탱커", "딜러"])
        self.assertEqual(B.loadout_jobs(GID), [])
        self.assertEqual(B.loadout_weapons(GID + 1), B.WEAPONS)  # 다른 서버는 그대로
        B.reset_loadout_lists(GID)
        self.assertEqual(B.loadout_weapons(GID), B.WEAPONS)

    def test_parse_names(self):
        self.assertEqual(B.parse_loadout_names("탱커, 딜러\n 힐  러 ,딜러,,"), ["탱커", "딜러", "힐 러"])
        for bad in ["가" * 21, "[태그]", "전투직", "none", ",".join(f"a{i}" for i in range(11))]:
            with self.assertRaises(ValueError, msg=bad):
                B.parse_loadout_names(bad)

    def test_same_name_in_both_lists_rejected(self):
        B.set_loadout_lists(GID, weapons=["검"])
        with self.assertRaises(ValueError):
            B.set_loadout_lists(GID, jobs=["검"])

    def test_panel_uses_server_list_and_layout(self):
        B.set_loadout_lists(GID, weapons=[f"w{i}" for i in range(10)], jobs=[f"j{i}" for i in range(10)])
        view = B.LoadoutPanelView(SimpleNamespace(id=GID))
        buttons = [c for c in view.children]
        self.assertEqual(len(buttons), 21)
        ids = [b.custom_id for b in buttons]
        self.assertIn("btn_loadout_weapon_w9", ids)
        self.assertIn("btn_loadout_job_j0", ids)
        self.assertEqual(ids[-1], "btn_loadout_job_none")
        self.assertEqual(max(b.row for b in buttons), 4)

    def test_old_panel_custom_ids_still_work(self):
        pattern = B.LoadoutButton.__discord_ui_compiled_template__
        for custom_id, cat, name in [("btn_loadout_weapon_검", "weapon", "검"),
                                     ("btn_loadout_job_none", "job", B.LOADOUT_NONE_JOB)]:
            match = pattern.fullmatch(custom_id)
            item = discord.ui.Button(label="x", custom_id=custom_id)
            button = asyncio.run(B.LoadoutButton.from_custom_id(None, item, match))
            self.assertEqual((button.category, button.item_name), (cat, name))

    def test_select_view_uses_server_list(self):
        B.set_loadout_lists(GID, weapons=["탱커"], jobs=["요리"])
        view = B.LoadoutSelectView(SimpleNamespace(id=GID))
        weapon_select, job_select = view.children[0], view.children[1]
        self.assertEqual([o.value for o in weapon_select.options], ["탱커"])
        self.assertEqual([o.value for o in job_select.options], [B.LOADOUT_NONE_JOB, "요리"])

    def test_selection_rejects_name_not_in_server_list(self):
        B.set_loadout_lists(GID, weapons=["탱커"])
        followup = AsyncMock()
        interaction = SimpleNamespace(
            guild=SimpleNamespace(id=GID, roles=[]), user=SimpleNamespace(),
            response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=followup),
        )
        asyncio.run(B.process_loadout_selection(interaction, "검", None))
        self.assertIn("허용된", followup.await_args.args[0])

    def test_settings_has_loadout_screen(self):
        labels = [getattr(c, "label", None) for c in B.SettingsOperationsCategoryView(1, GID).children]
        self.assertIn("무기·직업", labels)
        self.assertTrue(hasattr(B, "LoadoutSettingsView"))


if __name__ == "__main__":
    unittest.main()
