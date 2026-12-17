"""쨈미나이 인증 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING
import inspect

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from commands.voice import (  # noqa: F401
        _jtc_lock,
    )
    from momo_app import (  # noqa: F401
        _configured_role_ids,
    )

__all__ = [
    '_review_role_setting_key',
    'RoleSelectDropdown',
    'ReviewView',
    'ApplyModal',
    'ApplyView',
    'reset_user_verification',
    'send_verification_message',
    'resend_join_verification',
]


# =====================================================================
# 기능 코드: 인증 버튼·모달·헬퍼
# =====================================================================

# --- 🛡️ [관리자 검토 & 직급 선택 승인 시스템] ---

def _review_role_setting_key(message_id: int) -> str:
    return f"review_role_selection:{int(message_id)}"


class RoleSelectDropdown(discord.ui.Select):
    def __init__(self, guild: Optional[discord.Guild] = None):
        roles = []
        if guild is not None:
            configured_ids = sorted(get_approval_role_ids(guild.id))
            for role_id in configured_ids:
                role = guild.get_role(int(role_id))
                if is_verification_role_allowed(guild, role):
                    roles.append(role)

        options = [
            discord.SelectOption(label=role.name[:100], value=str(role.id))
            for role in roles[:25]
        ]
        if not options:
            options = [discord.SelectOption(
                label="승인 역할 미설정",
                value="__none__",
                description="관리자가 /설정의 역할 설정에서 길드원·수습생·커뮤니티 역할을 등록해야 합니다."
            )]

        super().__init__(
            placeholder="🏷️ 부여할 역할을 선택하세요",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
            custom_id="select_role_to_give"
        )

    async def callback(self, interaction: discord.Interaction):
        if not can_review_verification(interaction.user):
            await interaction.response.send_message("❌ 관리진만 역할을 선택할 수 있습니다.", ephemeral=True)
            return
        if not interaction.guild or not interaction.message:
            await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
            return
        selected_value = self.values[0]
        if selected_value == "__none__":
            await interaction.response.send_message(
                "관리자가 먼저 `/설정`의 역할 설정에서 길드원·수습생·커뮤니티 역할을 등록해야 합니다.",
                ephemeral=True
            )
            return
        try:
            role_id = int(selected_value)
        except (TypeError, ValueError):
            # 이전 버전의 메시지에 남아 있는 역할 이름 값도 호환한다.
            role = discord.utils.get(interaction.guild.roles, name=str(selected_value))
            role_id = role.id if role else 0
        role = interaction.guild.get_role(role_id) if role_id else None
        if not is_verification_role_allowed(interaction.guild, role):
            await interaction.response.send_message("선택한 역할을 찾을 수 없습니다. 관리자에게 역할 설정을 확인해 달라고 요청하세요.", ephemeral=True)
            return
        set_guild_setting(interaction.guild.id, _review_role_setting_key(interaction.message.id), role.id)
        await interaction.response.send_message(f"부여할 역할로 {role.mention}을(를) 선택했습니다.", ephemeral=True)


class ReviewView(discord.ui.View):
    def __init__(self, guild: Optional[discord.Guild] = None):
        super().__init__(timeout=None)
        self.add_item(RoleSelectDropdown(guild))

    @discord.ui.button(label="✅ 승인", style=discord.ButtonStyle.success, row=1, custom_id="btn_review_approve")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not can_review_verification(interaction.user):
            await interaction.followup.send("❌ 관리진만 처리할 수 있습니다.", ephemeral=True)
            return
        if not interaction.guild or not interaction.message:
            await interaction.followup.send("서버 신청서에서만 처리할 수 있습니다.", ephemeral=True)
            return
        async with _jtc_lock((interaction.guild.id, "review", interaction.message.id)):
            try:
                current_message = await interaction.channel.fetch_message(interaction.message.id)
            except discord.HTTPException:
                await interaction.followup.send("신청서를 다시 확인할 수 없습니다.", ephemeral=True)
                return
            if not current_message.embeds or not current_message.components:
                await interaction.followup.send("이미 처리되었거나 유효하지 않은 신청서입니다.", ephemeral=True)
                return
            if not can_review_verification(interaction.user):
                await interaction.followup.send("❌ 관리자만 승인할 수 있습니다.", ephemeral=True)
                return
            guild = interaction.guild
            if guild is None or interaction.message is None or not interaction.message.embeds:
                await interaction.followup.send("서버 신청서에서만 처리할 수 있습니다.", ephemeral=True)
                return

            selection_key = _review_role_setting_key(interaction.message.id)
            selected_role_id = get_guild_setting(guild.id, selection_key)
            role_to_give = guild.get_role(int(selected_role_id)) if selected_role_id else None
            if not is_verification_role_allowed(guild, role_to_give):
                await interaction.followup.send(
                    "❌ 먼저 드롭다운에서 부여할 역할을 선택해 주세요. 역할이 없다면 `/설정`의 역할 설정에서 등록해야 합니다.",
                    ephemeral=True
                )
                return

            embed = current_message.embeds[0]
            footer_parts = (embed.footer.text or "").split("|")
            try:
                target_user_id = int(footer_parts[0].replace("USER_ID:", "").strip())
            except (ValueError, IndexError):
                await interaction.followup.send("신청서의 사용자 정보를 읽을 수 없습니다.", ephemeral=True)
                return
            new_nick = footer_parts[1].replace("NICK:", "").strip() if len(footer_parts) > 1 else None
            member = guild.get_member(target_user_id)
            if member is None:
                try:
                    member = await guild.fetch_member(target_user_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    member = None
            if member is None:
                await interaction.followup.send("❌ 해당 유저를 서버에서 찾을 수 없습니다.", ephemeral=True)
                return

            if not momo_can_manage_target(interaction.user, member):
                await interaction.followup.send("❌ 해당 멤버는 이 방식으로 인증 처리할 수 없습니다. 일반 멤버로 테스트해 주세요.", ephemeral=True)
                return
            try:
                await member.add_roles(role_to_give, reason=f"인증 승인: {interaction.user}")
            except discord.Forbidden:
                await interaction.followup.send("❌ 봇에 역할 관리 권한이 없거나 봇 역할이 대상 역할보다 낮습니다.", ephemeral=True)
                return
            except discord.HTTPException as exc:
                await interaction.followup.send(f"역할 부여 중 오류가 발생했습니다: {exc}", ephemeral=True)
                return

            if role_to_give.id in _configured_role_ids(guild.id, "probation_role_ids") and not momo_probation_record(guild.id, member.id):
                momo_start_probation(guild.id, member.id)
            if new_nick:
                try:
                    await member.edit(nick=new_nick[:32])
                except (discord.Forbidden, discord.HTTPException):
                    pass

            embed.color = MOMO_THEME_COLOR
            embed.title = "🛡️ [인증 신청 - 승인 완료]"
            embed.add_field(name="부여된 역할", value=role_to_give.mention, inline=True)
            embed.add_field(name="승인 관리진", value=f"{interaction.user.mention} ({interaction.user.display_name})", inline=True)
            await interaction.message.edit(embed=embed, view=None)
            delete_guild_setting(guild.id, selection_key)

            admin_channel_id = VERIFY_ADMIN_CHANNELS.get(guild.id) or get_guild_setting(guild.id, "verify_admin_channel_id")
            admin_channel = (guild.get_channel(int(admin_channel_id)) if admin_channel_id else None) or interaction.channel
            complete_embed = discord.Embed(
                title=f"{guild.name} | 인증 완료",
                description=(
                    f"{member.mention}\n"
                    f"부여된 역할: {role_to_give.mention}\n"
                    f"승인 관리진: {interaction.user.mention}"
                ),
                color=MOMO_THEME_COLOR
            )
            if guild.icon:
                complete_embed.set_thumbnail(url=guild.icon.url)
            complete_embed.set_footer(text=f"{guild.name} | 인증 처리")
            try:
                await admin_channel.send(embed=complete_embed)
            except Exception:
                pass
            await send_welcome_dm(member, role_to_give)
            await interaction.followup.send("✅ 인증 승인 처리가 완료되었습니다.", ephemeral=True)


    @discord.ui.button(label="❌ 거절", style=discord.ButtonStyle.danger, row=1, custom_id="btn_review_reject")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not can_review_verification(interaction.user):
            await interaction.followup.send("❌ 관리진만 처리할 수 있습니다.", ephemeral=True)
            return
        if not interaction.guild or not interaction.message:
            await interaction.followup.send("서버 신청서에서만 처리할 수 있습니다.", ephemeral=True)
            return
        async with _jtc_lock((interaction.guild.id, "review", interaction.message.id)):
            try:
                current_message = await interaction.channel.fetch_message(interaction.message.id)
            except discord.HTTPException:
                await interaction.followup.send("신청서를 다시 확인할 수 없습니다.", ephemeral=True)
                return
            if not current_message.embeds or not current_message.components:
                await interaction.followup.send("이미 처리되었거나 유효하지 않은 신청서입니다.", ephemeral=True)
                return
            if not can_review_verification(interaction.user):
                await interaction.followup.send("❌ 관리자만 거절할 수 있습니다.", ephemeral=True)
                return
            if not interaction.guild or not interaction.message or not interaction.message.embeds:
                await interaction.followup.send("서버 신청서에서만 처리할 수 있습니다.", ephemeral=True)
                return

            embed = current_message.embeds[0]
            footer_parts = (embed.footer.text or "").split("|")
            try:
                target_user_id = int(footer_parts[0].replace("USER_ID:", "").strip())
            except (ValueError, IndexError):
                await interaction.followup.send("신청서의 사용자 정보를 읽을 수 없습니다.", ephemeral=True)
                return

            embed.color = MOMO_THEME_COLOR
            embed.title = "🛡️ [인증 신청 - 거절 처리]"
            embed.add_field(name="처리 관리진", value=f"{interaction.user.mention} ({interaction.user.display_name})", inline=False)
            await interaction.message.edit(embed=embed, view=None)
            delete_guild_setting(interaction.guild.id, _review_role_setting_key(interaction.message.id))

            member = interaction.guild.get_member(target_user_id)
            if member:
                try:
                    await member.send(f"⚠️ **{interaction.guild.name}** 서버의 인증 신청이 관리자에 의해 거절되었습니다.")
                except Exception:
                    pass
            await interaction.followup.send("✅ 인증 거절 처리가 완료되었습니다.", ephemeral=True)

# --- 📝 신청 모달 UI ---
class ApplyModal(discord.ui.Modal):
    def __init__(self, guild_id: int):
        super().__init__(title="길드원 인증 신청서", timeout=300)
        self.guild_id = int(guild_id)
        self.name_input = discord.ui.TextInput(
            label="이름 (또는 별명)",
            placeholder="예: 쨈",
            required=True,
            max_length=15,
        )
        self.mc_name_input = discord.ui.TextInput(
            label="게임 닉네임",
            placeholder="예: 게임에서 사용하는 닉네임",
            required=True,
            max_length=25,
        )
        self.add_item(self.name_input)
        self.add_item(self.mc_name_input)

        self.custom_inputs = []
        for question_index, question in enumerate(momo_get_verification_form_questions(self.guild_id)):
            if not question["enabled"]:
                continue
            text_input = discord.ui.TextInput(
                label=question["label"][:45],
                placeholder=question["placeholder"][:100],
                style=discord.TextStyle.paragraph,
                required=question["required"],
                max_length=500,
            )
            self.add_item(text_input)
            self.custom_inputs.append((question_index, question, text_input))

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        user = interaction.user
        if not guild or guild.id != self.guild_id or not momo_feature(guild.id, "verification"):
            await interaction.followup.send("현재 인증 신청이 비활성화되어 있습니다.", ephemeral=True)
            return

        clean_name = self.name_input.value.strip().replace("|", "｜")
        clean_mc = self.mc_name_input.value.strip().replace("|", "｜")
        if not all((clean_name, clean_mc)):
            await interaction.followup.send("❌ 이름과 게임 닉네임은 비워둘 수 없습니다.", ephemeral=True)
            return

        custom_answers = []
        nickname_parts = [clean_name, clean_mc]
        for question_index, question, text_input in self.custom_inputs:
            answer = text_input.value.strip().replace("|", "｜")
            if question["required"] and not answer:
                await interaction.followup.send(
                    f"❌ `{question['label']}` 항목은 필수 응답입니다.",
                    ephemeral=True,
                )
                return
            custom_answers.append((question, answer))
            if answer and question["include_in_nickname"]:
                nickname_parts.append(answer)

        prefix_match = re.match(r'^(\[.*?\])\s*', user.display_name)
        prefix = f"{prefix_match.group(1).replace('|', '｜')} " if prefix_match else ""
        formatted_nick = f"{prefix}{' / '.join(nickname_parts)}"[:32]

        # DB/서버별 설정을 우선 사용하고, 캐시에서 채널을 못 찾으면 Discord API로 다시 조회한다.
        review_channel_id = (
            get_guild_setting(guild.id, "verify_admin_channel_id")
            or VERIFY_ADMIN_CHANNELS.get(guild.id)
        )
        review_channel = None
        if review_channel_id:
            try:
                review_channel = guild.get_channel(int(review_channel_id))
                if review_channel is None:
                    review_channel = await guild.fetch_channel(int(review_channel_id))
            except (TypeError, ValueError, discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
                print(
                    f"[인증 신청 채널 조회 실패] guild={guild.id} "
                    f"channel={review_channel_id}: {exc}",
                    flush=True,
                )
                review_channel = None

        if not isinstance(review_channel, discord.TextChannel) or review_channel.guild.id != guild.id:
            await interaction.followup.send(
                "❌ 인증 신청서를 보낼 관리자 채널을 찾지 못했습니다. "
                "`/설정 → 채널 설정 → 인증 관리 채널`이 현재 서버의 텍스트 채널인지 확인해 주세요.",
                ephemeral=True,
            )
            return

        bot_member = guild.me
        if bot_member is None:
            bot_member = guild.get_member(bot.user.id) if bot.user else None
        if bot_member is None:
            await interaction.followup.send(
                "❌ 봇의 서버 권한 정보를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.",
                ephemeral=True,
            )
            return

        channel_permissions = review_channel.permissions_for(bot_member)
        missing_permissions = []
        if not channel_permissions.view_channel:
            missing_permissions.append("채널 보기")
        if not channel_permissions.send_messages:
            missing_permissions.append("메시지 보내기")
        if not channel_permissions.embed_links:
            missing_permissions.append("링크 첨부(임베드)")

        if missing_permissions:
            await interaction.followup.send(
                "❌ 인증 관리 채널에 봇 권한이 부족합니다: "
                + ", ".join(missing_permissions)
                + f"\n관리자에게 {review_channel.mention} 채널 권한을 확인해 달라고 요청해 주세요.",
                ephemeral=True,
            )
            return

        review_embed = discord.Embed(
            title="🛡️ [신규 길드원 인증 신청]",
            description=f"{user.mention} 님이 인증 신청서를 제출했습니다.\\n아래 드롭다운에서 부여할 직급을 선택한 뒤 **[승인]**을 눌러주세요.",
            color=MOMO_THEME_COLOR,
            timestamp=datetime.now(KST),
        )
        review_embed.add_field(name="신청자", value=f"{user.display_name} (`{user.id}`)", inline=True)
        review_embed.add_field(name="이름 / 별명", value=clean_name, inline=True)
        review_embed.add_field(name="게임 닉네임", value=clean_mc, inline=True)
        for question, answer in custom_answers:
            review_embed.add_field(
                name=question["label"],
                value=answer if answer else "미응답 (선택 항목)",
                inline=False,
            )
        review_embed.add_field(name="적용된 닉네임", value=f"`{formatted_nick}`", inline=False)
        review_embed.set_footer(text=f"USER_ID:{user.id}|NICK:{formatted_nick}")

        try:
            await review_channel.send(
                embed=review_embed,
                view=ReviewView(guild),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.Forbidden as exc:
            print(
                f"[인증 신청 카드 전송 권한 오류] guild={guild.id} "
                f"channel={review_channel.id}: {exc}",
                flush=True,
            )
            await interaction.followup.send(
                f"❌ {review_channel.mention} 채널에 인증 신청서를 게시하지 못했습니다. "
                "봇의 메시지 보내기·임베드 링크 권한을 확인해 주세요.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            print(
                f"[인증 신청 카드 전송 실패] guild={guild.id} "
                f"channel={review_channel.id}: {exc}",
                flush=True,
            )
            await interaction.followup.send(
                f"❌ 인증 신청서 전송 중 Discord 오류가 발생했습니다: `{exc}`",
                ephemeral=True,
            )
            return

        # 신청서가 관리자 채널에 올라가면 바로 서버 닉네임을 신청서 형식으로 바꾼다.
        nick_change_status = f"\n닉네임이 `{formatted_nick}`(으)로 변경되었습니다."
        if isinstance(user, discord.Member) and user.nick != formatted_nick:
            try:
                await user.edit(nick=formatted_nick, reason="인증 신청서 제출")
            except (discord.Forbidden, discord.HTTPException) as exc:
                print(f"[인증 신청 닉네임 변경 실패] guild={guild.id} user={user.id}: {exc}", flush=True)
                nick_change_status = "\n닉네임은 봇 권한 문제로 바꾸지 못해 승인 시 다시 시도합니다."

        await interaction.followup.send(
            f"✅ 인증 신청서가 {review_channel.mention} 관리자 채널로 전달되었습니다!{nick_change_status}\n"
            "관리진 검토 후 직급 부여가 완료됩니다.",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )


class ApplyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="인증 신청", style=discord.ButtonStyle.secondary, custom_id="btn_guild_apply_start")
    async def apply_start(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild or not momo_feature(interaction.guild.id, "verification"):
            await interaction.response.send_message("현재 인증 신청이 비활성화되어 있습니다.", ephemeral=True)
            return
        await interaction.response.send_modal(ApplyModal(interaction.guild.id))


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="인증초기화", description="[관리진 전용] 인증용 역할을 회수하고 닉네임을 초기화합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="인증을 초기화할 대상 멤버")
async def reset_user_verification(interaction: discord.Interaction, 유저: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if not interaction.guild or not momo_can_manage_target(interaction.user, 유저):
        await interaction.followup.send("❌ 관리진만 일반 멤버의 인증을 초기화할 수 있습니다.", ephemeral=True)
        return
    async with _jtc_lock((interaction.guild.id, "member_auth", 유저.id)):
        guild = interaction.guild
        member = await guild.fetch_member(유저.id)
        if not momo_can_manage_target(interaction.user, member):
            await interaction.followup.send("❌ 처리 권한이 없습니다.", ephemeral=True)
            return
        removed, failed = [], []
        for role in member.roles:
            if role.id not in get_approval_role_ids(guild.id):
                continue
            if not is_verification_role_allowed(guild, role):
                failed.append(role.name)
                continue
            try:
                await member.remove_roles(role, reason=f"쨈미나이 인증 초기화: {interaction.user}")
                removed.append(role.name)
            except discord.HTTPException:
                failed.append(role.name)
        if not failed:
            delete_guild_setting(guild.id, momo_probation_key(member.id))
        nick_msg = "닉네임 초기화 완료"
        try:
            await member.edit(nick=extract_pure_name(member.display_name)[:32] or None)
        except discord.HTTPException:
            nick_msg = "닉네임 초기화 실패 (권한 확인)"
        await interaction.followup.send(
            f"{'⚠️ 일부 처리 실패' if failed else '✅ 인증 초기화 처리'}\n회수: {', '.join(removed) or '없음'}\n실패/보호: {', '.join(failed) or '없음'}\n{nick_msg}", ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(name="인증메시지전송", description="[관리자 전용] 지정한 채널에 환영/인증 안내 메시지를 전송합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(채널="인증 메시지를 보낼 텍스트 채널 (생략 시 설정된 인증 안내 채널)")
async def send_verification_message(interaction: discord.Interaction, 채널: Optional[discord.TextChannel] = None):
    if not interaction.guild or not momo_feature(interaction.guild.id, "verification"):
        await interaction.response.send_message("❌ 인증 기능이 꺼져 있습니다.", ephemeral=True)
        return
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    if 채널 is None:
        configured_channel_id = get_guild_setting(interaction.guild.id, "welcome_channel_id")
        채널 = interaction.guild.get_channel(int(configured_channel_id)) if configured_channel_id else None
    if not isinstance(채널, discord.TextChannel) or 채널.guild.id != interaction.guild.id:
        await interaction.followup.send(
            "❌ 인증 안내 채널을 찾을 수 없습니다. `/설정 → 채널 설정`에서 인증 안내 채널을 지정하거나 명령어에 채널을 직접 입력하세요.",
            ephemeral=True,
        )
        return

    embed = create_welcome_embed(interaction.guild)
    try:
        await 채널.send(embed=embed, view=ApplyView())
        await interaction.response.send_message(f"✅ {채널.mention} 채널에 인증 신청 메시지를 전송했습니다!", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message(f"⚠️ {채널.mention} 채널에 메시지를 보낼 권한이 없습니다.", ephemeral=True)


@bot.tree.command(name="환영인증안내", description="[관리진 전용] 환영·인증 안내가 안 뜬 멤버에게 인증 신청 메시지를 다시 보냅니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="인증 안내를 다시 보낼 대상 멤버", 채널="안내를 보낼 텍스트 채널 (생략 시 설정된 인증 안내 채널)")
async def resend_join_verification(interaction: discord.Interaction, 유저: discord.Member,
                                   채널: Optional[discord.TextChannel] = None):
    # 채널 전송까지 기다리는 동안 3초 응답 제한을 넘기지 않도록 먼저 defer 한다.
    await interaction.response.defer(ephemeral=True)
    if not interaction.guild or not momo_feature(interaction.guild.id, "verification"):
        await interaction.followup.send("❌ 인증 기능이 꺼져 있습니다.", ephemeral=True)
        return
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리진만 사용할 수 있습니다.", ephemeral=True)
        return
    if 유저.bot:
        await interaction.followup.send("❌ 봇에게는 인증 안내를 보낼 수 없습니다.", ephemeral=True)
        return

    if 채널 is None:
        configured_channel_id = get_guild_setting(interaction.guild.id, "welcome_channel_id")
        try:
            채널 = interaction.guild.get_channel(int(configured_channel_id)) if configured_channel_id else None
        except (TypeError, ValueError):
            채널 = None
    if not isinstance(채널, discord.TextChannel) or 채널.guild.id != interaction.guild.id:
        await interaction.followup.send(
            "❌ 인증 안내 채널을 찾을 수 없습니다. `/설정 → 채널 설정`에서 인증 안내 채널을 지정하거나 명령어에 채널을 직접 입력하세요.",
            ephemeral=True,
        )
        return

    try:
        await 채널.send(
            content=유저.mention,
            embed=create_welcome_embed(interaction.guild),
            view=ApplyView(),
            allowed_mentions=discord.AllowedMentions(users=[유저], everyone=False, roles=False),
        )
    except discord.Forbidden:
        await interaction.followup.send(f"⚠️ {채널.mention} 채널에 메시지를 보낼 권한이 없습니다.", ephemeral=True)
        return
    except discord.HTTPException as exc:
        await interaction.followup.send(f"❌ 인증 안내 전송 중 Discord 오류가 발생했습니다: `{exc}`", ephemeral=True)
        return

    # 대상 멤버가 그 채널을 못 보면 안내가 뜨지 않으므로 관리자에게 함께 알려 준다.
    can_view = True
    try:
        permissions = 채널.permissions_for(유저)
        if inspect.isawaitable(permissions):
            permissions = await permissions
        can_view = getattr(permissions, "view_channel", True) is not False
    except Exception:
        can_view = True

    reply = f"✅ {채널.mention} 채널로 {유저.mention} 님에게 인증 신청 안내를 다시 보냈습니다!"
    if not can_view:
        reply += (
            f"\n⚠️ 참고: {유저.mention} 님에게 {채널.mention} 보기 권한이 없어 메시지가 보이지 않을 수 있습니다. "
            "채널 권한을 확인하거나 `채널` 옵션으로 볼 수 있는 채널을 지정해 주세요."
        )
    await interaction.followup.send(reply, ephemeral=True)
