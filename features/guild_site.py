"""쨈미나이 공통 기능: 쨈미나이봇 길드 사이트(/guild) 연결 (선택 기능).

쨈미나이봇의 길드원용 웹사이트(상점·예약·은행·광부 의뢰·휴가·장부·경고·건의함)를
쨈미나이봇 코드에서도 그대로 띄웁니다. 사이트 본체는 guild_web.py 이고, 이 파일은
쨈미나이봇의 저장소(SQLite)·메모리 상태를 사이트가 원래 보던 모양으로 맞춰 주는 연결부입니다.

.env 에 GUILD_WEB_ENABLED=1 을 넣었을 때만 켜집니다. (공개용 쨈미나이봇에서는 꺼 두세요)
  · 사이트 주소: <봇 웹 주소>/guild   (예: https://jemini-bot-2.onrender.com/guild)
  · 대상 서버: GUILD_ID (비우면 봇이 들어가 있는 첫 서버)
  · 사이트에서 생긴 기록은 FORGE_LOG 로 SQLite 에 저장되고, 디스코드 백업을 켰으면 채널에도 올라갑니다.
"""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

import importlib as _site_importlib
import sys as _site_sys
from discord.ext import tasks

__all__ = [
    'GUILD_WEB_ENABLED',
    'GUILD_SITE',
    'guild_site_enabled',
    'guild_site_restore',
    'persist_forge_event',
    'mount_guild_site',
    'GuildSiteGlobals',
    'reserve_reminder_loop',
    'run_reserve_reminder_pass',
    'start_reserve_reminder_loop',
    'reserve_reminder_status',
]

GUILD_WEB_ENABLED = os.getenv("GUILD_WEB_ENABLED", "0").strip() == "1"
GUILD_SITE = {"module": None, "web": None}


def guild_site_enabled() -> bool:
    return GUILD_WEB_ENABLED


def _guild_web_module():
    """guild_web.py 를 필요할 때만 불러온다 (사이트를 끈 봇은 아예 불러오지 않음)."""
    if not GUILD_WEB_ENABLED:
        return None
    if GUILD_SITE["module"] is None:
        try:
            GUILD_SITE["module"] = _site_importlib.import_module("guild_web")
        except Exception:
            print("[길드 사이트] guild_web.py 를 불러오지 못했습니다:\n" + traceback.format_exc(), flush=True)
            return None
    return GUILD_SITE["module"]


def _momo():
    """지금 실행 중인 momo_app 모듈 (테스트에서 값을 바꿔도 따라간다)."""
    return _site_sys.modules["momo_app"]


async def persist_forge_event(guild, event: dict) -> None:
    """사이트의 상점·예약·건의 변경 1건을 저장한다."""
    storage.append_event(guild.id, "FORGE_LOG", event)


def guild_site_restore(guild_id: int, forge_events: list) -> None:
    """fetch_database_from_channel 이 부른다. 저장된 FORGE_LOG 로 사이트 상태를 다시 만든다."""
    module = _guild_web_module()
    if module is None:
        return
    site_guild = _site_guild_id()
    if site_guild and int(guild_id) != site_guild:
        return
    try:
        module.rebuild_forge_state(int(guild_id), forge_events)
    except Exception:
        print("[길드 사이트] 상점 기록 복원 실패:\n" + traceback.format_exc(), flush=True)


def _site_guild_id() -> int:
    if GUILD_ID:
        return int(GUILD_ID)
    guilds = getattr(bot, "guilds", None) or []
    return int(guilds[0].id) if guilds else 0


def _site_voice_sessions(guild_id: int) -> dict:
    """쨈미나이봇은 {(서버, 멤버): 세션}, 사이트는 {멤버: 세션} 모양을 본다."""
    sessions = {}
    for key, session in list(_momo().VOICE_ACTIVE_SESSIONS.items()):
        if not (isinstance(key, tuple) and len(key) == 2 and isinstance(session, dict)):
            continue
        g_id, member_id = key
        if int(g_id) != guild_id:
            continue
        row = dict(session)
        row.setdefault("guild_id", guild_id)
        sessions[int(member_id)] = row
    return sessions


