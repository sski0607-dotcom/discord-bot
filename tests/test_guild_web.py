# -*- coding: utf-8 -*-
"""길드 웹사이트(/guild) 검증 테스트 — Discord 연결 없이 오프라인으로 실행.

    python -m unittest discover -s tests -v

- 디스코드 로그인 없이 누구나 상점·휴가·장부를 본다.
- 상점 만들기(craft/goods) · 상점 PIN(해시 저장, 응답 비노출) · 주인 모드
- 제작 시간 슬롯 · 1시간/2시간 예약 · 겹침 차단 · 예약자 PIN 취소
- 물품 등록 · 수량 차감/복구 · 품절
- 관리진 PIN(GUILD_ADMIN_PIN) · 공지 · 대여 장부 상환 완료
- FORGE_LOG(v2) 직렬화 → fetch_database_from_channel 복원 왕복, v1 로그 무시
- 기존 '/' 헬스체크 · /miniapp/api/* 라우트 보존
"""
import asyncio
import copy
import json
import os
import re
import struct
import sys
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
os.environ["GUILD_ADMIN_PIN"] = "7788"
os.environ["WEB_SESSION_SECRET"] = "test-session-secret-0123456789abcdefghijklmn"

from flask import Flask  # noqa: E402

import bot as B  # noqa: E402
import discord  # noqa: E402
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


class FakeUser:
    """DM 수신자 대역 — send(embed=...) 호출을 기록하거나 Forbidden 으로 실패한다."""

    def __init__(self, uid, name, fail=None, bot=False):
        self.id = uid
        self.name = name
        self.display_name = name
        self.bot = bot
        self.fail = fail
        self.sent = []

    async def send(self, content=None, embed=None, **kwargs):
        if self.fail is not None:
            raise self.fail
        self.sent.append({"content": content, "embed": embed})
        return SimpleNamespace(id=len(self.sent))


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
        self.users = {}

    def get_guild(self, gid):
        return self._guild if int(gid) == int(self._guild.id) else None

    def is_ready(self):
        return True

    def get_user(self, uid):
        return self.users.get(int(uid))

    async def fetch_user(self, uid):
        return self.users.get(int(uid))

    async def fetch_channel(self, cid):
        return self._guild.get_channel(cid)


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


