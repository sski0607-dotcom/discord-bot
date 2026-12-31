import os
import re
import json
import random
import hmac
import threading
import asyncio
import traceback
import io
import hashlib
import secrets
import time
import weakref
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, TYPE_CHECKING
import aiohttp
from flask import Flask, jsonify, request
import discord
from discord.ext import commands, tasks
from discord import app_commands
from dotenv import load_dotenv
import storage
import subscription as momo_subscription
from features.voice_password_panel import (
    PasswordRoomPanelView,
    ensure_password_room_panel,
)

load_dotenv()
# 쨈미나이봇 전용 기본값 (채널 ID·사이트·백업 켜기). 환경변수에 값이 있으면 그 값이 우선.
from jemini_defaults import apply_jemini_defaults  # noqa: E402
apply_jemini_defaults()
storage.init_db()

# --- 0. 백그라운드 웹 서버 (Render 슬립 방지) ---
app = Flask('')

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


# 디스코드가 잠깐 막혀(429) 로그인에 실패하면 이만큼 기다렸다가 다시 로그인한다. 실패할 때마다 두 배로 늘린다.
LOGIN_RETRY_FIRST_SEC = 60
LOGIN_RETRY_MAX_SEC = 900


def is_temporary_discord_error(exc: BaseException) -> bool:
    """기다리면 풀리는 오류인가? (요청 차단 429, 디스코드 서버 오류, 연결 끊김)"""
    if isinstance(exc, discord.HTTPException):
        return exc.status == 429 or exc.status >= 500
    return isinstance(exc, (OSError, aiohttp.ClientError, asyncio.TimeoutError))


async def start_bot(client, token) -> None:
    """로그인이 될 때까지 간격을 두고 다시 시도한 뒤 연결한다.

    그냥 bot.run() 을 쓰면 켤 때 막힌 경우 사이트만 살아 있고 봇은 꺼진 채로 남는다.
    토큰이 틀린 것처럼 기다려도 풀리지 않는 오류는 그대로 올린다.
    """
    async with client:
        delay = LOGIN_RETRY_FIRST_SEC
        while True:
            try:
                await client.login(token)
                break
            except Exception as exc:
                if not is_temporary_discord_error(exc):
                    raise
                print(f"[쨈미나이] 디스코드 로그인 실패, {delay}초 뒤 다시 시도합니다: {exc}", flush=True)
            # 실패한 로그인이 열어 둔 연결을 닫아야 다음 로그인이 새 연결로 시작한다.
            await client.http.close()
            client.http.connector = discord.utils.MISSING
            await asyncio.sleep(delay)
            delay = min(delay * 2, LOGIN_RETRY_MAX_SEC)
        await client.connect()


def run_bot(token) -> None:
    discord.utils.setup_logging()
    try:
        asyncio.run(start_bot(bot, token))
    except KeyboardInterrupt:
        pass
# -----------------------------------------------

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.voice_states = True

bot = commands.Bot(command_prefix="!", intents=intents)
# GUILD_ID는 길드 전용 웹 API의 기존 호환 설정에만 사용한다. 슬래시 명령어 동기화는 모든 서버에 적용한다.
GUILD_ID = int(os.getenv("GUILD_ID", "0") or 0)
OPENWEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY", "").strip()

# 기존 단일 서버의 Discord 로그 채널을 SQLite로 한 번 이전하기 위한 임시 환경변수.
# 이전이 끝나면 .env에서 LEGACY_WARN_LOG_CHANNEL_ID를 제거해도 된다.
LEGACY_WARN_LOG_CHANNEL_ID = int(os.getenv("LEGACY_WARN_LOG_CHANNEL_ID", "0") or 0)
GUILD_SETTINGS_CACHE: Dict[int, Dict[str, object]] = {}
GUILD_SETTINGS_EXISTING_KEYS: Dict[int, set[str]] = {}


def get_guild_setting(guild_or_id, key: str, default=None):
    guild_id = getattr(guild_or_id, "id", guild_or_id)
    try:
        guild_id = int(guild_id)
    except (TypeError, ValueError):
        return default
    return GUILD_SETTINGS_CACHE.get(guild_id, {}).get(key, default)


def set_guild_setting(guild_id: int, key: str, value):
    storage.set_setting(int(guild_id), key, value)
    GUILD_SETTINGS_CACHE.setdefault(int(guild_id), {})[key] = value


def delete_guild_setting(guild_id: int, key: str):
    storage.delete_setting(int(guild_id), key)
    GUILD_SETTINGS_CACHE.setdefault(int(guild_id), {}).pop(key, None)


def momo_get_subscription(guild_id: int) -> dict:
    """서버별 구독 정보를 가져오며, 신규 서버는 FREE로 초기화한다."""
    return storage.ensure_subscription(int(guild_id))


def momo_effective_plan(guild_id: int) -> str:
    return momo_subscription.effective_plan(momo_get_subscription(guild_id))


def momo_plan_has_feature(guild_id: int, feature_key: str) -> bool:
    """구독 등급 권한 확인용. 기존 momo_feature()의 서버별 ON/OFF와는 별개다."""
    return momo_subscription.has_feature(momo_effective_plan(guild_id), feature_key)


def load_guild_settings(guild: discord.Guild):
    loaded = storage.get_all_settings(guild.id)
    GUILD_SETTINGS_CACHE[guild.id] = loaded
    GUILD_SETTINGS_EXISTING_KEYS[guild.id] = set(loaded)


def sync_setting_maps(guild: discord.Guild):
    mapping = {
        "voice_notice_channel_id": VOICE_NOTICE_CHANNELS,
        "member_counter_channel_id": MEMBER_COUNTER_CHANNELS,
        "welcome_channel_id": WELCOME_CHANNELS,
        "verify_admin_channel_id": VERIFY_ADMIN_CHANNELS,
    }
    for setting_key, cache_map in mapping.items():
        value = get_guild_setting(guild.id, setting_key)
        if value:
            cache_map[guild.id] = int(value)
        else:
            cache_map.pop(guild.id, None)


