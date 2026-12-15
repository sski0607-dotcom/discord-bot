# -*- coding: utf-8 -*-
"""⏰ 대장장이 예약 '5분 전 DM 알림' 검증.

    python -m unittest tests.test_guild_reserve_dm -v

- 예약 시작 5분 전 창구(0초 초과 ~ 5분 30초 이하)만 알림 대상이다
- 1·2시간 예약(30분 칸 2~4개)도 시작 시각 기준으로 **한 번만** 간다
- 같은 시간대의 다른 예약은 각자 자기 시작 시각에 따로 알림을 받는다
- 상점 주인(owner_discord_id)과 예약한 손님 **둘 다** DM 을 받는다
- 손님이 길드원을 고르지 않았으면 닉네임이 **딱 한 명**과 맞을 때만 보낸다(모호하면 안 보냄)
- 한 번 보낸 예약은 다시 돌아도, 서버가 다시 켜져 기록을 복원해도 두 번 가지 않는다
- DM 실패(discord.Forbidden 등)는 그 대상만 건너뛰고 나머지는 그대로 보낸다
"""
import types
import unittest
from copy import deepcopy
from datetime import datetime, timedelta

import discord

import guild_web as G

KST = G.KST


# ---------------------------------------------------------------------------
# 도우미 — 대장장이 상점 하나 + 시간대 하나 + 예약 몇 건
# ---------------------------------------------------------------------------
def shop_event(**overrides):
    event = {
        "v": 2,
        "action": "shop_create",
        "id": 7,
        "name": "쨈스대장간",
        "owner": "쨈미",
        "type": "craft",
        "pin_hash": "salt$hash",
        "owner_discord_id": "111",
        "owner_discord_name": "쨈미",
        "created_at": "2026-12-15 20:00",
    }
    event.update(overrides)
    return event


def slot_event(**overrides):
    event = {
        "v": 2,
        "action": "slot_open",
        "id": 1,
        "shop_id": 7,
        "date": "2026-12-16",
        "start": "16:00",
        "end": "18:00",
        "comment": "",
        "created_at": "2026-12-15 20:00",
    }
    event.update(overrides)
    return event


def reserve_event(**overrides):
    event = {
        "v": 2,
        "action": "reserve",
        "id": 3,
        "shop_id": 7,
        "kind": "craft",
        "slot_id": 1,
        "start": "16:00",
        "end": "17:00",
        "minutes": 60,
        "hours": 1,
        "date": "2026-12-16",
        "user_name": "달빛",
        "memo": "3강 무기 제작",
        "cancel_hash": "salt$hash",
        "created_at": "2026-12-16 10:00",
        "reserver_discord_id": "222",
        "reserver_discord_name": "달빛",
    }
    event.update(overrides)
    return event


def build_state(*events):
    state = G._blank_state()
    for event in events or (shop_event(), slot_event(), reserve_event()):
        G.apply_event(state, event)
    return state


def at(text):
    """'2026-12-16 15:56' (또는 '... 15:54:30') → KST datetime."""
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=KST)
        except ValueError:
            continue
    raise ValueError(text)


class FakeUser:
    def __init__(self, discord_id, forbidden=False):
        self.id = discord_id
        self.forbidden = forbidden
        self.sent = []

    async def send(self, embed=None, **kwargs):
        if self.forbidden:
            raise discord.Forbidden(types.SimpleNamespace(status=403, reason="Forbidden"), "차단됨")
        self.sent.append(embed)


class FakeBot:
    """get_user 만 있으면 되는 최소 봇 — 보낸 DM 을 모아 둔다."""

    def __init__(self, forbidden_ids=()):
        self.users = {}
        self.forbidden_ids = set(str(value) for value in forbidden_ids)
        self.sent = []

    def get_user(self, discord_id):
        key = str(discord_id)
        if key not in self.users:
            self.users[key] = FakeUser(key, forbidden=key in self.forbidden_ids)
        return self.users[key]

    async def fetch_user(self, discord_id):
        return self.get_user(discord_id)


class FakeGuild:
    def __init__(self, members=None):
        self.id = 999
        self.name = "테스트 길드"
        self.members = list(members or [])


class FakeMember:
    def __init__(self, discord_id, display_name, username="", bot=False):
        self.id = int(discord_id)
        self.display_name = display_name
        self.name = username or display_name
        self.bot = bot


