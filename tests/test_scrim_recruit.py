# -*- coding: utf-8 -*-
"""내전(스크림) 게임 역할 패널 · 모집 / 파티 모집 검증 — Discord 연결 없이 오프라인 실행.

    python -m unittest discover -s tests -v

- 내전 게임 목록: DB 기록이 없을 때만 기본값, 추가/삭제 검증(중복·빈 이름·25개 한도)
- DB 로그 왕복: SCRIM_GAMES / SCRIM_PANELS / RECRUIT_LOG footer → fetch_database_from_channel 복원
- 역할 패널: 설치 시 (channel_id, message_id) 기록, 게임 추가/삭제 때 패널 메시지 자동 갱신
- 역할 토글: 역할이 없으면 mentionable=True 로 만들고 부여, 두 번째 클릭은 해제
- 모집: 참가/대기/정원 초과/취소 시 대기 1번 승격/마감·재개(주최자·관리자만)
- 파티 모집(/파티모집): 종류는 직접 입력(최대 30자), 역할을 만들지 않고, 멘션도 하지 않는다
- 예전 /마크파티 기록(kind=minecraft·mc, 옛 종류 이름)은 파티 모집으로 그대로 읽힌다
- 버튼: custom_id 로 재시작 뒤에도 메시지 id 를 되찾는다(DynamicItem)
"""
import asyncio
import json
import os
import sys
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta
from types import SimpleNamespace

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

# bot.py 임포트 전에 필요한 환경변수를 채운다 (실제 시크릿 아님).
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")
os.environ.setdefault("MINIAPP_API_TOKEN", "test-token-0123456789abcdef0123456789")
os.environ.setdefault("GUILD_ID", "42")
os.environ["GUILD_ADMIN_PIN"] = "7788"
os.environ["WEB_SESSION_SECRET"] = "test-session-secret-0123456789abcdefghijklmn"

import bot as B  # noqa: E402
from tests._db import use_fresh_db, events as stored_events  # noqa: E402
import discord  # noqa: E402

REAL_TREE = B.bot.tree  # 대역 봇으로 갈아끼우기 전의 실제 명령어 트리

BOT_USER_ID = 999
GUILD_ID = 42
CHANNEL_ID = 900001  # 예전 DB 로그 채널 자리 (지금은 SQLite에 저장)


# ---------------------------------------------------------------- 대역 객체
class FakePerms:
    def __init__(self, administrator=False, manage_guild=False, moderate_members=False, kick_members=False):
        self.administrator = administrator
        self.manage_guild = manage_guild
        self.moderate_members = moderate_members
        self.kick_members = kick_members


class FakeRole:
    _next_id = 5000

    def __init__(self, name, mentionable=False, role_id=None):
        if role_id is None:
            FakeRole._next_id += 1
            role_id = FakeRole._next_id
        self.id = role_id
        self.name = name
        self.mentionable = mentionable
        self.permissions = discord.Permissions.none()

    def is_default(self):
        return False

    managed = False
    permissions = None  # 실제 Role.permissions 자리 (아래 생성자에서 채움)

    @property
    def mention(self):
        return f"<@&{self.id}>"

    def __eq__(self, other):
        return isinstance(other, FakeRole) and other.id == self.id

    def __hash__(self):
        return hash(self.id)

    def __repr__(self):
        return f"FakeRole({self.name})"


class FakeMember:
    def __init__(self, uid, name, roles=(), perms=None, bot=False):
        self.id = uid
        self.name = name
        self.display_name = name
        self.bot = bot
        self.roles = list(roles)
        self.guild_permissions = perms or FakePerms()
        self.role_changes = []

    async def add_roles(self, role, reason=None):
        self.roles.append(role)
        self.role_changes.append(("add", role.name))

    async def remove_roles(self, role, reason=None):
        self.roles = [r for r in self.roles if r.id != role.id]
        self.role_changes.append(("remove", role.name))


class FakeEmbed:
    """discord.Embed 를 그대로 쓰면 footer/fields 검사가 쉬우므로 실제 Embed 를 쓴다."""


class FakeMessage:
    _next_id = 70000

    def __init__(self, channel, content=None, embed=None, view=None, allowed_mentions=None, author=None):
        FakeMessage._next_id += 1
        self.id = FakeMessage._next_id
        self.channel = channel
        self.content = content
        self.embeds = [embed] if embed is not None else []
        self.view = view
        self.allowed_mentions = allowed_mentions
        self.author = author or SimpleNamespace(id=BOT_USER_ID, bot=True)
        self.edits = []
        self.created_at = datetime(2026, 12, 9, 12, 0, tzinfo=B.KST) + timedelta(seconds=self.id - 70000)
        self.deleted = False

    async def edit(self, **kwargs):
        self.edits.append(kwargs)
        if "embed" in kwargs:
            self.embeds = [kwargs["embed"]]
        if "view" in kwargs:
            self.view = kwargs["view"]
        return self

    @property
    def jump_url(self):
        return f"https://discord.com/channels/{GUILD_ID}/{self.channel.id}/{self.id}"

    def button_ids(self):
        view = self.view
        if view is None:
            return []
        return [item.custom_id for item in view.walk_children()]


