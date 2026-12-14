"""쨈미나이 공통 기능: 서버 로그 (입·퇴장, 채널/역할 변경, 채팅 삭제·수정, 통화 기록).

명령어 카테고리에 속하지 않고 여러 곳에서 함께 쓰는 기능입니다.
"""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

__all__ = [
    'send_member_activity_log',
    'MOMO_LOG_KEYS',
    'MOMO_LOG_GREEN',
    'MOMO_LOG_RED',
    'MOMO_LOG_BLUE',
    'MOMO_LOG_YELLOW',
    '_momo_log_channel',
    '_momo_log_embed',
    '_momo_log_field',
    '_momo_send_log',
    '_momo_channel_label',
    '_momo_chat_log_excluded',
    '_momo_permissions_diff',
    'momo_management_channel_create',
    'momo_management_channel_delete',
    'momo_management_channel_update',
    'momo_management_role_create',
    'momo_management_role_delete',
    'momo_management_role_update',
    'momo_voice_activity_log',
    'momo_member_role_log',
    '_momo_attachment_names',
    '_momo_deleted_image',
    'momo_chat_delete_log',
    'momo_chat_edit_log',
    'momo_chat_bulk_delete_log',
    'momo_voice_duration_log',
    'momo_command_usage_log',
]


# 🚪 [서버 입·퇴장 / 추방·차단 실시간 로그 전송 함수]
async def send_member_activity_log(member: discord.Member, is_join: bool):
    if not momo_feature(member.guild.id, "member_logs"):
        return
    channel_id = get_guild_setting(member.guild.id, "member_log_channel_id")
    if not channel_id:
        return
    log_ch = member.guild.get_channel(int(channel_id))
    if not log_ch:
        try:
            log_ch = await bot.fetch_channel(int(channel_id))
        except Exception:
            return

    if not isinstance(log_ch, discord.TextChannel) or log_ch.guild.id != member.guild.id:
        return
    now = datetime.now(KST)
    if is_join:
        created_str = member.created_at.astimezone(KST).strftime("%Y-%m-%d %H:%M") if member.created_at else "알 수 없음"
        embed = discord.Embed(
            title="📥 [서버 입장 로그]",
            description=f"{member.mention} (`{member.name}`) 님이 서버에 입장했습니다.",
            color=discord.Color.green(),
            timestamp=now
        )
        embed.add_field(name="유저 ID", value=f"`{member.id}`", inline=True)
        embed.add_field(name="계정 생성일", value=created_str, inline=True)
        embed.add_field(name="현재 서버 인원", value=f"{len([m for m in member.guild.members if not m.bot])}명", inline=True)
    else:
        roles_list = [r.name for r in member.roles if r.name != "@everyone"]
        roles_str = ", ".join(roles_list) if roles_list else "없음"
        joined_str = member.joined_at.astimezone(KST).strftime("%Y-%m-%d %H:%M") if member.joined_at else "알 수 없음"

        # 🔎 감사 로그로 자진 퇴장 / 추방(kick) / 차단(ban) 구분
        audit_entry = None
        action_kind = None
        await asyncio.sleep(1)  # Discord 감사 로그 반영 지연 대기
        try:
            threshold = datetime.now(timezone.utc) - timedelta(seconds=20)
            async for log_entry in member.guild.audit_logs(limit=5, after=threshold):
                target_id = getattr(getattr(log_entry, "target", None), "id", None)
                if target_id != member.id:
                    continue
                if log_entry.action == discord.AuditLogAction.ban:
                    audit_entry = log_entry
                    action_kind = "ban"
                    break
                if log_entry.action == discord.AuditLogAction.kick and action_kind is None:
                    audit_entry = log_entry
                    action_kind = "kick"
        except (discord.Forbidden, discord.HTTPException):
            # 감사 로그 보기 권한이 없거나 조회에 실패해도 퇴장 로그는 남긴다.
            audit_entry = None
            action_kind = None
        except Exception:
            traceback.print_exc()
            audit_entry = None
            action_kind = None

        if action_kind == "kick":
            executor = getattr(audit_entry, "user", None)
            reason = (getattr(audit_entry, "reason", None) or "없음")
            embed = discord.Embed(
                title="🔨 [서버 추방 로그]",
                description=f"**{member.display_name}** (`{member.name}`) 님이 서버에서 추방되었습니다.",
                color=discord.Color.orange(),
                timestamp=now
            )
            embed.add_field(name="유저 ID", value=f"`{member.id}`", inline=True)
            embed.add_field(name="처리자", value=str(executor) if executor else "알 수 없음", inline=True)
            embed.add_field(name="사유", value=reason, inline=False)
            embed.add_field(name="서버 가입일", value=joined_str, inline=True)
            embed.add_field(name="보유했던 역할", value=roles_str, inline=False)
        elif action_kind == "ban":
            executor = getattr(audit_entry, "user", None)
            reason = (getattr(audit_entry, "reason", None) or "없음")
            embed = discord.Embed(
                title="⛔ [서버 차단 로그]",
                description=f"**{member.display_name}** (`{member.name}`) 님이 서버에서 차단되었습니다.",
                color=discord.Color.red(),
                timestamp=now
            )
            embed.add_field(name="유저 ID", value=f"`{member.id}`", inline=True)
            embed.add_field(name="처리자", value=str(executor) if executor else "알 수 없음", inline=True)
            embed.add_field(name="사유", value=reason, inline=False)
            embed.add_field(name="서버 가입일", value=joined_str, inline=True)
            embed.add_field(name="보유했던 역할", value=roles_str, inline=False)
        else:
            embed = discord.Embed(
                title="📤 [서버 퇴장 로그]",
                description=f"**{member.display_name}** (`{member.name}`) 님이 서버를 나갔습니다.",
                color=discord.Color.red(),
                timestamp=now
            )
            embed.add_field(name="유저 ID", value=f"`{member.id}`", inline=True)
            embed.add_field(name="서버 가입일", value=joined_str, inline=True)
            embed.add_field(name="보유했던 역할", value=roles_str, inline=False)

    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)

    try:
        await log_ch.send(embed=embed)
    except Exception:
        pass

