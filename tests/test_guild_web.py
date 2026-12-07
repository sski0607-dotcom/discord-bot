# -*- coding: utf-8 -*-
"""길드 웹사이트(/guild) 검증 테스트 — Discord 연결 없이 오프라인으로 실행.

    python -m unittest tests.test_guild_web -v

- 비로그인 / 일반 길드원 / 대장장이 / 관리진 권한 분리
- 1시간·2시간 예약, 겹침 차단, 취소·완료·마감
- 휴가·장부 조회, 관리진 설정 저장
- DB 로그(FORGE_LOG) 직렬화 → fetch_database_from_channel 복원 왕복
- 기존 '/' 헬스체크·/miniapp/api/* 라우트 보존
"""
import asyncio
import copy
import json
import os
import sys
import threading
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

# bot.py/guild_web.py 임포트 전에 필요한 환경변수를 채운다 (실제 시크릿 아님).
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")
os.environ.setdefault("MINIAPP_API_TOKEN", "test-token-0123456789abcdef0123456789")
os.environ.setdefault("GUILD_ID", "42")
os.environ["DISCORD_CLIENT_ID"] = "test-client-id"
os.environ["DISCORD_CLIENT_SECRET"] = "test-client-secret"
os.environ["DISCORD_REDIRECT_URI"] = "https://jemini-bot-2.onrender.com/admin/callback"
os.environ["WEB_SESSION_SECRET"] = "test-session-secret-0123456789abcdefghijklmn"

from flask import Flask  # noqa: E402

import bot as B  # noqa: E402
import guild_web as GW  # noqa: E402

CHANNEL_ID = B.WARN_LOG_CHANNEL_ID  # 1569705414839242884
BOT_USER_ID = 999


# ---------------------------------------------------------------- 대역 객체
class FakePerms:
    def __init__(self, administrator=False, manage_guild=False, moderate_members=False, kick_members=False):
        self.administrator = administrator
        self.manage_guild = manage_guild
        self.moderate_members = moderate_members
        self.kick_members = kick_members


class FakeRole:
    def __init__(self, name):
        self.name = name


class FakeMember:
    def __init__(self, uid, name, roles=(), perms=None, bot=False):
        self.id = uid
        self.name = name
        self.display_name = name
        self.global_name = name
        self.bot = bot
        self.roles = [FakeRole(role) for role in roles]
        self.guild_permissions = perms or FakePerms()
        self.voice = None


class FakeEmbed:
    def __init__(self, title="", color=None, timestamp=None):
        self.title = title
        self.color = color
        self.timestamp = timestamp
        self.footer = SimpleNamespace(text="")
        self.fields = []

    def set_footer(self, text=""):
        self.footer = SimpleNamespace(text=text)


class FakeChannel:
    def __init__(self, cid=CHANNEL_ID):
        self.id = cid
        self.sent = []

    async def send(self, content=None, embed=None, **kwargs):
        self.sent.append({"content": content, "embed": embed})
        return SimpleNamespace(id=len(self.sent))

    def history(self, limit=5000, oldest_first=False):
        messages = [
            SimpleNamespace(
                author=SimpleNamespace(id=BOT_USER_ID),
                embeds=[item["embed"]],
                created_at=datetime(2026, 12, 7, 9, 0, tzinfo=GW.KST) + timedelta(seconds=index),
            )
            for index, item in enumerate(self.sent)
            if item.get("embed") is not None
        ]

        async def gen():
            for message in reversed(messages):
                yield message

        return gen()


class FakeGuild:
    def __init__(self, gid=42, members=(), channel=None):
        self.id = gid
        self.name = "라스트 트래블러 : 월영 · 영월"
        self.members = list(members)
        self.roles = []
        self._channel = channel

    def get_channel(self, cid):
        return self._channel

    def get_member(self, uid):
        for member in self.members:
            if member.id == uid:
                return member
        return None

    async def fetch_member(self, uid):
        return self.get_member(uid)


class FakeBot:
    def __init__(self, guild):
        self._guild = guild
        self.guilds = [guild]
        self.user = SimpleNamespace(id=BOT_USER_ID)
        self.loop = None

    def get_guild(self, gid):
        return self._guild if int(gid) == int(self._guild.id) else None

    def is_ready(self):
        return True

    async def fetch_channel(self, cid):
        return self._guild.get_channel(cid)


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def make_app():
    return Flask(
        "guild-web-test",
        template_folder=os.path.join(REPO, "templates"),
        static_folder=os.path.join(REPO, "static"),
    )


def embed_footer(embed):
    return str(getattr(embed.footer, "text", "") or "")


def forge_events(channel):
    events = []
    for item in channel.sent:
        footer = embed_footer(item.get("embed"))
        if footer.startswith("FORGE_LOG:"):
            events.append(json.loads(footer[len("FORGE_LOG:"):]))
    return events


