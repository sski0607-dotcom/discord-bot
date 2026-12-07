"""길드원용 대장장이 예약 · 휴가 · 대여 장부 · 관리진 설정 웹사이트.

bot.py 의 Flask 앱에 `/guild` 경로로 마운트된다.

- Discord OAuth2 로그인 (DISCORD_CLIENT_ID / DISCORD_CLIENT_SECRET / DISCORD_REDIRECT_URI 재사용)
  · Discord 개발자 포털에 등록된 redirect URI 가 /admin/callback 이어도 동작하도록
    /guild/callback, /admin/callback, 환경변수 경로를 모두 같은 핸들러로 연결한다.
  · 환경변수가 없으면 봇을 죽이지 않고 경고 로그만 남긴 뒤 503 안내 화면을 보여준다.
- 역할 자동 구분: 관리진 / 대장장이 / 일반 길드원
- 대장장이 제작 슬롯 개설·마감, 길드원 1·2시간 예약, 중복 예약 서버 차단
- 휴가 현황(VOICE_EXEMPTIONS) · 대여 장부(LEDGER_RECORDS) 조회
- 관리진 설정(대장장이 역할명·비로그인 공개 열람·최대 예약 시간·공지)
- 모든 변경은 WARN_LOG_CHANNEL_ID 채널에 `FORGE_LOG:{json}` 임베드로 영구 기록되고
  bot.fetch_database_from_channel 이 재기동 시 rebuild_forge_state 로 복원한다.
"""

import asyncio
import copy
import hmac
import json
import logging
import os
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from urllib.parse import urlencode, urlsplit

import discord
import requests
from flask import jsonify, redirect, render_template, request, session

DISCORD_API = "https://discord.com/api/v10"
KST = timezone(timedelta(hours=9))
LOG = logging.getLogger("guild_web")

DEFAULT_SETTINGS = {
    "blacksmith_role": "대장장이",
    "public_view": False,
    "max_hours": 2,
    "notice": "대장장이 제작 예약은 1시간 또는 2시간 단위로 신청할 수 있습니다. 예약 시간 5분 전까지 도착해 주세요.",
}

MAX_SLOT_HOURS = 12
MAX_COMMENT = 200
MAX_MEMO = 200
MAX_NOTICE = 500
MAX_ROLE_NAME = 30

# {guild_id: {"slots": {...}, "reservations": {...}, "settings": {...}, "next_slot_id": int, "next_res_id": int}}
FORGE_STATE: Dict[int, dict] = {}
_STATE_LOCK = threading.RLock()
# 웹 쓰기 요청 직렬화 전용 (디스코드 네트워크 기록을 기다리는 동안에도 _STATE_LOCK 은 짧게만 잡는다)
_ACTION_LOCK = threading.Lock()


