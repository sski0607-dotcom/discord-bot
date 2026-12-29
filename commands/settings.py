"""쨈미나이 서버 설정 센터 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

import guild_tax

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from commands.scrim import (  # noqa: F401
        SCRIM_PANELS,
        deploy_scrim_panel,
        scrim_games_for,
    )
    from commands.loadout import (  # noqa: F401
        LOADOUT_JOBS_SETTING_KEY,
        LOADOUT_MAX_ITEMS,
        LOADOUT_WEAPONS_SETTING_KEY,
        deploy_loadout_panel,
        loadout_jobs,
        loadout_weapons,
        parse_loadout_names,
        reset_loadout_lists,
        set_loadout_lists,
    )
    from commands.tax import (  # noqa: F401
        TAX_PANEL_SETTING_KEY,
        TAX_REVIEW_SETTING_KEY,
        TAX_ROLE_SETTING_KEY,
        TAX_MERCHANT_ROLE_SETTING_KEY,
        POTION_PANEL_SETTING_KEY,
        deploy_potion_panel,
        deploy_tax_panel,
        sync_tax_members,
    )
    from commands.ticket import (  # noqa: F401
        TicketSettingsView,
    )
    from commands.voice import (  # noqa: F401
        _jtc_lock,
        update_voice_channel_members,
    )
    from commands.vacation import (  # noqa: F401
        VACATION_APPROVAL_SETTING_KEY,
        _find_vacation_notice_channel,
    )
    from features.database import (  # noqa: F401
        update_member_counter,
    )
    from momo_app import (  # noqa: F401
        _configured_role_ids,
    )

__all__ = [
    'SETTINGS_TEXT_CHANNELS',
    'SETTINGS_VOICE_CHANNELS',
    'SETTINGS_ROLE_OPTIONS',
    'SETTINGS_COMMAND_GROUPS',
    'refresh_broadcast_voice_channels',
    '_settings_channel_label',
    '_settings_category_label',
    '_settings_role_label',
    '_settings_command_channel_label',
    'build_settings_dashboard_embed',
    'SettingsBaseView',
    'VerificationQuestionSelect',
    'VerificationQuestionEditModal',
    'VerificationFormSettingsView',
    'SettingsHomeView',
    'SettingsServerCategoryView',
    'SettingsMemberCategoryView',
    'SettingsOperationsCategoryView',
    'MomoMessageTemplateModal',
    'MomoMessageSettingsHomeView',
    'MomoMessageTemplateSettingsView',
    'MomoWelcomeChannelEditModal',
    'MomoWelcomeChannelSettingsView',
    'ChannelSettingsMenuView',
    'ChannelFieldSelect',
    'ChannelSettingsView',
    'RoleFieldSelect',
    'RoleSettingsView',
    'CommandChannelFieldSelect',
    'CommandChannelSettingsView',
    'momo_policy_embed',
    'MomoPolicyModal',
    'MomoPolicyView',
    'VacationSettingsView',
    'ScrimPanelChannelSelect',
    'ScrimPanelSettingsView',
    'LoadoutListModal',
    'LoadoutPanelChannelSelect',
    'LoadoutSettingsView',
    'TaxChannelSelect',
    'TaxRoleSelect',
    'TaxSettingsView',
    'MomoFeatureSelect',
    'MomoFeatureView',
    'MOMO_SETUP_ROLE_NAMES',
    'MOMO_SETUP_TEXT',
    'MOMO_SETUP_VOICE',
    'momo_setup_embed',
    'momo_create_missing_setup',
    'MomoSetupView',
    'settings_dashboard',
]


# =====================================================================
# 기능 코드: 서버 설정 센터 버튼·모달·헬퍼
# =====================================================================









# --- ⚙️ MOMO 서버별 설정 센터 (/설정 단일 명령어) ---
SETTINGS_TEXT_CHANNELS = {
    "error_log_channel_id": "오류 로그 채널",
    "member_log_channel_id": "멤버 로그 채널",
    "management_log_channel_id": "관리 로그 채널",
    "command_log_channel_id": "명령어 로그 채널",
    "voice_activity_log_channel_id": "통화 로그 채널",
    "chat_log_channel_id": "채팅 로그 채널",
    "announcement_channel_id": "공지 채널",
    "voice_notice_channel_id": "통화 결산 채널",
    "welcome_channel_id": "인증 안내 채널",
    "verify_admin_channel_id": "인증 관리 채널",
    "probation_alert_channel_id": "승급 알림 채널",
}

SETTINGS_VOICE_CHANNELS = {
    "afk_voice_channel_id": "잠수방 채널",
    BROADCAST_VOICE_KEY: "방송방 (헤드셋 꺼도 시간 인정)",
    "jtc_trigger_channel_id": "임시 통화방 생성 채널",
    "member_counter_channel_id": "인원수 채널",
}
SETTINGS_ROLE_OPTIONS = {
    "staff_role_ids": ("관리진 역할", "서버 운영 및 관리 기능을 담당하는 역할입니다."),
    "guild_member_role_ids": ("길드원 역할", "정식 길드원 및 통화시간 집계 대상입니다."),
    "probation_role_ids": ("수습생 역할", "수습생 및 통화시간 집계 대상입니다."),
    "community_role_ids": ("커뮤니티 역할", "통화시간 집계 의무가 없는 일반 이용자입니다."),
}

SETTINGS_COMMAND_GROUPS = {
    "통화시간": ["통화시간"],
    "경고확인": ["경고확인"],
    "장부": ["장부등록", "장부목록", "장부완료", "장부삭제"],
    "휴가신청": ["휴가신청"],
}


async def refresh_broadcast_voice_channels(guild: discord.Guild, *channel_ids) -> None:
    """방송방을 바꾸거나 해제했을 때, 이미 들어와 있는 사람의 측정 상태를 바로 다시 계산한다."""
    for channel_id in {int(raw) for raw in channel_ids if raw}:
        channel = guild.get_channel(channel_id)
        if isinstance(channel, discord.VoiceChannel):
            await update_voice_channel_members(channel)


def _settings_channel_label(guild: discord.Guild, key: str) -> str:
    channel_id = get_guild_setting(guild.id, key)
    if not channel_id:
        return "미설정 (인증 관리 채널로 전송)" if key == "probation_alert_channel_id" else "미설정"
    channel = guild.get_channel(int(channel_id))
    return channel.mention if channel else f"<#{int(channel_id)}> (접근 불가)"


def _settings_category_label(guild: discord.Guild, key: str) -> str:
    raw = get_guild_setting(guild.id, key)
    if not raw:
        return "미설정"
    channel = guild.get_channel(int(raw))
    return channel.name if isinstance(channel, discord.CategoryChannel) else f"카테고리 ID: {raw} (접근 불가)"


def _settings_role_label(guild: discord.Guild, key: str) -> str:
    role_ids = get_guild_setting(guild.id, key, []) or []
    mentions = []
    for role_id in role_ids:
        try:
            role_id = int(role_id)
        except (TypeError, ValueError):
            continue
        role = guild.get_role(role_id)
        mentions.append(role.mention if role else f"<@&{role_id}>")
    if not mentions:
        return "미설정"
    visible = mentions[:15]
    if len(mentions) > len(visible):
        visible.append(f"외 {len(mentions) - len(visible)}개")
    return ", ".join(visible)


def _settings_command_channel_label(guild: discord.Guild, group_name: str) -> str:
    rules = get_guild_setting(guild.id, "command_channel_rules", {}) or {}
    command_names = SETTINGS_COMMAND_GROUPS[group_name]
    channel_ids = set()
    for command_name in command_names:
        raw_channel_id = rules.get(command_name)
        if not raw_channel_id:
            continue
        try:
            channel_ids.add(int(raw_channel_id))
        except (TypeError, ValueError):
            continue
    if not channel_ids:
        return "미설정"
    labels = []
    for channel_id in sorted(channel_ids):
        channel = guild.get_channel(channel_id)
        labels.append(channel.mention if channel else f"<#{channel_id}>")
    return ", ".join(labels)


def build_settings_dashboard_embed(guild: discord.Guild, notice: Optional[str] = None) -> discord.Embed:
    embed = discord.Embed(
        title=f"⚙️ {guild.name} · 쨈미나이 설정 센터",
        description="설정을 4개 영역으로 나누어 관리합니다.\n서버 구성 · 가입/인증 · 티켓 관리 · 운영/기능\n변경 사항은 이 서버에만 저장됩니다.",
        color=MOMO_THEME_COLOR,
    )
    text_lines = [f"**{label}:** {_settings_channel_label(guild, key)}" for key, label in SETTINGS_TEXT_CHANNELS.items()]
    voice_lines = [f"**{label}:** {_settings_channel_label(guild, key)}" for key, label in SETTINGS_VOICE_CHANNELS.items()]
    role_lines = [f"**{label}:** {_settings_role_label(guild, key)}" for key, (label, _) in SETTINGS_ROLE_OPTIONS.items()]
    command_lines = [f"**{name}:** {_settings_command_channel_label(guild, name)}" for name in SETTINGS_COMMAND_GROUPS]
    message_lines = [
        f"**가입 환영 DM:** {'서버별 문구' if get_guild_setting(guild.id, 'welcome_dm_template') else '기본 문구'}",
        f"**승급 축하 DM:** {'서버별 문구' if get_guild_setting(guild.id, 'promotion_dm_template') else '기본 문구'}",
    ]
    add_chunked_fields(embed, "💬 텍스트 채널", text_lines)
    add_chunked_fields(embed, "🔊 음성 채널", voice_lines)
    add_chunked_fields(embed, "🏷️ 역할", role_lines)
    add_chunked_fields(embed, "⌨️ 명령어 전용 채널", command_lines)
    add_chunked_fields(embed, "✉️ 메시지 설정", message_lines)
    form_fields = momo_get_verification_form_fields(guild.id)
    form_lines = []
    for field in form_fields:
        flags = ["사용" if field["enabled"] else "미사용"]
        if field["enabled"] and field["include_in_nickname"]:
            flags.append("닉네임 반영")
        form_lines.append(f"**{field['number']}번:** {field['label']} ({', '.join(flags)})")
    form_lines.append(
        f"**역할 접두사:** {'유지' if momo_verification_role_prefix_enabled(guild.id) else '사용 안 함'}"
    )
    add_chunked_fields(embed, "📝 인증 신청서", form_lines)
    ticket_lines = [
        f"**티켓 패널 채널:** {_settings_channel_label(guild, 'ticket_panel_channel_id')}",
        f"**티켓 카테고리:** {_settings_category_label(guild, 'ticket_category_id')}",
        f"**티켓 로그 채널:** {_settings_channel_label(guild, 'ticket_log_channel_id')}",
        f"**티켓 관리 역할:** {_settings_role_label(guild, 'ticket_staff_role_ids') if get_guild_setting(guild.id, 'ticket_staff_role_ids') else '관리진 역할 사용'}",
    ]
    add_chunked_fields(embed, "🎫 티켓 설정", ticket_lines)
    if notice:
        embed.add_field(name="최근 작업", value=notice, inline=False)
    embed.set_footer(text="쨈미나이 · 설정은 서버별로 독립 저장됩니다.")
    return embed


class SettingsBaseView(discord.ui.View):
    def __init__(self, owner_id: int, guild_id: int, *, timeout: float = 300):
        super().__init__(timeout=timeout)
        self.owner_id = int(owner_id)
        self.guild_id = int(guild_id)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("이 설정 화면을 실행한 관리자만 조작할 수 있습니다.", ephemeral=True)
            return False
        if not interaction.guild or interaction.guild.id != self.guild_id:
            await interaction.response.send_message("이 설정 화면은 처음 실행한 서버에서만 사용할 수 있습니다.", ephemeral=True)
            return False
        if not is_momo_admin(interaction.user):
            await interaction.response.send_message("서버 관리자 또는 관리 권한이 있는 멤버만 설정할 수 있습니다.", ephemeral=True)
            return False
        return True

    async def show_home(self, interaction: discord.Interaction, notice: Optional[str] = None):
        view = SettingsHomeView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(
            embed=build_settings_dashboard_embed(interaction.guild, notice),
            view=view,
        )


def _save_verification_field(guild_id: int, field: dict):
    """선택한 질문 한 개를 1·2번(기본) 또는 3~5번(추가) 저장소에 반영한다."""
    if field.get("kind") == "main":
        main = momo_get_verification_form_main_questions(guild_id)
        main[field["index"]] = field
        momo_save_verification_form_main_questions(guild_id, main)
    else:
        extra = momo_get_verification_form_questions(guild_id)
        extra[field["index"]] = field
        momo_save_verification_form_questions(guild_id, extra)


class VerificationQuestionSelect(discord.ui.Select):
    def __init__(self, parent_view):
        self.parent_view = parent_view
        fields = momo_get_verification_form_fields(parent_view.guild_id)
        options = [
            discord.SelectOption(
                label=f"{field['number']}번 질문",
                description=field["label"][:100],
                value=str(index),
                default=index == parent_view.selected_index,
            )
            for index, field in enumerate(fields)
        ]
        super().__init__(
            placeholder="수정할 질문을 선택하세요.",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        self.parent_view.selected_index = int(self.values[0])
        for option in self.options:
            option.default = option.value == str(self.parent_view.selected_index)
        self.parent_view.refresh_controls()
        await interaction.response.edit_message(
            embed=self.parent_view.make_embed(interaction.guild),
            view=self.parent_view,
        )


class VerificationQuestionEditModal(discord.ui.Modal):
    def __init__(self, owner_id: int, guild_id: int, question_index: int):
        self.owner_id = int(owner_id)
        self.guild_id = int(guild_id)
        self.question_index = int(question_index)
        question = momo_get_verification_form_fields(self.guild_id)[self.question_index]
        super().__init__(title=f"{question['number']}번 질문 수정", timeout=300)
        self.label_input = discord.ui.TextInput(
            label="질문 제목 (최대 45자)",
            default=question["label"],
            required=True,
            max_length=45,
        )
        self.placeholder_input = discord.ui.TextInput(
            label="입력 안내 문구 (최대 100자)",
            default=question["placeholder"],
            required=False,
            max_length=100,
        )
        self.add_item(self.label_input)
        self.add_item(self.placeholder_input)

    async def on_submit(self, interaction: discord.Interaction):
        if (
            interaction.user.id != self.owner_id
            or not interaction.guild
            or interaction.guild.id != self.guild_id
            or not is_momo_admin(interaction.user)
        ):
            await interaction.response.send_message(
                "❌ 인증 신청서 설정을 변경할 권한이 없습니다.",
                ephemeral=True,
            )
            return

        label = self.label_input.value.strip().replace("\n", " ").replace("\r", " ")
        placeholder = self.placeholder_input.value.strip().replace("\n", " ").replace("\r", " ") or "답변을 입력해 주세요."
        if not label:
            await interaction.response.send_message("❌ 질문 제목은 비워둘 수 없습니다.", ephemeral=True)
            return

        fields = momo_get_verification_form_fields(self.guild_id)
        field = fields[self.question_index]
        nickname_notice = ""
        if field["kind"] == "extra" and field["number"] == 3 and label != field["label"]:
            # 3번 질문의 의미가 바뀌면 기존 소속 답변이 닉네임에 붙지 않도록 기본 반영을 해제한다.
            field["include_in_nickname"] = False
            nickname_notice = "\n3번 질문 제목이 변경되어 닉네임 반영을 자동 해제했습니다. 필요하면 설정에서 다시 켤 수 있습니다."

        field["label"] = label[:45]
        field["placeholder"] = placeholder[:100]
        _save_verification_field(self.guild_id, field)

        view = VerificationFormSettingsView(self.owner_id, self.guild_id, self.question_index)
        await interaction.response.send_message(
            embed=view.make_embed(
                interaction.guild,
                notice=f"✅ {field['number']}번 질문을 저장했습니다.{nickname_notice}",
            ),
            view=view,
            ephemeral=True,
        )


class VerificationFormSettingsView(SettingsBaseView):
    def __init__(self, owner_id: int, guild_id: int, selected_index: int = 0):
        super().__init__(owner_id, guild_id)
        self.selected_index = max(0, min(4, int(selected_index)))
        self.question_select = VerificationQuestionSelect(self)
        self.add_item(self.question_select)

        self.edit_button = discord.ui.Button(
            label="질문 수정",
            emoji="📝",
            style=discord.ButtonStyle.primary,
            row=1,
        )
        self.edit_button.callback = self.edit_question
        self.add_item(self.edit_button)

        self.toggle_enabled_button = discord.ui.Button(
            label="질문 사용",
            emoji="➕",
            style=discord.ButtonStyle.secondary,
            row=1,
        )
        self.toggle_enabled_button.callback = self.toggle_enabled
        self.add_item(self.toggle_enabled_button)

        self.toggle_required_button = discord.ui.Button(
            label="필수 응답 전환",
            emoji="📌",
            style=discord.ButtonStyle.secondary,
            row=2,
        )
        self.toggle_required_button.callback = self.toggle_required
        self.add_item(self.toggle_required_button)

        self.toggle_nickname_button = discord.ui.Button(
            label="닉네임 반영 전환",
            emoji="🏷️",
            style=discord.ButtonStyle.secondary,
            row=2,
        )
        self.toggle_nickname_button.callback = self.toggle_nickname
        self.add_item(self.toggle_nickname_button)

        self.reset_button = discord.ui.Button(
            label="기본값 복원",
            emoji="↩️",
            style=discord.ButtonStyle.danger,
            row=3,
        )
        self.reset_button.callback = self.reset_question
        self.add_item(self.reset_button)

        self.prefix_button = discord.ui.Button(
            label="역할 접두사 사용 중 ([역할])",
            emoji="🧷",
            style=discord.ButtonStyle.secondary,
            row=3,
        )
        self.prefix_button.callback = self.toggle_role_prefix
        self.add_item(self.prefix_button)

        self.back_button = discord.ui.Button(
            label="뒤로",
            emoji="⬅️",
            style=discord.ButtonStyle.secondary,
            row=4,
        )
        self.back_button.callback = self.back
        self.add_item(self.back_button)
        self.refresh_controls()

    def refresh_controls(self):
        field = momo_get_verification_form_fields(self.guild_id)[self.selected_index]
        if field["number"] == 1:
            self.toggle_enabled_button.label = "1번 질문은 항상 사용"
            self.toggle_enabled_button.emoji = "🔒"
            self.toggle_enabled_button.disabled = True
            self.toggle_required_button.label = "1번 질문은 항상 필수"
            self.toggle_required_button.disabled = True
        else:
            self.toggle_enabled_button.label = "질문 사용 해제" if field["enabled"] else "질문 사용"
            self.toggle_enabled_button.emoji = "➖" if field["enabled"] else "➕"
            self.toggle_enabled_button.disabled = False
            self.toggle_required_button.label = "필수 응답 해제" if field["required"] else "필수 응답 설정"
            self.toggle_required_button.disabled = not field["enabled"]
        self.toggle_nickname_button.label = "닉네임 반영 해제" if field["include_in_nickname"] else "닉네임 반영"
        self.toggle_nickname_button.disabled = not field["enabled"]
        prefix_enabled = momo_verification_role_prefix_enabled(self.guild_id)
        self.prefix_button.label = "역할 접두사 사용 중 ([역할])" if prefix_enabled else "역할 접두사 사용 안 함"
        self.prefix_button.style = discord.ButtonStyle.primary if prefix_enabled else discord.ButtonStyle.secondary

    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None) -> discord.Embed:
        fields = momo_get_verification_form_fields(guild.id)
        prefix_enabled = momo_verification_role_prefix_enabled(guild.id)
        embed = discord.Embed(
            title="📝 인증 신청서 설정",
            description=(
                "1번·2번 기본 질문과 3~5번 추가 질문 모두 질문 제목과 입력 안내 문구를 수정할 수 있습니다.\n"
                "1번 질문은 항상 사용·필수이며, 2번·3~5번 질문은 끄거나 닉네임 반영에서 뺄 수 있습니다.\n"
                "3~5번 추가 질문은 필요할 때 활성화할 수 있고, 제목·입력 안내는 모든 질문을 수정할 수 있습니다."
            ),
            color=MOMO_THEME_COLOR,
        )
        for field in fields:
            status = "사용" if field["enabled"] else "미사용"
            required = "필수 응답" if field["required"] else "선택 응답"
            nickname = "닉네임에 반영" if field["include_in_nickname"] else "닉네임 미반영"
            embed.add_field(
                name=f"{field['number']}번 질문 · {field['label']}",
                value=(
                    f"**상태:** {status} · {required}\n"
                    f"**입력 안내:** {field['placeholder']}\n"
                    f"**닉네임:** {nickname}"
                ),
                inline=False,
            )
        embed.add_field(
            name="역할 접두사 ([역할])",
            value=(
                "**사용** — 표시 이름에 붙어 있는 `[역할]` 접두사를 닉네임 앞에 유지합니다."
                if prefix_enabled else
                "**사용 안 함** — `[역할]` 접두사 없이 질문 답변만으로 닉네임을 만듭니다."
            ),
            inline=False,
        )
        embed.add_field(
            name="닉네임 자동 생성",
            value=(
                "`닉네임에 반영`이 켜진 질문의 답변을 ` / `로 이어 붙여 최대 32자로 만듭니다. "
                "2번·3~5번 질문을 끄거나 닉네임 반영을 끄고 역할 접두사도 끄면 1번에 입력한 이름 그대로 닉네임이 됩니다. "
                "닉네임에 반영할 질문이 하나도 없으면 1번 답변을 사용합니다."
            ),
            inline=False,
        )
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        embed.set_footer(text="쨈미나이 · 인증 신청서 질문은 서버별로 독립 저장됩니다.")
        return embed

    async def edit_question(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            VerificationQuestionEditModal(self.owner_id, self.guild_id, self.selected_index)
        )

    async def toggle_enabled(self, interaction: discord.Interaction):
        field = momo_get_verification_form_fields(self.guild_id)[self.selected_index]
        if field["number"] == 1:
            await interaction.response.send_message("1번 질문은 항상 사용됩니다.", ephemeral=True)
            return
        field["enabled"] = not field["enabled"]
        _save_verification_field(self.guild_id, field)
        self.refresh_controls()
        state = "활성화" if field["enabled"] else "비활성화"
        await interaction.response.edit_message(
            embed=self.make_embed(interaction.guild, notice=f"✅ {field['number']}번 질문을 {state}했습니다."),
            view=self,
        )

    async def toggle_required(self, interaction: discord.Interaction):
        field = momo_get_verification_form_fields(self.guild_id)[self.selected_index]
        if field["number"] == 1:
            await interaction.response.send_message("1번 질문은 항상 필수 응답입니다.", ephemeral=True)
            return
        if not field["enabled"]:
            await interaction.response.send_message("먼저 해당 질문을 활성화해 주세요.", ephemeral=True)
            return
        field["required"] = not field["required"]
        _save_verification_field(self.guild_id, field)
        self.refresh_controls()
        state = "필수 응답" if field["required"] else "선택 응답"
        await interaction.response.edit_message(
            embed=self.make_embed(interaction.guild, notice=f"✅ {field['number']}번 질문을 {state}(으)로 변경했습니다."),
            view=self,
        )

    async def toggle_nickname(self, interaction: discord.Interaction):
        field = momo_get_verification_form_fields(self.guild_id)[self.selected_index]
        if not field["enabled"]:
            await interaction.response.send_message("먼저 해당 질문을 활성화해 주세요.", ephemeral=True)
            return
        field["include_in_nickname"] = not field["include_in_nickname"]
        _save_verification_field(self.guild_id, field)
        self.refresh_controls()
        state = "닉네임에 반영" if field["include_in_nickname"] else "닉네임에서 제외"
        await interaction.response.edit_message(
            embed=self.make_embed(interaction.guild, notice=f"✅ {field['number']}번 질문 답변을 {state}하도록 변경했습니다."),
            view=self,
        )

    async def toggle_role_prefix(self, interaction: discord.Interaction):
        enabled = not momo_verification_role_prefix_enabled(self.guild_id)
        set_verification_role_prefix_enabled(self.guild_id, enabled)
        self.refresh_controls()
        notice = (
            "✅ 역할 접두사를 사용하도록 변경했습니다. `[역할]` 접두사가 유지됩니다."
            if enabled else
            "✅ 역할 접두사를 사용하지 않도록 변경했습니다. `[역할]` 없이 질문 답변만으로 닉네임을 만듭니다."
        )
        await interaction.response.edit_message(
            embed=self.make_embed(interaction.guild, notice=notice),
            view=self,
        )

    async def reset_question(self, interaction: discord.Interaction):
        field = momo_get_verification_form_fields(self.guild_id)[self.selected_index]
        if field["kind"] == "main":
            default = MOMO_VERIFICATION_MAIN_QUESTION_DEFAULTS[field["index"]]
        else:
            default = MOMO_VERIFICATION_FORM_QUESTION_DEFAULTS[field["index"]]
        _save_verification_field(self.guild_id, {**field, **default})
        self.refresh_controls()
        await interaction.response.edit_message(
            embed=self.make_embed(interaction.guild, notice=f"↩️ {field['number']}번 질문을 기본값으로 복원했습니다."),
            view=self,
        )

    async def back(self, interaction: discord.Interaction):
        view = SettingsMemberCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


class SettingsHomeView(SettingsBaseView):
    @discord.ui.button(label="서버 구성", emoji="🧩", style=discord.ButtonStyle.primary, row=0)
    async def server_category(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsServerCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="가입 · 인증", emoji="👥", style=discord.ButtonStyle.primary, row=0)
    async def member_category(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsMemberCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="티켓 설정", emoji="🎫", style=discord.ButtonStyle.primary, row=0)
    async def ticket_settings(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = TicketSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="운영 · 기능", emoji="⚙️", style=discord.ButtonStyle.secondary, row=1)
    async def operations_category(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsOperationsCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="새로고침", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=build_settings_dashboard_embed(interaction.guild), view=self)

    @discord.ui.button(label="닫기", emoji="✖️", style=discord.ButtonStyle.danger, row=1)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="쨈미나이 설정 센터를 닫았습니다.", embed=None, view=None)


class SettingsServerCategoryView(SettingsBaseView):
    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None):
        embed = discord.Embed(
            title="🧩 서버 구성",
            description="서버에서 사용할 채널, 역할, 명령어 전용 채널을 설정합니다.",
            color=MOMO_THEME_COLOR,
        )
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        return embed

    @discord.ui.button(label="채널 설정", emoji="💬", style=discord.ButtonStyle.primary, row=0)
    async def channels(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = ChannelSettingsMenuView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(
            embed=discord.Embed(title="💬 채널 설정", description="설정할 채널 종류를 선택하세요.", color=MOMO_THEME_COLOR),
            view=view,
        )

    @discord.ui.button(label="역할 설정", emoji="🏷️", style=discord.ButtonStyle.primary, row=0)
    async def roles(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = RoleSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="명령어 채널", emoji="⌨️", style=discord.ButtonStyle.secondary, row=0)
    async def command_channels(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = CommandChannelSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="메인으로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_home(interaction)


class SettingsMemberCategoryView(SettingsBaseView):
    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None):
        embed = discord.Embed(
            title="👥 가입 · 인증",
            description="신규 가입자 환영 DM, 정식 승급 DM, 인증 신청서 질문을 관리합니다.",
            color=MOMO_THEME_COLOR,
        )
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        return embed

    @discord.ui.button(label="메시지 설정", emoji="✉️", style=discord.ButtonStyle.primary, row=0)
    async def messages(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = MomoMessageSettingsHomeView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="인증 신청서", emoji="📝", style=discord.ButtonStyle.primary, row=0)
    async def verification_form(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = VerificationFormSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="메인으로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_home(interaction)


class SettingsOperationsCategoryView(SettingsBaseView):
    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None):
        embed = discord.Embed(
            title="⚙️ 운영 · 기능",
            description="길드 운영 기준, 쨈미나이 기능 사용 여부, 초기 서버 구성, 휴가 신청 방식, 내전 역할 패널, 무기·직업 목록, 세금 패널을 관리합니다.",
            color=MOMO_THEME_COLOR,
        )
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        return embed

    @discord.ui.button(label="운영 기준", emoji="⏱️", style=discord.ButtonStyle.primary, row=0)
    async def policy(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=momo_policy_embed(interaction.guild), view=MomoPolicyView(self.owner_id, self.guild_id))

    @discord.ui.button(label="기능 ON/OFF", emoji="🔧", style=discord.ButtonStyle.secondary, row=0)
    async def features(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = MomoFeatureView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="초기 설정", emoji="🛠️", style=discord.ButtonStyle.secondary, row=0)
    async def initial_setup(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=momo_setup_embed(interaction.guild), view=MomoSetupView(self.owner_id, self.guild_id))

    @discord.ui.button(label="휴가 설정", emoji="🏖️", style=discord.ButtonStyle.secondary, row=0)
    async def vacation(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = VacationSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="내전 패널", emoji="⚔️", style=discord.ButtonStyle.secondary, row=0)
    async def scrim_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = ScrimPanelSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="무기·직업", emoji="🗡️", style=discord.ButtonStyle.secondary, row=1)
    async def loadout(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = LoadoutSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="세금 패널", emoji="💰", style=discord.ButtonStyle.secondary, row=1)
    async def tax_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = TaxSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="메인으로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_home(interaction)


class MomoMessageTemplateModal(discord.ui.Modal):
    def __init__(self, owner_id: int, guild_id: int, template_key: str):
        self.owner_id = int(owner_id)
        self.guild_id = int(guild_id)
        self.template_key = template_key
        self.template_label = MOMO_MESSAGE_TEMPLATE_LABELS[template_key]
        super().__init__(title=f"{self.template_label} 수정", timeout=300)
        self.message_input = discord.ui.TextInput(
            label="메시지 내용",
            style=discord.TextStyle.paragraph,
            default=momo_get_message_template(self.guild_id, template_key),
            placeholder="보낼 메시지를 입력하세요.",
            required=True,
            min_length=1,
            max_length=1800,
        )
        self.add_item(self.message_input)

    async def on_submit(self, interaction: discord.Interaction):
        if (interaction.user.id != self.owner_id or not interaction.guild
                or interaction.guild.id != self.guild_id or not is_momo_admin(interaction.user)):
            await interaction.response.send_message("❌ 이 메시지 설정을 변경할 권한이 없습니다.", ephemeral=True)
            return

        content = self.message_input.value.strip()
        if not content:
            await interaction.response.send_message("메시지 내용은 비워둘 수 없습니다.", ephemeral=True)
            return

        unknown = sorted(set(re.findall(r"\{([^{}]+)\}", content)) - MOMO_MESSAGE_TEMPLATE_VARIABLES)
        if unknown:
            allowed = ", ".join(f"`{{{name}}}`" for name in sorted(MOMO_MESSAGE_TEMPLATE_VARIABLES))
            await interaction.response.send_message(
                "지원하지 않는 변수가 있습니다: " + ", ".join(f"`{{{name}}}`" for name in unknown)
                + f"\n사용 가능한 변수: {allowed}",
                ephemeral=True,
            )
            return

        set_guild_setting(self.guild_id, self.template_key, content)
        view = MomoMessageTemplateSettingsView(self.owner_id, self.guild_id, self.template_key)
        await interaction.response.send_message(
            embed=view.make_embed(interaction.guild, notice="✅ 메시지를 저장했습니다."),
            view=view,
            ephemeral=True,
        )


class MomoMessageSettingsHomeView(SettingsBaseView):
    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None) -> discord.Embed:
        embed = discord.Embed(
            title="✉️ 메시지 설정",
            description=(
                "환영 메시지, 승급 축하 메시지, 공개 환영·인증 안내를 서버별로 설정합니다.\n"
                "가입 환영 DM과 승급 축하 DM은 대상자에게 개인 DM으로 전송됩니다.\n"
                "공개 환영·인증 안내는 입장 시 인증 안내 채널에 올라가는 공개 메시지입니다.\n\n"
                "DM 변수: `{user}`, `{mention}`, `{server}`, `{username}`, `{member_count}`, `{role}`\n"
                "공개 안내 변수: `{server}`, `{guild}`, `{mention}`, `{user}`, `{username}`, `{member_count}`, `{role}`"
            ),
            color=MOMO_THEME_COLOR,
        )
        welcome = momo_get_message_template(guild.id, "welcome_dm_template")
        promotion = momo_get_message_template(guild.id, "promotion_dm_template")
        channel_template = momo_get_welcome_channel_template(guild.id)
        embed.add_field(name="🎉 가입 환영 DM", value=welcome[:900] + ("…" if len(welcome) > 900 else ""), inline=False)
        embed.add_field(name="🏆 승급 축하 DM", value=promotion[:900] + ("…" if len(promotion) > 900 else ""), inline=False)
        embed.add_field(
            name="👋 공개 환영·인증 안내",
            value=(
                f"**제목:** {channel_template['title'][:100]}\n"
                f"**본문:** {channel_template['description'][:300]}"
            ),
            inline=False,
        )
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        embed.set_footer(text="메시지 설정은 서버별로 독립 저장됩니다.")
        return embed

    @discord.ui.button(label="가입 환영 DM", emoji="🎉", style=discord.ButtonStyle.primary, row=0)
    async def welcome(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = MomoMessageTemplateSettingsView(self.owner_id, self.guild_id, "welcome_dm_template")
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="승급 축하 DM", emoji="🏆", style=discord.ButtonStyle.primary, row=0)
    async def promotion(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = MomoMessageTemplateSettingsView(self.owner_id, self.guild_id, "promotion_dm_template")
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="공개 환영·인증 안내", emoji="👋", style=discord.ButtonStyle.primary, row=0)
    async def welcome_channel(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = MomoWelcomeChannelSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsMemberCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


class MomoMessageTemplateSettingsView(SettingsBaseView):
    def __init__(self, owner_id: int, guild_id: int, template_key: str):
        super().__init__(owner_id, guild_id)
        if template_key not in MOMO_MESSAGE_TEMPLATE_DEFAULTS:
            raise ValueError("Unknown 쨈미나이 message template key")
        self.template_key = template_key
        self.template_label = MOMO_MESSAGE_TEMPLATE_LABELS[template_key]

    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None) -> discord.Embed:
        template = momo_get_message_template(guild.id, self.template_key)
        delivery = "인증 승인(역할 부여) 시 개인 DM" if self.template_key == "welcome_dm_template" else "정식 승급 대상자 개인 DM"
        embed = discord.Embed(
            title=f"✏️ {self.template_label}",
            description=template[:3900],
            color=MOMO_THEME_COLOR,
        )
        embed.add_field(name="발송 방식", value=delivery, inline=False)
        embed.add_field(
            name="사용 가능한 변수",
            value="`{user}` · `{mention}` · `{server}` · `{username}` · `{member_count}` · `{role}`",
            inline=False,
        )
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        embed.set_footer(text="수정한 문구는 이 서버에만 저장됩니다.")
        return embed

    @discord.ui.button(label="메시지 수정", emoji="📝", style=discord.ButtonStyle.primary, row=0)
    async def edit_template(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MomoMessageTemplateModal(self.owner_id, self.guild_id, self.template_key))

    @discord.ui.button(label="미리보기", emoji="👁️", style=discord.ButtonStyle.secondary, row=0)
    async def preview_template(self, interaction: discord.Interaction, button: discord.ui.Button):
        template = momo_get_message_template(self.guild_id, self.template_key)
        sample_values = {
            "user": "테스트 사용자",
            "mention": "@테스트 사용자",
            "server": interaction.guild.name,
            "username": "test_user",
            "member_count": str(interaction.guild.member_count or len(interaction.guild.members)),
            "role": "정식 길드원" if self.template_key == "promotion_dm_template" else "",
        }
        preview_text = momo_render_message_template(template, sample_values)
        embed = discord.Embed(
            title=f"👁️ {self.template_label} 미리보기",
            description=preview_text[:4000],
            color=MOMO_THEME_COLOR,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label="기본값 복원", emoji="↩️", style=discord.ButtonStyle.danger, row=0)
    async def reset_template(self, interaction: discord.Interaction, button: discord.ui.Button):
        delete_guild_setting(self.guild_id, self.template_key)
        await interaction.response.edit_message(
            embed=self.make_embed(interaction.guild, notice="✅ 기본 문구로 복원했습니다."),
            view=self,
        )

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = MomoMessageSettingsHomeView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


class MomoWelcomeChannelEditModal(discord.ui.Modal):
    def __init__(self, owner_id: int, guild_id: int):
        self.owner_id = int(owner_id)
        self.guild_id = int(guild_id)
        template = momo_get_welcome_channel_template(self.guild_id)
        super().__init__(title="공개 환영·인증 안내 수정", timeout=300)
        limits = MOMO_WELCOME_CHANNEL_TEMPLATE_LIMITS
        self.title_input = discord.ui.TextInput(
            label="제목 (최대 256자)",
            default=template["title"],
            placeholder="예: {server} | 환영합니다",
            required=True,
            max_length=limits["title"],
        )
        self.description_input = discord.ui.TextInput(
            label="본문 (최대 4000자)",
            style=discord.TextStyle.paragraph,
            default=template["description"],
            placeholder="환영·인증 안내 내용을 입력하세요. {mention} {server} 등 변수 사용 가능",
            required=True,
            max_length=limits["description"],
        )
        self.footer_input = discord.ui.TextInput(
            label="푸터 (비워두면 없음)",
            default=template["footer"],
            placeholder="예: {server} | 인증 안내",
            required=False,
            max_length=limits["footer"],
        )
        self.add_item(self.title_input)
        self.add_item(self.description_input)
        self.add_item(self.footer_input)

    async def on_submit(self, interaction: discord.Interaction):
        if (interaction.user.id != self.owner_id or not interaction.guild
                or interaction.guild.id != self.guild_id or not is_momo_admin(interaction.user)):
            await interaction.response.send_message("❌ 이 메시지 설정을 변경할 권한이 없습니다.", ephemeral=True)
            return

        title = self.title_input.value.strip()
        description = self.description_input.value.strip()
        footer = self.footer_input.value.strip()
        if not title or not description:
            await interaction.response.send_message("❌ 제목과 본문은 비워둘 수 없습니다.", ephemeral=True)
            return

        combined = "\n".join((title, description, footer))
        unknown = sorted(set(re.findall(r"\{([^{}]+)\}", combined)) - MOMO_WELCOME_CHANNEL_TEMPLATE_VARIABLES)
        if unknown:
            allowed = ", ".join(f"`{{{name}}}`" for name in sorted(MOMO_WELCOME_CHANNEL_TEMPLATE_VARIABLES))
            await interaction.response.send_message(
                "지원하지 않는 변수가 있습니다: " + ", ".join(f"`{{{name}}}`" for name in unknown)
                + f"\n사용 가능한 변수: {allowed}",
                ephemeral=True,
            )
            return

        momo_save_welcome_channel_template(self.guild_id, title, description, footer)
        view = MomoWelcomeChannelSettingsView(self.owner_id, self.guild_id)
        await interaction.response.send_message(
            embed=view.make_embed(interaction.guild, notice="✅ 공개 환영·인증 안내를 저장했습니다."),
            view=view,
            ephemeral=True,
        )


class MomoWelcomeChannelSettingsView(SettingsBaseView):
    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None) -> discord.Embed:
        template = momo_get_welcome_channel_template(guild.id)
        sample = {
            "server": guild.name,
            "guild": guild.name,
            "mention": "@테스트 사용자",
            "user": "테스트 사용자",
            "username": "test_user",
            "member_count": str(guild.member_count or len(getattr(guild, "members", []) or [])),
            "role": "",
        }
        embed = discord.Embed(
            title="👋 공개 환영·인증 안내",
            description=(
                "신규 멤버가 입장하면 인증 안내 채널에 올라가는 공개 메시지입니다. "
                "`/환영인증안내` 와 `/인증메시지전송` 명령어로도 같은 문구가 나갑니다.\n"
                "대상 멤버가 없는 `/인증메시지전송`에서는 `{mention}`·`{user}`·`{username}`이 비어 보입니다.\n"
                "메시지에는 인증 신청 버튼이 함께 붙습니다."
            ),
            color=MOMO_THEME_COLOR,
        )
        embed.add_field(
            name="제목",
            value=momo_render_message_template(template["title"], sample)[:256] or "—",
            inline=False,
        )
        embed.add_field(
            name="본문",
            value=(momo_render_message_template(template["description"], sample) or "—")[:1024],
            inline=False,
        )
        embed.add_field(
            name="푸터",
            value=(momo_render_message_template(template["footer"], sample) or "없음")[:256],
            inline=False,
        )
        embed.add_field(
            name="사용 가능한 변수",
            value="`{server}` · `{guild}` · `{mention}` · `{user}` · `{username}` · `{member_count}` · `{role}`",
            inline=False,
        )
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        embed.set_footer(text="수정한 문구는 이 서버에만 저장됩니다.")
        return embed

    @discord.ui.button(label="메시지 수정", emoji="📝", style=discord.ButtonStyle.primary, row=0)
    async def edit_template(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MomoWelcomeChannelEditModal(self.owner_id, self.guild_id))

    @discord.ui.button(label="미리보기", emoji="👁️", style=discord.ButtonStyle.secondary, row=0)
    async def preview_template(self, interaction: discord.Interaction, button: discord.ui.Button):
        from types import SimpleNamespace
        sample_member = SimpleNamespace(display_name="테스트 사용자", name="test_user", mention="@테스트 사용자")
        preview_embed = create_welcome_embed(interaction.guild, sample_member)
        await interaction.response.send_message(
            content="아래는 실제 공개 메시지에 나가는 임베드 미리보기입니다. (인증 신청 버튼은 실제 발송 시 함께 붙습니다.)",
            embed=preview_embed,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @discord.ui.button(label="기본값 복원", emoji="↩️", style=discord.ButtonStyle.danger, row=0)
    async def reset_template(self, interaction: discord.Interaction, button: discord.ui.Button):
        delete_guild_setting(self.guild_id, MOMO_WELCOME_CHANNEL_TEMPLATE_KEY)
        await interaction.response.edit_message(
            embed=self.make_embed(interaction.guild, notice="✅ 기본 문구로 복원했습니다."),
            view=self,
        )

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = MomoMessageSettingsHomeView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


class ChannelSettingsMenuView(SettingsBaseView):
    @discord.ui.button(label="텍스트 채널", emoji="💬", style=discord.ButtonStyle.primary, row=0)
    async def text_channels(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = ChannelSettingsView(self.owner_id, self.guild_id, channel_kind="text")
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="음성 채널", emoji="🔊", style=discord.ButtonStyle.primary, row=0)
    async def voice_channels(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = ChannelSettingsView(self.owner_id, self.guild_id, channel_kind="voice")
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="메인으로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsServerCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


class ChannelFieldSelect(discord.ui.ChannelSelect):
    def __init__(
            self,
            parent: "ChannelSettingsView",
            key: str,
            label: str,
            channel_kind: str,
            row: int,
    ):
        self.parent_view = parent
        self.setting_key = key
        self.setting_label = label

        channel_types = (
            [discord.ChannelType.text, discord.ChannelType.news]
            if channel_kind == "text"
            else [discord.ChannelType.voice]
        )

        super().__init__(
            channel_types=channel_types,
            placeholder=f"{label} 선택",
            min_values=1,
            max_values=1,
            row=row,
        )

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild

        if guild is None:
            await interaction.response.send_message(
                "❌ 서버 내에서만 사용할 수 있습니다.",
                ephemeral=True
            )
            return

        key = self.setting_key
        selected = self.values[0]

        # 처리 중 Discord 상호작용 시간 초과 방지
        await interaction.response.defer()

        # 선택된 채널을 현재 서버에서 다시 확인
        channel = guild.get_channel(selected.id)
        if channel is None:
            try:
                channel = await guild.fetch_channel(selected.id)
            except discord.HTTPException as e:
                await interaction.followup.send(
                    f"❌ 채널을 확인하지 못했습니다: `{e}`",
                    ephemeral=True
                )
                return

        # 임시 통화방 생성 채널은 음성 채널만 허용
        if key == "jtc_trigger_channel_id" and not isinstance(
            channel, discord.VoiceChannel
        ):
            await interaction.followup.send(
                "❌ 임시 통화방 생성 채널은 음성 채널을 선택해 주세요.",
                ephemeral=True
            )
            return

        guild_id = guild.id

        previous_id = get_guild_setting(guild_id, key)

        # 서버별 채널 ID 저장
        set_guild_setting(guild_id, key, channel.id)

        cache_map = {
            "voice_notice_channel_id": VOICE_NOTICE_CHANNELS,
            "member_counter_channel_id": MEMBER_COUNTER_CHANNELS,
            "welcome_channel_id": WELCOME_CHANNELS,
            "verify_admin_channel_id": VERIFY_ADMIN_CHANNELS,
        }

        if key in cache_map:
            cache_map[key][guild_id] = channel.id

        self.parent_view.selected_key = key
        self.parent_view.clear_button.disabled = False

        notice = (
            f"✅ {self.setting_label}을(를) "
            f"{channel.mention}(으)로 저장했습니다."
        )

        # 임시 통화방 생성 채널 이름 변경
        if key == "jtc_trigger_channel_id":
            try:
                if channel.name != "➕┇통화방생성":
                    await channel.edit(
                        name="➕┇통화방생성",
                        reason="쨈미나이 설정: 임시 통화방 생성 채널 이름 변경"
                    )

                notice += (
                    "\n🔊 채널 이름을 "
                    "`➕┇통화방생성`으로 설정했습니다."
                )

            except discord.Forbidden:
                notice += (
                    "\n⚠️ 채널은 저장했지만 봇에 "
                    "`채널 관리` 권한이 없어 이름을 변경하지 못했습니다."
                )

            except discord.HTTPException as e:
                notice += f"\n⚠️ 채널 이름 변경 실패: `{e}`"

        if key == BROADCAST_VOICE_KEY:
            await refresh_broadcast_voice_channels(guild, previous_id, channel.id)
            if is_voice_paused_channel(channel):
                notice += "\n⚠️ 이 채널은 잠수방 또는 통화방 대기실이라 시간이 오르지 않습니다. 다른 채널을 선택해 주세요."
            else:
                notice += "\n🎥 이 방에서는 헤드셋을 꺼도 시간이 오릅니다. 2명 이상 모여야 측정되는 기준은 같습니다."

        # 인원수 채널 갱신
        if key == "member_counter_channel_id":
            await update_member_counter(guild)

        # 설정 화면 갱신
        await interaction.edit_original_response(
            embed=self.parent_view.make_embed(
                guild,
                notice=notice
            ),
            view=self.parent_view,
        )


class ChannelSettingsView(SettingsBaseView):
    ITEMS_PER_PAGE = 4

    def __init__(self, owner_id: int, guild_id: int, *, channel_kind: str):
        super().__init__(owner_id, guild_id)

        self.channel_kind = channel_kind
        self.settings = (
            SETTINGS_TEXT_CHANNELS
            if channel_kind == "text"
            else SETTINGS_VOICE_CHANNELS
        )

        self.selected_key: Optional[str] = None
        self.page = 0

        self._build_components()

    @property
    def page_count(self):
        return max(
            1,
            (len(self.settings) + self.ITEMS_PER_PAGE - 1)
            // self.ITEMS_PER_PAGE
        )

    def _build_components(self):
        self.clear_items()

        entries = list(self.settings.items())
        start = self.page * self.ITEMS_PER_PAGE
        visible_entries = entries[start:start + self.ITEMS_PER_PAGE]

        # 항목별 채널 선택 메뉴
        for row, (key, label) in enumerate(visible_entries):
            self.add_item(
                ChannelFieldSelect(
                    self,
                    key,
                    label,
                    self.channel_kind,
                    row=row,
                )
            )

        # 페이지 이동 버튼
        self.prev_button = discord.ui.Button(
            label="이전",
            emoji="⬅️",
            style=discord.ButtonStyle.secondary,
            row=4,
            disabled=self.page == 0,
        )
        self.prev_button.callback = self.previous_page
        self.add_item(self.prev_button)

        self.next_button = discord.ui.Button(
            label="다음",
            emoji="➡️",
            style=discord.ButtonStyle.secondary,
            row=4,
            disabled=self.page >= self.page_count - 1,
        )
        self.next_button.callback = self.next_page
        self.add_item(self.next_button)

        # 마지막으로 선택한 항목 설정 해제
        self.clear_button = discord.ui.Button(
            label="선택 항목 해제",
            emoji="🗑️",
            style=discord.ButtonStyle.danger,
            row=4,
            disabled=self.selected_key is None,
        )
        self.clear_button.callback = self.clear_selected
        self.add_item(self.clear_button)

        # 새로고침
        refresh_button = discord.ui.Button(
            label="새로고침",
            emoji="🔄",
            style=discord.ButtonStyle.secondary,
            row=4,
        )
        refresh_button.callback = self.refresh
        self.add_item(refresh_button)

        # 뒤로
        back_button = discord.ui.Button(
            label="뒤로",
            emoji="⬅️",
            style=discord.ButtonStyle.secondary,
            row=4,
        )
        back_button.callback = self.back
        self.add_item(back_button)

    def make_embed(
            self,
            guild: discord.Guild,
            notice: Optional[str] = None,
    ) -> discord.Embed:

        kind_label = (
            "텍스트 채널"
            if self.channel_kind == "text"
            else "음성 채널"
        )

        lines = [
            f"**{label}:** {_settings_channel_label(guild, key)}"
            for key, label in self.settings.items()
        ]

        embed = discord.Embed(
            title=f"{'💬' if self.channel_kind == 'text' else '🔊'} {kind_label} 설정",
            description=(
                    "\n".join(lines)
                    + f"\n\n아래 각 항목의 메뉴에서 채널을 바로 선택하세요."
                    + f"\n**페이지: {self.page + 1} / {self.page_count}**"
            ),
            color=MOMO_THEME_COLOR,
        )

        if notice:
            embed.add_field(
                name="최근 작업",
                value=notice,
                inline=False,
            )

        return embed

    async def previous_page(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        self._build_components()

        await interaction.response.edit_message(
            embed=self.make_embed(interaction.guild),
            view=self,
        )

    async def next_page(self, interaction: discord.Interaction):
        self.page = min(self.page_count - 1, self.page + 1)
        self._build_components()

        await interaction.response.edit_message(
            embed=self.make_embed(interaction.guild),
            view=self,
        )

    async def refresh(self, interaction: discord.Interaction):
        await interaction.response.edit_message(
            embed=self.make_embed(interaction.guild),
            view=self,
        )

    async def clear_selected(self, interaction: discord.Interaction):
        if not self.selected_key:
            await interaction.response.send_message(
                "먼저 설정을 변경할 항목을 선택해 주세요.",
                ephemeral=True,
            )
            return

        key = self.selected_key

        previous_id = get_guild_setting(interaction.guild.id, key)
        delete_guild_setting(interaction.guild.id, key)

        cache_map = {
            "voice_notice_channel_id": VOICE_NOTICE_CHANNELS,
            "member_counter_channel_id": MEMBER_COUNTER_CHANNELS,
            "welcome_channel_id": WELCOME_CHANNELS,
            "verify_admin_channel_id": VERIFY_ADMIN_CHANNELS,
        }

        if key in cache_map:
            cache_map[key].pop(interaction.guild.id, None)

        self.selected_key = None
        self.clear_button.disabled = True

        label = self.settings.get(key, "채널 설정")

        await interaction.response.edit_message(
            embed=self.make_embed(
                interaction.guild,
                notice=f"🗑️ {label} 설정을 해제했습니다.",
            ),
            view=self,
        )

        if key == BROADCAST_VOICE_KEY:
            await refresh_broadcast_voice_channels(interaction.guild, previous_id)

    async def back(self, interaction: discord.Interaction):
        view = ChannelSettingsMenuView(
            self.owner_id,
            self.guild_id,
        )

        await interaction.response.edit_message(
            embed=discord.Embed(
                title="💬 채널 설정",
                description="설정할 채널 종류를 선택하세요.",
                color=MOMO_THEME_COLOR,
            ),
            view=view,
        )



class RoleFieldSelect(discord.ui.RoleSelect):
    def __init__(self, parent, key, label, row):
        self.parent_view = parent
        self.setting_key = key
        self.setting_label = label
        guild = bot.get_guild(parent.guild_id)
        saved_roles = []
        if guild:
            for role_id in _configured_role_ids(guild.id, key):
                role = guild.get_role(role_id)
                if role and not role.is_default() and not role.managed:
                    saved_roles.append(role)
        super().__init__(placeholder=f"{label} 선택", min_values=0, max_values=25,
                         default_values=saved_roles[:25], row=row)

    async def callback(self, interaction: discord.Interaction):
        selected_roles = list(self.values)
        await interaction.response.defer()
        guild = interaction.guild
        if any(role.is_default() or role.managed for role in selected_roles):
            notice = "❌ 기본 역할이나 봇 관리 역할은 등록할 수 없습니다."
        elif any(role.id in _configured_role_ids(guild.id, key)
                 for key in SETTINGS_ROLE_OPTIONS if key != self.setting_key for role in selected_roles):
            notice = "❌ 다른 역할 분류에 이미 등록된 역할입니다. 기존 분류에서 먼저 해제하세요."
        else:
            role_ids = sorted({role.id for role in selected_roles})
            set_guild_setting(guild.id, self.setting_key, role_ids)
            notice = (f"✅ {self.setting_label} 저장 완료 ({len(role_ids)}개)" if role_ids
                      else f"🗑️ {self.setting_label} 설정 해제 완료")
        view = RoleSettingsView(self.parent_view.owner_id, self.parent_view.guild_id)
        await interaction.edit_original_response(embed=view.make_embed(guild, notice=notice), view=view)


class RoleSettingsView(SettingsBaseView):
    def __init__(self, owner_id: int, guild_id: int):
        super().__init__(owner_id, guild_id)
        for row, (key, (label, description)) in enumerate(SETTINGS_ROLE_OPTIONS.items()):
            self.add_item(RoleFieldSelect(self, key, label, row))

    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None):
        lines = [f"**{label}:** {_settings_role_label(guild, key)}" for key, (label, _) in SETTINGS_ROLE_OPTIONS.items()]
        embed = discord.Embed(title="🏷️ 쨈미나이 역할 설정",
            description="\n".join(lines) + "\n\n아래 메뉴에서 역할을 선택하면 바로 저장됩니다.\n여러 역할을 동시에 등록할 수 있습니다.\n모든 선택을 해제하면 해당 설정이 초기화됩니다.",
            color=MOMO_THEME_COLOR)
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        embed.set_footer(text="쨈미나이 · 설정은 서버별로 독립 저장됩니다.")
        return embed

    @discord.ui.button(label="새로고침", emoji="🔄", style=discord.ButtonStyle.secondary, row=4)
    async def refresh(self, interaction, button):
        view = RoleSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=4)
    async def back(self, interaction, button):
        view = SettingsServerCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

class CommandChannelFieldSelect(discord.ui.ChannelSelect):
    def __init__(self, parent, group_name, row):
        self.parent_view = parent
        self.group_name = group_name
        guild = bot.get_guild(parent.guild_id)
        rules = get_command_channel_rules(parent.guild_id)
        ids = {rules.get(name) for name in SETTINGS_COMMAND_GROUPS[group_name]}
        channel = guild.get_channel(next(iter(ids))) if guild and len(ids) == 1 and None not in ids else None
        super().__init__(channel_types=[discord.ChannelType.text, discord.ChannelType.news],
                         placeholder=f"{group_name} 명령어 채널 선택", min_values=0, max_values=1,
                         default_values=[channel] if channel else [], row=row)

    async def callback(self, interaction):
        await interaction.response.defer()
        guild = interaction.guild
        rules = get_command_channel_rules(guild.id)
        channel = guild.get_channel(self.values[0].id) if self.values else None
        if self.values and not isinstance(channel, discord.TextChannel):
            await interaction.followup.send("❌ 유효한 텍스트 채널을 선택하세요.", ephemeral=True)
            return
        for name in SETTINGS_COMMAND_GROUPS[self.group_name]:
            if channel:
                rules[name] = channel.id
            else:
                rules.pop(name, None)
        set_guild_setting(guild.id, "command_channel_rules", rules)
        view = CommandChannelSettingsView(self.parent_view.owner_id, guild.id)
        await interaction.edit_original_response(embed=view.make_embed(guild, f"✅ {self.group_name} 설정 {'저장' if channel else '해제'}"), view=view)


class CommandChannelSettingsView(SettingsBaseView):
    def __init__(self, owner_id, guild_id):
        super().__init__(owner_id, guild_id)
        for row, name in enumerate(SETTINGS_COMMAND_GROUPS):
            self.add_item(CommandChannelFieldSelect(self, name, row))

    def make_embed(self, guild, notice=None):
        lines = [f"**{name}:** {_settings_command_channel_label(guild, name)}" for name in SETTINGS_COMMAND_GROUPS]
        embed = discord.Embed(title="⌨️ 명령어 전용 채널 설정",
            description="\n".join(lines) + "\n\n선택 즉시 저장, 선택 해제 시 제한 해제.\n전용 채널은 일반 채팅이 자동 삭제되므로 전용 채널에만 지정하세요.", color=MOMO_THEME_COLOR)
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        return embed

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=4)
    async def back(self, interaction, button):
        view = SettingsServerCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


# =====================================================================
# MOMO v1.1 — server policy, probation, feature switches and setup
# =====================================================================
def momo_policy_embed(guild, notice=None):
    policy = momo_policy(guild.id)
    embed = discord.Embed(title="⏱️ 쨈미나이 운영 기준", color=MOMO_THEME_COLOR,
        description="통화 기준은 분 단위로 저장됩니다. 0분은 목표 없음입니다.\n수습 기간이 끝나면 승급 알림 채널에 알리며, 자동 승급되지는 않습니다.")
    embed.add_field(name="정식 길드원", value=f"일일 {policy['member_daily_minutes']}분 · 주간 {policy['member_weekly_minutes']}분", inline=False)
    embed.add_field(name="수습생", value=f"일일 {policy['probation_daily_minutes']}분 · 주간 {policy['probation_weekly_minutes']}분 · 기본 {policy['probation_days']}일", inline=False)
    embed.add_field(name="적용 기준", value="개별 주간 조정 > 전체 주간 조정 > 역할별 기본값. 기존 휴가 차감(하루 1시간, 7일 전액 면제)은 유지됩니다. 변경값은 현재 조회 및 이후 결산에 적용됩니다.", inline=False)
    if notice:
        embed.add_field(name="최근 작업", value=notice, inline=False)
    return embed


class MomoPolicyModal(discord.ui.Modal, title="쨈미나이 운영 기준 변경"):
    def __init__(self, owner_id, guild_id):
        super().__init__(timeout=180)
        self.owner_id, self.guild_id = owner_id, guild_id
        self.fields_by_key = {}
        labels = {"member_daily_minutes": "길드원 일일 목표 (분)", "member_weekly_minutes": "길드원 주간 목표 (분)",
                  "probation_daily_minutes": "수습생 일일 목표 (분)", "probation_weekly_minutes": "수습생 주간 목표 (분)", "probation_days": "기본 수습 기간 (일)"}
        for key, value in momo_policy(guild_id).items():
            field = discord.ui.TextInput(label=labels[key], default=str(value), max_length=5)
            self.fields_by_key[key] = field
            self.add_item(field)

    async def on_submit(self, interaction):
        if (not interaction.guild or interaction.guild.id != self.guild_id or interaction.user.id != self.owner_id
                or not is_momo_admin(interaction.user)):
            await interaction.response.send_message("❌ 설정 권한이 없습니다.", ephemeral=True)
            return
        result = {}
        try:
            for key, field in self.fields_by_key.items():
                value = int(field.value)
                maximum = 365 if key == "probation_days" else (1440 if "daily" in key else 10080)
                if not (1 if key == "probation_days" else 0) <= value <= maximum:
                    raise ValueError(key)
                result[key] = value
        except ValueError:
            await interaction.response.send_message("❌ 정수로 입력해 주세요. 일일 0~1440분, 주간 0~10080분, 수습 1~365일입니다.", ephemeral=True)
            return
        await interaction.response.defer()
        set_guild_setting(self.guild_id, "voice_policy", result)
        await interaction.edit_original_response(embed=momo_policy_embed(interaction.guild, "✅ 저장 완료"), view=MomoPolicyView(self.owner_id, self.guild_id))


class MomoPolicyView(SettingsBaseView):
    @discord.ui.button(label="운영 기준 변경", style=discord.ButtonStyle.primary, row=0)
    async def edit_policy(self, interaction, button):
        await interaction.response.send_modal(MomoPolicyModal(self.owner_id, self.guild_id))

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=0)
    async def back(self, interaction, button):
        view = SettingsOperationsCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


class VacationSettingsView(SettingsBaseView):
    """/휴가설정과 같은 값(vacation_approval_required)을 /설정 화면에서 바꿉니다."""

    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None):
        approval = bool(get_guild_setting(guild.id, VACATION_APPROVAL_SETTING_KEY, True))
        channel = _find_vacation_notice_channel(guild)
        embed = discord.Embed(
            title="🏖️ 휴가 신청 방식",
            description="길드원이 `/휴가신청`을 했을 때 휴가를 어떻게 등록할지 정합니다.",
            color=MOMO_THEME_COLOR,
        )
        embed.add_field(
            name="현재 방식",
            value="**관리자 승인 필요**\n휴가신청 채널에 신청이 올라오고, 관리진이 승인해야 통화시간 감면이 적용됩니다."
            if approval else
            "**신청 즉시 자동 등록**\n신청하는 즉시 휴가가 등록되고 통화시간 감면이 적용됩니다.",
            inline=False,
        )
        embed.add_field(
            name="휴가신청 채널",
            value=channel.mention if channel else "미지정 · `서버 구성 → 명령어 채널`에서 **휴가신청** 채널을 지정하세요.",
            inline=False,
        )
        if approval and channel is None:
            embed.add_field(name="⚠️ 확인 필요", value="승인 방식은 휴가신청 채널이 있어야 신청을 받을 수 있습니다.", inline=False)
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        return embed

    async def _set(self, interaction: discord.Interaction, approval: bool):
        set_guild_setting(self.guild_id, VACATION_APPROVAL_SETTING_KEY, approval)
        label = "관리자 승인 필요" if approval else "신청 즉시 자동 등록"
        view = VacationSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild, f"✅ {label}(으)로 저장했습니다."), view=view)

    @discord.ui.button(label="관리자 승인 필요", emoji="🛡️", style=discord.ButtonStyle.primary, row=0)
    async def require_approval(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, True)

    @discord.ui.button(label="즉시 자동 등록", emoji="⚡", style=discord.ButtonStyle.secondary, row=0)
    async def auto_register(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, False)

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsOperationsCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


class ScrimPanelChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, parent: "ScrimPanelSettingsView"):
        super().__init__(
            placeholder="내전 역할 패널을 보낼 텍스트 채널 선택",
            channel_types=[discord.ChannelType.text],
            min_values=1, max_values=1, row=0,
        )
        self.parent_view = parent

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        channel = interaction.guild.get_channel(self.values[0].id)
        if not isinstance(channel, discord.TextChannel):
            notice = "❌ 텍스트 채널을 찾지 못했습니다."
        else:
            notice = await deploy_scrim_panel(interaction.guild, channel)
        view = ScrimPanelSettingsView(self.parent_view.owner_id, self.parent_view.guild_id)
        await interaction.edit_original_response(embed=view.make_embed(interaction.guild, notice), view=view)


class ScrimPanelSettingsView(SettingsBaseView):
    """예전 /내전패널전송 명령어를 대신하는 화면. 게임 추가·삭제는 누구나 명령어로 합니다."""

    def __init__(self, owner_id, guild_id):
        super().__init__(owner_id, guild_id)
        self.add_item(ScrimPanelChannelSelect(self))

    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None):
        games = scrim_games_for(guild.id)
        game_text = ", ".join(f"{g.get('emoji') or '🎮'} {g['name']}" for g in games) or "없음"
        panels = SCRIM_PANELS.get(guild.id) or []
        panel_lines = []
        for panel in panels:
            channel = guild.get_channel(int(panel.get("channel_id", 0)))
            panel_lines.append(f"• {channel.mention if channel else '삭제된 채널'}")
        embed = discord.Embed(
            title="⚔️ 내전 역할 패널",
            description="아래에서 채널을 고르면 그 채널에 내전 게임 역할 버튼 패널을 보냅니다.\n"
                        "게임 목록이 바뀌면 설치된 패널도 자동으로 새로 고쳐집니다.",
            color=MOMO_THEME_COLOR,
        )
        embed.add_field(name=f"게임 목록 ({len(games)}개)", value=game_text[:1024], inline=False)
        embed.add_field(name=f"설치된 패널 ({len(panel_lines)}곳)", value="\n".join(panel_lines)[:1024] or "없음", inline=False)
        embed.add_field(name="게임 추가 · 삭제", value="누구나 `/내전게임추가`, `/내전게임삭제`로 바꿀 수 있습니다.", inline=False)
        if notice:
            embed.add_field(name="최근 작업", value=notice[:1024], inline=False)
        return embed

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsOperationsCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


class LoadoutListModal(discord.ui.Modal):
    """무기 또는 직업 목록을 한 번에 고치는 창. 쉼표나 줄바꿈으로 구분."""

    def __init__(self, owner_id: int, guild_id: int, kind: str):
        self.owner_id = int(owner_id)
        self.guild_id = int(guild_id)
        self.kind = kind  # "weapon" 또는 "job"
        label = "무기" if kind == "weapon" else "직업"
        super().__init__(title=f"{label} 목록 수정", timeout=300)
        current = loadout_weapons(guild_id) if kind == "weapon" else loadout_jobs(guild_id)
        self.names_input = discord.ui.TextInput(
            label=f"{label} 이름 (쉼표나 줄바꿈으로 구분, 최대 {LOADOUT_MAX_ITEMS}개)",
            style=discord.TextStyle.paragraph,
            default="\n".join(current),
            placeholder="예: 탱커, 딜러, 힐러",
            required=False,
            max_length=400,
        )
        self.add_item(self.names_input)

    async def on_submit(self, interaction: discord.Interaction):
        if (interaction.user.id != self.owner_id or not interaction.guild
                or interaction.guild.id != self.guild_id or not is_momo_admin(interaction.user)):
            await interaction.response.send_message("❌ 이 설정을 변경할 권한이 없습니다.", ephemeral=True)
            return
        try:
            names = parse_loadout_names(self.names_input.value)
            if self.kind == "weapon":
                set_loadout_lists(self.guild_id, weapons=names)
            else:
                set_loadout_lists(self.guild_id, jobs=names)
        except ValueError as error:
            await interaction.response.send_message(f"❌ {error}", ephemeral=True)
            return
        label = "무기" if self.kind == "weapon" else "직업"
        view = LoadoutSettingsView(self.owner_id, self.guild_id)
        notice = f"✅ {label} 목록을 저장했습니다. 이미 설치된 패널에 반영하려면 패널을 다시 보내 주세요."
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild, notice), view=view)


class LoadoutPanelChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, parent: "LoadoutSettingsView"):
        super().__init__(
            placeholder="무기·직업 버튼 패널을 보낼 텍스트 채널 선택",
            channel_types=[discord.ChannelType.text],
            min_values=1, max_values=1, row=0,
        )
        self.parent_view = parent

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        channel = interaction.guild.get_channel(self.values[0].id)
        if not isinstance(channel, discord.TextChannel):
            notice = "❌ 텍스트 채널을 찾지 못했습니다."
        else:
            notice = await deploy_loadout_panel(interaction.guild, channel)
        view = LoadoutSettingsView(self.parent_view.owner_id, self.parent_view.guild_id)
        await interaction.edit_original_response(embed=view.make_embed(interaction.guild, notice), view=view)


class LoadoutSettingsView(SettingsBaseView):
    """서버별 무기·직업 목록과 버튼 패널 설치."""

    def __init__(self, owner_id, guild_id):
        super().__init__(owner_id, guild_id)
        self.add_item(LoadoutPanelChannelSelect(self))

    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None):
        weapons = loadout_weapons(guild)
        jobs = loadout_jobs(guild)
        is_default = (get_guild_setting(guild.id, LOADOUT_WEAPONS_SETTING_KEY) is None
                      and get_guild_setting(guild.id, LOADOUT_JOBS_SETTING_KEY) is None)
        embed = discord.Embed(
            title="🗡️ 무기 · 직업",
            description="멤버가 고르는 무기·직업 목록을 이 서버에 맞게 정합니다. 고른 이름은 역할과 닉네임 태그로 붙습니다.\n"
                        "아래에서 채널을 고르면 그 채널에 버튼 패널을 보냅니다."
                        + ("\n\n지금은 기본 목록을 쓰고 있습니다." if is_default else ""),
            color=MOMO_THEME_COLOR,
        )
        embed.add_field(name=f"무기 ({len(weapons)}개)", value=", ".join(weapons)[:1024] or "없음", inline=False)
        embed.add_field(name=f"직업 ({len(jobs)}개)", value=", ".join(jobs)[:1024] or "없음", inline=False)
        if notice:
            embed.add_field(name="최근 작업", value=notice[:1024], inline=False)
        return embed

    @discord.ui.button(label="무기 목록 수정", emoji="🗡️", style=discord.ButtonStyle.primary, row=1)
    async def edit_weapons(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(LoadoutListModal(self.owner_id, self.guild_id, "weapon"))

    @discord.ui.button(label="직업 목록 수정", emoji="🛠️", style=discord.ButtonStyle.primary, row=1)
    async def edit_jobs(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(LoadoutListModal(self.owner_id, self.guild_id, "job"))

    @discord.ui.button(label="기본 목록으로", emoji="↩️", style=discord.ButtonStyle.secondary, row=1)
    async def reset(self, interaction: discord.Interaction, button: discord.ui.Button):
        reset_loadout_lists(self.guild_id)
        view = LoadoutSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild, "✅ 기본 목록으로 되돌렸습니다."), view=view)

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=2)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsOperationsCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


class TaxChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, parent: "TaxSettingsView", kind: str, *, row: int):
        super().__init__(
            placeholder={"panel": "세금 패널을 올릴 채널 선택", "review": "신고를 승인할 채널 선택",
                         "potion": "포션 지급 패널을 올릴 채널 선택"}[kind],
            channel_types=[discord.ChannelType.text],
            min_values=1, max_values=1, row=row,
        )
        self.parent_view = parent
        self.kind = kind

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        channel = interaction.guild.get_channel(self.values[0].id)
        if not isinstance(channel, discord.TextChannel):
            notice = "❌ 텍스트 채널을 찾지 못했습니다."
        elif self.kind == "panel":
            notice = await deploy_tax_panel(interaction.guild, channel)
        elif self.kind == "potion":
            notice = await deploy_potion_panel(interaction.guild, channel)
        else:
            set_guild_setting(interaction.guild.id, TAX_REVIEW_SETTING_KEY, channel.id)
            notice = f"✅ 이제 세금 신고가 {channel.mention} 에 올라옵니다."
        view = TaxSettingsView(self.parent_view.owner_id, self.parent_view.guild_id)
        await interaction.edit_original_response(embed=view.make_embed(interaction.guild, notice), view=view)


class TaxRoleSelect(discord.ui.RoleSelect):
    def __init__(self, parent: "TaxSettingsView", setting_key: str, placeholder: str, *, row: int):
        guild = bot.get_guild(parent.guild_id)
        saved = [guild.get_role(role_id) for role_id in _configured_role_ids(parent.guild_id, setting_key)] if guild else []
        super().__init__(placeholder=placeholder, min_values=0, max_values=10,
                         default_values=[role for role in saved if role][:10], row=row)
        self.parent_view = parent
        self.setting_key = setting_key

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        guild = interaction.guild
        if any(role.is_default() or role.managed for role in self.values):
            notice = "❌ 기본 역할이나 봇 관리 역할은 고를 수 없습니다."
        else:
            set_guild_setting(guild.id, self.setting_key, sorted(role.id for role in self.values))
            sync_tax_members(guild)
            notice = "✅ 역할을 저장했습니다."
        view = TaxSettingsView(self.parent_view.owner_id, self.parent_view.guild_id)
        await interaction.edit_original_response(embed=view.make_embed(guild, notice), view=view)


class TaxSettingsView(SettingsBaseView):
    """세금을 낼 역할, 농작물만 내는 포션상인 역할, 버튼 패널을 올릴 채널, 신고를 승인할 채널."""

    def __init__(self, owner_id, guild_id):
        super().__init__(owner_id, guild_id)
        self.add_item(TaxRoleSelect(self, TAX_ROLE_SETTING_KEY, "세금을 낼 역할 선택", row=0))
        self.add_item(TaxRoleSelect(self, TAX_MERCHANT_ROLE_SETTING_KEY, "농작물만 낼 포션상인 역할 선택", row=1))
        self.add_item(TaxChannelSelect(self, "panel", row=2))
        self.add_item(TaxChannelSelect(self, "review", row=3))

    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None):
        panel = get_guild_setting(guild.id, TAX_PANEL_SETTING_KEY) or {}
        channel = guild.get_channel(int(panel["channel_id"])) if panel else None
        embed = discord.Embed(
            title="💰 세금 패널",
            description="고른 역할을 가진 멤버만 세금 대상이고, 역할을 받거나 잃으면 바로 바뀝니다.\n"
                        "포션상인 역할은 골드를 내지 않습니다. 농작물은 사이트에서 포션상인 수량을 정했을 때만 집계합니다. 두 역할을 다 가졌으면 포션상인으로 봅니다.\n"
                        "패널 채널을 고르면 그 채널에 신고·현황 버튼 패널을 올립니다. 다시 고르면 예전 패널은 지워집니다.\n"
                        "승인 채널은 관리진만 보는 채널을 권합니다. 비워 두면 패널이 있는 채널에 올라옵니다.\n"
                        "목표 골드·반값·담당 작물·포션상인 수량은 길드 사이트의 세금 탭에서 정합니다.",
            color=MOMO_THEME_COLOR,
        )
        state = TAX_STATES.get(guild.id)
        roster = guild_tax.role_members(state, guild_tax.week_of(datetime.now(KST))) if state else {}
        merchants = sum(info["merchant"] for info in roster.values())
        embed.add_field(name="세금 대상 역할", value=f"{_settings_role_label(guild, TAX_ROLE_SETTING_KEY)} ({len(roster) - merchants}명)", inline=False)
        embed.add_field(name="포션상인 역할", value=f"{_settings_role_label(guild, TAX_MERCHANT_ROLE_SETTING_KEY)} ({merchants}명)", inline=False)
        embed.add_field(name="패널 채널", value=channel.mention if channel else "미설정")
        embed.add_field(name="승인 채널", value=_settings_channel_label(guild, TAX_REVIEW_SETTING_KEY))
        potion = get_guild_setting(guild.id, POTION_PANEL_SETTING_KEY) or {}
        channel = guild.get_channel(int(potion["channel_id"])) if potion else None
        embed.add_field(name="포션 지급 패널", value=channel.mention if channel else "미설정")
        if notice:
            embed.add_field(name="최근 작업", value=notice[:1024], inline=False)
        return embed

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=4)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsOperationsCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)

    @discord.ui.button(label="포션 지급 패널", emoji="🧪", style=discord.ButtonStyle.primary, row=4)
    async def potion(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = PotionPanelSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(), view=view)


class PotionPanelSettingsView(SettingsBaseView):
    """포션 지급 현황을 계속 띄워 둘 채널."""

    def __init__(self, owner_id, guild_id):
        super().__init__(owner_id, guild_id)
        self.add_item(TaxChannelSelect(self, "potion", row=0))

    def make_embed(self):
        return discord.Embed(
            title="🧪 포션 지급 패널", color=MOMO_THEME_COLOR,
            description="고른 채널에 누가 세금 포션을 받았고 못 받았는지 계속 띄워 둡니다. 승인이나 지급 표시가 있으면 저절로 바뀝니다.\n"
                        "채널에 있는 사람은 모두 볼 수 있지만, 지급 표시는 관리진과 포션상인 역할만 할 수 있습니다. 누구나 `내 포션` 버튼으로 본인이 받은 포션을 봅니다. 다시 고르면 예전 패널은 지워집니다.")

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = TaxSettingsView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


class MomoFeatureSelect(discord.ui.Select):
    def __init__(self, parent):
        self.parent_view = parent
        super().__init__(placeholder="사용할 기능 선택 (해제 시 OFF)", min_values=0, max_values=len(MOMO_FEATURES), row=0,
                         options=[discord.SelectOption(label=label, value=key, default=momo_feature(parent.guild_id, key)) for key, label in MOMO_FEATURES.items()])

    async def callback(self, interaction):
        await interaction.response.defer()
        enabled = set(self.values)
        for key in MOMO_FEATURES:
            set_guild_setting(interaction.guild.id, f"feature:{key}", key in enabled)
        view = MomoFeatureView(self.parent_view.owner_id, self.parent_view.guild_id)
        await interaction.edit_original_response(embed=view.make_embed(interaction.guild, "✅ 저장 완료"), view=view)


class MomoFeatureView(SettingsBaseView):
    def __init__(self, owner_id, guild_id):
        super().__init__(owner_id, guild_id)
        self.add_item(MomoFeatureSelect(self))

    def make_embed(self, guild, notice=None):
        lines = [f"{'🟢 ON' if momo_feature(guild.id, key) else '⚪ OFF'} · {label}" for key, label in MOMO_FEATURES.items()]
        embed = discord.Embed(title="🔧 쨈미나이 기능 설정", description="\n".join(lines) + "\n\n해제해도 기존 데이터는 삭제되지 않습니다. 통화시간 집계·기존 방 정리·기존 인증 신청의 심사는 계속됩니다.", color=MOMO_THEME_COLOR)
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        return embed

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction, button):
        view = SettingsOperationsCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


# Only create missing resources, never change existing roles/permissions.
MOMO_SETUP_ROLE_NAMES = {"staff_role_ids": "쨈미나이 관리진", "guild_member_role_ids": "쨈미나이 길드원", "probation_role_ids": "쨈미나이 수습생", "community_role_ids": "쨈미나이 커뮤니티"}
MOMO_SETUP_TEXT = {"error_log_channel_id": "오류-로그", "member_log_channel_id": "서버관리-로그", "voice_activity_log_channel_id": "통화-로그", "chat_log_channel_id": "채팅-로그", "announcement_channel_id": "공지", "voice_notice_channel_id": "통화-결산", "welcome_channel_id": "환영-인증", "verify_admin_channel_id": "인증-관리"}
MOMO_SETUP_VOICE = {"afk_voice_channel_id": "💤┇잠수방", "jtc_trigger_channel_id": "➕┇통화방생성", "jtc_waiting_room_channel_id": "🔐┇통화방대기실", "member_counter_channel_id": "👥┇전체인원"}


def momo_setup_embed(guild, notice=None):
    roles = sum(any(guild.get_role(rid) is not None for rid in _configured_role_ids(guild.id, key)) for key in MOMO_SETUP_ROLE_NAMES)
    channels = sum(guild.get_channel(int(raw)) is not None for key in (*MOMO_SETUP_TEXT, *MOMO_SETUP_VOICE)
                   if str(raw := get_guild_setting(guild.id, key, 0)).isdigit())
    embed = discord.Embed(title="🛠️ 쨈미나이 초기 설정", color=MOMO_THEME_COLOR,
        description=f"설정된 역할 {roles}/4 · 채널 {channels}/12\n\n확인 버튼을 누르면 미설정 또는 삭제된 항목만 새로 생성합니다. 기존 채널·역할·권한은 변경하지 않습니다. 로그와 인증관리 채널은 비공개로 생성합니다. 관리진 역할은 직접 부여해야 합니다.")
    if notice:
        embed.add_field(name="결과", value=notice[:1024], inline=False)
    return embed


async def momo_create_missing_setup(guild):
    me = guild.me
    if not me or not me.guild_permissions.manage_channels or not me.guild_permissions.manage_roles:
        return "❌ 봇에 채널 관리 및 역할 관리 권한이 필요합니다."
    made, failed = [], []
    try:
        known_roles = {role.id: role for role in await guild.fetch_roles()}
        known_channels = {channel.id: channel for channel in await guild.fetch_channels()}
    except discord.HTTPException:
        return "❌ 기존 역할 또는 채널을 조회하지 못했습니다. 권한 확인 후 다시 시도하세요."
    def existing_channel(key):
        raw = get_guild_setting(guild.id, key, 0)
        return known_channels.get(int(raw)) if str(raw).isdigit() else None
    for key, name in MOMO_SETUP_ROLE_NAMES.items():
        if any(rid in known_roles for rid in _configured_role_ids(guild.id, key)):
            continue
        try:
            role = await guild.create_role(name=name, permissions=discord.Permissions.none(), reason="쨈미나이 초기 설정")
            known_roles[role.id] = role
            set_guild_setting(guild.id, key, [role.id]); made.append(name)
        except discord.HTTPException:
            failed.append(name)
    # Do not create private channels unless a valid staff role exists.
    staff = [known_roles.get(rid) for rid in _configured_role_ids(guild.id, "staff_role_ids")]
    staff = [role for role in staff if role and not role.is_default() and not role.managed]
    private = {guild.default_role: discord.PermissionOverwrite(view_channel=False),
               me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True)}
    for role in staff:
        private[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
    public = {guild.default_role: discord.PermissionOverwrite(view_channel=True), me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True)}
    async def category(key, name, overwrites):
        old = existing_channel(key)
        if isinstance(old, discord.CategoryChannel):
            return old
        obj = await guild.create_category(name, overwrites=overwrites, reason="쨈미나이 초기 설정")
        set_guild_setting(guild.id, key, obj.id)
        return obj
    async def safe_category(key, name, overwrites):
        try:
            return await category(key, name, overwrites)
        except discord.HTTPException:
            failed.append(name)
            return None
    private_keys = {"error_log_channel_id", "member_log_channel_id", "management_log_channel_id", "command_log_channel_id", "voice_activity_log_channel_id", "chat_log_channel_id", "verify_admin_channel_id", "voice_notice_channel_id"}
    missing_text = {k: v for k, v in MOMO_SETUP_TEXT.items() if not isinstance(existing_channel(k), discord.TextChannel)}
    missing_voice = {k: v for k, v in MOMO_SETUP_VOICE.items() if not isinstance(existing_channel(k), discord.VoiceChannel)}
    private_category = await safe_category("momo_private_category_id", "쨈미나이 관리", private) if staff and private_keys.intersection(missing_text) else None
    public_category = await safe_category("momo_public_category_id", "쨈미나이 안내", public) if set(missing_text) - private_keys else None
    voice_category = await safe_category("momo_voice_category_id", "쨈미나이 통화방", public) if missing_voice else None
    for key, name in missing_text.items():
        parent = private_category if key in private_keys else public_category
        if parent is None:
            failed.append(name); continue
        overwrite = dict(private if key in private_keys else public)
        if key == "announcement_channel_id":
            overwrite[guild.default_role] = discord.PermissionOverwrite(view_channel=True, send_messages=False)
            for role in staff:
                overwrite[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        try:
            channel = await guild.create_text_channel(name, category=parent, overwrites=overwrite, reason="쨈미나이 초기 설정")
            set_guild_setting(guild.id, key, channel.id); made.append(name)
        except discord.HTTPException:
            failed.append(name)
    for key, name in missing_voice.items():
        if not voice_category:
            failed.append(name); continue
        overwrite = {guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=key != "member_counter_channel_id"),
                     me: discord.PermissionOverwrite(view_channel=True, connect=True, manage_channels=True, move_members=True)}
        try:
            channel = await guild.create_voice_channel(name, category=voice_category, overwrites=overwrite, reason="쨈미나이 초기 설정")
            set_guild_setting(guild.id, key, channel.id); made.append(name)
        except discord.HTTPException:
            failed.append(name)
    sync_setting_maps(guild)
    return f"생성 {len(made)}개: {', '.join(made) or '없음'}\n실패 {len(failed)}개: {', '.join(failed) or '없음'}\n관리진 역할 부여 후 /인증메시지전송으로 인증 패널을 설치하세요."


class MomoSetupView(SettingsBaseView):
    @discord.ui.button(label="확인 · 누락 항목 생성", style=discord.ButtonStyle.success, row=0)
    async def create(self, interaction, button):
        if not is_momo_admin(interaction.user):
            await interaction.response.send_message("❌ 쨈미나이 관리자 권한이 필요합니다.", ephemeral=True)
            return
        await interaction.response.defer()
        async with _jtc_lock((self.guild_id, "initial_setup")):
            result = await momo_create_missing_setup(interaction.guild)
        await interaction.edit_original_response(embed=momo_setup_embed(interaction.guild, result), view=MomoSetupView(self.owner_id, self.guild_id))

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=0)
    async def back(self, interaction, button):
        view = SettingsOperationsCategoryView(self.owner_id, self.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild), view=view)


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="설정", description="[관리자 전용] 쨈미나이 설정 센터를 엽니다.")
@app_commands.default_permissions(manage_guild=True)
async def settings_dashboard(interaction: discord.Interaction):
    delay = (discord.utils.utcnow() - interaction.created_at).total_seconds()
    print(f"[쨈미나이] 설정 수신: PID={os.getpid()}, 지연={delay:.3f}초", flush=True)
    await interaction.response.defer(ephemeral=True)
    print("[쨈미나이] 설정 응답 성공", flush=True)

    if not interaction.guild:
        await interaction.followup.send(
            "서버 안에서만 사용할 수 있습니다.",
            ephemeral=True,
        )
        return

    # 권한 진단: 기존 승인/거부 조건은 변경하지 않는다.
    member = interaction.user
    if isinstance(member, discord.Member):
        perms = member.guild_permissions
        staff_ids = _configured_role_ids(interaction.guild.id, "staff_role_ids")
        matched = [r.name for r in member.roles
                   if r.id in staff_ids and not r.is_default() and not r.managed]
        print(
            f"[쨈미나이 권한진단] 서버={interaction.guild.name!r} 사용자={member.name!r} "
            f"서버장={member.id == interaction.guild.owner_id} "
            f"관리자={perms.administrator} 서버관리={perms.manage_guild} "
            f"보유역할={[r.name for r in member.roles]!r} "
            f"일치관리진역할={matched!r} "
            f"everyone관리자={interaction.guild.default_role.permissions.administrator} "
            f"everyone서버관리={interaction.guild.default_role.permissions.manage_guild} "
            f"최종허용={is_momo_admin(member)}",
            flush=True,
        )
    else:
        print("[쨈미나이 권한진단] 서버 멤버 정보 없음: 최종허용=False", flush=True)

    if not is_momo_admin(interaction.user):
        await interaction.followup.send(
            "❌ 서버 관리자 또는 관리 권한이 있는 멤버만 설정할 수 있습니다.",
            ephemeral=True,
        )
        return

    view = SettingsHomeView(
        interaction.user.id,
        interaction.guild.id,
    )

    await interaction.edit_original_response(
        embed=build_settings_dashboard_embed(interaction.guild),
        view=view,
    )