# =====================================================================
# MOMO 서버별 로그 기능 — 기존 이벤트와 함께 실행되는 독립 리스너
# =====================================================================
MOMO_LOG_KEYS = (
    "member_log_channel_id",
    "management_log_channel_id",
    "command_log_channel_id",
    "voice_activity_log_channel_id",
    "chat_log_channel_id",
)

MOMO_LOG_GREEN = 0x57F287
MOMO_LOG_RED = 0xED4245
MOMO_LOG_BLUE = 0x3498DB
MOMO_LOG_YELLOW = 0xFEE75C


def _momo_log_channel(guild, key):
    # 관리 로그(채널·역할 생성·수정·삭제) 칸이 비어 있으면 예전처럼 멤버 로그 채널로 보낸다.
    if key == "management_log_channel_id" and not get_guild_setting(guild.id, key):
        key = "member_log_channel_id"
    feature = {"member_log_channel_id": "member_logs", "management_log_channel_id": "member_logs", "voice_activity_log_channel_id": "voice_logs", "chat_log_channel_id": "chat_logs"}.get(key)
    if feature and not momo_feature(guild.id, feature):
        return None
    raw = get_guild_setting(guild.id, key)
    try:
        channel = guild.get_channel(int(raw)) if raw else None
    except (TypeError, ValueError):
        return None
    return channel if isinstance(channel, discord.TextChannel) else None


def _momo_log_embed(title, color, description=None, member=None):
    embed = discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=datetime.now(KST),
    )
    if member is not None:
        embed.set_author(name=str(member), icon_url=member.display_avatar.url)
        embed.set_footer(text=f"사용자 ID: {member.id}")
    return embed


def _momo_log_field(embed, name, value, inline=False):
    value = str(value) if value else "없음"
    if len(value) > 1024:
        value = value[:1020] + "…"
    embed.add_field(name=name, value=value, inline=inline)


async def _momo_send_log(guild, key, embed, image_file=None):
    channel = _momo_log_channel(guild, key)
    try:
        if channel is None:
            return
        if image_file is not None:
            try:
                embed.set_image(url=f"attachment://{image_file.filename}")
                await channel.send(embed=embed, file=image_file, allowed_mentions=discord.AllowedMentions.none())
                return
            except (discord.Forbidden, discord.HTTPException):
                embed.set_image(url=None)
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"[쨈미나이 로그 전송 실패] {guild.name} / {key}: {exc}")
    finally:
        if image_file is not None:
            image_file.close()


def _momo_channel_label(channel):
    if channel is None:
        return "없음"
    return f"{discord.utils.escape_markdown(channel.name)} (ID: {channel.id})"


def _momo_chat_log_excluded(guild, channel_id):
    # 로그 채널 자체의 메시지 삭제/수정을 다시 기록하지 않는다.
    keys = MOMO_LOG_KEYS + (
        "error_log_channel_id", "member_log_channel_id", "voice_notice_channel_id",
        "verify_admin_channel_id",
    )
    return any(str(get_guild_setting(guild.id, key)) == str(channel_id) for key in keys)