async def apply_legacy_settings(guild: discord.Guild):
    """기존 DB 채널이 실제로 속한 서버에만 레거시 설정을 가져온다.

    이전용 환경변수는 한 서버에서 가져온 값이므로, 봇이 여러 서버에
    초대되어 있어도 다른 서버에 원본 서버의 채널/역할 ID를 복사하지 않는다.
    """
    if not LEGACY_WARN_LOG_CHANNEL_ID:
        return

    source_channel = guild.get_channel(LEGACY_WARN_LOG_CHANNEL_ID)
    if source_channel is None:
        try:
            source_channel = await bot.fetch_channel(LEGACY_WARN_LOG_CHANNEL_ID)
        except Exception:
            return

    source_guild_id = getattr(getattr(source_channel, "guild", None), "id", None)
    if source_guild_id != guild.id:
        return

    legacy_env = {
        "error_log_channel_id": "LEGACY_WARN_LOG_CHANNEL_ID",
        "member_log_channel_id": "LEGACY_MEMBER_LOG_CHANNEL_ID",
        "announcement_channel_id": "LEGACY_ANNOUNCEMENT_CHANNEL_ID",
        "afk_voice_channel_id": "LEGACY_AFK_VOICE_CHANNEL_ID",
        "jtc_trigger_channel_id": "LEGACY_JTC_TRIGGER_CHANNEL_ID",
        "command_log_channel_id": "LEGACY_COMMAND_LOG_CHANNEL_ID",
    }
    for setting_key, env_key in legacy_env.items():
        raw = (os.getenv(env_key) or "").strip()
        if raw and get_guild_setting(guild.id, setting_key) is None:
            try:
                set_guild_setting(guild.id, setting_key, int(raw))
            except ValueError:
                print(f"[설정 이전] {env_key} 값이 숫자가 아니어서 건너뜁니다.")

    raw_rules = (os.getenv("LEGACY_COMMAND_CHANNEL_RULES") or "").strip()
    if raw_rules and get_guild_setting(guild.id, "command_channel_rules") is None:
        try:
            rules = {str(k): int(v) for k, v in json.loads(raw_rules).items()}
            set_guild_setting(guild.id, "command_channel_rules", rules)
        except (ValueError, TypeError, json.JSONDecodeError):
            print("[설정 이전] LEGACY_COMMAND_CHANNEL_RULES 형식이 올바르지 않습니다.")

    raw_role_names = (os.getenv("LEGACY_TRACKED_ROLE_NAMES") or "").strip()
    if raw_role_names and get_guild_setting(guild.id, "tracked_role_ids") is None:
        names = {name.strip() for name in raw_role_names.split(",") if name.strip()}
        role_ids = [role.id for role in guild.roles if role.name in names]
        if role_ids:
            set_guild_setting(guild.id, "tracked_role_ids", role_ids)

    raw_verification_names = (os.getenv("LEGACY_VERIFICATION_ROLE_NAMES") or "").strip()
    if raw_verification_names and get_guild_setting(guild.id, "verification_role_ids") is None:
        names = {name.strip() for name in raw_verification_names.split(",") if name.strip()}
        role_ids = [role.id for role in guild.roles if role.name in names]
        if role_ids:
            set_guild_setting(guild.id, "verification_role_ids", role_ids)

    raw_approval_names = (os.getenv("LEGACY_APPROVAL_ROLE_NAMES") or "").strip()
    if raw_approval_names and get_guild_setting(guild.id, "approval_role_ids") is None:
        names = {name.strip() for name in raw_approval_names.split(",") if name.strip()}
        role_ids = [role.id for role in guild.roles if role.name in names and not role.is_default() and not role.managed]
        if role_ids:
            set_guild_setting(guild.id, "approval_role_ids", role_ids[:25])

    # 쨈미나이봇은 역할을 이름(길드원·수습생·커뮤니티)과 관리진 낱말로 알아봤다.
    # 모모봇 /설정의 역할 칸이 비어 있으면 같은 규칙으로 한 번 채워 준다. (/설정에서 정한 값은 건드리지 않음)
    def _roles_named(env_key):
        raw = (os.getenv(env_key) or "").strip()
        names = {name.strip() for name in raw.split(",") if name.strip()}
        return [role.id for role in guild.roles
                if role.name in names and not role.is_default() and not role.managed]

    for setting_key, env_key in (
        ("guild_member_role_ids", "LEGACY_GUILD_MEMBER_ROLE_NAMES"),
        ("probation_role_ids", "LEGACY_PROBATION_ROLE_NAMES"),
        ("community_role_ids", "LEGACY_COMMUNITY_ROLE_NAMES"),
    ):
        if get_guild_setting(guild.id, setting_key) is None:
            role_ids = _roles_named(env_key)
            if role_ids:
                set_guild_setting(guild.id, setting_key, role_ids[:25])

    raw_staff_keywords = (os.getenv("LEGACY_STAFF_ROLE_KEYWORDS") or "").strip()
    if raw_staff_keywords and get_guild_setting(guild.id, "staff_role_ids") is None:
        keywords = [word.strip().casefold() for word in raw_staff_keywords.split(",") if word.strip()]
        role_ids = [role.id for role in guild.roles
                    if not role.is_default() and not role.managed
                    and any(word in str(role.name).casefold() for word in keywords)]
        if role_ids:
            set_guild_setting(guild.id, "staff_role_ids", role_ids[:25])


JTC_CREATED_CHANNELS: set[int] = set()
JTC_ROOM_OWNERS: Dict[int, int] = {}

# 한국 표준시(KST)
KST = timezone(timedelta(hours=9))

# 기본 주간 목표 시간 (11시간 = 39600초)
DEFAULT_WEEKLY_GOAL_SEC = 39600

WEEKDAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]

def _configured_role_ids(guild_id: int, key: str) -> set[int]:
    return {int(value) for value in (get_guild_setting(guild_id, key, []) or [])
            if str(value).isdigit()}


def get_tracked_role_ids(guild_id: int) -> set[int]:
    return (_configured_role_ids(guild_id, "guild_member_role_ids")
            | _configured_role_ids(guild_id, "probation_role_ids"))


def is_target_member(member: discord.Member) -> bool:
    return any(role.id in get_tracked_role_ids(member.guild.id) for role in member.roles)


def get_approval_role_ids(guild_id: int) -> set[int]:
    return ((get_tracked_role_ids(guild_id) | _configured_role_ids(guild_id, "community_role_ids"))
            - _configured_role_ids(guild_id, "staff_role_ids"))


def is_momo_admin(member) -> bool:
    """서버별 쨈미나이 관리진과 Discord 관리자/서버 관리 권한을 통합한다."""
    if not isinstance(member, discord.Member) or member.bot:
        return False
    perms = member.guild_permissions
    if member.id == member.guild.owner_id or perms.administrator or perms.manage_guild:
        return True
    staff_ids = _configured_role_ids(member.guild.id, "staff_role_ids")
    return any(role.id in staff_ids and not role.is_default() and not role.managed
               for role in member.roles)


def can_review_verification(member) -> bool:
    return is_momo_admin(member)


def is_verification_role_allowed(guild, role) -> bool:
    if not role or role.is_default() or role.managed or role.id not in get_approval_role_ids(guild.id):
        return False
    dangerous = ("administrator", "manage_guild", "manage_roles", "manage_channels", "manage_webhooks",
                 "kick_members", "ban_members", "moderate_members", "manage_messages", "manage_nicknames",
                 "manage_threads", "manage_events", "mention_everyone", "mute_members", "deafen_members", "move_members")
    if any(getattr(role.permissions, name, False) for name in dangerous):
        return False
    me = guild.me
    return bool(me and me.guild_permissions.manage_roles and role < me.top_role)

def is_self_service_role_allowed(guild, role) -> bool:
    if not role or role.is_default() or role.managed:
        return False
    if any(role.id in _configured_role_ids(guild.id, key) for key in (
        "staff_role_ids", "guild_member_role_ids", "probation_role_ids", "community_role_ids"
    )):
        return False
    dangerous = ("administrator", "manage_guild", "manage_roles", "manage_channels", "manage_webhooks",
                 "kick_members", "ban_members", "moderate_members", "manage_messages", "manage_nicknames",
                 "manage_threads", "manage_events", "mention_everyone", "mute_members", "deafen_members", "move_members")
    return not any(getattr(role.permissions, name, False) for name in dangerous)


MOMO_VERSION = "1.3.0"
# MOMO 테마 색 (보라). 로그 임베드를 뺀 모든 패널·안내 임베드 옆 색.
# 쨈미나이 대표색 (노란색)
MOMO_THEME_COLOR = discord.Color.from_rgb(250, 199, 37)
MOMO_MESSAGE_TEMPLATE_DEFAULTS = {
    "welcome_dm_template": (
        "안녕하세요, {user}님! 👋\n\n"
        "{server} 서버에 가입해 주셔서 감사합니다.\n"
        "서버 공지사항과 이용 규칙을 확인해 주시고, 즐거운 시간 보내시길 바랍니다!\n\n"
        "앞으로 잘 부탁드립니다. 😊"
    ),
    "promotion_dm_template": (
        "🎉 정식 길드원 승급을 축하합니다!\n\n"
        "{user}님, 수습 기간을 성공적으로 마치고 {role}(으)로 승급하셨습니다.\n\n"
        "앞으로도 즐겁게 활동해 주세요! 🎊"
    ),
}
MOMO_MESSAGE_TEMPLATE_LABELS = {
    "welcome_dm_template": "가입 환영 DM",
    "promotion_dm_template": "승급 축하 DM",
}
MOMO_MESSAGE_TEMPLATE_VARIABLES = {
    "user", "mention", "server", "username", "member_count", "role"
}

