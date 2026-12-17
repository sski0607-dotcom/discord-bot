# -*- coding: utf-8 -*-
"""🙋 같은 닉네임으로 여러 건 예약 — 대장장이·광물·나무 의뢰까지 허용(2026-12-17).

    python -m unittest tests.test_guild_duplicate_reserve -v

- 대장장이(`craft`) 상점: 같은 닉네임으로 **겹치지 않는 다른 시간대**면 여러 건 예약된다
  (예전에는 `409 "이미 예약이 진행 중입니다."` 로 막혔다)
- 대장장이에서 **이미 예약된 시간과 겹치면** 여전히 `409 "이미 예약된 시간이 포함되어 있습니다."`
- 광물·나무 의뢰(`miner`) 상점: 같은 닉네임으로 여명 의뢰·바로 구매를 여러 건 신청한다
- 그대로 지키는 것 — 상점당 예약·의뢰 상한, 휴점 상점, 받기 중단된 광물, 물품 재고
- API(`POST /guild/api/reserve` · `POST /guild/api/mine/order`)로도 두 번째 신청이 200 으로 통과한다
"""
import asyncio
import os
import sys
import unittest
from datetime import timedelta

from flask import Flask

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import guild_web as G  # noqa: E402

GID = 999


# ---------------------------------------------------------------------------
# 상태 도우미
# ---------------------------------------------------------------------------
def craft_shop_event(**overrides):
    event = {
        "v": 2, "action": "shop_create", "id": 7, "name": "쨈스대장간", "owner": "쨈미",
        "type": "craft", "pin_hash": "salt$hash", "owner_discord_id": "",
        "owner_discord_name": "", "created_at": "2026-12-16 20:00",
    }
    event.update(overrides)
    return event


def slot_event(**overrides):
    event = {
        "v": 2, "action": "slot_open", "id": 1, "shop_id": 7, "date": "2026-12-18",
        "start": "16:00", "end": "20:00", "comment": "", "created_at": "2026-12-16 20:00",
    }
    event.update(overrides)
    return event


def mine_shop_event(**overrides):
    event = {
        "v": 2, "action": "shop_create", "id": 8, "name": "쨈스광산", "owner": "쨈미",
        "type": "miner", "pin_hash": "salt$hash", "owner_discord_id": "",
        "owner_discord_name": "", "created_at": "2026-12-16 20:00",
        "mine_ores": [
            {"id": 1, "name": "루비"},
            {"id": 2, "name": "나무"},
        ],
    }
    event.update(overrides)
    return event


def goods_shop_event(**overrides):
    event = {
        "v": 2, "action": "shop_create", "id": 9, "name": "쨈스상점", "owner": "쨈미",
        "type": "goods", "pin_hash": "salt$hash", "owner_discord_id": "",
        "owner_discord_name": "", "created_at": "2026-12-16 20:00",
    }
    event.update(overrides)
    return event


def craft_state(*events):
    state = G._blank_state()
    for event in events or (craft_shop_event(), slot_event()):
        G.apply_event(state, event)
    return state


def craft_reserve(state, *, start="16:00", end="17:00", user_name="달빛", pin="1234",
                  slot_id=1):
    return G.build_reserve(state, state["shops"][7], {
        "slot_id": slot_id, "start": start, "end": end,
        "user_name": user_name, "memo": "", "cancel_pin": pin,
    }, today="2026-12-17")


def mine_reserve(state, *, mode="dawn", ore_id=1, qty=5, user_name="달빛", pin="1234"):
    return G.build_mine_order_create(state, state["shops"][8], {
        "mode": mode, "ore_id": ore_id, "qty": qty,
        "user_name": user_name, "memo": "", "cancel_pin": pin,
    }, today="2026-12-17")


