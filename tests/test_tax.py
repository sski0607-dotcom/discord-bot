# -*- coding: utf-8 -*-
"""💰 마을 세금 — 역할로 정하는 대상, 목표·반값·작물, 신고, 승인·반려·취소, 복원, 사이트 현황."""
import asyncio
import os
import sys
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from flask import Flask

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")

import guild_tax as T  # noqa: E402
import guild_web as GW  # noqa: E402
import momo_app as B  # noqa: E402
from tests._db import events, use_fresh_db  # noqa: E402

GID = 4242
ROLE = SimpleNamespace(id=50, mention="<@&50>")
MERCHANT = SimpleNamespace(id=56)


def person(user_id, name, admin=False, taxed=False):
    return SimpleNamespace(id=user_id, display_name=name, name=f"user{user_id}", bot=False,
                           mention=f"<@{user_id}>", is_admin=admin, send=AsyncMock(),
                           roles=[ROLE] if taxed else [])


class FakeInteraction:
    def __init__(self, guild, user, message=None):
        self.guild, self.user, self.message = guild, user, message
        self.channel = guild.panel_channel
        self.edit_original_response = AsyncMock()
        self.response = SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock())
        self.followup = SimpleNamespace(send=AsyncMock())

    def said(self):
        call = self.followup.send.await_args or self.response.send_message.await_args
        return call.args[0] if call.args else ""


class ParseTests(unittest.TestCase):
    def test_gold(self):
        for text, value in {"1200000": 1200000, "1,200,000": 1200000, "120만": 1200000, "1.5만 골드": 15000}.items():
            self.assertEqual(T.parse_gold(text), value)
        for bad in ("", "-5", "만", "0.5", "1만2천", "abc"):
            with self.assertRaises(T.TaxError):
                T.parse_gold(bad)