# ---------------------------------------------------------------- 공통 베이스
class WebTestCase(unittest.TestCase):
    def setUp(self):
        GW.FORGE_STATE.clear()
        self.channel = FakeChannel()
        self.admin = FakeMember(100, "슬기", roles=[], perms=FakePerms(administrator=True))
        self.blacksmith = FakeMember(101, "루나", roles=["대장장이"])
        self.member = FakeMember(102, "겨울달", roles=["길드원"])
        self.other = FakeMember(103, "하늘별", roles=["길드원"])
        self.artisan = FakeMember(104, "장인달", roles=["장인"])
        self.outsider = FakeMember(999, "외부인", roles=[])
        self.members = [self.admin, self.blacksmith, self.member, self.other, self.artisan]
        self.guild = FakeGuild(members=self.members, channel=self.channel)
        self.fake_bot = FakeBot(self.guild)
        self.b = {
            "GUILD_ID": 42,
            "WARN_LOG_CHANNEL_ID": CHANNEL_ID,
            "VOICE_EXEMPTIONS": {},
            "LEDGER_RECORDS": {},
            "log_ledger_action": self.log_ledger_action,
        }
        self.app = make_app()
        self.web = GW.init_guild_web(
            self.app, self.fake_bot, self.b, runner=lambda coro: asyncio.run(coro), testing=True
        )
        self.assertIsNotNone(self.web)
        self.client = self.app.test_client()

    # helpers -------------------------------------------------------------
    async def log_ledger_action(self, guild, action, data):
        """bot.py 의 log_ledger_action 대역: DB 채널 임베드 기록 + LEDGER_RECORDS 갱신."""
        payload = {"action": action, **data}
        embed = FakeEmbed(title="📒 [대여 장부 DB 로그] " + str(action).upper())
        embed.set_footer("LEDGER_LOG:" + json.dumps(payload, ensure_ascii=False))
        await self.channel.send(embed=embed)
        if action == "done":
            record = (self.b.get("LEDGER_RECORDS") or {}).get(guild.id, {}).get(int(data["id"]))
            if record is not None:
                record["status"] = "done"
                record["done_date"] = data.get("date", "")

    def tomorrow(self, days=1):
        return (datetime.now(GW.KST).date() + timedelta(days=days)).strftime("%Y-%m-%d")

    def login_session(self, uid, csrf="csrf-test-token"):
        with self.client.session_transaction() as sess:
            sess["uid"] = uid
            sess["display"] = "테스터"
            sess["csrf"] = csrf
            sess.permanent = True
        return csrf

    def post(self, action, payload=None, uid=102, csrf="csrf-test-token", with_csrf=True, login=True):
        if login:
            self.login_session(uid, csrf)
        headers = {"X-CSRF-Token": csrf} if with_csrf else {}
        return self.client.post("/guild/api/action", json={"action": action, **(payload or {})}, headers=headers)

    def open_slot(self, uid=101, date=None, start="18:00", end="22:00", comment="강화 위주"):
        return self.post("slot_open", {
            "date": date or self.tomorrow(),
            "start": start,
            "end": end,
            "comment": comment,
        }, uid=uid)

    def state(self):
        return GW.get_state(42)

    def ok_json(self, response, status=200):
        self.assertEqual(response.status_code, status, response.get_data(as_text=True))
        return response.get_json()