DIRECTORY = [
    {"id": "201", "display_name": "[월영] 달빛 / moonlight", "username": "dalbit"},
    {"id": "202", "display_name": "별이", "username": "byeol2"},
]


def recorded_dms(bot):
    """{받는 사람 id: [임베드 제목, ...]}"""
    out = {}
    for discord_id, user in bot.users.items():
        if user.sent:
            out[discord_id] = [embed.title for embed in user.sent]
    return out


# ---------------------------------------------------------------------------
# 1) 5분 전 판정
# ---------------------------------------------------------------------------
class ReminderWindowTest(unittest.TestCase):
    def setUp(self):
        self.state = build_state()
        self.reservation = self.state["reservations"][3]

    def due(self, text):
        return G.reserve_reminder_due(self.state, self.reservation, at(text))

    def test_five_minutes_before(self):
        self.assertTrue(self.due("2026-12-16 15:55"))
        self.assertTrue(self.due("2026-12-16 15:56"))

    def test_window_edges(self):
        # 0초 초과 ~ 5분 30초 이하 — 30초 주기에서 한 번은 반드시 걸린다.
        self.assertTrue(G.reserve_reminder_due(self.state, self.reservation,
                                               at("2026-12-16 15:54:30")))
        self.assertFalse(G.reserve_reminder_due(self.state, self.reservation,
                                                at("2026-12-16 15:54:29")))
        self.assertFalse(self.due("2026-12-16 16:00"))
        self.assertFalse(self.due("2026-12-16 16:05"))

    def test_too_early_is_not_due(self):
        self.assertFalse(self.due("2026-12-16 15:50"))

    def test_finished_or_canceled_is_not_due(self):
        for status in ("done", "canceled"):
            state = build_state(shop_event(), slot_event(), reserve_event())
            state["reservations"][3]["status"] = status
            self.assertFalse(G.reserve_reminder_due(state, state["reservations"][3], at("2026-12-16 15:56")))

    def test_goods_reservation_has_no_time(self):
        state = build_state(shop_event(type="goods"), slot_event(), reserve_event(kind="goods", slot_id=0))
        self.assertFalse(G.reserve_reminder_due(state, state["reservations"][3], at("2026-12-16 15:56")))

    def test_closed_shop_skipped(self):
        state = build_state()
        state["shops"][7]["closed"] = True
        self.assertFalse(G.reserve_reminder_due(state, state["reservations"][3], at("2026-12-16 15:56")))

    def test_reservation_made_inside_the_window_is_skipped(self):
        """방금(5분 안에) 잡은 예약에는 '5분 뒤' 안내를 보내지 않는다 — 예약 접수 DM 이 이미 갔다."""
        state = build_state(shop_event(), slot_event(), reserve_event(created_at="2026-12-16 15:56"))
        self.assertFalse(G.reserve_reminder_due(state, state["reservations"][3], at("2026-12-16 15:57")))
        state = build_state(shop_event(), slot_event(), reserve_event(created_at="2026-12-16 15:54"))
        self.assertTrue(G.reserve_reminder_due(state, state["reservations"][3], at("2026-12-16 15:54:30")))


# ---------------------------------------------------------------------------
# 2) 한 예약 = 한 번 (30분 칸이 여러 개여도)
# ---------------------------------------------------------------------------
class OneNoticePerReservationTest(unittest.TestCase):
    def test_two_hour_reservation_notifies_once(self):
        """16:00~18:00(30분 칸 4개) 예약은 16:00 시작 기준으로 한 번만."""
        state = build_state(shop_event(), slot_event(), reserve_event(minutes=120, hours=2, end="18:00"))
        self.assertEqual(len(G.due_reserve_reminders(state, at("2026-12-16 15:56"))), 1)
        # 30분 칸 경계(16:30) 5분 전에도 다시 보내지 않는다 — 이미 보냈다고 표시되면.
        G.apply_event(state, G.reserve_soon_notice_event(
            G.due_reserve_reminders(state, at("2026-12-16 15:56"))[0], ["owner", "guest"], []))
        self.assertEqual(G.due_reserve_reminders(state, at("2026-12-16 16:25")), [])

    def test_two_reservations_each_notified_at_their_own_start(self):
        state = build_state(
            shop_event(), slot_event(),
            reserve_event(id=3, start="16:00"),
            reserve_event(id=4, start="17:00", user_name="별이", reserver_discord_id=""),
        )
        first = G.due_reserve_reminders(state, at("2026-12-16 15:56"))
        self.assertEqual([row["reservation"]["id"] for row in first], [3])
        second = G.due_reserve_reminders(state, at("2026-12-16 16:56"))
        self.assertEqual([row["reservation"]["id"] for row in second], [4])

    def test_already_notified_is_skipped(self):
        state = build_state()
        row = G.due_reserve_reminders(state, at("2026-12-16 15:56"))[0]
        G.apply_event(state, G.reserve_soon_notice_event(row, ["owner"], []))
        self.assertEqual(G.due_reserve_reminders(state, at("2026-12-16 15:56")), [])


