# -*- coding: utf-8 -*-
"""💳 상점 카드 요약 줄(.shop-meta)의 줄바꿈 DOM 검증 — static/guild.js 를 작은 DOM 대역 위에서 그려 본다.

    python -m unittest tests.test_shop_meta_ui_dom -v

- 은행 카드가 `한도 …`, `대출 중 …`, `남은 잔액 …`, `대출 N건` 네 항목으로 나뉘는지
- 각 항목이 `.meta-chunk`(white-space: nowrap) 한 덩어리라 `남은`/`20,680,000원` 처럼 쪼개지지 않는지
- 항목 사이에만 공백이 있어 줄바꿈이 항목 경계에서만 일어나는지

quickjs 가 없는 환경에서는 건너뛰고, 같은 내용의 정적 검증은 tests/test_guild_web.py 가 맡는다.
"""
import json
import unittest

from tests import test_owner_block_ui_dom as base

quickjs = base.quickjs

BANK_SHOP = (
    "{ id: 11, type: 'bank', bank: { limit: 33980000, borrowed: 13300000,"
    " remaining: 20680000, active_loans: 2 } }"
)


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class ShopMetaChunkDomTest(unittest.TestCase):
    def setUp(self):
        self.ctx = base.build_context()

    def run_js(self, code):
        return json.loads(self.ctx.eval(code))

    def chunks(self, shop):
        return self.run_js("""
          (function () {
            var parts = window.__guildUI.metaChunks(window.__guildUI.shopMetaItems(%s));
            return JSON.stringify(parts.map(function (node) {
              return {
                tagged: !!(node.classList && node.classList.contains('meta-chunk')),
                text: node.textContent
              };
            }));
          })()
        """ % shop)

    def test_bank_card_has_four_chunks(self):
        parts = self.chunks(BANK_SHOP)
        tagged = [part["text"] for part in parts if part["tagged"]]
        self.assertEqual(tagged, [
            "한도 33,980,000원 ·",
            "대출 중 13,300,000원 ·",
            "남은 잔액 20,680,000원 ·",
            "대출 2건"
        ])

    def test_amount_stays_with_its_label(self):
        """'남은 잔액'과 금액이 한 조각 안에 있어 그 사이에서 줄이 바뀌지 않는다."""
        parts = self.chunks(BANK_SHOP)
        for part in parts:
            if not part["tagged"]:
                continue
            if "남은 잔액" in part["text"]:
                self.assertIn("20,680,000원", part["text"])
                break
        else:
            self.fail("'남은 잔액' 항목이 없습니다")

    def test_only_spaces_between_chunks(self):
        """조각 사이는 공백 하나 — 줄바꿈은 항목 경계에서만 일어난다."""
        parts = self.chunks(BANK_SHOP)
        self.assertEqual(len(parts), 7)
        for index, part in enumerate(parts):
            if index % 2 == 0:
                self.assertTrue(part["tagged"], "홀수 자리는 항목 조각이어야 합니다")
                self.assertNotEqual(part["text"].strip(), "")
            else:
                self.assertFalse(part["tagged"])
                self.assertEqual(part["text"], " ")

    def test_other_shop_types_also_split_by_item(self):
        cases = {
            "{ id: 1, type: 'miner', mine: { ores: 4, active_orders: 2 } }": [
                "받는 광물·나무 4종 ·", "진행 의뢰 2건"
            ],
            "{ id: 2, type: 'craft', open_slots: 5, active_reservations: 0 }": [
                "열린 제작 시간 5개 ·", "예약 0건"
            ],
            "{ id: 3, type: 'goods', items: 3, active_reservations: 1 }": [
                "등록 물품 3개 ·", "예약 1건"
            ],
        }
        for shop, expected in cases.items():
            parts = self.chunks(shop)
            self.assertEqual([part["text"] for part in parts if part["tagged"]], expected)


if __name__ == "__main__":
    unittest.main()
