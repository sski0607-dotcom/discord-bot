import os
import re
import json
import random
import hmac
import threading
import asyncio
import traceback
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict
import aiohttp
from flask import Flask, jsonify, request
import discord
from discord.ext import commands, tasks
from discord import app_commands

# --- 0. 백그라운드 웹 서버 (Render 슬립 방지) ---
app = Flask('')

# ⚒️ 길드원용 웹사이트(/guild) — guild_web.py 가 없거나 설정이 없어도 봇 동작에는 영향이 없어야 한다.
try:
    import guild_web  # noqa: E402
except Exception:
    guild_web = None

@app.route('/')
def home():
    # 🚀 배포 확인용 — Render 가 넣어 주는 커밋 해시가 있으면 함께 보여 준다.
    commit = (os.getenv("RENDER_GIT_COMMIT") or "").strip()[:7]
    return f"Bot is alive! {commit}" if commit else "Bot is alive!"

def run():
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port)

def keep_alive():
    t = threading.Thread(target=run)
    t.start()
# -----------------------------------------------

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.voice_states = True

bot = commands.Bot(command_prefix="!", intents=intents)
GUILD_ID = int(os.getenv("GUILD_ID", "0"))
OPENWEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY", "").strip()

# 🚨 [중요] 경고 및 영구 DB 채널 ID
WARN_LOG_CHANNEL_ID = 1569705414839242884

# 🚪 서버 입·퇴장(탈퇴/추방) 실시간 로그 채널 ID
MEMBER_LOG_CHANNEL_ID = 1559201050643140669

# 📢 공지 확인 대상 채널 ID
ANNOUNCEMENT_CHANNEL_ID = 1559080610335817779

# 💤 시간 측정을 제외할 잠수방 음성 채널 ID
AFK_VOICE_CHANNEL_ID = 1569698118004514836

# ➕ 입장 시 통화방을 자동 생성할 트리거 음성 채널 ID
JTC_TRIGGER_CHANNEL_ID = 1572255938457378886
JTC_CREATED_CHANNELS: set[int] = set()
JTC_ROOM_OWNERS: Dict[int, int] = {}

# 한국 표준시(KST)
KST = timezone(timedelta(hours=9))

# 기본 주간 목표 시간 (11시간 = 39600초)
DEFAULT_WEEKLY_GOAL_SEC = 39600

# --- 통화방 시간 및 공지 확인 대상 역할 목록 ---
TARGET_ROLES = [
    "길드원",
    "수습생"
]

ALL_GUILD_ROLES = TARGET_ROLES + ["커뮤니티"]
WEEKDAY_MAP = {"월": 0, "화": 1, "수": 2, "목": 3, "금": 4, "토": 5, "일": 6}
WEEKDAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]
# 🍽️ 확장된 밥추천 메뉴 리스트
MEAL_MENU_LIST = {
    "한식": [
        "제육볶음", "김치찌개", "된장찌개", "순두부찌개", "불고기백반",
        "갈비탕", "닭갈비", "삼겹살", "오징어볶음", "고등어구이",
        "비빔밥", "돌솥비빔밥", "콩나물국밥", "보쌈", "족발",
        "떡갈비", "청국장", "부대찌개", "낙지볶음", "간장게장",
        "닭볶음탕", "찜닭", "김치볶음밥", "계란말이백반", "갈치조림"
    ],
    "중식": [
        "짜장면", "짬뽕", "탕수육", "볶음밥", "마라탕",
        "마라샹궈", "양꼬치", "깐풍기", "유린기", "고추잡채",
        "울면", "잡채밥", "마파두부덮밥", "꿔바로우", "멘보샤"
    ],
    "일식": [
        "돈까스", "치즈돈까스", "카레라이스", "규동", "가츠동",
        "사케동", "텐동", "라멘", "우동", "소바",
        "초밥", "타코야끼", "오코노미야끼", "야키소바", "에비동"
    ],
    "양식": [
        "알리오올리오", "토마토파스타", "크림파스타", "로제파스타", "피자",
        "함박스테이크", "스테이크", "리조또", "필라프", "수제버거",
        "치킨버거", "샌드위치", "타코", "퀘사디아", "오믈렛"
    ],
    "분식/야식": [
        "떡볶이", "로제떡볶이", "라볶이", "순대", "튀김",
        "김밥", "참치김밥", "치즈라면", "만두", "닭강정",
        "양념치킨", "후라이드치킨", "간장치킨", "뿌링클/시즈닝치킨", "곱창/막창"
    ],
    "국밥/찌개": [
        "돼지국밥", "소머리국밥", "순대국밥", "뼈해장국", "선지해장국",
        "황태해장국", "추어탕", "육개장", "갈비찜", "아귀찜"
    ],
    "면요리": [
        "잔치국수", "비빔국수", "칼국수", "들기름막국수", "물냉면",
        "비빔냉면", "쌀국수", "팟타이", "콩국수", "마제소바"
    ],
    "카페/간단식": [
        "토스트", "베이글 & 크림치즈", "크로플", "샐러드볼", "포케",
        "주먹밥", "시리얼/요거트볼", "핫도그", "에그마요 샌드위치", "컵밥"
    ]
}

WEATHER_CODE_MAP = {
    0: "맑음",
    1: "대체로 맑음",
    2: "구름 조금",
    3: "흐림",
    45: "안개",
    48: "착빙 안개",
    51: "약한 이슬비",
    53: "보통 이슬비",
    55: "강한 이슬비",
    56: "약한 어는 이슬비",
    57: "강한 어는 이슬비",
    61: "약한 비",
    63: "보통 비",
    65: "강한 비",
    66: "약한 어는 비",
    67: "강한 어는 비",
    71: "약한 눈",
    73: "보통 눈",
    75: "강한 눈",
    77: "싸락눈",
    80: "약한 소나기",
    81: "보통 소나기",
    82: "강한 소나기",
    85: "약한 눈보라/소낙눈",
    86: "강한 눈보라/소낙눈",
    95: "뇌우",
    96: "약한 우박을 동반한 뇌우",
    99: "강한 우박을 동반한 뇌우",
}

def is_target_member(member: discord.Member) -> bool:
    return any(role.name in TARGET_ROLES for role in member.roles)

def is_afk_channel(channel: Optional[discord.VoiceChannel]) -> bool:
    if not channel:
        return False
    if channel.id == AFK_VOICE_CHANNEL_ID:
        return True
    if channel.guild.afk_channel and channel.id == channel.guild.afk_channel.id:
        return True
    return False

def is_admin_or_mod(interaction: discord.Interaction) -> bool:
    perms = interaction.user.guild_permissions
    return perms.administrator or perms.manage_guild or perms.moderate_members or perms.kick_members

# 🛡️ 관리진(운영진) 역할 이름에 들어가는 낱말 — 서버마다 역할 이름이 달라 넓게 잡는다.
STAFF_ROLE_KEYWORDS = (
    "관리", "운영진", "길드장", "부길드장", "길마", "부길마",
    "서버장", "매니저", "스태프", "staff", "admin",
)

def is_staff_member(member: discord.Member) -> bool:
    """관리진 여부 — 서버 관리 권한이 있거나, 관리진 역할을 가진 멤버."""
    perms = member.guild_permissions
    if perms.administrator or perms.manage_guild or perms.moderate_members or perms.kick_members:
        return True
    for role in member.roles:
        role_name = str(getattr(role, "name", "") or "").casefold()
        if any(keyword.casefold() in role_name for keyword in STAFF_ROLE_KEYWORDS):
            return True
    return False

def extract_pure_name(display_name: str) -> str:
    cleaned = re.sub(r'^[\[【].*?[\]】]\s*', '', display_name).strip()
    pure_name = cleaned.split('/')[0].strip()
    return pure_name if pure_name else display_name

def get_jtc_category(guild: discord.Guild):
    """JTC 임시 통화방이 만들어지는 카테고리 (트리거 채널 기준, 없으면 이름으로 찾는다)."""
    trigger_ch = guild.get_channel(JTC_TRIGGER_CHANNEL_ID) if JTC_TRIGGER_CHANNEL_ID != 0 else None
    category = trigger_ch.category if isinstance(trigger_ch, discord.VoiceChannel) else None
    if not category:
        category = discord.utils.find(lambda c: "달의 회랑" in c.name, guild.categories)
    return category

def get_jtc_category_and_overwrites(guild: discord.Guild, member: discord.Member):
    trigger_ch = guild.get_channel(JTC_TRIGGER_CHANNEL_ID) if JTC_TRIGGER_CHANNEL_ID != 0 else None
    category = get_jtc_category(guild)
    if not category and member.voice and isinstance(member.voice.channel, discord.VoiceChannel):
        category = member.voice.channel.category
    base_overwrites = trigger_ch.overwrites if isinstance(trigger_ch, discord.VoiceChannel) else {}
    return category, base_overwrites