# ---------------------------------------------------------------------------
# 1) 대장장이 — 같은 닉네임 여러 건
# ---------------------------------------------------------------------------
class CraftDuplicateReserveTest(unittest.TestCase):
    def test_same_nickname_books_two_different_times(self):
        state = craft_state()
        first = craft_reserve(state, start="16:00", end="17:00")
        G.apply_event(state, first)
        second = craft_reserve(state, start="18:00", end="19:00")
        G.apply_event(state, second)

        active = G._active_reservations(state, 7)
        self.assertEqual(len(active), 2)
        self.assertEqual({row["user_name"] for row in active}, {"달빛"})
        self.assertEqual({(row["start"], int(row["minutes"])) for row in active},
                         {("16:00", 60), ("18:00", 60)})

    def test_same_nickname_books_three_times_with_own_pins(self):
        state = craft_state()
        for start, end, pin in (("16:00", "16:30", "1111"), ("17:00", "18:00", "2222"),
                                ("19:00", "20:00", "3333")):
            G.apply_event(state, craft_reserve(state, start=start, end=end, pin=pin))
        active = G._active_reservations(state, 7)
        self.assertEqual(len(active), 3)
        # 건마다 그때 정한 PIN 이 따로 남는다 — 건별 취소가 그대로 된다.
        self.assertEqual(len({row["cancel_hash"] for row in active}), 3)

    def test_back_to_back_times_are_not_an_overlap(self):
        """16:00~17:00 뒤에 17:00~18:00 — 겹치지 않으므로 같은 닉네임도 된다."""
        state = craft_state()
        G.apply_event(state, craft_reserve(state, start="16:00", end="17:00"))
        G.apply_event(state, craft_reserve(state, start="17:00", end="18:00"))
        self.assertEqual(len(G._active_reservations(state, 7)), 2)

    def test_overlapping_time_still_refused(self):
        state = craft_state()
        G.apply_event(state, craft_reserve(state, start="16:00", end="17:00"))
        with self.assertRaises(G.ForgeError) as ctx:
            craft_reserve(state, start="16:30", end="17:30")
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.message, "이미 예약된 시간이 포함되어 있습니다.")

    def test_same_time_other_nickname_still_refused(self):
        state = craft_state()
        G.apply_event(state, craft_reserve(state, start="16:00", end="17:00", user_name="달빛"))
        with self.assertRaises(G.ForgeError) as ctx:
            craft_reserve(state, start="16:00", end="17:00", user_name="별이")
        self.assertEqual(ctx.exception.status, 409)

    def test_cancelled_reservation_frees_the_time(self):
        state = craft_state()
        first = craft_reserve(state, start="16:00", end="17:00")
        G.apply_event(state, first)
        G.apply_event(state, {
            "v": 2, "action": "cancel", "id": int(first["id"]), "shop_id": 7,
            "closed_at": "2026-12-17 10:00", "closed_by": "guest",
        })
        # 취소한 시간은 다시 예약되고, 같은 닉네임의 새 예약도 그대로 된다.
        time_again = craft_reserve(state, start="16:00", end="17:00")
        G.apply_event(state, time_again)
        self.assertEqual([r["id"] for r in G._active_reservations(state, 7)], [int(time_again["id"])])

    def test_shop_reservation_cap_still_enforced(self):
        state = craft_state()
        original = G.MAX_RESERVATIONS_PER_SHOP
        G.MAX_RESERVATIONS_PER_SHOP = 2
        try:
            G.apply_event(state, craft_reserve(state, start="16:00", end="16:30", pin="1111"))
            G.apply_event(state, craft_reserve(state, start="17:00", end="17:30", pin="2222"))
            with self.assertRaises(G.ForgeError) as ctx:
                craft_reserve(state, start="18:00", end="18:30", pin="3333")
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(ctx.exception.message, "예약이 너무 많습니다. 주인에게 문의해 주세요.")
        finally:
            G.MAX_RESERVATIONS_PER_SHOP = original