class FakeChannel:
    def __init__(self, cid):
        self.id = cid
        self.mention = f"<#{cid}>"
        self.sent = []
        self.messages = {}

    async def send(self, content=None, embed=None, view=None, allowed_mentions=None, **kwargs):
        message = FakeMessage(self, content=content, embed=embed, view=view, allowed_mentions=allowed_mentions)
        self.sent.append(message)
        self.messages[message.id] = message
        return message

    async def fetch_message(self, message_id):
        message = self.messages.get(int(message_id))
        if message is None or message.deleted:
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Message")
        return message

    def history(self, limit=5000, oldest_first=False):
        messages = list(self.sent)

        async def gen():
            for message in reversed(messages):
                yield message

        return gen()


class FakeGuild:
    def __init__(self, gid=GUILD_ID, channels=()):
        self.id = gid
        self.name = "라스트 트래블러 : 월영 · 영월"
        self.roles = []
        self.channels = {int(channel.id): channel for channel in channels}
        self.created_roles = []

    def add_channel(self, channel):
        self.channels[int(channel.id)] = channel
        return channel

    def get_channel(self, cid):
        return self.channels.get(int(cid))

    async def create_role(self, name, mentionable=False, reason=None, **kwargs):
        role = FakeRole(name, mentionable=mentionable)
        self.roles.append(role)
        self.created_roles.append({"name": name, "mentionable": mentionable, "reason": reason})
        return role


class FakeBot:
    def __init__(self, guild):
        self._guild = guild
        self.guilds = [guild]
        self.user = SimpleNamespace(id=BOT_USER_ID, name="쨈미나이")
        self.loop = None

    def get_guild(self, gid):
        return self._guild if int(gid) == int(self._guild.id) else None

    async def fetch_channel(self, cid):
        return self._guild.get_channel(cid)

    def is_ready(self):
        return True

    async def fetch_user(self, uid):
        return None


class FakeResponse:
    def __init__(self):
        self._done = False
        self.messages = []
        self.edits = []
        self.deferred = []

    def is_done(self):
        return self._done

    async def send_message(self, content=None, embed=None, view=None, ephemeral=False, **kwargs):
        self._done = True
        self.messages.append({"content": content, "embed": embed, "ephemeral": ephemeral})

    async def edit_message(self, content=None, embed=None, view=None, **kwargs):
        self._done = True
        self.edits.append({"content": content, "embed": embed, "view": view})

    async def defer(self, ephemeral=False, **kwargs):
        self._done = True
        self.deferred.append({"ephemeral": ephemeral})

    async def edit_original_response(self, content=None, embed=None, view=None, **kwargs):
        self._done = True
        self.edits.append({"content": content, "embed": embed, "view": view})


class FakeFollowup:
    def __init__(self):
        self.messages = []

    async def send(self, content=None, embed=None, view=None, ephemeral=False, **kwargs):
        self.messages.append({"content": content, "embed": embed, "ephemeral": ephemeral})


class FakeInteraction:
    def __init__(self, guild, user, channel, message=None):
        self.guild = guild
        self.guild_id = guild.id if guild else None
        self.user = user
        self.channel = channel
        self.channel_id = channel.id if channel else None
        self.message = message
        self.response = FakeResponse()
        self.followup = FakeFollowup()
        self.command = None

    async def edit_original_response(self, content=None, embed=None, view=None, **kwargs):
        self.response.edits.append({"content": content, "embed": embed, "view": view})


def admin(uid=1, name="관리자"):
    return FakeMember(uid, name, perms=FakePerms(administrator=True))


def member(uid, name):
    return FakeMember(uid, name)