class ForgeError(Exception):
    """사용자에게 그대로 보여줄 수 있는 검증/권한 오류."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


class BotNotReady(RuntimeError):
    """디스코드 봇이 아직 준비되지 않아 길드 데이터를 읽을 수 없는 상태."""


# ---------------------------------------------------------------------------
# 시간/날짜 도우미
# ---------------------------------------------------------------------------
_HHMM = re.compile(r"^(\d{1,2}):(\d{2})$")


def now_kst() -> datetime:
    return datetime.now(KST)


def today_str() -> str:
    return now_kst().strftime("%Y-%m-%d")


def parse_time_minutes(value, *, allow_24: bool = False, field: str = "시간") -> int:
    text = str(value if value is not None else "").strip()
    match = _HHMM.match(text)
    if not match:
        raise ForgeError(f"{field}은 HH:00 형식(예: 09:00)으로 입력하세요.")
    hour = int(match.group(1))
    minute = int(match.group(2))
    if minute != 0:
        raise ForgeError(f"{field}은 정각(HH:00)만 입력할 수 있습니다.")
    if hour == 24 and allow_24:
        return 24 * 60
    if hour > 23:
        raise ForgeError(f"{field}은 00:00~23:00 사이여야 합니다.")
    return hour * 60


def fmt_minutes(minutes: int) -> str:
    if minutes >= 24 * 60:
        return "24:00"
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def hhmm_to_min(value) -> int:
    try:
        return parse_time_minutes(value, allow_24=True)
    except ForgeError:
        return 0


def parse_date(value) -> str:
    text = str(value if value is not None else "").strip()
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise ForgeError("날짜는 YYYY-MM-DD 형식이어야 합니다.")
    return text


def _clean_text(value, max_len: int, label: str, required: bool = False) -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        if required:
            raise ForgeError(f"{label}을(를) 입력하세요.")
        return ""
    if len(text) > max_len:
        raise ForgeError(f"{label}은(는) {max_len}자 이내로 입력하세요.")
    return text


def _to_int(value, label: str = "번호") -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise ForgeError(f"{label} 값이 올바르지 않습니다.")


# ---------------------------------------------------------------------------
# 상태(메모리) + 이벤트 적용
# ---------------------------------------------------------------------------
def _blank_state() -> dict:
    return {
        "slots": {},
        "reservations": {},
        "settings": dict(DEFAULT_SETTINGS),
        "next_slot_id": 1,
        "next_res_id": 1,
    }


def get_state(guild_id: int) -> dict:
    with _STATE_LOCK:
        state = FORGE_STATE.get(guild_id)
        if not isinstance(state, dict):
            state = _blank_state()
            FORGE_STATE[guild_id] = state
        if not isinstance(state.get("slots"), dict):
            state["slots"] = {}
        if not isinstance(state.get("reservations"), dict):
            state["reservations"] = {}
        settings = state.get("settings")
        if not isinstance(settings, dict):
            settings = {}
            state["settings"] = settings
        for key, value in _blank_state()["settings"].items():
            settings.setdefault(key, value)
        if not isinstance(state.get("next_slot_id"), int):
            state["next_slot_id"] = 1
        if not isinstance(state.get("next_res_id"), int):
            state["next_res_id"] = 1
        return state


def apply_event(state: dict, event: dict) -> None:
    """DB 로그 이벤트 하나를 메모리 상태에 반영한다. (재기동 복원에도 그대로 사용)"""
    if not isinstance(event, dict):
        return
    action = event.get("action")
    if action == "settings":
        settings = state.setdefault("settings", {})
        for key in ("blacksmith_role", "public_view", "max_hours", "notice"):
            if key in event:
                settings[key] = event[key]
        settings["updated_at"] = event.get("at", "")
        settings["updated_by"] = event.get("actor_name", "")
        return

    try:
        event_id = int(event.get("id"))
    except (TypeError, ValueError):
        return

    if action == "slot_open":
        state.setdefault("slots", {})[event_id] = {
            "id": event_id,
            "blacksmith_id": str(event.get("blacksmith_id", "")),
            "blacksmith_name": event.get("blacksmith_name", ""),
            "date": event.get("date", ""),
            "start": event.get("start", ""),
            "end": event.get("end", ""),
            "comment": event.get("comment", ""),
            "created_at": event.get("created_at") or event.get("at", ""),
            "created_by": str(event.get("actor_id", "")),
            "closed": False,
            "closed_at": "",
        }
        cur = state.get("next_slot_id") or 1
        state["next_slot_id"] = max(int(cur), event_id + 1)
        # 닫힘 이벤트가 먼저 복원된 경우(비정상 순서)를 위한 방어는 하지 않는다.

    elif action == "slot_close":
        slot = state.get("slots", {}).get(event_id)
        if slot:
            slot["closed"] = True
            slot["closed_at"] = event.get("at", "")

    elif action == "reserve":
        state.setdefault("reservations", {})[event_id] = {
            "id": event_id,
            "slot_id": int(event.get("slot_id") or 0),
            "blacksmith_id": str(event.get("blacksmith_id", "")),
            "blacksmith_name": event.get("blacksmith_name", ""),
            "date": event.get("date", ""),
            "start": event.get("start", ""),
            "hours": int(event.get("hours") or 1),
            "user_id": str(event.get("user_id", "")),
            "user_name": event.get("user_name", ""),
            "memo": event.get("memo", ""),
            "status": "active",
            "created_at": event.get("at", ""),
            "closed_at": "",
            "closed_by": "",
        }
        cur = state.get("next_res_id") or 1
        state["next_res_id"] = max(int(cur), event_id + 1)

    elif action in ("cancel", "done"):
        reservation = state.get("reservations", {}).get(event_id)
        if reservation and reservation.get("status") == "active":
            reservation["status"] = "canceled" if action == "cancel" else "done"
            reservation["closed_at"] = event.get("at", "")
            reservation["closed_by"] = event.get("actor_name", "")


def rebuild_forge_state(guild_id: int, events: List[dict]) -> None:
    """채널에 쌓인 FORGE_LOG 이벤트들로 상태를 처음부터 다시 만든다."""
    state = _blank_state()
    for event in events or []:
        try:
            apply_event(state, event)
        except Exception:  # 깨진 로그 한 건이 전체 복원을 막지 않게 한다
            continue
    with _STATE_LOCK:
        FORGE_STATE[guild_id] = state


# ---------------------------------------------------------------------------
# 슬롯/예약 계산
# ---------------------------------------------------------------------------
def _occupied_ranges(state: dict, blacksmith_id: str, date: str) -> List[tuple]:
    ranges = []
    for reservation in state.get("reservations", {}).values():
        if reservation.get("status") != "active":
            continue
        if str(reservation.get("blacksmith_id")) != str(blacksmith_id):
            continue
        if reservation.get("date") != date:
            continue
        start = hhmm_to_min(reservation.get("start"))
        end = start + int(reservation.get("hours") or 1) * 60
        ranges.append((start, end))
    return ranges


def available_starts(state: dict, slot: dict, hours: int) -> List[str]:
    """슬롯 안에서 hours 시간 예약이 가능한 시작 시각들."""
    slot_start = hhmm_to_min(slot.get("start"))
    slot_end = hhmm_to_min(slot.get("end"))
    occupied = _occupied_ranges(state, slot.get("blacksmith_id", ""), slot.get("date", ""))
    result = []
    cursor = slot_start
    while cursor + hours * 60 <= slot_end:
        end = cursor + hours * 60
        if not any(cursor < occ_end and occ_start < end for occ_start, occ_end in occupied):
            result.append(fmt_minutes(cursor))
        cursor += 60
    return result


def _user_overlaps(state: dict, user_id: str, date: str, start: int, end: int, skip_id: int = 0) -> bool:
    for reservation in state.get("reservations", {}).values():
        if reservation.get("status") != "active":
            continue
        if str(reservation.get("user_id")) != str(user_id):
            continue
        if reservation.get("date") != date:
            continue
        if skip_id and int(reservation.get("id") or 0) == skip_id:
            continue
        res_start = hhmm_to_min(reservation.get("start"))
        res_end = res_start + int(reservation.get("hours") or 1) * 60
        if start < res_end and res_start < end:
            return True
    return False


# ---------------------------------------------------------------------------
# 이벤트 빌더 (검증 + 정규화). 실제 반영은 apply_event.
# ---------------------------------------------------------------------------
def build_slot_open_event(state: dict, actor: dict, payload: dict, today: Optional[str] = None) -> dict:
    if not (actor.get("is_admin") or actor.get("is_blacksmith")):
        raise ForgeError("대장장이 역할 보유자만 제작 시간을 열 수 있습니다.", 403)

    date = parse_date(payload.get("date"))
    today_value = today or today_str()
    if date < today_value:
        raise ForgeError("지난 날짜에는 제작 시간을 열 수 없습니다.")
    start = parse_time_minutes(payload.get("start"), field="시작 시간")
    end = parse_time_minutes(payload.get("end"), allow_24=True, field="종료 시간")
    if end <= start:
        raise ForgeError("종료 시간은 시작 시간보다 뒤여야 합니다.")
    if end - start < 60:
        raise ForgeError("제작 시간은 최소 1시간 이상이어야 합니다.")
    if end - start > MAX_SLOT_HOURS * 60:
        raise ForgeError(f"한 번에 최대 {MAX_SLOT_HOURS}시간까지 열 수 있습니다.")
    if date == today_value:
        now = now_kst()
        now_min = now.hour * 60 + now.minute
        if end <= now_min:
            raise ForgeError("이미 지난 시간대입니다.")

    comment = _clean_text(payload.get("comment"), MAX_COMMENT, "코멘트")

    for slot in state.get("slots", {}).values():
        if str(slot.get("blacksmith_id")) != str(actor.get("id")):
            continue
        if slot.get("date") != date or slot.get("closed"):
            continue
        slot_start = hhmm_to_min(slot.get("start"))
        slot_end = hhmm_to_min(slot.get("end"))
        if start < slot_end and slot_start < end:
            raise ForgeError("같은 날짜에 이미 열어 둔 시간대와 겹칩니다.", 409)

    slot_id = int(state.get("next_slot_id") or 1)
    return {
        "action": "slot_open",
        "id": slot_id,
        "blacksmith_id": str(actor.get("id")),
        "blacksmith_name": actor.get("name", ""),
        "date": date,
        "start": fmt_minutes(start),
        "end": fmt_minutes(end),
        "comment": comment,
        "created_at": now_kst().strftime("%Y-%m-%d %H:%M"),
        "actor_id": str(actor.get("id")),
        "actor_name": actor.get("name", ""),
        "at": now_kst().strftime("%Y-%m-%d %H:%M"),
    }


def build_slot_close_event(state: dict, actor: dict, payload: dict) -> dict:
    slot_id = _to_int(payload.get("slot_id"), "슬롯 번호")
    slot = state.get("slots", {}).get(slot_id)
    if not slot:
        raise ForgeError("해당 제작 시간대를 찾을 수 없습니다.", 404)
    if not (actor.get("is_admin") or str(slot.get("blacksmith_id")) == str(actor.get("id"))):
        raise ForgeError("본인이 연 시간대만 닫을 수 있습니다.", 403)
    if slot.get("closed"):
        raise ForgeError("이미 닫힌 시간대입니다.", 409)
    active = [
        r for r in state.get("reservations", {}).values()
        if r.get("status") == "active" and int(r.get("slot_id") or 0) == slot_id
    ]
    if active:
        raise ForgeError(f"예약이 {len(active)}건 남아 있어 닫을 수 없습니다. 먼저 예약을 취소하거나 완료 처리하세요.", 409)
    return {
        "action": "slot_close",
        "id": slot_id,
        "at": now_kst().strftime("%Y-%m-%d %H:%M"),
        "actor_id": str(actor.get("id")),
        "actor_name": actor.get("name", ""),
    }


def build_reserve_event(state: dict, actor: dict, payload: dict, today: Optional[str] = None) -> dict:
    slot_id = _to_int(payload.get("slot_id"), "슬롯 번호")
    slot = state.get("slots", {}).get(slot_id)
    if not slot:
        raise ForgeError("해당 제작 시간대를 찾을 수 없습니다.", 404)
    if slot.get("closed"):
        raise ForgeError("닫힌 시간대입니다.", 409)

    today_value = today or today_str()
    date = slot.get("date", "")
    if date < today_value:
        raise ForgeError("지난 날짜에는 예약할 수 없습니다.")

    settings = state.get("settings", {})
    try:
        max_hours = int(settings.get("max_hours") or 2)
    except (TypeError, ValueError):
        max_hours = 2
    try:
        hours = int(payload.get("hours") or 1)
    except (TypeError, ValueError):
        raise ForgeError("이용 시간은 1시간 또는 2시간입니다.")
    if hours not in (1, 2):
        raise ForgeError("이용 시간은 1시간 또는 2시간만 선택할 수 있습니다.")
    if hours > max_hours:
        raise ForgeError(f"현재 설정상 최대 {max_hours}시간까지 예약할 수 있습니다.")

    if str(slot.get("blacksmith_id")) == str(actor.get("id")):
        raise ForgeError("본인이 연 시간대는 예약할 수 없습니다.")

    start = parse_time_minutes(payload.get("start"), field="시작 시간")
    end = start + hours * 60
    slot_start = hhmm_to_min(slot.get("start"))
    slot_end = hhmm_to_min(slot.get("end"))
    if start < slot_start or end > slot_end:
        raise ForgeError("선택한 시간이 열린 시간대를 벗어납니다.")

    if date == today_value:
        now = now_kst()
        if start < now.hour * 60 + now.minute:
            raise ForgeError("이미 지난 시간은 예약할 수 없습니다.")

    for occ_start, occ_end in _occupied_ranges(state, slot.get("blacksmith_id", ""), date):
        if start < occ_end and occ_start < end:
            raise ForgeError("이미 예약된 시간과 겹칩니다.", 409)

    if _user_overlaps(state, str(actor.get("id")), date, start, end):
        raise ForgeError("같은 시간에 이미 다른 예약이 있습니다.", 409)

    memo = _clean_text(payload.get("memo"), MAX_MEMO, "제작 메모")
    reservation_id = int(state.get("next_res_id") or 1)
    return {
        "action": "reserve",
        "id": reservation_id,
        "slot_id": slot_id,
        "blacksmith_id": str(slot.get("blacksmith_id")),
        "blacksmith_name": slot.get("blacksmith_name", ""),
        "date": date,
        "start": fmt_minutes(start),
        "hours": hours,
        "user_id": str(actor.get("id")),
        "user_name": actor.get("name", ""),
        "memo": memo,
        "at": now_kst().strftime("%Y-%m-%d %H:%M"),
        "actor_id": str(actor.get("id")),
        "actor_name": actor.get("name", ""),
    }


def _reservation_for_actor(state: dict, actor: dict, payload: dict, *, require_status: bool = True) -> dict:
    reservation_id = _to_int(payload.get("reservation_id"), "예약 번호")
    reservation = state.get("reservations", {}).get(reservation_id)
    if not reservation:
        raise ForgeError("해당 예약을 찾을 수 없습니다.", 404)
    if require_status and reservation.get("status") != "active":
        raise ForgeError("이미 취소되었거나 완료된 예약입니다.", 409)
    return reservation


def build_cancel_event(state: dict, actor: dict, payload: dict) -> dict:
    reservation = _reservation_for_actor(state, actor, payload)
    is_owner = str(reservation.get("user_id")) == str(actor.get("id"))
    is_blacksmith = str(reservation.get("blacksmith_id")) == str(actor.get("id"))
    if not (is_owner or is_blacksmith or actor.get("is_admin")):
        raise ForgeError("본인 예약 또는 본인이 연 시간대의 예약만 취소할 수 있습니다.", 403)
    if is_owner:
        by = "예약자"
    elif is_blacksmith:
        by = "대장장이"
    else:
        by = "관리진"
    return {
        "action": "cancel",
        "id": int(reservation["id"]),
        "by": by,
        "at": now_kst().strftime("%Y-%m-%d %H:%M"),
        "actor_id": str(actor.get("id")),
        "actor_name": actor.get("name", ""),
    }


def build_done_event(state: dict, actor: dict, payload: dict) -> dict:
    reservation = _reservation_for_actor(state, actor, payload)
    is_blacksmith = str(reservation.get("blacksmith_id")) == str(actor.get("id"))
    if not (is_blacksmith or actor.get("is_admin")):
        raise ForgeError("대장장이 또는 관리진만 완료 처리할 수 있습니다.", 403)
    return {
        "action": "done",
        "id": int(reservation["id"]),
        "at": now_kst().strftime("%Y-%m-%d %H:%M"),
        "actor_id": str(actor.get("id")),
        "actor_name": actor.get("name", ""),
    }


def build_settings_event(state: dict, actor: dict, payload: dict) -> dict:
    if not actor.get("is_admin"):
        raise ForgeError("관리진만 설정을 변경할 수 있습니다.", 403)
    role_name = _clean_text(payload.get("blacksmith_role"), MAX_ROLE_NAME, "대장장이 역할명", required=True)
    public_view = payload.get("public_view", False)
    if not isinstance(public_view, bool):
        raise ForgeError("공개 열람 설정이 올바르지 않습니다.")
    try:
        max_hours = int(payload.get("max_hours", 2))
    except (TypeError, ValueError):
        raise ForgeError("최대 예약 시간은 1 또는 2시간입니다.")
    if max_hours not in (1, 2):
        raise ForgeError("최대 예약 시간은 1 또는 2시간입니다.")
    notice = _clean_text(payload.get("notice"), MAX_NOTICE, "공지 문구")
    return {
        "action": "settings",
        "blacksmith_role": role_name,
        "public_view": public_view,
        "max_hours": max_hours,
        "notice": notice,
        "at": now_kst().strftime("%Y-%m-%d %H:%M"),
        "actor_id": str(actor.get("id")),
        "actor_name": actor.get("name", ""),
    }


# ---------------------------------------------------------------------------
# 디스코드 회원 정보
# ---------------------------------------------------------------------------
def is_admin_member(member) -> bool:
    perms = getattr(member, "guild_permissions", None)
    if not perms:
        return False
    return bool(
        getattr(perms, "administrator", False)
        or getattr(perms, "manage_guild", False)
        or getattr(perms, "moderate_members", False)
        or getattr(perms, "kick_members", False)
    )


def has_role_name(member, role_name: str) -> bool:
    target = str(role_name or "").strip().casefold()
    if not target:
        return False
    for role in getattr(member, "roles", None) or []:
        name = str(getattr(role, "name", "") or "").casefold()
        if name == target or target in name:
            return True
    return False


def member_view(member, role_name: str) -> dict:
    is_admin = is_admin_member(member)
    is_blacksmith = is_admin or has_role_name(member, role_name)
    return {
        "id": str(member.id),
        "name": getattr(member, "display_name", None) or getattr(member, "name", "") or str(member.id),
        "is_admin": is_admin,
        "is_blacksmith": is_blacksmith,
        "role": "admin" if is_admin else ("blacksmith" if is_blacksmith else "member"),
    }


def _member_name(member) -> str:
    return getattr(member, "display_name", None) or getattr(member, "name", "") or str(getattr(member, "id", ""))


# ---------------------------------------------------------------------------
# 웹 앱
# ---------------------------------------------------------------------------
class GuildWeb:
    def __init__(self, app, bot, bot_globals, *, runner=None, testing: bool = False):
        self.app = app
        self.bot = bot
        self.b = bot_globals or {}
        self.runner = runner
        self.client_id = (os.environ.get("DISCORD_CLIENT_ID") or "").strip()
        self.client_secret = (os.environ.get("DISCORD_CLIENT_SECRET") or "").strip()
        self.redirect_uri = (os.environ.get("DISCORD_REDIRECT_URI") or "").strip()
        self.oauth_ready = bool(self.client_id and self.client_secret and self.redirect_uri)
        try:
            self.guild_id = int(self.b.get("GUILD_ID") or 0)
        except (TypeError, ValueError):
            self.guild_id = 0
        self._resolved_key = 0

        secret = os.environ.get("WEB_SESSION_SECRET", "")
        if len(secret) < 32:
            secret = secrets.token_urlsafe(32)
            LOG.warning(
                "WEB_SESSION_SECRET(32자 이상)이 없어 임시 세션 키를 사용합니다. "
                "재배포 시 다시 로그인해야 합니다."
            )
        if not app.secret_key:
            app.secret_key = secret
        app.config.setdefault("SESSION_COOKIE_SECURE", not testing)
        app.config.setdefault("SESSION_COOKIE_HTTPONLY", True)
        app.config.setdefault("SESSION_COOKIE_SAMESITE", "Lax")
        app.config.setdefault("PERMANENT_SESSION_LIFETIME", timedelta(days=7))
        app.config.setdefault("MAX_CONTENT_LENGTH", 64 * 1024)

        if not self.oauth_ready:
            LOG.warning(
                "DISCORD_CLIENT_ID / DISCORD_CLIENT_SECRET / DISCORD_REDIRECT_URI 중 일부가 없어 "
                "/guild 로그인을 사용할 수 없습니다. (봇은 계속 동작)"
            )

        self._register_routes()

    # ---------------- 상태/브리지 ----------------
    def _key(self) -> int:
        if self.guild_id:
            return self.guild_id
        if self._resolved_key:
            return self._resolved_key
        try:
            self._resolved_key = int(self.bot.guilds[0].id)
        except Exception:
            return 0
        return self._resolved_key

    def _state(self) -> dict:
        return get_state(self._key())

    def _call(self, coro):
        if self.runner is not None:
            return self.runner(coro)
        try:
            loop = getattr(self.bot, "loop", None)
            ready = bool(
                loop is not None
                and loop.is_running()
                and getattr(self.bot, "is_ready", lambda: False)()
            )
        except Exception:
            ready = False
        if not ready:
            coro.close()
            raise BotNotReady("디스코드 봇이 아직 준비되지 않았습니다.")
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=25)

    async def _guild(self):
        guild = None
        if self.guild_id:
            guild = self.bot.get_guild(self.guild_id)
        if guild is None:
            guilds = getattr(self.bot, "guilds", None) or []
            guild = guilds[0] if guilds else None
        if guild is None:
            raise RuntimeError("대상 Discord 서버를 찾을 수 없습니다.")
        return guild

    async def _member_info(self, uid: int, role_name: str):
        guild = await self._guild()
        member = guild.get_member(uid)
        if member is None:
            try:
                member = await guild.fetch_member(uid)
            except Exception:
                member = None
        if member is None or getattr(member, "bot", False):
            return None
        return member_view(member, role_name)

    def _current_actor(self):
        uid = session.get("uid")
        if not uid:
            return None
        try:
            uid_int = int(uid)
        except (TypeError, ValueError):
            session.clear()
            return None
        role_name = self._state()["settings"].get("blacksmith_role") or DEFAULT_SETTINGS["blacksmith_role"]
        try:
            info = self._call(self._member_info(uid_int, role_name))
        except BotNotReady:
            raise
        except RuntimeError as exc:
            raise BotNotReady(str(exc) or "디스코드 봇이 아직 준비되지 않았습니다.")
        if info is None:
            session.clear()
            return None
        return info

    def _check_csrf(self) -> bool:
        token = request.headers.get("X-CSRF-Token", "")
        expected = str(session.get("csrf", ""))
        if not token or not expected:
            return False
        try:
            return hmac.compare_digest(token, expected)
        except TypeError:
            return False

    # ---------------- 데이터 페이로드 ----------------
    async def _snapshot_payload(self) -> dict:
        guild = await self._guild()
        b = self.b
        with _STATE_LOCK:
            settings = dict(self._state()["settings"])
        names = {}
        for member in getattr(guild, "members", []) or []:
            names[str(member.id)] = _member_name(member)

        today = now_kst().date()
        exemptions = (b.get("VOICE_EXEMPTIONS") or {}).get(guild.id, {}) or {}
        vacations = []
        for uid, info in exemptions.items():
            if not isinstance(info, dict):
                continue
            until_text = str(info.get("until") or "")
            try:
                until = datetime.strptime(until_text, "%Y-%m-%d").date()
            except ValueError:
                continue
            if until < today:
                continue
            vacations.append({
                "user_id": str(uid),
                "name": names.get(str(uid)) or f"길드원({uid})",
                "start": str(info.get("start") or ""),
                "until": until_text,
                "reason": str(info.get("reason") or ""),
                "days_left": (until - today).days,
            })
        vacations.sort(key=lambda item: (item["until"], item["name"]))

        ledger = []
        ledger_map = (b.get("LEDGER_RECORDS") or {}).get(guild.id, {}) or {}
        for record in ledger_map.values():
            if not isinstance(record, dict):
                continue
            ledger.append({
                "id": int(record.get("id") or 0),
                "lender_name": record.get("lender_name") or names.get(str(record.get("lender_id")), ""),
                "borrower_name": record.get("borrower_name") or names.get(str(record.get("borrower_id")), ""),
                "item": record.get("item", ""),
                "memo": record.get("memo", ""),
                "date": record.get("date", ""),
                "status": record.get("status", "active"),
                "done_date": record.get("done_date", ""),
            })
        ledger.sort(key=lambda item: item["id"], reverse=True)
        active_count = sum(1 for item in ledger if item["status"] != "done")

        return {
            "vacations": vacations,
            "ledger": ledger,
            "ledger_summary": {
                "total": len(ledger),
                "active": active_count,
                "done": len(ledger) - active_count,
            },
            "settings": settings,
            "today": today_str(),
            "updated_at": now_kst().strftime("%Y-%m-%d %H:%M"),
        }

    async def _forge_payload(self, actor: Optional[dict]) -> dict:
        guild = await self._guild()
        with _STATE_LOCK:
            state = copy.deepcopy(self._state())
        settings = dict(state["settings"])
        role_name = settings.get("blacksmith_role") or DEFAULT_SETTINGS["blacksmith_role"]
        try:
            max_hours = int(settings.get("max_hours") or 2)
        except (TypeError, ValueError):
            max_hours = 2
        actor_id = str(actor.get("id")) if actor else ""

        members = list(getattr(guild, "members", []) or [])
        names = {str(m.id): _member_name(m) for m in members}
        blacksmiths = []
        for member in members:
            if getattr(member, "bot", False):
                continue
            view = member_view(member, role_name)
            if view["is_blacksmith"]:
                blacksmiths.append({"id": view["id"], "name": view["name"], "is_admin": view["is_admin"]})
        known_blacksmith_ids = {item["id"] for item in blacksmiths}
        for slot in state["slots"].values():
            blacksmith_id = str(slot.get("blacksmith_id"))
            if blacksmith_id not in known_blacksmith_ids:
                blacksmiths.append({
                    "id": blacksmith_id,
                    "name": slot.get("blacksmith_name") or names.get(blacksmith_id) or f"대장장이({blacksmith_id})",
                    "is_admin": False,
                })
                known_blacksmith_ids.add(blacksmith_id)
        blacksmiths.sort(key=lambda item: item["name"])

        today = today_str()
        reservations_by_slot: Dict[int, list] = {}
        for reservation in state["reservations"].values():
            if reservation.get("status") == "canceled":
                continue
            slot_id = int(reservation.get("slot_id") or 0)
            reservations_by_slot.setdefault(slot_id, []).append({
                "id": int(reservation["id"]),
                "slot_id": slot_id,
                "user_id": str(reservation.get("user_id", "")),
                "user_name": reservation.get("user_name", ""),
                "start": reservation.get("start", ""),
                "end": fmt_minutes(hhmm_to_min(reservation.get("start")) + int(reservation.get("hours") or 1) * 60),
                "hours": int(reservation.get("hours") or 1),
                "memo": reservation.get("memo", ""),
                "status": reservation.get("status", "active"),
                "closed_at": reservation.get("closed_at", ""),
                "mine": bool(actor_id) and str(reservation.get("user_id")) == actor_id,
            })

        slots = []
        for slot in state["slots"].values():
            slot_id = int(slot.get("id") or 0)
            is_owner = bool(actor_id) and str(slot.get("blacksmith_id")) == actor_id
            if slot.get("closed") and not is_owner:
                continue
            if slot.get("date", "") < today and not is_owner:
                continue
            slot_reservations = reservations_by_slot.get(slot_id, [])
            active_reservations = [r for r in slot_reservations if r["status"] == "active"]
            availability = {"1": available_starts(state, slot, 1)}
            if max_hours >= 2:
                availability["2"] = available_starts(state, slot, 2)
            slots.append({
                "id": slot_id,
                "blacksmith_id": str(slot.get("blacksmith_id", "")),
                "blacksmith_name": slot.get("blacksmith_name", ""),
                "date": slot.get("date", ""),
                "start": slot.get("start", ""),
                "end": slot.get("end", ""),
                "comment": slot.get("comment", ""),
                "closed": bool(slot.get("closed")),
                "created_at": slot.get("created_at", ""),
                "mine": is_owner,
                "can_manage": bool(actor) and (actor.get("is_admin") or is_owner),
                "reservations": active_reservations,
                "closed_reservations": [r for r in slot_reservations if r["status"] != "active"],
                "availability": availability,
                "reservation_count": len(active_reservations),
            })
        slots.sort(key=lambda item: (item["date"], item["start"], item["blacksmith_name"]))

        my_reservations = []
        if actor_id:
            for reservation in state["reservations"].values():
                if str(reservation.get("user_id")) != actor_id:
                    continue
                start_min = hhmm_to_min(reservation.get("start"))
                my_reservations.append({
                    "id": int(reservation["id"]),
                    "slot_id": int(reservation.get("slot_id") or 0),
                    "blacksmith_name": reservation.get("blacksmith_name", ""),
                    "date": reservation.get("date", ""),
                    "start": reservation.get("start", ""),
                    "end": fmt_minutes(start_min + int(reservation.get("hours") or 1) * 60),
                    "hours": int(reservation.get("hours") or 1),
                    "memo": reservation.get("memo", ""),
                    "status": reservation.get("status", "active"),
                })
            my_reservations.sort(key=lambda item: (item["date"], item["start"]), reverse=True)

        return {
            "settings": settings,
            "today": today,
            "blacksmiths": blacksmiths,
            "slots": slots,
            "my_reservations": my_reservations[:50],
            "me": actor,
            "updated_at": now_kst().strftime("%Y-%m-%d %H:%M"),
        }

    async def _persist(self, event: dict) -> None:
        guild = await self._guild()
        await self._log_event(guild, event)

    async def _log_event(self, guild, event: dict) -> None:
        channel_id = int(self.b.get("WARN_LOG_CHANNEL_ID") or 0)
        if not channel_id:
            raise RuntimeError("DB 로그 채널(WARN_LOG_CHANNEL_ID)이 설정되지 않았습니다.")
        channel = guild.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except Exception as exc:
                raise RuntimeError("DB 로그 채널을 찾을 수 없습니다.") from exc
        if channel is None:
            raise RuntimeError("DB 로그 채널을 찾을 수 없습니다.")

        payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        footer = "FORGE_LOG:" + payload
        if len(footer) > 2048:
            raise RuntimeError("로그 데이터가 너무 커서 저장할 수 없습니다.")
        embed = discord.Embed(
            title=f"⚒️ [대장장이 DB 로그] {str(event.get('action', '')).upper()}",
            color=discord.Color(0x8B5CF6),
            timestamp=now_kst(),
        )
        embed.set_footer(text=footer)
        await channel.send(embed=embed)

    # ---------------- 라우트 ----------------
    def _register_routes(self) -> None:
        app = self.app
        if "guild_index" in app.view_functions:
            return
        app.add_url_rule("/guild", "guild_index", self.index, methods=["GET"])
        app.add_url_rule("/guild/", "guild_index_slash", self.index, methods=["GET"])
        app.add_url_rule("/guild/login", "guild_login", self.login, methods=["GET"])
        app.add_url_rule("/guild/logout", "guild_logout", self.logout, methods=["POST"])
        app.add_url_rule("/guild/api/session", "guild_api_session", self.api_session, methods=["GET"])
        app.add_url_rule("/guild/api/snapshot", "guild_api_snapshot", self.api_snapshot, methods=["GET"])
        app.add_url_rule("/guild/api/forge", "guild_api_forge", self.api_forge, methods=["GET"])
        app.add_url_rule("/guild/api/action", "guild_api_action", self.api_action, methods=["POST"])
        app.add_url_rule("/guild/api/ledger/done", "guild_api_ledger_done", self.api_ledger_done, methods=["POST"])
        self._register_callback_routes()
        app.after_request(self._security_headers)

    def _register_callback_routes(self) -> None:
        paths = {"/guild/callback", "/admin/callback"}
        if self.redirect_uri:
            path = urlsplit(self.redirect_uri).path or ""
            if path.startswith("/") and len(path) > 1:
                paths.add(path)
        existing = {str(rule) for rule in self.app.url_map.iter_rules()}
        for path in sorted(paths):
            if path in existing:
                continue
            endpoint = "guild_oauth_callback_" + (re.sub(r"\W+", "_", path).strip("_") or "root")
            self.app.add_url_rule(path, endpoint, self.callback, methods=["GET"])
            existing.add(path)

    def _security_headers(self, response):
        if request.path.startswith("/guild"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "same-origin"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                "base-uri 'none'; form-action 'self' https://discord.com; frame-ancestors 'none'"
            )
        return response

    def index(self):
        return render_template("guild.html")

    def _message_page(self, title: str, body: str, status: int):
        html = (
            "<!doctype html><html lang='ko'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{title}</title>"
            "<link rel='stylesheet' href='/static/guild.css'></head>"
            "<body><div class='message-page'><div class='message-card'>"
            f"<h1>{title}</h1><p>{body}</p>"
            "<p><a href='/guild'>길드 센터로 돌아가기</a></p>"
            "</div></div></body></html>"
        )
        return html, status

    # --- OAuth ---
    def login(self):
        if not self.oauth_ready:
            return self._message_page(
                "로그인 설정이 필요합니다",
                "서버에 DISCORD_CLIENT_ID · DISCORD_CLIENT_SECRET · DISCORD_REDIRECT_URI 환경변수가 "
                "설정되지 않아 Discord 로그인을 사용할 수 없습니다. 운영진에게 알려 주세요.",
                503,
            )
        next_path = request.args.get("next") or "/guild"
        if not next_path.startswith("/guild") or next_path.startswith("//"):
            next_path = "/guild"
        state = secrets.token_urlsafe(32)
        session.clear()
        session["oauth_state"] = state
        session["oauth_next"] = next_path
        session.permanent = True
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": "identify",
            "state": state,
            "prompt": "consent",
        }
        return redirect("https://discord.com/oauth2/authorize?" + urlencode(params))

    def callback(self):
        if not self.oauth_ready:
            return self._message_page(
                "로그인 설정이 필요합니다",
                "Discord OAuth 환경변수가 설정되지 않았습니다. 운영진에게 알려 주세요.",
                503,
            )
        state = session.pop("oauth_state", None)
        next_path = session.pop("oauth_next", "/guild") or "/guild"
        if not next_path.startswith("/guild") or next_path.startswith("//"):
            next_path = "/guild"
        given_state = request.args.get("state", "")
        if not state or not given_state or not hmac.compare_digest(str(state), str(given_state)):
            return self._message_page(
                "로그인 확인 실패",
                "로그인 확인 값(state)이 맞지 않습니다. 길드 센터에서 다시 로그인해 주세요.",
                403,
            )
        if request.args.get("error"):
            return redirect("/guild?login=canceled")
        code = request.args.get("code", "")
        if not code:
            return self._message_page("로그인 취소", "Discord 로그인이 취소되었습니다.", 400)
        try:
            token_response = requests.post(
                DISCORD_API + "/oauth2/token",
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.redirect_uri,
                },
                timeout=12,
            )
            token_response.raise_for_status()
            access_token = token_response.json()["access_token"]
            user_response = requests.get(
                DISCORD_API + "/users/@me",
                headers={"Authorization": "Bearer " + access_token},
                timeout=12,
            )
            user_response.raise_for_status()
            uid = int(user_response.json()["id"])
        except (requests.RequestException, KeyError, ValueError):
            return self._message_page(
                "로그인 처리 실패",
                "Discord 로그인 처리에 실패했습니다. 잠시 후 다시 시도해 주세요.",
                502,
            )

        role_name = self._state()["settings"].get("blacksmith_role") or DEFAULT_SETTINGS["blacksmith_role"]
        try:
            actor = self._call(self._member_info(uid, role_name))
        except RuntimeError:
            return self._message_page(
                "봇 연결 대기 중",
                "디스코드 봇이 아직 준비되지 않았습니다. 잠시 후 다시 로그인해 주세요.",
                503,
            )
        if actor is None:
            return self._message_page(
                "길드원만 이용할 수 있습니다",
                "이 사이트는 해당 Discord 서버의 길드원만 이용할 수 있습니다. "
                "서버에 가입되어 있다면 잠시 후 다시 시도해 주세요.",
                403,
            )
        session.clear()
        session.permanent = True
        session["uid"] = uid
        session["display"] = actor["name"]
        session["csrf"] = secrets.token_urlsafe(32)
        return redirect(next_path)

    def logout(self):
        try:
            actor = self._current_actor()
        except BotNotReady:
            actor = None
        if actor is not None and not self._check_csrf():
            return jsonify(error="CSRF 검증 실패. 새로고침 후 다시 시도하세요."), 403
        session.clear()
        return jsonify(ok=True)

    # --- API ---
    def api_session(self):
        settings = dict(self._state()["settings"])
        payload = {
            "logged_in": False,
            "ready": True,
            "public_view": bool(settings.get("public_view")),
            "settings": settings,
            "guild_name": "",
        }
        guild = None
        try:
            guild = self._call(self._guild())
        except RuntimeError:
            payload["ready"] = False
        if guild is not None:
            payload["guild_name"] = getattr(guild, "name", "") or ""
        if session.get("uid"):
            try:
                actor = self._current_actor()
            except BotNotReady:
                actor = None
                payload["ready"] = False
            if actor is not None:
                payload["logged_in"] = True
                payload["user"] = actor
                payload["csrf"] = session.get("csrf", "")
        return jsonify(payload)

    def _view_guard(self):
        actor = self._current_actor()
        if actor is not None:
            return actor, None
        if self._state()["settings"].get("public_view"):
            return None, None
        return None, (jsonify(error="길드원 로그인이 필요합니다.", login_required=True), 401)

    def api_snapshot(self):
        try:
            actor, error = self._view_guard()
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        if error:
            return error
        try:
            data = self._call(self._snapshot_payload())
        except RuntimeError as exc:
            return jsonify(error=str(exc) or "길드 데이터를 읽을 수 없습니다."), 503
        data["viewer"] = actor
        return jsonify(data)

    def api_forge(self):
        try:
            actor, error = self._view_guard()
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        if error:
            return error
        try:
            return jsonify(self._call(self._forge_payload(actor)))
        except RuntimeError as exc:
            return jsonify(error=str(exc) or "예약 정보를 읽을 수 없습니다."), 503

    def api_action(self):
        try:
            actor = self._current_actor()
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        if actor is None:
            return jsonify(error="길드원 로그인이 필요합니다.", login_required=True), 401
        if not self._check_csrf():
            return jsonify(error="CSRF 검증 실패. 새로고침 후 다시 시도하세요."), 403
        if not request.is_json:
            return jsonify(error="JSON 요청만 허용됩니다."), 415
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="올바른 JSON 데이터가 아닙니다."), 400

        action = data.get("action")
        builders = {
            "slot_open": build_slot_open_event,
            "slot_close": build_slot_close_event,
            "reserve": build_reserve_event,
            "reservation_cancel": build_cancel_event,
            "reservation_done": build_done_event,
            "settings_update": build_settings_event,
        }
        builder = builders.get(action)
        if builder is None:
            return jsonify(error="지원하지 않는 작업입니다."), 400

        try:
            with _ACTION_LOCK:
                with _STATE_LOCK:
                    event = builder(self._state(), actor, data)
                self._call(self._persist(event))
                with _STATE_LOCK:
                    apply_event(self._state(), event)
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except RuntimeError as exc:
            self.app.logger.exception("guild action failed: %s", action)
            return jsonify(error=str(exc) or "저장에 실패했습니다. 잠시 후 다시 시도해 주세요."), 503
        except Exception:
            self.app.logger.exception("guild action failed: %s", action)
            return jsonify(error="작업에 실패했습니다. 잠시 후 다시 시도해 주세요."), 503

        return jsonify(ok=True, message=self._success_message(event), event=event)

    # --- 대여 장부 (디스코드 #대여장부 DB 와 양방향 연동) ---
    async def _ledger_done_payload(self, actor: dict, record_id: int) -> dict:
        """bot.py 의 log_ledger_action(guild, 'done', record) 를 그대로 호출해 상환 완료 처리한다."""
        guild = await self._guild()
        records = (self.b.get("LEDGER_RECORDS") or {}).get(guild.id, {}) or {}
        record = records.get(record_id)
        if not isinstance(record, dict):
            raise ForgeError(f"#{record_id}번 장부 내역을 찾을 수 없습니다.", 404)
        if record.get("status") == "done":
            raise ForgeError(f"#{record_id}번 장부는 이미 상환 완료 상태입니다.", 409)
        log_ledger = self.b.get("log_ledger_action")
        if not callable(log_ledger):
            raise RuntimeError("이 봇에서는 장부 기능이 지원되지 않습니다.")
        done_date = now_kst().strftime("%Y-%m-%d %H:%M")
        # 봇 명령(/장부완료)·미니앱·디스코드 버튼과 같은 함수를 써서 DB 채널 기록 형식을 맞춘다.
        await log_ledger(guild, "done", {"id": record_id, "date": done_date})
        # log_ledger_action 이 LEDGER_RECORDS 를 갱신하지만, 버전 차이로 어긋나지 않게 한 번 더 맞춘다.
        record["status"] = "done"
        record["done_date"] = done_date
        return {
            "id": record_id,
            "item": record.get("item", ""),
            "lender_name": record.get("lender_name", ""),
            "borrower_name": record.get("borrower_name", ""),
            "done_date": done_date,
            "done_by": actor.get("name", ""),
        }

    def api_ledger_done(self):
        try:
            actor = self._current_actor()
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        if actor is None:
            return jsonify(error="길드원 로그인이 필요합니다.", login_required=True), 401
        if not actor.get("is_admin"):
            return jsonify(error="관리진만 상환 완료 처리할 수 있습니다."), 403
        if not self._check_csrf():
            return jsonify(error="CSRF 검증 실패. 새로고침 후 다시 시도하세요."), 403
        if not request.is_json:
            return jsonify(error="JSON 요청만 허용됩니다."), 415
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="올바른 JSON 데이터가 아닙니다."), 400
        try:
            record_id = int(data.get("id"))
        except (TypeError, ValueError):
            return jsonify(error="장부 번호가 올바르지 않습니다."), 400
        if record_id <= 0:
            return jsonify(error="장부 번호가 올바르지 않습니다."), 400

        try:
            with _ACTION_LOCK:
                result = self._call(self._ledger_done_payload(actor, record_id))
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except RuntimeError as exc:
            self.app.logger.exception("guild ledger done failed: #%s", record_id)
            return jsonify(error=str(exc) or "저장에 실패했습니다. 잠시 후 다시 시도해 주세요."), 503
        except Exception:
            self.app.logger.exception("guild ledger done failed: #%s", record_id)
            return jsonify(error="작업에 실패했습니다. 잠시 후 다시 시도해 주세요."), 503

        return jsonify(ok=True, message=f"장부 #{record_id}번을 상환 완료 처리했습니다.", ledger=result)

    @staticmethod
    def _success_message(event: dict) -> str:
        action = event.get("action")
        if action == "slot_open":
            return f"{event['date']} {event['start']}~{event['end']} 제작 시간을 열었습니다."
        if action == "slot_close":
            return "제작 시간을 닫았습니다."
        if action == "reserve":
            end = fmt_minutes(hhmm_to_min(event["start"]) + int(event["hours"]) * 60)
            return f"{event['date']} {event['start']}~{end} 예약이 완료되었습니다. (대장장이 {event['blacksmith_name']})"
        if action == "cancel":
            return "예약을 취소했습니다."
        if action == "done":
            return "예약을 완료 처리했습니다."
        if action == "settings":
            return "설정을 저장했습니다."
        return "정상 처리되었습니다."


def init_guild_web(app, bot, bot_globals, *, runner=None, testing: bool = False) -> Optional[GuildWeb]:
    """봇의 Flask 앱에 /guild 사이트를 붙인다. 어떤 경우에도 예외로 봇을 죽이지 않는다."""
    if "guild_index" in app.view_functions:
        return None
    try:
        return GuildWeb(app, bot, bot_globals, runner=runner, testing=testing)
    except Exception:
        LOG.exception("길드 웹사이트(/guild) 마운트에 실패했습니다. 봇은 계속 동작합니다.")
        return None
