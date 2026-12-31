# -*- coding: utf-8 -*-
"""쨈미나이봇 → 모모봇 이전 검증: 장부·길드 사이트(/guild)·디스코드 채널 백업.

  1. 쨈미나이봇 DB 채널(LEDGER_LOG·FORGE_LOG·경고·휴가 임베드)을 모모봇이 가져오면 장부·상점이 그대로 보인다.
  2. 모모봇에 붙인 /guild 사이트가 모모봇의 장부·휴가·경고를 보여 주고, 사이트 변경은 SQLite 에 저장된다.
  3. 디스코드 백업을 켜면 새 기록이 채널에 같은 형식으로 올라가고, DB 가 지워져도 채널에서 되살아난다.
"""
import asyncio
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")
os.environ["GUILD_ADMIN_PIN"] = "7788"
os.environ["WEB_SESSION_SECRET"] = "test-session-secret-0123456789abcdefghijklmn"

import discord  # noqa: E402
from flask import Flask  # noqa: E402

import momo_app as B  # noqa: E402
import storage  # noqa: E402
import guild_web as GW  # noqa: E402
from tests._db import use_fresh_db, events  # noqa: E402

SITE = sys.modules["features.guild_site"]
BACKUP = sys.modules["features.discord_backup"]

GID = 42
CHANNEL_ID = 1569705414839242884
BOT_USER_ID = 999
OLD_TIME = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


_real_sleep = asyncio.sleep


async def _no_wait(seconds):
    await _real_sleep(min(seconds, 0.01))


# ---------------------------------------------------------------- 대역 객체
class FakeEmbed:
    def __init__(self, title="", footer=""):
        self.title = title
        self.footer = SimpleNamespace(text=footer)


class FakeAttachment:
    def __init__(self, raw: bytes):
        self.raw = raw

    async def read(self):
        return self.raw


class FakeMessage:
    def __init__(self, mid, footer, *, title="📒 [대여 장부 DB 로그] ADD", created_at=OLD_TIME,
                 author_id=BOT_USER_ID, attachments=()):
        self.id = mid
        self.author = SimpleNamespace(id=author_id)
        self.embeds = [FakeEmbed(title, footer)]
        self.created_at = created_at
        self.attachments = list(attachments)
        self.deleted = False

    async def delete(self):
        self.deleted = True


class FakeChannel:
    def __init__(self, guild=None):
        self.id = CHANNEL_ID
        self.guild = guild
        self.messages = []

    def add(self, footer, **kwargs):
        message = FakeMessage(len(self.messages) + 1, footer, **kwargs)
        self.messages.append(message)
        return message

    async def send(self, content=None, embed=None, file=None, **kwargs):
        attachments = []
        if file is not None:
            attachments.append(FakeAttachment(file.fp.read()))
        message = FakeMessage(
            len(self.messages) + 1, embed.footer.text, title=embed.title,
            created_at=datetime.now(timezone.utc), attachments=attachments,
        )
        self.messages.append(message)
        return message

    async def fetch_message(self, mid):
        for message in self.messages:
            if message.id == mid:
                return message
        raise LookupError(mid)

    def history(self, limit=None, oldest_first=True):
        async def gen():
            for message in [m for m in self.messages if not m.deleted]:
                yield message
        return gen()


class FakeMember:
    def __init__(self, uid, name):
        self.id = uid
        self.display_name = name
        self.name = name
        self.bot = False
        self.roles = []
        self.voice = None


class FakeGuild:
    def __init__(self, channel):
        self.id = GID
        self.name = "테스트 길드"
        self.members = [FakeMember(100, "달빛"), FakeMember(101, "루나")]
        self.roles = []
        self.voice_channels = []
        self._channel = channel
        channel.guild = self

    def get_channel(self, cid):
        return self._channel if int(cid) == CHANNEL_ID else None

    def get_member(self, uid):
        return next((m for m in self.members if m.id == uid), None)


