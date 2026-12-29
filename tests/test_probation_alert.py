# -*- coding: utf-8 -*-
"""수습 기간이 끝난 멤버를 승급 알림 채널에 알리는지 검증 — commands/probation.py

    python -m unittest tests.test_probation_alert -v
"""
import asyncio
import os
import sys
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

os.environ.setdefault("DISCORD_TOKEN", "dummy-token")
os.environ.setdefault("MINIAPP_API_TOKEN", "test-token-0123456789abcdef0123456789")
os.environ.setdefault("GUILD_ID", "42")
os.environ.setdefault("GUILD_ADMIN_PIN", "7788")
os.environ.setdefault("WEB_SESSION_SECRET", "test-session-secret-0123456789abcdefghijklmn")

import bot as B  # noqa: E402
import discord  # noqa: E402
from commands import probation as P  # noqa: E402
from tests._db import use_fresh_db  # noqa: E402

GID, ALERT_ID, ADMIN_ID = 42, 9001, 9002
PROBATION = SimpleNamespace(id=3, name="월영 수습생", mention="<@&3>")
FULL = SimpleNamespace(id=2, name="월영 길드원", mention="<@&2>")
FULL2 = SimpleNamespace(id=4, name="은월 길드원", mention="<@&4>")
NOW = datetime(2026, 12, 27, 10, 0, tzinfo=B.KST)


class FakeTextChannel(discord.TextChannel):
    def __init__(self, cid):  # noqa: D401 - 부모 생성자를 부르지 않는 대역
        self.id = cid
        self.sent = []
        self.fail = False

    @property
    def mention(self):
        return f"<#{self.id}>"

    async def send(self, **kwargs):
        if self.fail:
            raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "no access")
        self.sent.append(kwargs)