# ---------------------------------------------------------------- 1. 기존 서버 보존
class TestExistingServerUntouched(unittest.TestCase):
    def test_health_endpoint(self):
        response = B.app.test_client().get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_data(as_text=True), "Bot is alive!")

    def test_miniapp_endpoints_still_require_token(self):
        client = B.app.test_client()
        self.assertEqual(client.get("/miniapp/api/snapshot").status_code, 401)
        self.assertEqual(
            client.post("/miniapp/api/action", json={"action": "notice"}).status_code, 401
        )

    def test_guild_routes_mounted_on_bot_app(self):
        client = B.app.test_client()
        self.assertEqual(client.get("/guild").status_code, 200)
        self.assertEqual(client.get("/guild/api/session").status_code, 200)
        css = client.get("/static/guild.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("text/css", css.headers.get("Content-Type", ""))
        self.assertEqual(client.get("/static/guild.js").status_code, 200)
        css.close()


# ---------------------------------------------------------------- 2. 로그인/권한
class TestAuthAndPermissions(WebTestCase):
    def test_page_and_session_available_anonymously(self):
        response = self.client.get("/guild")
        self.assertEqual(response.status_code, 200)
        self.assertIn("黑夜", response.get_data(as_text=True))
        data = self.ok_json(self.client.get("/guild/api/session"))
        self.assertFalse(data["logged_in"])
        self.assertFalse(data["public_view"])

    def test_anonymous_cannot_read_data(self):
        self.assertEqual(self.client.get("/guild/api/snapshot").status_code, 401)
        self.assertEqual(self.client.get("/guild/api/forge").status_code, 401)
        data = self.client.get("/guild/api/snapshot").get_json()
        self.assertTrue(data["login_required"])

    def test_anonymous_cannot_act(self):
        response = self.client.post("/guild/api/action", json={"action": "reserve"})
        self.assertEqual(response.status_code, 401)

    def test_logged_in_member_reads_data(self):
        self.login_session(102)
        session = self.ok_json(self.client.get("/guild/api/session"))
        self.assertTrue(session["logged_in"])
        self.assertEqual(session["user"]["role"], "member")
        self.ok_json(self.client.get("/guild/api/forge"))
        self.ok_json(self.client.get("/guild/api/snapshot"))

    def test_role_detection(self):
        self.login_session(100)
        self.assertEqual(self.ok_json(self.client.get("/guild/api/session"))["user"]["role"], "admin")
        self.login_session(101)
        self.assertEqual(self.ok_json(self.client.get("/guild/api/session"))["user"]["role"], "blacksmith")
        self.login_session(102)
        self.assertEqual(self.ok_json(self.client.get("/guild/api/session"))["user"]["role"], "member")

    def test_member_cannot_open_slot_or_change_settings(self):
        response = self.open_slot(uid=102)
        self.assertEqual(response.status_code, 403)
        response = self.post("settings_update", {
            "blacksmith_role": "대장장이", "public_view": True, "max_hours": 2, "notice": "",
        }, uid=102)
        self.assertEqual(response.status_code, 403)

    def test_csrf_required_for_actions(self):
        response = self.post("slot_open", {
            "date": self.tomorrow(), "start": "18:00", "end": "20:00",
        }, uid=101, with_csrf=False)
        self.assertEqual(response.status_code, 403)
        self.assertIn("CSRF", response.get_json()["error"])

    def test_non_member_session_is_rejected(self):
        self.login_session(999)
        self.assertEqual(self.client.get("/guild/api/forge").status_code, 401)

    def test_unknown_action_rejected(self):
        self.login_session(102)
        response = self.client.post(
            "/guild/api/action", json={"action": "drop_database"},
            headers={"X-CSRF-Token": "csrf-test-token"},
        )
        self.assertEqual(response.status_code, 400)


# ---------------------------------------------------------------- 3. 슬롯/예약
class TestForgeSlotsAndReservations(WebTestCase):
    def test_blacksmith_opens_slot_and_logs(self):
        data = self.ok_json(self.open_slot())
        self.assertTrue(data["ok"])
        slots = self.state()["slots"]
        self.assertEqual(len(slots), 1)
        slot = list(slots.values())[0]
        self.assertEqual(slot["blacksmith_name"], "루나")
        self.assertEqual(slot["date"], self.tomorrow())
        self.assertEqual((slot["start"], slot["end"]), ("18:00", "22:00"))
        events = forge_events(self.channel)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["action"], "slot_open")
        self.assertEqual(events[0]["id"], slot["id"])

    def test_slot_validation(self):
        tomorrow = self.tomorrow()
        cases = [
            ({"date": tomorrow, "start": "20:00", "end": "19:00"}, 400, "종료 시간"),
            ({"date": tomorrow, "start": "18:30", "end": "20:00"}, 400, "정각"),
            ({"date": "2020-01-01", "start": "18:00", "end": "20:00"}, 400, "지난 날짜"),
            ({"date": tomorrow, "start": "08:00", "end": "21:00"}, 400, "최대"),
            ({"date": "2026-13-01", "start": "18:00", "end": "20:00"}, 400, "YYYY-MM-DD"),
        ]
        for payload, status, needle in cases:
            response = self.post("slot_open", payload, uid=101)
            self.assertEqual(response.status_code, status, payload)
            self.assertIn(needle, response.get_json()["error"], payload)

    def test_slot_overlap_same_blacksmith_rejected(self):
        self.ok_json(self.open_slot(start="18:00", end="22:00"))
        response = self.post("slot_open", {
            "date": self.tomorrow(), "start": "21:00", "end": "23:00",
        }, uid=101)
        self.assertEqual(response.status_code, 409)

    def test_two_blacksmiths_can_open_same_time(self):
        self.ok_json(self.open_slot(uid=101))
        self.ok_json(self.post("slot_open", {
            "date": self.tomorrow(), "start": "18:00", "end": "22:00",
        }, uid=100))  # 관리진도 대장장이 역할로 슬롯을 열 수 있다
        self.assertEqual(len(self.state()["slots"]), 2)

    def test_member_reserves_1_and_2_hours(self):
        self.ok_json(self.open_slot())
        slot_id = list(self.state()["slots"])[0]
        data = self.ok_json(self.post("reserve", {
            "slot_id": slot_id, "start": "18:00", "hours": 1, "memo": "3강 무기",
        }, uid=102))
        self.assertTrue(data["ok"])
        self.assertEqual(data["event"]["hours"], 1)
        self.ok_json(self.post("reserve", {
            "slot_id": slot_id, "start": "20:00", "hours": 2,
        }, uid=103))
        reservations = self.state()["reservations"]
        self.assertEqual(len(reservations), 2)

    def test_reservation_conflict_rejected(self):
        self.ok_json(self.open_slot())
        slot_id = list(self.state()["slots"])[0]
        self.ok_json(self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 1}, uid=102))
        response = self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 1}, uid=103)
        self.assertEqual(response.status_code, 409)
        # 2시간 예약이 기존 1시간 예약과 겹치면 거부
        response = self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 2}, uid=103)
        self.assertEqual(response.status_code, 409)
        self.assertIn("겹", response.get_json()["error"])

    def test_reservation_outside_slot_or_bad_hours(self):
        self.ok_json(self.open_slot())
        slot_id = list(self.state()["slots"])[0]
        self.assertEqual(self.post("reserve", {"slot_id": slot_id, "start": "21:00", "hours": 2}, uid=102).status_code, 400)
        self.assertEqual(self.post("reserve", {"slot_id": slot_id, "start": "17:00", "hours": 1}, uid=102).status_code, 400)
        self.assertEqual(self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 3}, uid=102).status_code, 400)
        self.assertEqual(self.post("reserve", {"slot_id": 999, "start": "18:00", "hours": 1}, uid=102).status_code, 404)

    def test_blacksmith_cannot_reserve_own_slot(self):
        self.ok_json(self.open_slot())
        slot_id = list(self.state()["slots"])[0]
        response = self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 1}, uid=101)
        self.assertEqual(response.status_code, 400)

    def test_member_cannot_double_book_same_time(self):
        self.ok_json(self.open_slot(uid=101))
        self.ok_json(self.open_slot(uid=100))
        first, second = list(self.state()["slots"])[0], list(self.state()["slots"])[1]
        self.ok_json(self.post("reserve", {"slot_id": first, "start": "18:00", "hours": 1}, uid=102))
        response = self.post("reserve", {"slot_id": second, "start": "18:00", "hours": 1}, uid=102)
        self.assertEqual(response.status_code, 409)
        self.assertIn("같은 시간", response.get_json()["error"])

    def test_max_hours_setting_blocks_two_hours(self):
        self.ok_json(self.post("settings_update", {
            "blacksmith_role": "대장장이", "public_view": False, "max_hours": 1, "notice": "",
        }, uid=100))
        self.ok_json(self.open_slot())
        slot_id = list(self.state()["slots"])[0]
        response = self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 2}, uid=102)
        self.assertEqual(response.status_code, 400)
        self.assertIn("최대 1시간", response.get_json()["error"])

    def test_cancel_permissions(self):
        self.ok_json(self.open_slot())
        slot_id = list(self.state()["slots"])[0]
        first = self.ok_json(self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 1}, uid=102))["event"]
        second = self.ok_json(self.post("reserve", {"slot_id": slot_id, "start": "19:00", "hours": 1}, uid=103))["event"]
        # 남의 예약은 일반 길드원이 취소 불가
        self.assertEqual(self.post("reservation_cancel", {"reservation_id": second["id"]}, uid=102).status_code, 403)
        # 본인 예약 취소
        self.ok_json(self.post("reservation_cancel", {"reservation_id": first["id"]}, uid=102))
        self.assertEqual(self.state()["reservations"][first["id"]]["status"], "canceled")
        # 대장장이는 자기 슬롯의 예약 취소 가능
        self.ok_json(self.post("reservation_cancel", {"reservation_id": second["id"]}, uid=101))
        self.assertEqual(self.state()["reservations"][second["id"]]["status"], "canceled")
        # 이미 취소된 예약 재취소
        self.assertEqual(self.post("reservation_cancel", {"reservation_id": second["id"]}, uid=101).status_code, 409)

    def test_complete_permissions(self):
        self.ok_json(self.open_slot())
        slot_id = list(self.state()["slots"])[0]
        reservation = self.ok_json(self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 1}, uid=102))["event"]
        self.assertEqual(self.post("reservation_done", {"reservation_id": reservation["id"]}, uid=102).status_code, 403)
        self.ok_json(self.post("reservation_done", {"reservation_id": reservation["id"]}, uid=101))
        self.assertEqual(self.state()["reservations"][reservation["id"]]["status"], "done")
        self.assertEqual(self.post("reservation_cancel", {"reservation_id": reservation["id"]}, uid=101).status_code, 409)

    def test_admin_can_manage_everything(self):
        self.ok_json(self.open_slot())
        slot_id = list(self.state()["slots"])[0]
        reservation = self.ok_json(self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 1}, uid=102))["event"]
        self.ok_json(self.post("reservation_done", {"reservation_id": reservation["id"]}, uid=100))
        self.ok_json(self.post("slot_close", {"slot_id": slot_id}, uid=100))
        self.assertTrue(self.state()["slots"][slot_id]["closed"])

    def test_close_slot_blocked_by_active_reservation(self):
        self.ok_json(self.open_slot())
        slot_id = list(self.state()["slots"])[0]
        reservation = self.ok_json(self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 1}, uid=102))["event"]
        response = self.post("slot_close", {"slot_id": slot_id}, uid=101)
        self.assertEqual(response.status_code, 409)
        self.assertIn("예약이 1건", response.get_json()["error"])
        self.ok_json(self.post("reservation_cancel", {"reservation_id": reservation["id"]}, uid=102))
        self.ok_json(self.post("slot_close", {"slot_id": slot_id}, uid=101))
        response = self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 1}, uid=102)
        self.assertEqual(response.status_code, 409)

    def test_other_blacksmith_cannot_close_slot(self):
        self.ok_json(self.post("slot_open", {
            "date": self.tomorrow(), "start": "18:00", "end": "22:00",
        }, uid=100))
        slot_id = list(self.state()["slots"])[0]
        response = self.post("slot_close", {"slot_id": slot_id}, uid=101)
        self.assertEqual(response.status_code, 403)

    def test_forge_payload_availability(self):
        self.ok_json(self.open_slot())
        slot_id = list(self.state()["slots"])[0]
        self.ok_json(self.post("reserve", {"slot_id": slot_id, "start": "18:00", "hours": 1}, uid=102))
        self.login_session(103)
        payload = self.ok_json(self.client.get("/guild/api/forge"))
        slot = payload["slots"][0]
        self.assertEqual(slot["availability"]["1"], ["19:00", "20:00", "21:00"])
        self.assertEqual(slot["availability"]["2"], ["19:00", "20:00"])
        self.assertEqual(slot["reservation_count"], 1)
        self.assertEqual(payload["blacksmiths"][0]["name"], "루나")