def contains_key(value, needle):
    """dict/list 어디에든 needle 이라는 키가 있는지."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == needle:
                return True
            if contains_key(item, needle):
                return True
    elif isinstance(value, list):
        for item in value:
            if contains_key(item, needle):
                return True
    return False


def contains_value(value, needle):
    if isinstance(value, dict):
        return any(contains_value(item, needle) for item in value.values())
    if isinstance(value, list):
        return any(contains_value(item, needle) for item in value)
    return value == needle


# ---------------------------------------------------------------- 공통 베이스
class WebTestCase(unittest.TestCase):
    def setUp(self):
        GW.FORGE_STATE.clear()
        GW._PIN_ATTEMPTS.clear()
        self.channel = FakeChannel()
        self.members = [
            FakeMember(100, "달빛", roles=["길드장"], perms=FakePerms(administrator=True)),
            FakeMember(101, "루나", roles=["대장장이"]),
            FakeMember(102, "겨울달", roles=["길드원"]),
            FakeMember(103, "하늘별", roles=["길드원"]),
        ]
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

    def csrf(self):
        data = self.client.get("/guild/api/session").get_json()
        return data["csrf"]

    def post(self, path, body=None, with_csrf=True, token=None):
        headers = {"X-CSRF-Token": token if token is not None else self.csrf()} if with_csrf else {}
        return self.client.post(path, json=body or {}, headers=headers)

    def ok_json(self, response, status=200):
        self.assertEqual(response.status_code, status, response.get_data(as_text=True))
        return response.get_json()

    def create_shop(self, *, name="쨈스대장간", owner="달빛", shop_type="craft", pin="1234", expect=200):
        response = self.post("/guild/api/shop/create", {
            "name": name, "owner": owner, "type": shop_type, "pin": pin,
        })
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    def owner_action(self, shop_id, action, payload=None, pin="1234", expect=200):
        response = self.post("/guild/api/shop/action", {
            "shop_id": shop_id, "pin": pin, "action": action, **(payload or {}),
        })
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    def open_slot(self, shop_id, *, date=None, start="18:00", end="22:00", comment="강화 위주", pin="1234", expect=200):
        return self.owner_action(shop_id, "slot_open", {
            "date": date or self.tomorrow(), "start": start, "end": end, "comment": comment,
        }, pin=pin, expect=expect)

    def add_item(self, shop_id, *, name="달빛 회복 물약", category="물약", price="3,000골드",
                 desc="HP 50 회복", stock=5, pin="1234", expect=200):
        return self.owner_action(shop_id, "item_add", {
            "name": name, "category": category, "price": price, "desc": desc, "stock": stock,
        }, pin=pin, expect=expect)

    def detail(self, shop_id):
        return self.ok_json(self.client.get("/guild/api/shop?id=" + str(shop_id)))

    def reserve(self, shop_id, payload, expect=200):
        response = self.post("/guild/api/reserve", {"shop_id": shop_id, **payload})
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    def state(self):
        return GW.get_state(42)

    def admin_post(self, action, pin="7788", **payload):
        return self.post("/guild/api/admin", {"action": action, "pin": pin, **payload})


# ---------------------------------------------------------------- 1. 기존 서버 보존
class TestExistingServerUntouched(unittest.TestCase):
    def test_health_endpoint(self):
        response = B.app.test_client().get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_data(as_text=True), "Bot is alive!")

    def test_health_endpoint_reports_render_commit(self):
        # 배포 확인용 — Render 가 RENDER_GIT_COMMIT 을 넣어 주면 커밋 앞 7자리를 함께 보여 준다.
        with patch.dict(os.environ, {"RENDER_GIT_COMMIT": "abcdef1234567890"}):
            response = B.app.test_client().get("/")
        self.assertEqual(response.get_data(as_text=True), "Bot is alive! abcdef1")

    def test_miniapp_endpoints_still_require_token(self):
        client = B.app.test_client()
        self.assertEqual(client.get("/miniapp/api/snapshot").status_code, 401)
        self.assertEqual(client.post("/miniapp/api/action", json={"action": "notice"}).status_code, 401)

    def test_guild_routes_mounted_on_bot_app(self):
        client = B.app.test_client()
        self.assertEqual(client.get("/guild").status_code, 200)
        self.assertEqual(client.get("/guild/api/session").status_code, 200)
        self.assertEqual(client.get("/guild/api/shops").status_code, 200)
        css = client.get("/static/guild.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("text/css", css.headers.get("Content-Type", ""))
        css.close()
        self.assertEqual(client.get("/static/guild.js").status_code, 200)


# ---------------------------------------------------------------- 2. 공개 사용
class TestPublicAccess(WebTestCase):
    def test_page_opens_without_login(self):
        response = self.client.get("/guild")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn("月影 · 影月", page)
        self.assertNotIn("黑夜", page)
        self.assertIn("상점", page)
        self.assertNotIn("Discord 로그인", page)

    def test_site_name_is_the_two_guilds_brand(self):
        """사이트 제목·헤더는 디스코드 서버 이름(라스트 트래블러)이 아니라 月影 · 影月 브랜드를 보여 준다."""
        page = self.client.get("/guild").get_data(as_text=True)
        self.assertIn("<title>月影 · 影月 | 두 개의 길드, 하나의 밤</title>", page)
        self.assertIn('<h1 id="guild-title">月影 · 影月</h1>', page)
        self.assertIn('<p id="guild-name">두 개의 길드, 하나의 밤</p>', page)
        self.assertNotIn("라스트 트래블러", page)
        self.assertNotIn("黑夜", page)
        js = self.client.get("/static/guild.js").get_data(as_text=True)
        self.assertIn("var SITE_BRAND = '月影 · 影月';", js)
        self.assertIn("var SITE_TAGLINE = '두 개의 길드, 하나의 밤';", js)
        self.assertNotIn("session.guild_name", js)

    def test_no_oauth_login_routes(self):
        self.assertEqual(self.client.get("/guild/login").status_code, 404)
        self.assertEqual(self.client.post("/guild/logout").status_code, 404)

    def test_session_gives_csrf_and_admin_state(self):
        data = self.ok_json(self.client.get("/guild/api/session"))
        self.assertTrue(data["csrf"])
        self.assertEqual(data["version"], 2)
        self.assertTrue(data["admin"]["configured"])
        self.assertEqual(data["admin"]["source"], "GUILD_ADMIN_PIN")
        self.assertEqual(data["guild_name"], "라스트 트래블러 : 월영 · 영월")

    def test_shops_and_snapshot_are_public(self):
        data = self.ok_json(self.client.get("/guild/api/shops"))
        self.assertEqual(data["shops"], [])
        snapshot = self.ok_json(self.client.get("/guild/api/snapshot"))
        self.assertIn("vacations", snapshot)
        self.assertIn("ledger", snapshot)

    def test_admin_pin_unconfigured_is_reported(self):
        env = {"GUILD_ADMIN_PIN": "", "MINIAPP_API_TOKEN": ""}
        with patch.dict(os.environ, env):
            data = self.ok_json(self.client.get("/guild/api/session"))
            self.assertFalse(data["admin"]["configured"])
            self.assertTrue(data["admin"]["needs_setup"])
            response = self.admin_post("verify")
            self.assertEqual(response.status_code, 503)
            self.assertIn("GUILD_ADMIN_PIN", response.get_json()["error"])

    def test_first_setup_from_site_when_no_pin(self):
        env = {"GUILD_ADMIN_PIN": "", "MINIAPP_API_TOKEN": ""}
        with patch.dict(os.environ, env):
            data = self.ok_json(self.post("/guild/api/admin", {"action": "set_pin", "new_pin": "2468"}))
            self.assertEqual(data["admin"]["source"], "SITE")
            self.ok_json(self.admin_post("verify", pin="2468"))
            self.assertEqual(self.admin_post("verify", pin="1111").status_code, 403)
            session = self.ok_json(self.client.get("/guild/api/session"))
            self.assertTrue(session["admin"]["configured"])
            self.assertNotIn("admin_pin_hash", session["settings"])
            self.assertNotIn("admin_pin_hash", self.ok_json(self.client.get("/guild/api/snapshot"))["settings"])
            # 사이트 PIN 이 생긴 뒤에는 토큰 없이 다시 바꿀 수 없다
            self.assertEqual(self.post("/guild/api/admin", {"action": "set_pin", "new_pin": "1357"}).status_code, 403)
            self.ok_json(self.post("/guild/api/admin", {"action": "set_pin", "pin": "2468", "new_pin": "1357"}))
            self.ok_json(self.admin_post("verify", pin="1357"))

    def test_admin_pin_falls_back_to_miniapp_token(self):
        env = {"GUILD_ADMIN_PIN": "", "MINIAPP_API_TOKEN": "987654"}
        with patch.dict(os.environ, env):
            data = self.ok_json(self.client.get("/guild/api/session"))
            self.assertEqual(data["admin"]["source"], "MINIAPP_API_TOKEN")
            self.ok_json(self.admin_post("verify", pin="987654"))


# ---------------------------------------------------------------- 3. 상점 만들기
class TestShopCreate(WebTestCase):
    def test_create_craft_shop(self):
        data = self.create_shop()
        self.assertTrue(data["ok"])
        self.assertEqual(data["shop"]["name"], "쨈스대장간")
        self.assertEqual(data["shop"]["type"], "craft")
        state = self.state()
        self.assertEqual(len(state["shops"]), 1)
        shop = list(state["shops"].values())[0]
        self.assertNotIn("pin", shop)
        self.assertIn("$", shop["pin_hash"])
        self.assertEqual(state["next_shop_id"], 2)

    def test_create_goods_shop(self):
        data = self.create_shop(name="달빛 요리·물약 상점", owner="루나", shop_type="goods", pin="4321")
        self.assertEqual(data["shop"]["type"], "goods")
        self.assertEqual(self.detail(data["shop"]["id"])["shop"]["owner"], "루나")

    def test_pin_never_returned(self):
        data = self.create_shop()
        self.assertFalse(contains_key(data, "pin"))
        self.assertFalse(contains_key(data, "pin_hash"))
        self.assertFalse(contains_key(data, "pin_salt"))
        self.assertFalse(contains_value(data, "1234"))
        details = [
            self.ok_json(self.client.get("/guild/api/shops")),
            self.detail(data["shop"]["id"]),
            self.ok_json(self.post("/guild/api/shop/unlock", {"shop_id": data["shop"]["id"], "pin": "1234"})),
        ]
        for payload in details:
            self.assertFalse(contains_key(payload, "pin_hash"))
            self.assertFalse(contains_key(payload, "pin_salt"))
            self.assertFalse(contains_value(payload, "1234"))

    def test_validation(self):
        self.assertEqual(self.create_shop(name="", expect=400)["error"], "상점 이름을(를) 입력해 주세요.")
        self.create_shop(name="가" * 41, expect=400)
        self.create_shop(shop_type="magic", expect=400)
        self.create_shop(pin="12", expect=400)
        self.create_shop(pin="abcd", expect=400)
        response = self.post("/guild/api/shop/create", {"name": "상점", "owner": "", "type": "craft", "pin": "1234"})
        self.assertEqual(response.status_code, 400)

    def test_create_logs_forge_event(self):
        self.create_shop()
        events = forge_events(self.channel)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["action"], "shop_create")
        self.assertEqual(events[0]["v"], 2)
        self.assertIn("pin_hash", events[0])
        self.assertNotIn("pin", events[0])
        self.assertFalse(contains_value(events[0], "1234"))

    def test_shop_list_shows_counts(self):
        shop_id = self.create_shop()["shop"]["id"]
        self.open_slot(shop_id)
        data = self.ok_json(self.client.get("/guild/api/shops"))
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["shops"][0]["open_slots"], 1)
        self.assertEqual(data["shops"][0]["type"], "craft")
        self.assertFalse(contains_key(data, "pin_hash"))


# ---------------------------------------------------------------- 4. 주인 모드
class TestShopUnlock(WebTestCase):
    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop()["shop"]["id"]

    def test_unlock_with_right_pin(self):
        data = self.ok_json(self.post("/guild/api/shop/unlock", {"shop_id": self.shop_id, "pin": "1234"}))
        self.assertTrue(data["ok"])
        self.assertEqual(data["detail"]["shop"]["id"], self.shop_id)
        self.assertFalse(contains_key(data, "pin_hash"))

    def test_unlock_with_wrong_pin(self):
        response = self.post("/guild/api/shop/unlock", {"shop_id": self.shop_id, "pin": "9999"})
        self.assertEqual(response.status_code, 403)
        self.assertIn("비밀번호", response.get_json()["error"])

    def test_unlock_unknown_shop(self):
        self.assertEqual(self.post("/guild/api/shop/unlock", {"shop_id": 999, "pin": "1234"}).status_code, 404)
        self.assertEqual(self.client.get("/guild/api/shop?id=999").status_code, 404)

    def test_wrong_pin_is_rate_limited(self):
        for _ in range(GW._PIN_MAX_FAILURES):
            self.assertEqual(self.post("/guild/api/shop/unlock", {"shop_id": self.shop_id, "pin": "0000"}).status_code, 403)
        self.assertEqual(self.post("/guild/api/shop/unlock", {"shop_id": self.shop_id, "pin": "0000"}).status_code, 429)
        # 맞는 PIN 도 잠금 시간에는 막힌다
        self.assertEqual(self.post("/guild/api/shop/unlock", {"shop_id": self.shop_id, "pin": "1234"}).status_code, 429)

    def test_owner_only_actions(self):
        self.open_slot(self.shop_id, pin="0000", expect=403)
        self.open_slot(self.shop_id, pin="1234", expect=200)


# ---------------------------------------------------------------- 5. 제작 상점
class TestCraftShop(WebTestCase):
    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop()["shop"]["id"]

    def test_slot_open_and_validation(self):
        data = self.open_slot(self.shop_id)
        self.assertEqual(data["detail"]["slots"][0]["start"], "18:00")
        self.open_slot(self.shop_id, date=self.tomorrow(-1), start="10:00", end="12:00", expect=400)  # 지난 날짜
        self.open_slot(self.shop_id, start="20:00", end="19:00", expect=400)
        self.open_slot(self.shop_id, start="10:00", end="10:30", expect=400)
        self.open_slot(self.shop_id, start="21:00", end="23:00", expect=409)  # 겹침

    def test_guest_reserves_one_and_two_hours(self):
        self.open_slot(self.shop_id, start="10:00", end="14:00")
        slot = self.detail(self.shop_id)["slots"][0]
        self.assertEqual(slot["availability"]["1"], ["10:00", "11:00", "12:00", "13:00"])
        self.assertEqual(slot["availability"]["2"], ["10:00", "11:00", "12:00"])
        data = self.reserve(self.shop_id, {
            "slot_id": slot["id"], "start": "10:00", "hours": 1,
            "user_name": "겨울달", "memo": "도끼", "cancel_pin": "1111",
        })
        self.assertIn("10:00", data["message"])
        slot = self.detail(self.shop_id)["slots"][0]
        self.assertEqual(slot["availability"]["1"], ["11:00", "12:00", "13:00"])
        self.assertEqual(len(slot["reservations"]), 1)
        self.assertEqual(slot["reservations"][0]["user_name"], "겨울달")
        self.assertFalse(contains_key(slot, "cancel_hash"))

    def test_reservation_conflicts(self):
        self.open_slot(self.shop_id, start="10:00", end="14:00")
        slot = self.detail(self.shop_id)["slots"][0]
        self.reserve(self.shop_id, {"slot_id": slot["id"], "start": "10:00", "hours": 2,
                                    "user_name": "겨울달", "cancel_pin": "1111"})
        self.reserve(self.shop_id, {"slot_id": slot["id"], "start": "11:00", "hours": 1,
                                    "user_name": "하늘별", "cancel_pin": "2222"}, expect=409)
        self.reserve(self.shop_id, {"slot_id": slot["id"], "start": "13:00", "hours": 1,
                                    "user_name": "하늘별", "cancel_pin": "2222"})

    def test_reservation_validation(self):
        self.open_slot(self.shop_id)
        slot = self.detail(self.shop_id)["slots"][0]
        base = {"slot_id": slot["id"], "start": "18:00", "hours": 1, "user_name": "겨울달", "cancel_pin": "1111"}
        self.reserve(self.shop_id, {**base, "user_name": ""}, expect=400)
        self.reserve(self.shop_id, {**base, "cancel_pin": "12"}, expect=400)
        self.reserve(self.shop_id, {**base, "hours": 3}, expect=400)
        self.reserve(self.shop_id, {**base, "start": "17:00"}, expect=409)
        self.reserve(self.shop_id, {"slot_id": 999, **{k: v for k, v in base.items() if k != "slot_id"}}, expect=404)

    def test_closed_slot_and_shop_block_reservations(self):
        self.open_slot(self.shop_id)
        slot = self.detail(self.shop_id)["slots"][0]
        payload = {"slot_id": slot["id"], "start": "18:00", "hours": 1, "user_name": "겨울달", "cancel_pin": "1111"}
        self.owner_action(self.shop_id, "shop_close")
        self.reserve(self.shop_id, payload, expect=409)
        self.owner_action(self.shop_id, "shop_reopen")
        self.reserve(self.shop_id, payload)
        self.owner_action(self.shop_id, "slot_close", {"slot_id": slot["id"]}, expect=409)  # 예약 남음
        reservation = self.detail(self.shop_id)["slots"][0]["reservations"][0]
        self.owner_action(self.shop_id, "reservation_done", {"reservation_id": reservation["id"]})
        self.owner_action(self.shop_id, "slot_close", {"slot_id": slot["id"]})
        self.assertEqual(self.detail(self.shop_id)["slots"][0]["closed"], True)

    def test_guest_cancel_with_pin(self):
        self.open_slot(self.shop_id)
        slot = self.detail(self.shop_id)["slots"][0]
        self.reserve(self.shop_id, {"slot_id": slot["id"], "start": "18:00", "hours": 1,
                                    "user_name": "겨울달", "cancel_pin": "1111"})
        reservation = self.detail(self.shop_id)["slots"][0]["reservations"][0]
        wrong = self.post("/guild/api/cancel", {"id": reservation["id"], "pin": "9999"})
        self.assertEqual(wrong.status_code, 403)
        data = self.ok_json(self.post("/guild/api/cancel", {"id": reservation["id"], "pin": "1111"}))
        self.assertTrue(data["ok"])
        self.assertEqual(self.detail(self.shop_id)["slots"][0]["reservations"], [])
        again = self.post("/guild/api/cancel", {"id": reservation["id"], "pin": "1111"})
        self.assertEqual(again.status_code, 409)

    def test_owner_cancel_and_done(self):
        self.open_slot(self.shop_id, start="10:00", end="14:00")
        slot = self.detail(self.shop_id)["slots"][0]
        self.reserve(self.shop_id, {"slot_id": slot["id"], "start": "10:00", "hours": 1,
                                    "user_name": "겨울달", "cancel_pin": "1111"})
        self.reserve(self.shop_id, {"slot_id": slot["id"], "start": "11:00", "hours": 1,
                                    "user_name": "하늘별", "cancel_pin": "2222"})
        reservations = self.detail(self.shop_id)["slots"][0]["reservations"]
        self.owner_action(self.shop_id, "reservation_done", {"reservation_id": reservations[0]["id"]})
        self.owner_action(self.shop_id, "reservation_cancel", {"reservation_id": reservations[1]["id"]})
        detail = self.detail(self.shop_id)
        self.assertEqual(detail["slots"][0]["reservations"], [])
        state = self.state()
        statuses = sorted(r["status"] for r in state["reservations"].values())
        self.assertEqual(statuses, ["canceled", "done"])

    def test_owner_reservation_actions_are_pin_protected(self):
        self.open_slot(self.shop_id)
        slot = self.detail(self.shop_id)["slots"][0]
        self.reserve(self.shop_id, {"slot_id": slot["id"], "start": "18:00", "hours": 1,
                                    "user_name": "겨울달", "cancel_pin": "1111"})
        reservation = self.detail(self.shop_id)["slots"][0]["reservations"][0]
        self.owner_action(self.shop_id, "reservation_done", {"reservation_id": reservation["id"]}, pin="0000", expect=403)

    def test_two_shops_are_independent(self):
        other = self.create_shop(name="루나네 대장간", owner="루나", pin="4321")["shop"]["id"]
        self.open_slot(self.shop_id, pin="1234")
        self.open_slot(other, pin="4321")
        self.assertEqual(len(self.detail(self.shop_id)["slots"]), 1)
        self.assertEqual(len(self.detail(other)["slots"]), 1)
        self.open_slot(other, pin="1234", expect=403)


# ---------------------------------------------------------------- 5-b. 30분 단위 블록 예약
class TestCraftBlocks(WebTestCase):
    """⏱️ 상단 날짜 탭 + 30분 단위 블록 — 최소 30분 · 겹침 차단 · 2시간 한도 · 복원 호환."""

    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop()["shop"]["id"]
        self.open_slot(self.shop_id, start="10:00", end="14:00")
        self.slot = self.detail(self.shop_id)["slots"][0]

    def slot_now(self):
        return self.detail(self.shop_id)["slots"][0]

    def test_slot_payload_carries_30_minute_blocks(self):
        slot = self.slot_now()
        blocks = slot["blocks"]
        self.assertEqual(len(blocks), 8)  # 10:00~14:00 = 30분 8칸
        self.assertEqual(blocks[0]["start"], "10:00")
        self.assertEqual(blocks[0]["end"], "10:30")
        self.assertEqual(blocks[0]["minutes"], 30)
        self.assertEqual(blocks[-1]["start"], "13:30")
        self.assertTrue(all(block["state"] == "free" for block in blocks))
        self.assertEqual(slot["min_minutes"], 30)
        self.assertEqual(slot["max_minutes"], 120)

    def test_guest_reserves_30_minutes_and_blocks_follow(self):
        data = self.reserve(self.shop_id, {
            "slot_id": self.slot["id"], "start": "10:00", "end": "10:30",
            "user_name": "겨울달", "memo": "단검", "cancel_pin": "1111",
        })
        self.assertIn("10:00~10:30", data["message"])
        self.assertIn("(30분)", data["message"])
        slot = self.slot_now()
        self.assertEqual(slot["blocks"][0]["state"], "reserved")
        self.assertEqual(slot["blocks"][0]["user_name"], "겨울달")
        self.assertEqual(slot["blocks"][1]["state"], "free")
        reservation = slot["reservations"][0]
        self.assertEqual(reservation["minutes"], 30)
        self.assertEqual(reservation["end"], "10:30")
        self.assertEqual(reservation["duration"], "30분")
        # 1시간 단위 조회에서도 10:00 자리는 빠진다
        self.assertEqual(slot["availability"]["1"], ["11:00", "12:00", "13:00"])

    def test_reserve_accepts_minutes_field_and_90_minutes(self):
        self.reserve(self.shop_id, {
            "slot_id": self.slot["id"], "start": "11:00", "minutes": 90,
            "user_name": "하늘별", "cancel_pin": "2222",
        })
        reservation = self.slot_now()["reservations"][0]
        self.assertEqual(reservation["minutes"], 90)
        self.assertEqual(reservation["end"], "12:30")
        self.assertEqual(reservation["duration"], "1시간 30분")

    def test_half_hour_overlap_is_blocked(self):
        self.reserve(self.shop_id, {
            "slot_id": self.slot["id"], "start": "13:00", "end": "14:00",
            "user_name": "겨울달", "cancel_pin": "1111",
        })
        for start, end in (("13:30", "14:00"), ("12:30", "13:30"), ("13:00", "13:30")):
            response = self.reserve(self.shop_id, {
                "slot_id": self.slot["id"], "start": start, "end": end,
                "user_name": "하늘별", "cancel_pin": "2222",
            }, expect=409)
            self.assertIn("이미 예약된 시간", response["error"])
        self.assertEqual(len(self.slot_now()["reservations"]), 1)

    def test_start_must_be_free_and_continue(self):
        # 13:00~14:00 예약 뒤 12:30~13:30(정확히 끝에 붙음)은 가능, 12:30~14:00 은 겹침
        self.reserve(self.shop_id, {
            "slot_id": self.slot["id"], "start": "13:00", "end": "14:00",
            "user_name": "겨울달", "cancel_pin": "1111",
        })
        self.reserve(self.shop_id, {
            "slot_id": self.slot["id"], "start": "12:30", "end": "13:00",
            "user_name": "하늘별", "cancel_pin": "2222",
        })
        self.reserve(self.shop_id, {
            "slot_id": self.slot["id"], "start": "12:30", "end": "14:00",
            "user_name": "루나", "cancel_pin": "3333",
        }, expect=409)

    def test_minutes_validation(self):
        base = {"slot_id": self.slot["id"], "user_name": "겨울달", "cancel_pin": "1111"}
        self.reserve(self.shop_id, {**base, "start": "10:00", "end": "14:00"}, expect=400)  # 한도 2시간 초과(240분)
        self.reserve(self.shop_id, {**base, "start": "13:30", "end": "14:30"}, expect=409)  # 슬롯 밖
        self.reserve(self.shop_id, {**base, "start": "10:00", "minutes": 45}, expect=400)  # 30분 단위 아님
        self.reserve(self.shop_id, {**base, "start": "10:00", "minutes": 150}, expect=400)  # 최대 2시간
        self.reserve(self.shop_id, {**base, "start": "10:15", "end": "10:45"}, expect=400)  # 30분 격자 아님
        self.reserve(self.shop_id, {**base, "start": "10:30", "end": "10:30"}, expect=400)  # 끝=시작

    def test_slot_ending_at_midnight_takes_last_block(self):
        self.open_slot(self.shop_id, date=self.tomorrow(), start="23:00", end="24:00")
        slot = [s for s in self.detail(self.shop_id)["slots"] if s["start"] == "23:00"][0]
        self.assertEqual(slot["blocks"][-1]["end"], "24:00")
        self.reserve(self.shop_id, {
            "slot_id": slot["id"], "start": "23:30", "end": "24:00",
            "user_name": "겨울달", "cancel_pin": "1111",
        })
        reservation = [s for s in self.detail(self.shop_id)["slots"] if s["start"] == "23:00"][0]["reservations"][0]
        self.assertEqual(reservation["end"], "24:00")
        self.assertEqual(reservation["minutes"], 30)

    def test_restore_keeps_30_minute_reservation(self):
        self.reserve(self.shop_id, {
            "slot_id": self.slot["id"], "start": "11:30", "end": "12:30",
            "user_name": "겨울달", "memo": "방패", "cancel_pin": "1111",
        })
        event = forge_events(self.channel)[-1]
        self.assertEqual(event["minutes"], 60)
        self.assertEqual(event["start"], "11:30")
        self.assertEqual(event["end"], "12:30")

        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot
        restored = self.state()["reservations"]
        reservation = list(restored.values())[0]
        self.assertEqual(reservation["minutes"], 60)
        slot = self.slot_now()
        blocked = [block["start"] for block in slot["blocks"] if block["state"] == "reserved"]
        self.assertEqual(blocked, ["11:30", "12:00"])

    def test_legacy_hours_only_log_still_restores(self):
        # 예전(1·2시간 시절) FORGE_LOG — minutes 없이 hours 만 있어도 그대로 풀린다.
        GW.FORGE_STATE.clear()
        state = GW.get_state(42)
        GW.apply_event(state, {
            "v": 2, "action": "shop_create", "id": 1, "name": "옛 대장간", "owner": "달빛",
            "type": "craft", "pin_hash": GW.hash_pin("1234"), "created_at": "2026-12-06 10:00",
        })
        GW.apply_event(state, {
            "v": 2, "action": "slot_open", "id": 1, "shop_id": 1, "date": self.tomorrow(),
            "start": "18:00", "end": "22:00", "comment": "", "created_at": "2026-12-06 10:00",
        })
        GW.apply_event(state, {
            "v": 2, "action": "reserve", "id": 1, "shop_id": 1, "kind": "craft", "slot_id": 1,
            "user_name": "겨울달", "memo": "", "start": "19:00", "hours": 2,
            "cancel_hash": GW.hash_pin("1111"), "created_at": "2026-12-06 10:01",
        })
        reservation = state["reservations"][1]
        self.assertEqual(GW.reservation_minutes(reservation), 120)
        blocks = GW.slot_blocks(state["slots"][1], [reservation])
        blocked = [block["start"] for block in blocks if block["state"] == "reserved"]
        self.assertEqual(blocked, ["19:00", "19:30", "20:00", "20:30"])

    def test_reservation_when_formats_half_hour_and_hours(self):
        state = {"slots": {1: {"date": "2026-12-08", "start": "13:00", "end": "18:00"}}, "items": {}}
        half = {"kind": "craft", "slot_id": 1, "start": "13:00", "minutes": 30}
        self.assertEqual(GW.reservation_when(state, half), "12/08(화) 13:00~13:30 (30분)")
        legacy = {"kind": "craft", "slot_id": 1, "start": "13:00", "hours": 1}
        self.assertEqual(GW.reservation_when(state, legacy), "12/08(화) 13:00~14:00 (1시간)")

    def test_owner_payload_lists_30_minute_reservations_in_time_order(self):
        self.reserve(self.shop_id, {
            "slot_id": self.slot["id"], "start": "12:00", "end": "12:30",
            "user_name": "겨울달", "cancel_pin": "1111",
        })
        self.reserve(self.shop_id, {
            "slot_id": self.slot["id"], "start": "10:30", "end": "11:30",
            "user_name": "하늘별", "cancel_pin": "2222",
        })
        owner = self.ok_json(self.post("/guild/api/shop/unlock", {"shop_id": self.shop_id, "pin": "1234"}))
        detail = owner["detail"]
        reservations = detail["slots"][0]["reservations"]
        self.assertEqual([r["start"] for r in reservations], ["10:30", "12:00"])
        self.assertEqual([r["duration"] for r in reservations], ["1시간", "30분"])
        order = [r for r in detail["reservations"] if r["kind"] == "craft"]
        self.assertEqual([r["start"] for r in order], ["10:30", "12:00"])  # 최근 예약이 먼저
        for row in order:
            self.assertIn("minutes", row)
            self.assertNotIn("cancel_hash", row)


# ---------------------------------------------------------------- 6. 물품 상점
class TestWeeklySchedule(WebTestCase):
    """📅 주간 스케줄 한 번에 열기 — 복수 날짜 일괄 slot_open · 겹침/과거 건너뜀 · 복원 왕복."""

    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop()["shop"]["id"]

    def week_dates(self, offset=1):
        """offset 주(0=이번 주, 1=다음 주)의 월~일 날짜 7개."""
        today = datetime.now(GW.KST).date()
        monday = today - timedelta(days=today.weekday())
        start = monday + timedelta(days=7 * offset)
        return [(start + timedelta(days=index)).strftime("%Y-%m-%d") for index in range(7)]

    def day(self, offset):
        return (datetime.now(GW.KST).date() + timedelta(days=offset)).strftime("%Y-%m-%d")

    def batch_open(self, *, dates=None, start="19:00", end="22:00", note="주간 제작",
                   pin="1234", shop_id=None, expect=200):
        return self.owner_action(shop_id or self.shop_id, "slot_batch_open", {
            "dates": self.week_dates(1)[:7] if dates is None else dates,
            "start": start, "end": end, "note": note,
        }, pin=pin, expect=expect)

    def rebuild(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

    # --- 복수 날짜 열기 ---
    def test_batch_opens_week_in_one_request(self):
        dates = self.week_dates(1)[:5]
        data = self.batch_open(dates=dates, start="19:00", end="22:00", note="저녁 제작")
        self.assertTrue(data["ok"])
        self.assertEqual([item["date"] for item in data["batch"]["opened"]], dates)
        self.assertEqual(data["batch"]["skipped"], [])
        self.assertIn("5일", data["message"])
        self.assertEqual(data["detail"]["shop"]["id"], self.shop_id)
        slots = self.detail(self.shop_id)["slots"]
        self.assertEqual([slot["date"] for slot in slots], dates)
        self.assertEqual({slot["comment"] for slot in slots}, {"저녁 제작"})
        for slot in slots:
            self.assertEqual((slot["start"], slot["end"]), ("19:00", "22:00"))
        events = forge_events(self.channel)
        self.assertEqual([event["action"] for event in events], ["shop_create"] + ["slot_open"] * 5)
        self.assertEqual(sorted(event["id"] for event in events if event["action"] == "slot_open"),
                         [1, 2, 3, 4, 5])
        self.assertEqual(self.state()["next_slot_id"], 6)

    def test_batch_skips_past_and_overlapping_dates(self):
        future = self.week_dates(1)
        self.open_slot(self.shop_id, date=future[1], start="10:00", end="12:00")
        past = self.day(-3)
        data = self.batch_open(dates=[past, future[1], future[2]], start="10:00", end="12:00")
        self.assertTrue(data["ok"])
        self.assertEqual([item["date"] for item in data["batch"]["opened"]], [future[2]])
        skipped = data["batch"]["skipped"]
        self.assertEqual(sorted(item["date"] for item in skipped), sorted([past, future[1]]))
        reasons = " ".join(item["reason"] for item in skipped)
        self.assertIn("지난 날짜", reasons)
        self.assertIn("겹치는 시간대", reasons)
        self.assertIn("1일 시간대를 열었습니다", data["message"])
        self.assertIn("2일은 건너뛰었습니다", data["message"])
        self.assertIn("12/", data["message"])
        # 열린 날짜만 상태·로그에 남는다
        self.assertEqual(len(self.detail(self.shop_id)["slots"]), 2)
        self.assertEqual(len([e for e in forge_events(self.channel) if e["action"] == "slot_open"]), 2)

    def test_batch_dedupes_same_date(self):
        date = self.week_dates(1)[0]
        data = self.batch_open(dates=[date, date, date])
        self.assertEqual([item["date"] for item in data["batch"]["opened"]], [date])
        self.assertEqual(len(self.detail(self.shop_id)["slots"]), 1)

    def test_batch_validation(self):
        self.batch_open(dates=[], expect=400)
        self.batch_open(dates=["2026-13-01"], expect=400)
        self.batch_open(dates=["내일"], expect=400)
        self.batch_open(dates=self.week_dates(1)[:2], start="22:00", end="21:00", expect=400)
        self.batch_open(dates=self.week_dates(1)[:2], start="10:00", end="10:30", expect=400)
        self.batch_open(dates=self.week_dates(1)[:2], start="08:00", end="22:00", expect=400)  # 12시간 초과
        too_many = [self.day(index) for index in range(1, 16)]
        response = self.batch_open(dates=too_many, expect=400)
        self.assertIn("14일", response["error"])
        self.assertEqual(self.state()["slots"], {})

    def test_batch_all_past_dates_is_rejected(self):
        response = self.batch_open(dates=[self.day(-2), self.day(-1)], expect=409)
        self.assertIn("지난 날짜", response["error"])
        self.assertEqual(self.state()["slots"], {})

    def test_batch_requires_owner_pin_and_craft_shop(self):
        self.batch_open(pin="9999", expect=403)
        goods = self.create_shop(name="달빛 상점", owner="루나", shop_type="goods", pin="4321")["shop"]["id"]
        response = self.batch_open(shop_id=goods, pin="4321", expect=400)
        self.assertIn("대장장이", response["error"])

    def test_batch_survives_restore(self):
        dates = self.week_dates(1)[:4]
        self.batch_open(dates=dates, start="18:00", end="20:00", note="복원 확인")
        self.open_slot(self.shop_id, date=dates[0], start="08:00", end="09:00", comment="아침")
        expected = copy.deepcopy(self.state())
        self.rebuild()
        restored = self.state()
        self.assertEqual(restored["slots"], expected["slots"])
        self.assertEqual(restored["next_slot_id"], expected["next_slot_id"])
        self.assertEqual(len(self.detail(self.shop_id)["slots"]), 5)

    def test_batch_persist_failure_leaves_state_unchanged(self):
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            self.guild._channel = None
            response = self.post("/guild/api/shop/action", {
                "shop_id": self.shop_id, "pin": "1234", "action": "slot_batch_open",
                "dates": self.week_dates(1)[:3], "start": "19:00", "end": "22:00",
            })
        finally:
            B.bot = real_bot
            self.guild._channel = self.channel
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.state()["slots"], {})
        self.assertEqual([e for e in forge_events(self.channel) if e["action"] == "slot_open"], [])

    # --- 이번 주 → 다음 주 복사 ---
    def this_week_open_days(self):
        today = datetime.now(GW.KST).date()
        monday = today - timedelta(days=today.weekday())
        return [(monday + timedelta(days=index)) for index in range(7)
                if (monday + timedelta(days=index)) >= today]

    def test_copy_week_opens_same_weekday_and_time_next_week(self):
        days = self.this_week_open_days()
        first = days[0].strftime("%Y-%m-%d")
        self.open_slot(self.shop_id, date=first, start="18:00", end="20:00", comment="이번 주")
        used = 1
        if len(days) > 1:
            last = days[-1].strftime("%Y-%m-%d")
            self.open_slot(self.shop_id, date=last, start="21:00", end="23:00", comment="이번 주 늦게")
            used = 2
        data = self.owner_action(self.shop_id, "slot_copy_week", {})
        opened = data["batch"]["opened"]
        self.assertEqual(len(opened), used)
        self.assertIn(f"{used}개 시간대", data["message"])
        expected = {}
        for day in days[:1] + days[1:][-1:]:
            target = (day + timedelta(days=7)).strftime("%Y-%m-%d")
            expected[target] = True
        self.assertEqual({item["date"] for item in opened}, set(expected))
        first_target = (days[0] + timedelta(days=7)).strftime("%Y-%m-%d")
        slot = [s for s in self.detail(self.shop_id)["slots"] if s["date"] == first_target][0]
        self.assertEqual((slot["start"], slot["end"]), ("18:00", "20:00"))
        self.assertEqual(slot["comment"], "이번 주")
        # 한 번 더 복사하면 이미 같은 시간대가 있어 열 것이 없다
        self.owner_action(self.shop_id, "slot_copy_week", {}, expect=409)

    def test_copy_week_without_this_week_slots_is_rejected(self):
        response = self.owner_action(self.shop_id, "slot_copy_week", {}, expect=409)
        self.assertIn("이번 주에 열린 시간대가 없습니다", response["error"])

    def test_copy_week_ignores_closed_slots(self):
        days = self.this_week_open_days()
        first = days[0].strftime("%Y-%m-%d")
        slot = self.open_slot(self.shop_id, date=first, start="18:00", end="20:00")["detail"]["slots"][0]
        self.owner_action(self.shop_id, "slot_close", {"slot_id": slot["id"]})
        response = self.owner_action(self.shop_id, "slot_copy_week", {}, expect=409)
        self.assertIn("이번 주에 열린 시간대가 없습니다", response["error"])

    def test_copy_week_skips_overlapping_targets(self):
        days = self.this_week_open_days()
        source = days[0].strftime("%Y-%m-%d")
        target = (days[0] + timedelta(days=7)).strftime("%Y-%m-%d")
        self.open_slot(self.shop_id, date=source, start="18:00", end="20:00")
        self.open_slot(self.shop_id, date=target, start="19:00", end="21:00")  # 다음 주에 이미 겹치는 시간
        if len(days) > 1:
            other = days[-1].strftime("%Y-%m-%d")
            self.open_slot(self.shop_id, date=other, start="21:00", end="23:00")
        if len(days) > 1:
            data = self.owner_action(self.shop_id, "slot_copy_week", {})
            self.assertEqual(len(data["batch"]["skipped"]), 1)
            self.assertIn("겹치는 시간대", data["batch"]["skipped"][0]["reason"])
            self.assertIn("1일 시간대를 열었습니다", data["message"])
        else:
            # 이번 주에 남은 날이 하루뿐이면(일요일) 복사할 날짜가 전부 겹친다 — 열 것 없이 건너뛴다.
            response = self.owner_action(self.shop_id, "slot_copy_week", {}, expect=409)
            self.assertIn("겹치는 시간대", response["error"])
            self.assertIn("열 수 있는 시간대가 없습니다", response["error"])


class TestSlotBlocks(WebTestCase):
    """🕒 주인 모드 30분 칸 켜기 — 연속 구간 병합 · 다중 날짜 · 겹침/검증 · 복원 왕복."""

    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop()["shop"]["id"]

    def day(self, offset):
        return (datetime.now(GW.KST).date() + timedelta(days=offset)).strftime("%Y-%m-%d")

    def week_dates(self, offset=1):
        today = datetime.now(GW.KST).date()
        monday = today - timedelta(days=today.weekday())
        start = monday + timedelta(days=7 * offset)
        return [(start + timedelta(days=index)).strftime("%Y-%m-%d") for index in range(7)]

    def this_week_open_days(self):
        today = datetime.now(GW.KST).date()
        monday = today - timedelta(days=today.weekday())
        return [(monday + timedelta(days=index)) for index in range(7)
                if (monday + timedelta(days=index)) >= today]

    def blocks_open(self, *, dates=None, blocks=None, note="저녁 제작", pin="1234",
                    shop_id=None, expect=200):
        return self.owner_action(shop_id or self.shop_id, "slot_blocks_open", {
            "dates": [self.day(1)] if dates is None else dates,
            "blocks": ["16:00", "16:30", "18:00", "18:30"] if blocks is None else blocks,
            "note": note,
        }, pin=pin, expect=expect)

    def slots_of(self, shop_id=None):
        return self.detail(shop_id or self.shop_id)["slots"]

    def rebuild(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

    # --- 병합 ---
    def test_merge_block_spans_helper(self):
        self.assertEqual(GW.merge_block_spans([960, 990, 1080, 1110]), [(960, 1020), (1080, 1140)])
        self.assertEqual(GW.merge_block_spans([990, 960, 960, 1080]), [(960, 1020), (1080, 1110)])
        self.assertEqual(GW.merge_block_spans([0]), [(0, 30)])
        self.assertEqual(GW.merge_block_spans([]), [])

    def test_two_gaps_open_as_two_slots_and_leave_gap_closed(self):
        data = self.blocks_open()
        self.assertTrue(data["ok"])
        slots = self.slots_of()
        self.assertEqual([(slot["start"], slot["end"]) for slot in slots],
                         [("16:00", "17:00"), ("18:00", "19:00")])
        self.assertNotIn("17:00", [slot["start"] for slot in slots])
        self.assertEqual({slot["comment"] for slot in slots}, {"저녁 제작"})
        self.assertEqual(data["batch"]["skipped"], [])
        self.assertIn("16:00~17:00", data["message"])
        self.assertIn("시간대 2개", data["message"])
        events = forge_events(self.channel)
        self.assertEqual([event["action"] for event in events], ["shop_create", "slot_open", "slot_open"])
        self.assertEqual(sorted((e["start"], e["end"]) for e in events if e["action"] == "slot_open"),
                         [("16:00", "17:00"), ("18:00", "19:00")])

    def test_same_grid_opens_on_every_selected_day(self):
        dates = self.week_dates(1)[:3]
        data = self.blocks_open(dates=dates)
        self.assertEqual(len(data["batch"]["opened"]), 6)
        self.assertEqual(data["batch"]["skipped"], [])
        self.assertIn("3일에", data["message"])
        slots = self.slots_of()
        self.assertEqual(sorted({slot["date"] for slot in slots}), dates)
        self.assertEqual(len(slots), 6)
        self.assertEqual({slot["start"] for slot in slots}, {"16:00", "18:00"})

    def test_different_grid_per_day_opens_every_day_in_one_go(self):
        """날짜마다 다른 칸을 골라도(화면은 칸 묶음마다 한 번씩 부른다) 고른 날 모두 열린다."""
        first, second = self.day(1), self.day(2)
        one = self.blocks_open(dates=[first], blocks=["16:00", "16:30", "18:00", "18:30"])
        two = self.blocks_open(dates=[second], blocks=["20:00", "20:30"])
        self.assertEqual(len(one["batch"]["opened"]), 2)
        self.assertEqual(len(two["batch"]["opened"]), 1)
        # 두 번째 호출이 첫 날 열어 둔 시간대를 지우지 않는다.
        slots = self.slots_of()
        self.assertEqual(
            sorted((slot["date"], slot["start"], slot["end"]) for slot in slots),
            sorted([(first, "16:00", "17:00"), (first, "18:00", "19:00"), (second, "20:00", "21:00")]),
        )

    def test_cells_work_late_evening_and_midnight(self):
        self.blocks_open(blocks=["23:00", "23:30"])
        slots = self.slots_of()
        self.assertEqual([(slot["start"], slot["end"]) for slot in slots], [("23:00", "24:00")])
        self.assertEqual(
            [[block["start"] for block in slot["blocks"]] for slot in slots],
            [["23:00", "23:30"]],
        )

    # --- 검증 ---
    def test_single_half_hour_cell_is_rejected(self):
        response = self.blocks_open(blocks=["16:00"], expect=400)
        self.assertIn("30분 한 칸", response["error"])
        self.assertEqual(self.state()["slots"], {})
        self.assertEqual([e for e in forge_events(self.channel) if e["action"] == "slot_open"], [])

    def test_validation_of_blocks_and_dates(self):
        self.blocks_open(blocks=[], expect=400)
        self.blocks_open(blocks=["16:15", "16:45"], expect=400)
        self.blocks_open(blocks=["24:00"], expect=400)
        self.blocks_open(blocks=["저녁"], expect=400)
        self.blocks_open(dates=["내일"], expect=400)
        too_many = [self.day(index) for index in range(1, 16)]
        response = self.blocks_open(dates=too_many, expect=400)
        self.assertIn("14일", response["error"])
        whole_day = [GW.fmt_minutes(begin) for begin in range(0, 14 * 60, 30)]
        response = self.blocks_open(blocks=whole_day, expect=400)
        self.assertIn("12시간", response["error"])
        self.assertEqual(self.state()["slots"], {})

    def test_overlapping_cells_are_skipped_with_reason(self):
        self.open_slot(self.shop_id, date=self.day(1), start="10:00", end="12:00")
        data = self.blocks_open(blocks=["10:00", "10:30", "13:00", "13:30"])
        self.assertEqual([(item["start"], item["end"]) for item in data["batch"]["opened"]],
                         [("13:00", "14:00")])
        self.assertEqual(len(data["batch"]["skipped"]), 1)
        self.assertIn("겹치는 시간대", data["batch"]["skipped"][0]["reason"])
        self.assertIn("건너뛰었습니다", data["message"])
        self.assertEqual(len(self.slots_of()), 2)

    def test_all_cells_overlapping_is_rejected(self):
        self.open_slot(self.shop_id, date=self.day(1), start="16:00", end="18:00")
        response = self.blocks_open(blocks=["16:00", "16:30"], expect=409)
        self.assertIn("열 수 있는 칸이 없습니다", response["error"])
        self.assertEqual(len(self.slots_of()), 1)

    def test_past_date_is_skipped(self):
        response = self.blocks_open(dates=[self.day(-2)], expect=409)
        self.assertIn("지난 날짜", response["error"])

    def test_requires_owner_pin_and_craft_shop(self):
        self.blocks_open(pin="9999", expect=403)
        goods = self.create_shop(name="달빛 상점", owner="루나", shop_type="goods", pin="4321")["shop"]["id"]
        response = self.blocks_open(shop_id=goods, pin="4321", expect=400)
        self.assertIn("대장장이", response["error"])

    # --- 기존 데이터·예약과의 호환 ---
    def test_restore_round_trip_and_booking_inside_spans(self):
        data = self.blocks_open()
        first = data["detail"]["slots"][0]
        self.reserve(self.shop_id, {
            "slot_id": first["id"], "start": "16:30", "end": "17:00", "minutes": 30,
            "user_name": "하늘별", "cancel_pin": "2222",
        })
        expected = copy.deepcopy(self.state())
        self.rebuild()
        self.assertEqual(self.state()["slots"], expected["slots"])
        detail = self.detail(self.shop_id)
        self.assertEqual(len(detail["slots"]), 2)
        booked = [slot for slot in detail["slots"] if slot["start"] == "16:00"][0]
        self.assertEqual([block["state"] for block in booked["blocks"]], ["free", "reserved"])
        self.assertEqual([r["start"] for r in booked["reservations"]], ["16:30"])

    def test_existing_slots_are_untouched(self):
        self.open_slot(self.shop_id, date=self.day(1), start="20:00", end="22:00", comment="기존")
        self.blocks_open(blocks=["16:00", "16:30"])
        slots = self.slots_of()
        self.assertEqual([(slot["start"], slot["end"], slot["comment"]) for slot in slots],
                         [("16:00", "17:00", "저녁 제작"), ("20:00", "22:00", "기존")])

    def test_copy_week_copies_every_span_of_a_day(self):
        source = self.this_week_open_days()[0]
        self.blocks_open(dates=[source.strftime("%Y-%m-%d")])
        data = self.owner_action(self.shop_id, "slot_copy_week", {})
        self.assertEqual(len(data["batch"]["opened"]), 2)
        target = (source + timedelta(days=7)).strftime("%Y-%m-%d")
        copied = [slot for slot in self.slots_of() if slot["date"] == target]
        self.assertEqual([(slot["start"], slot["end"]) for slot in copied],
                         [("16:00", "17:00"), ("18:00", "19:00")])


class TestSlotReopen(WebTestCase):
    """↩️ 실수로 닫은 시간대 다시 열기 — 마감 슬롯은 겹침 검사에서 빠진다."""

    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop()["shop"]["id"]

    def day(self, offset):
        return (datetime.now(GW.KST).date() + timedelta(days=offset)).strftime("%Y-%m-%d")

    def slot_of(self, *, start="16:00", date=None):
        date = date or self.day(1)
        return [slot for slot in self.detail(self.shop_id)["slots"]
                if slot["date"] == date and slot["start"] == start][0]

    def close(self, slot_id):
        return self.owner_action(self.shop_id, "slot_close", {"slot_id": slot_id})

    def reopen(self, slot_id, *, expect=200, pin="1234"):
        return self.owner_action(self.shop_id, "slot_reopen", {"slot_id": slot_id}, pin=pin, expect=expect)

    def rebuild(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

    def test_reopen_closed_slot_restores_booking(self):
        slot = self.open_slot(self.shop_id, date=self.day(1), start="16:00", end="18:00")["detail"]["slots"][0]
        self.close(slot["id"])
        self.assertTrue(self.slot_of()["closed"])
        data = self.reopen(slot["id"])
        self.assertIn("다시 열었습니다", data["message"])
        slot = self.slot_of()
        self.assertFalse(slot["closed"])
        self.assertEqual({block["state"] for block in slot["blocks"]}, {"free"})
        events = [event for event in forge_events(self.channel) if event["action"] in ("slot_close", "slot_reopen")]
        self.assertEqual([event["action"] for event in events], ["slot_close", "slot_reopen"])
        self.assertEqual(events[-1]["id"], slot["id"])
        # 복원 뒤에도 다시 열린 상태로 남는다
        self.rebuild()
        self.assertFalse(self.slot_of()["closed"])

    def test_reopen_needs_owner_pin(self):
        slot = self.open_slot(self.shop_id, date=self.day(1), start="16:00", end="18:00")["detail"]["slots"][0]
        self.close(slot["id"])
        self.reopen(slot["id"], pin="9999", expect=403)
        self.assertTrue(self.slot_of()["closed"])

    def test_reopen_open_slot_is_rejected(self):
        slot = self.open_slot(self.shop_id, date=self.day(1))["detail"]["slots"][0]
        response = self.reopen(slot["id"], expect=409)
        self.assertIn("이미 열려 있는", response["error"])

    def test_reopen_checks_overlap_with_open_slots(self):
        slot = self.open_slot(self.shop_id, date=self.day(1), start="16:00", end="18:00")["detail"]["slots"][0]
        self.close(slot["id"])
        # 마감 위에 새로 16:00~17:00 를 연 뒤, 닫아 둔 16:00~18:00 을 다시 열면 겹친다
        self.open_slot(self.shop_id, date=self.day(1), start="16:00", end="17:00")
        response = self.reopen(slot["id"], expect=409)
        self.assertIn("겹치는 시간대가 이미 열려 있습니다", response["error"])
        self.assertTrue(self.slot_of()["closed"])

    def test_past_closed_slot_cannot_be_reopened(self):
        state = self.state()
        shop = state["shops"][self.shop_id]
        past = "2026-01-05"
        GW.apply_event(state, {
            "v": 2, "action": "slot_open", "id": 90, "shop_id": self.shop_id,
            "date": past, "start": "16:00", "end": "17:00", "comment": "", "created_at": "",
        })
        GW.apply_event(state, {"v": 2, "action": "slot_close", "id": 90, "shop_id": self.shop_id})
        with self.assertRaises(GW.ForgeError) as ctx:
            GW.build_slot_reopen(state, shop, {"slot_id": 90}, today=self.day(0))
        self.assertIn("지난 날짜", ctx.exception.message)

    def test_closed_slot_never_blocks_new_opening(self):
        slot = self.open_slot(self.shop_id, date=self.day(1), start="16:00", end="18:00")["detail"]["slots"][0]
        self.close(slot["id"])
        data = self.owner_action(self.shop_id, "slot_open", {
            "date": self.day(1), "start": "16:00", "end": "17:00", "comment": "새로 연 시간",
        })
        self.assertTrue(data["ok"])
        slots = self.detail(self.shop_id)["slots"]
        self.assertEqual(sorted((slot["start"], slot["end"], slot["closed"]) for slot in slots),
                         [("16:00", "17:00", False), ("16:00", "18:00", True)])

    def test_block_toggle_can_open_over_closed_slot(self):
        slot = self.open_slot(self.shop_id, date=self.day(1), start="20:00", end="22:00")["detail"]["slots"][0]
        self.close(slot["id"])
        data = self.owner_action(self.shop_id, "slot_blocks_open", {
            "dates": [self.day(1)], "blocks": ["20:00", "20:30"], "note": "마감 위에 다시",
        })
        self.assertEqual([(item["start"], item["end"]) for item in data["batch"]["opened"]],
                         [("20:00", "21:00")])
        slots = self.detail(self.shop_id)["slots"]
        self.assertEqual(sorted((slot["start"], slot["end"], slot["closed"]) for slot in slots),
                         [("20:00", "21:00", False), ("20:00", "22:00", True)])


class TestGoodsShop(WebTestCase):
    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop(name="달빛 요리·물약 상점", owner="루나", shop_type="goods", pin="4321")["shop"]["id"]

    def test_item_add_and_validation(self):
        data = self.add_item(self.shop_id, pin="4321")
        self.assertEqual(data["detail"]["items"][0]["stock"], 5)
        self.add_item(self.shop_id, pin="4321", stock=0, expect=400)
        self.add_item(self.shop_id, pin="4321", category="무기", expect=400)
        self.add_item(self.shop_id, pin="4321", name="", expect=400)
        self.open_slot(self.shop_id, pin="4321", expect=400)  # 물품 상점은 시간대 없음

    def test_reserve_decrements_stock(self):
        self.add_item(self.shop_id, pin="4321", stock=5)
        item = self.detail(self.shop_id)["items"][0]
        data = self.reserve(self.shop_id, {"item_id": item["id"], "qty": 2, "user_name": "겨울달",
                                           "memo": "", "cancel_pin": "1111", "item_name": item["name"]})
        self.assertIn("2개", data["message"])
        item = self.detail(self.shop_id)["items"][0]
        self.assertEqual(item["stock"], 3)
        self.assertEqual(item["reserved"], 2)

    def test_over_stock_rejected(self):
        self.add_item(self.shop_id, pin="4321", stock=2)
        item = self.detail(self.shop_id)["items"][0]
        response = self.post("/guild/api/reserve", {
            "shop_id": self.shop_id, "item_id": item["id"], "qty": 3,
            "user_name": "겨울달", "cancel_pin": "1111",
        })
        self.assertEqual(response.status_code, 409)
        self.assertIn("남은 수량", response.get_json()["error"])
        self.assertEqual(self.detail(self.shop_id)["items"][0]["stock"], 2)

    def test_cancel_restores_stock(self):
        self.add_item(self.shop_id, pin="4321", stock=5)
        item = self.detail(self.shop_id)["items"][0]
        self.reserve(self.shop_id, {"item_id": item["id"], "qty": 3, "user_name": "겨울달", "cancel_pin": "1111"})
        reservation = self.detail(self.shop_id)["reservations"][0]
        self.assertEqual(self.detail(self.shop_id)["items"][0]["stock"], 2)
        self.ok_json(self.post("/guild/api/cancel", {"id": reservation["id"], "pin": "1111"}))
        self.assertEqual(self.detail(self.shop_id)["items"][0]["stock"], 5)

    def test_sold_out(self):
        self.add_item(self.shop_id, pin="4321", stock=1)
        item = self.detail(self.shop_id)["items"][0]
        self.reserve(self.shop_id, {"item_id": item["id"], "qty": 1, "user_name": "겨울달", "cancel_pin": "1111"})
        self.assertEqual(self.detail(self.shop_id)["items"][0]["stock"], 0)
        self.reserve(self.shop_id, {"item_id": item["id"], "qty": 1, "user_name": "하늘별", "cancel_pin": "2222"}, expect=409)
        self.add_item(self.shop_id, pin="4321", name="별빛 쿠키")
        cookie = [i for i in self.detail(self.shop_id)["items"] if i["name"] == "별빛 쿠키"][0]
        self.owner_action(self.shop_id, "item_update", {"item_id": cookie["id"], "active": False}, pin="4321")
        self.reserve(self.shop_id, {"item_id": cookie["id"], "qty": 1, "user_name": "하늘별", "cancel_pin": "2222"}, expect=409)

    def test_owner_updates_stock(self):
        self.add_item(self.shop_id, pin="4321", stock=5)
        item = self.detail(self.shop_id)["items"][0]
        self.owner_action(self.shop_id, "item_update", {"item_id": item["id"], "stock": 12}, pin="4321")
        self.assertEqual(self.detail(self.shop_id)["items"][0]["stock"], 12)
        self.owner_action(self.shop_id, "item_update", {"item_id": item["id"], "stock": -1}, pin="4321", expect=400)
        self.owner_action(self.shop_id, "item_update", {"item_id": item["id"]}, pin="4321", expect=400)

    def test_item_update_requires_owner(self):
        self.add_item(self.shop_id, pin="4321")
        item = self.detail(self.shop_id)["items"][0]
        self.owner_action(self.shop_id, "item_update", {"item_id": item["id"], "stock": 1}, pin="0000", expect=403)

    def test_sold_out_items_sink_below_on_sale_items(self):
        """물품 목록은 판매 중(재고>0)이 위로, 품절(재고 0·주인이 감춤)이 아래로 — 각 그룹 안 순서는 그대로."""
        self.add_item(self.shop_id, pin="4321", name="가을 차", category="기타", stock=3)
        self.add_item(self.shop_id, pin="4321", name="달빛 물약", category="물약", stock=2)
        self.add_item(self.shop_id, pin="4321", name="품절 쿠키", category="요리", stock=1)
        self.add_item(self.shop_id, pin="4321", name="숨긴 빵", category="요리", stock=5)
        items = {item["name"]: item for item in self.detail(self.shop_id)["items"]}
        self.owner_action(self.shop_id, "item_update",
                          {"item_id": items["품절 쿠키"]["id"], "stock": 0}, pin="4321")
        self.owner_action(self.shop_id, "item_update",
                          {"item_id": items["숨긴 빵"]["id"], "active": False}, pin="4321")

        detail = self.detail(self.shop_id)
        names = [item["name"] for item in detail["items"]]
        # 판매 중끼리는 분류·이름 순서, 품절끼리도 분류·이름 순서(기존 정렬 그대로).
        self.assertEqual(names, ["가을 차", "달빛 물약", "숨긴 빵", "품절 쿠키"])
        on_sale = [item["active"] and item["stock"] > 0 for item in detail["items"]]
        self.assertEqual(on_sale, [True, True, False, False])

    def test_item_that_sells_out_moves_below(self):
        """마지막 하나까지 팔린 물품은 품절로 카드가 아래로 내려간다(예약은 계속 물품 ID 로)."""
        self.add_item(self.shop_id, pin="4321", name="달빛 물약", category="물약", stock=1)
        self.add_item(self.shop_id, pin="4321", name="가을 차", category="기타", stock=3)
        self.assertEqual([item["name"] for item in self.detail(self.shop_id)["items"]],
                         ["가을 차", "달빛 물약"])
        potion = [item for item in self.detail(self.shop_id)["items"] if item["name"] == "달빛 물약"][0]
        self.reserve(self.shop_id, {"item_id": potion["id"], "qty": 1, "user_name": "겨울달", "cancel_pin": "1111"})
        detail = self.detail(self.shop_id)
        self.assertEqual([item["name"] for item in detail["items"]], ["가을 차", "달빛 물약"])
        self.assertEqual((detail["items"][-1]["name"], detail["items"][-1]["stock"]), ("달빛 물약", 0))
        # 정렬이 바뀌어도 물품 ID 로 다시 채우면 재고가 돌아온다.
        reservation = detail["reservations"][0]
        self.ok_json(self.post("/guild/api/cancel", {"id": reservation["id"], "pin": "1111"}))
        self.assertEqual([item["name"] for item in self.detail(self.shop_id)["items"]],
                         ["가을 차", "달빛 물약"])

    def test_cross_shop_item_is_rejected(self):
        self.add_item(self.shop_id, pin="4321")
        item = self.detail(self.shop_id)["items"][0]
        craft = self.create_shop()["shop"]["id"]
        self.owner_action(craft, "item_add", {"name": "도끼", "category": "기타", "stock": 1}, pin="1234", expect=400)
        self.assertEqual(self.owner_action(craft, "slot_close", {"slot_id": item["id"]}, pin="1234", expect=404)["error"], "이 상점의 시간대가 아닙니다.")


# ---------------------------------------------------------------- 5-b. 물품 수정·삭제
class TestItemEditDelete(WebTestCase):
    """물품 수정(이름·분류·가격·설명·수량)과 삭제 — 주인 PIN · FORGE_LOG 복원."""

    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop(name="달빛 요리·물약 상점", owner="루나", shop_type="goods", pin="4321")["shop"]["id"]

    def restore(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot
        return self.state()

    def item(self, name=None):
        items = self.detail(self.shop_id)["items"]
        if name is None:
            return items[0]
        return [i for i in items if i["name"] == name][0]

    def test_owner_edits_name_category_price_desc_and_stock(self):
        self.add_item(self.shop_id, pin="4321")
        item = self.item()
        data = self.owner_action(self.shop_id, "item_update", {
            "item_id": item["id"], "name": "별빛 회복 물약", "category": "요리",
            "price": "5,000골드", "desc": "HP 100 회복", "stock": 9,
        }, pin="4321")
        self.assertIn("바꿨", data["message"])
        edited = self.item()
        self.assertEqual(edited["id"], item["id"])
        self.assertEqual(edited["name"], "별빛 회복 물약")
        self.assertEqual(edited["category"], "요리")
        self.assertEqual(edited["price"], "5,000골드")
        self.assertEqual(edited["desc"], "HP 100 회복")
        self.assertEqual(edited["stock"], 9)
        event = forge_events(self.channel)[-1]
        self.assertEqual(event["action"], "item_update")
        self.assertEqual(event["category"], "요리")

    def test_item_price_and_desc_allow_longer_text(self):
        long_price = "가" * 100
        long_desc = "나" * 500
        self.add_item(self.shop_id, pin="4321", price=long_price, desc=long_desc)
        item = self.item()
        self.assertEqual(item["price"], long_price)
        self.assertEqual(item["desc"], long_desc)
        self.owner_action(self.shop_id, "item_update", {
            "item_id": item["id"], "price": "다" * 100, "desc": "라" * 500,
        }, pin="4321")
        edited = self.item()
        self.assertEqual(edited["price"], "다" * 100)
        self.assertEqual(edited["desc"], "라" * 500)
        self.add_item(self.shop_id, pin="4321", price="가" * 101, expect=400)
        self.add_item(self.shop_id, pin="4321", desc="나" * 501, expect=400)

    def test_item_update_validation(self):
        self.add_item(self.shop_id, pin="4321")
        item = self.item()
        self.owner_action(self.shop_id, "item_update", {"item_id": item["id"], "category": "무기"}, pin="4321", expect=400)
        self.owner_action(self.shop_id, "item_update", {"item_id": item["id"], "name": ""}, pin="4321", expect=400)
        self.owner_action(self.shop_id, "item_update", {"item_id": item["id"], "stock": 1000}, pin="4321", expect=400)
        self.owner_action(self.shop_id, "item_update", {"item_id": 99999, "stock": 1}, pin="4321", expect=404)
        edited = self.item()
        self.assertEqual(edited["name"], "달빛 회복 물약")
        self.assertEqual(edited["category"], "물약")

    def test_item_update_needs_owner_pin(self):
        self.add_item(self.shop_id, pin="4321")
        item = self.item()
        self.owner_action(self.shop_id, "item_update", {"item_id": item["id"], "name": "몰래 바꾸기"}, pin="0000", expect=403)
        self.assertEqual(self.item()["name"], "달빛 회복 물약")

    def test_owner_deletes_item(self):
        self.add_item(self.shop_id, name="달빛 회복 물약", pin="4321")
        self.add_item(self.shop_id, name="별빛 쿠키", pin="4321")
        target = self.item("달빛 회복 물약")
        data = self.owner_action(self.shop_id, "item_delete", {"item_id": target["id"]}, pin="4321")
        self.assertIn("삭제", data["message"])
        names = [i["name"] for i in self.detail(self.shop_id)["items"]]
        self.assertEqual(names, ["별빛 쿠키"])
        self.assertNotIn(target["id"], self.state()["items"])
        event = forge_events(self.channel)[-1]
        self.assertEqual(event["action"], "item_delete")
        self.assertEqual(event["v"], 2)
        self.assertEqual(event["id"], target["id"])
        self.assertEqual(event["shop_id"], self.shop_id)
        self.assertEqual(event["name"], "달빛 회복 물약")
        self.assertEqual(self.ok_json(self.client.get("/guild/api/shops"))["shops"][0]["items"], 1)

    def test_item_delete_requires_owner_pin(self):
        self.add_item(self.shop_id, pin="4321")
        item = self.item()
        self.owner_action(self.shop_id, "item_delete", {"item_id": item["id"]}, pin="0000", expect=403)
        self.assertEqual(len(self.state()["items"]), 1)

    def test_item_delete_blocked_by_active_reservation(self):
        self.add_item(self.shop_id, stock=5, pin="4321")
        item = self.item()
        self.reserve(self.shop_id, {"item_id": item["id"], "qty": 2, "user_name": "겨울달", "cancel_pin": "1111"})
        response = self.post("/guild/api/shop/action", {
            "shop_id": self.shop_id, "pin": "4321", "action": "item_delete", "item_id": item["id"],
        })
        self.assertEqual(response.status_code, 409)
        self.assertIn("예약", response.get_json()["error"])
        self.assertEqual(len(self.state()["items"]), 1)
        # 예약을 취소하면 삭제된다
        reservation = self.detail(self.shop_id)["reservations"][0]
        self.ok_json(self.post("/guild/api/cancel", {"id": reservation["id"], "pin": "1111"}))
        self.owner_action(self.shop_id, "item_delete", {"item_id": item["id"]}, pin="4321")
        self.assertEqual(self.state()["items"], {})

    def test_item_delete_keeps_finished_reservation_history(self):
        self.add_item(self.shop_id, stock=5, pin="4321")
        item = self.item()
        self.reserve(self.shop_id, {"item_id": item["id"], "qty": 2, "user_name": "겨울달", "cancel_pin": "1111"})
        reservation = self.detail(self.shop_id)["reservations"][0]
        self.owner_action(self.shop_id, "reservation_done", {"reservation_id": reservation["id"]}, pin="4321")
        self.owner_action(self.shop_id, "item_delete", {"item_id": item["id"]}, pin="4321")
        owner_view = GW.shop_detail_payload(copy.deepcopy(self.state()), self.shop_id, owner=True)
        history = owner_view["reservations"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "done")
        self.assertEqual(history[0]["item_name"], "")
        self.assertEqual(history[0]["qty"], 2)

    def test_item_delete_cross_shop_item_is_rejected(self):
        self.add_item(self.shop_id, pin="4321")
        other = self.create_shop(name="다른 물품 상점", shop_type="goods", pin="5555")["shop"]["id"]
        item = self.item()
        self.owner_action(other, "item_delete", {"item_id": item["id"]}, pin="5555", expect=404)
        self.assertEqual(len(self.state()["items"]), 1)

    def test_item_delete_on_craft_shop_is_rejected(self):
        craft = self.create_shop()["shop"]["id"]
        self.owner_action(craft, "item_delete", {"item_id": 1}, pin="1234", expect=400)

    def test_item_delete_survives_restore(self):
        self.add_item(self.shop_id, name="달빛 회복 물약", pin="4321")
        self.add_item(self.shop_id, name="별빛 쿠키", pin="4321")
        target = self.item("달빛 회복 물약")
        self.owner_action(self.shop_id, "item_delete", {"item_id": target["id"]}, pin="4321")
        expected_next = self.state()["next_item_id"]
        restored = self.restore()
        self.assertNotIn(target["id"], restored["items"])
        self.assertEqual([i["name"] for i in restored["items"].values()], ["별빛 쿠키"])
        self.assertEqual(restored["next_item_id"], expected_next)
        self.assertEqual([i["name"] for i in self.detail(self.shop_id)["items"]], ["별빛 쿠키"])

    def test_item_edit_survives_restore(self):
        self.add_item(self.shop_id, pin="4321")
        item = self.item()
        self.owner_action(self.shop_id, "item_update", {
            "item_id": item["id"], "name": "별빛 회복 물약", "category": "기타",
            "price": "7,000골드", "desc": "MP 50 회복", "stock": 3, "active": False,
        }, pin="4321")
        expected = copy.deepcopy(self.state()["items"])
        restored = self.restore()
        self.assertEqual(restored["items"], expected)
        self.assertEqual(restored["items"][item["id"]]["category"], "기타")
        self.assertFalse(restored["items"][item["id"]]["active"])
        self.assertEqual(restored["items"][item["id"]]["stock"], 3)


# ---------------------------------------------------------------- 6-b. 상점 삭제
class TestShopDelete(WebTestCase):
    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop()["shop"]["id"]

    def test_owner_deletes_empty_shop(self):
        data = self.owner_action(self.shop_id, "shop_delete")
        self.assertIn("삭제", data["message"])
        self.assertEqual(self.ok_json(self.client.get("/guild/api/shops"))["count"], 0)
        self.assertEqual(self.state()["shops"], {})
        events = forge_events(self.channel)
        self.assertEqual(events[-1]["action"], "shop_delete")
        self.assertEqual(events[-1]["v"], 2)
        self.assertEqual(self.client.get("/guild/api/shop?id=" + str(self.shop_id)).status_code, 404)

    def test_delete_cascades_slots_and_items(self):
        goods = self.create_shop(name="물품 상점", shop_type="goods", pin="4321")["shop"]["id"]
        self.open_slot(self.shop_id)
        self.add_item(goods, pin="4321")
        self.owner_action(self.shop_id, "shop_delete")
        self.owner_action(goods, "shop_delete", pin="4321")
        state = self.state()
        self.assertEqual(state["shops"], {})
        self.assertEqual(state["slots"], {})
        self.assertEqual(state["items"], {})

    def test_delete_blocked_by_active_reservation(self):
        self.open_slot(self.shop_id)
        slot = self.detail(self.shop_id)["slots"][0]
        self.reserve(self.shop_id, {"slot_id": slot["id"], "start": "18:00", "hours": 1,
                                    "user_name": "겨울달", "cancel_pin": "1111"})
        response = self.post("/guild/api/shop/action", {
            "shop_id": self.shop_id, "pin": "1234", "action": "shop_delete",
        })
        self.assertEqual(response.status_code, 409)
        self.assertIn("진행 중인 예약", response.get_json()["error"])
        self.assertEqual(len(self.state()["shops"]), 1)
        # 예약을 취소한 뒤에는 삭제된다
        reservation = self.detail(self.shop_id)["slots"][0]["reservations"][0]
        self.ok_json(self.post("/guild/api/cancel", {"id": reservation["id"], "pin": "1111"}))
        self.owner_action(self.shop_id, "shop_delete")

    def test_delete_requires_owner_pin(self):
        self.assertEqual(self.owner_action(self.shop_id, "shop_delete", pin="0000", expect=403)["error"],
                         "상점 비밀번호가 올바르지 않습니다.")
        self.assertEqual(len(self.state()["shops"]), 1)

    def test_admin_can_delete_shop(self):
        self.ok_json(self.post("/guild/api/admin", {"action": "shop_delete", "pin": "7788", "shop_id": self.shop_id}))
        self.assertEqual(self.state()["shops"], {})
        other = self.create_shop(name="다른 상점")["shop"]["id"]
        self.assertEqual(self.post("/guild/api/admin", {"action": "shop_delete", "pin": "0000", "shop_id": other}).status_code, 403)
        self.assertEqual(self.post("/guild/api/admin", {"action": "shop_delete", "pin": "7788", "shop_id": 999}).status_code, 404)

    def test_delete_survives_restore(self):
        self.open_slot(self.shop_id)
        keep = self.create_shop(name="남는 상점", pin="4321")["shop"]["id"]
        self.owner_action(self.shop_id, "shop_delete")
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot
        state = self.state()
        self.assertNotIn(self.shop_id, state["shops"])
        self.assertIn(keep, state["shops"])
        self.assertEqual(state["slots"], {})


# ---------------------------------------------------------------- 7. 관리진
class TestShopPin(WebTestCase):
    """📌 상점 상단 고정 — 관리진 PIN · 목록 정렬 · FORGE_LOG 복원."""

    def setUp(self):
        super().setUp()
        self.first = self.create_shop(name="첫 상점")["shop"]["id"]
        self.second = self.create_shop(name="둘째 상점", owner="루나", pin="4321")["shop"]["id"]

    def order(self):
        return [shop["id"] for shop in self.ok_json(self.client.get("/guild/api/shops"))["shops"]]

    def rebuild(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

    def test_pinned_shop_goes_to_top(self):
        self.assertEqual(self.order(), [self.second, self.first])  # 기본: 최근에 연 상점 먼저
        shops = self.ok_json(self.client.get("/guild/api/shops"))["shops"]
        self.assertFalse(any(shop["pinned"] for shop in shops))
        self.assertFalse(self.detail(self.first)["shop"]["pinned"])
        data = self.ok_json(self.admin_post("shop_pin", shop_id=self.first, pinned=True))
        self.assertTrue(data["shop"]["pinned"])
        self.assertEqual(self.order(), [self.first, self.second])
        shops = self.ok_json(self.client.get("/guild/api/shops"))["shops"]
        self.assertTrue(shops[0]["pinned"])
        self.assertFalse(shops[1]["pinned"])
        events = forge_events(self.channel)
        self.assertEqual(events[-1]["action"], "shop_pin")
        self.assertEqual(events[-1]["id"], self.first)
        self.assertTrue(events[-1]["pinned"])

    def test_unpin_restores_original_order(self):
        self.ok_json(self.admin_post("shop_pin", shop_id=self.first, pinned=True))
        self.assertEqual(self.order(), [self.first, self.second])
        data = self.ok_json(self.admin_post("shop_pin", shop_id=self.first, pinned=False))
        self.assertFalse(data["shop"]["pinned"])
        self.assertEqual(self.order(), [self.second, self.first])
        self.assertEqual(forge_events(self.channel)[-1]["pinned"], False)

    def test_pin_toggle_is_rejected_when_already_in_that_state(self):
        response = self.admin_post("shop_pin", shop_id=self.first, pinned=False)
        self.assertEqual(response.status_code, 409)
        self.ok_json(self.admin_post("shop_pin", shop_id=self.first, pinned=True))
        self.assertEqual(self.admin_post("shop_pin", shop_id=self.first, pinned=True).status_code, 409)

    def test_pin_requires_admin_pin(self):
        self.assertEqual(self.admin_post("shop_pin", pin="0000", shop_id=self.first, pinned=True).status_code, 403)
        response = self.post("/guild/api/admin", {"action": "shop_pin", "shop_id": self.first, "pinned": True})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.order(), [self.second, self.first])
        self.assertEqual(self.admin_post("shop_pin", shop_id=999, pinned=True).status_code, 404)

    def test_pinned_flag_survives_restore(self):
        self.ok_json(self.admin_post("shop_pin", shop_id=self.first, pinned=True))
        expected = copy.deepcopy(self.state())
        self.rebuild()
        restored = self.state()
        self.assertEqual(restored["shops"], expected["shops"])
        self.assertTrue(restored["shops"][self.first]["pinned"])
        self.assertEqual(self.order(), [self.first, self.second])
        self.assertTrue(self.detail(self.first)["shop"]["pinned"])

    def test_two_pinned_shops_stack_by_id(self):
        self.ok_json(self.admin_post("shop_pin", shop_id=self.first, pinned=True))
        self.ok_json(self.admin_post("shop_pin", shop_id=self.second, pinned=True))
        self.assertEqual(self.order(), [self.second, self.first])
        self.ok_json(self.admin_post("shop_pin", shop_id=self.second, pinned=False))
        self.assertEqual(self.order(), [self.first, self.second])

    def test_delete_of_pinned_shop_keeps_other_order(self):
        third = self.create_shop(name="세 번째 상점", pin="2468")["shop"]["id"]
        self.ok_json(self.admin_post("shop_pin", shop_id=self.first, pinned=True))
        self.assertEqual(self.order(), [self.first, third, self.second])
        self.ok_json(self.admin_post("shop_delete", shop_id=self.first))
        self.assertEqual(self.order(), [third, self.second])
        self.assertEqual(self.client.get("/guild/api/shop?id=" + str(self.first)).status_code, 404)


class TestShopNotice(WebTestCase):
    """📢 상점별 공지사항 — 주인(상점 PIN)·관리진 PIN 으로 작성·수정·삭제, 목록·상세 노출, FORGE_LOG 복원."""

    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop(name="쨈스대장간", owner="달빛", shop_type="craft", pin="1234")["shop"]["id"]

    def notice_post(self, notice, *, shop_id=None, pin="1234", admin_pin=None, expect=200, include_notice=True):
        body = {}
        if include_notice:
            body["notice"] = notice
        if admin_pin is not None:
            body["admin_pin"] = admin_pin
        elif pin is not None:
            body["pin"] = pin
        response = self.post("/guild/api/shops/%s/notice" % (shop_id if shop_id is not None else self.shop_id), body)
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    def listed_notice(self, shop_id=None):
        shops = self.ok_json(self.client.get("/guild/api/shops"))["shops"]
        return [shop for shop in shops if shop["id"] == (shop_id if shop_id is not None else self.shop_id)][0]["notice"]

    def rebuild(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

    # 기본 상태 ---------------------------------------------------------
    def test_new_shop_has_empty_notice(self):
        self.assertEqual(self.detail(self.shop_id)["shop"]["notice"], "")
        self.assertEqual(self.listed_notice(), "")

    # 작성·수정·삭제 ------------------------------------------------------
    def test_owner_writes_notice(self):
        data = self.notice_post("이번 주 토요일은 휴점합니다.")
        self.assertEqual(data["message"], "상점 공지를 저장했습니다.")
        self.assertEqual(data["event"]["action"], "set_shop_notice")
        self.assertEqual(data["detail"]["shop"]["notice"], "이번 주 토요일은 휴점합니다.")
        self.assertEqual(self.detail(self.shop_id)["shop"]["notice"], "이번 주 토요일은 휴점합니다.")
        self.assertEqual(self.listed_notice(), "이번 주 토요일은 휴점합니다.")

    def test_owner_edits_notice(self):
        self.notice_post("첫 공지")
        self.notice_post("두 번째 공지")
        self.assertEqual(self.detail(self.shop_id)["shop"]["notice"], "두 번째 공지")
        self.assertEqual(self.listed_notice(), "두 번째 공지")

    def test_empty_string_deletes_notice(self):
        self.notice_post("지울 공지")
        data = self.notice_post("")
        self.assertEqual(data["message"], "상점 공지를 지웠습니다.")
        self.assertEqual(self.detail(self.shop_id)["shop"]["notice"], "")
        self.assertEqual(self.listed_notice(), "")

    def test_whitespace_only_notice_counts_as_delete(self):
        self.notice_post("지울 공지")
        self.notice_post("   \n\n  ")
        self.assertEqual(self.detail(self.shop_id)["shop"]["notice"], "")

    def test_line_breaks_are_kept_and_spaces_trimmed(self):
        raw = "  첫 줄  \r\n\r\n   둘째 줄  \n\n\n\n   셋째 줄  "
        self.notice_post(raw)
        notice = self.detail(self.shop_id)["shop"]["notice"]
        self.assertEqual(notice, "첫 줄\n\n둘째 줄\n\n셋째 줄")
        self.assertIn("\n", notice)

    def test_notice_length_limit(self):
        self.notice_post("가" * 500)
        self.assertEqual(len(self.detail(self.shop_id)["shop"]["notice"]), 500)
        self.notice_post("가" * 501, expect=400)
        self.assertEqual(len(self.detail(self.shop_id)["shop"]["notice"]), 500)

    # 권한 ---------------------------------------------------------------
    def test_wrong_or_missing_pin_is_refused(self):
        self.assertEqual(self.notice_post("침입 공지", pin="9999", expect=403)["error"], "상점 비밀번호가 올바르지 않습니다.")
        self.assertEqual(self.notice_post("침입 공지", pin=None, expect=403)["error"], "상점 비밀번호 또는 관리진 PIN이 필요합니다.")
        self.assertEqual(self.notice_post("침입 공지", pin="12", expect=403)["error"], "상점 비밀번호 또는 관리진 PIN이 필요합니다.")
        self.assertEqual(self.detail(self.shop_id)["shop"]["notice"], "")

    def test_other_shop_pin_cannot_edit(self):
        other = self.create_shop(name="달빛 상점", owner="루나", shop_type="goods", pin="4321")["shop"]["id"]
        self.notice_post("남의 상점 공지", pin="4321", expect=403)
        self.assertEqual(self.detail(other)["shop"]["notice"], "")

    def test_admin_pin_can_edit_any_shop_notice(self):
        data = self.notice_post("관리진 공지", admin_pin="7788")
        self.assertEqual(data["detail"]["shop"]["notice"], "관리진 공지")
        # 관리진 응답 상세는 주인 전용 값(디스코드 ID)을 내려 주지 않는다.
        self.assertEqual(data["detail"]["shop"]["owner_discord_id"], "")
        self.assertEqual(self.notice_post("틀린 관리진", admin_pin="0000", expect=403)["error"], "관리진 PIN이 올바르지 않습니다.")

    def test_missing_shop_is_404(self):
        self.assertEqual(self.notice_post("공지", shop_id=999, expect=404)["error"], "상점을 찾을 수 없습니다.")

    def test_missing_notice_field_is_400(self):
        response = self.post("/guild/api/shops/%s/notice" % self.shop_id, {"pin": "1234"})
        self.assertEqual(response.status_code, 400)

    def test_csrf_is_required(self):
        response = self.client.post(
            "/guild/api/shops/%s/notice" % self.shop_id,
            json={"pin": "1234", "notice": "공지"},
        )
        self.assertEqual(response.status_code, 403)

    # 복원 ---------------------------------------------------------------
    def test_notice_survives_forge_log_restore(self):
        self.notice_post("복원될 공지\n둘째 줄")
        events = forge_events(self.channel)
        self.assertEqual([event["action"] for event in events], ["shop_create", "set_shop_notice"])
        self.assertEqual(events[-1]["notice"], "복원될 공지\n둘째 줄")
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot
        self.assertEqual(self.state()["shops"][self.shop_id]["notice"], "복원될 공지\n둘째 줄")
        self.assertEqual(self.detail(self.shop_id)["shop"]["notice"], "복원될 공지\n둘째 줄")

    def test_deleted_notice_stays_deleted_after_restore(self):
        self.notice_post("지울 공지")
        self.notice_post("")
        self.rebuild()
        self.assertEqual(self.state()["shops"][self.shop_id]["notice"], "")

    def test_shop_delete_removes_notice_log(self):
        self.notice_post("공지")
        self.owner_action(self.shop_id, "shop_delete")
        self.assertEqual(self.client.get("/guild/api/shop?id=" + str(self.shop_id)).status_code, 404)
        self.rebuild()
        self.assertEqual(self.state()["shops"], {})


class TestShopClosedGoesLast(WebTestCase):
    """🚪 휴점 상점은 고정 여부와 상관없이 목록 맨 아래로 내려간다."""

    def setUp(self):
        super().setUp()
        self.first = self.create_shop(name="첫 상점")["shop"]["id"]
        self.second = self.create_shop(name="둘째 상점", owner="루나", pin="4321")["shop"]["id"]

    def order(self):
        return [shop["id"] for shop in self.ok_json(self.client.get("/guild/api/shops"))["shops"]]

    def close(self, shop_id, pin="1234"):
        return self.owner_action(shop_id, "shop_close", pin=pin)

    def reopen(self, shop_id, pin="1234"):
        return self.owner_action(shop_id, "shop_reopen", pin=pin)

    def rebuild(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

    def test_closed_shop_drops_below_open_shops(self):
        self.assertEqual(self.order(), [self.second, self.first])  # 기본: 최근에 연 상점 먼저
        self.close(self.second, pin="4321")
        self.assertEqual(self.order(), [self.first, self.second])
        shops = self.ok_json(self.client.get("/guild/api/shops"))["shops"]
        self.assertEqual([shop["closed"] for shop in shops], [False, True])

    def test_closed_shop_goes_last_even_when_pinned(self):
        self.ok_json(self.admin_post("shop_pin", shop_id=self.second, pinned=True))
        self.assertEqual(self.order(), [self.second, self.first])
        self.close(self.second, pin="4321")
        # 고정된 휴점 상점도 영업 중인 상점보다 아래.
        self.assertEqual(self.order(), [self.first, self.second])
        shops = self.ok_json(self.client.get("/guild/api/shops"))["shops"]
        self.assertTrue(shops[1]["pinned"])
        self.assertTrue(shops[1]["closed"])

    def test_pinned_open_shop_stays_above_closed_shop(self):
        third = self.create_shop(name="세 번째 상점", pin="2468")["shop"]["id"]
        self.ok_json(self.admin_post("shop_pin", shop_id=self.first, pinned=True))
        self.close(third, pin="2468")
        self.assertEqual(self.order(), [self.first, self.second, third])

    def test_closed_shops_keep_pin_then_newest_order(self):
        third = self.create_shop(name="세 번째 상점", pin="2468")["shop"]["id"]
        self.close(self.first)
        self.close(self.second, pin="4321")
        self.close(third, pin="2468")
        self.assertEqual(self.order(), [third, self.second, self.first])  # 휴점끼리는 최근 것 먼저
        self.ok_json(self.admin_post("shop_pin", shop_id=self.first, pinned=True))
        self.assertEqual(self.order(), [self.first, third, self.second])  # 휴점 안에서는 고정 먼저

    def test_reopen_restores_its_place(self):
        self.ok_json(self.admin_post("shop_pin", shop_id=self.second, pinned=True))
        self.close(self.second, pin="4321")
        self.assertEqual(self.order(), [self.first, self.second])
        self.reopen(self.second, pin="4321")
        self.assertEqual(self.order(), [self.second, self.first])

    def test_closed_order_survives_restore(self):
        self.ok_json(self.admin_post("shop_pin", shop_id=self.second, pinned=True))
        self.close(self.second, pin="4321")
        expected = self.state()
        self.rebuild()
        self.assertEqual(self.state()["shops"], expected["shops"])
        self.assertEqual(self.order(), [self.first, self.second])


class TestAdmin(WebTestCase):
    def setUp(self):
        super().setUp()
        self.b["LEDGER_RECORDS"] = {
            42: {
                3: {"id": 3, "lender_id": "100", "lender_name": "달빛", "borrower_id": "102",
                    "borrower_name": "겨울달", "item": "전설 도끼", "memo": "일요일 정산",
                    "date": "2026-12-05 10:00", "status": "active", "done_date": ""},
                4: {"id": 4, "lender_id": "101", "lender_name": "루나", "borrower_id": "103",
                    "borrower_name": "하늘별", "item": "강화 재료 10개", "memo": "",
                    "date": "2026-11-20 11:00", "status": "done", "done_date": "2026-11-25 12:00"},
            }
        }

    def test_verify_pin(self):
        self.ok_json(self.admin_post("verify"))
        self.assertEqual(self.admin_post("verify", pin="0000").status_code, 403)
        self.assertEqual(self.admin_post("verify", pin="").status_code, 403)

    def test_admin_pin_rate_limited(self):
        for _ in range(GW._PIN_MAX_FAILURES):
            self.assertEqual(self.admin_post("verify", pin="0000").status_code, 403)
        self.assertEqual(self.admin_post("verify", pin="0000").status_code, 429)
        self.assertEqual(self.admin_post("verify", pin="7788").status_code, 429)

    def test_set_pin_requires_current_pin(self):
        self.assertEqual(self.admin_post("set_pin", pin="0000", new_pin="2468").status_code, 403)
        data = self.ok_json(self.admin_post("set_pin", new_pin="2468"))
        self.assertEqual(data["admin"]["source"], "SITE")
        # env PIN 이 우선이라 설정값이 생겨도 env PIN 이 계속 쓰인다
        self.ok_json(self.admin_post("verify", pin="7788"))
        self.assertEqual(self.admin_post("verify", pin="2468").status_code, 403)
        self.assertNotIn("admin_pin_hash", data["settings"])

    def test_notice_update_reaches_snapshot(self):
        data = self.ok_json(self.admin_post("notice", notice="이번 주 토요일 상점 정기 점검!"))
        self.assertEqual(data["settings"]["notice"], "이번 주 토요일 상점 정기 점검!")
        self.assertEqual(data["settings"]["updated_by"], "관리진")
        snapshot = self.ok_json(self.client.get("/guild/api/snapshot"))
        self.assertEqual(snapshot["settings"]["notice"], "이번 주 토요일 상점 정기 점검!")
        self.assertEqual(forge_events(self.channel)[-1]["action"], "settings")

    def test_notice_requires_admin_pin(self):
        self.assertEqual(self.admin_post("notice", pin="0000", notice="몰래").status_code, 403)
        self.assertEqual(self.ok_json(self.client.get("/guild/api/snapshot"))["settings"]["notice"], GW.DEFAULT_SETTINGS["notice"])

    def test_ledger_summary(self):
        data = self.ok_json(self.client.get("/guild/api/snapshot"))
        self.assertEqual(data["ledger_summary"], {"total": 2, "active": 1, "done": 1})
        self.assertEqual(data["ledger"][0]["id"], 4)

    def test_ledger_done_via_admin(self):
        data = self.ok_json(self.admin_post("ledger_done", id=3))
        self.assertIn("#3", data["message"])
        self.assertEqual(self.b["LEDGER_RECORDS"][42][3]["status"], "done")
        self.assertTrue(self.b["LEDGER_RECORDS"][42][3]["done_date"])
        footer = embed_footer(self.channel.sent[-1]["embed"])
        self.assertTrue(footer.startswith("LEDGER_LOG:"))
        payload = json.loads(footer[len("LEDGER_LOG:"):])
        self.assertEqual((payload["action"], payload["id"]), ("done", 3))
        snapshot = self.ok_json(self.client.get("/guild/api/snapshot"))
        self.assertEqual(snapshot["ledger_summary"], {"total": 2, "active": 0, "done": 2})

    def test_ledger_done_alias_endpoint(self):
        data = self.ok_json(self.post("/guild/api/ledger/done", {"id": 3, "pin": "7788"}))
        self.assertTrue(data["ok"])
        self.assertEqual(self.b["LEDGER_RECORDS"][42][3]["status"], "done")
        self.assertEqual(self.post("/guild/api/ledger/done", {"id": 3, "pin": "0000"}).status_code, 403)

    def test_ledger_done_errors(self):
        self.assertEqual(self.admin_post("ledger_done", id=999).status_code, 404)
        self.assertEqual(self.admin_post("ledger_done", id=4).status_code, 409)
        self.assertEqual(self.admin_post("ledger_done", id="abc").status_code, 400)
        self.assertEqual(self.admin_post("ledger_done", pin="0000", id=3).status_code, 403)

    def test_diagnose_counts_db_channel(self):
        shop_id = self.create_shop()["shop"]["id"]
        self.open_slot(shop_id)
        data = self.ok_json(self.admin_post("diagnose"))
        info = data["diagnose"]
        self.assertEqual(info["channel_id"], str(CHANNEL_ID))
        self.assertGreaterEqual(info["messages"], 2)
        self.assertGreaterEqual(info["bot_messages"], 2)
        self.assertGreaterEqual(info["forge_logs"], 2)
        self.assertEqual(info["shop_memory"], 1)
        self.assertEqual(info["error"], "")
        self.assertEqual(self.admin_post("diagnose", pin="0000").status_code, 403)

    def test_resync_reruns_db_fetch(self):
        self.create_shop()
        called = {}

        async def fake_fetch(guild):
            called["guild"] = guild.id
            return {}, {}

        self.b["fetch_database_from_channel"] = fake_fetch
        data = self.ok_json(self.admin_post("resync"))
        self.assertTrue(data["resync"]["ok"])
        self.assertEqual(called["guild"], 42)
        self.assertIn("shops", data["resync"])
        self.assertEqual(self.admin_post("resync", pin="0000").status_code, 403)

    def test_unknown_admin_action(self):
        self.assertEqual(self.admin_post("drop_database").status_code, 400)


# ------------------------------------------------- 7-1. 📝 사이트 공지 줄바꿈
class TestNoticeLineBreaks(WebTestCase):
    """사이트 공지(settings.notice, #notice)는 엔터를 한 줄로 뭉개지 않고 그대로 보여 준다."""

    def rebuild(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

    def test_notice_keeps_line_breaks_in_snapshot_and_log(self):
        notice = "📢 이번 주 일정\n· 토요일 20시 길드 레이드\n· 일요일 상점 정기 점검"
        data = self.ok_json(self.admin_post("notice", notice=notice))
        self.assertEqual(data["settings"]["notice"], notice)
        self.assertEqual(data["settings"]["notice"].count("\n"), 2)
        snapshot = self.ok_json(self.client.get("/guild/api/snapshot"))
        self.assertEqual(snapshot["settings"]["notice"], notice)
        event = forge_events(self.channel)[-1]
        self.assertEqual(event["action"], "settings")
        self.assertEqual(event["notice"], notice)

    def test_notice_survives_restore(self):
        notice = "첫 줄\n둘째 줄\n\n넷째 줄(빈 줄 하나)"
        self.ok_json(self.admin_post("notice", notice=notice))
        self.rebuild()
        self.assertEqual(self.state()["settings"]["notice"], notice)

    def test_notice_tidies_spaces_but_keeps_breaks(self):
        data = self.ok_json(self.admin_post("notice", notice="  첫 줄   공백  \r\n\r\n\r\n\r\n둘째 줄\t\t"))
        self.assertEqual(data["settings"]["notice"], "첫 줄 공백\n\n둘째 줄")

    def test_notice_up_to_500_chars_with_line_breaks(self):
        lines = ["가" * 99, "나" * 99, "다" * 99, "라" * 99, "마" * 100]
        notice = "\n".join(lines)
        self.assertEqual(len(notice), 500)
        data = self.ok_json(self.admin_post("notice", notice=notice))
        self.assertEqual(data["settings"]["notice"], notice)
        too_long = self.admin_post("notice", notice=notice + "바")
        self.assertEqual(too_long.status_code, 400)
        self.assertIn("500자", too_long.get_json()["error"])
        self.assertEqual(self.state()["settings"]["notice"], notice)

    def test_css_wraps_notice_banner_lines(self):
        css = self.client.get("/static/guild.css").get_data(as_text=True)

        def rule(selector):
            start = css.find(selector + " {")
            self.assertNotEqual(start, -1, selector + " 규칙이 없습니다")
            start = css.index("{", start) + 1
            return css[start:css.index("}", start)]

        banner = rule(".notice")
        self.assertIn("white-space: pre-wrap", banner)
        self.assertIn("overflow-wrap: anywhere", banner)
        self.assertIn("line-height: 1.6", banner)
        # 배너는 textContent 로 채워지므로 pre-wrap 이 있어야 줄바꿈이 보인다
        js = self.client.get("/static/guild.js").get_data(as_text=True)
        self.assertIn("notice.textContent = settings.notice", js)

    def test_admin_notice_field_is_multiline_textarea(self):
        html = self.client.get("/guild").get_data(as_text=True)
        match = re.search(r"<textarea[^>]*id=\"set-notice\"[^>]*>", html)
        self.assertIsNotNone(match, "관리진 공지 입력칸이 textarea 가 아닙니다")
        self.assertIn("maxlength=\"500\"", match.group(0))


# ------------------------------------------------- 7-2. 🔄 업데이트 중 공지 / 자동 복구
class TestUpdatingNotice(WebTestCase):
    """재배포·봇 재시작 중(session.ready === false)에는 공지 자리에 업데이트 안내가 뜨고,
    준비가 끝나면 새로고침 없이 원래 공지와 상점 목록이 돌아온다."""

    def not_ready(self):
        """봇이 아직 준비되지 않은 상태 — 서버(길드)를 아직 못 찾는다."""
        self.web.guild_id = 0
        self.fake_bot.guilds = []

    def test_session_reports_not_ready_so_page_can_poll(self):
        self.not_ready()
        data = self.ok_json(self.client.get("/guild/api/session"))
        self.assertFalse(data["ready"])
        self.assertTrue(data["csrf"])
        # 기본 예약 안내가 내려와도 프론트가 '업데이트 중' 문구로 덮어쓴다
        self.assertEqual(data["settings"]["notice"], GW.DEFAULT_SETTINGS["notice"])

    def test_shops_still_served_while_not_ready(self):
        self.not_ready()
        data = self.ok_json(self.client.get("/guild/api/shops"))
        self.assertEqual(data["shops"], [])

    def test_snapshot_says_not_ready(self):
        self.not_ready()
        response = self.client.get("/guild/api/snapshot")
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.get_json()["error"])

    def test_page_marks_notice_slot_for_update_message(self):
        html = self.client.get("/guild").get_data(as_text=True)
        js = self.client.get("/static/guild.js").get_data(as_text=True)
        css = self.client.get("/static/guild.css").get_data(as_text=True)
        self.assertIn("🔄 사이트 업데이트 중입니다", js)
        self.assertIn("30초~1분", js)
        self.assertIn("notice.classList.add('updating')", js)
        self.assertIn(".notice.updating", css)
        # 공지 자리 하나로만 보여 준다 — 따로 뜨던 경고줄은 숨긴다
        self.assertIn("warning.classList.add('hidden')", js)
        # 예전 JS 가 캐시에 남아 있어도 같은 안내가 뜨도록 템플릿 문구도 맞춰 둔다
        match = re.search(r'<div id="ready-warning"[^>]*>([^<]*)</div>', html)
        self.assertIsNotNone(match)
        self.assertIn("🔄 사이트 업데이트 중입니다", match.group(1))
        self.assertNotIn("잠시 후 새로고침해 주세요", match.group(1))

    def test_polls_every_few_seconds_and_recovers(self):
        js = self.client.get("/static/guild.js").get_data(as_text=True)
        match = re.search(r"var SESSION_POLL_MS = (\d+);", js)
        self.assertIsNotNone(match, "폴링 간격(SESSION_POLL_MS)이 없습니다")
        self.assertTrue(4000 <= int(match.group(1)) <= 5000)
        # 타이머는 하나만 — 중복 예약도, 남은 타이머도 없어야 한다
        self.assertIn("if (sessionPollTimer) return;", js)
        self.assertIn("clearTimeout(sessionPollTimer)", js)
        self.assertIn("if (updating) scheduleSessionPoll(); else stopSessionPoll();", js)
        # 준비가 끝나면 상점 목록·스냅샷을 다시 불러 원래 화면으로 돌아온다
        restore = js[js.index("function restoreAfterUpdate()"):js.index("function renderSession()")]
        self.assertIn("loadShops()", restore)
        self.assertIn("reloadSnapshot()", restore)
        # 업데이트 판정은 ready=false 뿐 아니라 기동 직후 복원 중(restoring)까지 본다
        self.assertIn("session.ready === false || session.restoring === true", js)
        # 업데이트 중에는 스냅샷 503 토스트가 공지와 겹치지 않게 조용히 넘어간다
        self.assertIn("if (isUpdatingSession(state.session)) return;", js)

    def test_session_reports_restoring_until_db_log_is_read(self):
        """봇이 붙어도 세션은 복원 중임을 알리고, DB 로그를 읽어 상태를 되살리면 내린다."""
        GW._RESTORED_GUILDS.discard(self.guild.id)
        data = self.ok_json(self.client.get("/guild/api/session"))
        self.assertTrue(data["ready"])
        self.assertTrue(data["restoring"])
        GW.rebuild_forge_state(self.guild.id, [])
        data = self.ok_json(self.client.get("/guild/api/session"))
        self.assertFalse(data["restoring"])

    def test_restoring_ends_after_the_grace_window(self):
        """복원이 막혀도 기동 직후 정해 둔 시간이 지나면 '업데이트 중'을 내린다."""
        GW._RESTORED_GUILDS.discard(self.guild.id)
        old = GW._app_started_at
        try:
            GW._app_started_at = old - GW.RESTORE_GRACE_SECONDS - 1
            data = self.ok_json(self.client.get("/guild/api/session"))
        finally:
            GW._app_started_at = old
        self.assertFalse(data["restoring"])


# ---------------------------------------------------------------- 7-1. 🧭 탭 바 · 공지 배너 순서
class TestTabBarAboveNotice(WebTestCase):
    """탭 바가 위(헤더 바로 아래), 사이트 공지가 그 아래에 오고,
    공지는 메인 콘텐츠와 같은 폭·같은 왼쪽 끝선에서 시작한다(오른쪽으로 밀리지 않게)."""

    def page(self):
        return self.client.get("/guild").get_data(as_text=True)

    def rule(self, css, selector):
        start = css.index(selector)
        return css[start:css.index("}", start)]

    def test_tab_bar_comes_before_notice_in_markup(self):
        page = self.page()
        tabs = page.index('<nav class="tabs"')
        bar = page.index('<div class="notice-bar">')
        notice = page.index('<div id="notice"')
        ready = page.index('<div id="ready-warning"')
        # 탭 바 → 공지 배너 순서. 공지 배너는 탭 바 위로 되돌아가면 안 된다.
        self.assertLess(tabs, bar)
        self.assertLess(bar, notice)
        self.assertLess(notice, ready)
        # 공지 배너는 탭 바 안으로 들어가지 않고 탭 바 밖 형제로 둔다
        self.assertLess(page.index("</nav>"), bar)

    def test_notice_uses_content_width_container(self):
        css = self.client.get("/static/guild.css").get_data(as_text=True)
        bar = self.rule(css, ".notice-bar {")
        self.assertIn("max-width: 1100px", bar)
        self.assertIn("margin: 0 auto", bar)
        # main 의 좌우 패딩과 같은 값 — 공지 왼쪽 끝선이 본문과 맞는다
        self.assertIn("padding: 0 clamp(12px, 4vw, 40px)", bar)
        notice = self.rule(css, ".notice {")
        self.assertIn("width: 100%", notice)
        self.assertIn("margin: 14px 0 0", notice)
        # 예전 정렬: body 바로 아래에서 혼자 가운데 정렬(calc(100% - 32px) + margin auto)
        self.assertNotIn("calc(100% - 32px)", notice)
        self.assertNotIn("auto", notice)


# ---------------------------------------------------------------- 8. 휴가/장부 스냅샷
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
                1: {"id": 1, "lender_name": "달빛", "borrower_name": "겨울달", "item": "전설 도끼",
                    "date": "2026-12-01 10:00", "status": "active", "done_date": ""},
                5: {"id": 5, "lender_name": "루나", "borrower_name": "하늘별", "item": "5만 골드",
                    "date": "2026-11-20 11:00", "status": "done", "done_date": "2026-11-21 12:00"},
            }
        }

    def test_vacations_only_active_and_named(self):
        data = self.ok_json(self.client.get("/guild/api/snapshot"))
        self.assertEqual([item["user_id"] for item in data["vacations"]], ["102", "103"])
        first = data["vacations"][0]
        self.assertEqual(first["name"], "겨울달")
        self.assertEqual(first["reason"], "여행")
        self.assertEqual(first["days_left"], 3)

    def test_ledger_sorted_newest_first(self):
        data = self.ok_json(self.client.get("/guild/api/snapshot"))
        self.assertEqual([item["id"] for item in data["ledger"]], [5, 1])
        self.assertEqual(data["ledger_summary"], {"total": 2, "active": 1, "done": 1})