# ---------------------------------------------------------------- 공통 베이스
class ScrimTestBase(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        self.db_channel = FakeChannel(CHANNEL_ID)
        self.chat_channel = FakeChannel(1234)
        self.guild = FakeGuild(GUILD_ID, channels=[self.db_channel, self.chat_channel])
        self.real_bot = B.bot
        self.fake_bots = []

        B.SCRIM_GAMES.clear()
        B.SCRIM_PANELS.clear()
        B.RECRUITS.clear()

    def tearDown(self):
        B.SCRIM_GAMES.clear()
        B.SCRIM_PANELS.clear()
        B.RECRUITS.clear()

    def use_bot(self):
        fake = FakeBot(self.guild)
        self.fake_bots.append(fake)
        B.bot = fake
        return fake

    def db_events(self, prefix):
        return stored_events(GUILD_ID, prefix)

    def replay(self):
        """봇 재시작 흉내 — 메모리를 비우고 DB 채널 로그로만 다시 채운다."""
        B.SCRIM_GAMES.clear()
        B.SCRIM_PANELS.clear()
        B.RECRUITS.clear()
        self.use_bot()
        asyncio.run(B.fetch_database_from_channel(self.guild))


# ---------------------------------------------------------------- 1. 게임 목록
class ScrimGameListTests(ScrimTestBase):
    def test_defaults_are_used_when_nothing_saved(self):
        games = B.scrim_games_for(GUILD_ID)
        self.assertEqual([game["name"] for game in games], ["롤", "발로란트", "오버워치"])
        self.assertEqual(games[0]["emoji"], "⚔️")

    def test_defaults_copied_not_shared(self):
        games = B.scrim_games_for(GUILD_ID)
        games.append({"name": "스타", "emoji": "🚀"})
        self.assertEqual(len(B.scrim_games_for(GUILD_ID)), 3)

    def test_add_game(self):
        games, error = B.add_scrim_game(B.scrim_games_for(GUILD_ID), "스타크래프트", "🚀")
        self.assertIsNone(error)
        self.assertEqual(games[-1], {"name": "스타크래프트", "emoji": "🚀"})
        self.assertEqual(len(games), 4)

    def test_add_game_default_emoji(self):
        games, error = B.add_scrim_game([], "스타", None)
        self.assertIsNone(error)
        self.assertEqual(games[0]["emoji"], "🎮")

    def test_add_game_trims_spaces_and_blocks_duplicates(self):
        games, error = B.add_scrim_game(B.scrim_games_for(GUILD_ID), "  롤  ")
        self.assertIsNotNone(error)
        self.assertIn("이미", error)
        self.assertEqual(len(games), 3)

        games, error = B.add_scrim_game([], "리그   오브 레전드")
        self.assertIsNone(error)
        self.assertEqual(games[0]["name"], "리그 오브 레전드")

    def test_add_game_rejects_empty_and_long_names(self):
        _, error = B.add_scrim_game([], "   ")
        self.assertIsNotNone(error)
        _, error = B.add_scrim_game([], "가" * 51)
        self.assertIsNotNone(error)

    def test_add_game_rejects_more_than_25(self):
        games = [{"name": f"게임{i}", "emoji": "🎮"} for i in range(B.SCRIM_MAX_GAMES)]
        new_games, error = B.add_scrim_game(games, "하나더")
        self.assertIsNotNone(error)
        self.assertIn("25", error)
        self.assertEqual(len(new_games), B.SCRIM_MAX_GAMES)

    def test_remove_game(self):
        games, error = B.remove_scrim_game(B.scrim_games_for(GUILD_ID), "발로란트")
        self.assertIsNone(error)
        self.assertEqual([game["name"] for game in games], ["롤", "오버워치"])

    def test_remove_missing_game(self):
        games, error = B.remove_scrim_game(B.scrim_games_for(GUILD_ID), "없는게임")
        self.assertIsNotNone(error)
        self.assertEqual(len(games), 3)

    def test_scrim_role_name_matches_ignoring_case_and_spaces(self):
        games = [{"name": "League of Legends", "emoji": "⚔️"}]
        self.assertEqual(B.scrim_role_name(games, " league  of legends "), "League of Legends")
        self.assertIsNone(B.scrim_role_name(games, "롤"))


# ---------------------------------------------------------------- 2. DB 로그 왕복
class ScrimDbReplayTests(ScrimTestBase):
    def test_games_round_trip(self):
        self.use_bot()
        games, _ = B.add_scrim_game(B.scrim_games_for(GUILD_ID), "스타", "🚀")
        asyncio.run(B.write_db_log(self.guild, "test", "SCRIM_GAMES", {"games": games}))
        B.SCRIM_GAMES.clear()

        asyncio.run(B.fetch_database_from_channel(self.guild))

        restored = B.SCRIM_GAMES[GUILD_ID]
        self.assertEqual([game["name"] for game in restored], ["롤", "발로란트", "오버워치", "스타"])
        self.assertEqual(restored[-1]["emoji"], "🚀")

    def test_emptied_list_is_not_replaced_by_defaults(self):
        self.use_bot()
        asyncio.run(B.write_db_log(self.guild, "test", "SCRIM_GAMES", {"games": []}))
        B.SCRIM_GAMES.clear()

        asyncio.run(B.fetch_database_from_channel(self.guild))

        self.assertEqual(B.SCRIM_GAMES[GUILD_ID], [])

    def test_last_snapshot_wins(self):
        self.use_bot()
        asyncio.run(B.write_db_log(self.guild, "test", "SCRIM_GAMES", {"games": [{"name": "롤", "emoji": "⚔️"}]}))
        asyncio.run(B.write_db_log(self.guild, "test", "SCRIM_GAMES", {"games": [{"name": "롤", "emoji": "⚔️"}, {"name": "발로란트", "emoji": "🔫"}]}))
        B.SCRIM_GAMES.clear()

        asyncio.run(B.fetch_database_from_channel(self.guild))

        self.assertEqual([game["name"] for game in B.SCRIM_GAMES[GUILD_ID]], ["롤", "발로란트"])

    def test_panels_round_trip(self):
        self.use_bot()
        panels = [{"channel_id": 111, "message_id": 222}]
        asyncio.run(B.write_db_log(self.guild, "test", "SCRIM_PANELS", {"panels": panels}))
        B.SCRIM_PANELS.clear()

        asyncio.run(B.fetch_database_from_channel(self.guild))

        self.assertEqual(B.SCRIM_PANELS[GUILD_ID], panels)

    def test_recruit_record_round_trip(self):
        self.use_bot()
        record = B.new_recruit_record("scrim", GUILD_ID, 1234, 77, "호스트", game="롤", max_slots=3)
        record["message_id"] = 8888
        B.recruit_join(record, 10, "가")
        B.recruit_join(record, 11, "나")
        B.recruit_join(record, 12, "다")
        B.recruit_join(record, 13, "라")
        asyncio.run(B.write_db_log(self.guild, "test", "RECRUIT_LOG", {"message_id": 8888, "record": record}))
        B.RECRUITS.clear()

        asyncio.run(B.fetch_database_from_channel(self.guild))

        restored = B.RECRUITS[8888]
        self.assertEqual([p["name"] for p in restored["participants"]], ["가", "나", "다"])
        self.assertEqual([p["name"] for p in restored["standby"]], ["라"])
        self.assertEqual(restored["max"], 3)

    def test_malformed_log_is_ignored(self):
        self.use_bot()
        embed = discord.Embed(title="깨진 로그")
        embed.set_footer(text="SCRIM_GAMES:{not-json}")
        asyncio.run(self.db_channel.send(embed=embed))
        asyncio.run(B.fetch_database_from_channel(self.guild))
        # 깨진 기록은 무시되고 기본값이 들어간다.
        self.assertEqual(len(B.SCRIM_GAMES[GUILD_ID]), 3)

    def test_legacy_dict_participants_are_readable(self):
        self.use_bot()
        record = B.new_recruit_record("scrim", GUILD_ID, 1234, 77, "호스트", game="롤", max_slots=3)
        record["message_id"] = 4242
        record["participants"] = [{"id": 10, "name": "가"}]
        record["standby"] = [{"id": 11, "name": "나"}]
        asyncio.run(B.write_db_log(self.guild, "test", "RECRUIT_LOG", {"message_id": 4242, "record": record}))
        B.RECRUITS.clear()

        asyncio.run(B.fetch_database_from_channel(self.guild))

        self.assertEqual(B.RECRUITS[4242]["participants"], [{"id": 10, "name": "가"}])
        self.assertEqual(B.RECRUITS[4242]["standby"], [{"id": 11, "name": "나"}])

    def test_full_recruit_still_fits_footer_limit(self):
        record = B.new_recruit_record("scrim", GUILD_ID, 1234, 77, "호스트", game="롤", max_slots=25)
        record["message_id"] = 4321
        for idx in range(25):
            B.recruit_join(record, 1000 + idx, f"참가자이름{idx:02d}")
        for idx in range(25):
            B.recruit_standby(record, 2000 + idx, f"대기자이름{idx:02d}")
        payload = B.recruit_log_payload(record)
        footer = "RECRUIT_LOG:" + json.dumps(payload, ensure_ascii=False)
        self.assertLessEqual(len(footer), 2048)
        self.assertEqual(len(payload["record"]["participants"]), 25)
        self.assertEqual(len(payload["record"]["standby"]), 25)


# ---------------------------------------------------------------- 3. 역할 토글
class ScrimRoleTests(ScrimTestBase):
    def click(self, user, game):
        interaction = FakeInteraction(self.guild, user, self.chat_channel)
        asyncio.run(B.toggle_scrim_role(interaction, game))
        return interaction

    def test_creates_role_as_mentionable_and_assigns(self):
        user = member(10, "슬기")
        interaction = self.click(user, "롤")

        self.assertEqual(len(self.guild.created_roles), 1)
        self.assertEqual(self.guild.created_roles[0]["name"], "롤")
        self.assertTrue(self.guild.created_roles[0]["mentionable"])
        self.assertIn("역할 부여됨", interaction.followup.messages[0]["content"])

    def test_second_click_removes_role(self):
        user = member(10, "슬기")
        self.click(user, "롤")
        interaction = self.click(user, "롤")
        self.assertIn("역할 해제됨", interaction.followup.messages[0]["content"])
        self.assertEqual(user.roles, [])

    def test_existing_role_is_reused_not_recreated(self):
        role = FakeRole("롤", mentionable=True)
        self.guild.roles.append(role)
        user = member(10, "슬기")
        self.click(user, "롤")
        self.assertEqual(self.guild.created_roles, [])
        self.assertEqual(user.role_changes, [("add", "롤")])

    def test_existing_non_mentionable_role_is_left_as_is(self):
        role = FakeRole("롤", mentionable=False)
        self.guild.roles.append(role)
        self.click(member(10, "슬기"), "롤")
        self.assertFalse(role.mentionable)
        self.assertEqual(self.guild.created_roles, [])

    def test_other_game_roles_are_untouched(self):
        user = member(10, "슬기")
        self.click(user, "롤")
        self.click(user, "발로란트")
        self.assertEqual([r.name for r in user.roles], ["롤", "발로란트"])


# ---------------------------------------------------------------- 4. 패널 명령어
class ScrimPanelCommandTests(ScrimTestBase):
    def test_send_panel_records_ref_and_buttons(self):
        self.use_bot()
        asyncio.run(B.deploy_scrim_panel(self.guild, self.chat_channel))

        message = self.chat_channel.sent[0]
        self.assertEqual(message.button_ids(), ["scrim_role_btn:롤", "scrim_role_btn:발로란트", "scrim_role_btn:오버워치"])
        self.assertEqual(B.SCRIM_PANELS[GUILD_ID], [{"channel_id": self.chat_channel.id, "message_id": message.id}])
        self.assertEqual(self.db_events("SCRIM_PANELS")[-1]["panels"][0]["message_id"], message.id)

    def test_add_game_refreshes_deployed_panel(self):
        self.use_bot()
        asyncio.run(B.deploy_scrim_panel(self.guild, self.chat_channel))
        panel = self.chat_channel.sent[0]

        asyncio.run(B.scrim_game_add.callback(
            FakeInteraction(self.guild, admin(), self.chat_channel), 이름="스타", 이모지="🚀"))

        self.assertEqual(len(panel.edits), 1)
        self.assertIn("scrim_role_btn:스타", panel.button_ids())
        self.assertIn("스타", panel.edits[0]["embed"].fields[0].value)

    def test_remove_game_refreshes_deployed_panel(self):
        self.use_bot()
        asyncio.run(B.deploy_scrim_panel(self.guild, self.chat_channel))
        panel = self.chat_channel.sent[0]

        asyncio.run(B.scrim_game_remove.callback(
            FakeInteraction(self.guild, admin(), self.chat_channel), 이름="발로란트"))

        self.assertNotIn("scrim_role_btn:발로란트", panel.button_ids())
        self.assertEqual(len(panel.button_ids()), 2)

    def test_deleted_panel_is_dropped_from_refs(self):
        self.use_bot()
        B.SCRIM_PANELS[GUILD_ID] = [{"channel_id": self.chat_channel.id, "message_id": 123456}]
        asyncio.run(B.refresh_scrim_panels(self.guild, B.scrim_games_for(GUILD_ID)))
        self.assertEqual(B.SCRIM_PANELS[GUILD_ID], [])

    def test_panel_command_moved_to_settings(self):
        self.assertIsNone(REAL_TREE.get_command("내전패널전송"))

    def test_member_can_add_and_remove_game(self):
        self.use_bot()
        asyncio.run(B.scrim_game_add.callback(
            FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel), 이름="스타"))
        asyncio.run(B.scrim_game_remove.callback(
            FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel), 이름="롤"))
        self.assertEqual([g["name"] for g in B.scrim_games_for(GUILD_ID)], ["발로란트", "오버워치", "스타"])

    def test_add_game_saved_to_db(self):
        self.use_bot()
        asyncio.run(B.scrim_game_add.callback(
            FakeInteraction(self.guild, admin(), self.chat_channel), 이름="스타", 이모지="🚀"))
        self.replay()
        self.assertEqual([g["name"] for g in B.SCRIM_GAMES[GUILD_ID]], ["롤", "발로란트", "오버워치", "스타"])