# ---------------------------------------------------------------- 4. 설정
class TestAdminSettings(WebTestCase):
    def test_admin_saves_settings_and_logs(self):
        data = self.ok_json(self.post("settings_update", {
            "blacksmith_role": "장인",
            "public_view": True,
            "max_hours": 1,
            "notice": "예약은 하루 전까지",
        }, uid=100))
        self.assertTrue(data["ok"])
        settings = self.state()["settings"]
        self.assertEqual(settings["blacksmith_role"], "장인")
        self.assertTrue(settings["public_view"])
        self.assertEqual(settings["max_hours"], 1)
        self.assertEqual(settings["notice"], "예약은 하루 전까지")
        events = forge_events(self.channel)
        self.assertEqual(events[-1]["action"], "settings")

    def test_settings_validation(self):
        base = {"blacksmith_role": "대장장이", "public_view": False, "max_hours": 2, "notice": ""}
        for patch_data, needle in [
            ({"max_hours": 3}, "1 또는 2"),
            ({"blacksmith_role": "  "}, "역할명"),
            ({"public_view": "yes"}, "공개 열람"),
            ({"notice": "x" * 501}, "500자"),
        ]:
            response = self.post("settings_update", {**base, **patch_data}, uid=100)
            self.assertEqual(response.status_code, 400, patch_data)
            self.assertIn(needle, response.get_json()["error"])

    def test_public_view_opens_read_only(self):
        self.ok_json(self.post("settings_update", {
            "blacksmith_role": "대장장이", "public_view": True, "max_hours": 2, "notice": "",
        }, uid=100))
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get("/guild/api/snapshot").status_code, 200)
        self.assertEqual(anonymous.get("/guild/api/forge").status_code, 200)
        self.assertEqual(anonymous.post("/guild/api/action", json={"action": "reserve"}).status_code, 401)

    def test_role_name_change_switches_blacksmith(self):
        # 기본: 101(대장장이 역할)만 슬롯 개설 가능
        self.assertEqual(self.open_slot(uid=101).status_code, 200)
        self.ok_json(self.post("settings_update", {
            "blacksmith_role": "장인", "public_view": False, "max_hours": 2, "notice": "",
        }, uid=100))
        # 이제 대장장이 역할은 대장장이가 아니고, 장인 역할(104)이 대장장이
        self.assertEqual(self.open_slot(uid=101).status_code, 403)
        self.assertEqual(self.open_slot(uid=104).status_code, 200)

    def test_admin_remains_blacksmith_regardless_of_role_name(self):
        self.ok_json(self.post("settings_update", {
            "blacksmith_role": "장인", "public_view": False, "max_hours": 2, "notice": "",
        }, uid=100))
        self.assertEqual(self.open_slot(uid=100).status_code, 200)


