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
    'PROBATION_ALERT_CHANNEL_KEY',
    'probation_alert_channel',
    'momo_probation_backfill',
    'momo_probation_due_members',
    'momo_send_probation_alerts',
    'probation_alert_loop',
    'ProbationPromoteButton',
    'ProbationExtendButton',
]


# =====================================================================
# 기능 코드: 수습 종료 → 승급 대상 알림
# =====================================================================
PROBATION_ALERT_CHANNEL_KEY = "probation_alert_channel_id"
PROBATION_ALERT_HOUR = 9  # 새벽에 울리지 않도록 KST 오전 9시부터 보낸다.
PROBATION_EXTEND_DAYS = 7  # 알림 카드의 연장 버튼 한 번에 늘어나는 일수
_PROBATION_ALERT_ERROR_DATES = {}  # 전송 실패 로그는 서버마다 하루 한 번만 남긴다.


def probation_alert_channel(guild):
    """승급 알림 채널. 지정하지 않았으면 인증 관리 채널을 쓴다."""
    raw = (get_guild_setting(guild.id, PROBATION_ALERT_CHANNEL_KEY)
           or get_guild_setting(guild.id, "verify_admin_channel_id"))
    channel = guild.get_channel(int(raw)) if str(raw or "").isdigit() else None
    return channel if isinstance(channel, discord.TextChannel) else None


def _probation_members(guild):
    """아직 정식 길드원 역할이 없는 수습생."""
    full_ids = _configured_role_ids(guild.id, "guild_member_role_ids")
    return [member for member in guild.members
            if not member.bot and momo_is_probation(member)
            and not any(role.id in full_ids for role in member.roles)]


def momo_probation_backfill(guild):
    """기록이 없는 수습생(봇이 꺼진 사이 역할을 받은 경우 등)은 서버 가입일부터 센 기간을 등록한다."""
    days = momo_policy(guild.id)["probation_days"]
    for member in _probation_members(guild):
        if momo_probation_record(guild.id, member.id):
            continue
        joined = getattr(member, "joined_at", None) or datetime.now(KST)
        start = joined.astimezone(KST).date()
        set_guild_setting(guild.id, momo_probation_key(member.id), {
            "start": start.isoformat(),
            "end": (start + timedelta(days=days)).isoformat(),
            "estimated": True,
        })


def momo_probation_due_members(guild, today):
    """종료일이 됐고 그 종료일로 아직 알리지 않은 (멤버, 기록) 목록. 연장하면 새 종료일에 다시 알린다."""
    due = []
    for member in _probation_members(guild):
        record = momo_probation_record(guild.id, member.id)
        try:
            end = datetime.fromisoformat(record["end"]).date()
        except (KeyError, TypeError, ValueError):
            continue
        if end <= today and record.get("alert_card_end") != record["end"]:
            due.append((member, record))
    return sorted(due, key=lambda item: item[1]["end"])


def probation_card_embed(member, record, today, *, extended_by=None):
    """승급 대상 카드. extended_by를 주면 연장 완료 상태로 만든다."""
    guild = member.guild
    start = datetime.fromisoformat(record["start"]).date()
    total = (datetime.fromisoformat(record["end"]).date() - start).days
    extended = int(record.get("extended_days") or 0)
    name = discord.utils.escape_markdown(member.display_name)
    if extended_by is None:
        title = f"🔔 [승급 대상] {name}"
        description = (f"{member.mention} 님이 수습 기간(**{total}일**)을 채웠습니다!\n"
                       f"아래 버튼으로 **정식 길드원 승급** 또는 **수습 1주 연장(+{PROBATION_EXTEND_DAYS}일)**을 선택해 주세요.")
    else:
        title = f"⏳ [수습 기간 1주 연장 완료] {name}"
        description = (f"{member.mention} 님의 수습 기간을 **{record['end']}**까지 연장했습니다.\n"
                       "그날 다시 알려 드리며, 그 전에도 아래 버튼으로 승급할 수 있습니다.")
    embed = discord.Embed(title=title, description=description, color=MOMO_THEME_COLOR, timestamp=datetime.now(KST))
    role_ids = _configured_role_ids(guild.id, "probation_role_ids")
    embed.add_field(name="현재 직급", value=", ".join(r.name for r in member.roles if r.id in role_ids) or "수습생")
    embed.add_field(name="입단일 / 경과일" if record.get("estimated") else "수습 시작일 / 경과일",
                    value=f"{record['start']} (**{(today - start).days}일차**)")
    embed.add_field(name="연장 내역",
                    value=f"+{extended}일 연장됨 (총 목표 수습 기간: **{total}일**)" if extended else "없음")
    if extended_by is not None:
        embed.add_field(name="연장 처리자", value=extended_by.mention, inline=False)
    return embed


