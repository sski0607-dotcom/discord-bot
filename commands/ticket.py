"""쨈미나이 티켓 문의 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from commands.settings import (  # noqa: F401
        SettingsBaseView,
        _settings_category_label,
        _settings_channel_label,
        _settings_role_label,
    )
    from momo_app import (  # noqa: F401
        _configured_role_ids,
    )

__all__ = [
    'TICKET_TYPES',
    'TICKET_TOPIC_PREFIX',
    'momo_ticket_parse_topic',
    'momo_ticket_topic',
    'momo_ticket_status_label',
    'momo_update_ticket_card_status',
    'momo_sync_ticket_card_in_channel',
    'momo_reconcile_ticket_access',
    'momo_ticket_staff_roles',
    'momo_is_ticket_staff',
    'momo_ticket_log',
    'momo_refresh_legacy_ticket_controls',
    'momo_remove_legacy_ticket_claim_buttons',
    'momo_ticket_transcript',
    'momo_ticket_transcript_background',
    'momo_ticket_temp_reply',
    'TicketTypeSelect',
    'TicketPanelView',
    'TicketCreateModal',
    'TicketControlView',
    'TicketTextChannelSelect',
    'TicketCategorySelect',
    'TicketStaffRoleSelect',
    'TicketSettingsView',
    'momo_ticket_panel_send',
]


# =====================================================================
# 기능 코드: 티켓 문의 버튼·모달·헬퍼
# =====================================================================


# =====================================================================
# 🎫 MOMO 서버별 티켓 문의 시스템
# =====================================================================
TICKET_TYPES = {
    "general": ("💬 일반 문의", "일반적인 질문이나 도움이 필요한 내용"),
    "report": ("🚨 신고 및 분쟁", "이용자 신고 또는 분쟁 관련 문의"),
    "suggestion": ("💡 건의 및 개선 요청", "서버 운영이나 기능에 대한 제안"),
    "bug": ("🐞 오류 및 버그 제보", "봇 또는 서버 기능의 오류 제보"),
    "other": ("📌 기타 문의", "위 유형에 해당하지 않는 문의"),
}
TICKET_TOPIC_PREFIX = "MOMO_TICKET|"


def momo_ticket_parse_topic(topic: Optional[str]) -> Optional[dict]:
    if not topic or not topic.startswith(TICKET_TOPIC_PREFIX):
        return None
    result = {}
    for part in topic.split("|")[1:]:
        if "=" in part:
            key, value = part.split("=", 1)
            result[key] = value
    try:
        result["owner"] = int(result.get("owner", "0"))
        result["assigned"] = int(result.get("assigned", "0"))
    except (TypeError, ValueError):
        return None
    result.setdefault("status", "open")
    result.setdefault("type", "other")
    return result


def momo_ticket_topic(data: dict) -> str:
    return (
        f"{TICKET_TOPIC_PREFIX}owner={int(data.get('owner', 0))}"
        f"|type={data.get('type', 'other')}"
        f"|status={data.get('status', 'open')}"
        f"|assigned={int(data.get('assigned', 0))}"
        f"|created={int(data.get('created', 0))}"
        f"|number={int(data.get('number', 0))}"
    )[:1024]


def momo_ticket_status_label(status: str) -> str:
    return "🔒 종료됨" if status == "closed" else "🟢 진행 중"


async def momo_update_ticket_card_status(
    message: Optional[discord.Message],
    status: str,
) -> bool:
    """티켓 원본 카드의 상태 표시와 상태별 버튼을 갱신한다."""
    if message is None or not message.embeds:
        return False

    for original_embed in message.embeds:
        if "문의 티켓" not in (original_embed.title or ""):
            continue

        updated_embed = discord.Embed.from_dict(original_embed.to_dict())
        updated_embed.clear_fields()

        for field in original_embed.fields:
            if field.name != "상태":
                updated_embed.add_field(
                    name=field.name,
                    value=field.value,
                    inline=field.inline,
                )

        updated_embed.insert_field_at(
            0,
            name="상태",
            value=momo_ticket_status_label(status),
            inline=True,
        )
        updated_embed.color = MOMO_THEME_COLOR

        try:
            await message.edit(
                embed=updated_embed,
                view=TicketControlView(status=status),
            )
            return True
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"[티켓 카드 상태 갱신 실패] message={message.id}: {exc}", flush=True)
            return False

    return False


async def momo_sync_ticket_card_in_channel(
    channel: discord.TextChannel,
    status: str,
) -> bool:
    """채널 안의 원본 티켓 카드를 찾아 topic 상태와 즉시 동기화한다."""
    try:
        async for message in channel.history(limit=100, oldest_first=True):
            if not message.author.bot:
                continue
            if any("문의 티켓" in (embed.title or "") for embed in message.embeds):
                return await momo_update_ticket_card_status(message, status)
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(
            f"[티켓 카드 검색 실패] channel={channel.id}: {exc}",
            flush=True,
        )
    return False


async def momo_reconcile_ticket_access(guild: discord.Guild) -> int:
    """티켓 topic 상태를 기준으로 문의자 채널 권한을 재동기화한다."""
    repaired = 0
    for channel in guild.text_channels:
        meta = momo_ticket_parse_topic(channel.topic)
        if not meta:
            continue

        owner_id = int(meta.get("owner", 0))
        if not owner_id:
            continue

        owner = guild.get_member(owner_id)
        if owner is None:
            try:
                owner = await guild.fetch_member(owner_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                continue

        is_open = meta.get("status", "open") == "open"
        overwrite = channel.overwrites_for(owner)
        desired = (True if is_open else False)

        # open이면 문의자가 다시 볼 수 있고, closed면 문의자에게 숨겨져야 한다.
        if (
            overwrite.view_channel is desired
            and (not is_open or (
                overwrite.send_messages is True
                and overwrite.read_message_history is True
            ))
        ):
            continue

        overwrite.view_channel = desired
        overwrite.send_messages = desired
        overwrite.read_message_history = desired

        try:
            await channel.set_permissions(
                owner,
                overwrite=overwrite,
                reason=(
                    "쨈미나이 티켓 상태/접근 권한 동기화: "
                    + ("진행 중" if is_open else "종료됨")
                ),
            )
            repaired += 1
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(
                f"[티켓 접근 권한 동기화 실패] "
                f"{guild.name}/{channel.name} owner={owner_id}: {exc}",
                flush=True,
            )

    if repaired:
        print(
            f"[티켓 접근 권한 동기화] {guild.name}: {repaired}개 채널",
            flush=True,
        )
    return repaired


def momo_ticket_staff_roles(guild: discord.Guild) -> list[discord.Role]:
    role_ids = _configured_role_ids(guild.id, "ticket_staff_role_ids")
    if not role_ids:
        role_ids = _configured_role_ids(guild.id, "staff_role_ids")
    return [role for rid in role_ids if (role := guild.get_role(rid)) is not None]


def momo_is_ticket_staff(member: discord.Member) -> bool:
    if is_momo_admin(member):
        return True
    role_ids = _configured_role_ids(member.guild.id, "ticket_staff_role_ids")
    return any(role.id in role_ids for role in member.roles)


async def momo_ticket_log(
    guild: discord.Guild,
    action: str,
    *,
    channel: Optional[discord.TextChannel] = None,
    actor: Optional[discord.abc.User] = None,
    owner_id: Optional[int] = None,
    ticket_type: Optional[str] = None,
    transcript: Optional[str] = None,
):
    """티켓 이벤트를 DB에 기록하고 설정된 티켓 로그 채널에도 게시한다."""
    ticket_meta = momo_ticket_parse_topic(channel.topic) if channel else None
    payload = {
        "action": action,
        "channel_id": channel.id if channel else None,
        "channel_name": channel.name if channel else None,
        "actor_id": actor.id if actor else None,
        "owner_id": owner_id,
        "ticket_type": ticket_type,
        "ticket_number": ticket_meta.get("number") if ticket_meta else None,
        "at": discord.utils.utcnow().isoformat(),
    }

    db_saved = False
    try:
        storage.append_event(guild.id, "TICKET_LOG", payload)
        db_saved = True
    except Exception as exc:
        print(f"[티켓 로그 DB 오류] guild={guild.id} action={action}: {exc}", flush=True)

    raw_log_id = get_guild_setting(guild.id, "ticket_log_channel_id")
    if not raw_log_id:
        print(
            f"[티켓 로그 채널 미설정] guild={guild.id} action={action}. "
            "설정 → 티켓 설정 → 티켓 로그 채널을 지정해야 합니다.",
            flush=True,
        )
        return False

    try:
        log_channel_id = int(raw_log_id)
    except (TypeError, ValueError):
        print(f"[티켓 로그 채널 ID 오류] guild={guild.id}: {raw_log_id!r}", flush=True)
        return False

    log_channel = guild.get_channel(log_channel_id)
    if log_channel is None:
        try:
            log_channel = await guild.fetch_channel(log_channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            print(
                f"[티켓 로그 채널 조회 실패] guild={guild.id} "
                f"channel={log_channel_id}: {type(exc).__name__}: {exc}",
                flush=True,
            )
            return False

    if not isinstance(log_channel, discord.TextChannel) or log_channel.guild.id != guild.id:
        print(f"[티켓 로그 채널 유형 오류] guild={guild.id} channel={log_channel_id}", flush=True)
        return False

    bot_member = guild.me
    if bot_member is None and bot.user is not None:
        bot_member = guild.get_member(bot.user.id)
    if bot_member is None:
        print(f"[티켓 로그 봇 멤버 조회 실패] guild={guild.id}", flush=True)
        return False

    permissions = log_channel.permissions_for(bot_member)
    missing = []
    if not permissions.view_channel:
        missing.append("채널 보기")
    if not permissions.send_messages:
        missing.append("메시지 보내기")
    if not permissions.embed_links:
        missing.append("링크 첨부(임베드)")
    if transcript is not None and not permissions.attach_files:
        print(
            f"[티켓 로그 첨부 권한 부족] guild={guild.id} channel={log_channel.id}: "
            "대화 기록 파일은 생략하고 이벤트 로그만 전송합니다.",
            flush=True,
        )
        transcript = None
    if missing:
        print(
            f"[티켓 로그 권한 부족] guild={guild.id} channel={log_channel.id}: "
            + ", ".join(missing),
            flush=True,
        )
        return False

    title_map = {
        "created": "🎫 티켓 생성",
        "closed": "🔒 티켓 종료",
        "reopened": "🔓 티켓 재개",
        "deleted": "🗑️ 티켓 삭제",
    }
    embed = discord.Embed(
        title=title_map.get(action, "🎫 티켓 기록"),
        color=MOMO_THEME_COLOR,
        timestamp=discord.utils.utcnow(),
    )
    if channel:
        ticket_number = ticket_meta.get("number") if ticket_meta else None
        ticket_label = f"#{int(ticket_number):04d}" if ticket_number else channel.name
        embed.add_field(name="티켓 번호", value=ticket_label, inline=True)
        embed.add_field(name="티켓 채널", value=f"#{channel.name} (`{channel.id}`)", inline=False)
        embed.set_footer(text=f"MOMO_TICKET_CHANNEL_ID:{channel.id}")
    if owner_id:
        embed.add_field(name="문의자", value=f"<@{owner_id}> (`{owner_id}`)", inline=True)
    if ticket_type:
        embed.add_field(
            name="문의 유형",
            value=TICKET_TYPES.get(ticket_type, TICKET_TYPES["other"])[0],
            inline=True,
        )
    if actor:
        embed.add_field(name="처리자", value=f"{actor.mention} (`{actor.id}`)", inline=True)
    if not db_saved:
        embed.add_field(name="기록 상태", value="DB 저장 실패 · 채널 로그만 전송", inline=False)

    try:
        if transcript is not None:
            safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "-", channel.name if channel else "ticket")[:70]
            file = discord.File(
                io.BytesIO(transcript.encode("utf-8-sig")),
                filename=f"{safe_name}-transcript.txt",
            )
            await log_channel.send(
                embed=embed,
                file=file,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            await log_channel.send(
                embed=embed,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        print(
            f"[티켓 로그 전송 완료] guild={guild.id} channel={log_channel.id} action={action}",
            flush=True,
        )
        return True
    except discord.Forbidden as exc:
        print(
            f"[티켓 로그 전송 권한 거부] guild={guild.id} channel={log_channel.id}: {exc}",
            flush=True,
        )
        return False
    except discord.HTTPException as exc:
        print(
            f"[티켓 로그 전송 실패] guild={guild.id} channel={log_channel.id}: {exc}",
            flush=True,
        )
        return False


async def momo_refresh_legacy_ticket_controls(guild: discord.Guild) -> int:
    """기존 티켓 카드의 상태 문구와 버튼 활성 상태를 topic 기준으로 강제 동기화한다."""
    updated_count = 0
    for channel in guild.text_channels:
        meta = momo_ticket_parse_topic(channel.topic)
        if not meta:
            continue

        status = meta.get("status", "open")
        status_label = momo_ticket_status_label(status)

        try:
            async for message in channel.history(limit=100, oldest_first=True):
                if not message.author.bot:
                    continue

                ticket_embed_index = next(
                    (
                        i for i, embed in enumerate(message.embeds)
                        if "문의 티켓" in (embed.title or "")
                    ),
                    None,
                )
                if ticket_embed_index is None:
                    continue

                original_embed = message.embeds[ticket_embed_index]
                cleaned_embed = discord.Embed.from_dict(original_embed.to_dict())
                cleaned_embed.clear_fields()

                for field in original_embed.fields:
                    if field.name not in ("담당자", "상태"):
                        cleaned_embed.add_field(
                            name=field.name,
                            value=field.value,
                            inline=field.inline,
                        )

                cleaned_embed.insert_field_at(
                    0,
                    name="상태",
                    value=status_label,
                    inline=True,
                )
                cleaned_embed.color = MOMO_THEME_COLOR

                embeds = list(message.embeds)
                embeds[ticket_embed_index] = cleaned_embed

                # 이전 버전에서 모든 버튼이 활성화된 카드도 매번 상태에 맞춰 고친다.
                await message.edit(
                    embeds=embeds,
                    view=TicketControlView(status=status),
                )
                updated_count += 1
                break

        except discord.Forbidden:
            print(
                f"[티켓 UI 갱신 권한 부족] {guild.name} / {channel.name}",
                flush=True,
            )
        except discord.HTTPException as exc:
            print(
                f"[티켓 UI 갱신 실패] {guild.name} / {channel.name}: {exc}",
                flush=True,
            )

    if updated_count:
        print(
            f"[티켓 UI 상태 동기화] {guild.name}: 기존 티켓 {updated_count}개",
            flush=True,
        )
    return updated_count


async def momo_remove_legacy_ticket_claim_buttons(guild: discord.Guild) -> int:
    """기존 관리 로그 메시지에 남아 있는 담당하기 버튼과 담당자 필드를 제거한다."""
    raw_log_id = get_guild_setting(guild.id, "ticket_log_channel_id")
    log_channel = guild.get_channel(int(raw_log_id)) if raw_log_id else None
    if not isinstance(log_channel, discord.TextChannel):
        return 0

    updated = 0
    try:
        async for message in log_channel.history(limit=200, oldest_first=False):
            if not message.author.bot or not message.embeds:
                continue
            has_claim_button = any(
                getattr(component, "custom_id", None) == "momo:ticket:staff_claim:v1"
                for row in message.components
                for component in getattr(row, "children", [])
            )
            embed = message.embeds[0]
            has_assignee = any(field.name == "담당자" for field in embed.fields)
            if not has_claim_button and not has_assignee:
                continue

            cleaned = discord.Embed.from_dict(embed.to_dict())
            cleaned.clear_fields()
            for field in embed.fields:
                if field.name != "담당자":
                    cleaned.add_field(name=field.name, value=field.value, inline=field.inline)
            await message.edit(embed=cleaned, view=None)
            updated += 1
    except discord.Forbidden:
        print(f"[기존 티켓 로그 정리 권한 부족] {guild.name}", flush=True)
    except discord.HTTPException as exc:
        print(f"[기존 티켓 로그 정리 실패] {guild.name}: {exc}", flush=True)
    if updated:
        print(f"[기존 티켓 로그 정리] {guild.name}: {updated}개", flush=True)
    return updated


async def momo_ticket_transcript(channel: discord.TextChannel, limit: int = 1000) -> str:
    lines = [
        f"쨈미나이 티켓 기록: {channel.name}",
        f"서버: {channel.guild.name} ({channel.guild.id})",
        f"채널 ID: {channel.id}",
        f"생성 시각: {channel.created_at.isoformat()}",
        "=" * 72,
    ]
    async for message in channel.history(limit=limit, oldest_first=True):
        stamp = message.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        author = f"{message.author} ({message.author.id})"
        content = message.content or "[메시지 내용 없음]"
        lines.append(f"[{stamp}] {author}\n{content}")
        for attachment in message.attachments:
            lines.append(f"첨부파일: {attachment.url}")
        for embed in message.embeds:
            if embed.title or embed.description:
                lines.append(f"임베드: {embed.title or ''} {embed.description or ''}")
        lines.append("-" * 40)
    if len(lines) == 6:
        lines.append("기록된 메시지가 없습니다.")
    return "\n".join(lines)


async def momo_ticket_transcript_background(
    guild: discord.Guild,
    channel_id: int,
    channel_name: str,
    ticket_number: Optional[int],
):
    """티켓 종료 응답을 지연시키지 않고 대화 기록 파일을 별도 작업으로 보관한다."""
    await asyncio.sleep(0.25)
    channel = guild.get_channel(channel_id)
    if channel is None:
        try:
            channel = await guild.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            print(
                f"[티켓 대화 기록 백그라운드 조회 실패] channel={channel_id}: {exc}",
                flush=True,
            )
            return

    if not isinstance(channel, discord.TextChannel):
        return

    try:
        transcript = await asyncio.wait_for(
            momo_ticket_transcript(channel, limit=500),
            timeout=20,
        )
    except Exception as exc:
        print(
            f"[티켓 대화 기록 백그라운드 수집 실패] channel={channel_id}: "
            f"{type(exc).__name__}: {exc}",
            flush=True,
        )
        return

    raw_log_id = get_guild_setting(guild.id, "ticket_log_channel_id")
    try:
        log_channel_id = int(raw_log_id) if raw_log_id else 0
    except (TypeError, ValueError):
        log_channel_id = 0

    log_channel = guild.get_channel(log_channel_id) if log_channel_id else None
    if log_channel is None and log_channel_id:
        try:
            log_channel = await guild.fetch_channel(log_channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            print(
                f"[티켓 대화 기록 로그 채널 조회 실패] guild={guild.id} "
                f"channel={log_channel_id}: {exc}",
                flush=True,
            )
            return

    if not isinstance(log_channel, discord.TextChannel):
        print(
            f"[티켓 대화 기록 로그 채널 미설정/유형 오류] guild={guild.id}",
            flush=True,
        )
        return

    me = guild.me
    if me is None and bot.user is not None:
        me = guild.get_member(bot.user.id)
    permissions = log_channel.permissions_for(me) if me else None
    if not permissions or not permissions.view_channel or not permissions.send_messages or not permissions.attach_files:
        print(
            f"[티켓 대화 기록 첨부 권한 부족] guild={guild.id} channel={log_channel.id}",
            flush=True,
        )
        return

    number_label = f"#{int(ticket_number):04d}" if ticket_number else channel_name
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "-", channel_name)[:70] or "ticket"
    try:
        await log_channel.send(
            content=f"📎 {number_label} 티켓 대화 기록",
            file=discord.File(
                io.BytesIO(transcript.encode("utf-8-sig")),
                filename=f"{safe_name}-transcript.txt",
            ),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        print(
            f"[티켓 대화 기록 백그라운드 저장 완료] guild={guild.id} channel={channel_id}",
            flush=True,
        )
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(
            f"[티켓 대화 기록 파일 전송 실패] guild={guild.id} "
            f"channel={log_channel.id}: {exc}",
            flush=True,
        )


async def momo_ticket_temp_reply(interaction: discord.Interaction, *args, delay: int = 5, **kwargs):
    """Send a ticket-only ephemeral response and remove it after delay seconds."""
    # These options are controlled here so callers can use the same shape as
    # InteractionResponse.send_message / Interaction.followup.send.
    kwargs.pop("ephemeral", None)
    kwargs.pop("wait", None)

    if interaction.response.is_done():
        message = await interaction.followup.send(
            *args,
            ephemeral=True,
            wait=True,
            **kwargs,
        )
    else:
        await interaction.response.send_message(
            *args,
            ephemeral=True,
            **kwargs,
        )
        message = await interaction.original_response()

    async def _delete_later():
        await asyncio.sleep(delay)
        try:
            await message.delete()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

    asyncio.create_task(_delete_later())
    return message


class TicketTypeSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label=label.split(" ", 1)[1], value=key, emoji=label.split(" ", 1)[0], description=description[:100])
            for key, (label, description) in TICKET_TYPES.items()
        ]
        super().__init__(
            placeholder="문의 유형을 선택하세요",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="momo:ticket:type:v1",
        )

    async def callback(self, interaction: discord.Interaction):
        # 선택한 문의 유형으로 모달을 띄운 뒤 패널의 Select를 새 View로 교체한다.
        # Discord Select는 선택값이 남을 수 있으므로, 같은 유형을 다시 선택할 수 있도록 초기화한다.
        selected_type = self.values[0] if self.values else "other"
        await interaction.response.send_modal(TicketCreateModal(selected_type))

        # 모달을 닫거나 제출한 뒤에도 같은 유형을 다시 선택할 수 있게
        # 원본 패널 메시지의 선택 상태를 즉시 초기화한다.
        if interaction.message is not None:
            try:
                await interaction.message.edit(view=TicketPanelView())
            except (discord.Forbidden, discord.HTTPException) as exc:
                print(
                    f"[티켓 유형 선택 초기화 실패] "
                    f"guild={interaction.guild_id} message={interaction.message.id}: {exc}",
                    flush=True,
                )


class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketTypeSelect())


class TicketCreateModal(discord.ui.Modal):
    def __init__(self, ticket_type: str):
        self.ticket_type = ticket_type if ticket_type in TICKET_TYPES else "other"
        super().__init__(title="문의 티켓 생성", timeout=300)
        self.subject = discord.ui.TextInput(
            label="문의 제목",
            placeholder="문의 내용을 간단히 요약해 주세요.",
            max_length=100,
        )
        self.description = discord.ui.TextInput(
            label="문의 내용",
            placeholder="상황과 필요한 도움을 자세히 작성해 주세요.",
            style=discord.TextStyle.paragraph,
            max_length=1800,
        )
        self.add_item(self.subject)
        self.add_item(self.description)

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            await momo_ticket_temp_reply(interaction, "서버 안에서만 사용할 수 있습니다.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        member = interaction.user

        # 같은 사용자의 실제 접근 가능한 진행 중 티켓만 중복 생성 방지 대상으로 본다.
        # 이전 종료 처리에서 권한만 숨겨지고 topic 상태가 open으로 남은 오래된 티켓은
        # 종료 상태로 자동 복구하여 새 문의를 막지 않도록 한다.
        for existing in guild.text_channels:
            meta = momo_ticket_parse_topic(existing.topic)
            if not meta or meta.get("owner") != member.id:
                continue

            status = meta.get("status", "open")
            owner_can_view = existing.permissions_for(member).view_channel

            if status == "open" and owner_can_view:
                await momo_ticket_temp_reply(interaction, 
                    f"이미 진행 중인 티켓이 있습니다: {existing.mention}",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return

            if status == "open" and not owner_can_view:
                # topic은 open인데 문의자 권한은 숨김인 불일치 상태를 종료로 정리한다.
                meta["status"] = "closed"
                try:
                    await existing.edit(
                        topic=momo_ticket_topic(meta),
                        reason="쨈미나이 티켓 상태 복구: 문의자 접근 불가인 진행 중 티켓 종료 처리",
                    )
                    await momo_sync_ticket_card_in_channel(existing, "closed")
                    await momo_ticket_log(
                        guild,
                        "closed",
                        channel=existing,
                        actor=bot.user,
                        owner_id=member.id,
                        ticket_type=meta.get("type", "other"),
                    )
                    print(
                        f"[티켓 상태 자동 복구] guild={guild.id} "
                        f"channel={existing.id} owner={member.id}: open -> closed",
                        flush=True,
                    )
                except discord.HTTPException as exc:
                    await momo_ticket_temp_reply(interaction, 
                        f"❌ 이전 티켓 상태를 복구하지 못했습니다: `{exc}`",
                        ephemeral=True,
                    )
                    return

            elif status == "closed" and owner_can_view:
                # topic은 closed인데 문의자에게 보이는 경우 권한을 닫힌 상태로 맞춘다.
                overwrite = existing.overwrites_for(member)
                overwrite.view_channel = False
                overwrite.send_messages = False
                overwrite.read_message_history = False
                try:
                    await existing.set_permissions(
                        member,
                        overwrite=overwrite,
                        reason="쨈미나이 티켓 상태 복구: 종료된 티켓 문의자 접근 차단",
                    )
                except (discord.Forbidden, discord.HTTPException) as exc:
                    print(
                        f"[종료 티켓 접근 차단 실패] channel={existing.id}: {exc}",
                        flush=True,
                    )

        category_id = get_guild_setting(guild.id, "ticket_category_id")
        category = guild.get_channel(int(category_id)) if category_id else None
        if not isinstance(category, discord.CategoryChannel):
            await momo_ticket_temp_reply(interaction, "❌ 티켓 카테고리가 설정되지 않았습니다. 관리자에게 `/설정 → 티켓 설정`을 요청해 주세요.", ephemeral=True)
            return

        staff_roles = momo_ticket_staff_roles(guild)
        if not staff_roles:
            await momo_ticket_temp_reply(interaction, "❌ 티켓 관리 역할이 설정되지 않았습니다. 관리자에게 `/설정 → 티켓 설정`을 요청해 주세요.", ephemeral=True)
            return

        bot_member = guild.me
        if bot_member is None:
            await momo_ticket_temp_reply(interaction, "❌ 봇의 서버 멤버 정보를 확인할 수 없습니다.", ephemeral=True)
            return

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            bot_member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
                attach_files=True,
                embed_links=True,
            ),
        }
        for role in staff_roles:
            overwrites[role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_messages=True,
            )

        # 서버별 순번을 SQLite에서 원자적으로 발급한다. 동시 생성에도 중복되지 않으며
        # 티켓 삭제 후에도 번호를 재사용하지 않는다. Discord 채널명에는 #을 넣을 수 없으므로
        # 실제 채널명은 0001, 0002 형식으로 만들고 화면에서는 #0001로 표시한다.
        try:
            ticket_number = storage.next_ticket_number(guild.id)
        except Exception as exc:
            print(f"[티켓 번호 발급 실패] guild={guild.id}: {exc}", flush=True)
            await momo_ticket_temp_reply(interaction, 
                "❌ 티켓 번호를 발급하지 못했습니다. 잠시 후 다시 시도해 주세요.",
                ephemeral=True,
            )
            return

        channel_name = f"티켓-{ticket_number:04d}"
        now = int(discord.utils.utcnow().timestamp())
        topic_data = {
            "owner": member.id,
            "number": ticket_number,
            "type": self.ticket_type,
            "status": "open",
            "assigned": 0,
            "created": now,
        }
        try:
            ticket_channel = await guild.create_text_channel(
                name=channel_name,
                category=category,
                overwrites=overwrites,
                topic=momo_ticket_topic(topic_data),
                reason=f"쨈미나이 티켓 생성: {member} / {self.ticket_type}",
            )
        except discord.Forbidden:
            await momo_ticket_temp_reply(interaction, "❌ 티켓 채널 생성 권한이 없습니다. 봇에 채널 관리 권한을 부여해 주세요.", ephemeral=True)
            return
        except discord.HTTPException as exc:
            await momo_ticket_temp_reply(interaction, f"❌ 티켓 채널 생성 실패: `{exc}`", ephemeral=True)
            return

        type_label = TICKET_TYPES[self.ticket_type][0]
        embed = discord.Embed(
            title="🎫 문의 티켓",
            description=(
                f"**문의 제목**\n{self.subject.value}\n\n"
                f"**문의 내용**\n{self.description.value}"
            ),
            color=MOMO_THEME_COLOR,
            timestamp=discord.utils.utcnow(),
        )
        embed.color = MOMO_THEME_COLOR
        embed.add_field(name="티켓 번호", value=f"#{ticket_number:04d}", inline=True)
        embed.add_field(name="상태", value=momo_ticket_status_label("open"), inline=True)
        embed.add_field(name="문의 유형", value=type_label, inline=True)
        embed.add_field(name="문의자", value=f"{member.mention} (`{member.id}`)", inline=True)
        try:
            await ticket_channel.send(
                content=member.mention,
                embed=embed,
                view=TicketControlView(status="open"),
                allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
            )
        except discord.HTTPException as exc:
            await momo_ticket_temp_reply(interaction, 
                f"⚠️ 티켓 채널은 생성됐지만 안내 메시지 전송에 실패했습니다: {ticket_channel.mention}\n`{exc}`",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        await momo_ticket_log(
            guild, "created", channel=ticket_channel, actor=member,
            owner_id=member.id, ticket_type=self.ticket_type,
        )
        await momo_ticket_temp_reply(interaction, 
            f"✅ 문의 티켓이 생성됐습니다: {ticket_channel.mention}",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )


class TicketControlView(discord.ui.View):
    def __init__(self, status: Optional[str] = None):
        super().__init__(timeout=None)

        # status=None은 on_ready에서 영구 버튼 콜백만 등록할 때 사용한다.
        # 이때 특정 상태의 버튼을 비활성화하면 재시작 후 해당 custom_id의
        # 콜백이 정상 연결되지 않는 상황을 피하기 위해 모든 항목을 dispatch 가능하게 둔다.
        # 실제 메시지에 표시되는 버튼 활성/비활성 상태는 카드 편집 시 전달하는
        # TicketControlView(status="open" 또는 "closed")가 결정한다.
        if status is None:
            return

        is_closed = status == "closed"
        for item in self.children:
            custom_id = getattr(item, "custom_id", None)
            if custom_id == "momo:ticket:close:v1":
                item.disabled = is_closed
            elif custom_id in ("momo:ticket:reopen:v1", "momo:ticket:delete:v1"):
                item.disabled = not is_closed

    def _ticket_meta(self, interaction: discord.Interaction):
        if not isinstance(interaction.channel, discord.TextChannel):
            return None
        return momo_ticket_parse_topic(interaction.channel.topic)

    @discord.ui.button(label="티켓 닫기", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="momo:ticket:close:v1", row=0)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        meta = self._ticket_meta(interaction)
        if not meta:
            await momo_ticket_temp_reply(interaction, "❌ 티켓 채널에서만 사용할 수 있습니다.", ephemeral=True)
            return
        if interaction.user.id != meta["owner"] and not momo_is_ticket_staff(interaction.user):
            await momo_ticket_temp_reply(interaction, "❌ 문의자 또는 티켓 관리 역할만 닫을 수 있습니다.", ephemeral=True)
            return
        if meta.get("status") != "open":
            await momo_ticket_temp_reply(interaction, "이미 닫힌 티켓입니다.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        channel = interaction.channel

        transcript = None
        owner = channel.guild.get_member(meta["owner"])
        if owner is None:
            try:
                owner = await channel.guild.fetch_member(meta["owner"])
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                owner = None

        previous_owner_overwrite = (
            channel.overwrites_for(owner) if owner is not None else None
        )

        # 1) 먼저 topic을 closed로 저장한다. 이 값이 중복 티켓 검사와 상태의 기준이다.
        meta["status"] = "closed"
        try:
            await channel.edit(
                topic=momo_ticket_topic(meta),
                reason=f"쨈미나이 티켓 종료 상태 저장: {interaction.user}",
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            await momo_ticket_temp_reply(interaction, 
                f"❌ 티켓 종료 상태를 저장하지 못했습니다. 문의자 권한은 변경하지 않았습니다.\n`{exc}`",
                ephemeral=True,
            )
            return

        # 2) topic 저장이 성공한 뒤 문의자 접근 권한을 숨긴다.
        if owner is not None:
            hidden_overwrite = channel.overwrites_for(owner)
            hidden_overwrite.view_channel = False
            hidden_overwrite.send_messages = False
            hidden_overwrite.read_message_history = False
            try:
                await channel.set_permissions(
                    owner,
                    overwrite=hidden_overwrite,
                    reason="쨈미나이 티켓 종료: 문의자에게 채널 숨김",
                )
            except (discord.Forbidden, discord.HTTPException) as exc:
                # 권한 변경이 실패하면 topic도 open으로 되돌려 불일치를 방지한다.
                meta["status"] = "open"
                try:
                    await channel.edit(
                        topic=momo_ticket_topic(meta),
                        reason="쨈미나이 티켓 종료 취소: 문의자 접근 권한 변경 실패",
                    )
                except discord.HTTPException:
                    pass
                await momo_ticket_temp_reply(interaction, 
                    f"❌ 문의자에게 티켓 채널을 숨기지 못했습니다. 티켓은 진행 중 상태로 유지했습니다.\n`{exc}`",
                    ephemeral=True,
                )
                return

        # 4) 원본 티켓 카드 상태와 버튼을 갱신한다.
        card_updated = await momo_update_ticket_card_status(
            interaction.message,
            "closed",
        )
        if not card_updated:
            card_updated = await momo_sync_ticket_card_in_channel(
                channel,
                "closed",
            )
        if not card_updated:
            print(
                f"[티켓 상태 카드 갱신 실패] channel={channel.id}; "
                "topic 상태는 closed로 저장됨",
                flush=True,
            )

        try:
            await channel.send(
                "🔒 티켓이 종료됐습니다. 문의자에게는 이 채널이 숨겨졌습니다. "
                "관리진은 티켓 카드에서 다시 열거나 삭제할 수 있습니다."
            )
        except discord.HTTPException as exc:
            print(f"[티켓 종료 안내 전송 실패] channel={channel.id}: {exc}", flush=True)

        # 종료 이벤트 로그는 즉시 남기고, 대화 기록 파일은 별도 백그라운드 작업으로 보관한다.
        log_saved = False
        try:
            log_saved = await momo_ticket_log(
                channel.guild,
                "closed",
                channel=channel,
                actor=interaction.user,
                owner_id=meta["owner"],
                ticket_type=meta["type"],
                transcript=None,
            )
        except Exception as exc:
            print(
                f"[티켓 종료 로그 예외] guild={channel.guild.id} "
                f"channel={channel.id}: {type(exc).__name__}: {exc}",
                flush=True,
            )

        asyncio.create_task(
            momo_ticket_transcript_background(
                channel.guild,
                channel.id,
                channel.name,
                meta.get("number"),
            )
        )

        if log_saved:
            close_result = (
                "✅ 티켓을 닫았습니다. 문의자 접근을 차단하고 대화 기록을 관리 로그에 저장했습니다."
            )
        else:
            close_result = (
                "✅ 티켓은 정상적으로 닫았습니다. 다만 관리 로그 채널 전송에 실패했습니다. "
                "티켓 로그 채널의 봇 권한을 확인해 주세요."
            )
        await momo_ticket_temp_reply(
            interaction,
            close_result,
            ephemeral=True,
        )

    @discord.ui.button(label="티켓 재개", emoji="🔓", style=discord.ButtonStyle.success, custom_id="momo:ticket:reopen:v1", row=0)
    async def reopen(self, interaction: discord.Interaction, button: discord.ui.Button):
        meta = self._ticket_meta(interaction)
        if not meta:
            await momo_ticket_temp_reply(interaction, "❌ 티켓 채널에서만 사용할 수 있습니다.", ephemeral=True)
            return
        if not momo_is_ticket_staff(interaction.user):
            await momo_ticket_temp_reply(interaction, "❌ 티켓 관리 역할만 다시 열 수 있습니다.", ephemeral=True)
            return
        if meta.get("status") != "closed":
            await momo_ticket_temp_reply(interaction, "이미 진행 중인 티켓입니다.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        channel = interaction.channel
        owner = channel.guild.get_member(meta["owner"])
        if owner is None:
            try:
                owner = await channel.guild.fetch_member(meta["owner"])
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                owner = None

        previous_owner_overwrite = (
            channel.overwrites_for(owner) if owner is not None else None
        )

        # 먼저 topic 상태를 open으로 저장한다.
        meta["status"] = "open"
        try:
            await channel.edit(
                topic=momo_ticket_topic(meta),
                reason=f"쨈미나이 티켓 재개 상태 저장: {interaction.user}",
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            await momo_ticket_temp_reply(interaction, 
                f"❌ 티켓 재개 상태를 저장하지 못했습니다.\n`{exc}`",
                ephemeral=True,
            )
            return

        # topic 저장 후 문의자에게 접근 권한을 복구한다.
        if owner is not None:
            overwrite = channel.overwrites_for(owner)
            overwrite.view_channel = True
            overwrite.send_messages = True
            overwrite.read_message_history = True
            try:
                await channel.set_permissions(
                    owner,
                    overwrite=overwrite,
                    reason="쨈미나이 티켓 재개: 문의자 채널 접근 복구",
                )
            except (discord.Forbidden, discord.HTTPException) as exc:
                # 권한 복구가 실패하면 topic도 closed로 되돌린다.
                meta["status"] = "closed"
                try:
                    await channel.edit(
                        topic=momo_ticket_topic(meta),
                        reason="쨈미나이 티켓 재개 취소: 문의자 접근 권한 복구 실패",
                    )
                except discord.HTTPException:
                    pass
                await momo_ticket_temp_reply(interaction, 
                    f"❌ 문의자에게 채널을 다시 공개하지 못했습니다. 티켓은 종료 상태로 유지했습니다.\n`{exc}`",
                    ephemeral=True,
                )
                return

        card_updated = await momo_update_ticket_card_status(
            interaction.message,
            "open",
        )
        if not card_updated:
            card_updated = await momo_sync_ticket_card_in_channel(
                channel,
                "open",
            )
        if not card_updated:
            print(
                f"[티켓 재개 카드 갱신 실패] channel={channel.id}; "
                "topic 상태는 open으로 저장됨",
                flush=True,
            )

        try:
            await momo_ticket_log(
                channel.guild,
                "reopened",
                channel=channel,
                actor=interaction.user,
                owner_id=meta["owner"],
                ticket_type=meta["type"],
            )
        except Exception as exc:
            print(
                f"[티켓 재개 로그 예외] guild={channel.guild.id} "
                f"channel={channel.id}: {exc}",
                flush=True,
            )

        result = (
            "🔓 티켓이 다시 열렸습니다. 문의자에게 채널을 다시 공개했습니다."
            if card_updated
            else "🔓 티켓은 다시 열렸지만 카드 갱신에 실패했습니다. 봇의 메시지 관리 권한을 확인해 주세요."
        )
        await momo_ticket_temp_reply(
            interaction,
            result,
            ephemeral=True,
        )

    @discord.ui.button(label="티켓 삭제", emoji="🗑️", style=discord.ButtonStyle.secondary, custom_id="momo:ticket:delete:v1", row=0)
    async def delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        meta = self._ticket_meta(interaction)
        if not meta:
            await momo_ticket_temp_reply(interaction, 
                "❌ 티켓 채널에서만 사용할 수 있습니다.",
                ephemeral=True,
            )
            return

        if not momo_is_ticket_staff(interaction.user):
            await momo_ticket_temp_reply(interaction, 
                "❌ 티켓 관리 역할 또는 서버 관리자만 삭제할 수 있습니다.",
                ephemeral=True,
            )
            return

        if meta.get("status") != "closed":
            await momo_ticket_temp_reply(interaction, 
                "먼저 티켓을 닫은 뒤 삭제해 주세요. 종료 시 대화 기록이 저장됩니다.",
                ephemeral=True,
            )
            return

        channel = interaction.channel

        # 로그 채널 전송이 3초를 넘겨도 버튼 상호작용이 만료되지 않도록
        # 네트워크 작업 전에 먼저 응답을 defer한다.
        await interaction.response.defer(ephemeral=True, thinking=True)

        try:
            await momo_ticket_log(
                channel.guild,
                "deleted",
                channel=channel,
                actor=interaction.user,
                owner_id=meta["owner"],
                ticket_type=meta["type"],
            )
        except Exception as exc:
            # 로그 기록 실패가 티켓 삭제 자체를 막지는 않되, 콘솔에 원인을 남긴다.
            print(
                f"[티켓 삭제 로그 처리 예외] guild={channel.guild.id} "
                f"channel={channel.id}: {exc}",
                flush=True,
            )

        try:
            await channel.delete(
                reason=f"쨈미나이 티켓 삭제: {interaction.user} ({interaction.user.id})"
            )
        except discord.Forbidden:
            await momo_ticket_temp_reply(interaction, 
                "❌ 봇에 채널 관리 권한이 없어 티켓을 삭제하지 못했습니다. "
                "봇 역할의 **채널 관리** 권한과 역할 순서를 확인해 주세요.",
                ephemeral=True,
            )
            return
        except discord.NotFound:
            await momo_ticket_temp_reply(interaction, 
                "ℹ️ 티켓 채널이 이미 삭제된 상태입니다.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            print(
                f"[티켓 채널 삭제 실패] guild={channel.guild.id} "
                f"channel={channel.id}: {exc}",
                flush=True,
            )
            await momo_ticket_temp_reply(interaction, 
                f"❌ Discord에서 티켓 채널을 삭제하지 못했습니다. 오류: `{exc}`",
                ephemeral=True,
            )
            return

        await momo_ticket_temp_reply(interaction, 
            "🗑️ 티켓 채널을 삭제했습니다.",
            ephemeral=True,
        )




class TicketTextChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, parent, key: str, label: str, row: int):
        self.parent_view = parent
        self.setting_key = key
        self.setting_label = label
        guild = bot.get_guild(parent.guild_id)
        channel_id = get_guild_setting(parent.guild_id, key)
        selected = guild.get_channel(int(channel_id)) if guild and channel_id else None
        super().__init__(
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            placeholder=f"{label} 선택",
            min_values=0,
            max_values=1,
            default_values=[selected] if isinstance(selected, discord.TextChannel) else [],
            row=row,
        )

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "❌ 서버 내에서만 사용할 수 있습니다.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()

        # ChannelSelect.values는 부분 채널 객체일 수 있으므로
        # ID로 현재 서버의 실제 채널 객체를 다시 조회한다.
        selected = self.values[0] if self.values else None
        channel = None
        if selected is not None:
            channel = guild.get_channel(selected.id)
            if channel is None:
                try:
                    channel = await guild.fetch_channel(selected.id)
                except discord.NotFound:
                    channel = None
                except discord.Forbidden:
                    await interaction.followup.send(
                        "❌ 선택한 채널을 조회할 권한이 없습니다.",
                        ephemeral=True,
                    )
                    return
                except discord.HTTPException as exc:
                    await interaction.followup.send(
                        f"❌ 채널 조회에 실패했습니다: `{exc}`",
                        ephemeral=True,
                    )
                    return

            if not isinstance(channel, discord.TextChannel):
                await interaction.followup.send(
                    "❌ 일반 텍스트 채널 또는 공지 채널을 선택해 주세요.",
                    ephemeral=True,
                )
                return

        if channel is not None:
            set_guild_setting(guild.id, self.setting_key, channel.id)
            notice = f"✅ {self.setting_label} 저장 완료: {channel.mention}"
        else:
            delete_guild_setting(guild.id, self.setting_key)
            notice = f"🗑️ {self.setting_label} 설정 해제 완료"

        view = TicketSettingsView(self.parent_view.owner_id, self.parent_view.guild_id)
        await interaction.edit_original_response(
            embed=view.make_embed(guild, notice),
            view=view,
        )


class TicketCategorySelect(discord.ui.ChannelSelect):
    def __init__(self, parent, row: int):
        self.parent_view = parent
        guild = bot.get_guild(parent.guild_id)
        category_id = get_guild_setting(parent.guild_id, "ticket_category_id")
        selected = guild.get_channel(int(category_id)) if guild and category_id else None
        super().__init__(
            channel_types=[discord.ChannelType.category],
            placeholder="티켓 생성 카테고리 선택",
            min_values=0,
            max_values=1,
            default_values=[selected] if isinstance(selected, discord.CategoryChannel) else [],
            row=row,
        )

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "❌ 서버 내에서만 사용할 수 있습니다.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()

        # ChannelSelect.values의 ID로 실제 카테고리 객체를 조회한다.
        selected = self.values[0] if self.values else None
        category = None
        if selected is not None:
            category = guild.get_channel(selected.id)
            if category is None:
                try:
                    category = await guild.fetch_channel(selected.id)
                except discord.NotFound:
                    category = None
                except discord.Forbidden:
                    await interaction.followup.send(
                        "❌ 선택한 카테고리를 조회할 권한이 없습니다.",
                        ephemeral=True,
                    )
                    return
                except discord.HTTPException as exc:
                    await interaction.followup.send(
                        f"❌ 카테고리 조회에 실패했습니다: `{exc}`",
                        ephemeral=True,
                    )
                    return

            if not isinstance(category, discord.CategoryChannel):
                await interaction.followup.send(
                    "❌ 카테고리를 선택해 주세요.",
                    ephemeral=True,
                )
                return

        if category is not None:
            set_guild_setting(guild.id, "ticket_category_id", category.id)
            notice = f"✅ 티켓 카테고리 저장 완료: **{category.name}**"
        else:
            delete_guild_setting(guild.id, "ticket_category_id")
            notice = "🗑️ 티켓 카테고리 설정 해제 완료"

        view = TicketSettingsView(self.parent_view.owner_id, self.parent_view.guild_id)
        await interaction.edit_original_response(
            embed=view.make_embed(guild, notice),
            view=view,
        )


class TicketStaffRoleSelect(discord.ui.RoleSelect):
    def __init__(self, parent, row: int):
        self.parent_view = parent
        guild = bot.get_guild(parent.guild_id)
        role_ids = _configured_role_ids(parent.guild_id, "ticket_staff_role_ids")
        selected = [guild.get_role(rid) for rid in role_ids] if guild else []
        selected = [role for role in selected if role and not role.is_default() and not role.managed]
        super().__init__(
            placeholder="티켓 관리 역할 선택 (미설정 시 관리진 역할 사용)",
            min_values=0,
            max_values=25,
            default_values=selected[:25],
            row=row,
        )

    async def callback(self, interaction: discord.Interaction):
        roles = list(self.values)
        if any(role.is_default() or role.managed for role in roles):
            await interaction.response.send_message("❌ 기본 역할이나 봇 관리 역할은 사용할 수 없습니다.", ephemeral=True)
            return
        role_ids = sorted({role.id for role in roles})
        if role_ids:
            set_guild_setting(interaction.guild.id, "ticket_staff_role_ids", role_ids)
            notice = f"✅ 티켓 관리 역할 저장 완료 ({len(role_ids)}개)"
        else:
            delete_guild_setting(interaction.guild.id, "ticket_staff_role_ids")
            notice = "🗑️ 티켓 관리 역할 해제 완료. 기존 관리진 역할을 사용합니다."
        view = TicketSettingsView(self.parent_view.owner_id, self.parent_view.guild_id)
        await interaction.response.edit_message(embed=view.make_embed(interaction.guild, notice), view=view)


class TicketSettingsView(SettingsBaseView):
    def __init__(self, owner_id: int, guild_id: int):
        super().__init__(owner_id, guild_id)
        self.add_item(TicketTextChannelSelect(self, "ticket_panel_channel_id", "티켓 패널 채널", 0))
        self.add_item(TicketCategorySelect(self, 1))
        self.add_item(TicketTextChannelSelect(self, "ticket_log_channel_id", "티켓 로그 채널", 2))
        self.add_item(TicketStaffRoleSelect(self, 3))

    def make_embed(self, guild: discord.Guild, notice: Optional[str] = None):
        roles = _settings_role_label(guild, "ticket_staff_role_ids") if get_guild_setting(guild.id, "ticket_staff_role_ids") else "관리진 역할 사용"
        embed = discord.Embed(
            title="🎫 티켓 설정",
            description=(
                f"**패널 채널:** {_settings_channel_label(guild, 'ticket_panel_channel_id')}\n"
                f"**생성 카테고리:** {_settings_category_label(guild, 'ticket_category_id')}\n"
                f"**로그 채널:** {_settings_channel_label(guild, 'ticket_log_channel_id')}\n"
                f"**관리 역할:** {roles}\n\n"
                "각 메뉴에서 항목을 선택하면 즉시 서버별로 저장됩니다.\n"
                "티켓 관리 역할을 비우면 기존 쨈미나이 관리진 역할을 사용합니다.\n"
                "관리 역할은 티켓 열람, 재개, 삭제 권한에 사용됩니다."
            ),
            color=MOMO_THEME_COLOR,
        )
        if notice:
            embed.add_field(name="최근 작업", value=notice, inline=False)
        embed.set_footer(text="쨈미나이 · 티켓 설정은 서버별로 독립 저장됩니다.")
        return embed

    @discord.ui.button(label="뒤로", emoji="⬅️", style=discord.ButtonStyle.secondary, row=4)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_home(interaction)


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="티켓패널전송", description="[관리자 전용] 설정된 채널에 문의 유형 선택형 티켓 패널을 전송합니다.")
@app_commands.default_permissions(manage_guild=True)
async def momo_ticket_panel_send(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True, thinking=True)
    guild = interaction.guild
    if guild is None or not is_momo_admin(interaction.user):
        await interaction.followup.send("❌ 서버 관리자 또는 쨈미나이 관리진만 사용할 수 있습니다.", ephemeral=True)
        return

    panel_id = get_guild_setting(guild.id, "ticket_panel_channel_id")
    category_id = get_guild_setting(guild.id, "ticket_category_id")
    log_id = get_guild_setting(guild.id, "ticket_log_channel_id")
    panel = guild.get_channel(int(panel_id)) if panel_id else None
    category = guild.get_channel(int(category_id)) if category_id else None
    log_channel = guild.get_channel(int(log_id)) if log_id else None
    staff_roles = momo_ticket_staff_roles(guild)

    missing = []
    if not isinstance(panel, discord.TextChannel):
        missing.append("티켓 패널 채널")
    if not isinstance(category, discord.CategoryChannel):
        missing.append("티켓 생성 카테고리")
    if not isinstance(log_channel, discord.TextChannel):
        missing.append("티켓 로그 채널")
    if not staff_roles:
        missing.append("티켓 관리 역할 또는 쨈미나이 관리진 역할")
    if missing:
        await interaction.followup.send("❌ 먼저 `/설정 → 티켓 설정`에서 다음 항목을 지정해 주세요: " + ", ".join(missing), ephemeral=True)
        return

    embed = discord.Embed(
        title="🎫 문의 접수 센터",
        description=(
            "문의하실 내용에 맞는 유형을 선택해 주세요.\n"
            "선택 후 문의 제목과 내용을 작성하면 비공개 티켓 채널이 생성됩니다.\n\n"
            "• 문의 채널은 문의자와 지정된 관리 역할만 볼 수 있습니다.\n"
            "• 문의가 해결되면 티켓 닫기를 눌러 주세요."
        ),
        color=MOMO_THEME_COLOR,
    )
    try:
        await panel.send(embed=embed, view=TicketPanelView())
    except discord.Forbidden:
        await interaction.followup.send("❌ 패널 채널에 메시지를 보낼 권한이 없습니다.", ephemeral=True)
        return
    except discord.HTTPException as exc:
        await interaction.followup.send(f"❌ 티켓 패널 전송 실패: `{exc}`", ephemeral=True)
        return

    await interaction.followup.send(f"✅ {panel.mention} 채널에 티켓 패널을 전송했습니다.", ephemeral=True)