# ---------------------------------------------------------------- 5. 휴가/장부
class TestSnapshotData(WebTestCase):
    def setUp(self):
        super().setUp()
        today = datetime.now(GW.KST).date()
        self.b["VOICE_EXEMPTIONS"] = {
            42: {
                "102": {"until": (today + timedelta(days=3)).strftime("%Y-%m-%d"), "reason": "여행"},
                "103": {"until": (today + timedelta(days=10)).strftime("%Y-%m-%d"), "reason": "시험 기간"},
                "104": {"until": (today - timedelta(days=1)).strftime("%Y-%m-%d"), "reason": "지난 휴가"},
            }
        }
        self.b["LEDGER_RECORDS"] = {
            42: {
                1: {"id": 1, "lender_id": "100", "lender_name": "슬기", "borrower_id": "102",
                    "borrower_name": "겨울달", "item": "전설 도끼", "memo": "일요일 정산",
                    "date": "2026-12-01 10:00", "status": "active", "done_date": ""},
                2: {"id": 2, "lender_id": "101", "lender_name": "루나", "borrower_id": "103",
                    "borrower_name": "하늘별", "item": "강화 재료 10개", "memo": "",
                    "date": "2026-11-20 11:00", "status": "done", "done_date": "2026-11-25 12:00"},
            }
        }

    def test_vacations_only_active_and_named(self):
        self.login_session(102)
        data = self.ok_json(self.client.get("/guild/api/snapshot"))
        self.assertEqual([item["user_id"] for item in data["vacations"]], ["102", "103"])
        first = data["vacations"][0]
        self.assertEqual(first["name"], "겨울달")
        self.assertEqual(first["reason"], "여행")
        self.assertEqual(first["days_left"], 3)
        self.assertEqual(len(data["ledger"]), 2)
        self.assertEqual(data["ledger"][0]["id"], 2)
        self.assertEqual(data["ledger"][0]["status"], "done")
        self.assertEqual(data["ledger"][1]["borrower_name"], "겨울달")


