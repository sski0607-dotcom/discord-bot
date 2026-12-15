# -*- coding: utf-8 -*-
"""🪙 골드 팔기 계산기(static/gold-calc.js) 검증 — node 로 GoldCalc 를 불러 실제 값을 확인한다.

    python -m unittest tests.test_gold_calc -v

골드 · 10만당 다이아 · 다이아 세 칸 중 두 칸을 적으면 나머지 한 칸이 계산된다.
node 가 없는 환경에서는 계산 검증을 건너뛰고, 탭·패널이 붙어 있는지만 정적으로 본다.
"""
import json
import os
import shutil
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS_PATH = os.path.join(REPO, "static", "gold-calc.js")
NODE = shutil.which("node")


def run_js(expr):
    script = "var G = require(%s); process.stdout.write(JSON.stringify(%s));" % (json.dumps(JS_PATH), expr)
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True, timeout=20)
    return json.loads(out.stdout)


@unittest.skipUnless(NODE, "node 가 없어 계산 검증을 건너뜁니다")
class GoldCalcMathTest(unittest.TestCase):
    def test_gold_and_rate_give_dia(self):
        # 100만 골드를 10만당 120개 → 1,200 다이아
        self.assertEqual(run_js("G.solve('dia', {gold: 1000000, rate: 120})"), 1200)

    def test_rate_and_dia_give_gold(self):
        # 10만당 130개로 2,000 다이아 → 153.8만 골드
        gold = run_js("G.solve('gold', {rate: 130, dia: 2000})")
        self.assertAlmostEqual(gold, 2000 / 130 * 100000)
        self.assertEqual(run_js("G.round1(G.solve('gold', {rate: 130, dia: 2000}) / 10000)"), 153.8)

    def test_gold_and_dia_give_rate_like_exchange_screen(self):
        # 게임 화면: 300만 4,000 → 133.3 / 140만 2,000 → 142.9 / 230만 3,000 → 130.4
        rows = run_js("[[3000000,4000],[1400000,2000],[2300000,3000]].map(function(r){return G.round1(G.solve('rate',{gold:r[0],dia:r[1]}));})")
        self.assertEqual(rows, [133.3, 142.9, 130.4])

    def test_missing_values_give_nan(self):
        self.assertIsNone(run_js("isNaN(G.solve('dia', {gold: 1000000})) ? null : 1"))

    def test_pick_target_uses_two_latest_inputs(self):
        all_filled = "{gold: true, rate: true, dia: true}"
        self.assertEqual(run_js("G.pickTarget(['gold','rate'], %s)" % all_filled), "dia")
        self.assertEqual(run_js("G.pickTarget(['gold','rate','dia'], %s)" % all_filled), "gold")
        self.assertEqual(run_js("G.pickTarget(['rate','dia','gold'], %s)" % all_filled), "rate")
        self.assertEqual(run_js("G.pickTarget(['gold'], %s)" % all_filled), "")
        self.assertEqual(run_js("G.pickTarget(['gold','rate'], {gold: true, rate: false, dia: false})"), "")

    def test_exchange_rules(self):
        self.assertEqual(run_js("G.feeOf(1000000)"), 50000)
        msgs = run_js("[400000, 1538000, 1500000].map(G.checkGold)")
        self.assertIn("50만", msgs[0])
        self.assertIn("10만 단위", msgs[1])
        self.assertEqual(msgs[2], "")
        self.assertEqual(run_js("G.unitBounds(1538461)"), {"down": 1500000, "up": 1600000})

    def test_gold_text(self):
        self.assertEqual(run_js("[G.goldText(1500000), G.goldText(1575000), G.goldText(85000)]"),
                         ["150만", "157만 5,000", "8만 5,000"])


class GoldCalcWiringTest(unittest.TestCase):
    def test_tab_panel_and_script_are_wired(self):
        with open(os.path.join(REPO, "templates", "guild.html"), encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(REPO, "static", "guild.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn('data-tab="gold"', html)
        self.assertIn('id="panel-gold"', html)
        self.assertIn('/static/gold-calc.js', html)
        self.assertIn("'gold'", js)
        for el in ("gc-gold", "gc-rate", "gc-dia", "gc-note", "gc-clear"):
            self.assertIn('id="%s"' % el, html)


if __name__ == "__main__":
    unittest.main()
