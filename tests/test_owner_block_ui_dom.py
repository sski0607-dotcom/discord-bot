# -*- coding: utf-8 -*-
"""주인 모드 30분 칸 UI의 DOM 검증 — static/guild.js 를 작은 DOM 대역 위에서 실제로 그려 본다.

    python -m unittest tests.test_owner_block_ui_dom -v

- 날짜 탭(오늘부터 14일) + 예약자 화면과 같은 `.time-blocks`/`.time-block` 그리드가 그려지는지
- 이미 열린 칸은 `열림`·비활성, 마감했던 칸은 `마감`(다시 열 수 있음)으로 표시되는지
- 칸을 눌러 고르면 선택 표시·요약(선택한 시간·총 시간)이 바뀌고, 30분 한 칸은 열 수 없다고 알려 주는지
- 새벽(00:00~06:00) 칸이 접혀 있다가 펼쳐지는지

quickjs 가 없는 환경에서는 건너뛰고, 같은 내용의 정적 검증은 tests/test_guild_web.py 가 맡는다.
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
    var withAttr = text.match(/^([a-z0-9]+)\[([a-z-]+)="?([^"\]]*)"?\]$/i);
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
function isoDateOf(day) {
  return day.getFullYear() + '-'
    + ('0' + (day.getMonth() + 1)).slice(-2) + '-'
    + ('0' + day.getDate()).slice(-2);
}
function dayFromToday(offset) {
  var now = new Date();
  return isoDateOf(new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset));
}
function makeDetail() {
  // 내일 18:00~19:00 는 열려 있고, 20:00~21:00 는 전에 마감한 시간대.
  var tomorrow = dayFromToday(1);
  return {
    shop: { id: 7, type: 'craft' },
    slots: [
      { id: 1, shop_id: 7, date: tomorrow, start: '18:00', end: '19:00', closed: false, reservations: [] },
      { id: 2, shop_id: 7, date: tomorrow, start: '20:00', end: '21:00', closed: true, reservations: [] }
    ]
  };
}
function nodesWith(root, cls) {
  return root.all().filter(function (node) { return node.classList.contains(cls); });
}
function blockAt(root, time) {
  var found = nodesWith(root, 'time-block').filter(function (node) {
    return node.querySelector('.time-block-time').textContent === time;
  });
  return found.length ? found[0] : null;
}
function tabOf(root, day) {
  var label = Number(day.slice(5, 7)) + '/' + day.slice(8, 10);
  var tabs = nodesWith(root, 'date-tab');
  for (var i = 0; i < tabs.length; i += 1) {
    if (tabs[i].querySelector('.date-tab-label').textContent.indexOf(label) === 0) return tabs[i];
  }
  return null;
}
function pickBadgeOf(tab) {
  return tab.querySelector('.date-tab-pick');
}
function selectedTimes(root) {
  return nodesWith(root, 'selected').map(function (node) {
    return node.querySelector('.time-block-time').textContent;
  });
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
    context.eval(body)  # IIFE 본문 — boot() 를 부르지 않으므로 화면은 테스트가 직접 그린다.
    return context


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class OwnerBlockPickerDomTest(unittest.TestCase):
    def setUp(self):
        self.ctx = build_context()

    def run_js(self, code):
        return json.loads(self.ctx.eval(code))

    def test_grid_matches_visitor_layout(self):
        """48개 30분 칸, 본문 06~24시 36칸 + 접힌 새벽 12칸, 이미 열린/마감 칸 표시."""
        data = self.run_js(r"""
          var detail = makeDetail();
          var tomorrow = dayFromToday(1);
          var blocks = [];
          var picker = window.__guildUI.renderBlockPicker({
            detail: detail, blocks: blocks, dates: function () { return [tomorrow]; }
          });
          var all = nodesWith(picker.node, 'time-block');
          var dawn = picker.node.querySelector('.dawn-blocks');
          var main = nodesWith(picker.node, 'picker-blocks').filter(function (node) {
            return !node.classList.contains('dawn-blocks');
          })[0];
          JSON.stringify({
            total: all.length,
            dawnCount: dawn.all().filter(function (node) { return node.classList.contains('time-block'); }).length,
            mainCount: main.all().filter(function (node) { return node.classList.contains('time-block'); }).length,
            dawnHidden: dawn.classList.contains('hidden'),
            opened: nodesWith(picker.node, 'opened').map(function (node) { return node.querySelector('.time-block-time').textContent; }),
            openedDisabled: nodesWith(picker.node, 'opened').every(function (node) { return node.disabled === true; }),
            openedMeta: nodesWith(picker.node, 'opened')[0].querySelector('.time-block-meta').textContent,
            wasClosed: nodesWith(picker.node, 'was-closed').map(function (node) { return node.querySelector('.time-block-time').textContent; }),
            wasClosedMeta: nodesWith(picker.node, 'was-closed')[0].querySelector('.time-block-meta').textContent,
            freeMeta: blockAt(picker.node, '07:00').querySelector('.time-block-meta').textContent
          })
        """)
        self.assertEqual(data["total"], 48)
        self.assertEqual(data["mainCount"], 36)
        self.assertEqual(data["dawnCount"], 12)
        self.assertTrue(data["dawnHidden"])
        self.assertEqual(data["opened"], ["18:00", "18:30"])
        self.assertTrue(data["openedDisabled"])
        self.assertEqual(data["openedMeta"], "열림")
        self.assertEqual(data["wasClosed"], ["20:00", "20:30"])
        self.assertEqual(data["wasClosedMeta"], "마감")
        self.assertEqual(data["freeMeta"], "눌러 열기")

    def test_clicking_blocks_selects_and_summarizes(self):
        """16:00·16:30 을 누르면 한 시간으로 선택되고 요약에 선택 구간이 보인다."""
        data = self.run_js(r"""
          var detail = makeDetail();
          var tomorrow = dayFromToday(1);
          var blocks = [];
          var picker = window.__guildUI.renderBlockPicker({
            detail: detail, blocks: blocks, dates: function () { return [tomorrow]; }
          });
          blockAt(picker.node, '16:00').click();
          blockAt(picker.node, '16:30').click();
          JSON.stringify({
            times: picker.times(),
            problem: picker.problem(),
            selected: nodesWith(picker.node, 'selected').map(function (node) { return node.querySelector('.time-block-time').textContent; }),
            summary: picker.node.querySelector('.block-picker-summary').textContent,
            warnHidden: picker.node.querySelector('.block-picker-warn').classList.contains('hidden')
          })
        """)
        self.assertEqual(data["times"], ["16:00", "16:30"])
        self.assertEqual(data["problem"], "")
        self.assertEqual(data["selected"], ["16:00", "16:30"])
        self.assertIn("16:00~17:00", data["summary"])
        self.assertIn("1시간", data["summary"])
        self.assertTrue(data["warnHidden"])

    def test_single_half_hour_block_is_refused(self):
        """30분 한 칸만 고르면 열 수 없다고 알려 준다(최소 1시간 규칙)."""
        data = self.run_js(r"""
          var detail = makeDetail();
          var tomorrow = dayFromToday(1);
          var blocks = [];
          var picker = window.__guildUI.renderBlockPicker({
            detail: detail, blocks: blocks, dates: function () { return [tomorrow]; }
          });
          blockAt(picker.node, '16:00').click();
          JSON.stringify({
            problem: picker.problem(),
            warn: picker.node.querySelector('.block-picker-warn').textContent,
            warnHidden: picker.node.querySelector('.block-picker-warn').classList.contains('hidden')
          })
        """)
        self.assertIn("30분 한 칸", data["problem"])
        self.assertIn("30분 한 칸", data["warn"])
        self.assertFalse(data["warnHidden"])

    def test_open_blocks_cannot_be_selected(self):
        """이미 열린 18:00 은 눌러도 선택되지 않는다."""
        data = self.run_js(r"""
          var detail = makeDetail();
          var tomorrow = dayFromToday(1);
          var blocks = [];
          var picker = window.__guildUI.renderBlockPicker({
            detail: detail, blocks: blocks, dates: function () { return [tomorrow]; }
          });
          blockAt(picker.node, '18:00').click();
          JSON.stringify({ times: picker.times(), pressed: blockAt(picker.node, '18:00').getAttribute('aria-pressed') })
        """)
        self.assertEqual(data["times"], [])
        self.assertEqual(data["pressed"], "false")

    def test_dawn_fold_opens(self):
        """새벽 칸은 접혀 있다가 버튼을 누르면 펼쳐진다."""
        data = self.run_js(r"""
          var detail = makeDetail();
          var tomorrow = dayFromToday(1);
          var picker = window.__guildUI.renderBlockPicker({
            detail: detail, blocks: [], dates: function () { return [tomorrow]; }
          });
          var toggle = nodesWith(picker.node, 'dawn-toggle')[0];
          var before = picker.node.querySelector('.dawn-blocks').classList.contains('hidden');
          toggle.click();
          var after = picker.node.querySelector('.dawn-blocks').classList.contains('hidden');
          JSON.stringify({ before: before, after: after, expanded: toggle.getAttribute('aria-expanded') })
        """)
        self.assertTrue(data["before"])
        self.assertFalse(data["after"])
        self.assertEqual(data["expanded"], "true")

    def test_owner_date_tabs_switch_day_and_locks(self):
        """주인 도구는 14일 날짜 탭을 보여 주고, 날짜를 바꾸면 그 날의 열린 칸이 잠긴다."""
        data = self.run_js(r"""
          var detail = makeDetail();
          var today = dayFromToday(0);
          var tomorrow = dayFromToday(1);
          var draft = { shopId: 7, date: today, blocks: [], note: '' };
          var form = window.__guildUI.renderOwnerCraftOpenForm({ id: 7, type: 'craft' }, detail, draft);
          var tabs = nodesWith(form, 'date-tab');
          var firstActive = tabs[0].classList.contains('active');
          var beforeOpened = nodesWith(form, 'opened').length;
          var target = tabs.filter(function (tab) {
            return tab.querySelector('.date-tab-label').textContent.indexOf(
              (Number(tomorrow.slice(5, 7)) + '/' + tomorrow.slice(8, 10))) === 0;
          })[0];
          target.click();
          var afterOpened = nodesWith(form, 'opened').length;
          JSON.stringify({
            count: tabs.length,
            firstActive: firstActive,
            date: draft.date,
            beforeOpened: beforeOpened,
            afterOpened: afterOpened,
            activeCount: nodesWith(form, 'date-tab').filter(function (tab) { return tab.classList.contains('active'); }).length,
            hasSubmit: nodesWith(form, 'owner-slot-summary').length === 1,
            submitText: form.querySelectorAll('button').map(function (b) { return b.textContent; }).filter(function (t) { return t === '제작 시간 열기'; }).length
          })
        """)
        self.assertEqual(data["count"], 14)
        self.assertTrue(data["firstActive"])
        self.assertEqual(data["beforeOpened"], 0)
        self.assertEqual(data["afterOpened"], 2)
        self.assertEqual(data["activeCount"], 1)
        self.assertEqual(data["date"], self.run_js("JSON.stringify(dayFromToday(1))"))
        self.assertTrue(data["hasSubmit"])
        self.assertEqual(data["submitText"], 1)

    def test_owner_days_cover_two_weeks_and_keep_far_date(self):
        data = self.run_js(r"""
          var today = dayFromToday(0);
          var far = dayFromToday(30);
          var days = window.__guildUI.ownerCraftDays({ date: today });
          var withFar = window.__guildUI.ownerCraftDays({ date: far });
          JSON.stringify({
            count: days.length,
            first: days[0],
            today: today,
            hasFar: withFar.indexOf(far) !== -1,
            sorted: withFar.join(',') === withFar.slice().sort().join(',')
          })
        """)
        self.assertEqual(data["count"], 14)
        self.assertEqual(data["first"], data["today"])
        self.assertTrue(data["hasFar"])
        self.assertTrue(data["sorted"])

    def test_chosen_blocks_stay_when_switching_date_tabs(self):
        """오늘 칸을 고르고 내일 탭으로 갔다 돌아와도 고른 칸이 그대로 파란 선택으로 남는다."""
        data = self.run_js(r"""
          var detail = makeDetail();
          var today = dayFromToday(0);
          var tomorrow = dayFromToday(1);
          var draft = { shopId: 7, date: today, blocksByDate: {}, note: '' };
          var form = window.__guildUI.renderOwnerCraftOpenForm({ id: 7, type: 'craft' }, detail, draft);
          blockAt(form, '16:00').click();
          blockAt(form, '16:30').click();
          var todayBadgeBefore = pickBadgeOf(tabOf(form, today)).textContent;
          var tomorrowBadgeBefore = pickBadgeOf(tabOf(form, tomorrow)).textContent;
          var tomorrowHiddenBefore = pickBadgeOf(tabOf(form, tomorrow)).classList.contains('hidden');

          tabOf(form, tomorrow).click();
          var away = {
            date: draft.date,
            selected: selectedTimes(form),
            todayBadge: pickBadgeOf(tabOf(form, today)).textContent,
            todayBadgeHidden: pickBadgeOf(tabOf(form, today)).classList.contains('hidden'),
            summary: form.querySelector('.block-picker-summary').textContent
          };

          blockAt(form, '20:00').click();
          blockAt(form, '20:30').click();

          tabOf(form, today).click();
          var back = {
            date: draft.date,
            selected: selectedTimes(form),
            summary: form.querySelector('.block-picker-summary').textContent,
            tomorrowBadge: pickBadgeOf(tabOf(form, tomorrow)).textContent
          };
          JSON.stringify({
            todayBadgeBefore: todayBadgeBefore,
            tomorrowBadgeBefore: tomorrowBadgeBefore,
            tomorrowHiddenBefore: tomorrowHiddenBefore,
            away: away,
            back: back,
            draft: draft.blocksByDate
          })
        """)
        self.assertEqual(data["todayBadgeBefore"], "선택 2칸")
        self.assertEqual(data["tomorrowBadgeBefore"], "")
        self.assertTrue(data["tomorrowHiddenBefore"])
        # 내일 탭에서는 오늘 고른 칸이 보이지 않고, 오늘 탭에는 '선택 2칸' 표시가 남는다.
        self.assertEqual(data["away"]["selected"], [])
        self.assertIn("아직 고른 칸이 없어요", data["away"]["summary"])
        self.assertEqual(data["away"]["todayBadge"], "선택 2칸")
        self.assertFalse(data["away"]["todayBadgeHidden"])
        # 오늘 탭으로 돌아오면 16:00·16:30 선택과 요약이 그대로다.
        self.assertEqual(data["back"]["selected"], ["16:00", "16:30"])
        self.assertIn("16:00~17:00", data["back"]["summary"])
        self.assertEqual(data["back"]["tomorrowBadge"], "선택 2칸")
        self.assertEqual(sorted(data["draft"].keys()), sorted([data["back"]["date"], data["away"]["date"]]))

    def test_plan_groups_same_blocks_and_keeps_other_days_separate(self):
        """날짜별 칸이 같으면 모아 한 번에, 다르면 칸 묶음마다 따로 요청한다."""
        data = self.run_js(r"""
          var calls = window.__guildUI.planBlocksOpenCalls({
            '2026-12-08': [990, 960],
            '2026-12-09': [1200, 1230],
            '2026-12-10': [960, 990],
            '2026-12-11': []
          }, 14);
          JSON.stringify(calls.map(function (call) { return { dates: call.dates, blocks: call.blocks }; }))
        """)
        self.assertEqual(data, [
            {"dates": ["2026-12-08", "2026-12-10"], "blocks": ["16:00", "16:30"]},
            {"dates": ["2026-12-09"], "blocks": ["20:00", "20:30"]},
        ])

    def test_plan_chunks_dates_at_fourteen_per_call(self):
        """서버 한도(14일)를 넘으면 날짜를 14일씩 나눠 보낸다."""
        data = self.run_js(r"""
          var map = {};
          for (var i = 1; i <= 16; i += 1) map['2026-12-' + (i < 10 ? '0' + i : String(i))] = [960, 990];
          var calls = window.__guildUI.planBlocksOpenCalls(map, 14);
          JSON.stringify(calls.map(function (call) { return call.dates.length; }))
        """)
        self.assertEqual(data, [14, 2])

    def test_block_selection_problem_checks_one_day_at_a_time(self):
        """하루치 칸 묶음만 넘겨도 30분 한 칸·12시간 초과를 잡아낸다."""
        data = self.run_js(r"""
          JSON.stringify({
            whole: window.__guildUI.blockSelectionProblem([960, 990, 1200, 1230]),
            half: window.__guildUI.blockSelectionProblem([960]),
            empty: window.__guildUI.blockSelectionProblem([]),
            tooLong: window.__guildUI.blockSelectionProblem(
              Array.apply(null, { length: 25 }).map(function (_, i) { return i * 30; })
            )
          })
        """)
        self.assertEqual(data["whole"], "")
        self.assertIn("30분 한 칸", data["half"])
        self.assertIn("하나 이상", data["empty"])
        self.assertIn("12시간", data["tooLong"])

    def test_submit_names_the_day_with_a_lone_half_hour_block(self):
        """다른 날은 괜찮아도 30분 한 칸만 고른 날짜가 있으면 그 날짜를 알려 주고 저장을 막는다."""
        data = self.run_js(r"""
          var detail = makeDetail();
          var today = dayFromToday(0);
          var tomorrow = dayFromToday(1);
          var draft = { shopId: 7, date: today, blocksByDate: {}, note: '' };
          draft.blocksByDate[today] = [960, 990];
          draft.blocksByDate[tomorrow] = [1200];
          var form = window.__guildUI.renderOwnerCraftOpenForm({ id: 7, type: 'craft' }, detail, draft);
          var submit = form.listeners.submit[0];
          submit({ preventDefault: function () {}, target: form });
          var toastNode = document.getElementById('toast');
          JSON.stringify({
            toast: toastNode.textContent,
            isError: toastNode.className.indexOf('error') !== -1,
            date: draft.date,
            kept: Object.keys(draft.blocksByDate).sort().length
          })
        """)
        self.assertIn("30분 한 칸", data["toast"])
        self.assertTrue(data["isError"])
        # 문제가 된 날짜 탭으로 옮겨 가 보여 준다(내일).
        self.assertEqual(data["date"], self.run_js("JSON.stringify(dayFromToday(1))"))
        # 저장을 막았으니 고른 칸은 지우지 않는다.
        self.assertEqual(data["kept"], 2)

    def test_submit_without_any_block_asks_to_pick_first(self):
        data = self.run_js(r"""
          var detail = makeDetail();
          var today = dayFromToday(0);
          var draft = { shopId: 7, date: today, blocksByDate: {}, note: '' };
          var form = window.__guildUI.renderOwnerCraftOpenForm({ id: 7, type: 'craft' }, detail, draft);
          form.listeners.submit[0]({ preventDefault: function () {}, target: form });
          JSON.stringify({ toast: document.getElementById('toast').textContent })
        """)
        self.assertIn("하나 이상 골라", data["toast"])


if __name__ == "__main__":
    unittest.main()
