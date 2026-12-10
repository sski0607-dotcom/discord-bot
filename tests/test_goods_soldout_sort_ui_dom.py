# -*- coding: utf-8 -*-
"""물품 상점 카드 정렬 UI의 DOM 검증 — static/guild.js 의 renderGoodsBoard 를 작은 DOM 대역 위에서 실제로 그려 본다.

    python -m unittest tests.test_goods_soldout_sort_ui_dom -v

- 판매 중인 물품(재고 > 0)이 카드 위쪽, 품절(재고 0 이하·주인이 감춤)이 아래쪽에 온다
- 같은 그룹 안에서는 detail.items 가 준 순서를 그대로 지킨다(안정 정렬)
- 정렬은 그리기용 사본에만 적용돼 detail.items(물품 ID 기반 장바구니·예약·수정)의 순서는 건드리지 않는다
- 주인 모드에서도 같은 순서로 보인다

quickjs 가 없는 환경에서는 건너뛰고, 같은 내용의 정적 검증은 tests/test_guild_web.py 가 맡는다.
"""
import json
import unittest

from tests import test_owner_block_ui_dom as base

quickjs = base.quickjs

GOODS_DETAIL = r"""
(function () {
  return {
    shop: { id: 31, type: 'goods', name: '달빛 요리·물약 상점', closed: false },
    items: [
      { id: 1, name: '품절된 차', category: '기타', price: '', stock: 0, active: true },
      { id: 2, name: '달빛 회복 물약', category: '물약', price: '3,000골드', stock: 5, active: true },
      { id: 3, name: '감춘 물품', category: '기타', price: '', stock: 9, active: false },
      { id: 4, name: '별빛 쿠키', category: '요리', price: '1,500골드', stock: 2, active: true },
      { id: 5, name: '다 팔린 쿠키', category: '요리', price: '1,000골드', stock: -2, active: true }
    ],
    reservations: []
  };
})()
"""


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class GoodsSoldOutSortDomTest(unittest.TestCase):
    def setUp(self):
        self.ctx = base.build_context()
        self.ctx.eval("var detail = " + GOODS_DETAIL + ";")

    def run_js(self, code):
        return json.loads(self.ctx.eval(code))

    def board_cards(self, owner=False):
        """renderGoodsBoard 가 그린 카드들의 품목명·재고 표시를 순서대로 돌려준다."""
        return self.run_js("""
          (function () {
            var board = window.__guildUI.renderGoodsBoard(detail.shop, detail, %s);
            var cards = board.all().filter(function (node) {
              return node.classList.contains('item-card');
            });
            return JSON.stringify(cards.map(function (card) {
              return {
                name: card.querySelector('.item-name').textContent,
                stock: card.querySelector('.item-stock').textContent,
                soldOut: card.classList.contains('sold-out'),
                buttons: card.all().filter(function (node) {
                  return node.tagName === 'BUTTON';
                }).map(function (node) { return node.textContent; })
              };
            }));
          })()
        """ % ("true" if owner else "false"))

    def test_on_sale_items_come_first_and_sold_out_sink(self):
        cards = self.board_cards()
        self.assertEqual([card["name"] for card in cards],
                         ["달빛 회복 물약", "별빛 쿠키", "품절된 차", "감춘 물품", "다 팔린 쿠키"])
        self.assertEqual([card["soldOut"] for card in cards],
                         [False, False, True, True, True])
        self.assertEqual([card["stock"] for card in cards],
                         ["남은 수량 5개", "남은 수량 2개", "품절", "품절", "품절"])
        # 품절 카드에는 예약·담기 버튼이 붙지 않는다(정렬이 버튼까지 옮기지 않는다).
        for card in cards[2:]:
            self.assertEqual(card["buttons"], [])
        self.assertIn("예약하기", cards[0]["buttons"])

    def test_group_order_follows_detail_items(self):
        """같은 그룹 안에서는 detail.items 가 준 순서 그대로 — 재고가 늘거나 줄어도 서로 뒤집히지 않는다."""
        data = self.run_js("""
          (function () {
            var copy = JSON.parse(JSON.stringify(detail));
            // 입력 순서를 섞어도 들어온 순서를 지키는지 — 서버 정렬과 별개로 안정 정렬이어야 한다.
            copy.items = [copy.items[1], copy.items[3], copy.items[0], copy.items[4], copy.items[2]];
            copy.items[1].stock = 0;  // '별빛 쿠키'가 품절이 되면 품절 그룹 안 제자리(맨 앞)로 내려간다
            var board = window.__guildUI.renderGoodsBoard(copy.shop, copy, false);
            return JSON.stringify(board.all().filter(function (node) {
              return node.classList.contains('item-card');
            }).map(function (card) { return card.querySelector('.item-name').textContent; }));
          })()
        """)
        self.assertEqual(data, ["달빛 회복 물약", "별빛 쿠키", "품절된 차", "다 팔린 쿠키", "감춘 물품"])

    def test_sorting_does_not_touch_detail_items(self):
        """그리기만 해도 detail.items 순서는 그대로 — 장바구니·예약·수정은 물품 ID 로 찾는다."""
        data = self.run_js("""
          (function () {
            window.__guildUI.renderGoodsBoard(detail.shop, detail, false);
            return JSON.stringify(detail.items.map(function (item) { return item.id; }));
          })()
        """)
        self.assertEqual(data, [1, 2, 3, 4, 5])

    def test_owner_view_uses_same_order(self):
        cards = self.board_cards(owner=True)
        self.assertEqual([card["name"] for card in cards],
                         ["달빛 회복 물약", "별빛 쿠키", "품절된 차", "감춘 물품", "다 팔린 쿠키"])
        # 주인 모드에서는 품절 카드에도 수정·삭제가 붙고, 감춘 물품은 '다시 판매'로 되돌릴 수 있다.
        self.assertIn("수정", cards[4]["buttons"])
        self.assertIn("품절 처리", cards[4]["buttons"])
        self.assertIn("다시 판매", cards[3]["buttons"])


if __name__ == "__main__":
    unittest.main()
