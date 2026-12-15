# -*- coding: utf-8 -*-
"""🔔 예약 화면의 '손님 디스코드 골라서 5분 전 알림 받기' UI 검증.

    python -m unittest tests.test_reserve_discord_ui_dom -v

- 예약 폼에 길드원 목록(검색 + 선택) picker 가 붙고, 고른 길드원의 id·이름을 돌려준다
- 목록이 비었을 때 / 검색 결과가 없을 때 안내 문구가 바뀐다
- 선택이 바뀌면 onPick 으로 그 길드원을 알려 준다(닉네임 자동 채우기에 씀)
- 대장장이 예약 화면이 reserver_discord_id · reserver_discord_name 을 서버로 보낸다
- 주인 화면의 예약 줄에 🔔 DM 표시가 붙는다(손님이 디스코드를 골라 둔 예약만)

quickjs 가 없는 환경에서는 건너뛰고, 같은 내용의 소스 검증은 아래 SourceCheck 가 맡는다.
"""
import json
import os
import unittest

from tests import test_owner_block_ui_dom as base

quickjs = base.quickjs

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS_PATH = os.path.join(REPO, "static", "guild.js")

MEMBERS = [
    {"id": "201", "display_name": "[월영] 달빛 / moonlight", "username": "dalbit"},
    {"id": "202", "display_name": "별이", "username": "byeol2"},
]


@unittest.skipUnless(quickjs is not None, "quickjs 가 없어 DOM 검증 테스트를 건너뜁니다.")
class ReserverPickerDomTest(unittest.TestCase):
    def setUp(self):
        self.ctx = base.build_context()
        self.ctx.eval("var MEMBERS = %s;" % json.dumps(MEMBERS, ensure_ascii=False))

    def run_js(self, code):
        return json.loads(self.ctx.eval(code))

    def test_picker_lists_members_and_returns_choice(self):
        data = self.run_js(r"""
          var picked = [];
          var picker = window.__guildUI.discordPicker(null, {
            members: MEMBERS,
            hint: '고르면 예약 5분 전에 알려 드려요.',
            onPick: function (member, id) { picked.push([member ? member.display_name : '', id]); }
          });
          var select = picker.node.querySelector('select');
          var options = select.querySelectorAll('option').map(function (node) { return node.textContent; });
          var hint = picker.node.querySelector('.hint').textContent;
          select.value = '201';
          select.listeners.change[0].call(select);
          JSON.stringify({
            options: options,
            hint: hint,
            value: picker.value(),
            name: picker.name(),
            picked: picked
          })
        """)
        self.assertEqual(data["options"][0], "— 연결 안 함 —")
        self.assertEqual(data["options"][1], "[월영] 달빛 / moonlight (@dalbit)")
        self.assertEqual(len(data["options"]), 3)
        self.assertEqual(data["hint"], "고르면 예약 5분 전에 알려 드려요.")
        self.assertEqual(data["value"], "201")
        self.assertEqual(data["name"], "[월영] 달빛 / moonlight")
        self.assertEqual(data["picked"], [["[월영] 달빛 / moonlight", "201"]])

    def test_empty_choice_means_no_notification(self):
        data = self.run_js(r"""
          var picker = window.__guildUI.discordPicker(null, { members: MEMBERS });
          JSON.stringify({ value: picker.value(), name: picker.name() })
        """)
        self.assertEqual(data["value"], "")
        self.assertEqual(data["name"], "")

    def test_nickname_autofill_stays_within_20_chars(self):
        """'[역할] 이름 / 마크닉' 을 그대로 넣으면 20자 제한에 걸린다 — 짧은 이름을 만든다."""
        data = self.run_js(r"""
          JSON.stringify({
            role_and_mark: window.__guildUI.shortMemberName({ display_name: '[대장장이] 새벽 / saebyoek_', username: 'saebyoek' }),
            plain: window.__guildUI.shortMemberName({ display_name: '별이', username: 'byeol2' }),
            only_mark: window.__guildUI.shortMemberName({ display_name: '[도끼] / 5ungsu', username: 'aru0123122' }),
            long_name: window.__guildUI.shortMemberName({ display_name: '[길드마스터] 가나다라마바사아자차카타파하가나다라마바사아자차카', username: 'x' }).length
          })
        """)
        self.assertEqual(data["role_and_mark"], "새벽")
        self.assertEqual(data["plain"], "별이")
        self.assertEqual(data["only_mark"], "5ungsu")
        self.assertEqual(data["long_name"], 20)

    def test_missing_member_list_explains_itself(self):
        data = self.run_js(r"""
          var picker = window.__guildUI.discordPicker(null, { members: [], hint: '안내' });
          JSON.stringify({ hint: picker.node.querySelector('.hint').textContent })
        """)
        self.assertIn("불러오지 못했습니다", data["hint"])

    def test_owner_reservation_line_marks_dm_link(self):
        data = self.run_js(r"""
          var linked = window.__guildUI.renderReservationLine(
            { id: 7, type: 'craft' },
            { id: 3, start: '16:00', end: '17:00', user_name: '달빛', minutes: 60, status: 'active', reserver_linked: true },
            true
          );
          var plain = window.__guildUI.renderReservationLine(
            { id: 7, type: 'craft' },
            { id: 3, start: '16:00', end: '17:00', user_name: '달빛', minutes: 60, status: 'active' },
            true
          );
          JSON.stringify({
            linked: linked.querySelector('.who').textContent,
            plain: plain.querySelector('.who').textContent
          })
        """)
        self.assertIn("🔔 DM", data["linked"])
        self.assertNotIn("🔔", data["plain"])
        self.assertIn("16:00~17:00 · 달빛", data["plain"])


class SourceCheck(unittest.TestCase):
    """quickjs 가 없어도 확인하는 소스 검증 — 예약 폼이 서버로 손님 디스코드를 보내는지."""

    def setUp(self):
        with open(JS_PATH, encoding="utf-8") as handle:
            self.source = handle.read()

    def test_craft_reserve_form_sends_reserver_discord(self):
        start = self.source.index("function renderCraftSelection")
        end = self.source.index("function renderReservationLine")
        block = self.source[start:end]
        self.assertIn("discordPicker(", block)
        self.assertIn("reserver_discord_id: reserverPicker.value()", block)
        self.assertIn("reserver_discord_name: reserverPicker.name()", block)
        self.assertIn("shortMemberName(member)", block)
        self.assertIn("예약 5분 전", block)


if __name__ == "__main__":
    unittest.main()