# ---------------------------------------------------------------- 8-b. 통화 순위 / 경고
class TestVoiceAndWarnings(WebTestCase):
    def setUp(self):
        super().setUp()
        now = datetime.now(GW.KST)
        today = now.date()
        monday = today - timedelta(days=today.weekday())
        self.b["DEFAULT_WEEKLY_GOAL_SEC"] = 39600
        self.voice_cache = {today.strftime("%Y-%m-%d"): {"102": 3600, "103": 1800}}
        self.week_bonus = 0
        if monday != today:
            self.voice_cache[monday.strftime("%Y-%m-%d")] = {"102": 7200}
            self.week_bonus = 7200
        self.b["VOICE_DAILY_CACHE"] = {42: self.voice_cache}
        self.b["VOICE_ACTIVE_SESSIONS"] = {
            103: {"active": True, "guild_id": 42, "start_time": now - timedelta(minutes=30)},
        }
        self.b["WARN_CACHE"] = {
            "102": [
                {"reason": "무단 이탈", "moderator": "관리진", "date": "2026-12-06"},
                {"reason": "욕설", "moderator": "관리진", "date": "2026-12-07"},
            ],
            "103": [{"reason": "지각", "moderator": "관리진", "date": "2026-12-01"}],
        }

    def snapshot(self):
        return self.ok_json(self.client.get("/guild/api/snapshot"))

    def test_voice_ranking_is_public_and_sorted(self):
        data = self.snapshot()
        voice = data["voice_ranking"]
        self.assertEqual(voice["week_goal_sec"], 39600)
        self.assertGreaterEqual(voice["count"], 2)
        names = [row["name"] for row in voice["members"] if row["id"] in ("102", "103")]
        self.assertEqual(names, ["겨울달", "하늘별"])  # 이번 주 시간 많은 순
        by_id = {row["id"]: row for row in voice["members"]}
        self.assertEqual(by_id["102"]["week_sec"], 3600 + self.week_bonus)
        self.assertEqual(by_id["102"]["today_sec"], 3600)
        self.assertFalse(by_id["102"]["achieved"])
        self.assertEqual(by_id["102"]["goal_sec"], 39600)

    def test_live_session_time_is_counted(self):
        row = {r["id"]: r for r in self.snapshot()["voice_ranking"]["members"]}["103"]
        self.assertGreaterEqual(row["today_sec"], 1800 + 1800)  # 기록 + 진행 중 30분
        self.assertGreaterEqual(row["week_sec"], row["today_sec"])
        self.assertTrue(row["live"])
        self.assertEqual(self.snapshot()["voice_ranking"]["active_count"], 1)

    def test_custom_goal_marks_achieved(self):
        def goal(guild_id, user_id, now):
            return 3600, "이번 주 시험 기간"
        self.b["get_user_weekly_goal"] = goal
        row = {r["id"]: r for r in self.snapshot()["voice_ranking"]["members"]}["102"]
        self.assertTrue(row["achieved"])
        self.assertEqual(row["goal_reason"], "이번 주 시험 기간")

    def test_ranking_payload_has_no_private_fields(self):
        voice = self.snapshot()["voice_ranking"]
        for row in voice["members"]:
            self.assertEqual(set(row.keys()), {
                "id", "name", "today_sec", "week_sec", "goal_sec", "goal_reason",
                "achieved", "is_exempt", "late_joiner", "live", "in_voice",
            })

    def test_warnings_payload(self):
        warnings = self.snapshot()["warnings"]
        self.assertEqual(warnings["total"], 3)
        self.assertEqual(warnings["count"], 2)
        first = warnings["members"][0]
        self.assertEqual(first["name"], "겨울달")
        self.assertEqual(first["count"], 2)
        self.assertEqual(first["latest_reason"], "욕설")
        self.assertEqual(first["latest_date"], "2026-12-07")
        self.assertNotIn("moderator", first)
        self.assertEqual(warnings["members"][1]["name"], "하늘별")

    def test_empty_voice_and_warnings(self):
        self.b["VOICE_DAILY_CACHE"] = {}
        self.b["VOICE_ACTIVE_SESSIONS"] = {}
        self.b["WARN_CACHE"] = {}
        data = self.snapshot()
        self.assertEqual(data["voice_ranking"]["count"], len(self.members))
        self.assertEqual(data["warnings"], {"total": 0, "count": 0, "members": []})


