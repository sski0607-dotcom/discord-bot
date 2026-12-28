"""쨈미나이 공통 기능: 서버별 DB 기록 저장·복원 (SQLite 이벤트 로그, 레거시 이전).

명령어 카테고리에 속하지 않고 여러 곳에서 함께 쓰는 기능입니다.
"""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

import guild_tax

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from commands.scrim import (  # noqa: F401
        _expand_people,
        normalize_scrim_name,
    )
    from features.discord_backup import (  # noqa: F401
        BACKUP_SETTINGS_PREFIX,
        discord_backup_mark_ready,
        discord_backup_remember_snapshot,
        discord_backup_source_channel_id,
        is_fresh_backup_message,
    )
    from features.guild_site import guild_site_restore  # noqa: F401
    from commands.tax import sync_tax_members  # noqa: F401

__all__ = [
    'LEGACY_EVENT_PREFIXES',
    'migrate_legacy_database_channel',
    'fetch_database_from_channel',
    'log_ledger_action',
    'log_tax_action',
    'log_warning_action',
    'log_voice_exempt_action',
    'clear_voice_exemption',
    'prune_departed_exemptions',
    'log_voice_goal_action',
    'log_voice_global_goal_action',
    'log_voice_duration',
    'log_audit_flag',
    'update_member_counter',
]


# --- SQLite 기반 서버별 영구 데이터 관리 ---
LEGACY_EVENT_PREFIXES = {
    "WARN_DATA", "VOICE_LOG", "VOICE_EXEMPT", "VOICE_GOAL", "VOICE_GLOBAL_GOAL",
    "VOICE_RECURRING_DAY", "LEDGER_LOG", "VOICE_CONFIG", "COUNTER_CONFIG",
    "WELCOME_CONFIG", "VERIFY_ADMIN_CONFIG", "AUDIT_FLAG",
    "SCRIM_GAMES", "SCRIM_PANELS", "RECRUIT_LOG",
    # 쨈미나이봇 길드 사이트(/guild)의 상점·예약·건의 기록, 모모봇 티켓 기록
    "FORGE_LOG", "TICKET_LOG",
    "TAX_LOG",  # 마을 세금 명단·신고
}


async def migrate_legacy_database_channel(guild: discord.Guild):
    """기존 단일 서버의 DB 로그 채널을 SQLite로 한 번만 이전한다.

    DISCORD_BACKUP_CHANNEL_ID 가 있으면 그 채널에서 가져온다. DB 가 새것일 때(처음 켤 때,
    또는 Render 무료처럼 재시작으로 DB 파일이 지워졌을 때)만 가져오므로 기록이 두 번 들어가지 않는다.
    """
    channel_id = discord_backup_source_channel_id()
    if not channel_id:
        return
    if storage.legacy_migration_done(guild.id, channel_id):
        channel = guild.get_channel(channel_id)
        if channel is not None:
            discord_backup_mark_ready(guild, settings_restored=True)
        return

    channel = guild.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception as exc:
            print(f"[DB 이전] {guild.name}: 이전 채널을 찾지 못했습니다: {exc}")
            return

    if getattr(getattr(channel, "guild", None), "id", None) != guild.id:
        return

    imported = 0
    settings_message = None
    try:
        # limit=None으로 전체 기록을 순회한다. limit=5000이면 오래된 기록 일부가 누락될 수 있다.
        async for message in channel.history(limit=None, oldest_first=True):
            if not bot.user or message.author.id != bot.user.id:
                continue
            if is_fresh_backup_message(message):
                continue  # 이번에 켜진 뒤 올린 백업 = 이미 DB 에 있는 기록
            for embed in message.embeds:
                footer = embed.footer.text if embed.footer else None
                if not footer or ":" not in footer:
                    continue
                prefix, payload_json = footer.split(":", 1)
                prefix = prefix.strip()
                if prefix == BACKUP_SETTINGS_PREFIX:
                    settings_message = message  # 가장 마지막 설정 묶음만 쓴다
                    continue
                if prefix not in LEGACY_EVENT_PREFIXES:
                    continue
                created_at = message.created_at.isoformat() if message.created_at else None
                if storage.append_legacy_event(guild.id, prefix, payload_json.strip(), created_at, message.id):
                    imported += 1

        settings_restored = False
        if settings_message is not None and settings_message.attachments:
            raw = await settings_message.attachments[0].read()
            restored = storage.import_backup_settings(guild.id, json.loads(raw.decode("utf-8")))
            discord_backup_remember_snapshot(settings_message.id)
            load_guild_settings(guild)
            sync_setting_maps(guild)
            settings_restored = True
            print(f"[DB 이전] {guild.name}: 설정 {restored}개를 백업 채널에서 되살렸습니다.")

        storage.mark_legacy_migration(guild.id, channel_id, imported)
        print(f"[DB 이전] {guild.name}: {imported}개 기록을 SQLite로 가져왔습니다.")
        discord_backup_mark_ready(guild, settings_restored=settings_restored)
    except Exception:
        await send_error_log(guild, "기존 DB 채널 이전 실패", traceback.format_exc())


