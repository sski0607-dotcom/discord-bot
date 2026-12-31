# -*- coding: utf-8 -*-
"""🌿 채집물 의뢰 · 🏹 수렵 의뢰 — 여명 의뢰와 같은 엔진을 쓰되 품목을 직접 적을 수 있다.

    python -m unittest tests.test_gather_hunt_orders -v
"""
import json
import unittest

import guild_web as G

try:
    import quickjs
except ImportError:
    quickjs = None


def open_shop(state, shop_type, **extra):
    event = G.build_shop_create(state, {
        "name": "테스트방", "owner": "칼타", "type": shop_type, "pin": "1234", **extra,
    })
    # 채널 로그에 JSON 으로 남겼다가 다시 읽는 것과 같게 한다.
    G.apply_event(state, json.loads(json.dumps(event)))
    return state["shops"][event["id"]]


def order(state, shop, **extra):
    event = G.build_mine_order_create(state, shop, {
        "qty": 10, "user_name": "쨈", "cancel_pin": "1111", **extra,
    })
    G.apply_event(state, json.loads(json.dumps(event)))
    return state["mine_orders"][event["id"]]


class GatherHuntOrderTest(unittest.TestCase):
    def test_open_without_items_and_order_by_name(self):
        for shop_type, label in (("gather", "채집물 의뢰"), ("hunt", "수렵 의뢰")):
            with self.subTest(shop_type):
                state = G._blank_state()
                shop = open_shop(state, shop_type)
                order(state, shop, ore_name=" 붉은 버섯 ")
                detail = G.shop_detail_payload(state, shop["id"])
                row = detail["mine"]["orders"][0]
                self.assertEqual(detail["mine"]["ores"], [])
                self.assertEqual(row["summary"], "붉은 버섯 · 여명 10개")
                self.assertEqual(row["mode_label"], label)
                self.assertEqual(G.shop_list_payload(state)["shops"][0]["mine"]["active_orders"], 1)

    def test_listed_item_is_reused_and_paused_item_blocked(self):
        state = G._blank_state()
        shop = open_shop(state, "gather", mine_ores=["버섯", "약초"])
        self.assertEqual(order(state, shop, ore_name="버섯")["ore_id"], 1)
        G.apply_event(state, G.build_mine_ore_update(state, shop, {"ore_id": 1, "active": False}))
        with self.assertRaises(G.ForgeError) as caught:
            order(state, shop, ore_name="버섯")
        self.assertEqual(caught.exception.status, 409)

    def test_name_required(self):
        state = G._blank_state()
        with self.assertRaises(G.ForgeError):
            order(state, open_shop(state, "hunt"), ore_name="  ")

    def test_owner_done_blocks_nothing_else(self):
        state = G._blank_state()
        shop = open_shop(state, "hunt")
        row = order(state, shop, ore_name="가죽")
        with self.assertRaises(G.ForgeError):
            G.build_shop_delete(state, shop)
        G.apply_event(state, G.build_owner_mine_event(state, shop, {"order_id": row["id"]}, True))
        self.assertEqual(row["status"], "done")
        G.build_shop_delete(state, shop)

    def test_dm_uses_kind_words(self):
        state = G._blank_state()
        shop = open_shop(state, "hunt")
        row = order(state, shop, ore_name="가죽")
        title = G.build_mine_order_dm_embed(state, shop, row).title
        self.assertEqual(title, "🔔 새 수렵 의뢰가 들어왔어요!")

    def test_miner_still_accepts_listed_only(self):
        state = G._blank_state()
        shop = open_shop(state, "miner")
        self.assertEqual(len(G._shop_ores(state, shop["id"])), len(G.DEFAULT_MINE_ORES))
        with self.assertRaises(G.ForgeError) as caught:
            order(state, shop, ore_name="버섯")
        self.assertEqual(caught.exception.status, 404)


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class GatherHuntDomTest(unittest.TestCase):
    def test_board_without_items_shows_free_text_form(self):
        from tests import test_miner_buy_ui_dom as miner
        ctx = miner.base.build_context()
        ctx.eval(miner.MINE_HELPERS)
        data = json.loads(ctx.eval(r"""
          var board = window.__guildUI.renderMinerBoard(
            { id: 9, closed: false, type: 'hunt' }, { mine: { ores: [], orders: [] } }, false);
          JSON.stringify({
            labels: labelTexts(board),
            hidden: nodesWith(board, 'mine-order-custom')[0].classList.contains('hidden'),
            submit: board.querySelector('button[type=submit]').textContent
          })
        """))
        self.assertIn("원하는 수렵물", data["labels"])
        self.assertNotIn("수렵물", data["labels"])
        self.assertFalse(data["hidden"])
        self.assertEqual(data["submit"], "🏹 수렵 의뢰 신청")


if __name__ == "__main__":
    unittest.main()
