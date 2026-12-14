"""쨈미나이 내전·파티 모집 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from features.database import (  # noqa: F401
        fetch_database_from_channel,
    )

__all__ = [
    'PARTY_TYPE_MAX_LENGTH',
    'PARTY_KINDS',
    'normalize_scrim_name',
    'write_db_log',
    'scrim_games_for',
    'add_scrim_game',
    'remove_scrim_game',
    'scrim_role_name',
    'build_scrim_panel_embed',
    'ScrimRoleButton',
    'build_scrim_panel_view',
    'toggle_scrim_role',
    'refresh_scrim_panels',
    'deploy_scrim_panel',
    'new_recruit_record',
    '_find_person',
    '_expand_people',
    '_compact_people',
    'recruit_log_payload',
    'recruit_join',
    'recruit_standby',
    'recruit_leave',
    'recruit_toggle_close',
    'RECRUIT_MESSAGES',
    '_recruit_people_text',
    'build_recruit_embed',
    'RecruitJoinButton',
    'RecruitStandbyButton',
    'RecruitLeaveButton',
    'RecruitCloseButton',
    'build_recruit_view',
    'handle_recruit_action',
    'scrim_game_autocomplete',
    'scrim_game_add',
    'scrim_game_remove',
    'recruit_scrim',
    'recruit_party',
]


# =====================================================================
# 기능 코드: 내전·파티 모집 버튼·모달·헬퍼
# =====================================================================

# =====================================================================
# ⚔️ 내전(스크림) 게임 역할 패널 & 모집 · 🎉 파티 모집
#    - 게임 목록(SCRIM_GAMES)·패널 위치(SCRIM_PANELS)·모집 상태(RECRUIT_LOG)는
#      모두 서버별 SQLite 이벤트로 저장하고, fetch_database_from_channel 이 기동 때 복원한다.
#    - 패널·모집 버튼은 discord.ui.DynamicItem 이라 custom_id 안에 게임 이름/메시지 id 를 담는다.
#      그래서 게임 목록이 바뀌어도, 봇이 재시작해도 on_ready 의 add_dynamic_items 로 계속 동작한다.
# =====================================================================

# 파티 종류는 모집하는 사람이 직접 입력한다. 모집 글 제목에 들어가므로 길이만 제한한다.
PARTY_TYPE_MAX_LENGTH = 30

# 모집 기록의 kind — 예전(마인크래프트 시절) 기록도 같은 파티 모집으로 읽는다.
PARTY_KINDS = {"party", "minecraft", "mc"}


def normalize_scrim_name(name) -> str:
    """게임 이름 비교용 정리 — 앞뒤 공백과 연속 공백만 정돈한다."""
    return re.sub(r"\s+", " ", str(name or "")).strip()


async def write_db_log(guild: Optional[discord.Guild], title: str, prefix: str, payload: dict, color=None):
    """Store a typed event in this guild's SQLite partition."""
    if guild is None:
        raise RuntimeError("서버 정보를 확인할 수 없습니다.")
    storage.append_event(guild.id, prefix, payload)

def scrim_games_for(guild_id: int) -> List[dict]:
    """길드의 내전 게임 목록 사본. DB 기록이 없으면 기본 목록을 쓴다."""
    if guild_id not in SCRIM_GAMES:
        SCRIM_GAMES[guild_id] = [dict(game) for game in SCRIM_DEFAULT_GAMES]
    return [dict(game) for game in SCRIM_GAMES[guild_id]]


def add_scrim_game(games: List[dict], name, emoji=None):
    """게임을 추가한 새 목록과 오류 메시지를 돌려준다. (오류가 있으면 원래 목록 그대로)"""
    current = [dict(game) for game in (games or [])]
    clean_name = normalize_scrim_name(name)
    if not clean_name:
        return current, "게임 이름을 입력해 주세요."
    if len(clean_name) > 50:
        return current, "게임 이름은 50자 이내로 입력해 주세요."
    if len(current) >= SCRIM_MAX_GAMES:
        return current, f"게임은 최대 {SCRIM_MAX_GAMES}개까지 추가할 수 있습니다."
    if any(normalize_scrim_name(game.get("name")).casefold() == clean_name.casefold() for game in current):
        return current, f"이미 목록에 있는 게임입니다: **{clean_name}**"
    clean_emoji = str(emoji or "").strip() or "🎮"
    if len(clean_emoji) > 16:
        return current, "이모지는 16자 이내로 입력해 주세요."
    current.append({"name": clean_name, "emoji": clean_emoji})
    return current, None