# ---------------------------------------------------------------------------
# 2) 광물 · 나무 의뢰 — 같은 닉네임 여러 건
# ---------------------------------------------------------------------------
class MinerDuplicateOrderTest(unittest.TestCase):
    def test_same_nickname_orders_dawn_and_buy(self):
        state = craft_state(mine_shop_event())
        G.apply_event(state, mine_reserve(state, mode="dawn", ore_id=1, qty=5, pin="1111"))
        G.apply_event(state, mine_reserve(state, mode="dawn", ore_id=2, qty=3, pin="2222"))
        G.apply_event(state, mine_reserve(state, mode="buy", ore_id=1, qty=10, pin="3333"))

        active = G.active_mine_orders(state, 8)
        self.assertEqual(len(active), 3)
        self.assertEqual({row["user_name"] for row in active}, {"달빛"})
        self.assertEqual(sorted(row["mode"] for row in active), ["buy", "dawn", "dawn"])
        self.assertEqual(len({row["cancel_hash"] for row in active}), 3)

    def test_each_order_cancels_with_its_own_pin(self):
        state = craft_state(mine_shop_event())
        first = mine_reserve(state, ore_id=1, qty=5, pin="1111")
        G.apply_event(state, first)
        second = mine_reserve(state, ore_id=2, qty=3, pin="2222")
        G.apply_event(state, second)
        G.apply_event(state, G.build_guest_mine_cancel(state["mine_orders"][int(first["id"])]))
        remaining = G.active_mine_orders(state, 8)
        self.assertEqual([row["id"] for row in remaining], [int(second["id"])])

    def test_closed_shop_still_refused(self):
        state = craft_state(mine_shop_event())
        state["shops"][8]["closed"] = True
        with self.assertRaises(G.ForgeError) as ctx:
            mine_reserve(state)
        self.assertEqual(ctx.exception.status, 409)

    def test_inactive_ore_still_refused(self):
        state = craft_state(mine_shop_event())
        state["ores"][2]["active"] = False
        with self.assertRaises(G.ForgeError) as ctx:
            mine_reserve(state, ore_id=2)
        self.assertEqual(ctx.exception.status, 409)

    def test_mine_order_cap_still_enforced(self):
        state = craft_state(mine_shop_event())
        original = G.MAX_MINE_ORDERS_PER_SHOP
        G.MAX_MINE_ORDERS_PER_SHOP = 1
        try:
            G.apply_event(state, mine_reserve(state, ore_id=1, qty=5, pin="1111"))
            with self.assertRaises(G.ForgeError) as ctx:
                mine_reserve(state, ore_id=2, qty=3, pin="2222")
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(ctx.exception.message, "의뢰가 너무 많습니다. 광부에게 문의해 주세요.")
        finally:
            G.MAX_MINE_ORDERS_PER_SHOP = original


# ---------------------------------------------------------------------------
# 3) 물품 판매 — 예전 그대로 여러 건(회귀 확인)
# ---------------------------------------------------------------------------
class GoodsDuplicateReserveTest(unittest.TestCase):
    def test_same_nickname_two_items(self):
        state = craft_state(goods_shop_event())
        for item_id, stock in ((11, 5), (12, 3)):
            G.apply_event(state, {
                "v": 2, "action": "item_add", "id": item_id, "shop_id": 9, "name": f"물품 {item_id}",
                "category": "물약", "price": "3,000골드", "desc": "", "stock": stock,
                "created_at": "2026-12-16 20:00",
            })
        for item_id in (11, 12):
            G.apply_event(state, G.build_reserve(state, state["shops"][9], {
                "item_id": item_id, "qty": 1, "user_name": "달빛", "memo": "", "cancel_pin": "1234",
            }))
        self.assertEqual(len(G._active_reservations(state, 9)), 2)


# ---------------------------------------------------------------------------
# 4) API 로도 두 번째 신청이 통과한다
# ---------------------------------------------------------------------------
class FakeMember:
    def __init__(self, discord_id, display_name):
        self.id = discord_id
        self.display_name = display_name
        self.name = display_name
        self.bot = False


