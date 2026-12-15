# -*- coding: utf-8 -*-
"""📅 길드 일정 캘린더 검증.

    python -m unittest tests.test_guild_calendar -v

- 관리진 PIN 으로만 일정을 만들고, 매주 반복이면 같은 요일로 여러 개가 생긴다
- 참가/대기 — 정원이 차면 대기로, 참가자가 빠지면 대기 1번이 자동으로 참가로 올라간다
- 참가 취소는 4자리 PIN 이 맞아야 하고, PIN 해시는 응답에 나가지 않는다
- 대장장이 상점마다 서로 다른 색 번호가 붙고, 열린 시간대가 달력에 모인다
- 디스코드 내전·파티 모집의 자유 문구 시간에서 날짜·시각을 읽는다
- 이벤트 로그를 다시 적용해도(복원) 같은 상태가 된다
"""
import asyncio
import os
import sys
import unittest
from datetime import timedelta

from flask import Flask

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import guild_web as G  # noqa: E402

GID = 999
ADMIN_PIN = "135790"


class FakeMember:
    def __init__(self, discord_id, display_name):
        self.id = discord_id
        self.display_name = display_name
        self.name = display_name
        self.bot = False
        self.roles = []
        self.guild_permissions = None


class FakeGuild:
    def __init__(self):
        self.id = GID
        self.name = "테스트 길드"
        self.members = [FakeMember(201, "달빛"), FakeMember(202, "구름")]


class FakeBot:
    def __init__(self):
        self.guild = FakeGuild()
        self.guilds = [self.guild]

    def get_guild(self, guild_id):
        return self.guild if int(guild_id) == GID else None

    def get_user(self, discord_id):
        return None