# ---------------------------------------------------------------- 5. 모집 순수 로직
class RecruitLogicTests(ScrimTestBase):
    def record(self, max_slots=2):
        return B.new_recruit_record("scrim", GUILD_ID, 1234, 77, "호스트", game="롤", max_slots=max_slots)

    def test_join_until_full_then_waitlist(self):
        record = self.record(2)
        self.assertEqual(B.recruit_join(record, 10, "가")[0], "joined")
        self.assertEqual(B.recruit_join(record, 11, "나")[0], "joined")
        self.assertEqual(B.recruit_join(record, 12, "다")[0], "waitlisted")
        self.assertEqual(len(record["participants"]), 2)
        self.assertEqual([p["id"] for p in record["standby"]], [12])

    def test_join_twice_is_idempotent(self):
        record = self.record(2)
        B.recruit_join(record, 10, "가")
        self.assertEqual(B.recruit_join(record, 10, "가")[0], "already_joined")
        self.assertEqual(len(record["participants"]), 1)

    def test_standby_list_keeps_order(self):
        record = self.record(1)
        B.recruit_join(record, 10, "가")
        B.recruit_standby(record, 20, "대기1")
        B.recruit_standby(record, 21, "대기2")
        self.assertEqual([p["id"] for p in record["standby"]], [20, 21])
        self.assertEqual(B.recruit_standby(record, 20, "대기1")[0], "already_waiting")

    def test_leave_promotes_first_standby(self):
        record = self.record(1)
        B.recruit_join(record, 10, "가")
        B.recruit_standby(record, 20, "대기1")
        B.recruit_standby(record, 21, "대기2")
        status, promoted = B.recruit_leave(record, 10)
        self.assertEqual(status, "left_promoted")
        self.assertEqual(promoted, 20)
        self.assertEqual([p["id"] for p in record["participants"]], [20])
        self.assertEqual([p["id"] for p in record["standby"]], [21])

    def test_leave_without_standby(self):
        record = self.record(2)
        B.recruit_join(record, 10, "가")
        self.assertEqual(B.recruit_leave(record, 10), ("left", None))
        self.assertEqual(record["participants"], [])

    def test_leave_standby_and_not_in(self):
        record = self.record(1)
        B.recruit_join(record, 10, "가")
        B.recruit_standby(record, 20, "대기1")
        self.assertEqual(B.recruit_leave(record, 20), ("left_standby", None))
        self.assertEqual(B.recruit_leave(record, 99), ("not_in", None))

    def test_waiting_user_joins_when_seat_opens(self):
        record = self.record(1)
        B.recruit_join(record, 10, "가")
        B.recruit_join(record, 20, "나")
        self.assertEqual(B.recruit_join(record, 20, "나")[0], "still_waiting")
        B.recruit_leave(record, 10)
        self.assertEqual([p["id"] for p in record["participants"]], [20])

    def test_close_and_reopen_only_by_host_or_admin(self):
        record = self.record(2)
        self.assertEqual(B.recruit_toggle_close(record, 99, is_admin=False)[0], "close_forbidden")
        self.assertFalse(record["closed"])
        self.assertEqual(B.recruit_toggle_close(record, 77)[0], "closed_by_host")
        self.assertTrue(record["closed"])
        self.assertEqual(B.recruit_join(record, 10, "가")[0], "closed")
        self.assertEqual(B.recruit_standby(record, 10, "가")[0], "closed")
        self.assertEqual(B.recruit_toggle_close(record, 77)[0], "reopened")
        self.assertFalse(record["closed"])

    def test_admin_can_close_someone_elses_recruit(self):
        record = self.record(2)
        self.assertEqual(B.recruit_toggle_close(record, 500, is_admin=True)[0], "closed_by_host")

    def test_embed_shows_counts_and_state(self):
        record = self.record(2)
        record["message_id"] = 999
        B.recruit_join(record, 10, "가")
        B.recruit_join(record, 11, "나")
        B.recruit_standby(record, 12, "다")
        embed = B.build_recruit_embed(record)
        names = [field.name for field in embed.fields]
        self.assertIn("✅ 참가 (2/2)", names)
        self.assertIn("⏳ 대기 (1)", names)
        self.assertIn("🟢 모집 중", [field.value for field in embed.fields])
        self.assertEqual(embed.title, "⚔️ 내전 모집 — 롤")


