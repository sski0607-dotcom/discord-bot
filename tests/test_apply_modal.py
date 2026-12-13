# -*- coding: utf-8 -*-
"""입장 인증 신청서 — 소속 길드 질문 제거 · 닉네임 형식 `[역할] 이름 / 마크닉`.

    python -m pytest tests/test_apply_modal.py -q

- ApplyModal 은 이름(또는 별명)과 마인크래프트 닉네임 두 칸만 묻는다(소속 길드 칸 없음).
- 제출 시 서버 닉네임은 `[역할] 이름 / 마크닉` 으로 바뀌고, 기존 `[역할]` 접두사는 유지된다.
- 검토 임베드에는 '희망 소속' 필드가 없고 footer 는 USER_ID / NICK 만 담는다.
- ReviewView 승인은 소속 없는 새 footer 면 '수습생', 예전 footer(|GUILD:영월)면 '영월 수습생',
  관리진이 직급을 고르면 그 직급을 쓴다.
"""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

os.environ.setdefault("DISCORD_TOKEN", "dummy-token")
os.environ.setdefault("MINIAPP_API_TOKEN", "test-token-0123456789abcdef0123456789")
os.environ.setdefault("GUILD_ID", "42")
os.environ.setdefault("GUILD_ADMIN_PIN", "7788")
os.environ.setdefault("WEB_SESSION_SECRET", "test-session-secret-0123456789abcdefghijklmn")

import bot as B  # noqa: E402
import discord  # noqa: E402

GUILD_ID = 42
REVIEW_CHANNEL_ID = B.WARN_LOG_CHANNEL_ID


# ---------------------------------------------------------------- 대역 객체
class FakePerms:
    def __init__(self, administrator=True):
        self.administrator = administrator
        self.manage_guild = False
        self.moderate_members = False
        self.kick_members = False


class FakeRole:
    def __init__(self, name):
        self.name = name
        self.mention = f"@{name}"


class FakeMember:
    def __init__(self, uid, display_name, perms=None):
        self.id = uid
        self.name = display_name
        self.display_name = display_name
        self.mention = f"<@{uid}>"
        self.bot = False
        self.guild_permissions = perms or FakePerms()
        self.nick = None
        self.edits = []
        self.dms = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)
        if "nick" in kwargs:
            self.nick = kwargs["nick"]

    async def send(self, content=None, **kwargs):
        self.dms.append(content)

    async def add_roles(self, *roles):
        self.roles_added = roles


class FakeChannel:
    def __init__(self, cid=REVIEW_CHANNEL_ID):
        self.id = cid
        self.sent = []

    async def send(self, content=None, embed=None, **kwargs):
        view = kwargs.get("view")
        self.sent.append({"content": content, "embed": embed, "view": view})
        return SimpleNamespace(id=len(self.sent))


class FakeMessage:
    def __init__(self, embed):
        self.embeds = [embed]
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


class FakeGuild:
    def __init__(self, gid=GUILD_ID, members=(), channel=None):
        self.id = gid
        self.name = "라스트 트래블러 : 월영 · 영월"
        self.icon = None
        self.members = list(members)
        self._channel = channel
        self.roles = []
        self.created_roles = []

    def get_channel(self, cid):
        if self._channel is not None and int(cid) == int(self._channel.id):
            return self._channel
        return None

    def get_member(self, uid):
        for member in self.members:
            if member.id == uid:
                return member
        return None

    async def fetch_member(self, uid):
        raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Member")

    async def create_role(self, name):
        role = FakeRole(name)
        self.created_roles.append(role)
        self.roles.append(role)
        return role


class FakeBot:
    def __init__(self, guild):
        self._guild = guild
        self.guilds = [guild]
        self.user = SimpleNamespace(id=999)

    def get_guild(self, gid):
        return self._guild if int(gid) == int(self._guild.id) else None

    async def fetch_channel(self, cid):
        return self._guild.get_channel(cid)


