# -*- coding: utf-8 -*-
"""🏪 예약 API 검증 — 손님이 고른 디스코드 계정이 예약 기록에 그대로 남는가.

    python -m unittest tests.test_guild_reserve_reserver_api -v

- `POST /guild/api/reserve` 에 `reserver_discord_id` 를 함께 보내면 길드원 이름부로 확인해
  예약(reserve) 이벤트에 `reserver_discord_id` · `reserver_discord_name` 이 남는다
- 서버에 없는 디스코드 계정이 와도 **예약은 그대로 성공**한다(알림 연결만 빠진다)
- 연결하지 않은 예전 방식(닉네임만) 예약은 기록 모양이 전과 같다
"""
import asyncio
import copy
import os
import sys
import unittest
from datetime import timedelta

from flask import Flask

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import guild_web as G  # noqa: E402

GID = 999


class FakeMember:
    def __init__(self, discord_id, display_name, username=""):
        self.id = discord_id
        self.display_name = display_name
        self.name = username or display_name
        self.bot = False


class FakeGuild:
    def __init__(self):
        self.id = GID
        self.name = "테스트 길드"
        self.members = [FakeMember(201, "[월영] 달빛 / moonlight", "dalbit")]


class FakeBot:
    def __init__(self):
        self.guilds = []
        self.guild = FakeGuild()
        self.guilds = [self.guild]

    def get_guild(self, guild_id):
        return self.guild if int(guild_id) == GID else None

    def get_user(self, discord_id):
        return None


class ReserveApiTest(unittest.TestCase):
    def setUp(self):
        G.FORGE_STATE.clear()
        self.addCleanup(G.FORGE_STATE.clear)
        self.persisted = []

        async def persist(guild, event):
            self.persisted.append(event)

        self.app = Flask("guild-test")
        self.web = G.init_guild_web(
            self.app, FakeBot(), {"GUILD_ID": GID, "persist_forge_event": persist},
            runner=self._run, testing=True,
        )
        self.assertIsNotNone(self.web)
        self.client = self.app.test_client()
        session = self.client.get("/guild/api/session").get_json()
        self.csrf = session["csrf"]

        tomorrow = (G.now_kst() + timedelta(days=1)).strftime("%Y-%m-%d")
        state = self.web._state()
        G.apply_event(state, {
            "v": 2, "action": "shop_create", "id": 7, "name": "쨈스대장간", "owner": "쨈미",
            "type": "craft", "pin_hash": G.hash_pin("4321"), "owner_discord_id": "",
            "owner_discord_name": "", "created_at": "2026-12-15 20:00",
        })
        G.apply_event(state, {
            "v": 2, "action": "slot_open", "id": 1, "shop_id": 7, "date": tomorrow,
            "start": "16:00", "end": "18:00", "comment": "", "created_at": "2026-12-15 20:00",
        })
        self.tomorrow = tomorrow

    @staticmethod
    def _run(coro):
        return asyncio.run(coro)

    def reserve(self, **overrides):
        payload = {
            "shop_id": 7, "slot_id": 1, "start": "16:00", "end": "17:00",
            "user_name": "달빛", "memo": "", "cancel_pin": "1234",
        }
        payload.update(overrides)
        return self.client.post(
            "/guild/api/reserve", json=payload, headers={"X-CSRF-Token": self.csrf}
        )

    def test_reserve_stores_selected_member(self):
        response = self.reserve(reserver_discord_id="201", reserver_discord_name="달빛")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        stored = [event for event in self.persisted if event.get("action") == "reserve"]
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["reserver_discord_id"], "201")
        # 서버가 길드원 이름부에서 확인한 표시 이름으로 저장한다.
        self.assertEqual(stored[0]["reserver_discord_name"], "[월영] 달빛 / moonlight")

        reservation = next(iter(self.web._state()["reservations"].values()))
        self.assertEqual(reservation["reserver_discord_id"], "201")

    def test_unknown_member_does_not_break_reservation(self):
        response = self.reserve(reserver_discord_id="999999", reserver_discord_name="없는사람")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        stored = [event for event in self.persisted if event.get("action") == "reserve"]
        self.assertEqual(stored[0].get("reserver_discord_id", ""), "")
        self.assertTrue(response.get_json().get("ok"))

    def test_plain_nickname_reservation_keeps_old_shape(self):
        response = self.reserve()
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        stored = [event for event in self.persisted if event.get("action") == "reserve"]
        self.assertNotIn("reserver_discord_id", stored[0])

    def test_owner_view_marks_linked_reservation(self):
        self.reserve(reserver_discord_id="201", reserver_discord_name="달빛")
        owner_view = G.shop_detail_payload(copy.deepcopy(self.web._state()), 7, owner=True)
        guest_view = G.shop_detail_payload(copy.deepcopy(self.web._state()), 7, owner=False)
        self.assertTrue(owner_view["reservations"][0]["reserver_linked"])
        self.assertFalse(guest_view["reservations"][0]["reserver_linked"])


if __name__ == "__main__":
    unittest.main()