# ---------------------------------------------------------------------------
# 3) 주인 + 손님 둘 다, 실패는 그 대상만
# ---------------------------------------------------------------------------
class SendToBothTest(unittest.IsolatedAsyncioTestCase):
    async def test_owner_and_guest_both_get_dm(self):
        state = build_state()
        bot = FakeBot()
        persisted = []
        results = await G.send_reserve_reminders(
            FakeGuild(), state, now=at("2026-12-16 15:56"), bot_obj=bot,
            persist=persisted.append, directory=DIRECTORY,
        )
        self.assertEqual(results[0]["sent"], ["owner", "guest"])
        dms = recorded_dms(bot)
        self.assertEqual(dms["111"], ["⏰ 5분 뒤 예약 알림"])
        self.assertEqual(dms["222"], ["⏰ 5분 뒤 대장장이 예약 시간이에요"])
        # 표시는 FORGE_LOG(dm_notice) 한 건 — 복원하면 그대로 되살아난다.
        self.assertEqual(len(persisted), 1)
        self.assertEqual(persisted[0]["action"], "dm_notice")
        self.assertEqual(persisted[0]["key"], "7:3")
        self.assertEqual(persisted[0]["sent"], ["owner", "guest"])
        self.assertIn("7:3", state["dm_notices"])

    async def test_second_pass_sends_nothing(self):
        state = build_state()
        bot = FakeBot()
        await G.send_reserve_reminders(FakeGuild(), state, now=at("2026-12-16 15:56"), bot_obj=bot, directory=DIRECTORY)
        again = await G.send_reserve_reminders(FakeGuild(), state, now=at("2026-12-16 15:57"), bot_obj=bot, directory=DIRECTORY)
        self.assertEqual(again, [])
        self.assertEqual(sum(len(user.sent) for user in bot.users.values()), 2)

    async def test_restart_restores_sent_marks(self):
        """FORGE_LOG 를 다시 읽어 상태를 만들면(Render 재시작) 같은 예약에 또 보내지 않는다."""
        events = [shop_event(), slot_event(), reserve_event()]
        state = build_state(*events)
        bot = FakeBot()
        persisted = []
        await G.send_reserve_reminders(FakeGuild(), state, now=at("2026-12-16 15:56"),
                                       bot_obj=bot, persist=persisted.append, directory=DIRECTORY)
        events.extend(persisted)

        rebuilt = build_state(*events)
        self.assertIn("7:3", rebuilt["dm_notices"])
        bot2 = FakeBot()
        self.assertEqual(
            await G.send_reserve_reminders(FakeGuild(), rebuilt, now=at("2026-12-16 15:57"),
                                           bot_obj=bot2, directory=DIRECTORY),
            [],
        )
        self.assertEqual(recorded_dms(bot2), {})

    async def test_owner_forbidden_still_sends_to_guest(self):
        state = build_state()
        bot = FakeBot(forbidden_ids={"111"})
        results = await G.send_reserve_reminders(FakeGuild(), state, now=at("2026-12-16 15:56"),
                                                 bot_obj=bot, directory=DIRECTORY)
        self.assertEqual(results[0]["sent"], ["guest"])
        self.assertEqual(results[0]["failed"], ["owner:forbidden"])
        self.assertEqual(recorded_dms(bot)["222"], ["⏰ 5분 뒤 대장장이 예약 시간이에요"])

    async def test_unknown_user_does_not_stop_the_rest(self):
        state = build_state()
        bot = FakeBot()

        def broken_fetch(self, discord_id):
            raise RuntimeError("디스코드 유저를 찾을 수 없습니다.")

        bot.fetch_user = broken_fetch.__get__(bot)
        bot.get_user = lambda discord_id: None
        results = await G.send_reserve_reminders(FakeGuild(), state, now=at("2026-12-16 15:56"),
                                                 bot_obj=bot, directory=DIRECTORY)
        self.assertEqual(results[0]["sent"], [])
        self.assertEqual(len(results[0]["failed"]), 2)
        # 실패해도 표시는 남겨 같은 예약에 무한히 다시 시도하지 않는다.
        self.assertIn("7:3", state["dm_notices"])

    async def test_persist_failure_still_marks_state(self):
        state = build_state()
        bot = FakeBot()

        def bad_persist(event):
            raise RuntimeError("DB 로그 채널 없음")

        await G.send_reserve_reminders(FakeGuild(), state, now=at("2026-12-16 15:56"),
                                       bot_obj=bot, persist=bad_persist, directory=DIRECTORY)
        self.assertIn("7:3", state["dm_notices"])
        self.assertEqual(
            await G.send_reserve_reminders(FakeGuild(), state, now=at("2026-12-16 15:57"),
                                           bot_obj=bot, directory=DIRECTORY),
            [],
        )

    async def test_owner_without_link_sends_to_guest_only(self):
        state = build_state(shop_event(owner_discord_id=""), slot_event(), reserve_event())
        bot = FakeBot()
        results = await G.send_reserve_reminders(FakeGuild(), state, now=at("2026-12-16 15:56"),
                                                 bot_obj=bot, directory=DIRECTORY)
        self.assertEqual(results[0]["sent"], ["guest"])
        self.assertNotIn("111", recorded_dms(bot))


