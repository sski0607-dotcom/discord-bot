# -*- coding: utf-8 -*-
"""/통화예외등록 — 관리자가 멤버의 휴가를 대신 등록한다 (Discord 연결 없이 실행)."""
import asyncio
import os
import sys
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

os.environ.setdefault("DISCORD_TOKEN", "dummy-token")
os.environ.setdefault("MINIAPP_API_TOKEN", "test-token-0123456789abcdef0123456789")
os.environ.setdefault("GUILD_ID", "42")
os.environ.setdefault("GUILD_ADMIN_PIN", "7788")
os.environ.setdefault("WEB_SESSION_SECRET", "test-session-secret-0123456789abcdefghijklmn")

import bot as B  # noqa: E402
from commands import vacation as V  # noqa: E402
from tests._db import use_fresh_db, events as stored_events  # noqa: E402

GUILD_ID = 42
USER_ID = 7001


def day(offset):
    return (datetime.now(B.KST).date() + timedelta(days=offset)).isoformat()


class AdminVacationRegisterTests(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        B.VOICE_EXEMPTIONS.clear()
        self.addCleanup(B.VOICE_EXEMPTIONS.clear)

    def register(self, until, start=None, reason="군대", admin=True):
        interaction = SimpleNamespace(
            guild=SimpleNamespace(id=GUILD_ID, name="길드"),
            response=SimpleNamespace(defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        target = SimpleNamespace(id=USER_ID, mention=f"<@{USER_ID}>")
        with patch.object(V, "is_admin_or_mod", lambda _i: admin):
            asyncio.run(B.add_voice_exemption.callback(interaction, target, until, reason, start))
        interaction.followup.send.assert_awaited_once()
        return interaction.followup.send.await_args

    def saved(self):
        return B.VOICE_EXEMPTIONS.get(GUILD_ID, {}).get(str(USER_ID))

    def test_registers_to_same_record_as_vacation_request(self):
        reply = self.register(day(5), start=day(2))
        self.assertIn("등록 완료", reply.kwargs["embed"].title)
        record = self.saved()
        self.assertEqual((record["start"], record["until"], record["reason"]), (day(2), day(5), "군대"))
        events = stored_events(GUILD_ID, "VOICE_EXEMPT")
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]["action"], events[0]["start"], events[0]["until"]), ("add", day(2), day(5)))

    def test_start_defaults_to_today(self):
        self.register(day(1))
        self.assertEqual(self.saved()["start"], day(0))

    def test_invalid_input_saves_nothing(self):
        for until, start in (("내일", None), (day(-1), day(-3)), (day(1), day(3))):
            with self.subTest(until=until, start=start):
                self.assertIn("❌", self.register(until, start=start).args[0])
                self.assertIsNone(self.saved())

    def test_non_admin_is_refused(self):
        self.assertIn("관리자만", self.register(day(1), admin=False).args[0])
        self.assertIsNone(self.saved())


if __name__ == "__main__":
    unittest.main()
