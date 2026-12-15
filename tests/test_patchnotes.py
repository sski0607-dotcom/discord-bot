# -*- coding: utf-8 -*-
"""📋 패치노트 요약 검증 — commands/patchnotes.py

    python -m unittest tests.test_patchnotes -v

- 메시지 본문·임베드·새 구성요소·전달 스냅샷에서 글을 모두 뽑는지
- AI 키가 없으면 소제목별 첫 줄로 간단 요약하고, 키가 있으면 Gemini 결과(JSON)를 쓰는지
- 요약을 PATCH_NOTE 로 저장하고 알림 채널에 올리며, 같은 패치노트는 두 번 올리지 않는지
- 우클릭 "패치노트 담기"는 우리 서버 관리진만 쓰고, 여러 메시지를 모아 [요약 올리기]로 한 번에 올리는지
- 우클릭 메뉴는 전역에만 등록되고, 서버별 동기화에서는 빠지는지
- 길드 사이트 `/guild/api/patch-notes` 가 저장된 요약을 최신순으로 돌려주는지
"""
import asyncio
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from flask import Flask

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")

import momo_app as B  # noqa: E402
import commands.patchnotes as P  # noqa: E402
from tests._db import use_fresh_db, events  # noqa: E402

HOME = 4242
SAMPLE = """✨ 신규 및 변경 사항
**튜토리얼 · 시작 무기 선택**
- 튜토리얼에서 **종족 선택보다 먼저 시작 무기를 선택**하도록 변경했습니다.
- 다음 6종의 무기 중 하나를 선택할 수 있습니다.
  - 검 · 도끼 · 메이스 · 창 · 클로 · 활
**메인 퀘스트 · 진행 조건**
- 첫 던전 이후 진행하는 메인 퀘스트 '닫혀가는 숲의 기록'의 전투력 제한을 제거했습니다.
  - 기존: 전투력 380 이상
⚔️ 전투 및 스킬 개편
**활 · 빠른 조준**
- 산개사격 저격 변주의 기존 '이동 사격'을 '빠른 조준'으로 변경했습니다.
- 충전 시간을 기존 대비 50% 단축했습니다.
"""


class FakeChannel:
    def __init__(self, channel_id):
        self.id = channel_id
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append({"content": content, **kwargs})


class FakeBot:
    def __init__(self, guild=None, channels=()):
        self.guild = guild
        self.channels = {c.id: c for c in channels}
        self.tree = B.bot.tree
        self.user = SimpleNamespace(id=1)

    def get_guild(self, guild_id):
        return self.guild if self.guild and int(guild_id) == self.guild.id else None

    def get_channel(self, channel_id):
        return self.channels.get(int(channel_id))


class FakeResponse:
    def __init__(self):
        self.sent = []
        self.edits = []

    async def send_message(self, content=None, **kwargs):
        self.sent.append({"content": content, **kwargs})

    async def edit_message(self, **kwargs):
        self.edits.append(kwargs)


class FakeInteraction:
    def __init__(self, user, channel=None):
        self.user = user
        self.channel = channel
        self.response = FakeResponse()
        self.original_edits = []

    async def edit_original_response(self, **kwargs):
        self.original_edits.append(kwargs)


def fake_message(message_id, content, channel=None, **extra):
    data = dict(id=message_id, content=content, embeds=[], components=[], message_snapshots=[],
                channel=channel, jump_url=f"https://discord.com/channels/1/2/{message_id}")
    data.update(extra)
    return SimpleNamespace(**data)