def _momo_permissions_diff(before, after):
    # 역할 및 멤버별 채널 덮어쓰기 변경 사항을 표시한다.
    old = {target.id: (target, dict(overwrite)) for target, overwrite in before.overwrites.items()}
    new = {target.id: (target, dict(overwrite)) for target, overwrite in after.overwrites.items()}
    lines = []
    symbols = {True: "허용", False: "거부", None: "기본값"}
    for target_id in sorted(old.keys() | new.keys()):
        target, a = old.get(target_id, (None, {}))
        target_new, b = new.get(target_id, (None, {}))
        target = target_new or target
        changed = []
        for perm in sorted(a.keys() | b.keys()):
            if a.get(perm) != b.get(perm):
                changed.append(f"{perm}: {symbols[a.get(perm)]} → {symbols[b.get(perm)]}")
        if changed:
            lines.append(f"{getattr(target, 'mention', str(target_id))}: " + ", ".join(changed))
    return "\n".join(lines)


@bot.listen("on_guild_channel_create")
async def momo_management_channel_create(channel):
    guild = channel.guild
    if not _momo_log_channel(guild, "management_log_channel_id"):
        return
    embed = _momo_log_embed("📁 채널 생성", MOMO_LOG_GREEN)
    _momo_log_field(embed, "채널", _momo_channel_label(channel))
    _momo_log_field(embed, "카테고리", _momo_channel_label(getattr(channel, "category", None)))
    await _momo_send_log(guild, "management_log_channel_id", embed)


@bot.listen("on_guild_channel_delete")
async def momo_management_channel_delete(channel):
    guild = channel.guild
    if not _momo_log_channel(guild, "management_log_channel_id"):
        return
    embed = _momo_log_embed("🗑️ 채널 삭제", MOMO_LOG_RED)
    _momo_log_field(embed, "채널", _momo_channel_label(channel))
    await _momo_send_log(guild, "management_log_channel_id", embed)


@bot.listen("on_guild_channel_update")
async def momo_management_channel_update(before, after):
    guild = after.guild
    if not _momo_log_channel(guild, "management_log_channel_id"):
        return
    changes = []
    for attr, label in (
        ("name", "이름"), ("topic", "주제"), ("category_id", "카테고리 ID"),
        ("user_limit", "인원 제한"), ("slowmode_delay", "슬로우 모드(초)"),
        ("bitrate", "비트레이트"), ("nsfw", "연령 제한"),
    ):
        a, b = getattr(before, attr, None), getattr(after, attr, None)
        if a != b:
            changes.append(f"{label}: {a} → {b}")
    permissions = _momo_permissions_diff(before, after)
    if not changes and not permissions:
        return
    embed = _momo_log_embed("⚙️ 채널 수정", MOMO_LOG_BLUE)
    _momo_log_field(embed, "채널", _momo_channel_label(after))
    if changes:
        _momo_log_field(embed, "변경 사항", "\n".join(changes))
    if permissions:
        _momo_log_field(embed, "권한 변경", permissions)
    await _momo_send_log(guild, "management_log_channel_id", embed)


@bot.listen("on_guild_role_create")
async def momo_management_role_create(role):
    embed = _momo_log_embed("🏷️ 역할 생성", MOMO_LOG_GREEN)
    _momo_log_field(embed, "역할", f"{role.name} (ID: {role.id})")
    await _momo_send_log(role.guild, "management_log_channel_id", embed)


@bot.listen("on_guild_role_delete")
async def momo_management_role_delete(role):
    embed = _momo_log_embed("🗑️ 역할 삭제", MOMO_LOG_RED)
    _momo_log_field(embed, "역할", f"{role.name} (ID: {role.id})")
    await _momo_send_log(role.guild, "management_log_channel_id", embed)


@bot.listen("on_guild_role_update")
async def momo_management_role_update(before, after):
    guild = after.guild
    if not _momo_log_channel(guild, "management_log_channel_id"):
        return
    changes = []
    for attr, label in (("name", "이름"), ("colour", "색상"), ("hoist", "별도 표시"), ("mentionable", "멘션 허용")):
        a, b = getattr(before, attr), getattr(after, attr)
        if a != b:
            changes.append(f"{label}: {a} → {b}")
    a, b = dict(before.permissions), dict(after.permissions)
    for perm in sorted(a.keys() | b.keys()):
        if a.get(perm) != b.get(perm):
            changes.append(f"{perm}: {'허용' if b.get(perm) else '해제'}")
    if not changes:
        return
    embed = _momo_log_embed("⚙️ 역할 수정", MOMO_LOG_BLUE)
    _momo_log_field(embed, "역할", f"{after.name} (ID: {after.id})")
    _momo_log_field(embed, "변경 사항", "\n".join(changes))
    await _momo_send_log(guild, "management_log_channel_id", embed)