def remove_scrim_game(games: List[dict], name):
    """게임을 뺀 새 목록과 오류 메시지를 돌려준다. (역할은 지우지 않는다)"""
    current = [dict(game) for game in (games or [])]
    clean_name = normalize_scrim_name(name)
    if not clean_name:
        return current, "게임 이름을 입력해 주세요."
    for idx, game in enumerate(current):
        if normalize_scrim_name(game.get("name")).casefold() == clean_name.casefold():
            current.pop(idx)
            return current, None
    return current, f"목록에 없는 게임입니다: **{clean_name}**"


def scrim_role_name(games: List[dict], name) -> Optional[str]:
    """사용자가 적은 게임 이름을 목록의 정식 이름으로 맞춰 준다(없으면 None)."""
    clean_name = normalize_scrim_name(name).casefold()
    for game in games or []:
        if normalize_scrim_name(game.get("name")).casefold() == clean_name:
            return game["name"]
    return None


def build_scrim_panel_embed(games: List[dict]) -> discord.Embed:
    lines = [f"{game.get('emoji') or '🎮'} **{game['name']}**" for game in games or []]
    embed = discord.Embed(
        title="⚔️ 내전 게임 역할 패널",
        description=(
            "아래 버튼을 누르면 **그 게임 역할**이 내 계정에 붙거나 떨어집니다.\n"
            "역할을 받아 두면 내전 모집 글이 올라올 때 멘션으로 알림을 받습니다.\n\n"
            "• 한 번 누르면 **역할 부여**, 다시 누르면 **역할 해제**\n"
            "• 원하는 게임은 여러 개 선택해도 됩니다."
        ),
        color=MOMO_THEME_COLOR,
    )
    # 게임이 25개까지 늘 수 있으므로 한 field(1024자) 에 몰지 않고 900자씩 나눠 넣는다.
    if lines:
        add_chunked_fields(embed, f"🎮 게임 목록 ({len(games or [])}개)", lines)
    else:
        embed.add_field(name="🎮 게임 목록 (0개)", value="아직 등록된 게임이 없습니다.", inline=False)
    embed.set_footer(text="관리자는 /내전게임추가 · /내전게임삭제 로 목록을 바꿀 수 있습니다.")
    return embed