# 서버별 공개 환영·인증 안내 임베드(환영 채널에 올라가는 메시지) 기본 문구.
# 손대지 않은 서버는 예전 create_welcome_embed 와 같은 제목·본문·푸터를 그대로 만든다.
MOMO_WELCOME_CHANNEL_TEMPLATE_KEY = "welcome_channel_embed_template"
MOMO_WELCOME_CHANNEL_TEMPLATE_DEFAULTS = {
    "title": "{server} | 환영합니다",
    "description": (
        "**{server}에 오신 것을 환영합니다!**\n\n"
        "함께 활동해 주셔서 감사합니다.\n\n"
        "아래 인증 신청 버튼을 눌러 안내에 따라 신청해 주세요.\n"
        "관리자가 신청 내용을 확인한 뒤 역할을 부여합니다."
    ),
    "footer": "{server} | 인증 안내",
}
MOMO_WELCOME_CHANNEL_TEMPLATE_LABELS = {
    "title": "제목",
    "description": "본문",
    "footer": "푸터",
}
MOMO_WELCOME_CHANNEL_TEMPLATE_VARIABLES = {
    "server", "guild", "mention", "user", "username", "member_count", "role"
}
MOMO_WELCOME_CHANNEL_TEMPLATE_LIMITS = {"title": 256, "description": 4000, "footer": 2000}

# 서버별 인증 신청서 추가 질문(3~5번) 설정. 제목·안내·필수·사용·닉네임 반영을 서버별로 저장한다.
MOMO_VERIFICATION_FORM_QUESTION_DEFAULTS = [
    {
        "label": "소속 또는 활동 분야",
        "placeholder": "예: 길드명, 팀명, 커뮤니티",
        "required": True,
        "enabled": True,
        "include_in_nickname": True,
    },
    {
        "label": "추가 질문 4",
        "placeholder": "답변을 입력해 주세요.",
        "required": False,
        "enabled": False,
        "include_in_nickname": False,
    },
    {
        "label": "추가 질문 5",
        "placeholder": "답변을 입력해 주세요.",
        "required": False,
        "enabled": False,
        "include_in_nickname": False,
    },
]


def momo_get_verification_form_questions(guild_id: int) -> List[dict]:
    """서버별 인증 신청서 3~5번 질문을 안전한 기본값과 병합해 반환한다."""
    raw = get_guild_setting(guild_id, "verification_form_questions", None)
    questions = []
    for index, default in enumerate(MOMO_VERIFICATION_FORM_QUESTION_DEFAULTS):
        saved = raw[index] if isinstance(raw, list) and index < len(raw) and isinstance(raw[index], dict) else {}
        label = str(saved.get("label") or default["label"]).strip().replace("\n", " ").replace("\r", " ")[:45] or default["label"]
        placeholder = str(saved.get("placeholder") or default["placeholder"]).strip().replace("\n", " ").replace("\r", " ")[:100] or "답변을 입력해 주세요."
        questions.append({
            "label": label,
            "placeholder": placeholder,
            "required": bool(saved.get("required", default["required"])),
            "enabled": bool(saved.get("enabled", default["enabled"])),
            "include_in_nickname": bool(saved.get("include_in_nickname", default["include_in_nickname"])),
        })
    return questions


def momo_save_verification_form_questions(guild_id: int, questions: List[dict]):
    normalized = []
    for index, default in enumerate(MOMO_VERIFICATION_FORM_QUESTION_DEFAULTS):
        saved = questions[index] if index < len(questions) and isinstance(questions[index], dict) else {}
        normalized.append({
            "label": str(saved.get("label") or default["label"]).strip().replace("\n", " ").replace("\r", " ")[:45] or default["label"],
            "placeholder": str(saved.get("placeholder") or default["placeholder"]).strip().replace("\n", " ").replace("\r", " ")[:100] or "답변을 입력해 주세요.",
            "required": bool(saved.get("required", default["required"])),
            "enabled": bool(saved.get("enabled", default["enabled"])),
            "include_in_nickname": bool(saved.get("include_in_nickname", default["include_in_nickname"])),
        })
    set_guild_setting(guild_id, "verification_form_questions", normalized)


# 서버별 인증 신청서 1·2번(기본 질문) 설정. 손대지 않은 서버는 기존 고정 양식 그대로다.
# 1번은 항상 사용·필수이며, 2번은 끄거나 닉네임 반영에서 뺄 수 있다.
MOMO_VERIFICATION_MAIN_QUESTION_DEFAULTS = [
    {
        "label": "이름 (또는 별명)",
        "placeholder": "예: 쨈",
        "required": True,
        "enabled": True,
        "include_in_nickname": True,
        "max_length": 15,
    },
    {
        "label": "게임 닉네임",
        "placeholder": "예: 게임에서 사용하는 닉네임",
        "required": True,
        "enabled": True,
        "include_in_nickname": True,
        "max_length": 25,
    },
]
VERIFICATION_MAIN_QUESTIONS_KEY = "verification_main_questions"
VERIFICATION_ROLE_PREFIX_KEY = "verification_role_prefix_enabled"


def momo_get_verification_form_main_questions(guild_id: int) -> List[dict]:
    """서버별 인증 신청서 1·2번 질문을 기본값과 병합해 반환한다."""
    raw = get_guild_setting(guild_id, VERIFICATION_MAIN_QUESTIONS_KEY, None)
    questions = []
    for index, default in enumerate(MOMO_VERIFICATION_MAIN_QUESTION_DEFAULTS):
        saved = raw[index] if isinstance(raw, list) and index < len(raw) and isinstance(raw[index], dict) else {}
        label = str(saved.get("label") or default["label"]).strip().replace("\n", " ").replace("\r", " ")[:45] or default["label"]
        placeholder = str(saved.get("placeholder") or default["placeholder"]).strip().replace("\n", " ").replace("\r", " ")[:100] or "답변을 입력해 주세요."
        questions.append({
            "label": label,
            "placeholder": placeholder,
            "required": bool(saved.get("required", default["required"])),
            "enabled": bool(saved.get("enabled", default["enabled"])),
            "include_in_nickname": bool(saved.get("include_in_nickname", default["include_in_nickname"])),
            "max_length": int(default["max_length"]),
        })
    # 안전 장치: 1번 질문은 항상 사용·필수로 남긴다.
    questions[0]["enabled"] = True
    questions[0]["required"] = True
    return questions


def momo_save_verification_form_main_questions(guild_id: int, questions: List[dict]):
    normalized = []
    for index, default in enumerate(MOMO_VERIFICATION_MAIN_QUESTION_DEFAULTS):
        saved = questions[index] if index < len(questions) and isinstance(questions[index], dict) else {}
        normalized.append({
            "label": str(saved.get("label") or default["label"]).strip().replace("\n", " ").replace("\r", " ")[:45] or default["label"],
            "placeholder": str(saved.get("placeholder") or default["placeholder"]).strip().replace("\n", " ").replace("\r", " ")[:100] or "답변을 입력해 주세요.",
            "required": bool(saved.get("required", default["required"])),
            "enabled": bool(saved.get("enabled", default["enabled"])),
            "include_in_nickname": bool(saved.get("include_in_nickname", default["include_in_nickname"])),
        })
    normalized[0]["enabled"] = True
    normalized[0]["required"] = True
    set_guild_setting(guild_id, VERIFICATION_MAIN_QUESTIONS_KEY, normalized)


def momo_verification_role_prefix_enabled(guild_id: int) -> bool:
    """닉네임 앞에 기존 [역할] 접두사를 유지할지 여부(기본 True)."""
    try:
        guild_id = int(guild_id)
    except (TypeError, ValueError):
        return True
    return get_guild_setting(guild_id, VERIFICATION_ROLE_PREFIX_KEY, True) is not False


def set_verification_role_prefix_enabled(guild_id: int, enabled: bool) -> bool:
    value = bool(enabled)
    set_guild_setting(int(guild_id), VERIFICATION_ROLE_PREFIX_KEY, value)
    return value


def momo_get_verification_form_fields(guild_id: int) -> List[dict]:
    """인증 신청서 5개 질문(1·2번 기본 + 3~5번 추가)을 순서대로 반환한다."""
    fields = []
    for index, question in enumerate(momo_get_verification_form_main_questions(guild_id)):
        fields.append({**question, "index": index, "number": index + 1, "kind": "main"})
    for index, question in enumerate(momo_get_verification_form_questions(guild_id)):
        fields.append({**question, "index": index, "number": index + 3, "kind": "extra"})
    return fields