class PatchNoteBase(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        P.PATCH_NOTE_PENDING.clear()
        self.addCleanup(P.PATCH_NOTE_PENDING.clear)
        env = patch.dict(os.environ, {"PATCH_NOTE_GUILD_ID": str(HOME), "GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        self.real_bot = B.bot
        self.addCleanup(setattr, B, "bot", self.real_bot)


class MessageTextTests(unittest.TestCase):
    def test_collects_content_embeds_components_and_snapshots(self):
        text_display = SimpleNamespace(content="### 컴포넌트 본문")
        container = SimpleNamespace(children=[text_display])
        embed = SimpleNamespace(title="임베드 제목", description="임베드 설명",
                                fields=[SimpleNamespace(name="필드", value="값")])
        snapshot = fake_message(0, "전달된 원문")
        message = fake_message(1, "일반 본문", embeds=[embed], components=[container],
                               message_snapshots=[snapshot])
        text = P.patch_note_message_text(message)
        for piece in ("일반 본문", "## 임베드 제목", "임베드 설명", "**필드**\n값", "### 컴포넌트 본문", "전달된 원문"):
            self.assertIn(piece, text)


class SummaryTests(unittest.TestCase):
    def test_rule_summary_takes_first_line_per_heading(self):
        result = P.patch_note_rule_summary(SAMPLE, "2026.12.17 패치노트 | 활·도끼 개편")
        self.assertEqual(result["title"], "2026.12.17 패치노트 | 활·도끼 개편")
        lines = result["highlights"]
        self.assertTrue(lines[0].startswith("[튜토리얼 · 시작 무기 선택] 튜토리얼에서 종족 선택보다"))
        self.assertTrue(any("닫혀가는 숲의 기록" in line for line in lines))
        self.assertTrue(any(line.startswith("[활 · 빠른 조준]") for line in lines))
        self.assertFalse(any("**" in line for line in lines))
        self.assertFalse(any("검 · 도끼" in line for line in lines))  # 하위 항목은 빼고 첫 줄만

    def test_without_api_key_uses_rule_summary(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}):
            result = asyncio.run(P.patch_note_summarize(SAMPLE, "제목"))
        self.assertEqual(result["method"], "rule")
        self.assertTrue(result["highlights"])

    def gemini(self, reply):
        generate = AsyncMock(return_value=reply)
        client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
        from google import genai
        return generate, patch.object(genai, "Client", return_value=client)

    def test_with_api_key_uses_gemini_json(self):
        reply = SimpleNamespace(text=json.dumps(
            {"title": "12/17 패치 | 활·도끼 개편", "highlights": ["시작 무기 먼저 선택", "전투력 380 제한 삭제"]},
            ensure_ascii=False))
        generate, client_patch = self.gemini(reply)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}), client_patch:
            result = asyncio.run(P.patch_note_summarize(SAMPLE, "원래 제목"))
        self.assertEqual(result, {"title": "12/17 패치 | 활·도끼 개편",
                                  "highlights": ["시작 무기 먼저 선택", "전투력 380 제한 삭제"], "method": "ai"})
        kwargs = generate.await_args.kwargs
        self.assertEqual(kwargs["model"], P.PATCH_NOTE_MODEL)
        self.assertEqual(kwargs["config"].response_mime_type, "application/json")
        self.assertIn("닫혀가는 숲의 기록", kwargs["contents"])

    def test_empty_gemini_reply_falls_back_to_rule_summary(self):
        generate, client_patch = self.gemini(SimpleNamespace(text=None))
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}), client_patch:
            result = asyncio.run(P.patch_note_summarize(SAMPLE, "제목"))
        self.assertEqual(result["method"], "rule")

    def test_gemini_error_falls_back_to_rule_summary(self):
        generate, client_patch = self.gemini(None)
        generate.side_effect = RuntimeError("quota")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}), client_patch:
            result = asyncio.run(P.patch_note_summarize(SAMPLE, "제목"))
        self.assertEqual(result["method"], "rule")


