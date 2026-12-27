"""쨈미나이 휴가 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from commands.voice import (  # noqa: F401
        parse_exempt_period,
    )
    from features.database import (  # noqa: F401
        log_voice_exempt_action,
    )

__all__ = [
    'VACATION_APPROVAL_SETTING_KEY',
    'VACATION_PENDING_SETTING_KEY',
    'VACATION_REQUEST_LOCKS',
    'VACATION_REGISTERED_VIEW_IDS',
    '_find_vacation_notice_channel',
    '_vacation_pending_requests',
    '_save_vacation_pending_requests',
    '_vacation_period_overlaps',
    '_vacation_request_embed',
    'VACATION_PROXY_CUSTOM_ID',
    '_register_vacation_by_admin',
    '_open_vacation_proxy',
    'VacationProxyModal',
    'VacationProxyMemberView',
    'VacationProxyButton',
    'VacationProxyView',
    'VacationApprovalView',
    'VacationRequestModal',
    'request_vacation',
    'configure_vacation_approval',
    'add_voice_exemption',
    'remove_voice_exemption',
    'list_voice_exemptions',
]


# =====================================================================
# 기능 코드: 휴가 버튼·모달·헬퍼
# =====================================================================


def _find_vacation_notice_channel(guild):
    """명령어 전용 채널 설정에서 지정한 /휴가신청 채널을 반환합니다."""
    if guild is None:
        return None

    channel_id = get_command_channel_rules(guild.id).get("휴가신청")
    if not channel_id:
        return None

    channel = guild.get_channel(int(channel_id))
    return channel if isinstance(channel, discord.TextChannel) else None












# --- 슬래시 명령어 세트 ---











# =====================================================================
# 🏖️ 길드원 셀프 휴가 신청 + 서버별 관리자 승인 설정
#    - vacation_approval_required: 서버별 승인 필요 여부 (기본 True)
#    - vacation_pending_requests: 승인 대기 신청 (SQLite guild_settings에 저장)
# =====================================================================
VACATION_APPROVAL_SETTING_KEY = "vacation_approval_required"
VACATION_PENDING_SETTING_KEY = "vacation_pending_requests"
VACATION_REQUEST_LOCKS: Dict[str, asyncio.Lock] = {}
VACATION_REGISTERED_VIEW_IDS: set[str] = set()


def _vacation_pending_requests(guild_id: int) -> dict:
    value = get_guild_setting(guild_id, VACATION_PENDING_SETTING_KEY, {})
    return value if isinstance(value, dict) else {}


def _save_vacation_pending_requests(guild_id: int, requests: dict) -> None:
    set_guild_setting(guild_id, VACATION_PENDING_SETTING_KEY, requests)


def _vacation_period_overlaps(guild_id: int, user_id: int, start_date, end_date) -> bool:
    existing = VOICE_EXEMPTIONS.get(guild_id, {}).get(str(user_id))
    period = parse_exempt_period(existing)
    if not period:
        return False
    old_start, old_end = period
    return max(start_date, old_start) <= min(end_date, old_end)


def _vacation_request_embed(guild: discord.Guild, request_id: str, data: dict, status: str = "pending"):
    member = guild.get_member(int(data.get("user_id", 0)))
    mention = member.mention if member else f"<@{data.get('user_id')}>"
    if status == "approved":
        title, color, footer = "🏖️ 휴가 신청 승인", MOMO_THEME_COLOR, "승인 완료"
    elif status == "rejected":
        title, color, footer = "🏖️ 휴가 신청 반려", MOMO_THEME_COLOR, "반려 완료"
    else:
        title, color, footer = "🏖️ 휴가 신청", MOMO_THEME_COLOR, f"신청 번호: {request_id}"
    embed = discord.Embed(title=title, color=color)
    embed.description = f"신청자: {mention}\n기간: `{data.get('start', '-')}` ~ `{data.get('until', '-')}`\n사유: {discord.utils.escape_mentions(str(data.get('reason', '-')))}"
    if status != "pending":
        embed.add_field(name="처리자", value=f"<@{data.get('reviewer_id', 0)}>", inline=True)
        embed.add_field(name="처리 상태", value=footer, inline=True)
    else:
        embed.set_footer(text=footer)
    return embed


VACATION_PROXY_CUSTOM_ID = "momo_vacation:proxy"


async def _register_vacation_by_admin(
    interaction: discord.Interaction, member, start_text: str, until_text: str, reason: str
) -> None:
    """관리자가 멤버 휴가를 대신 등록하고 휴가 채널에 임베드를 올린다. (응답은 미리 defer 되어 있어야 한다)

    /휴가신청과 같은 기록(VOICE_EXEMPT)에 저장한다. 관리자가 직접 넣는 것이라 승인 절차는 없다.
    """
    guild = interaction.guild
    today = datetime.now(KST).date()
    start_text, until_text = (start_text or "").strip(), (until_text or "").strip()
    try:
        until_date = datetime.strptime(until_text, "%Y-%m-%d").date()
        start_date = datetime.strptime(start_text, "%Y-%m-%d").date() if start_text else today
    except ValueError:
        await interaction.followup.send(
            "❌ 날짜 형식이 올바르지 않습니다. 반드시 `YYYY-MM-DD` 형식으로 입력해 주세요. (예: 2026-12-20)",
            ephemeral=True,
        )
        return
    if until_date < today:
        await interaction.followup.send("❌ 종료일은 오늘 또는 미래 날짜여야 합니다.", ephemeral=True)
        return
    if until_date < start_date:
        await interaction.followup.send("❌ 종료일은 시작일과 같거나 이후 날짜여야 합니다.", ephemeral=True)
        return
    if member.bot:
        await interaction.followup.send("❌ 봇의 휴가는 등록할 수 없습니다.", ephemeral=True)
        return

    reason = (reason or "").strip() or "휴가"
    start_text, until_text = start_date.isoformat(), until_date.isoformat()
    replaced = parse_exempt_period(VOICE_EXEMPTIONS.get(guild.id, {}).get(str(member.id)))
    await log_voice_exempt_action(guild, member.id, "add", {
        "start": start_text, "until": until_text, "reason": reason
    })

    days = (until_date - start_date).days + 1
    embed = discord.Embed(
        title="🏖️ 휴가 등록",
        description=f"대상: {member.mention}\n기간: `{start_text}` ~ `{until_text}` ({days}일)\n"
                    f"사유: {discord.utils.escape_mentions(reason)[:1000]}",
        color=MOMO_THEME_COLOR,
    )
    embed.add_field(name="대신 작성한 관리진", value=interaction.user.mention, inline=True)

    lines = [f"✅ {member.mention} 님의 휴가를 대신 등록했습니다. (`{start_text}` ~ `{until_text}`)"]
    if replaced and replaced[1] >= today:
        lines.append(f"기존 휴가(`{replaced[0]}` ~ `{replaced[1]}`)는 새 기간으로 바뀌었습니다.")
    # 휴가신청 채널이 지정되지 않았으면 지금 채널에 올린다.
    channel = _find_vacation_notice_channel(guild) or interaction.channel
    try:
        await channel.send(
            embed=embed, view=VacationProxyView(),
            allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False),
        )
    except (discord.HTTPException, AttributeError):
        lines.append("⚠️ 휴가 채널에 임베드를 올리지 못했습니다. 봇의 채널 권한을 확인해 주세요.")
    await interaction.followup.send("\n".join(lines), ephemeral=True)


async def _open_vacation_proxy(interaction: discord.Interaction):
    """[대신 작성] 버튼: 관리진에게만 멤버 고르는 칸을 띄운다."""
    if not interaction.guild or not is_momo_admin(interaction.user):
        await interaction.response.send_message("❌ 관리진만 휴가를 대신 작성할 수 있습니다.", ephemeral=True)
        return
    await interaction.response.send_message(
        "휴가를 대신 작성할 멤버를 골라 주세요.", view=VacationProxyMemberView(), ephemeral=True
    )


class VacationProxyModal(discord.ui.Modal, title="휴가 대신 작성"):
    def __init__(self, member):
        super().__init__(timeout=300)
        self.member = member
        self.start_input = discord.ui.TextInput(
            label="휴가 시작일 (비우면 오늘)", placeholder="YYYY-MM-DD (예: 2026-12-20)",
            max_length=10, required=False
        )
        self.end_input = discord.ui.TextInput(
            label="휴가 종료일", placeholder="YYYY-MM-DD (예: 2026-12-24)",
            min_length=8, max_length=10, required=True
        )
        self.reason_input = discord.ui.TextInput(
            label="휴가 사유", placeholder="휴가 사유를 입력해 주세요.",
            min_length=1, max_length=200, required=True, style=discord.TextStyle.paragraph
        )
        self.add_item(self.start_input)
        self.add_item(self.end_input)
        self.add_item(self.reason_input)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await _register_vacation_by_admin(
            interaction, self.member, self.start_input.value, self.end_input.value, self.reason_input.value
        )


class VacationProxyMemberView(discord.ui.View):
    """대신 작성할 멤버 고르기 (누른 관리진에게만 보임)."""
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="멤버 고르기", min_values=1, max_values=1)
    async def pick(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        await interaction.response.send_modal(VacationProxyModal(select.values[0]))


class VacationProxyButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="대신 작성", emoji="📝", style=discord.ButtonStyle.secondary,
            custom_id=VACATION_PROXY_CUSTOM_ID
        )

    async def callback(self, interaction: discord.Interaction):
        await _open_vacation_proxy(interaction)


class VacationProxyView(discord.ui.View):
    """휴가 임베드 아래 [대신 작성] 버튼. 재시작 후에도 작동하는 영구 View."""
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(VacationProxyButton())


class VacationApprovalView(discord.ui.View):
    """재시작 후에도 승인/반려 버튼이 작동하는 영구 View."""
    def __init__(self, request_id: str):
        super().__init__(timeout=None)
        self.request_id = str(request_id)
        approve = discord.ui.Button(
            label="휴가 승인", style=discord.ButtonStyle.success,
            custom_id=f"momo_vacation:approve:{self.request_id}", emoji="✅"
        )
        reject = discord.ui.Button(
            label="반려", style=discord.ButtonStyle.danger,
            custom_id=f"momo_vacation:reject:{self.request_id}", emoji="❌"
        )
        approve.callback = self.approve
        reject.callback = self.reject
        self.add_item(approve)
        self.add_item(reject)
        self.add_item(VacationProxyButton())

    async def _get_pending(self, interaction: discord.Interaction):
        if not interaction.guild:
            await interaction.response.send_message("서버 안에서만 처리할 수 있습니다.", ephemeral=True)
            return None
        if not is_momo_admin(interaction.user):
            await interaction.response.send_message("❌ 이 신청은 서버 관리진만 처리할 수 있습니다.", ephemeral=True)
            return None
        pending = _vacation_pending_requests(interaction.guild.id)
        data = pending.get(self.request_id)
        if not isinstance(data, dict):
            await interaction.response.send_message("이미 처리되었거나 만료된 휴가 신청입니다.", ephemeral=True)
            return None
        return pending, data

    async def approve(self, interaction: discord.Interaction):
        result = await self._get_pending(interaction)
        if result is None:
            return
        pending, data = result
        lock = VACATION_REQUEST_LOCKS.setdefault(self.request_id, asyncio.Lock())
        async with lock:
            pending = _vacation_pending_requests(interaction.guild.id)
            data = pending.get(self.request_id)
            if not isinstance(data, dict):
                await interaction.response.send_message("이미 다른 관리자가 처리한 신청입니다.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            user_id = int(data.get("user_id", 0))
            member = interaction.guild.get_member(user_id)
            if member is None:
                try:
                    member = await interaction.guild.fetch_member(user_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    member = None
            if member is None or member.bot or not is_target_member(member):
                pending.pop(self.request_id, None)
                _save_vacation_pending_requests(interaction.guild.id, pending)
                if interaction.message:
                    await interaction.message.edit(
                        content="⚠️ 신청자가 서버에 없거나 통화시간 관리 대상 역할이 없어 신청이 취소되었습니다.",
                        embed=None, view=None
                    )
                await interaction.followup.send("신청자가 서버에 없거나 관리 대상 역할이 없어 신청이 취소되었습니다.", ephemeral=True)
                return
            try:
                start_date = datetime.strptime(str(data["start"]), "%Y-%m-%d").date()
                end_date = datetime.strptime(str(data["until"]), "%Y-%m-%d").date()
            except (KeyError, TypeError, ValueError):
                await interaction.followup.send("신청 날짜 데이터가 올바르지 않습니다. 관리자에게 문의하세요.", ephemeral=True)
                return
            if _vacation_period_overlaps(interaction.guild.id, user_id, start_date, end_date):
                await interaction.followup.send(
                    "⚠️ 해당 멤버에게 겹치는 휴가가 이미 등록되어 있습니다. 기존 휴가를 해제한 뒤 처리하세요.",
                    ephemeral=True
                )
                return
            await log_voice_exempt_action(interaction.guild, user_id, "add", {
                "start": data["start"], "until": data["until"], "reason": data["reason"]
            })
            data = {**data, "reviewer_id": interaction.user.id}
            pending.pop(self.request_id, None)
            _save_vacation_pending_requests(interaction.guild.id, pending)
            if interaction.message:
                await interaction.message.edit(embed=_vacation_request_embed(interaction.guild, self.request_id, data, "approved"), view=VacationProxyView())
            await interaction.followup.send("✅ 휴가 신청을 승인했고 통화시간 감면을 등록했습니다.", ephemeral=True)
            try:
                await member.send(
                    f"✅ **{interaction.guild.name}** 서버에서 휴가 신청이 승인되었습니다.\n"
                    f"기간: {data['start']} ~ {data['until']}\n사유: {data['reason']}"
                )
            except discord.HTTPException:
                pass

    async def reject(self, interaction: discord.Interaction):
        result = await self._get_pending(interaction)
        if result is None:
            return
        pending, data = result
        lock = VACATION_REQUEST_LOCKS.setdefault(self.request_id, asyncio.Lock())
        async with lock:
            pending = _vacation_pending_requests(interaction.guild.id)
            data = pending.get(self.request_id)
            if not isinstance(data, dict):
                await interaction.response.send_message("이미 다른 관리자가 처리한 신청입니다.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            data = {**data, "reviewer_id": interaction.user.id}
            pending.pop(self.request_id, None)
            _save_vacation_pending_requests(interaction.guild.id, pending)
            if interaction.message:
                await interaction.message.edit(embed=_vacation_request_embed(interaction.guild, self.request_id, data, "rejected"), view=VacationProxyView())
            await interaction.followup.send("휴가 신청을 반려했습니다.", ephemeral=True)
            member = interaction.guild.get_member(int(data.get("user_id", 0)))
            if member:
                try:
                    await member.send(
                        f"❌ **{interaction.guild.name}** 서버에서 휴가 신청이 반려되었습니다.\n"
                        f"기간: {data.get('start')} ~ {data.get('until')}\n사유: {data.get('reason')}\n"
                        "자세한 내용은 서버 관리진에게 문의해 주세요."
                    )
                except discord.HTTPException:
                    pass


class VacationRequestModal(discord.ui.Modal, title="휴가 신청"):
    def __init__(self):
        super().__init__(timeout=300)
        self.start_input = discord.ui.TextInput(
            label="휴가 시작일", placeholder="YYYY-MM-DD (예: 2026-12-20)",
            min_length=10, max_length=10, required=True
        )
        self.end_input = discord.ui.TextInput(
            label="휴가 종료일", placeholder="YYYY-MM-DD (예: 2026-12-24)",
            min_length=10, max_length=10, required=True
        )
        self.reason_input = discord.ui.TextInput(
            label="휴가 사유", placeholder="휴가 사유를 입력해 주세요.",
            min_length=1, max_length=200, required=True,
            style=discord.TextStyle.paragraph
        )
        self.add_item(self.start_input)
        self.add_item(self.end_input)
        self.add_item(self.reason_input)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            await interaction.followup.send("서버 안에서만 휴가를 신청할 수 있습니다.", ephemeral=True)
            return
        if member.bot or not is_target_member(member):
            await interaction.followup.send("❌ 길드원 또는 수습생 역할이 있는 멤버만 휴가를 신청할 수 있습니다.", ephemeral=True)
            return
        try:
            start_date = datetime.strptime(self.start_input.value.strip(), "%Y-%m-%d").date()
            end_date = datetime.strptime(self.end_input.value.strip(), "%Y-%m-%d").date()
        except ValueError:
            await interaction.followup.send("날짜는 `YYYY-MM-DD` 형식으로 입력해 주세요. (예: 2026-12-20)", ephemeral=True)
            return
        today = datetime.now(KST).date()
        if start_date < today:
            await interaction.followup.send("휴가 시작일은 오늘 또는 미래 날짜로 입력해 주세요.", ephemeral=True)
            return
        if end_date < start_date:
            await interaction.followup.send("휴가 종료일은 시작일과 같거나 이후여야 합니다.", ephemeral=True)
            return
        if (end_date - start_date).days > 365:
            await interaction.followup.send("한 번에 신청할 수 있는 휴가 기간은 최대 366일입니다.", ephemeral=True)
            return

        reason = self.reason_input.value.strip()
        if not reason:
            await interaction.followup.send("휴가 사유를 입력해 주세요.", ephemeral=True)
            return
        if _vacation_period_overlaps(guild.id, member.id, start_date, end_date):
            await interaction.followup.send("⚠️ 해당 기간과 겹치는 휴가가 이미 등록되어 있습니다. 관리진에게 문의해 주세요.", ephemeral=True)
            return

        pending = _vacation_pending_requests(guild.id)
        if any(int(item.get("user_id", 0)) == member.id for item in pending.values() if isinstance(item, dict)):
            await interaction.followup.send("이미 처리 대기 중인 휴가 신청이 있습니다. 기존 신청이 처리된 뒤 다시 신청해 주세요.", ephemeral=True)
            return

        request_data = {
            "user_id": member.id,
            "start": start_date.isoformat(),
            "until": end_date.isoformat(),
            "reason": reason,
            "submitted_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"),
        }
        approval_required = bool(get_guild_setting(guild.id, VACATION_APPROVAL_SETTING_KEY, True))

        if not approval_required:
            await log_voice_exempt_action(guild, member.id, "add", {
                "start": request_data["start"], "until": request_data["until"], "reason": reason
            })
            await interaction.followup.send(
                f"✅ 휴가가 자동 등록되었습니다.\n기간: `{request_data['start']} ~ {request_data['until']}`\n"
                f"사유: {reason}\n해당 기간은 기존 서버의 휴가 감면 규칙에 따라 주간 통화 목표에서 제외됩니다.",
                ephemeral=True
            )
            notice_channel = _find_vacation_notice_channel(guild)
            if notice_channel:
                try:
                    await notice_channel.send(
                        embed=discord.Embed(
                            title="🏖️ 휴가 자동 등록",
                            description=f"{member.mention} 님의 휴가가 자동 등록되었습니다.\n"
                                        f"기간: `{request_data['start']} ~ {request_data['until']}`\n사유: {discord.utils.escape_mentions(reason)}",
                            color=MOMO_THEME_COLOR
                        ),
                        view=VacationProxyView(),
                        allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False)
                    )
                except discord.HTTPException:
                    pass
            return

        notice_channel = _find_vacation_notice_channel(guild)
        if notice_channel is None:
            await interaction.followup.send(
                "⚠️ 이 서버는 관리자 승인 방식으로 설정되어 있지만 휴가 신청 채널을 찾지 못했습니다.\n"
                "`/설정 → 서버 구성 → 명령어 채널`에서 **휴가신청** 채널을 지정한 뒤 다시 신청해 주세요. 또는 관리진이 `/설정 → 운영 · 기능 → 휴가 설정`(또는 `/휴가설정`)에서 승인 필요 여부를 변경할 수 있습니다.",
                ephemeral=True
            )
            return

        request_id = f"{guild.id}-{member.id}-{int(datetime.now(KST).timestamp())}"
        pending[request_id] = request_data
        _save_vacation_pending_requests(guild.id, pending)
        try:
            message = await notice_channel.send(
                embed=_vacation_request_embed(guild, request_id, request_data),
                view=VacationApprovalView(request_id),
                allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False)
            )
            request_data["message_id"] = message.id
            pending[request_id] = request_data
            _save_vacation_pending_requests(guild.id, pending)
            VACATION_REGISTERED_VIEW_IDS.add(request_id)
        except discord.HTTPException:
            pending.pop(request_id, None)
            _save_vacation_pending_requests(guild.id, pending)
            await interaction.followup.send("❌ 휴가 신청서를 채널에 전송하지 못했습니다. 채널 권한을 확인해 주세요.", ephemeral=True)
            return

        await interaction.followup.send(
            f"✅ 휴가 신청이 접수되었습니다. 관리진 승인 후 통화시간 감면이 적용됩니다.\n"
            f"기간: `{request_data['start']} ~ {request_data['until']}`",
            ephemeral=True
        )


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="휴가신청", description="휴가 기간과 사유를 입력해 통화시간 휴가를 신청합니다.")
@app_commands.guild_only()
async def request_vacation(interaction: discord.Interaction):
    if not interaction.guild:
        await interaction.response.send_message("서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if not isinstance(interaction.user, discord.Member) or interaction.user.bot or not is_target_member(interaction.user):
        await interaction.response.send_message("❌ 길드원 또는 수습생 역할이 있는 멤버만 휴가를 신청할 수 있습니다.", ephemeral=True)
        return
    await interaction.response.send_modal(VacationRequestModal())


@bot.tree.command(name="휴가설정", description="[관리자 전용] 이 서버의 휴가 신청 관리자 승인 여부를 설정하거나 조회합니다.")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(관리자승인필요="켜면 관리진 승인 후 휴가 적용, 끄면 신청 즉시 자동 적용")
async def configure_vacation_approval(
    interaction: discord.Interaction,
    관리자승인필요: Optional[bool] = None,
):
    if not interaction.guild:
        await interaction.response.send_message("서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 서버 관리자 또는 쨈미나이 관리진만 설정할 수 있습니다.", ephemeral=True)
        return
    if 관리자승인필요 is not None:
        set_guild_setting(interaction.guild.id, VACATION_APPROVAL_SETTING_KEY, bool(관리자승인필요))
    current = bool(get_guild_setting(interaction.guild.id, VACATION_APPROVAL_SETTING_KEY, True))
    mode = "관리자 승인 필요" if current else "신청 즉시 자동 등록"
    detail = (
        "신청은 `/설정 → 서버 구성 → 명령어 채널`에서 지정한 휴가신청 전용 채널에 올라오며, 관리진이 승인해야 통화시간 감면이 적용됩니다."
        if current else
        "신청 즉시 휴가가 등록되고 통화시간 감면이 적용됩니다. 별도 승인 버튼은 표시되지 않습니다."
    )
    await interaction.response.send_message(
        f"🏖️ **{interaction.guild.name} 휴가 설정**\n현재 방식: **{mode}**\n{detail}",
        ephemeral=True
    )


@bot.tree.command(name="통화예외등록", description="[관리자 전용] 멤버의 휴가(통화 출결 예외)를 대신 등록합니다.")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(
    유저="휴가를 대신 등록할 멤버",
    종료일="휴가 종료일 (형식: YYYY-MM-DD)",
    사유="휴가 및 예외 사유",
    시작일="휴가 시작일 (형식: YYYY-MM-DD, 생략하면 오늘)",
)
async def add_voice_exemption(
    interaction: discord.Interaction,
    유저: discord.Member,
    종료일: str,
    사유: str,
    시작일: Optional[str] = None,
):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    await _register_vacation_by_admin(interaction, 유저, 시작일 or "", 종료일, 사유)


@bot.tree.command(name="통화예외해제", description="[관리자 전용] 등록된 통화 출결 예외(휴가)를 즉시 해제합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="예외를 해제할 멤버")
async def remove_voice_exemption(interaction: discord.Interaction, 유저: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    # 시작일이 미래인 휴가도 해제할 수 있도록 오늘 면제 여부가 아니라 등록 여부로 확인한다.
    if str(유저.id) not in VOICE_EXEMPTIONS.get(interaction.guild.id, {}):
        await interaction.followup.send("⚠️ 해당 멤버는 현재 통화 예외자로 등록되어 있지 않습니다.", ephemeral=True)
        return

    await log_voice_exempt_action(interaction.guild, 유저.id, "remove", {})
    await interaction.followup.send(f"✅ {유저.mention} 님의 통화 출결 예외 상태가 해제되어 정상 집계됩니다.", ephemeral=True)


@bot.tree.command(name="통화예외목록", description="[관리자 전용] 현재 통화 출결 체크에서 면제 중인 휴가자 명단을 조회합니다.")
@app_commands.default_permissions(manage_guild=True)
async def list_voice_exemptions(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    guild_exempts = VOICE_EXEMPTIONS.get(interaction.guild.id, {})
    active_lines = []
    today = datetime.now(KST).date()

    for uid, info in guild_exempts.items():
        period = parse_exempt_period(info)
        if not period:
            continue
        start_date, u_date = period
        if today > u_date:
            continue
        start_text = str(info.get("start") or "").strip() or start_date.strftime("%Y-%m-%d")
        active_lines.append(f"• <@{uid}> - `{start_text} ~ {info['until']}` ({info['reason']})")

    if not active_lines:
        await interaction.followup.send("✨ 현재 통화 출결 예외(휴가)로 등록된 멤버가 없습니다.", ephemeral=True)
        return

    embed = discord.Embed(
        title=f"🏖️ [통화 출결 예외/휴가자 목록] (총 {len(active_lines)}명)",
        description="\n".join(active_lines),
        color=MOMO_THEME_COLOR
    )
    await interaction.followup.send(embed=embed, ephemeral=True)