def probation_card_view(user_id, end, *, extended=False):
    view = discord.ui.View(timeout=None)
    view.add_item(ProbationPromoteButton(user_id))
    view.add_item(ProbationExtendButton(user_id, end, disabled=extended))
    return view


def _probation_promotion_role(guild, member, options):
    """후보가 하나면 그 역할, 여럿이면 '월영 수습생' → '월영 길드원'처럼 이름이 짝인 역할. 못 고르면 None."""
    if len(options) == 1:
        return options[0]
    probation_ids = _configured_role_ids(guild.id, "probation_role_ids")
    wanted = {role.name.replace("수습생", "길드원") for role in member.roles if role.id in probation_ids}
    matched = [role for role in options if role.name in wanted]
    return matched[0] if len(matched) == 1 else None


def _probation_role_options(guild):
    roles = [guild.get_role(rid) for rid in _configured_role_ids(guild.id, "guild_member_role_ids")]
    return [role for role in roles if is_verification_role_allowed(guild, role)]


async def _promote_probation_member(guild, actor, user_id, role=None):
    """/수습승급과 승급 버튼이 함께 쓰는 처리. (승급한 멤버, 안내 문구, 준 역할)을 돌려준다.

    실패하면 멤버 자리가 None이고, 세 번째 값은 역할을 직접 골라야 하는지 여부다.
    """
    async with _jtc_lock((guild.id, "member_auth", user_id)):
        try:
            member = await guild.fetch_member(user_id)
        except discord.NotFound:
            return None, "❌ 서버를 나간 멤버입니다.", False
        if not momo_can_manage_target(actor, member) or not momo_is_probation(member):
            return None, "❌ 승급 권한이 없거나 대상이 일반 수습생이 아닙니다.", False
        options = _probation_role_options(guild)
        role = role or _probation_promotion_role(guild, member, options)
        if role not in options:
            return None, "❌ /설정에서 등록한 정식 길드원 역할을 지정해 주세요.", bool(options)
        probation_roles = [r for r in member.roles if r.id in _configured_role_ids(guild.id, "probation_role_ids")]
        if any(not is_verification_role_allowed(guild, r) or r == role for r in probation_roles):
            return None, "❌ 수습 역할의 권한 또는 분류를 확인해 주세요.", False
        try:
            await member.add_roles(role, reason=f"쨈미나이 수습 승급: {actor}")
        except discord.HTTPException:
            return None, "❌ 길드원 역할 부여 실패. 봇 역할 순서와 권한을 확인하세요.", False
        try:
            await member.remove_roles(*probation_roles, reason=f"쨈미나이 수습 승급: {actor}")
        except discord.HTTPException:
            return None, "⚠️ 정식 역할은 부여됐으나 수습 역할 회수에 실패했습니다. 권한 확인 후 재시도하세요.", False
        delete_guild_setting(guild.id, momo_probation_key(member.id))
    return member, f"✅ {member.mention} 정식 승급 완료: {role.mention}", role


async def _send_promotion_dm(guild, member, role):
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


