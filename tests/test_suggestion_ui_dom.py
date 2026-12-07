# -*- coding: utf-8 -*-
"""💬 공개 건의함 UI의 DOM 검증 — static/guild.js 를 작은 DOM 대역 위에서 실제로 그려 본다.

    python -m unittest tests.test_suggestion_ui_dom -v

- 건의 카드에 상태 배지(접수됨·확인 중·반영 완료·보류)와 `익명 · 시각` 이 뜨는지
- 본문·관리진 답변의 줄바꿈이 그대로 남는지
- 4자리 PIN 을 적어 남긴 건의에만 `삭제` 버튼이 붙는지
- 관리진 PIN 을 열었을 때만 상태 선택·답변 입력·`답변 저장`·`건의 삭제` 도구가 뜨는지
- 건의가 없을 때 안내 문구가 뜨는지

quickjs 가 없는 환경에서는 건너뛰고, 같은 내용의 일부는 tests/test_guild_web.py 가 정적으로 맡는다.
"""
import json
import os
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS_PATH = os.path.join(REPO, "static", "guild.js")

try:  # pragma: no cover - 환경에 따라 없을 수 있다
    import quickjs
except ImportError:  # pragma: no cover
    quickjs = None


DOM_SHIM = r"""
function FakeNode(tag) {
  this.tagName = String(tag || '').toUpperCase();
  this.children = [];
  this.attrs = {};
  this.listeners = {};
  this._classes = [];
  this._text = '';
  this.value = '';
  this.disabled = false;
  this.title = '';
  this.dataset = {};
  var self = this;
  this.classList = {
    add: function () { for (var i = 0; i < arguments.length; i += 1) self.addClass(arguments[i]); },
    remove: function () { for (var i = 0; i < arguments.length; i += 1) self.removeClass(arguments[i]); },
    contains: function (name) { return self._classes.indexOf(String(name)) !== -1; },
    toggle: function (name, force) {
      var on = force === undefined ? !self.classList.contains(name) : !!force;
      if (on) self.addClass(name); else self.removeClass(name);
      return on;
    }
  };
}
FakeNode.prototype.addClass = function (value) {
  var parts = String(value || '').split(/\s+/);
  for (var i = 0; i < parts.length; i += 1) {
    if (parts[i] && this._classes.indexOf(parts[i]) === -1) this._classes.push(parts[i]);
  }
};
FakeNode.prototype.removeClass = function (value) {
  var at = this._classes.indexOf(String(value));
  if (at !== -1) this._classes.splice(at, 1);
};
Object.defineProperty(FakeNode.prototype, 'className', {
  get: function () { return this._classes.join(' '); },
  set: function (value) {
    this._classes = String(value || '').split(/\s+/).filter(function (part) { return !!part; });
  }
});
Object.defineProperty(FakeNode.prototype, 'textContent', {
  get: function () {
    var text = this._text;
    for (var i = 0; i < this.children.length; i += 1) {
      var child = this.children[i];
      text += (child && child.textContent !== undefined) ? child.textContent : '';
    }
    return text;
  },
  set: function (value) {
    this._text = String(value === null || value === undefined ? '' : value);
    this.children = [];
  }
});
FakeNode.prototype.appendChild = function (child) {
  this.children.push(child);
  child.parentNode = this;
  return child;
};
FakeNode.prototype.setAttribute = function (key, value) {
  this.attrs[String(key)] = String(value);
  if (key === 'class') this.className = String(value);
  if (key === 'disabled') this.disabled = true;
};
FakeNode.prototype.removeAttribute = function (key) {
  delete this.attrs[String(key)];
  if (key === 'disabled') this.disabled = false;
};
FakeNode.prototype.getAttribute = function (key) {
  return this.attrs[String(key)] === undefined ? null : this.attrs[String(key)];
};
FakeNode.prototype.addEventListener = function (type, handler) {
  this.listeners[type] = this.listeners[type] || [];
  this.listeners[type].push(handler);
};
FakeNode.prototype.click = function () {
  var handlers = this.listeners.click || [];
  for (var i = 0; i < handlers.length; i += 1) {
    handlers[i].call(this, { currentTarget: this, target: this, preventDefault: function () {} });
  }
};
FakeNode.prototype.all = function () {
  var out = [];
  for (var i = 0; i < this.children.length; i += 1) {
    var child = this.children[i];
    if (child instanceof FakeNode) {
      out.push(child);
      out = out.concat(child.all());
    }
  }
  return out;
};
FakeNode.prototype.querySelectorAll = function (selector) {
  var text = String(selector || '').trim();
  return this.all().filter(function (node) {
    if (text.charAt(0) === '.') return node.classList.contains(text.slice(1));
    var withAttr = text.match(/^([a-z0-9]+)\[([a-z-]+)=\"?([^\"\]]*)\"?\]$/i);
    if (withAttr) {
      return node.tagName === withAttr[1].toUpperCase() && node.getAttribute(withAttr[2]) === withAttr[3];
    }
    var byTag = text.match(/^([a-z0-9]+)$/i);
    if (byTag) return node.tagName === byTag[1].toUpperCase();
    return false;
  });
};
FakeNode.prototype.querySelector = function (selector) {
  var found = this.querySelectorAll(selector);
  return found.length ? found[0] : null;
};

var document = {
  readyState: 'complete',
  _byId: {},
  createElement: function (tag) { return new FakeNode(tag); },
  createTextNode: function (text) { return { textContent: String(text) }; },
  getElementById: function (id) {
    if (!document._byId[id]) document._byId[id] = new FakeNode('div');
    return document._byId[id];
  },
  addEventListener: function () {}
};
var window = { confirm: function () { return true; } };
var setTimeout = function () { return 0; };
var clearTimeout = function () {};
"""