# ---------------------------------------------------------------- 6. 모집 명령어
class RecruitCommandTests(ScrimTestBase):
    def test_scrim_recruit_pings_role_and_attaches_buttons(self):
        self.use_bot()
        role = FakeRole("롤", mentionable=True)
        self.guild.roles.append(role)
        interaction = FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel)

        asyncio.run(B.recruit_scrim.callback(interaction, 게임="롤", 시간="오늘 밤 9시", 인원=10, 메모="초보 환영"))

        message = self.chat_channel.sent[0]
        self.assertEqual(message.content, role.mention)
        self.assertTrue(message.allowed_mentions.roles)
        self.assertEqual(
            message.button_ids(),
            [f"recruit_join:{message.id}", f"recruit_standby:{message.id}",
             f"recruit_leave:{message.id}", f"recruit_close:{message.id}"],
        )
        self.assertIn("오늘 밤 9시", [f.value for f in message.embeds[0].fields])
        self.assertEqual(B.RECRUITS[message.id]["game"], "롤")
        self.assertEqual(B.RECRUITS[message.id]["max"], 10)
        self.assertEqual([p["id"] for p in B.RECRUITS[message.id]["participants"]], [10])  # 모집한 사람은 자동 참가

    def test_scrim_recruit_without_role_still_works_without_mention(self):
        self.use_bot()
        interaction = FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel)
        asyncio.run(B.recruit_scrim.callback(interaction, 게임="롤"))
        message = self.chat_channel.sent[0]
        self.assertIsNone(message.content)
        self.assertEqual(self.guild.created_roles, [])
        self.assertIn("역할이 아직 없어", interaction.followup.messages[-1]["content"])

    def test_scrim_recruit_rejects_unknown_game(self):
        interaction = FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel)
        asyncio.run(B.recruit_scrim.callback(interaction, 게임="없는게임"))
        self.assertEqual(self.chat_channel.sent, [])
        self.assertIn("목록에 없습니다", interaction.response.messages[0]["content"])

    def test_scrim_recruit_rejects_bad_headcount(self):
        interaction = FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel)
        asyncio.run(B.recruit_scrim.callback(interaction, 게임="롤", 인원=99))
        self.assertEqual(self.chat_channel.sent, [])

    def test_scrim_recruit_saved_to_db(self):
        self.use_bot()
        asyncio.run(B.recruit_scrim.callback(
            FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel), 게임="롤", 인원=5))
        message = self.chat_channel.sent[0]
        self.replay()
        self.assertIn(message.id, B.RECRUITS)
        self.assertEqual(B.RECRUITS[message.id]["max"], 5)

    def test_party_type_is_free_text(self):
        command = REAL_TREE.get_command("파티모집")
        self.assertIsNotNone(command)
        self.assertFalse(command._params["종류"].choices)
        self.assertEqual(command._params["종류"].type, discord.AppCommandOptionType.string)
        self.assertIsNone(REAL_TREE.get_command("마크파티"))

    def test_party_custom_type_and_validation(self):
        self.use_bot()
        asyncio.run(B.recruit_party.callback(
            FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel), 종류="  주말   레이드 "))
        record = B.RECRUITS[self.chat_channel.sent[0].id]
        self.assertEqual(record["type"], "주말 레이드")
        for bad in ("   ", "가" * (B.PARTY_TYPE_MAX_LENGTH + 1)):
            before = len(self.chat_channel.sent)
            asyncio.run(B.recruit_party.callback(
                FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel), 종류=bad))
            self.assertEqual(len(self.chat_channel.sent), before)

    def test_party_creates_no_role_and_no_mention(self):
        self.use_bot()
        interaction = FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel)
        asyncio.run(B.recruit_party.callback(
            interaction, 종류=SimpleNamespace(value="퍼클"), 목표="3넴 첫 클리어", 인원=4, 시간="지금 바로"))

        message = self.chat_channel.sent[0]
        self.assertIsNone(message.content)
        self.assertFalse(message.allowed_mentions.roles)
        self.assertFalse(message.allowed_mentions.everyone)
        self.assertEqual(self.guild.created_roles, [])
        embed = message.embeds[0]
        self.assertEqual(embed.title, "⚔️ 파티 모집 — 퍼클")
        self.assertIn("3넴 첫 클리어", [f.value for f in embed.fields])
        record = B.RECRUITS[message.id]
        self.assertEqual(record["kind"], "party")
        self.assertEqual(record["type"], "퍼클")
        self.assertEqual(record["max"], 4)
        self.assertEqual([p["id"] for p in record["participants"]], [10])  # 모집한 사람은 자동 참가
        self.assertIn("🎉 파티 모집 글을 올렸습니다.", interaction.followup.messages[-1]["content"])

    def test_party_leave_button_label(self):
        self.use_bot()
        asyncio.run(B.recruit_party.callback(
            FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel), 종류=SimpleNamespace(value="명예작")))
        message = self.chat_channel.sent[0]
        leave = [item for item in message.view.walk_children() if item.custom_id.startswith("recruit_leave")][0]
        self.assertEqual(leave.item.label, "↩️ 나가기")

    def test_party_bad_headcount(self):
        interaction = FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel)
        asyncio.run(B.recruit_party.callback(interaction, 종류=SimpleNamespace(value="던전"), 인원=0))
        self.assertEqual(self.chat_channel.sent, [])

    def test_old_mark_party_record_still_reads_as_party(self):
        # 예전 /마크파티 기록(kind=minecraft·mc)과 옛 종류 이름도 같은 파티 모집으로 읽힌다.
        for old_kind in ("minecraft", "mc"):
            record = B.new_recruit_record("party", GUILD_ID, 100, 77, "호스트", type_name="레이드", max_slots=4)
            record["kind"] = old_kind
            record["message_id"] = 12345
            self.assertEqual(B.build_recruit_embed(record).title, "⚔️ 파티 모집 — 레이드")
            leave = [item for item in B.build_recruit_view(record).walk_children()
                     if item.custom_id.startswith("recruit_leave")][0]
            self.assertEqual(leave.item.label, "↩️ 나가기")