# ---------------------------------------------------------------------------
# 4) 닉네임만 적은 예약 — 유일하게 맞을 때만
# ---------------------------------------------------------------------------
class NicknameFallbackTest(unittest.TestCase):
    def test_unique_name_match(self):
        matched = G.match_reserver_member(DIRECTORY, "달빛")
        self.assertEqual(matched["id"], "201")

    def test_market_nick_or_username_match(self):
        """'[월영] 달빛 / moonlight' 처럼 표시 이름이 길어도 마크닉·사용자명으로 찾는다."""
        self.assertEqual(G.match_reserver_member(DIRECTORY, "moonlight")["id"], "201")
        self.assertEqual(G.match_reserver_member(DIRECTORY, "dalbit")["id"], "201")

    def test_ambiguous_name_sends_to_nobody(self):
        directory = DIRECTORY + [{"id": "203", "display_name": "달빛", "username": "dalbit3"}]
        self.assertIsNone(G.match_reserver_member(directory, "달빛"))

    def test_unknown_name(self):
        self.assertIsNone(G.match_reserver_member(DIRECTORY, "없는사람"))

    def test_linked_member_wins_over_nickname(self):
        reservation = {"user_name": "별이", "reserver_discord_id": "222", "reserver_discord_name": "달빛"}
        discord_id, name, how = G.reserver_discord_target({}, reservation, DIRECTORY)
        self.assertEqual((discord_id, name, how), ("222", "달빛", "linked"))

    def test_guest_without_match_gets_no_dm(self):
        state = build_state(shop_event(), slot_event(), reserve_event(user_name="없는사람", reserver_discord_id=""))
        row = G.due_reserve_reminders(state, at("2026-12-16 15:56"))[0]
        self.assertEqual(G.reserver_discord_target(state, row["reservation"], DIRECTORY), ("", "", "none"))

    def test_fallback_used_by_sender(self):
        state = build_state(shop_event(), slot_event(), reserve_event(user_name="달빛", reserver_discord_id=""))

        async def run():
            bot = FakeBot()
            results = await G.send_reserve_reminders(FakeGuild(), state, now=at("2026-12-16 15:56"),
                                                     bot_obj=bot, directory=DIRECTORY)
            return results, recorded_dms(bot)

        import asyncio
        results, dms = asyncio.run(run())
        self.assertEqual(results[0]["guest_how"], "nickname")
        self.assertEqual(results[0]["sent"], ["owner", "guest"])
        self.assertEqual(dms["201"], ["⏰ 5분 뒤 대장장이 예약 시간이에요"])


