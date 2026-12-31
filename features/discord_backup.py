"""쨈미나이 공통 기능: 디스코드 채널 백업 (선택 기능).

쨈미나이봇이 쓰던 방식처럼, 봇이 저장하는 기록을 디스코드 채널에도 임베드로 남겨 둡니다.
Render 무료처럼 재시작하면 디스크(SQLite 파일)가 지워지는 곳에서도, 봇이 켜질 때
이 채널을 처음부터 읽어 기록을 그대로 되살립니다.

.env 에 DISCORD_BACKUP_CHANNEL_ID 를 넣었을 때만 켜집니다. 비워 두면 아무 일도 하지 않습니다.

  · 기록(경고·장부·통화·휴가·티켓·길드 사이트 등) → 저장될 때마다 한 건씩 채널에 임베드로 올림
    (footer 형식은 쨈미나이봇과 같은 "LEDGER_LOG:{...}" 모양)
  · 서버 설정(/설정 값들) → 바뀌면 20초 정도 모았다가 "설정 묶음" 파일 하나로 올림
  · 켤 때 → DB 가 새것이면 채널 기록을 전부 가져오고, 마지막 설정 묶음으로 설정을 되살림
"""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

__all__ = [
    'DISCORD_BACKUP_CHANNEL_ID',
    'BACKUP_TITLE_PREFIX',
    'BACKUP_SETTINGS_PREFIX',
    'BACKUP_PROCESS_STARTED_AT',
    'discord_backup_enabled',
    'discord_backup_source_channel_id',
    'is_fresh_backup_message',
    'start_discord_backup',
    'discord_backup_mark_ready',
    'discord_backup_remember_snapshot',
]

DISCORD_BACKUP_CHANNEL_ID = int(os.getenv("DISCORD_BACKUP_CHANNEL_ID", "0") or 0)
BACKUP_TITLE_PREFIX = "💾 [쨈미나이 백업]"
BACKUP_SETTINGS_PREFIX = "MOMO_SETTINGS_SNAPSHOT"
BACKUP_PROCESS_STARTED_AT = datetime.now(timezone.utc)
BACKUP_FOOTER_LIMIT = 2048
BACKUP_SETTINGS_DEBOUNCE_SEC = 20
# 켤 때 기록 가져오기가 끝나야 새 기록을 올리기 시작한다. 그래도 이 시간이 지나면 올리기 시작한다.
BACKUP_READY_TIMEOUT_SEC = 600
# 올리지 못한 기록은 버리지 않고 이만큼 기다렸다가 다시 올린다. 실패할 때마다 두 배로 늘린다.
BACKUP_RETRY_FIRST_SEC = 30
BACKUP_RETRY_MAX_SEC = 600
# 설정 묶음에 넣지 않는 값 (봇이 켤 때마다 알아서 다시 만드는 값)
BACKUP_SETTINGS_SKIP_KEYS = set()

_BACKUP = {
    "loop": None,
    "queue": None,
    "pending": [],            # 봇이 켜지기 전에 생긴 기록 (loop 가 생기면 큐로 옮김)
    "dirty": set(),           # 설정이 바뀐 서버 id
    "guild_id": 0,            # 백업 채널이 있는 서버 id (채널을 찾으면 채워짐)
    "channel": None,
    "events_ready": None,     # asyncio.Event
    "settings_ready": None,   # asyncio.Event
    "last_snapshot_id": 0,
    "ready": False,           # start 전에 mark_ready 가 먼저 불린 경우를 기억
    "tasks": [],
}


def discord_backup_enabled() -> bool:
    return bool(DISCORD_BACKUP_CHANNEL_ID)


def discord_backup_source_channel_id() -> int:
    """켤 때 기록을 가져올 채널. 백업 채널이 있으면 그 채널, 없으면 예전 LEGACY 채널."""
    return DISCORD_BACKUP_CHANNEL_ID or LEGACY_WARN_LOG_CHANNEL_ID


def is_fresh_backup_message(message) -> bool:
    """이번에 봇이 켜진 뒤 이 봇이 직접 올린 백업 메시지인가? (이미 DB 에 있으므로 가져오지 않는다)"""
    created = getattr(message, "created_at", None)
    if created is None or created < BACKUP_PROCESS_STARTED_AT:
        return False
    for embed in getattr(message, "embeds", None) or []:
        if str(getattr(embed, "title", "") or "").startswith(BACKUP_TITLE_PREFIX):
            return True
    return False