async def fetch_database_from_channel(guild: discord.Guild):
    """SQLite에 저장된 해당 서버 이벤트를 읽어 기존 메모리 캐시를 복원한다."""
    warnings = {}
    voice_records: Dict[str, Dict[str, int]] = {}
    exempts: Dict[str, dict] = {}
    custom_goals: Dict[str, dict] = {}
    global_goal: Optional[dict] = None
    ledger_recs: Dict[int, dict] = {}
    max_ledger_id = 0
    scrim_games_seen = False
    scrim_panels_seen = False
    tax_events: List[dict] = []  # 마을 세금 명단·신고 기록
    forge_events: List[dict] = []  # 길드 사이트(/guild) 상점·예약·건의 기록

    try:
        # 통화 기록은 하루 합계 표에서 바로 읽고, 나머지 이벤트만 처음부터 다시 읽는다.
        # DB 읽기는 별도 스레드에서 해서 읽는 동안 봇이 멈추지 않게 한다.
        voice_records = await asyncio.to_thread(storage.get_voice_daily, guild.id)
        footer_texts = await asyncio.to_thread(storage.get_event_footers, guild.id, (storage.VOICE_LOG_PREFIX,))
        for footer_text in footer_texts:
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

            elif footer_text.startswith("VOICE_CONFIG:"):
                try:
                    cfg = json.loads(footer_text.replace("VOICE_CONFIG:", "").strip())
                    target_guild_id = int(cfg.get("guild_id", guild.id))
                    if target_guild_id != guild.id:
                        continue
                    if "voice_notice_channel_id" not in GUILD_SETTINGS_EXISTING_KEYS.get(target_guild_id, set()) and cfg.get("channel_id"):
                        set_guild_setting(target_guild_id, "voice_notice_channel_id", int(cfg["channel_id"]))
                    current_channel_id = get_guild_setting(target_guild_id, "voice_notice_channel_id")
                    if current_channel_id:
                        VOICE_NOTICE_CHANNELS[target_guild_id] = int(current_channel_id)
                except Exception:
                    continue

            elif footer_text.startswith("COUNTER_CONFIG:"):
                try:
                    cfg = json.loads(footer_text.replace("COUNTER_CONFIG:", "").strip())
                    target_guild_id = int(cfg.get("guild_id", guild.id))
                    if target_guild_id != guild.id:
                        continue
                    if "member_counter_channel_id" not in GUILD_SETTINGS_EXISTING_KEYS.get(target_guild_id, set()) and cfg.get("channel_id"):
                        set_guild_setting(target_guild_id, "member_counter_channel_id", int(cfg["channel_id"]))
                    current_channel_id = get_guild_setting(target_guild_id, "member_counter_channel_id")
                    if current_channel_id:
                        MEMBER_COUNTER_CHANNELS[target_guild_id] = int(current_channel_id)
                except Exception:
                    continue

            elif footer_text.startswith("WELCOME_CONFIG:"):
                try:
                    cfg = json.loads(footer_text.replace("WELCOME_CONFIG:", "").strip())
                    target_guild_id = int(cfg.get("guild_id", guild.id))
                    if target_guild_id != guild.id:
                        continue
                    if "welcome_channel_id" not in GUILD_SETTINGS_EXISTING_KEYS.get(target_guild_id, set()) and cfg.get("channel_id"):
                        set_guild_setting(target_guild_id, "welcome_channel_id", int(cfg["channel_id"]))
                    current_channel_id = get_guild_setting(target_guild_id, "welcome_channel_id")
                    if current_channel_id:
                        WELCOME_CHANNELS[target_guild_id] = int(current_channel_id)
                except Exception:
                    continue

            elif footer_text.startswith("VERIFY_ADMIN_CONFIG:"):
                try:
                    cfg = json.loads(footer_text.replace("VERIFY_ADMIN_CONFIG:", "").strip())
                    target_guild_id = int(cfg.get("guild_id", guild.id))
                    if target_guild_id != guild.id:
                        continue
                    if "verify_admin_channel_id" not in GUILD_SETTINGS_EXISTING_KEYS.get(target_guild_id, set()) and cfg.get("channel_id"):
                        set_guild_setting(target_guild_id, "verify_admin_channel_id", int(cfg["channel_id"]))
                    current_channel_id = get_guild_setting(target_guild_id, "verify_admin_channel_id")
                    if current_channel_id:
                        VERIFY_ADMIN_CHANNELS[target_guild_id] = int(current_channel_id)
                except Exception:
                    continue

            elif footer_text.startswith("AUDIT_FLAG:"):
                try:
                    flag_data = json.loads(footer_text.replace("AUDIT_FLAG:", "").strip())
                    g_id = int(flag_data.get("guild_id", guild.id))
                    if g_id != guild.id:
                        continue
                    SERVER_AUDIT_FLAGS.setdefault(guild.id, {})[flag_data["type"]] = flag_data["date"]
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

            elif footer_text.startswith("FORGE_LOG:"):
                try:
                    forge_events.append(json.loads(footer_text[len("FORGE_LOG:"):].strip()))
                except Exception:
                    continue

            elif footer_text.startswith("TAX_LOG:"):
                try:
                    tax_events.append(json.loads(footer_text[len("TAX_LOG:"):].strip()))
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

        # ⚔️ 내전 게임 목록은 DB 기록이 없을 때만 기본값을 쓴다.
        #    (관리자가 전부 지운 경우엔 SCRIM_GAMES 로그가 남아 있으므로 빈 목록이 유지된다.)
        if not scrim_games_seen and guild.id not in SCRIM_GAMES:
            SCRIM_GAMES[guild.id] = [dict(game) for game in SCRIM_DEFAULT_GAMES]
        if not scrim_panels_seen:
            SCRIM_PANELS.setdefault(guild.id, [])

        # 길드 사이트를 켠 봇이면 상점·예약 화면 상태를 다시 만든다 (꺼져 있으면 아무것도 안 함).
        guild_site_restore(guild.id, forge_events)

        VOICE_EXEMPTIONS[guild.id] = exempts
        VOICE_CUSTOM_GOALS[guild.id] = custom_goals
        LEDGER_RECORDS[guild.id] = ledger_recs
        LEDGER_NEXT_ID[guild.id] = max_ledger_id + 1
        TAX_STATES[guild.id] = guild_tax.build_state(tax_events)
        if global_goal:
            VOICE_GLOBAL_GOALS[guild.id] = global_goal
        elif guild.id in VOICE_GLOBAL_GOALS:
            del VOICE_GLOBAL_GOALS[guild.id]

    except Exception:
        await send_error_log(guild, "fetch_database_from_channel", traceback.format_exc())

    WARN_CACHE[guild.id] = warnings

    return warnings, voice_records