# ---------------------------------------------------------------- 9. DB 로그 왕복
class TestPersistence(WebTestCase):
    def build_history(self):
        craft = self.create_shop()["shop"]["id"]
        goods = self.create_shop(name="달빛 상점", owner="루나", shop_type="goods", pin="4321")["shop"]["id"]
        self.open_slot(craft, date=self.tomorrow(2), start="18:00", end="22:00", comment="제작")
        slot = [s for s in self.detail(craft)["slots"] if s["date"] == self.tomorrow(2)][0]
        self.reserve(craft, {"slot_id": slot["id"], "start": "19:00", "hours": 2,
                             "user_name": "겨울달", "memo": "방어구", "cancel_pin": "1111"})
        keep = self.reserve(craft, {"slot_id": slot["id"], "start": "18:00", "hours": 1,
                                    "user_name": "하늘별", "cancel_pin": "2222"})["detail"]["slots"][0]["reservations"]
        done_id = [r["id"] for r in keep if r["start"] == "18:00"][0]
        self.owner_action(craft, "reservation_done", {"reservation_id": done_id})
        self.add_item(goods, pin="4321", stock=5)
        item = self.detail(goods)["items"][0]
        self.reserve(goods, {"item_id": item["id"], "qty": 2, "user_name": "겨울달", "cancel_pin": "1111"})
        self.admin_post("notice", notice="공지 테스트")
        return craft, goods

    def rebuild(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

    def test_log_footers_are_serialized(self):
        self.build_history()
        events = forge_events(self.channel)
        actions = [event["action"] for event in events]
        self.assertEqual(actions, [
            "shop_create", "shop_create", "slot_open", "reserve", "reserve", "done", "item_add", "reserve", "settings",
        ])
        for event in events:
            self.assertEqual(event["v"], 2)
        for item in self.channel.sent:
            footer = embed_footer(item["embed"])
            self.assertTrue(footer.startswith("FORGE_LOG:"))
            self.assertLessEqual(len(footer), 2048)
            json.loads(footer[len("FORGE_LOG:"):])

    def test_state_rebuilt_from_channel(self):
        craft, goods = self.build_history()
        expected = copy.deepcopy(self.state())
        self.rebuild()
        restored = self.state()
        self.assertEqual(restored["shops"], expected["shops"])
        self.assertEqual(restored["slots"], expected["slots"])
        self.assertEqual(restored["items"], expected["items"])
        self.assertEqual(restored["reservations"], expected["reservations"])
        self.assertEqual(restored["settings"], expected["settings"])
        self.assertEqual(restored["next_shop_id"], expected["next_shop_id"])
        self.assertEqual(restored["next_res_id"], expected["next_res_id"])
        self.assertEqual(self.detail(goods)["items"][0]["stock"], 3)
        self.assertEqual(self.detail(craft)["shop"]["name"], "쨈스대장간")

    def test_restore_keeps_pin_working(self):
        craft, _ = self.build_history()
        self.rebuild()
        self.ok_json(self.post("/guild/api/shop/unlock", {"shop_id": craft, "pin": "1234"}))
        self.assertEqual(self.post("/guild/api/shop/unlock", {"shop_id": craft, "pin": "9999"}).status_code, 403)

    def test_legacy_v1_events_are_ignored_but_notice_is_kept(self):
        legacy = FakeEmbed(title="⚒️ [대장장이 DB 로그] SETTINGS")
        legacy.set_footer("FORGE_LOG:" + json.dumps({
            "action": "settings", "blacksmith_role": "대장장이", "max_hours": 2,
            "public_view": False, "notice": "예전 공지", "updated_by": "달빛", "updated_at": "2026-12-07 09:00",
        }, ensure_ascii=False))
        self.channel.sent.append({"content": None, "embed": legacy})
        old_slot = FakeEmbed(title="⚒️ [대장장이 DB 로그] SLOT_OPEN")
        old_slot.set_footer("FORGE_LOG:" + json.dumps({
            "action": "slot_open", "id": 1, "blacksmith_id": "100", "blacksmith_name": "달빛",
            "date": self.tomorrow(), "start": "20:00", "end": "22:00", "comment": "",
        }, ensure_ascii=False))
        self.channel.sent.append({"content": None, "embed": old_slot})
        self.rebuild()
        state = self.state()
        self.assertEqual(state["slots"], {})
        self.assertEqual(state["settings"]["notice"], "예전 공지")

    def test_restore_ignores_broken_log(self):
        self.build_history()
        broken = FakeEmbed(title="깨진 로그")
        broken.set_footer("FORGE_LOG:{not-json")
        self.channel.sent.append({"content": None, "embed": broken})
        self.rebuild()
        self.assertEqual(len(self.state()["shops"]), 2)

    def test_persist_failure_does_not_change_state(self):
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            self.guild._channel = None
            response = self.post("/guild/api/shop/create", {
                "name": "실패 상점", "owner": "달빛", "type": "craft", "pin": "1234",
            })
        finally:
            B.bot = real_bot
            self.guild._channel = self.channel
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.state()["shops"], {})

    def test_ids_continue_after_restore(self):
        craft, _ = self.build_history()
        next_shop = self.state()["next_shop_id"]
        self.rebuild()
        data = self.create_shop(name="새 상점")
        self.assertEqual(data["shop"]["id"], next_shop)
        self.assertEqual(self.state()["next_slot_id"], 2)