# ---------------------------------------------------------------------------
# 저장 알림 받기 (어느 스레드에서 불려도 안전하게)
# ---------------------------------------------------------------------------
def _on_event_saved(guild_id, row_id, prefix, payload):
    item = (int(guild_id), int(row_id), str(prefix), payload)
    loop = _BACKUP["loop"]
    queue = _BACKUP["queue"]
    if loop is None or queue is None or loop.is_closed():
        _BACKUP["pending"].append(item)
        return
    loop.call_soon_threadsafe(queue.put_nowait, item)


def _on_setting_saved(guild_id, key):
    if str(key) in BACKUP_SETTINGS_SKIP_KEYS:
        return
    _BACKUP["dirty"].add(int(guild_id))


if discord_backup_enabled():
    storage.add_event_listener(_on_event_saved)
    storage.add_setting_listener(_on_setting_saved)


# ---------------------------------------------------------------------------
# 채널 찾기 / 올리기
# ---------------------------------------------------------------------------
async def _backup_channel():
    channel = _BACKUP["channel"]
    if channel is not None:
        return channel
    channel = bot.get_channel(DISCORD_BACKUP_CHANNEL_ID)
    if channel is None:
        try:
            channel = await bot.fetch_channel(DISCORD_BACKUP_CHANNEL_ID)
        except Exception as exc:
            print(f"[디스코드 백업] 백업 채널을 찾지 못했습니다: {exc}", flush=True)
            return None
    _BACKUP["channel"] = channel
    _BACKUP["guild_id"] = int(getattr(getattr(channel, "guild", None), "id", 0) or 0)
    return channel


async def _send_with_retry(channel, **kwargs):
    last_exc = None
    for attempt in range(4):
        try:
            return await channel.send(**kwargs)
        except discord.Forbidden:
            raise
        except Exception as exc:  # 디스코드 일시 오류·연결 끊김
            if getattr(exc, "status", None) == 429:
                raise  # 막혔을 때 바로 다시 보내면 더 오래 막힐 수 있다
            last_exc = exc
            await asyncio.sleep(2 * (attempt + 1))
    raise last_exc


async def _send_event(channel, row_id: int, prefix: str, payload) -> None:
    footer = f"{prefix}:" + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(footer) > BACKUP_FOOTER_LIMIT:
        print(f"[디스코드 백업] {prefix} 기록이 너무 길어 채널에 올리지 못했습니다 (DB 에는 저장됨).", flush=True)
        return
    embed = discord.Embed(title=f"{BACKUP_TITLE_PREFIX} {prefix}", color=MOMO_THEME_COLOR)
    embed.set_footer(text=footer)
    message = await _send_with_retry(channel, embed=embed)
    # 같은 기록이 다음에 채널에서 또 들어오지 않게 메시지 번호를 적어 둔다.
    storage.set_event_source_message(row_id, message.id)


async def _send_settings_snapshot(channel, guild_id: int) -> None:
    data = storage.export_backup_settings(guild_id)
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    embed = discord.Embed(
        title=f"{BACKUP_TITLE_PREFIX} 설정 묶음",
        description="쨈미나이봇 서버 설정 백업이에요. 지우지 말아 주세요. (새 묶음이 올라오면 이전 묶음은 자동으로 지워져요)",
        color=MOMO_THEME_COLOR,
    )
    embed.set_footer(text=f"{BACKUP_SETTINGS_PREFIX}:" + json.dumps({"v": 1, "keys": len(data.get("settings") or {})}))
    message = await _send_with_retry(
        channel, embed=embed, file=discord.File(io.BytesIO(raw), filename="momo-settings.json")
    )
    previous = _BACKUP["last_snapshot_id"]
    _BACKUP["last_snapshot_id"] = int(message.id)
    if previous:
        try:
            old = await channel.fetch_message(previous)
            await old.delete()
        except Exception:
            pass


async def _wait_ready(event) -> None:
    try:
        await asyncio.wait_for(event.wait(), timeout=BACKUP_READY_TIMEOUT_SEC)
    except asyncio.TimeoutError:
        print("[디스코드 백업] 기록 가져오기 완료 신호가 없어 그대로 백업을 시작합니다.", flush=True)


def _can_retry_backup(exc) -> bool:
    """나중에 다시 올리면 될 수 있는 오류인가? 권한·채널 문제(403·404)도 고치면 풀리므로 기다린다."""
    return is_temporary_discord_error(exc) or isinstance(exc, (discord.Forbidden, discord.NotFound))