def momo_format_verification_nickname(guild_id: int, answers, display_name: str) -> str:
    """질문별 닉네임 반영·역할 접두사 설정을 반영해 [역할] 이름 / ... (최대 32자)를 만든다."""
    nickname_parts = [
        answer for field, answer in answers
        if answer and field.get("include_in_nickname")
    ]
    if not nickname_parts:
        # 닉네임에 반영할 질문이 하나도 없으면 1번(첫) 응답이라도 이름으로 쓴다.
        nickname_parts = [answer for _, answer in answers if answer][:1] or [display_name]
    prefix = ""
    if momo_verification_role_prefix_enabled(guild_id):
        prefix_match = re.match(r'^(\[.*?\])\s*', display_name)
        prefix = f"{prefix_match.group(1).replace('|', '｜')} " if prefix_match else ""
    return f"{prefix}{' / '.join(nickname_parts)}"[:32]


MOMO_POLICY_DEFAULTS = {
    "member_daily_minutes": 0, "member_weekly_minutes": 660,
    "probation_daily_minutes": 60, "probation_weekly_minutes": 660,
    "probation_days": 7,
}
MOMO_FEATURES = {
    "verification": "인증 신청",
    "welcome": "자동 환영 메시지",
    "jtc": "임시 통화방 생성",
    "member_counter": "인원수 채널 갱신",
    "member_logs": "서버 관리 로그",
    "voice_logs": "통화 로그",
    "chat_logs": "채팅 로그",
    "weekly_report": "주간 결산 자동 전송",
    "probation_alert": "수습 종료 승급 알림",
}


def momo_feature(guild_id, key):
    return get_guild_setting(guild_id, f"feature:{key}", True) is not False


def momo_get_message_template(guild_id: int, template_key: str) -> str:
    default = MOMO_MESSAGE_TEMPLATE_DEFAULTS[template_key]
    saved = get_guild_setting(guild_id, template_key, default)
    return saved if isinstance(saved, str) and saved.strip() else default


def momo_render_message_template(template: str, values: dict) -> str:
    """Replace only supported {variables}; leave unknown braces untouched."""
    return re.sub(
        r"\{([a-z_]+)\}",
        lambda match: str(values.get(match.group(1), match.group(0))),
        template,
    )


def momo_message_values(member: discord.Member, role: Optional[discord.Role] = None) -> dict:
    guild = member.guild
    return {
        "user": member.display_name,
        "mention": member.mention,
        "server": guild.name,
        "username": member.name,
        "member_count": str(guild.member_count or len(guild.members)),
        "role": role.name if role else "",
    }


def momo_get_welcome_channel_template(guild_id: int) -> dict:
    """서버별 공개 환영·인증 안내 임베드 문구(제목·본문·푸터)를 반환한다."""
    defaults = MOMO_WELCOME_CHANNEL_TEMPLATE_DEFAULTS
    raw = get_guild_setting(guild_id, MOMO_WELCOME_CHANNEL_TEMPLATE_KEY, None)
    result = dict(defaults)
    if isinstance(raw, dict):
        for key in ("title", "description"):
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                result[key] = value
        # 푸터는 빈 문자열로 "없음"을 명시할 수 있다.
        footer = raw.get("footer")
        if isinstance(footer, str):
            result["footer"] = footer
    return result


def momo_save_welcome_channel_template(guild_id: int, title: str, description: str, footer: str) -> dict:
    limits = MOMO_WELCOME_CHANNEL_TEMPLATE_LIMITS
    template = {
        "title": str(title).strip()[:limits["title"]],
        "description": str(description).strip()[:limits["description"]],
        "footer": str(footer).strip()[:limits["footer"]],
    }
    set_guild_setting(int(guild_id), MOMO_WELCOME_CHANNEL_TEMPLATE_KEY, template)
    return template


def momo_welcome_channel_values(guild: discord.Guild, member=None) -> dict:
    """공개 환영·인증 안내 문구에 치환할 값들을 만든다."""
    display_name = ""
    mention = ""
    username = ""
    if member is not None:
        display_name = getattr(member, "display_name", "") or getattr(member, "name", "")
        mention = getattr(member, "mention", "")
        username = getattr(member, "name", "")
    members = getattr(guild, "members", None) or []
    member_count = getattr(guild, "member_count", None) or len(members)
    return {
        "server": guild.name,
        "guild": guild.name,
        "mention": mention,
        "user": display_name,
        "username": username,
        "member_count": str(member_count),
        "role": "",
    }


def momo_policy(guild_id):
    raw = get_guild_setting(guild_id, "voice_policy", {}) or {}
    result = dict(MOMO_POLICY_DEFAULTS)
    for key in result:
        try:
            value = int(raw.get(key, result[key]))
            maximum = 365 if key == "probation_days" else (1440 if "daily" in key else 10080)
            minimum = 1 if key == "probation_days" else 0
            if minimum <= value <= maximum:
                result[key] = value
        except (ValueError, TypeError, AttributeError):
            pass
    return result


def momo_is_probation(member):
    return bool(member and any(r.id in _configured_role_ids(member.guild.id, "probation_role_ids") for r in member.roles))


def momo_base_goal(guild_id, user_id, period):
    guild = bot.get_guild(int(guild_id))
    member = guild.get_member(int(user_id)) if guild else None
    kind = "probation" if momo_is_probation(member) else "member"
    return momo_policy(guild_id)[f"{kind}_{period}_minutes"] * 60


def momo_probation_key(user_id):
    return f"probation_record:{int(user_id)}"


def momo_probation_record(guild_id, user_id):
    return get_guild_setting(guild_id, momo_probation_key(user_id))


def momo_start_probation(guild_id, user_id, days=None):
    days = momo_policy(guild_id)["probation_days"] if days is None else days
    today = datetime.now(KST).date()
    record = {"start": today.isoformat(), "end": (today + timedelta(days=days)).isoformat()}
    set_guild_setting(guild_id, momo_probation_key(user_id), record)
    return record


def momo_can_manage_target(actor, target):
    if not can_review_verification(actor) or actor.guild.id != target.guild.id or target.bot:
        return False
    if target.id == target.guild.owner_id:
        return False
    if actor.id == target.guild.owner_id:
        return True
    if can_review_verification(target):
        return False
    return actor.id != target.id


JTC_WAITING_ROOM_KEY = "jtc_waiting_room_channel_id"
JTC_WAITING_ROOM_NAME = "🔐┇통화방대기실"


def get_jtc_waiting_room(guild: discord.Guild) -> Optional[discord.VoiceChannel]:
    raw = get_guild_setting(guild.id, JTC_WAITING_ROOM_KEY)
    if not raw:
        return None
    channel = guild.get_channel(int(raw))
    return channel if isinstance(channel, discord.VoiceChannel) else None


def is_jtc_waiting_room(channel: Optional[discord.VoiceChannel]) -> bool:
    if not channel:
        return False
    raw = get_guild_setting(channel.guild.id, JTC_WAITING_ROOM_KEY)
    return bool(raw and channel.id == int(raw))


def is_afk_channel(channel: Optional[discord.VoiceChannel]) -> bool:
    if not channel:
        return False
    afk_channel_id = get_guild_setting(channel.guild.id, "afk_voice_channel_id")
    if afk_channel_id and channel.id == int(afk_channel_id):
        return True
    if channel.guild.afk_channel and channel.id == channel.guild.afk_channel.id:
        return True
    return False


def is_voice_paused_channel(channel: Optional[discord.VoiceChannel]) -> bool:
    """잠수방과 비밀번호 인증 대기실에서는 길드 통화시간을 집계하지 않는다."""
    return is_afk_channel(channel) or is_jtc_waiting_room(channel)


BROADCAST_VOICE_KEY = "broadcast_voice_channel_id"


def is_broadcast_channel(channel: Optional[discord.VoiceChannel]) -> bool:
    """/설정에서 지정한 방송방인지 확인한다."""
    if not channel:
        return False
    raw = get_guild_setting(channel.guild.id, BROADCAST_VOICE_KEY)
    return bool(raw and channel.id == int(raw))