class FakeInteraction:
    def __init__(self, guild, user, message=None):
        self.guild = guild
        self.user = user
        self.channel = FakeChannel(cid=1234)
        self.message = message
        self.deferred = False
        self.followups = []
        self.response = SimpleNamespace(defer=self._defer)
        self.followup = SimpleNamespace(send=self._followup)

    async def _defer(self, **kwargs):
        self.deferred = True

    async def _followup(self, content=None, embed=None, **kwargs):
        self.followups.append(content if content is not None else embed)


def label_of(item):
    """TextInput 의 라벨 문구(2.7 에서 label 접근은 deprecated)."""
    return getattr(item, "_underlying", item).label


# ---------------------------------------------------------------- 1. 모달 입력
class TestApplyModalInputs(unittest.TestCase):
    def setUp(self):
        self.modal = B.ApplyModal()

    def test_has_only_name_and_mc_inputs(self):
        self.assertEqual(set(self.modal.__modal_children_items__), {"name", "mc_name"})
        self.assertIsInstance(self.modal.name, discord.ui.TextInput)
        self.assertIsInstance(self.modal.mc_name, discord.ui.TextInput)

    def test_no_guild_input_remains(self):
        labels = {name: label_of(item) for name, item in self.modal.__modal_children_items__.items()}
        self.assertFalse(hasattr(self.modal, "guild_name"))
        self.assertFalse(any("소속" in (label or "") for label in labels.values()))
        self.assertEqual(labels, {"name": "이름 (또는 별명)", "mc_name": "마인크래프트 닉네임"})


class ApplySubmitCase(unittest.TestCase):
    def submit(self, display_name="겨울달", name="쨈", mc="_s2_jammy"):
        member = FakeMember(7, display_name)
        channel = FakeChannel()
        guild = FakeGuild(members=[member], channel=channel)
        interaction = FakeInteraction(guild, member)
        self._real_bot = B.bot
        B.bot = FakeBot(guild)
        try:
            modal = B.ApplyModal()
            modal.name._value = name
            modal.mc_name._value = mc
            asyncio.run(modal.on_submit(interaction))
        finally:
            B.bot = self._real_bot
        self.assertEqual(len(channel.sent), 1, interaction.followups)
        return member, channel.sent[0], interaction

    @staticmethod
    def fields(embed):
        return {field.name: field.value for field in embed.fields}

    def footer(self, embed):
        return embed.footer.text


# ---------------------------------------------------------------- 2. 닉네임 형식
class TestApplySubmitNickname(ApplySubmitCase):
    def test_nick_without_prefix(self):
        member, sent, _ = self.submit()
        self.assertEqual(member.nick, "쨈 / _s2_jammy")
        self.assertEqual(self.fields(sent["embed"])["적용된 닉네임"], "`쨈 / _s2_jammy`")

    def test_keeps_existing_role_prefix(self):
        member, sent, _ = self.submit(display_name="[수습생] 겨울달")
        self.assertEqual(member.nick, "[수습생] 쨈 / _s2_jammy")
        self.assertEqual(self.fields(sent["embed"])["적용된 닉네임"], "`[수습생] 쨈 / _s2_jammy`")

    def test_keeps_long_prefix_and_truncates_to_32(self):
        member, _, _ = self.submit(display_name="[길드원] 겨울달", name="아주아주긴이름입니다", mc="_very_long_mc_name_here")
        self.assertEqual(member.nick, "[길드원] 아주아주긴이름입니다 / _very_long_mc")
        self.assertLessEqual(len(member.nick), 32)

    def test_values_are_stripped(self):
        member, _, _ = self.submit(name="  쨈  ", mc="  _s2_jammy ")
        self.assertEqual(member.nick, "쨈 / _s2_jammy")