def _extend_probation_record(guild_id, user_id, days):
    """종료일(이미 지났으면 오늘)에서 days일 늘린 기록을 저장하고 돌려준다. 기록이 없으면 None."""
    record = momo_probation_record(guild_id, user_id)
    if not record:
        return None
    end = datetime.fromisoformat(record["end"]).date()
    record = {**record,
              "end": (max(end, datetime.now(KST).date()) + timedelta(days=days)).isoformat(),
              "extended_days": int(record.get("extended_days") or 0) + days}
    set_guild_setting(guild_id, momo_probation_key(user_id), record)
    return record


async def _close_probation_card(message, title, actor=None):
    """처리가 끝난 카드의 제목을 바꾸고 버튼을 없앤다."""
    embed = message.embeds[0].copy() if message.embeds else discord.Embed(color=MOMO_THEME_COLOR)
    name = (embed.title or "").partition("] ")[2]
    embed.title = f"{title} {name}".strip()
    embed.description = None
    if actor is not None:
        embed.add_field(name="승급 처리자", value=actor.mention, inline=False)
    try:
        await message.edit(embed=embed, view=None, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass  # 카드가 지워졌어도 처리 결과에는 영향이 없다.


async def _promote_from_card(interaction, message, user_id, role=None):
    guild = interaction.guild
    member, text, extra = await _promote_probation_member(guild, interaction.user, user_id, role)
    if member is None and extra:
        options = _probation_role_options(guild)[:25]
        await interaction.followup.send("승급할 길드원 역할을 골라 주세요.",
                                        view=ProbationRolePickView(message, user_id, options), ephemeral=True)
        return
    await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    if member is not None:
        await _close_probation_card(message, "🎉 [정식 길드원 승급 완료]", interaction.user)
        await _send_promotion_dm(guild, member, extra)


class ProbationRolePickView(discord.ui.View):
    """길드원 역할이 여러 개라 자동으로 고를 수 없을 때, 누른 관리진에게만 보이는 선택 메뉴."""

    def __init__(self, message, user_id, options):
        super().__init__(timeout=180)
        self.message, self.user_id = message, user_id
        select = discord.ui.Select(placeholder="길드원 역할 선택", options=[
            discord.SelectOption(label=role.name[:100], value=str(role.id)) for role in options])
        select.callback = self.pick
        self.select = select
        self.add_item(select)

    async def pick(self, interaction: discord.Interaction):
        await interaction.response.defer()
        role = interaction.guild.get_role(int(self.select.values[0]))
        await _promote_from_card(interaction, self.message, self.user_id, role)


async def _probation_card_target(interaction, user_id):
    """버튼을 누른 사람과 대상을 확인한다. 처리할 수 없으면 안내하고 None을 돌려준다."""
    await interaction.response.defer()
    guild = interaction.guild
    if not guild or not can_review_verification(interaction.user):
        await interaction.followup.send("❌ 관리진만 처리할 수 있습니다.", ephemeral=True)
        return None
    member = guild.get_member(user_id)
    if member is None or not momo_is_probation(member):
        await _close_probation_card(interaction.message, "✔️ [처리 종료]")
        await interaction.followup.send("이미 승급했거나 서버를 나간 멤버입니다.", ephemeral=True)
        return None
    if not momo_can_manage_target(interaction.user, member):
        await interaction.followup.send("❌ 이 멤버를 처리할 권한이 없습니다.", ephemeral=True)
        return None
    return member


class ProbationPromoteButton(discord.ui.DynamicItem[discord.ui.Button], template=r"probation_promote:(?P<user_id>\d+)"):
    def __init__(self, user_id: int):
        self.user_id = int(user_id)
        super().__init__(discord.ui.Button(
            label="정식 길드원 승급", emoji="⬆️", style=discord.ButtonStyle.success,
            custom_id=f"probation_promote:{self.user_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item, match: re.Match):
        return cls(int(match.group("user_id")))

    async def callback(self, interaction: discord.Interaction):
        if await _probation_card_target(interaction, self.user_id):
            await _promote_from_card(interaction, interaction.message, self.user_id)


class ProbationExtendButton(discord.ui.DynamicItem[discord.ui.Button],
                            template=r"probation_extend:(?P<user_id>\d+):(?P<end>\d{4}-\d{2}-\d{2})"):
    """카드를 보낼 때의 종료일을 함께 담아, 여러 명이 눌러도 한 번만 연장되게 한다."""

    def __init__(self, user_id: int, end: str, disabled: bool = False):
        self.user_id, self.end = int(user_id), end
        super().__init__(discord.ui.Button(
            label=f"수습 1주 연장 (+{PROBATION_EXTEND_DAYS}일)", emoji="⏳", style=discord.ButtonStyle.secondary,
            custom_id=f"probation_extend:{self.user_id}:{end}", disabled=disabled,
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item, match: re.Match):
        return cls(int(match.group("user_id")), match.group("end"))

    async def callback(self, interaction: discord.Interaction):
        member = await _probation_card_target(interaction, self.user_id)
        if member is None:
            return
        guild = interaction.guild
        async with _jtc_lock((guild.id, "member_auth", self.user_id)):
            record = momo_probation_record(guild.id, self.user_id)
            if not record or record["end"] != self.end:
                end = f" 현재 종료 예정일은 {record['end']}입니다." if record else ""
                await interaction.followup.send(f"이미 처리된 카드입니다.{end}", ephemeral=True)
                return
            record = _extend_probation_record(guild.id, self.user_id, PROBATION_EXTEND_DAYS)
        await interaction.message.edit(
            embed=probation_card_embed(member, record, datetime.now(KST).date(), extended_by=interaction.user),
            view=probation_card_view(self.user_id, self.end, extended=True),
            allowed_mentions=discord.AllowedMentions.none(),
        )


async def _probation_alert_failed(guild, today, detail):
    if _PROBATION_ALERT_ERROR_DATES.get(guild.id) == today:
        return
    _PROBATION_ALERT_ERROR_DATES[guild.id] = today
    await send_error_log(guild, "수습 종료 승급 알림 전송 실패", detail)


async def momo_send_probation_alerts(guild, now=None):
    """수습 기간이 끝난 멤버마다 승급·연장 버튼이 달린 카드를 한 번씩 보내고, 보낸 수를 돌려준다."""
    now = now or datetime.now(KST)
    if now.hour < PROBATION_ALERT_HOUR or not momo_feature(guild.id, "probation_alert"):
        return 0
    momo_probation_backfill(guild)
    today = now.date()
    due = momo_probation_due_members(guild, today)
    if not due:
        return 0
    channel = probation_alert_channel(guild)
    if channel is None:
        await _probation_alert_failed(
            guild, today, "/설정 → 서버 구성 → 채널 설정 → 텍스트 채널에서 승급 알림 채널을 지정해 주세요.")
        return 0

    sent = 0
    for member, record in due:
        try:
            await channel.send(
                embed=probation_card_embed(member, record, today),
                view=probation_card_view(member.id, record["end"]),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as exc:
            await _probation_alert_failed(
                guild, today, f"채널: {channel.mention}\n오류: {type(exc).__name__}: {exc}")
            break
        # 전송하는 사이 승급·연장됐으면 바뀐 기록을 덮어쓰지 않는다.
        if momo_probation_record(guild.id, member.id) == record:
            set_guild_setting(guild.id, momo_probation_key(member.id), {**record, "alert_card_end": record["end"]})
        sent += 1
    return sent


@tasks.loop(minutes=10)
async def probation_alert_loop():
    for guild in bot.guilds:
        try:
            await momo_send_probation_alerts(guild)
        except Exception:
            await _probation_alert_failed(guild, datetime.now(KST).date(), traceback.format_exc())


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
    async with _jtc_lock((interaction.guild.id, "member_auth", 유저.id)):
        record = _extend_probation_record(interaction.guild.id, 유저.id, 일수)
    if not record:
        await interaction.followup.send("먼저 /수습등록을 실행해 주세요.", ephemeral=True); return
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
    member, text, extra = await _promote_probation_member(interaction.guild, interaction.user, 유저.id, 역할)
    await interaction.followup.send(text, ephemeral=True)
    if member is not None:
        await _send_promotion_dm(interaction.guild, member, extra)
