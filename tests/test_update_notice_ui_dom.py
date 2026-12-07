# -*- coding: utf-8 -*-
"""🔄 '사이트 업데이트 중' 공지 + 자동 복구 화면 DOM 검증 — static/guild.js 를 작은 DOM 대역 위에서 그려 본다.

    python -m unittest tests.test_update_notice_ui_dom -v

- session.ready === false 이면 #notice 에 '🔄 사이트 업데이트 중입니다…' 가 뜨고 `.updating` 스타일이 붙는지
- 같은 때 따로 뜨던 #ready-warning 은 숨겨져 겹치지 않는지
- 4~5초 폴링 타이머가 하나만 잡히고(중복 예약 없음), ready === true 가 되면 타이머가 지워지고
  원래 공지가 돌아오며 상점 목록을 다시 불러오는지

quickjs 가 없는 환경에서는 건너뛰고, 같은 내용의 정적 검증은 tests/test_guild_web.py 가 맡는다.
"""
import json
import unittest

from tests import test_owner_block_ui_dom as base

quickjs = base.quickjs

# DOM 대역 위에 얹는 것: id 로 항상 찾아지는 노드, 가짜 fetch(응답 주입), 가짜 타이머(예약/해제 추적)
SHIM_EXTRA = r"""
var __nodes = {};
function nodeById(id) {
  if (!__nodes[id]) __nodes[id] = new FakeNode('div');
  return __nodes[id];
}
document.getElementById = function (id) { return nodeById(id); };
document.querySelector = function () { return null; };
document.querySelectorAll = function () { return []; };
window.addEventListener = function () {};

var __responses = {};
var __fetches = [];
function __setResponse(path, data) { __responses[path] = data; }
function __resetFetches() { __fetches = []; }
function fetch(path) {
  __fetches.push(String(path));
  var data = __responses[String(path)];
  return Promise.resolve({
    ok: true,
    status: 200,
    json: function () { return Promise.resolve(data === undefined ? {} : data); }
  });
}

var __timers = [];
var __timerSeq = 1;
var setTimeout = function (fn, ms) {
  var id = __timerSeq++;
  __timers.push({ id: id, fn: fn, ms: ms, cleared: false });
  return id;
};
var clearTimeout = function (id) {
  for (var i = 0; i < __timers.length; i += 1) {
    if (__timers[i].id === id) __timers[i].cleared = true;
  }
};
function __pendingTimers() {
  return __timers.filter(function (t) { return !t.cleared; });
}
function __runPendingTimers() {
  var pending = __pendingTimers();
  for (var i = 0; i < pending.length; i += 1) {
    pending[i].cleared = true;
    pending[i].fn();
  }
  return pending.length;
}
"""