@bot.listen("on_voice_state_update")
async def momo_voice_activity_log(member, before, after):
    if member.bot or before.channel == after.channel:
        return
    guild = member.guild
    if not _momo_log_channel(guild, "voice_activity_log_channel_id"):
        return
    if before.channel is None:
        title, color = "🔊 통화방 입장", MOMO_LOG_GREEN
    elif after.channel is None:
        title, color = "🔇 통화방 퇴장", MOMO_LOG_RED
    else:
        title, color = "🔀 통화방 이동", MOMO_LOG_BLUE
    embed = _momo_log_embed(title, color, member.mention, member)
    if before.channel is not None:
        _momo_log_field(embed, "이전 채널", _momo_channel_label(before.channel))
    if after.channel is not None:
        _momo_log_field(embed, "현재 채널", _momo_channel_label(after.channel))
    await _momo_send_log(guild, "voice_activity_log_channel_id", embed)


@bot.listen("on_member_update")
async def momo_member_role_log(before, after):
    guild = after.guild
    if not _momo_log_channel(guild, "member_log_channel_id"):
        return
    old = {role.id: role for role in before.roles}
    new = {role.id: role for role in after.roles}
    added = [role.mention for role_id, role in new.items() if role_id not in old]
    removed = [role.mention for role_id, role in old.items() if role_id not in new]
    if added or removed:
        color = MOMO_LOG_BLUE if added and removed else (MOMO_LOG_GREEN if added else MOMO_LOG_RED)
        embed = _momo_log_embed("🏷️ 멤버 역할 변경", color, after.mention, after)
        if added:
            _momo_log_field(embed, "부여된 역할", "\n".join(added))
        if removed:
            _momo_log_field(embed, "회수된 역할", "\n".join(removed))
        await _momo_send_log(guild, "member_log_channel_id", embed)
    if before.nick != after.nick:
        embed = _momo_log_embed("✏️ 닉네임 변경", MOMO_LOG_BLUE, after.mention, after)
        _momo_log_field(embed, "이전", before.nick or before.name)
        _momo_log_field(embed, "이후", after.nick or after.name)
        await _momo_send_log(guild, "member_log_channel_id", embed)


def _momo_attachment_names(message):
    # 삭제된 파일의 CDN 주소는 만료될 수 있어 원본 파일 보관을 보장하지 않는다.
    return "\n".join(f"{a.filename} ({a.size:,} bytes)" for a in message.attachments)


async def _momo_deleted_image(message):
    # 삭제 직후 Discord의 캐시에서 남아 있는 이미지 한 장만 복구 시도.
    # 이미 만료된 파일이나 큰 파일은 이름/크기만 기록한다.
    formats = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
    for attachment in message.attachments:
        ext = formats.get(attachment.content_type or "")
        if not ext or attachment.is_spoiler() or attachment.size > 4 * 1024 * 1024:
            continue
        try:
            return await asyncio.wait_for(
                attachment.to_file(filename=f"momo_deleted_image.{ext}", use_cached=True),
                timeout=5,
            )
        except (discord.HTTPException, asyncio.TimeoutError, OSError):
            return None
    return None


@bot.listen("on_raw_message_delete")
async def momo_chat_delete_log(payload):
    if payload.guild_id is None:
        return
    guild = bot.get_guild(payload.guild_id)
    if guild is None or _momo_chat_log_excluded(guild, payload.channel_id):
        return
    if not _momo_log_channel(guild, "chat_log_channel_id"):
        return
    message = payload.cached_message
    if message is not None and (message.author.bot or message.webhook_id is not None):
        return
    embed = _momo_log_embed("🗑️ 메시지 삭제", MOMO_LOG_RED, member=message.author if message is not None else None)
    _momo_log_field(embed, "채널", f"<#{payload.channel_id}>")
    _momo_log_field(embed, "메시지 ID", payload.message_id)
    if message is not None:
        _momo_log_field(embed, "작성자", message.author.mention)
        _momo_log_field(embed, "내용", message.content or "텍스트 없음")
        attachments = _momo_attachment_names(message)
        if attachments:
            _momo_log_field(embed, "첨부파일 정보", attachments)
    else:
        _momo_log_field(embed, "내용", "캐시에 없는 메시지로 작성자 및 원문 확인 불가")
    image_file = await _momo_deleted_image(message) if message is not None else None
    await _momo_send_log(guild, "chat_log_channel_id", embed, image_file=image_file)


