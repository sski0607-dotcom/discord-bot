# -*- coding: utf-8 -*-
"""방송방: /설정에서 지정한 음성방에서는 혼자 있거나 헤드셋을 꺼도 통화시간이 오른다."""
import asyncio
import os
import sys
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")

import discord  # noqa: E402
import momo_app as B  # noqa: E402
import commands.settings as settings  # noqa: E402
import commands.voice as voice  # noqa: E402
from tests._db import use_fresh_db  # noqa: E402

GID, LIVE, OTHER, ROLE = 777, 10, 11, 55


class BroadcastVoiceTests(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        B.GUILD_SETTINGS_CACHE.pop(GID, None)
        B.VOICE_ACTIVE_SESSIONS.clear()
        self.addCleanup(B.VOICE_ACTIVE_SESSIONS.clear)
        self.addCleanup(B.GUILD_SETTINGS_CACHE.pop, GID, None)
        self.log = AsyncMock()
        for module, name, value in ((voice, "is_target_member", lambda m: True), (voice, "log_voice_duration", self.log)):
            p = patch.object(module, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.guild = SimpleNamespace(id=GID, afk_channel=None)
        self.channels = {cid: self.channel(cid) for cid in (LIVE, OTHER)}
        self.guild.get_channel = self.channels.get

    def channel(self, cid):
        ch = MagicMock(spec=discord.VoiceChannel)
        ch.id, ch.guild, ch.members, ch.mention = cid, self.guild, [], f"<#{cid}>"
        return ch

    def join(self, cid, uid, *, deaf=False, server_deaf=False):
        self.channels[cid].members.append(SimpleNamespace(
            id=uid, bot=False, voice=SimpleNamespace(self_deaf=deaf, deaf=server_deaf)))

    def update(self, cid):
        asyncio.run(B.update_voice_channel_members(self.channels[cid]))

    def active(self, uid):
        return bool(B.VOICE_ACTIVE_SESSIONS.get((GID, uid), {}).get("active"))

    def test_deaf_counts_only_in_broadcast_room(self):
        B.set_guild_setting(GID, B.BROADCAST_VOICE_KEY, LIVE)
        self.join(LIVE, 1, deaf=True)
        self.join(LIVE, 2, server_deaf=True)
        self.join(OTHER, 3, deaf=True)
        self.join(OTHER, 4)
        self.update(LIVE)
        self.update(OTHER)
        self.assertEqual([self.active(u) for u in (1, 2, 3, 4)], [True, True, False, True])

    def test_unset_keeps_old_rule(self):
        self.join(LIVE, 1, deaf=True)
        self.join(LIVE, 2)
        self.update(LIVE)
        self.assertEqual([self.active(1), self.active(2)], [False, True])

    def test_alone_counts_only_in_broadcast_room(self):
        B.set_guild_setting(GID, B.BROADCAST_VOICE_KEY, LIVE)
        self.join(LIVE, 1, deaf=True)
        self.join(OTHER, 2)
        self.update(LIVE)
        self.update(OTHER)
        self.assertEqual([self.active(1), self.active(2)], [True, False])

    def test_afk_room_still_does_not_count(self):
        B.set_guild_setting(GID, B.BROADCAST_VOICE_KEY, LIVE)
        self.join(LIVE, 1, deaf=True)
        self.update(LIVE)
        self.assertTrue(self.active(1))
        B.set_guild_setting(GID, "afk_voice_channel_id", LIVE)
        self.update(LIVE)
        self.assertFalse(self.active(1))

    def test_select_and_clear_apply_to_people_already_inside(self):
        self.join(LIVE, 1, deaf=True)
        self.join(LIVE, 2)
        self.update(LIVE)
        self.assertFalse(self.active(1))

        async def run():
            view = settings.ChannelSettingsView(9, GID, channel_kind="voice")
            select = next(i for i in view.children if getattr(i, "setting_key", None) == B.BROADCAST_VOICE_KEY)
            interaction = SimpleNamespace(guild=self.guild, response=AsyncMock(), followup=AsyncMock(),
                                          edit_original_response=AsyncMock())
            with patch.object(type(select), "values", [SimpleNamespace(id=LIVE)]):
                await select.callback(interaction)
            self.assertTrue(self.active(1))
            self.assertIn("혼자 있거나 헤드셋을 꺼도", str(interaction.edit_original_response.call_args.kwargs["embed"].to_dict()))
            session = B.VOICE_ACTIVE_SESSIONS[(GID, 1)]
            session["start_time"] -= timedelta(seconds=100)
            await view.clear_selected(interaction)

        asyncio.run(run())
        self.assertFalse(self.active(1))
        self.assertTrue(self.active(2))
        self.assertGreaterEqual(self.log.call_args.args[3], 100)  # 해제 전까지 쌓인 시간은 저장된다


if __name__ == "__main__":
    unittest.main()