def should_track_voice(member: discord.Member, channel: discord.VoiceChannel, human_count: int) -> bool:
    """통화시간을 올릴 상태인지 확인한다. 방송방에서는 혼자 있거나 헤드셋을 꺼도 올린다."""
    if is_broadcast_channel(channel):
        return True
    is_deaf = bool(member.voice and (member.voice.self_deaf or member.voice.deaf))
    return human_count >= 2 and not is_deaf


def is_admin_or_mod(interaction: discord.Interaction) -> bool:
    return is_momo_admin(interaction.user)

def is_staff_member(member: discord.Member) -> bool:
    return is_momo_admin(member)

def extract_pure_name(display_name: str) -> str:
    cleaned = re.sub(r'^[\[【].*?[\]】]\s*', '', display_name).strip()
    pure_name = cleaned.split('/')[0].strip()
    return pure_name if pure_name else display_name

def get_jtc_category(guild: discord.Guild):
    """설정된 임시 통화방 생성 채널의 카테고리를 반환한다."""
    trigger_id = get_guild_setting(guild.id, "jtc_trigger_channel_id")
    trigger_ch = guild.get_channel(int(trigger_id)) if trigger_id else None
    return trigger_ch.category if isinstance(trigger_ch, discord.VoiceChannel) else None

def get_jtc_category_and_overwrites(guild: discord.Guild, member: discord.Member):
    trigger_id = get_guild_setting(guild.id, "jtc_trigger_channel_id")
    trigger_ch = guild.get_channel(int(trigger_id)) if trigger_id else None
    category = get_jtc_category(guild)
    if not category and member.voice and isinstance(member.voice.channel, discord.VoiceChannel):
        category = member.voice.channel.category
    base_overwrites = trigger_ch.overwrites if isinstance(trigger_ch, discord.VoiceChannel) else {}
    return category, base_overwrites

# 개인 통화방 비밀번호 패널 View를 on_ready에서 한 번만 등록했는지 표시
_JTC_PASSWORD_PANEL_VIEW_REGISTERED = False

# 서버별 설정 매핑 {guild_id: channel_id}
VOICE_NOTICE_CHANNELS: Dict[int, int] = {}
MEMBER_COUNTER_CHANNELS: Dict[int, int] = {}
WELCOME_CHANNELS: Dict[int, int] = {}
VERIFY_ADMIN_CHANNELS: Dict[int, int] = {}

# 통화방 세션 및 캐시
VOICE_ACTIVE_SESSIONS: Dict[tuple[int, int], dict] = {}
VOICE_DAILY_CACHE: Dict[int, Dict[str, Dict[str, int]]] = {}
SERVER_AUDIT_FLAGS: Dict[int, Dict[str, str]] = {}

# ⚠️ 경고 내역 메모리 캐시 {user_id_str: [{"reason", "moderator", "date"}]} (DB 채널에서 로드)
WARN_CACHE: Dict[int, Dict[str, List[dict]]] = {}

# 🏖️ 통화 예외/휴가 메모리 {guild_id: {user_id_str: {"start": "YYYY-MM-DD", "until": "YYYY-MM-DD", "reason": str}}}
#    - start 가 비어 있으면 until 하루만 휴가로 본다(구버전 기록 호환).
VOICE_EXEMPTIONS: Dict[int, Dict[str, dict]] = {}

# 🎯 주간 개별 목표 시간 설정 (1회성 주간) {guild_id: {user_id_str: {"week_start": "YYYY-MM-DD", "target_sec": int, "reason": str}}}
VOICE_CUSTOM_GOALS: Dict[int, Dict[str, dict]] = {}

# 🌐 주간 전체(길드 일괄) 목표 시간 설정 {guild_id: {"week_start": "YYYY-MM-DD", "target_sec": int, "reason": str}}
VOICE_GLOBAL_GOALS: Dict[int, dict] = {}


# 📒 대여 장부 메모리 {guild_id: {entry_id: dict}}
LEDGER_RECORDS: Dict[int, Dict[int, dict]] = {}
LEDGER_NEXT_ID: Dict[int, int] = {}

# 💰 마을 세금 명단·신고 {guild_id: guild_tax.new_state()} (DB TAX_LOG 기록에서 복원)
TAX_STATES: Dict[int, dict] = {}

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
    hrs, remainder = divmod(max(0, int(seconds)), 3600)
    mins, secs = divmod(remainder, 60)
    parts = ([f"{hrs}시간"] if hrs else []) + ([f"{mins}분"] if mins else []) + ([f"{secs}초"] if secs else [])
    return " ".join(parts) or "0시간"