# ---------------------------------------------------------------- 9-b. 🔔 주인 디스코드 DM
class TestDiscordDmNotify(WebTestCase):
    """상점 주인 디스코드 연결 · 예약/취소 DM · Forbidden 안전 처리 · 예약 요약 DM."""

    def setUp(self):
        super().setUp()
        self.owner_user = FakeUser(102, "겨울달")
        self.fake_bot.users = {
            101: FakeUser(101, "루나"),
            102: self.owner_user,
            103: FakeUser(103, "하늘별"),
        }
        self.shop_id = self.create_shop()["shop"]["id"]

    # helpers
    def link(self, discord_id="102", name="겨울달", expect=200):
        return self.owner_action(
            self.shop_id, "shop_link_discord",
            {"owner_discord_id": discord_id, "owner_discord_name": name},
            expect=expect,
        )

    def embeds(self, user=None):
        return [item["embed"] for item in (user or self.owner_user).sent]

    def field_values(self, embed):
        return {field.name: field.value for field in embed.fields}

    def reserve_slot(self, start="11:00", hours=1, user_name="하늘별", memo="", cancel_pin="1111"):
        if not self.detail(self.shop_id)["slots"]:
            self.open_slot(self.shop_id, start="10:00", end="14:00")
        slot = self.detail(self.shop_id)["slots"][0]
        return self.reserve(self.shop_id, {
            "slot_id": slot["id"], "start": start, "hours": hours,
            "user_name": user_name, "memo": memo, "cancel_pin": cancel_pin,
        })

    def reserve_item(self, user_name="하늘별", qty=2, memo=""):
        shop_id = self.create_shop(name="달빛 요리·물약 상점", owner="루나", shop_type="goods", pin="4321")["shop"]["id"]
        self.add_item(shop_id, name="달빛 회복 물약", stock=5, pin="4321")
        item = self.detail(shop_id)["items"][0]
        data = self.reserve(shop_id, {
            "item_id": item["id"], "qty": qty, "item_name": item["name"],
            "user_name": user_name, "memo": memo, "cancel_pin": "2222",
        })
        return shop_id, data

    # 길드원 목록 -------------------------------------------------------
    def test_members_directory_lists_non_bots_only(self):
        self.members.append(FakeMember(200, "쨈미나이", bot=True))
        data = self.ok_json(self.client.get("/guild/api/members"))
        ids = [row["id"] for row in data["members"]]
        self.assertIn("102", ids)
        self.assertNotIn("200", ids)
        self.assertEqual(data["count"], len(data["members"]))
        for row in data["members"]:
            self.assertEqual(set(row.keys()), {"id", "display_name", "username"})
        snapshot = self.ok_json(self.client.get("/guild/api/snapshot"))
        self.assertEqual([row["id"] for row in snapshot["members"]], ids)

    # 생성 시 연결 ---------------------------------------------------
    def test_create_shop_with_owner_discord(self):
        response = self.post("/guild/api/shop/create", {
            "name": "달빛대장간", "owner": "겨울달", "type": "craft", "pin": "1234",
            "owner_discord_id": "102",
        })
        data = self.ok_json(response)
        self.assertEqual(data["detail"]["shop"]["owner_discord_id"], "102")
        self.assertEqual(data["detail"]["shop"]["owner_discord_name"], "겨울달")
        self.assertIn("디스코드", data["message"])
        event = forge_events(self.channel)[-1]
        self.assertEqual(event["action"], "shop_create")
        self.assertEqual(event["owner_discord_id"], "102")
        self.assertEqual(event["owner_discord_name"], "겨울달")

    def test_create_rejects_unknown_or_bad_discord_id(self):
        base = {"name": "상점", "owner": "겨울달", "type": "craft", "pin": "1234"}
        self.assertEqual(self.post("/guild/api/shop/create", {**base, "owner_discord_id": "999"}).status_code, 404)
        self.assertEqual(self.post("/guild/api/shop/create", {**base, "owner_discord_id": "abc"}).status_code, 400)
        self.assertEqual(len(self.state()["shops"]), 1)

    # 연결/해제 · 복원 -------------------------------------------------
    def test_link_saves_and_survives_restore(self):
        data = self.link()
        self.assertTrue(data["ok"])
        self.assertEqual(data["detail"]["shop"]["owner_discord_id"], "102")
        state = self.state()["shops"][self.shop_id]
        self.assertEqual(state["owner_discord_id"], "102")
        self.assertEqual(state["owner_discord_name"], "겨울달")
        event = forge_events(self.channel)[-1]
        self.assertEqual(event["action"], "shop_link_discord")
        self.assertEqual(event["owner_discord_id"], "102")
        self.assertLessEqual(len("FORGE_LOG:" + json.dumps(event, ensure_ascii=False)), 2048)

        # 봇 재시작 → #DB 채널 FORGE_LOG 로 복원해도 연결이 유지된다
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot
        restored = self.state()["shops"][self.shop_id]
        self.assertEqual(restored["owner_discord_id"], "102")
        self.assertEqual(restored["owner_discord_name"], "겨울달")

    def test_unlink_clears_and_keeps_surviving_restore(self):
        self.link()
        data = self.link(discord_id="", name="")
        self.assertIn("해제", data["message"])
        self.assertEqual(self.state()["shops"][self.shop_id]["owner_discord_id"], "")
        self.assertEqual(forge_events(self.channel)[-1]["owner_discord_id"], "")

    def test_link_rejects_unknown_member_and_bad_id(self):
        self.assertEqual(self.post("/guild/api/shop/action", {
            "shop_id": self.shop_id, "pin": "1234", "action": "shop_link_discord",
            "owner_discord_id": "999",
        }).status_code, 404)
        self.assertEqual(self.post("/guild/api/shop/action", {
            "shop_id": self.shop_id, "pin": "1234", "action": "shop_link_discord",
            "owner_discord_id": "nope",
        }).status_code, 400)
        # 연결된 상태에서 같은 길드원을 다시 고르면 안내
        self.link()
        self.link(expect=409)
        # 주인 PIN 없이는 바꿀 수 없다
        self.assertEqual(self.post("/guild/api/shop/action", {
            "shop_id": self.shop_id, "pin": "0000", "action": "shop_link_discord",
            "owner_discord_id": "103",
        }).status_code, 403)

    def test_public_detail_hides_discord_id(self):
        self.link()
        public = self.detail(self.shop_id)["shop"]
        self.assertEqual(public["owner_discord_id"], "")
        self.assertTrue(public["owner_discord_linked"])
        self.assertEqual(public["owner_discord_name"], "겨울달")
        owner = self.ok_json(self.post("/guild/api/shop/unlock", {"shop_id": self.shop_id, "pin": "1234"}))["detail"]["shop"]
        self.assertEqual(owner["owner_discord_id"], "102")

    # 새 예약 DM ----------------------------------------------------
    def test_new_craft_reservation_sends_dm(self):
        self.link()
        self.owner_user.sent.clear()
        data = self.reserve_slot(start="11:00", memo="3강 무기")
        self.assertTrue(data["dm"]["ok"])
        self.assertEqual(len(self.owner_user.sent), 1)
        embed = self.embeds()[0]
        self.assertIn("새 예약", embed.title)
        values = self.field_values(embed)
        self.assertEqual(values["👤 예약자"], "하늘별")
        self.assertIn("11:00", values["🗓️ 예약"])
        self.assertEqual(values["📝 메모"], "3강 무기")
        self.assertIn("jemini-bot-2.onrender.com/guild", values["🏪 상점"])
        self.assertIn("길드 상점 알림", embed.footer.text)

    def test_new_goods_reservation_sends_dm(self):
        goods_id = self.create_shop(name="달빛 요리·물약 상점", owner="루나", shop_type="goods", pin="4321")["shop"]["id"]
        self.owner_action(goods_id, "shop_link_discord", {"owner_discord_id": "102"}, pin="4321")
        self.owner_user.sent.clear()
        self.add_item(goods_id, name="달빛 회복 물약", stock=5, pin="4321")
        item = self.detail(goods_id)["items"][0]
        data = self.reserve(goods_id, {
            "item_id": item["id"], "qty": 3, "item_name": item["name"],
            "user_name": "하늘별", "memo": "내일 저녁에 받을게요", "cancel_pin": "2222",
        })
        self.assertTrue(data["dm"]["ok"])
        values = self.field_values(self.embeds()[0])
        self.assertEqual(values["👤 예약자"], "하늘별")
        self.assertIn("달빛 회복 물약 × 3개", values["🗓️ 예약"])

    # 취소 DM --------------------------------------------------------
    def test_guest_cancel_sends_dm_craft(self):
        self.link()
        data = self.reserve_slot(start="11:00", memo="도끼")
        reservation_id = data["detail"]["slots"][0]["reservations"][0]["id"]
        self.owner_user.sent.clear()
        cancelled = self.ok_json(self.post("/guild/api/cancel", {"id": reservation_id, "pin": "1111"}))
        self.assertTrue(cancelled["dm"]["ok"])
        self.assertEqual(len(self.owner_user.sent), 1)
        embed = self.embeds()[0]
        self.assertIn("취소", embed.title)
        values = self.field_values(embed)
        self.assertEqual(values["👤 예약자"], "하늘별")
        self.assertIn("11:00", values["🗓️ 예약"])
        self.assertEqual(values["📝 메모"], "도끼")

    def test_guest_cancel_sends_dm_goods(self):
        goods_id = self.create_shop(name="달빛 요리·물약 상점", owner="루나", shop_type="goods", pin="4321")["shop"]["id"]
        self.owner_action(goods_id, "shop_link_discord", {"owner_discord_id": "102"}, pin="4321")
        self.add_item(goods_id, name="달빛 회복 물약", stock=5, pin="4321")
        item = self.detail(goods_id)["items"][0]
        data = self.reserve(goods_id, {"item_id": item["id"], "qty": 2, "user_name": "하늘별", "cancel_pin": "2222"})
        reservation_id = [r for r in data["detail"]["reservations"] if r["status"] == "active"][0]["id"]
        self.owner_user.sent.clear()
        self.ok_json(self.post("/guild/api/cancel", {"id": reservation_id, "pin": "2222"}))
        self.assertEqual(len(self.owner_user.sent), 1)
        values = self.field_values(self.embeds()[0])
        self.assertIn("물약 × 2개", values["🗓️ 예약"])

    def test_unlinked_shop_sends_no_dm(self):
        self.reserve_slot()
        self.assertEqual(self.owner_user.sent, [])

    # Forbidden 안전 처리 ------------------------------------------------
    def test_forbidden_dm_never_blocks_reserve_or_cancel(self):
        self.link()
        self.owner_user.fail = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"),
            "Cannot send messages to this user.",
        )
        data = self.reserve_slot(start="11:00")
        self.assertFalse(data["dm"]["ok"])
        self.assertEqual(data["dm"]["reason"], "forbidden")
        reservation_id = data["detail"]["slots"][0]["reservations"][0]["id"]
        self.assertEqual(len(self.state()["reservations"]), 1)
        cancelled = self.ok_json(self.post("/guild/api/cancel", {"id": reservation_id, "pin": "1111"}))
        self.assertFalse(cancelled["dm"]["ok"])
        self.assertEqual(self.state()["reservations"][reservation_id]["status"], "canceled")

    def test_unknown_discord_user_does_not_block_reserve(self):
        self.link()
        self.fake_bot.users.pop(102)
        data = self.reserve_slot()
        self.assertFalse(data["dm"]["ok"])
        self.assertEqual(len(self.state()["reservations"]), 1)

    # 연결 시 예약 요약 DM --------------------------------------------
    def test_link_sends_summary_of_pending_reservations(self):
        self.reserve_slot(start="10:00", memo="도끼")
        self.reserve_slot(start="12:00", user_name="겨울달", cancel_pin="3333")
        self.assertEqual(self.owner_user.sent, [])
        data = self.link()
        self.assertTrue(data["dm"]["ok"])
        self.assertEqual(len(self.owner_user.sent), 1)
        embed = self.embeds()[0]
        self.assertIn("현재 예약", embed.title)
        self.assertIn("2건", embed.description)
        self.assertIn("하늘별", embed.description)
        self.assertIn("도끼", embed.description)
        self.assertIn("2건", data["message"])

    def test_link_with_other_member_after_reconnect_sends_summary_again(self):
        self.reserve_slot()
        self.link()
        self.fake_bot.users[103].sent.clear()
        data = self.link(discord_id="103", name="하늘별")
        self.assertEqual(self.state()["shops"][self.shop_id]["owner_discord_name"], "하늘별")
        self.assertTrue(data["dm"]["ok"])
        self.assertEqual(len(self.fake_bot.users[103].sent), 1)
        self.assertIn("현재 예약", self.embeds(self.fake_bot.users[103])[0].title)

    # 📨 현재 예약 내역 DM --------------------------------------------
    def test_send_summary_dm_action(self):
        self.link()
        self.owner_user.sent.clear()
        empty = self.owner_action(self.shop_id, "shop_send_summary_dm", {})
        self.assertFalse(empty["dm"]["ok"])
        self.assertIn("없습니다", empty["message"])
        self.assertEqual(self.owner_user.sent, [])

        self.reserve_slot(start="11:00", memo="방어구")
        self.owner_user.sent.clear()
        data = self.owner_action(self.shop_id, "shop_send_summary_dm", {})
        self.assertTrue(data["dm"]["ok"])
        self.assertEqual(len(self.owner_user.sent), 1)
        self.assertIn("현재 예약", self.embeds()[0].title)
        self.assertIn("방어구", self.embeds()[0].description)

    def test_send_summary_dm_needs_link_and_owner_pin(self):
        data = self.owner_action(self.shop_id, "shop_send_summary_dm", {}, expect=400)
        self.assertIn("연결", data["error"])
        self.assertEqual(self.post("/guild/api/shop/action", {
            "shop_id": self.shop_id, "pin": "0000", "action": "shop_send_summary_dm",
        }).status_code, 403)
        self.link()
        self.owner_action(self.shop_id, "shop_send_summary_dm", {}, pin="0000", expect=403)


