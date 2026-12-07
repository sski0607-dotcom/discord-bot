# -*- coding: utf-8 -*-
"""🛒 광물·나무 상점의 '바로 구매(경매장 시가)' 화면 DOM 검증 — static/guild.js 를 작은 DOM 대역 위에서 그려 본다.

    python -m unittest tests.test_miner_buy_ui_dom -v

- 같은 상점 안에서 `⛏️ 여명 의뢰` 와 `🛒 바로 구매 (경매장 시가)` 가 목록에서 배지·문구로 구분되는지
- 신청 폼의 방식 토글을 누르면 수량 라벨·시가 안내·버튼 문구가 바뀌는지
- 주인 모드에서 바로 구매 줄에 `🛒 구매 완료` 버튼이 붙는지

quickjs 가 없는 환경에서는 건너뛰고, 같은 내용의 정적 검증은 tests/test_guild_web.py 가 맡는다.
"""
import json
import unittest

from tests import test_owner_block_ui_dom as base

quickjs = base.quickjs

MINE_HELPERS = r"""
function makeMineDetail() {
  return {
    mine: {
      comment: '루비·크리스탈은 당일이에요.',
      ores: [
        { id: 1, name: '루비', price: '', active: true },
        { id: 2, name: '나무', price: '', active: true }
      ],
      orders: [
        { id: 21, ore_name: '루비', qty: 10, user_name: '겨울달', memo: '', status: 'active',
          created_at: '2026-12-08 00:10', mode: 'buy',
          mode_label: '바로 구매 (경매장 시가)', summary: '루비 · 10개 구매 (경매장 시가)' },
        { id: 20, ore_name: '루비', qty: 3, user_name: '하늘별', memo: '오늘까지', status: 'active',
          created_at: '2026-12-08 00:05', mode: 'dawn', mode_label: '여명 의뢰', summary: '루비 · 여명 3개' },
        { id: 19, ore_name: '나무', qty: 5, user_name: '루나', memo: '', status: 'done',
          created_at: '2026-12-07 23:00', mode: 'buy',
          mode_label: '바로 구매 (경매장 시가)', summary: '나무 · 5개 구매 (경매장 시가)' }
      ],
      active_orders: 2
    }
  };
}
function makeMineShop(closed) {
  return { id: 7, closed: !!closed, type: 'miner' };
}
function labelTexts(root) {
  return nodesWith(root, 'field-label').map(function (node) { return node.textContent; });
}
"""


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class MinerBuyDomTest(unittest.TestCase):
    def setUp(self):
        self.ctx = base.build_context()
        self.ctx.eval(MINE_HELPERS)

    def run_js(self, code):
        return json.loads(self.ctx.eval(code))

    def test_guest_board_tells_dawn_and_buy_apart(self):
        data = self.run_js(r"""
          var shop = makeMineShop(false);
          var detail = makeMineDetail();
          var board = window.__guildUI.renderMinerBoard(shop, detail, false);
          var cards = nodesWith(board, 'mine-order');
          JSON.stringify({
            section: nodesWith(board, 'section-label').map(function (n) { return n.textContent; }),
            badges: nodesWith(board, 'mine-order-mode').map(function (n) { return n.textContent; }),
            buys: nodesWith(board, 'mine-order-mode').filter(function (n) { return n.classList.contains('buy'); }).length,
            whats: nodesWith(board, 'mine-order-what').map(function (n) { return n.textContent; }),
            statuses: nodesWith(board, 'status').map(function (n) { return n.textContent; }),
            buttons: nodesWith(board, 'btn').map(function (n) { return n.textContent; }),
            activeLabel: cards[0].querySelector('.mine-order-name').textContent
          })
        """)
        self.assertIn("⛏️ 채광 의뢰 신청 · 🛒 바로 구매", data["section"])
        self.assertEqual(data["badges"], ["🛒 구매 · 시가", "⛏️ 여명 의뢰", "🛒 구매 · 시가"])
        self.assertEqual(data["buys"], 2)
        self.assertEqual(data["whats"], [
            "🛒 루비 · 10개 구매 (경매장 시가)",
            "⛏️ 루비 · 여명 3개",
            "🛒 나무 · 5개 구매 (경매장 시가)",
        ])
        self.assertIn("✅ 구매 완료", data["statuses"])
        self.assertIn("대기 중", data["statuses"])
        # 방문자는 완료·대기만 보고, 주인용 완료 버튼은 없다.
        self.assertNotIn("🛒 구매 완료", data["buttons"])
        self.assertNotIn("⛏️ 채광 완료", data["buttons"])
        self.assertEqual(data["buttons"].count("구매 취소"), 1)
        self.assertEqual(data["buttons"].count("의뢰 취소"), 1)

    def test_owner_complete_button_follows_mode(self):
        data = self.run_js(r"""
          var board = window.__guildUI.renderMinerBoard(makeMineShop(false), makeMineDetail(), true);
          JSON.stringify({
            buttons: nodesWith(board, 'btn').map(function (n) { return n.textContent; }),
            section: nodesWith(board, 'section-label').map(function (n) { return n.textContent; })
          })
        """)
        self.assertIn("🛒 구매 완료", data["buttons"])
        self.assertIn("⛏️ 채광 완료", data["buttons"])
        self.assertIn("들어온 채광 의뢰 · 바로 구매 (최근 60건)", data["section"])

    def test_form_defaults_to_dawn_then_switches_to_buy(self):
        data = self.run_js(r"""
          var form = window.__guildUI.renderMineOrderForm(makeMineShop(false), makeMineDetail().mine);
          var chips = nodesWith(form, 'mine-mode-chip');
          var notice = nodesWith(form, 'mine-buy-notice')[0];
          var submit = form.querySelector('button[type=submit]');
          var before = {
            labels: labelTexts(form),
            chipTexts: chips.map(function (n) { return n.textContent; }),
            chipOn: chips.map(function (n) { return n.classList.contains('is-on'); }),
            pressed: chips.map(function (n) { return n.getAttribute('aria-pressed'); }),
            noticeHidden: notice.classList.contains('hidden'),
            submit: submit.textContent
          };
          chips[1].click();
          var after = {
            labels: labelTexts(form),
            chipOn: chips.map(function (n) { return n.classList.contains('is-on'); }),
            pressed: chips.map(function (n) { return n.getAttribute('aria-pressed'); }),
            noticeHidden: notice.classList.contains('hidden'),
            noticeText: notice.textContent,
            submit: submit.textContent
          };
          chips[0].click();
          var back = { labels: labelTexts(form), submit: submit.textContent };
          JSON.stringify({ before: before, after: after, back: back })
        """)
        before, after, back = data["before"], data["after"], data["back"]
        self.assertEqual(before["chipTexts"], ["⛏️ 여명 의뢰", "🛒 바로 구매 (경매장 시가)"])
        self.assertEqual(before["chipOn"], [True, False])
        self.assertEqual(before["pressed"], ["true", "false"])
        self.assertTrue(before["noticeHidden"])
        self.assertIn("맡길 여명 (개)", before["labels"])
        self.assertIn("의뢰자 닉네임", before["labels"])
        self.assertEqual(before["submit"], "⛏️ 채광 의뢰 신청")

        self.assertEqual(after["chipOn"], [False, True])
        self.assertEqual(after["pressed"], ["false", "true"])
        self.assertFalse(after["noticeHidden"])
        self.assertIn("가격은 경매장 시가 기준이에요", after["noticeText"])
        self.assertIn("구매 수량 (개)", after["labels"])
        self.assertIn("구매자 닉네임", after["labels"])
        self.assertNotIn("맡길 여명 (개)", after["labels"])
        self.assertEqual(after["submit"], "🛒 바로 구매 신청")

        self.assertIn("맡길 여명 (개)", back["labels"])
        self.assertEqual(back["submit"], "⛏️ 채광 의뢰 신청")

    def test_mode_helper_treats_missing_mode_as_dawn(self):
        data = self.run_js(r"""
          JSON.stringify({
            legacy: window.__guildUI.mineModeOf({ id: 1, ore_name: '루비', qty: 5 }),
            buy: window.__guildUI.mineModeOf({ id: 2, mode: 'buy' }),
            dawn: window.__guildUI.mineModeOf({ id: 3, mode: 'dawn' })
          })
        """)
        self.assertEqual(data, {"legacy": "dawn", "buy": "buy", "dawn": "dawn"})

    def test_closed_shop_blocks_both_ways(self):
        data = self.run_js(r"""
          var board = window.__guildUI.renderMinerBoard(makeMineShop(true), makeMineDetail(), false);
          JSON.stringify({ text: board.textContent, chips: nodesWith(board, 'mine-mode-chip').length })
        """)
        self.assertEqual(data["chips"], 0)
        self.assertIn("새 채광 의뢰·바로 구매를 받지 않아요", data["text"])