@bot.listen("on_message_edit")
async def momo_chat_edit_log(before, after):
    guild = after.guild
    if guild is None or after.author.bot or after.webhook_id is not None:
        return
    if _momo_chat_log_excluded(guild, after.channel.id):
        return
    if not _momo_log_channel(guild, "chat_log_channel_id"):
        return
    old_files = _momo_attachment_names(before)
    new_files = _momo_attachment_names(after)
    if before.content == after.content and old_files == new_files:
        return
    embed = _momo_log_embed("✏️ 메시지 수정", MOMO_LOG_YELLOW, member=after.author)
    _momo_log_field(embed, "채널", after.channel.mention)
    _momo_log_field(embed, "작성자", after.author.mention)
    _momo_log_field(embed, "수정 전", before.content or "텍스트 없음")
    _momo_log_field(embed, "수정 후", after.content or "텍스트 없음")
    if old_files != new_files:
        _momo_log_field(embed, "이전 첨부파일", old_files)
        _momo_log_field(embed, "현재 첨부파일", new_files)
    _momo_log_field(embed, "메시지 링크", after.jump_url)
    await _momo_send_log(guild, "chat_log_channel_id", embed)


@bot.listen("on_raw_bulk_message_delete")
async def momo_chat_bulk_delete_log(payload):
    if payload.guild_id is None:
        return
    guild = bot.get_guild(payload.guild_id)
    if guild is None or _momo_chat_log_excluded(guild, payload.channel_id):
        return
    if not _momo_log_channel(guild, "chat_log_channel_id"):
        return
    embed = _momo_log_embed("🧹 메시지 일괄 삭제", MOMO_LOG_RED)
    _momo_log_field(embed, "채널", f"<#{payload.channel_id}>")
    _momo_log_field(embed, "삭제 개수", len(payload.message_ids))
    _momo_log_field(embed, "메시지 ID", "\n".join(str(mid) for mid in sorted(payload.message_ids)))
    await _momo_send_log(guild, "chat_log_channel_id", embed)


@bot.listen("on_momo_voice_duration")
async def momo_voice_duration_log(guild, user_id, date_str, duration_sec):
    if not _momo_log_channel(guild, "voice_activity_log_channel_id"):
        return
    member = guild.get_member(int(user_id))
    embed = _momo_log_embed("🎙️ 통화시간 기록", MOMO_LOG_BLUE, f"<@{user_id}>", member)
    if member is None:
        embed.set_footer(text=f"사용자 ID: {user_id}")
    _momo_log_field(embed, "집계 날짜", date_str, inline=True)
    _momo_log_field(embed, "집계 시간", f"{format_seconds(duration_sec)} ({duration_sec:,}초)", inline=True)
    await _momo_send_log(guild, "voice_activity_log_channel_id", embed)


# 🧾 [슬래시 명령어 사용 로그] — 예전 쨈미나이봇과 같은 모양
def _momo_command_options_text(data) -> str:
    opts = []
    for opt in (data or {}).get("options") or []:
        if "options" in opt:  # 하위 명령어
            opts.append(str(opt.get("name", "")))
            opts.extend(f"{sub.get('name')}: {sub.get('value', '')}" for sub in opt.get("options") or [])
        else:
            opts.append(f"{opt.get('name')}: {opt.get('value', '')}")
    text = ", ".join(o for o in opts if o)
    if len(text) > 900:
        text = text[:897] + "..."
    return f" (`{text}`)" if text else ""


@bot.listen("on_app_command_completion")
async def momo_command_usage_log(interaction, command):
    guild = interaction.guild
    if guild is None:
        return
    raw = get_guild_setting(guild.id, "command_log_channel_id")
    try:
        channel = guild.get_channel(int(raw)) if raw else None
    except (TypeError, ValueError):
        return
    if not isinstance(channel, discord.TextChannel):
        return
    user = interaction.user
    where = interaction.channel.mention if interaction.channel else "알 수 없음"
    embed = discord.Embed(
        description=(
            f"🧾 **[명령어 사용 로그]** {user.mention} (`{discord.utils.escape_markdown(user.display_name)}`)\n"
            f"• **실행 명령어:** `/{command.qualified_name}`{_momo_command_options_text(interaction.data)}\n"
            f"• **사용 채널:** {where}"
        ),
        color=discord.Color.light_grey(),
        timestamp=datetime.now(KST),
    )
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"[명령어 로그 전송 실패] {guild.name}: {exc}")