async def send_error_log(guild: Optional[discord.Guild], error_title: str, error_detail: str):
    if not guild:
        return
    channel_id = get_guild_setting(guild.id, "error_log_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(int(channel_id))
    if channel is None:
        try:
            channel = await bot.fetch_channel(int(channel_id))
        except Exception:
            return
    if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild.id:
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

def create_welcome_embed(guild: discord.Guild, member=None) -> discord.Embed:
    """공개 환영·인증 안내 임베드. 서버별로 저장한 문구가 없으면 기존 기본 문구를 그대로 쓴다."""
    template = momo_get_welcome_channel_template(guild.id)
    values = momo_welcome_channel_values(guild, member)
    title = momo_render_message_template(template["title"], values)[:256] or guild.name
    description = momo_render_message_template(template["description"], values)[:4096]
    footer = momo_render_message_template(template["footer"], values)[:2048]
    embed = discord.Embed(
        title=title,
        description=description,
        color=MOMO_THEME_COLOR
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    if footer:
        embed.set_footer(text=footer)
    return embed


# =====================================================================
# 이벤트 핸들러 · 반복 작업 · 명령어 채널 제한
# =====================================================================
if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실제 값은 아래 '카테고리 파일 불러오기'에서 채워집니다.
    from commands.ledger import (  # noqa: F401
        LedgerDoneView,
    )
    from commands.loadout import (  # noqa: F401
        LoadoutButton,
        LoadoutSelectView,
    )
    from commands.scrim import (  # noqa: F401
        RecruitCloseButton,
        RecruitJoinButton,
        RecruitLeaveButton,
        RecruitStandbyButton,
        ScrimRoleButton,
    )
    from commands.tax import (  # noqa: F401
        TaxPanelView,
        TaxReviewView,
        TaxUndoView,
        PotionPanelView,
        refresh_potion_panel,
        sync_tax_members,
    )
    from commands.ticket import (  # noqa: F401
        TicketControlView,
        TicketPanelView,
        momo_reconcile_ticket_access,
        momo_refresh_legacy_ticket_controls,
        momo_remove_legacy_ticket_claim_buttons,
    )
    from commands.vacation import (  # noqa: F401
        VACATION_REGISTERED_VIEW_IDS,
        VacationApprovalView,
        VacationProxyView,
        _vacation_pending_requests,
    )
    from commands.verification import (  # noqa: F401
        ApplyView,
        ReviewView,
    )
    from commands.voice import (  # noqa: F401
        JtcPasswordJoinModal,
        JtcRoomControlView,
        _jtc_forget,
        _jtc_state,
        ensure_jtc_waiting_room,
        get_user_weekly_goal,
        get_vacation_exempt_days,
        handle_jtc_voice,
        recover_jtc_rooms,
        sweep_empty_jtc_rooms,
        remember_voice_first_join,
        update_voice_channel_members,
    )
    from features.database import (  # noqa: F401
        clear_voice_exemption,
        fetch_database_from_channel,
        log_audit_flag,
        log_voice_duration,
        migrate_legacy_database_channel,
        update_member_counter,
    )
    from features.discord_backup import (  # noqa: F401
        start_discord_backup,
    )
    from features.guild_site import (  # noqa: F401
        mount_guild_site,
    )
    from features.server_logs import (  # noqa: F401
        send_member_activity_log,
    )

@bot.event
async def on_guild_channel_delete(channel):
    if isinstance(channel, discord.VoiceChannel) and _jtc_state(channel):
        _jtc_forget(channel.guild.id, channel.id)

@bot.event
async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    if member.bot:
        return
    await handle_jtc_voice(member, before, after)
    now = datetime.now(KST)
    if before.channel and not after.channel:
        session_key = (member.guild.id, member.id)
        if session_key in VOICE_ACTIVE_SESSIONS:
            sess = VOICE_ACTIVE_SESSIONS.pop(session_key)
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
            session_key = (member.guild.id, member.id)
            if session_key in VOICE_ACTIVE_SESSIONS:
                sess = VOICE_ACTIVE_SESSIONS.pop(session_key)
                if sess["active"] and sess["start_time"]:
                    duration = int((now - sess["start_time"]).total_seconds())
                    date_str = sess["start_time"].strftime("%Y-%m-%d")
                    await log_voice_duration(member.guild, member.id, date_str, duration)
            await update_voice_channel_members(before.channel)
            await update_voice_channel_members(after.channel)
        else:
            await update_voice_channel_members(after.channel)

async def send_welcome_dm(member: discord.Member, role: Optional[discord.Role] = None) -> bool:
    """인증이 승인돼 역할을 받은 멤버에게 가입 환영 DM을 보낸다."""
    guild = member.guild
    if momo_feature(guild.id, "welcome"):
        template = momo_get_message_template(guild.id, "welcome_dm_template")
        content = momo_render_message_template(template, momo_message_values(member, role=role))
        if role is not None:
            content += f"\n\n✅ 인증이 승인되었습니다. 부여된 역할: **{role.name}**"
    else:
        content = f"🎉 **{guild.name}** 서버의 인증 신청이 승인되었습니다." + (f" 부여된 역할: **{role.name}**" if role else "")
    try:
        await member.send(content=content[:2000], allowed_mentions=discord.AllowedMentions.none())
        return True
    except discord.HTTPException as exc:
        await send_error_log(
            guild,
            "가입 환영 DM 발송 실패",
            f"대상: {member} ({member.id})\n오류: {type(exc).__name__}: {exc}",
        )
        return False


async def send_join_verification_message(member: discord.Member) -> bool:
    """신규 가입자를 인증 안내 채널에서 멘션하고 인증 신청 버튼을 함께 보낸다."""
    guild = member.guild
    if not momo_feature(guild.id, "verification"):
        return False
    channel_id = get_guild_setting(guild.id, "welcome_channel_id")
    channel = guild.get_channel(int(channel_id)) if channel_id else None
    if not isinstance(channel, discord.TextChannel):
        await send_error_log(
            guild,
            "가입 인증 안내 실패",
            f"대상: {member} ({member.id})\n인증 안내 채널이 설정되지 않았거나 찾을 수 없습니다. `/설정 → 채널 설정`에서 지정해 주세요.",
        )
        return False
    try:
        await channel.send(
            content=member.mention,
            embed=create_welcome_embed(guild, member),
            view=ApplyView(),
            allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False),
        )
        return True
    except discord.HTTPException as exc:
        await send_error_log(
            guild,
            "가입 인증 안내 실패",
            f"대상: {member} ({member.id})\n채널: {channel.mention}\n오류: {type(exc).__name__}: {exc}",
        )
        return False


@bot.event
async def on_member_join(member: discord.Member):
    if member.bot:
        return
    # 재가입 시에도 기존 최초 가입일 기록을 보존한다.
    remember_voice_first_join(member)
    await update_member_counter(member.guild)
    await send_member_activity_log(member, is_join=True)
    await send_join_verification_message(member)
    # 가입 환영 DM은 입장 시점이 아니라 인증 승인으로 역할을 받을 때 보낸다 (send_welcome_dm).

@bot.event
async def on_member_remove(member: discord.Member):
    if member.bot:
        return
    try:
        sync_tax_members(member.guild)
    except Exception:
        await send_error_log(member.guild, "on_member_remove 세금 대상 갱신 실패", traceback.format_exc())
    await update_member_counter(member.guild)
    await send_member_activity_log(member, is_join=False)
    if momo_probation_record(member.guild.id, member.id):
        delete_guild_setting(member.guild.id, momo_probation_key(member.id))

    # 🏖️ 서버를 나간 멤버의 휴가(면제)는 표시되지도, DB 복원으로 되살아나지도 않게 즉시 정리한다.
    try:
        if await clear_voice_exemption(member.guild, member.id, "서버 퇴장"):
            print(f"🏖️ 휴가 정리: {member} ({member.id}) 님이 서버를 나가 휴가 기록을 삭제했습니다.")
    except Exception:
        await send_error_log(member.guild, "on_member_remove 휴가 정리 실패", traceback.format_exc())

@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    if before.roles != after.roles or before.display_name != after.display_name:
        # 💰 세금 역할을 받거나 잃으면 세금 대상도 바로 바뀐다. 실패해도 아래 통화·수습 처리는 계속한다.
        try:
            sync_tax_members(after.guild)
        except Exception:
            await send_error_log(after.guild, "on_member_update 세금 대상 갱신 실패", traceback.format_exc())
    was_target = is_target_member(before)
    is_target = is_target_member(after)
    if not after.bot:
        was_probation = momo_is_probation(before)
        now_probation = momo_is_probation(after)
        if now_probation and not was_probation and not momo_probation_record(after.guild.id, after.id):
            momo_start_probation(after.guild.id, after.id)
        elif was_probation and not now_probation and momo_probation_record(after.guild.id, after.id):
            delete_guild_setting(after.guild.id, momo_probation_key(after.id))
        if not was_target and is_target and after.voice and after.voice.channel:
            await update_voice_channel_members(after.voice.channel)

    if was_target and not is_target:
        session_key = (after.guild.id, after.id)
        if session_key in VOICE_ACTIVE_SESSIONS:
            sess = VOICE_ACTIVE_SESSIONS.pop(session_key)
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
        try:
            await sweep_empty_jtc_rooms(guild)
        except Exception:
            print(f"[통화방 정리 오류] {guild.name}\n{traceback.format_exc()}", flush=True)

@tasks.loop(minutes=1)
async def daily_voice_check():
    now = datetime.now(KST)
    yesterday_dt = now - timedelta(days=1)
    yesterday_str = yesterday_dt.strftime("%Y-%m-%d")
    exact_midnight = datetime(now.year, now.month, now.day, 0, 0, 0, tzinfo=KST)

    for guild in bot.guilds:
        try:
            await refresh_potion_panel(guild)
        except Exception:
            await send_error_log(guild, "포션 지급 패널 갱신 실패", traceback.format_exc())
        try:
            for (session_guild_id, user_id), sess in list(VOICE_ACTIVE_SESSIONS.items()):
                if session_guild_id != guild.id or not sess.get("active") or not sess.get("start_time"):
                    continue
                start = sess["start_time"]
                while start < exact_midnight:
                    boundary = (start + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                    duration = int((boundary - start).total_seconds())
                    await log_voice_duration(guild, user_id, start.strftime("%Y-%m-%d"), duration)
                    start = boundary
                    sess["start_time"] = start

            if momo_feature(guild.id, "weekly_report") and now.hour == 0 and now.weekday() == 0:
                if guild.id not in VOICE_DAILY_CACHE:
                    _, v_records = await fetch_database_from_channel(guild)
                    sync_tax_members(guild)  # 꺼져 있는 동안 바뀐 세금 역할을 반영한다
                    VOICE_DAILY_CACHE[guild.id] = v_records

                if guild.id not in SERVER_AUDIT_FLAGS:
                    SERVER_AUDIT_FLAGS[guild.id] = {}

                guild_flags = SERVER_AUDIT_FLAGS[guild.id]

                if guild_flags.get("weekly") != yesterday_str:
                    channel = None
                    target_ch_id = VOICE_NOTICE_CHANNELS.get(guild.id)
                    if target_ch_id:
                        channel = guild.get_channel(target_ch_id)
                    if channel and isinstance(channel, discord.TextChannel):
                        guild_data = VOICE_DAILY_CACHE.get(guild.id, {})
                        target_members = [m for m in guild.members if not m.bot and is_target_member(m)]

                        weekly_failed = []
                        weekly_pings = []
                        past_7_days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, 8)]

                        for member in target_members:
                            # 이번 주 전체(7일)를 휴가로 쓰는 길드원만 결산에서 제외하고,
                            # 1~6일 휴가는 차감된 목표 시간으로 달성 여부를 판단한다.
                            if get_vacation_exempt_days(guild.id, member.id, yesterday_dt) >= 7:
                                continue

                            goal_sec, goal_reason = get_user_weekly_goal(guild.id, member.id, yesterday_dt)
                            week_spent = sum(guild_data.get(d_str, {}).get(str(member.id), 0) for d_str in past_7_days)

                            if week_spent < goal_sec:
                                goal_label = format_hours_short(goal_sec)
                                reason_tag = f" *({goal_reason})*" if goal_reason else ""
                                weekly_failed.append(f"• {member.mention} ({member.display_name}) - `{format_seconds(week_spent)}` / {goal_label}{reason_tag}")
                                weekly_pings.append(member.mention)

                        embed_weekly = discord.Embed(
                            title="📊 [주간 통화시간 결산] 지난주 종합",
                            description="길드원/수습생 대상 지난주(월~일) 통화방 참여 미달자 명단입니다.\n*(현재 역할과 설정 기준 · 등록된 휴가·개별 감면 반영)*",
                            color=MOMO_THEME_COLOR
                        )
                        if weekly_failed:
                            add_chunked_fields(embed_weekly, f"🚨 주간 미달 확정자 (총 {len(weekly_failed)}명)", weekly_failed)
                            await channel.send(content=" ".join(weekly_pings[:40]), embed=embed_weekly, allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
                        else:
                            embed_weekly.add_field(name="👑 전원 달성!", value="지난주 모든 대상 멤버가 목표 통화방 시간을 달성했습니다.", inline=False)
                            await channel.send(embed=embed_weekly)

                        await log_audit_flag(guild, "weekly", yesterday_str)

        except Exception:
            await send_error_log(guild, f"daily_voice_check Loop Error ({guild.name})", traceback.format_exc())


# 📒 [대여 장부 명령어 4종]




@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    err_text = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    await send_error_log(interaction.guild, f"Command Error: /{interaction.command.name if interaction.command else 'Unknown'}", err_text)
    msg = f"❌ 명령어 실행 중 오류가 발생했습니다: `{error}`"
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)





