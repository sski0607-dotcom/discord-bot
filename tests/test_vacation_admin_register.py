# -*- coding: utf-8 -*-
"""/통화예외등록·[대신 작성] 버튼 — 관리자가 멤버의 휴가를 대신 등록한다 (Discord 연결 없이 실행)."""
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

    def make_interaction(self):
        self.channel = SimpleNamespace(send=AsyncMock())
        return SimpleNamespace(
            guild=SimpleNamespace(id=GUILD_ID, name="길드"),
            user=SimpleNamespace(id=1, mention="<@1>"),
            channel=self.channel,
            response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )

    target = SimpleNamespace(id=USER_ID, mention=f"<@{USER_ID}>", bot=False)

    def register(self, until, start=None, reason="군대", admin=True):
        interaction = self.make_interaction()
        with patch.object(V, "is_admin_or_mod", lambda _i: admin):
            asyncio.run(B.add_voice_exemption.callback(interaction, self.target, until, reason, start))
        interaction.followup.send.assert_awaited_once()
        return interaction.followup.send.await_args.args[0]

    def saved(self):
        return B.VOICE_EXEMPTIONS.get(GUILD_ID, {}).get(str(USER_ID))

    def test_registers_to_same_record_as_vacation_request(self):
        reply = self.register(day(5), start=day(2))
        self.assertIn("대신 등록했습니다", reply)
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
                self.assertIn("❌", self.register(until, start=start))
                self.assertIsNone(self.saved())
                self.channel.send.assert_not_awaited()

    def test_non_admin_is_refused(self):
        self.assertIn("관리자만", self.register(day(1), admin=False))
        self.assertIsNone(self.saved())

    def test_embed_with_proxy_button_is_posted(self):
        self.register(day(5), start=day(2))
        sent = self.channel.send.await_args.kwargs
        for text in (self.target.mention, day(2), day(5), "군대"):
            self.assertIn(text, sent["embed"].description)
        self.assertEqual([c.custom_id for c in sent["view"].children], [V.VACATION_PROXY_CUSTOM_ID])

    def test_embed_goes_to_vacation_channel_when_configured(self):
        notice = SimpleNamespace(send=AsyncMock())
        with patch.object(V, "_find_vacation_notice_channel", lambda _g: notice):
            self.register(day(1))
        notice.send.assert_awaited_once()
        self.channel.send.assert_not_awaited()

    def test_reregister_tells_admin_the_old_period(self):
        self.register(day(3))
        self.assertIn("기존 휴가", self.register(day(6)))
        self.assertEqual(self.saved()["until"], day(6))

    def test_button_opens_member_picker_for_admin_only(self):
        for admin in (True, False):
            interaction = self.make_interaction()
            with patch.object(V, "is_momo_admin", lambda _m: admin):
                asyncio.run(V._open_vacation_proxy(interaction))
            sent = interaction.response.send_message.await_args.kwargs
            self.assertTrue(sent["ephemeral"])
            self.assertEqual("view" in sent, admin)

    def test_modal_registers_picked_member(self):
        async def run():
            modal = V.VacationProxyModal(self.target)
            modal.start_input._value, modal.end_input._value, modal.reason_input._value = "", day(4), "여행"
            interaction = self.make_interaction()
            await modal.on_submit(interaction)
        asyncio.run(run())
        record = self.saved()
        self.assertEqual((record["start"], record["until"], record["reason"]), (day(0), day(4), "여행"))

    def test_request_embed_has_proxy_button_and_views_are_persistent(self):
        async def run():
            return V.VacationApprovalView("r1"), V.VacationProxyView()
        for view in asyncio.run(run()):
            self.assertIn(V.VACATION_PROXY_CUSTOM_ID, [c.custom_id for c in view.children])
            self.assertTrue(view.is_persistent())


if __name__ == "__main__":
    unittest.main()
