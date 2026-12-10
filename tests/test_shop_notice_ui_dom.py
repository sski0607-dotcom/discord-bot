# -*- coding: utf-8 -*-
"""📢 상점별 공지사항 UI의 DOM 검증 — static/guild.js 를 작은 DOM 대역 위에서 실제로 그려 본다.

    python -m unittest tests.test_shop_notice_ui_dom -v

- 공지가 있으면 손님 화면용 `📢 상점 공지` 박스가 그려지고, 줄바꿈이 그대로 남는다
- 공지가 비어 있으면(빈 문자열·공백·null) 박스를 아예 그리지 않는다
- 주인 모드 카드에 여러 줄 입력칸(500자)과 `공지 저장`/`공지 지우기` 버튼이 있고, 지금 공지가 채워진다
- 저장은 `/guild/api/shops/{id}/notice` 로 `{notice, pin}`(주인) 또는 `{notice, admin_pin}`(관리진)을 보낸다

quickjs 가 없는 환경에서는 건너뛴다(같은 규칙의 서버 검증은 tests/test_guild_web.py 의 TestShopNotice 가 맡는다).
"""
import json
import unittest

from tests import test_owner_block_ui_dom as base

quickjs = base.quickjs

FETCH_STUB = r"""
var __calls = [];
var fetch = function (path, options) {
  __calls.push({ path: path, body: JSON.parse((options && options.body) || '{}'), headers: (options && options.headers) || {} });
  return new Promise(function () {});  // 응답을 기다리지 않는다 — 보낸 요청만 확인한다.
};
"""


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class ShopNoticeDomTest(unittest.TestCase):
    def setUp(self):
        self.ctx = base.build_context()
        self.ctx.eval(FETCH_STUB)

    def run_js(self, code):
        return json.loads(self.ctx.eval(code))

    # 손님 화면 -----------------------------------------------------------
    def test_notice_box_is_rendered_with_line_breaks(self):
        data = self.run_js(r"""
          (function () {
            var box = window.__guildUI.shopNoticeBox('이번 주 토요일은 휴점합니다.\n월요일 09:00에 다시 열어요.');
            return JSON.stringify({
              classes: box.classList.contains('notice-box') && box.classList.contains('shop-notice'),
              label: box.querySelector('.notice-label').textContent,
              text: box.querySelector('.notice-text').textContent
            });
          })()
        """)
        self.assertTrue(data["classes"])
        self.assertEqual(data["label"], "📢 상점 공지")
        self.assertEqual(data["text"], "이번 주 토요일은 휴점합니다.\n월요일 09:00에 다시 열어요.")

    def test_empty_notice_renders_nothing(self):
        data = self.run_js(r"""
          (function () {
            return JSON.stringify([
              window.__guildUI.shopNoticeBox('') === null,
              window.__guildUI.shopNoticeBox('   \n  ') === null,
              window.__guildUI.shopNoticeBox(null) === null,
              window.__guildUI.shopNoticeBox(undefined) === null
            ]);
          })()
        """)
        self.assertEqual(data, [True, True, True, True])

    def test_notice_text_is_plain_text_not_html(self):
        """공지에 태그를 넣어도 글자로만 들어간다(textContent — XSS 없음)."""
        data = self.run_js(r"""
          (function () {
            var box = window.__guildUI.shopNoticeBox('<img src=x onerror=alert(1)>');
            var text = box.querySelector('.notice-text');
            return JSON.stringify({
              content: text.textContent,
              children: text.children.length
            });
          })()
        """)
        self.assertEqual(data["content"], "<img src=x onerror=alert(1)>")
        self.assertEqual(data["children"], 0)

    # 주인 모드 ----------------------------------------------------------
    def test_owner_editor_is_prefilled_and_can_clear(self):
        data = self.run_js(r"""
          (function () {
            var card = window.__guildUI.renderShopNoticeEditor({ id: 21, notice: '기존 공지\n둘째 줄' });
            var input = card.querySelector('.notice-input');
            var buttons = card.all().filter(function (node) { return node.tagName === 'BUTTON'; })
              .map(function (node) { return node.textContent; });
            return JSON.stringify({
              value: input.value,
              maxlength: input.getAttribute('maxlength'),
              buttons: buttons,
              meta: card.querySelector('.owner-head').textContent
            });
          })()
        """)
        self.assertEqual(data["value"], "기존 공지\n둘째 줄")
        self.assertEqual(data["maxlength"], "500")
        self.assertEqual(data["buttons"], ["공지 저장", "공지 지우기"])
        self.assertIn("손님 화면에 보이는 중", data["meta"])

    def test_owner_editor_hides_clear_when_empty(self):
        data = self.run_js(r"""
          (function () {
            var card = window.__guildUI.renderShopNoticeEditor({ id: 21, notice: '' });
            var buttons = card.all().filter(function (node) { return node.tagName === 'BUTTON'; })
              .map(function (node) { return node.textContent; });
            return JSON.stringify({
              buttons: buttons,
              meta: card.querySelector('.owner-head').textContent
            });
          })()
        """)
        self.assertEqual(data["buttons"], ["공지 저장"])
        self.assertIn("아직 공지 없음", data["meta"])

    # 요청 ---------------------------------------------------------------
    def test_save_sends_owner_pin_to_notice_endpoint(self):
        data = self.run_js(r"""
          (function () {
            window.__guildUI.saveShopNotice({ id: 21 }, '새 공지\n둘째 줄', null, false);
            var call = __calls[0];
            return JSON.stringify({ path: call.path, body: call.body });
          })()
        """)
        self.assertEqual(data["path"], "/guild/api/shops/21/notice")
        self.assertEqual(data["body"]["notice"], "새 공지\n둘째 줄")
        self.assertIn("pin", data["body"])
        self.assertNotIn("admin_pin", data["body"])

    def test_save_sends_admin_pin_in_admin_mode(self):
        data = self.run_js(r"""
          (function () {
            window.__guildUI.saveShopNotice({ id: 7 }, '', null, true);
            var call = __calls[0];
            return JSON.stringify({ path: call.path, body: call.body });
          })()
        """)
        self.assertEqual(data["path"], "/guild/api/shops/7/notice")
        self.assertEqual(data["body"]["notice"], "")
        self.assertIn("admin_pin", data["body"])
        self.assertNotIn("pin", data["body"])


if __name__ == "__main__":
    unittest.main()
