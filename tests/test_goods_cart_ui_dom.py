# -*- coding: utf-8 -*-
"""🛒 물품 상점 장바구니 UI의 DOM 검증 — static/guild.js 를 작은 DOM 대역 위에서 실제로 그려 본다.

    python -m unittest tests.test_goods_cart_ui_dom -v

- 재고가 있는 물품 카드에만 `🛒 담기` + `예약하기` 가 붙고, 품절·휴점이면 담기가 없다
- 담으면 물품 목록 위에 `.cart-panel` 이 뜨고 품목·수량·`-`/`+`/`✕`/`비우기`/한꺼번에 예약 버튼이 보인다
- 수량은 남은 재고까지만 오르고(`+` 비활), 재고가 줄면 초과분을 깎고 품절 품목은 뺀다
- 장바구니는 상점별로 따로 — 다른 상점 상세를 그리면 비어 있다

quickjs 가 없는 환경에서는 건너뛰고, 같은 내용의 정적 검증은 tests/test_goods_cart_batch.py 가 맡는다.
"""
import json
import unittest

from tests import test_owner_block_ui_dom as base

quickjs = base.quickjs

GOODS_DETAIL = r"""
(function () {
  return {
    shop: { id: 21, type: 'goods', name: '달빛 요리·물약 상점', closed: false },
    items: [
      { id: 1, name: '달빛 회복 물약', category: '물약', price: '3,000골드', stock: 5, active: true },
      { id: 2, name: '별빛 쿠키', category: '요리', price: '1,500골드', stock: 2, active: true },
      { id: 3, name: '품절된 차', category: '기타', price: '', stock: 0, active: true },
      { id: 4, name: '감춘 물품', category: '기타', price: '', stock: 9, active: false }
    ],
    reservations: []
  };
})()
"""


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class GoodsCartDomTest(unittest.TestCase):
    def setUp(self):
        self.ctx = base.build_context()
        self.ctx.eval("var detail = " + GOODS_DETAIL + ";")

    def run_js(self, code):
        return json.loads(self.ctx.eval(code))

    def detail_with(self, **overrides):
        self.ctx.eval("""
          (function () {
            var copy = JSON.parse(JSON.stringify(detail));
            Object.keys(%s).forEach(function (key) { copy.shop[key] = %s[key]; });
            window.__detail = copy;
          })()
        """ % (json.dumps(overrides), json.dumps(overrides)))
        return "window.__detail"

    def board(self, detail_expr="detail", owner=False):
        self.ctx.eval("""
          window.__board = window.__guildUI.renderGoodsBoard(%s.shop, %s, %s);
        """ % (detail_expr, detail_expr, "true" if owner else "false"))
        return "window.__board"

    def cart_lines(self, detail_expr="detail"):
        return self.run_js("""
          JSON.stringify(window.__guildUI.cartLines(%s).map(function (line) {
            return { name: line.item.name, qty: line.qty };
          }))
        """ % detail_expr)

    # 카드 버튼 ---------------------------------------------------------
    def test_in_stock_items_get_cart_and_reserve_buttons(self):
        data = self.run_js("""
          (function () {
            %s;
            var cards = %s.all().filter(function (node) { return node.classList.contains('item-card'); });
            return JSON.stringify(cards.map(function (card) {
              var buttons = card.all().filter(function (node) {
                return node.tagName === 'BUTTON';
              }).map(function (node) { return node.textContent; });
              return {
                name: card.querySelector('.item-name').textContent,
                soldOut: card.classList.contains('sold-out'),
                buttons: buttons
              };
            }));
          })()
        """ % (self.board(), "window.__board"))
        by_name = {card["name"]: card for card in data}
        self.assertEqual(by_name["달빛 회복 물약"]["buttons"], ["🛒 담기", "예약하기"])
        self.assertEqual(by_name["별빛 쿠키"]["buttons"], ["🛒 담기", "예약하기"])
        self.assertEqual(by_name["품절된 차"]["buttons"], [])  # 품절 → 담기도 예약도 없음
        self.assertEqual(by_name["감춘 물품"]["buttons"], [])

    def test_empty_cart_shows_no_panel(self):
        data = self.run_js("""
          (function () {
            var board = %s;
            return JSON.stringify({
              panels: board.all().filter(function (node) {
                return node.classList.contains('cart-panel');
              }).length,
              firstLabel: board.querySelector('.section-label').textContent
            });
          })()
        """ % self.board())
        self.assertEqual(data["panels"], 0)
        self.assertEqual(data["firstLabel"], "판매 물품")

    def test_closed_shop_hides_cart_button_and_panel(self):
        expr = self.detail_with(closed=True)
        data = self.run_js("""
          (function () {
            window.__guildUI.addToCart(%s, %s.items[0]);
            var board = window.__guildUI.renderGoodsBoard(%s.shop, %s, false);
            var buttons = board.all().filter(function (node) { return node.tagName === 'BUTTON'; })
              .map(function (node) { return node.textContent; });
            return JSON.stringify({
              buttons: buttons,
              panels: board.all().filter(function (node) {
                return node.classList.contains('cart-panel');
              }).length
            });
          })()
        """ % (expr, expr, expr, expr))
        self.assertNotIn("🛒 담기", data["buttons"])
        self.assertEqual(data["panels"], 0)

    # 패널 ---------------------------------------------------------------
    def test_panel_lists_items_with_qty_controls(self):
        data = self.run_js("""
          (function () {
            var cart = window.__guildUI;
            cart.addToCart(detail, detail.items[0]);
            cart.addToCart(detail, detail.items[0]);
            cart.addToCart(detail, detail.items[1]);
            var board = window.__guildUI.renderGoodsBoard(detail.shop, detail, false);
            var panel = board.querySelector('.cart-panel');
            var lines = panel.all().filter(function (node) { return node.classList.contains('cart-line'); });
            return JSON.stringify({
              title: panel.querySelector('.cart-title').textContent,
              count: panel.querySelector('.cart-count').textContent,
              names: lines.map(function (line) { return line.querySelector('.cart-item-name').textContent; }),
              qtys: lines.map(function (line) { return line.querySelector('.cart-qty-num').textContent; }),
              buttons: lines.map(function (line) {
                return line.all().filter(function (node) { return node.tagName === 'BUTTON'; })
                  .map(function (node) { return node.textContent; });
              }),
              submit: panel.querySelector('.cart-submit').textContent,
              clear: panel.all().filter(function (node) { return node.tagName === 'BUTTON'; })
                .map(function (node) { return node.textContent; }),
              panelBeforeGrid: board.children.indexOf(panel) < board.children.indexOf(
                board.all().filter(function (node) { return node.classList.contains('grid-cards'); })[0]
              )
            });
          })()
        """)
        self.assertEqual(data["title"], "🛒 장바구니")
        self.assertEqual(data["count"], "물품 2종 · 모두 3개")
        self.assertEqual(data["names"], ["달빛 회복 물약", "별빛 쿠키"])
        self.assertEqual(data["qtys"], ["2", "1"])
        self.assertEqual(data["buttons"][0], ["-", "+", "✕"])
        self.assertEqual(data["submit"], "🛒 3개 한꺼번에 예약하기")
        self.assertIn("비우기", data["clear"])
        self.assertTrue(data["panelBeforeGrid"])

    def test_plus_stops_at_remaining_stock(self):
        data = self.run_js("""
          (function () {
            var cart = window.__guildUI;
            cart.addToCart(detail, detail.items[1]);  // 별빛 쿠키 (남은 2개)
            var qty = window.__guildUI.cartLines(detail)[0].qty;
            cart.addToCart(detail, detail.items[1]);
            var panel = window.__guildUI.renderCartPanel(detail.shop, detail);
            var line = panel.all().filter(function (node) { return node.classList.contains('cart-line'); })[0];
            var plus = line.all().filter(function (node) {
              return node.textContent === '+';
            })[0];
            return JSON.stringify({
              before: qty,
              after: window.__guildUI.cartLines(detail)[0].qty,
              plusDisabled: plus.disabled
            });
          })()
        """)
        self.assertEqual(data["before"], 1)
        self.assertEqual(data["after"], 2)
        self.assertTrue(data["plusDisabled"])

    def test_minus_and_remove_edit_the_cart(self):
        data = self.run_js("""
          (function () {
            var cart = window.__guildUI;
            var line = { itemId: detail.items[0].id, qty: 3 };
            var state = { shopId: detail.shop.id, items: [line] };
            cart.setCartQty(state, detail.items[0].id, 2, detail.items[0]);
            var afterMinus = state.items[0].qty;
            cart.setCartQty(state, detail.items[0].id, 0, detail.items[0]);
            var afterZero = state.items.length;
            cart.addToCart(detail, detail.items[0]);
            cart.removeFromCart({ shopId: detail.shop.id, items: [{ itemId: detail.items[0].id, qty: 1 }] },
                                detail.items[0].id);
            return JSON.stringify({ afterMinus: afterMinus, afterZero: afterZero });
          })()
        """)
        self.assertEqual(data["afterMinus"], 2)
        self.assertEqual(data["afterZero"], 0)

    # 재고 보정 ----------------------------------------------------------
    def test_stock_shrink_clamps_and_drops_lines(self):
        data = self.run_js("""
          (function () {
            var cart = window.__guildUI;
            cart.addToCart(detail, detail.items[0]);
            cart.addToCart(detail, detail.items[0]);
            cart.addToCart(detail, detail.items[0]);
            cart.addToCart(detail, detail.items[1]);
            var shrunk = JSON.parse(JSON.stringify(detail));
            shrunk.items[0].stock = 1;      // 3개 담았는데 1개만 남음
            shrunk.items[1].stock = 0;      // 품절
            var lines = cart.cartLines(shrunk).map(function (line) {
              return { name: line.item.name, qty: line.qty };
            });
            return JSON.stringify(lines);
          })()
        """)
        self.assertEqual(data, [{"name": "달빛 회복 물약", "qty": 1}])

    def test_cart_is_per_shop(self):
        data = self.run_js("""
          (function () {
            var cart = window.__guildUI;
            cart.addToCart(detail, detail.items[0]);
            var before = cart.cartLines(detail).length;
            var other = JSON.parse(JSON.stringify(detail));
            other.shop.id = 22;
            var otherLines = cart.cartLines(other).length;
            return JSON.stringify({ before: before, other: otherLines });
          })()
        """)
        self.assertEqual(data["before"], 1)
        self.assertEqual(data["other"], 0)

    def test_cart_holds_at_most_thirty_kinds(self):
        """서버 상한(30종)과 같게 화면에서도 30종을 넘기면 더 담지 않는다."""
        data = self.run_js("""
          (function () {
            var many = { shop: { id: 31, type: 'goods', closed: false }, items: [] };
            for (var i = 1; i <= 31; i += 1) {
              many.items.push({ id: i, name: '물품' + i, price: '', stock: 5, active: true });
            }
            var cart = window.__guildUI;
            var refused = null;
            many.items.forEach(function (item) {
              if (cart.addToCart(many, item) === null) refused = item.name;
            });
            return JSON.stringify({ lines: cart.cartLines(many).length, refused: refused });
          })()
        """)
        self.assertEqual(data["lines"], 30)
        self.assertEqual(data["refused"], "물품31")  # 31번째는 담기지 않는다

    def test_summary_text_for_modal(self):
        data = self.run_js("""
          (function () {
            var cart = window.__guildUI;
            cart.addToCart(detail, detail.items[0]);
            cart.addToCart(detail, detail.items[1]);
            return JSON.stringify(window.__guildUI.cartSummaryText(cart.cartLines(detail)));
          })()
        """)
        self.assertEqual(data, "달빛 회복 물약 × 1개 · 별빛 쿠키 × 1개")


if __name__ == "__main__":
    unittest.main()
