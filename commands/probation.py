"""쨈미나이 수습 관리 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from commands.voice import (  # noqa: F401
        _jtc_lock,
    )
    from momo_app import (  # noqa: F401
        _configured_role_ids,
    )

__all__ = [
    'momo_probation_register',
    'momo_probation_extend',
    'momo_probation_list',
    'momo_probation_promote',
]


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="수습등록", description="[관리진 전용] 수습생 역할이 있는 멤버의 수습 기간을 등록하거나 재설정합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="수습생 역할을 가진 멤버", 기간="수습 기간(일), 생략 시 서버 기본값")
async def momo_probation_register(interaction: discord.Interaction, 유저: discord.Member, 기간: Optional[app_commands.Range[int, 1, 365]] = None):
    await interaction.response.defer(ephemeral=True)
    if not interaction.guild or not momo_can_manage_target(interaction.user, 유저) or not momo_is_probation(유저):
        await interaction.followup.send("❌ 관리진만 일반 수습생의 기간을 등록할 수 있습니다.", ephemeral=True); return
    record = momo_start_probation(interaction.guild.id, 유저.id, 기간)
    await interaction.followup.send(f"✅ {유저.mention} 수습 기간: {record['start']} ~ {record['end']}", ephemeral=True)


@bot.tree.command(name="수습연장", description="[관리진 전용] 수습 기간을 지정한 일수만큼 연장합니다.")
@app_commands.default_permissions(manage_guild=True)
async def momo_probation_extend(interaction: discord.Interaction, 유저: discord.Member, 일수: app_commands.Range[int, 1, 365]):
    await interaction.response.defer(ephemeral=True)
    if not interaction.guild or not momo_can_manage_target(interaction.user, 유저) or not momo_is_probation(유저):
        await interaction.followup.send("❌ 관리진만 일반 수습생의 기간을 연장할 수 있습니다.", ephemeral=True); return
    record = momo_probation_record(interaction.guild.id, 유저.id)
    if not record:
        await interaction.followup.send("먼저 /수습등록을 실행해 주세요.", ephemeral=True); return
    record = dict(record)
    end = datetime.fromisoformat(record["end"]).date()
    record["end"] = (max(end, datetime.now(KST).date()) + timedelta(days=일수)).isoformat()
    set_guild_setting(interaction.guild.id, momo_probation_key(유저.id), record)
    await interaction.followup.send(f"✅ {유저.mention} 수습 종료 예정일: {record['end']}", ephemeral=True)


@bot.tree.command(name="수습목록", description="[관리진 전용] 현재 수습생과 종료 예정일을 조회합니다.")
@app_commands.default_permissions(manage_guild=True)
async def momo_probation_list(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not interaction.guild or not can_review_verification(interaction.user):
        await interaction.followup.send("❌ 관리진만 조회할 수 있습니다.", ephemeral=True); return
    guild = interaction.guild
    lines = []
    for member in guild.members:
        if member.bot or not momo_is_probation(member):
            continue
        record = momo_probation_record(guild.id, member.id)
        end_label = f"{record['end']}까지" if record else "기간 미등록"
        lines.append(f"{member.display_name} ({member.id}) · {end_label}")
    # A file avoids the Discord embed's character limit for large guilds.
    if len("\n".join(lines)) > 1700:
        import io
        await interaction.followup.send(f"수습생 {len(lines)}명", file=discord.File(io.BytesIO("\n".join(lines).encode("utf-8-sig")), filename="jemini-probation.txt"), ephemeral=True)
    else:
        await interaction.followup.send(f"🌱 수습생 {len(lines)}명\n" + ("\n".join(lines) or "없음"), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(name="수습승급", description="[관리진 전용] 수습생에게 정식 길드원 역할을 부여하고 수습 역할을 회수합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="승급 대상 수습생", 역할="정식 길드원 역할 (여러 역할이 등록된 경우 선택)")
async def momo_probation_promote(interaction: discord.Interaction, 유저: discord.Member, 역할: Optional[discord.Role] = None):
    await interaction.response.defer(ephemeral=True)
    if not interaction.guild or not momo_can_manage_target(interaction.user, 유저):
        await interaction.followup.send("❌ 승급 권한이 없습니다.", ephemeral=True); return
    guild = interaction.guild
    async with _jtc_lock((guild.id, "member_auth", 유저.id)):
        member = await guild.fetch_member(유저.id)
        if not momo_can_manage_target(interaction.user, member) or not momo_is_probation(member):
            await interaction.followup.send("❌ 대상이 일반 수습생이 아닙니다.", ephemeral=True); return
        options = [guild.get_role(rid) for rid in _configured_role_ids(guild.id, "guild_member_role_ids")]
        options = [role for role in options if is_verification_role_allowed(guild, role)]
        role = 역할 or (options[0] if len(options) == 1 else None)
        if role not in options:
            await interaction.followup.send("❌ /설정에서 등록한 정식 길드원 역할을 지정해 주세요.", ephemeral=True); return
        probation_roles = [r for r in member.roles if r.id in _configured_role_ids(guild.id, "probation_role_ids")]
        if any(not is_verification_role_allowed(guild, r) or r == role for r in probation_roles):
            await interaction.followup.send("❌ 수습 역할의 권한 또는 분류를 확인해 주세요.", ephemeral=True); return
        try:
            await member.add_roles(role, reason=f"쨈미나이 수습 승급: {interaction.user}")
        except discord.HTTPException:
            await interaction.followup.send("❌ 길드원 역할 부여 실패. 봇 역할 순서와 권한을 확인하세요.", ephemeral=True); return
        try:
            await member.remove_roles(*probation_roles, reason=f"쨈미나이 수습 승급: {interaction.user}")
        except discord.HTTPException:
            await interaction.followup.send("⚠️ 정식 역할은 부여됐으나 수습 역할 회수에 실패했습니다. 권한 확인 후 재시도하세요.", ephemeral=True); return
        delete_guild_setting(guild.id, momo_probation_key(member.id))
        await interaction.followup.send(f"✅ {member.mention} 정식 승급 완료: {role.mention}", ephemeral=True)
        try:
            template = momo_get_message_template(guild.id, "promotion_dm_template")
            content = momo_render_message_template(template, momo_message_values(member, role=role))
            await member.send(content=content[:2000], allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as exc:
            await send_error_log(
                guild,
                "승급 축하 DM 발송 실패",
                f"대상: {member} ({member.id})\n역할: {role.name} ({role.id})\n오류: {type(exc).__name__}: {exc}",
            )