# ---------------------------------------------------------------- 6-1. 관리자 전용 명령어 노출
class AdminCommandVisibilityTests(unittest.TestCase):
    """관리자 전용 슬래시 명령어는 default_permissions(manage_guild=True) 로 서버 관리 권한자에게만 보인다."""

    ADMIN_ONLY = [
        "전체통화목표설정", "전체통화목표초기화", "통화목표현황", "통화목표설정",
        "통화목표자동감면", "통화목표초기화", "인증초기화", "휴가설정",
        "통화예외해제", "통화예외목록", "설정", "티켓패널전송",
        "인증메시지전송", "공지미확인", "통화미달목록", "무기직업패널전송",
        "공지", "청소", "멤버멘션추출", "경고", "경고목록", "경고차감", "경고초기화",
        "수습등록", "수습연장", "수습목록", "수습승급",
    ]
    # 일반 멤버도 쓰는 명령어 — 숨기면 안 된다.
    PUBLIC = [
        "내전모집", "파티모집", "내전게임추가", "내전게임삭제", "사다리", "통화시간", "무기직업선택", "무기직업",
        "경고확인", "밥추천", "날씨", "장부등록", "장부목록", "장부완료", "장부삭제",
    ]

    def test_admin_commands_hidden_from_non_admins(self):
        for name in self.ADMIN_ONLY:
            command = REAL_TREE.get_command(name)
            self.assertIsNotNone(command, name)
            perms = command.default_permissions
            self.assertIsNotNone(perms, name)
            self.assertTrue(perms.administrator or perms.manage_guild, name)

    def test_public_commands_stay_visible(self):
        for name in self.PUBLIC:
            command = REAL_TREE.get_command(name)
            self.assertIsNotNone(command, name)
            self.assertIsNone(command.default_permissions, name)

    def test_every_admin_labelled_command_is_hidden(self):
        for command in REAL_TREE.get_commands():
            description = getattr(command, "description", "") or ""  # 우클릭 메뉴(ContextMenu)는 설명이 없다
            if "[관리자 전용]" in description or "[관리진 전용]" in description:
                perms = command.default_permissions
                self.assertIsNotNone(perms, command.name)
                self.assertTrue(perms.administrator or perms.manage_guild, command.name)


