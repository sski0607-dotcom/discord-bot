# -*- coding: utf-8 -*-
"""🪙 골드 팔기 계산기(static/gold-calc.js) 계산 검증 — node 로 GoldCalc 를 불러 실제 값을 확인한다.

    python -m unittest tests.test_gold_calc -v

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
    def test_per_unit_matches_exchange_screen(self):
        # 게임 화면: 300만 4,000 → 133.3 / 140만 2,000 → 142.9 / 230만 3,000 → 130.4
        rows = run_js("[[3000000,4000],[1400000,2000],[2300000,3000]].map(function(r){return G.fmt1(G.sale(r[0],r[1]).perUnit);})")
        self.assertEqual(rows, ["133.3", "142.9", "130.4"])

    def test_fee_and_cost(self):
        s = run_js("G.sale(3000000, 4000)")
        self.assertEqual(s["fee"], 150000)
        self.assertEqual(s["cost"], 3150000)
        self.assertAlmostEqual(s["perUnitWithFee"], 4000 / 31.5)

    def test_check_gold_rules(self):
        msgs = run_js("[400000, 550000, 500000, 0].map(G.checkGold)")
        self.assertIn("50만", msgs[0])
        self.assertIn("10만 단위", msgs[1])
        self.assertEqual(msgs[2], "")
        self.assertTrue(msgs[3])

    def test_price_for_rate(self):
        self.assertEqual(run_js("G.priceForRate(3000000, 133.3)"), 3999)
        self.assertEqual(run_js("G.priceForRate(1500000, 133.4)"), 2001)
        # 수수료 포함: 300만 + 15만 = 31.5 칸 × 130 = 4095
        self.assertEqual(run_js("G.priceForNetRate(3000000, 130)"), 4095)

    def test_max_listable_includes_fee(self):
        # 1,864,496 골드 → 170만 + 수수료 8만5천 = 178만5천
        self.assertEqual(run_js("G.maxListable(1864496)"), 1700000)
        self.assertEqual(run_js("G.maxListable(525000)"), 500000)
        self.assertEqual(run_js("G.maxListable(524999)"), 0)

    def test_gold_text(self):
        self.assertEqual(run_js("[G.goldText(1500000), G.goldText(1575000), G.goldText(85000)]"),
                         ["150만", "157만 5,000", "8만 5,000"])

    def test_to_int_accepts_commas(self):
        self.assertEqual(run_js("G.toInt('1,864,496')"), 1864496)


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
        for el in ("gc-gold", "gc-price", "gc-my", "gc-rate", "gc-per", "gc-fee", "gc-cost", "gc-table-body", "gc-max-use"):
            self.assertIn('id="%s"' % el, html)


if __name__ == "__main__":
    unittest.main()