# --- 🧩 [슬래시 명령어 동기화: 바뀐 서버만] ---
MOMO_COMMAND_SYNC_HASH_KEY = "command_sync_hash"


def momo_command_tree_hash() -> str:
    """지금 봇에 등록된 슬래시 명령어 구성(이름·옵션·권한 등)의 지문."""
    payload = sorted(
        (command.to_dict(bot.tree) for command in bot.tree.get_commands()),
        key=lambda item: (str(item.get("name")), int(item.get("type", 1))),
    )
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def momo_sync_guild_commands(guild: discord.Guild, force: bool = False) -> Optional[int]:
    """명령어 구성이 지난 동기화 때와 다를 때만 이 서버에 동기화한다.

    건너뛰면 None, 동기화하면 등록된 명령어 수를 돌려준다. force=True면 항상 동기화한다.
    """
    current_hash = momo_command_tree_hash()
    if not force and get_guild_setting(guild.id, MOMO_COMMAND_SYNC_HASH_KEY) == current_hash:
        return None
    bot.tree.copy_global_to(guild=guild)
    synced = await bot.tree.sync(guild=guild)
    set_guild_setting(guild.id, MOMO_COMMAND_SYNC_HASH_KEY, current_hash)
    return len(synced)


@bot.event
async def on_guild_join(guild: discord.Guild):
    """봇이 실행 중 새 서버에 초대되면 해당 서버의 설정·기록·명령어를 초기화한다."""
    try:
        storage.ensure_subscription(guild.id)
        load_guild_settings(guild)
        await apply_legacy_settings(guild)
        sync_setting_maps(guild)
        await migrate_legacy_database_channel(guild)
        _, voice_records = await fetch_database_from_channel(guild)
        VOICE_DAILY_CACHE[guild.id] = voice_records
        await update_member_counter(guild)

        # 봇 초대 전에 이미 통화 중이던 대상 멤버도 추적 세션에 반영한다.
        now = datetime.now(KST)
        for voice_channel in guild.voice_channels:
            if is_voice_paused_channel(voice_channel):
                continue
            humans = [member for member in voice_channel.members if not member.bot]
            for member in humans:
                if not is_target_member(member):
                    continue
                should_track = should_track_voice(member, voice_channel, len(humans))
                VOICE_ACTIVE_SESSIONS[(guild.id, member.id)] = {
                    "active": should_track,
                    "start_time": now if should_track else None,
                    "guild_id": guild.id,
                }

        await recover_jtc_rooms(guild)
        await ensure_jtc_waiting_room(guild)
        synced_count = await momo_sync_guild_commands(guild, force=True)
        print(f"신규 서버 초기화 완료: {guild.name} / 명령어 {synced_count}개")
    except Exception:
        await send_error_log(guild, "on_guild_join Setup Error", traceback.format_exc())