HELPERS = r"""
function nodesWith(root, cls) {
  return root.all().filter(function (node) { return node.classList.contains(cls); });
}
function makeSuggestions() {
  return [
    {
      id: 3, author: '익명', content: '예약할 때\n시간 칸이 너무 작아요.\n\n조금만 키워 주세요.',
      status: 'reviewing', status_label: '확인 중', reply: '확인했습니다.\n이번 주에 고칠게요.',
      reply_at: '2026-12-08 01:20', created_at: '2026-12-08 01:10', deletable: true
    },
    {
      id: 2, author: '익명', content: '반영된 건의', status: 'done', status_label: '반영 완료',
      reply: '반영했어요!', reply_at: '2026-12-07 22:00', created_at: '2026-12-07 21:40', deletable: false
    },
    {
      id: 1, author: '익명', content: '보류된 건의', status: 'hold', status_label: '보류',
      reply: '', reply_at: '', created_at: '2026-12-07 20:00', deletable: false
    }
  ];
}
"""


def build_context():
    with open(JS_PATH, encoding="utf-8") as handle:
        source = handle.read()
    head = "(function () {\n"
    body = source[source.index(head) + len(head): source.index("  function boot() {")]
    context = quickjs.Context()
    context.eval(DOM_SHIM)
    context.eval(HELPERS)
    context.eval(body)
    return context


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class SuggestionBoardDomTest(unittest.TestCase):
    def setUp(self):
        self.ctx = build_context()

    def run_js(self, code):
        return json.loads(self.ctx.eval(code))

    def test_cards_show_status_badge_and_anonymous_meta(self):
        data = self.run_js(r"""
          var wrap = document.createElement('div');
          window.__guildUI.renderSuggestionList(wrap, makeSuggestions(), false);
          var cards = nodesWith(wrap, 'suggestion-card');
          JSON.stringify({
            count: cards.length,
            statuses: nodesWith(wrap, 'suggestion-status').map(function (n) { return n.textContent; }),
            ids: nodesWith(wrap, 'suggestion-id').map(function (n) { return n.textContent; }),
            metas: nodesWith(wrap, 'suggestion-meta').map(function (n) { return n.textContent; }),
            classes: cards.map(function (n) { return n.className; })
          })
        """)
        self.assertEqual(data["count"], 3)
        self.assertEqual(data["statuses"], ["확인 중", "반영 완료", "보류"])
        self.assertEqual(data["ids"], ["#3", "#2", "#1"])
        self.assertEqual(data["metas"][0], "익명 · 2026-12-08 01:10")
        self.assertIn("is-reviewing", data["classes"][0])
        self.assertIn("is-done", data["classes"][1])

    def test_body_and_reply_keep_line_breaks(self):
        data = self.run_js(r"""
          var wrap = document.createElement('div');
          window.__guildUI.renderSuggestionList(wrap, makeSuggestions(), false);
          var bodies = nodesWith(wrap, 'suggestion-body').map(function (n) { return n.textContent; });
          var replies = nodesWith(wrap, 'suggestion-reply-text').map(function (n) { return n.textContent; });
          var heads = nodesWith(wrap, 'suggestion-reply-head').map(function (n) { return n.textContent; });
          JSON.stringify({ bodies: bodies, replies: replies, heads: heads })
        """)
        self.assertEqual(
            data["bodies"][0],
            "예약할 때\n시간 칸이 너무 작아요.\n\n조금만 키워 주세요.",
        )
        self.assertEqual(data["replies"][0], "확인했습니다.\n이번 주에 고칠게요.")
        self.assertIn("관리진 답변", data["heads"][0])
        # 답변이 없는 건의에는 답변 박스가 없다(3건 중 2건만)
        self.assertEqual(len(data["replies"]), 2)

    def test_delete_button_only_when_pin_was_set(self):
        data = self.run_js(r"""
          var wrap = document.createElement('div');
          window.__guildUI.renderSuggestionList(wrap, makeSuggestions(), false);
          var buttons = nodesWith(wrap, 'suggestion-actions').map(function (row) {
            return row.querySelectorAll('button').map(function (b) { return b.textContent; });
          });
          JSON.stringify({ rows: buttons, admin: nodesWith(wrap, 'suggestion-admin').length })
        """)
        self.assertEqual(data["rows"], [["삭제"]])
        self.assertEqual(data["admin"], 0)

    def test_admin_mode_shows_status_picker_and_reply_box(self):
        data = self.run_js(r"""
          var wrap = document.createElement('div');
          window.__guildUI.renderSuggestionList(wrap, makeSuggestions(), true);
          var panels = nodesWith(wrap, 'suggestion-admin');
          var pickers = nodesWith(wrap, 'suggestion-status-select');
          var boxes = panels.map(function (panel) { return panel.querySelector('textarea'); });
          var buttons = panels[0].querySelectorAll('button').map(function (b) { return b.textContent; });
          var options = pickers[0].querySelectorAll('option').map(function (o) { return o.textContent; });
          JSON.stringify({
            panels: panels.length,
            values: pickers.map(function (p) { return p.value; }),
            options: options,
            replies: boxes.map(function (b) { return b.value; }),
            buttons: buttons
          })
        """)
        self.assertEqual(data["panels"], 3)
        self.assertEqual(data["values"], ["reviewing", "done", "hold"])
        self.assertEqual(data["options"], ["접수됨", "확인 중", "반영 완료", "보류"])
        self.assertEqual(data["replies"][0], "확인했습니다.\n이번 주에 고칠게요.")
        self.assertEqual(data["buttons"], ["답변 저장", "건의 삭제"])

    def test_empty_board_shows_hint(self):
        data = self.run_js(r"""
          var wrap = document.createElement('div');
          window.__guildUI.renderSuggestionList(wrap, [], false);
          JSON.stringify({ text: wrap.textContent, empty: nodesWith(wrap, 'empty').length })
        """)
        self.assertIn("아직 남겨진 건의가 없습니다", data["text"])
        self.assertEqual(data["empty"], 1)

    def test_status_label_falls_back_to_open(self):
        data = self.run_js(r"""
          JSON.stringify({
            known: window.__guildUI.suggestionStatusLabel('done'),
            unknown: window.__guildUI.suggestionStatusLabel('glory'),
            empty: window.__guildUI.suggestionStatusLabel('')
          })
        """)
        self.assertEqual(data["known"], "반영 완료")
        self.assertEqual(data["unknown"], "접수됨")
        self.assertEqual(data["empty"], "접수됨")

    def test_summary_counts_readable(self):
        data = self.run_js(r"""
          JSON.stringify({
            all: window.__guildUI.suggestionSummaryText({ total: 3, open: 1, reviewing: 1, done: 1, hold: 0 }),
            none: window.__guildUI.suggestionSummaryText({ total: 0 }),
            blank: window.__guildUI.suggestionSummaryText(null)
          })
        """)
        self.assertEqual(data["all"], "건의 3건 · 접수됨 1 · 확인 중 1 · 반영 완료 1")
        self.assertEqual(data["none"], "")
        self.assertEqual(data["blank"], "")


if __name__ == "__main__":
    unittest.main()