# ---------------------------------------------------------------- 5-b. 장부 양방향 연동
class TestLedgerSync(WebTestCase):
    def setUp(self):
        super().setUp()
        self.b["LEDGER_RECORDS"] = {
            42: {
                3: {"id": 3, "lender_id": "100", "lender_name": "슬기", "borrower_id": "102",
                    "borrower_name": "겨울달", "item": "전설 도끼", "memo": "일요일 정산",
                    "date": "2026-12-05 10:00", "status": "active", "done_date": ""},
                4: {"id": 4, "lender_id": "101", "lender_name": "루나", "borrower_id": "103",
                    "borrower_name": "하늘별", "item": "강화 재료 10개", "memo": "",
                    "date": "2026-11-20 11:00", "status": "done", "done_date": "2026-11-25 12:00"},
            }
        }

    def ledger_done(self, record_id, uid=100, csrf="csrf-test-token", with_csrf=True, payload=None):
        self.login_session(uid, csrf)
        headers = {"X-CSRF-Token": csrf} if with_csrf else {}
        body = payload if payload is not None else {"id": record_id}
        return self.client.post("/guild/api/ledger/done", json=body, headers=headers)

    def snapshot(self, uid=102):
        self.login_session(uid)
        return self.ok_json(self.client.get("/guild/api/snapshot"))

    def test_snapshot_reports_ledger_summary(self):
        data = self.snapshot()
        self.assertEqual(data["ledger_summary"], {"total": 2, "active": 1, "done": 1})

    def test_admin_marks_done_and_logs_to_discord_and_snapshot(self):
        data = self.ok_json(self.ledger_done(3))
        self.assertTrue(data["ok"])
        self.assertIn("#3", data["message"])
        self.assertEqual(data["ledger"]["item"], "전설 도끼")
        self.assertEqual(data["ledger"]["done_by"], "슬기")
        # bot.py 의 LEDGER_RECORDS 가 갱신된다
        record = self.b["LEDGER_RECORDS"][42][3]
        self.assertEqual(record["status"], "done")
        self.assertTrue(record["done_date"])
        # 디스코드 #대여장부 DB 채널에 같은 형식(LEDGER_LOG)으로 기록된다
        footer = embed_footer(self.channel.sent[-1]["embed"])
        self.assertTrue(footer.startswith("LEDGER_LOG:"), footer)
        payload = json.loads(footer[len("LEDGER_LOG:"):])
        self.assertEqual(payload["action"], "done")
        self.assertEqual(payload["id"], 3)
        self.assertEqual(payload["date"], record["done_date"])
        # 새로고침(/guild/api/snapshot) 응답에도 바로 반영된다
        refreshed = self.snapshot()
        self.assertEqual(refreshed["ledger_summary"], {"total": 2, "active": 0, "done": 2})
        by_id = {item["id"]: item for item in refreshed["ledger"]}
        self.assertEqual(by_id[3]["status"], "done")
        self.assertEqual(by_id[3]["done_date"], record["done_date"])

    def test_only_admin_can_mark_done(self):
        self.assertEqual(self.ledger_done(3, uid=102).status_code, 403)  # 일반 길드원
        self.assertEqual(self.ledger_done(3, uid=101).status_code, 403)  # 대장장이
        self.assertEqual(self.ledger_done(3, uid=104).status_code, 403)  # 장인 역할
        self.assertEqual(self.b["LEDGER_RECORDS"][42][3]["status"], "active")

    def test_anonymous_cannot_mark_done(self):
        response = self.client.post("/guild/api/ledger/done", json={"id": 3})
        self.assertEqual(response.status_code, 401)
        self.assertTrue(response.get_json()["login_required"])

    def test_csrf_required(self):
        response = self.ledger_done(3, with_csrf=False)
        self.assertEqual(response.status_code, 403)
        self.assertIn("CSRF", response.get_json()["error"])
        self.assertEqual(self.b["LEDGER_RECORDS"][42][3]["status"], "active")

    def test_unknown_or_already_done_record(self):
        self.assertEqual(self.ledger_done(999).status_code, 404)
        response = self.ledger_done(4)
        self.assertEqual(response.status_code, 409)
        self.assertIn("이미", response.get_json()["error"])

    def test_bad_payload_rejected(self):
        self.assertEqual(self.ledger_done(0).status_code, 400)
        self.assertEqual(self.ledger_done(None, payload={"id": "abc"}).status_code, 400)
        self.assertEqual(self.ledger_done(None, payload={}).status_code, 400)

    def test_non_json_rejected(self):
        self.login_session(100)
        response = self.client.post(
            "/guild/api/ledger/done", data="id=3", headers={"X-CSRF-Token": "csrf-test-token"}
        )
        self.assertEqual(response.status_code, 415)

    def test_log_failure_keeps_record_active(self):
        async def failing(guild, action, data):
            raise RuntimeError("장부 DB 로그 채널을 찾을 수 없습니다.")

        self.b["log_ledger_action"] = failing
        response = self.ledger_done(3)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.b["LEDGER_RECORDS"][42][3]["status"], "active")


