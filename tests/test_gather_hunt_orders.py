# -*- coding: utf-8 -*-
"""🌿 채집물 의뢰 · 🏹 수렵 의뢰 — 여명 의뢰와 같은 엔진을 쓰고 기본 품목과 말만 다르다.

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
    def test_default_items_and_order(self):
        for shop_type, label, items in (
            ("gather", "채집물 의뢰", ["로미아", "비올라", "오르민", "렌시아", "아벨린"]),
            ("hunt", "수렵 의뢰", ["가죽", "섬유", "고기", "신비한열매"]),
        ):
            with self.subTest(shop_type):
                state = G._blank_state()
                shop = open_shop(state, shop_type)
                order(state, shop, ore_name=items[-1])
                detail = G.shop_detail_payload(state, shop["id"])
                row = detail["mine"]["orders"][0]
                self.assertEqual([ore["name"] for ore in detail["mine"]["ores"]], items)
                self.assertEqual(row["summary"], f"{items[-1]} · 여명 10개")
                self.assertEqual(row["mode_label"], label)
                self.assertEqual(G.shop_list_payload(state)["shops"][0]["mine"]["active_orders"], 1)

    def test_unlisted_and_paused_items_are_refused(self):
        state = G._blank_state()
        shop = open_shop(state, "gather", mine_ores=["로미아", "비올라"])
        G.apply_event(state, G.build_mine_ore_update(state, shop, {"ore_id": 1, "active": False}))
        for name, status in (("로미아", 409), ("가죽", 404)):
            with self.assertRaises(G.ForgeError) as caught:
                order(state, shop, ore_name=name)
            self.assertEqual(caught.exception.status, status)

    def test_at_least_one_item_required(self):
        with self.assertRaises(G.ForgeError):
            open_shop(G._blank_state(), "hunt", mine_ores=[])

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


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class GatherHuntDomTest(unittest.TestCase):
    def test_form_offers_listed_items(self):
        from tests import test_miner_buy_ui_dom as miner
        ctx = miner.base.build_context()
        ctx.eval(miner.MINE_HELPERS)
        data = json.loads(ctx.eval(r"""
          var board = window.__guildUI.renderMinerBoard(
            { id: 9, closed: false, type: 'hunt' },
            { mine: { ores: [{ id: 1, name: '가죽', active: true }], orders: [] } }, false);
          JSON.stringify({
            labels: labelTexts(board),
            names: nodesWith(board, 'mine-ore-name').map(function (n) { return n.textContent; }),
            submit: board.querySelector('button[type=submit]').textContent
          })
        """))
        self.assertIn("수렵물", data["labels"])
        self.assertEqual(data["names"], ["🏹 가죽"])
        self.assertEqual(data["submit"], "🏹 수렵 의뢰 신청")


if __name__ == "__main__":
    unittest.main()