# ---------------------------------------------------------------------------
# 5) 예약 기록에 손님 디스코드 연결 저장 · 복원
# ---------------------------------------------------------------------------
class ReserverLinkStorageTest(unittest.TestCase):
    def base_state(self, shop_type="craft"):
        state = G._blank_state()
        G.apply_event(state, shop_event(type=shop_type))
        if shop_type == "craft":
            G.apply_event(state, slot_event())
        return state

    def test_craft_reserve_stores_link(self):
        state = self.base_state()
        event = G.build_reserve(state, state["shops"][7], {
            "slot_id": 1, "start": "16:00", "end": "17:00",
            "user_name": "달빛", "memo": "", "cancel_pin": "1234",
            "reserver_discord_id": "222", "reserver_discord_name": "달빛",
        }, today="2026-12-15")
        self.assertEqual(event["reserver_discord_id"], "222")
        self.assertEqual(event["reserver_discord_name"], "달빛")
        G.apply_event(state, event)
        stored = state["reservations"][event["id"]]
        self.assertEqual(stored["reserver_discord_id"], "222")
        self.assertEqual(stored["reserver_discord_name"], "달빛")

    def test_reserve_without_link_keeps_old_shape(self):
        state = self.base_state()
        event = G.build_reserve(state, state["shops"][7], {
            "slot_id": 1, "start": "16:00", "end": "17:00",
            "user_name": "달빛", "memo": "", "cancel_pin": "1234",
        }, today="2026-12-15")
        self.assertNotIn("reserver_discord_id", event)

    def test_invalid_discord_id_is_refused(self):
        state = self.base_state()
        with self.assertRaises(G.ForgeError):
            G.build_reserve(state, state["shops"][7], {
                "slot_id": 1, "start": "16:00", "end": "17:00",
                "user_name": "달빛", "memo": "", "cancel_pin": "1234",
                "reserver_discord_id": "달빛#1234",
            }, today="2026-12-15")

    def test_cart_batch_stores_link_on_every_row(self):
        state = G._blank_state()
        G.apply_event(state, shop_event(type="goods"))
        G.apply_event(state, {
            "v": 2, "action": "item_add", "id": 11, "shop_id": 7, "name": "달빛 회복 물약",
            "category": "물약", "price": "3,000골드", "desc": "", "stock": 5,
            "created_at": "2026-12-15 20:00",
        })
        plan = G.build_reserve_batch(state, state["shops"][7], {
            "user_name": "달빛", "memo": "", "cancel_pin": "1234",
            "items": [{"item_id": 11, "qty": 2}],
            "reserver_discord_id": "222", "reserver_discord_name": "달빛",
        })
        self.assertEqual(plan["events"][0]["reserver_discord_id"], "222")
        self.assertEqual(plan["events"][0]["reserver_discord_name"], "달빛")

    def test_owner_payload_marks_linked_reservation(self):
        state = build_state()
        owner_view = G.shop_detail_payload(state, 7, owner=True)
        guest_view = G.shop_detail_payload(state, 7, owner=False)
        self.assertTrue(owner_view["reservations"][0]["reserver_linked"])
        self.assertEqual(owner_view["reservations"][0]["reserver_discord_name"], "달빛")
        self.assertFalse(guest_view["reservations"][0]["reserver_linked"])
        self.assertEqual(guest_view["reservations"][0]["reserver_discord_name"], "")


# ---------------------------------------------------------------------------
# 6) 오래된 발송 표시 정리 — 상태가 무한정 커지지 않는다
# ---------------------------------------------------------------------------
class NoticeBookkeepingTest(unittest.TestCase):
    def test_prune_keeps_the_newest(self):
        state = build_state()
        state["dm_notices"] = {
            f"7:{index}": {"at": f"2026-12-{index + 1:02d} 10:00"} for index in range(5)
        }
        original = G.MAX_DM_NOTICES
        G.MAX_DM_NOTICES = 2
        try:
            G.apply_event(state, {
                "v": 2, "action": "dm_notice", "key": "7:99", "shop_id": 7, "reservation_id": 99,
                "at": "2026-12-20 10:00",
            })
        finally:
            G.MAX_DM_NOTICES = original
        self.assertEqual(len(state["dm_notices"]), 2)
        self.assertIn("7:99", state["dm_notices"])
        self.assertIn("7:4", state["dm_notices"])

    def test_created_time_parser(self):
        self.assertEqual(G._parse_local_datetime("2026-12-16 15:55"), at("2026-12-16 15:55"))
        self.assertEqual(G._parse_local_datetime("2026-12-16 15:55:30"), at("2026-12-16 15:55"))
        self.assertIsNone(G._parse_local_datetime("어제"))

    def test_key_is_shop_and_reservation(self):
        self.assertEqual(G.dm_notice_key(7, 3), "7:3")
        self.assertEqual(G.dm_notice_key(None, None), "0:0")


if __name__ == "__main__":
    unittest.main()