# ---------------------------------------------------------------- 6. DB 로그 왕복
class TestDatabaseRoundTrip(WebTestCase):
    def build_history(self):
        self.ok_json(self.open_slot(date=self.tomorrow(2), start="18:00", end="22:00", comment="제작"))
        self.ok_json(self.open_slot(date=self.tomorrow(3), start="20:00", end="23:00", comment=""))
        slot_ids = sorted(self.state()["slots"])
        reservation = self.ok_json(self.post("reserve", {
            "slot_id": slot_ids[0], "start": "18:00", "hours": 2, "memo": "방어구",
        }, uid=102))["event"]
        cancelled = self.ok_json(self.post("reserve", {
            "slot_id": slot_ids[0], "start": "20:00", "hours": 1, "memo": "",
        }, uid=103))["event"]
        self.ok_json(self.post("reservation_cancel", {"reservation_id": cancelled["id"]}, uid=103))
        second = self.ok_json(self.post("reserve", {
            "slot_id": slot_ids[1], "start": "20:00", "hours": 1, "memo": "",
        }, uid=102))["event"]
        self.ok_json(self.post("reservation_done", {"reservation_id": second["id"]}, uid=101))
        self.ok_json(self.post("slot_close", {"slot_id": slot_ids[1]}, uid=101))
        self.ok_json(self.post("settings_update", {
            "blacksmith_role": "장인", "public_view": True, "max_hours": 2, "notice": "공지",
        }, uid=100))
        return reservation

    def test_log_footers_are_serialized(self):
        self.build_history()
        events = forge_events(self.channel)
        actions = [event["action"] for event in events]
        self.assertEqual(actions, [
            "slot_open", "slot_open", "reserve", "reserve", "cancel", "reserve", "done", "slot_close", "settings",
        ])
        for item in self.channel.sent:
            footer = embed_footer(item["embed"])
            self.assertTrue(footer.startswith("FORGE_LOG:"))
            self.assertLessEqual(len(footer), 2048)
            json.loads(footer[len("FORGE_LOG:"):])

    def test_state_rebuilt_from_channel(self):
        self.build_history()
        expected = copy.deepcopy(self.state())
        GW.FORGE_STATE.clear()
        self.assertEqual(GW.get_state(42)["slots"], {})

        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

        restored = self.state()
        self.assertEqual(restored["slots"], expected["slots"])
        self.assertEqual(restored["reservations"], expected["reservations"])
        self.assertEqual(restored["settings"], expected["settings"])
        self.assertEqual(restored["next_slot_id"], expected["next_slot_id"])
        self.assertEqual(restored["next_res_id"], expected["next_res_id"])

    def test_ids_continue_after_restore(self):
        self.build_history()
        expected_next = self.state()["next_slot_id"]
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot
        data = self.ok_json(self.open_slot(uid=100, date=self.tomorrow(4), start="10:00", end="12:00"))
        self.assertEqual(data["event"]["id"], expected_next)

    def test_restore_ignores_broken_log_and_keeps_ledger(self):
        self.build_history()
        # 깨진 FORGE_LOG + 기존 장부 로그가 섞여 있어도 복원이 계속된다
        broken = FakeEmbed(title="깨진 로그")
        broken.set_footer("FORGE_LOG:{not-json")
        self.channel.sent.append({"content": None, "embed": broken})
        ledger_embed = FakeEmbed(title="📒 [대여 장부 DB 로그] ADD")
        ledger_embed.set_footer("LEDGER_LOG:" + json.dumps({
            "action": "add", "id": 5, "lender_id": "100", "lender_name": "슬기",
            "borrower_id": "102", "borrower_name": "겨울달", "item": "5만 골드",
            "memo": "", "date": "2026-12-07 10:00", "author_id": "",
        }, ensure_ascii=False))
        self.channel.sent.append({"content": None, "embed": ledger_embed})

        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot
        self.assertEqual(len(self.state()["slots"]), 2)
        self.assertEqual(B.LEDGER_RECORDS.get(42, {}).get(5, {}).get("item"), "5만 골드")

    def test_persist_failure_does_not_change_state(self):
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            self.guild._channel = None
            response = self.open_slot(uid=101)
        finally:
            B.bot = real_bot
            self.guild._channel = self.channel
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.state()["slots"], {})