class PublishTests(PatchNoteBase):
    def test_publish_saves_posts_and_blocks_duplicates(self):
        channel = FakeChannel(77)
        B.bot = FakeBot(channels=[channel])
        B.set_guild_setting(HOME, P.PATCH_NOTE_CHANNEL_KEY, 77)

        result = asyncio.run(P.patch_note_publish(SAMPLE, title="2026.12.17 패치노트", source_ids=[11, 10],
                                                  source_url="https://discord.com/channels/1/2/10"))
        self.assertTrue(result["ok"])
        self.assertTrue(result["posted"])
        embed = channel.sent[0]["embed"]
        self.assertEqual(embed.title, "📋 2026.12.17 패치노트")
        self.assertIn("• [튜토리얼", embed.description)
        saved = events(HOME, P.PATCH_NOTE_PREFIX)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["source_ids"], ["10", "11"])

        again = asyncio.run(P.patch_note_publish(SAMPLE, title="다시", source_ids=[10]))
        self.assertFalse(again["ok"])
        self.assertIn("이미 올린", again["error"])
        self.assertEqual(len(channel.sent), 1)

    def test_list_is_newest_first(self):
        B.bot = FakeBot()
        asyncio.run(P.patch_note_publish("- 첫 번째 패치 내용입니다", title="A"))
        asyncio.run(P.patch_note_publish("- 두 번째 패치 내용입니다", title="B"))
        self.assertEqual([item["title"] for item in P.patch_note_list(HOME)], ["B", "A"])

    def test_disabled_without_home_guild(self):
        with patch.dict(os.environ, {"PATCH_NOTE_GUILD_ID": "", "GUILD_WEB_ENABLED": "0"}), patch.object(P, "GUILD_ID", 0):
            result = asyncio.run(P.patch_note_publish(SAMPLE))
        self.assertFalse(result["ok"])


class CollectMenuTests(PatchNoteBase):
    def setUp(self):
        super().setUp()
        self.channel = FakeChannel(77)
        self.guild = SimpleNamespace(id=HOME, get_member=lambda uid: self.members.get(uid),
                                     fetch_member=AsyncMock(side_effect=discord.NotFound(
                                         SimpleNamespace(status=404, reason=""), "")))
        self.members = {}
        B.bot = FakeBot(self.guild, channels=[self.channel])
        B.set_guild_setting(HOME, P.PATCH_NOTE_CHANNEL_KEY, 77)

    def run_collect(self, user, message):
        interaction = FakeInteraction(user)
        asyncio.run(P.patch_note_collect.callback(interaction, message))
        return interaction

    def test_outsiders_are_refused(self):
        stranger = SimpleNamespace(id=5)
        interaction = self.run_collect(stranger, fake_message(10, SAMPLE))
        self.assertIn("관리진만", interaction.response.sent[0]["content"])
        self.assertEqual(P.PATCH_NOTE_PENDING, {})

    def test_admin_collects_several_messages_then_publishes_once(self):
        admin = SimpleNamespace(id=9)
        self.members[9] = admin
        thread = SimpleNamespace(name="📋 2026.12.17 패치노트 | 활·도끼 개편", type=discord.ChannelType.public_thread)
        with patch.object(P, "is_momo_admin", lambda member: member is admin):
            first = self.run_collect(admin, fake_message(10, SAMPLE, channel=thread))
            second = self.run_collect(admin, fake_message(11, "**도끼 · 끊는 피**\n- 광란 최대 중첩 시 충격파 발생", channel=thread))
        self.assertIn("1개", first.response.sent[0]["content"])
        self.assertIn("2개", second.response.sent[0]["content"])
        self.assertTrue(second.response.sent[0]["ephemeral"])
        view = second.response.sent[0]["view"]

        button_interaction = FakeInteraction(admin)
        asyncio.run(view.publish.callback(button_interaction))
        self.assertIn("요약하는 중", button_interaction.response.edits[0]["content"])
        self.assertIn("✅", button_interaction.original_edits[-1]["content"])
        saved = events(HOME, P.PATCH_NOTE_PREFIX)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["source_title"], "📋 2026.12.17 패치노트 | 활·도끼 개편")
        self.assertEqual(saved[0]["source_url"], "https://discord.com/channels/1/2/10")
        self.assertTrue(any("도끼 · 끊는 피" in line for line in saved[0]["highlights"]))
        self.assertEqual(len(self.channel.sent), 1)
        self.assertEqual(P.PATCH_NOTE_PENDING, {})