class FakeGuild:
    def __init__(self):
        self.id = GID
        self.name = "테스트 길드"
        self.members = [FakeMember(201, "달빛")]


class FakeBot:
    def __init__(self):
        self.guild = FakeGuild()

    def get_guild(self, guild_id):
        return self.guild if int(guild_id) == GID else None

    def get_user(self, discord_id):
        return None


class DuplicateReserveApiTest(unittest.TestCase):
    def setUp(self):
        G.FORGE_STATE.clear()
        self.addCleanup(G.FORGE_STATE.clear)
        self.persisted = []

        async def persist(guild, event):
            self.persisted.append(event)

        self.app = Flask("guild-test")
        self.web = G.init_guild_web(
            self.app, FakeBot(), {"GUILD_ID": GID, "persist_forge_event": persist},
            runner=lambda coro: asyncio.run(coro), testing=True,
        )
        self.assertIsNotNone(self.web)
        self.client = self.app.test_client()
        self.csrf = self.client.get("/guild/api/session").get_json()["csrf"]

        tomorrow = (G.now_kst() + timedelta(days=1)).strftime("%Y-%m-%d")
        self.tomorrow = tomorrow
        state = self.web._state()
        G.apply_event(state, craft_shop_event())
        G.apply_event(state, slot_event(date=tomorrow, start="16:00", end="20:00"))
        G.apply_event(state, mine_shop_event())

    def post(self, path, payload):
        return self.client.post(path, json=payload, headers={"X-CSRF-Token": self.csrf})

    def test_craft_twice_same_nickname(self):
        first = self.post("/guild/api/reserve", {
            "shop_id": 7, "slot_id": 1, "start": "16:00", "end": "17:00",
            "user_name": "달빛", "memo": "", "cancel_pin": "1234",
        })
        second = self.post("/guild/api/reserve", {
            "shop_id": 7, "slot_id": 1, "start": "18:00", "end": "19:00",
            "user_name": "달빛", "memo": "", "cancel_pin": "5678",
        })
        self.assertEqual(first.status_code, 200, first.get_data(as_text=True))
        self.assertEqual(second.status_code, 200, second.get_data(as_text=True))
        self.assertEqual(len(G._active_reservations(self.web._state(), 7)), 2)

    def test_craft_overlap_still_409(self):
        self.assertEqual(self.post("/guild/api/reserve", {
            "shop_id": 7, "slot_id": 1, "start": "16:00", "end": "17:00",
            "user_name": "달빛", "memo": "", "cancel_pin": "1234",
        }).status_code, 200)
        overlap = self.post("/guild/api/reserve", {
            "shop_id": 7, "slot_id": 1, "start": "16:30", "end": "17:30",
            "user_name": "달빛", "memo": "", "cancel_pin": "5678",
        })
        self.assertEqual(overlap.status_code, 409)
        self.assertEqual(overlap.get_json()["error"], "이미 예약된 시간이 포함되어 있습니다.")

    def test_mine_twice_same_nickname(self):
        first = self.post("/guild/api/mine/order", {
            "shop_id": 8, "mode": "dawn", "ore_id": 1, "qty": 5,
            "user_name": "달빛", "memo": "", "cancel_pin": "1234",
        })
        second = self.post("/guild/api/mine/order", {
            "shop_id": 8, "mode": "buy", "ore_id": 2, "qty": 10,
            "user_name": "달빛", "memo": "", "cancel_pin": "5678",
        })
        self.assertEqual(first.status_code, 200, first.get_data(as_text=True))
        self.assertEqual(second.status_code, 200, second.get_data(as_text=True))
        self.assertEqual(len(G.active_mine_orders(self.web._state(), 8)), 2)


if __name__ == "__main__":
    unittest.main()