async def log_ledger_action(guild: discord.Guild, action: str, data: dict):
    payload = {"action": action, **data}
    storage.append_event(guild.id, "LEDGER_LOG", payload)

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

def log_tax_action(guild: discord.Guild, action: str, data: dict) -> None:
    """세금 기록 한 건을 저장하고 메모리에도 적용한다. 중간에 await 가 없어 신고 번호가 겹치지 않는다."""
    payload = {"action": action, **data}
    storage.append_event(guild.id, "TAX_LOG", payload)
    guild_tax.apply_event(TAX_STATES.setdefault(guild.id, guild_tax.new_state()), payload)

async def log_warning_action(guild: discord.Guild, user_id: int, action: str, data: dict):
    payload = {"user_id": user_id, "action": action, **data}
    storage.append_event(guild.id, "WARN_DATA", payload)

async def log_voice_exempt_action(guild: discord.Guild, user_id: int, action: str, data: dict):
    payload = {"user_id": user_id, "action": action, **data}
    storage.append_event(guild.id, "VOICE_EXEMPT", payload)

    VOICE_EXEMPTIONS.setdefault(guild.id, {})
    u_str = str(user_id)
    if action == "add":
        VOICE_EXEMPTIONS[guild.id][u_str] = {
            "start": str(data.get("start") or ""),
            "until": data["until"],
            "reason": data["reason"],
        }
    elif action == "remove":
        VOICE_EXEMPTIONS[guild.id].pop(u_str, None)

    # 💰 휴가가 바뀌면 세금 목표도 바로 바뀐다. 실패해도 휴가 등록은 그대로 끝낸다.
    try:
        sync_tax_members(guild)
    except Exception:
        await send_error_log(guild, "휴가 변경 뒤 세금 목표 갱신 실패", traceback.format_exc())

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
    payload = {"user_id": user_id, "action": action, **data}
    storage.append_event(guild.id, "VOICE_GOAL", payload)

    VOICE_CUSTOM_GOALS.setdefault(guild.id, {})
    u_str = str(user_id)
    if action == "set":
        VOICE_CUSTOM_GOALS[guild.id][u_str] = {
            "week_start": data["week_start"],
            "target_sec": int(data["target_sec"]),
            "reason": data.get("reason", "")
        }
    elif action == "reset":
        VOICE_CUSTOM_GOALS[guild.id].pop(u_str, None)