# ---------------------------------------------------------------- 10. 보안
class TestSecurity(WebTestCase):
    def test_csrf_required_for_every_write(self):
        shop_id = self.create_shop()["shop"]["id"]
        writes = [
            ("/guild/api/shop/create", {"name": "x", "owner": "y", "type": "craft", "pin": "1234"}),
            ("/guild/api/shop/unlock", {"shop_id": shop_id, "pin": "1234"}),
            ("/guild/api/shop/action", {"shop_id": shop_id, "pin": "1234", "action": "shop_close"}),
            ("/guild/api/reserve", {"shop_id": shop_id, "user_name": "a", "cancel_pin": "1111"}),
            ("/guild/api/cancel", {"id": 1, "pin": "1111"}),
            ("/guild/api/admin", {"action": "verify", "pin": "7788"}),
            ("/guild/api/ledger/done", {"id": 1, "pin": "7788"}),
        ]
        for path, body in writes:
            response = self.post(path, body, with_csrf=False)
            self.assertEqual(response.status_code, 403, path)
            self.assertIn("보안 토큰", response.get_json()["error"])

    def test_wrong_csrf_token_rejected(self):
        response = self.post("/guild/api/shop/create",
                             {"name": "x", "owner": "y", "type": "craft", "pin": "1234"},
                             token="not-the-token")
        self.assertEqual(response.status_code, 403)

    def test_non_json_rejected(self):
        shop_id = self.create_shop()["shop"]["id"]
        response = self.client.post(
            "/guild/api/shop/action", data="action=shop_close",
            headers={"X-CSRF-Token": self.csrf(), "Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(response.status_code, 415)
        self.assertTrue(shop_id)

    def test_security_headers(self):
        response = self.client.get("/guild")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_control_characters_removed_from_names(self):
        data = self.create_shop(name="쨈스\u0000대\t장간")
        self.assertEqual(data["shop"]["name"], "쨈스 대 장간")


# ---------------------------------------------------------------- 이용 가이드(튜토리얼)
class TestGuideTutorial(unittest.TestCase):
    """❓ 이용 가이드 버튼·모달과 빈 화면 도움말이 실제 페이지에 실려 나가는지 확인."""

    def setUp(self):
        self.client = B.app.test_client()

    def page(self):
        response = self.client.get("/guild")
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_header_button_and_modal_present(self):
        page = self.page()
        self.assertIn('id="guide-btn"', page)
        self.assertIn('id="guide-btn-panel"', page)
        self.assertIn("이용 가이드", page)
        self.assertIn('id="guide"', page)
        self.assertIn("길드 상점 이용 가이드", page)

    def test_three_steps_cover_shop_owner_and_guest_flows(self):
        page = self.page()
        for marker in ("STEP 1", "STEP 2", "STEP 3"):
            self.assertIn(marker, page)
        for text in (
            "+ 상점 만들기",
            "상점 관리용 비밀번호(PIN)",
            "🔓 주인 모드",
            "📅 주간 스케줄 한 번에 열기",
            "이번 주 시간표 → 다음 주로 복사",
            "물품 등록",
            "취소용 4자리 PIN",
            "날짜 탭",
            "30분 단위 블록",
        ):
            self.assertIn(text, page)

    def test_js_opens_guide_from_header_and_empty_states(self):
        js = self.client.get("/static/guild.js").get_data(as_text=True)
        self.assertIn("function openGuide", js)
        self.assertIn("$('guide-btn').addEventListener('click', openGuide);", js)
        self.assertIn("$('guide-btn-panel').addEventListener('click', openGuide);", js)
        self.assertIn("function guideHelpButton", js)
        self.assertIn("❓ 방법 보기", js)
        # 정의 1곳 + 빈 상점 목록·빈 제작 시간·빈 물품 목록·제작 날짜 없음·빈 광물 목록 5곳
        self.assertEqual(js.count("guideHelpButton("), 6)

    def test_css_styles_guide_modal(self):
        css = self.client.get("/static/guild.css").get_data(as_text=True)
        for selector in (".btn.ghost.guide-btn", ".guide-card", ".guide-step", ".guide-lines", ".head-actions"):
            self.assertIn(selector, css)
        # 모바일에서는 헤더 버튼을 숨기고 상점 목록 상단 액션 바 버튼을 보여 준다.
        self.assertIn("#guide-btn { display: none; }", css)
        self.assertIn("#guide-btn-panel { display: inline-flex; }", css)

    def test_guide_mentions_discord_dm_link(self):
        page = self.page()
        for text in (
            "디스코드 DM 알림",
            "한 번만 연결",
            "현재 예약 내역 요약 DM",
            "📨 현재 예약 내역 DM으로 받기",
            "📋 내 상점 예약 목록 한눈에 보기",
            "서버 멤버가 보내는 개인 메시지",
        ):
            self.assertIn(text, page)

    def test_js_has_discord_link_and_summary_card(self):
        js = self.client.get("/static/guild.js").get_data(as_text=True)
        for text in (
            "shop_link_discord", "shop_send_summary_dm", "디코 DM 연결됨",
            "📋 내 상점 예약 목록 한눈에 보기", "📨 현재 예약 내역 DM으로 받기",
            "function discordPicker", "/guild/api/members", "현재 들어온 예약이 없습니다",
        ):
            self.assertIn(text, js)

    def test_css_styles_discord_link_and_reservation_board(self):
        css = self.client.get("/static/guild.css").get_data(as_text=True)
        for selector in (".discord-badge", ".discord-picker", ".owner-res-board", ".owner-res-row"):
            self.assertIn(selector, css)


# ---------------------------------------------------------------- 10. 🕒 주인 모드 30분 칸 UI
class TestOwnerBlockPickerUI(WebTestCase):
    """주인 모드 시간 열기 화면이 예약자 화면과 같은 날짜 탭·30분 칸을 쓰고, 마감 되돌리기 버튼이 있는지."""

    def js(self):
        return self.client.get("/static/guild.js").get_data(as_text=True)

    def test_js_uses_block_picker_for_owner_opening(self):
        js = self.js()
        for marker in (
            "function renderBlockPicker", "function mergeBlockSpans", "function openCellMap",
            "slot_blocks_open", "slot_reopen", "다시 열기",
            # 예약자 화면과 같은 30분 그리드·날짜 탭
            "time-blocks", "time-block-time", "picker-blocks", "owner-date-tabs",
            "function renderOwnerCraftOpenForm", "function ownerCraftDays", "제작 시간 열기",
            "syncLocks", "🕒 30분 칸을 눌러 열 시간 고르기", "선택한 요일·칸 한 번에 열기",
        ):
            self.assertIn(marker, js)
        # 24줄짜리 좁은 표(block-grid/block-cell)는 더 이상 쓰지 않는다.
        self.assertNotIn("block-grid", js)
        self.assertNotIn("block-cell", js)
        # 시작·종료 시각 선택 입력은 주인 모드에서 사라진다.
        self.assertNotIn("hourOptions", js)
        self.assertNotIn("'slot-start'", js)
        self.assertNotIn("'slot-end'", js)

    def test_css_styles_block_picker_and_reopen(self):
        css = self.client.get("/static/guild.css").get_data(as_text=True)
        for selector in (
            ".block-picker", ".picker-blocks", ".time-block.opened", ".time-block.was-closed",
            ".time-block.was-closed.selected", ".dawn-toggle", ".block-picker-summary",
            ".block-picker-warn", ".slot-tools", ".owner-date-tabs", ".owner-slot-open",
            ".date-tab-pick", ".date-tab.has-pick",
        ):
            self.assertIn(selector, css)

    def test_js_keeps_each_day_choice_and_opens_them_together(self):
        """날짜 탭을 옴겨도 그 날 고른 칸을 날짜별(blocksByDate)로 간직하고, 저장 때 고른 날짜를 모두 연다."""
        js = self.js()
        for marker in (
            "blocksByDate",
            "function draftBlocks",
            "function blockSelectionProblem",
            "function planBlocksOpenCalls",
            "picker.setBlocks(draftBlocks(draft, day))",
            "setBlocks: function (next)",
            "onChange: syncTabs",
            "date-tab-pick",
            "'선택 ' + count + '칸'",
            # 여러 날짜를 한 번에 — 날짜 탭을 옴겨 고른 날까지 보낸다.
            "planBlocksOpenCalls(draft.blocksByDate, 14)",
            "draft.blocksByDate = {};",
        ):
            self.assertIn(marker, js)
        # 예전 버그: 날짜 탭을 바꿀 때 고른 칸을 통째로 지우던 줄은 더 이상 없다.
        self.assertNotIn("draft.blocks.length = 0", js)
        self.assertNotIn("blocks: draft.blocks,", js)

    def test_guide_explains_cells_and_reopen(self):
        page = self.client.get("/guild").get_data(as_text=True)
        self.assertIn("🕒 30분 칸", page)
        self.assertIn("↩️ 다시 열기", page)
        self.assertIn("16:00~17:00", page)
        self.assertIn("🕒 제작 시간 열기", page)
        self.assertIn("2주 뒤 날짜 고르기", page)


# ---------------------------------------------------------------- 11. 🏦 은행(대출) 상점
class TestBankShop(WebTestCase):
    """은행 상점 생성 · 한도 · 신청 · 3일 무이자/이후 하루 1% 단리 · 상환/취소 · 복원."""

    def setUp(self):
        super().setUp()
        self.owner_user = FakeUser(102, "겨울달")
        self.fake_bot.users = {
            100: FakeUser(100, "달빛"),
            101: FakeUser(101, "루나"),
            102: self.owner_user,
            103: FakeUser(103, "하늘별"),
        }

    # helpers
    def create_bank(self, *, name="달빛 은행", limit="1000000", grace=3, rate=1, comment="무기 강화 자금 대출",
                    pin="1234", owner_discord_id="", expect=200):
        body = {
            "name": name, "owner": "루나", "type": "bank", "pin": pin,
            "bank_limit": limit, "bank_grace_days": grace,
            "bank_daily_rate": rate, "bank_comment": comment,
        }
        if owner_discord_id:
            body["owner_discord_id"] = owner_discord_id
        response = self.post("/guild/api/shop/create", body)
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    def apply_loan(self, shop_id, amount="400000", user_name="겨울달", memo="", pin="1111", expect=200):
        response = self.post("/guild/api/bank/loan", {
            "shop_id": shop_id, "amount": amount, "user_name": user_name,
            "memo": memo, "cancel_pin": pin,
        })
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    def bank(self, shop_id):
        return self.detail(shop_id)["bank"]

    def add_loan_direct(self, shop_id, *, amount=1000000, user_name="겨울달", date="2026-12-01", pin="1111"):
        state = self.state()
        shop = state["shops"][shop_id]
        event = GW.build_loan_apply(state, shop, {
            "user_name": user_name, "amount": amount, "cancel_pin": pin,
        }, today=date)
        GW.apply_event(state, event)
        return event

    def rebuild(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

    # 생성 -------------------------------------------------------------
    def test_create_bank_shop(self):
        data = self.create_bank(comment="무기 강화 자금")
        self.assertTrue(data["ok"])
        self.assertEqual(data["shop"]["type"], "bank")
        shop = self.state()["shops"][data["shop"]["id"]]
        self.assertEqual(shop["bank"], {"limit": 1000000, "grace_days": 3, "daily_rate": 1.0, "comment": "무기 강화 자금"})
        self.assertIn("$", shop["pin_hash"])
        bank = self.bank(data["shop"]["id"])
        self.assertEqual(bank["limit"], 1000000)
        self.assertEqual(bank["borrowed"], 0)
        self.assertEqual(bank["remaining"], 1000000)
        self.assertEqual(bank["grace_days"], 3)
        self.assertEqual(bank["daily_rate"], 1.0)
        self.assertEqual(bank["terms"], "무이자 3일 · 이후 하루 1%")
        self.assertEqual(bank["loans"], [])
        self.assertFalse(contains_key(data, "pin_hash"))
        self.assertFalse(contains_key(data, "cancel_hash"))

    def test_bank_in_shop_list(self):
        shop_id = self.create_bank()["shop"]["id"]
        self.apply_loan(shop_id, "250000")
        row = self.ok_json(self.client.get("/guild/api/shops"))["shops"][0]
        self.assertEqual(row["type"], "bank")
        self.assertEqual(row["bank"]["limit"], 1000000)
        self.assertEqual(row["bank"]["borrowed"], 250000)
        self.assertEqual(row["bank"]["remaining"], 750000)
        self.assertEqual(row["bank"]["active_loans"], 1)

    def test_amount_input_units(self):
        data = self.create_bank(limit="100만", grace="3", rate="0.5")
        bank = self.bank(data["shop"]["id"])
        self.assertEqual(bank["limit"], 1000000)
        self.assertEqual(bank["daily_rate"], 0.5)
        shop = self.create_bank(name="별빛 은행", limit="1,000,000원", rate="1")["shop"]
        self.assertEqual(self.bank(shop["id"])["limit"], 1000000)

    def test_bank_validation(self):
        self.create_bank(limit="", expect=400)
        self.create_bank(limit="열흘", expect=400)
        self.create_bank(limit="-100", expect=400)
        self.create_bank(limit="1.5", expect=400)
        self.create_bank(grace="3.5", expect=400)
        self.create_bank(grace="-1", expect=400)
        self.create_bank(rate="101", expect=400)
        self.create_bank(rate="abc", expect=400)
        self.create_bank(rate="1.234", expect=400)
        self.assertEqual(self.state()["shops"], {})

    # 신청 / 한도 ------------------------------------------------------
    def test_loan_apply_deducts_remaining(self):
        shop_id = self.create_bank()["shop"]["id"]
        data = self.apply_loan(shop_id, "400000", memo="방어구")
        self.assertTrue(data["ok"])
        self.assertIn("400,000원", data["message"])
        bank = data["detail"]["bank"]
        self.assertEqual(bank["borrowed"], 400000)
        self.assertEqual(bank["remaining"], 600000)
        self.assertEqual(bank["active_loans"], 1)
        loan = bank["loans"][0]
        self.assertEqual(loan["user_name"], "겨울달")
        self.assertEqual(loan["amount"], 400000)
        self.assertEqual(loan["memo"], "방어구")
        self.assertEqual(loan["status"], "active")
        self.assertEqual(loan["interest"], 0)
        self.assertEqual(loan["total"], 400000)
        self.assertEqual(loan["terms"], "무이자 3일 · 이후 하루 1%")
        self.assertTrue(loan["can_cancel"])
        self.assertEqual(self.state()["loans"][1]["date"], GW.today_str())
        # 취소 PIN 해시는 응답에 없다
        self.assertFalse(contains_key(data, "cancel_hash"))
        self.assertFalse(contains_value(data, "1111"))

    def test_over_limit_is_rejected(self):
        shop_id = self.create_bank()["shop"]["id"]
        self.apply_loan(shop_id, "1000001", expect=409)
        data = self.apply_loan(shop_id, "600000")
        self.assertEqual(data["detail"]["bank"]["remaining"], 400000)
        self.apply_loan(shop_id, "400001", user_name="하늘별", expect=409)
        self.apply_loan(shop_id, "400000", user_name="하늘별")
        self.assertEqual(self.bank(shop_id)["remaining"], 0)
        self.apply_loan(shop_id, "1", user_name="달빛", expect=409)

    def test_loan_amount_and_field_validation(self):
        shop_id = self.create_bank()["shop"]["id"]
        self.apply_loan(shop_id, "0", expect=400)
        self.apply_loan(shop_id, "", expect=400)
        self.apply_loan(shop_id, "열만원", expect=400)
        self.apply_loan(shop_id, "1000.5", expect=400)
        self.apply_loan(shop_id, "1000", user_name="", expect=400)
        response = self.post("/guild/api/bank/loan", {"shop_id": shop_id, "amount": "1000", "user_name": "겨울달"})
        self.assertEqual(response.status_code, 400)  # 취소용 PIN 없음

    def test_bank_only_shop_type_accepts_loans(self):
        craft = self.create_shop()["shop"]["id"]
        self.apply_loan(craft, "1000", expect=400)
        self.assertEqual(self.post("/guild/api/bank/loan", {"shop_id": 999, "amount": 1, "user_name": "a", "cancel_pin": "1111"}).status_code, 404)

    def test_closed_bank_rejects_new_loans(self):
        shop_id = self.create_bank()["shop"]["id"]
        self.owner_action(shop_id, "shop_close")
        self.apply_loan(shop_id, "10000", expect=409)

    # 이자 계산 --------------------------------------------------------
    def test_interest_grace_then_daily_simple(self):
        shop_id = self.create_bank()["shop"]["id"]
        self.add_loan_direct(shop_id, amount=1000000, date="2026-12-01")
        cases = [
            ("2026-12-01", 0, 0, 0, 1000000),
            ("2026-12-03", 2, 0, 0, 1000000),
            ("2026-12-04", 3, 0, 0, 1000000),   # 3일째까지 무이자
            ("2026-12-05", 4, 1, 10000, 1010000),
            ("2026-12-06", 5, 2, 20000, 1020000),  # 5일째 · 이자 2일 적용
        ]
        for today, days, over, interest, total in cases:
            calc = GW.loan_calc(self.state()["loans"][1], today)
            self.assertEqual((calc["days"], calc["over_days"], calc["interest"], calc["total"]),
                             (days, over, interest, total))
            row = GW.shop_detail_payload(copy.deepcopy(self.state()), shop_id, today=today)["bank"]["loans"][0]
            self.assertEqual((row["days"], row["over_days"], row["interest"], row["total"]),
                             (days, over, interest, total))
            self.assertEqual(row["can_cancel"], days <= 3)
        self.assertEqual(
            GW.shop_detail_payload(copy.deepcopy(self.state()), shop_id, today="2026-12-06")["bank"]["loans"][0]["label"],
            "5일째 · 이자 2일 적용",
        )

    def test_decimal_rate_and_rounding(self):
        shop_id = self.create_bank(rate="0.5", limit="1000000")["shop"]["id"]
        self.add_loan_direct(shop_id, amount=1000000, date="2026-12-01")
        calc = GW.loan_calc(self.state()["loans"][1], "2026-12-05")  # 무이자 3일 → 이자 1일
        self.assertEqual(calc["interest"], 5000)
        self.assertEqual(calc["total"], 1005000)
        # 반올림: 150원 × 1% × 1일 = 1.5원 → 2원
        shop2 = self.create_bank(name="별빛 은행", limit="1000", rate="1")["shop"]["id"]
        self.add_loan_direct(shop2, amount=150, user_name="하늘별", date="2026-12-01")
        self.assertEqual(GW.loan_calc(self.state()["loans"][2], "2026-12-05")["interest"], 2)

    def test_zero_grace_days_charges_from_first_day(self):
        shop_id = self.create_bank(grace="0")["shop"]["id"]
        self.add_loan_direct(shop_id, amount=1000000, date="2026-12-01")
        loan = self.state()["loans"][1]
        self.assertEqual(GW.loan_calc(loan, "2026-12-01")["interest"], 0)
        self.assertEqual(GW.loan_calc(loan, "2026-12-02")["interest"], 10000)
        self.assertFalse(GW.shop_detail_payload(copy.deepcopy(self.state()), shop_id, today="2026-12-02")["bank"]["loans"][0]["can_cancel"])

    # 상환 / 취소 -------------------------------------------------------
    def test_owner_repays_loan(self):
        shop_id = self.create_bank()["shop"]["id"]
        loan_id = self.apply_loan(shop_id, "400000")["detail"]["bank"]["loans"][0]["id"]
        data = self.owner_action(shop_id, "loan_repay", {"loan_id": loan_id})
        self.assertIn("상환 완료", data["message"])
        self.assertIn("400,000원", data["message"])
        bank = data["detail"]["bank"]
        self.assertEqual(bank["borrowed"], 0)
        self.assertEqual(bank["remaining"], 1000000)
        self.assertEqual(bank["loans"][0]["status"], "repaid")
        self.assertEqual(bank["loans"][0]["paid"], 400000)
        self.assertEqual(self.owner_action(shop_id, "loan_repay", {"loan_id": loan_id}, expect=409)["error"],
                         "이미 상환·취소된 대출입니다.")

    def test_owner_repay_records_interest_at_that_day(self):
        shop_id = self.create_bank()["shop"]["id"]
        loan_id = self.add_loan_direct(shop_id, amount=1000000, date="2026-12-01")["id"]
        # 5일째(무이자 3일 → 이자 2일)에 상환한 기록을 남긴다
        state = self.state()
        event = GW.build_loan_close(state, state["shops"][shop_id], {"loan_id": loan_id}, repay=True, today="2026-12-06")
        self.assertEqual((event["days"], event["interest"], event["total"]), (5, 20000, 1020000))
        GW.apply_event(state, event)
        row = GW.shop_detail_payload(copy.deepcopy(state), shop_id, today="2027-01-10", owner=True)["bank"]["loans"][0]
        self.assertEqual(row["status"], "repaid")
        self.assertEqual((row["days"], row["interest"], row["total"], row["paid"]), (5, 20000, 1020000, 1020000))

    def test_owner_cancels_loan_and_restores_limit(self):
        shop_id = self.create_bank()["shop"]["id"]
        loan_id = self.apply_loan(shop_id, "300000")["detail"]["bank"]["loans"][0]["id"]
        data = self.owner_action(shop_id, "loan_cancel", {"loan_id": loan_id})
        self.assertIn("취소", data["message"])
        self.assertEqual(data["detail"]["bank"]["remaining"], 1000000)
        self.assertEqual(data["detail"]["bank"]["loans"][0]["status"], "canceled")

    def test_guest_cancel_within_grace_with_pin(self):
        shop_id = self.create_bank(owner_discord_id="102")["shop"]["id"]
        loan_id = self.apply_loan(shop_id, "300000")["detail"]["bank"]["loans"][0]["id"]
        self.owner_user.sent.clear()
        self.assertEqual(self.post("/guild/api/bank/cancel", {"id": loan_id, "pin": "9999"}).status_code, 403)
        data = self.ok_json(self.post("/guild/api/bank/cancel", {"id": loan_id, "pin": "1111"}))
        self.assertIn("취소", data["message"])
        self.assertEqual(data["detail"]["bank"]["remaining"], 1000000)
        self.assertEqual(self.state()["loans"][loan_id]["status"], "canceled")
        self.assertEqual(self.state()["loans"][loan_id]["closed_by"], "guest")
        titles = [item["embed"].title for item in self.owner_user.sent]
        self.assertTrue(any("대출 신청이 취소" in title for title in titles))
        self.assertEqual(self.post("/guild/api/bank/cancel", {"id": loan_id, "pin": "1111"}).status_code, 409)

    def test_guest_cancel_blocked_after_grace(self):
        shop_id = self.create_bank()["shop"]["id"]
        loan_id = self.add_loan_direct(shop_id, amount=1000000, date="2026-01-01")["id"]
        response = self.post("/guild/api/bank/cancel", {"id": loan_id, "pin": "1111"})
        self.assertEqual(response.status_code, 409)
        self.assertIn("무이자 기간이 지난", response.get_json()["error"])
        self.assertEqual(self.state()["loans"][loan_id]["status"], "active")

    def test_guest_cancel_unknown_loan(self):
        self.assertEqual(self.post("/guild/api/bank/cancel", {"id": 99, "pin": "1111"}).status_code, 404)

    # 설정 변경 --------------------------------------------------------
    def test_bank_settings_update(self):
        created = self.create_bank()
        shop_id = created["shop"]["id"]
        # 조건을 바꾸기 전에 받은 대출 → 예전 조건(3일·1%) 고정
        old_id = self.apply_loan(shop_id, "100000", user_name="겨울달")["detail"]["bank"]["loans"][0]["id"]
        data = self.owner_action(shop_id, "bank_settings", {
            "bank_limit": "200만", "bank_grace_days": "5", "bank_daily_rate": "0.5",
            "bank_comment": "이번 주 이벤트 금리",
        })
        bank = data["detail"]["bank"]
        self.assertEqual((bank["limit"], bank["grace_days"], bank["daily_rate"]), (2000000, 5, 0.5))
        self.assertEqual(bank["comment"], "이번 주 이벤트 금리")
        self.assertEqual(bank["terms"], "무이자 5일 · 이후 하루 0.5%")
        # 새 대출은 바뀐 조건으로
        new = self.apply_loan(shop_id, "100000", user_name="하늘별")
        rows = {row["id"]: row for row in new["detail"]["bank"]["loans"]}
        self.assertEqual(rows[old_id]["grace_days"], 3)
        self.assertEqual(rows[old_id]["daily_rate"], 1.0)
        new_id = max(rows)
        self.assertEqual(rows[new_id]["grace_days"], 5)
        self.assertEqual(rows[new_id]["daily_rate"], 0.5)
        self.assertEqual(rows[new_id]["terms"], "무이자 5일 · 이후 하루 0.5%")

    def test_bank_comment_keeps_line_breaks_up_to_500_chars(self):
        """은행 안내는 여러 줄로 500자까지 — 줄바꿈은 지워지지 않고 그대로 남는다."""
        comment = "첫 줄: 무기 강화 자금 대출\n둘째 줄: 주말엔 상환 확인이 늦을 수 있어요.\n" + ("가" * 300)
        data = self.create_bank(comment=comment)
        shop = self.state()["shops"][data["shop"]["id"]]
        self.assertEqual(shop["bank"]["comment"], comment)
        self.assertIn("\n둘째 줄", shop["bank"]["comment"])
        self.assertLessEqual(len(shop["bank"]["comment"]), 500)
        # 주인 모드 설정 저장도 같다
        updated = self.owner_action(data["shop"]["id"], "bank_settings", {
            "bank_comment": comment + "\n",
        })["detail"]["bank"]
        self.assertEqual(updated["comment"], comment)

    def test_bank_comment_over_500_chars_rejected(self):
        response = self.create_bank(comment="가" * 501, expect=400)
        self.assertIn("500자", response["error"])
        shop_id = self.create_bank(comment="" )["shop"]["id"]
        response = self.owner_action(shop_id, "bank_settings", {"bank_comment": "가" * 501}, expect=400)
        self.assertIn("500자", response["error"])

    def test_limit_cannot_drop_below_borrowed(self):
        shop_id = self.create_bank()["shop"]["id"]
        self.apply_loan(shop_id, "400000")
        response = self.owner_action(shop_id, "bank_settings", {"bank_limit": "300000"}, expect=409)
        self.assertIn("대출 중인 금액", response["error"])
        self.assertEqual(self.bank(shop_id)["limit"], 1000000)

    def test_bank_settings_need_bank_type_and_owner_pin(self):
        goods = self.create_shop(name="달빛 상점", shop_type="goods", pin="4321")["shop"]["id"]
        self.owner_action(goods, "bank_settings", {"bank_limit": "10000"}, pin="4321", expect=400)
        bank = self.create_bank()["shop"]["id"]
        response = self.post("/guild/api/shop/action", {
            "shop_id": bank, "pin": "9999", "action": "bank_settings", "bank_limit": "10000",
        })
        self.assertEqual(response.status_code, 403)

    # 삭제 / 복원 -------------------------------------------------------
    def test_shop_delete_blocked_by_active_loan(self):
        shop_id = self.create_bank()["shop"]["id"]
        loan_id = self.apply_loan(shop_id, "100000")["detail"]["bank"]["loans"][0]["id"]
        response = self.owner_action(shop_id, "shop_delete", expect=409)
        self.assertIn("대출", response["error"])
        self.owner_action(shop_id, "loan_repay", {"loan_id": loan_id})
        self.owner_action(shop_id, "shop_delete")
        state = self.state()
        self.assertEqual(state["shops"], {})
        self.assertEqual(state["loans"], {})

    def test_restore_keeps_bank_settings_and_loans(self):
        shop_id = self.create_bank()["shop"]["id"]
        kept = self.apply_loan(shop_id, "300000", user_name="겨울달")["detail"]["bank"]["loans"][0]["id"]
        paid = self.apply_loan(shop_id, "200000", user_name="하늘별")["detail"]["bank"]["loans"][0]["id"]
        self.owner_action(shop_id, "loan_repay", {"loan_id": paid})
        self.owner_action(shop_id, "bank_settings", {"bank_limit": "2000000", "bank_grace_days": "2", "bank_daily_rate": "1.5", "bank_comment": "금리 인상"})
        expected = copy.deepcopy(self.state())
        self.rebuild()
        restored = self.state()
        self.assertEqual(restored["shops"], expected["shops"])
        self.assertEqual(restored["loans"], expected["loans"])
        self.assertEqual(restored["next_loan_id"], expected["next_loan_id"])
        self.assertEqual(restored["shops"][shop_id]["bank"]["limit"], 2000000)
        self.assertEqual(restored["loans"][kept]["status"], "active")
        self.assertEqual(restored["loans"][paid]["status"], "repaid")
        self.assertEqual(restored["loans"][paid]["paid"], 200000)
        # 주인 PIN·신청자 PIN 이 복원 뒤에도 그대로 동작한다
        self.ok_json(self.post("/guild/api/shop/unlock", {"shop_id": shop_id, "pin": "1234"}))
        self.ok_json(self.post("/guild/api/bank/cancel", {"id": kept, "pin": "1111"}))
        # 다음 대출 번호는 이어진다
        next_id = expected["next_loan_id"]
        self.assertEqual(self.add_loan_direct(shop_id, amount=1000)["id"], next_id)

    # 🔔 DM 알림 -------------------------------------------------------
    def test_loan_apply_sends_owner_dm(self):
        shop_id = self.create_bank(owner_discord_id="102")["shop"]["id"]
        self.owner_user.sent.clear()
        self.apply_loan(shop_id, "500000", user_name="하늘별", memo="무기 강화")
        self.assertEqual(len(self.owner_user.sent), 1)
        embed = self.owner_user.sent[0]["embed"]
        self.assertIn("새 대출 신청", embed.title)
        fields = {field.name: field.value for field in embed.fields}
        self.assertEqual(fields["👤 신청자"], "하늘별")
        self.assertIn("500,000원", fields["💰 빌린 금액"])
        self.assertIn("무이자 3일 · 이후 하루 1%", fields["📈 조건"])
        self.assertIn("500,000원", fields["💵 오늘 상환하면"])
        self.assertEqual(fields["📝 메모"], "무기 강화")

    def test_loan_dm_failure_never_blocks(self):
        shop_id = self.create_bank(owner_discord_id="102")["shop"]["id"]
        self.owner_user.fail = discord.Forbidden(SimpleNamespace(status=403, reason="x"), "DM 차단")
        data = self.apply_loan(shop_id, "100000")
        self.assertTrue(data["ok"])
        self.assertFalse(data["dm"]["ok"])
        self.assertEqual(data["dm"]["reason"], "forbidden")
        self.assertEqual(self.bank(shop_id)["borrowed"], 100000)

    def test_bank_without_owner_link_sends_no_dm(self):
        shop_id = self.create_bank()["shop"]["id"]
        data = self.apply_loan(shop_id, "100000")
        self.assertIsNone(data["dm"])


class TestBankUI(unittest.TestCase):
    """은행 상점 화면(생성 폼 · 대출 신청 · 이자 표시 · 가이드)이 JS/HTML/CSS에 실려 나가는지."""

    def setUp(self):
        self.client = B.app.test_client()

    def js(self):
        return self.client.get("/static/guild.js").get_data(as_text=True)

    def test_js_has_bank_type_and_api(self):
        js = self.js()
        for marker in (
            "bank: '은행'", "🏦 은행 (대출 한도·이자 정산)",
            "/guild/api/bank/loan", "/guild/api/bank/cancel",
            "function renderBankBoard", "function renderBankSummary", "function renderLoanForm",
            "function renderBankSettingsForm", "function bankCalc", "function wonText",
            "bank_settings", "loan_repay", "loan_cancel",
            "대출 신청하기", "상환 완료", "신청 취소",
            "총 대출 한도 (원)", "무이자 기간 (일)", "이후 하루 이자율 (%)",
            "현재 이자", "총 상환액", "남은 대출 가능",
        ):
            self.assertIn(marker, js)

    def test_js_bank_calc_matches_rules(self):
        js = self.js()
        self.assertIn("var over = Math.max(0, days - grace);", js)
        self.assertIn("Math.round(amount * bps * over / 10000)", js)
        self.assertIn("일째 · 이자 '", js)

    def test_page_guide_explains_bank(self):
        page = self.client.get("/guild").get_data(as_text=True)
        for text in (
            "🏦 은행(대출) 상점", "총 대출 한도", "무이자 기간",
            "하루 이자율", "5일째 · 이자 2일 적용", "무이자 3일", "하루 1%",
            "500,000원 (50만원)", "대출 신청하기", "상환 완료",
        ):
            self.assertIn(text, page)

    def test_css_styles_bank(self):
        css = self.client.get("/static/guild.css").get_data(as_text=True)
        for selector in (
            ".type-badge.bank", ".bank-summary", ".bank-stats", ".bank-stat",
            ".bank-progress", ".bank-loan", ".bank-loan-money", ".bank-loan-meta",
            ".bank-amount-preview", ".bank-create-block",
            ".notice-box", ".notice-box.bank-notice", ".notice-label", ".notice-text",
            ".notice-input", ".bank-example", ".item-desc",
        ):
            self.assertIn(selector, css)

    def test_bank_comment_renders_as_notice_box(self):
        """은행 안내는 연한 slot-comment 문단이 아니라 라벨 있는 안내 박스로 나간다."""
        js = self.js()
        self.assertIn("function noticeBox", js)
        self.assertIn("function noticeInput", js)
        self.assertIn("noticeBox('💬 은행 안내', bank.comment, 'bank-notice')", js)
        self.assertNotIn("{ class: 'slot-comment', text: bank.comment }", js)

    def test_notice_and_slot_comment_are_readable(self):
        css = self.client.get("/static/guild.css").get_data(as_text=True)

        def rule(selector):
            start = css.find(selector + " {")
            self.assertNotEqual(start, -1, selector + " 규칙이 없습니다")
            start = css.index("{", start) + 1
            return css[start:css.index("}", start)]

        notice = rule(".notice-text")
        self.assertIn("white-space: pre-wrap", notice)
        self.assertIn("overflow-wrap: anywhere", notice)
        self.assertIn("color: #1f2937", notice)
        self.assertIn("font-size: 0.95rem", notice)
        slot = rule(".slot-comment")
        self.assertIn("white-space: pre-wrap", slot)
        self.assertIn("color: #374151", slot)
        self.assertIn("font-size: 0.9rem", slot)


# ---------------------------------------------------------------- 12. ⛏️ 광부 상점
class TestMinerShop(WebTestCase):
    """광부 · 광물·나무 의뢰 상점 — 생성(기본 루비·크리스탈·토파즈·나무) · 광물·나무 추가/수정 · 채광 의뢰 ·
    PIN 취소 · 주인 채광 완료 · 휴점 차단 · DB 이벤트 재생."""

    def setUp(self):
        super().setUp()
        self.owner_user = FakeUser(102, "겨울달")
        self.fake_bot.users = {
            100: FakeUser(100, "달빛"),
            101: FakeUser(101, "루나"),
            102: self.owner_user,
            103: FakeUser(103, "하늘별"),
        }

    # helpers
    def create_miner(self, *, name="달빛 광산", ores=None, comment="", pin="1234",
                     owner_discord_id="", expect=200):
        body = {
            "name": name, "owner": "루나", "type": "miner", "pin": pin,
            "mine_comment": comment,
        }
        if ores is not None:
            body["mine_ores"] = ores
        if owner_discord_id:
            body["owner_discord_id"] = owner_discord_id
        response = self.post("/guild/api/shop/create", body)
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    def order(self, shop_id, *, ore_id=None, ore_name=None, qty=5, user_name="겨울달",
              memo="", pin="1111", mode=None, expect=200):
        body = {"shop_id": shop_id, "qty": qty, "user_name": user_name, "memo": memo, "cancel_pin": pin}
        if ore_id is not None:
            body["ore_id"] = ore_id
        if ore_name is not None:
            body["ore_name"] = ore_name
        if mode is not None:
            body["mode"] = mode
        response = self.post("/guild/api/mine/order", body)
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    def mine(self, shop_id, owner=False):
        return self.detail(shop_id)["mine"]

    def ore_id(self, shop_id, name):
        for ore in self.mine(shop_id)["ores"]:
            if ore["name"] == name:
                return ore["id"]
        raise AssertionError(name + " 광물이 없습니다")

    def rebuild(self):
        GW.FORGE_STATE.clear()
        real_bot = B.bot
        try:
            B.bot = self.fake_bot
            asyncio.run(B.fetch_database_from_channel(self.guild))
        finally:
            B.bot = real_bot

    # 생성 -------------------------------------------------------------
    def test_create_miner_shop_with_default_ores(self):
        data = self.create_miner(comment="루비·크리스탈·토파즈·나무를 캐 드려요")
        self.assertTrue(data["ok"])
        self.assertEqual(data["shop"]["type"], "miner")
        shop_id = data["shop"]["id"]
        mine = self.mine(shop_id)
        self.assertEqual([ore["name"] for ore in mine["ores"]], ["루비", "크리스탈", "토파즈", "나무"])
        self.assertTrue(all(ore["active"] for ore in mine["ores"]))
        self.assertEqual(mine["comment"], "루비·크리스탈·토파즈·나무를 캐 드려요")
        self.assertEqual(mine["ores"][0]["price"], "")
        self.assertEqual(mine["orders"], [])
        self.assertEqual(mine["active_orders"], 0)
        shop = self.state()["shops"][shop_id]
        self.assertIn("$", shop["pin_hash"])
        self.assertFalse(contains_key(data, "pin_hash"))
        self.assertFalse(contains_key(data, "cancel_hash"))

    def test_old_three_ore_form_still_gets_exactly_three(self):
        """예전 화면(나무 없이 루비·크리스탈·토파즈만 보내던 폼)과 그대로 호환된다."""
        data = self.create_miner(ores=[
            {"name": "루비", "active": True},
            {"name": "크리스탈", "active": True},
            {"name": "토파즈", "active": True},
        ])
        mine = self.mine(data["shop"]["id"])
        self.assertEqual([ore["name"] for ore in mine["ores"]], ["루비", "크리스탈", "토파즈"])

    def test_wood_default_can_be_ordered(self):
        shop_id = self.create_miner()["shop"]["id"]
        data = self.order(shop_id, ore_name="나무", qty=20)
        self.assertIn("나무 · 여명 20개", data["message"])
        self.assertEqual(data["detail"]["mine"]["orders"][0]["ore_name"], "나무")

    def test_wood_can_be_added_and_paused(self):
        shop_id = self.create_miner()["shop"]["id"]
        added = self.owner_action(shop_id, "mine_ore_add", {"name": "원목"})
        self.assertIn("광물을 추가", added["message"])
        wood_id = self.ore_id(shop_id, "원목")
        self.owner_action(shop_id, "mine_ore_update", {"ore_id": wood_id, "active": False})
        self.order(shop_id, ore_name="원목", expect=409)
        self.order(shop_id, ore_name="나무", qty=1)

    def test_create_with_prices_extra_ores_and_unchecked_default(self):
        data = self.create_miner(ores=[
            {"name": "루비", "price": "3개당 1,000골드"},
            {"name": "크리스탈", "price": "3개당 1,500골드", "active": True},
            {"name": "토파즈", "price": "", "active": False},
            {"name": "사파이어", "price": "1개당 2,000골드"},
        ])
        mine = self.mine(data["shop"]["id"])
        self.assertEqual([ore["name"] for ore in mine["ores"]], ["루비", "크리스탈", "사파이어"])
        self.assertEqual(mine["ores"][0]["price"], "3개당 1,000골드")
        self.assertEqual(mine["ores"][2]["price"], "1개당 2,000골드")
        self.assertEqual(mine["ores"], sorted(mine["ores"], key=lambda ore: ore["id"]))

    def test_create_requires_at_least_one_ore(self):
        response = self.create_miner(ores=[], expect=400)
        self.assertIn("광물", response["error"])
        self.assertEqual(self.state()["shops"], {})

    def test_ore_name_and_price_validation(self):
        self.create_miner(ores=[{"name": "가" * 21}], expect=400)
        self.create_miner(ores=[{"name": "루비", "price": "가" * 101}], expect=400)
        self.create_miner(ores=[{"name": "   "}], expect=400)
        self.assertEqual(self.state()["shops"], {})

    def test_miner_in_shop_list(self):
        shop_id = self.create_miner()["shop"]["id"]
        self.order(shop_id, ore_name="루비", qty=3)
        row = self.ok_json(self.client.get("/guild/api/shops"))["shops"][0]
        self.assertEqual(row["type"], "miner")
        self.assertEqual(row["mine"]["ores"], 4)
        self.assertEqual(row["mine"]["active_orders"], 1)

    # 채광 의뢰 -------------------------------------------------------
    def test_order_for_each_default_ore(self):
        shop_id = self.create_miner()["shop"]["id"]
        data = self.order(shop_id, ore_id=self.ore_id(shop_id, "루비"), qty=3, memo="오늘 저녁까지")
        self.assertIn("루비 · 여명 3개", data["message"])
        mine = data["detail"]["mine"]
        self.assertEqual(mine["active_orders"], 1)
        row = mine["orders"][0]
        self.assertEqual(row["ore_name"], "루비")
        self.assertEqual(row["qty"], 3)
        self.assertEqual(row["user_name"], "겨울달")
        self.assertEqual(row["memo"], "오늘 저녁까지")
        self.assertEqual(row["status"], "active")
        self.assertTrue(row["can_cancel"])
        self.assertFalse(contains_key(data, "cancel_hash"))
        self.assertFalse(contains_value(data, "1111"))
        # 한 사람이 여러 의뢰를 맡길 수 있으니(중복 차단은 진행 중 1건) 닉네임을 달리해 둔다.
        self.order(shop_id, ore_name="크리스탈", qty=10, user_name="하늘별")
        self.order(shop_id, ore_name="토파즈", qty=9999, user_name="루나")
        mine = self.mine(shop_id)
        self.assertEqual([row["ore_name"] for row in mine["orders"]], ["토파즈", "크리스탈", "루비"])

    def test_order_validation(self):
        shop_id = self.create_miner()["shop"]["id"]
        ruby = self.ore_id(shop_id, "루비")
        self.assertIn("여명 수량", self.order(shop_id, ore_id=ruby, qty=0, expect=400)["error"])
        self.assertIn("여명 수량", self.order(shop_id, ore_id=ruby, qty=10000, expect=400)["error"])
        self.assertIn("여명 개수", self.order(shop_id, ore_id=ruby, qty="세 개", expect=400)["error"])
        self.order(shop_id, ore_id=ruby, user_name="", expect=400)
        self.order(shop_id, ore_id=ruby, qty=1, pin="12", expect=400)
        self.order(shop_id, ore_name="금", expect=404)
        self.order(shop_id, ore_id=99, expect=404)
        self.assertEqual(self.state()["mine_orders"], {})

    def test_order_requires_miner_shop(self):
        craft = self.create_shop()["shop"]["id"]
        self.order(craft, ore_name="루비", expect=400)
        # 제작·물품 상점의 /guild/api/reserve 는 광부 상점을 받지 않는다
        miner = self.create_miner(name="별빛 광산")["shop"]["id"]
        self.reserve(miner, {"user_name": "겨울달", "qty": 1, "cancel_pin": "1111"}, expect=400)

    def test_closed_miner_rejects_new_orders(self):
        shop_id = self.create_miner()["shop"]["id"]
        self.owner_action(shop_id, "shop_close")
        response = self.order(shop_id, ore_name="루비", expect=409)
        self.assertIn("휴점", response["error"])
        self.owner_action(shop_id, "shop_reopen")
        self.order(shop_id, ore_name="루비")

    def test_paused_ore_is_blocked(self):
        shop_id = self.create_miner()["shop"]["id"]
        ruby = self.ore_id(shop_id, "루비")
        self.owner_action(shop_id, "mine_ore_update", {"ore_id": ruby, "active": False})
        response = self.order(shop_id, ore_id=ruby, expect=409)
        self.assertIn("받지 않습니다", response["error"])
        self.order(shop_id, ore_name="크리스탈")

    # 바로 구매 (경매장 시가) ------------------------------------------
    def test_dawn_mode_is_default(self):
        """mode 를 보내지 않는 기존 화면 그대로 여명 의뢰로 접수된다."""
        shop_id = self.create_miner()["shop"]["id"]
        row = self.order(shop_id, ore_name="루비", qty=5)["detail"]["mine"]["orders"][0]
        self.assertEqual(row["mode"], "dawn")
        self.assertEqual(row["mode_label"], "여명 의뢰")
        self.assertEqual(row["summary"], "루비 · 여명 5개")
        self.assertEqual(self.state()["mine_orders"][row["id"]]["mode"], "dawn")
        explicit = self.order(shop_id, ore_name="크리스탈", qty=2, user_name="하늘별", mode="dawn")
        self.assertEqual(explicit["detail"]["mine"]["orders"][0]["mode"], "dawn")
        self.assertIn("여명 2개", explicit["message"])

    def test_buy_mode_order_and_guest_display(self):
        shop_id = self.create_miner()["shop"]["id"]
        data = self.order(shop_id, ore_name="루비", qty=10, mode="buy")
        self.assertIn("바로 구매", data["message"])
        self.assertIn("경매장 시가", data["message"])
        row = data["detail"]["mine"]["orders"][0]
        self.assertEqual(row["mode"], "buy")
        self.assertEqual(row["mode_label"], "바로 구매 (경매장 시가)")
        self.assertEqual(row["summary"], "루비 · 10개 구매 (경매장 시가)")
        self.assertEqual(row["qty"], 10)
        self.assertTrue(row["can_cancel"])
        self.assertEqual(self.state()["mine_orders"][row["id"]]["mode"], "buy")
        self.assertFalse(contains_key(data, "cancel_hash"))
        self.assertFalse(contains_value(data, "1111"))

    def test_buy_mode_accepts_order_kind_alias_and_rejects_unknown_mode(self):
        shop_id = self.create_miner()["shop"]["id"]
        data = self.ok_json(self.post("/guild/api/mine/order", {
            "shop_id": shop_id, "order_kind": "buy", "ore_name": "루비", "qty": 4,
            "user_name": "겨울달", "cancel_pin": "1111",
        }))
        self.assertEqual(data["detail"]["mine"]["orders"][0]["mode"], "buy")
        bad = self.post("/guild/api/mine/order", {
            "shop_id": shop_id, "mode": "trade", "ore_name": "크리스탈", "qty": 4,
            "user_name": "하늘별", "cancel_pin": "1111",
        })
        self.assertEqual(bad.status_code, 400)
        self.assertIn("신청 방식", bad.get_json()["error"])
        self.assertEqual(self.detail(shop_id)["mine"]["active_orders"], 1)

    def test_buy_quantity_validation(self):
        shop_id = self.create_miner()["shop"]["id"]
        self.assertIn("구매 수량", self.order(shop_id, ore_name="루비", qty=0, mode="buy", expect=400)["error"])
        self.assertIn("구매 수량", self.order(shop_id, ore_name="루비", qty=10000, mode="buy", expect=400)["error"])
        self.assertIn("구매 수량", self.order(shop_id, ore_name="루비", qty="열 개", mode="buy", expect=400)["error"])
        self.assertEqual(self.state()["mine_orders"], {})

    def test_duplicate_guard_counts_dawn_and_buy_together(self):
        shop_id = self.create_miner()["shop"]["id"]
        self.order(shop_id, ore_name="루비", qty=3)
        blocked = self.order(shop_id, ore_name="크리스탈", qty=2, mode="buy", expect=409)
        self.assertEqual(blocked["error"], "이미 예약이 진행 중입니다.")
        first = self.mine(shop_id)["orders"][0]["id"]
        self.owner_action(shop_id, "mine_order_done", {"order_id": first})
        buy = self.order(shop_id, ore_name="나무", qty=7, mode="buy")
        self.assertEqual(buy["detail"]["mine"]["orders"][0]["mode"], "buy")
        self.order(shop_id, ore_name="루비", qty=1, expect=409)

    def test_paused_ore_blocks_buy_too_and_restore_keeps_mode(self):
        shop_id = self.create_miner()["shop"]["id"]
        ruby = self.ore_id(shop_id, "루비")
        self.owner_action(shop_id, "mine_ore_update", {"ore_id": ruby, "active": False})
        self.order(shop_id, ore_id=ruby, qty=5, mode="buy", expect=409)
        self.order(shop_id, ore_name="나무", qty=8, mode="buy")
        expected = copy.deepcopy(self.state())
        self.rebuild()
        self.assertEqual(self.state()["mine_orders"], expected["mine_orders"])
        self.assertEqual(list(self.state()["mine_orders"].values())[0]["mode"], "buy")
        self.assertEqual(self.mine(shop_id)["orders"][0]["mode"], "buy")

    def test_legacy_order_event_without_mode_reads_as_dawn(self):
        """mode 가 없던 예전 FORGE_LOG 이벤트도 여명 의뢰로 그대로 읽는다."""
        state = GW._blank_state()
        GW.apply_event(state, {
            "v": GW.EVENT_VERSION, "action": "mine_order_create", "id": 3, "shop_id": 1, "ore_id": 1,
            "ore_name": "루비", "qty": 5, "user_name": "겨울달", "memo": "",
            "status": "active", "created_at": "2026-12-01 10:00",
        })
        order = state["mine_orders"][3]
        self.assertEqual(order["mode"], "dawn")
        payload = GW.mine_order_payload(state, order, owner=True)
        self.assertEqual(payload["mode"], "dawn")
        self.assertEqual(payload["summary"], "루비 · 여명 5개")

    def test_buy_order_embeds_are_distinct(self):
        shop_id = self.create_miner(owner_discord_id="102")["shop"]["id"]
        self.owner_user.sent.clear()
        self.order(shop_id, ore_name="루비", qty=10, mode="buy", user_name="하늘별", memo="내일 거래")
        embed = self.owner_user.sent[0]["embed"]
        self.assertIn("바로 구매", embed.title)
        fields = {field.name: field.value for field in embed.fields}
        self.assertEqual(fields["👤 구매자"], "하늘별")
        self.assertEqual(fields["🛒 구매"], "루비 · 10개 구매 (경매장 시가)")
        self.assertEqual(fields["💱 가격"], "경매장 시가 기준")
        self.assertEqual(fields["📝 메모"], "내일 거래")
        # 주인 완료 — 바로 구매는 '구매 완료' 로 알린다
        order_id = self.detail(shop_id)["mine"]["orders"][0]["id"]
        done = self.owner_action(shop_id, "mine_order_done", {"order_id": order_id})
        self.assertIn("구매 완료", done["message"])
        done_embed = GW.build_mine_order_dm_embed(
            self.state(), self.state()["shops"][shop_id], self.state()["mine_orders"][order_id], kind="done"
        )
        self.assertIn("바로 구매를 완료", done_embed.title)

    def test_buy_guest_cancel_embed_says_buy(self):
        shop_id = self.create_miner(owner_discord_id="102")["shop"]["id"]
        order_id = self.order(shop_id, ore_name="토파즈", qty=4, mode="buy")["detail"]["mine"]["orders"][0]["id"]
        self.owner_user.sent.clear()
        data = self.ok_json(self.post("/guild/api/mine/cancel", {"id": order_id, "pin": "1111"}))
        self.assertIn("바로 구매", data["message"])
        embed = self.owner_user.sent[0]["embed"]
        self.assertIn("바로 구매 신청이 취소", embed.title)
        fields = {field.name: field.value for field in embed.fields}
        self.assertEqual(fields["🛒 구매"], "토파즈 · 4개 구매 (경매장 시가)")

    # 광물 추가/수정 ---------------------------------------------------
    def test_owner_adds_renames_and_prices_ores(self):
        shop_id = self.create_miner()["shop"]["id"]
        data = self.owner_action(shop_id, "mine_ore_add", {"name": "사파이어", "price": "1개당 2,000골드"})
        self.assertIn("광물을 추가", data["message"])
        ore = data["detail"]["mine"]["ores"][-1]
        self.assertEqual((ore["name"], ore["price"], ore["active"]), ("사파이어", "1개당 2,000골드", True))
        duplicate = self.owner_action(shop_id, "mine_ore_add", {"name": "사파이어"}, expect=409)
        self.assertIn("이미 있습니다", duplicate["error"])
        updated = self.owner_action(shop_id, "mine_ore_update", {
            "ore_id": ore["id"], "name": "별사파이어", "price": "1개당 3,000골드",
        })["detail"]["mine"]["ores"][-1]
        self.assertEqual((updated["name"], updated["price"]), ("별사파이어", "1개당 3,000골드"))
        response = self.owner_action(shop_id, "mine_ore_update", {"ore_id": ore["id"], "name": "루비"}, expect=409)
        self.assertIn("이미 있습니다", response["error"])
        self.assertEqual(self.owner_action(shop_id, "mine_ore_update", {"ore_id": ore["id"]}, expect=400)["error"],
                         "바꿀 내용이 없습니다.")
        # 가격 없이 이름만 추가해도 된다(화면은 이름만 받는다) — price 는 빈 문자열.
        plain = self.owner_action(shop_id, "mine_ore_add", {"name": "흑요석"})["detail"]["mine"]["ores"][-1]
        self.assertEqual((plain["name"], plain["price"], plain["active"]), ("흑요석", "", True))

    def test_ore_actions_need_miner_type_owner_pin_and_right_shop(self):
        goods = self.create_shop(name="달빛 상점", shop_type="goods", pin="4321")["shop"]["id"]
        self.owner_action(goods, "mine_ore_add", {"name": "루비"}, pin="4321", expect=400)
        miner = self.create_miner()["shop"]["id"]
        other = self.create_miner(name="별빛 광산", pin="4321")["shop"]["id"]
        foreign = self.ore_id(other, "루비")
        self.owner_action(miner, "mine_ore_update", {"ore_id": foreign, "price": "1개당 1골드"}, expect=404)
        response = self.post("/guild/api/shop/action", {
            "shop_id": miner, "pin": "9999", "action": "mine_ore_add", "name": "루비",
        })
        self.assertEqual(response.status_code, 403)

    def test_mine_comment_keeps_line_breaks_up_to_500_chars(self):
        comment = "루비·크리스탈은 당일, 토파즈는 하루 걸려요.\n" + ("가" * 300)
        shop_id = self.create_miner(comment=comment)["shop"]["id"]
        self.assertEqual(self.state()["shops"][shop_id]["mine"]["comment"], comment)
        longer = comment + "\n첫째 줄: 3개 이상 의뢰 부탁해요."
        data = self.owner_action(shop_id, "mine_settings", {"mine_comment": longer})
        self.assertIn("첫째 줄", data["detail"]["mine"]["comment"])
        self.assertIn("\n", data["detail"]["mine"]["comment"])
        response = self.owner_action(shop_id, "mine_settings", {"mine_comment": "가" * 501}, expect=400)
        self.assertIn("500자", response["error"])
        self.create_miner(name="별빛 광산", comment="가" * 501, expect=400)

    # 취소 / 완료 ------------------------------------------------------
    def test_guest_cancel_with_pin(self):
        shop_id = self.create_miner(owner_discord_id="102")["shop"]["id"]
        order_id = self.order(shop_id, ore_name="루비", qty=4)["detail"]["mine"]["orders"][0]["id"]
        self.owner_user.sent.clear()
        self.assertEqual(self.post("/guild/api/mine/cancel", {"id": order_id, "pin": "9999"}).status_code, 403)
        data = self.ok_json(self.post("/guild/api/mine/cancel", {"id": order_id, "pin": "1111"}))
        self.assertIn("취소", data["message"])
        self.assertEqual(self.state()["mine_orders"][order_id]["status"], "canceled")
        self.assertEqual(self.state()["mine_orders"][order_id]["closed_by"], "guest")
        self.assertEqual(data["detail"]["mine"]["active_orders"], 0)
        titles = [item["embed"].title for item in self.owner_user.sent]
        self.assertTrue(any("채광 의뢰가 취소" in title for title in titles))
        self.assertEqual(self.post("/guild/api/mine/cancel", {"id": order_id, "pin": "1111"}).status_code, 409)
        self.assertEqual(self.post("/guild/api/mine/cancel", {"id": 99, "pin": "1111"}).status_code, 404)

    def test_owner_done_and_cancel(self):
        shop_id = self.create_miner()["shop"]["id"]
        order_id = self.order(shop_id, ore_name="크리스탈", qty=7)["detail"]["mine"]["orders"][0]["id"]
        data = self.owner_action(shop_id, "mine_order_done", {"order_id": order_id})
        self.assertIn("채광 완료", data["message"])
        row = data["detail"]["mine"]["orders"][0]
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["closed_by"], "owner")
        self.assertTrue(row["closed_at"])
        self.assertEqual(data["detail"]["mine"]["active_orders"], 0)
        self.assertEqual(self.owner_action(shop_id, "mine_order_done", {"order_id": order_id}, expect=409)["error"],
                         "이미 처리된 채광 의뢰입니다.")
        second = self.order(shop_id, ore_name="토파즈", qty=1)["detail"]["mine"]["orders"][0]["id"]
        canceled = self.owner_action(shop_id, "mine_order_cancel", {"order_id": second})
        self.assertEqual(canceled["detail"]["mine"]["orders"][0]["status"], "canceled")
        self.assertEqual(canceled["detail"]["mine"]["orders"][0]["closed_by"], "owner")

    def test_guest_sees_done_but_not_canceled_owner_sees_all(self):
        shop_id = self.create_miner()["shop"]["id"]
        done_id = self.order(shop_id, ore_name="루비", qty=2)["detail"]["mine"]["orders"][0]["id"]
        cancel_id = self.order(shop_id, ore_name="크리스탈", qty=3, user_name="하늘별")["detail"]["mine"]["orders"][0]["id"]
        self.owner_action(shop_id, "mine_order_done", {"order_id": done_id})
        self.owner_action(shop_id, "mine_order_cancel", {"order_id": cancel_id})
        guest = self.mine(shop_id)
        self.assertEqual([row["id"] for row in guest["orders"]], [done_id])
        self.assertEqual(guest["orders"][0]["status"], "done")
        self.assertEqual(guest["orders"][0]["closed_by"], "")
        owner = self.ok_json(self.post("/guild/api/shop/unlock", {"shop_id": shop_id, "pin": "1234"}))
        self.assertEqual(len(owner["detail"]["mine"]["orders"]), 2)

    def test_shop_delete_blocked_by_active_order(self):
        shop_id = self.create_miner()["shop"]["id"]
        order_id = self.order(shop_id, ore_name="루비")["detail"]["mine"]["orders"][0]["id"]
        response = self.owner_action(shop_id, "shop_delete", expect=409)
        self.assertIn("채광 의뢰", response["error"])
        self.owner_action(shop_id, "mine_order_cancel", {"order_id": order_id})
        self.owner_action(shop_id, "shop_delete")
        state = self.state()
        self.assertEqual(state["shops"], {})
        self.assertEqual(state["ores"], {})
        self.assertEqual(state["mine_orders"], {})

    # 영구 저장 -------------------------------------------------------
    def test_restore_keeps_ores_orders_and_settings(self):
        shop_id = self.create_miner(comment="광부 안내 원문")["shop"]["id"]
        active_id = self.order(shop_id, ore_name="루비", qty=3, memo="내일까지")["detail"]["mine"]["orders"][0]["id"]
        done_id = self.order(shop_id, ore_name="크리스탈", qty=9, user_name="하늘별")["detail"]["mine"]["orders"][0]["id"]
        self.owner_action(shop_id, "mine_order_done", {"order_id": done_id})
        self.owner_action(shop_id, "mine_ore_add", {"name": "사파이어", "price": "1개당 2,000골드"})
        self.owner_action(shop_id, "mine_ore_update", {"ore_id": self.ore_id(shop_id, "토파즈"), "active": False})
        self.owner_action(shop_id, "mine_settings", {"mine_comment": "새 안내\n둘째 줄"})
        expected = copy.deepcopy(self.state())
        actions = [event["action"] for event in forge_events(self.channel)]
        for name in ("shop_create", "mine_order_create", "mine_order_done", "mine_ore_add",
                     "mine_ore_update", "mine_shop_settings"):
            self.assertIn(name, actions)
        self.rebuild()
        restored = self.state()
        self.assertEqual(restored["shops"], expected["shops"])
        self.assertEqual(restored["ores"], expected["ores"])
        self.assertEqual(restored["mine_orders"], expected["mine_orders"])
        self.assertEqual(restored["next_ore_id"], expected["next_ore_id"])
        self.assertEqual(restored["next_order_id"], expected["next_order_id"])
        self.assertEqual(restored["shops"][shop_id]["mine"]["comment"], "새 안내\n둘째 줄")
        self.assertEqual(restored["mine_orders"][active_id]["status"], "active")
        self.assertEqual(restored["mine_orders"][done_id]["status"], "done")
        # 주인 PIN·의뢰자 PIN 이 복원 뒤에도 그대로 동작한다
        self.ok_json(self.post("/guild/api/shop/unlock", {"shop_id": shop_id, "pin": "1234"}))
        self.ok_json(self.post("/guild/api/mine/cancel", {"id": active_id, "pin": "1111"}))
        # 새 의뢰 번호는 이어진다
        next_id = expected["next_order_id"]
        self.assertEqual(self.order(shop_id, ore_name="사파이어", qty=1)["detail"]["mine"]["orders"][0]["id"], next_id)

    def test_restore_ignores_broken_mine_log(self):
        shop_id = self.create_miner()["shop"]["id"]
        broken = FakeEmbed(title="broken")
        broken.set_footer("FORGE_LOG:{not-json")
        self.channel.sent.append({"content": None, "embed": broken})
        self.rebuild()
        self.assertIn(shop_id, self.state()["shops"])

    # 🔔 DM 알림 -------------------------------------------------------
    def test_new_order_sends_owner_dm(self):
        shop_id = self.create_miner(owner_discord_id="102")["shop"]["id"]
        self.owner_user.sent.clear()
        self.order(shop_id, ore_name="토파즈", qty=12, user_name="하늘별", memo="희망 기한: 금요일")
        self.assertEqual(len(self.owner_user.sent), 1)
        embed = self.owner_user.sent[0]["embed"]
        self.assertIn("새 채광 의뢰", embed.title)
        fields = {field.name: field.value for field in embed.fields}
        self.assertEqual(fields["👤 의뢰자"], "하늘별")
        self.assertEqual(fields["⛏️ 광물·나무"], "토파즈 · 여명 12개")
        self.assertEqual(fields["📝 메모"], "희망 기한: 금요일")

    def test_dm_failure_never_blocks_order(self):
        shop_id = self.create_miner(owner_discord_id="102")["shop"]["id"]
        self.owner_user.fail = discord.Forbidden(SimpleNamespace(status=403, reason="x"), "DM 차단")
        data = self.order(shop_id, ore_name="루비")
        self.assertTrue(data["ok"])
        self.assertFalse(data["dm"]["ok"])
        self.assertEqual(data["dm"]["reason"], "forbidden")
        self.assertEqual(self.mine(shop_id)["active_orders"], 1)
        self.owner_user.fail = None

    def test_miner_without_owner_link_sends_no_dm(self):
        shop_id = self.create_miner()["shop"]["id"]
        self.assertIsNone(self.order(shop_id, ore_name="루비")["dm"])


class TestMinerUI(unittest.TestCase):
    """광부 상점 화면(만들기 폼 · 광물 목록 · 채광 의뢰 · 안내 박스 · 가이드)이 JS/HTML/CSS에 실려 나가는지."""

    def setUp(self):
        self.client = B.app.test_client()

    def js(self):
        return self.client.get("/static/guild.js").get_data(as_text=True)

    def test_js_has_miner_type_and_api(self):
        js = self.js()
        for marker in (
            "miner: '광물 · 나무 의뢰'", "⛏️ 광물 · 나무 의뢰 (광물·나무 채광·벌목 주문 받기)",
            # 유형 표시명/배지는 짧게 — 제작·은행도 이름만 남긴다.
            "craft: '대장장이'", "goods: '물품 판매'", "bank: '은행'",
            "⚒️ 대장장이 (시간 열어 예약 받기)", "🏦 은행 (대출 한도·이자 정산)",
            "/guild/api/mine/order", "/guild/api/mine/cancel",
            "function renderMinerBoard", "function renderMineOrderForm", "function renderMineOrderCard",
            "function renderMineOreCard", "function renderMineSettingsForm", "function openMineOrderCancelModal",
            "mine_settings", "mine_ore_add", "mine_ore_update", "mine_order_done", "mine_order_cancel",
            "루비", "크리스탈", "토파즈", "⛏️ 채광 의뢰 신청", "⛏️ 채광 완료", "받기 중단", "다시 받기",
            "대기 중", "채광 완료",
            # 수량은 '맡길 여명 개수'로 적는다 — 일반 광물 개수 표기(× N개)는 쓰지 않는다.
            "맡길 여명 (개)", "이 광물·나무에 사용할 여명 개수를 적어 주세요. (1~9999)",
            "여명 수량은 1~9999개로 적어 주세요.", "\' · 여명 \' + order.qty + \'개\'",
            # 같은 폼에서 경매장 시가 바로 구매도 받는다 — 방식 토글·수량 라벨·시가 안내.
            "🛒 바로 구매 (경매장 시가)", "⛏️ 여명 의뢰", "구매 수량 (개)", "구매자 닉네임",
            "가격은 경매장 시가 기준이에요", "mine-mode-toggle", "mine-mode-chip",
            "mineModeOf", "🛒 구매 · 시가", "🛒 구매 완료", "🛒 바로 구매 신청",
            "구매 수량은 1~9999개로 적어 주세요.",
            "mode: mode",
            # 광부는 어떤 광물을 캐 줄지만 체크한다 — 광물별 가격/조건 입력칸은 UI에서 뺐다.
            "받을 광물·나무만 체크", "return '💎'", "return '🪵'", "WOOD_NAME_WORDS", "이 광물·나무 받기", "mine-ore-pick", "mine-ore-rows",
        ):
            self.assertIn(marker, js)
        self.assertNotIn("order.ore_name || \'광물\') + \' × \'", js)
        # 가격/조건 입력칸·안내 문구는 더 이상 없다(백엔드 price 필드는 호환용으로만 남는다).
        self.assertNotIn("가격 / 조건", js)
        self.assertNotIn("가격/조건", js)
        self.assertNotIn("가격·조건은 광부가 정하면", js)
        self.assertNotIn("price: row.price.value", js)
        self.assertNotIn("price: addPrice.value", js)

    def test_miner_ore_checkbox_ui_has_no_price_inputs(self):
        js = self.js()
        block = js[js.index("var mineOreRows = DEFAULT_MINE_ORES.map"):]
        block = block[:block.index("var extraOres")]
        self.assertIn("type: 'checkbox'", block)
        self.assertIn("class: 'mine-ore-pick'", block)
        self.assertNotIn("textInput(", block)
        # 광물 추가 폼·수정 모달도 이름과 받기 상태만 다룬다.
        add_form = js[js.index("var addName = textInput('예: 사파이어, 원목'"):]
        add_form = add_form[:add_form.index("return el('div', { class: 'mine-owner-forms' }")]
        self.assertNotIn("textInput(", add_form.split("var addForm")[1])
        modal = js[js.index("function openMineOreModal"):]
        modal = modal[:modal.index("function openMineOrderCancelModal")]
        self.assertNotIn("priceInput", modal)
        self.assertNotIn("price:", modal)
        self.assertIn("activeInput.checked", modal)

    def test_js_keeps_default_ores_checked_and_allows_extras(self):
        js = self.js()
        self.assertIn("DEFAULT_MINE_ORES", js)
        self.assertIn("extraOres", js)
        self.assertIn("typeSelect.value === 'miner'", js)

    def test_page_guide_explains_miner(self):
        page = self.client.get("/guild").get_data(as_text=True)
        for text in (
            "⛏️ 광물 · 나무 의뢰 상점", "루비", "크리스탈", "토파즈", "나무", "광부 안내",
            "채광 의뢰", "채광 완료", "받기 중단", "맡길 여명",
            "광물이나 나무에 여명 몇 개를 맡길지",
            "🛒 바로 구매 (경매장 시가)", "구매 수량", "경매장 시가 기준", "🛒 구매 완료",
        ):
            self.assertIn(text, page)

    def test_css_styles_miner(self):
        css = self.client.get("/static/guild.css").get_data(as_text=True)
        for selector in (
            ".type-badge.miner", ".mine-summary", ".mine-ores", ".mine-ore", ".mine-ore-price",
            ".mine-order-form", ".mine-order", ".mine-order-top", ".mine-order-meta",
            ".notice-box.mine-notice", ".mine-create-block",
            ".mine-mode-toggle", ".mine-mode-chip", ".mine-mode-chip.is-on",
            ".mine-buy-notice", ".mine-order-mode", ".mine-order-mode.buy", ".mine-order-tags",
        ):
            self.assertIn(selector, css)

    def test_miner_comment_renders_as_notice_box(self):
        js = self.js()
        self.assertIn("noticeBox('💬 광부 안내', mine.comment, 'mine-notice')", js)


# ---------------------------------------------------------------- 11-b. 🚫 같은 상점 중복 예약 차단
class TestDuplicateReservationGuard(WebTestCase):
    """대장장이·광부는 같은 상점에서 같은 닉네임의 진행 중 건을 하나만, 물품 판매는 여러 건 허용."""

    def setUp(self):
        super().setUp()
        self.shop_id = self.create_shop()["shop"]["id"]
        self.open_slot(self.shop_id, start="10:00", end="18:00")
        self.slot_id = self.detail(self.shop_id)["slots"][0]["id"]

    # helpers -------------------------------------------------------------
    def book(self, start, *, user_name="겨울달", pin="1111", shop_id=None, slot_id=None, expect=200):
        return self.reserve(shop_id or self.shop_id, {
            "slot_id": slot_id or self.slot_id, "start": start, "hours": 1,
            "user_name": user_name, "cancel_pin": pin,
        }, expect=expect)

    def active(self, shop_id=None, slot_index=0):
        slots = self.detail(shop_id or self.shop_id)["slots"]
        return slots[slot_index]["reservations"]

    def create_miner(self, *, name="달빛 광산", pin="1234"):
        return self.ok_json(self.post("/guild/api/shop/create", {
            "name": name, "owner": "루나", "type": "miner", "pin": pin,
        }))["shop"]["id"]

    def mine(self, shop_id, *, ore_name="루비", user_name="겨울달", qty=3, pin="1111", expect=200):
        response = self.post("/guild/api/mine/order", {
            "shop_id": shop_id, "ore_name": ore_name, "qty": qty,
            "user_name": user_name, "cancel_pin": pin,
        })
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    # ⚒️ 제작 --
    def test_craft_blocks_second_active_reservation_for_same_name(self):
        self.book("10:00")
        data = self.book("12:00", expect=409)
        self.assertEqual(data["error"], "이미 예약이 진행 중입니다.")
        self.assertEqual([r["start"] for r in self.active()], ["10:00"])

    def test_craft_name_match_ignores_case_and_spaces(self):
        self.book("10:00", user_name="Luna")
        data = self.book("12:00", user_name=" luna ", expect=409)
        self.assertEqual(data["error"], "이미 예약이 진행 중입니다.")

    def test_craft_different_name_in_same_shop_is_allowed(self):
        self.book("10:00")
        self.book("12:00", user_name="하늘별", pin="2222")
        self.assertEqual([r["start"] for r in self.active()], ["10:00", "12:00"])

    def test_craft_allows_again_after_done(self):
        self.book("10:00")
        done = self.active()[0]
        self.owner_action(self.shop_id, "reservation_done", {"reservation_id": done["id"]})
        self.assertEqual(self.active(), [])
        self.book("12:00")
        self.assertEqual([r["start"] for r in self.active()], ["12:00"])
        # 진행 중 예약이 다시 생기면 또 막힌다
        self.book("14:00", expect=409)

    def test_craft_allows_again_after_guest_cancel_and_owner_cancel(self):
        self.book("10:00")
        first = self.active()[0]
        self.ok_json(self.post("/guild/api/cancel", {"id": first["id"], "pin": "1111"}))
        self.book("12:00")
        second = self.active()[0]
        self.owner_action(self.shop_id, "reservation_cancel", {"reservation_id": second["id"]})
        self.book("14:00")
        self.assertEqual([r["start"] for r in self.active()], ["14:00"])

    def test_craft_other_shop_allows_same_name(self):
        other = self.create_shop(name="루나네 대장간", owner="루나", pin="4321")["shop"]["id"]
        self.open_slot(other, pin="4321", start="10:00", end="12:00")
        other_slot = self.detail(other)["slots"][0]["id"]
        self.book("10:00")
        self.book("10:00", shop_id=other, slot_id=other_slot)
        self.assertEqual(len(self.active()), 1)
        self.assertEqual(len(self.active(other)), 1)

    # 🧪 물품 --
    def goods_shop(self):
        shop_id = self.create_shop(name="달빛 요리·물약 상점", owner="루나", shop_type="goods", pin="4321")["shop"]["id"]
        self.add_item(shop_id, stock=5, pin="4321")
        self.add_item(shop_id, name="별빛 쿠키", stock=3, pin="4321")
        items = {item["name"]: item["id"] for item in self.detail(shop_id)["items"]}
        return shop_id, items

    def goods_stock(self, shop_id):
        return {item["name"]: item["stock"] for item in self.detail(shop_id)["items"]}

    def goods_rows(self, shop_id):
        """진행 중 예약을 (품목, 수량, 닉네임) 으로 — 상세는 최신순이다."""
        rows = [r for r in self.detail(shop_id)["reservations"] if r["status"] == "active"]
        return [(r["item_name"], r["qty"], r["user_name"]) for r in rows]

    def test_goods_allows_same_name_to_reserve_two_different_items(self):
        """물품 판매 상점은 같은 닉네임이 물품 A·B를 연달아 예약할 수 있다."""
        shop_id, items = self.goods_shop()
        first = self.reserve(shop_id, {"item_id": items["달빛 회복 물약"], "qty": 2,
                                       "user_name": "겨울달", "cancel_pin": "1111"})
        self.assertIn("예약", first["message"])
        second = self.reserve(shop_id, {"item_id": items["별빛 쿠키"], "qty": 1,
                                        "user_name": "겨울달", "cancel_pin": "1111"})
        self.assertIn("예약", second["message"])
        self.assertEqual(
            self.goods_rows(shop_id),
            [("별빛 쿠키", 1, "겨울달"), ("달빛 회복 물약", 2, "겨울달")],
        )
        # 같은 닉네임이어도 두 건 모두 진행 중으로 남고 재고는 각각 차감된다
        self.assertEqual(self.goods_stock(shop_id), {"달빛 회복 물약": 3, "별빛 쿠키": 2})

    def test_goods_allows_same_name_to_add_more_of_same_item(self):
        """같은 물품을 같은 닉네임으로 나눠 예약해도 된다 — 한도·재고는 그대로 지킨다."""
        shop_id, items = self.goods_shop()
        self.reserve(shop_id, {"item_id": items["달빛 회복 물약"], "qty": 2,
                               "user_name": "겨울달", "cancel_pin": "1111"})
        self.reserve(shop_id, {"item_id": items["달빛 회복 물약"], "qty": 1,
                               "user_name": "겨울달", "cancel_pin": "2222"})
        self.assertEqual(
            self.goods_rows(shop_id),
            [("달빛 회복 물약", 1, "겨울달"), ("달빛 회복 물약", 2, "겨울달")],
        )
        self.assertEqual(self.goods_stock(shop_id)["달빛 회복 물약"], 2)
        # 남은 수량보다 많은 신청은 여전히 409 — 막힌 신청은 재고·예약을 건드리지 않는다
        self.reserve(shop_id, {"item_id": items["달빛 회복 물약"], "qty": 3,
                               "user_name": "겨울달", "cancel_pin": "1111"}, expect=409)
        self.assertEqual(self.goods_stock(shop_id)["달빛 회복 물약"], 2)
        self.assertEqual(len(self.goods_rows(shop_id)), 2)

    def test_goods_each_reservation_cancels_with_its_own_pin(self):
        """같은 닉네임의 여러 예약은 각자 정한 PIN 으로 한 건씩 취소된다."""
        shop_id, items = self.goods_shop()
        self.reserve(shop_id, {"item_id": items["달빛 회복 물약"], "qty": 2,
                               "user_name": "겨울달", "cancel_pin": "1111"})
        self.reserve(shop_id, {"item_id": items["별빛 쿠키"], "qty": 1,
                               "user_name": "겨울달", "cancel_pin": "2222"})
        cookie = [r for r in self.detail(shop_id)["reservations"] if r["item_name"] == "별빛 쿠키"][0]
        # 다른 예약의 PIN 으로는 취소되지 않는다
        self.assertEqual(self.post("/guild/api/cancel", {"id": cookie["id"], "pin": "1111"}).status_code, 403)
        self.ok_json(self.post("/guild/api/cancel", {"id": cookie["id"], "pin": "2222"}))
        self.assertEqual(self.goods_rows(shop_id), [("달빛 회복 물약", 2, "겨울달")])
        # 취소한 건의 수량만 돌아온다
        self.assertEqual(self.goods_stock(shop_id), {"달빛 회복 물약": 3, "별빛 쿠키": 3})

    def test_goods_allows_again_after_done_and_cancel(self):
        shop_id, items = self.goods_shop()
        self.reserve(shop_id, {"item_id": items["달빛 회복 물약"], "qty": 1,
                               "user_name": "겨울달", "cancel_pin": "1111"})
        first = self.detail(shop_id)["reservations"][0]
        self.owner_action(shop_id, "reservation_done", {"reservation_id": first["id"]}, pin="4321")
        self.reserve(shop_id, {"item_id": items["별빛 쿠키"], "qty": 1,
                               "user_name": "겨울달", "cancel_pin": "1111"})
        second = self.detail(shop_id)["reservations"][0]
        self.ok_json(self.post("/guild/api/cancel", {"id": second["id"], "pin": "1111"}))
        self.reserve(shop_id, {"item_id": items["달빛 회복 물약"], "qty": 1,
                               "user_name": "겨울달", "cancel_pin": "1111"})
        self.assertEqual(len(self.detail(shop_id)["reservations"]), 1)

    def test_goods_other_shop_allows_same_name(self):
        shop_id, items = self.goods_shop()
        other, other_items = self.goods_shop()
        self.reserve(shop_id, {"item_id": items["달빛 회복 물약"], "qty": 1,
                               "user_name": "겨울달", "cancel_pin": "1111"})
        self.reserve(other, {"item_id": other_items["달빛 회복 물약"], "qty": 1,
                             "user_name": "겨울달", "cancel_pin": "1111"})
        self.assertEqual(len(self.detail(shop_id)["reservations"]), 1)
        self.assertEqual(len(self.detail(other)["reservations"]), 1)

    # ⛏️ 광부 --
    def test_miner_blocks_second_active_order_for_same_name(self):
        shop_id = self.create_miner()
        self.mine(shop_id, ore_name="루비")
        data = self.mine(shop_id, ore_name="크리스탈", expect=409)
        self.assertEqual(data["error"], "이미 예약이 진행 중입니다.")
        self.assertEqual(self.detail(shop_id)["mine"]["active_orders"], 1)

    def test_miner_allows_again_after_done_and_guest_cancel(self):
        shop_id = self.create_miner()
        first = self.mine(shop_id, ore_name="루비")["detail"]["mine"]["orders"][0]["id"]
        self.owner_action(shop_id, "mine_order_done", {"order_id": first})
        second = self.mine(shop_id, ore_name="크리스탈")["detail"]["mine"]["orders"][0]["id"]
        self.mine(shop_id, ore_name="토파즈", expect=409)
        self.ok_json(self.post("/guild/api/mine/cancel", {"id": second, "pin": "1111"}))
        self.mine(shop_id, ore_name="토파즈")
        self.assertEqual(self.detail(shop_id)["mine"]["active_orders"], 1)

    def test_miner_other_shop_allows_same_name(self):
        shop_id = self.create_miner()
        other = self.create_miner(name="별빛 광산", pin="4321")
        self.mine(shop_id, ore_name="루비")
        self.mine(other, ore_name="루비")
        self.assertEqual(self.detail(shop_id)["mine"]["active_orders"], 1)
        self.assertEqual(self.detail(other)["mine"]["active_orders"], 1)


# ---------------------------------------------------------------- 12. 🩹 모달 세로 스크롤
class TestModalScrollCSS(unittest.TestCase):
    """모달이 화면보다 길어도(은행 상점 만들기 폼 등) 세로로 스크롤해 하단 버튼에 닿는지."""

    def setUp(self):
        self.css = B.app.test_client().get("/static/guild.css").get_data(as_text=True)

    def rule(self, selector):
        """CSS 파일에서 selector 의 첫 규칙 본문을 꺼낸다."""
        start = self.css.find(selector + " {")
        self.assertNotEqual(start, -1, selector + " 규칙이 없습니다")
        start = self.css.index("{", start) + 1
        return self.css[start:self.css.index("}", start)]

    def test_modal_overlay_scrolls_from_top(self):
        body = self.rule(".modal")
        self.assertIn("overflow-y: auto", body)
        self.assertIn("display: flex", body)
        self.assertIn("align-items: flex-start", body)
        self.assertNotIn("place-items: center", body)
        self.assertIn("-webkit-overflow-scrolling: touch", body)

    def test_modal_card_fits_viewport_and_scrolls(self):
        body = self.rule(".modal-card")
        self.assertIn("max-height: calc(100dvh - 40px)", body)
        self.assertIn("max-height: calc(100vh - 40px)", body)  # dvh 미지원 브라우저용 폴백
        self.assertIn("overflow-y: auto", body)
        self.assertIn("margin: auto", body)

    def test_guide_card_keeps_inner_scroll(self):
        # 가이드 모달은 .guide-body 만 스크롤하는 기존 레이아웃을 유지해야 한다.
        body = self.rule(".guide-card")
        self.assertIn("overflow: hidden", body)
        guide_body = self.rule(".guide-body")
        self.assertIn("overflow-y: auto", guide_body)


# ---------------------------------------------------------------- 11-b. 📢 상점 공지 · 🛒 장바구니 줄 정렬
class TestShopNoticeAndCartLayout(unittest.TestCase):
    """📢 상점별 공지의 자리·스타일과, 품목 이름 길이와 상관없이 `- 수량 +` 가 같은 위치에 서는지."""

    def setUp(self):
        client = B.app.test_client()
        self.css = client.get("/static/guild.css").get_data(as_text=True)
        self.js = client.get("/static/guild.js").get_data(as_text=True)
        with open(os.path.join(REPO, "templates", "guild.html"), encoding="utf-8") as handle:
            self.page = handle.read()
        with open(os.path.join(REPO, "GUILD_WEB.md"), encoding="utf-8") as handle:
            self.doc = handle.read()

    def rule(self, selector, extra=""):
        start = self.css.find(selector + " {" + extra)
        self.assertNotEqual(start, -1, selector + " 규칙이 없습니다")
        start = self.css.index("{", start) + 1
        return self.css[start:self.css.index("}", start)]

    # 📢 상점 공지 -----------------------------------------------------
    def test_notice_box_style_keeps_line_breaks(self):
        self.assertIn("white-space: pre-wrap", self.rule(".notice-text"))
        body = self.rule(".notice-box.shop-notice")
        self.assertIn("border-left", body)
        self.assertIn("var(--amber", body)

    def test_detail_renders_notice_above_boards_and_owner_editor(self):
        self.assertIn("var noticeNode = shopNoticeBox(shop.notice);", self.js)
        self.assertIn("if (noticeNode) wrap.appendChild(noticeNode);", self.js)
        # 손님용 공지 박스는 상세의 다른 보드보다 먼저 붙는다.
        self.assertLess(
            self.js.index("if (noticeNode) wrap.appendChild(noticeNode);"),
            self.js.index("if (owner && (shop.type === 'craft' || shop.type === 'goods')) wrap.appendChild(renderOwnerReservationBoard"),
        )
        # 고치는 칸은 주인 도구 카드 안에 붙어 예약 목록을 밀어내지 않는다.
        self.assertIn("card.appendChild(renderShopNoticeEditor(shop));", self.js)
        self.assertLess(
            self.js.index("function renderOwnerTools(shop, detail)"),
            self.js.index("card.appendChild(renderShopNoticeEditor(shop));"),
        )

    def test_shop_list_card_shows_notice_badge(self):
        self.assertIn("notice-badge", self.js)
        self.assertIn('text: \'📢 공지\'', self.js)

    def test_admin_mode_refreshes_detail_for_notice_button(self):
        # 관리진 모드를 열거나 잠글 때 상점 상세를 다시 그려 `📢 공지 수정` 버튼이 바로 붙고 내려간다.
        self.assertGreaterEqual(self.js.count("if (state.detail) renderShopDetail();"), 3)

    def test_owner_editor_and_admin_button_exist(self):
        self.assertIn("function renderShopNoticeEditor(shop)", self.js)
        self.assertIn("text: '공지 저장'", self.js)
        self.assertIn("text: '공지 지우기'", self.js)
        self.assertIn("text: '📢 공지 수정'", self.js)
        self.assertIn("'/guild/api/shops/'", self.js)

    def test_guide_and_docs_mention_shop_notice(self):
        self.assertIn("📢 상점 공지", self.page)
        self.assertIn("상점별 공지", self.doc)
        self.assertIn("set_shop_notice", self.doc)
        self.assertIn("/guild/api/shops/{shop_id}/notice", self.doc)

    # 🛒 장바구니 줄 정렬 ----------------------------------------------
    def test_cart_line_uses_grid_with_flexible_name(self):
        body = self.rule(".cart-line")
        self.assertIn("display: grid", body)
        self.assertIn("grid-template-columns: minmax(0, 1fr) auto auto", body)
        self.assertIn("align-items: center", body)
        self.assertNotIn("space-between", body)
        self.assertIn("min-width: 0", self.rule(".cart-name"))

    def test_cart_qty_column_is_right_aligned_and_fixed(self):
        body = self.rule(".cart-qty")
        self.assertIn("justify-content: flex-end", body)
        self.assertIn("flex-shrink: 0", body)
        self.assertIn("tabular-nums", self.rule(".cart-qty-num"))

    def test_mobile_cart_rows_keep_stepper_aligned(self):
        # 모바일: 품목 이름은 한 줄 전체, `- 수량 +` 와 ✕ 는 오른쪽 칸에 고정.
        self.assertIn(".cart-name { grid-column: 1 / -1; }", self.css)
        self.assertIn(".cart-qty { grid-column: 2; justify-content: flex-end; }", self.css)
        self.assertIn(".cart-line .cart-remove { grid-column: 3; }", self.css)
        self.assertIn(".cart-line { grid-template-columns: minmax(0, 1fr) auto auto; row-gap: 6px; }", self.css)


# ---------------------------------------------------------------- 12. 🔗 공유 미리보기(OG / Twitter 카드)
class TestSharePreview(unittest.TestCase):
    """디스코드·카카오톡·X 에 /guild 링크를 공유했을 때 뜨는 카드(OG·Twitter 메타 + 배너 이미지)."""

    DESCRIPTION = "대장장이 제작 예약 · 물품 거래 · 광물·나무 의뢰 · 길드 은행 · 휴가 · 통화 순위 · 대여 장부를 한눈에!"

    def setUp(self):
        self.client = B.app.test_client()
        self.page = self.client.get("/guild").get_data(as_text=True)

    def meta(self, key):
        """property=/name= 어느 쪽으로 선언해도 그 content 를 돌려준다."""
        match = re.search(
            r'<meta\s+(?:property|name)=["\']' + re.escape(key) + r'["\']\s+content=["\']([^"\']*)["\']',
            self.page,
        )
        self.assertIsNotNone(match, key + " 메타 태그가 없습니다")
        return match.group(1)

    def test_og_basics(self):
        self.assertEqual(self.meta("og:type"), "website")
        self.assertEqual(self.meta("og:site_name"), "月影 · 影月")
        self.assertEqual(self.meta("og:title"), "月影 · 影月 | 두 개의 길드, 하나의 밤")
        self.assertEqual(self.meta("og:description"), self.DESCRIPTION)
        self.assertEqual(self.meta("og:url"), "https://jemini-bot-2.onrender.com/guild")

    def test_og_image_is_absolute_and_sized(self):
        image = self.meta("og:image")
        self.assertEqual(image, "https://jemini-bot-2.onrender.com/static/og-guild.png")
        self.assertEqual(self.meta("og:image:width"), "1200")
        self.assertEqual(self.meta("og:image:height"), "630")

    def test_twitter_card(self):
        self.assertEqual(self.meta("twitter:card"), "summary_large_image")
        self.assertEqual(self.meta("twitter:title"), "月影 · 影月 | 두 개의 길드, 하나의 밤")
        self.assertEqual(self.meta("twitter:description"), self.DESCRIPTION)
        self.assertEqual(self.meta("twitter:image"), self.meta("og:image"))

    def test_theme_color_is_indigo(self):
        self.assertEqual(self.meta("theme-color"), "#6366f1")

    def test_banner_image_served_1200x630_under_1mb(self):
        response = self.client.get("/static/og-guild.png")
        self.assertEqual(response.status_code, 200)
        self.assertIn("image/png", response.headers.get("Content-Type", ""))
        data = response.get_data()
        response.close()
        self.assertLess(len(data), 1024 * 1024, "OG 이미지는 1MB 이하")
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", data[16:24])  # IHDR
        self.assertEqual((width, height), (1200, 630))

    def test_head_keeps_one_title_for_crawlers(self):
        self.assertEqual(self.page.count("<title>"), 1)
        self.assertIn("<title>月影 · 影月 | 두 개의 길드, 하나의 밤</title>", self.page)


# ---------------------------------------------------------------- 13. 🧱 상점 카드 입장하기 버튼 하단 정렬
class TestShopCardBottomAlign(WebTestCase):
    """요약 줄 수(은행 2줄·물약 1줄 등)와 무관하게 같은 행 카드의 입장하기 버튼이 바닥선에 나란히 온다."""

    def rule(self, selector):
        css = self.client.get("/static/guild.css").get_data(as_text=True)
        start = css.find(selector + " {")
        self.assertNotEqual(start, -1, selector + " 규칙이 없습니다")
        start = css.index("{", start) + 1
        return css[start:css.index("}", start)]

    def test_shop_card_is_full_height_flex_column(self):
        card = self.rule(".shop-card")
        self.assertIn("display: flex", card)
        self.assertIn("flex-direction: column", card)
        self.assertIn("height: 100%", card)

    def test_enter_button_is_pushed_to_card_bottom(self):
        button = self.rule(".shop-card > .btn")
        self.assertIn("margin-top: auto", button)

    def test_enter_button_is_last_child_of_card(self):
        js = self.client.get("/static/guild.js").get_data(as_text=True)
        start = js.index("el('div', { class: 'shop-card'")
        card_call = js[start:js.index("function openShop", start)]
        # 카드 안에서 버튼이 마지막 자식이어야 margin-top: auto 가 바닥선을 잡는다.
        self.assertIn("text: '입장하기'", card_call)
        self.assertEqual(card_call.count("el('button'"), 1)
        self.assertGreater(card_call.index("el('button'"), card_call.index("shop-meta"))


# ---------------------------------------------------------------- 14. 💳 상점 요약 줄 줄바꿈 방지
class TestShopMetaNoAwkwardWrap(WebTestCase):
    """`한도 33,980,000원 · 대출 중 … · 남은` / `20,680,000원` 처럼 항목 중간에서 줄이 바뀌지 않는다."""

    def js(self):
        response = self.client.get("/static/guild.js")
        source = response.get_data(as_text=True)
        response.close()
        return source

    def rule(self, selector):
        response = self.client.get("/static/guild.css")
        css = response.get_data(as_text=True)
        response.close()
        start = css.find(selector + " {")
        self.assertNotEqual(start, -1, selector + " 규칙이 없습니다")
        start = css.index("{", start) + 1
        return css[start:css.index("}", start)]

    def test_meta_chunk_never_wraps(self):
        self.assertIn("white-space: nowrap", self.rule(".meta-chunk"))

    def test_bank_summary_says_remaining_balance(self):
        js = self.js()
        self.assertIn("'남은 잔액 ' + wonText(bank.remaining)", js)
        # 예전 문구(`남은` + 금액)가 남아 있으면 다시 그 자리에서 줄이 바뀔 수 있다.
        self.assertNotIn("' · 남은 ' + wonText", js)

    def test_shop_card_meta_is_built_from_chunks(self):
        js = self.js()
        self.assertIn("el('p', { class: 'shop-meta' }, metaChunks(shopMetaItems(shop)))", js)
        self.assertNotIn("text: meta + ' · ' + countText", js)

    def test_bank_owner_hint_is_built_from_chunks(self):
        js = self.js()
        start = js.index("class: 'hint bank-now'")
        hint = js[start:js.index("))", start)]
        self.assertIn("metaChunks", hint)

    def test_bank_loan_money_pairs_stay_together(self):
        """상세 화면 대출 카드의 '원금 8,300,000원' 도 라벨과 금액이 붙어 있다."""
        start = self.js().index("function renderLoanCard")
        card = self.js()[start:self.js().index("function renderLoanForm", start)]
        self.assertIn("bankMoneyPair('원금'", card)
        self.assertNotIn("el('span', { class: 'bank-money-label', text: '상환액' }),", card)
        self.assertIn("white-space: nowrap", self.rule(".bank-money-pair"))


# ---------------------------------------------------------------- 17. 💬 공개 건의함
class TestSuggestionBoard(WebTestCase):
    """모두가 보고 상태·답변을 확인하는 익명 건의함."""

    def create_suggestion(self, content="예약 화면에서 시간 칸이 너무 작아요", pin=None, expect=200, **extra):
        body = {"content": content, **extra}
        if pin is not None:
            body["cancel_pin"] = pin
        response = self.post("/guild/api/suggestion", body)
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True))
        return response.get_json()

    def suggestions(self):
        return self.ok_json(self.client.get("/guild/api/suggestions"))

    def test_anyone_can_post_anonymously(self):
        data = self.create_suggestion()
        self.assertTrue(data["ok"])
        rows = data["suggestions"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["author"], "익명")
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[0]["status_label"], "접수됨")
        self.assertEqual(rows[0]["reply"], "")
        self.assertFalse(rows[0]["deletable"])
        # 누구나 보는 목록·스냅샷에도 그대로 실린다
        public = self.suggestions()
        self.assertEqual(public["count"], 1)
        self.assertEqual(public["summary"], {"total": 1, "open": 1, "reviewing": 0, "done": 0, "hold": 0})
        snapshot = self.ok_json(self.client.get("/guild/api/snapshot"))
        self.assertEqual(len(snapshot["suggestions"]), 1)
        self.assertEqual(snapshot["suggestion_summary"]["open"], 1)

    def test_nickname_is_ignored_and_never_shown(self):
        self.create_suggestion(author="달빛", nickname="달빛")
        rows = self.suggestions()["suggestions"]
        self.assertEqual(rows[0]["author"], "익명")
        self.assertNotIn("달빛", json.dumps(rows, ensure_ascii=False))
        events = forge_events(self.channel)
        create = [event for event in events if event.get("action") == "suggestion_create"][0]
        self.assertEqual(create["author"], "익명")

    def test_content_is_required_and_limited(self):
        self.create_suggestion(content="   \n  ", expect=400)
        self.create_suggestion(content="가" * 501, expect=400)
        self.create_suggestion(content="가" * 500)
        self.assertEqual(len(self.suggestions()["suggestions"]), 1)

    def test_line_breaks_are_kept(self):
        self.create_suggestion(content="줄 하나\n\n줄 셋   끝")
        # _clean_notice 는 줄바꿈은 남기고 줄 안의 연속 공백만 하나로 정리한다.
        self.assertEqual(self.suggestions()["suggestions"][0]["content"], "줄 하나\n\n줄 셋 끝")

    def test_newest_first(self):
        for index in range(3):
            self.create_suggestion(content="건의 %d" % index)
        rows = self.suggestions()["suggestions"]
        self.assertEqual([row["id"] for row in rows], [3, 2, 1])

    def test_pin_is_hashed_and_never_returned(self):
        data = self.create_suggestion(pin="4821")
        body = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("4821", body)
        self.assertNotIn("pin_hash", body)
        self.assertTrue(data["suggestions"][0]["deletable"])
        stored = self.state()["suggestions"][1]
        self.assertNotEqual(stored["pin_hash"], "4821")
        self.assertTrue(GW.verify_pin("4821", stored["pin_hash"]))
        self.assertNotIn("4821", json.dumps(self.suggestions(), ensure_ascii=False))

    def test_pin_is_optional_but_must_be_four_digits(self):
        self.create_suggestion(pin="12", expect=400)
        self.create_suggestion(pin="abcd", expect=400)
        self.create_suggestion(pin="1234")
        self.assertTrue(self.suggestions()["suggestions"][0]["deletable"])

    def test_guest_deletes_own_suggestion_with_pin(self):
        self.create_suggestion(content="지울 건의", pin="4821")
        self.create_suggestion(content="남길 건의", pin="1111")
        data = self.ok_json(self.post("/guild/api/suggestion/delete", {"id": 1, "pin": "4821"}))
        self.assertEqual([row["id"] for row in data["suggestions"]], [2])
        self.assertEqual(self.suggestions()["count"], 1)
        events = forge_events(self.channel)
        self.assertEqual(events[-1]["action"], "suggestion_delete")
        self.assertEqual(events[-1]["deleted_by"], "guest")
        # 남의 건의는 지울 수 없다
        self.assertEqual(self.post("/guild/api/suggestion/delete", {"id": 2, "pin": "4821"}).status_code, 403)

    def test_guest_delete_without_pin_points_to_admin(self):
        self.create_suggestion()
        response = self.post("/guild/api/suggestion/delete", {"id": 1, "pin": "1234"})
        self.assertEqual(response.status_code, 403)
        self.assertIn("관리진", response.get_json()["error"])

    def test_wrong_pin_is_rate_limited(self):
        self.create_suggestion(pin="4821")
        for _ in range(8):
            self.assertEqual(
                self.post("/guild/api/suggestion/delete", {"id": 1, "pin": "0000"}).status_code, 403
            )
        self.assertEqual(
            self.post("/guild/api/suggestion/delete", {"id": 1, "pin": "0000"}).status_code, 429
        )
        self.assertEqual(self.suggestions()["count"], 1)

    def test_unknown_suggestion_delete(self):
        self.assertEqual(self.post("/guild/api/suggestion/delete", {"id": 99, "pin": "1234"}).status_code, 404)

    def test_admin_changes_status_and_writes_reply(self):
        self.create_suggestion(content="날짜 탭이 잘 안 보여요")
        data = self.ok_json(self.admin_post("suggestion_update", id=1, status="reviewing", reply="확인 중입니다.\n\n곧 고칠게요!"))
        row = data["suggestions"][0]
        self.assertEqual(row["status"], "reviewing")
        self.assertEqual(row["status_label"], "확인 중")
        self.assertEqual(row["reply"], "확인 중입니다.\n\n곧 고칠게요!")
        self.assertTrue(row["reply_at"])
        self.assertEqual(data["summary"]["reviewing"], 1)
        self.assertEqual(forge_events(self.channel)[-1]["action"], "suggestion_update")
        # 모두가 보는 목록에서도 그대로다
        self.assertEqual(self.suggestions()["suggestions"][0]["reply"].startswith("확인 중입니다."), True)

    def test_every_status_label(self):
        self.create_suggestion()
        for status, label in (("done", "반영 완료"), ("hold", "보류"), ("open", "접수됨"), ("reviewing", "확인 중")):
            data = self.ok_json(self.admin_post("suggestion_update", id=1, status=status))
            self.assertEqual(data["suggestions"][0]["status_label"], label)

    def test_admin_only_updates(self):
        self.create_suggestion()
        self.assertEqual(self.admin_post("suggestion_update", pin="0000", id=1, status="done").status_code, 403)
        self.assertEqual(self.post("/guild/api/admin", {"action": "suggestion_delete", "id": 1}).status_code, 403)
        self.assertEqual(self.suggestions()["count"], 1)

    def test_admin_update_validation(self):
        self.create_suggestion()
        response = self.admin_post("suggestion_update", id=1, status="glory")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.admin_post("suggestion_update", id=1, reply="가" * 501).status_code, 400)
        self.assertEqual(self.admin_post("suggestion_update", id=1).status_code, 400)
        self.assertEqual(self.admin_post("suggestion_update", id=99, status="done").status_code, 404)

    def test_admin_reply_can_be_cleared(self):
        self.create_suggestion()
        self.ok_json(self.admin_post("suggestion_update", id=1, reply="처리했습니다"))
        data = self.ok_json(self.admin_post("suggestion_update", id=1, reply=""))
        self.assertEqual(data["suggestions"][0]["reply"], "")
        self.assertEqual(data["suggestions"][0]["reply_at"], "")

    def test_admin_deletes_suggestion(self):
        self.create_suggestion(content="광고 같아요")
        self.create_suggestion(content="좋아요")
        data = self.ok_json(self.admin_post("suggestion_delete", id=1))
        self.assertEqual([row["id"] for row in data["suggestions"]], [2])
        self.assertEqual(forge_events(self.channel)[-1]["deleted_by"], "관리진")

    def test_csrf_required(self):
        self.assertEqual(self.post("/guild/api/suggestion", {"content": "건의"}, with_csrf=False).status_code, 403)
        self.assertEqual(self.suggestions()["count"], 0)

    def test_full_board_is_refused(self):
        with patch.object(GW, "MAX_SUGGESTIONS", 1):
            self.create_suggestion(content="첫 건의")
            self.create_suggestion(content="두 번째 건의", expect=409)

    def test_suggestions_restore_after_reset(self):
        self.create_suggestion(content="첫 건의", pin="4821")
        self.create_suggestion(content="둘째 건의")
        self.ok_json(self.admin_post("suggestion_update", id=2, status="done", reply="반영했어요"))
        self.ok_json(self.post("/guild/api/suggestion/delete", {"id": 1, "pin": "4821"}))
        before = self.suggestions()

        GW.FORGE_STATE.clear()
        GW.rebuild_forge_state(42, forge_events(self.channel))

        after = self.suggestions()
        self.assertEqual(after["suggestions"], before["suggestions"])
        self.assertEqual(after["suggestions"][0]["status_label"], "반영 완료")
        self.assertEqual(after["suggestions"][0]["reply"], "반영했어요")
        # 복원 뒤에도 새 건의 번호가 이어지고, 지운 건의는 되살아나지 않는다
        data = self.create_suggestion(content="셋째 건의")
        self.assertEqual([row["id"] for row in data["suggestions"]], [3, 2])

    def test_restore_ignores_unknown_status(self):
        GW.FORGE_STATE.clear()
        GW.rebuild_forge_state(42, [
            {"v": 2, "action": "suggestion_create", "id": 1, "content": "건의", "pin_hash": "", "created_at": "2026-12-08 01:00"},
            {"v": 2, "action": "suggestion_update", "id": 1, "status": "nonsense", "updated_at": "2026-12-08 01:10"},
        ])
        self.assertEqual(self.suggestions()["suggestions"][0]["status"], "open")