def build_context():
    with open(base.JS_PATH, encoding="utf-8") as handle:
        source = handle.read()
    head = "(function () {\n"
    body = source[source.index(head) + len(head): source.index("  function boot() {")]
    context = quickjs.Context()
    context.eval(base.DOM_SHIM)
    context.eval(base.HELPERS)
    context.eval(SHIM_EXTRA)
    context.eval(body)  # boot() 는 부르지 않는다 — 테스트가 fetch 응답을 정해 직접 그린다.
    return context


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class UpdateNoticeDomTest(unittest.TestCase):
    POLL_MS = 4500
    UPDATE_TEXT = "🔄 사이트 업데이트 중입니다"

    def setUp(self):
        self.ctx = build_context()
        self.ctx.eval("document.hidden = false;")

    # helpers -------------------------------------------------------------
    def run_js(self, code):
        return json.loads(self.ctx.eval(code))

    def set_response(self, path, data):
        self.ctx.eval("__setResponse(%s, %s)" % (json.dumps(path), json.dumps(data, ensure_ascii=False)))

    def flush(self):
        """refreshSession() 이 만든 프라미스 사슬을 끝까지 돌린다."""
        self.ctx.eval("window.__guildUI.refreshSession()")
        for _ in range(40):
            try:
                self.ctx.execute_pending_job()
            except Exception:
                break

    def session(self, ready, notice=None, restoring=False):
        settings = {"notice": notice if notice is not None else "", "updated_at": "", "updated_by": ""}
        self.set_response("/guild/api/session", {
            "ready": ready, "restoring": restoring, "version": 2, "csrf": "test", "guild_name": "",
            "settings": settings,
            "admin": {"configured": True, "source": "GUILD_ADMIN_PIN", "needs_setup": False},
        })

    def snapshot_view(self):
        return self.run_js(r"""
          JSON.stringify({
            notice: nodeById('notice').textContent,
            noticeHidden: nodeById('notice').classList.contains('hidden'),
            updating: nodeById('notice').classList.contains('updating'),
            warningHidden: nodeById('ready-warning').classList.contains('hidden'),
            pendingTimers: __pendingTimers().map(function (t) { return t.ms; })
          })
        """)

    # tests ---------------------------------------------------------------
    def test_updating_session_shows_update_notice_in_notice_slot(self):
        """ready=false 면 공지 자리에 업데이트 안내가 뜨고, 따로 뜨던 경고줄은 숨는다."""
        self.session(False, "상점에서 예약할 때는 닉네임과 취소용 4자리 PIN을 적어 주세요.")
        self.flush()
        view = self.snapshot_view()
        self.assertIn(self.UPDATE_TEXT, view["notice"])
        self.assertIn("30초~1분", view["notice"])
        self.assertNotIn("닉네임과 취소용", view["notice"])
        self.assertFalse(view["noticeHidden"])
        self.assertTrue(view["updating"])
        self.assertTrue(view["warningHidden"])

    def test_ready_session_restores_settings_notice(self):
        """ready=true 로 돌아오면 업데이트 스타일이 벗겨지고 원래 공지가 그대로 보인다."""
        self.session(False)
        self.flush()
        self.session(True, "📢 토요일 20시 길드 레이드\n· 일요일 상점 점검")
        self.flush()
        view = self.snapshot_view()
        self.assertEqual(view["notice"], "📢 토요일 20시 길드 레이드\n· 일요일 상점 점검")
        self.assertFalse(view["noticeHidden"])
        self.assertFalse(view["updating"])
        self.assertTrue(view["warningHidden"])
        self.assertEqual(view["pendingTimers"], [])

    def test_ready_session_without_notice_hides_banner(self):
        """공지가 비어 있으면 ready 상태에서는 배너를 숨긴다(업데이트 중에만 뜬다)."""
        self.session(True, "")
        self.flush()
        view = self.snapshot_view()
        self.assertTrue(view["noticeHidden"])
        self.assertFalse(view["updating"])

    def test_ready_but_restoring_still_shows_update_notice(self):
        """봇이 붙었어도(ready=true) DB 로그를 다 읽기 전(restoring=true)에는 업데이트 중으로 보여 준다."""
        self.session(True, "상점에서 예약할 때는 닉네임과 취소용 4자리 PIN을 적어 주세요.", restoring=True)
        self.flush()
        view = self.snapshot_view()
        self.assertIn(self.UPDATE_TEXT, view["notice"])
        self.assertNotIn("닉네임과 취소용", view["notice"])
        self.assertTrue(view["updating"])
        self.assertTrue(view["warningHidden"])
        self.assertEqual(view["pendingTimers"], [self.POLL_MS])

    def test_restore_finished_clears_update_notice(self):
        """복원이 끝나(restoring=false) 공지와 상점이 돌아오면 폴링을 멈춘다."""
        self.session(True, "", restoring=True)
        self.flush()
        self.session(True, "원래 공지", restoring=False)
        self.flush()
        view = self.snapshot_view()
        self.assertEqual(view["notice"], "원래 공지")
        self.assertFalse(view["updating"])
        self.assertEqual(view["pendingTimers"], [])

    def test_polling_timer_is_scheduled_once(self):
        """업데이트 중에는 4.5초 폴링 타이머가 하나만 잡힌다 — 여러 번 그려도 중복 예약이 없다."""
        self.session(False)
        self.flush()
        self.flush()
        self.flush()
        view = self.snapshot_view()
        self.assertEqual(view["pendingTimers"], [self.POLL_MS])

    def test_poll_recovers_without_reload(self):
        """폴링 타이머가 돌면 상점 목록·공지를 스스로 다시 불러오고, 타이머는 멈춘다."""
        self.session(False)
        self.flush()
        # 다음 차례에는 준비가 끝난 상태
        self.session(True, "다시 열렸습니다!")
        self.set_response("/guild/api/shops", {"shops": []})
        self.set_response("/guild/api/snapshot", {
            "settings": {"notice": "다시 열렸습니다!", "updated_at": "", "updated_by": ""},
            "today": "2026-12-08", "updated_at": "2026-12-08 00:30",
        })
        self.ctx.eval("__resetFetches()")
        self.ctx.eval("__runPendingTimers()")
        for _ in range(80):
            try:
                self.ctx.execute_pending_job()
            except Exception:
                break
        result = self.run_js(r"""
          JSON.stringify({
            fetches: __fetches,
            notice: nodeById('notice').textContent,
            updating: nodeById('notice').classList.contains('updating'),
            toast: nodeById('toast').textContent,
            pendingTimers: __pendingTimers().map(function (t) { return t.ms; })
          })
        """)
        self.assertIn("/guild/api/session", result["fetches"])
        self.assertIn("/guild/api/shops", result["fetches"])
        self.assertEqual(result["notice"], "다시 열렸습니다!")
        self.assertFalse(result["updating"])
        self.assertIn("업데이트가 끝났습니다", result["toast"])
        self.assertNotIn(self.POLL_MS, result["pendingTimers"])  # 폴링은 멈추고 토스트 타이머만 남는다

    def test_failed_poll_keeps_waiting(self):
        """폴링 요청이 잠깐 실패해도 포기하지 않고 다음 차례를 다시 잡는다."""
        self.ctx.eval(r"""
          __setResponse('/guild/api/session', {ready: false, settings: {notice: ''}, admin: {}});
        """)
        self.flush()
        self.ctx.eval("__resetFetches()")
        # fetch 가 거부되는 상황
        self.ctx.eval(r"""
          var __realFetch = fetch;
          fetch = function (path) { __fetches.push(String(path)); return Promise.reject(new Error('network')); };
        """)
        self.ctx.eval("__runPendingTimers()")
        for _ in range(20):
            try:
                self.ctx.execute_pending_job()
            except Exception:
                break
        view = self.run_js(r"""
          JSON.stringify({
            pendingTimers: __pendingTimers().map(function (t) { return t.ms; }),
            updating: nodeById('notice').classList.contains('updating')
          })
        """)
        self.assertEqual(view["pendingTimers"], [self.POLL_MS])
        self.assertTrue(view["updating"])


if __name__ == "__main__":
    unittest.main()