class CalendarApiTest(unittest.TestCase):
    def setUp(self):
        G.FORGE_STATE.clear()
        self.addCleanup(G.FORGE_STATE.clear)
        G._PIN_ATTEMPTS.clear()
        self.addCleanup(G._PIN_ATTEMPTS.clear)
        previous_pin = os.environ.get("GUILD_ADMIN_PIN")
        os.environ["GUILD_ADMIN_PIN"] = ADMIN_PIN
        self.addCleanup(self._restore_env, previous_pin)
        self.persisted = []
        self.today = G.today_str()
        self.tomorrow = (G.now_kst() + timedelta(days=1)).strftime("%Y-%m-%d")
        self.recruits = {
            555: {
                "kind": "scrim", "guild_id": GID, "message_id": 555, "host_name": "쨈미",
                "game": "발로란트", "type": "", "time": "내일 오후 9시", "max": 10, "memo": "",
                "participants": [[201, "달빛"]], "standby": [], "closed": False,
                "created_at": self.today + " 12:00",
            },
            556: {
                "kind": "party", "guild_id": GID, "message_id": 556, "host_name": "구름",
                "game": "", "type": "던전", "time": "아무때나", "max": 4, "memo": "",
                "participants": [], "standby": [], "closed": False,
                "created_at": self.today + " 12:00",
            },
        }
        vacations = {GID: {"202": {"start": self.today, "until": self.tomorrow, "reason": "여행"}}}

        async def persist(guild, event):
            self.persisted.append(event)

        self.app = Flask("guild-cal-test")
        self.web = G.init_guild_web(
            self.app, FakeBot(),
            {"GUILD_ID": GID, "persist_forge_event": persist, "RECRUITS": self.recruits,
             "VOICE_EXEMPTIONS": vacations, "is_staff_member": lambda member: False},
            runner=lambda coro: asyncio.run(coro), testing=True,
        )
        self.client = self.app.test_client()
        self.csrf = self.client.get("/guild/api/session").get_json()["csrf"]

    @staticmethod
    def _restore_env(previous_pin):
        if previous_pin is None:
            os.environ.pop("GUILD_ADMIN_PIN", None)
        else:
            os.environ["GUILD_ADMIN_PIN"] = previous_pin

    def post(self, path, payload):
        return self.client.post(path, json=payload, headers={"X-CSRF-Token": self.csrf})

    def create(self, **overrides):
        payload = {
            "action": "cal_create", "pin": ADMIN_PIN, "kind": "event", "title": "연말 보스전",
            "date": self.tomorrow, "start": "20:00", "end": "22:00", "capacity": 2,
            "repeat_weeks": 1, "place": "길드 하우스", "desc": "물약 챙기기",
        }
        payload.update(overrides)
        return self.post("/guild/api/admin", payload)

    def test_create_requires_admin_pin(self):
        response = self.create(pin="0000")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.web._state()["cal_events"], {})

    def test_create_weekly_repeat(self):
        response = self.create(repeat_weeks=3)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        events = sorted(self.web._state()["cal_events"].values(), key=lambda e: e["date"])
        self.assertEqual(len(events), 3)
        week_later = (G.datetime.strptime(self.tomorrow, "%Y-%m-%d") + timedelta(weeks=1)).strftime("%Y-%m-%d")
        self.assertEqual(events[1]["date"], week_later)
        self.assertTrue(all(e["series"] == events[0]["series"] for e in events))
        self.assertIn("calendar", response.get_json())

    def test_past_date_rejected(self):
        yesterday = (G.now_kst() - timedelta(days=1)).strftime("%Y-%m-%d")
        self.assertEqual(self.create(date=yesterday).status_code, 409)

    def test_join_wait_and_promotion(self):
        self.create()
        event_id = next(iter(self.web._state()["cal_events"]))
        for name, pin in (("달빛", "1111"), ("구름", "2222"), ("별님", "3333")):
            response = self.post("/guild/api/calendar/join", {"id": event_id, "user_name": name, "pin": pin})
            self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
            self.assertNotIn("pin_hash", response.get_json()["event"])
        dup = self.post("/guild/api/calendar/join", {"id": event_id, "user_name": " 달빛 ", "pin": "9999"})
        self.assertEqual(dup.status_code, 409)

        row = G.cal_event_payload(self.web._state()["cal_events"][event_id])
        self.assertEqual(row["joined"], ["달빛", "구름"])
        self.assertEqual(row["waiting"], ["별님"])
        self.assertTrue(row["full"])

        wrong = self.post("/guild/api/calendar/leave", {"id": event_id, "user_name": "달빛", "pin": "0000"})
        self.assertEqual(wrong.status_code, 403)
        ok = self.post("/guild/api/calendar/leave", {"id": event_id, "user_name": "달빛", "pin": "1111"})
        self.assertEqual(ok.status_code, 200, ok.get_data(as_text=True))
        row = G.cal_event_payload(self.web._state()["cal_events"][event_id])
        self.assertEqual(row["joined"], ["구름", "별님"])  # 대기 1번이 참가로 올라옴
        self.assertEqual(row["waiting"], [])

    def test_leave_pin_rate_limited(self):
        self.create()
        event_id = next(iter(self.web._state()["cal_events"]))
        self.post("/guild/api/calendar/join", {"id": event_id, "user_name": "달빛", "pin": "1111"})
        for _ in range(G._PIN_MAX_FAILURES):
            self.post("/guild/api/calendar/leave", {"id": event_id, "user_name": "달빛", "pin": "0000"})
        blocked = self.post("/guild/api/calendar/leave", {"id": event_id, "user_name": "달빛", "pin": "1111"})
        self.assertEqual(blocked.status_code, 429)

    def test_delete_series_from_here(self):
        self.create(repeat_weeks=3)
        events = sorted(self.web._state()["cal_events"].values(), key=lambda e: e["date"])
        response = self.post("/guild/api/admin", {
            "action": "cal_delete", "pin": ADMIN_PIN, "id": events[1]["id"], "series": True,
        })
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(list(self.web._state()["cal_events"]), [events[0]["id"]])

    def test_calendar_payload_has_forge_colors_vacations_and_recruits(self):
        state = self.web._state()
        for sid, name in ((1, "쨈스대장간"), (2, "달빛공방"), (3, "빵집")):
            G.apply_event(state, {
                "v": 2, "action": "shop_create", "id": sid, "name": name, "owner": name,
                "type": "goods" if sid == 3 else "craft", "pin_hash": G.hash_pin("4321"),
                "created_at": self.today + " 10:00",
            })
        G.apply_event(state, {"v": 2, "action": "slot_open", "id": 1, "shop_id": 1, "date": self.tomorrow,
                              "start": "18:00", "end": "22:00", "comment": ""})
        G.apply_event(state, {"v": 2, "action": "slot_open", "id": 2, "shop_id": 2, "date": self.tomorrow,
                              "start": "20:00", "end": "24:00", "comment": ""})
        self.create()

        body = self.client.get("/guild/api/calendar?month=" + self.tomorrow[:7]).get_json()
        self.assertTrue(body["discord"])
        shops = {row["id"]: row["color"] for row in body["forge_shops"]}
        self.assertEqual(set(shops), {1, 2})  # 물품 상점은 빠진다
        self.assertNotEqual(shops[1], shops[2])
        forge = {row["shop_id"]: row for row in body["forge"]}
        self.assertEqual(forge[1]["color"], shops[1])
        self.assertEqual(forge[2]["total_minutes"], 240)
        self.assertEqual([v["name"] for v in body["vacations"]], ["구름"])
        kinds = {(row["source"], row["kind"]) for row in body["events"]}
        self.assertIn(("site", "event"), kinds)
        self.assertIn(("discord", "scrim"), kinds)
        recruit = next(row for row in body["events"] if row["source"] == "discord")
        self.assertEqual((recruit["date"], recruit["start"]), (self.tomorrow, "21:00"))
        self.assertEqual([row["title"] for row in body["undated_recruits"]], ["던전"])
        self.assertNotIn("pin_hash", str(body))

    def test_bad_month(self):
        self.assertEqual(self.client.get("/guild/api/calendar?month=2026-13").status_code, 400)

    def test_replay_rebuilds_same_state(self):
        self.create(repeat_weeks=2)
        event_id = min(self.web._state()["cal_events"])
        self.post("/guild/api/calendar/join", {"id": event_id, "user_name": "달빛", "pin": "1111"})
        before = {k: G.cal_event_payload(v) for k, v in self.web._state()["cal_events"].items()}
        G.rebuild_forge_state(GID, list(self.persisted))
        after = {k: G.cal_event_payload(v) for k, v in G.FORGE_STATE[GID]["cal_events"].items()}
        self.assertEqual(before, after)

    def rule(self, **overrides):
        payload = {
            "action": "cal_rule_create", "pin": ADMIN_PIN, "kind": "party", "title": "카사카 토벌",
            "date": self.today, "weekdays": [0, 2, 4], "starts": ["15:00", "21:00"], "weeks": 0,
        }
        payload.update(overrides)
        return self.post("/guild/api/admin", payload)

    def month_events(self, month=None):
        month = month or self.today[:7]
        return self.client.get("/guild/api/calendar?month=" + month).get_json()["events"]

    def test_weekday_rule_expands_every_week_without_end(self):
        response = self.rule()
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        rule = next(iter(self.web._state()["cal_rules"].values()))
        self.assertEqual(rule["until"], "")
        # 석 달 뒤에도 월·수·금 15:00 · 21:00 으로 계속 나온다
        later = (G.now_kst() + timedelta(days=95)).strftime("%Y-%m")
        rows = [r for r in self.month_events(later) if r.get("rule_id")]
        self.assertTrue(rows)
        for row in rows:
            weekday = G.datetime.strptime(row["date"], "%Y-%m-%d").weekday()
            self.assertIn(weekday, (0, 2, 4))
            self.assertIn(row["start"], ("15:00", "21:00"))
        per_day = {}
        for row in rows:
            per_day.setdefault(row["date"], []).append(row["start"])
        self.assertTrue(all(sorted(v) == ["15:00", "21:00"] for v in per_day.values()))
        self.assertIn("월·수·금", rows[0]["repeat_label"])

    def test_rule_needs_weekday_and_admin(self):
        self.assertEqual(self.rule(weekdays=[]).status_code, 400)
        self.assertEqual(self.rule(pin="0000").status_code, 403)

    def test_rule_weeks_limit_until(self):
        self.rule(weeks=4)
        rule = next(iter(self.web._state()["cal_rules"].values()))
        expected = (G.datetime.strptime(self.today, "%Y-%m-%d") + timedelta(weeks=4, days=-1)).strftime("%Y-%m-%d")
        self.assertEqual(rule["until"], expected)

    def _next_occurrence(self):
        horizon = (G.now_kst() + timedelta(days=10)).strftime("%Y-%m-%d")
        rule = next(iter(self.web._state()["cal_rules"].values()))
        rows = G.cal_rule_occurrences(rule, self.tomorrow, horizon)
        return rows[0]

    def test_join_leave_skip_and_delete_rule(self):
        self.rule(capacity=1)
        occ = self._next_occurrence()
        first = self.post("/guild/api/calendar/join", {"id": occ["id"], "user_name": "달빛", "pin": "1111"})
        self.assertEqual(first.status_code, 200, first.get_data(as_text=True))
        second = self.post("/guild/api/calendar/join", {"id": occ["id"], "user_name": "구름", "pin": "2222"})
        self.assertTrue(second.get_json()["event"]["wait"])
        rows = {r["id"]: r for r in self.month_events(occ["date"][:7])}
        self.assertEqual(rows[occ["id"]]["joined"], ["달빛"])
        self.assertEqual(rows[occ["id"]]["waiting"], ["구름"])

        wrong = self.post("/guild/api/calendar/leave", {"id": occ["id"], "user_name": "달빛", "pin": "9999"})
        self.assertEqual(wrong.status_code, 403)
        ok = self.post("/guild/api/calendar/leave", {"id": occ["id"], "user_name": "달빛", "pin": "1111"})
        self.assertEqual(ok.status_code, 200, ok.get_data(as_text=True))
        rows = {r["id"]: r for r in self.month_events(occ["date"][:7])}
        self.assertEqual(rows[occ["id"]]["joined"], ["구름"])

        skip = self.post("/guild/api/admin", {"action": "cal_rule_delete", "pin": ADMIN_PIN, "id": occ["id"], "scope": "one"})
        self.assertEqual(skip.status_code, 200, skip.get_data(as_text=True))
        self.assertNotIn(occ["id"], {r["id"] for r in self.month_events(occ["date"][:7])})
        bad = self.post("/guild/api/calendar/join", {"id": occ["id"], "user_name": "별님", "pin": "3333"})
        self.assertEqual(bad.status_code, 404)

        # 재시작 복원 — 같은 상태
        before = G.cal_rule_list_payload(self.web._state())
        G.rebuild_forge_state(GID, list(self.persisted))
        self.assertEqual(G.cal_rule_list_payload(G.FORGE_STATE[GID]), before)
        self.assertIn(occ["id"], G.FORGE_STATE[GID]["cal_rules"][before[0]["id"]]["skips"])

        gone = self.post("/guild/api/admin", {"action": "cal_rule_delete", "pin": ADMIN_PIN, "id": occ["id"], "scope": "all"})
        self.assertEqual(gone.status_code, 200)
        self.assertEqual(self.web._state()["cal_rules"], {})

    def test_wrong_weekday_occurrence_rejected(self):
        self.rule(weekdays=[1], starts=["21:00"])
        rule = next(iter(self.web._state()["cal_rules"].values()))
        day = G.now_kst().date() + timedelta(days=1)
        while day.weekday() == 1:
            day += timedelta(days=1)
        bad_id = G.cal_occ_id(rule["id"], day.strftime("%Y-%m-%d"), "21:00")
        response = self.post("/guild/api/calendar/join", {"id": bad_id, "user_name": "달빛", "pin": "1111"})
        self.assertEqual(response.status_code, 404)

    def test_party_leaders_open_parties(self):
        self.rule(title="각인전", weekdays=[1, 3, 5], starts=["21:00"], party_size=4)
        occ = self._next_occurrence()
        oid = occ["id"]

        def join(name, party):
            return self.post("/guild/api/calendar/join", {"id": oid, "user_name": name, "pin": "1111", "party": party})

        opened = join("쨈미", "new")
        self.assertEqual(opened.status_code, 200, opened.get_data(as_text=True))
        self.assertEqual((opened.get_json()["event"]["party"], opened.get_json()["event"]["leader"]), (1, True))
        for name in ("달빛", "구름", "하늘"):
            self.assertEqual(join(name, 1).status_code, 200)
        full = join("별님", 1)
        self.assertEqual(full.status_code, 409)
        self.assertEqual(join("별님", 7).status_code, 404)
        second = join("별님", "new")
        self.assertEqual(second.get_json()["event"]["party"], 2)

        rows = {r["id"]: r for r in self.month_events(occ["date"][:7])}
        parties = rows[oid]["parties"]
        self.assertEqual([p["no"] for p in parties], [1, 2])
        self.assertEqual(parties[0]["leader"], "쨈미")
        self.assertTrue(parties[0]["full"])
        self.assertEqual(parties[1]["members"], ["별님"])
        self.assertEqual(rows[oid]["waiting"], [])

        # 파티장이 빠지면 다음 사람이 파티장, 빈자리는 다시 들어갈 수 있다
        self.post("/guild/api/calendar/leave", {"id": oid, "user_name": "쨈미", "pin": "1111"})
        rows = {r["id"]: r for r in self.month_events(occ["date"][:7])}
        first = rows[oid]["parties"][0]
        self.assertEqual(first["leader"], "달빛")
        self.assertFalse(first["full"])
        self.assertEqual(join("코코", 1).status_code, 200)

        # 복원해도 파티·파티장이 같다
        before = rows = {r["id"]: r for r in self.month_events(occ["date"][:7])}[oid]["parties"]
        G.rebuild_forge_state(GID, list(self.persisted))
        rule = next(iter(G.FORGE_STATE[GID]["cal_rules"].values()))
        people = rule["people"][oid]
        self.assertEqual(G.cal_parties_payload(people, 4), before)

    def test_party_size_validation(self):
        self.assertEqual(self.rule(party_size=1).status_code, 400)
        self.assertEqual(self.create(party_size=60).status_code, 400)


class RecruitParseTest(unittest.TestCase):
    def test_parse_variants(self):
        base = "2026-12-15 12:00"
        cases = {
            "21:00": ("2026-12-15", "21:00"),
            "오후 9시": ("2026-12-15", "21:00"),
            "내일 22시 30분": ("2026-12-16", "22:30"),
            "12/20 20시": ("2026-12-20", "20:00"),
            "12월 24일 밤 9시": ("2026-12-24", "21:00"),
            "1/3 21:00": ("2027-01-03", "21:00"),
            "아무때나": ("", ""),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(G.parse_recruit_when(text, base), expected)


if __name__ == "__main__":
    unittest.main()