class FakeBot:
    def __init__(self, guild):
        self._guild = guild
        self.guilds = [guild]
        self.user = SimpleNamespace(id=BOT_USER_ID)
        self.loop = None

    def get_guild(self, gid):
        return self._guild if int(gid) == GID else None

    def get_channel(self, cid):
        return self._guild.get_channel(cid)

    async def fetch_channel(self, cid):
        return self._guild.get_channel(cid)

    def is_ready(self):
        return True

    def get_user(self, uid):
        return None

    async def fetch_user(self, uid):
        return None

    def dispatch(self, *args, **kwargs):
        return None


def jemini_channel_messages(channel):
    """쨈미나이봇이 DB 채널에 남겨 둔 것과 같은 모양의 기록들."""
    ledger_add = {"action": "add", "id": 1, "lender_id": "100", "lender_name": "달빛", "borrower_id": "101",
                  "borrower_name": "루나", "item": "전설 곡괭이", "memo": "주말까지", "date": "2026-12-01 10:00",
                  "author_id": "100"}
    ledger_add2 = dict(ledger_add, id=2, item="강화석 10개")
    channel.add("LEDGER_LOG:" + json.dumps(ledger_add, ensure_ascii=False))
    channel.add("LEDGER_LOG:" + json.dumps(ledger_add2, ensure_ascii=False))
    channel.add("LEDGER_LOG:" + json.dumps({"action": "done", "id": 1, "date": "2026-12-02 11:00"}))
    channel.add("WARN_DATA:" + json.dumps({"user_id": 101, "action": "add", "reason": "지각", "moderator": "달빛",
                                           "date": "2026-12-01"}, ensure_ascii=False), title="⚠️ 경고")
    channel.add("VOICE_EXEMPT:" + json.dumps({"user_id": 101, "action": "add", "start": "2026-12-01",
                                              "until": "2099-12-31", "reason": "여행"}, ensure_ascii=False))
    shop = {"v": 2, "action": "shop_create", "id": 1, "name": "쨈스대장간", "owner": "달빛", "type": "craft",
            "pin_hash": "x", "date": "2026-12-01 10:00"}
    channel.add("FORGE_LOG:" + json.dumps(shop, ensure_ascii=False), title="🏪 [길드 상점 DB 로그] SHOP_CREATE")
    # 다른 사람이 쓴 메시지는 가져오지 않는다
    channel.add("LEDGER_LOG:" + json.dumps(dict(ledger_add, id=99)), author_id=12345)