class CommandRegistrationTests(PatchNoteBase):
    def test_menu_is_user_installable(self):
        menu = B.bot.tree.get_command("패치노트 담기", type=discord.AppCommandType.message)
        self.assertIsNotNone(menu)
        self.assertTrue(P.momo_is_user_install_command(menu))
        payload = menu.to_dict(B.bot.tree)
        self.assertEqual(sorted(payload["integration_types"]), [0, 1])

    def test_guild_sync_leaves_out_user_install_menu(self):
        guild = SimpleNamespace(id=777, name="테스트")
        seen = {}

        async def fake_sync(guild=None):
            seen["names"] = [c.name for c in B.bot.tree.get_commands(guild=guild)]
            return [object()] * len(seen["names"])

        with patch.object(B.bot.tree, "sync", fake_sync):
            asyncio.run(B.momo_sync_guild_commands(guild, force=True))
        self.assertIn("패치노트설정", seen["names"])
        self.assertNotIn("패치노트 담기", seen["names"])
        B.bot.tree.clear_commands(guild=guild)

    def test_global_sync_sends_only_user_install_commands_once(self):
        upsert = AsyncMock()
        fake = FakeBot()
        fake.application_id = 123
        fake.http = SimpleNamespace(bulk_upsert_global_commands=upsert)
        B.bot = fake
        self.assertEqual(asyncio.run(P.momo_sync_global_user_commands()), 1)
        self.assertIsNone(asyncio.run(P.momo_sync_global_user_commands()))
        self.assertEqual(upsert.await_count, 1)
        sent = upsert.await_args.kwargs["payload"]
        self.assertEqual([c["name"] for c in sent], ["패치노트 담기"])

    def test_global_sync_skipped_when_feature_off(self):
        with patch.dict(os.environ, {"PATCH_NOTE_GUILD_ID": "", "GUILD_WEB_ENABLED": "0"}), patch.object(P, "GUILD_ID", 0):
            self.assertIsNone(asyncio.run(P.momo_sync_global_user_commands()))


class HomeGuildTests(PatchNoteBase):
    def test_falls_back_to_first_guild_when_site_enabled(self):
        B.bot = SimpleNamespace(guilds=[SimpleNamespace(id=555)])
        with patch.dict(os.environ, {"PATCH_NOTE_GUILD_ID": "", "GUILD_WEB_ENABLED": "1"}), \
                patch.object(P, "GUILD_ID", 0):
            self.assertEqual(P.patch_note_home_guild_id(), 555)
        with patch.dict(os.environ, {"PATCH_NOTE_GUILD_ID": "", "GUILD_WEB_ENABLED": "0"}), \
                patch.object(P, "GUILD_ID", 0):
            self.assertEqual(P.patch_note_home_guild_id(), 0)


class SiteApiTests(PatchNoteBase):
    def test_api_returns_saved_notes(self):
        import guild_web as G
        B.bot = FakeBot()
        asyncio.run(P.patch_note_publish(SAMPLE, title="2026.12.17 패치노트",
                                         source_url="https://discord.com/channels/1/2/10"))
        globals_ = {"GUILD_ID": HOME, "patch_note_list": P.patch_note_list}
        web = G.GuildWeb(Flask("patchnote-test"), SimpleNamespace(guilds=[]), globals_, testing=True)
        with web.app.test_client() as client:
            body = client.get("/guild/api/patch-notes").get_json()
        self.assertEqual(len(body["notes"]), 1)
        note = body["notes"][0]
        self.assertEqual(note["title"], "2026.12.17 패치노트")
        self.assertEqual(note["method"], "rule")
        self.assertTrue(note["highlights"])

    def test_api_is_empty_without_bot_feature(self):
        import guild_web as G
        web = G.GuildWeb(Flask("patchnote-empty"), SimpleNamespace(guilds=[]), {"GUILD_ID": HOME}, testing=True)
        with web.app.test_client() as client:
            self.assertEqual(client.get("/guild/api/patch-notes").get_json(), {"notes": []})


if __name__ == "__main__":
    unittest.main()