# ---------------------------------------------------------------- 7. 모집 버튼 처리
class RecruitButtonTests(ScrimTestBase):
    def setUp(self):
        super().setUp()
        self.use_bot()
        self.host = member(77, "호스트")
        asyncio.run(B.recruit_scrim.callback(
            FakeInteraction(self.guild, self.host, self.chat_channel), 게임="롤", 인원=2))
        self.message = self.chat_channel.sent[0]
        self.mid = self.message.id
        # 모집한 사람은 자동 참가한다(test_host_starts_in_participants).
        # 아래 버튼 테스트들은 빈 명단에서 시작하는 기준으로 작성돼 있어 호스트를 빼고 시작한다.
        self.assertEqual([p["id"] for p in B.RECRUITS[self.mid]["participants"]], [77])
        B.RECRUITS[self.mid]["participants"].clear()

    def test_host_starts_in_participants(self):
        asyncio.run(B.recruit_scrim.callback(
            FakeInteraction(self.guild, member(78, "주최"), self.chat_channel), 게임="롤", 인원=2))
        mid = self.chat_channel.sent[-1].id
        self.assertEqual([p["id"] for p in B.RECRUITS[mid]["participants"]], [78])
        self.assertIn("✅ 참가 (1/2)", [f.name for f in self.chat_channel.sent[-1].embeds[0].fields])

    def click(self, user, action):
        interaction = FakeInteraction(self.guild, user, self.chat_channel, message=self.message)
        asyncio.run(B.handle_recruit_action(interaction, self.mid, action))
        return interaction

    def test_join_updates_embed_and_db(self):
        interaction = self.click(member(10, "슬기"), "join")
        self.assertTrue(interaction.response.deferred, "3초 제한 전에 응답을 보류해야 한다")
        self.assertEqual(len(interaction.response.edits), 1)
        embed = interaction.response.edits[0]["embed"]
        self.assertIn("✅ 참가 (1/2)", [field.name for field in embed.fields])
        self.assertIn("참가 명단에 올랐습니다", interaction.followup.messages[0]["content"])
        self.assertEqual([p["id"] for p in B.RECRUITS[self.mid]["participants"]], [10])
        self.assertEqual(self.db_events("RECRUIT_LOG")[-1]["record"]["participants"][0][0], 10)
        self.assertEqual(self.db_events("RECRUIT_LOG")[-1]["record"]["participants"][0][1], "슬기")

    def test_full_recruit_waitlists(self):
        self.click(member(10, "슬기"), "join")
        self.click(member(11, "하늘"), "join")
        interaction = self.click(member(12, "별"), "join")
        self.assertIn("대기 명단", interaction.followup.messages[0]["content"])
        self.assertEqual([p["id"] for p in B.RECRUITS[self.mid]["standby"]], [12])

    def test_join_when_already_joined_does_not_edit_message(self):
        self.click(member(10, "슬기"), "join")
        interaction = self.click(member(10, "슬기"), "join")
        self.assertEqual(interaction.response.edits, [])
        self.assertEqual(interaction.response.deferred, [])
        self.assertIn("이미 참가", interaction.response.messages[0]["content"])

    def test_leave_promotes_standby(self):
        self.click(member(10, "슬기"), "join")
        self.click(member(11, "하늘"), "join")
        self.click(member(12, "별"), "standby")
        self.click(member(10, "슬기"), "leave")
        record = B.RECRUITS[self.mid]
        self.assertEqual([p["id"] for p in record["participants"]], [11, 12])
        self.assertEqual(record["standby"], [])

    def test_host_closes_and_reopens(self):
        interaction = self.click(self.host, "close")
        record = B.RECRUITS[self.mid]
        self.assertTrue(record["closed"])
        view = interaction.response.edits[0]["view"]
        disabled = {item.custom_id.split(":")[0]: item.item.disabled for item in view.walk_children()}
        self.assertTrue(disabled["recruit_join"])
        self.assertTrue(disabled["recruit_standby"])
        self.assertFalse(disabled["recruit_close"])
        self.assertEqual([item.item.label for item in view.walk_children() if item.custom_id.startswith("recruit_close")], ["🔓 열기"])

        self.click(self.host, "close")
        self.assertFalse(B.RECRUITS[self.mid]["closed"])

    def test_non_host_cannot_close(self):
        interaction = self.click(member(10, "슬기"), "close")
        self.assertFalse(B.RECRUITS[self.mid]["closed"])
        self.assertIn("주최자와 관리자", interaction.response.messages[0]["content"])

    def test_admin_can_close(self):
        # 대역 멤버는 discord.Member가 아니라서 관리자 판별만 권한 값으로 대신한다.
        with patch.object(B, "is_momo_admin", lambda m: bool(m.guild_permissions.administrator)):
            self.click(admin(1), "close")
        self.assertTrue(B.RECRUITS[self.mid]["closed"])

    def test_join_blocked_after_close(self):
        self.click(self.host, "close")
        interaction = self.click(member(10, "슬기"), "join")
        self.assertIn("마감된 모집", interaction.response.messages[0]["content"])
        self.assertEqual(B.RECRUITS[self.mid]["participants"], [])

    def test_buttons_survive_restart(self):
        self.click(member(10, "슬기"), "join")
        self.replay()  # 재시작: 메모리 비우고 DB 로그로만 복원
        self.assertIn(self.mid, B.RECRUITS)

        interaction = self.click(member(11, "하늘"), "join")
        self.assertEqual([p["id"] for p in B.RECRUITS[self.mid]["participants"]], [10, 11])
        self.assertEqual(len(interaction.response.edits), 1)

    def test_missing_record_gives_notice(self):
        B.RECRUITS.clear()
        interaction = FakeInteraction(self.guild, member(10, "슬기"), self.chat_channel, message=self.message)
        asyncio.run(B.handle_recruit_action(interaction, 123456789, "join"))
        self.assertIn("찾을 수 없습니다", interaction.response.messages[0]["content"])