async def log_voice_global_goal_action(guild: discord.Guild, action: str, data: dict):
    payload = {"action": action, **data}
    storage.append_event(guild.id, "VOICE_GLOBAL_GOAL", payload)

    if action == "set":
        VOICE_GLOBAL_GOALS[guild.id] = {
            "week_start": data["week_start"],
            "target_sec": int(data["target_sec"]),
            "reason": data.get("reason", "")
        }
    elif action == "reset":
        VOICE_GLOBAL_GOALS.pop(guild.id, None)

async def log_voice_duration(guild: discord.Guild, user_id: int, date_str: str, duration_sec: int):
    if duration_sec <= 0:
        return
    payload = {"date": date_str, "user_id": user_id, "duration": duration_sec}
    storage.append_event(guild.id, "VOICE_LOG", payload)

    VOICE_DAILY_CACHE.setdefault(guild.id, {}).setdefault(date_str, {})
    u_str = str(user_id)
    VOICE_DAILY_CACHE[guild.id][date_str][u_str] = VOICE_DAILY_CACHE[guild.id][date_str].get(u_str, 0) + duration_sec

    bot.dispatch("momo_voice_duration", guild, user_id, date_str, duration_sec)





async def log_audit_flag(guild: discord.Guild, flag_type: str, date_str: str):
    payload = {"guild_id": guild.id, "type": flag_type, "date": date_str}
    storage.append_event(guild.id, "AUDIT_FLAG", payload)
    SERVER_AUDIT_FLAGS.setdefault(guild.id, {})[flag_type] = date_str

async def update_member_counter(guild: discord.Guild):
    if not momo_feature(guild.id, "member_counter"):
        return
    channel_id = MEMBER_COUNTER_CHANNELS.get(guild.id)
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if not channel or not isinstance(channel, discord.VoiceChannel):
        return
    human_count = len([m for m in guild.members if not m.bot])
    new_name = f"👥┇ 전체인원: {human_count}명"
    if channel.name != new_name:
        try:
            await channel.edit(name=new_name)
        except discord.Forbidden as e:
            print(f"[인원수 채널] 권한 부족: {e}")
        except discord.HTTPException as e:
            print(f"[인원수 채널] API 오류: {e}")