class JtcRoomSettingsModal(discord.ui.Modal, title="✏️ 통화방 이름 / 최대 인원수 설정"):
    room_name = discord.ui.TextInput(
        label="통화방 이름",
        placeholder="예: ₍₍🔊⁾⁾┇ 쨈님의 정원",
        required=True,
        max_length=95
    )
    max_users = discord.ui.TextInput(
        label="최대 인원수 (0 = 제한 없음, 1~99)",
        placeholder="예: 4 (무제한은 0)",
        required=True,
        max_length=2
    )

    def __init__(self, voice_channel_id: int, current_name: str, current_limit: int):
        super().__init__()
        self.voice_channel_id = voice_channel_id
        self.room_name.default = current_name[:95]
        self.max_users.default = str(current_limit)

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)
            return

        raw_limit = self.max_users.value.strip()
        if not raw_limit.isdigit():
            await interaction.response.send_message("❌ 최대 인원수는 `0`부터 `99` 사이의 숫자만 입력해 주세요.", ephemeral=True)
            return

        limit_val = int(raw_limit)
        if not (0 <= limit_val <= 99):
            await interaction.response.send_message("❌ 최대 인원수는 `0`부터 `99` 사이로 입력해 주세요.", ephemeral=True)
            return

        new_name = self.room_name.value.strip()
        if not new_name:
            await interaction.response.send_message("❌ 통화방 이름을 비워둘 수 없습니다.", ephemeral=True)
            return

        vc = guild.get_channel(self.voice_channel_id)
        if not isinstance(vc, discord.VoiceChannel):
            await interaction.response.send_message("❌ 대상 통화방을 찾을 수 없습니다. (이미 삭제되었을 수 있습니다.)", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await vc.edit(name=new_name[:100], user_limit=limit_val)
            limit_text = "제한 없음" if limit_val == 0 else f"최대 {limit_val}명"
            await interaction.followup.send(
                f"✅ 통화방 설정이 변경되었습니다!\n• **방 이름:** **{vc.name}**\n• **최대 인원:** **{limit_text}**",
                ephemeral=True
            )
        except discord.Forbidden:
            await interaction.followup.send("❌ 봇에 `채널 관리` 권한이 없어 방 설정을 변경하지 못했습니다.", ephemeral=True)
        except discord.HTTPException as e:
            await interaction.followup.send(f"❌ 설정 변경 중 오류가 발생했습니다: `{e}`", ephemeral=True)

class JtcRoomControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _resolve_target_vc(self, interaction: discord.Interaction) -> Optional[discord.VoiceChannel]:
        guild = interaction.guild
        if not guild:
            return None

        if interaction.user.voice and isinstance(interaction.user.voice.channel, discord.VoiceChannel):
            cur_vc = interaction.user.voice.channel
            if cur_vc.id in JTC_CREATED_CHANNELS:
                return cur_vc

        if interaction.message and interaction.message.embeds:
            footer_txt = interaction.message.embeds[0].footer.text or ""
            if footer_txt.startswith("JTC_VOICE_ID:"):
                try:
                    vid = int(footer_txt.replace("JTC_VOICE_ID:", "").strip())
                    vc = guild.get_channel(vid)
                    if isinstance(vc, discord.VoiceChannel):
                        return vc
                except ValueError:
                    pass
        return None

    async def _check_owner(self, interaction: discord.Interaction, vc: Optional[discord.VoiceChannel]) -> bool:
        if not vc:
            await interaction.response.send_message("❌ 대상 통화방을 찾을 수 없습니다. (이미 삭제되었을 수 있습니다.)", ephemeral=True)
            return False
        owner_id = JTC_ROOM_OWNERS.get(vc.id)
        if owner_id and interaction.user.id != owner_id and not is_admin_or_mod(interaction):
            await interaction.response.send_message("❌ 이 통화방의 **방 주인**만 조작할 수 있습니다!", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="✏️ 이름/최대인원수 설정", style=discord.ButtonStyle.primary, custom_id="btn_jtc_settings")
    async def open_settings(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await self._resolve_target_vc(interaction)
        if not await self._check_owner(interaction, vc):
            return
        await interaction.response.send_modal(
            JtcRoomSettingsModal(
                voice_channel_id=vc.id,
                current_name=vc.name,
                current_limit=vc.user_limit or 0
            )
        )

async def spawn_jtc_room(guild: discord.Guild, member: discord.Member) -> Optional[discord.VoiceChannel]:
    pure_name = extract_pure_name(member.display_name)
    channel_name = f"₍₍🔊⁾⁾┇ {pure_name}님의 정원"[:100]
    category, base_overwrites = get_jtc_category_and_overwrites(guild, member)

    overwrites = dict(base_overwrites) if base_overwrites else {}
    overwrites[member] = discord.PermissionOverwrite(
        view_channel=True,
        connect=True,
        speak=True,
        manage_channels=True,
        move_members=True
    )

    try:
        new_vc = await guild.create_voice_channel(
            name=channel_name,
            category=category,
            overwrites=overwrites,
            reason=f"{member.display_name} 님의 개인 통화방 자동 생성"
        )
        JTC_CREATED_CHANNELS.add(new_vc.id)
        JTC_ROOM_OWNERS[new_vc.id] = member.id
        await member.move_to(new_vc)

        panel_embed = discord.Embed(
            title=f"🎛️ {channel_name}",
            description=(
                f"**방 주인:** {member.mention}\n"
                "• **✏️ 이름/최대인원수 설정**: 방 이름과 최대 접속 인원(`1~99`, `0`=무제한)을 바로 변경합니다."
            ),
            color=discord.Color.blurple()
        )
        panel_embed.set_footer(text=f"JTC_VOICE_ID:{new_vc.id}")
        try:
            await new_vc.send(content=member.mention, embed=panel_embed, view=JtcRoomControlView())
        except Exception:
            pass

        return new_vc
    except (discord.Forbidden, discord.HTTPException):
        return None

# =====================================================================
# 🔊 JTC 임시 통화방 복원 / 정리
#    JTC_CREATED_CHANNELS·JTC_ROOM_OWNERS 는 메모리에만 있어서 재배포/재시작하면 사라진다.
#    그래서 방에 남겨 둔 패널 임베드(footer "JTC_VOICE_ID:{id}")로 방을 다시 알아보고,
#    알아본 시점에 사람이 없으면 바로 지운다.
# =====================================================================
JTC_PANEL_FOOTER_PREFIX = "JTC_VOICE_ID:"
JTC_PANEL_OWNER_RE = re.compile(r"<@!?(\d+)>")

def is_jtc_room_candidate(guild: discord.Guild, channel) -> bool:
    """JTC 카테고리 안의 일반 음성 채널인지 (트리거·잠수방 제외)."""
    if not isinstance(channel, discord.VoiceChannel):
        return False
    if channel.id in (JTC_TRIGGER_CHANNEL_ID, AFK_VOICE_CHANNEL_ID):
        return False
    try:
        if is_afk_channel(channel):
            return False
    except Exception:
        pass
    category = get_jtc_category(guild)
    channel_category = getattr(channel, "category", None)
    if category is None or channel_category is None:
        return False
    return getattr(channel_category, "id", None) == getattr(category, "id", None)

def _bot_user_id() -> Optional[int]:
    me = getattr(bot, "user", None)
    return getattr(me, "id", None)

def _extract_jtc_panel_owner(message, embed) -> Optional[int]:
    """패널에서 방 주인 ID 를 뽑는다 (임베드 '방 주인:' 줄 → 메시지 멘션 순)."""
    description = getattr(embed, "description", "") or ""
    for line in description.splitlines():
        if "방 주인" in line:
            found = JTC_PANEL_OWNER_RE.search(line)
            if found:
                return int(found.group(1))
    found = JTC_PANEL_OWNER_RE.search(getattr(message, "content", "") or "")
    if found:
        return int(found.group(1))
    return None

async def read_jtc_panel(channel) -> Optional[dict]:
    """통화방 최근 메시지에서 봇이 남긴 JTC 패널을 찾는다.

    찾으면 {"owner_id": int|None}, 못 찾거나 읽을 수 없으면 None.
    """
    me_id = _bot_user_id()
    try:
        async for message in channel.history(limit=20):
            author = getattr(message, "author", None)
            if me_id is not None:
                if getattr(author, "id", None) != me_id:
                    continue
            elif not getattr(author, "bot", False):
                continue
            for embed in getattr(message, "embeds", []) or []:
                footer = getattr(getattr(embed, "footer", None), "text", "") or ""
                if not footer.startswith(JTC_PANEL_FOOTER_PREFIX):
                    continue
                try:
                    panel_channel_id = int(footer[len(JTC_PANEL_FOOTER_PREFIX):].strip())
                except ValueError:
                    continue
                if panel_channel_id != channel.id:
                    continue
                return {"owner_id": _extract_jtc_panel_owner(message, embed)}
    except Exception:
        return None
    return None

async def delete_jtc_room(channel, reason: str) -> bool:
    JTC_CREATED_CHANNELS.discard(channel.id)
    JTC_ROOM_OWNERS.pop(channel.id, None)
    try:
        await channel.delete(reason=reason)
        return True
    except (discord.Forbidden, discord.HTTPException):
        return False

async def cleanup_empty_jtc_room(channel, *, allow_unregistered: bool = False) -> bool:
    """사람이 하나도 없는 JTC 통화방을 지운다.

    allow_unregistered=True 면 메모리에 없는 방(재시작 전에 만들어짐)도 패널을 확인해 정리한다.
    """
    if not isinstance(channel, discord.VoiceChannel):
        return False
    if [m for m in channel.members if not m.bot]:
        return False
    if channel.id not in JTC_CREATED_CHANNELS:
        if not allow_unregistered:
            return False
        guild = getattr(channel, "guild", None)
        if guild is None or not is_jtc_room_candidate(guild, channel):
            return False
        if await read_jtc_panel(channel) is None:
            return False
    return await delete_jtc_room(channel, "빈 임시 통화방 자동 삭제")

async def recover_jtc_rooms(guild: discord.Guild) -> dict:
    """재시작으로 잃어버린 JTC 임시 통화방을 패널로 되찾고, 비어 있는 방은 바로 정리한다."""
    restored: List[int] = []
    deleted: List[int] = []
    category = get_jtc_category(guild)
    for channel in list(getattr(category, "voice_channels", []) or []):
        if not is_jtc_room_candidate(guild, channel):
            continue
        try:
            if channel.id not in JTC_CREATED_CHANNELS:
                panel = await read_jtc_panel(channel)
                if panel is None:
                    continue
                JTC_CREATED_CHANNELS.add(channel.id)
                owner_id = panel.get("owner_id")
                if owner_id:
                    JTC_ROOM_OWNERS[channel.id] = owner_id
                restored.append(channel.id)
            if [m for m in channel.members if not m.bot]:
                continue
            if await delete_jtc_room(channel, "재시작 후 빈 임시 통화방 자동 정리"):
                deleted.append(channel.id)
        except (discord.Forbidden, discord.HTTPException):
            continue
        except Exception:
            continue
    if restored or deleted:
        print(f"🔊 JTC 복원: 임시 통화방 {len(restored)}개 인식, 빈 방 {len(deleted)}개 정리")
    return {"restored": restored, "deleted": deleted}

async def handle_jtc_voice(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    guild = member.guild

    if after.channel and JTC_TRIGGER_CHANNEL_ID != 0 and after.channel.id == JTC_TRIGGER_CHANNEL_ID:
        await spawn_jtc_room(guild, member)

    if not before.channel:
        return
    if before.channel.id in JTC_CREATED_CHANNELS:
        await cleanup_empty_jtc_room(before.channel)
        return
    # 재시작 전에 만들어져 메모리에 없는 방도, JTC 카테고리의 빈 방 + 패널이면 같이 정리한다.
    await cleanup_empty_jtc_room(before.channel, allow_unregistered=True)

# 서버별 설정 매핑 {guild_id: channel_id}
VOICE_NOTICE_CHANNELS: Dict[int, int] = {}
MEMBER_COUNTER_CHANNELS: Dict[int, int] = {}
WELCOME_CHANNELS: Dict[int, int] = {}
VERIFY_ADMIN_CHANNELS: Dict[int, int] = {}

# 통화방 세션 및 캐시
VOICE_ACTIVE_SESSIONS: Dict[int, dict] = {}
VOICE_DAILY_CACHE: Dict[int, Dict[str, Dict[str, int]]] = {}
SERVER_AUDIT_FLAGS: Dict[int, Dict[str, str]] = {}

# ⚠️ 경고 내역 메모리 캐시 {user_id_str: [{"reason", "moderator", "date"}]} (DB 채널에서 로드)
WARN_CACHE: Dict[str, List[dict]] = {}
# ⬆ 캐시를 DB 채널에서 한 번 온전히 읽어 왔는지 — True 면 경고 명령어가 채널 기록을 다시 훑지 않는다.
WARN_CACHE_LOADED: bool = False

# 🏖️ 통화 예외/휴가 메모리 {guild_id: {user_id_str: {"start": "YYYY-MM-DD", "until": "YYYY-MM-DD", "reason": str}}}
#    - start 가 비어 있으면 until 하루만 휴가로 본다(구버전 기록 호환).
VOICE_EXEMPTIONS: Dict[int, Dict[str, dict]] = {}

# 🎯 주간 개별 목표 시간 설정 (1회성 주간) {guild_id: {user_id_str: {"week_start": "YYYY-MM-DD", "target_sec": int, "reason": str}}}
VOICE_CUSTOM_GOALS: Dict[int, Dict[str, dict]] = {}

# 🌐 주간 전체(길드 일괄) 목표 시간 설정 {guild_id: {"week_start": "YYYY-MM-DD", "target_sec": int, "reason": str}}
VOICE_GLOBAL_GOALS: Dict[int, dict] = {}

# 📅 매주 정기 불가 요일 설정 {guild_id: {user_id_str: {"days": List[int], "reason": str}}}
VOICE_RECURRING_DAYS: Dict[int, Dict[str, dict]] = {}

# 📒 대여 장부 메모리 {guild_id: {entry_id: dict}}
LEDGER_RECORDS: Dict[int, Dict[int, dict]] = {}
LEDGER_NEXT_ID: Dict[int, int] = {}

# ⚔️ 내전(스크림) 게임 목록 — DB 기록이 하나도 없을 때만 쓰는 기본값
SCRIM_DEFAULT_GAMES: List[dict] = [
    {"name": "롤", "emoji": "⚔️"},
    {"name": "발로란트", "emoji": "🔫"},
    {"name": "오버워치", "emoji": "🛡️"},
]

# ⚔️ 길드별 내전 게임 목록 {guild_id: [{"name": str, "emoji": str}]} (DB 채널 SCRIM_GAMES 로그에서 복원)
SCRIM_GAMES: Dict[int, List[dict]] = {}

# 🖼️ 길드별로 깔아 둔 내전 역할 패널 위치 {guild_id: [{"channel_id": int, "message_id": int}]}
SCRIM_PANELS: Dict[int, List[dict]] = {}

# Discord View 하나에 넣을 수 있는 버튼은 25개까지 — 게임도 그만큼만 둔다.
SCRIM_MAX_GAMES = 25

# 🎯 모집 상태 {message_id: record} — 내전 모집과 파티 모집이 같은 형식을 쓴다.
RECRUITS: Dict[int, dict] = {}

def get_current_week_monday(dt: datetime) -> str:
    monday = dt - timedelta(days=dt.weekday())
    return monday.strftime("%Y-%m-%d")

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

def is_late_week_joiner(member, reference_dt: Optional[datetime] = None) -> bool:
    """기준일이 속한 주의 목요일(또는 그 뒤)에 길드에 들어온 멤버인지.

    목요일부터 일요일 사이에 가입한 길드원은 그 주 주간 결산에서 음성 미달 경고를 내지 않는다.
    월~수 가입자는 기존처럼 정상 검사하고, 가입일을 알 수 없으면(joined_at is None) 면제하지 않는다.
    """
    joined_at = getattr(member, "joined_at", None)
    if joined_at is None:
        return False
    if joined_at.tzinfo is None:
        joined_kst = joined_at.replace(tzinfo=KST)
    else:
        joined_kst = joined_at.astimezone(KST)

    ref = reference_dt or datetime.now(KST)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=KST)
    week_monday = ref.date() - timedelta(days=ref.weekday())
    week_thursday = week_monday + timedelta(days=3)
    return joined_kst.date() >= week_thursday

def build_weekly_settlement_entry(guild_id: int, member, guild_data: dict, past_7_days: list, reference_dt: Optional[datetime] = None) -> Optional[dict]:
    """주간 결산에서 멤버 한 명을 판정한다. 면제 대상이면 None 을 돌려준다.

    - 7일 전액 휴가자와 목요일 이후 중도 가입자는 그 주 결산 경고에서 빠진다.
    - 반환: {"failed": bool, "line": str, "spent_sec": int, "goal_sec": int, "goal_reason": Optional[str]}
    """
    ref = reference_dt or datetime.now(KST)
    if get_vacation_exempt_days(guild_id, member.id, ref) >= 7:
        return None
    if is_late_week_joiner(member, ref):
        return None

    goal_sec, goal_reason = get_user_weekly_goal(guild_id, member.id, ref)
    week_spent = sum(int((guild_data.get(d_str) or {}).get(str(member.id), 0) or 0) for d_str in past_7_days)
    entry = {
        "failed": week_spent < goal_sec,
        "line": "",
        "spent_sec": week_spent,
        "goal_sec": goal_sec,
        "goal_reason": goal_reason,
    }
    if entry["failed"]:
        goal_label = format_hours_short(goal_sec)
        reason_tag = f" *({goal_reason})*" if goal_reason else ""
        entry["line"] = f"• {member.mention} ({member.display_name}) - `{format_seconds(week_spent)}` / {goal_label}{reason_tag}"
    return entry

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

    base_sec = DEFAULT_WEEKLY_GOAL_SEC
    base_reason = None
    global_info = VOICE_GLOBAL_GOALS.get(guild_id)
    if global_info and global_info.get("week_start") == current_monday:
        base_sec = int(global_info["target_sec"])
        base_reason = global_info.get("reason")

    calc_sec = base_sec
    reason_text = base_reason

    rec_info = VOICE_RECURRING_DAYS.get(guild_id, {}).get(u_str)
    if rec_info and rec_info.get("days"):
        excluded_days: List[int] = rec_info["days"]
        active_days = max(0, 7 - len(excluded_days))
        raw_hours = (base_sec / 3600.0) * (active_days / 7.0)
        rounded_hours = round(raw_hours * 2) / 2
        calc_sec = int(rounded_hours * 3600)

        day_labels = ",".join(WEEKDAYS_KO[d] for d in sorted(excluded_days))
        reason_text = f"매주 {day_labels} 제외"
        if rec_info.get("reason"):
            reason_text += f"·{rec_info['reason']}"
        if base_reason:
            reason_text += f" + {base_reason}"

    # 🏖️ 휴가(VOICE_EXEMPTIONS)가 이 주와 겹치는 일수만큼 목표 시간을 차감한다.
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

def format_seconds(seconds: int) -> str:
    hrs = seconds // 3600
    mins = (seconds % 3600) // 60
    secs = seconds % 60
    if hrs > 0:
        return f"{hrs}시간 {mins}분 {secs}초"
    elif mins > 0:
        return f"{mins}분 {secs}초"
    return f"{secs}초"

def format_hours_short(seconds: int) -> str:
    hrs = seconds / 3600
    if hrs.is_integer():
        return f"{int(hrs)}시간"
    return f"{hrs:.1f}시간"

async def send_error_log(guild: Optional[discord.Guild], error_title: str, error_detail: str):
    if not guild or WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        try:
            channel = await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
        except Exception:
            return
    embed = discord.Embed(
        title=f"🚨 [시스템 오류 발생] {error_title}",
        description=f"```python\n{error_detail[:3900]}\n```",
        color=discord.Color.dark_red(),
        timestamp=datetime.now(KST)
    )
    try:
        await channel.send(embed=embed)
    except Exception:
        pass

def add_chunked_fields(embed: discord.Embed, base_title: str, lines: List[str], max_chars: int = 900):
    if not lines:
        return
    current_chunk = []
    current_length = 0
    field_index = 1

    for line in lines:
        line_len = len(line) + 1
        if current_length + line_len > max_chars:
            title = base_title if field_index == 1 else f"{base_title} ({field_index})"
            embed.add_field(name=title, value="\n".join(current_chunk), inline=False)
            current_chunk = [line]
            current_length = line_len
            field_index += 1
        else:
            current_chunk.append(line)
            current_length += line_len

    if current_chunk:
        title = base_title if field_index == 1 else f"{base_title} ({field_index})"
        embed.add_field(name=title, value="\n".join(current_chunk), inline=False)

def create_welcome_embed(guild: discord.Guild) -> discord.Embed:
    description_text = (
        "**月影 · 影月 | 달빛 아래에 오신 것을 환영합니다.**\n\n"
        "월영과 영월, 그리고 다양한 게임을 함께 즐기는 모두를 위한 공간입니다.\n\n"
        "길드 활동부터 자유로운 게임과 소통까지, 각자의 방식으로 편안하게 즐겨주세요.\n\n"
        "아래 인증 신청 버튼으로 이름과 마인크래프트 닉네임을 등록해주세요.\n\n"
        "• **月影 월영** · 생활 길드\n"
        "• **影月 영월** · 전투 길드\n"
        "• **커뮤니티** · 종합게임 이용자\n\n"
        "**두 개의 길드, 그리고 하나의 커뮤니티.**"
    )
    embed = discord.Embed(
        title="月影 · 影月 | 달 아래의 새로운 인연",
        description=description_text,
        color=0x800020
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text="月影 · 影月 | 두 개의 길드, 하나의 밤")
    return embed

# 📌 설정(채널 지정) 로그 footer 접두사 — 재시작 복원 때 채널 기록과 함께 '고정(pin)' 메시지로도 확인한다.
CONFIG_LOG_PREFIXES: Dict[str, str] = {
    "VOICE_CONFIG:": "통화 공지",
    "COUNTER_CONFIG:": "인원 카운터",
    "WELCOME_CONFIG:": "환영",
    "VERIFY_ADMIN_CONFIG:": "인증 관리",
}

def _config_target_dict(prefix: str):
    """설정 접두사에 대응하는 메모리 dict. 모르는 접두사면 None."""
    if prefix == "VOICE_CONFIG:":
        return VOICE_NOTICE_CHANNELS
    if prefix == "COUNTER_CONFIG:":
        return MEMBER_COUNTER_CHANNELS
    if prefix == "WELCOME_CONFIG:":
        return WELCOME_CHANNELS
    if prefix == "VERIFY_ADMIN_CONFIG:":
        return VERIFY_ADMIN_CHANNELS
    return None

def _config_message_order(message) -> tuple:
    """메시지 순서 키 — 생성 시각이 같아도 snowflake id 로 정확히 갈린다."""
    created = getattr(message, "created_at", None)
    if created is None:
        created = datetime.min.replace(tzinfo=KST)
    try:
        mid = int(getattr(message, "id", 0) or 0)
    except (TypeError, ValueError):
        mid = 0
    return (created, mid)

def _record_config_candidate(candidates: Dict[tuple, tuple], prefix: str, guild_id: int, channel_id, message):
    """설정 후보를 (생성시각, 메시지 id) 순으로 비교해 '가장 최신' 하나만 남긴다.

    기록을 최신→과거(oldest_first=False)로 읽든 고정 메시지를 먼저 읽든,
    예전에 채널을 바꿨다가 되돌린 값이 새 설정을 덮어쓰지 않게 한다.
    """
    if channel_id is None:
        return
    order = _config_message_order(message)
    key = (prefix, guild_id)
    prev = candidates.get(key)
    if prev is None or order >= prev[0]:
        candidates[key] = (order, channel_id)

def _commit_config_candidates(candidates: Dict[tuple, tuple]) -> None:
    for (prefix, guild_id), (_order, channel_id) in candidates.items():
        target = _config_target_dict(prefix)
        if target is not None:
            target[guild_id] = channel_id

async def _pin_config_log_message(channel, message, prefix: str) -> None:
    """설정 로그 메시지를 고정하고, 같은 접두사의 예전 고정 메시지는 해제한다.

    고정된 메시지는 채널 기록이 아무리 쌓여도 pins() 로 읽을 수 있어 재시작 복원이
    기록량에 휘둘리지 않는다. 고정은 채널당 50개 한도라 종류별로 1개만 남긴다.
    권한이 없어 고정하지 못해도 설정 저장(메시지 전송)은 그대로 진행한다.
    """
    if message is None:
        return
    try:
        await message.pin(reason=f"{prefix} 설정 기록 — 재시작 복원용")
    except discord.Forbidden:
        print(f"[설정 고정] {prefix} 메시지 고정 권한이 없습니다 — 채널 기록 스캔으로 복원합니다.")
        return
    except discord.HTTPException as exc:
        print(f"[설정 고정] {prefix} 메시지 고정 실패: {exc} — 채널 기록 스캔으로 복원합니다.")
        return

    try:
        pins = await channel.pins()
    except (discord.Forbidden, discord.HTTPException, AttributeError) as exc:
        print(f"[설정 고정] {prefix} 고정 목록을 읽지 못했습니다: {exc}")
        return

    for pinned in list(pins or []):
        try:
            if int(getattr(pinned, "id", 0) or 0) == int(getattr(message, "id", 0) or 0):
                continue
            footer_text = ""
            for embed in (getattr(pinned, "embeds", None) or []):
                text = str(getattr(getattr(embed, "footer", None), "text", "") or "")
                if text:
                    footer_text = text
                    break
            if not footer_text.startswith(prefix):
                continue
            await pinned.unpin(reason=f"{prefix} 이전 설정 고정 해제")
        except (discord.Forbidden, discord.HTTPException):
            continue

# --- 채널 기반 영구 데이터 관리 ---
async def fetch_database_from_channel(guild: discord.Guild):
    global WARN_CACHE_LOADED
    if WARN_LOG_CHANNEL_ID == 0:
        return {}, {}

    channel = guild.get_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        try:
            channel = await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
        except Exception:
            return {}, {}

    warnings = {}
    voice_records: Dict[str, Dict[str, int]] = {}
    exempts: Dict[str, dict] = {}
    custom_goals: Dict[str, dict] = {}
    recurring_days: Dict[str, dict] = {}
    global_goal: Optional[dict] = None
    ledger_recs: Dict[int, dict] = {}
    max_ledger_id = 0
    forge_events: List[dict] = []
    scrim_games_seen = False
    scrim_panels_seen = False

    scan_completed = False
    config_candidates: Dict[tuple, tuple] = {}  # (접두사, 길드 id) -> ((생성시각, 메시지 id), 채널 id)
    history_ok = False
    try:
        raw_messages = []
        seen_message_ids = set()

        def collect_message(message):
            if not getattr(message, "embeds", None):
                return
            author = getattr(message, "author", None)
            if author is None or getattr(author, "id", None) != bot.user.id:
                return
            mid = getattr(message, "id", None)
            if mid is not None:
                if mid in seen_message_ids:
                    return
                seen_message_ids.add(mid)
            raw_messages.append(message)

        # ① 고정(pin)된 설정 메시지를 먼저 읽는다 — 기록이 아무리 쌓여도 남아 있고,
        #    기록 전체 스캔이 실패해도 이 값만은 되살릴 수 있다.
        try:
            for pinned in await channel.pins():
                collect_message(pinned)
        except Exception:
            await send_error_log(guild, "fetch_database_from_channel(pins)", traceback.format_exc())

        # ② 채널 기록 전체를 읽는다. 예전 limit=5000 은 채널 메시지가 5,000개를 넘는 순간
        #    그보다 오래된 설정 로그를 창 밖으로 밀어내, 재시작 때 설정이 사라진 것처럼 보였다.
        try:
            async for message in channel.history(limit=None, oldest_first=False):
                collect_message(message)
            history_ok = True
        except Exception:
            await send_error_log(guild, "fetch_database_from_channel(history)", traceback.format_exc())

        # 최신→과거로 읽든 고정을 먼저 읽든, 처리는 항상 과거→최신 순서로 맞춘다.
        raw_messages.sort(key=_config_message_order)

        for message in raw_messages:
            for embed in message.embeds:
                if not (embed.footer and embed.footer.text):
                    continue
                footer_text = embed.footer.text

                if footer_text.startswith("WARN_DATA:"):
                    try:
                        data = json.loads(footer_text.replace("WARN_DATA:", "").strip())
                        u_id = str(data["user_id"])
                        action = data.get("action", "add")
                        if action == "add":
                            if u_id not in warnings:
                                warnings[u_id] = []
                            warnings[u_id].append({"reason": data["reason"], "moderator": data["moderator"], "date": data["date"]})
                        elif action == "remove":
                            deduct = data.get("count", 1)
                            if u_id in warnings:
                                warnings[u_id] = warnings[u_id][:-deduct]
                        elif action == "clear":
                            if u_id in warnings:
                                warnings[u_id] = []
                    except Exception:
                        continue

                elif footer_text.startswith("VOICE_LOG:"):
                    try:
                        data = json.loads(footer_text.replace("VOICE_LOG:", "").strip())
                        d_str = data["date"]
                        u_id = str(data["user_id"])
                        dur = int(data.get("duration", 0))
                        if d_str not in voice_records:
                            voice_records[d_str] = {}
                        voice_records[d_str][u_id] = voice_records[d_str].get(u_id, 0) + dur
                    except Exception:
                        continue

                elif footer_text.startswith("VOICE_EXEMPT:"):
                    try:
                        data = json.loads(footer_text.replace("VOICE_EXEMPT:", "").strip())
                        u_id = str(data["user_id"])
                        action = data.get("action", "add")
                        if action == "add":
                            exempts[u_id] = {
                                "start": str(data.get("start") or ""),
                                "until": data["until"],
                                "reason": data["reason"],
                            }
                        elif action == "remove":
                            if u_id in exempts:
                                del exempts[u_id]
                    except Exception:
                        continue

                elif footer_text.startswith("VOICE_GOAL:"):
                    try:
                        data = json.loads(footer_text.replace("VOICE_GOAL:", "").strip())
                        u_id = str(data["user_id"])
                        action = data.get("action", "set")
                        if action == "set":
                            custom_goals[u_id] = {
                                "week_start": data["week_start"],
                                "target_sec": int(data["target_sec"]),
                                "reason": data.get("reason", "")
                            }
                        elif action == "reset":
                            if u_id in custom_goals:
                                del custom_goals[u_id]
                    except Exception:
                        continue

                elif footer_text.startswith("VOICE_GLOBAL_GOAL:"):
                    try:
                        data = json.loads(footer_text.replace("VOICE_GLOBAL_GOAL:", "").strip())
                        action = data.get("action", "set")
                        if action == "set":
                            global_goal = {
                                "week_start": data["week_start"],
                                "target_sec": int(data["target_sec"]),
                                "reason": data.get("reason", "")
                            }
                        elif action == "reset":
                            global_goal = None
                    except Exception:
                        continue

                elif footer_text.startswith("VOICE_RECURRING_DAY:"):
                    try:
                        data = json.loads(footer_text.replace("VOICE_RECURRING_DAY:", "").strip())
                        u_id = str(data["user_id"])
                        action = data.get("action", "set")
                        if action == "set":
                            recurring_days[u_id] = {
                                "days": [int(d) for d in data.get("days", [])],
                                "reason": data.get("reason", "")
                            }
                        elif action == "remove":
                            if u_id in recurring_days:
                                del recurring_days[u_id]
                    except Exception:
                        continue

                elif footer_text.startswith("LEDGER_LOG:"):
                    try:
                        data = json.loads(footer_text.replace("LEDGER_LOG:", "").strip())
                        lid = int(data["id"])
                        if lid > max_ledger_id:
                            max_ledger_id = lid
                        action = data.get("action", "add")
                        if action == "add":
                            ledger_recs[lid] = {
                                "id": lid,
                                "lender_id": str(data["lender_id"]),
                                "lender_name": data.get("lender_name", ""),
                                "borrower_id": str(data["borrower_id"]),
                                "borrower_name": data.get("borrower_name", ""),
                                "item": data.get("item", ""),
                                "memo": data.get("memo", ""),
                                "date": data.get("date", ""),
                                "author_id": str(data.get("author_id", "")),
                                "status": "active",
                                "done_date": ""
                            }
                        elif action == "done":
                            if lid in ledger_recs:
                                ledger_recs[lid]["status"] = "done"
                                ledger_recs[lid]["done_date"] = data.get("date", "")
                        elif action == "delete":
                            ledger_recs.pop(lid, None)
                    except Exception:
                        continue

                elif any(footer_text.startswith(prefix) for prefix in CONFIG_LOG_PREFIXES):
                    # 설정은 '가장 최신 기록'이 이긴다. 바로 dict 에 쓰면 최신→과거 순으로 읽거나
                    # 고정 메시지를 먼저 읽을 때 예전 설정이 새 설정을 덮어쓴다.
                    prefix = next(p for p in CONFIG_LOG_PREFIXES if footer_text.startswith(p))
                    try:
                        cfg = json.loads(footer_text[len(prefix):].strip())
                        g_id = cfg.get("guild_id", guild.id)
                        try:
                            g_id = int(g_id)
                        except (TypeError, ValueError):
                            g_id = int(guild.id)
                        _record_config_candidate(config_candidates, prefix, g_id, cfg.get("channel_id"), message)
                    except Exception:
                        continue

                elif footer_text.startswith("AUDIT_FLAG:"):
                    try:
                        flag_data = json.loads(footer_text.replace("AUDIT_FLAG:", "").strip())
                        g_id = flag_data.get("guild_id", guild.id)
                        if g_id not in SERVER_AUDIT_FLAGS:
                            SERVER_AUDIT_FLAGS[g_id] = {}
                        SERVER_AUDIT_FLAGS[g_id][flag_data["type"]] = flag_data["date"]
                    except Exception:
                        continue

                elif footer_text.startswith("FORGE_LOG:"):
                    try:
                        forge_events.append(json.loads(footer_text.replace("FORGE_LOG:", "").strip()))
                    except Exception:
                        continue

                elif footer_text.startswith("SCRIM_GAMES:"):
                    try:
                        data = json.loads(footer_text.replace("SCRIM_GAMES:", "").strip())
                        cleaned = []
                        for game in data.get("games") or []:
                            name = normalize_scrim_name(game.get("name"))
                            if not name:
                                continue
                            cleaned.append({"name": name, "emoji": str(game.get("emoji") or "🎮")})
                        SCRIM_GAMES[guild.id] = cleaned
                        scrim_games_seen = True
                    except Exception:
                        continue

                elif footer_text.startswith("SCRIM_PANELS:"):
                    try:
                        data = json.loads(footer_text.replace("SCRIM_PANELS:", "").strip())
                        panels = []
                        for panel in data.get("panels") or []:
                            try:
                                panels.append({
                                    "channel_id": int(panel["channel_id"]),
                                    "message_id": int(panel["message_id"]),
                                })
                            except (TypeError, ValueError, KeyError):
                                continue
                        SCRIM_PANELS[guild.id] = panels
                        scrim_panels_seen = True
                    except Exception:
                        continue

                elif footer_text.startswith("RECRUIT_LOG:"):
                    try:
                        data = json.loads(footer_text.replace("RECRUIT_LOG:", "").strip())
                        record = data.get("record") or {}
                        mid = int(data.get("message_id") or record.get("message_id") or 0)
                        if mid > 0 and record:
                            record["message_id"] = mid
                            record["participants"] = _expand_people(record.get("participants"))
                            record["standby"] = _expand_people(record.get("standby"))
                            RECRUITS[mid] = record
                    except Exception:
                        continue

        # 📌 채널 설정은 고정 메시지·기록 중 가장 최신 값으로 항상 반영한다.
        #    (기록 전체를 못 읽었어도, 고정된 설정만은 되살린다.)
        _commit_config_candidates(config_candidates)

        if history_ok:
            # ⚔️ 내전 게임 목록은 DB 기록이 없을 때만 기본값을 쓴다.
            #    (관리자가 전부 지운 경우엔 SCRIM_GAMES 로그가 남아 있으므로 빈 목록이 유지된다.)
            if not scrim_games_seen and guild.id not in SCRIM_GAMES:
                SCRIM_GAMES[guild.id] = [dict(game) for game in SCRIM_DEFAULT_GAMES]
            if not scrim_panels_seen:
                SCRIM_PANELS.setdefault(guild.id, [])

            VOICE_EXEMPTIONS[guild.id] = exempts
            VOICE_CUSTOM_GOALS[guild.id] = custom_goals
            VOICE_RECURRING_DAYS[guild.id] = recurring_days
            LEDGER_RECORDS[guild.id] = ledger_recs
            LEDGER_NEXT_ID[guild.id] = max_ledger_id + 1
            if guild_web is not None:
                guild_web.rebuild_forge_state(guild.id, forge_events)
            if global_goal:
                VOICE_GLOBAL_GOALS[guild.id] = global_goal
            elif guild.id in VOICE_GLOBAL_GOALS:
                del VOICE_GLOBAL_GOALS[guild.id]

            scan_completed = True
    except Exception:
        await send_error_log(guild, "fetch_database_from_channel", traceback.format_exc())

    # 끝까지 읽었을 때만 캐시를 갈아 끼운다 — 중간에 끊긴 스캔으로 덮으면 경고가 사라진 것처럼 보인다.
    if scan_completed:
        WARN_CACHE.clear()
        WARN_CACHE.update(warnings)
        WARN_CACHE_LOADED = True

    return warnings, voice_records

async def get_warnings_cached(guild: discord.Guild) -> Dict[str, List[dict]]:
    """경고 내역을 메모리 캐시에서 바로 돌려준다.

    기동(on_ready) 때 fetch_database_from_channel 이 DB 로그 채널 기록(수천 개)을 훑어
    WARN_CACHE 를 채워 두므로, 경고 명령어마다 그 스캔을 다시 돌리지 않는다.
    (예전에는 매번 다시 훑느라 '생각 중...' 이 오래 떠 있었다.)
    캐시가 아직 없으면(기동 직후 등) 한 번만 DB 채널에서 읽어 온다.
    """
    if WARN_CACHE_LOADED:
        return WARN_CACHE
    warnings, _ = await fetch_database_from_channel(guild)
    return warnings

async def log_ledger_action(guild: discord.Guild, action: str, data: dict):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID)
    if channel is None:
        try:
            channel = await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
        except Exception:
            channel = None
    if not channel:
        # 로그를 남기지 못하면 메모리만 갱신된 채로 어긋나므로 실패로 알린다.
        raise RuntimeError("장부 DB 로그 채널을 찾을 수 없습니다.")

    embed = discord.Embed(title=f"📒 [대여 장부 DB 로그] {action.upper()}", color=discord.Color.gold())
    payload = {"action": action, **data}
    embed.set_footer(text=f"LEDGER_LOG:{json.dumps(payload, ensure_ascii=False)}")
    await channel.send(embed=embed)

    LEDGER_RECORDS.setdefault(guild.id, {})
    lid = int(data["id"])
    if action == "add":
        LEDGER_RECORDS[guild.id][lid] = {
            "id": lid,
            "lender_id": str(data["lender_id"]),
            "lender_name": data.get("lender_name", ""),
            "borrower_id": str(data["borrower_id"]),
            "borrower_name": data.get("borrower_name", ""),
            "item": data.get("item", ""),
            "memo": data.get("memo", ""),
            "date": data.get("date", ""),
            "author_id": str(data.get("author_id", "")),
            "status": "active",
            "done_date": ""
        }
        if lid >= LEDGER_NEXT_ID.get(guild.id, 1):
            LEDGER_NEXT_ID[guild.id] = lid + 1
    elif action == "done" and lid in LEDGER_RECORDS[guild.id]:
        LEDGER_RECORDS[guild.id][lid]["status"] = "done"
        LEDGER_RECORDS[guild.id][lid]["done_date"] = data.get("date", "")
    elif action == "delete":
        LEDGER_RECORDS[guild.id].pop(lid, None)

async def log_warning_action(guild: discord.Guild, user_id: int, action: str, data: dict):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title=f"🔒 [경고 DB 로그] {action.upper()}", color=discord.Color.dark_grey())
    payload = {"user_id": user_id, "action": action, **data}
    embed.set_footer(text=f"WARN_DATA:{json.dumps(payload, ensure_ascii=False)}")
    await channel.send(embed=embed)

    # 로그를 남겼으니 메모리 캐시도 같이 맞춘다 — 다음 경고 명령어가 DB 를 다시 읽지 않아도 되도록.
    u_str = str(user_id)
    if action == "add":
        WARN_CACHE.setdefault(u_str, []).append({
            "reason": str(data.get("reason", "")),
            "moderator": str(data.get("moderator", "")),
            "date": str(data.get("date", "")),
        })
    elif action == "remove":
        try:
            deduct = int(data.get("count", 1))
        except (TypeError, ValueError):
            deduct = 1
        if deduct > 0 and u_str in WARN_CACHE:
            WARN_CACHE[u_str] = WARN_CACHE[u_str][:-deduct]
    elif action == "clear":
        WARN_CACHE[u_str] = []