@bot.event
async def on_ready():
    print("[쨈미나이] 초기화 시작", flush=True)
    # 💾 디스코드 채널 백업: .env 에 DISCORD_BACKUP_CHANNEL_ID 가 있을 때만 켜진다.
    start_discord_backup()
    bot.add_view(LoadoutSelectView())
    bot.add_view(ApplyView())
    bot.add_view(ReviewView())
    bot.add_view(LedgerDoneView())
    bot.add_view(TaxPanelView())
    bot.add_view(TaxReviewView())
    bot.add_view(TaxUndoView())
    bot.add_view(PotionPanelView())
    bot.add_view(VacationProxyView())
    bot.add_view(JtcRoomControlView())
    bot.add_view(TicketPanelView())
    bot.add_view(TicketControlView())
    # ⚔️ 내전 패널·모집 버튼: 재시작해도 custom_id 로 다시 찾을 수 있게 등록해 둔다.
    bot.add_dynamic_items(LoadoutButton, ScrimRoleButton, RecruitJoinButton, RecruitStandbyButton, RecruitLeaveButton, RecruitCloseButton,
                          ProbationPromoteButton, ProbationExtendButton)

    await asyncio.sleep(2)
    now = datetime.now(KST)

    for guild in bot.guilds:
        try:
            storage.ensure_subscription(guild.id)
            load_guild_settings(guild)
            # DB 가 새것이면 예전 DB 채널(또는 디스코드 백업 채널)에서 기록·설정을 먼저 가져온다.
            # 설정이 되살아난 뒤에 아래 복원 작업들이 돌아야 해서 맨 앞에서 한다.
            await migrate_legacy_database_channel(guild)
            # 재시작 뒤에도 처리 대기 중인 휴가 신청의 승인/반려 버튼을 복원한다.
            pending_vacations = _vacation_pending_requests(guild.id)
            for pending_request_id, pending_data in pending_vacations.items():
                if pending_request_id in VACATION_REGISTERED_VIEW_IDS:
                    continue
                try:
                    pending_message_id = int(pending_data.get("message_id") or 0)
                    bot.add_view(
                        VacationApprovalView(str(pending_request_id)),
                        message_id=pending_message_id or None
                    )
                    VACATION_REGISTERED_VIEW_IDS.add(str(pending_request_id))
                except Exception:
                    print(f"[휴가 신청 복원 실패] {guild.name} / {pending_request_id}", flush=True)
            # 기능 적용 시점에 이미 서버에 있는 멤버는 현재 확인 가능한 joined_at을 최초 기준으로 저장한다.
            # 이후 퇴장·재가입 이벤트에서는 이 날짜를 덮어쓰지 않는다.
            for existing_member in guild.members:
                if not existing_member.bot:
                    remember_voice_first_join(existing_member)
            await apply_legacy_settings(guild)
            await momo_refresh_legacy_ticket_controls(guild)
            await momo_reconcile_ticket_access(guild)
            await momo_remove_legacy_ticket_claim_buttons(guild)
            sync_setting_maps(guild)
            _, v_records = await fetch_database_from_channel(guild)
            sync_tax_members(guild)  # 꺼져 있는 동안 바뀐 세금 역할을 반영한다
            VOICE_DAILY_CACHE[guild.id] = v_records
            await update_member_counter(guild)


            for vc in guild.voice_channels:
                if is_voice_paused_channel(vc):
                    continue
                humans = [m for m in vc.members if not m.bot]
                for m in humans:
                    if is_target_member(m):
                        should_track = should_track_voice(m, vc, len(humans))
                        session_key = (guild.id, m.id)
                        if session_key in VOICE_ACTIVE_SESSIONS:
                            VOICE_ACTIVE_SESSIONS[session_key]["active"] = should_track
                            if should_track and not VOICE_ACTIVE_SESSIONS[session_key].get("start_time"):
                                VOICE_ACTIVE_SESSIONS[session_key]["start_time"] = now
                        else:
                            VOICE_ACTIVE_SESSIONS[session_key] = {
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
            await ensure_jtc_waiting_room(guild)
        except Exception:
            await send_error_log(guild, "on_ready JTC 복원/대기실 설정 오류", traceback.format_exc())

    # 🧩 새 슬래시 명령어(내전·파티 모집)가 배포 직후 바로 보이도록 서버 명령어를 한 번 맞춘다.
    #    `!동기화` 와 같은 동작이다(전역 명령어를 이 서버 범위로 복사해 동기화).
    #    명령어 구성이 지난번과 같은 서버는 건너뛰어, 서버가 많아져도 켤 때 디스코드 요청이 몰리지 않게 한다.
    for guild in bot.guilds:
        try:
            synced_count = await momo_sync_guild_commands(guild)
            if synced_count is None:
                print(f"슬래시 명령어 변경 없음: {guild.name}")
            else:
                print(f"슬래시 명령어 동기화: {guild.name} {synced_count}개")
        except Exception:
            await send_error_log(guild, "on_ready 명령어 동기화 오류", traceback.format_exc())

    # 🧹 없앤 패치노트 '담기' 우클릭 메뉴가 전역에 등록돼 있었다면 한 번만 지운다.
    #    (이 봇은 전역 명령어를 쓰지 않으므로 전역 목록을 비워도 다른 명령어에는 영향이 없다)
    if storage.get_setting(0, "user_install_command_sync_hash") is not None:
        try:
            application_id = bot.application_id or (bot.user.id if bot.user else None)
            if application_id:
                await bot.http.bulk_upsert_global_commands(application_id, payload=[])
                storage.delete_setting(0, "user_install_command_sync_hash")
                print("패치노트 우클릭 메뉴(전역 명령어)를 지웠습니다.", flush=True)
        except Exception:
            print("[정리] 전역 명령어 정리 실패:\n" + traceback.format_exc(), flush=True)

    if not daily_voice_check.is_running():
        daily_voice_check.start()
    if not update_member_counter_loop.is_running():
        update_member_counter_loop.start()
    if not probation_alert_loop.is_running():
        probation_alert_loop.start()
    # ⏰ 길드 사이트 예약 5분 전 DM — 사이트를 켰을 때만 30초마다 확인한다.
    try:
        if start_reserve_reminder_loop():
            print("[길드 사이트] 예약 5분 전 DM 알림을 켰습니다.", flush=True)
    except Exception:
        print("[길드 사이트] 예약 5분 전 DM 알림을 켜지 못했습니다:\n" + traceback.format_exc(), flush=True)
    print(f"로그인 완료: {bot.user.name} | 쨈미나이 v{MOMO_VERSION}")

# --- 🔒 [서버별 명령어 전용 채널 제한 & 일반 채팅 자동 삭제] ---
def get_command_channel_rules(guild_id: int) -> Dict[str, int]:
    raw = get_guild_setting(guild_id, "command_channel_rules", {}) or {}
    rules = {}
    for command_name, channel_id in raw.items():
        try:
            rules[str(command_name)] = int(channel_id)
        except (TypeError, ValueError):
            continue
    return rules


def get_command_only_channels(guild_id: int) -> Dict[int, List[str]]:
    result: Dict[int, List[str]] = {}
    for command_name, channel_id in get_command_channel_rules(guild_id).items():
        result.setdefault(channel_id, []).append(command_name)
    return result


async def restrict_command_channels(interaction: discord.Interaction) -> bool:
    if not interaction.command or not interaction.guild or is_admin_or_mod(interaction):
        return True

    cmd_name = interaction.command.name
    channel_id = interaction.channel_id
    rules = get_command_channel_rules(interaction.guild.id)
    required_channel_id = rules.get(cmd_name)
    if required_channel_id and channel_id != required_channel_id:
        await interaction.response.send_message(
            f"❌ `/{cmd_name}` 명령어는 <#{required_channel_id}> 채널에서만 사용할 수 있습니다!",
            ephemeral=True,
        )
        return False

    allowed_commands = get_command_only_channels(interaction.guild.id).get(channel_id)
    if allowed_commands and cmd_name not in allowed_commands:
        labels = ", ".join(f"`/{name}`" for name in allowed_commands)
        await interaction.response.send_message(
            f"❌ 이 채널에서는 {labels} 명령어만 사용할 수 있습니다!",
            ephemeral=True,
        )
        return False
    return True


bot.tree.interaction_check = restrict_command_channels


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return

    allowed_by_channel = get_command_only_channels(message.guild.id)
    allowed_commands = allowed_by_channel.get(message.channel.id)
    if allowed_commands:
        if not is_momo_admin(message.author):
            try:
                await message.delete()
                cmd_labels = ", ".join(f"`/{name}`" for name in allowed_commands)
                await message.channel.send(
                    f"{message.author.mention} ❌ 이 채널은 **{cmd_labels} 명령어 전용 채널**입니다. 일반 채팅은 입력할 수 없습니다!",
                    delete_after=4.0,
                )
            except discord.Forbidden:
                pass
            return

    await bot.process_commands(message)


# =====================================================================
# 카테고리 파일 불러오기
#   - features/  : 명령어 없는 공통 기능 (DB 기록, 서버 로그, 미니앱 API)
#   - commands/  : 카테고리 하나 = 파일 하나 (명령어 + 버튼·모달·헬퍼)
#   각 파일은 `from momo_app import *`로 위의 공통 코드를 가져오고,
#   여기서 그 파일의 __all__ 이름을 다시 momo_app에 모아 둡니다.
#   (`import bot as B` 후 `B.이름`으로 쓰던 기존 코드가 그대로 동작합니다.)
#   불러오는 순서는 원래 momo_app.py에 코드가 있던 순서를 따릅니다.
# =====================================================================
import importlib as _importlib

__all__ = [name for name in globals() if not name.startswith('__')]


def _momo_load(module_name):
    module = _importlib.import_module(module_name)
    for name in getattr(module, '__all__', ()):
        globals()[name] = getattr(module, name)
    globals()['__all__'] = [name for name in globals() if not name.startswith('__')]
    return module


_MOMO_MODULES = tuple(_momo_load(_name) for _name in (
    'commands.utilities',
    'commands.voice',
    'features.discord_backup',
    'features.database',
    'features.server_logs',
    'commands.loadout',
    'commands.verification',
    'commands.moderation',
    'commands.ledger',
    'commands.tax',
    'commands.scrim',
    'commands.vacation',
    'commands.settings',
    'commands.ticket',
    'features.miniapp',
    'commands.games',
    'commands.system',
    'commands.probation',
    'features.guild_site',
))

# 카테고리끼리 서로 부르는 함수(예: 설정 화면 → 티켓 설정)는 실행 시점에 찾습니다.
# 모든 파일을 불러온 뒤, 각 파일에 아직 없는 공통 이름을 채워 넣어 원래 한 파일이던
# 때와 똑같이 이름을 찾을 수 있게 합니다. (각 파일이 직접 정의한 이름은 건드리지 않음)
def _momo_link(modules):
    shared = {name: value for name, value in globals().items() if not name.startswith('__')}
    for module in modules:
        for name, value in shared.items():
            module.__dict__.setdefault(name, value)


_momo_link(_MOMO_MODULES)

__all__ = [name for name in globals() if not name.startswith('__')]

# 🏪 쨈미나이봇 길드 사이트(/guild): .env 에 GUILD_WEB_ENABLED=1 일 때만 켜진다.
mount_guild_site(app)