# ---------------------------------------------------------------- 8. 버튼 custom_id
class DynamicItemTests(ScrimTestBase):
    def test_role_button_template_round_trip(self):
        pattern = B.ScrimRoleButton.__discord_ui_compiled_template__
        for name in ["롤", "발로란트", "리그 오브 레전드", "Tom Clancy's Rainbow Six"]:
            custom_id = f"scrim_role_btn:{name}"
            match = pattern.fullmatch(custom_id)
            self.assertIsNotNone(match, custom_id)
            self.assertEqual(match.group("game"), name)

    def test_role_button_from_custom_id(self):
        item = asyncio.run(B.ScrimRoleButton.from_custom_id(None, None, SimpleNamespace(group=lambda key: "롤")))
        self.assertEqual(item.game_name, "롤")
        self.assertEqual(item.custom_id, "scrim_role_btn:롤")

    def test_recruit_templates_parse_message_id(self):
        cases = [
            (B.RecruitJoinButton, "recruit_join"),
            (B.RecruitStandbyButton, "recruit_standby"),
            (B.RecruitLeaveButton, "recruit_leave"),
            (B.RecruitCloseButton, "recruit_close"),
        ]
        for cls, prefix in cases:
            pattern = cls.__discord_ui_compiled_template__
            self.assertIsNotNone(pattern.fullmatch(f"{prefix}:12345"))
            self.assertIsNone(pattern.fullmatch(f"{prefix}:abc"))

    def test_view_buttons_are_dynamic_items(self):
        record = B.new_recruit_record("scrim", GUILD_ID, 1234, 77, "호스트", game="롤")
        record["message_id"] = 4321
        view = B.build_recruit_view(record)
        items = list(view.walk_children())
        self.assertEqual(len(items), 4)
        for item in items:
            self.assertIsInstance(item, discord.ui.DynamicItem)
            self.assertTrue(item.is_persistent())

    def test_panel_view_respects_25_button_limit(self):
        games = [{"name": f"게임{i}", "emoji": "🎮"} for i in range(30)]
        view = B.build_scrim_panel_view(games)
        self.assertEqual(len(list(view.walk_children())), B.SCRIM_MAX_GAMES)


if __name__ == "__main__":
    unittest.main()