class ScrimRoleButton(discord.ui.DynamicItem[discord.ui.Button], template=r"scrim_role_btn:(?P<game>.{1,80})"):
    """패널의 게임 버튼 — 누를 때마다 그 게임 역할을 주거나 뺀다."""

    def __init__(self, game_name: str, emoji: str = "🎮", disabled: bool = False):
        self.game_name = normalize_scrim_name(game_name)
        super().__init__(
            discord.ui.Button(
                label=f"{emoji or '🎮'} {self.game_name}"[:80],
                style=discord.ButtonStyle.secondary,
                custom_id=f"scrim_role_btn:{self.game_name}",
                disabled=disabled,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item, match: re.Match):
        return cls(match.group("game"))

    async def callback(self, interaction: discord.Interaction):
        await toggle_scrim_role(interaction, self.game_name)


def build_scrim_panel_view(games: List[dict]) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for game in (games or [])[:SCRIM_MAX_GAMES]:
        view.add_item(ScrimRoleButton(game["name"], game.get("emoji") or "🎮"))
    return view


async def toggle_scrim_role(interaction: discord.Interaction, game_name: str):
    """게임 역할 토글 — 역할이 없으면 만들고, 있으면 주거나 뺀다."""
    guild = interaction.guild
    member = interaction.user
    if guild is None:
        await interaction.response.send_message("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return

    game = normalize_scrim_name(game_name)
    if not game:
        await interaction.response.send_message("❌ 게임 이름을 찾지 못했습니다.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    role = discord.utils.get(guild.roles, name=game)
    if role is None:
        try:
            role = await guild.create_role(name=game, permissions=discord.Permissions.none(), mentionable=True, reason="내전 역할 자동 생성")
        except discord.Forbidden:
            await interaction.followup.send("❌ 역할을 만들 권한이 없습니다. 관리자에게 **역할 관리** 권한을 요청해 주세요.", ephemeral=True)
            return
        except Exception:
            await send_error_log(guild, "내전 역할 생성 오류", traceback.format_exc())
            await interaction.followup.send("❌ 역할을 만들지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
            return

    if not is_self_service_role_allowed(guild, role):
        await interaction.followup.send("❌ 운영용 또는 권한이 있는 역할은 직접 선택할 수 없습니다.", ephemeral=True)
        return
    try:
        if role in member.roles:
            await member.remove_roles(role, reason="내전 역할 해제")
            await interaction.followup.send(f"➖ 역할 해제됨: **{game}**", ephemeral=True)
        else:
            await member.add_roles(role, reason="내전 역할 부여")
            await interaction.followup.send(f"➕ 역할 부여됨: {role.mention}", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send(
            "❌ 역할을 바꿀 권한이 없습니다. (봇 역할이 바뀔 역할보다 위에 있어야 합니다)",
            ephemeral=True,
        )


async def refresh_scrim_panels(guild: discord.Guild, games: List[dict]) -> int:
    """깔려 있는 내전 패널 메시지를 새 게임 목록으로 다시 그린다. 실제로 고친 개수를 돌려준다."""
    panels = [dict(panel) for panel in (SCRIM_PANELS.get(guild.id) or [])]
    alive: List[dict] = []
    updated = 0
    for panel in panels:
        channel = guild.get_channel(int(panel["channel_id"]))
        if channel is None:
            try:
                channel = await bot.fetch_channel(int(panel["channel_id"]))
            except Exception:
                channel = None
        if channel is None:
            continue  # 채널이 사라졌으면 패널 목록에서도 뺀다.
        try:
            message = await channel.fetch_message(int(panel["message_id"]))
            await message.edit(embed=build_scrim_panel_embed(games), view=build_scrim_panel_view(games))
            alive.append(panel)
            updated += 1
        except discord.NotFound:
            continue  # 메시지가 지워졌으면 패널 목록에서도 뺀다.
        except discord.Forbidden:
            alive.append(panel)
        except Exception:
            alive.append(panel)

    if len(alive) != len(panels):
        SCRIM_PANELS[guild.id] = alive
        try:
            await write_db_log(guild, "🖼️ [내전 패널 DB] 정리", "SCRIM_PANELS", {"panels": alive}, color=discord.Color.dark_grey())
        except Exception:
            pass
    return updated


async def deploy_scrim_panel(guild: discord.Guild, channel: discord.TextChannel) -> str:
    """채널에 내전 게임 역할 패널을 보내고 위치를 DB에 남긴다. 결과 안내 문구를 돌려준다.
    (/설정 → 운영 · 기능 → 내전 패널에서 사용)"""
    games = scrim_games_for(guild.id)
    try:
        message = await channel.send(embed=build_scrim_panel_embed(games), view=build_scrim_panel_view(games))
    except discord.Forbidden:
        return f"⚠️ {channel.mention} 채널에 메시지를 보낼 권한이 없습니다."

    ref = {"channel_id": int(channel.id), "message_id": int(message.id)}
    panels = [
        dict(panel) for panel in (SCRIM_PANELS.get(guild.id) or [])
        if int(panel.get("message_id", 0)) != ref["message_id"]
    ] + [ref]
    notice = f"✅ {channel.mention} 채널에 내전 게임 역할 패널을 설치했습니다. (게임 {len(games)}개)"
    try:
        await write_db_log(
            guild, "🖼️ [내전 패널 DB] DEPLOY",
            "SCRIM_PANELS", {"panels": panels}, color=discord.Color.blurple(),
        )
    except Exception:
        await send_error_log(guild, "내전 패널 DB 기록 실패", traceback.format_exc())
        notice += "\n⚠️ DB에 위치를 기록하지 못해, 재시작 뒤에는 이 패널이 자동 갱신되지 않습니다."
    SCRIM_PANELS[guild.id] = panels
    return notice


# ---------------------------------------------------------------- 모집 상태(내전·파티 모집)
def new_recruit_record(kind: str, guild_id: int, channel_id: int, host_id: int, host_name: str = "", *,
                       game: str = "", type_name: str = "", time_text: str = "", max_slots: int = 10,
                       memo: str = "", goal: str = "") -> dict:
    return {
        "kind": "party" if kind in PARTY_KINDS else "scrim",
        "guild_id": int(guild_id),
        "channel_id": int(channel_id or 0),
        "message_id": 0,
        "host_id": int(host_id),
        "host_name": str(host_name or ""),
        "game": str(game or ""),
        "type": str(type_name or ""),
        "time": str(time_text or ""),
        "max": max(1, int(max_slots or 1)),
        "memo": str(memo or ""),
        "goal": str(goal or ""),
        "participants": [],
        "standby": [],
        "closed": False,
        "created_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
    }


def _find_person(people: List[dict], user_id) -> int:
    for idx, person in enumerate(people or []):
        try:
            if int(person.get("id")) == int(user_id):
                return idx
        except (TypeError, ValueError):
            continue
    return -1


def _expand_people(people) -> List[dict]:
    """DB 로그에서 되살린 참가자/대기 목록을 {"id", "name"} 형태로 맞춘다.

    새 로그는 [[id, name], ...] 로 짧게 쓰고, 예전(딕트) 형태도 그대로 읽는다.
    """
    out: List[dict] = []
    for person in people or []:
        if isinstance(person, dict):
            try:
                uid = int(person.get("id"))
            except (TypeError, ValueError):
                continue
            out.append({"id": uid, "name": str(person.get("name") or "")})
        elif isinstance(person, (list, tuple)) and person:
            try:
                uid = int(person[0])
            except (TypeError, ValueError):
                continue
            name = str(person[1]) if len(person) > 1 and person[1] else ""
            out.append({"id": uid, "name": name})
    return out


def _compact_people(people, with_names: bool = True) -> List[list]:
    out: List[list] = []
    for person in people or []:
        try:
            uid = int(person.get("id"))
        except (TypeError, ValueError, AttributeError):
            continue
        if with_names:
            out.append([uid, str(person.get("name") or "")[:20]])
        else:
            out.append([uid])
    return out


def recruit_log_payload(record: dict) -> dict:
    """DB footer 에 넣을 모집 기록 — footer 2048자 한도에 맞춰 참가자 목록을 짧게 쓴다."""
    base = {key: value for key, value in record.items() if key not in ("participants", "standby")}
    candidate = None
    for with_names in (True, False):
        body = dict(base)
        body["participants"] = _compact_people(record.get("participants"), with_names)
        body["standby"] = _compact_people(record.get("standby"), with_names)
        candidate = {"message_id": int(record.get("message_id") or 0), "record": body}
        if len(json.dumps(candidate, ensure_ascii=False)) <= 1900:
            return candidate
    return candidate or {"message_id": int(record.get("message_id") or 0), "record": base}


def recruit_join(record: dict, user_id, user_name: str = ""):
    """참가 신청 → (상태, 대기에서 승격된 사람 id 또는 None)."""
    uid = int(user_id)
    name = str(user_name or uid)
    if record.get("closed"):
        return "closed", None
    participants = record.setdefault("participants", [])
    standby = record.setdefault("standby", [])
    limit = max(1, int(record.get("max") or 1))

    if _find_person(participants, uid) >= 0:
        return "already_joined", None

    standby_idx = _find_person(standby, uid)
    if standby_idx >= 0:
        if len(participants) >= limit:
            return "still_waiting", None  # 대기 순서는 그대로 둔다.
        standby.pop(standby_idx)
        participants.append({"id": uid, "name": name})
        return "joined_from_wait", None

    if len(participants) >= limit:
        standby.append({"id": uid, "name": name})
        return "waitlisted", None
    participants.append({"id": uid, "name": name})
    return "joined", None


def recruit_standby(record: dict, user_id, user_name: str = ""):
    """대기 신청 → (상태, None)."""
    uid = int(user_id)
    name = str(user_name or uid)
    if record.get("closed"):
        return "closed", None
    participants = record.setdefault("participants", [])
    standby = record.setdefault("standby", [])
    if _find_person(participants, uid) >= 0:
        return "already_joined", None
    if _find_person(standby, uid) >= 0:
        return "already_waiting", None
    standby.append({"id": uid, "name": name})
    return "standby_added", None


def recruit_leave(record: dict, user_id):
    """참가·대기에서 나가기 → (상태, 대기 1번이 참가로 올라간 사람 id 또는 None)."""
    uid = int(user_id)
    participants = record.setdefault("participants", [])
    standby = record.setdefault("standby", [])

    p_idx = _find_person(participants, uid)
    if p_idx >= 0:
        participants.pop(p_idx)
        if standby:
            promoted = standby.pop(0)
            participants.append(promoted)
            try:
                promoted_id = int(promoted.get("id"))
            except (TypeError, ValueError):
                promoted_id = None
            return "left_promoted", promoted_id
        return "left", None

    s_idx = _find_person(standby, uid)
    if s_idx >= 0:
        standby.pop(s_idx)
        return "left_standby", None
    return "not_in", None


def recruit_toggle_close(record: dict, user_id, is_admin: bool = False):
    """마감/재개 → (상태, None). 주최자와 관리자만 바꿀 수 있다."""
    if not is_admin and int(user_id) != int(record.get("host_id") or 0):
        return "close_forbidden", None
    record["closed"] = not bool(record.get("closed"))
    return ("closed_by_host" if record["closed"] else "reopened"), None


RECRUIT_MESSAGES = {
    "closed": "🔒 이미 마감된 모집입니다.",
    "already_joined": "✅ 이미 참가 중입니다.",
    "joined": "✅ 참가 명단에 올랐습니다!",
    "joined_from_wait": "✅ 대기에서 **참가**로 올라왔습니다!",
    "waitlisted": "⏳ 정원이 가득 차 **대기 명단**에 올랐습니다. 자리가 나면 자동으로 올라갑니다.",
    "still_waiting": "⏳ 아직 정원이 가득 차 대기 순서를 기다리는 중입니다.",
    "already_waiting": "⏳ 이미 대기 명단에 있습니다.",
    "standby_added": "⏳ 대기 명단에 올랐습니다.",
    "left": "↩️ 모집에서 나왔습니다.",
    "left_promoted": "↩️ 모집에서 나왔습니다. 대기 1번이 참가로 올라갔습니다.",
    "left_standby": "↩️ 대기 명단에서 나왔습니다.",
    "not_in": "ℹ️ 이 모집에 참가하지 않은 상태입니다.",
    "close_forbidden": "❌ 모집을 마감/재개할 수 있는 사람은 **주최자와 관리자**뿐입니다.",
    "closed_by_host": "🔒 모집을 마감했습니다.",
    "reopened": "🔓 모집을 다시 열었습니다.",
}


def _recruit_people_text(people: List[dict], empty_text: str) -> str:
    lines = []
    for idx, person in enumerate(people or [], 1):
        name = str(person.get("name") or "").strip()
        if not name:
            name = f"<@{person.get('id')}>"
        lines.append(f"{idx}. {name}")
    text = "\n".join(lines) or empty_text
    return text[:1000]


def build_recruit_embed(record: dict) -> discord.Embed:
    kind = record.get("kind") or "scrim"
    limit = max(1, int(record.get("max") or 1))
    participants = record.get("participants") or []
    standby = record.get("standby") or []
    closed = bool(record.get("closed"))

    if kind in PARTY_KINDS:
        title = f"⚔️ 파티 모집 — {record.get('type') or '기타'}"
        color = MOMO_THEME_COLOR
    else:
        title = f"⚔️ 내전 모집 — {record.get('game') or '게임'}"
        color = MOMO_THEME_COLOR

    embed = discord.Embed(title=title, color=color)
    if kind in PARTY_KINDS:
        if record.get("goal"):
            embed.add_field(name="🎯 목표", value=str(record["goal"])[:1000], inline=False)
    else:
        if record.get("memo"):
            embed.add_field(name="📝 메모", value=str(record["memo"])[:1000], inline=False)

    embed.add_field(name="🕒 시간", value=(record.get("time") or "미정")[:1000], inline=True)
    embed.add_field(name="👥 인원", value=f"{len(participants)}/{limit}", inline=True)
    embed.add_field(name="📌 상태", value="🔒 마감" if closed else "🟢 모집 중", inline=True)
    host_id = record.get("host_id") or 0
    host_name = str(record.get("host_name") or "").strip()
    embed.add_field(
        name="👑 주최",
        value=(f"{host_name} (<@{host_id}>)" if host_name else f"<@{host_id}>") if host_id else "미정",
        inline=False,
    )
    embed.add_field(
        name=f"✅ 참가 ({len(participants)}/{limit})",
        value=_recruit_people_text(participants, "아직 없음"),
        inline=False,
    )
    embed.add_field(
        name=f"⏳ 대기 ({len(standby)})",
        value=_recruit_people_text(standby, "없음"),
        inline=False,
    )
    if closed:
        embed.set_footer(text="🔒 마감된 모집입니다. 주최자·관리자는 마감 버튼으로 다시 열 수 있습니다.")
    else:
        embed.set_footer(text="✅ 참가 · ⏳ 대기 · ↩️ 취소 버튼으로 언제든 바꿀 수 있습니다.")
    return embed


class RecruitJoinButton(discord.ui.DynamicItem[discord.ui.Button], template=r"recruit_join:(?P<message_id>\d+)"):
    def __init__(self, message_id: int, disabled: bool = False):
        self.message_id = int(message_id)
        super().__init__(discord.ui.Button(
            label="✅ 참가", style=discord.ButtonStyle.success,
            custom_id=f"recruit_join:{self.message_id}", disabled=disabled,
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item, match: re.Match):
        return cls(int(match.group("message_id")))

    async def callback(self, interaction: discord.Interaction):
        await handle_recruit_action(interaction, self.message_id, "join")


class RecruitStandbyButton(discord.ui.DynamicItem[discord.ui.Button], template=r"recruit_standby:(?P<message_id>\d+)"):
    def __init__(self, message_id: int, disabled: bool = False):
        self.message_id = int(message_id)
        super().__init__(discord.ui.Button(
            label="⏳ 대기", style=discord.ButtonStyle.primary,
            custom_id=f"recruit_standby:{self.message_id}", disabled=disabled,
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item, match: re.Match):
        return cls(int(match.group("message_id")))

    async def callback(self, interaction: discord.Interaction):
        await handle_recruit_action(interaction, self.message_id, "standby")


class RecruitLeaveButton(discord.ui.DynamicItem[discord.ui.Button], template=r"recruit_leave:(?P<message_id>\d+)"):
    def __init__(self, message_id: int, label: str = "↩️ 취소"):
        self.message_id = int(message_id)
        super().__init__(discord.ui.Button(
            label=label[:80], style=discord.ButtonStyle.secondary,
            custom_id=f"recruit_leave:{self.message_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item, match: re.Match):
        return cls(int(match.group("message_id")))

    async def callback(self, interaction: discord.Interaction):
        await handle_recruit_action(interaction, self.message_id, "leave")


class RecruitCloseButton(discord.ui.DynamicItem[discord.ui.Button], template=r"recruit_close:(?P<message_id>\d+)"):
    def __init__(self, message_id: int, closed: bool = False):
        self.message_id = int(message_id)
        super().__init__(discord.ui.Button(
            label="🔓 열기" if closed else "🔒 마감",
            style=discord.ButtonStyle.danger if not closed else discord.ButtonStyle.secondary,
            custom_id=f"recruit_close:{self.message_id}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item, match: re.Match):
        return cls(int(match.group("message_id")))

    async def callback(self, interaction: discord.Interaction):
        await handle_recruit_action(interaction, self.message_id, "close")


def build_recruit_view(record: dict) -> discord.ui.View:
    mid = int(record.get("message_id") or 0)
    closed = bool(record.get("closed"))
    leave_label = "↩️ 나가기" if (record.get("kind") in PARTY_KINDS) else "↩️ 취소"
    view = discord.ui.View(timeout=None)
    view.add_item(RecruitJoinButton(mid, disabled=closed))
    view.add_item(RecruitStandbyButton(mid, disabled=closed))
    view.add_item(RecruitLeaveButton(mid, label=leave_label))
    view.add_item(RecruitCloseButton(mid, closed=closed))
    return view


async def handle_recruit_action(interaction: discord.Interaction, message_id: int, action: str):
    """모집 버튼 처리 — 상태를 바꾸고 embed/버튼을 다시 그린다. DB 기록 실패 시 되돌린다."""
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return

    mid = int(message_id or 0)
    record = RECRUITS.get(mid)
    if record is None:
        # 기동 직후(fetch 전)에 눌렸거나, 메모리에 없을 때 한 번 DB 에서 되살려 본다.
        try:
            await fetch_database_from_channel(guild)
        except Exception:
            pass
        record = RECRUITS.get(mid)
    if record is None:
        await interaction.response.send_message(
            "⚠️ 모집 정보를 찾을 수 없습니다. (오래된 모집 글이라 기록이 정리되었습니다)",
            ephemeral=True,
        )
        return

    user = interaction.user
    uid = int(user.id)
    user_name = str(getattr(user, "display_name", None) or getattr(user, "name", "") or uid)
    before = json.loads(json.dumps(record, ensure_ascii=False))

    if action == "join":
        status, _ = recruit_join(record, uid, user_name)
    elif action == "standby":
        status, _ = recruit_standby(record, uid, user_name)
    elif action == "leave":
        status, _ = recruit_leave(record, uid)
    else:
        status, _ = recruit_toggle_close(record, uid, is_admin_or_mod(interaction))

    text = RECRUIT_MESSAGES.get(status, "ℹ️ 처리했습니다.")
    if record == before:
        await interaction.response.send_message(text, ephemeral=True)
        return

    # DB 로그(+메시지 수정)는 3초 안에 끝나지 않을 수 있으므로 먼저 응답을 보류시킨다.
    try:
        await interaction.response.defer()
    except Exception:
        pass

    try:
        await write_db_log(
            guild,
            f"🎯 [모집 DB] {status.upper()}",
            "RECRUIT_LOG",
            recruit_log_payload(record),
            color=discord.Color.green(),
        )
    except Exception:
        RECRUITS[mid] = before
        await send_error_log(guild, "모집 상태 DB 기록 실패", traceback.format_exc())
        await interaction.followup.send(
            "❌ 모집 상태를 DB에 기록하지 못해 처리하지 않았습니다. 잠시 후 다시 시도해 주세요.",
            ephemeral=True,
        )
        return

    RECRUITS[mid] = record
    try:
        await interaction.edit_original_response(embed=build_recruit_embed(record), view=build_recruit_view(record))
    except discord.NotFound:
        return
    await interaction.followup.send(text, ephemeral=True)


async def scrim_game_autocomplete(interaction: discord.Interaction, current: str):
    games = scrim_games_for(interaction.guild_id or 0)
    needle = normalize_scrim_name(current).casefold()
    return [
        app_commands.Choice(name=f"{game.get('emoji') or '🎮'} {game['name']}"[:100], value=game["name"])
        for game in games
        if needle in normalize_scrim_name(game.get("name")).casefold()
    ][:25]


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="내전게임추가", description="내전 게임 목록에 게임을 추가하고, 깔려 있는 역할 패널도 새로 고칩니다.")
@app_commands.describe(이름="추가할 게임 이름 (예: 롤, 발로란트)", 이모지="버튼에 표시할 이모지 (기본 🎮)")
async def scrim_game_add(interaction: discord.Interaction, 이름: str, 이모지: Optional[str] = "🎮"):
    # 누구나 게임을 추가할 수 있다. (최대 SCRIM_MAX_GAMES개)
    if interaction.guild is None:
        await interaction.response.send_message("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return

    games, error = add_scrim_game(scrim_games_for(interaction.guild.id), 이름, 이모지)
    if error:
        await interaction.response.send_message(f"❌ {error}", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    try:
        await write_db_log(
            interaction.guild, f"⚔️ [내전 게임 DB] ADD {normalize_scrim_name(이름)}",
            "SCRIM_GAMES", {"games": games}, color=discord.Color.blurple(),
        )
    except Exception:
        await send_error_log(interaction.guild, "내전게임추가 DB 기록 실패", traceback.format_exc())
        await interaction.followup.send("❌ 게임 목록을 DB에 기록하지 못해 추가하지 않았습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return

    SCRIM_GAMES[interaction.guild.id] = games
    updated = await refresh_scrim_panels(interaction.guild, games)
    await interaction.followup.send(
        f"✅ **{normalize_scrim_name(이름)}** 게임을 추가했습니다. (현재 {len(games)}개)\n"
        f"🖼️ 패널 {updated}곳의 버튼을 새로 고쳤습니다.",
        ephemeral=True,
    )


@bot.tree.command(name="내전게임삭제", description="내전 게임 목록에서 게임을 빼고, 깔려 있는 역할 패널도 새로 고칩니다. (역할은 지우지 않습니다)")
@app_commands.describe(이름="삭제할 게임 이름")
@app_commands.autocomplete(이름=scrim_game_autocomplete)
async def scrim_game_remove(interaction: discord.Interaction, 이름: str):
    # 누구나 게임을 뺄 수 있다. 이미 받은 역할은 지우지 않는다.
    if interaction.guild is None:
        await interaction.response.send_message("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return

    games, error = remove_scrim_game(scrim_games_for(interaction.guild.id), 이름)
    if error:
        await interaction.response.send_message(f"❌ {error}", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    try:
        await write_db_log(
            interaction.guild, f"⚔️ [내전 게임 DB] REMOVE {normalize_scrim_name(이름)}",
            "SCRIM_GAMES", {"games": games}, color=discord.Color.dark_orange(),
        )
    except Exception:
        await send_error_log(interaction.guild, "내전게임삭제 DB 기록 실패", traceback.format_exc())
        await interaction.followup.send("❌ 게임 목록을 DB에 기록하지 못해 삭제하지 않았습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return

    SCRIM_GAMES[interaction.guild.id] = games
    updated = await refresh_scrim_panels(interaction.guild, games)
    await interaction.followup.send(
        f"🗑️ **{normalize_scrim_name(이름)}** 게임을 목록에서 뺐습니다. (현재 {len(games)}개)\n"
        f"🖼️ 패널 {updated}곳의 버튼을 새로 고쳤습니다. (이미 준 역할은 그대로 둡니다)",
        ephemeral=True,
    )




@bot.tree.command(name="내전모집", description="내전 참가자를 모집합니다. 게임 역할을 멘션하고 참가·대기 버튼을 답니다.")
@app_commands.describe(게임="모집할 게임 (내전 게임 목록에서 고르세요)", 시간="모임 시간 (예: 오늘 밤 9시)", 인원="최대 인원 (기본 10명, 1~25)", 메모="추가 안내 (예: 초보 환영, 디스코드 필수)")
@app_commands.autocomplete(게임=scrim_game_autocomplete)
async def recruit_scrim(interaction: discord.Interaction, 게임: str, 시간: Optional[str] = None,
                        인원: Optional[int] = 10, 메모: Optional[str] = None):
    if interaction.guild is None:
        await interaction.response.send_message("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return

    games = scrim_games_for(interaction.guild.id)
    game_name = scrim_role_name(games, 게임)
    if game_name is None:
        names = ", ".join(game["name"] for game in games) or "없음"
        await interaction.response.send_message(
            f"❌ **{normalize_scrim_name(게임) or '게임'}** 은(는) 내전 게임 목록에 없습니다.\n"
            f"현재 목록: {names}\n`/내전게임추가` 로 먼저 추가해 주세요.",
            ephemeral=True,
        )
        return

    slots = 10 if 인원 is None else int(인원)
    if slots < 1 or slots > 25:
        await interaction.response.send_message("❌ 인원은 1~25명 사이로 입력해 주세요.", ephemeral=True)
        return

    guild = interaction.guild
    await interaction.response.defer(ephemeral=True)
    record = new_recruit_record(
        "scrim", guild.id, interaction.channel_id, interaction.user.id,
        str(getattr(interaction.user, "display_name", "") or ""),
        game=game_name, time_text=시간 or "", max_slots=slots, memo=메모 or "",
    )
    # 모집한 사람은 처음부터 내전 참가자로 넣는다. (나가기 버튼으로 빠질 수 있음)
    recruit_join(record, interaction.user.id, str(getattr(interaction.user, "display_name", "") or ""))

    role = discord.utils.get(guild.roles, name=game_name)
    content = role.mention if role is not None else None
    try:
        message = await interaction.channel.send(
            content=content,
            embed=build_recruit_embed(record),
            allowed_mentions=discord.AllowedMentions(roles=True),
        )
    except discord.Forbidden:
        await interaction.followup.send("⚠️ 이 채널에 메시지를 보낼 권한이 없습니다.", ephemeral=True)
        return

    record["message_id"] = int(message.id)
    try:
        await message.edit(view=build_recruit_view(record))
    except Exception:
        await send_error_log(guild, "내전모집 버튼 부착 실패", traceback.format_exc())
    RECRUITS[record["message_id"]] = record

    logged = True
    try:
        await write_db_log(
            guild, f"⚔️ [모집 DB] CREATE {game_name}", "RECRUIT_LOG",
            recruit_log_payload(record), color=discord.Color.blurple(),
        )
    except Exception:
        logged = False
        await send_error_log(guild, "내전모집 DB 기록 실패", traceback.format_exc())

    note = "" if logged else "\n⚠️ DB 기록에 실패해 재시작하면 이 모집의 참가 명단이 사라집니다."
    mention_note = "" if role is not None else f"\nℹ️ **{game_name}** 역할이 아직 없어 멘션은 하지 않았습니다. (패널에서 역할을 받을 수 있습니다)"
    await interaction.followup.send(f"✅ 내전 모집 글을 올렸습니다.{mention_note}{note}", ephemeral=True)


@bot.tree.command(name="파티모집", description="파티 참가자를 모집합니다. 파티 종류는 직접 입력합니다. 역할은 만들지 않습니다.")
@app_commands.describe(종류=f"파티 종류를 직접 입력 (예: 퍼클, 던전, 레이드 · 최대 {PARTY_TYPE_MAX_LENGTH}자)", 목표="목표 (예: 3넴 퍼클, 하드 던전 클리어)", 인원="최대 인원 (기본 4명, 1~25)", 시간="모임 시간 (예: 지금 바로, 10시)")
async def recruit_party(interaction: discord.Interaction, 종류: str,
                            목표: Optional[str] = None, 인원: Optional[int] = 4, 시간: Optional[str] = None):
    if interaction.guild is None:
        await interaction.response.send_message("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return

    slots = 4 if 인원 is None else int(인원)
    if slots < 1 or slots > 25:
        await interaction.response.send_message("❌ 인원은 1~25명 사이로 입력해 주세요.", ephemeral=True)
        return

    party_type = " ".join(str(getattr(종류, "value", 종류) or "").split())
    if not party_type:
        await interaction.response.send_message("❌ 파티 종류를 입력해 주세요. (예: 퍼클, 던전)", ephemeral=True)
        return
    if len(party_type) > PARTY_TYPE_MAX_LENGTH:
        await interaction.response.send_message(f"❌ 파티 종류는 {PARTY_TYPE_MAX_LENGTH}자 이내로 입력해 주세요.", ephemeral=True)
        return

    guild = interaction.guild
    await interaction.response.defer(ephemeral=True)
    record = new_recruit_record(
        "party", guild.id, interaction.channel_id, interaction.user.id,
        str(getattr(interaction.user, "display_name", "") or ""),
        type_name=party_type, time_text=시간 or "", max_slots=slots, goal=목표 or "",
    )
    # 모집한 사람은 처음부터 파티 참가자로 넣는다. (나가기 버튼으로 빠질 수 있음)
    recruit_join(record, interaction.user.id, str(getattr(interaction.user, "display_name", "") or ""))
    try:
        message = await interaction.channel.send(
            embed=build_recruit_embed(record),
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.Forbidden:
        await interaction.followup.send("⚠️ 이 채널에 메시지를 보낼 권한이 없습니다.", ephemeral=True)
        return

    record["message_id"] = int(message.id)
    try:
        await message.edit(view=build_recruit_view(record))
    except Exception:
        await send_error_log(guild, "파티모집 버튼 부착 실패", traceback.format_exc())
    RECRUITS[record["message_id"]] = record

    logged = True
    try:
        await write_db_log(
            guild, f"🎉 [모집 DB] CREATE 파티 {party_type}", "RECRUIT_LOG",
            recruit_log_payload(record), color=discord.Color.blurple(),
        )
    except Exception:
        logged = False
        await send_error_log(guild, "파티모집 DB 기록 실패", traceback.format_exc())

    note = "" if logged else "\n⚠️ DB 기록에 실패해 재시작하면 이 파티의 참가 명단이 사라집니다."
    await interaction.followup.send(f"🎉 파티 모집 글을 올렸습니다.{note}", ephemeral=True)
