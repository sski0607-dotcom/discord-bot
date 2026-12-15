# -*- coding: utf-8 -*-
"""⏰ 예약 5분 전 DM 알림의 봇 연결(30초 반복 작업) 검증.

    python -m unittest tests.test_guild_reserve_dm_loop -v

- 봇이 준비되면 features/guild_site.py 의 30초 반복 작업이 사이트 상태를 훑어
  주인·손님에게 DM 을 보낸다
- 보낸 표시는 SQLite FORGE_LOG(dm_notice) 로 남아 재시작해도 같은 예약에 다시 가지 않는다
- 사이트를 끈 봇(GUILD_WEB_ENABLED=0)에서는 이 작업을 켜지 않는다
"""
import asyncio
import os
import sys
import unittest
from datetime import timedelta
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")

import guild_web as G  # noqa: E402
import momo_app as B  # noqa: E402
import storage  # noqa: E402
import features.guild_site as site  # noqa: E402
from tests._db import events, use_fresh_db  # noqa: E402
from tests.test_guild_reserve_dm import FakeBot  # noqa: E402

GID = 999


class FakeGuild:
    def __init__(self, guild_id=GID):
        self.id = guild_id
        self.name = "테스트 길드"
        self.members = []


def live_state():
    """'지금부터 2분 뒤' 시작하는 대장장이 예약 — 실제 시각으로 도는 경로를 검사한다."""
    now = G.now_kst()
    start = now + timedelta(seconds=120)
    state = G._blank_state()
    G.apply_event(state, {
        "v": 2, "action": "shop_create", "id": 7, "name": "쨈스대장간", "owner": "쨈미",
        "type": "craft", "pin_hash": "salt$hash", "owner_discord_id": "111",
        "owner_discord_name": "쨈미", "created_at": "2026-12-15 20:00",
    })
    G.apply_event(state, {
        "v": 2, "action": "slot_open", "id": 1, "shop_id": 7,
        "date": start.strftime("%Y-%m-%d"), "start": "00:00", "end": "23:30",
        "comment": "", "created_at": "2026-12-15 20:00",
    })
    G.apply_event(state, {
        "v": 2, "action": "reserve", "id": 3, "shop_id": 7, "kind": "craft", "slot_id": 1,
        "start": start.strftime("%H:%M"), "minutes": 60, "hours": 1,
        "date": start.strftime("%Y-%m-%d"), "user_name": "달빛", "memo": "",
        "cancel_hash": "salt$hash",
        "created_at": (start - timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M"),
        "reserver_discord_id": "222", "reserver_discord_name": "달빛",
    })
    return state


class ReminderLoopTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        use_fresh_db(B)
        G.FORGE_STATE.clear()
        self.bot = FakeBot()
        self.patch = patch.object(B, "bot", self.bot)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(G.FORGE_STATE.clear)

    async def test_pass_sends_dm_and_records_forge_log(self):
        G.FORGE_STATE[GID] = live_state()
        self.bot.guilds = [FakeGuild()]
        results = await site.run_reserve_reminder_pass()

        self.assertEqual(results[0]["sent"], ["owner", "guest"])
        dms = {key: [embed.title for embed in user.sent] for key, user in self.bot.users.items() if user.sent}
        self.assertEqual(dms["111"], ["⏰ 5분 뒤 예약 알림"])
        self.assertEqual(dms["222"], ["⏰ 5분 뒤 대장장이 예약 시간이에요"])

        stored = events(GID, "FORGE_LOG")
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["action"], "dm_notice")
        self.assertEqual(stored[0]["key"], "7:3")

        # 다음 차례(30초 뒤)에는 다시 보내지 않는다.
        again = await site.run_reserve_reminder_pass()
        self.assertEqual(again, [])
        self.assertEqual(sum(len(user.sent) for user in self.bot.users.values()), 2)

    async def test_restart_replays_forge_log_without_resending(self):
        G.FORGE_STATE[GID] = live_state()
        self.bot.guilds = [FakeGuild()]
        await site.run_reserve_reminder_pass()

        # Render 재시작: DB 를 다시 읽어 상태를 새로 만든다.
        rebuilt_state = G._blank_state()
        for event in events(GID, "FORGE_LOG"):
            G.apply_event(rebuilt_state, event)
        G.FORGE_STATE[GID] = rebuilt_state
        self.assertIn("7:3", rebuilt_state["dm_notices"])

        bot2 = FakeBot()
        with patch.object(B, "bot", bot2):
            again = await site.run_reserve_reminder_pass()
        self.assertEqual(again, [])
        self.assertEqual(bot2.users, {})

    async def test_guild_failure_does_not_stop_the_pass(self):
        class BrokenGuild(FakeGuild):
            def __init__(self, guild_id=GID):
                self.id = guild_id
                self.name = "읽을 수 없는 길드"

            @property
            def members(self):
                raise RuntimeError("서버 정보를 읽지 못했습니다")

        G.FORGE_STATE[GID] = live_state()
        self.bot.guilds = [BrokenGuild(), FakeGuild()]
        results = await site.run_reserve_reminder_pass()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["sent"], ["owner", "guest"])


class LoopWiringTest(unittest.TestCase):
    def test_loop_runs_every_30_seconds(self):
        self.assertEqual(site.reserve_reminder_loop.seconds, 30)
        self.assertEqual(site.RESERVE_REMINDER_SECONDS, 30)

    def test_status_is_reported_to_the_site(self):
        """배포 뒤 `/guild/api/session` 의 reserve_reminder 로 반복 작업이 켜졌는지 본다."""
        status = site.reserve_reminder_status()
        self.assertEqual(status["seconds"], 30)
        self.assertTrue(status["enabled"])
        self.assertIn("running", status)
        self.assertIs(site.GuildSiteGlobals().get("reserve_reminder_status"), site.reserve_reminder_status)

    def test_site_off_leaves_the_loop_alone(self):
        with patch.object(site, "GUILD_WEB_ENABLED", False):
            self.assertFalse(site.start_reserve_reminder_loop())

    def test_start_helper_is_exposed_to_the_bot(self):
        """momo_app 이 on_ready 에서 부를 수 있게 이름이 올라와 있어야 한다."""
        self.assertIn("start_reserve_reminder_loop", site.__all__)
        self.assertTrue(callable(getattr(B, "start_reserve_reminder_loop", None)))


if __name__ == "__main__":
    unittest.main()