class ProbationAlertBase(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        P._PROBATION_ALERT_ERROR_DATES.clear()
        self.alert, self.admin = FakeTextChannel(ALERT_ID), FakeTextChannel(ADMIN_ID)
        self.guild = SimpleNamespace(id=GID, name="테스트길드", members=[],
                                     get_channel={ALERT_ID: self.alert, ADMIN_ID: self.admin}.get)
        B.set_guild_setting(GID, "probation_role_ids", [PROBATION.id])
        B.set_guild_setting(GID, "guild_member_role_ids", [FULL.id])
        B.set_guild_setting(GID, "probation_alert_channel_id", ALERT_ID)
        self.errors = []

        async def record_error(guild, title, detail):
            self.errors.append(title)

        patcher = mock.patch.object(P, "send_error_log", record_error)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add(self, uid, end=None, roles=(PROBATION,), joined_days_ago=0):
        member = SimpleNamespace(id=uid, bot=False, guild=self.guild, roles=list(roles), display_name=f"멤버{uid}",
                                 mention=f"<@{uid}>", joined_at=NOW - timedelta(days=joined_days_ago))
        self.guild.members.append(member)
        if end:
            B.set_guild_setting(GID, B.momo_probation_key(uid), {"start": "2026-12-20", "end": end})
        return member

    def run_at(self, now=NOW):
        return asyncio.run(P.momo_send_probation_alerts(self.guild, now))


class ProbationAlertTest(ProbationAlertBase):
    def test_alerts_once_on_end_date(self):
        self.add(1, "2026-12-27")
        self.add(2, "2026-12-28")
        self.assertEqual(self.run_at(), 1)
        text = self.alert.sent[0]["embed"].description
        self.assertIn("<@1>", text)
        self.assertNotIn("<@2>", text)
        self.assertEqual(self.run_at(), 0)
        self.assertEqual(self.run_at(NOW + timedelta(days=1)), 1)
        self.assertEqual(len(self.alert.sent), 2)

    def test_extension_alerts_again_on_new_end(self):
        self.add(1, "2026-12-27")
        self.run_at()
        record = dict(B.momo_probation_record(GID, 1), end="2026-12-30")
        B.set_guild_setting(GID, B.momo_probation_key(1), record)
        self.assertEqual(self.run_at(), 0)
        self.assertEqual(self.run_at(NOW + timedelta(days=3)), 1)

    def test_not_before_nine(self):
        self.add(1, "2026-12-27")
        self.assertEqual(self.run_at(NOW.replace(hour=8)), 0)
        self.assertEqual(self.run_at(NOW.replace(hour=9)), 1)

    def test_missing_record_counts_from_join_date(self):
        self.add(1, joined_days_ago=10)
        self.add(2, joined_days_ago=2)
        self.assertEqual(self.run_at(), 1)
        self.assertEqual(self.alert.sent[0]["embed"].fields[1].name, "입단일 / 경과일")
        self.assertEqual(B.momo_probation_record(GID, 2)["end"], "2027-01-01")

    def test_skips_members_already_promoted_or_not_probation(self):
        self.add(1, "2026-12-01", roles=(PROBATION, FULL))
        self.add(2, "2026-12-01", roles=(FULL,))
        self.assertEqual(self.run_at(), 0)

    def test_falls_back_to_verify_admin_channel(self):
        B.delete_guild_setting(GID, "probation_alert_channel_id")
        B.set_guild_setting(GID, "verify_admin_channel_id", ADMIN_ID)
        self.add(1, "2026-12-27")
        self.assertEqual(self.run_at(), 1)
        self.assertEqual(len(self.admin.sent), 1)

    def test_failure_logs_once_and_retries(self):
        self.add(1, "2026-12-27")
        self.alert.fail = True
        self.run_at()
        self.run_at()
        self.assertEqual(len(self.errors), 1)
        self.alert.fail = False
        self.assertEqual(self.run_at(), 1)

    def test_feature_off(self):
        B.set_guild_setting(GID, "feature:probation_alert", False)
        self.add(1, "2026-12-27")
        self.assertEqual(self.run_at(), 0)

    def test_card_per_member_with_buttons(self):
        self.add(1, "2026-12-27")
        self.add(2, "2026-12-27")
        self.assertEqual(self.run_at(), 2)
        self.assertEqual([i.item.custom_id for i in self.alert.sent[0]["view"].children],
                         ["probation_promote:1", "probation_extend:1:2026-12-27"])

    def test_members_listed_by_old_alert_get_a_card(self):
        self.add(1, "2026-12-27")
        record = dict(B.momo_probation_record(GID, 1), alerted_end="2026-12-27")
        B.set_guild_setting(GID, B.momo_probation_key(1), record)
        self.assertEqual(self.run_at(), 1)

    def test_channel_is_in_settings(self):
        self.assertIn("probation_alert_channel_id", B.SETTINGS_TEXT_CHANNELS)

    def test_loop_runs_every_guild(self):
        self.add(1, "2026-12-27")
        with mock.patch.object(sys.modules["momo_app"], "bot", SimpleNamespace(guilds=[self.guild])), \
                mock.patch.object(P, "PROBATION_ALERT_HOUR", 0):
            B.set_guild_setting(GID, B.momo_probation_key(1), {"start": "2020-01-01", "end": "2020-01-08"})
            asyncio.run(P.probation_alert_loop.coro())
        self.assertEqual(len(self.alert.sent), 1)


class ProbationCardButtonTest(ProbationAlertBase):
    """카드의 승급·연장 버튼."""

    def setUp(self):
        super().setUp()
        roles = {r.id: r for r in (PROBATION, FULL, FULL2)}
        self.guild.get_role = roles.get
        self.guild.get_member = lambda uid: next((m for m in self.guild.members if m.id == uid), None)

        async def fetch_member(uid):
            return self.guild.get_member(uid)

        self.guild.fetch_member = fetch_member
        self.dms, self.replies, self.edits = [], [], []

        async def dm(guild, member, role):
            self.dms.append((member.id, role.name))

        for name, value in (("_send_promotion_dm", dm),
                            ("can_review_verification", lambda m: getattr(m, "staff", False)),
                            ("momo_can_manage_target", lambda a, t: getattr(a, "staff", False)),
                            ("is_verification_role_allowed", lambda g, r: r is not None)):
            patcher = mock.patch.object(P, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add(self, uid, *args, **kwargs):
        member = super().add(uid, *args, **kwargs)

        async def add_roles(role, reason=None):
            member.roles.append(role)

        async def remove_roles(*roles, reason=None):
            member.roles = [r for r in member.roles if r not in roles]

        member.add_roles, member.remove_roles = add_roles, remove_roles
        return member

    def click(self, button, staff=True):
        async def defer(**kwargs):
            pass

        async def reply(content=None, **kwargs):
            self.replies.append((content, kwargs))

        async def edit(**kwargs):
            self.edits.append(kwargs)

        embed = discord.Embed(title="🔔 [승급 대상] 멤버1", description="x")
        interaction = SimpleNamespace(
            guild=self.guild, user=SimpleNamespace(id=99, staff=staff, mention="<@99>"),
            response=SimpleNamespace(defer=defer), followup=SimpleNamespace(send=reply),
            message=SimpleNamespace(id=1, embeds=[embed], edit=edit))
        asyncio.run(button.callback(interaction))

    def test_promote(self):
        member = self.add(1, "2026-12-27")
        self.click(P.ProbationPromoteButton(1))
        self.assertEqual(member.roles, [FULL])
        self.assertIsNone(B.momo_probation_record(GID, 1))
        self.assertIsNone(self.edits[0]["view"])
        self.assertEqual(self.edits[0]["embed"].title, "🎉 [정식 길드원 승급 완료] 멤버1")
        self.assertEqual(self.dms, [(1, "월영 길드원")])

    def test_promote_matches_role_by_name(self):
        B.set_guild_setting(GID, "guild_member_role_ids", [FULL2.id, FULL.id])
        member = self.add(1, "2026-12-27")
        self.click(P.ProbationPromoteButton(1))
        self.assertEqual(member.roles, [FULL])

    def test_promote_asks_when_role_is_ambiguous(self):
        B.set_guild_setting(GID, "guild_member_role_ids", [FULL2.id, FULL.id])
        with mock.patch.object(PROBATION, "name", "수습생"):
            member = self.add(1, "2026-12-27")
            self.click(P.ProbationPromoteButton(1))
        self.assertEqual(member.roles, [PROBATION])
        self.assertIsInstance(self.replies[0][1]["view"], P.ProbationRolePickView)

    def test_extend_once_per_card(self):
        self.add(1, "2026-12-27")
        button = P.ProbationExtendButton(1, "2026-12-27")
        self.click(button)
        record = B.momo_probation_record(GID, 1)
        expected = max(datetime(2026, 12, 27).date(), datetime.now(B.KST).date()) + timedelta(days=7)
        self.assertEqual(record["end"], expected.isoformat())
        self.assertEqual(record["extended_days"], 7)
        self.assertEqual([i.item.disabled for i in self.edits[0]["view"].children], [False, True])
        self.click(button)
        self.assertEqual(B.momo_probation_record(GID, 1), record)

    def test_non_staff_is_refused(self):
        member = self.add(1, "2026-12-27")
        self.click(P.ProbationPromoteButton(1), staff=False)
        self.click(P.ProbationExtendButton(1, "2026-12-27"), staff=False)
        self.assertEqual(member.roles, [PROBATION])
        self.assertEqual(B.momo_probation_record(GID, 1)["end"], "2026-12-27")

    def test_member_gone_closes_card(self):
        self.click(P.ProbationPromoteButton(1))
        self.assertIsNone(self.edits[0]["view"])


if __name__ == "__main__":
    unittest.main()