class TaxFlowTests(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        B.TAX_STATES.pop(GID, None)
        self.addCleanup(B.TAX_STATES.pop, GID, None)
        self.admin = person(1, "관리", admin=True)
        self.user = person(2, "[길드원] 달빛", taxed=True)
        self.other = person(3, "구름", taxed=True)
        self.guild = SimpleNamespace(id=GID, name="테스트", members=[self.admin, self.user, self.other])
        self.guild.get_role = {ROLE.id: ROLE, MERCHANT.id: MERCHANT}.get
        self.guild.panel_channel = SimpleNamespace(id=70, mention="<#70>", send=AsyncMock())
        self.guild.get_channel = {70: self.guild.panel_channel}.get
        self.guild.get_member = lambda uid: next((m for m in self.guild.members if m.id == uid), None)
        import commands.settings
        import commands.tax as module
        import features.database
        self.settings = commands.settings
        self.database = features.database
        B.VOICE_EXEMPTIONS.pop(GID, None)
        self.addCleanup(B.VOICE_EXEMPTIONS.pop, GID, None)
        self.module = module
        p = patch.object(module, "is_admin_or_mod", lambda interaction: interaction.user.is_admin)
        p.start()
        self.addCleanup(p.stop)
        self.week = module._tax_week()
        previous = os.environ.get("GUILD_ADMIN_PIN")
        os.environ["GUILD_ADMIN_PIN"] = "135790"
        self.addCleanup(lambda: os.environ.pop("GUILD_ADMIN_PIN") if previous is None
                        else os.environ.update(GUILD_ADMIN_PIN=previous))
        GW._PIN_ATTEMPTS.clear()
        self.addCleanup(GW._PIN_ATTEMPTS.clear)
        B.TAX_STATES[GID] = T.new_state()
        app = Flask("tax-test")
        fake_bot = SimpleNamespace(guilds=[self.guild], get_guild=lambda gid: self.guild)
        GW.init_guild_web(app, fake_bot, {"GUILD_ID": GID, "TAX_STATES": B.TAX_STATES, "log_tax_action": B.log_tax_action},
                          runner=lambda coro: asyncio.run(coro), testing=True)
        self.client = app.test_client()
        B.set_guild_setting(GID, B.TAX_ROLE_SETTING_KEY, [ROLE.id])
        B.sync_tax_members(self.guild)
        self.assertEqual(self.save([{"id": "2", "crop": "쥬란", "qty": "12"}]).status_code, 200)

    def save(self, members=(), gold="120만", pin="135790", merchant_qty="300"):
        csrf = self.client.get("/guild/api/session").get_json()["csrf"]
        return self.client.post("/guild/api/admin", headers={"X-CSRF-Token": csrf}, json={
            "action": "tax_roster", "pin": pin, "base_gold": gold,
            "merchant_qty": merchant_qty, "members": list(members)})

    def press(self, user, embed, action):
        """승인 채널에 올라온 메시지의 버튼을 누른다."""
        async def run():
            message = SimpleNamespace(embeds=[embed], edit=AsyncMock())
            interaction = FakeInteraction(self.guild, user, message)
            view = B.TaxUndoView() if action == "undo" else B.TaxReviewView()
            await getattr(view, action).callback(interaction)
            return interaction
        return asyncio.run(run())

    def panel(self, user, button):
        async def run():
            interaction = FakeInteraction(self.guild, user)
            await getattr(B.TaxPanelView(), button).callback(interaction)
            return interaction
        return asyncio.run(run())

    def report(self, user, gold="", qty=None, button="report"):
        """패널 버튼 → 입력창 → 제출. 승인 채널에 올라온 임베드를 돌려준다."""
        async def run():
            opened = FakeInteraction(self.guild, user)
            await getattr(B.TaxPanelView(), button).callback(opened)
            modal = opened.response.send_modal.await_args.args[0]
            if modal.gold is not None:
                modal.gold._value = gold
            if qty is not None:
                modal.qty._value = str(qty)
            self.guild.panel_channel.send.reset_mock()
            await modal.on_submit(FakeInteraction(self.guild, user))
            sent = self.guild.panel_channel.send.await_args
            return sent.kwargs["embed"] if sent else None
        return asyncio.run(run())

    def row(self, name, week=None):
        return next(r for r in T.member_rows(B.TAX_STATES[GID], week or self.week) if r["name"] == name)

    def names(self, week=None):
        return {info["name"] for info in T.roster_for(B.TAX_STATES[GID], week or self.week).values()}

    def test_targets_follow_the_role(self):
        self.assertEqual(self.names(), {"달빛", "구름"})  # 관리는 역할이 없어 빠진다
        self.user.roles = []
        self.admin.roles = [ROLE]
        B.sync_tax_members(self.guild)
        self.assertEqual(self.names(), {"구름", "관리"})
        self.assertIn("대상이 아니라서", self.panel(self.user, "report").said())
        self.user.roles = [ROLE]
        B.sync_tax_members(self.guild)
        self.assertEqual(self.row("달빛")["crop"], "쥬란")  # 다시 받으면 예전 설정을 이어 쓴다
        self.assertEqual(B.sync_tax_members(self.guild), 0)

    def make_merchant(self, member, *roles):
        B.set_guild_setting(GID, B.TAX_MERCHANT_ROLE_SETTING_KEY, [MERCHANT.id])
        member.roles = [MERCHANT, *roles]
        B.sync_tax_members(self.guild)

    def test_potion_merchant_pays_only_crops(self):
        self.make_merchant(self.other)
        modal = self.panel(self.other, "report").response.send_modal.await_args.args[0]
        self.assertIsNone(modal.gold)
        self.assertIn("농작물", modal.qty.label)
        self.press(self.admin, self.report(self.other, qty=60), "approve")
        row = self.row("구름")
        self.assertEqual((row["gold_goal"], row["qty_left"], row["status"]), (0, 240, "partial"))
        self.press(self.admin, self.report(self.other, qty=240), "approve")
        self.assertEqual(self.row("구름")["status"], "done")
        embed = self.panel(self.other, "mine").followup.send.await_args.kwargs["embed"]
        self.assertIn("🧪 포션상인 (농작물만)", [field.value for field in embed.fields])

    def test_merchant_role_wins_and_old_setting_returns(self):
        self.make_merchant(self.user, ROLE)
        self.assertEqual((self.row("달빛")["merchant"], self.row("달빛")["qty_goal"]), (True, 300))
        self.assertEqual(self.save([{"id": "2", "crop": "쥬란", "qty": "3"}]).status_code, 400)
        self.assertEqual(self.save(merchant_qty="150").status_code, 200)
        self.assertEqual(self.row("달빛")["qty_goal"], 150)
        self.assertEqual(self.save(merchant_qty="").status_code, 400)
        self.user.roles = [ROLE]
        B.sync_tax_members(self.guild)
        row = self.row("달빛")
        self.assertEqual((row["merchant"], row["crop"], row["qty_goal"], row["gold_goal"]), (False, "쥬란", 12, 1200000))

    def test_merchant_is_not_counted_when_quantity_is_zero(self):
        self.make_merchant(self.user, ROLE)
        self.press(self.admin, self.report(self.user, qty=60), "approve")
        self.assertEqual(self.save(merchant_qty="0").status_code, 200)
        self.assertEqual(self.names(), {"구름"})  # 세금 역할을 같이 가졌어도 일반 길드원으로 잡히지 않는다
        self.assertEqual(B.sync_tax_members(self.guild), 0)
        self.assertEqual(T.week_payload(B.TAX_STATES[GID], self.week, self.week)["summary"]["total"], 1)
        self.assertIn("대상이 아니라서", self.panel(self.user, "report").said())
        self.assertEqual(self.save(merchant_qty="100").status_code, 200)
        self.assertEqual(self.row("달빛")["qty_paid"], 60)  # 다시 켜면 예전 신고도 그대로 보인다

    def test_merchant_goal_starts_on_december_31(self):
        weeks = ("2026-12-24", "2026-12-31", "2027-01-07")
        state = T.new_state()
        for event in ({"action": "member_join", "user_id": "1", "name": "가", "merchant": True, "week": weeks[0]},
                      {"action": "merchant_qty", "qty": 0, "week": weeks[0]},
                      {"action": "report", "id": 1, "name": "가", "user_id": "1", "qty": 120, "week": weeks[1]},
                      {"action": "approve", "id": 1}):
            T.apply_event(state, event)
        self.assertEqual(T.member_rows(state, weeks[0]), [])  # 그 전 주 집계는 그대로 둔다
        row = T.member_rows(state, weeks[1])[0]
        self.assertEqual((row["gold_goal"], row["qty_left"], row["status"]), (0, 180, "partial"))
        self.assertEqual(T.member_rows(state, weeks[2])[0]["status"], "none")
        T.apply_event(state, {"action": "merchant_qty", "qty": 200, "week": weeks[1]})
        self.assertEqual([T.merchant_qty_for(state, week) for week in weeks], [0, 200, 200])

    def test_becoming_merchant_while_modal_is_open(self):
        async def run():
            opened = FakeInteraction(self.guild, self.user)
            await B.TaxPanelView().report.callback(opened)
            modal = opened.response.send_modal.await_args.args[0]
            modal.gold._value = "10만"
            self.make_merchant(self.user, ROLE)
            submitted = FakeInteraction(self.guild, self.user)
            await modal.on_submit(submitted)
            return submitted
        self.assertIn("종류가 바뀌었습니다", asyncio.run(run()).said())
        self.assertEqual(B.TAX_STATES[GID]["records"], {})

    def test_weekly_crop_and_potion_sets(self):
        self.assertEqual(self.save([{"id": "3", "crop": "포린", "qty": ""}]).status_code, 200)
        self.assertEqual(self.row("구름")["qty_goal"], 48)
        # 골드와 작물을 둘 다 내고 승인되어야 포션이 생긴다
        for gold, qty, sets in (("120만", None, 0), ("", 47, 0), ("", 1, 4), ("30만", None, 5)):
            embed = self.report(self.other, gold, qty)
            before = self.row("구름")["potion_sets"]
            self.press(self.admin, embed, "approve")
            self.assertEqual((self.row("구름")["potion_sets"], self.row("구름")["potion_goal"]), (sets, 4), (gold, qty, before))

    def test_undecided_crop_needs_only_gold_for_potions(self):
        self.press(self.admin, self.report(self.other, "119만"), "approve")
        self.assertEqual(self.row("구름")["potion_sets"], 0)
        self.press(self.admin, self.report(self.other, "1만"), "approve")
        self.assertEqual(self.row("구름")["potion_sets"], 4)

    def test_sync_does_not_drop_everyone_when_role_is_missing(self):
        self.guild.get_role = lambda role_id: None
        self.assertEqual(B.sync_tax_members(self.guild), 0)
        self.assertEqual(len(self.names()), 2)
        B.set_guild_setting(GID, B.TAX_ROLE_SETTING_KEY, [])  # 관리진이 직접 비우면 대상이 없어진다
        B.sync_tax_members(self.guild)
        self.assertEqual(self.names(), set())

    def test_half_tax_follows_base_goal(self):
        self.save([{"id": "3", "half": True}])
        self.assertEqual((self.row("구름")["gold_goal"], self.row("달빛")["gold_goal"]), (600000, 1200000))
        self.save(gold="200만")
        self.assertEqual((self.row("구름")["gold_goal"], self.row("달빛")["gold_goal"]), (1000000, 2000000))
        next_week = "2999-01-07"
        self.assertEqual(T.roster_for(B.TAX_STATES[GID], next_week)["3"]["gold"], 1000000)
        self.press(self.admin, self.report(self.other, "100만"), "approve")
        self.assertEqual(self.row("구름")["status"], "done")

    def test_report_counts_only_after_admin_approves(self):
        embed = self.report(self.user, "60만", 5)
        self.assertEqual((self.row("달빛")["status"], self.row("달빛")["gold_paid"]), ("pending", 0))

        self.press(self.user, embed, "approve")  # 본인은 승인할 수 없다
        self.assertEqual(self.row("달빛")["gold_paid"], 0)

        self.press(self.admin, embed, "approve")
        self.assertEqual((self.row("달빛")["status"], self.row("달빛")["gold_left"]), ("partial", 600000))
        self.press(self.admin, embed, "approve")  # 두 번 눌러도 한 번만
        self.assertEqual(self.row("달빛")["gold_paid"], 600000)

        self.press(self.admin, self.report(self.user, "600000", 7), "approve")
        self.assertEqual(self.row("달빛")["status"], "done")

    def test_reject_and_cancel(self):
        self.press(self.admin, self.report(self.user, "10만"), "reject")
        self.assertEqual(self.row("달빛")["status"], "none")

        embed = self.report(self.user, "10만")
        self.assertEqual(len(B.TaxCancelView(GID, self.other.id).children), 0)
        self.assertEqual([o.value for o in B.TaxCancelView(GID, self.user.id).children[0].options], ["2"])
        done = self.press(self.admin, embed, "approve")
        self.assertIsInstance(done.message.edit.await_args.kwargs["view"], B.TaxUndoView)
        self.assertEqual(self.row("달빛")["gold_paid"], 100000)
        self.assertEqual(len(B.TaxCancelView(GID, self.user.id).children), 0)
        self.press(self.user, embed, "undo")
        self.assertEqual(self.row("달빛")["gold_paid"], 100000)
        self.press(self.admin, embed, "undo")
        self.assertEqual(self.row("달빛")["gold_paid"], 0)
        self.assertEqual(self.user.send.await_count, 3)  # 반려·승인·승인 취소를 DM 으로 알림

    def test_member_cancels_own_pending_report(self):
        self.report(self.user, "10만")

        def pick(user):
            async def run():
                select = B.TaxCancelView(GID, self.user.id).children[0]
                select._values = ["1"]
                interaction = FakeInteraction(self.guild, user)
                with patch.object(type(select), "values", ["1"]):
                    await select.callback(interaction)
            asyncio.run(run())
        pick(self.other)
        self.assertEqual(self.row("달빛")["status"], "pending")
        pick(self.user)
        self.assertEqual(self.row("달빛")["status"], "none")

    def test_report_guards(self):
        self.assertIsNone(self.report(self.user))  # 아무것도 안 적음
        self.assertIsNone(self.report(self.user, "많이"))
        self.assertEqual(B.TAX_STATES[GID]["records"], {})
        self.assertIn("지난주", self.panel(self.user, "report_last").said())  # 이번 주에 처음 대상이 됐다

    def test_last_week_report(self):
        state, old = B.TAX_STATES[GID], T.previous_week(self.week)
        T.apply_event(state, {"action": "member_join", "user_id": "3", "name": "구름", "week": old})
        self.press(self.admin, self.report(self.other, "10만", button="report_last"), "approve")
        self.assertEqual((self.row("구름", old)["gold_paid"], self.row("구름")["gold_paid"]), (100000, 0))

    def test_report_is_undone_when_review_message_fails(self):
        self.guild.panel_channel.send.side_effect = discord.HTTPException(SimpleNamespace(status=403, reason=""), "x")
        self.report(self.user, "10만")
        self.assertEqual(self.row("달빛")["status"], "none")

    def test_review_channel_setting(self):
        review = SimpleNamespace(id=71, mention="<#71>", send=AsyncMock())
        self.guild.get_channel = {70: self.guild.panel_channel, 71: review}.get
        B.set_guild_setting(GID, B.TAX_REVIEW_SETTING_KEY, 71)
        self.assertIsNone(self.report(self.user, "10만"))
        review.send.assert_awaited_once()

    def test_modal_hides_crop_until_decided(self):
        modal = self.panel(self.other, "report").response.send_modal.await_args.args[0]
        self.assertIsNone(modal.qty)
        self.assertEqual(len(modal.children), 2)

    def test_panel_deploy_replaces_old_panel(self):
        old = SimpleNamespace(delete=AsyncMock())
        channel = self.guild.panel_channel
        channel.get_partial_message = lambda mid: old
        for message_id in (900, 901):
            channel.send.return_value = SimpleNamespace(id=message_id, pin=AsyncMock())
            asyncio.run(self._deploy(channel))
        old.delete.assert_awaited_once()
        self.assertEqual(B.get_guild_setting(GID, B.TAX_PANEL_SETTING_KEY)["message_id"], 901)

    async def _deploy(self, channel):
        self.assertIn("올렸습니다", await B.deploy_tax_panel(self.guild, channel))

    def test_settings_screen_builds(self):
        async def run():
            with patch.object(self.settings, "bot", SimpleNamespace(get_guild=lambda gid: self.guild)), \
                    patch.object(self.settings.TaxRoleSelect, "__init__", lambda s, parent, key, placeholder, *, row: discord.ui.RoleSelect.__init__(s, row=row)):
                view = B.TaxSettingsView(1, GID)
            self.assertEqual([len(row["components"]) for row in view.to_components()], [1, 1, 1, 1, 2])
            fields = {f.name: f.value for f in view.make_embed(self.guild).fields}
            self.assertEqual(fields["세금 대상 역할"], "<@&50> (2명)")
            self.assertIn("세금 패널", [c.label for c in B.SettingsOperationsCategoryView(1, GID).children])
        asyncio.run(run())

    def day(self, offset):
        return (datetime.strptime(self.week, "%Y-%m-%d") + timedelta(days=offset)).strftime("%Y-%m-%d")

    def vacation(self, start, until, reason="여행", action="add"):
        asyncio.run(B.log_voice_exempt_action(self.guild, 2, action, {
            "start": self.day(start), "until": self.day(until), "reason": reason}))

    def test_vacation_steps(self):
        self.save([{"id": "2", "crop": "쥬란", "qty": "48"}])
        expected = [(1200000, 48, 4), (900000, 36, 3), (900000, 36, 3), (600000, 24, 2), (600000, 24, 2), (300000, 12, 1), (0, 0, 0)]
        for days, goal in enumerate(expected, 1):
            state = T.new_state()
            state.update(members=B.TAX_STATES[GID]["members"], vacations={"2": {self.day(i) for i in range(days)}})
            row = next(r for r in T.member_rows(state, self.week) if r["name"] == "달빛")
            self.assertEqual((row["gold_goal"], row["qty_goal"], row["potion_goal"]), goal, days)

    def test_half_tax_gets_the_same_potions(self):
        info = {"name": "가", "crop": "포린", "qty": 48, "half": True, "merchant": False, "out": False}
        def row(days, gold):
            state = T.new_state()
            state["members"]["1"] = {self.week: info}
            state["vacations"]["1"] = {self.day(i) for i in range(days)}
            for event in ({"action": "report", "id": 1, "name": "가", "user_id": "1", "gold": gold,
                           "crop": "포린", "qty": 48, "week": self.week},
                          {"action": "approve", "id": 1}):
                T.apply_event(state, event)
            r = T.member_rows(state, self.week)[0]
            return r["gold_goal"], r["qty_goal"], r["potion_sets"], r["potion_goal"]
        self.assertEqual(row(0, 600000), (600000, 48, 4, 4))
        self.assertEqual([row(0, gold)[2] for gold in (0, 300000, 599999, 600000, 900000)], [0, 0, 0, 4, 5])
        self.assertEqual(row(2, 300000), (300000, 36, 3, 3))
        self.assertEqual(row(4, 300000), (300000, 24, 2, 2))
        self.assertEqual(row(6, 300000), (300000, 12, 1, 1))
        self.assertEqual(row(7, 0), (0, 0, 0, 0))

    def potion(self, user, *path):
        """/포션지급 을 실행하고, path 의 메뉴(골라서 고를 이름들)나 버튼을 차례로 누른다. 마지막 임베드와 화면을 돌려준다."""
        async def run():
            interaction = FakeInteraction(self.guild, user)
            await B.check_tax_potions.callback(interaction)
            sent = interaction.followup.send.await_args
            if sent is None:
                return interaction, None, None
            embed, view = sent.kwargs["embed"], sent.kwargs["view"]
            for give in path:
                interaction = FakeInteraction(self.guild, user)
                if give == "switch":
                    await view.switch.callback(interaction)
                else:
                    select = next(c for c in view.children if getattr(c, "give", None) is give)
                    select._values = [option.value for option in select.options]
                    await select.callback(interaction)
                embed, view = (interaction.edit_original_response.await_args.kwargs[k] for k in ("embed", "view"))
            return interaction, {f.name: f.value for f in embed.fields}, view
        return asyncio.run(run())

    def test_potion_command_shows_and_marks(self):
        self.press(self.admin, self.report(self.user, "120만", 12), "approve")
        _, fields, _ = self.potion(self.admin)
        self.assertEqual(fields["⏳ 아직 못 받은 사람 1명"], "달빛 · **4셋**")
        self.assertEqual(fields["⬜ 골드나 작물을 아직 다 안 낸 사람 1명"], "구름 · 남은 1,200,000 골드")
        _, fields, _ = self.potion(self.admin, True)
        self.assertIn("달빛 · 4셋", fields["✅ 받은 사람 1명"])
        self.press(self.admin, self.report(self.user, "60만"), "approve")  # 나중에 더 내면 남은 만큼만 다시 뜬다
        self.assertEqual(self.potion(self.admin)[1]["⏳ 아직 못 받은 사람 1명"], "달빛 · **2셋** (이미 4셋 받음)")
        self.potion(self.admin, True)
        self.assertEqual(self.row("달빛")["potion_given"], 6)
        self.potion(self.admin, False)
        self.assertEqual(self.row("달빛")["potion_given"], 0)
        self.assertEqual(self.potion(self.admin, "switch")[2].switch.label, "이번 주 보기")

    def test_potion_embed_fits_discord_limits(self):
        self.guild.members += [person(1000 + i, "_" * 32, taxed=True) for i in range(150)]
        B.sync_tax_members(self.guild)
        for i in range(100):
            B.log_tax_action(self.guild, "report", {"id": i + 1, "name": "x", "user_id": str(1000 + i), "gold": 1200000, "week": self.week})
            B.log_tax_action(self.guild, "approve", {"id": i + 1})
            B.log_tax_action(self.guild, "potion", {"user_id": str(1000 + i), "sets": 1 if i % 2 else 4, "week": self.week, "by": "관리", "date": "2026-12-28 10:00"})
        embed = self.module._potion_embed(B.TAX_STATES[GID], self.week)
        self.assertLessEqual(len(embed), 6000)
        self.assertLessEqual(len(self.module._potion_embed(B.TAX_STATES[GID], self.week, 850)), 3000)
        self.assertTrue(all(0 < len(f.value) <= 1024 for f in embed.fields))

    def potion_panel(self):
        message = SimpleNamespace(edit=AsyncMock(), delete=AsyncMock())
        self.module.POTION_PANEL_SHOWN.clear()
        self.guild.panel_channel.get_partial_message = lambda mid: message
        self.guild.panel_channel.send = AsyncMock(return_value=SimpleNamespace(id=77, pin=AsyncMock()))
        self.assertIn("포션 지급 패널을 올렸습니다", asyncio.run(B.deploy_potion_panel(self.guild, self.guild.panel_channel)))
        asyncio.run(B.refresh_potion_panel(self.guild))
        message.edit.reset_mock()
        return message

    def test_potion_panel_follows_approval_and_marking(self):
        message = self.potion_panel()
        asyncio.run(B.refresh_potion_panel(self.guild))
        message.edit.assert_not_awaited()  # 달라진 것이 없으면 고치지 않는다
        self.press(self.admin, self.report(self.user, "120만", 12), "approve")
        fields = lambda: [f.name for f in message.edit.await_args.kwargs["embeds"][0].fields]  # noqa: E731
        self.assertIn("⏳ 아직 못 받은 사람 1명", fields())
        self.potion(self.admin, True)
        self.assertIn("✅ 받은 사람 1명", fields())
        opened = FakeInteraction(self.guild, self.user)
        asyncio.run(self._mark(opened))
        self.assertIn("관리진", opened.said())  # 패널의 버튼도 관리진만 쓴다

    async def _mark(self, interaction):
        await B.PotionPanelView().mark.callback(interaction)

    def test_potion_panel_keeps_last_week(self):
        state, old = B.TAX_STATES[GID], T.previous_week(self.week)
        for event in ({"action": "member_join", "user_id": "3", "name": "구름", "week": old},
                      {"action": "report", "id": 1, "name": "구름", "user_id": "3", "gold": 1200000, "week": old},
                      {"action": "approve", "id": 1}):
            T.apply_event(state, event)
        titles = lambda: [embed.title for embed in self.module._potion_panel_embeds(state)]  # noqa: E731
        this, last = "🧪 세금 포션 지급 현황", "🧪 지난주 세금 포션 지급 현황"
        self.assertEqual(titles(), [last, this])
        self.assertIn("구름 · 4셋", self.potion(self.admin, True)[1]["✅ 받은 사람 1명"])  # 못 준 지난주부터 열린다
        self.assertEqual(titles(), [this, last])  # 다 준 뒤에도 누가 받았는지 한 주 동안 남아 있다

    def test_deleted_potion_panel_is_forgotten(self):
        message = self.potion_panel()
        message.edit.side_effect = discord.NotFound(SimpleNamespace(status=404, reason=""), "")
        self.press(self.admin, self.report(self.user, "60만"), "approve")
        self.assertFalse(B.get_guild_setting(GID, B.POTION_PANEL_SETTING_KEY))

    def test_potion_command_is_for_staff(self):
        interaction, fields, _ = self.potion(self.user)
        self.assertIsNone(fields)
        self.assertIn("관리진", interaction.said())

    def test_potion_merchant_can_mark(self):
        self.make_merchant(self.other)
        self.assertFalse(B.check_tax_potions.default_permissions)  # 권한을 걸면 포션상인에게 명령어가 안 보인다
        self.press(self.admin, self.report(self.user, "120만", 12), "approve")
        self.potion(self.other, True)
        self.assertEqual(self.row("달빛")["potion_given"], 4)
        self.potion(self.other, False)
        self.assertEqual(self.row("달빛")["potion_given"], 0)
        embed = self.report(self.user, "10만")
        self.press(self.other, embed, "approve")  # 다른 관리진 기능은 그대로 막힌다
        self.assertEqual(self.row("달빛")["gold_paid"], 1200000)

    def test_everyone_can_see_own_potions(self):
        async def mine(user):
            interaction = FakeInteraction(self.guild, user)
            await B.PotionPanelView().mine.callback(interaction)
            sent = interaction.followup.send.await_args.kwargs
            self.assertTrue(sent["ephemeral"])
            return [field.value for field in sent["embed"].fields]
        self.press(self.admin, self.report(self.user, "120만"), "approve")
        self.assertIn("다 내면 4셋을 받습니다. 남은 쥬란 12개", asyncio.run(mine(self.user))[0])
        self.press(self.admin, self.report(self.user, qty=12), "approve")
        self.potion(self.admin, True)
        self.press(self.admin, self.report(self.user, "30만"), "approve")
        this_week, last_week = asyncio.run(mine(self.user))
        self.assertIn("받을 포션 5셋", this_week)
        self.assertIn("받은 포션 4셋 · 남은 포션 **1셋**", this_week)
        self.assertIn("대상이 아니라", last_week)
        status = self.panel(self.user, "mine").followup.send.await_args.kwargs["embed"]
        self.assertTrue(any("받은 포션 4셋 · 남은 포션 **1셋**" in field.value for field in status.fields))
        self.make_merchant(self.other)
        self.assertIn("대상이 아니라", asyncio.run(mine(self.other))[0])
        self.vacation(0, 6)
        self.assertIn("면제", asyncio.run(mine(self.user))[0])

    def test_potion_marks_only_what_was_shown(self):
        self.press(self.admin, self.report(self.user, "120만", 12), "approve")
        _, _, view = self.potion(self.admin)
        self.press(self.admin, self.report(self.user, "60만"), "approve")
        select = view.children[0] if hasattr(view.children[0], "give") else view.children[1]
        select._values = [select.options[0].value]
        asyncio.run(select.callback(FakeInteraction(self.guild, self.admin)))
        row = self.row("달빛")
        self.assertEqual((row["potion_sets"], row["potion_given"]), (6, 4))

    def test_vacation_applies_right_away(self):
        self.save([{"id": "2", "crop": "쥬란", "qty": "48", "half": True}])
        self.vacation(1, 8)
        row = self.row("달빛")
        self.assertEqual((row["vacation"], row["gold_goal"], row["qty_goal"], row["crop_qty"]), (6, 300000, 12, 48))
        self.assertEqual(self.row("달빛", self.day(7))["vacation"], 2)  # 다음 주로 이어진 날은 다음 주 몫
        self.assertEqual(self.row("구름")["gold_goal"], 1200000)
        self.assertEqual(B.sync_tax_members(self.guild), 0)
        self.save([{"id": "2", "crop": "쥬란", "qty": "10"}])
        self.assertEqual(self.row("달빛")["qty_goal"], 10)  # 원래 몫이 12개보다 적으면 그대로

    def test_full_week_vacation_is_exempt(self):
        self.vacation(0, 6)
        row = self.row("달빛")
        self.assertEqual((row["status"], row["gold_left"], row["qty_left"], row["potion_goal"]), ("vacation", 0, 0, 0))
        summary = T.week_payload(B.TAX_STATES[GID], self.week, self.week)["summary"]
        self.assertEqual((summary["total"], summary["vacation"]), (1, 1))
        opened = self.panel(self.user, "report")
        opened.response.send_modal.assert_not_awaited()
        self.assertIn("면제", opened.said())
        embed = self.panel(self.user, "mine").followup.send.await_args.kwargs["embed"]
        self.assertEqual([field.name for field in embed.fields], ["상태", "휴가"])

    def test_merchant_is_exempt_only_for_a_full_week(self):
        self.make_merchant(self.user)
        self.vacation(0, 5)
        self.assertEqual((self.row("달빛")["gold_goal"], self.row("달빛")["qty_goal"]), (0, 300))
        self.vacation(0, 6)
        self.assertEqual((self.row("달빛")["status"], self.row("달빛")["qty_goal"]), ("vacation", 0))

    def test_removed_vacation_keeps_only_days_already_taken(self):
        state = T.new_state()
        period = ("2026-12-21", "2026-12-27")
        for today, now in (("2026-12-21", period), ("2026-12-24", ("", "")), ("2026-12-24", ("2026-12-26", "2026-12-26"))):
            for event in T.plan_vacations(state, today, {"1": now}):
                T.apply_event(state, event)
        self.assertEqual(state["vacations"]["1"], {"2026-12-21", "2026-12-22", "2026-12-23", "2026-12-26"})

    def test_staff_voice_exemption_is_not_vacation(self):
        self.vacation(0, 6, reason="관리진 면제")
        self.assertEqual(self.row("달빛")["gold_goal"], 1200000)

    def test_vacation_registration_survives_tax_failure(self):
        with patch.object(self.database, "sync_tax_members", side_effect=RuntimeError("x")):
            self.vacation(0, 1)
        self.assertIn("2", B.VOICE_EXEMPTIONS[GID])

    def test_records_from_monday_weeks_move_to_thursday_weeks(self):
        old = "2026-12-28"
        report = {"action": "report", "name": "가", "user_id": "1", "week": old, "crop": "포린", "gold": 100}
        state = T.build_state([
            {"action": "base_gold", "gold": 200, "week": old},
            {"action": "merchant_qty", "qty": 70, "week": old},
            {"action": "member_join", "user_id": "1", "name": "가", "week": old},
            {"action": "member_set", "user_id": "1", "name": "가", "crop": "포린", "qty": 2, "half": False, "week": old},
            {**report, "id": 1, "date": "2026-12-28 09:00"}, {"action": "approve", "id": 1, "by": "관리"},
            {**report, "id": 2, "date": "2026-12-31 00:10"},
            {**report, "id": 3, "date": "2027-01-04 09:00"},  # 지난주 몫
            {**report, "id": 4, "date": "2027-01-08 09:00", "week": "2027-01-07"},  # 새 기준 기록은 그대로
        ])
        self.assertEqual([state["records"][i]["week"] for i in (1, 2, 3, 4)],
                         ["2026-12-24", "2026-12-31", "2026-12-24", "2027-01-07"])
        row = T.member_rows(state, "2026-12-24")[0]
        self.assertEqual((row["gold_goal"], row["gold_paid"], row["crop"]), (200, 100, "포린"))
        self.assertEqual(T.merchant_qty_for(state, "2026-12-24"), 70)

    def test_new_goal_keeps_past_weeks(self):
        state, old = T.new_state(), T.previous_week(self.week)
        for event in ({"action": "member_join", "user_id": "1", "name": "가", "week": old},
                      {"action": "base_gold", "gold": 200, "week": self.week},
                      {"action": "member_set", "user_id": "1", "name": "가", "crop": "포린", "qty": 2, "half": True, "week": self.week}):
            T.apply_event(state, event)
        before, now = T.member_rows(state, old)[0], T.member_rows(state, self.week)[0]
        self.assertEqual((before["gold_goal"], before["crop"], now["gold_goal"], now["crop"]), (T.DEFAULT_GOLD, "", 100, "포린"))
        T.apply_event(state, {"action": "member_remove", "user_id": "1", "week": self.week})
        self.assertEqual((len(T.member_rows(state, old)), len(T.member_rows(state, self.week))), (1, 0))
        self.assertEqual(T.available_weeks(state, self.week), [self.week, old])

    def test_week_starts_on_monday(self):
        self.assertEqual(T.week_of(datetime(2026, 12, 30, 23, 59)), "2026-12-24")
        self.assertEqual(T.week_of(datetime(2026, 12, 31, 0, 0)), "2026-12-31")

    def test_site_edit_needs_pin_and_saves_only_changes(self):
        before = len(events(GID, "TAX_LOG"))
        self.assertEqual(self.save(gold="1", pin="000000").status_code, 403)
        for bad in ([{"id": "999"}], [{"id": "3", "crop": "쥬란", "qty": "0"}], ["3"], [{"id": "3", "crop": "쥬란", "qty": "많이"}]):
            self.assertEqual(self.save(bad, gold="7").status_code, 400)
        self.assertEqual(self.save(gold="많이").status_code, 400)
        self.assertEqual(self.save([{"id": "2", "crop": "쥬란", "qty": "12"}]).status_code, 200)
        self.assertEqual(len(events(GID, "TAX_LOG")), before)

    def test_undecided_crop_needs_only_gold(self):
        self.press(self.admin, self.report(self.other, "120만"), "approve")
        self.assertEqual(self.row("구름")["status"], "done")

    def test_changed_crop_does_not_count_old_crop(self):
        self.press(self.admin, self.report(self.user, qty=12), "approve")
        self.assertEqual(self.row("달빛")["qty_left"], 0)
        self.save([{"id": "2", "crop": "오쓰", "qty": "12"}])
        self.assertEqual(self.row("달빛")["qty_left"], 12)

    def test_restart_restores_everything(self):
        self.press(self.admin, self.report(self.user, "60만", 5), "approve")
        self.report(self.other, "3만")
        B.log_tax_action(self.guild, "potion", {"user_id": "2", "sets": 2, "week": self.week, "by": "관리", "date": "2026-12-28 10:00"})
        self.vacation(0, 3)
        before = B.TAX_STATES.pop(GID)
        with patch.object(B.bot, "get_guild", lambda gid: self.guild):
            asyncio.run(B.fetch_database_from_channel(self.guild))
        self.assertEqual(B.TAX_STATES[GID], before)

    def test_status_embed_fits_discord_limits(self):
        self.guild.members += [person(100 + i, f"member_{i:03d}_{'x' * 20}", taxed=True) for i in range(100)]
        B.sync_tax_members(self.guild)
        embed = self.panel(self.user, "everyone").followup.send.await_args.kwargs["embed"]
        self.assertLessEqual(len(embed), 6000)
        self.assertLessEqual(len(embed.fields), 25)

    def test_site_payload(self):
        self.press(self.admin, self.report(self.user, "120만", 12), "approve")
        response = self.client.get("/guild/api/tax?week=이상한값")
        data = response.get_json()
        self.assertEqual((response.status_code, data["week"]), (200, self.week))
        self.assertEqual((data["summary"]["done"], data["summary"]["gold_paid"]), (1, 1200000))
        self.assertEqual(data["members"][-1]["name"], "달빛")  # 낸 사람은 뒤로


if __name__ == "__main__":
    unittest.main()