# ---------------------------------------------------------------- 3. 검토 임베드
class TestApplyReviewEmbed(ApplySubmitCase):
    def test_no_guild_field_and_simple_footer(self):
        _, sent, _ = self.submit()
        embed = sent["embed"]
        names = [field.name for field in embed.fields]
        self.assertNotIn("희망 소속", names)
        self.assertEqual(names, ["신청자", "이름 / 별명", "마크 닉네임", "적용된 닉네임"])
        self.assertEqual(self.footer(embed), "USER_ID:7|NICK:쨈 / _s2_jammy")
        self.assertNotIn("GUILD:", self.footer(embed))
        self.assertIsInstance(sent["view"], B.ReviewView)

    def test_applicant_message_has_no_guild_question(self):
        _, _, interaction = self.submit()
        self.assertIn("인증 신청서가 관리자 채널로 전달되었습니다", interaction.followups[-1])


# ---------------------------------------------------------------- 4. 승인 처리
class ApproveCase(unittest.TestCase):
    def approve(self, footer, selected_role=None):
        applicant = FakeMember(7, "겨울달")
        approver = FakeMember(100, "달빛", perms=FakePerms(administrator=True))
        admin_channel = FakeChannel()
        guild = FakeGuild(members=[applicant, approver], channel=admin_channel)

        embed = discord.Embed(title="🛡️ [신규 길드원 인증 신청]", description="신청")
        embed.set_footer(text=footer)
        message = FakeMessage(embed)
        interaction = FakeInteraction(guild, approver, message=message)

        view = B.ReviewView()
        view.selected_role = selected_role
        asyncio.run(B.ReviewView.approve(view, interaction, None))
        return guild, applicant, approver, interaction, message

    @staticmethod
    def granted_role(embed):
        for field in embed.fields:
            if field.name == "부여된 직급":
                return field.value
        return None


class TestReviewApprove(ApproveCase):
    def test_new_footer_without_guild_defaults_to_plain_trainee(self):
        guild, applicant, _, _, message = self.approve("USER_ID:7|NICK:쨈 / _s2_jammy")
        self.assertEqual([role.name for role in guild.created_roles], ["수습생"])
        self.assertEqual(self.granted_role(message.edits[0]["embed"]), "@수습생")
        self.assertEqual(applicant.nick, "쨈 / _s2_jammy")
        self.assertIn("수습생", applicant.dms[-1])

    def test_old_footer_with_guild_still_works(self):
        guild, _, _, _, message = self.approve("USER_ID:7|NICK:겨울달 / _s2_jammy / 영월|GUILD:영월")
        self.assertEqual([role.name for role in guild.created_roles], ["영월 수습생"])
        self.assertEqual(self.granted_role(message.edits[0]["embed"]), "@영월 수습생")

    def test_selected_role_wins_over_defaults(self):
        guild, _, _, _, message = self.approve(
            "USER_ID:7|NICK:쨈 / _s2_jammy", selected_role="길드원")
        self.assertEqual([role.name for role in guild.created_roles], ["길드원"])
        self.assertEqual(self.granted_role(message.edits[0]["embed"]), "@길드원")


class TestRoleDropdownOptions(unittest.TestCase):
    """직급 드롭다운은 '수습생'·'길드원' 두 개만 남는다(길드별 접두사·커뮤니티 제거)."""

    def test_available_roles_are_only_trainee_and_member(self):
        self.assertEqual(B.AVAILABLE_ROLES, ["수습생", "길드원"])

    def test_dropdown_shows_exactly_two_options(self):
        select = B.RoleSelectDropdown()
        options = list(select.options)
        self.assertEqual([o.label for o in options], ["수습생", "길드원"])
        self.assertEqual([o.value for o in options], ["수습생", "길드원"])

    def test_no_guild_prefixed_or_community_option(self):
        joined = " ".join(B.AVAILABLE_ROLES)
        for unwanted in ("월영", "영월", "은월", "커뮤니티"):
            self.assertNotIn(unwanted, joined)

    def test_review_view_contains_the_role_dropdown(self):
        view = B.ReviewView()
        selects = [item for item in view.children if isinstance(item, B.RoleSelectDropdown)]
        self.assertEqual(len(selects), 1)
        self.assertEqual(selects[0].custom_id, "select_role_to_give")


if __name__ == "__main__":
    unittest.main()