class GuildSiteGlobals:
    """guild_web.py 가 bot.py 의 globals() 에서 꺼내 쓰던 값들을 쨈미나이봇 상태로 이어 준다."""

    def get(self, key, default=None):
        m = _momo()
        guild_id = _site_guild_id()
        if key == "GUILD_ID":
            return guild_id
        if key == "WARN_CACHE":  # 쨈미나이봇: {유저: [...]} / 모모봇: {서버: {유저: [...]}}
            return m.WARN_CACHE.get(guild_id, {})
        if key == "VOICE_ACTIVE_SESSIONS":
            return _site_voice_sessions(guild_id)
        if key == "WARN_LOG_CHANNEL_ID":  # 사이트의 '진단' 화면이 읽는 디스코드 채널
            return discord_backup_source_channel_id()
        if key == "persist_forge_event":
            return persist_forge_event
        if key == "reserve_reminder_status":
            return reserve_reminder_status
        if key == "patch_note_list":  # 📋 패치노트 탭 (commands/patchnotes.py)
            return getattr(m, "patch_note_list", default)
        if key in {
            "LEDGER_RECORDS", "RECRUITS", "VOICE_EXEMPTIONS", "VOICE_DAILY_CACHE", "DEFAULT_WEEKLY_GOAL_SEC",
            "is_staff_member", "get_user_weekly_goal", "is_voice_exempt", "is_target_member",
            "is_late_week_joiner", "log_ledger_action", "fetch_database_from_channel",
        }:
            return getattr(m, key, default)
        return default

    def __contains__(self, key):
        return self.get(key) is not None


def mount_guild_site(app=None):
    """봇의 Flask 앱에 /guild 사이트를 붙인다. 실패해도 봇은 그대로 돈다."""
    module = _guild_web_module()
    if module is None:
        return None
    if GUILD_SITE["web"] is not None:
        return GUILD_SITE["web"]
    try:
        web = module.init_guild_web(app or _momo().app, _momo().bot, GuildSiteGlobals())
    except Exception:
        print("[길드 사이트] /guild 연결 실패:\n" + traceback.format_exc(), flush=True)
        return None
    GUILD_SITE["web"] = web
    if web is not None:
        print("[길드 사이트] /guild 사이트를 켰습니다.", flush=True)
    return web


# ---------------------------------------------------------------------------
# ⏰ 예약 시작 5분 전 DM 알림 — 봇이 준비된 뒤 30초마다 한 번씩 확인한다.
#   · 대장장이 예약이 시작되기 5분 전(0초 초과 ~ 5분 30초 이하)에 상점 주인과
#     예약한 손님 **둘 다**에게 DM 한 장씩 보낸다.
#   · 한 예약에는 한 번만 — 보낸 표시를 FORGE_LOG(dm_notice)로 남겨 Render 가
#     다시 켜져도 같은 예약에 두 번 가지 않는다.
# ---------------------------------------------------------------------------
RESERVE_REMINDER_SECONDS = 30


async def run_reserve_reminder_pass(now=None) -> list:
    """한 번 돌 때 지금 보내야 할 '5분 전 알림'을 모두 보낸다.

    서버(길드)마다 따로 처리하고, 한 서버에서 실패해도 다른 서버·다음 차례는 그대로 돈다.
    now 는 테스트에서 시각을 고정할 때만 넘긴다.
    """
    module = _guild_web_module()
    if module is None:
        return []
    results = []
    for guild in list(getattr(bot, "guilds", None) or []):
        try:
            guild_id = int(getattr(guild, "id", 0) or 0)
            if not guild_id:
                continue
            sent = await module.send_reserve_reminders(
                guild,
                module.get_state(guild_id),
                now=now,
                bot_obj=bot,
                persist=lambda event, gid=guild_id: storage.append_event(gid, "FORGE_LOG", event),
            )
            results.extend(sent or [])
        except Exception:
            print(f"[길드 사이트] 예약 5분 전 알림 확인 실패: {getattr(guild, 'name', '')}\n"
                  + traceback.format_exc(), flush=True)
    for item in results:
        print(f"⏰ 예약 5분 전 알림: {item.get('user_name')} / 상점 {item.get('shop_id')} "
              f"→ 보냄 {item.get('sent')} 실패 {item.get('failed')}", flush=True)
    return results


@tasks.loop(seconds=RESERVE_REMINDER_SECONDS)
async def reserve_reminder_loop():
    try:
        await run_reserve_reminder_pass()
    except Exception:
        print("[길드 사이트] 예약 5분 전 알림 루프 오류:\n" + traceback.format_exc(), flush=True)


def start_reserve_reminder_loop() -> bool:
    """on_ready 에서 한 번 부른다 — 이미 돌고 있으면 아무 것도 하지 않는다."""
    if not GUILD_WEB_ENABLED:
        return False
    if reserve_reminder_loop.is_running():
        return False
    reserve_reminder_loop.start()
    return True


def reserve_reminder_status() -> dict:
    """사이트의 `/guild/api/session` 이 보여 주는 상태 — 배포 뒤 반복 작업이 켜졌는지 확인용."""
    try:
        running = bool(reserve_reminder_loop.is_running())
    except Exception:
        running = False
    return {
        "enabled": bool(GUILD_WEB_ENABLED),
        "running": running,
        "seconds": RESERVE_REMINDER_SECONDS,
    }