async def log_voice_exempt_action(guild: discord.Guild, user_id: int, action: str, data: dict):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title=f"🏖️ [통화 예외 DB 로그] {action.upper()}", color=discord.Color.teal())
    payload = {"user_id": user_id, "action": action, **data}
    embed.set_footer(text=f"VOICE_EXEMPT:{json.dumps(payload, ensure_ascii=False)}")
    await channel.send(embed=embed)

    if guild.id not in VOICE_EXEMPTIONS:
        VOICE_EXEMPTIONS[guild.id] = {}
    u_str = str(user_id)
    if action == "add":
        VOICE_EXEMPTIONS[guild.id][u_str] = {
            "start": str(data.get("start") or ""),
            "until": data["until"],
            "reason": data["reason"],
        }
    elif action == "remove" and u_str in VOICE_EXEMPTIONS[guild.id]:
        del VOICE_EXEMPTIONS[guild.id][u_str]

async def clear_voice_exemption(guild: discord.Guild, user_id: int, reason: str = "서버 퇴장") -> bool:
    """멤버의 휴가(면제)를 메모리에서 지우고, DB 로그 채널에도 remove 를 남긴다.

    로그를 남겨야 재시작 뒤 fetch_database_from_channel 복원 때 되살아나지 않는다.
    (로그 기록이 실패해도 메모리 정리는 유지하고, 그 기록은 사이트 표시 단계에서 나간 멤버로 걸러진다.)
    """
    u_str = str(user_id)
    guild_exempts = VOICE_EXEMPTIONS.setdefault(guild.id, {})
    if u_str not in guild_exempts:
        # 지울 휴가가 없으면 DB 채널에 기록을 남기지 않는다(로그 채널을 깨끗하게 유지).
        return False
    guild_exempts.pop(u_str, None)
    try:
        await log_voice_exempt_action(
            guild, user_id, "remove",
            {"reason": str(reason or "서버 퇴장"), "auto": True},
        )
    except Exception:
        pass
    return True

async def prune_departed_exemptions(guild: discord.Guild) -> List[int]:
    """길드에 없는(서버를 나간) 멤버의 휴가를 DB 로그까지 정리한다.

    ⚠️ 기동(on_ready) 자동 호출은 하지 않는다. 배포/재시작 직후에는 멤버 캐시가 덜 차 있고
    API 확인도 일시적으로 실패할 수 있어, 실제로 서버에 있는 멤버의 기록까지 지워질 위험이 있었다.
    지금은 '멤버가 나가는 순간'(on_member_remove)에만 정리하고, 사이트 표시 단계에서도
    명부에 없는 멤버는 걸러 낸다. 이 함수는 필요할 때 수동으로 부르는 용도로만 남겨 둔다.
    """
    guild_exempts = VOICE_EXEMPTIONS.get(guild.id) or {}
    if not guild_exempts:
        return []
    departed: List[int] = []
    for u_str in list(guild_exempts.keys()):
        try:
            uid = int(u_str)
        except (TypeError, ValueError):
            continue
        if guild.get_member(uid) is not None:
            continue
        fetch_member = getattr(guild, "fetch_member", None)
        if not callable(fetch_member):
            continue
        try:
            member = await fetch_member(uid)
        except discord.NotFound:
            departed.append(uid)
            continue
        except Exception:
            continue
        if member is None:
            continue
    for uid in departed:
        try:
            await clear_voice_exemption(guild, uid, "서버 퇴장 자동 정리")
        except Exception:
            continue
    return departed

async def log_voice_goal_action(guild: discord.Guild, user_id: int, action: str, data: dict):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title=f"🎯 [주간 개별 목표 DB 로그] {action.upper()}", color=discord.Color.gold())
    payload = {"user_id": user_id, "action": action, **data}
    embed.set_footer(text=f"VOICE_GOAL:{json.dumps(payload, ensure_ascii=False)}")
    await channel.send(embed=embed)

    if guild.id not in VOICE_CUSTOM_GOALS:
        VOICE_CUSTOM_GOALS[guild.id] = {}
    u_str = str(user_id)
    if action == "set":
        VOICE_CUSTOM_GOALS[guild.id][u_str] = {
            "week_start": data["week_start"],
            "target_sec": int(data["target_sec"]),
            "reason": data.get("reason", "")
        }
    elif action == "reset" and u_str in VOICE_CUSTOM_GOALS[guild.id]:
        del VOICE_CUSTOM_GOALS[guild.id][u_str]

async def log_voice_global_goal_action(guild: discord.Guild, action: str, data: dict):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title=f"🌐 [주간 전체 목표 DB 로그] {action.upper()}", color=discord.Color.orange())
    payload = {"action": action, **data}
    embed.set_footer(text=f"VOICE_GLOBAL_GOAL:{json.dumps(payload, ensure_ascii=False)}")
    await channel.send(embed=embed)

    if action == "set":
        VOICE_GLOBAL_GOALS[guild.id] = {
            "week_start": data["week_start"],
            "target_sec": int(data["target_sec"]),
            "reason": data.get("reason", "")
        }
    elif action == "reset" and guild.id in VOICE_GLOBAL_GOALS:
        del VOICE_GLOBAL_GOALS[guild.id]

async def log_voice_recurring_day_action(guild: discord.Guild, user_id: int, action: str, data: dict):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title=f"📅 [정기 요일 제외 DB 로그] {action.upper()}", color=discord.Color.purple())
    payload = {"user_id": user_id, "action": action, **data}
    embed.set_footer(text=f"VOICE_RECURRING_DAY:{json.dumps(payload, ensure_ascii=False)}")
    await channel.send(embed=embed)

    if guild.id not in VOICE_RECURRING_DAYS:
        VOICE_RECURRING_DAYS[guild.id] = {}
    u_str = str(user_id)
    if action == "set":
        VOICE_RECURRING_DAYS[guild.id][u_str] = {
            "days": [int(d) for d in data.get("days", [])],
            "reason": data.get("reason", "")
        }
    elif action == "remove" and u_str in VOICE_RECURRING_DAYS[guild.id]:
        del VOICE_RECURRING_DAYS[guild.id][u_str]

async def log_voice_duration(guild: discord.Guild, user_id: int, date_str: str, duration_sec: int):
    if WARN_LOG_CHANNEL_ID == 0 or duration_sec <= 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title="🎙️ [통화 DB 로그] RECORD", color=discord.Color.dark_blue())
    embed.add_field(name="User ID", value=str(user_id), inline=True)
    embed.add_field(name="Date", value=date_str, inline=True)
    embed.add_field(name="Duration", value=f"{duration_sec}초 ({duration_sec // 60}분)", inline=True)
    payload = {"date": date_str, "user_id": user_id, "duration": duration_sec}
    embed.set_footer(text=f"VOICE_LOG:{json.dumps(payload, ensure_ascii=False)}")
    await channel.send(embed=embed)

    if guild.id not in VOICE_DAILY_CACHE:
        VOICE_DAILY_CACHE[guild.id] = {}
    if date_str not in VOICE_DAILY_CACHE[guild.id]:
        VOICE_DAILY_CACHE[guild.id][date_str] = {}
    u_str = str(user_id)
    VOICE_DAILY_CACHE[guild.id][date_str][u_str] = VOICE_DAILY_CACHE[guild.id][date_str].get(u_str, 0) + duration_sec

async def log_voice_config(guild: discord.Guild, channel_id: int):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title="🎙️ [통화 설정 DB 로그] NOTICE_CHANNEL", color=discord.Color.blue())
    payload = {"guild_id": guild.id, "channel_id": channel_id}
    embed.set_footer(text=f"VOICE_CONFIG:{json.dumps(payload, ensure_ascii=False)}")
    message = await channel.send(embed=embed)
    VOICE_NOTICE_CHANNELS[guild.id] = channel_id
    # 📌 고정해 두면 채널 기록이 5,000개를 넘겨도 재시작 복원이 이 설정을 놓치지 않는다.
    await _pin_config_log_message(channel, message, "VOICE_CONFIG:")

async def log_counter_config(guild: discord.Guild, channel_id: int):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title="👥 [인원 카운터 DB 로그] COUNTER_CHANNEL", color=discord.Color.dark_teal())
    payload = {"guild_id": guild.id, "channel_id": channel_id}
    embed.set_footer(text=f"COUNTER_CONFIG:{json.dumps(payload, ensure_ascii=False)}")
    message = await channel.send(embed=embed)
    MEMBER_COUNTER_CHANNELS[guild.id] = channel_id
    await _pin_config_log_message(channel, message, "COUNTER_CONFIG:")

async def log_welcome_config(guild: discord.Guild, channel_id: int):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title="🌙 [환영 설정 DB 로그] WELCOME_CHANNEL", color=discord.Color.purple())
    payload = {"guild_id": guild.id, "channel_id": channel_id}
    embed.set_footer(text=f"WELCOME_CONFIG:{json.dumps(payload, ensure_ascii=False)}")
    message = await channel.send(embed=embed)
    WELCOME_CHANNELS[guild.id] = channel_id
    await _pin_config_log_message(channel, message, "WELCOME_CONFIG:")

async def log_verify_admin_config(guild: discord.Guild, channel_id: int):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title="🛡️ [인증 관리 설정 DB 로그] VERIFY_ADMIN", color=discord.Color.dark_green())
    payload = {"guild_id": guild.id, "channel_id": channel_id}
    embed.set_footer(text=f"VERIFY_ADMIN_CONFIG:{json.dumps(payload, ensure_ascii=False)}")
    message = await channel.send(embed=embed)
    VERIFY_ADMIN_CHANNELS[guild.id] = channel_id
    await _pin_config_log_message(channel, message, "VERIFY_ADMIN_CONFIG:")

async def log_audit_flag(guild: discord.Guild, flag_type: str, date_str: str):
    if WARN_LOG_CHANNEL_ID == 0:
        return
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) or await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
    if not channel:
        return
    embed = discord.Embed(title=f"📋 [정산 플래그 로그] {flag_type.upper()}", color=discord.Color.dark_purple())
    payload = {"guild_id": guild.id, "type": flag_type, "date": date_str}
    embed.set_footer(text=f"AUDIT_FLAG:{json.dumps(payload, ensure_ascii=False)}")
    await channel.send(embed=embed)

    if guild.id not in SERVER_AUDIT_FLAGS:
        SERVER_AUDIT_FLAGS[guild.id] = {}
    SERVER_AUDIT_FLAGS[guild.id][flag_type] = date_str

async def update_member_counter(guild: discord.Guild):
    channel_id = MEMBER_COUNTER_CHANNELS.get(guild.id)
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if not channel or not isinstance(channel, discord.VoiceChannel):
        return
    human_count = len([m for m in guild.members if not m.bot])
    new_name = f"₍₍👥⁾⁾┇ 전체인원: {human_count}명"
    if channel.name != new_name:
        try:
            await channel.edit(name=new_name)
        except discord.Forbidden:
            # 조용히 넘어가면 '왜 인원수가 안 바뀌지' 만 보인다 — 원인을 로그에 남긴다.
            print(f"[인원 카운터] 채널 이름 변경 권한이 없습니다 (channel_id={channel_id}) — 채널 관리 권한을 확인해 주세요.")
        except discord.HTTPException as exc:
            print(f"[인원 카운터] 채널 이름 변경 실패 (channel_id={channel_id}): {exc}")

# 🚪 [서버 입·퇴장 / 추방·차단 실시간 로그 전송 함수]
async def send_member_activity_log(member: discord.Member, is_join: bool):
    if MEMBER_LOG_CHANNEL_ID == 0:
        return
    log_ch = member.guild.get_channel(MEMBER_LOG_CHANNEL_ID)
    if not log_ch:
        try:
            log_ch = await bot.fetch_channel(MEMBER_LOG_CHANNEL_ID)
        except Exception:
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

async def update_voice_channel_members(channel: Optional[discord.VoiceChannel]):
    if not channel:
        return
    now = datetime.now(KST)
    if is_afk_channel(channel):
        for m in channel.members:
            if m.id in VOICE_ACTIVE_SESSIONS:
                sess = VOICE_ACTIVE_SESSIONS[m.id]
                if sess["active"] and sess["start_time"]:
                    duration = int((now - sess["start_time"]).total_seconds())
                    date_str = sess["start_time"].strftime("%Y-%m-%d")
                    await log_voice_duration(channel.guild, m.id, date_str, duration)
                sess["active"] = False
                sess["start_time"] = None
        return

    human_members = [m for m in channel.members if not m.bot]
    has_enough_members = len(human_members) >= 2

    for m in human_members:
        if not is_target_member(m):
            continue
        is_deaf = m.voice.self_deaf or m.voice.deaf if m.voice else False
        should_track = has_enough_members and not is_deaf
        sess = VOICE_ACTIVE_SESSIONS.get(m.id)

        if sess and sess["active"] and not should_track:
            if sess["start_time"]:
                duration = int((now - sess["start_time"]).total_seconds())
                date_str = sess["start_time"].strftime("%Y-%m-%d")
                await log_voice_duration(channel.guild, m.id, date_str, duration)
            sess["active"] = False
            sess["start_time"] = None
        elif should_track and (not sess or not sess["active"]):
            VOICE_ACTIVE_SESSIONS[m.id] = {
                "active": True,
                "start_time": now,
                "guild_id": channel.guild.id
            }

@bot.event
async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    if member.bot:
        return
    await handle_jtc_voice(member, before, after)
    now = datetime.now(KST)
    if before.channel and not after.channel:
        if member.id in VOICE_ACTIVE_SESSIONS:
            sess = VOICE_ACTIVE_SESSIONS.pop(member.id)
            if sess["active"] and sess["start_time"]:
                duration = int((now - sess["start_time"]).total_seconds())
                date_str = sess["start_time"].strftime("%Y-%m-%d")
                await log_voice_duration(member.guild, member.id, date_str, duration)
        await update_voice_channel_members(before.channel)
        return

    if not before.channel and after.channel:
        await update_voice_channel_members(after.channel)
        return

    if before.channel and after.channel:
        if before.channel.id != after.channel.id:
            if member.id in VOICE_ACTIVE_SESSIONS:
                sess = VOICE_ACTIVE_SESSIONS.pop(member.id)
                if sess["active"] and sess["start_time"]:
                    duration = int((now - sess["start_time"]).total_seconds())
                    date_str = sess["start_time"].strftime("%Y-%m-%d")
                    await log_voice_duration(member.guild, member.id, date_str, duration)
            await update_voice_channel_members(before.channel)
            await update_voice_channel_members(after.channel)
        else:
            await update_voice_channel_members(after.channel)

@bot.event
async def on_member_join(member: discord.Member):
    if member.bot:
        return
    await update_member_counter(member.guild)
    await send_member_activity_log(member, is_join=True)

    welcome_channel_id = WELCOME_CHANNELS.get(member.guild.id)
    channel = member.guild.get_channel(welcome_channel_id) if welcome_channel_id else member.guild.system_channel

    if not channel:
        for ch in member.guild.text_channels:
            if ch.permissions_for(member.guild.me).send_messages:
                channel = ch
                break

    if channel:
        try:
            embed = create_welcome_embed(member.guild)
            await channel.send(
                content=member.mention,
                embed=embed,
                view=ApplyView(),
                allowed_mentions=discord.AllowedMentions(users=True)
            )
        except Exception:
            pass

@bot.event
async def on_member_remove(member: discord.Member):
    if member.bot:
        return
    await update_member_counter(member.guild)
    await send_member_activity_log(member, is_join=False)

    # 🏖️ 서버를 나간 멤버의 휴가(면제)는 표시되지도, DB 복원으로 되살아나지도 않게 즉시 정리한다.
    try:
        if await clear_voice_exemption(member.guild, member.id, "서버 퇴장"):
            print(f"🏖️ 휴가 정리: {member} ({member.id}) 님이 서버를 나가 휴가 기록을 삭제했습니다.")
    except Exception:
        await send_error_log(member.guild, "on_member_remove 휴가 정리 실패", traceback.format_exc())

@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    was_target = is_target_member(before)
    is_target = is_target_member(after)

    if was_target and not is_target:
        if after.id in VOICE_ACTIVE_SESSIONS:
            sess = VOICE_ACTIVE_SESSIONS.pop(after.id)
            if sess["active"] and sess["start_time"]:
                now = datetime.now(KST)
                duration = int((now - sess["start_time"]).total_seconds())
                date_str = sess["start_time"].strftime("%Y-%m-%d")
                await log_voice_duration(after.guild, after.id, date_str, duration)

@tasks.loop(minutes=10)
async def update_member_counter_loop():
    for guild in bot.guilds:
        try:
            await update_member_counter(guild)
        except Exception:
            pass

@tasks.loop(minutes=1)
async def daily_voice_check():
    now = datetime.now(KST)
    yesterday_dt = now - timedelta(days=1)
    yesterday_str = yesterday_dt.strftime("%Y-%m-%d")
    exact_midnight = datetime(now.year, now.month, now.day, 0, 0, 0, tzinfo=KST)

    for guild in bot.guilds:
        try:
            if now.hour == 0 and now.minute == 0:
                for u_id, sess in list(VOICE_ACTIVE_SESSIONS.items()):
                    if sess["active"] and sess["start_time"] and sess["guild_id"] == guild.id:
                        before_midnight = int((exact_midnight - sess["start_time"]).total_seconds())
                        if before_midnight > 0:
                            await log_voice_duration(guild, u_id, yesterday_str, before_midnight)
                        sess["start_time"] = exact_midnight

            if now.hour == 0 and now.weekday() == 0:
                if guild.id not in VOICE_DAILY_CACHE:
                    _, v_records = await fetch_database_from_channel(guild)
                    VOICE_DAILY_CACHE[guild.id] = v_records

                if guild.id not in SERVER_AUDIT_FLAGS:
                    SERVER_AUDIT_FLAGS[guild.id] = {}

                guild_flags = SERVER_AUDIT_FLAGS[guild.id]

                if guild_flags.get("weekly") != yesterday_str:
                    channel = None
                    target_ch_id = VOICE_NOTICE_CHANNELS.get(guild.id)
                    if target_ch_id:
                        channel = guild.get_channel(target_ch_id)
                    if not channel:
                        channel = guild.system_channel
                    if not channel:
                        for ch in guild.text_channels:
                            if ch.permissions_for(guild.me).send_messages:
                                channel = ch
                                break

                    if channel:
                        guild_data = VOICE_DAILY_CACHE.get(guild.id, {})
                        target_members = [m for m in guild.members if not m.bot and is_target_member(m)]

                        weekly_failed = []
                        weekly_pings = []
                        past_7_days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, 8)]

                        for member in target_members:
                            # 7일 전액 휴가자와 목요일 이후 중도 가입자는 결산에서 제외하고,
                            # 1~6일 휴가는 차감된 목표 시간으로 달성 여부를 판단한다.
                            entry = build_weekly_settlement_entry(guild.id, member, guild_data, past_7_days, yesterday_dt)
                            if not entry:
                                continue

                            if entry["failed"]:
                                weekly_failed.append(entry["line"])
                                weekly_pings.append(member.mention)

                        embed_weekly = discord.Embed(
                            title="📊 [주간 통화시간 결산] 지난주 종합",
                            description="길드원/수습생 대상 지난주(월~일) 통화방 참여 미달자 명단입니다.\n*(휴가 일수 차감·7일 전액 면제, 정기 요일 면제, 목요일 이후 중도 가입 면제 반영 완료)*",
                            color=discord.Color.dark_red() if weekly_failed else discord.Color.blue()
                        )
                        if weekly_failed:
                            add_chunked_fields(embed_weekly, f"🚨 주간 미달 확정자 (총 {len(weekly_failed)}명)", weekly_failed)
                            await channel.send(content=" ".join(weekly_pings[:40]), embed=embed_weekly)
                        else:
                            embed_weekly.add_field(name="👑 전원 달성!", value="지난주 모든 대상 멤버가 목표 통화방 시간을 달성했습니다.", inline=False)
                            await channel.send(embed=embed_weekly)

                    await log_audit_flag(guild, "weekly", yesterday_str)

        except Exception:
            await send_error_log(guild, f"daily_voice_check Loop Error ({guild.name})", traceback.format_exc())

# --- 무기 및 직업 관리 ---
WEAPONS = ["검", "창", "도끼", "활", "클로", "메이스"]
JOBS = ["요리사", "대장장이", "낚시꾼", "연금술사"]

