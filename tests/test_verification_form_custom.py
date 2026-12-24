# -*- coding: utf-8 -*-
"""인증 신청서 1·2번 질문 커스터마이징, 역할 접두사 토글, 공개 환영·인증 안내 문구 설정 검증.

    python -m unittest tests.test_verification_form_custom -v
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
from tests._db import use_fresh_db  # noqa: E402

GUILD_ID = 42
REVIEW_ID = 6001
WELCOME_ID = 5001


class FakeTextChannel(discord.TextChannel):
    def __init__(self, cid):  # noqa: D401 - 부모 생성자를 부르지 않는 대역
        self.id = cid
        self.sent = []

    @property
    def mention(self):
        return f"<#{self.id}>"

    async def send(self, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(id=7001, edit=self._noop_edit)

    async def _noop_edit(self, **kwargs):
        return None


class FakeReviewChannel(FakeTextChannel):
    def __init__(self, cid, guild):
        super().__init__(cid)
        self.guild = guild
        self.message = None

    def permissions_for(self, member):
        return SimpleNamespace(view_channel=True, send_messages=True, embed_links=True)

    async def fetch_message(self, mid):
        return self.message


class FakeApplicant(discord.Member):
    id = 0  # 부모의 읽기 전용 속성을 일반 값으로 덮는다
    nick = None

    def __init__(self, uid, display_name):
        self.id = uid
        self._display = display_name
        self.nick = None
        self.edits = []

    @property
    def display_name(self):
        return self.nick or self._display

    @property
    def mention(self):
        return f"<@{self.id}>"

    async def edit(self, **kwargs):
        self.edits.append(kwargs)
        self.nick = kwargs.get("nick")


class FakeFollowup:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append(content)


class FakeResponse:
    def __init__(self):
        self.sent = []
        self.edited = []
        self.modals = []
        self.deferred = []

    async def send_message(self, content=None, **kwargs):
        self.sent.append(content)

    async def edit_message(self, **kwargs):
        self.edited.append(kwargs)

    async def send_modal(self, modal):
        self.modals.append(modal)

    async def defer(self, **kwargs):
        self.deferred.append(kwargs)


class FakeStaff(discord.Member):
    """관리진 권한 검사(is_momo_admin)를 그대로 통과하는 대역."""
    id = 0
    bot = False
    roles = []
    display_name = "관리자"
    guild_permissions = SimpleNamespace(administrator=True, manage_guild=True)

    def __init__(self, uid, guild):
        self.id = uid
        self.guild = guild

    @property
    def mention(self):
        return f"<@{self.id}>"

    def __str__(self):
        return self.display_name


class FakeRole:
    def __init__(self, rid, name, position=1):
        self.id = rid
        self.name = name
        self.mention = f"<@&{rid}>"
        self.position = position
        self.managed = False
        important = (
            "administrator", "manage_guild", "manage_roles", "manage_channels", "manage_webhooks",
            "kick_members", "ban_members", "moderate_members", "manage_messages", "manage_nicknames",
            "manage_threads", "manage_events", "mention_everyone", "mute_members", "deafen_members",
            "move_members",
        )
        self.permissions = SimpleNamespace(**{name: False for name in important})

    def is_default(self):
        return False

    def __lt__(self, other):
        return self.position < other.position


class FakeGuild:
    def __init__(self, name="농사꾼 협회"):
        self.id = GUILD_ID
        self.name = name
        self.icon = None
        self.owner_id = 1
        self.members = []
        self.member_count = 2
        self.roles = {}
        self.channels = {}
        self.members_by_id = {}
        self.me = SimpleNamespace(
            guild_permissions=SimpleNamespace(manage_roles=True),
            top_role=FakeRole(0, "쨈미나이", 10),
        )

    def get_role(self, rid):
        return self.roles.get(int(rid))

    def get_channel(self, cid):
        return self.channels.get(int(cid))

    def get_member(self, uid):
        return self.members_by_id.get(int(uid))

    async def fetch_member(self, uid):
        return self.members_by_id.get(int(uid))


class FakeTarget:
    def __init__(self, guild, uid=888, display_name="newbie"):
        self.id = uid
        self.bot = False
        self.guild = guild
        self.display_name = display_name
        self.name = display_name
        self.mention = f"<@{uid}>"
        self.roles = []
        self.added_roles = []
        self.nick_edits = []
        self.dms = []

    async def add_roles(self, role, reason=None):
        self.added_roles.append(role)

    async def edit(self, **kwargs):
        self.nick_edits.append(kwargs)

    async def send(self, content=None, **kwargs):
        self.dms.append(content)


class FakeMessage:
    def __init__(self, embed, mid=7001):
        self.id = mid
        self.embeds = [embed]
        self.components = [object()]
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)
        if kwargs.get("embed") is not None:
            self.embeds = [kwargs["embed"]]


class FakeInteraction:
    def __init__(self, guild, user):
        self.guild = guild
        self.user = user
        self.response = FakeResponse()
        self.followup = FakeFollowup()


def make_review_guild():
    guild = FakeGuild()
    review = FakeReviewChannel(REVIEW_ID, guild)
    guild.channels[REVIEW_ID] = review
    return guild, review


def submit_modal(modal, guild, user, values):
    """values: [(field_number, value)] — 모달의 질문 번호(1~5)에 맞춰 값을 채워 제출한다."""
    for field, text_input in modal.field_inputs:
        if field["number"] in values:
            text_input._value = values[field["number"]]
    followup = FakeFollowup()

    async def defer(**kwargs):
        return None

    interaction = SimpleNamespace(
        guild=guild, user=user, followup=followup,
        response=SimpleNamespace(defer=defer),
    )
    asyncio.run(modal.on_submit(interaction))
    return followup.sent[-1]


class VerificationFormDefaultsTest(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)

    def test_default_fields_preserve_legacy_form(self):
        fields = B.momo_get_verification_form_fields(GUILD_ID)
        self.assertEqual([f["number"] for f in fields], [1, 2, 3, 4, 5])
        one, two, three, four, five = fields
        self.assertEqual(one["label"], "이름 (또는 별명)")
        self.assertEqual(two["label"], "게임 닉네임")
        for field in (one, two, three):
            self.assertTrue(field["enabled"])
            self.assertTrue(field["required"])
            self.assertTrue(field["include_in_nickname"])
        self.assertFalse(four["enabled"])
        self.assertFalse(five["enabled"])
        self.assertTrue(B.momo_verification_role_prefix_enabled(GUILD_ID))

    def test_default_modal_has_legacy_questions(self):
        modal = B.ApplyModal(GUILD_ID)
        self.assertEqual(
            [item.label for item in modal.children],
            ["이름 (또는 별명)", "게임 닉네임", "소속 또는 활동 분야"],
        )
        self.assertIs(modal.name_input, modal.children[0])
        self.assertIs(modal.mc_name_input, modal.children[1])

    def test_default_submit_keeps_prefix_and_slash_format(self):
        guild, review = make_review_guild()
        B.set_guild_setting(GUILD_ID, "verify_admin_channel_id", REVIEW_ID)
        modal = B.ApplyModal(GUILD_ID)
        user = FakeApplicant(888, "[월영] newbie")
        reply = submit_modal(modal, guild, user, {1: "쨈", 2: "JamMain", 3: "지인 추천"})
        self.assertEqual(user.nick, "[월영] 쨈 / JamMain / 지인 추천")
        self.assertIn("변경되었습니다", reply)
        self.assertEqual(len(review.sent), 1)
        embed = review.sent[0]["embed"]
        field_names = [field.name for field in embed.fields]
        self.assertIn("이름 (또는 별명)", field_names)
        self.assertIn("게임 닉네임", field_names)
        self.assertIn("소속 또는 활동 분야", field_names)
        self.assertEqual(embed.footer.text, "USER_ID:888|NICK:[월영] 쨈 / JamMain / 지인 추천")

    def test_default_welcome_embed_matches_old_texts(self):
        guild = FakeGuild(name="라스트 트래블러 : 월영 · 영월")
        embed = B.create_welcome_embed(guild)
        self.assertEqual(embed.title, "라스트 트래블러 : 월영 · 영월 | 환영합니다")
        self.assertEqual(
            embed.description,
            "**라스트 트래블러 : 월영 · 영월에 오신 것을 환영합니다!**\n\n"
            "함께 활동해 주셔서 감사합니다.\n\n"
            "아래 인증 신청 버튼을 눌러 안내에 따라 신청해 주세요.\n"
            "관리자가 신청 내용을 확인한 뒤 역할을 부여합니다.",
        )
        self.assertEqual(embed.footer.text, "라스트 트래블러 : 월영 · 영월 | 인증 안내")


class VerificationFormCustomizeTest(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        self.guild, self.review = make_review_guild()
        self.staff = FakeStaff(900, self.guild)
        B.set_guild_setting(GUILD_ID, "verify_admin_channel_id", REVIEW_ID)
        B.set_guild_setting(GUILD_ID, "guild_member_role_ids", [1001])
        self.role = FakeRole(1001, "농사꾼", position=1)
        self.guild.roles[self.role.id] = self.role

    def configure_farming_server(self):
        """1번 제목을 '불릴 이름'으로 바꾸고, 2번·3번 질문을 끄고, 역할 접두사도 끈다."""
        modal = B.VerificationQuestionEditModal(self.staff.id, GUILD_ID, 0)
        modal.label_input._value = "불릴 이름"
        modal.placeholder_input._value = "예: 순이"
        interaction = FakeInteraction(self.guild, self.staff)
        asyncio.run(modal.on_submit(interaction))
        self.assertIsNone(interaction.response.sent[-1])  # 성공 시에는 임베드만 보내므로 content 없음
        self.assertEqual(B.momo_get_verification_form_fields(GUILD_ID)[0]["label"], "불릴 이름")

        for index in (1, 2):  # 2번(인덱스 1), 3번(인덱스 2) 질문 끄기
            view = B.VerificationFormSettingsView(self.staff.id, GUILD_ID, index)
            asyncio.run(view.toggle_enabled(FakeInteraction(self.guild, self.staff)))

        view = B.VerificationFormSettingsView(self.staff.id, GUILD_ID, 0)
        asyncio.run(view.toggle_role_prefix(FakeInteraction(self.guild, self.staff)))

    def test_question_edit_modal_updates_first_question_title_and_placeholder(self):
        modal = B.VerificationQuestionEditModal(self.staff.id, GUILD_ID, 0)
        modal.label_input._value = "불릴 이름"
        modal.placeholder_input._value = "예: 순이"
        interaction = FakeInteraction(self.guild, self.staff)
        asyncio.run(modal.on_submit(interaction))
        fields = B.momo_get_verification_form_fields(GUILD_ID)
        self.assertEqual(fields[0]["label"], "불릴 이름")
        self.assertEqual(fields[0]["placeholder"], "예: 순이")
        # 2번 질문은 그대로 기본값
        self.assertEqual(fields[1]["label"], "게임 닉네임")
        self.assertTrue(fields[1]["enabled"])

    def test_second_and_third_question_toggles_and_prefix_toggle(self):
        view = B.VerificationFormSettingsView(self.staff.id, GUILD_ID, 1)
        asyncio.run(view.toggle_enabled(FakeInteraction(self.guild, self.staff)))
        fields = B.momo_get_verification_form_fields(GUILD_ID)
        self.assertFalse(fields[1]["enabled"])

        view = B.VerificationFormSettingsView(self.staff.id, GUILD_ID, 2)
        asyncio.run(view.toggle_enabled(FakeInteraction(self.guild, self.staff)))
        self.assertFalse(B.momo_get_verification_form_fields(GUILD_ID)[2]["enabled"])

        view = B.VerificationFormSettingsView(self.staff.id, GUILD_ID, 0)
        asyncio.run(view.toggle_role_prefix(FakeInteraction(self.guild, self.staff)))
        self.assertFalse(B.momo_verification_role_prefix_enabled(GUILD_ID))
        # 1번 질문은 항상 사용·필수
        self.assertTrue(B.momo_get_verification_form_fields(GUILD_ID)[0]["enabled"])
        self.assertTrue(B.momo_get_verification_form_fields(GUILD_ID)[0]["required"])

    def test_first_question_cannot_be_disabled(self):
        view = B.VerificationFormSettingsView(self.staff.id, GUILD_ID, 0)
        interaction = FakeInteraction(self.guild, self.staff)
        asyncio.run(view.toggle_enabled(interaction))
        self.assertTrue(B.momo_get_verification_form_fields(GUILD_ID)[0]["enabled"])
        self.assertIn("1번 질문은 항상 사용", interaction.response.sent[-1])

    def test_farming_server_modal_asks_only_pet_name_and_applies_it(self):
        self.configure_farming_server()
        modal = B.ApplyModal(GUILD_ID)
        self.assertEqual(len(modal.children), 1)
        self.assertEqual(modal.children[0].label, "불릴 이름")
        self.assertIsNone(modal.mc_name_input)
        self.assertEqual(modal.custom_inputs, [])

        user = FakeApplicant(888, "[수습생] newbie")
        reply = submit_modal(modal, self.guild, user, {1: "순이"})
        self.assertEqual(user.nick, "순이")  # [역할] 접두사·' / ' 없이 이름 그대로
        self.assertIn("변경되었습니다", reply)
        embed = self.review.sent[-1]["embed"]
        field_names = [field.name for field in embed.fields]
        self.assertEqual(field_names[0], "신청자")
        self.assertEqual(field_names[1], "불릴 이름")
        self.assertEqual(embed.fields[1].value, "순이")
        self.assertNotIn("게임 닉네임", field_names)
        self.assertEqual(embed.footer.text, "USER_ID:888|NICK:순이")

    def test_second_question_include_off_excludes_it_from_nickname(self):
        main = B.momo_get_verification_form_main_questions(GUILD_ID)
        main[0]["label"] = "불릴 이름"
        main[1]["include_in_nickname"] = False
        B.momo_save_verification_form_main_questions(GUILD_ID, main)
        extra = B.momo_get_verification_form_questions(GUILD_ID)
        extra[0]["include_in_nickname"] = False
        B.momo_save_verification_form_questions(GUILD_ID, extra)
        B.set_verification_role_prefix_enabled(GUILD_ID, False)

        modal = B.ApplyModal(GUILD_ID)
        self.assertEqual([item.label for item in modal.children], ["불릴 이름", "게임 닉네임", "소속 또는 활동 분야"])
        user = FakeApplicant(889, "[농사꾼] newbie")
        submit_modal(modal, self.guild, user, {1: "순이", 2: "SoonE", 3: "밭"})
        self.assertEqual(user.nick, "순이")

    def test_prefix_on_with_second_disabled_keeps_prefix_and_third(self):
        main = B.momo_get_verification_form_main_questions(GUILD_ID)
        main[0]["label"] = "불릴 이름"
        main[1]["enabled"] = False
        B.momo_save_verification_form_main_questions(GUILD_ID, main)
        user = FakeApplicant(890, "[월영] newbie")
        modal = B.ApplyModal(GUILD_ID)
        self.assertEqual([item.label for item in modal.children], ["불릴 이름", "소속 또는 활동 분야"])
        submit_modal(modal, self.guild, user, {1: "순이", 3: "밭"})
        self.assertEqual(user.nick, "[월영] 순이 / 밭")

    def test_all_include_off_falls_back_to_first_answer(self):
        main = B.momo_get_verification_form_main_questions(GUILD_ID)
        main[0]["include_in_nickname"] = False
        main[1]["include_in_nickname"] = False
        B.momo_save_verification_form_main_questions(GUILD_ID, main)
        extra = B.momo_get_verification_form_questions(GUILD_ID)
        extra[0]["include_in_nickname"] = False
        B.momo_save_verification_form_questions(GUILD_ID, extra)
        B.set_verification_role_prefix_enabled(GUILD_ID, False)
        user = FakeApplicant(891, "newbie")
        modal = B.ApplyModal(GUILD_ID)
        submit_modal(modal, self.guild, user, {1: "순이", 2: "SoonE", 3: "밭"})
        self.assertEqual(user.nick, "순이")

    def test_approve_after_second_disabled_applies_clean_nickname(self):
        self.configure_farming_server()
        modal = B.ApplyModal(GUILD_ID)
        user = FakeApplicant(888, "[수습생] newbie")
        submit_modal(modal, self.guild, user, {1: "순이"})
        sent = self.review.sent[-1]
        embed = sent["embed"]
        view = sent["view"]
        message = FakeMessage(embed, mid=7301)
        self.review.message = message

        B.set_guild_setting(GUILD_ID, f"review_role_selection:{message.id}", self.role.id)
        target = FakeTarget(self.guild, uid=888, display_name="[수습생] newbie")
        self.guild.members_by_id[888] = target
        interaction = SimpleNamespace(
            response=FakeResponse(),
            followup=FakeFollowup(),
            user=self.staff,
            guild=self.guild,
            channel=self.review,
            message=message,
        )
        asyncio.run(view.approve.callback(interaction))

        self.assertEqual([r.id for r in target.added_roles], [self.role.id])
        self.assertEqual(target.nick_edits[-1]["nick"], "순이")
        self.assertIn("인증 승인 처리가 완료되었습니다", interaction.followup.sent[-1])
        self.assertIsNone(message.edits[-1]["view"])
        self.assertEqual(message.edits[-1]["embed"].title, "🛡️ [인증 신청 - 승인 완료]")


class WelcomeChannelTemplateTest(unittest.TestCase):
    def setUp(self):
        use_fresh_db(B)
        self.guild, self.review = make_review_guild()
        self.staff = FakeStaff(900, self.guild)
        self.welcome = FakeTextChannel(WELCOME_ID)
        self.welcome.guild = self.guild
        self.guild.channels[WELCOME_ID] = self.welcome
        B.set_guild_setting(GUILD_ID, "welcome_channel_id", WELCOME_ID)
        self.member = FakeTarget(self.guild, uid=777, display_name="새멤버")
        self.member.name = "newbie"

    def save_template(self, title, description, footer):
        modal = B.MomoWelcomeChannelEditModal(self.staff.id, GUILD_ID)
        modal.title_input._value = title
        modal.description_input._value = description
        modal.footer_input._value = footer
        interaction = FakeInteraction(self.guild, self.staff)
        asyncio.run(modal.on_submit(interaction))
        return interaction

    def test_custom_template_is_rendered_with_variables(self):
        interaction = self.save_template(
            "{server} 입장 안내",
            "안녕 {mention} ({user} / {username})! {guild} · 인원 {member_count}",
            "{server} 전용",
        )
        self.assertIsNone(interaction.response.sent[-1])  # 성공 시에는 임베드만 보내므로 content 없음
        embed = B.create_welcome_embed(self.guild, self.member)
        self.assertEqual(embed.title, "농사꾼 협회 입장 안내")
        self.assertEqual(embed.description, "안녕 <@777> (새멤버 / newbie)! 농사꾼 협회 · 인원 2")
        self.assertEqual(embed.footer.text, "농사꾼 협회 전용")

    def test_custom_template_used_for_join_verification_message(self):
        self.save_template("{server} 환영!", "{mention} 님 반가워요", "")
        ok = asyncio.run(B.send_join_verification_message(self.member))
        self.assertTrue(ok)
        sent = self.welcome.sent[-1]
        self.assertEqual(sent["embed"].title, "농사꾼 협회 환영!")
        self.assertEqual(sent["embed"].description, "<@777> 님 반가워요")
        self.assertIsNone(sent["embed"].footer.text)  # 빈 푸터는 설정하지 않는다
        self.assertIsInstance(sent["view"], B.ApplyView)
        self.assertEqual(sent["content"], "<@777>")

    def test_resend_command_uses_custom_template(self):
        self.save_template("{server} 다시 안내", "{user} 님 인증 신청해 주세요", "푸터")
        interaction = SimpleNamespace(guild=self.guild, user=self.staff, response=FakeResponse(), followup=FakeFollowup())
        asyncio.run(B.resend_join_verification.callback(interaction, self.member, None))
        sent = self.welcome.sent[-1]
        self.assertEqual(sent["embed"].title, "농사꾼 협회 다시 안내")
        self.assertEqual(sent["embed"].description, "새멤버 님 인증 신청해 주세요")
        self.assertEqual(sent["embed"].footer.text, "푸터")

    def test_unknown_variable_is_rejected(self):
        interaction = self.save_template("{server} 안내", "{unknown_var} 안녕", "")
        self.assertIn("지원하지 않는 변수", interaction.response.sent[-1])
        # 저장되지 않아 기본 문구가 유지된다
        embed = B.create_welcome_embed(self.guild)
        self.assertEqual(embed.title, "농사꾼 협회 | 환영합니다")

    def test_empty_title_or_description_is_rejected(self):
        interaction = self.save_template("", "본문", "")
        self.assertIn("비워둘 수 없습니다", interaction.response.sent[-1])
        interaction = self.save_template("제목", "   ", "")
        self.assertIn("비워둘 수 없습니다", interaction.response.sent[-1])

    def test_reset_restores_default_texts(self):
        self.save_template("바뀐 제목", "바뀐 본문", "바뀐 푸터")
        view = B.MomoWelcomeChannelSettingsView(self.staff.id, GUILD_ID)
        interaction = FakeInteraction(self.guild, self.staff)
        asyncio.run(view.reset_template.callback(interaction))
        embed = B.create_welcome_embed(self.guild)
        self.assertEqual(embed.title, "농사꾼 협회 | 환영합니다")
        self.assertIn("환영합니다", embed.description)
        self.assertEqual(embed.footer.text, "농사꾼 협회 | 인증 안내")

    def test_message_settings_home_has_channel_welcome_entry(self):
        home = B.MomoMessageSettingsHomeView(self.staff.id, GUILD_ID)
        embed = home.make_embed(self.guild)
        field_names = [field.name for field in embed.fields]
        self.assertIn("👋 공개 환영·인증 안내", field_names)

        view = B.MomoWelcomeChannelSettingsView(self.staff.id, GUILD_ID)
        view_embed = view.make_embed(self.guild)
        self.assertEqual(view_embed.title, "👋 공개 환영·인증 안내")
        names = [field.name for field in view_embed.fields]
        self.assertIn("제목", names)
        self.assertIn("본문", names)
        self.assertIn("푸터", names)


if __name__ == "__main__":
    unittest.main()