async def _back_up_event(guild_id, row_id, prefix, payload) -> None:
    """기록 한 건을 올릴 때까지 간격을 두고 다시 시도한다. 뒤의 기록은 순서대로 기다린다."""
    delay = BACKUP_RETRY_FIRST_SEC
    reported = False
    while True:
        try:
            channel = await _backup_channel()
            if channel is not None:
                if guild_id == _BACKUP["guild_id"]:
                    await _send_event(channel, row_id, prefix, payload)
                return
        except Exception as exc:
            if not reported:
                reported = True
                await send_error_log(bot.get_guild(guild_id), "디스코드 백업 실패", traceback.format_exc())
            if not _can_retry_backup(exc):
                print(f"[디스코드 백업] {prefix} 기록을 올릴 수 없어 건너뜁니다 (DB 에는 저장됨): {exc}", flush=True)
                return
            print(f"[디스코드 백업] {prefix} 기록을 {delay}초 뒤 다시 올립니다: {exc}", flush=True)
        await asyncio.sleep(delay)
        delay = min(delay * 2, BACKUP_RETRY_MAX_SEC)


async def _event_worker():
    await _wait_ready(_BACKUP["events_ready"])
    queue = _BACKUP["queue"]
    while True:
        await _back_up_event(*await queue.get())


async def _settings_worker():
    await _BACKUP["settings_ready"].wait()
    retry_delay = 0
    while True:
        await asyncio.sleep(retry_delay or BACKUP_SETTINGS_DEBOUNCE_SEC)
        try:
            channel = await _backup_channel()
            guild_id = _BACKUP["guild_id"]
            if channel is None or guild_id not in _BACKUP["dirty"]:
                continue
            _BACKUP["dirty"].discard(guild_id)
            await _send_settings_snapshot(channel, guild_id)
            retry_delay = 0
        except Exception as exc:
            if not retry_delay:
                await send_error_log(bot.get_guild(_BACKUP["guild_id"]), "디스코드 설정 백업 실패", traceback.format_exc())
            if _can_retry_backup(exc):
                _BACKUP["dirty"].add(_BACKUP["guild_id"])  # 다음 차례에 그때의 최신 설정으로 다시 올린다
                retry_delay = min(retry_delay * 2 or BACKUP_RETRY_FIRST_SEC, BACKUP_RETRY_MAX_SEC)
            else:
                retry_delay = 0


def start_discord_backup() -> None:
    """on_ready 에서 부른다. 여러 번 불러도 한 번만 시작한다."""
    if not discord_backup_enabled() or _BACKUP["tasks"]:
        return
    loop = asyncio.get_running_loop()
    _BACKUP["queue"] = asyncio.Queue()
    _BACKUP["events_ready"] = asyncio.Event()
    _BACKUP["settings_ready"] = asyncio.Event()
    pending, _BACKUP["pending"] = _BACKUP["pending"], []
    for item in pending:
        _BACKUP["queue"].put_nowait(item)
    _BACKUP["loop"] = loop
    if _BACKUP["ready"]:
        _BACKUP["events_ready"].set()
        _BACKUP["settings_ready"].set()
    _BACKUP["tasks"] = [loop.create_task(_event_worker()), loop.create_task(_settings_worker())]
    print(f"[디스코드 백업] 켜짐: 채널 {DISCORD_BACKUP_CHANNEL_ID}", flush=True)


def discord_backup_remember_snapshot(message_id: int) -> None:
    """채널에서 찾은 마지막 설정 묶음. 새 묶음을 올리면 이 메시지를 지운다."""
    _BACKUP["last_snapshot_id"] = int(message_id or 0)


def discord_backup_mark_ready(guild, *, settings_restored: bool) -> None:
    """백업 채널이 있는 서버의 기록 가져오기가 끝났을 때 부른다.

    settings_restored=False 면(채널에 설정 묶음이 아직 없으면) 지금 설정을 한 번 올린다.
    """
    if not discord_backup_enabled():
        return
    _BACKUP["guild_id"] = int(guild.id)
    _BACKUP["ready"] = True
    if not settings_restored:
        _BACKUP["dirty"].add(int(guild.id))
    for key in ("events_ready", "settings_ready"):
        event = _BACKUP[key]
        if event is not None:
            event.set()