async def process_loadout_selection(interaction: discord.Interaction, weapon_name: Optional[str], job_name: Optional[str]):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    member = interaction.user

    if weapon_name:
        for w in WEAPONS:
            r = discord.utils.get(guild.roles, name=w)
            if r and r in member.roles:
                try:
                    await member.remove_roles(r)
                except discord.Forbidden:
                    pass
        new_w_role = discord.utils.get(guild.roles, name=weapon_name) or await guild.create_role(name=weapon_name)
        if new_w_role:
            try:
                await member.add_roles(new_w_role)
            except discord.Forbidden:
                pass

    if job_name:
        for j in JOBS:
            r = discord.utils.get(guild.roles, name=j)
            if r and r in member.roles:
                try:
                    await member.remove_roles(r)
                except discord.Forbidden:
                    pass

        if job_name in JOBS:
            new_j_role = discord.utils.get(guild.roles, name=job_name) or await guild.create_role(name=job_name)
            if new_j_role:
                try:
                    await member.add_roles(new_j_role)
                except discord.Forbidden:
                    pass

    active_weapon = weapon_name
    if not active_weapon:
        for w in WEAPONS:
            r = discord.utils.get(guild.roles, name=w)
            if r and r in member.roles:
                active_weapon = w
                break

    active_job = job_name
    if not active_job:
        for j in JOBS:
            r = discord.utils.get(guild.roles, name=j)
            if r and r in member.roles:
                active_job = j
                break

    chosen_tag = active_job if (active_job and active_job in JOBS) else active_weapon
    prefix = f"[{chosen_tag}] " if chosen_tag else ""
    cleaned_name = re.sub(r'^\[.*?\]\s*', '', member.display_name).strip()
    new_nickname = f"{prefix}{cleaned_name}"[:32]

    try:
        await member.edit(nick=new_nickname)
        nickname_msg = f"닉네임이 **{new_nickname}**(으)로 변경되었습니다!"
    except discord.Forbidden:
        nickname_msg = "(⚠️ 서버장 또는 봇보다 높은 역할이라 닉네임 자동 변경 불가)"

    summary = []
    if active_weapon:
        summary.append(f"무기: **{active_weapon}**")
    if active_job and active_job in JOBS:
        summary.append(f"직업: **{active_job}**")
    else:
        summary.append("직업: **전투직(없음)**")

    await interaction.followup.send(
        f"✅ 설정 완료! ({', '.join(summary)})\n🏷️ 적용된 태그: **{prefix.strip() or '없음'}**\n{nickname_msg}",
        ephemeral=True
    )

class WeaponSelect(discord.ui.Select):
    def __init__(self):
        options = [discord.SelectOption(label=w, description=f"{w} 무기 선택") for w in WEAPONS]
        super().__init__(placeholder="🗡️ 무기를 선택하세요", min_values=1, max_values=1, options=options, row=0, custom_id="loadout_weapon_select")

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_weapon = self.values[0]
        await interaction.response.send_message(f"무기 **[{self.values[0]}]**(을)를 선택하셨습니다.", ephemeral=True)

class JobSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="없음 (전투직)", description="생활직업 없음 (무기 태그 우선 적용)", value="없음 (전투직)")
        ] + [discord.SelectOption(label=j, description=f"{j} 직업 선택", value=j) for j in JOBS]
        super().__init__(placeholder="🛠️ 직업을 선택하세요", min_values=1, max_values=1, options=options, row=1, custom_id="loadout_job_select")

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_job = self.values[0]
        await interaction.response.send_message(f"직업 **[{self.values[0]}]**(을)를 선택하셨습니다.", ephemeral=True)

class LoadoutConfirmButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="✅ 선택 완료 및 적용", style=discord.ButtonStyle.success, row=2, custom_id="loadout_confirm_btn")

    async def callback(self, interaction: discord.Interaction):
        view: LoadoutSelectView = self.view
        if not view.selected_weapon and not view.selected_job:
            await interaction.response.send_message("❌ 무기나 직업 중 최소 하나를 드롭다운에서 선택해 주세요!", ephemeral=True)
            return
        await process_loadout_selection(interaction, view.selected_weapon, view.selected_job)

class LoadoutSelectView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.selected_weapon: Optional[str] = None
        self.selected_job: Optional[str] = None
        self.add_item(WeaponSelect())
        self.add_item(JobSelect())
        self.add_item(LoadoutConfirmButton())

class LoadoutButton(discord.ui.Button):
    def __init__(self, category: str, item_name: str, label: str, style: discord.ButtonStyle, row: int, custom_id: str):
        super().__init__(label=label, style=style, row=row, custom_id=custom_id)
        self.category = category
        self.item_name = item_name

    async def callback(self, interaction: discord.Interaction):
        if self.category == "weapon":
            await process_loadout_selection(interaction, weapon_name=self.item_name, job_name=None)
        else:
            await process_loadout_selection(interaction, weapon_name=None, job_name=self.item_name)

class LoadoutPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        for idx, w in enumerate(WEAPONS):
            r_idx = 0 if idx < 3 else 1
            self.add_item(LoadoutButton(
                category="weapon",
                item_name=w,
                label=f"🗡️ {w}",
                style=discord.ButtonStyle.primary,
                row=r_idx,
                custom_id=f"btn_loadout_weapon_{w}"
            ))
        for idx, j in enumerate(JOBS):
            r_idx = 2 if idx < 3 else 3
            self.add_item(LoadoutButton(
                category="job",
                item_name=j,
                label=f"🛠️ {j}",
                style=discord.ButtonStyle.success,
                row=r_idx,
                custom_id=f"btn_loadout_job_{j}"
            ))
        self.add_item(LoadoutButton(
            category="job",
            item_name="없음 (전투직)",
            label="⚔️ 전투직(직업해제)",
            style=discord.ButtonStyle.secondary,
            row=3,
            custom_id="btn_loadout_job_none"
        ))

# --- 🛡️ [관리자 검토 & 직급 선택 승인 시스템] ---

AVAILABLE_ROLES = [
    "수습생", "길드원"
]

class RoleSelectDropdown(discord.ui.Select):
    def __init__(self):
        options = [discord.SelectOption(label=r, value=r) for r in AVAILABLE_ROLES]
        super().__init__(placeholder="🏷️ 부여할 직급(역할)을 선택하세요", min_values=1, max_values=1, options=options, row=0, custom_id="select_role_to_give")

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_role = self.values[0]
        await interaction.response.send_message(f"부여할 직급으로 **[{self.values[0]}]**(이)가 선택되었습니다.", ephemeral=True)

class ReviewView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.selected_role: Optional[str] = None
        self.add_item(RoleSelectDropdown())

    @discord.ui.button(label="✅ 승인", style=discord.ButtonStyle.success, row=1, custom_id="btn_review_approve")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        if not is_admin_or_mod(interaction):
            await interaction.followup.send("❌ 관리자만 승인할 수 있습니다.", ephemeral=True)
            return

        embed = interaction.message.embeds[0]
        footer_parts = embed.footer.text.split("|")
        target_user_id = int(footer_parts[0].replace("USER_ID:", "").strip())
        new_nick = footer_parts[1].replace("NICK:", "").strip() if len(footer_parts) > 1 else None
        # 예전 신청서(footer 에 |GUILD:월영)와 새 신청서(소속 없음) 모두 처리
        guild_target = ""
        if len(footer_parts) > 2 and footer_parts[2].strip().startswith("GUILD:"):
            guild_target = footer_parts[2].replace("GUILD:", "").strip()

        guild = interaction.guild
        member = guild.get_member(target_user_id) or await guild.fetch_member(target_user_id)

        if not member:
            await interaction.followup.send("❌ 해당 유저를 서버에서 찾을 수 없습니다.", ephemeral=True)
            return

        chosen_role_name = self.selected_role or (f"{guild_target} 수습생" if guild_target else "수습생")
        role_to_give = discord.utils.get(guild.roles, name=chosen_role_name)
        if not role_to_give:
            try:
                role_to_give = await guild.create_role(name=chosen_role_name)
            except discord.Forbidden:
                role_to_give = None

        if role_to_give:
            try:
                await member.add_roles(role_to_give)
            except discord.Forbidden:
                pass

        if new_nick:
            try:
                await member.edit(nick=new_nick[:32])
            except discord.Forbidden:
                pass

        embed.color = discord.Color.green()
        embed.title = "🛡️ [인증 신청 - 승인 완료]"
        embed.add_field(name="부여된 직급", value=f"{role_to_give.mention if role_to_give else chosen_role_name}", inline=True)
        embed.add_field(name="승인 관리진", value=f"{interaction.user.mention} ({interaction.user.display_name})", inline=True)

        for item in self.children:
            item.disabled = True

        await interaction.message.edit(embed=embed, view=self)

        admin_channel_id = VERIFY_ADMIN_CHANNELS.get(guild.id) or WARN_LOG_CHANNEL_ID
        admin_channel = guild.get_channel(admin_channel_id) or interaction.channel

        complete_embed = discord.Embed(
            title="月影 · 影月 | 인증 완료",
            description=(
                f"{member.mention}\n"
                f"선택된 소속: {role_to_give.mention if role_to_give else f'@{chosen_role_name}'}\n"
                f"승인 관리진: {interaction.user.mention}"
            ),
            color=0x800020
        )
        if guild.icon:
            complete_embed.set_thumbnail(url=guild.icon.url)
        complete_embed.set_footer(text="月影 · 影月 | 두 개의 길드, 하나의 밤")

        try:
            await admin_channel.send(embed=complete_embed)
        except Exception:
            pass

        try:
            await member.send(f"🎉 **{guild.name}** 서버의 **[{chosen_role_name}]** 인증이 승인되었습니다!")
        except Exception:
            pass

    @discord.ui.button(label="❌ 거절", style=discord.ButtonStyle.danger, row=1, custom_id="btn_review_reject")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        if not is_admin_or_mod(interaction):
            await interaction.followup.send("❌ 관리자만 거절할 수 있습니다.", ephemeral=True)
            return

        embed = interaction.message.embeds[0]
        footer_parts = embed.footer.text.split("|")
        target_user_id = int(footer_parts[0].replace("USER_ID:", "").strip())

        embed.color = discord.Color.red()
        embed.title = "🛡️ [인증 신청 - 거절 처리]"
        embed.add_field(name="처리 관리진", value=f"{interaction.user.mention} ({interaction.user.display_name})", inline=False)

        for item in self.children:
            item.disabled = True

        await interaction.message.edit(embed=embed, view=self)

        guild = interaction.guild
        member = guild.get_member(target_user_id)
        if member:
            try:
                await member.send(f"⚠️ **{guild.name}** 서버의 인증 신청이 관리자에 의해 거절되었습니다.")
            except Exception:
                pass

# --- 📝 신청 모달 UI ---
class ApplyModal(discord.ui.Modal, title="길드원 인증 신청서"):
    name = discord.ui.TextInput(label="이름 (또는 별명)", placeholder="예: 쨈", required=True, max_length=15)
    mc_name = discord.ui.TextInput(label="마인크래프트 닉네임", placeholder="예: _s2_jammy", required=True, max_length=25)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        user = interaction.user

        clean_name = self.name.value.strip()
        clean_mc = self.mc_name.value.strip()

        prefix_match = re.match(r'^(\[.*?\])\s*', user.display_name)
        prefix = f"{prefix_match.group(1)} " if prefix_match else ""

        formatted_nick = f"{prefix}{clean_name} / {clean_mc}"[:32]

        nick_change_status = ""
        try:
            await user.edit(nick=formatted_nick)
            nick_change_status = f"\n🏷️ 서버 닉네임이 **{formatted_nick}**(으)로 즉시 설정되었습니다!"
        except discord.Forbidden:
            nick_change_status = "\n⚠️ (서버장 또는 관리자 권한이 있어 닉네임 자동 변경 불가)"

        review_channel_id = VERIFY_ADMIN_CHANNELS.get(guild.id) or WARN_LOG_CHANNEL_ID
        review_channel = guild.get_channel(review_channel_id)
        if not review_channel:
            try:
                review_channel = await bot.fetch_channel(review_channel_id)
            except Exception:
                review_channel = None

        if not review_channel:
            await interaction.followup.send(f"❌ 관리자 승인 채널을 찾을 수 없습니다.{nick_change_status}\n관리자에게 `/인증관리채널설정`을 요청하세요.", ephemeral=True)
            return

        review_embed = discord.Embed(
            title="🛡️ [신규 길드원 인증 신청]",
            description=f"{user.mention} 님이 인증 신청서를 제출했습니다.\n아래 드롭다운에서 부여할 직급을 선택한 뒤 **[승인]**을 눌러주세요.",
            color=discord.Color.gold(),
            timestamp=datetime.now(KST)
        )
        review_embed.add_field(name="신청자", value=f"{user.display_name} (`{user.id}`)", inline=True)
        review_embed.add_field(name="이름 / 별명", value=clean_name, inline=True)
        review_embed.add_field(name="마크 닉네임", value=clean_mc, inline=True)
        review_embed.add_field(name="적용된 닉네임", value=f"`{formatted_nick}`", inline=True)
        review_embed.set_footer(text=f"USER_ID:{user.id}|NICK:{formatted_nick}")

        await review_channel.send(embed=review_embed, view=ReviewView())
        await interaction.followup.send(f"✅ 인증 신청서가 관리자 채널로 전달되었습니다!{nick_change_status}\n관리진 검토 후 직급 부여가 완료됩니다.", ephemeral=True)

class ApplyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="인증 신청", style=discord.ButtonStyle.secondary, custom_id="btn_guild_apply_start")
    async def apply_start(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ApplyModal())

# --- 📢 공지사항 모달 UI ---
class NoticeModal(discord.ui.Modal, title="📢 공지사항 작성"):
    notice_title = discord.ui.TextInput(label="공지 제목", placeholder="예: 길드 레이드 안내", required=True, max_length=50)
    notice_content = discord.ui.TextInput(label="공지 본문", placeholder="내용을 입력하세요.", style=discord.TextStyle.paragraph, required=True, max_length=1500)
    notice_footer = discord.ui.TextInput(label="추가 안내 (선택)", placeholder="예: 필독 부탁드립니다!", required=False, max_length=100)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        embed = discord.Embed(title=f"📢 {self.notice_title.value}", description=self.notice_content.value, color=discord.Color.blue())
        if self.notice_footer.value:
            embed.add_field(name="📌 전달사항", value=self.notice_footer.value, inline=False)
        embed.set_footer(text=f"작성자: {interaction.user.display_name} • {discord.utils.utcnow().strftime('%Y-%m-%d %H:%M')} UTC")
        await interaction.followup.send(embed=embed)