class TestSuggestionUI(WebTestCase):
    """상단 탭·작성 카드·카드 모양(익명 표기, 상태 배지, 답변 박스, 관리진 응대)."""

    def page(self):
        return self.client.get("/guild").get_data(as_text=True)

    def js(self):
        return self.client.get("/static/guild.js").get_data(as_text=True)

    def css(self):
        return self.client.get("/static/guild.css").get_data(as_text=True)

    def test_tab_sits_between_ledger_and_admin(self):
        page = self.page()
        self.assertIn('data-tab="suggestions"', page)
        self.assertIn("💬 건의함", page)
        ledger = page.index('data-tab="ledger"')
        suggestions = page.index('data-tab="suggestions"')
        admin = page.index('data-tab="admin"')
        self.assertLess(ledger, suggestions)
        self.assertLess(suggestions, admin)

    def test_write_card_has_no_nickname_field(self):
        page = self.page()
        form = page[page.index('id="suggestion-form"'):page.index('id="suggestion-count"')]
        self.assertIn('id="suggestion-content"', form)
        self.assertIn('maxlength="500"', form)
        self.assertIn('id="suggestion-pin"', form)
        self.assertIn("건의 남기기", form)
        self.assertIn("익명", form)
        self.assertNotIn("닉네임 (", form)
        self.assertNotIn("author", form)
        self.assertNotIn("suggestion-author", page)
        # 닉네임 입력칸은 아예 없다 — 건의 내용·삭제용 PIN 입력만 남긴다.
        self.assertEqual(form.count("<input"), 1)
        self.assertEqual(form.count("<textarea"), 1)

    def test_js_posts_anonymously_and_renders_status(self):
        js = self.js()
        self.assertIn("'/guild/api/suggestion'", js)
        self.assertIn("'/guild/api/suggestion/delete'", js)
        self.assertIn("'/guild/api/suggestions'", js)
        self.assertIn("action: 'suggestion_update'", js)
        self.assertIn("action: 'suggestion_delete'", js)
        self.assertIn("text: '익명 · '", js)
        for label in ("접수됨", "확인 중", "반영 완료", "보류"):
            self.assertIn(label, js)
        # 닉네임 입력은 보내지 않는다
        self.assertNotIn("author:", js)

    def test_css_keeps_line_breaks_and_styles_admin_tools(self):
        css = self.css()
        for selector in (".suggestion-card", ".suggestion-status", ".suggestion-reply", ".suggestion-admin"):
            self.assertIn(selector, css)
        body = css[css.index(".suggestion-body {"):]
        self.assertIn("white-space: pre-wrap", body[:400])


if __name__ == "__main__":
    unittest.main()