class LinkTestCase(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        storage.clear_listeners()
        self.addCleanup(storage.clear_listeners)
        GW.FORGE_STATE.clear()
        GW._PIN_ATTEMPTS.clear()
        self.channel = FakeChannel()
        self.guild = FakeGuild(self.channel)
        self.bot = FakeBot(self.guild)
        for target, name, value in (
            (B, "bot", self.bot),
            (SITE, "GUILD_WEB_ENABLED", True),
            (SITE, "GUILD_ID", GID),
            (BACKUP, "DISCORD_BACKUP_CHANNEL_ID", CHANNEL_ID),
        ):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        BACKUP._BACKUP.update({"loop": None, "queue": None, "pending": [], "dirty": set(), "guild_id": 0,
                               "channel": None, "events_ready": None, "settings_ready": None,
                               "last_snapshot_id": 0, "ready": False, "tasks": []})
        for cache in (B.LEDGER_RECORDS, B.LEDGER_NEXT_ID, B.WARN_CACHE, B.VOICE_EXEMPTIONS, B.VOICE_DAILY_CACHE):
            cache.pop(GID, None)

    def restore(self):
        asyncio.run(B.migrate_legacy_database_channel(self.guild))
        asyncio.run(B.fetch_database_from_channel(self.guild))

    def make_site(self):
        app = Flask("momo-site-test", template_folder=os.path.join(REPO, "templates"),
                    static_folder=os.path.join(REPO, "static"))
        web = GW.init_guild_web(app, self.bot, SITE.GuildSiteGlobals(),
                                runner=lambda coro: asyncio.run(coro), testing=True)
        self.assertIsNotNone(web)
        client = app.test_client()

        def post(path, body):
            csrf = client.get("/guild/api/session").get_json()["csrf"]
            return client.post(path, json=body, headers={"X-CSRF-Token": csrf})
        return client, post


class TestJeminiDataImport(LinkTestCase):
    def test_ledger_and_shop_come_back(self):
        jemini_channel_messages(self.channel)
        self.restore()
        ledger = B.LEDGER_RECORDS[GID]
        self.assertEqual(sorted(ledger), [1, 2])  # 다른 사람이 쓴 #99 는 빠짐
        self.assertEqual(ledger[1]["status"], "done")
        self.assertEqual(ledger[2]["item"], "강화석 10개")
        self.assertEqual(B.LEDGER_NEXT_ID[GID], 3)
        self.assertEqual(len(B.WARN_CACHE[GID]["101"]), 1)
        self.assertIn("101", B.VOICE_EXEMPTIONS[GID])
        self.assertEqual(GW.get_state(GID)["shops"][1]["name"], "쨈스대장간")

    def test_import_runs_only_once(self):
        jemini_channel_messages(self.channel)
        self.restore()
        self.restore()
        self.assertEqual(len(events(GID, "LEDGER_LOG")), 3)


class TestGuildSiteOnMomo(LinkTestCase):
    def test_site_shows_momo_ledger_and_saves_to_sqlite(self):
        jemini_channel_messages(self.channel)
        self.restore()
        client, post = self.make_site()

        snap = client.get("/guild/api/snapshot").get_json()
        self.assertEqual(snap["ledger_summary"], {"total": 2, "active": 1, "done": 1})
        self.assertEqual(snap["warnings"]["count"], 1)
        self.assertEqual([v["name"] for v in snap["vacations"]], ["루나"])

        response = post("/guild/api/shop/create", {"name": "새 상점", "owner": "루나", "type": "goods", "pin": "4321"})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual([e["action"] for e in events(GID, "FORGE_LOG")], ["shop_create", "shop_create"])

        # 재시작 흉내: 사이트 상태를 지우고 DB 에서 다시 만든다
        GW.FORGE_STATE.clear()
        asyncio.run(B.fetch_database_from_channel(self.guild))
        names = sorted(shop["name"] for shop in GW.get_state(GID)["shops"].values())
        self.assertEqual(names, ["새 상점", "쨈스대장간"])

    def test_site_ledger_done_uses_momo_ledger(self):
        jemini_channel_messages(self.channel)
        self.restore()
        _, post = self.make_site()
        response = post("/guild/api/admin", {"action": "ledger_done", "pin": "7788", "id": 2})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(B.LEDGER_RECORDS[GID][2]["status"], "done")
        self.assertEqual(events(GID, "LEDGER_LOG")[-1]["action"], "done")

    def test_site_off_does_nothing(self):
        with patch.object(SITE, "GUILD_WEB_ENABLED", False):
            jemini_channel_messages(self.channel)
            self.restore()
            self.assertEqual(GW.get_state(GID)["shops"], {})


class TestDiscordBackup(LinkTestCase):
    def run_backup(self, body):
        """백업 작업을 켜고 body 를 실행한 뒤, 큐가 빌 때까지 기다린다."""
        async def main():
            storage.add_event_listener(BACKUP._on_event_saved)
            storage.add_setting_listener(BACKUP._on_setting_saved)
            with patch.object(BACKUP, "BACKUP_SETTINGS_DEBOUNCE_SEC", 0.01):
                BACKUP.start_discord_backup()
                await body()
                for _ in range(200):
                    await asyncio.sleep(0.01)
                    if BACKUP._BACKUP["queue"].empty() and not BACKUP._BACKUP["dirty"]:
                        break
                await asyncio.sleep(0.05)
                for task in BACKUP._BACKUP["tasks"]:
                    task.cancel()
        asyncio.run(main())

    def test_new_records_go_to_channel_and_survive_db_loss(self):
        jemini_channel_messages(self.channel)

        async def body():
            await B.migrate_legacy_database_channel(self.guild)
            await B.fetch_database_from_channel(self.guild)
            await B.log_ledger_action(self.guild, "add", {
                "id": 3, "lender_id": "100", "lender_name": "달빛", "borrower_id": "101",
                "borrower_name": "루나", "item": "새 장비", "memo": "", "date": "2026-12-14 10:00", "author_id": "100"})
            B.set_guild_setting(GID, "welcome_channel_id", 555)
        self.run_backup(body)

        footers = [m.embeds[0].footer.text for m in self.channel.messages]
        self.assertTrue(any(f.startswith("LEDGER_LOG:") and '"id":3' in f for f in footers))
        self.assertTrue(any(f.startswith(BACKUP.BACKUP_SETTINGS_PREFIX + ":") for f in footers))

        # 같은 프로세스에서 다시 가져와도(마이그레이션 표시만 지운 경우) 중복이 생기지 않는다
        with storage._connection() as conn:
            conn.execute("DELETE FROM legacy_migrations")
        asyncio.run(B.migrate_legacy_database_channel(self.guild))
        self.assertEqual(len(events(GID, "LEDGER_LOG")), 4)

        # Render 재시작 흉내: DB 파일이 통째로 사라지고, 나중에 켜진 프로세스가 채널을 읽는다
        use_fresh_db(B)
        B.LEDGER_RECORDS.pop(GID, None)
        with patch.object(BACKUP, "BACKUP_PROCESS_STARTED_AT", datetime.now(timezone.utc) + timedelta(hours=1)):
            self.restore()
        self.assertEqual(sorted(B.LEDGER_RECORDS[GID]), [1, 2, 3])
        self.assertEqual(B.get_guild_setting(GID, "welcome_channel_id"), 555)
        self.assertEqual(B.WELCOME_CHANNELS.get(GID), 555)

    def test_only_backup_guild_is_mirrored(self):
        async def body():
            await B.migrate_legacy_database_channel(self.guild)
            storage.append_event(GID + 1, "WARN_DATA", {"user_id": 1, "action": "add", "reason": "x",
                                                        "moderator": "y", "date": "d"})
        self.run_backup(body)
        self.assertFalse(any("WARN_DATA" in m.embeds[0].footer.text for m in self.channel.messages))

    def test_blocked_records_are_sent_later_in_order(self):
        """디스코드가 막은 동안(429) 생긴 기록·설정도 버리지 않고, 풀리면 순서대로 올린다."""
        blocked = discord.HTTPException(SimpleNamespace(status=429, reason="Too Many Requests"), "blocked")
        real_send, tries = self.channel.send, []

        async def send(*args, **kwargs):
            tries.append(1)
            if len(tries) <= 6:
                raise blocked
            return await real_send(*args, **kwargs)
        self.channel.send = send

        async def body():
            await B.migrate_legacy_database_channel(self.guild)
            for n in (1, 2):
                storage.append_event(GID, "WARN_DATA", {"user_id": n})
        with patch.object(BACKUP, "BACKUP_RETRY_FIRST_SEC", 0.01), patch.object(BACKUP, "BACKUP_RETRY_MAX_SEC", 0.02):
            self.run_backup(body)
        footers = [m.embeds[0].footer.text for m in self.channel.messages]
        self.assertEqual([f for f in footers if f.startswith("WARN_DATA")],
                         ['WARN_DATA:{"user_id":1}', 'WARN_DATA:{"user_id":2}'])
        self.assertEqual(sum(f.startswith(BACKUP.BACKUP_SETTINGS_PREFIX) for f in footers), 1)

    def test_bad_record_does_not_hold_up_the_next_one(self):
        rejected = discord.HTTPException(SimpleNamespace(status=400, reason="Bad Request"), "bad")
        real_send = self.channel.send

        async def send(*args, embed=None, **kwargs):
            if '"user_id":1' in embed.footer.text:
                raise rejected
            return await real_send(*args, embed=embed, **kwargs)
        self.channel.send = send

        async def body():
            await B.migrate_legacy_database_channel(self.guild)
            for n in (1, 2):
                storage.append_event(GID, "WARN_DATA", {"user_id": n})
        with patch.object(BACKUP.asyncio, "sleep", _no_wait):
            self.run_backup(body)
        footers = [m.embeds[0].footer.text for m in self.channel.messages]
        self.assertEqual([f for f in footers if f.startswith("WARN_DATA")], ['WARN_DATA:{"user_id":2}'])

    def test_backup_off_registers_nothing(self):
        with patch.object(BACKUP, "DISCORD_BACKUP_CHANNEL_ID", 0):
            BACKUP.start_discord_backup()
            self.assertEqual(BACKUP._BACKUP["tasks"], [])


if __name__ == "__main__":
    unittest.main()