# --- 📑 공지 미확인자 페이지네이션 View ---
class NoticePaginationView(discord.ui.View):
    def __init__(self, author_id: int, base_embed: discord.Embed, chunks: List[List[str]], total_unreacted: int):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.base_embed = base_embed
        self.chunks = chunks
        self.total_unreacted = total_unreacted
        self.current_page = 0
        self.max_page = len(chunks) - 1
        self.update_buttons()

    def update_buttons(self):
        self.prev_btn_action.disabled = (self.current_page == 0)
        self.next_btn_action.disabled = (self.current_page == self.max_page)

    def get_current_embed(self) -> discord.Embed:
        embed = self.base_embed.copy()
        current_chunk = self.chunks[self.current_page]
        start_idx = self.current_page * 25 + 1
        end_idx = start_idx + len(current_chunk) - 1

        embed.add_field(
            name=f"⚠️ 미반응 멤버 명단 ({start_idx}~{end_idx}명 / 총 {self.total_unreacted}명)",
            value=" ".join(current_chunk),
            inline=False
        )
        embed.set_footer(text=f"페이지 {self.current_page + 1} / {self.max_page + 1} (하단 버튼으로 이동)")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("❌ 명령어를 실행한 관리자만 페이지를 넘길 수 있습니다.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="◀ 이전", style=discord.ButtonStyle.secondary, custom_id="notice_prev_btn")
    async def prev_btn_action(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page > 0:
            self.current_page -= 1
            self.update_buttons()
            await interaction.response.edit_message(embed=self.get_current_embed(), view=self)

    @discord.ui.button(label="다음 ▶", style=discord.ButtonStyle.primary, custom_id="notice_next_btn")
    async def next_btn_action(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page < self.max_page:
            self.current_page += 1
            self.update_buttons()
            await interaction.response.edit_message(embed=self.get_current_embed(), view=self)

# --- 📒 [대여 장부 상환 완료 버튼 UI] ---
class LedgerDoneView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="✅ 상환 완료 처리", style=discord.ButtonStyle.success, custom_id="btn_ledger_done")
    async def mark_done(self, interaction: discord.Interaction, button: discord.ui.Button):
        # 3초 응답 제한을 먼저 해제한 뒤 실제 처리를 진행한다.
        await interaction.response.defer()
        try:
            await self._process_done(interaction)
        except Exception as e:
            await send_error_log(interaction.guild, "LedgerDoneView Error", traceback.format_exc())
            try:
                await interaction.followup.send(f"❌ 상환 완료 처리 중 오류가 발생했습니다: `{e}`", ephemeral=True)
            except Exception:
                pass

    async def _process_done(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
            return

        message = interaction.message
        embed = message.embeds[0] if message and message.embeds else None
        if not embed or not embed.footer or not embed.footer.text:
            await interaction.followup.send("❌ 장부 정보를 읽을 수 없습니다.", ephemeral=True)
            return

        footer_text = embed.footer.text.strip()
        if not footer_text.startswith("LEDGER_ID:"):
            await interaction.followup.send("❌ 장부 고유 번호를 찾을 수 없습니다.", ephemeral=True)
            return
        try:
            lid = int(footer_text.replace("LEDGER_ID:", "").strip())
        except ValueError:
            await interaction.followup.send("❌ 장부 고유 번호를 찾을 수 없습니다.", ephemeral=True)
            return

        if guild.id not in LEDGER_RECORDS:
            await fetch_database_from_channel(guild)

        rec = LEDGER_RECORDS.get(guild.id, {}).get(lid)
        if not rec:
            await interaction.followup.send("⚠️ 이미 삭제되었거나 존재하지 않는 장부 번호입니다.", ephemeral=True)
            return
        if rec.get("status") == "done":
            # /장부완료·미니앱 등 다른 경로로 이미 완료된 경우: 안내만 하고, 이 메시지의 버튼도 정리한다.
            self._render_done(embed, lid, rec.get("done_date", "") or "기록됨", interaction.user.display_name)
            await message.edit(embed=embed, view=self._disabled_view())
            await interaction.followup.send("✅ 이미 상환 완료 처리된 내역입니다. (이 메시지도 완료 상태로 정리했습니다.)", ephemeral=True)
            return

        uid_str = str(interaction.user.id)
        if not (
            is_admin_or_mod(interaction)
            or uid_str == str(rec.get("lender_id", ""))
            or uid_str == str(rec.get("author_id", ""))
        ):
            await interaction.followup.send("❌ **빌려준 사람 본인**, **등록자**, 또는 **관리진**만 상환 완료 처리를 할 수 있습니다!", ephemeral=True)
            return

        now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
        try:
            await log_ledger_action(guild, "done", {"id": lid, "date": now_str})
        except Exception:
            # DB 로그 기록에 실패하면 메모리만 바뀌어 어긋나므로, 완료 처리 자체를 되돌리고 알린다.
            await send_error_log(guild, "LedgerDoneView log_ledger_action", traceback.format_exc())
            await interaction.followup.send("❌ 장부 DB 로그를 남기지 못해 상환 완료 처리를 하지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
            return

        self._render_done(embed, lid, now_str, interaction.user.display_name)
        await message.edit(embed=embed, view=self._disabled_view())
        await interaction.followup.send(f"✅ 장부 **`#{lid}`**번 내역을 **상환 완료** 처리했습니다.", ephemeral=True)

    @staticmethod
    def _render_done(embed: discord.Embed, lid: int, when: str, actor_name: str):
        embed.color = discord.Color.green()
        embed.title = f"✅ [대여 장부 #{lid} - 상환 완료]"
        if not any(f.name == "상환 완료일" for f in embed.fields):
            embed.add_field(name="상환 완료일", value=f"{when} ({actor_name})", inline=False)

    @staticmethod
    def _disabled_view() -> discord.ui.View:
        # 등록된 영구 뷰 인스턴스를 직접 비활성화하면 다른 장부 메시지의 버튼까지 잠기므로,
        # 이 메시지만 비활성 버튼을 가진 새 뷰로 덮어쓴다.
        edit_view = discord.ui.View(timeout=None)
        edit_view.add_item(discord.ui.Button(
            label="✅ 상환 완료 처리",
            style=discord.ButtonStyle.success,
            custom_id="btn_ledger_done",
            disabled=True
        ))
        return edit_view

# =====================================================================
# ⚔️ 내전(스크림) 게임 역할 패널 & 모집 · 🎉 파티 모집
#    - 게임 목록(SCRIM_GAMES)·패널 위치(SCRIM_PANELS)·모집 상태(RECRUIT_LOG)는
#      모두 DB 로그 채널(WARN_LOG_CHANNEL_ID)의 embed footer JSON 으로 남기고,
#      fetch_database_from_channel 이 기동 때 그대로 되살린다(Render 재시작 대비).
#    - 패널·모집 버튼은 discord.ui.DynamicItem 이라 custom_id 안에 게임 이름/메시지 id 를 담는다.
#      그래서 게임 목록이 바뀌어도, 봇이 재시작해도 on_ready 의 add_dynamic_items 로 계속 동작한다.
# =====================================================================

PARTY_TYPES = ["퍼클", "던전", "명예작", "기타"]

# 모집 기록의 kind — 예전(마인크래프트 시절) 기록도 같은 파티 모집으로 읽는다.
PARTY_KINDS = {"party", "minecraft", "mc"}


def normalize_scrim_name(name) -> str:
    """게임 이름 비교용 정리 — 앞뒤 공백과 연속 공백만 정돈한다."""
    return re.sub(r"\s+", " ", str(name or "")).strip()


async def write_db_log(guild: Optional[discord.Guild], title: str, prefix: str, payload: dict, color=None):
    """DB 로그 채널에 JSON footer 를 가진 embed 를 남긴다(경고·휴가·장부 로그와 같은 방식).

    기록하지 못하면 RuntimeError 를 올린다 — 부르는 쪽이 메모리 상태를 되돌리도록.
    """
    if WARN_LOG_CHANNEL_ID == 0:
        raise RuntimeError("DB 로그 채널이 설정되지 않았습니다.")
    channel = guild.get_channel(WARN_LOG_CHANNEL_ID) if guild else None
    if channel is None:
        try:
            channel = await bot.fetch_channel(WARN_LOG_CHANNEL_ID)
        except Exception:
            channel = None
    if channel is None:
        raise RuntimeError("DB 로그 채널을 찾을 수 없습니다.")

    footer = f"{prefix}:{json.dumps(payload, ensure_ascii=False)}"
    if len(footer) > 2048:
        raise RuntimeError("DB 로그 내용이 너무 큽니다(embed footer 2048자 초과).")

    embed = discord.Embed(title=title, color=color or discord.Color.blurple(), timestamp=datetime.now(KST))
    embed.set_footer(text=footer)
    await channel.send(embed=embed)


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
        color=0x800020,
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
            role = await guild.create_role(name=game, mentionable=True, reason="내전 역할 자동 생성")
        except discord.Forbidden:
            await interaction.followup.send("❌ 역할을 만들 권한이 없습니다. 관리자에게 **역할 관리** 권한을 요청해 주세요.", ephemeral=True)
            return
        except Exception:
            await send_error_log(guild, "내전 역할 생성 오류", traceback.format_exc())
            await interaction.followup.send("❌ 역할을 만들지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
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
        color = 0x3CB371
    else:
        title = f"⚔️ 내전 모집 — {record.get('game') or '게임'}"
        color = 0x800020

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


@bot.tree.command(name="내전게임추가", description="[관리자 전용] 내전 게임 목록에 게임을 추가하고, 깔려 있는 역할 패널도 새로 고칩니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(이름="추가할 게임 이름 (예: 롤, 발로란트)", 이모지="버튼에 표시할 이모지 (기본 🎮)")
async def scrim_game_add(interaction: discord.Interaction, 이름: str, 이모지: Optional[str] = "🎮"):
    if interaction.guild is None:
        await interaction.response.send_message("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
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


@bot.tree.command(name="내전게임삭제", description="[관리자 전용] 내전 게임 목록에서 게임을 빼고, 깔려 있는 역할 패널도 새로 고칩니다. (역할은 지우지 않습니다)")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(이름="삭제할 게임 이름")
async def scrim_game_remove(interaction: discord.Interaction, 이름: str):
    if interaction.guild is None:
        await interaction.response.send_message("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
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


@bot.tree.command(name="내전패널전송", description="[관리자 전용] 채널에 내전 게임 역할 선택 버튼 패널을 설치합니다. 이후 게임 목록이 바뀌면 이 패널도 자동으로 갱신됩니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(채널="버튼 패널을 고정해 둘 텍스트 채널")
async def send_scrim_panel(interaction: discord.Interaction, 채널: discord.TextChannel):
    if interaction.guild is None:
        await interaction.response.send_message("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    games = scrim_games_for(interaction.guild.id)
    await interaction.response.defer(ephemeral=True)
    try:
        message = await 채널.send(embed=build_scrim_panel_embed(games), view=build_scrim_panel_view(games))
    except discord.Forbidden:
        await interaction.followup.send(f"⚠️ {채널.mention} 채널에 메시지를 보낼 권한이 없습니다.", ephemeral=True)
        return

    ref = {"channel_id": int(채널.id), "message_id": int(message.id)}
    panels = [
        dict(panel) for panel in (SCRIM_PANELS.get(interaction.guild.id) or [])
        if int(panel.get("message_id", 0)) != ref["message_id"]
    ] + [ref]
    try:
        await write_db_log(
            interaction.guild, "🖼️ [내전 패널 DB] DEPLOY",
            "SCRIM_PANELS", {"panels": panels}, color=discord.Color.blurple(),
        )
    except Exception:
        await send_error_log(interaction.guild, "내전패널전송 DB 기록 실패", traceback.format_exc())
        await interaction.followup.send(
            "⚠️ 패널은 보냈지만 DB에 위치를 기록하지 못했습니다. 재시작 뒤에는 이 패널이 자동 갱신되지 않습니다.",
            ephemeral=True,
        )
    SCRIM_PANELS[interaction.guild.id] = panels
    await interaction.followup.send(
        f"✅ {채널.mention} 채널에 내전 게임 역할 패널을 설치했습니다. (게임 {len(games)}개)",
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


@bot.tree.command(name="파티모집", description="파티 참가자를 모집합니다(퍼클·던전·명예작·기타). 역할은 만들지 않습니다.")
@app_commands.describe(종류="파티 종류", 목표="목표 (예: 명예작, 격전지 파티)", 인원="최대 인원 (기본 4명, 1~25)", 시간="모임 시간 (예: 지금 바로, 10시)")
@app_commands.choices(종류=[app_commands.Choice(name=party_type, value=party_type) for party_type in PARTY_TYPES])
async def recruit_party(interaction: discord.Interaction, 종류: app_commands.Choice[str],
                            목표: Optional[str] = None, 인원: Optional[int] = 4, 시간: Optional[str] = None):
    if interaction.guild is None:
        await interaction.response.send_message("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return

    slots = 4 if 인원 is None else int(인원)
    if slots < 1 or slots > 25:
        await interaction.response.send_message("❌ 인원은 1~25명 사이로 입력해 주세요.", ephemeral=True)
        return

    guild = interaction.guild
    party_type = getattr(종류, "value", None) or str(종류)
    await interaction.response.defer(ephemeral=True)
    record = new_recruit_record(
        "party", guild.id, interaction.channel_id, interaction.user.id,
        str(getattr(interaction.user, "display_name", "") or ""),
        type_name=party_type, time_text=시간 or "", max_slots=slots, goal=목표 or "",
    )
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


# --- 슬래시 명령어 세트 ---

@bot.tree.command(name="정기요일제외설정", description="[관리자 전용] 학원·알바 등으로 매주 특정 요일마다 참여 불가한 유저의 목표 시간을 자동 비례 감면합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(유저="정기 요일 제외 대상 멤버", 제외요일="매주 제외할 요일 (쉼표로 구분, 예: 화,목 또는 수)", 사유="사유 (예: 학원, 알바)")
async def set_recurring_excluded_days(interaction: discord.Interaction, 유저: discord.Member, 제외요일: str, 사유: str = "정기 일정"):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    raw_tokens = [tok.strip().replace("요일", "") for tok in 제외요일.split(",") if tok.strip()]
    parsed_days = []
    for tok in raw_tokens:
        if tok not in WEEKDAY_MAP:
            await interaction.followup.send(f"❌ 올바른 요일을 입력해 주세요. (`월, 화, 수, 목, 금, 토, 일` 중 선택, 예: `화,목`)", ephemeral=True)
            return
        day_idx = WEEKDAY_MAP[tok]
        if day_idx not in parsed_days:
            parsed_days.append(day_idx)

    if not parsed_days or len(parsed_days) >= 7:
        await interaction.followup.send("❌ 제외할 요일은 최소 1개 이상, 최대 6개 이하로 지정해야 합니다.", ephemeral=True)
        return

    parsed_days.sort()
    payload = {
        "days": parsed_days,
        "reason": 사유.strip()
    }
    await log_voice_recurring_day_action(interaction.guild, 유저.id, "set", payload)

    new_goal_sec, _ = get_user_weekly_goal(interaction.guild.id, 유저.id)
    day_names = ", ".join(f"{WEEKDAYS_KO[d]}요일" for d in parsed_days)

    embed = discord.Embed(
        title="📅 [매주 정기 요일 면제 설정 완료]",
        description=f"{유저.mention} 님은 앞으로 매주 **{day_names}**이 제외되어 주간 목표 시간이 자동 비례 감면됩니다.",
        color=discord.Color.purple()
    )
    embed.add_field(name="제외된 정기 요일", value=f"{day_names} (주 {len(parsed_days)}일 제외)", inline=True)
    embed.add_field(name="산출된 주간 목표", value=f"**{format_hours_short(new_goal_sec)}** / 11시간", inline=True)
    embed.add_field(name="등록 사유", value=사유.strip(), inline=False)
    embed.set_footer(text="해제 명령어(/정기요일제외해제)를 실행하기 전까지 매주 자동 적용됩니다.")
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="정기요일제외해제", description="[관리자 전용] 등록된 매주 정기 요일 면제 설정을 해제합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(유저="정기 요일 면제를 해제할 멤버")
async def remove_recurring_excluded_days(interaction: discord.Interaction, 유저: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    if str(유저.id) not in VOICE_RECURRING_DAYS.get(interaction.guild.id, {}):
        await interaction.followup.send("⚠️ 해당 멤버는 정기 요일 제외 대상자로 등록되어 있지 않습니다.", ephemeral=True)
        return

    await log_voice_recurring_day_action(interaction.guild, 유저.id, "remove", {})
    await interaction.followup.send(f"✅ {유저.mention} 님의 매주 정기 요일 제외 설정이 해제되었습니다.", ephemeral=True)

@bot.tree.command(name="정기요일제외목록", description="[관리자 전용] 매주 특정 요일마다 면제를 받고 있는 멤버 목록을 확인합니다.")
@app_commands.default_permissions(administrator=True)
async def list_recurring_excluded_days(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    guild_id = interaction.guild.id
    rec_map = VOICE_RECURRING_DAYS.get(guild_id, {})
    if not rec_map:
        await interaction.followup.send("✨ 현재 정기 요일 제외로 등록된 멤버가 없습니다.", ephemeral=True)
        return

    lines = []
    for uid, info in rec_map.items():
        days_str = ",".join(WEEKDAYS_KO[d] for d in sorted(info.get("days", [])))
        goal_sec, _ = get_user_weekly_goal(guild_id, int(uid))
        lines.append(f"• <@{uid}> : 매주 **{days_str}** 제외 ➔ 목표 **{format_hours_short(goal_sec)}** ({info.get('reason', '')})")

    embed = discord.Embed(
        title=f"📅 [매주 정기 요일 면제자 목록] (총 {len(lines)}명)",
        description="\n".join(lines),
        color=discord.Color.purple()
    )
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="전체통화목표설정", description="[관리자 전용] 수요일 봇 도입 등 길드 전체의 이번 주 목표 통화 시간(기본 11시간)을 일괄 조정합니다.")
@app_commands.default_permissions(administrator=True)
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
        color=discord.Color.orange()
    )
    embed.add_field(name="전체 적용 목표 시간", value=f"**{format_hours_short(target_sec)}** (기존 11시간)", inline=True)
    embed.add_field(name="조정 사유", value=사유.strip(), inline=True)
    embed.set_footer(text="정기 요일 제외 및 개별 감면 설정된 유저는 해당 비율에 맞춰 자동 추가 반영됩니다.")
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="전체통화목표초기화", description="[관리자 전용] 일괄 조정된 길드 전체 목표 시간을 기본 11시간으로 되돌립니다.")
@app_commands.default_permissions(administrator=True)
async def reset_global_weekly_goal(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    await log_voice_global_goal_action(interaction.guild, "reset", {})
    await interaction.followup.send("✅ 길드 전체의 이번 주 목표 통화 시간이 기본 **11시간**으로 복구되었습니다.", ephemeral=True)

@bot.tree.command(name="통화목표현황", description="[관리자 전용] 현재 이번 주에 적용 중인 전체 목표 시간 및 개별/정기 감면 현황을 확인합니다.")
@app_commands.default_permissions(administrator=True)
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
        global_text = "**11시간** (기본값)"

    guild_goals = VOICE_CUSTOM_GOALS.get(guild_id, {})
    custom_lines = []
    for uid, info in guild_goals.items():
        if info.get("week_start") == current_monday:
            custom_lines.append(f"• <@{uid}> : **{format_hours_short(info['target_sec'])}** ({info['reason']})")

    rec_map = VOICE_RECURRING_DAYS.get(guild_id, {})
    rec_lines = []
    for uid, info in rec_map.items():
        days_str = ",".join(WEEKDAYS_KO[d] for d in sorted(info.get("days", [])))
        goal_sec, _ = get_user_weekly_goal(guild_id, int(uid), now)
        rec_lines.append(f"• <@{uid}> : 매주 **{days_str}** 제외 ➔ **{format_hours_short(goal_sec)}** ({info.get('reason', '')})")

    embed = discord.Embed(
        title=f"🎯 [이번 주 통화 목표 기준 현황] ({current_monday} 주간)",
        color=discord.Color.gold()
    )
    embed.add_field(name="🌐 길드 전체 공통 기준", value=global_text, inline=False)
    embed.add_field(
        name=f"📅 매주 정기 요일 면제자 ({len(rec_lines)}명)",
        value="\n".join(rec_lines) if rec_lines else "없음",
        inline=False
    )
    embed.add_field(
        name=f"👤 이번 주 1회성 개별 감면자 ({len(custom_lines)}명)",
        value="\n".join(custom_lines) if custom_lines else "없음",
        inline=False
    )
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="통화목표설정", description="[관리자 전용] 특정 유저 1명의 이번 주 목표 통화 시간(기본 11시간)을 개별 조정합니다.")
@app_commands.default_permissions(administrator=True)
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
        color=discord.Color.gold()
    )
    embed.add_field(name="조정된 목표 시간", value=f"**{format_hours_short(target_sec)}**", inline=True)
    embed.add_field(name="조정 사유", value=사유.strip(), inline=True)
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="통화목표자동감면", description="[관리자 전용] 길드원의 서버 가입일을 기준으로 이번 주 남은 일수에 맞춰 목표 시간을 자동 계산합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(유저="목표 시간을 자동 일할 계산할 신규 멤버")
async def auto_calculate_weekly_goal(interaction: discord.Interaction, 유저: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    now = datetime.now(KST)
    week_monday = get_current_week_monday(now)

    join_dt = 유저.joined_at.astimezone(KST) if 유저.joined_at else now
    if get_current_week_monday(join_dt) != week_monday:
        ref_weekday = now.weekday()
    else:
        ref_weekday = join_dt.weekday()

    remaining_days = 7 - ref_weekday
    day_name = WEEKDAYS_KO[ref_weekday]

    raw_hours = 11.0 * (remaining_days / 7.0)
    rounded_hours = round(raw_hours * 2) / 2
    target_sec = int(rounded_hours * 3600)
    reason_str = f"{day_name}요일 합류 ({remaining_days}일 비례)"

    payload = {
        "week_start": week_monday,
        "target_sec": target_sec,
        "reason": reason_str
    }
    await log_voice_goal_action(interaction.guild, 유저.id, "set", payload)

    embed = discord.Embed(
        title="🧮 [주간 목표 시간 자동 비례 계산 완료]",
        description=f"{유저.mention} 님의 **{day_name}요일** 합류 기준(일요일까지 {remaining_days}일) 목표 시간이 설정되었습니다.",
        color=discord.Color.gold()
    )
    embed.add_field(name="자동 산출 목표", value=f"**{format_hours_short(target_sec)}** / 11시간", inline=True)
    embed.add_field(name="적용 내역", value=reason_str, inline=True)
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="통화목표초기화", description="[관리자 전용] 개별 조정된 유저 1명의 1회성 목표 시간을 해제합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(유저="개별 목표 조정을 해제할 멤버")
async def reset_custom_weekly_goal(interaction: discord.Interaction, 유저: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    await log_voice_goal_action(interaction.guild, 유저.id, "reset", {})
    await interaction.followup.send(f"✅ {유저.mention} 님의 1회성 개별 목표 시간 조정이 해제되었습니다.", ephemeral=True)

@bot.tree.command(name="인증초기화", description="[관리자 전용] 특정 유저의 길드원/무기/직업 역할을 모두 회수하고 닉네임을 초기화합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(유저="인증을 초기화할 대상 멤버")
async def reset_user_verification(interaction: discord.Interaction, 유저: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    removed_roles = []
    all_target_names = set(ALL_GUILD_ROLES + WEAPONS + JOBS)
    for r in list(유저.roles):
        if r.name in all_target_names:
            try:
                await 유저.remove_roles(r)
                removed_roles.append(r.name)
            except discord.Forbidden:
                pass

    current_nick = 유저.display_name
    cleaned_nick = re.sub(r'^\[.*?\]\s*', '', current_nick)
    cleaned_nick = cleaned_nick.split('/')[0].strip()

    try:
        await 유저.edit(nick=cleaned_nick if cleaned_nick else None)
        nick_msg = f"닉네임이 **{cleaned_nick}**(으)로 초기화되었습니다."
    except discord.Forbidden:
        nick_msg = "권한 부족으로 닉네임 자동 변경은 실패했습니다."

    embed = discord.Embed(
        title="🧹 [길드원 인증 초기화 완료]",
        description=f"{유저.mention} 님의 인증이 초기화되었습니다.\n\n• 회수된 역할: {', '.join(removed_roles) if removed_roles else '없음'}\n• {nick_msg}",
        color=discord.Color.dark_grey()
    )
    await interaction.followup.send(embed=embed, ephemeral=True)

# 🏖️ [길드원 본인 휴가(미접속) 신청 — 관리자 권한 없이 모든 길드원이 사용]
@bot.tree.command(name="휴가신청", description="휴가(미접속) 기간을 신청하여 통화 시간 출결 집계에서 면제받습니다.")
@app_commands.describe(
    시작일="휴가 시작 날짜 (YYYY-MM-DD 형식, 예: 2026-12-14)",
    종료일="휴가 종료 날짜 (YYYY-MM-DD 형식, 예: 2026-12-16)",
    사유="휴가 사유 (예: 기말고사, 여행 등)"
)
async def apply_vacation(interaction: discord.Interaction, 시작일: str, 종료일: str, 사유: str):
    start_str = 시작일.strip()
    end_str = 종료일.strip()
    try:
        start_date = datetime.strptime(start_str, "%Y-%m-%d").date()
        end_date = datetime.strptime(end_str, "%Y-%m-%d").date()
    except ValueError:
        await interaction.response.send_message(
            f"❌ 날짜 형식이 올바르지 않습니다. 반드시 YYYY-MM-DD 형식으로 입력해 주세요. (예: {datetime.now(KST).strftime('%Y-%m-%d')})",
            ephemeral=True
        )
        return

    if end_date < start_date:
        await interaction.response.send_message("❌ 종료일은 시작일보다 빠를 수 없습니다.", ephemeral=True)
        return

    clean_reason = 사유.strip() or "휴가"

    # 응답 제한(3초)을 넘기지 않도록 먼저 '생각 중'으로 보류한 뒤 등록한다.
    await interaction.response.defer()

    # 신청 즉시 통화 예외(휴가)로 등록 — DB 로그 채널에도 남아 재시작 뒤 복원된다.
    try:
        await log_voice_exempt_action(
            interaction.guild, interaction.user.id, "add",
            {"start": start_str, "until": end_str, "reason": clean_reason},
        )
    except Exception:
        await interaction.followup.send(
            "❌ 휴가 등록 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
            ephemeral=True
        )
        return

    embed = discord.Embed(
        title="📅 휴가(미접속) 신청",
        description=(
            f"**신청자:** {interaction.user.mention}\n"
            f"**일정:** `{start_str}` ~ `{end_str}`\n"
            f"**사유:** {clean_reason}"
        ),
        color=discord.Color.blue(),
        timestamp=datetime.now(KST)
    )
    embed.set_footer(text="해당 기간 동안 통화 시간 출결 집계에서 자동으로 면제됩니다.")
    await interaction.followup.send(content=interaction.user.mention, embed=embed)

    # #휴가신청 채널이 따로 있고 다른 채널에서 신청했다면 그 채널에도 같은 안내를 남긴다.
    notice_channel = _find_vacation_notice_channel(interaction.guild)
    if notice_channel is not None and getattr(interaction, "channel_id", None) != getattr(notice_channel, "id", None):
        try:
            await notice_channel.send(content=interaction.user.mention, embed=embed)
        except discord.Forbidden:
            pass

@bot.tree.command(name="통화예외등록", description="[관리자 전용] 특정 유저를 지정한 날짜까지 통화 출결 체크에서 예외(면제) 처리합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(유저="출결 예외 대상 멤버", 종료일="예외 인정 종료일 (형식: YYYY-MM-DD)", 사유="휴가 및 예외 사유", 시작일="휴가 시작일 (형식: YYYY-MM-DD, 생략하면 오늘)")
async def add_voice_exemption(interaction: discord.Interaction, 유저: discord.Member, 종료일: str, 사유: str, 시작일: Optional[str] = None):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    today_text = datetime.now(KST).strftime("%Y-%m-%d")
    start_text = (시작일 or "").strip() or today_text
    try:
        until_date = datetime.strptime(종료일.strip(), "%Y-%m-%d").date()
        start_date = datetime.strptime(start_text, "%Y-%m-%d").date()
    except ValueError:
        await interaction.followup.send("❌ 날짜 형식이 올바르지 않습니다. 반드시 `YYYY-MM-DD` 형식으로 입력해 주세요. (예: 2026-11-20)", ephemeral=True)
        return

    if until_date < datetime.now(KST).date():
        await interaction.followup.send("❌ 종료일은 오늘 또는 미래 날짜여야 합니다.", ephemeral=True)
        return

    if until_date < start_date:
        await interaction.followup.send("❌ 종료일은 시작일과 같거나 이후 날짜여야 합니다.", ephemeral=True)
        return

    payload = {"start": start_text, "until": 종료일.strip(), "reason": 사유.strip()}
    await log_voice_exempt_action(interaction.guild, 유저.id, "add", payload)

    vacation_days = (until_date - start_date).days + 1
    embed = discord.Embed(
        title="🏖️ [통화 출결 예외(휴가) 등록 완료]",
        description=f"{유저.mention} 님이 **{start_text} ~ {종료일.strip()}** ({vacation_days}일) 동안 통화 출결 집계 및 미달자 태그에서 제외됩니다.",
        color=discord.Color.teal()
    )
    embed.add_field(name="휴가 기간", value=f"`{start_text}` ~ `{종료일.strip()}` ({vacation_days}일)", inline=True)
    embed.add_field(name="주간 목표 반영", value=f"이번 주 휴가 {vacation_days}일만큼 자동 차감 (7일이면 전액 면제)", inline=True)
    embed.add_field(name="등록 사유", value=사유.strip(), inline=False)
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="통화예외해제", description="[관리자 전용] 등록된 통화 출결 예외(휴가)를 즉시 해제합니다.")
@app_commands.default_permissions(administrator=True)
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
@app_commands.default_permissions(administrator=True)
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
        color=discord.Color.teal()
    )
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="인증관리채널설정", description="[관리자 전용] 유저들의 인증 신청서와 인증 완료 알림이 도착할 관리자 채널을 설정합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(채널="신청서 검토 및 완료 알림이 올라올 관리자 비공개 텍스트 채널")
async def set_verify_admin_channel(interaction: discord.Interaction, 채널: discord.TextChannel):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    await log_verify_admin_config(interaction.guild, 채널.id)
    await interaction.response.send_message(f"✅ 앞으로 유저들의 인증 신청서와 인증 완료 메시지가 {채널.mention} 채널로 도착합니다!", ephemeral=True)

@bot.tree.command(name="환영채널설정", description="[관리자 전용] 새 멤버가 들어왔을 때 환영/인증 안내 메시지가 자동 전송될 채널을 지정합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(채널="환영 안내 메시지가 전송될 텍스트 채널")
async def set_welcome_channel(interaction: discord.Interaction, 채널: discord.TextChannel):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    await log_welcome_config(interaction.guild, 채널.id)
    await interaction.response.send_message(f"✅ 새 멤버 입장 시 {채널.mention} 채널로 환영/인증 메시지가 자동 발송됩니다!", ephemeral=True)

@bot.tree.command(name="인증메시지전송", description="[관리자 전용] 지정한 채널에 환영/인증 안내 메시지를 전송합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(채널="인증 메시지를 보낼 텍스트 채널")
async def send_verification_message(interaction: discord.Interaction, 채널: discord.TextChannel):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    embed = create_welcome_embed(interaction.guild)
    try:
        await 채널.send(embed=embed, view=ApplyView())
        await interaction.response.send_message(f"✅ {채널.mention} 채널에 인증 신청 메시지를 전송했습니다!", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message(f"⚠️ {채널.mention} 채널에 메시지를 보낼 권한이 없습니다.", ephemeral=True)

@bot.tree.command(name="인원수채널설정", description="[관리자 전용] 실시간 전체 이용자 수가 표시될 음성 채널을 지정합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(채널="전체 인원수가 표시될 음성 채널")
async def set_member_counter_channel(interaction: discord.Interaction, 채널: discord.VoiceChannel):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    await log_counter_config(interaction.guild, 채널.id)
    await update_member_counter(interaction.guild)
    await interaction.response.send_message(f"✅ {채널.mention} 채널이 실시간 전체 인원수 카운터(`₍₍👥⁾⁾┇ 전체인원: N명`)로 설정되었습니다!", ephemeral=True)

@bot.tree.command(name="공지미확인", description="[관리자 전용] 공지 채널의 @everyone 공지에 이모지를 안 단 길드원 목록을 확인합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(메시지id="특정 공지 글을 확인할 경우 메시지 ID 입력 (비워두면 본인의 가장 최근 @everyone 공지)")
async def check_notice_reactions(interaction: discord.Interaction, 메시지id: Optional[str] = None):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    guild = interaction.guild
    channel = guild.get_channel(ANNOUNCEMENT_CHANNEL_ID)
    if not channel:
        try:
            channel = await bot.fetch_channel(ANNOUNCEMENT_CHANNEL_ID)
        except Exception as e:
            await interaction.followup.send(f"❌ 공지 채널을 찾을 수 없습니다. ({e})", ephemeral=True)
            return

    target_message: Optional[discord.Message] = None
    if 메시지id:
        try:
            target_message = await channel.fetch_message(int(메시지id.strip()))
        except Exception:
            await interaction.followup.send("❌ 지정한 메시지 ID의 글을 찾을 수 없습니다.", ephemeral=True)
            return
    else:
        async for msg in channel.history(limit=50):
            if msg.author.id == interaction.user.id and ("@everyone" in msg.content or msg.mention_everyone):
                target_message = msg
                break
        if not target_message:
            async for msg in channel.history(limit=50):
                if "@everyone" in msg.content or msg.mention_everyone:
                    target_message = msg
                    break

    if not target_message:
        await interaction.followup.send("❌ 공지 채널에서 `@everyone` 태그가 포함된 공지 글을 찾지 못했습니다.", ephemeral=True)
        return

    reacted_user_ids = set()
    for reaction in target_message.reactions:
        async for u in reaction.users(limit=None):
            reacted_user_ids.add(u.id)

    target_members = [m for m in guild.members if not m.bot and is_target_member(m)]
    unreacted_members = [m for m in target_members if m.id not in reacted_user_ids]

    summary_content = (target_message.content[:40] + "...") if len(target_message.content) > 40 else target_message.content
    msg_link = f"https://discord.com/channels/{guild.id}/{channel.id}/{target_message.id}"

    base_embed = discord.Embed(
        title="📢 [공지 이모지 확인 현황]",
        description=f"🔗 [해당 공지 바로가기]({msg_link})\n📝 **공지 요약:** {summary_content or '(임베드 공지)'}",
        color=discord.Color.orange() if unreacted_members else discord.Color.green()
    )
    base_embed.add_field(name="👥 전체 대상 인원", value=f"{len(target_members)}명", inline=True)
    base_embed.add_field(name="✅ 확인 (이모지 등록)", value=f"{len(target_members) - len(unreacted_members)}명", inline=True)
    base_embed.add_field(name="❌ 미확인 (미반응)", value=f"**{len(unreacted_members)}명**", inline=True)

    if not unreacted_members:
        base_embed.add_field(name="🎉 전원 확인 완료!", value="모든 길드원/수습생이 공지에 이모지를 남겼습니다.", inline=False)
        await interaction.followup.send(embed=base_embed, ephemeral=True)
        return

    mentions = [m.mention for m in unreacted_members]
    chunk_size = 25
    chunks = [mentions[i:i + chunk_size] for i in range(0, len(mentions), chunk_size)]

    if len(chunks) == 1:
        base_embed.add_field(name=f"⚠️ 미반응 멤버 명단 ({len(unreacted_members)}명)", value=" ".join(chunks[0]), inline=False)
        await interaction.followup.send(embed=base_embed, ephemeral=True)
    else:
        view = NoticePaginationView(
            author_id=interaction.user.id,
            base_embed=base_embed,
            chunks=chunks,
            total_unreacted=len(unreacted_members)
        )
        await interaction.followup.send(embed=view.get_current_embed(), view=view, ephemeral=True)

@bot.tree.command(name="사다리", description="현재 통화방에 있는 인원으로 사다리 타기를 진행합니다.")
@app_commands.describe(당첨인원="당첨될 인원수", 당첨항목="당첨 항목 이름 (기본값: 🎉 당첨)", 꽝항목="꽝 항목 이름 (기본값: ❌ 꽝)")
async def ladder_game(interaction: discord.Interaction, 당첨인원: int, 당첨항목: str = "🎉 당첨", 꽝항목: str = "❌ 꽝"):
    await interaction.response.defer()
    win_label = 당첨항목.strip()
    lose_label = 꽝항목.strip()
    if not win_label or not lose_label:
        await interaction.followup.send("❌ 항목 이름을 비워둘 수 없습니다.", ephemeral=True)
        return
    if win_label == lose_label:
        await interaction.followup.send("❌ **당첨 항목**과 **꽝 항목** 이름을 서로 다르게 입력해 주세요!", ephemeral=True)
        return
    if not interaction.user.voice or not interaction.user.voice.channel:
        await interaction.followup.send("❌ 먼저 음성 채널(통화방)에 접속한 뒤 사용해 주세요!", ephemeral=True)
        return

    voice_channel = interaction.user.voice.channel
    players = [m.display_name for m in voice_channel.members if not m.bot]
    total_count = len(players)
    if total_count < 2:
        await interaction.followup.send("❌ 통화방에 최소 2명 이상 있어야 합니다.", ephemeral=True)
        return
    if 당첨인원 <= 0 or 당첨인원 >= total_count:
        await interaction.followup.send(f"❌ 당첨 인원은 1명 이상 {total_count - 1}명 이하여야 합니다.", ephemeral=True)
        return

    lose_count = total_count - 당첨인원
    winner_flags = [True] * 당첨인원 + [False] * lose_count
    random.shuffle(winner_flags)

    result_lines = []
    winners = []
    for player, is_winner in zip(players, winner_flags):
        if is_winner:
            result_lines.append(f"👑 **{player}** ➔ **{win_label}**")
            winners.append(player)
        else:
            result_lines.append(f"👤 {player} ➔ {lose_label}")

    embed = discord.Embed(title=f"🪜 [{voice_channel.name}] 사다리 타기 결과", description="\n".join(result_lines), color=discord.Color.purple())
    embed.add_field(name="🏆 최종 당첨자", value=", ".join(winners), inline=False)
    await interaction.followup.send(embed=embed)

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
    if target.id in VOICE_ACTIVE_SESSIONS:
        sess = VOICE_ACTIVE_SESSIONS[target.id]
        if sess["active"] and sess["start_time"]:
            cur_live_diff = int((now - sess["start_time"]).total_seconds())
            today_sec += cur_live_diff
            current_status = f"🟢 참여 중 (+{format_seconds(cur_live_diff)})"
        else:
            if target.voice and target.voice.channel:
                if is_afk_channel(target.voice.channel):
                    current_status = "⏸️ 잠수방 접속 중 (측정 일시정지)"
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

    embed = discord.Embed(title=f"🎙️ {target.display_name} 님의 통화방 시간표", color=discord.Color.teal())
    embed.add_field(name="📅 오늘 참여 시간", value=f"**{format_seconds(today_sec)}**", inline=True)
    embed.add_field(name="🗓️ 이번 주 총합 (월~오늘)", value=f"**{format_seconds(this_week_sec)}**{goal_note}", inline=True)
    embed.add_field(name="📜 지난주 기록 (월~일)", value=f"**{format_seconds(last_week_sec)}** (기준: 11시간)", inline=True)

    if exempt_info:
        exempt_period = parse_exempt_period(exempt_info)
        if exempt_period:
            ex_start, ex_until = exempt_period
            ex_start_text = str(exempt_info.get("start") or "").strip() or ex_start.strftime("%Y-%m-%d")
            ex_text = f"`{ex_start_text} ~ {ex_until.strftime('%Y-%m-%d')}` 면제 ({exempt_info.get('reason', '')})"
        else:
            ex_text = f"{exempt_info.get('reason', '')}"
        embed.add_field(name="🏖️ 출결 예외 상태", value=ex_text, inline=False)

    if is_late_week_joiner(target, now):
        embed.add_field(
            name="🎙️ 중도 가입 면제",
            value="이번 주 목요일 이후 가입해서 이번 주 주간 통화 미달 경고 대상에서 제외됩니다.",
            inline=False
        )

    embed.add_field(name="📊 이번 주 요일별 상세 기록", value="\n".join(daily_breakdown), inline=False)
    embed.add_field(name="📈 최근 7일 이동 합계", value=f"**{format_seconds(recent_7_sec)}**", inline=True)
    embed.add_field(name="📌 실시간 상태", value=current_status, inline=True)
    embed.set_footer(text="잠수방, 혼자 있는 경우, 헤드셋 끔 상태에서는 시간이 측정되지 않습니다.")
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="통화미달목록", description="[관리자 전용] 오늘 1시간 미달자 또는 이번 주 목표 미달자를 확인합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(구분="확인할 기준 (일일 or 주간)")
@app_commands.choices(구분=[
    app_commands.Choice(name="📅 오늘 1시간 미달자", value="일일"),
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
            if member.id in VOICE_ACTIVE_SESSIONS and VOICE_ACTIVE_SESSIONS[member.id]["active"]:
                spent += int((now - VOICE_ACTIVE_SESSIONS[member.id]["start_time"]).total_seconds())
            if spent < 3600:
                failed_lines.append(f"• {member.mention} ({member.display_name}) : `{format_seconds(spent)}`")
        title = f"📋 오늘 길드 통화방 1시간 미달자 ({len(failed_lines)}명)"
    else:
        current_weekday = now.weekday()
        this_week_days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(current_weekday + 1)]
        for member in target_members:
            # 7일 전체 휴가자와 목요일 이후 중도 가입자는 제외하고, 1~6일 휴가는 차감된 목표로 검사한다.
            if get_vacation_exempt_days(guild.id, member.id, now) >= 7:
                continue
            if is_late_week_joiner(member, now):
                continue
            goal_sec, goal_reason = get_user_weekly_goal(guild.id, member.id, now)
            spent = sum(guild_data.get(d_str, {}).get(str(member.id), 0) for d_str in this_week_days)
            if member.id in VOICE_ACTIVE_SESSIONS and VOICE_ACTIVE_SESSIONS[member.id]["active"]:
                spent += int((now - VOICE_ACTIVE_SESSIONS[member.id]["start_time"]).total_seconds())
            if spent < goal_sec:
                goal_label = format_hours_short(goal_sec)
                reason_tag = f" *[{goal_reason}]*" if goal_reason else ""
                failed_lines.append(f"• {member.mention} ({member.display_name}) : `{format_seconds(spent)}` / {goal_label}{reason_tag}")
        title = f"📊 이번 주 목표 통화시간 미달자 ({len(failed_lines)}명)"

    if not failed_lines:
        await interaction.followup.send("🎉 전원 기준 달성 완료! (휴가자·목요일 이후 중도 가입자 제외) 미달자가 없습니다.", ephemeral=True)
        return

    embed = discord.Embed(title=title, color=discord.Color.red())
    add_chunked_fields(embed, "미달자 목록", failed_lines)
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="통화알림채널설정", description="[관리자 전용] 매주 월요일 자정 주간 정산 브리핑이 전송될 채널을 설정합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(채널="브리핑이 올라갈 텍스트 채널")
async def set_voice_notice_channel(interaction: discord.Interaction, 채널: discord.TextChannel):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    await log_voice_config(interaction.guild, 채널.id)
    await interaction.response.send_message(f"✅ 매주 월요일 자정 주간 미달자 결산 브리핑이 {채널.mention} 채널로 전송됩니다!", ephemeral=True)

@bot.tree.command(name="무기직업선택", description="드롭다운 메뉴로 사용할 무기와 직업을 선택합니다.")
async def select_weapon_and_job(interaction: discord.Interaction):
    embed = discord.Embed(
        title="⚔️ 무기 & 직업 선택",
        description=(
            "아래 드롭다운에서 **무기**와 **직업**을 선택한 뒤\n"
            "**[선택 완료 및 적용]** 버튼을 눌러주세요!\n\n"
            "🏷️ **태그 표기 규칙:**\n"
            "• 직업이 있으면 **[직업]** 태그가 우선 표기됩니다.\n"
            "• 직업이 없거나 **'없음 (전투직)'**을 선택하면 **[무기]** 태그가 표기됩니다."
        ),
        color=discord.Color.blue()
    )
    await interaction.response.send_message(embed=embed, view=LoadoutSelectView(), ephemeral=True)

@bot.tree.command(name="무기직업", description="무기와 직업을 직접 텍스트로 지정합니다.")
@app_commands.describe(무기="선택할 무기 (검, 창, 도끼, 활, 클로, 메이스)", 직업="선택할 직업 (요리사, 대장장이, 낚시꾼, 연금술사, 또는 전투직)")
async def direct_set_loadout(interaction: discord.Interaction, 무기: Optional[str] = None, 직업: Optional[str] = None):
    if not 무기 and not 직업:
        await interaction.response.send_message("❌ 무기나 직업 중 최소 하나를 입력해 주세요!", ephemeral=True)
        return
    if 무기 and 무기 not in WEAPONS:
        await interaction.response.send_message(f"❌ 올바른 무기를 입력해 주세요. (가능: {', '.join(WEAPONS)})", ephemeral=True)
        return
    if 직업 and 직업 not in JOBS and 직업 not in ["전투직", "없음"]:
        await interaction.response.send_message(f"❌ 올바른 직업을 입력해 주세요. (가능: {', '.join(JOBS)}, 전투직)", ephemeral=True)
        return
    await process_loadout_selection(interaction, 무기, 직업)

@bot.tree.command(name="무기직업패널전송", description="[관리자 전용] 채널에 누구나 상시 클릭할 수 있는 무기·직업 선택 버튼 패널을 설치합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(채널="버튼 패널을 고정해 둘 텍스트 채널")
async def send_loadout_panel(interaction: discord.Interaction, 채널: discord.TextChannel):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    embed = discord.Embed(
        title="⚔️ 길드원 무기 & 생활직업 선택",
        description=(
            "아래 버튼을 클릭하면 본인의 **무기/직업 역할과 닉네임 태그**가 즉시 변경됩니다!\n\n"
            "• **🗡️ 파란색 버튼** : 주무기 선택 (`검` · `창` · `도끼` · `활` · `클로` · `메이스`)\n"
            "• **🛠️ 초록색 버튼** : 생활직업 선택 (`요리사` · `대장장이` · `낚시꾼` · `연금술사`)\n"
            "• **⚔️ 회색 버튼** : 생활직업 해제 (`전투직` - 무기 태그가 닉네임에 표시됨)"
        ),
        color=0x800020
    )
    if interaction.guild.icon:
        embed.set_thumbnail(url=interaction.guild.icon.url)
    embed.set_footer(text="원하는 버튼을 누르면 본인에게만 완료 안내가 표시됩니다.")

    try:
        await 채널.send(embed=embed, view=LoadoutPanelView())
        await interaction.response.send_message(f"✅ {채널.mention} 채널에 무기/직업 상시 선택 버튼 패널을 전송했습니다!", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message(f"⚠️ {채널.mention} 채널에 메시지를 보낼 권한이 없습니다.", ephemeral=True)

@bot.tree.command(name="공지", description="[관리자 전용] 팝업창을 열어 공지사항을 작성합니다.")
@app_commands.default_permissions(administrator=True)
async def create_notice(interaction: discord.Interaction):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 공지를 작성할 수 있습니다.", ephemeral=True)
        return
    await interaction.response.send_modal(NoticeModal())

@bot.tree.command(name="청소", description="[관리자 전용] 지정한 개수만큼 메시지를 삭제합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(개수="삭제할 메시지 개수 (1~100개)")
async def clear_messages(interaction: discord.Interaction, 개수: int):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    if 개수 < 1 or 개수 > 100:
        await interaction.response.send_message("❌ 1~100개 사이로 지정해 주세요.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        deleted = await interaction.channel.purge(limit=개수)
        await interaction.followup.send(f"🧹 메시지 **{len(deleted)}개**를 삭제했습니다.", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("⚠️ 봇에 '메시지 관리' 권한이 없습니다.", ephemeral=True)

@bot.tree.command(name="멤버멘션추출", description="[관리자 전용] 특정 역할을 가진 멤버들의 닉네임을 복사용 텍스트로 출력합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(역할="목록을 추출할 역할")
async def extract_role_mentions(interaction: discord.Interaction, 역할: discord.Role):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    members = [m for m in 역할.members if not m.bot]
    if not members:
        await interaction.response.send_message(f"❌ **{역할.name}** 역할을 가진 유저가 없습니다.", ephemeral=True)
        return
    name_list = "\n".join([m.display_name for m in members])
    msg = f"📋 **{역할.name}** 멤버 닉네임 목록 (총 {len(members)}명):\n\n```text\n{name_list}\n```"
    await interaction.response.send_message(msg, ephemeral=True)

@bot.tree.command(name="경고", description="[관리자 전용] 유저에게 경고를 부여합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(유저="대상 멤버", 사유="경고 사유")
async def warn_user(interaction: discord.Interaction, 유저: discord.Member, 사유: str):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    if 유저.bot:
        await interaction.followup.send("❌ 봇에게는 부여할 수 없습니다.", ephemeral=True)
        return

    now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    warn_entry = {"reason": 사유, "moderator": interaction.user.display_name, "date": now_str}
    try:
        await log_warning_action(interaction.guild, 유저.id, "add", warn_entry)
        warnings = await get_warnings_cached(interaction.guild)
    except Exception:
        await send_error_log(interaction.guild, "경고 부여 오류", traceback.format_exc())
        await interaction.followup.send("⚠️ 경고를 저장하지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return
    count = len(warnings.get(str(유저.id), []))

    embed = discord.Embed(title="⚠️ 경고가 부여되었습니다", description=f"{유저.mention} 님에게 경고가 1회 누적되었습니다.", color=discord.Color.red())
    embed.add_field(name="👤 대상자", value=유저.display_name, inline=True)
    embed.add_field(name="🚨 누적 횟수", value=f"**{count}회**", inline=True)
    embed.add_field(name="📝 사유", value=사유, inline=False)
    try:
        await interaction.channel.send(content=유저.mention, embed=embed)
    except Exception:
        # 채널 공지는 권한 문제로 실패할 수 있다 — 그래도 경고 자체는 저장됐으니 응답은 남긴다.
        await send_error_log(interaction.guild, "경고 공지 오류", traceback.format_exc())
    await interaction.followup.send(f"✅ {유저.display_name} 님에게 경고를 부여했습니다. (누적: {count}회)", ephemeral=True)

@bot.tree.command(name="경고확인", description="경고 내역을 확인합니다.")
@app_commands.describe(유저="조회할 대상 멤버 (비워두면 본인)")
async def check_warnings(interaction: discord.Interaction, 유저: Optional[discord.Member] = None):
    await interaction.response.defer(ephemeral=True)
    target = 유저 if 유저 else interaction.user
    try:
        warnings = await get_warnings_cached(interaction.guild)
    except Exception:
        await send_error_log(interaction.guild, "경고 확인 오류", traceback.format_exc())
        await interaction.followup.send("⚠️ 경고 내역을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return
    records = warnings.get(str(target.id), [])
    count = len(records)
    if count == 0:
        await interaction.followup.send(f"✨ **{target.display_name}** 님은 경고가 없습니다! (0회)", ephemeral=True)
        return
    lines = [f"**{i}.** {r['reason']} *({r['moderator']} • {r['date']})*" for i, r in enumerate(records, 1)]
    embed = discord.Embed(title=f"📋 {target.display_name} 님의 경고 내역", description=f"총 누적: **{count}회**\n\n" + "\n".join(lines), color=discord.Color.orange())
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="경고목록", description="[관리자 전용] 현재 경고를 보유 중인 모든 유저의 목록을 확인합니다.")
@app_commands.default_permissions(administrator=True)
async def show_all_warnings(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    try:
        warnings = await get_warnings_cached(interaction.guild)
    except Exception:
        await send_error_log(interaction.guild, "경고 목록 오류", traceback.format_exc())
        await interaction.followup.send("⚠️ 경고 목록을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return
    active_warns = {uid: recs for uid, recs in warnings.items() if len(recs) > 0}
    if not active_warns:
        await interaction.followup.send("✨ 현재 서버에 경고를 받은 유저가 한 명도 없습니다!", ephemeral=True)
        return
    warn_lines = []
    for uid, records in active_warns.items():
        member = interaction.guild.get_member(int(uid))
        name = member.display_name if member else f"(서버 탈퇴/ID: {uid})"
        warn_lines.append(f"• <@{uid}> (**{name}**) : **{len(records)}회**")
    embed = discord.Embed(title="🚨 [관리자] 서버 경고 누적 유저 목록", description=f"총 **{len(warn_lines)}명**의 유저가 경고를 보유 중입니다.\n\n" + "\n".join(warn_lines), color=discord.Color.red())
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="경고차감", description="[관리자 전용] 경고를 차감합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(유저="대상 멤버", 개수="차감할 개수 (1 이상)")
async def remove_warn(interaction: discord.Interaction, 유저: discord.Member, 개수: Optional[int] = 1):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    count_to_deduct = 개수 if 개수 is not None else 1
    if count_to_deduct <= 0:
        await interaction.followup.send("❌ 차감할 개수는 **1 이상**의 양수여야 합니다.", ephemeral=True)
        return
    try:
        warnings = await get_warnings_cached(interaction.guild)
    except Exception:
        await send_error_log(interaction.guild, "경고 차감 오류", traceback.format_exc())
        await interaction.followup.send("⚠️ 경고 내역을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return
    u_id = str(유저.id)
    if u_id not in warnings or len(warnings[u_id]) == 0:
        await interaction.followup.send("❌ 차감할 경고가 없습니다.", ephemeral=True)
        return
    deduct = min(count_to_deduct, len(warnings[u_id]))
    # 캐시는 로그를 남기는 순간 함께 줄어들므로, 남는 개수는 미리 계산해 둔다.
    new_count = len(warnings[u_id]) - deduct
    try:
        await log_warning_action(interaction.guild, 유저.id, "remove", {"count": deduct})
    except Exception:
        await send_error_log(interaction.guild, "경고 차감 오류", traceback.format_exc())
        await interaction.followup.send("⚠️ 경고 차감을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return
    await interaction.followup.send(f"✅ **{유저.display_name}** 님의 경고가 **{deduct}회** 차감되었습니다. (현재: **{new_count}회**)", ephemeral=True)

@bot.tree.command(name="경고초기화", description="[관리자 전용] 경고를 초기화합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(유저="대상 멤버")
async def clear_warn(interaction: discord.Interaction, 유저: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    await log_warning_action(interaction.guild, 유저.id, "clear", {})
    await interaction.followup.send(f"🧹 **{유저.display_name}** 님의 모든 경고가 초기화되었습니다.", ephemeral=True)

# 🍽️ [밥추천 명령어]
@bot.tree.command(name="밥추천", description="카테고리별 또는 전체 메뉴 중에서 오늘 먹을 밥을 추천합니다.")
@app_commands.describe(카테고리="원하는 음식 카테고리 (비워두면 전체에서 랜덤 추천)")
@app_commands.choices(카테고리=[
    app_commands.Choice(name="🎲 전체 랜덤", value="전체"),
    app_commands.Choice(name="🍚 한식", value="한식"),
    app_commands.Choice(name="🥢 중식", value="중식"),
    app_commands.Choice(name="🍣 일식", value="일식"),
    app_commands.Choice(name="🍝 양식", value="양식"),
    app_commands.Choice(name="🍢 분식/야식", value="분식/야식"),
    app_commands.Choice(name="🍲 국밥/찌개", value="국밥/찌개"),
    app_commands.Choice(name="🍜 면요리", value="면요리"),
    app_commands.Choice(name="🥪 카페/간단식", value="카페/간단식"),
])
async def recommend_meal(interaction: discord.Interaction, 카테고리: Optional[app_commands.Choice[str]] = None):
    selected_cat = 카테고리.value if 카테고리 else "전체"

    if selected_cat == "전체":
        pool = []
        for cat_name, items in MEAL_MENU_LIST.items():
            for menu in items:
                pool.append((cat_name, menu))
        chosen_cat, chosen_menu = random.choice(pool)
        alt_menus = random.sample(
            [m for m in MEAL_MENU_LIST[chosen_cat] if m != chosen_menu],
            k=min(3, len(MEAL_MENU_LIST[chosen_cat]) - 1)
        )
    else:
        items = MEAL_MENU_LIST[selected_cat]
        chosen_cat = selected_cat
        chosen_menu = random.choice(items)
        alt_menus = random.sample(
            [m for m in items if m != chosen_menu],
            k=min(3, len(items) - 1)
        )

    embed = discord.Embed(
        title="🍽️ 오늘의 밥 추천!",
        description=f"**{chosen_menu}** 어떠신가요?",
        color=discord.Color.orange(),
        timestamp=datetime.now(KST)
    )
    embed.add_field(name="카테고리", value=f"`{chosen_cat}`", inline=True)
    embed.add_field(name="다른 후보", value=", ".join(f"`{m}`" for m in alt_menus) if alt_menus else "없음", inline=True)
    embed.set_footer(text=f"요청자: {interaction.user.display_name} • 총 {sum(len(v) for v in MEAL_MENU_LIST.values())}개 메뉴 등록됨")
    await interaction.response.send_message(embed=embed)

KOREA_CITY_COORDS = {
    "서울": (37.5665, 126.9780, "대한민국 서울"),
    "부산": (35.1796, 129.0756, "대한민국 부산"),
    "인천": (37.4563, 126.7052, "대한민국 인천"),
    "대구": (35.8714, 128.6014, "대한민국 대구"),
    "대전": (36.3504, 127.3845, "대한민국 대전"),
    "광주": (35.1595, 126.8526, "대한민국 광주"),
    "울산": (35.5384, 129.3114, "대한민국 울산"),
    "세종": (36.4800, 127.2890, "대한민국 세종"),
    "제주": (33.4996, 126.5312, "대한민국 제주"),
    "수원": (37.2636, 127.0286, "대한민국 경기 수원"),
    "성남": (37.4200, 127.1267, "대한민국 경기 성남"),
    "고양": (37.6584, 126.8320, "대한민국 경기 고양"),
    "용인": (37.2411, 127.1776, "대한민국 경기 용인"),
    "부천": (37.5034, 126.7660, "대한민국 경기 부천"),
    "안산": (37.3219, 126.8309, "대한민국 경기 안산"),
    "안양": (37.3943, 126.9568, "대한민국 경기 안양"),
    "남양주": (37.6360, 127.2165, "대한민국 경기 남양주"),
    "화성": (37.1995, 126.8312, "대한민국 경기 화성"),
    "평택": (36.9921, 127.1129, "대한민국 경기 평택"),
    "의정부": (37.7381, 127.0337, "대한민국 경기 의정부"),
    "파주": (37.7599, 126.7802, "대한민국 경기 파주"),
    "김포": (37.6152, 126.7156, "대한민국 경기 김포"),
    "청주": (36.6424, 127.4890, "대한민국 충북 청주"),
    "충주": (36.9910, 127.9259, "대한민국 충북 충주"),
    "천안": (36.8151, 127.1139, "대한민국 충남 천안"),
    "아산": (36.7898, 127.0018, "대한민국 충남 아산"),
    "전주": (35.8242, 127.1480, "대한민국 전북 전주"),
    "익산": (35.9483, 126.9576, "대한민국 전북 익산"),
    "군산": (35.9677, 126.7366, "대한민국 전북 군산"),
    "목포": (34.8118, 126.3922, "대한민국 전남 목포"),
    "여수": (34.7604, 127.6622, "대한민국 전남 여수"),
    "순천": (34.9507, 127.4872, "대한민국 전남 순천"),
    "포항": (36.0190, 129.3435, "대한민국 경북 포항"),
    "구미": (36.1195, 128.3446, "대한민국 경북 구미"),
    "경주": (35.8562, 129.2247, "대한민국 경북 경주"),
    "창원": (35.2281, 128.6811, "대한민국 경남 창원"),
    "김해": (35.2285, 128.8894, "대한민국 경남 김해"),
    "진주": (35.1800, 128.1076, "대한민국 경남 진주"),
    "양산": (35.3350, 129.0372, "대한민국 경남 양산"),
    "춘천": (37.8813, 127.7298, "대한민국 강원 춘천"),
    "원주": (37.3422, 127.9202, "대한민국 강원 원주"),
    "강릉": (37.7519, 128.8761, "대한민국 강원 강릉"),
    "속초": (38.2070, 128.5918, "대한민국 강원 속초"),
    "서귀포": (33.2541, 126.5601, "대한민국 제주 서귀포"),
}

@bot.tree.command(name="날씨", description="입력한 지역의 현재 날씨 정보를 조회합니다.")
@app_commands.describe(지역="날씨를 확인할 도시/지역 이름 (예: 서울, 부산, 광주)")
async def check_weather(interaction: discord.Interaction, 지역: str):
    await interaction.response.defer()
    raw_city = 지역.strip()
    if not raw_city:
        await interaction.followup.send("❌ 지역 이름을 입력해 주세요.", ephemeral=True)
        return

    cleaned = raw_city.replace("특별시", "").replace("광역시", "").replace("특별자치시", "").replace("특별자치도", "").strip()
    if cleaned.endswith("시") and len(cleaned) >= 3:
        cleaned = cleaned[:-1]

    try:
        async with aiohttp.ClientSession() as session:
            if cleaned in KOREA_CITY_COORDS:
                lat, lon, display_title = KOREA_CITY_COORDS[cleaned]
            else:
                geo_url = "https://geocoding-api.open-meteo.com/v1/search"
                geo_params = {"name": cleaned or raw_city, "count": 5, "language": "ko", "format": "json"}
                async with session.get(geo_url, params=geo_params, timeout=10) as geo_resp:
                    if geo_resp.status != 200:
                        await interaction.followup.send(f"⚠️ 지역 검색 중 오류가 발생했습니다. (상태 코드: `{geo_resp.status}`)")
                        return
                    geo_data = await geo_resp.json()

                results = geo_data.get("results") or []
                if not results:
                    await interaction.followup.send(f"❌ **`{raw_city}`** 지역을 찾을 수 없습니다. (예: `서울`, `부산`, `광주`, `대구`, `수원`)")
                    return

                place = results[0]
                lat = place["latitude"]
                lon = place["longitude"]
                place_name = place.get("name") or raw_city
                admin1 = place.get("admin1") or ""
                country = place.get("country") or ""
                parts = list(dict.fromkeys(p for p in [country, admin1, place_name] if p))
                display_title = " ".join(parts)

            weather_url = "https://api.open-meteo.com/v1/forecast"
            weather_params = {
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
                "timezone": "Asia/Seoul",
            }
            async with session.get(weather_url, params=weather_params, timeout=10) as resp:
                if resp.status != 200:
                    await interaction.followup.send(f"⚠️ 날씨 정보를 불러오는 중 오류가 발생했습니다. (상태 코드: `{resp.status}`)")
                    return
                data = await resp.json()

        current = data.get("current") or {}
        w_code = int(current.get("weather_code", -1))
        weather_desc = WEATHER_CODE_MAP.get(w_code, f"기상 코드 {w_code}")
        temp = current.get("temperature_2m")
        feels_like = current.get("apparent_temperature")
        humidity = current.get("relative_humidity_2m")
        wind_speed = current.get("wind_speed_10m")

        embed = discord.Embed(
            title=f"🌤️ [{display_title or raw_city}] 현재 날씨",
            description=f"**{weather_desc}**",
            color=discord.Color.teal(),
            timestamp=datetime.now(KST)
        )
        if temp is not None:
            embed.add_field(name="🌡️ 현재 기온", value=f"**{float(temp):.1f}°C**", inline=True)
        if feels_like is not None:
            embed.add_field(name="🤒 체감 온도", value=f"**{float(feels_like):.1f}°C**", inline=True)
        if humidity is not None:
            embed.add_field(name="💧 습도", value=f"**{humidity}%**", inline=True)
        if wind_speed is not None:
            embed.add_field(name="💨 풍속", value=f"**{float(wind_speed):.1f} m/s**", inline=True)
        embed.set_footer(text=f"요청자: {interaction.user.display_name} • Open-Meteo")
        await interaction.followup.send(embed=embed)
    except Exception as e:
        await interaction.followup.send(f"❌ 날씨 조회 중 예외가 발생했습니다: `{e}`")

# 📒 [대여 장부 명령어 4종]
@bot.tree.command(name="장부등록", description="빌려준 사람과 빌린 사람을 지정하여 대여 장부에 기록합니다.")
@app_commands.describe(
    빌려준사람="아이템이나 재화를 빌려준 멤버",
    빌린사람="아이템이나 재화를 빌린(갚아야 할) 멤버",
    품목="대여한 품목 또는 금액 (예: 500만 골드, 전설 도끼 1개)",
    메모="상환 기한이나 추가 메모 (선택)"
)
async def add_ledger_entry(interaction: discord.Interaction, 빌려준사람: discord.Member, 빌린사람: discord.Member, 품목: str, 메모: Optional[str] = ""):
    await interaction.response.defer()
    guild = interaction.guild
    if guild is None:
        await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if guild.id not in LEDGER_RECORDS:
        await fetch_database_from_channel(guild)

    ledger_map = LEDGER_RECORDS.get(guild.id, {}) or {}
    try:
        max_id = max([int(k) for k in ledger_map.keys()] or [0])
    except (TypeError, ValueError):
        max_id = 0
    lid = max(LEDGER_NEXT_ID.get(guild.id, 1), max_id + 1)
    now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")

    payload = {
        "id": lid,
        "lender_id": str(빌려준사람.id),
        "lender_name": 빌려준사람.display_name,
        "borrower_id": str(빌린사람.id),
        "borrower_name": 빌린사람.display_name,
        "item": 품목.strip(),
        "memo": (메모 or "").strip(),
        "date": now_str,
        "author_id": str(interaction.user.id)
    }
    await log_ledger_action(guild, "add", payload)
    LEDGER_NEXT_ID[guild.id] = lid + 1

    embed = discord.Embed(
        title=f"📒 [대여 장부 #{lid}] 신규 등록",
        color=discord.Color.gold()
    )
    embed.add_field(name="📤 빌려준 사람", value=f"{빌려준사람.mention} (`{빌려준사람.display_name}`)", inline=True)
    embed.add_field(name="📥 빌린 사람", value=f"{빌린사람.mention} (`{빌린사람.display_name}`)", inline=True)
    embed.add_field(name="📦 대여 품목 / 금액", value=f"**{품목.strip()}**", inline=False)
    if 메모 and 메모.strip():
        embed.add_field(name="📝 메모 / 기한", value=메모.strip(), inline=False)
    embed.add_field(name="📅 등록 일시", value=f"{now_str} (작성: {interaction.user.display_name})", inline=False)
    embed.set_footer(text=f"LEDGER_ID:{lid}")

    await interaction.followup.send(
        content=f"{빌려준사람.mention} ➔ {빌린사람.mention}",
        embed=embed,
        view=LedgerDoneView()
    )

@bot.tree.command(name="장부목록", description="현재 대여 장부 내역을 조회합니다. (특정 유저 지정 시 빌려준/빌린 내역 분리 조회)")
@app_commands.describe(
    유저="특정 멤버와 관련된 장부만 조회할 경우 선택 (비워두면 전체 조회)",
    완료포함="이미 상환 완료된 내역까지 함께 볼지 여부 (기본: 미상환만 표시)"
)
async def list_ledger_entries(interaction: discord.Interaction, 유저: Optional[discord.Member] = None, 완료포함: Optional[bool] = False):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    if guild is None:
        await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if guild.id not in LEDGER_RECORDS:
        await fetch_database_from_channel(guild)

    records = list(LEDGER_RECORDS.get(guild.id, {}).values())
    if not 완료포함:
        records = [r for r in records if r.get("status") == "active"]

    records.sort(key=lambda r: int(r["id"]), reverse=True)

    if 유저:
        u_str = str(유저.id)
        lent_lines = []
        borrowed_lines = []
        for r in records:
            badge = "✅완료" if r.get("status") == "done" else "⏳미상환"
            memo_tag = f" *({r['memo']})*" if r.get("memo") else ""
            if r.get("lender_id") == u_str:
                lent_lines.append(f"• **`#{r['id']}`** [{badge}] ➔ <@{r['borrower_id']}> : **{r['item']}**{memo_tag} (`{r['date'][:10]}`)")
            if r.get("borrower_id") == u_str:
                borrowed_lines.append(f"• **`#{r['id']}`** [{badge}] ⬅ <@{r['lender_id']}> : **{r['item']}**{memo_tag} (`{r['date'][:10]}`)")

        embed = discord.Embed(
            title=f"📒 {유저.display_name} 님의 대여 장부 현황",
            color=discord.Color.gold()
        )
        embed.add_field(
            name=f"📤 빌려준 내역 (받을 것: {len(lent_lines)}건)",
            value="\n".join(lent_lines[:20]) if lent_lines else "내역 없음",
            inline=False
        )
        embed.add_field(
            name=f"📥 빌린 내역 (갚을 것: {len(borrowed_lines)}건)",
            value="\n".join(borrowed_lines[:20]) if borrowed_lines else "내역 없음",
            inline=False
        )
        await interaction.followup.send(embed=embed, ephemeral=True)
        return

    if not records:
        await interaction.followup.send("✨ 현재 미상환 대여 장부 내역이 없습니다!", ephemeral=True)
        return

    lines = []
    for r in records[:40]:
        badge = "✅" if r.get("status") == "done" else "⏳"
        memo_tag = f" *({r['memo']})*" if r.get("memo") else ""
        lines.append(f"{badge} **`#{r['id']}`** <@{r['lender_id']}> ➔ <@{r['borrower_id']}> : **{r['item']}**{memo_tag} (`{r['date'][:10]}`)")

    embed = discord.Embed(
        title=f"📒 길드 대여 장부 목록 ({'전체' if 완료포함 else '미상환'} 총 {len(records)}건)",
        color=discord.Color.gold()
    )
    add_chunked_fields(embed, "장부 내역 (📤빌려준사람 ➔ 📥빌린사람)", lines)
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="장부완료", description="장부 번호를 입력하여 대여 내역을 상환 완료 처리합니다.")
@app_commands.describe(번호="상환 완료할 장부 번호 (예: 1)")
async def complete_ledger_entry(interaction: discord.Interaction, 번호: int):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    if guild is None:
        await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if guild.id not in LEDGER_RECORDS:
        await fetch_database_from_channel(guild)

    rec = LEDGER_RECORDS.get(guild.id, {}).get(번호)
    if not rec:
        await interaction.followup.send(f"❌ `#{번호}`번 장부 내역을 찾을 수 없습니다.", ephemeral=True)
        return

    if rec.get("status") == "done":
        await interaction.followup.send(f"⚠️ `#{번호}`번 장부는 이미 상환 완료 상태입니다.", ephemeral=True)
        return

    uid_str = str(interaction.user.id)
    if not (
        is_admin_or_mod(interaction)
        or uid_str == str(rec.get("lender_id", ""))
        or uid_str == str(rec.get("author_id", ""))
    ):
        await interaction.followup.send("❌ **빌려준 사람 본인**, **등록자**, 또는 **관리진**만 상환 완료 처리를 할 수 있습니다!", ephemeral=True)
        return

    now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    try:
        await log_ledger_action(guild, "done", {"id": 번호, "date": now_str})
    except Exception:
        await send_error_log(guild, "complete_ledger_entry log_ledger_action", traceback.format_exc())
        await interaction.followup.send("❌ 장부 DB 로그를 남기지 못해 상환 완료 처리를 하지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return
    await interaction.followup.send(f"✅ 장부 **`#{번호}`**번 (<@{rec['lender_id']}> ➔ <@{rec['borrower_id']}> : **{rec['item']}**) 내역이 **상환 완료** 처리되었습니다!", ephemeral=True)

@bot.tree.command(name="장부삭제", description="잘못 등록된 장부 내역을 삭제합니다.")
@app_commands.describe(번호="삭제할 장부 번호 (예: 1)")
async def delete_ledger_entry(interaction: discord.Interaction, 번호: int):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    if guild is None:
        await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if guild.id not in LEDGER_RECORDS:
        await fetch_database_from_channel(guild)

    rec = LEDGER_RECORDS.get(guild.id, {}).get(번호)
    if not rec:
        await interaction.followup.send(f"❌ `#{번호}`번 장부 내역을 찾을 수 없습니다.", ephemeral=True)
        return

    uid_str = str(interaction.user.id)
    if not (
        is_admin_or_mod(interaction)
        or uid_str == str(rec.get("lender_id", ""))
        or uid_str == str(rec.get("author_id", ""))
    ):
        await interaction.followup.send("❌ **빌려준 사람 본인**, **등록자**, 또는 **관리진**만 장부를 삭제할 수 있습니다!", ephemeral=True)
        return

    try:
        await log_ledger_action(guild, "delete", {"id": 번호})
    except Exception:
        await send_error_log(guild, "delete_ledger_entry log_ledger_action", traceback.format_exc())
        await interaction.followup.send("❌ 장부 DB 로그를 남기지 못해 장부를 삭제하지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return
    await interaction.followup.send(f"🗑️ 장부 **`#{번호}`**번 내역이 삭제되었습니다.", ephemeral=True)

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    err_text = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    await send_error_log(interaction.guild, f"Command Error: /{interaction.command.name if interaction.command else 'Unknown'}", err_text)
    msg = f"❌ 명령어 실행 중 오류가 발생했습니다: `{error}`"
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)

@bot.command(name="동기화")
@commands.has_permissions(administrator=True)
async def manual_sync(ctx):
    try:
        ctx.bot.tree.copy_global_to(guild=ctx.guild)
        synced = await ctx.bot.tree.sync(guild=ctx.guild)
        _, v_records = await fetch_database_from_channel(ctx.guild)
        VOICE_DAILY_CACHE[ctx.guild.id] = v_records
        await ctx.send(f"✅ 이 서버에 **{len(synced)}개**의 슬래시 명령어를 등록했습니다! 디스코드 새로고침(Ctrl+R) 후 확인해 보세요.")
    except Exception as e:
        await ctx.send(f"❌ 동기화 실패: {e}")

@bot.command(name="초기화")
@commands.has_permissions(administrator=True)
async def clean_sync(ctx):
    try:
        await ctx.bot.http.bulk_upsert_global_commands(ctx.bot.user.id, [])
        await ctx.send("🧹 전역에 남아있던 중복 찌꺼기 명령어를 삭제했습니다! 이제 `!동기화`를 입력하세요.")
    except Exception as e:
        await ctx.send(f"❌ 초기화 실패: {e}")

@manual_sync.error
@clean_sync.error
async def sync_permission_error(ctx, error):
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("❌ 관리자(Administrator) 권한이 있는 멤버만 이 명령어를 사용할 수 있습니다.")

@bot.event
async def on_ready():
    bot.add_view(LoadoutSelectView())
    bot.add_view(ApplyView())
    bot.add_view(ReviewView())
    bot.add_view(LedgerDoneView())
    bot.add_view(JtcRoomControlView())
    bot.add_view(LoadoutPanelView())
    # ⚔️ 내전 패널·모집 버튼: 재시작해도 custom_id 로 다시 찾을 수 있게 등록해 둔다.
    bot.add_dynamic_items(ScrimRoleButton, RecruitJoinButton, RecruitStandbyButton, RecruitLeaveButton, RecruitCloseButton)

    if not daily_voice_check.is_running():
        daily_voice_check.start()
    if not update_member_counter_loop.is_running():
        update_member_counter_loop.start()

    await asyncio.sleep(2)
    now = datetime.now(KST)

    for guild in bot.guilds:
        try:
            _, v_records = await fetch_database_from_channel(guild)
            VOICE_DAILY_CACHE[guild.id] = v_records
            await update_member_counter(guild)


            for vc in guild.voice_channels:
                if is_afk_channel(vc):
                    continue
                humans = [m for m in vc.members if not m.bot]
                has_enough = len(humans) >= 2
                for m in humans:
                    if is_target_member(m):
                        is_deaf = m.voice.self_deaf or m.voice.deaf if m.voice else False
                        should_track = has_enough and not is_deaf
                        if m.id in VOICE_ACTIVE_SESSIONS:
                            VOICE_ACTIVE_SESSIONS[m.id]["active"] = should_track
                            if should_track and not VOICE_ACTIVE_SESSIONS[m.id].get("start_time"):
                                VOICE_ACTIVE_SESSIONS[m.id]["start_time"] = now
                        else:
                            VOICE_ACTIVE_SESSIONS[m.id] = {
                                "active": should_track,
                                "start_time": now if should_track else None,
                                "guild_id": guild.id
                            }
        except Exception:
            await send_error_log(guild, "on_ready Setup Error", traceback.format_exc())

    # 🔊 재시작 후에도 남아 있는 JTC 임시 통화방을 되찾고, 그 사이 비어 버린 방은 정리한다.
    for guild in bot.guilds:
        try:
            await recover_jtc_rooms(guild)
        except Exception:
            await send_error_log(guild, "on_ready JTC 복원 오류", traceback.format_exc())

    # 🧩 새 슬래시 명령어(내전·파티 모집)가 배포 직후 바로 보이도록 서버 명령어를 한 번 맞춘다.
    #    `!동기화` 와 같은 동작이다(전역 명령어를 이 서버 범위로 복사해 동기화).
    for guild in bot.guilds:
        if GUILD_ID and guild.id != GUILD_ID:
            continue
        try:
            bot.tree.copy_global_to(guild=guild)
            synced = await bot.tree.sync(guild=guild)
            print(f"슬래시 명령어 동기화: {guild.name} {len(synced)}개")
        except Exception:
            await send_error_log(guild, "on_ready 명령어 동기화 오류", traceback.format_exc())

    print(f"로그인 완료: {bot.user.name}")

# =====================================================================
# 🌱 미니앱 전용 API (/miniapp/api/*) — Discord OAuth 없이 공유 토큰으로만 접근
#    - 토큰은 반드시 환경변수 MINIAPP_API_TOKEN (24자 이상)에서 읽는다. 코드에 값을 넣지 않는다.
#    - 봇의 Flask 앱(keep_alive)에서 돌아가므로 asyncio 작업은 봇 이벤트 루프로 넘긴다.
# =====================================================================
MINIAPP_API_ACTOR = "쨈미나이 미니앱 (API)"
MINIAPP_ACTIONS = {
    "notice", "warn_add", "warn_remove", "exempt_add", "exempt_remove",
    "prob_promote", "ledger_add", "ledger_done", "ledger_delete",
}


def _check_miniapp_token() -> bool:
    """Authorization: Bearer <token> 또는 X-Miniapp-Token 헤더를 환경변수 토큰과 비교한다."""
    token = os.getenv("MINIAPP_API_TOKEN", "").strip()
    if len(token) < 24:
        return False
    auth = request.headers.get("Authorization", "")
    provided = auth[7:] if auth.startswith("Bearer ") else request.headers.get("X-Miniapp-Token", "")
    provided = (provided or "").strip()
    if not provided:
        return False
    try:
        return hmac.compare_digest(provided, token)
    except TypeError:
        return False


def _opt_func(name: str):
    """bot.py에 남아 있을 수도, 12/5 정리 때 사라졌을 수도 있는 선택 기능 헬퍼를 안전하게 찾는다."""
    fn = globals().get(name)
    return fn if callable(fn) else None


def _on_bot_loop(coro, timeout: float = 25):
    if not (bot.is_ready() and bot.loop is not None and bot.loop.is_running()):
        raise RuntimeError("디스코드 봇이 아직 준비되지 않았습니다.")
    return asyncio.run_coroutine_threadsafe(coro, bot.loop).result(timeout=timeout)


def _find_guild_member_by_name(guild: discord.Guild, name: str) -> Optional[discord.Member]:
    """미니앱에서 입력한 닉네임으로 길드원을 찾는다 (표시 이름 → 계정 이름 → 부분 일치)."""
    target = (name or "").strip()
    if not target:
        return None
    target_case = target.casefold()
    members = [m for m in guild.members if not m.bot]
    getters = (
        lambda m: m.display_name,
        lambda m: m.name,
        lambda m: getattr(m, "global_name", None) or "",
    )
    for getter in getters:
        for m in members:
            try:
                if getter(m).casefold() == target_case:
                    return m
            except Exception:
                continue
    partial = [m for m in members if target_case in m.display_name.casefold()]
    if len(partial) == 1:
        return partial[0]
    return None


def _miniapp_guild() -> discord.Guild:
    guild = bot.get_guild(GUILD_ID) if GUILD_ID else None
    if guild is None and bot.guilds:
        guild = bot.guilds[0]
    if guild is None:
        raise RuntimeError("대상 Discord 서버를 찾을 수 없습니다.")
    return guild


async def _miniapp_build_snapshot(force_sync: bool = False) -> dict:
    guild = _miniapp_guild()

    if force_sync or guild.id not in VOICE_DAILY_CACHE:
        _, records = await fetch_database_from_channel(guild)
        VOICE_DAILY_CACHE[guild.id] = records
    else:
        records = VOICE_DAILY_CACHE.get(guild.id, {})
    warn_cache = globals().get("WARN_CACHE")
    warnings = warn_cache if isinstance(warn_cache, dict) else {}

    now = datetime.now(KST)
    now_date = now.date()
    cur_weekday = now.weekday()
    monday = now_date - timedelta(days=cur_weekday)
    week_days = [(monday + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
    days_so_far = week_days[:cur_weekday + 1]

    get_goal = _opt_func("get_user_weekly_goal")
    is_exempt_fn = _opt_func("is_voice_exempt")
    is_staff_fn = _opt_func("is_staff_member")
    prob_map = globals().get("PROBATION_ROLE_MAP") or {}
    prob_recs = (globals().get("PROBATION_RECORDS") or {}).get(guild.id, {})
    get_prob_days = _opt_func("get_probation_days")
    get_join = _opt_func("get_member_effective_join_date")
    base_prob_days = 7
    if get_prob_days:
        try:
            base_prob_days = int(get_prob_days(guild.id))
        except Exception:
            base_prob_days = 7

    members = []
    for m in guild.members:
        if m.bot or not is_target_member(m):
            continue
        u_str = str(m.id)

        week_sec = sum(int(records.get(d, {}).get(u_str, 0)) for d in days_so_far)
        sess = VOICE_ACTIVE_SESSIONS.get(m.id)
        if sess and sess.get("active") and sess.get("guild_id") == guild.id and sess.get("start_time"):
            week_sec += max(0, int((now - sess["start_time"]).total_seconds()))

        goal_sec, goal_reason = DEFAULT_WEEKLY_GOAL_SEC, ""
        if get_goal:
            try:
                goal_sec, goal_reason = get_goal(guild.id, m.id, now)
            except Exception:
                goal_sec, goal_reason = DEFAULT_WEEKLY_GOAL_SEC, ""

        ex = None
        if is_exempt_fn:
            try:
                ex = is_exempt_fn(guild.id, m.id)
            except Exception:
                ex = None

        is_staff = False
        if is_staff_fn:
            try:
                is_staff = bool(is_staff_fn(m))
            except Exception:
                is_staff = False

        exempt_desc = ""
        if ex:
            period = f"{ex['start']}~{ex['until']}" if ex.get("start") else f"~{ex['until']}"
            exempt_desc = f"{period} | {ex.get('reason', '')}".strip(" |")
        elif is_staff:
            exempt_desc = "🛡️ 관리진 자동 면제"

        is_probation = any(r.name == "수습생" or "수습" in r.name for r in m.roles)
        prob_desc = ""
        if is_probation and prob_map:
            # 수습 기간 기능이 bot.py에 남아 있는 경우에만 D-day를 계산한다.
            join_dt = monday
            if get_join:
                try:
                    join_dt = get_join(guild.id, m)
                except Exception:
                    join_dt = monday
            elif m.joined_at:
                join_dt = m.joined_at.astimezone(KST).date()
            rec = prob_recs.get(u_str, {}) if isinstance(prob_recs, dict) else {}
            try:
                extra_d = int(rec.get("extra_days", 0) or 0)
            except (TypeError, ValueError):
                extra_d = 0
            total_req = base_prob_days + extra_d
            elapsed_d = (now_date - join_dt).days
            remain_d = total_req - elapsed_d
            ext_note = f" (+{extra_d}일 연장)" if extra_d > 0 else ""
            if remain_d <= 0:
                prob_desc = f"🔔승급대상 ({elapsed_d}/{total_req}일){ext_note}"
            else:
                prob_desc = f"D-{remain_d} ({elapsed_d}/{total_req}일){ext_note}"

        user_warns = warnings.get(u_str, [])
        members.append({
            "id": u_str,
            "name": m.display_name,
            "roles": [r.name for r in m.roles if r.name in TARGET_ROLES],
            "week_sec": int(week_sec),
            "goal_sec": int(goal_sec),
            "goal_reason": goal_reason or "",
            "is_staff": is_staff,
            "is_exempt": bool(ex) or is_staff,
            "is_probation": is_probation,
            "prob_desc": prob_desc,
            "warn_count": len(user_warns) if isinstance(user_warns, list) else 0,
            "exempt_desc": exempt_desc,
            "voice": m.voice.channel.name if m.voice and m.voice.channel else None,
        })
    members.sort(key=lambda x: (x["is_exempt"], -x["week_sec"]))

    ledger_map = (globals().get("LEDGER_RECORDS") or {}).get(guild.id, {})
    ledger = []
    if isinstance(ledger_map, dict):
        ledger = list(ledger_map.values())
        try:
            ledger.sort(key=lambda r: int(r.get("id", 0)), reverse=True)
        except Exception:
            pass

    global_info = VOICE_GLOBAL_GOALS.get(guild.id)
    if global_info and global_info.get("week_start") == get_current_week_monday(now):
        week_goal_sec = int(global_info.get("target_sec") or DEFAULT_WEEKLY_GOAL_SEC)
    else:
        week_goal_sec = DEFAULT_WEEKLY_GOAL_SEC

    return {
        "guild": {"id": str(guild.id), "name": guild.name},
        "members": members,
        "ledger": ledger,
        "week_days": week_days,
        "week_goal_sec": week_goal_sec,
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _find_vacation_notice_channel(guild):
    """#휴가신청 채널을 찾습니다. 없으면 이름에 '휴가'가 들어간 텍스트 채널로 대체합니다."""
    if guild is None:
        return None
    text_channels = [ch for ch in getattr(guild, "text_channels", []) if isinstance(ch, discord.TextChannel)]
    for ch in text_channels:
        if "휴가신청" in ch.name:
            return ch
    for ch in text_channels:
        if "휴가" in ch.name:
            return ch
    return None


async def _miniapp_run_action(action: str, data: dict) -> dict:
    guild = _miniapp_guild()
    now = datetime.now(KST)
    actor = MINIAPP_API_ACTOR

    if action == "ledger_add":
        ledger_records = globals().get("LEDGER_RECORDS")
        log_ledger = _opt_func("log_ledger_action")
        if not isinstance(ledger_records, dict) or log_ledger is None:
            raise ValueError("이 봇에서는 장부 기능이 지원되지 않습니다. (LEDGER_RECORDS/log_ledger_action 없음)")
        if guild.id not in ledger_records:
            await fetch_database_from_channel(guild)
        lender_name = str(data.get("lender_name", "")).strip()
        borrower_name = str(data.get("borrower_name", "")).strip()
        item = str(data.get("item", "")).strip()
        memo = str(data.get("memo", "")).strip()
        if not 1 <= len(lender_name) <= 50:
            raise ValueError("빌려준 사람 이름을 1~50자로 입력하세요.")
        if not 1 <= len(borrower_name) <= 50:
            raise ValueError("빌린 사람 이름을 1~50자로 입력하세요.")
        if not 1 <= len(item) <= 100:
            raise ValueError("품목/금액을 1~100자로 입력하세요.")
        if len(memo) > 200:
            raise ValueError("메모는 200자 이내로 입력하세요.")

        lender = _find_guild_member_by_name(guild, lender_name)
        borrower = _find_guild_member_by_name(guild, borrower_name)

        ledger_map = ledger_records.get(guild.id, {}) or {}
        try:
            max_id = max([int(k) for k in ledger_map.keys()] or [0])
        except (TypeError, ValueError):
            max_id = 0
        lid = max(LEDGER_NEXT_ID.get(guild.id, 1), max_id + 1)

        payload = {
            "id": lid,
            "lender_id": str(lender.id) if lender else "",
            "lender_name": lender.display_name if lender else lender_name,
            "borrower_id": str(borrower.id) if borrower else "",
            "borrower_name": borrower.display_name if borrower else borrower_name,
            "item": item,
            "memo": memo,
            "date": now.strftime("%Y-%m-%d %H:%M"),
            "author_id": "",
        }
        await log_ledger(guild, "add", payload)
        LEDGER_NEXT_ID[guild.id] = lid + 1
        unmatched = [n for n, m in ((lender_name, lender), (borrower_name, borrower)) if m is None]
        message = f"장부 #{lid}번을 등록했습니다. ({payload['lender_name']} ➔ {payload['borrower_name']} : {item})"
        if unmatched:
            message += f" ⚠️ 길드원 명부에서 찾지 못한 이름: {', '.join(unmatched)} (이름만 기록됨)"
        return {"ok": True, "message": message}

    if action in ("ledger_done", "ledger_delete"):
        ledger_records = globals().get("LEDGER_RECORDS")
        log_ledger = _opt_func("log_ledger_action")
        if not isinstance(ledger_records, dict) or log_ledger is None:
            raise ValueError("이 봇에서는 장부 기능이 지원되지 않습니다. (LEDGER_RECORDS/log_ledger_action 없음)")
        if guild.id not in ledger_records:
            await fetch_database_from_channel(guild)
        try:
            lid = int(data.get("ledger_id", 0))
        except (TypeError, ValueError):
            raise ValueError("장부 번호가 올바르지 않습니다.")
        rec = ledger_records.get(guild.id, {}).get(lid)
        if not rec:
            raise ValueError(f"#{lid}번 장부 내역을 찾을 수 없습니다.")
        if action == "ledger_done":
            if rec.get("status") == "done":
                raise ValueError(f"#{lid}번 장부는 이미 상환 완료 상태입니다.")
            await log_ledger(guild, "done", {"id": lid, "date": now.strftime("%Y-%m-%d %H:%M")})
            return {"ok": True, "message": f"장부 #{lid}번이 상환 완료 처리되었습니다."}
        await log_ledger(guild, "delete", {"id": lid})
        return {"ok": True, "message": f"장부 #{lid}번 내역이 삭제되었습니다."}

    if action == "notice":
        title = str(data.get("title", "")).strip()
        content = str(data.get("content", "")).strip()
        everyone = data.get("everyone", False)
        if not isinstance(everyone, bool):
            raise ValueError("멘션 설정이 올바르지 않습니다.")
        if not 1 <= len(title) <= 100 or not 1 <= len(content) <= 1700:
            raise ValueError("공지 제목 1~100자, 내용 1~1700자로 입력하세요.")
        channel = guild.get_channel(ANNOUNCEMENT_CHANNEL_ID)
        if channel is None:
            try:
                channel = await bot.fetch_channel(ANNOUNCEMENT_CHANNEL_ID)
            except Exception:
                channel = None
        if channel is None or not isinstance(channel, discord.TextChannel):
            raise ValueError("공지 채널을 찾지 못했습니다.")
        msg = f"# 📢 [공지] {discord.utils.escape_mentions(title)}\n\n{discord.utils.escape_mentions(content)}"
        if everyone:
            msg += "\n\n@everyone"
        await channel.send(msg, allowed_mentions=discord.AllowedMentions(everyone=everyone, users=False, roles=False))
        return {"ok": True, "message": "공지가 발송되었습니다."}

    try:
        uid = int(data.get("user_id", 0))
    except (TypeError, ValueError):
        raise ValueError("사용자 ID가 올바르지 않습니다.")
    if uid <= 0:
        raise ValueError("사용자 ID가 올바르지 않습니다.")

    member = guild.get_member(uid)
    if member is None:
        try:
            member = await guild.fetch_member(uid)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            member = None
    if member is None or member.bot or not is_target_member(member):
        raise ValueError("관리 대상 길드원이 아닙니다.")

    if action == "warn_add":
        reason = str(data.get("reason", "")).strip()
        if not 1 <= len(reason) <= 250:
            raise ValueError("경고 사유를 1~250자로 입력하세요.")
        log_warn = _opt_func("log_warning_action")
        if log_warn is None:
            raise ValueError("이 봇에서는 경고 기능이 지원되지 않습니다. (log_warning_action 없음)")
        await log_warn(guild, uid, "add", {
            "reason": reason, "moderator": actor, "date": now.strftime("%Y-%m-%d %H:%M")
        })
        return {"ok": True, "message": f"{member.display_name} 님에게 경고를 1회 부여했습니다."}

    if action == "warn_remove":
        log_warn = _opt_func("log_warning_action")
        if log_warn is None:
            raise ValueError("이 봇에서는 경고 기능이 지원되지 않습니다. (log_warning_action 없음)")
        try:
            count = int(data.get("count", 1))
        except (TypeError, ValueError):
            count = 1
        if count < 1:
            raise ValueError("차감할 개수는 1 이상이어야 합니다.")
        warnings = await get_warnings_cached(guild)
        cur_warns = warnings.get(str(uid), [])
        if not cur_warns:
            raise ValueError("현재 차감할 경고가 없습니다.")
        deduct = min(count, len(cur_warns))
        await log_warn(guild, uid, "remove", {"count": deduct})
        return {"ok": True, "message": f"{member.display_name} 님의 경고 {deduct}회를 차감했습니다."}

    if action == "exempt_add":
        log_exempt = _opt_func("log_voice_exempt_action")
        if log_exempt is None:
            raise ValueError("이 봇에서는 휴가(면제) 기능이 지원되지 않습니다. (log_voice_exempt_action 없음)")
        start = str(data.get("start") or now.strftime("%Y-%m-%d")).strip()
        until = str(data.get("until", "")).strip()
        try:
            start_date = datetime.strptime(start, "%Y-%m-%d").date()
            until_date = datetime.strptime(until, "%Y-%m-%d").date()
        except ValueError:
            raise ValueError("시작일과 종료일은 YYYY-MM-DD 형식이어야 합니다.")
        if until_date < start_date or (until_date - start_date).days > 365:
            raise ValueError("종료일은 시작일 이후 365일 이내여야 합니다.")
        reason = str(data.get("reason", "")).strip()
        if not 1 <= len(reason) <= 200:
            raise ValueError("휴가 사유는 1~200자로 입력하세요.")
        await log_exempt(guild, uid, "add", {"start": start, "until": until, "reason": reason})
        notice_channel = _find_vacation_notice_channel(guild)
        if notice_channel is not None:
            try:
                embed = discord.Embed(
                    title="🏖️ [휴가 등록 완료]",
                    description=f"{member.mention} 님의 휴가가 등록되었습니다.",
                    color=discord.Color.teal(),
                )
                embed.add_field(name="기간", value=f"{start} ~ {until}", inline=False)
                embed.add_field(name="사유", value=reason or "-", inline=False)
                await notice_channel.send(
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False),
                )
            except Exception:
                pass
        return {"ok": True, "message": f"{member.display_name} 님의 휴가를 {start}~{until}로 등록했습니다."}

    if action == "exempt_remove":
        log_exempt = _opt_func("log_voice_exempt_action")
        if log_exempt is None:
            raise ValueError("이 봇에서는 휴가(면제) 기능이 지원되지 않습니다. (log_voice_exempt_action 없음)")
        await log_exempt(guild, uid, "remove", {})
        notice_channel = _find_vacation_notice_channel(guild)
        if notice_channel is not None:
            try:
                embed = discord.Embed(
                    title="🏖️ [휴가 해제]",
                    description=f"{member.mention} 님의 휴가가 해제되었습니다.",
                    color=discord.Color.greyple(),
                )
                await notice_channel.send(
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False),
                )
            except Exception:
                pass
        return {"ok": True, "message": f"{member.display_name} 님의 휴가(면제)를 해제했습니다."}

    if action == "prob_promote":
        guild_role = discord.utils.get(guild.roles, name="길드원")
        if guild_role is None:
            raise ValueError("길드원 역할을 찾을 수 없어 승급할 수 없습니다.")
        prob_roles = [r for r in member.roles if r.name == "수습생" or "수습" in r.name]
        if not prob_roles:
            raise ValueError("해당 멤버는 현재 수습생 역할을 가지고 있지 않습니다.")
        for role in prob_roles:
            try:
                await member.remove_roles(role)
            except discord.Forbidden:
                raise ValueError("봇의 역할 순위가 낮아 수습생 역할을 제거할 수 없습니다.")
        try:
            await member.add_roles(guild_role)
        except discord.Forbidden:
            raise ValueError("봇의 역할 순위가 낮아 길드원 역할을 추가할 수 없습니다.")
        log_prob = _opt_func("log_probation_action")
        if log_prob:
            try:
                await log_prob(guild, uid, "promoted")
            except Exception:
                pass
        return {"ok": True, "message": f"{member.display_name} 님을 [길드원]으로 승급했습니다."}

    raise ValueError("지원하지 않는 작업입니다.")


@app.route('/miniapp/api/snapshot', methods=['GET'])
def miniapp_snapshot():
    if not _check_miniapp_token():
        return jsonify(error="미니앱 API 토큰이 올바르지 않습니다."), 401
    if not (bot.is_ready() and bot.loop is not None and bot.loop.is_running()):
        return jsonify(error="디스코드 봇이 아직 준비되지 않았습니다."), 503
    force = request.args.get("sync") == "1"
    try:
        return jsonify(_on_bot_loop(_miniapp_build_snapshot(force_sync=force)))
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 503
    except Exception:
        app.logger.exception('miniapp snapshot failed')
        return jsonify(error="길드 데이터 조회에 실패했습니다. 잠시 후 다시 시도하세요."), 503


@app.route('/miniapp/api/action', methods=['POST'])
def miniapp_action():
    if not _check_miniapp_token():
        return jsonify(error="미니앱 API 토큰이 올바르지 않습니다."), 401
    if not request.is_json:
        return jsonify(error="JSON 요청만 허용됩니다."), 415
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="올바른 JSON 데이터가 아닙니다."), 400
    action = data.get("action")
    if not isinstance(action, str) or action not in MINIAPP_ACTIONS:
        return jsonify(error="지원하지 않는 작업입니다."), 400
    if not (bot.is_ready() and bot.loop is not None and bot.loop.is_running()):
        return jsonify(error="디스코드 봇이 아직 준비되지 않았습니다."), 503
    try:
        return jsonify(_on_bot_loop(_miniapp_run_action(action, data)))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 503
    except Exception:
        app.logger.exception('miniapp action failed')
        return jsonify(error="작업에 실패했습니다. Discord 권한과 서버 로그를 확인하세요."), 503

# --- 🔒 [명령어 전용 채널 제한 & 일반 채팅 자동 삭제] ---
COMMAND_CHANNEL_RULES = {
    "통화시간": 1569704533905383475,
    "경고확인": 1571529725241987232,
    "장부등록": 1572248610614284348,
    "장부목록": 1572248610614284348,
    "장부완료": 1572248610614284348,
    "장부삭제": 1572248610614284348,
}
COMMAND_ONLY_CHANNEL_IDS = {
    1569704533905383475: ["통화시간"],
    1571529725241987232: ["경고확인"],
    1572248610614284348: ["장부등록", "장부목록", "장부완료", "장부삭제"],
}

async def restrict_command_channels(interaction: discord.Interaction) -> bool:
    if not interaction.command:
        return True
    if not interaction.guild:
        return True
    if is_admin_or_mod(interaction):
        return True

    cmd_name = interaction.command.name
    ch_id = interaction.channel_id

    if cmd_name in COMMAND_CHANNEL_RULES:
        req_ch_id = COMMAND_CHANNEL_RULES[cmd_name]
        if ch_id != req_ch_id:
            await interaction.response.send_message(
                f"❌ `/{cmd_name}` 명령어는 <#{req_ch_id}> 채널에서만 사용할 수 있습니다!",
                ephemeral=True
            )
            return False

    if ch_id in COMMAND_ONLY_CHANNEL_IDS:
        allowed_cmds = COMMAND_ONLY_CHANNEL_IDS[ch_id]
        if cmd_name not in allowed_cmds:
            cmd_labels = ", ".join(f"`/{c}`" for c in allowed_cmds)
            await interaction.response.send_message(
                f"❌ 이 채널에서는 {cmd_labels} 명령어만 사용할 수 있습니다!",
                ephemeral=True
            )
            return False

    return True

bot.tree.interaction_check = restrict_command_channels

@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return

    if message.channel.id in COMMAND_ONLY_CHANNEL_IDS:
        perms = message.author.guild_permissions
        is_mod = perms.administrator or perms.manage_guild or perms.moderate_members or perms.kick_members
        if not is_mod:
            try:
                await message.delete()
                allowed_cmds = COMMAND_ONLY_CHANNEL_IDS[message.channel.id]
                cmd_labels = ", ".join(f"`/{c}`" for c in allowed_cmds)
                await message.channel.send(
                    f"{message.author.mention} ❌ 이 채널은 **{cmd_labels} 명령어 전용 채널**입니다. 일반 채팅은 입력할 수 없습니다!",
                    delete_after=4.0
                )
            except discord.Forbidden:
                pass
            return

    await bot.process_commands(message)

# =====================================================================
# ⚒️ 길드원용 대장장이 예약 · 휴가 · 장부 · 관리진 설정 웹사이트 (/guild)
#    - 기존 '/'(헬스체크)와 '/miniapp/api/*' 라우트는 건드리지 않는다.
# =====================================================================
try:
    if guild_web is not None:
        guild_web.init_guild_web(app, bot, globals())
except Exception:
    print('[guild_web] 마운트 실패:', traceback.format_exc())

if __name__ == "__main__":
    keep_alive()
    token = os.getenv("DISCORD_TOKEN")
    bot.run(token)
