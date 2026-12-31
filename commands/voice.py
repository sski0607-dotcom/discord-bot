"""쨈미나이 통화방 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from features.database import (  # noqa: F401
        fetch_database_from_channel,
        log_voice_duration,
        log_voice_global_goal_action,
        log_voice_goal_action,
    )

__all__ = [
    'JTC_PASSWORD_ROOMS_ENABLED',
    '_JTC_LOCKS',
    '_JTC_ATTEMPTS',
    '_jtc_lock',
    '_jtc_key',
    '_jtc_state',
    '_jtc_save',
    '_jtc_forget',
    '_jtc_new_state',
    '_jtc_room',
    '_jtc_manager',
    '_jtc_error',
    '_jtc_embed',
    '_jtc_allowed_in_server',
    '_jtc_password_hash',
    '_jtc_access',
    '_jtc_render',
    'JtcEditModal',
    'JtcMemberSelect',
    'JtcMemberView',
    'JtcManageView',
    'JtcRoomControlView',
    'JtcPasswordJoinModal',
    'refresh_jtc_password_panel',
    '_jtc_prepare_waiting_room',
    'spawn_jtc_room',
    'delete_jtc_room',
    'cleanup_empty_jtc_room',
    '_jtc_owner_departed',
    'ensure_jtc_waiting_room',
    'recover_jtc_rooms',
    'sweep_empty_jtc_rooms',
    'handle_jtc_voice',
    'get_current_week_monday',
    'VOICE_FIRST_JOIN_DATES_KEY',
    'get_voice_first_join_date',
    'remember_voice_first_join',
    'parse_exempt_period',
    'get_vacation_exempt_days',
    'apply_vacation_deduction',
    'get_user_weekly_goal',
    'is_voice_exempt',
    'update_voice_channel_members',
    'jtc_manage_command',
    'set_global_weekly_goal',
    'reset_global_weekly_goal',
    'view_weekly_goal_status',
    'set_custom_weekly_goal',
    'auto_calculate_weekly_goal',
    'reset_custom_weekly_goal',
    'check_voice_time',
    'list_voice_failed',
]


# =====================================================================
# 기능 코드: 통화방 버튼·모달·헬퍼
# =====================================================================

# --- MOMO 개인 통화방 관리 v2 ---
_JTC_LOCKS = weakref.WeakValueDictionary()
_JTC_ATTEMPTS = {}


def _jtc_lock(key):
    lock = _JTC_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _JTC_LOCKS[key] = lock
    return lock


def _jtc_key(channel_id):
    return f"jtc_room:{channel_id}"


def _jtc_state(vc):
    state = get_guild_setting(vc.guild.id, _jtc_key(vc.id))
    return state if isinstance(state, dict) else None


def _jtc_save(vc, state):
    set_guild_setting(vc.guild.id, _jtc_key(vc.id), state)
    JTC_CREATED_CHANNELS.add(vc.id)
    JTC_ROOM_OWNERS[vc.id] = int(state["owner_id"])


def _jtc_forget(guild_id, channel_id):
    delete_guild_setting(guild_id, _jtc_key(channel_id))
    JTC_CREATED_CHANNELS.discard(channel_id)
    JTC_ROOM_OWNERS.pop(channel_id, None)
    for key in list(_JTC_ATTEMPTS):
        if key[:2] == (guild_id, channel_id):
            _JTC_ATTEMPTS.pop(key, None)


# 쨈미나이봇에서는 비밀번호 통화방(비번 설정 버튼, /통화방입장, 대기실)을 쓰지 않는다.
# 잠금·공개·초대·내보내기 같은 나머지 개인 통화방 관리는 그대로다.
JTC_PASSWORD_ROOMS_ENABLED = False


def _jtc_new_state(owner_id):
    return {"owner_id": int(owner_id), "mode": "open", "password": None,
            "baseline": {}, "allowed": []}


def _jtc_room(interaction, channel_id):
    guild = interaction.guild
    vc = guild.get_channel(channel_id) if guild else None
    if isinstance(vc, discord.VoiceChannel) and _jtc_state(vc):
        return vc
    return None


def _jtc_manager(interaction, vc):
    state = _jtc_state(vc) if vc else None
    return bool(state and (interaction.user.id == state["owner_id"]
                           or (isinstance(interaction.user, discord.Member) and is_staff_member(interaction.user))))


async def _jtc_error(interaction, message):
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


def _jtc_embed(vc, notice=None):
    state = _jtc_state(vc)
    mode = {"open": "🔓 공개", "locked": "🔒 잠금", "password": "🔐 비밀번호"}
    embed = discord.Embed(title="🎧 쨈미나이 · 개인 통화방 관리",
        description="아래 버튼을 이용해 나만의 통화방을 관리하세요.",
        color=MOMO_THEME_COLOR)
    embed.add_field(name="🏠 통화방 이름", value=vc.name, inline=False)
    embed.add_field(name="👑 방장", value=f"<@{state['owner_id']}>")
    embed.add_field(name="👥 인원 제한", value=str(vc.user_limit) + "명" if vc.user_limit else "제한 없음")
    embed.add_field(name="🔓 공개 상태", value=mode.get(state["mode"], "확인 필요"))
    embed.add_field(name="👤 접속 인원", value=f"{sum(not m.bot for m in vc.members)}명")
    if notice:
        embed.add_field(name="최근 작업", value=notice, inline=False)
    embed.set_footer(text="쨈미나이 · 나만의 작은 공간")
    return embed


def _jtc_allowed_in_server(vc, member):
    # 서버가 원래 허용하지 않은 사용자에게 입장 권한을 부여하지 않는다.
    trigger_id = get_guild_setting(vc.guild.id, "jtc_trigger_channel_id")
    trigger = vc.guild.get_channel(int(trigger_id)) if trigger_id else None
    return (not member.bot and vc.permissions_for(member).view_channel
            and isinstance(trigger, discord.VoiceChannel)
            and trigger.permissions_for(member).view_channel
            and trigger.permissions_for(member).connect)


def _jtc_password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                               bytes.fromhex(salt), 240000).hex()


async def _jtc_access(vc, state, mode, allowed=None):
    """방 자체의 connect 권한만 바꾸고 공개 전환 시 원래 값으로 복구한다."""
    state = dict(state)
    # REST에서 최신 권한을 확인해 게이트웨이 캐시 지연으로 인한 덮어쓰기를 줄인다.
    vc = await vc.guild.fetch_channel(vc.id)
    baseline = dict(state.get("baseline", {}))
    if mode == "open" and state["mode"] == "open" and not baseline:
        return vc
    overwrites = dict(vc.overwrites)
    # 알 수 없는 권한 대상은 임의로 해석하지 않고 변경을 중단한다.
    if any(not isinstance(target, (discord.Role, discord.Member)) for target in overwrites):
        raise RuntimeError("통화방 권한 대상 캐시를 확인할 수 없습니다.")
    by_id = {target.id: target for target in overwrites}

    def set_connect(target, value, remember=True):
        ow = overwrites.get(target, discord.PermissionOverwrite())
        key = str(target.id)
        if remember and key not in baseline:
            baseline[key] = {"connect": ow.connect,
                             "role": isinstance(target, discord.Role)}
        ow.connect = value
        if ow.is_empty():
            overwrites.pop(target, None)
        else:
            overwrites[target] = ow

    if mode == "open":
        for key, original in baseline.items():
            target = by_id.get(int(key))
            if target is None:
                target = (vc.guild.get_role(int(key)) if original["role"]
                          else vc.guild.get_member(int(key)))
            if target is not None:
                set_connect(target, original["connect"], remember=False)
        state.update(mode="open", allowed=[], baseline={}, password=None)
    else:
        ids = {int(x) for x in (allowed if allowed is not None else state.get("allowed", []))}
        ids.add(int(state["owner_id"]))
        me = vc.guild.me
        # 역할별 명시적 connect 허용도 잠금 시 막아야 @everyone 거부를 우회하지 못한다.
        for target, ow in list(overwrites.items()):
            if me and target.id == me.id:
                continue
            if target.id not in ids and ow.connect is True:
                set_connect(target, False)
        bot_can_connect = bool(me and vc.permissions_for(me).connect)
        set_connect(vc.guild.default_role, False)
        if me and bot_can_connect:
            set_connect(me, True)
        for uid in ids:
            member = vc.guild.get_member(uid)
            if member is not None:
                set_connect(member, True)
        # 이전에 초대/인증한 사람이 목록에서 제거되면 권한도 철회한다.
        for uid in set(map(int, state.get("allowed", []))) - ids:
            member = vc.guild.get_member(uid) or by_id.get(uid)
            if member is not None:
                set_connect(member, False)
        state.update(mode=mode, allowed=sorted(ids), baseline=baseline)
        if mode != "password":
            state["password"] = None

    updated = await vc.edit(overwrites=overwrites, reason="쨈미나이 통화방 입장 설정")
    _jtc_save(vc, state)
    return updated or vc


async def _jtc_render(interaction, vc, notice=None):
    await interaction.edit_original_response(
        content=None,
        embed=_jtc_embed(vc, notice),
        view=JtcManageView(vc.id),
    )
    try:
        await refresh_jtc_password_panel(vc.guild)
    except Exception:
        print("[JTC 비밀번호 패널 갱신 실패]", flush=True)
        traceback.print_exc()


class JtcEditModal(discord.ui.Modal):
    def __init__(self, vc, action):
        titles = {"name": "통화방 이름 변경", "limit": "최대 인원 설정", "password": "비밀번호 설정"}
        super().__init__(title=titles[action])
        self.room_id = vc.id
        self.action = action
        if action == "name":
            self.value_input = discord.ui.TextInput(label="통화방 이름", default=vc.name, max_length=100)
        elif action == "limit":
            self.value_input = discord.ui.TextInput(label="최대 인원 (0 = 무제한, 1~99)", default=str(vc.user_limit), max_length=2)
        else:
            self.value_input = discord.ui.TextInput(label="새 비밀번호 (4~64자)", min_length=4, max_length=64)
        self.add_item(self.value_input)

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=interaction.message is None)
        async with _jtc_lock((interaction.guild_id, self.room_id)):
            vc = _jtc_room(interaction, self.room_id)
            if not _jtc_manager(interaction, vc):
                return await _jtc_error(interaction, "❌ 방이 없거나 관리 권한이 없습니다.")
            value = self.value_input.value.strip()
            try:
                if self.action == "name":
                    if not value:
                        return await _jtc_error(interaction, "❌ 이름을 입력해 주세요.")
                    vc = await vc.edit(name=value) or vc
                    notice = "✅ 이름을 변경했습니다."
                elif self.action == "limit":
                    if not value.isascii() or not value.isdigit() or not 0 <= int(value) <= 99:
                        return await _jtc_error(interaction, "❌ 0~99 사이 숫자를 입력해 주세요.")
                    vc = await vc.edit(user_limit=int(value)) or vc
                    notice = "✅ 인원 제한을 변경했습니다."
                else:
                    if len(value) < 4:
                        return await _jtc_error(interaction, "❌ 비밀번호는 4자 이상이어야 합니다.")
                    state = dict(_jtc_state(vc))
                    salt = secrets.token_hex(16)
                    digest = await asyncio.to_thread(_jtc_password_hash, value, salt)
                    state["password"] = {"salt": salt, "hash": digest}
                    vc = await _jtc_access(vc, state, "password", [m.id for m in vc.members if not m.bot])
                    notice = "✅ 비밀번호를 설정했습니다. 이용자는 통화방 대기실의 상시 패널에서 방을 선택해 인증할 수 있습니다. /통화방입장도 계속 사용할 수 있습니다."
                await _jtc_render(interaction, vc, notice)
            except (discord.HTTPException, OSError) as e:
                await _jtc_error(interaction, "❌ 설정 변경에 실패했습니다. 봇 권한을 확인해 주세요.")
                print(f"[쨈미나이 통화방 설정] {type(e).__name__}: {e}")
            except Exception:
                traceback.print_exc()
                await _jtc_error(interaction, "❌ 설정 처리 중 오류가 발생했습니다.")


class JtcMemberSelect(discord.ui.UserSelect):
    def __init__(self, room_id, action):
        super().__init__(placeholder="대상 멤버 선택", min_values=1, max_values=1, row=0)
        self.room_id = room_id
        self.action = action

    async def callback(self, interaction):
        await interaction.response.defer()
        async with _jtc_lock((interaction.guild_id, self.room_id)):
            vc = _jtc_room(interaction, self.room_id)
            if not _jtc_manager(interaction, vc):
                return await _jtc_error(interaction, "❌ 관리 권한이 없습니다.")
            member = interaction.guild.get_member(self.values[0].id)
            if member is None or member.bot:
                return await _jtc_error(interaction, "❌ 올바른 서버 멤버를 선택해 주세요.")
            state = dict(_jtc_state(vc))
            in_room = member.voice is not None and member.voice.channel == vc
            try:
                if self.action == "transfer":
                    if not in_room:
                        return await _jtc_error(interaction, "❌ 현재 통화방에 있는 멤버만 방장이 될 수 있습니다.")
                    state["owner_id"] = member.id
                    if state["mode"] != "open":
                        vc = await _jtc_access(vc, state, state["mode"])
                    else:
                        _jtc_save(vc, state)
                    # 위임 이전 관리 패널은 다음 조작부터 권한 검사에서 차단된다.
                    await interaction.edit_original_response(content=f"✅ {member.mention} 님에게 방장을 위임했습니다.", embed=None, view=None)
                    return
                if self.action == "invite":
                    if not _jtc_allowed_in_server(vc, member):
                        return await _jtc_error(interaction, "❌ 서버의 통화방 입장 권한이 없는 멤버입니다.")
                    if state["mode"] != "open":
                        vc = await _jtc_access(vc, state, state["mode"], state["allowed"] + [member.id])
                    try:
                        await member.send(f"🎧 {vc.guild.name}의 {vc.name} 통화방에 초대되었습니다.\nhttps://discord.com/channels/{vc.guild.id}/{vc.id}")
                        notice = "✅ 입장을 허용하고 초대 DM을 보냈습니다."
                    except discord.HTTPException:
                        notice = f"✅ 입장 허용 완료. DM은 전송하지 못했습니다. 채널: {vc.mention}"
                else:
                    if not in_room or member.id == state["owner_id"]:
                        return await _jtc_error(interaction, "❌ 방장을 제외한 현재 참가자만 내보낼 수 있습니다.")
                    if is_momo_admin(member):
                        return await _jtc_error(interaction, "❌ 서버 관리자는 내보내기 대상으로 사용할 수 없습니다.")
                    if state["mode"] != "open":
                        vc = await _jtc_access(vc, state, state["mode"], [x for x in state["allowed"] if x != member.id])
                    if member.voice and member.voice.channel == vc:
                        await member.move_to(None, reason="쨈미나이 방장 요청")
                    notice = "✅ 멤버를 내보냈습니다."
                await _jtc_render(interaction, vc, notice)
            except Exception:
                traceback.print_exc()
                await _jtc_error(interaction, "❌ 작업 실패. 봇 권한과 대상 역할을 확인해 주세요.")


class JtcMemberView(discord.ui.View):
    def __init__(self, room_id, action):
        super().__init__(timeout=180)
        self.room_id = room_id
        self.add_item(JtcMemberSelect(room_id, action))

    @discord.ui.button(label="뒤로", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction, button):
        vc = _jtc_room(interaction, self.room_id)
        if not _jtc_manager(interaction, vc):
            return await _jtc_error(interaction, "❌ 관리 권한이 없습니다.")
        await interaction.response.edit_message(content=None, embed=_jtc_embed(vc), view=JtcManageView(vc.id))


class JtcManageView(discord.ui.View):
    def __init__(self, room_id):
        super().__init__(timeout=300)
        self.room_id = room_id

    async def interaction_check(self, interaction):
        if _jtc_manager(interaction, _jtc_room(interaction, self.room_id)):
            return True
        await _jtc_error(interaction, "❌ 방장 또는 서버 운영진만 관리할 수 있습니다.")
        return False

    async def _modal(self, interaction, action):
        await interaction.response.send_modal(JtcEditModal(_jtc_room(interaction, self.room_id), action))

    async def _select(self, interaction, action):
        await interaction.response.edit_message(content="대상 멤버를 선택해 주세요.", view=JtcMemberView(self.room_id, action))

    async def _access(self, interaction, action):
        await interaction.response.defer()
        async with _jtc_lock((interaction.guild_id, self.room_id)):
            vc = _jtc_room(interaction, self.room_id)
            if not _jtc_manager(interaction, vc):
                return await _jtc_error(interaction, "❌ 관리 권한이 없습니다.")
            state = dict(_jtc_state(vc))
            try:
                if action == "open":
                    vc = await _jtc_access(vc, state, "open")
                    notice = "✅ 원래 입장 권한을 복구하고 비밀번호를 해제했습니다."
                elif action == "clear_password":
                    if state["mode"] != "password":
                        return await _jtc_render(interaction, vc, "설정된 비밀번호가 없습니다.")
                    vc = await _jtc_access(vc, state, "locked")
                    notice = "✅ 비밀번호를 해제했습니다. 잠금 상태는 유지합니다."
                else:
                    vc = await _jtc_access(vc, state, "locked", [m.id for m in vc.members if not m.bot])
                    notice = "✅ 현재 참가자 및 초대받은 멤버만 입장할 수 있습니다."
                await _jtc_render(interaction, vc, notice)
            except Exception:
                traceback.print_exc()
                await _jtc_error(interaction, "❌ 입장 권한 설정 실패. 봇의 채널·역할 관리 권한을 확인해 주세요.")

    @discord.ui.button(label="📝 이름", style=discord.ButtonStyle.secondary, row=0)
    async def name(self, interaction, button):
        await self._modal(interaction, "name")

    @discord.ui.button(label="👥 인원", style=discord.ButtonStyle.secondary, row=0)
    async def limit(self, interaction, button):
        await self._modal(interaction, "limit")

    @discord.ui.button(label="👑 위임", style=discord.ButtonStyle.secondary, row=0)
    async def transfer(self, interaction, button):
        await self._select(interaction, "transfer")

    @discord.ui.button(label="🔒 잠금", style=discord.ButtonStyle.secondary, row=1)
    async def lock_room(self, interaction, button):
        await self._access(interaction, "locked")

    @discord.ui.button(label="🔓 공개", style=discord.ButtonStyle.secondary, row=1)
    async def open_room(self, interaction, button):
        await self._access(interaction, "open")

    @discord.ui.button(label="💌 초대", style=discord.ButtonStyle.secondary, row=1)
    async def invite(self, interaction, button):
        await self._select(interaction, "invite")

    @discord.ui.button(label="🚪 내보내기", style=discord.ButtonStyle.danger, row=2)
    async def kick(self, interaction, button):
        await self._select(interaction, "kick")

    @discord.ui.button(label="🔄 새로고침", style=discord.ButtonStyle.secondary, row=3)
    async def refresh(self, interaction, button):
        vc = _jtc_room(interaction, self.room_id)
        await interaction.response.edit_message(embed=_jtc_embed(vc), view=JtcManageView(vc.id))

    @discord.ui.button(label="닫기", style=discord.ButtonStyle.secondary, row=3)
    async def close(self, interaction, button):
        await interaction.response.edit_message(content="통화방 관리 화면을 닫았습니다.", embed=None, view=None)


class JtcRoomControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="⚙️ 통화방 관리", style=discord.ButtonStyle.secondary, custom_id="btn_jtc_settings")
    async def open_settings(self, interaction, button):
        vc = _jtc_room(interaction, interaction.channel_id)
        if not _jtc_manager(interaction, vc):
            return await _jtc_error(interaction, "❌ 방장 또는 서버 운영진만 관리할 수 있습니다.")
        await interaction.response.send_message(embed=_jtc_embed(vc), view=JtcManageView(vc.id), ephemeral=True)


class JtcPasswordJoinModal(discord.ui.Modal, title="🔐 통화방 비밀번호 인증"):
    password_input = discord.ui.TextInput(label="통화방 비밀번호", min_length=4, max_length=64)

    def __init__(self, room_id):
        super().__init__()
        self.room_id = room_id

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        key = (interaction.guild_id, self.room_id, interaction.user.id)
        async with _jtc_lock((interaction.guild_id, self.room_id)):
            vc = _jtc_room(interaction, self.room_id)
            state = _jtc_state(vc) if vc else None
            if not state or state["mode"] != "password" or not state.get("password"):
                return await _jtc_error(interaction, "❌ 비밀번호 인증을 사용할 수 없는 통화방입니다.")
            member = interaction.guild.get_member(interaction.user.id)
            waiting_room = get_jtc_waiting_room(interaction.guild)
            if member is None or not _jtc_allowed_in_server(vc, member):
                return await _jtc_error(interaction, "❌ 서버의 통화방 입장 권한이 없습니다.")
            if waiting_room is None or member.voice is None or member.voice.channel != waiting_room:
                return await _jtc_error(interaction, "❌ 대기실을 벗어나 인증이 취소되었습니다. 대기실에서 다시 시도해 주세요.")
            now = time.monotonic()
            count, until = _JTC_ATTEMPTS.get(key, (0, 0))
            if now >= until:
                count, until = 0, now + 60
            if count >= 5:
                return await _jtc_error(interaction, "❌ 입력 횟수를 초과했습니다. 1분 뒤 다시 시도하세요.")
            stored = state["password"]
            digest = await asyncio.to_thread(_jtc_password_hash, self.password_input.value.strip(), stored["salt"])
            if not hmac.compare_digest(digest, stored["hash"]):
                _JTC_ATTEMPTS[key] = (count + 1, until)
                return await _jtc_error(interaction, "❌ 비밀번호가 일치하지 않습니다.")
            try:
                vc = await _jtc_access(vc, state, "password", state["allowed"] + [member.id])
                _JTC_ATTEMPTS.pop(key, None)
                try:
                    await member.move_to(vc, reason="쨈미나이 통화방 비밀번호 인증 완료")
                    await interaction.edit_original_response(content=f"✅ 비밀번호 인증 성공! {vc.mention}(으)로 이동했습니다.")
                except discord.HTTPException as move_error:
                    print(f"[JTC 자동 이동 실패] {interaction.guild.name} / {member.id}: {type(move_error).__name__}: {move_error}")
                    await interaction.edit_original_response(content=f"✅ 비밀번호 인증 및 입장 권한 부여 완료! 다만 자동 이동에 실패했습니다. {vc.mention}에 직접 입장해 주세요.")
            except Exception:
                traceback.print_exc()
                await _jtc_error(interaction, "❌ 입장 권한을 부여하지 못했습니다.")


async def refresh_jtc_password_panel(guild: discord.Guild, waiting_room=None) -> bool:
    """대기실의 상시 비밀번호 인증 패널을 현재 비밀번호 통화방 목록과 동기화한다."""
    if not JTC_PASSWORD_ROOMS_ENABLED:
        return False  # 쨈미나이봇: 비밀번호 통화방 기능을 쓰지 않는다.
    waiting_room = waiting_room or get_jtc_waiting_room(guild)
    if not isinstance(waiting_room, discord.VoiceChannel):
        return False

    password_rooms = []
    for room in guild.voice_channels:
        if room.id == waiting_room.id:
            continue
        state = _jtc_state(room)
        if state and state.get("mode") == "password" and state.get("password"):
            password_rooms.append(room)

    stored_message_id = get_guild_setting(
        guild.id,
        "jtc_password_panel_message_id",
    )

    def save_message_id(message_id: int):
        set_guild_setting(
            guild.id,
            "jtc_password_panel_message_id",
            int(message_id),
        )

    return await ensure_password_room_panel(
        waiting_room=waiting_room,
        password_rooms=password_rooms,
        modal_factory=JtcPasswordJoinModal,
        stored_message_id=stored_message_id,
        save_message_id=save_message_id,
    )


async def _jtc_prepare_waiting_room(waiting_room: discord.VoiceChannel):
    """대기실에서 봇이 패널을 게시하고 갱신하는 데 필요한 권한을 보장한다."""
    me = waiting_room.guild.me
    if me is None:
        return

    overwrite = waiting_room.overwrites_for(me)
    changed = False
    for permission in (
        "view_channel",
        "connect",
        "manage_channels",
        "move_members",
        "send_messages",
        "embed_links",
        "read_message_history",
    ):
        if getattr(overwrite, permission) is not True:
            setattr(overwrite, permission, True)
            changed = True

    if changed:
        await waiting_room.set_permissions(
            me,
            overwrite=overwrite,
            reason="쨈미나이 비밀번호 인증 패널 게시 권한 설정",
        )






async def spawn_jtc_room(guild: discord.Guild, member: discord.Member) -> Optional[discord.VoiceChannel]:
    async with _jtc_lock((guild.id, "spawn", member.id)):
        trigger_id = get_guild_setting(guild.id, "jtc_trigger_channel_id")
        if not trigger_id or not member.voice or not member.voice.channel or member.voice.channel.id != int(trigger_id):
            return None
        category, base_overwrites = get_jtc_category_and_overwrites(guild, member)
        overwrites = dict(base_overwrites or {})
        # 인증 완료 후 대기실에서 개인 통화방으로 이동시킬 수 있도록 봇에 이동 권한을 보장한다.
        me = guild.me
        if me:
            bot_overwrite = overwrites.get(me, discord.PermissionOverwrite())
            bot_overwrite.view_channel = True
            bot_overwrite.connect = True
            bot_overwrite.manage_channels = True
            bot_overwrite.move_members = True
            overwrites[me] = bot_overwrite
        channel_name = f"🔊┇ {extract_pure_name(member.display_name)}님의 방"[:100]
        new_vc = None
        try:
            new_vc = await guild.create_voice_channel(name=channel_name, category=category,
                overwrites=overwrites, reason="쨈미나이 개인 통화방 자동 생성")
            _jtc_save(new_vc, _jtc_new_state(member.id))
            # 사용자가 이미 트리거에서 나갔다면 빈 방을 남기지 않는다.
            if not member.voice or not member.voice.channel or member.voice.channel.id != int(trigger_id):
                await delete_jtc_room(new_vc, "통화방 생성 요청 취소")
                return None
            await member.move_to(new_vc)
        except Exception:
            print(f"[통화방 생성 오류] {guild.name}")
            traceback.print_exc()
            if new_vc is not None and not any(not m.bot for m in new_vc.members):
                await delete_jtc_room(new_vc, "통화방 생성 실패 정리")
            return None
        try:
            await new_vc.send(content=f"{member.mention} 개인 통화방이 생성되었습니다!",
                view=JtcRoomControlView(), allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False))
        except Exception:
            print(f"[통화방 패널 오류] {guild.name}")
            traceback.print_exc()
        return new_vc


async def delete_jtc_room(channel, reason: str) -> bool:
    try:
        await channel.delete(reason=reason)
    except discord.NotFound:
        pass
    except discord.HTTPException as e:
        print(f"[통화방 삭제 오류] {channel.id}: {e}")
        return False
    _jtc_forget(channel.guild.id, channel.id)
    try:
        await refresh_jtc_password_panel(channel.guild)
    except Exception:
        print(f"[JTC 비밀번호 패널 삭제 후 갱신 실패] channel={channel.id}", flush=True)
        traceback.print_exc()
    return True


async def cleanup_empty_jtc_room(channel, *, allow_unregistered=False) -> bool:
    if not isinstance(channel, discord.VoiceChannel) or not _jtc_state(channel):
        return False
    async with _jtc_lock((channel.guild.id, channel.id)):
        if not _jtc_state(channel) or any(not m.bot for m in channel.members):
            return False
        return await delete_jtc_room(channel, "빈 개인 통화방 자동 삭제")


async def _jtc_owner_departed(vc):
    async with _jtc_lock((vc.guild.id, vc.id)):
        state = _jtc_state(vc)
        if not state:
            return
        humans = [m for m in vc.members if not m.bot]
        if not humans:
            await delete_jtc_room(vc, "빈 개인 통화방 자동 삭제")
            return
        if any(m.id == state["owner_id"] for m in humans):
            return
        state = dict(state)
        state["owner_id"] = humans[0].id
        if state["mode"] == "open":
            _jtc_save(vc, state)
        else:
            await _jtc_access(vc, state, state["mode"])


async def ensure_jtc_waiting_room(guild: discord.Guild) -> Optional[discord.VoiceChannel]:
    """서버별 비밀번호 인증 대기실과 상시 인증 패널을 보장한다."""
    if not JTC_PASSWORD_ROOMS_ENABLED:
        return None  # 쨈미나이봇: 비밀번호 통화방을 쓰지 않으므로 대기실을 만들지 않는다.
    existing = get_jtc_waiting_room(guild)
    if existing:
        try:
            await _jtc_prepare_waiting_room(existing)
            await refresh_jtc_password_panel(guild, existing)
        except discord.HTTPException as exc:
            print(f"[JTC 대기실 패널 준비 실패] {guild.name}: {exc}", flush=True)
        return existing

    # 설정에 저장된 채널이 삭제된 경우에는 오래된 ID를 정리한다.
    old_id = get_guild_setting(guild.id, JTC_WAITING_ROOM_KEY)
    if old_id:
        delete_guild_setting(guild.id, JTC_WAITING_ROOM_KEY)

    # 관리자가 같은 이름으로 미리 만든 채널이 있으면 중복 생성하지 않고 채택한다.
    existing = discord.utils.get(guild.voice_channels, name=JTC_WAITING_ROOM_NAME)
    if existing:
        set_guild_setting(guild.id, JTC_WAITING_ROOM_KEY, existing.id)
        try:
            await _jtc_prepare_waiting_room(existing)
            await refresh_jtc_password_panel(guild, existing)
        except discord.HTTPException as exc:
            print(f"[JTC 기존 대기실 패널 준비 실패] {guild.name}: {exc}", flush=True)
        return existing

    trigger_id = get_guild_setting(guild.id, "jtc_trigger_channel_id")
    trigger = guild.get_channel(int(trigger_id)) if trigger_id else None
    if not isinstance(trigger, discord.VoiceChannel):
        # 임시 통화방 생성 채널이 아직 설정되지 않은 서버에서는 초기 설정이 끝날 때까지 대기한다.
        return None

    me = guild.me
    if not me or not me.guild_permissions.manage_channels:
        print(f"[JTC 대기실 생성 실패] {guild.name}: 봇에 채널 관리 권한이 없습니다.")
        return None

    # 생성 트리거 채널과 같은 카테고리·기본 접근 정책을 사용한다.
    overwrites = dict(trigger.overwrites)
    bot_overwrite = overwrites.get(me, discord.PermissionOverwrite())
    bot_overwrite.view_channel = True
    bot_overwrite.connect = True
    bot_overwrite.manage_channels = True
    bot_overwrite.move_members = True
    bot_overwrite.send_messages = True
    bot_overwrite.embed_links = True
    bot_overwrite.read_message_history = True
    overwrites[me] = bot_overwrite

    try:
        waiting_room = await guild.create_voice_channel(
            name=JTC_WAITING_ROOM_NAME,
            category=trigger.category,
            overwrites=overwrites,
            reason="쨈미나이 비밀번호 인증 대기실 자동 생성",
        )
        set_guild_setting(guild.id, JTC_WAITING_ROOM_KEY, waiting_room.id)
        await refresh_jtc_password_panel(guild, waiting_room)
        print(f"[JTC 대기실 생성 완료] {guild.name} / {waiting_room.id}")
        return waiting_room
    except discord.HTTPException as exc:
        print(f"[JTC 대기실 생성/패널 실패] {guild.name}: {type(exc).__name__}: {exc}")
        return None


async def recover_jtc_rooms(guild: discord.Guild) -> dict:
    restored, deleted = [], []
    for key, state in list(storage.get_all_settings(guild.id).items()):
        if not key.startswith("jtc_room:") or not isinstance(state, dict):
            continue
        try:
            channel_id = int(key.split(":", 1)[1])
            vc = guild.get_channel(channel_id)
            if not isinstance(vc, discord.VoiceChannel):
                # 캐시에서 확인하지 못한 채널은 API로 확인 후 삭제된 경우만 기록 제거.
                try:
                    vc = await guild.fetch_channel(channel_id)
                except discord.NotFound:
                    _jtc_forget(guild.id, channel_id)
                    continue
                if not isinstance(vc, discord.VoiceChannel):
                    continue
            _jtc_save(vc, state)
            if not any(not m.bot for m in vc.members):
                if await cleanup_empty_jtc_room(vc):
                    deleted.append(channel_id)
            else:
                await _jtc_owner_departed(vc)
                restored.append(channel_id)
        except Exception:
            traceback.print_exc()
    return {"restored": restored, "deleted": deleted}


JTC_SWEEP_MIN_AGE = timedelta(minutes=5)


async def sweep_empty_jtc_rooms(guild: discord.Guild) -> list:
    """마지막 사람이 나갈 때 디스코드 오류로 지우지 못한 빈 방을 나중에 다시 지운다."""
    deleted = []
    for key in list(storage.get_all_settings(guild.id)):
        if not key.startswith("jtc_room:"):
            continue
        vc = guild.get_channel(int(key.split(":", 1)[1]))
        # 방금 만들어 방장이 아직 옮겨 오는 중인 방은 건드리지 않는다.
        if vc is None or datetime.now(timezone.utc) - vc.created_at < JTC_SWEEP_MIN_AGE:
            continue
        if await cleanup_empty_jtc_room(vc):
            deleted.append(vc.id)
    return deleted


async def handle_jtc_voice(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    if before.channel == after.channel:
        return
    guild = member.guild
    trigger_id = get_guild_setting(guild.id, "jtc_trigger_channel_id")
    if momo_feature(guild.id, "jtc") and after.channel and trigger_id and after.channel.id == int(trigger_id):
        print(f"[통화방 생성 요청] {guild.name} / {member.display_name}")
        await spawn_jtc_room(guild, member)
    if before.channel and _jtc_state(before.channel):
        try:
            await _jtc_owner_departed(before.channel)
        except Exception:
            print(f"[통화방 정리 오류] {guild.name}")
            traceback.print_exc()

def get_current_week_monday(dt: datetime) -> str:
    monday = dt - timedelta(days=dt.weekday())
    return monday.strftime("%Y-%m-%d")


# 서버 재가입으로 Discord의 Member.joined_at 값이 갱신되어도
# 최초 관측한 서버 가입일을 유지해 주간 목표 감면이 반복 초기화되지 않게 한다.
VOICE_FIRST_JOIN_DATES_KEY = "voice_first_join_dates"

def get_voice_first_join_date(guild_id: int, user_id: int):
    records = get_guild_setting(guild_id, VOICE_FIRST_JOIN_DATES_KEY, {})
    if not isinstance(records, dict):
        return None
    raw = records.get(str(user_id))
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None

def remember_voice_first_join(member: discord.Member):
    """최초로 확인한 서버 가입일을 서버별 SQLite 설정에 보존한다. 재가입 시 덮어쓰지 않는다."""
    if member.bot or not member.joined_at:
        return get_voice_first_join_date(member.guild.id, member.id)

    guild_id = int(member.guild.id)
    user_key = str(member.id)
    records = get_guild_setting(guild_id, VOICE_FIRST_JOIN_DATES_KEY, {})
    if not isinstance(records, dict):
        records = {}

    existing = records.get(user_key)
    if existing:
        try:
            return datetime.strptime(str(existing), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            # 손상된 값만 현재 Discord 가입일로 복구한다.
            pass

    first_join_date = member.joined_at.astimezone(KST).date()
    records[user_key] = first_join_date.isoformat()
    set_guild_setting(guild_id, VOICE_FIRST_JOIN_DATES_KEY, records)
    return first_join_date

def parse_exempt_period(exempt_info: Optional[dict]) -> Optional[tuple]:
    """휴가 기록을 (시작일, 종료일)로 해석한다. start 가 없으면 until 하루로 본다."""
    if not isinstance(exempt_info, dict):
        return None
    until_raw = str(exempt_info.get("until") or "").strip()
    if not until_raw:
        return None
    try:
        until_date = datetime.strptime(until_raw, "%Y-%m-%d").date()
    except ValueError:
        return None

    start_raw = str(exempt_info.get("start") or "").strip()
    start_date = until_date
    if start_raw:
        try:
            start_date = datetime.strptime(start_raw, "%Y-%m-%d").date()
        except ValueError:
            start_date = until_date
    if start_date > until_date:
        start_date = until_date
    return start_date, until_date

def get_vacation_exempt_days(guild_id: int, user_id: int, reference_dt: Optional[datetime] = None) -> int:
    """reference_dt 가 속한 주(월~일)와 휴가 기간이 겹치는 일수(0~7일)."""
    now = reference_dt or datetime.now(KST)
    week_monday = (now - timedelta(days=now.weekday())).date()
    week_sunday = week_monday + timedelta(days=6)

    exempt_info = VOICE_EXEMPTIONS.get(guild_id, {}).get(str(user_id))
    period = parse_exempt_period(exempt_info)
    if not period:
        return 0
    start_date, until_date = period

    overlap_start = max(start_date, week_monday)
    overlap_end = min(until_date, week_sunday)
    if overlap_end < overlap_start:
        return 0
    return (overlap_end - overlap_start).days + 1

def apply_vacation_deduction(calc_sec: int, reason_text: Optional[str], exempt_days: int) -> tuple[int, Optional[str]]:
    """휴가 일수만큼 주간 목표를 차감한다. (1~6일: 하루 1시간, 7일: 전액 면제)"""
    if exempt_days >= 7:
        vacation_text = "휴가 7일(전액 면제)"
        calc_sec = 0
    elif exempt_days > 0:
        calc_sec = max(0, calc_sec - exempt_days * 3600)
        vacation_text = f"휴가 {exempt_days}일(-{exempt_days}시간)"
    else:
        return calc_sec, reason_text

    if reason_text:
        reason_text = f"{reason_text} + {vacation_text}"
    else:
        reason_text = vacation_text
    return calc_sec, reason_text

def get_user_weekly_goal(guild_id: int, user_id: int, reference_dt: Optional[datetime] = None) -> tuple[int, Optional[str]]:
    now = reference_dt or datetime.now(KST)
    current_monday = get_current_week_monday(now)
    u_str = str(user_id)

    guild_goals = VOICE_CUSTOM_GOALS.get(guild_id, {})
    goal_info = guild_goals.get(u_str)
    if goal_info and goal_info.get("week_start") == current_monday:
        # 관리자가 /통화목표설정 으로 직접 지정한 개별 목표는 수동 오버라이드이므로 그대로 쓴다.
        return int(goal_info["target_sec"]), goal_info.get("reason")

    base_sec = momo_base_goal(guild_id, user_id, "weekly")
    base_reason = None
    global_info = VOICE_GLOBAL_GOALS.get(guild_id)
    if global_info and global_info.get("week_start") == current_monday:
        base_sec = int(global_info["target_sec"])
        base_reason = global_info.get("reason")

    calc_sec = base_sec
    reason_text = base_reason

    # 최초 가입일이 이번 주(월~일)에 속할 때만 남은 실제 활동 가능 일수로 비례 감면한다.
    # 재가입해도 최초 가입일 기록은 SQLite에 남으므로 같은 주 감면이 초기화되지 않는다.
    first_join_date = get_voice_first_join_date(guild_id, user_id)
    week_start_date = datetime.strptime(current_monday, "%Y-%m-%d").date()
    week_end_date = week_start_date + timedelta(days=6)
    joined_this_week = bool(first_join_date and week_start_date <= first_join_date <= week_end_date)

    if joined_this_week:
        remaining_days = (week_end_date - first_join_date).days + 1
        active_days = remaining_days
        calc_sec = min(base_sec, round((base_sec / 60) * active_days / 7) * 60)
        day_name = WEEKDAYS_KO[first_join_date.weekday()]
        reason_text = f"{day_name}요일 최초 합류 ({remaining_days}일 비례)"
        if base_reason:
            reason_text += f" + {base_reason}"

    # 🏖️ 휴가(VOICE_EXEMPTIONS)가 이 주와 겹치는 일수만큼 주간 목표에서 추가 차감한다.
    exempt_days = get_vacation_exempt_days(guild_id, user_id, now)
    return apply_vacation_deduction(calc_sec, reason_text, exempt_days)

def is_voice_exempt(guild_id: int, user_id: int, reference_dt: Optional[datetime] = None) -> Optional[dict]:
    guild_exempts = VOICE_EXEMPTIONS.get(guild_id, {})
    exempt_info = guild_exempts.get(str(user_id))
    if not exempt_info:
        return None
    period = parse_exempt_period(exempt_info)
    if not period:
        return None
    start_date, until_date = period
    today_date = (reference_dt or datetime.now(KST)).date()
    has_start = bool(str(exempt_info.get("start") or "").strip())
    if has_start:
        active = start_date <= today_date <= until_date
    else:
        # 구버전 기록(start 없음)은 종료일까지만 보던 기존 동작을 유지한다.
        active = today_date <= until_date
    if active:
        return exempt_info
    return None

async def update_voice_channel_members(channel: Optional[discord.VoiceChannel]):
    if not channel:
        return
    now = datetime.now(KST)
    if is_voice_paused_channel(channel):
        for m in channel.members:
            session_key = (channel.guild.id, m.id)
            if session_key in VOICE_ACTIVE_SESSIONS:
                sess = VOICE_ACTIVE_SESSIONS[session_key]
                if sess["active"] and sess["start_time"]:
                    duration = int((now - sess["start_time"]).total_seconds())
                    date_str = sess["start_time"].strftime("%Y-%m-%d")
                    await log_voice_duration(channel.guild, m.id, date_str, duration)
                sess["active"] = False
                sess["start_time"] = None
        return

    human_members = [m for m in channel.members if not m.bot]

    for m in human_members:
        if not is_target_member(m):
            continue
        should_track = should_track_voice(m, channel, len(human_members))
        session_key = (channel.guild.id, m.id)
        sess = VOICE_ACTIVE_SESSIONS.get(session_key)

        if sess and sess["active"] and not should_track:
            if sess["start_time"]:
                duration = int((now - sess["start_time"]).total_seconds())
                date_str = sess["start_time"].strftime("%Y-%m-%d")
                await log_voice_duration(channel.guild, m.id, date_str, duration)
            sess["active"] = False
            sess["start_time"] = None
        elif should_track and (not sess or not sess["active"]):
            VOICE_ACTIVE_SESSIONS[session_key] = {
                "active": True,
                "start_time": now,
                "guild_id": channel.guild.id
            }


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="통화방관리", description="현재 개인 통화방의 관리 화면을 엽니다.")
@app_commands.guild_only()
async def jtc_manage_command(interaction: discord.Interaction):
    voice = getattr(interaction.user, "voice", None)
    vc = _jtc_room(interaction, voice.channel.id) if voice and voice.channel else None
    if not _jtc_manager(interaction, vc):
        return await _jtc_error(interaction, "❌ 관리할 개인 통화방에 입장해 주세요.")
    await interaction.response.send_message(embed=_jtc_embed(vc), view=JtcManageView(vc.id), ephemeral=True)


@bot.tree.command(name="전체통화목표설정", description="[관리자 전용] 수요일 봇 도입 등 길드 전체의 이번 주 목표 통화 시간(역할별 기본값)을 일괄 조정합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(목표시간="이번 주 전체 기준 시간(숫자만 입력, 예: 7.5 또는 8)", 사유="전체 조정 사유 (예: 수요일 봇 기능 도입)")
async def set_global_weekly_goal(interaction: discord.Interaction, 목표시간: float, 사유: str = "주중 봇 도입/전체 감면"):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    if 목표시간 < 0 or 목표시간 > 11:
        await interaction.followup.send("❌ 목표 시간은 `0` 이상 `11` 이하의 숫자로 입력해 주세요.", ephemeral=True)
        return

    now = datetime.now(KST)
    week_monday = get_current_week_monday(now)
    target_sec = int(목표시간 * 3600)

    payload = {
        "week_start": week_monday,
        "target_sec": target_sec,
        "reason": 사유.strip()
    }
    await log_voice_global_goal_action(interaction.guild, "set", payload)

    embed = discord.Embed(
        title="🌐 [길드 전체 주간 통화 목표 일괄 설정 완료]",
        description=f"이번 주(`{week_monday}` 주간) 모든 길드원의 기본 목표 시간이 일괄 변경되었습니다.",
        color=MOMO_THEME_COLOR
    )
    embed.add_field(name="전체 적용 목표 시간", value=f"**{format_hours_short(target_sec)}** (이번 주 한정)", inline=True)
    embed.add_field(name="조정 사유", value=사유.strip(), inline=True)
    embed.set_footer(text="개별 감면이 설정된 유저는 해당 설정이 우선 적용됩니다.")
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="전체통화목표초기화", description="[관리자 전용] 일괄 조정된 길드 전체 목표 시간을 역할별 기본값으로 되돌립니다.")
@app_commands.default_permissions(manage_guild=True)
async def reset_global_weekly_goal(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    await log_voice_global_goal_action(interaction.guild, "reset", {})
    await interaction.followup.send("✅ 이번 주 전체 목표 조정을 해제했습니다. 역할별 기본값이 다시 적용됩니다.", ephemeral=True)


@bot.tree.command(name="통화목표현황", description="[관리자 전용] 현재 이번 주에 적용 중인 전체 목표 시간 및 개별 감면 현황을 확인합니다.")
@app_commands.default_permissions(manage_guild=True)
async def view_weekly_goal_status(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    guild_id = interaction.guild.id
    now = datetime.now(KST)
    current_monday = get_current_week_monday(now)

    global_info = VOICE_GLOBAL_GOALS.get(guild_id)
    if global_info and global_info.get("week_start") == current_monday:
        global_text = f"**{format_hours_short(global_info['target_sec'])}** ({global_info['reason']})"
    else:
        global_text = "**역할별 기본값** (/설정 → 운영 기준)"

    guild_goals = VOICE_CUSTOM_GOALS.get(guild_id, {})
    custom_lines = []
    for uid, info in guild_goals.items():
        if info.get("week_start") == current_monday:
            custom_lines.append(f"• <@{uid}> : **{format_hours_short(info['target_sec'])}** ({info['reason']})")

    embed = discord.Embed(
        title=f"🎯 [이번 주 통화 목표 기준 현황] ({current_monday} 주간)",
        color=MOMO_THEME_COLOR
    )
    embed.add_field(name="🌐 길드 전체 공통 기준", value=global_text, inline=False)
    embed.add_field(
        name=f"👤 이번 주 1회성 개별 감면자 ({len(custom_lines)}명)",
        value="\n".join(custom_lines) if custom_lines else "없음",
        inline=False
    )
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="통화목표설정", description="[관리자 전용] 특정 유저 1명의 이번 주 목표 통화 시간(역할별 기본값)을 개별 조정합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="목표 시간을 조정할 멤버", 목표시간="이번 주 목표 시간(숫자만 입력, 예: 6 또는 5.5)", 사유="조정 사유 (예: 목요일 신규 가입)")
async def set_custom_weekly_goal(interaction: discord.Interaction, 유저: discord.Member, 목표시간: float, 사유: str = "주중 가입 감면"):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    if 목표시간 < 0 or 목표시간 > 11:
        await interaction.followup.send("❌ 목표 시간은 `0` 이상 `11` 이하의 숫자로 입력해 주세요.", ephemeral=True)
        return

    now = datetime.now(KST)
    week_monday = get_current_week_monday(now)
    target_sec = int(목표시간 * 3600)

    payload = {
        "week_start": week_monday,
        "target_sec": target_sec,
        "reason": 사유.strip()
    }
    await log_voice_goal_action(interaction.guild, 유저.id, "set", payload)

    embed = discord.Embed(
        title="🎯 [주간 통화 목표 시간 개별 설정 완료]",
        description=f"{유저.mention} 님의 이번 주(`{week_monday}` 주간) 목표 통화 시간이 조정되었습니다.",
        color=MOMO_THEME_COLOR
    )
    embed.add_field(name="조정된 목표 시간", value=f"**{format_hours_short(target_sec)}**", inline=True)
    embed.add_field(name="조정 사유", value=사유.strip(), inline=True)
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="통화목표자동감면", description="[관리자 전용] 길드원의 서버 가입일을 기준으로 이번 주 남은 일수에 맞춰 목표 시간을 자동 계산합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="목표 시간을 자동 일할 계산할 신규 멤버")
async def auto_calculate_weekly_goal(interaction: discord.Interaction, 유저: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    now = datetime.now(KST)
    week_monday = get_current_week_monday(now)

    first_join_date = remember_voice_first_join(유저)
    if first_join_date is None:
        first_join_date = now.date()
    week_start_date = datetime.strptime(week_monday, "%Y-%m-%d").date()
    week_end_date = week_start_date + timedelta(days=6)

    if week_start_date <= first_join_date <= week_end_date:
        ref_weekday = first_join_date.weekday()
        remaining_days = (week_end_date - first_join_date).days + 1
        day_name = WEEKDAYS_KO[ref_weekday]
    else:
        remaining_days = 7
        day_name = "이번 주 이전"

    base_sec = momo_base_goal(interaction.guild.id, 유저.id, "weekly")
    target_sec = min(base_sec, round((base_sec / 60) * remaining_days / 7) * 60)
    reason_str = f"{day_name}요일 최초 합류 ({remaining_days}일 비례)" if remaining_days < 7 else "이번 주 이전 최초 합류 (정상 주간 목표)"

    payload = {
        "week_start": week_monday,
        "target_sec": target_sec,
        "reason": reason_str
    }
    await log_voice_goal_action(interaction.guild, 유저.id, "set", payload)

    embed = discord.Embed(
        title="🧮 [주간 목표 시간 자동 비례 계산 완료]",
        description=f"{유저.mention} 님의 **{day_name}요일** 합류 기준(일요일까지 {remaining_days}일) 목표 시간이 설정되었습니다.",
        color=MOMO_THEME_COLOR
    )
    embed.add_field(name="자동 산출 목표", value=f"**{format_hours_short(target_sec)}** / {format_hours_short(base_sec)}", inline=True)
    embed.add_field(name="적용 내역", value=reason_str, inline=True)
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="통화목표초기화", description="[관리자 전용] 개별 조정된 유저 1명의 1회성 목표 시간을 해제합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="개별 목표 조정을 해제할 멤버")
async def reset_custom_weekly_goal(interaction: discord.Interaction, 유저: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    await log_voice_goal_action(interaction.guild, 유저.id, "reset", {})
    await interaction.followup.send(f"✅ {유저.mention} 님의 1회성 개별 목표 시간 조정이 해제되었습니다.", ephemeral=True)


@bot.tree.command(name="통화시간", description="오늘, 이번 주 요일별 참여 시간, 지난 주 기록 등을 확인합니다.")
@app_commands.describe(유저="조회할 멤버 (비워두면 본인)")
async def check_voice_time(interaction: discord.Interaction, 유저: Optional[discord.Member] = None):
    await interaction.response.defer(ephemeral=True)
    target = 유저 if 유저 else interaction.user

    if not is_target_member(target):
        await interaction.followup.send("⚠️ 해당 멤버는 통화 시간 집계 대상(길드원/수습생)이 아닙니다.", ephemeral=True)
        return

    guild_id = interaction.guild.id
    now = datetime.now(KST)
    today_str = now.strftime("%Y-%m-%d")

    if guild_id not in VOICE_DAILY_CACHE:
        _, v_records = await fetch_database_from_channel(interaction.guild)
        VOICE_DAILY_CACHE[guild_id] = v_records

    guild_data = VOICE_DAILY_CACHE.get(guild_id, {})
    u_str = str(target.id)

    today_sec = guild_data.get(today_str, {}).get(u_str, 0)
    current_status = "❌ 현재 미접속"

    cur_live_diff = 0
    session_key = (interaction.guild.id, target.id)
    if session_key in VOICE_ACTIVE_SESSIONS:
        sess = VOICE_ACTIVE_SESSIONS[session_key]
        if sess["active"] and sess["start_time"]:
            cur_live_diff = int((now - sess["start_time"]).total_seconds())
            today_sec += cur_live_diff
            current_status = f"🟢 참여 중 (+{format_seconds(cur_live_diff)})"
        else:
            if target.voice and target.voice.channel:
                if is_afk_channel(target.voice.channel):
                    current_status = "⏸️ 잠수방 접속 중 (측정 일시정지)"
                elif is_jtc_waiting_room(target.voice.channel):
                    current_status = "⏸️ 통화방 대기실 접속 중 (측정 일시정지)"
                else:
                    humans = [m for m in target.voice.channel.members if not m.bot]
                    if len(humans) < 2:
                        current_status = "⏸️ 혼자 접속 중 (2명 이상 모여야 측정)"
                    else:
                        current_status = "⏸️ 헤드셋 끔 (잠수 중 / 측정 일시정지)"
            else:
                current_status = "⏸️ 측정 대기 중"

    exempt_info = is_voice_exempt(guild_id, target.id)
    goal_sec, goal_reason = get_user_weekly_goal(guild_id, target.id, now)
    goal_label = format_hours_short(goal_sec)

    current_weekday = now.weekday()
    monday_date = now - timedelta(days=current_weekday)

    daily_breakdown = []
    this_week_sec = 0

    for i in range(7):
        target_day = monday_date + timedelta(days=i)
        d_str = target_day.strftime("%Y-%m-%d")
        day_spent = guild_data.get(d_str, {}).get(u_str, 0)

        if i == current_weekday:
            day_spent += cur_live_diff

        this_week_sec += day_spent
        day_label = f"**{WEEKDAYS_KO[i]}요일**" + (" *(오늘)*" if i == current_weekday else "")
        daily_breakdown.append(f"• {day_label} : `{format_seconds(day_spent)}`")

    last_week_monday = now - timedelta(days=current_weekday + 7)
    last_week_days = [(last_week_monday + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
    last_week_sec = sum(guild_data.get(d_str, {}).get(u_str, 0) for d_str in last_week_days)

    past_7_days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
    recent_7_sec = sum(guild_data.get(d_str, {}).get(u_str, 0) for d_str in past_7_days) + cur_live_diff

    goal_note = f" (기준: **{goal_label}** - {goal_reason})" if goal_reason else f" (기준: {goal_label})"

    embed = discord.Embed(title=f"🎙️ {target.display_name} 님의 통화방 시간표", color=MOMO_THEME_COLOR)
    embed.add_field(name="📅 오늘 참여 시간", value=f"**{format_seconds(today_sec)}** / {format_hours_short(momo_base_goal(guild_id, target.id, 'daily'))}", inline=True)
    embed.add_field(name="🗓️ 이번 주 총합 (월~오늘)", value=f"**{format_seconds(this_week_sec)}**{goal_note}", inline=True)
    embed.add_field(name="📜 지난주 기록 (월~일)", value=f"**{format_seconds(last_week_sec)}**", inline=True)

    if exempt_info:
        exempt_period = parse_exempt_period(exempt_info)
        if exempt_period:
            ex_start, ex_until = exempt_period
            ex_start_text = str(exempt_info.get("start") or "").strip() or ex_start.strftime("%Y-%m-%d")
            ex_text = f"`{ex_start_text} ~ {ex_until.strftime('%Y-%m-%d')}` 면제 ({exempt_info.get('reason', '')})"
        else:
            ex_text = f"{exempt_info.get('reason', '')}"
        embed.add_field(name="🏖️ 출결 예외 상태", value=ex_text, inline=False)

    embed.add_field(name="📊 이번 주 요일별 상세 기록", value="\n".join(daily_breakdown), inline=False)
    embed.add_field(name="📈 최근 7일 이동 합계", value=f"**{format_seconds(recent_7_sec)}**", inline=True)
    embed.add_field(name="📌 실시간 상태", value=current_status, inline=True)
    embed.set_footer(text="잠수방, 혼자 있는 경우, 헤드셋 끔 상태에서는 시간이 측정되지 않습니다. (방송방은 혼자 있거나 헤드셋을 꺼도 측정)")
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="통화미달목록", description="[관리자 전용] 오늘 일일 목표 미달자 또는 이번 주 목표 미달자를 확인합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(구분="확인할 기준 (일일 or 주간)")
@app_commands.choices(구분=[
    app_commands.Choice(name="📅 오늘 일일 목표 미달자", value="일일"),
    app_commands.Choice(name="📊 이번 주 목표시간 미달자", value="주간")
])
async def list_voice_failed(interaction: discord.Interaction, 구분: app_commands.Choice[str]):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    guild = interaction.guild
    now = datetime.now(KST)
    today_str = now.strftime("%Y-%m-%d")

    if guild.id not in VOICE_DAILY_CACHE:
        _, v_records = await fetch_database_from_channel(guild)
        VOICE_DAILY_CACHE[guild.id] = v_records

    guild_data = VOICE_DAILY_CACHE.get(guild.id, {})
    failed_lines = []
    target_members = [m for m in guild.members if not m.bot and is_target_member(m)]

    if 구분.value == "일일":
        today_records = guild_data.get(today_str, {})
        for member in target_members:
            if is_voice_exempt(guild.id, member.id):
                continue
            spent = today_records.get(str(member.id), 0)
            session = VOICE_ACTIVE_SESSIONS.get((guild.id, member.id))
            if session and session["active"]:
                spent += int((now - session["start_time"]).total_seconds())
            goal_sec = momo_base_goal(guild.id, member.id, "daily")
            if spent < goal_sec:
                failed_lines.append(f"• {member.mention} ({member.display_name}) : `{format_seconds(spent)}` / {format_hours_short(goal_sec)}")
        title = f"📋 오늘 일일 목표 미달자 ({len(failed_lines)}명)"
    else:
        current_weekday = now.weekday()
        this_week_days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(current_weekday + 1)]
        for member in target_members:
            # 7일 전체 휴가자만 제외하고, 1~6일 휴가는 차감된 목표로 검사한다.
            if get_vacation_exempt_days(guild.id, member.id, now) >= 7:
                continue
            goal_sec, goal_reason = get_user_weekly_goal(guild.id, member.id, now)
            spent = sum(guild_data.get(d_str, {}).get(str(member.id), 0) for d_str in this_week_days)
            session = VOICE_ACTIVE_SESSIONS.get((guild.id, member.id))
            if session and session["active"]:
                spent += int((now - session["start_time"]).total_seconds())
            if spent < goal_sec:
                goal_label = format_hours_short(goal_sec)
                reason_tag = f" *[{goal_reason}]*" if goal_reason else ""
                failed_lines.append(f"• {member.mention} ({member.display_name}) : `{format_seconds(spent)}` / {goal_label}{reason_tag}")
        title = f"📊 이번 주 목표 통화시간 미달자 ({len(failed_lines)}명)"

    if not failed_lines:
        await interaction.followup.send("🎉 전원 기준 달성 완료! (휴가자 제외) 미달자가 없습니다.", ephemeral=True)
        return

    embed = discord.Embed(title=title, color=MOMO_THEME_COLOR)
    add_chunked_fields(embed, "미달자 목록", failed_lines)
    await interaction.followup.send(embed=embed, ephemeral=True)
