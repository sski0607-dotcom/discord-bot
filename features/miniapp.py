"""MOMO 공통 기능: 미니앱 전용 API (/miniapp/api/*).

명령어 카테고리에 속하지 않고 여러 곳에서 함께 쓰는 기능입니다.
"""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from commands.voice import (  # noqa: F401
        get_current_week_monday,
    )
    from features.database import (  # noqa: F401
        fetch_database_from_channel,
    )
    from commands.vacation import (  # noqa: F401
        _find_vacation_notice_channel,
    )

__all__ = [
    'MINIAPP_API_ACTOR',
    'MINIAPP_ACTIONS',
    '_check_miniapp_token',
    '_opt_func',
    '_on_bot_loop',
    '_find_guild_member_by_name',
    '_miniapp_guild',
    '_miniapp_build_snapshot',
    '_miniapp_run_action',
    'miniapp_snapshot',
    'miniapp_action',
]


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
    if os.getenv("MOMO_ENABLE_LEGACY_MINIAPP", "0") != "1":
        return False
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
    # 미니앱은 현재 단일 서버 대상 API이므로 대상 서버를 명시적으로 지정한다.
    # GUILD_ID가 없을 때 첫 번째 서버를 임의 선택하면 다른 고객 서버를 조작할 위험이 있다.
    if not GUILD_ID:
        raise RuntimeError("미니앱 대상 서버 GUILD_ID가 설정되지 않았습니다.")
    guild = bot.get_guild(GUILD_ID)
    if guild is None:
        raise RuntimeError("GUILD_ID에 해당하는 Discord 서버를 찾을 수 없습니다.")
    return guild


async def _miniapp_build_snapshot(force_sync: bool = False) -> dict:
    guild = _miniapp_guild()

    if force_sync or guild.id not in VOICE_DAILY_CACHE:
        _, records = await fetch_database_from_channel(guild)
        VOICE_DAILY_CACHE[guild.id] = records
    else:
        records = VOICE_DAILY_CACHE.get(guild.id, {})
    warn_cache = globals().get("WARN_CACHE")
    warnings = warn_cache.get(guild.id, {}) if isinstance(warn_cache, dict) else {}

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
        sess = VOICE_ACTIVE_SESSIONS.get((guild.id, m.id))
        if sess and sess.get("active") and sess.get("start_time"):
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
            "roles": [r.name for r in m.roles if r.id in get_tracked_role_ids(guild.id)],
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
        announcement_channel_id = get_guild_setting(guild.id, "announcement_channel_id")
        channel = guild.get_channel(int(announcement_channel_id)) if announcement_channel_id else None
        if channel is None and announcement_channel_id:
            try:
                channel = await bot.fetch_channel(int(announcement_channel_id))
            except Exception:
                channel = None
        if channel is None or not isinstance(channel, discord.TextChannel):
            raise ValueError("공지 채널이 설정되지 않았습니다. `/설정`의 채널 설정에서 공지 채널을 먼저 지정하세요.")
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
        warnings, _ = await fetch_database_from_channel(guild)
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
                    color=MOMO_THEME_COLOR,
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
                    color=MOMO_THEME_COLOR,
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
