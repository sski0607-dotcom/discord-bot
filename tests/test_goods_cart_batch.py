# -*- coding: utf-8 -*-
"""🛒 물품 상점 장바구니 일괄 예약(`POST /guild/api/reserve-batch`) 검증.

    python -m unittest tests.test_goods_cart_batch -v

- 담은 물품을 한 번에 예약(물품마다 기존 `reserve` 이벤트 · 재고 차감 · 같은 PIN 으로 건별 취소)
- 한 물품이라도 재고가 모자라면 **아무 예약도 남지 않는다**(원자성 · FORGE_LOG 에도 기록 없음)
- 같은 `item_id` 는 수량을 합쳐 한 건으로 정리, 1~99개·빈 장바구니·없는 물품 거부
- `goods` 가 아닌 상점(400) · 휴점(409) 거부, 기존 `/guild/api/reserve` 는 그대로
- 주인 디스코드 알림은 여러 건이어도 묶음 임베드 한 장만
- FORGE_LOG 복원 왕복 · 화면(guild.js/css/html) 반영
"""
import asyncio
import unittest

from tests.test_guild_web import (
    B,
    FakeMember,
    FakeUser,
    GW,
    WebTestCase,
    forge_events,
)


class CartBatchTestCase(WebTestCase):
    def setUp(self):
        super().setUp()
        self.fake_bot.users = {
            101: FakeUser(101, "루나"),
            102: FakeUser(102, "겨울달"),
            103: FakeUser(103, "하늘별"),
        }
        self.shop_id = self.create_shop(
            name="달빛 요리·물약 상점", owner="루나", shop_type="goods", pin="4321"
        )["shop"]["id"]
        self.add_item(self.shop_id, name="달빛 회복 물약", price="3,000골드", stock=5, pin="4321")
        self.add_item(self.shop_id, name="별빛 쿠키", category="요리", price="1,500골드", stock=3, pin="4321")

    # helpers -------------------------------------------------------------
    def item(self, name):
        return [row for row in self.detail(self.shop_id)["items"] if row["name"] == name][0]

    def stocks(self):
        return {row["name"]: row["stock"] for row in self.detail(self.shop_id)["items"]}

    def active_reservations(self):
        return [r for r in self.detail(self.shop_id)["reservations"] if r["status"] == "active"]

    def reserve_events(self):
        return [event for event in forge_events(self.channel) if event.get("action") == "reserve"]

    def batch(self, payload, shop_id=None, expect=200):
        body = {"shop_id": shop_id or self.shop_id, **payload}
        response = self.post("/guild/api/reserve-batch", body)
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    def two_item_payload(self, **overrides):
        potion = self.item("달빛 회복 물약")
        cookie = self.item("별빛 쿠키")
        payload = {
            "user_name": "겨울달",
            "memo": "내일 저녁에 받을게요",
            "cancel_pin": "1111",
            "items": [{"item_id": potion["id"], "qty": 2}, {"item_id": cookie["id"], "qty": 1}],
        }
        payload.update(overrides)
        return payload

    # 성공 ---------------------------------------------------------------
    def test_batch_reserves_every_item_and_decrements_stock(self):
        data = self.batch(self.two_item_payload())
        self.assertIn("2종", data["message"])
        self.assertIn("3개", data["message"])
        self.assertEqual(data["batch"]["count"], 2)
        self.assertEqual(data["batch"]["total"], 3)
        self.assertEqual(len(data["batch"]["reservations"]), 2)
        self.assertEqual([row["name"] for row in data["batch"]["items"]], ["달빛 회복 물약", "별빛 쿠키"])

        stocks = self.stocks()
        self.assertEqual(stocks["달빛 회복 물약"], 3)
        self.assertEqual(stocks["별빛 쿠키"], 2)

        active = self.active_reservations()
        self.assertEqual(sorted((r["item_name"], r["qty"], r["user_name"], r["memo"]) for r in active), [
            ("달빛 회복 물약", 2, "겨울달", "내일 저녁에 받을게요"),
            ("별빛 쿠키", 1, "겨울달", "내일 저녁에 받을게요"),
        ])
        # 응답 detail 도 최신 — 다시 조회하지 않아도 재고가 맞다
        detail_items = {row["name"]: row for row in data["detail"]["items"]}
        self.assertEqual(detail_items["달빛 회복 물약"]["stock"], 3)

        events = self.reserve_events()
        self.assertEqual([event["action"] for event in events], ["reserve", "reserve"])
        self.assertEqual([event["kind"] for event in events], ["goods", "goods"])
        self.assertEqual([event["qty"] for event in events], [2, 1])
        for event in events:
            # 기존 예약과 같은 모양 — 복원·완료·PIN 취소가 그대로 호환된다
            self.assertEqual(event["v"], GW.EVENT_VERSION)
            self.assertTrue(event["cancel_hash"])
            self.assertNotIn("1111", event["cancel_hash"])
            self.assertEqual(event["shop_id"], self.shop_id)

    def test_each_batch_reservation_cancels_with_the_same_pin(self):
        data = self.batch(self.two_item_payload())
        first, second = data["batch"]["reservations"]

        # 다른 PIN 으로는 취소되지 않고 재고도 그대로
        wrong = self.post("/guild/api/cancel", {"id": first, "pin": "9999"})
        self.assertEqual(wrong.status_code, 403)
        self.assertEqual(self.stocks()["달빛 회복 물약"], 3)

        for reservation_id, name, qty in (
            (first, "달빛 회복 물약", 2),
            (second, "별빛 쿠키", 1),
        ):
            cancelled = self.ok_json(self.post("/guild/api/cancel", {"id": reservation_id, "pin": "1111"}))
            self.assertIn("취소", cancelled["message"])
            self.assertEqual(self.stocks()[name], {"달빛 회복 물약": 5, "별빛 쿠키": 3}[name])
        self.assertEqual([r for r in self.active_reservations()], [])

    def test_same_item_twice_is_merged_into_one_reservation(self):
        potion = self.item("달빛 회복 물약")
        data = self.batch(self.two_item_payload(items=[
            {"item_id": potion["id"], "qty": 1},
            {"item_id": potion["id"], "qty": 2},
        ]))
        self.assertEqual(data["batch"]["count"], 1)
        self.assertEqual(data["batch"]["total"], 3)
        self.assertEqual(len(data["batch"]["reservations"]), 1)
        active = self.active_reservations()
        self.assertEqual([(r["item_name"], r["qty"]) for r in active], [("달빛 회복 물약", 3)])
        self.assertEqual(self.stocks()["달빛 회복 물약"], 2)
        self.assertEqual(len(self.reserve_events()), 1)

    def test_owner_mode_and_guest_reservations_live_side_by_side(self):
        """같은 닉네임의 기존 예약이 있어도 일괄 예약은 막히지 않는다(goods 규칙)."""
        potion = self.item("달빛 회복 물약")
        self.reserve(self.shop_id, {
            "item_id": potion["id"], "qty": 1, "user_name": "겨울달", "cancel_pin": "1111",
        })
        data = self.batch(self.two_item_payload())
        self.assertEqual(data["batch"]["total"], 3)
        self.assertEqual(len(self.active_reservations()), 3)

    # 원자성 -------------------------------------------------------------
    def test_one_short_item_rolls_back_the_whole_cart(self):
        payload = self.two_item_payload(items=[
            {"item_id": self.item("달빛 회복 물약")["id"], "qty": 2},
            {"item_id": self.item("별빛 쿠키")["id"], "qty": 4},
        ])
        response = self.post("/guild/api/reserve-batch", {"shop_id": self.shop_id, **payload})
        self.assertEqual(response.status_code, 409)
        self.assertIn("별빛 쿠키", response.get_json()["error"])
        self.assertIn("남은 수량 3개", response.get_json()["error"])
        # 앞 물품도 재고·예약이 그대로 — 아무것도 기록되지 않았다
        self.assertEqual(self.stocks(), {"달빛 회복 물약": 5, "별빛 쿠키": 3})
        self.assertEqual(self.state()["reservations"], {})
        self.assertEqual(self.reserve_events(), [])

    def test_sold_out_item_rolls_back_the_whole_cart(self):
        cookie = self.item("별빛 쿠키")
        self.owner_action(self.shop_id, "item_update", {"item_id": cookie["id"], "active": False}, pin="4321")
        response = self.post("/guild/api/reserve-batch", {"shop_id": self.shop_id, **self.two_item_payload()})
        self.assertEqual(response.status_code, 409)
        self.assertIn("품절", response.get_json()["error"])
        self.assertEqual(self.stocks()["달빛 회복 물약"], 5)
        self.assertEqual(self.state()["reservations"], {})

    def test_unknown_or_foreign_item_is_rejected_without_recording(self):
        other = self.create_shop(name="다른 상점", owner="하늘별", shop_type="goods", pin="5555")["shop"]["id"]
        self.add_item(other, name="남의 물건", stock=9, pin="5555")
        foreign = self.detail(other)["items"][0]
        potion = self.item("달빛 회복 물약")
        response = self.post("/guild/api/reserve-batch", {
            "shop_id": self.shop_id, "user_name": "겨울달", "cancel_pin": "1111",
            "items": [{"item_id": potion["id"], "qty": 1}, {"item_id": foreign["id"], "qty": 1}],
        })
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.state()["reservations"], {})
        self.assertEqual(self.stocks()["달빛 회복 물약"], 5)
        self.assertEqual(self.detail(other)["items"][0]["stock"], 9)

    # 검증 ---------------------------------------------------------------
    def test_empty_or_malformed_items_are_rejected(self):
        base = {"user_name": "겨울달", "cancel_pin": "1111"}
        self.assertEqual(self.post("/guild/api/reserve-batch", {
            "shop_id": self.shop_id, **base, "items": [],
        }).status_code, 400)
        self.assertEqual(self.post("/guild/api/reserve-batch", {
            "shop_id": self.shop_id, **base,
        }).status_code, 400)
        self.assertEqual(self.post("/guild/api/reserve-batch", {
            "shop_id": self.shop_id, **base, "items": "달빛 회복 물약",
        }).status_code, 400)
        self.assertEqual(self.post("/guild/api/reserve-batch", {
            "shop_id": self.shop_id, **base, "items": ["1"],
        }).status_code, 400)
        self.assertEqual(self.state()["reservations"], {})

    def test_qty_bounds_and_merged_overflow(self):
        potion = self.item("달빛 회복 물약")
        base = {"user_name": "겨울달", "cancel_pin": "1111", "shop_id": self.shop_id}
        for qty in (0, 100, -1, "두 개"):
            response = self.post("/guild/api/reserve-batch", {
                **base, "items": [{"item_id": potion["id"], "qty": qty}],
            })
            self.assertEqual(response.status_code, 400, qty)
        # 같은 물품을 나눠 담아 99개를 넘으면 400, 재고보다 많으면 409
        self.assertEqual(self.post("/guild/api/reserve-batch", {
            **base, "items": [{"item_id": potion["id"], "qty": 99}, {"item_id": potion["id"], "qty": 1}],
        }).status_code, 400)
        self.assertEqual(self.post("/guild/api/reserve-batch", {
            **base, "items": [{"item_id": potion["id"], "qty": 3}, {"item_id": potion["id"], "qty": 3}],
        }).status_code, 409)
        self.assertEqual(self.stocks()["달빛 회복 물약"], 5)
        self.assertEqual(self.state()["reservations"], {})

    def test_name_and_pin_are_required(self):
        potion = self.item("달빛 회복 물약")
        items = [{"item_id": potion["id"], "qty": 1}]
        self.assertEqual(self.post("/guild/api/reserve-batch", {
            "shop_id": self.shop_id, "user_name": "  ", "cancel_pin": "1111", "items": items,
        }).status_code, 400)
        self.assertEqual(self.post("/guild/api/reserve-batch", {
            "shop_id": self.shop_id, "user_name": "겨울달", "cancel_pin": "111", "items": items,
        }).status_code, 400)
        self.assertEqual(self.post("/guild/api/reserve-batch", {
            "shop_id": self.shop_id, "user_name": "겨울달", "cancel_pin": "abcd", "items": items,
        }).status_code, 400)
        self.assertEqual(self.state()["reservations"], {})

    def test_non_goods_shop_and_closed_shop_are_rejected(self):
        potion = self.item("달빛 회복 물약")
        items = [{"item_id": potion["id"], "qty": 1}]
        craft = self.create_shop(name="쨈스대장간", owner="달빛", shop_type="craft", pin="1234")["shop"]["id"]
        response = self.post("/guild/api/reserve-batch", {
            "shop_id": craft, "user_name": "겨울달", "cancel_pin": "1111", "items": items,
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn("물품 판매", response.get_json()["error"])

        self.owner_action(self.shop_id, "shop_close", {}, pin="4321")
        response = self.post("/guild/api/reserve-batch", {
            "shop_id": self.shop_id, "user_name": "겨울달", "cancel_pin": "1111", "items": items,
        })
        self.assertEqual(response.status_code, 409)
        self.assertIn("닫혀", response.get_json()["error"])
        self.assertEqual(self.stocks()["달빛 회복 물약"], 5)

    def test_shop_reservation_cap_counts_cart_items(self):
        potion = self.item("달빛 회복 물약")
        cookie = self.item("별빛 쿠키")
        self.reserve(self.shop_id, {
            "item_id": potion["id"], "qty": 1, "user_name": "하늘별", "cancel_pin": "2222",
        })
        from unittest.mock import patch
        with patch.object(GW, "MAX_RESERVATIONS_PER_SHOP", 2):
            response = self.post("/guild/api/reserve-batch", {
                "shop_id": self.shop_id, "user_name": "겨울달", "cancel_pin": "1111",
                "items": [{"item_id": potion["id"], "qty": 1}, {"item_id": cookie["id"], "qty": 1}],
            })
        self.assertEqual(response.status_code, 409)
        self.assertIn("예약이 너무 많습니다", response.get_json()["error"])
        self.assertEqual(len(self.active_reservations()), 1)

    def test_legacy_single_reserve_still_works(self):
        potion = self.item("달빛 회복 물약")
        data = self.reserve(self.shop_id, {
            "item_id": potion["id"], "qty": 2, "item_name": potion["name"],
            "user_name": "겨울달", "cancel_pin": "1111",
        })
        self.assertIn("2개", data["message"])
        self.assertEqual(self.stocks()["달빛 회복 물약"], 3)
        self.assertNotIn("batch", data)

    # 🔔 디스코드 알림 ----------------------------------------------------
    def test_batch_sends_one_combined_dm(self):
        self.owner_action(self.shop_id, "shop_link_discord", {"owner_discord_id": "101"}, pin="4321")
        owner = self.fake_bot.users[101]
        owner.sent.clear()
        data = self.batch(self.two_item_payload())
        self.assertTrue(data["dm"]["ok"])
        self.assertEqual(len(owner.sent), 1)  # 여러 건이어도 DM 은 한 장
        embed = owner.sent[0]["embed"]
        self.assertIn("한꺼번에", embed.title)
        values = {field.name: field.value for field in embed.fields}
        self.assertEqual(values["👤 예약자"], "겨울달")
        self.assertIn("달빛 회복 물약 × 2개", values["🛒 담은 품목"])
        self.assertIn("별빛 쿠키 × 1개", values["🛒 담은 품목"])
        self.assertEqual(values["📝 메모"], "내일 저녁에 받을게요")
        self.assertIn("jemini-bot-2.onrender.com/guild", values["🏪 상점"])
        self.assertIn("길드 상점 알림", embed.footer.text)
        self.assertIn("2종", embed.description)

    def test_unlinked_shop_sends_no_batch_dm(self):
        owner = self.fake_bot.users[101]
        owner.sent.clear()
        data = self.batch(self.two_item_payload())
        self.assertIsNone(data["dm"])  # 기존 /guild/api/reserve 와 같게 dm 은 비어 있다
        self.assertEqual(owner.sent, [])

    # 복원 · 화면 --------------------------------------------------------
    def test_forge_log_restore_keeps_batch_reservations(self):
        data = self.batch(self.two_item_payload())
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot
        state = self.state()
        self.assertEqual(len(state["reservations"]), 2)
        self.assertEqual(sorted(int(r["qty"]) for r in state["reservations"].values()), [1, 2])
        items = {row["name"]: row for row in self.detail(self.shop_id)["items"]}
        self.assertEqual(items["달빛 회복 물약"]["stock"], 3)
        self.assertEqual(items["별빛 쿠키"]["stock"], 2)
        # 복원 뒤에도 같은 PIN 으로 취소된다
        for reservation_id in data["batch"]["reservations"]:
            self.ok_json(self.post("/guild/api/cancel", {"id": reservation_id, "pin": "1111"}))
        self.assertEqual(self.stocks(), {"달빛 회복 물약": 5, "별빛 쿠키": 3})

    def test_route_is_registered_and_needs_csrf(self):
        self.assertEqual(self.post("/guild/api/reserve-batch", {}, with_csrf=False).status_code, 403)
        self.assertIn("guild_api_reserve_batch", self.app.view_functions)

    def test_page_js_and_css_carry_cart_ui(self):
        js = self.client.get("/static/guild.js").get_data(as_text=True)
        css = self.client.get("/static/guild.css").get_data(as_text=True)
        html = self.client.get("/guild").get_data(as_text=True)
        guide = self.client.get("/static/guild.js")
        self.assertEqual(guide.status_code, 200)
        self.assertIn("/guild/api/reserve-batch", js)
        self.assertIn("🛒 담기", js)
        self.assertIn("🛒 장바구니", js)
        self.assertIn("한꺼번에 예약하기", js)
        self.assertIn("cartReset()", js)
        self.assertIn(".cart-panel", css)
        self.assertIn(".btn.cart", css)
        self.assertIn("cart-panel", css)
        # 좁은 화면에서 담기·예약하기 버튼 높이를 맞춘다
        mobile = css[css.index("@media (max-width: 760px)"):]
        self.assertIn(".item-tools .btn.cart", mobile)
        self.assertIn("min-height: 40px", mobile)
        self.assertIn("🛒 장바구니 일괄 예약", html)
        self.assertIn("🛒 담기", html)


if __name__ == "__main__":
    unittest.main()
