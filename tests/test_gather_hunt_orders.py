# -*- coding: utf-8 -*-
"""🌿 채집 · 수렵 의뢰 — 여명 의뢰와 같은 엔진을 쓰고 기본 품목과 말만 다르다.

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
    def test_one_shop_takes_both(self):
        state = G._blank_state()
        shop = open_shop(state, "gather")
        order(state, shop, ore_name="렌시아")
        order(state, shop, ore_name="가죽")
        detail = G.shop_detail_payload(state, shop["id"])
        self.assertEqual([ore["name"] for ore in detail["mine"]["ores"]],
                         ["로미아", "비올라", "오르민", "렌시아", "아벨린", "가죽", "섬유", "고기", "신비한열매"])
        self.assertEqual({row["summary"] for row in detail["mine"]["orders"]},
                         {"렌시아 · 여명 10개", "가죽 · 여명 10개"})
        self.assertEqual(detail["mine"]["orders"][0]["mode_label"], "채집 · 수렵 의뢰")

    def test_old_hunt_shop_keeps_items_and_orders(self):
        """묶기 전에 저장된 수렵 상점 로그도 품목·의뢰를 그대로 가지고 묶은 유형으로 열린다."""
        state = G._blank_state()
        event = G.build_shop_create(state, {
            "name": "수렵방", "owner": "칼타", "type": "gather", "pin": "1234", "mine_ores": ["가죽", "고기"],
        })
        G.apply_event(state, {**event, "type": "hunt"})
        shop = state["shops"][event["id"]]
        order(state, shop, ore_name="고기")
        detail = G.shop_detail_payload(state, shop["id"])
        self.assertEqual(detail["shop"]["type"], "gather")
        self.assertEqual([ore["name"] for ore in detail["mine"]["ores"]], ["가죽", "고기"])
        self.assertEqual(len(detail["mine"]["orders"]), 1)

    def test_unlisted_and_paused_items_are_refused(self):
        state = G._blank_state()
        shop = open_shop(state, "gather", mine_ores=["로미아", "비올라"])
        G.apply_event(state, G.build_mine_ore_update(state, shop, {"ore_id": 1, "active": False}))
        for name, status in (("로미아", 409), ("루비", 404)):
            with self.assertRaises(G.ForgeError) as caught:
                order(state, shop, ore_name=name)
            self.assertEqual(caught.exception.status, status)

    def test_at_least_one_item_required(self):
        with self.assertRaises(G.ForgeError):
            open_shop(G._blank_state(), "gather", mine_ores=[])

    def test_owner_done_blocks_nothing_else(self):
        state = G._blank_state()
        shop = open_shop(state, "gather")
        row = order(state, shop, ore_name="가죽")
        with self.assertRaises(G.ForgeError):
            G.build_shop_delete(state, shop)
        G.apply_event(state, G.build_owner_mine_event(state, shop, {"order_id": row["id"]}, True))
        self.assertEqual(row["status"], "done")
        G.build_shop_delete(state, shop)

    def test_dm_uses_kind_words(self):
        state = G._blank_state()
        shop = open_shop(state, "gather")
        row = order(state, shop, ore_name="가죽")
        title = G.build_mine_order_dm_embed(state, shop, row).title
        self.assertEqual(title, "🔔 새 채집·수렵 의뢰가 들어왔어요!")


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class GatherHuntDomTest(unittest.TestCase):
    def test_form_offers_listed_items(self):
        from tests import test_miner_buy_ui_dom as miner
        ctx = miner.base.build_context()
        ctx.eval(miner.MINE_HELPERS)
        data = json.loads(ctx.eval(r"""
          var board = window.__guildUI.renderMinerBoard(
            { id: 9, closed: false, type: 'gather' },
            { mine: { ores: [{ id: 1, name: '비올라', active: true }, { id: 2, name: '가죽', active: true }], orders: [] } }, false);
          JSON.stringify({
            labels: labelTexts(board),
            names: nodesWith(board, 'mine-ore-name').map(function (n) { return n.textContent; }),
            submit: board.querySelector('button[type=submit]').textContent
          })
        """))
        self.assertIn("채집·수렵물", data["labels"])
        self.assertEqual(data["names"], ["🌿 비올라", "🏹 가죽"])
        self.assertEqual(data["submit"], "🌿 채집·수렵 의뢰 신청")


if __name__ == "__main__":
    unittest.main()