# ---------------------------------------------------------------- 7. OAuth
class TestOAuth(WebTestCase):
    def test_login_redirects_to_discord_with_registered_redirect_uri(self):
        response = self.client.get("/guild/login")
        self.assertEqual(response.status_code, 302)
        location = response.headers["Location"]
        self.assertTrue(location.startswith("https://discord.com/oauth2/authorize?"))
        self.assertIn("client_id=test-client-id", location)
        self.assertIn("redirect_uri=https%3A%2F%2Fjemini-bot-2.onrender.com%2Fadmin%2Fcallback", location)
        self.assertIn("state=", location)

    def test_admin_callback_path_is_mounted(self):
        # Discord 포털에 등록된 /admin/callback 으로 돌아와도 길드 로그인을 처리한다
        response = self.client.get("/admin/callback", query_string={"state": "wrong", "code": "x"})
        self.assertEqual(response.status_code, 403)

    def test_callback_rejects_wrong_state(self):
        self.client.get("/guild/login")
        response = self.client.get("/guild/callback", query_string={"state": "nope", "code": "x"})
        self.assertEqual(response.status_code, 403)

    def _state_from_session(self):
        with self.client.session_transaction() as sess:
            return sess.get("oauth_state")

    def test_callback_logs_in_member(self):
        self.client.get("/guild/login")
        state = self._state_from_session()
        with patch.object(GW.requests, "post", return_value=FakeResponse({"access_token": "token"})), \
             patch.object(GW.requests, "get", return_value=FakeResponse({"id": "102"})):
            response = self.client.get("/admin/callback", query_string={"state": state, "code": "abc"})
        self.assertEqual(response.status_code, 302)
        self.assertIn("/guild", response.headers["Location"])
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["uid"], 102)
            self.assertTrue(sess.get("csrf"))
        data = self.ok_json(self.client.get("/guild/api/session"))
        self.assertTrue(data["logged_in"])
        self.assertEqual(data["user"]["role"], "member")

    def test_callback_rejects_non_member(self):
        self.client.get("/guild/login")
        state = self._state_from_session()
        with patch.object(GW.requests, "post", return_value=FakeResponse({"access_token": "token"})), \
             patch.object(GW.requests, "get", return_value=FakeResponse({"id": "123456"})):
            response = self.client.get("/guild/callback", query_string={"state": state, "code": "abc"})
        self.assertEqual(response.status_code, 403)

    def test_missing_env_does_not_raise(self):
        with patch.dict(os.environ):
            for key in ("DISCORD_CLIENT_ID", "DISCORD_CLIENT_SECRET", "DISCORD_REDIRECT_URI"):
                os.environ.pop(key, None)
            app = make_app()
            web = GW.init_guild_web(
                app, self.fake_bot, self.b, runner=lambda coro: asyncio.run(coro), testing=True
            )
            self.assertIsNotNone(web)
            response = app.test_client().get("/guild/login")
            self.assertEqual(response.status_code, 503)
            self.assertIn("로그인 설정", response.get_data(as_text=True))


# ---------------------------------------------------------------- 8. 실제 봇 이벤트 루프 브리지
class TestProductionBridge(unittest.TestCase):
    """runner 없이 실제 discord.py 이벤트 루프(run_coroutine_threadsafe)로 동작하는지 확인."""

    def setUp(self):
        GW.FORGE_STATE.clear()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.channel = FakeChannel()
        members = [
            FakeMember(100, "슬기", perms=FakePerms(administrator=True)),
            FakeMember(101, "루나", roles=["대장장이"]),
            FakeMember(102, "겨울달", roles=["길드원"]),
        ]
        self.guild = FakeGuild(members=members, channel=self.channel)
        self.bot = FakeBot(self.guild)
        self.bot.loop = self.loop
        self.b = {"GUILD_ID": 42, "WARN_LOG_CHANNEL_ID": CHANNEL_ID}
        self.app = make_app()
        self.web = GW.init_guild_web(self.app, self.bot, self.b, testing=True)
        self.client = self.app.test_client()

    def tearDown(self):
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(3)
        if not self.loop.is_closed():
            self.loop.close()

    def login(self):
        with self.client.session_transaction() as sess:
            sess["uid"] = 101
            sess["csrf"] = "bridge-token"

    def test_request_roundtrip_through_bot_loop(self):
        tomorrow = (datetime.now(GW.KST).date() + timedelta(days=1)).strftime("%Y-%m-%d")
        self.login()
        response = self.client.post(
            "/guild/api/action",
            json={"action": "slot_open", "date": tomorrow, "start": "18:00", "end": "20:00"},
            headers={"X-CSRF-Token": "bridge-token"},
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(len(self.channel.sent), 1)
        payload = self.client.get("/guild/api/forge").get_json()
        self.assertEqual(len(payload["slots"]), 1)
        self.assertEqual(payload["me"]["role"], "blacksmith")

    def test_503_when_bot_loop_stopped(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(3)
        self.login()
        response = self.client.get("/guild/api/forge")
        self.assertEqual(response.status_code, 503)
        self.assertIn("준비되지 않았습니다", response.get_json()["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
