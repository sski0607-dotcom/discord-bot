# -*- coding: utf-8 -*-
"""길드 웹사이트(/guild) — 상점 · 예약 · 휴가 · 대여 장부 · 관리진 PIN.

- 디스코드 로그인(OAuth) 없이 누구나 열어서 쓴다.
  · 🏪 상점: 누구나 상점을 열고(craft=제작 시간 예약 / goods=물품 예약 / bank=은행 대출 /
    miner=광물·나무 채광·벌목 의뢰, gather=채집물 의뢰, hunt=수렵 의뢰), 방문자는 닉네임으로 예약한다.
  · 🏖️ 휴가 현황, 📒 대여 장부: bot.py 의 VOICE_EXEMPTIONS / LEDGER_RECORDS(디스코드 DB 채널 동기화)를 그대로 보여 준다.
- 상점 주인은 상점별 PIN, 관리진은 관리진 PIN(GUILD_ADMIN_PIN → MINIAPP_API_TOKEN)으로 관리 기능을 연다.
- 모든 변경은 WARN_LOG_CHANNEL_ID 채널에 ``FORGE_LOG:{...}`` 임베드로 남고,
  ``bot.fetch_database_from_channel()`` 이 ``rebuild_forge_state()`` 로 상태를 다시 만든다.

    python -m unittest tests.test_guild_web -v
"""
import asyncio
import copy
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional

import discord
import guild_tax
from flask import jsonify, render_template, request, session

LOG = logging.getLogger("guild_web")

# 📣 공유 미리보기(OG)용 공개 주소 — Render 배포 도메인. 리버스 프록시 뒤에서도 https 로 고정되도록
# request.url_root 대신 상수를 쓰고, 다른 곳에 배포할 때만 환경변수로 바꾼다.
PUBLIC_BASE_URL = os.getenv("GUILD_PUBLIC_BASE_URL", "https://jemini-bot-2.onrender.com").rstrip("/")

KST = timezone(timedelta(hours=9))

# {guild_id: {"version","shops","slots","items","reservations","next_*","settings"}}
FORGE_STATE: Dict[int, dict] = {}
_STATE_LOCK = threading.RLock()

# 🔄 기동 직후 '복원 중' 창 — 봇은 붙었는데 DB 로그 채널을 아직 다 읽지 않아 상태가 비어 있는 시간.
#    그동안 사이트는 기본 예약 안내 대신 '업데이트 중' 공지를 보여 주고 스스로 다시 확인한다.
#    복원이 끝나면 rebuild_forge_state 가 표시를 지우고, 혹시 복원이 막혀도 이 시간이 지나면 내린다.
_app_started_at = time.monotonic()
RESTORE_GRACE_SECONDS = 300
_RESTORED_GUILDS: set = set()


def mark_forge_restored(guild_id: int) -> None:
    """DB 로그를 다 읽어 상태를 되살렸다 — 사이트의 '업데이트 중' 공지를 내린다."""
    try:
        _RESTORED_GUILDS.add(int(guild_id))
    except (TypeError, ValueError):
        return
# 웹 쓰기 요청 직렬화 전용 (디스코드 네트워크 기록을 기다리는 동안에도 _STATE_LOCK 은 짧게만 잡는다)
_ACTION_LOCK = threading.Lock()

# PIN 무차별 대입 방지 (메모리, 프로세스 단위)
_PIN_ATTEMPTS: Dict[str, dict] = {}
_PIN_ATTEMPTS_LOCK = threading.Lock()
_PIN_WINDOW_SECONDS = 600
_PIN_MAX_FAILURES = 8

EVENT_VERSION = 2
SHOP_TYPES = {
    "craft": "대장장이",
    "goods": "물품 판매",
    "bank": "은행",
    "miner": "여명 의뢰",
    "gather": "채집물 의뢰",
    "hunt": "수렵 의뢰",
}
# 여명을 맡기는 의뢰 상점 — 여명 의뢰(miner)와 같은 엔진(ores · mine_orders)을 쓰고 부르는 말만 다르다.
# free=True 면 품목 목록이 없어도 되고, 의뢰자가 원하는 것을 직접 적을 수 있다.
ORDER_KINDS = {
    "miner": {"shop": "여명 의뢰", "thing": "광물", "things": "광물·나무", "work": "채광",
              "worker": "광부", "worker_ga": "광부가", "verb": "캐서", "icon": "⛏️",
              "mode_label": "여명 의뢰", "free": False},
    "gather": {"shop": "채집물 의뢰", "thing": "채집물", "things": "채집물", "work": "채집",
               "worker": "채집꾼", "worker_ga": "채집꾼이", "verb": "모아서", "icon": "🌿",
               "mode_label": "채집물 의뢰", "free": True},
    "hunt": {"shop": "수렵 의뢰", "thing": "수렵물", "things": "수렵물", "work": "수렵",
             "worker": "사냥꾼", "worker_ga": "사냥꾼이", "verb": "사냥해서", "icon": "🏹",
             "mode_label": "수렵 의뢰", "free": True},
}
ITEM_CATEGORIES = ("요리", "물약", "기타")
MAX_SHOPS = 100
MAX_SLOTS_PER_SHOP = 120
MAX_ITEMS_PER_SHOP = 120
MAX_RESERVATIONS_PER_SHOP = 800
# 🏦 은행(대출) — 금액은 모두 '원' 단위 정수. 무이자 기간 뒤에는 하루 이자율만큼 단리로 붙는다.
BANK_DEFAULTS = {"limit": 1000000, "grace_days": 3, "daily_rate": 1.0, "comment": ""}
MAX_BANK_LIMIT = 1000000000  # 10억원
MAX_GRACE_DAYS = 365
MAX_DAILY_RATE = 100.0  # 하루 100%
MAX_BANK_COMMENT = 500  # 은행 안내 — 여러 줄로 넉넉히
MAX_LOANS_PER_SHOP = 200
# ⛏️ 광부(광물·나무 채광·벌목 의뢰) — 받을 광물·나무 목록과 '이걸 몇 개 캐/베어 주세요' 의뢰
DEFAULT_MINE_ORES = ("루비", "크리스탈", "토파즈", "나무")
MAX_ORE_NAME = 20
MAX_ORE_PRICE = 100  # 가격/조건 — '루비 3개당 1,000골드' 같은 자유 문구
MAX_MINE_COMMENT = 500  # 광부 안내 — 여러 줄
MAX_SHOP_NOTICE = 500  # 📢 상점별 공지 — 여러 줄
MAX_ORES_PER_SHOP = 60
MAX_MINE_ORDERS_PER_SHOP = 800
MAX_MINE_QTY = 9999
# 💬 공개 건의함 — 누구나 '익명'으로 남기고, 관리진이 상태·답변을 달면 모두가 같이 본다.
ANONYMOUS_AUTHOR = "익명"
SUGGESTION_STATUSES = {
    "open": "접수됨",
    "reviewing": "확인 중",
    "done": "반영 완료",
    "hold": "보류",
}
MAX_SUGGESTION_CONTENT = 500  # 건의 내용 — 여러 줄
MAX_SUGGESTION_REPLY = 500  # 관리진 답변 — 여러 줄
MAX_SUGGESTIONS = 500
# 신청 방식 — 'dawn' 은 기존처럼 여명을 맡기는 채광·벌목 의뢰, 'buy' 는 경매장 시가로 바로 구매.
MINE_MODE_DAWN = "dawn"
MINE_MODE_BUY = "buy"
MINE_MODE_LABELS = {MINE_MODE_DAWN: "여명 의뢰", MINE_MODE_BUY: "바로 구매 (경매장 시가)"}
MAX_HOURS = 2
# 제작 예약은 30분 단위 블록 — 한 번에 최대 2시간(4칸)까지.
BLOCK_MINUTES = 30
MIN_RESERVE_MINUTES = BLOCK_MINUTES
MAX_RESERVE_MINUTES = MAX_HOURS * 60
# 주간 스케줄 일괄 열기: 한 번에 고를 수 있는 날짜 수 (2주)
MAX_BATCH_DAYS = 14

# 길드 상점 사이트 주소 (DM 알림 안내 링크)
SITE_URL = "https://jemini-bot-2.onrender.com/guild"
MAX_DM_SUMMARY_ROWS = 15
# ⏰ 예약 시작 5분 전 DM 알림 — 봇이 30초마다 확인한다.
#    '시작까지 5분 남음'을 한 번만 잡도록 창을 5분 30초로 둔다(30초 주기에서 한 번은 반드시 걸림).
RESERVE_REMINDER_LEAD_MINUTES = 5
RESERVE_REMINDER_WINDOW_SECONDS = RESERVE_REMINDER_LEAD_MINUTES * 60 + 30
# 발송 표시는 FORGE_LOG(dm_notice)로 남겨 재시작·복원 뒤에도 같은 예약에 두 번 보내지 않는다.
MAX_DM_NOTICES = 2000
_WEEKDAY_KO = "월화수목금토일"

DEFAULT_SETTINGS = {
    "notice": "상점에서 예약할 때는 닉네임과 취소용 4자리 PIN을 적어 주세요. 예약 시간 5분 전까지 도착해 주세요.",
    "updated_at": "",
    "updated_by": "",
    "admin_pin_hash": "",
}


# 🛡️ 관리진 판별 — bot.py 의 is_staff_member 와 같은 기준
#    (서버 관리 권한, 또는 관리진 역할)
STAFF_PERMISSION_FLAGS = ("administrator", "manage_guild", "moderate_members", "kick_members")
STAFF_ROLE_KEYWORDS = (
    "관리", "운영진", "길드장", "부길드장", "길마", "부길마",
    "서버장", "매니저", "스태프", "staff", "admin",
)
# 휴가 사유에 이 낱말이 적혀 있으면 관리진 몫으로 등록된 면제로 본다.
STAFF_EXEMPT_REASONS = ("관리진", "운영진", "스태프")


def is_staff_member(member) -> bool:
    """관리진(운영진) 멤버인지. bot.py 가 is_staff_member 를 내려 주면 그쪽을 쓴다."""
    perms = getattr(member, "guild_permissions", None)
    if perms is not None:
        for flag in STAFF_PERMISSION_FLAGS:
            if getattr(perms, flag, False):
                return True
    for role in getattr(member, "roles", None) or []:
        role_name = str(getattr(role, "name", "") or "").casefold()
        if any(keyword.casefold() in role_name for keyword in STAFF_ROLE_KEYWORDS):
            return True
    return False


class ForgeError(Exception):
    """사용자에게 그대로 보여줄 수 있는 검증/권한 오류."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


class BotNotReady(RuntimeError):
    """디스코드 봇이 아직 준비되지 않아 길드 데이터를 읽을 수 없는 상태."""


# ---------------------------------------------------------------------------
# 시간/날짜/문자 도우미
# ---------------------------------------------------------------------------
_HHMM = re.compile(r"^(\d{1,2}):(\d{2})$")
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def now_kst() -> datetime:
    return datetime.now(KST)


def today_str() -> str:
    return now_kst().strftime("%Y-%m-%d")


def _now_text() -> str:
    return now_kst().strftime("%Y-%m-%d %H:%M")


def _clean_text(value, max_len: int, label: str, required: bool = False) -> str:
    text = _CTRL.sub(" ", str(value if value is not None else ""))
    text = re.sub(r"\s+", " ", text).strip()
    if required and not text:
        raise ForgeError(f"{label}을(를) 입력해 주세요.")
    if len(text) > max_len:
        raise ForgeError(f"{label}은(는) {max_len}자 이내로 적어 주세요.")
    return text


def _clean_notice(value, max_len: int, label: str, required: bool = False) -> str:
    """안내 문구 — 줄바꿈은 남기고 공백만 정리한다(방문자 화면에서 pre-wrap 으로 보임)."""
    text = str(value if value is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    # \n(0x0a)만 살리고 나머지 제어문자는 공백으로
    text = _CTRL.sub(lambda match: "\n" if match.group(0) == "\n" else " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if required and not text:
        raise ForgeError(f"{label}을(를) 입력해 주세요.")
    if len(text) > max_len:
        raise ForgeError(f"{label}은(는) {max_len}자 이내로 적어 주세요.")
    return text


def _to_int(value, label: str = "번호") -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ForgeError(f"{label}가 올바르지 않습니다.")
    return number


def _clean_pin(value, label: str = "비밀번호", min_len: int = 4, max_len: int = 20) -> str:
    pin = str(value if value is not None else "").strip()
    if not re.fullmatch(r"\d{%d,%d}" % (min_len, max_len), pin):
        if min_len == max_len:
            raise ForgeError(f"{label}은(는) {min_len}자리 숫자로 정해 주세요.")
        raise ForgeError(f"{label}은(는) {min_len}~{max_len}자리 숫자로 정해 주세요.")
    return pin


def hash_pin(pin: str, salt: Optional[str] = None) -> str:
    """salt$sha256(salt:pin) — 저장용. 평문 PIN 은 어디에도 남기지 않는다."""
    salt = salt or secrets.token_hex(8)
    digest = hashlib.sha256((salt + ":" + pin).encode("utf-8")).hexdigest()
    return salt + "$" + digest


def verify_pin(pin: str, stored: str) -> bool:
    if not pin or not stored or "$" not in str(stored):
        return False
    salt, digest = str(stored).split("$", 1)
    calc = hashlib.sha256((salt + ":" + pin).encode("utf-8")).hexdigest()
    try:
        return hmac.compare_digest(calc, digest)
    except TypeError:
        return False


def parse_date(value) -> str:
    text = str(value or "").strip()
    match = _DATE.match(text)
    if not match:
        raise ForgeError("날짜는 YYYY-MM-DD 형식으로 적어 주세요.")
    try:
        datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        raise ForgeError("올바른 날짜가 아닙니다.")
    return text


def parse_time_minutes(value, *, allow_24: bool = False, field: str = "시간") -> int:
    text = str(value or "").strip()
    match = _HHMM.match(text)
    if not match:
        raise ForgeError(f"{field}은(는) HH:MM 형식으로 적어 주세요.")
    hour = int(match.group(1))
    minute = int(match.group(2))
    if minute % 30 != 0:
        raise ForgeError(f"{field}은(는) 30분 단위로 정해 주세요.")
    if allow_24 and hour == 24 and minute == 0:
        return 24 * 60
    if hour > 23:
        raise ForgeError(f"{field}이(가) 올바르지 않습니다.")
    return hour * 60 + minute


def fmt_minutes(minutes: int) -> str:
    minutes = int(minutes)
    hour = minutes // 60
    minute = minutes % 60
    if hour >= 24:
        return "24:00" if hour == 24 and minute == 0 else f"{hour - 24:02d}:{minute:02d}"
    return f"{hour:02d}:{minute:02d}"


def hhmm_to_min(value) -> int:
    match = _HHMM.match(str(value or "").strip())
    if not match:
        return 0
    return int(match.group(1)) * 60 + int(match.group(2))


def reservation_minutes(record: dict) -> int:
    """예약 이용 시간(분) — 새 ``minutes`` 우선, 옛 ``hours`` 기록과도 호환."""
    try:
        minutes = int(record.get("minutes") or 0)
    except (TypeError, ValueError):
        minutes = 0
    if minutes > 0:
        return minutes
    try:
        hours = int(record.get("hours") or 0)
    except (TypeError, ValueError):
        hours = 0
    return (hours or 1) * 60


# ---------------------------------------------------------------------------
# 🧺 물품 상점 목록 정렬 — 판매 중인 물품을 위로, 품절을 아래로
# ---------------------------------------------------------------------------
def goods_item_sold_out(item: dict) -> bool:
    """물품 카드가 '품절'로 보이는가 — 남은 수량이 0 이하이거나 주인이 감춘(active=False) 물품도 품절로 친다."""
    if not item.get("active", True):
        return True
    try:
        stock = int(item.get("stock") or 0)
    except (TypeError, ValueError):
        stock = 0
    return stock <= 0


def goods_item_sort_key(item: dict):
    """판매 중(0) → 품절(1) 순서. 같은 그룹 안에서는 기존처럼 분류·이름·ID 순서라 안정 정렬이다."""
    return (
        1 if goods_item_sold_out(item) else 0,
        str(item.get("category") or "기타"),
        str(item.get("name") or ""),
        int(item.get("id") or 0),
    )


def duration_label(minutes: int) -> str:
    """30 → '30분', 60 → '1시간', 90 → '1시간 30분', 120 → '2시간'."""
    minutes = int(minutes or 0)
    hours, rest = divmod(minutes, 60)
    if hours and rest:
        return f"{hours}시간 {rest}분"
    if hours:
        return f"{hours}시간"
    return f"{rest}분"


# ---------------------------------------------------------------------------
# 🏦 은행(대출) 계산 도우미 — 금액은 '원' 단위 정수, 이자는 단리
# ---------------------------------------------------------------------------
def won_label(amount) -> str:
    """1000000 → '1,000,000원'."""
    try:
        amount = int(amount or 0)
    except (TypeError, ValueError):
        amount = 0
    return f"{amount:,}원"


def rate_label(rate) -> str:
    """1.0 → '1%', 0.5 → '0.5%'."""
    try:
        text = f"{float(rate):.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        text = "0"
    return text + "%"


def parse_amount(value, label: str = "금액") -> int:
    """'1,000,000' · '1000000원' · '100만' · '50만원' 을 원 단위 정수로. (저장 단위는 항상 원)"""
    text = str(value if value is not None else "").strip().replace(",", "").replace(" ", "")
    text = text.replace("원", "")
    if not text:
        raise ForgeError(f"{label}을(를) 적어 주세요.")
    man = re.fullmatch(r"(\d+(?:\.\d+)?)만", text)
    try:
        amount = Decimal(man.group(1)) * 10000 if man else Decimal(text)
    except Exception:
        raise ForgeError(f"{label}은(는) 숫자로 적어 주세요. (예: 1000000 또는 100만)")
    if not re.fullmatch(r"\d+(?:\.\d+)?", text.replace("만", "")):
        raise ForgeError(f"{label}은(는) 숫자로 적어 주세요. (예: 1000000 또는 100만)")
    if amount != amount.to_integral_value():
        raise ForgeError(f"{label}은(는) 원 단위 정수로 적어 주세요.")
    return int(amount)


def parse_bank_limit(value, label: str = "총 대출 한도") -> int:
    amount = parse_amount(value, label)
    if amount < 0:
        raise ForgeError(f"{label}은(는) 0원 이상으로 적어 주세요.")
    if amount > MAX_BANK_LIMIT:
        raise ForgeError(f"{label}은(는) {won_label(MAX_BANK_LIMIT)}까지 정할 수 있습니다.")
    return amount


def parse_grace_days(value, default: int = BANK_DEFAULTS["grace_days"]) -> int:
    raw = value if value not in (None, "") else default
    try:
        days = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ForgeError("무이자 기간은 0 이상의 정수(일)로 적어 주세요.")
    if days < 0 or days > MAX_GRACE_DAYS:
        raise ForgeError(f"무이자 기간은 0~{MAX_GRACE_DAYS}일로 정해 주세요.")
    return days


def parse_daily_rate(value, default: float = BANK_DEFAULTS["daily_rate"]) -> float:
    raw = value if value not in (None, "") else default
    text = str(raw).strip().replace("%", "")
    try:
        rate = Decimal(text)
    except Exception:
        raise ForgeError("이자율은 숫자로 적어 주세요. (예: 1 또는 0.5)")
    if rate < 0 or rate > Decimal(str(MAX_DAILY_RATE)):
        raise ForgeError(f"이자율은 0~{rate_label(MAX_DAILY_RATE)} 사이로 정해 주세요.")
    if rate != rate.quantize(Decimal("0.01")):
        raise ForgeError("이자율은 소수 둘째 자리까지 적어 주세요. (예: 1 또는 0.5)")
    return float(rate)


def bank_settings(raw) -> dict:
    """상점의 은행 설정을 항상 완전한 모양(limit·grace_days·daily_rate·comment)으로 돌려준다."""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(BANK_DEFAULTS)
    for key in ("limit", "grace_days"):
        try:
            out[key] = int(raw[key]) if raw.get(key) not in (None, "") else out[key]
        except (TypeError, ValueError):
            pass
    try:
        out["daily_rate"] = float(raw["daily_rate"]) if raw.get("daily_rate") not in (None, "") else out["daily_rate"]
    except (TypeError, ValueError):
        pass
    out["comment"] = str(raw.get("comment") or "")[:MAX_BANK_COMMENT]
    return out


def bank_terms_label(bank: dict) -> str:
    """'무이자 3일 · 이후 하루 1%'."""
    bank = bank_settings(bank)
    grace = int(bank["grace_days"])
    grace_text = "무이자 없음" if grace <= 0 else f"무이자 {grace}일"
    return f"{grace_text} · 이후 하루 {rate_label(bank['daily_rate'])}"


def _date_diff_days(start, end) -> int:
    try:
        first = datetime.strptime(str(start or ""), "%Y-%m-%d").date()
        last = datetime.strptime(str(end or ""), "%Y-%m-%d").date()
    except ValueError:
        return 0
    return max(0, (last - first).days)


def loan_calc(loan: dict, today: Optional[str] = None) -> dict:
    """대출의 경과 일수·이자·총 상환액 (KST 날짜 기준 단리).

    days <= grace_days 이면 이자 0. 넘으면 over = days - grace 일 만큼
    ``round(원금 × (하루 이자율/100) × over)`` 를 이자로 붙인다.
    """
    today = today or today_str()
    days = _date_diff_days(loan.get("date"), today)
    grace = int(loan.get("grace_days") if loan.get("grace_days") is not None else BANK_DEFAULTS["grace_days"])
    try:
        rate = float(loan.get("daily_rate") if loan.get("daily_rate") is not None else BANK_DEFAULTS["daily_rate"])
    except (TypeError, ValueError):
        rate = BANK_DEFAULTS["daily_rate"]
    try:
        amount = int(loan.get("amount") or 0)
    except (TypeError, ValueError):
        amount = 0
    over = max(0, days - grace)
    interest = 0
    if over > 0 and rate > 0:
        raw = Decimal(amount) * Decimal(str(rate)) / Decimal(100) * Decimal(over)
        interest = int(raw.to_integral_value(rounding=ROUND_HALF_UP))
    total = amount + interest
    left = max(0, grace - days)
    if days <= grace:
        when = "대출 당일" if days == 0 else f"{days}일째"
        label = f"{when} · 무이자" + (f" ({left}일 남음)" if left else " (마지막 날)")
    else:
        label = f"{days}일째 · 이자 {over}일 적용"
    return {
        "days_display": days,
        "days": days,
        "over_days": over,
        "grace_left": left,
        "interest": interest,
        "total": total,
        "label": label,
    }


# ---------------------------------------------------------------------------
# ⛏️ 광부(광물 채광 의뢰) 도우미
# ---------------------------------------------------------------------------
def is_order_shop(shop) -> bool:
    """여명을 맡기는 의뢰 상점(여명·채집물·수렵)인지."""
    return isinstance(shop, dict) and shop.get("type") in ORDER_KINDS


def order_kind(shop) -> dict:
    """의뢰 상점 유형별 말(채광/채집/수렵 …) — 모르는 유형은 여명 의뢰 말로 돌린다."""
    kind = shop.get("type") if isinstance(shop, dict) else shop
    return ORDER_KINDS.get(kind) or ORDER_KINDS["miner"]


def mine_settings(raw) -> dict:
    """상점의 광부 설정을 항상 완전한 모양(comment)으로 돌려준다."""
    raw = raw if isinstance(raw, dict) else {}
    return {"comment": str(raw.get("comment") or "")[:MAX_MINE_COMMENT]}


def mine_mode_of(order) -> str:
    """신청 방식 — mode 가 없는 예전 이벤트는 그대로 '여명 의뢰(dawn)' 로 읽는다."""
    raw = order.get("mode") if isinstance(order, dict) else None
    return MINE_MODE_BUY if str(raw or "").strip().lower() == MINE_MODE_BUY else MINE_MODE_DAWN


def mine_mode_label(mode, kind: Optional[dict] = None) -> str:
    if str(mode or "").strip().lower() == MINE_MODE_BUY:
        return MINE_MODE_LABELS[MINE_MODE_BUY]
    return (kind or ORDER_KINDS["miner"])["mode_label"]


def _clean_mine_mode(value) -> str:
    """화면에서 받은 신청 방식 — 비어 있으면 기존 그대로 여명 의뢰, 모르는 값은 거절."""
    mode = str(value if value is not None else "").strip().lower()
    if not mode:
        return MINE_MODE_DAWN
    if mode not in MINE_MODE_LABELS:
        raise ForgeError("신청 방식은 여명 의뢰 또는 바로 구매(경매장 시가) 중에서 골라 주세요.")
    return mode


def mine_order_summary(order: dict) -> str:
    """화면·DM 한 줄 표기 — '루비 · 여명 5개' / '루비 · 10개 구매 (경매장 시가)'."""
    ore_name = str(order.get("ore_name") or "광물")
    qty = int(order.get("qty") or 0)
    if mine_mode_of(order) == MINE_MODE_BUY:
        return f"{ore_name} · {qty}개 구매 (경매장 시가)"
    return f"{ore_name} · 여명 {qty}개"


def _clean_ore_name(value, label: str = "광물 이름") -> str:
    """광물 이름 — 공백 정리 · 20자까지 · 빈 이름은 거절."""
    return _clean_text(value, MAX_ORE_NAME, label, required=True)


def ore_payload(ore: dict) -> dict:
    """광물 한 종의 화면용 데이터."""
    return {
        "id": int(ore.get("id") or 0),
        "name": str(ore.get("name") or ""),
        "price": str(ore.get("price") or ""),
        "active": bool(ore.get("active", True)),
        "created_at": str(ore.get("created_at") or ""),
    }


def _shop_ores(state: dict, shop_id: int) -> List[dict]:
    """상점의 광물·나무 목록 — 먼저 등록한 것이 위(기본은 루비·크리스탈·토파즈·나무 순)."""
    ores = [
        ore for ore in state.setdefault("ores", {}).values()
        if int(ore.get("shop_id") or 0) == int(shop_id)
    ]
    ores.sort(key=lambda item: int(item.get("id") or 0))
    return ores


def _mine_orders(state: dict, shop_id: int) -> List[dict]:
    orders = [
        order for order in state.setdefault("mine_orders", {}).values()
        if int(order.get("shop_id") or 0) == int(shop_id)
    ]
    orders.sort(key=lambda item: -int(item.get("id") or 0))
    return orders


def active_mine_orders(state: dict, shop_id: int) -> List[dict]:
    return [order for order in _mine_orders(state, shop_id) if order.get("status") == "active"]


def mine_summary(state: dict, shop: dict) -> dict:
    """받는 광물 수 · 진행 중 의뢰 수 · 안내 문구."""
    mine = mine_settings(shop.get("mine"))
    ores = _shop_ores(state, int(shop["id"]))
    orders = active_mine_orders(state, int(shop["id"]))
    return {
        "comment": mine["comment"],
        "ores": len([ore for ore in ores if ore.get("active", True)]),
        "total_ores": len(ores),
        "active_orders": len(orders),
    }


def mine_order_payload(state: dict, order: dict, *, owner: bool = False) -> dict:
    """채광 의뢰 한 건의 화면·DM용 데이터 — 취소 PIN 해시는 절대 포함하지 않는다."""
    ore = state.setdefault("ores", {}).get(int(order.get("ore_id") or 0)) or {}
    kind = order_kind(state["shops"].get(int(order.get("shop_id") or 0)))
    status = str(order.get("status") or "active")
    mode = mine_mode_of(order)
    ore_name = str(order.get("ore_name") or ore.get("name") or kind["thing"])
    qty = int(order.get("qty") or 0)
    return {
        "id": int(order.get("id") or 0),
        "ore_id": int(order.get("ore_id") or 0),
        "ore_name": ore_name,
        "qty": qty,
        # 여명 의뢰(dawn) / 바로 구매(buy) — 목록·DM 에서 한눈에 구분한다.
        "mode": mode,
        "mode_label": mine_mode_label(mode, kind),
        "summary": mine_order_summary({"ore_name": ore_name, "qty": qty, "mode": mode}),
        "user_name": str(order.get("user_name") or ""),
        "memo": str(order.get("memo") or ""),
        "status": status,
        "created_at": str(order.get("created_at") or ""),
        "closed_at": str(order.get("closed_at") or ""),
        "closed_by": str(order.get("closed_by") or "") if owner else "",
        "can_cancel": status == "active",
    }


# ---------------------------------------------------------------------------
# 상태
# ---------------------------------------------------------------------------
def _blank_state() -> dict:
    return {
        "version": EVENT_VERSION,
        "shops": {},
        "slots": {},
        "items": {},
        "reservations": {},
        "loans": {},
        "ores": {},
        "mine_orders": {},
        "suggestions": {},
        "cal_events": {},
        "cal_rules": {},
        # 예약 5분 전 DM 을 이미 보낸 예약 표시 {"상점:예약": {...}}
        "dm_notices": {},
        "next_shop_id": 1,
        "next_slot_id": 1,
        "next_item_id": 1,
        "next_res_id": 1,
        "next_loan_id": 1,
        "next_ore_id": 1,
        "next_order_id": 1,
        "next_suggestion_id": 1,
        "next_cal_id": 1,
        "next_cal_rule_id": 1,
        "settings": dict(DEFAULT_SETTINGS),
    }


def get_state(guild_id: int) -> dict:
    with _STATE_LOCK:
        state = FORGE_STATE.get(guild_id)
        if state is None:
            state = _blank_state()
            FORGE_STATE[guild_id] = state
        if "settings" not in state:
            state["settings"] = dict(DEFAULT_SETTINGS)
        for key, default in (("loans", {}), ("next_loan_id", 1), ("ores", {}), ("mine_orders", {}),
                             ("next_ore_id", 1), ("next_order_id", 1),
                             ("suggestions", {}), ("next_suggestion_id", 1),
                             ("dm_notices", {}), ("cal_events", {}), ("next_cal_id", 1),
                             ("cal_rules", {}), ("next_cal_rule_id", 1)):
            if key not in state:
                state[key] = default
        return state


def _apply_legacy(state: dict, event: dict) -> None:
    """v1(대장장이 단일 구조) 로그 — 공지 문구만 이어받고 나머지는 무시한다."""
    if event.get("action") == "settings" and not state["settings"].get("updated_at"):
        # 예전 로그의 공지도 줄바꿈은 살린다(방문자 화면은 pre-wrap).
        notice = _clean_notice(str(event.get("notice") or "")[:500], 500, "공지 문구")
        if notice and notice != DEFAULT_SETTINGS["notice"]:
            state["settings"]["notice"] = notice[:500]
            state["settings"]["updated_at"] = str(event.get("updated_at") or "")
            state["settings"]["updated_by"] = str(event.get("updated_by") or "")


def apply_event(state: dict, event: dict) -> None:
    if not isinstance(event, dict):
        return
    if event.get("v") != EVENT_VERSION:
        _apply_legacy(state, event)
        return

    action = event.get("action")
    if str(action or "").startswith("cal_") and apply_cal_event(state, event):
        return
    if action == "shop_create":
        sid = int(event["id"])
        shop_type = str(event.get("type") or "craft")
        state["shops"][sid] = {
            "id": sid,
            "name": str(event.get("name") or ""),
            "owner": str(event.get("owner") or ""),
            "type": shop_type,
            "pin_hash": str(event.get("pin_hash") or ""),
            "owner_discord_id": str(event.get("owner_discord_id") or ""),
            "owner_discord_name": str(event.get("owner_discord_name") or ""),
            "closed": False,
            "pinned": False,
            # 📢 상점별 공지 — 예전 로그에는 없으므로 빈 값으로 시작한다.
            "notice": str(event.get("notice") or "")[:MAX_SHOP_NOTICE],
            "created_at": str(event.get("created_at") or ""),
            "bank": bank_settings(event.get("bank")) if shop_type == "bank" else {},
            "mine": mine_settings(event.get("mine")) if shop_type in ORDER_KINDS else {},
        }
        if shop_type in ORDER_KINDS:
            # 만들 때 고른 광물(기본 루비·크리스탈·토파즈)을 같은 이벤트에 담아 둔다.
            for ore in event.get("mine_ores") or []:
                if not isinstance(ore, dict):
                    continue
                ore_id = int(ore.get("id") or 0)
                if ore_id <= 0 or not str(ore.get("name") or "").strip():
                    continue
                state["ores"][ore_id] = {
                    "id": ore_id,
                    "shop_id": sid,
                    "name": str(ore.get("name") or ""),
                    "price": str(ore.get("price") or ""),
                    "active": True,
                    "created_at": str(event.get("created_at") or ""),
                }
                state["next_ore_id"] = max(int(state.get("next_ore_id") or 1), ore_id + 1)
        state["next_shop_id"] = max(int(state.get("next_shop_id") or 1), sid + 1)
        return

    if action == "bank_settings":
        shop = state["shops"].get(int(event.get("id") or 0))
        if shop is not None:
            shop["bank"] = bank_settings(event.get("bank"))
        return

    if action == "mine_shop_settings":
        shop = state["shops"].get(int(event.get("id") or 0))
        if shop is not None:
            shop["mine"] = mine_settings(event.get("mine"))
        return

    if action == "mine_ore_add":
        ore_id = int(event["id"])
        state.setdefault("ores", {})[ore_id] = {
            "id": ore_id,
            "shop_id": int(event["shop_id"]),
            "name": str(event.get("name") or ""),
            "price": str(event.get("price") or ""),
            "active": True,
            "created_at": str(event.get("created_at") or ""),
        }
        state["next_ore_id"] = max(int(state.get("next_ore_id") or 1), ore_id + 1)
        return

    if action == "mine_ore_update":
        ore = state.setdefault("ores", {}).get(int(event.get("id") or 0))
        if ore is not None:
            for key in ("name", "price"):
                if key in event:
                    ore[key] = str(event.get(key) or "")
            if "active" in event:
                ore["active"] = bool(event.get("active"))
        return

    if action == "mine_order_create":
        order_id = int(event["id"])
        state.setdefault("mine_orders", {})[order_id] = {
            "id": order_id,
            "shop_id": int(event["shop_id"]),
            "ore_id": int(event.get("ore_id") or 0),
            "ore_name": str(event.get("ore_name") or ""),
            "qty": int(event.get("qty") or 0),
            "mode": mine_mode_of(event),
            "user_name": str(event.get("user_name") or ""),
            "memo": str(event.get("memo") or ""),
            "cancel_hash": str(event.get("cancel_hash") or ""),
            "status": "active",
            "created_at": str(event.get("created_at") or ""),
            "closed_at": "",
            "closed_by": "",
        }
        state["next_order_id"] = max(int(state.get("next_order_id") or 1), order_id + 1)
        return

    if action in ("mine_order_done", "mine_order_cancel"):
        order = state.setdefault("mine_orders", {}).get(int(event.get("id") or 0))
        if order is None or order.get("status") != "active":
            return
        order["status"] = "done" if action == "mine_order_done" else "canceled"
        order["closed_at"] = str(event.get("closed_at") or _now_text())
        order["closed_by"] = str(event.get("closed_by") or "")
        return

    if action == "loan_apply":
        loan_id = int(event["id"])
        state.setdefault("loans", {})[loan_id] = {
            "id": loan_id,
            "shop_id": int(event["shop_id"]),
            "user_name": str(event.get("user_name") or ""),
            "amount": int(event.get("amount") or 0),
            "memo": str(event.get("memo") or ""),
            "date": str(event.get("date") or ""),
            "grace_days": int(event.get("grace_days") if event.get("grace_days") is not None else BANK_DEFAULTS["grace_days"]),
            "daily_rate": float(event.get("daily_rate") if event.get("daily_rate") is not None else BANK_DEFAULTS["daily_rate"]),
            "cancel_hash": str(event.get("cancel_hash") or ""),
            "status": "active",
            "created_at": str(event.get("created_at") or ""),
            "closed_at": "",
            "closed_by": "",
            "days": 0,
            "over_days": 0,
            "interest": 0,
            "total": 0,
            "paid": 0,
        }
        state["next_loan_id"] = max(int(state.get("next_loan_id") or 1), loan_id + 1)
        return

    if action in ("loan_cancel", "loan_repay"):
        loan = state.setdefault("loans", {}).get(int(event.get("id") or 0))
        if loan is None or loan.get("status") != "active":
            return
        loan["status"] = "repaid" if action == "loan_repay" else "canceled"
        loan["closed_at"] = str(event.get("closed_at") or _now_text())
        loan["closed_by"] = str(event.get("closed_by") or "")
        for key in ("days", "over_days", "interest", "total", "paid"):
            if key in event:
                try:
                    loan[key] = int(event.get(key) or 0)
                except (TypeError, ValueError):
                    loan[key] = 0
        return

    if action == "shop_delete":
        shop_id = int(event.get("id") or 0)
        state["shops"].pop(shop_id, None)
        for collection in ("slots", "items", "reservations", "loans", "ores", "mine_orders"):
            for key in [k for k, v in state.setdefault(collection, {}).items() if int(v.get("shop_id") or 0) == shop_id]:
                state[collection].pop(key, None)
        return

    if action in ("shop_close", "shop_reopen"):
        shop = state["shops"].get(int(event.get("id") or 0))
        if shop is not None:
            shop["closed"] = action == "shop_close"
        return

    if action == "shop_pin":
        shop = state["shops"].get(int(event.get("id") or 0))
        if shop is not None:
            shop["pinned"] = bool(event.get("pinned"))
        return

    if action == "set_shop_notice":
        # 📢 상점별 공지 — 빈 문자열이면 공지를 지운 상태로 남는다.
        shop = state["shops"].get(int(event.get("id") or 0))
        if shop is not None:
            shop["notice"] = str(event.get("notice") or "")[:MAX_SHOP_NOTICE]
        return

    if action == "shop_link_discord":
        shop = state["shops"].get(int(event.get("id") or 0))
        if shop is not None:
            shop["owner_discord_id"] = str(event.get("owner_discord_id") or "")
            shop["owner_discord_name"] = str(event.get("owner_discord_name") or "")
        return

    if action == "slot_open":
        slot_id = int(event["id"])
        state["slots"][slot_id] = {
            "id": slot_id,
            "shop_id": int(event["shop_id"]),
            "date": str(event.get("date") or ""),
            "start": str(event.get("start") or ""),
            "end": str(event.get("end") or ""),
            "comment": str(event.get("comment") or ""),
            "closed": False,
            "created_at": str(event.get("created_at") or ""),
        }
        state["next_slot_id"] = max(int(state.get("next_slot_id") or 1), slot_id + 1)
        return

    if action == "slot_close":
        slot = state["slots"].get(int(event.get("id") or 0))
        if slot is not None:
            slot["closed"] = True
        return

    if action == "slot_reopen":
        slot = state["slots"].get(int(event.get("id") or 0))
        if slot is not None:
            slot["closed"] = False
        return

    if action == "item_add":
        item_id = int(event["id"])
        state["items"][item_id] = {
            "id": item_id,
            "shop_id": int(event["shop_id"]),
            "name": str(event.get("name") or ""),
            "category": str(event.get("category") or "기타"),
            "price": str(event.get("price") or ""),
            "desc": str(event.get("desc") or ""),
            "stock": int(event.get("stock") or 0),
            "active": True,
            "created_at": str(event.get("created_at") or ""),
        }
        state["next_item_id"] = max(int(state.get("next_item_id") or 1), item_id + 1)
        return

    if action == "item_update":
        item = state["items"].get(int(event.get("id") or 0))
        if item is not None:
            for key in ("name", "price", "desc", "category"):
                if key in event:
                    item[key] = str(event.get(key) or "")
            if "stock" in event:
                item["stock"] = int(event.get("stock") or 0)
            if "active" in event:
                item["active"] = bool(event.get("active"))
        return

    if action == "item_delete":
        item_id = int(event.get("id") or 0)
        item = state["items"].get(item_id)
        if item is None:
            return
        shop_id = event.get("shop_id")
        if shop_id in (None, "") or int(item.get("shop_id") or 0) == int(shop_id):
            state["items"].pop(item_id, None)
        return

    if action == "reserve":
        res_id = int(event["id"])
        kind = str(event.get("kind") or "craft")
        state["reservations"][res_id] = {
            "id": res_id,
            "shop_id": int(event["shop_id"]),
            "kind": kind,
            "slot_id": int(event.get("slot_id") or 0),
            "item_id": int(event.get("item_id") or 0),
            "qty": int(event.get("qty") or 0),
            "user_name": str(event.get("user_name") or ""),
            "memo": str(event.get("memo") or ""),
            "start": str(event.get("start") or ""),
            # 30분 단위 예약 — minutes 가 기준. 옛 hours(1·2시간) 기록도 그대로 복원된다.
            "minutes": reservation_minutes(event) if kind == "craft" else 0,
            "hours": int(event.get("hours") or 0),
            "cancel_hash": str(event.get("cancel_hash") or ""),
            # 🔔 예약자 디스코드 연결(선택) — 예약 5분 전 DM 을 받을 사람. 없으면 닉네임으로만 찾는다.
            "reserver_discord_id": str(event.get("reserver_discord_id") or ""),
            "reserver_discord_name": str(event.get("reserver_discord_name") or ""),
            "status": "active",
            "created_at": str(event.get("created_at") or ""),
            "closed_at": "",
            "closed_by": "",
        }
        state["next_res_id"] = max(int(state.get("next_res_id") or 1), res_id + 1)
        if str(event.get("kind")) == "goods":
            item = state["items"].get(int(event.get("item_id") or 0))
            if item is not None:
                item["stock"] = max(0, int(item.get("stock") or 0) - int(event.get("qty") or 0))
        return

    if action in ("cancel", "done"):
        reservation = state["reservations"].get(int(event.get("id") or 0))
        if reservation is None:
            return
        if reservation.get("status") != "active":
            return
        reservation["status"] = "done" if action == "done" else "canceled"
        reservation["closed_at"] = str(event.get("closed_at") or _now_text())
        reservation["closed_by"] = str(event.get("closed_by") or "")
        if action == "cancel" and reservation.get("kind") == "goods":
            item = state["items"].get(int(reservation.get("item_id") or 0))
            if item is not None:
                item["stock"] = int(item.get("stock") or 0) + int(reservation.get("qty") or 0)
        return

    if action == "dm_notice":
        # ⏰ 예약 5분 전 DM 을 보낸 표시 — 상태를 다시 만들 때도 그대로 살아난다(중복 발송 방지).
        key = str(event.get("key") or dm_notice_key(event.get("shop_id"), event.get("reservation_id")))
        state.setdefault("dm_notices", {})[key] = {
            "shop_id": int(event.get("shop_id") or 0),
            "reservation_id": int(event.get("reservation_id") or 0),
            "kind": str(event.get("kind") or "reserve_soon"),
            "date": str(event.get("date") or ""),
            "start": str(event.get("start") or ""),
            "sent": [str(value) for value in (event.get("sent") or [])],
            "failed": [str(value) for value in (event.get("failed") or [])],
            "at": str(event.get("at") or ""),
        }
        _prune_dm_notices(state)
        return

    if action == "suggestion_create":
        # 작성자는 늘 '익명' — 예전 로그에 author 가 남아 있어도 그대로 익명으로 복원한다.
        sid = int(event["id"])
        created = str(event.get("created_at") or "")
        state.setdefault("suggestions", {})[sid] = {
            "id": sid,
            "author": ANONYMOUS_AUTHOR,
            "content": str(event.get("content") or ""),
            "status": "open",
            "reply": "",
            "reply_at": "",
            "reply_by": "",
            "pin_hash": str(event.get("pin_hash") or ""),
            "created_at": created,
            "updated_at": created,
        }
        state["next_suggestion_id"] = max(int(state.get("next_suggestion_id") or 1), sid + 1)
        return

    if action == "suggestion_update":
        item = state.setdefault("suggestions", {}).get(int(event.get("id") or 0))
        if item is None:
            return
        changed_at = str(event.get("updated_at") or "")
        if str(event.get("status") or "").strip():
            item["status"] = suggestion_status(event.get("status"), item.get("status") or "open")
        if "reply" in event:
            item["reply"] = str(event.get("reply") or "")
            item["reply_at"] = changed_at if item["reply"] else ""
            item["reply_by"] = str(event.get("updated_by") or "") if item["reply"] else ""
        if changed_at:
            item["updated_at"] = changed_at
        return

    if action == "suggestion_delete":
        state.setdefault("suggestions", {}).pop(int(event.get("id") or 0), None)
        return

    if action == "settings":
        state["settings"]["notice"] = str(event.get("notice") or "")
        state["settings"]["updated_at"] = str(event.get("updated_at") or "")
        state["settings"]["updated_by"] = str(event.get("updated_by") or "")
        if event.get("admin_pin_hash"):
            state["settings"]["admin_pin_hash"] = str(event["admin_pin_hash"])


def rebuild_forge_state(guild_id: int, events: List[dict]) -> None:
    mark_forge_restored(guild_id)
    state = _blank_state()
    for event in events or []:
        try:
            apply_event(state, event)
        except Exception:
            LOG.warning("FORGE_LOG 재적용 실패: %s", event, exc_info=True)
    with _STATE_LOCK:
        FORGE_STATE[guild_id] = state


# ---------------------------------------------------------------------------
# 조회용 페이로드 (PIN/해시는 절대 포함하지 않는다)
# ---------------------------------------------------------------------------
def _active_reservations(state: dict, shop_id: int) -> List[dict]:
    items = []
    for reservation in state["reservations"].values():
        if int(reservation.get("shop_id") or 0) != int(shop_id):
            continue
        if reservation.get("status") == "active":
            items.append(reservation)
    return items


def _reservation_sort_key(state: dict, reservation: dict) -> tuple:
    """제작 예약은 날짜·시각 순, 물품 예약은 뒤로 모아 최근 것부터."""
    if str(reservation.get("kind") or "") == "goods":
        return (1, "", -int(reservation.get("id") or 0))
    slot = state.get("slots", {}).get(int(reservation.get("slot_id") or 0)) or {}
    return (0, str(slot.get("date") or ""), hhmm_to_min(reservation.get("start")))


def pending_reservations(state: dict, shop_id: int) -> List[dict]:
    """진행 중(대기/확정) 예약을 보기 좋은 순서로 돌려준다."""
    items = _active_reservations(state, shop_id)
    items.sort(key=lambda item: _reservation_sort_key(state, item))
    return items


def _date_label(value) -> str:
    try:
        day = datetime.strptime(str(value or ""), "%Y-%m-%d")
    except ValueError:
        return str(value or "")
    return f"{day.month}월 {day.day}일 ({_WEEKDAY_KO[day.weekday()]})"


def reservation_when(state: dict, reservation: dict) -> str:
    """DM·요약 카드에 쓸 '날짜·시간 (이용 시간)' 또는 '품목 × 수량' 문구."""
    if str(reservation.get("kind") or "") == "goods":
        item = state.get("items", {}).get(int(reservation.get("item_id") or 0)) or {}
        return f"{item.get('name') or '물품'} × {int(reservation.get('qty') or 0)}개"
    slot = state.get("slots", {}).get(int(reservation.get("slot_id") or 0)) or {}
    start = str(reservation.get("start") or "")
    label = _short_date(slot.get("date"))
    if not start:
        return label
    minutes = reservation_minutes(reservation)
    end = fmt_minutes(hhmm_to_min(start) + minutes)
    return f"{label} {start}~{end} ({duration_label(minutes)})".strip()


def _dm_base_embed(title: str, description: str, color: int) -> "discord.Embed":
    embed = discord.Embed(title=title, description=description[:4096], color=discord.Color(color), timestamp=now_kst())
    embed.set_footer(text="☾ 쨈미나이 · 길드 상점 알림")
    return embed


def _add_reservation_fields(embed: "discord.Embed", state: dict, reservation: dict) -> None:
    embed.add_field(name="👤 예약자", value=str(reservation.get("user_name") or "-")[:1024], inline=True)
    embed.add_field(name="🗓️ 예약", value=(reservation_when(state, reservation) or "-")[:1024], inline=True)
    memo = str(reservation.get("memo") or "").strip()
    if memo:
        embed.add_field(name="📝 메모", value=memo[:1024], inline=False)


def build_reserve_dm_embed(state: dict, shop: dict, reservation: dict) -> "discord.Embed":
    """새 예약 알림 DM."""
    embed = _dm_base_embed(
        "🔔 새 예약이 들어왔어요!",
        f"**{shop.get('name', '') or '상점'}** 상점에 새 예약이 들어왔습니다.",
        0x4F46E5,
    )
    _add_reservation_fields(embed, state, reservation)
    embed.add_field(name="🏪 상점", value=f"[{shop.get('name', '') or '상점'} 열기]({SITE_URL})", inline=False)
    return embed


def build_batch_reserve_dm_embed(shop: dict, plan: dict) -> "discord.Embed":
    """🛒 장바구니 일괄 예약 알림 DM — 여러 건이어도 한 장의 묶음 임베드로 한 번만 보낸다."""
    items = plan.get("items") or []
    total = sum(int(item.get("qty") or 0) for item in items)
    user = str(plan.get("user_name") or "길드원")
    embed = _dm_base_embed(
        "🛒 한꺼번에 예약이 들어왔어요!",
        f"**{shop.get('name', '') or '상점'}** 상점에 **{user}** 님이 "
        f"물품 {len(items)}종 · 모두 {total}개를 장바구니로 한 번에 예약했습니다.",
        0x4F46E5,
    )
    embed.add_field(name="👤 예약자", value=user[:1024], inline=True)
    lines = [
        f"• {str(item.get('name') or '물품')[:80]} × {int(item.get('qty') or 0)}개"
        for item in items
    ]
    embed.add_field(name="🛒 담은 품목", value=("\n".join(lines) or "-")[:1024], inline=False)
    memo = str(plan.get("memo") or "").strip()
    if memo:
        embed.add_field(name="📝 메모", value=memo[:1024], inline=False)
    embed.add_field(name="🏪 상점", value=f"[{shop.get('name', '') or '상점'} 열기]({SITE_URL})", inline=False)
    return embed


def build_cancel_dm_embed(state: dict, shop: dict, reservation: dict) -> "discord.Embed":
    """예약 취소 알림 DM."""
    embed = _dm_base_embed(
        "🛑 예약이 취소되었어요",
        f"**{shop.get('name', '') or '상점'}** 상점의 예약이 예약자에 의해 취소되었습니다.",
        0xDC2626,
    )
    _add_reservation_fields(embed, state, reservation)
    embed.add_field(name="🏪 상점", value=f"[{shop.get('name', '') or '상점'} 열기]({SITE_URL})", inline=False)
    return embed


# ---------------------------------------------------------------------------
# ⏰ 예약 시작 5분 전 DM 알림
#   · 봇이 30초마다 due_reserve_reminders() 로 '곧 시작하는 대장장이 예약'을 찾고,
#     send_reserve_reminders() 가 상점 주인과 예약한 손님 둘 다에게 DM 한 장씩 보낸다.
#   · 한 예약(예약 번호)에는 딱 한 번만 보낸다 — 30분 칸이 여러 개(1·2시간)여도 시작 시각은 하나다.
#   · 보낸 표시는 FORGE_LOG(dm_notice)로 남기므로 Render 가 다시 켜져도 두 번 가지 않는다.
# ---------------------------------------------------------------------------
def dm_notice_key(shop_id, reservation_id) -> str:
    """한 예약의 알림 표시 키 — '상점번호:예약번호'."""
    try:
        return f"{int(shop_id or 0)}:{int(reservation_id or 0)}"
    except (TypeError, ValueError):
        return "0:0"


def _prune_dm_notices(state: dict) -> None:
    """발송 표시가 너무 쌓이면 오래된 것부터 지운다(상태가 커지지 않게)."""
    notices = state.setdefault("dm_notices", {})
    if len(notices) <= MAX_DM_NOTICES:
        return
    order = sorted(notices, key=lambda key: str((notices.get(key) or {}).get("at") or ""))
    for key in order[: len(notices) - MAX_DM_NOTICES]:
        notices.pop(key, None)


def _parse_local_datetime(value) -> Optional[datetime]:
    """'YYYY-MM-DD HH:MM' 을 KST 시각으로 — 초는 버리고 형식이 다르면 None."""
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed.replace(second=0, microsecond=0, tzinfo=KST)
    return None


def reservation_start_at(state: dict, reservation: dict) -> Optional[datetime]:
    """제작 예약이 시작하는 시각(KST) — 물품처럼 시간이 없는 예약은 None."""
    if str(reservation.get("kind") or "") != "craft":
        return None
    slot = state.get("slots", {}).get(int(reservation.get("slot_id") or 0)) or {}
    date = str(slot.get("date") or "")
    match = _HHMM.match(str(reservation.get("start") or "").strip())
    if not date or not match:
        return None
    try:
        day = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError:
        return None
    return datetime(day.year, day.month, day.day,
                    int(match.group(1)), int(match.group(2)), tzinfo=KST)


def reserve_reminder_due(state: dict, reservation: dict, now: Optional[datetime] = None, *,
                         window_seconds: int = RESERVE_REMINDER_WINDOW_SECONDS,
                         lead_minutes: int = RESERVE_REMINDER_LEAD_MINUTES) -> bool:
    """이 예약에 '5분 전 DM'을 지금 보내야 하는가?

    - 진행 중(active)인 대장장이 예약만 — 물품·대출·의뢰는 시간이 없다.
    - 시작까지 0초 초과 ~ 창(5분 30초) 이하로 남았고, 아직 보낸 적이 없어야 한다.
    - 예약을 5분 전보다 늦게 잡은 건은 '5분 뒤' 안내가 틀려지므로 보내지 않는다.
      그때는 예약 접수 DM 이 이미 갔다.
    """
    now = now or now_kst()
    if str(reservation.get("status") or "") != "active":
        return False
    if str(reservation.get("kind") or "") != "craft":
        return False
    shop = state.get("shops", {}).get(int(reservation.get("shop_id") or 0)) or {}
    if shop.get("type") != "craft" or shop.get("closed"):
        return False
    start_at = reservation_start_at(state, reservation)
    if start_at is None:
        return False
    remaining = int((start_at - now).total_seconds())
    if remaining <= 0 or remaining > int(window_seconds):
        return False
    if dm_notice_key(reservation.get("shop_id"), reservation.get("id")) in (state.get("dm_notices") or {}):
        return False
    created = _parse_local_datetime(reservation.get("created_at"))
    if created is not None and created > start_at - timedelta(minutes=int(lead_minutes)):
        return False
    return True


def due_reserve_reminders(state: dict, now: Optional[datetime] = None, **kwargs) -> List[dict]:
    """지금 보내야 할 '예약 5분 전' 알림 목록 — 예약 건마다 한 개, 시작이 빠른 순.

    돌려주는 예약·상점은 복사본이다(DM 을 보내는 동안 화면에서 취소·수정해도 안전).
    """
    now = now or now_kst()
    rows: List[dict] = []
    for reservation in (state.get("reservations") or {}).values():
        if not reserve_reminder_due(state, reservation, now, **kwargs):
            continue
        shop = state.get("shops", {}).get(int(reservation.get("shop_id") or 0)) or {}
        start_at = reservation_start_at(state, reservation)
        rows.append({
            "key": dm_notice_key(reservation.get("shop_id"), reservation.get("id")),
            "shop": dict(shop),
            "reservation": dict(reservation),
            "start_at": start_at,
            "date": start_at.strftime("%Y-%m-%d") if start_at else "",
            "remaining": int((start_at - now).total_seconds()) if start_at else 0,
        })
    rows.sort(key=lambda row: (row["start_at"] or now, int(row["shop"].get("id") or 0),
                               int(row["reservation"].get("id") or 0)))
    return rows


def guild_member_directory(guild) -> List[dict]:
    """비-봇 길드원 이름부 (민감정보 제외: id · 표시 이름 · 사용자명만)."""
    rows = []
    for member in getattr(guild, "members", None) or []:
        if getattr(member, "bot", False):
            continue
        display = getattr(member, "display_name", None) or getattr(member, "name", "") or str(member.id)
        rows.append({
            "id": str(member.id),
            "display_name": str(display),
            "username": str(getattr(member, "name", "") or ""),
        })
    rows.sort(key=lambda row: (row["display_name"], row["id"]))
    return rows


def normalize_person_name(value) -> str:
    """닉네임 비교용 — '[역할] 이름 / 마크닉' 에서 방해 글자를 빼고 공백을 합친다."""
    text = re.sub(r"\[[^\]]*\]", " ", str(value or ""))
    text = re.sub(r"[\s/|,:()·]+\s*", " ", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def _member_name_keys(row: dict) -> set:
    """길드원 한 명을 부를 수 있는 이름들 — 표시 이름·사용자명과 그 낱말 조각."""
    keys = set()
    for raw in (row.get("display_name"), row.get("username")):
        norm = normalize_person_name(raw)
        if not norm:
            continue
        keys.add(norm)
        keys.update(part for part in norm.split(" ") if len(part) >= 2)
    return keys


def match_reserver_member(directory: List[dict], nickname) -> Optional[dict]:
    """닉네임만 적힌 예약의 디스코드 멤버 찾기 — '딱 한 명'일 때만 돌려준다.

    '[역할] 이름 / 마크닉' 처럼 표시 이름이 길어도 이름·마크닉 조각으로 찾고,
    두 명 이상 걸리면(모호하면) 아무에게도 보내지 않는다(엉뚱한 사람에게 DM 금지).
    """
    target = normalize_person_name(nickname)
    if not target:
        return None
    wanted = {target} | {part for part in target.split(" ") if len(part) >= 2}
    hits: Dict[str, dict] = {}
    for row in directory or []:
        if _member_name_keys(row) & wanted:
            hits[str(row.get("id") or "")] = row
    if len(hits) != 1:
        return None
    return next(iter(hits.values()))


def build_reserve_soon_owner_embed(state: dict, shop: dict, reservation: dict) -> "discord.Embed":
    """상점 주인에게 — '⏰ 5분 뒤 예약 알림'."""
    embed = _dm_base_embed(
        "⏰ 5분 뒤 예약 알림",
        f"**{shop.get('name', '') or '상점'}** 상점에 5분 뒤 예약이 있어요. 곧 시작합니다!",
        0x0EA5E9,
    )
    _add_reservation_fields(embed, state, reservation)
    embed.add_field(name="🏪 상점", value=f"[{shop.get('name', '') or '상점'} 열기]({SITE_URL})", inline=False)
    return embed


def build_reserve_soon_guest_embed(state: dict, shop: dict, reservation: dict) -> "discord.Embed":
    """예약한 손님에게 — '⏰ 5분 뒤 대장장이 예약 시간이에요'."""
    when = reservation_when(state, reservation) or "-"
    owner = str(shop.get("owner") or "").strip() or "주인"
    embed = _dm_base_embed(
        "⏰ 5분 뒤 대장장이 예약 시간이에요",
        f"**{shop.get('name', '') or '상점'}** 예약이 5분 뒤에 시작합니다. 시간 맞춰 와 주세요!",
        0x0EA5E9,
    )
    embed.add_field(name="🏪 상점", value=(f"{shop.get('name', '') or '상점'} · 주인 {owner}")[:1024], inline=True)
    embed.add_field(name="🗓️ 예약", value=when[:1024], inline=True)
    memo = str(reservation.get("memo") or "").strip()
    if memo:
        embed.add_field(name="📝 메모", value=memo[:1024], inline=False)
    embed.add_field(name="🔗 사이트", value=f"[길드 상점 사이트에서 보기]({SITE_URL})", inline=False)
    return embed


def reserve_soon_notice_event(row: dict, sent: List[str], failed: List[str], *,
                             at: Optional[str] = None) -> dict:
    """발송 표시를 FORGE_LOG 에 남길 이벤트 — 복원하면 dm_notices 로 되살아난다."""
    reservation = row.get("reservation") or {}
    shop = row.get("shop") or {}
    return {
        "v": EVENT_VERSION,
        "action": "dm_notice",
        "kind": "reserve_soon",
        "key": str(row.get("key") or dm_notice_key(shop.get("id"), reservation.get("id"))),
        "shop_id": int(shop.get("id") or 0),
        "reservation_id": int(reservation.get("id") or 0),
        "date": str(row.get("date") or ""),
        "start": str(reservation.get("start") or ""),
        "sent": list(sent),
        "failed": list(failed),
        "at": str(at or _now_text()),
    }


async def send_dm_via_bot(bot_obj, discord_id: str, embed) -> None:
    """봇 계정으로 DM 한 장 — 유저를 찾지 못하면 예외를 그대로 올린다(호출부가 건너뛰게)."""
    user = None
    get_user = getattr(bot_obj, "get_user", None)
    if callable(get_user):
        user = get_user(int(discord_id))
    if user is None:
        fetch_user = getattr(bot_obj, "fetch_user", None)
        if not callable(fetch_user):
            raise RuntimeError("디스코드 유저를 찾을 수 없습니다.")
        user = await fetch_user(int(discord_id))
    if user is None:
        raise RuntimeError("디스코드 유저를 찾을 수 없습니다.")
    await user.send(embed=embed)


def reserver_discord_target(state: dict, reservation: dict,
                           directory: Optional[List[dict]] = None) -> tuple:
    """예약 5분 전 DM 을 받을 손님 — (디스코드 ID, 표시 이름, 찾은 방법).

    예약할 때 길드원을 골랐으면 그 사람, 닉네임만 적었으면 서버 멤버 목록에서
    '딱 한 명'일 때만 찾는다(모호하면 보내지 않음).
    """
    linked_id = str(reservation.get("reserver_discord_id") or "").strip()
    if linked_id and re.fullmatch(r"\d{1,25}", linked_id):
        return linked_id, str(reservation.get("reserver_discord_name") or ""), "linked"
    matched = match_reserver_member(directory or [], reservation.get("user_name"))
    if matched is None:
        return "", "", "none"
    return str(matched.get("id") or ""), str(matched.get("display_name") or ""), "nickname"


async def send_reserve_reminders(guild, state: dict, *, now: Optional[datetime] = None,
                                 bot_obj=None, sender=None, persist=None,
                                 directory: Optional[List[dict]] = None) -> List[dict]:
    """곧 시작하는 대장장이 예약의 '5분 전 DM'을 주인·손님에게 보낸다.

    - 한 예약에는 한 번만 — 보낸 뒤 FORGE_LOG(dm_notice)를 남기고 상태에도 표시한다.
      persist 를 넘기면 그것으로 저장하고(예: storage.append_event), 없으면 메모리에만 남긴다.
    - DM 실패(discord.Forbidden · 유저 없음 · 봇 미준비)는 그 대상만 건너뛰고 나머지는 그대로 보낸다.
      어떤 경우에도 예외를 밖으로 던지지 않는다 — 봇의 반복 작업이 멈추면 안 된다.
    """
    now = now or now_kst()
    # 웹 스레드가 예약을 추가·취소하는 중에 상태를 훑지 않도록 짧게 잠근다.
    with _STATE_LOCK:
        rows = due_reserve_reminders(state, now)
    if not rows:
        return []
    if directory is None:
        directory = guild_member_directory(guild)

    async def _send(discord_id: str, embed) -> None:
        if sender is None:
            await send_dm_via_bot(bot_obj, discord_id, embed)
            return
        result = sender(discord_id, embed)
        if asyncio.iscoroutine(result) or hasattr(result, "__await__"):
            await result

    results: List[dict] = []
    for row in rows:
        reservation = row["reservation"]
        shop = row["shop"]
        sent: List[str] = []
        failed: List[str] = []
        targets = []
        owner_id = str(shop.get("owner_discord_id") or "").strip()
        if owner_id:
            targets.append(("owner", owner_id, build_reserve_soon_owner_embed(state, shop, reservation)))
        guest_id, guest_name, guest_how = reserver_discord_target(state, reservation, directory)
        if guest_id:
            targets.append(("guest", guest_id, build_reserve_soon_guest_embed(state, shop, reservation)))
        for who, discord_id, embed in targets:
            try:
                await _send(discord_id, embed)
                sent.append(who)
            except discord.Forbidden:
                LOG.info("예약 5분 전 알림 — %s(%s)가 DM을 막아 두었습니다.", who, discord_id)
                failed.append(f"{who}:forbidden")
            except Exception as exc:
                LOG.warning("예약 5분 전 알림 DM 실패(%s, %s): %s", who, discord_id,
                            type(exc).__name__, exc_info=True)
                failed.append(f"{who}:{type(exc).__name__}")

        event = reserve_soon_notice_event(row, sent, failed)
        if persist is not None:
            try:
                persisted = persist(event)
                if asyncio.iscoroutine(persisted) or hasattr(persisted, "__await__"):
                    await persisted
            except Exception:
                # 저장에 실패해도 이번 프로세스에서는 다시 보내지 않는다(재시작하면 한 번 더 갈 수 있음).
                LOG.warning("예약 5분 전 알림 표시를 저장하지 못했습니다: %s", row.get("key"), exc_info=True)
        with _STATE_LOCK:
            apply_event(state, event)
        results.append({
            "key": row["key"],
            "shop_id": int(shop.get("id") or 0),
            "reservation_id": int(reservation.get("id") or 0),
            "user_name": str(reservation.get("user_name") or ""),
            "guest_name": guest_name,
            "guest_how": guest_how,
            "sent": sent,
            "failed": failed,
        })
    return results


def build_loan_dm_embed(state: dict, shop: dict, loan: dict, *, kind: str = "apply",
                        today: Optional[str] = None) -> "discord.Embed":
    """대출 신청·취소 알림 DM — 금액·조건·오늘 상환 기준 총액을 함께 보낸다."""
    today = today or today_str()
    info = loan_payload(state, loan, today=today)
    name = shop.get("name", "") or "은행"
    user = info.get("user_name") or "길드원"
    amount = won_label(info.get("amount"))
    if kind == "cancel":
        title = "🛑 대출 신청이 취소되었어요"
        description = f"**{name}** 에서 **{user}** 님의 {amount} 대출이 취소되었습니다."
        color = 0xDC2626
    else:
        title = "🔔 새 대출 신청이 들어왔어요!"
        description = f"**{name}** 에 **{user}** 님이 {amount} 대출을 신청했습니다."
        color = 0x4F46E5
    embed = _dm_base_embed(title, description, color)
    embed.add_field(name="👤 신청자", value=user[:1024], inline=True)
    embed.add_field(name="💰 빌린 금액", value=amount, inline=True)
    embed.add_field(name="🗓️ 대출일", value=(info.get("date") or "-")[:1024], inline=True)
    embed.add_field(name="📈 조건", value=info.get("terms") or bank_terms_label({}), inline=True)
    if info.get("status") == "active":
        embed.add_field(
            name="💵 오늘 상환하면",
            value=(
                f"원금 {won_label(info.get('amount'))} + 이자 {won_label(info.get('interest'))} "
                f"= **{won_label(info.get('total'))}** ({info.get('label') or ''})"
            )[:1024],
            inline=False,
        )
    memo = str(info.get("memo") or "").strip()
    if memo:
        embed.add_field(name="📝 메모", value=memo[:1024], inline=False)
    embed.add_field(name="🏦 은행", value=f"[{name} 열기]({SITE_URL})", inline=False)
    return embed


def build_mine_order_dm_embed(state: dict, shop: dict, order: dict, *, kind: str = "apply") -> "discord.Embed":
    """채광 의뢰·바로 구매 접수·완료·취소 알림 DM — 누가 무엇을 얼마나 맡겼는지/샀는지."""
    info = mine_order_payload(state, order, owner=True)
    kind_text = order_kind(shop)
    work, icon = kind_text["work"], kind_text["icon"]
    name = shop.get("name", "") or f"{kind_text['shop']} 상점"
    user = info.get("user_name") or "길드원"
    buy = info.get("mode") == MINE_MODE_BUY
    ore_text = info.get("summary") or mine_order_summary(info)
    what = "구매" if buy else f"{work} 의뢰"
    if kind == "cancel":
        title = ("🛑 바로 구매 신청이 취소되었어요" if buy else f"🛑 {work} 의뢰가 취소되었어요")
        description = f"**{name}** 의 **{user}** 님 {ore_text} {what}가 취소되었습니다."
        color = 0xDC2626
    elif kind == "done":
        title = ("✅ 바로 구매를 완료했어요" if buy else f"{icon} {work}을 완료했어요")
        description = (f"**{name}** 의 **{user}** 님 {ore_text} 구매를 완료로 표시했습니다." if buy
                       else f"**{name}** 의 **{user}** 님 {ore_text} 의뢰를 {work} 완료로 표시했습니다.")
        color = 0x16A34A
    else:
        title = ("🔔 새 바로 구매 신청이 들어왔어요!" if buy else f"🔔 새 {work} 의뢰가 들어왔어요!")
        description = (f"**{name}** 에 **{user}** 님이 {ore_text} 바로 구매를 신청했습니다. (경매장 시가 기준)" if buy
                       else f"**{name}** 에 **{user}** 님이 {ore_text} {work}을 의뢰했습니다.")
        color = 0x4F46E5
    embed = _dm_base_embed(title, description, color)
    embed.add_field(name="👤 구매자" if buy else "👤 의뢰자", value=user[:1024], inline=True)
    if buy:
        embed.add_field(name="🛒 구매", value=ore_text[:1024], inline=True)
        embed.add_field(name="💱 가격", value="경매장 시가 기준", inline=True)
    else:
        embed.add_field(name=f"{icon} {kind_text['things']}", value=ore_text[:1024], inline=True)
        embed.add_field(name="🧾 구분", value=info.get("mode_label") or kind_text["mode_label"],
                        inline=True)
    embed.add_field(name="🗓️ 접수", value=(info.get("created_at") or "-")[:1024], inline=True)
    memo = str(info.get("memo") or "").strip()
    if memo:
        embed.add_field(name="📝 메모", value=memo[:1024], inline=False)
    embed.add_field(name=f"{icon} {kind_text['shop']} 상점", value=f"[{name} 열기]({SITE_URL})", inline=False)
    return embed


def build_summary_dm_embed(state: dict, shop: dict, reservations: List[dict]) -> "discord.Embed":
    """진행 중인 예약을 한 장으로 묶은 요약 DM."""
    rows = []
    for reservation in reservations[:MAX_DM_SUMMARY_ROWS]:
        line = f"• **{reservation.get('user_name') or '-'}** · {reservation_when(state, reservation)}"
        memo = str(reservation.get("memo") or "").strip()
        if memo:
            line += f" · {memo[:60]}"
        rows.append(line)
    if len(reservations) > MAX_DM_SUMMARY_ROWS:
        rows.append(f"… 외 {len(reservations) - MAX_DM_SUMMARY_ROWS}건")
    embed = _dm_base_embed(
        "📨 현재 예약 내역",
        f"**{shop.get('name', '') or '상점'}** 상점의 진행 중인 예약 **{len(reservations)}건**입니다.\n\n"
        + "\n".join(rows),
        0x0EA5E9,
    )
    embed.add_field(name="🏪 상점", value=f"[상점 열기]({SITE_URL})", inline=False)
    return embed


def _shop_loans(state: dict, shop_id: int) -> List[dict]:
    loans = []
    for loan in state.setdefault("loans", {}).values():
        if int(loan.get("shop_id") or 0) == int(shop_id):
            loans.append(loan)
    loans.sort(key=lambda item: -int(item.get("id") or 0))
    return loans


def active_loans(state: dict, shop_id: int) -> List[dict]:
    return [loan for loan in _shop_loans(state, shop_id) if loan.get("status") == "active"]


def bank_summary(state: dict, shop: dict, today: Optional[str] = None) -> dict:
    """총 한도 · 대출 중 금액 · 남은 대출 가능 금액 · 조건."""
    bank = bank_settings(shop.get("bank"))
    loans = active_loans(state, int(shop["id"]))
    borrowed = sum(int(loan.get("amount") or 0) for loan in loans)
    limit = int(bank["limit"])
    return {
        "limit": limit,
        "borrowed": borrowed,
        "remaining": max(0, limit - borrowed),
        "grace_days": int(bank["grace_days"]),
        "daily_rate": float(bank["daily_rate"]),
        "comment": str(bank.get("comment") or ""),
        "terms": bank_terms_label(bank),
        "active_loans": len(loans),
    }


def loan_payload(state: dict, loan: dict, *, today: Optional[str] = None, owner: bool = False) -> dict:
    """대출 한 건의 화면·DM용 데이터 — 취소 PIN 해시는 절대 포함하지 않는다."""
    today = today or today_str()
    status = str(loan.get("status") or "active")
    active = status == "active"
    calc = loan_calc(loan, today) if active else {
        "days": int(loan.get("days") or 0),
        "over_days": int(loan.get("over_days") or 0),
        "grace_left": 0,
        "interest": int(loan.get("interest") or 0),
        "total": int(loan.get("total") or 0),
        "label": "",
    }
    days = int(calc["days"])
    grace = int(loan.get("grace_days") if loan.get("grace_days") is not None else BANK_DEFAULTS["grace_days"])
    return {
        "id": int(loan.get("id") or 0),
        "user_name": str(loan.get("user_name") or ""),
        "memo": str(loan.get("memo") or ""),
        "amount": int(loan.get("amount") or 0),
        "date": str(loan.get("date") or ""),
        "grace_days": grace,
        "daily_rate": float(loan.get("daily_rate") if loan.get("daily_rate") is not None else BANK_DEFAULTS["daily_rate"]),
        "terms": bank_terms_label({"grace_days": grace, "daily_rate": loan.get("daily_rate")}),
        "status": status,
        "days": days,
        "over_days": int(calc["over_days"]),
        "grace_left": int(calc["grace_left"]),
        "interest": int(calc["interest"]),
        "total": int(calc["total"]),
        "label": str(calc.get("label") or ""),
        "paid": int(loan.get("paid") or 0),
        "created_at": str(loan.get("created_at") or ""),
        "closed_at": str(loan.get("closed_at") or ""),
        "closed_by": str(loan.get("closed_by") or "") if owner else "",
        # 무이자 기간 안에서만 신청자가 직접 취소할 수 있다.
        "can_cancel": bool(active and days <= grace),
    }


def _shop_sort_key(shop: dict) -> tuple:
    """목록 정렬: 영업 중 고정 → 영업 중 → 휴점(맨 아래).

    휴점한 상점은 고정되어 있어도 영업 중인 상점들보다 아래로 내려간다.
    같은 묶음 안에서는 고정 상점이 먼저, 그다음 최근에 연 상점(큰 번호)이 먼저.
    """
    closed = bool(shop.get("closed"))
    pinned = bool(shop.get("pinned"))
    group = 2 if closed else (0 if pinned else 1)
    return (group, 0 if pinned else 1, -int(shop.get("id") or 0))


def shop_list_payload(state: dict, today: Optional[str] = None) -> dict:
    today = today or today_str()
    shops = []
    # 📌 영업 중인 고정 상점이 맨 위, 🚪 휴점 상점은 고정 여부와 상관없이 맨 아래.
    for shop in sorted(state["shops"].values(), key=_shop_sort_key):
        shop_id = int(shop["id"])
        slots = [s for s in state["slots"].values() if int(s.get("shop_id") or 0) == shop_id]
        open_slots = [s for s in slots if not s.get("closed") and str(s.get("date") or "") >= today]
        items = [i for i in state["items"].values() if int(i.get("shop_id") or 0) == shop_id]
        entry = {
            "id": shop_id,
            "name": shop.get("name", ""),
            "owner": shop.get("owner", ""),
            "type": shop.get("type", "craft"),
            "closed": bool(shop.get("closed")),
            "pinned": bool(shop.get("pinned")),
            "notice": str(shop.get("notice") or ""),
            "created_at": shop.get("created_at", ""),
            "open_slots": len(open_slots),
            "items": len(items),
            "active_reservations": len(_active_reservations(state, shop_id)),
        }
        if shop.get("type") == "bank":
            entry["bank"] = bank_summary(state, shop, today)
        if is_order_shop(shop):
            entry["mine"] = mine_summary(state, shop)
        shops.append(entry)
    return {"shops": shops, "count": len(shops), "today": today, "updated_at": _now_text()}


def _slot_reservations(state: dict, slot_id: int) -> List[dict]:
    out = []
    for reservation in state["reservations"].values():
        if int(reservation.get("slot_id") or 0) != int(slot_id):
            continue
        out.append(reservation)
    out.sort(key=lambda item: (hhmm_to_min(item.get("start")), int(item.get("id") or 0)))
    return out


def _overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def _active_busy(reservations: List[dict]) -> List[tuple]:
    """진행 중 예약을 (시작 분, 끝 분) 구간으로 바꿔 돌려준다."""
    busy = []
    for reservation in reservations:
        if reservation.get("status") != "active":
            continue
        begin = hhmm_to_min(reservation.get("start"))
        busy.append((begin, begin + reservation_minutes(reservation)))
    return busy


def available_minutes_starts(slot: dict, reservations: List[dict], minutes: int, *,
                            now: Optional[datetime] = None,
                            step: int = BLOCK_MINUTES) -> List[str]:
    """30분 단위로 훑어서 ``minutes`` 길이로 비어 있는 시작 시각 목록."""
    start = hhmm_to_min(slot.get("start"))
    end = hhmm_to_min(slot.get("end"))
    span = int(minutes or 0)
    if end <= start or span <= 0 or span > end - start:
        return []
    busy = _active_busy(reservations)
    now = now or now_kst()
    limit = start
    if str(slot.get("date") or "") == now.strftime("%Y-%m-%d"):
        limit = max(start, now.hour * 60 + now.minute)
    out = []
    for begin in range(start, end - span + 1, max(1, int(step))):
        if begin < limit:
            continue
        if any(_overlaps(begin, begin + span, busy_start, busy_end) for busy_start, busy_end in busy):
            continue
        out.append(fmt_minutes(begin))
    return out


def available_starts(slot: dict, reservations: List[dict], hours: int, *,
                     now: Optional[datetime] = None) -> List[str]:
    """1·2시간 단위 조회 (구 화면·``availability['1'|'2']`` 호환)."""
    return available_minutes_starts(slot, reservations, max(1, int(hours)) * 60, now=now, step=60)


def slot_blocks(slot: dict, reservations: List[dict], *,
                now: Optional[datetime] = None) -> List[dict]:
    """시간대를 30분 칸으로 나눠 각 칸 상태(free/reserved/past/closed)를 붙인다."""
    start = hhmm_to_min(slot.get("start"))
    end = hhmm_to_min(slot.get("end"))
    if end <= start:
        return []
    now = now or now_kst()
    closed = bool(slot.get("closed"))
    limit = start
    if str(slot.get("date") or "") == now.strftime("%Y-%m-%d"):
        limit = max(start, now.hour * 60 + now.minute)
    busy = []
    for reservation in reservations:
        if reservation.get("status") != "active":
            continue
        begin = hhmm_to_min(reservation.get("start"))
        busy.append((begin, begin + reservation_minutes(reservation), reservation))
    blocks = []
    for begin in range(start, end, BLOCK_MINUTES):
        finish = min(begin + BLOCK_MINUTES, end)
        state_name = "free"
        user_name = ""
        reservation_id = 0
        if closed:
            state_name = "closed"
        elif begin < limit:
            state_name = "past"
        else:
            for busy_start, busy_end, reservation in busy:
                if _overlaps(begin, finish, busy_start, busy_end):
                    state_name = "reserved"
                    user_name = str(reservation.get("user_name") or "")
                    reservation_id = int(reservation.get("id") or 0)
                    break
        blocks.append({
            "start": fmt_minutes(begin),
            "end": fmt_minutes(finish),
            "minutes": finish - begin,
            "state": state_name,
            "user_name": user_name,
            "reservation_id": reservation_id,
        })
    return blocks


def shop_detail_payload(state: dict, shop_id: int, *, today: Optional[str] = None, owner: bool = False) -> dict:
    today = today or today_str()
    shop = state["shops"].get(int(shop_id))
    if shop is None:
        raise ForgeError("상점을 찾을 수 없습니다.", 404)
    shop_id = int(shop["id"])
    reservations = _active_reservations(state, shop_id)
    guests = {}
    for reservation in reservations:
        guests[reservation.get("user_name", "")] = guests.get(reservation.get("user_name", ""), 0) + 1

    slots = []
    if shop.get("type") == "craft":
        for slot in state["slots"].values():
            if int(slot.get("shop_id") or 0) != shop_id:
                continue
            if slot.get("closed") and str(slot.get("date") or "") < today:
                continue
            slot_res = _slot_reservations(state, int(slot["id"]))
            active = [r for r in slot_res if r.get("status") == "active"]
            slots.append({
                "id": int(slot["id"]),
                "date": slot.get("date", ""),
                "start": slot.get("start", ""),
                "end": slot.get("end", ""),
                "comment": slot.get("comment", ""),
                "closed": bool(slot.get("closed")),
                "created_at": slot.get("created_at", ""),
                "reservations": [{
                    "id": int(r["id"]),
                    "user_name": r.get("user_name", ""),
                    "memo": r.get("memo", ""),
                    "start": r.get("start", ""),
                    "end": fmt_minutes(hhmm_to_min(r.get("start")) + reservation_minutes(r)),
                    "minutes": reservation_minutes(r),
                    "duration": duration_label(reservation_minutes(r)),
                    "hours": int(r.get("hours") or 0),
                    "status": r.get("status", "active"),
                } for r in slot_res if r.get("status") == "active" or owner],
                "availability": {
                    "1": available_starts(slot, slot_res, 1),
                    "2": available_starts(slot, slot_res, MAX_HOURS),
                } if not slot.get("closed") else {"1": [], "2": []},
                # 30분 단위 블록 타임테이블 — 프론트가 이걸로 칸을 그린다.
                "blocks": slot_blocks(slot, slot_res),
                "min_minutes": MIN_RESERVE_MINUTES,
                "max_minutes": min(
                    MAX_RESERVE_MINUTES,
                    max(0, hhmm_to_min(slot.get("end")) - hhmm_to_min(slot.get("start"))),
                ),
                "active_count": len(active),
            })
        slots.sort(key=lambda item: (item["date"], item["start"], item["id"]))

    items = []
    if shop.get("type") == "goods":
        for item in state["items"].values():
            if int(item.get("shop_id") or 0) != shop_id:
                continue
            reserved = sum(int(r.get("qty") or 0) for r in reservations if int(r.get("item_id") or 0) == int(item["id"]))
            items.append({
                "id": int(item["id"]),
                "name": item.get("name", ""),
                "category": item.get("category", "기타"),
                "price": item.get("price", ""),
                "desc": item.get("desc", ""),
                "stock": int(item.get("stock") or 0),
                "active": bool(item.get("active", True)),
                "reserved": reserved,
                "created_at": item.get("created_at", ""),
            })
        # 판매 중인 물품을 위로, 품절(stock<=0·감춤)을 아래로 — 각 그룹 안은 분류·이름·ID 순서(안정 정렬).
        items.sort(key=goods_item_sort_key)

    order = []
    for reservation in sorted(state["reservations"].values(), key=lambda item: int(item.get("id") or 0), reverse=True):
        if int(reservation.get("shop_id") or 0) != shop_id:
            continue
        if reservation.get("status") != "active" and not owner:
            continue
        item = state["items"].get(int(reservation.get("item_id") or 0)) if reservation.get("kind") == "goods" else None
        order.append({
            "id": int(reservation["id"]),
            "kind": reservation.get("kind", "craft"),
            "status": reservation.get("status", "active"),
            "user_name": reservation.get("user_name", ""),
            "memo": reservation.get("memo", ""),
            "date": str(
                state["slots"].get(int(reservation.get("slot_id") or 0), {}).get("date", "")
                if reservation.get("kind") == "craft" else ""
            ),
            "start": reservation.get("start", ""),
            "end": (
                fmt_minutes(hhmm_to_min(reservation.get("start")) + reservation_minutes(reservation))
                if reservation.get("kind") == "craft" else ""
            ),
            "minutes": reservation_minutes(reservation) if reservation.get("kind") == "craft" else 0,
            "duration": (
                duration_label(reservation_minutes(reservation))
                if reservation.get("kind") == "craft" else ""
            ),
            "hours": int(reservation.get("hours") or 0),
            "item_name": item.get("name", "") if item else "",
            "qty": int(reservation.get("qty") or 0),
            "created_at": reservation.get("created_at", ""),
            "closed_at": reservation.get("closed_at", ""),
            # 🔔 예약 5분 전 DM 이 갈 예약인지 — 주인 화면에만 보여 준다.
            "reserver_linked": bool(owner and str(reservation.get("reserver_discord_id") or "").strip()),
            "reserver_discord_name": (
                str(reservation.get("reserver_discord_name") or "") if owner else ""
            ),
        })
        if len(order) >= 60:
            break

    bank = None
    if shop.get("type") == "bank":
        bank = bank_summary(state, shop, today)
        rows = [loan for loan in _shop_loans(state, shop_id) if owner or loan.get("status") == "active"]
        bank["loans"] = [loan_payload(state, loan, today=today, owner=owner) for loan in rows[:60]]

    mine = None
    if is_order_shop(shop):
        mine = mine_summary(state, shop)
        mine["ores"] = [ore_payload(ore) for ore in _shop_ores(state, shop_id)]
        # 방문자는 '대기 중 + 채광 완료' 만 본다(취소 기록은 주인만).
        rows = [
            order for order in _mine_orders(state, shop_id)
            if owner or order.get("status") in ("active", "done")
        ]
        rows.sort(key=lambda item: (0 if item.get("status") == "active" else 1, -int(item.get("id") or 0)))
        mine["orders"] = [mine_order_payload(state, order, owner=owner) for order in rows[:60]]

    return {
        "shop": {
            "id": shop_id,
            "name": shop.get("name", ""),
            "owner": shop.get("owner", ""),
            "type": shop.get("type", "craft"),
            "closed": bool(shop.get("closed")),
            "pinned": bool(shop.get("pinned")),
            # 📢 손님 화면 상단에 보여 줄 상점 공지(여러 줄). 비어 있으면 화면에서 숨긴다.
            "notice": str(shop.get("notice") or ""),
            "created_at": shop.get("created_at", ""),
            "max_hours": MAX_HOURS,
            "guests": len(guests),
            "owner_discord_linked": bool(str(shop.get("owner_discord_id") or "").strip()),
            # 디스코드 ID 는 주인 모드에서만 내려준다 (공개 화면에는 닉네임만).
            "owner_discord_name": str(shop.get("owner_discord_name") or ""),
            "owner_discord_id": str(shop.get("owner_discord_id") or "") if owner else "",
        },
        "slots": slots,
        "items": items,
        "reservations": order,
        "bank": bank,
        "mine": mine,
        "today": today,
        "updated_at": _now_text(),
    }


# ---------------------------------------------------------------------------
# 변경 이벤트 빌더 (검증 → FORGE_LOG 이벤트)
# ---------------------------------------------------------------------------
def _shop_of(state: dict, shop_id) -> dict:
    shop = state["shops"].get(_to_int(shop_id, "상점 번호"))
    if shop is None:
        raise ForgeError("상점을 찾을 수 없습니다.", 404)
    return shop


def _slot_of(state: dict, shop: dict, slot_id) -> dict:
    slot = state["slots"].get(_to_int(slot_id, "시간대 번호"))
    if slot is None or int(slot.get("shop_id") or 0) != int(shop["id"]):
        raise ForgeError("이 상점의 시간대가 아닙니다.", 404)
    return slot


def _item_of(state: dict, shop: dict, item_id) -> dict:
    item = state["items"].get(_to_int(item_id, "물품 번호"))
    if item is None or int(item.get("shop_id") or 0) != int(shop["id"]):
        raise ForgeError("이 상점의 물품이 아닙니다.", 404)
    return item


def _reservation_of(state: dict, shop: dict, reservation_id) -> dict:
    reservation = state["reservations"].get(_to_int(reservation_id, "예약 번호"))
    if reservation is None or int(reservation.get("shop_id") or 0) != int(shop["id"]):
        raise ForgeError("이 상점의 예약이 아닙니다.", 404)
    return reservation


def build_shop_create(state: dict, data: dict) -> dict:
    if len(state["shops"]) >= MAX_SHOPS:
        raise ForgeError("상점이 너무 많습니다. 오래된 상점을 정리해 주세요.", 409)
    name = _clean_text(data.get("name"), 40, "상점 이름", required=True)
    owner = _clean_text(data.get("owner"), 20, "주인 닉네임", required=True)
    shop_type = str(data.get("type") or "").strip()
    if shop_type not in SHOP_TYPES:
        raise ForgeError(
            "상점 유형을 선택해 주세요. (대장장이 / 물품 판매 / 은행 / 여명 의뢰 / 채집물 의뢰 / 수렵 의뢰)"
        )
    pin = _clean_pin(data.get("pin"), "상점 비밀번호")
    owner_discord_id = str(data.get("owner_discord_id") or "").strip()
    owner_discord_name = _clean_text(data.get("owner_discord_name"), 40, "디스코드 닉네임") if owner_discord_id else ""
    shop_id = int(state["next_shop_id"])
    event = {
        "v": EVENT_VERSION,
        "action": "shop_create",
        "id": shop_id,
        "name": name,
        "owner": owner,
        "type": shop_type,
        "pin_hash": hash_pin(pin),
        "owner_discord_id": owner_discord_id,
        "owner_discord_name": owner_discord_name,
        "created_at": _now_text(),
    }
    if shop_type == "bank":
        event["bank"] = _bank_from_form(data)
    if shop_type in ORDER_KINDS:
        mine, ores = _mine_from_form(state, data, ORDER_KINDS[shop_type])
        event["mine"] = mine
        event["mine_ores"] = ores
    return event


def _bank_from_form(data: dict) -> dict:
    """생성/설정 폼에서 은행 조건을 꺼낸다 — 금액은 모두 원 단위 정수."""
    return {
        "limit": parse_bank_limit(data.get("bank_limit")),
        "grace_days": parse_grace_days(data.get("bank_grace_days")),
        "daily_rate": parse_daily_rate(data.get("bank_daily_rate")),
        "comment": _clean_notice(data.get("bank_comment"), MAX_BANK_COMMENT, "은행 안내"),
    }


def _mine_from_form(state: dict, data: dict, kind: Optional[dict] = None) -> tuple:
    """생성 폼에서 광부 설정(안내)과 받을 광물 목록을 꺼낸다.

    ``mine_ores`` 는 ["루비", …] 또는 [{"name": "루비", "price": "500골드"}, …] 둘 다 받는다.
    같은 이름은 한 번만 등록한다. 채집물·수렵 의뢰(free)는 목록 없이도 열 수 있다.
    """
    kind = kind or ORDER_KINDS["miner"]
    comment = _clean_notice(data.get("mine_comment"), MAX_MINE_COMMENT, f"{kind['worker']} 안내")
    raw = data.get("mine_ores")
    rows: List[dict] = []
    if raw is None:
        # 폼이 광물 목록을 보내지 않으면 기본(루비·크리스탈·토파즈)으로 시작한다.
        rows = [{"name": name, "price": ""} for name in (() if kind["free"] else DEFAULT_MINE_ORES)]
    elif isinstance(raw, str):
        rows = [{"name": part, "price": ""} for part in re.split(r"[,\n]+", raw) if part.strip()]
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                # 체크박스를 끄면 active=false 로 보내진다 — 그 광물은 등록하지 않는다.
                if item.get("active") is False:
                    continue
                if str(item.get("name") or "").strip():
                    rows.append({"name": item.get("name"), "price": item.get("price")})
            elif item not in (None, ""):
                rows.append({"name": item, "price": ""})
    if not rows:
        if kind["free"]:
            return {"comment": comment}, []
        raise ForgeError("받을 광물·나무를 하나 이상 골라 주세요. (기본: 루비 · 크리스탈 · 토파즈 · 나무)")
    if len(rows) > MAX_ORES_PER_SHOP:
        raise ForgeError(f"{kind['thing']}은 상점당 {MAX_ORES_PER_SHOP}종까지 등록할 수 있습니다.", 409)
    ores: List[dict] = []
    seen = set()
    next_id = int(state.get("next_ore_id") or 1)
    for row in rows:
        name = _clean_ore_name(row.get("name"), f"{kind['thing']} 이름")
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        price = _clean_text(row.get("price"), MAX_ORE_PRICE, f"{name} 가격/조건")
        ores.append({"id": next_id, "name": name, "price": price})
        next_id += 1
    if not ores:
        raise ForgeError("받을 광물·나무를 하나 이상 골라 주세요. (기본: 루비 · 크리스탈 · 토파즈 · 나무)")
    return {"comment": comment}, ores


def build_shop_link_discord(state: dict, shop: dict, discord_id: str, discord_name: str = "") -> dict:
    """상점 주인 디스코드 DM 연결/변경/해제 이벤트."""
    shop_id = int(shop["id"])
    current_id = str(shop.get("owner_discord_id") or "").strip()
    if not discord_id:
        if not current_id:
            raise ForgeError("지금은 디스코드 알림이 연결되어 있지 않습니다.", 409)
        return {
            "v": EVENT_VERSION,
            "action": "shop_link_discord",
            "id": shop_id,
            "owner_discord_id": "",
            "owner_discord_name": "",
            "at": _now_text(),
        }
    if discord_id == current_id:
        raise ForgeError("이미 그 길드원으로 연결되어 있습니다.", 409)
    return {
        "v": EVENT_VERSION,
        "action": "shop_link_discord",
        "id": shop_id,
        "owner_discord_id": str(discord_id),
        "owner_discord_name": _clean_text(discord_name, 40, "디스코드 닉네임"),
        "at": _now_text(),
    }


def build_shop_delete(state: dict, shop: dict, actor: str = "owner") -> dict:
    active = [r for r in state["reservations"].values()
              if int(r.get("shop_id") or 0) == int(shop["id"]) and r.get("status") == "active"]
    if active:
        raise ForgeError("진행 중인 예약을 먼저 취소/완료한 뒤 삭제해 주세요.", 409)
    if active_loans(state, int(shop["id"])):
        raise ForgeError("아직 갚지 않은 대출이 있습니다. 대출을 먼저 상환 완료·취소한 뒤 삭제해 주세요.", 409)
    if active_mine_orders(state, int(shop["id"])):
        raise ForgeError(
            f"진행 중인 {order_kind(shop)['work']} 의뢰·바로 구매가 있습니다. 신청을 먼저 완료·취소한 뒤 삭제해 주세요.", 409
        )
    return {
        "v": EVENT_VERSION,
        "action": "shop_delete",
        "id": int(shop["id"]),
        "name": str(shop.get("name") or ""),
        "by": actor,
        "at": _now_text(),
    }


def build_shop_state(state: dict, shop: dict, closed: bool) -> dict:
    return {
        "v": EVENT_VERSION,
        "action": "shop_close" if closed else "shop_reopen",
        "id": int(shop["id"]),
        "at": _now_text(),
    }


def build_shop_pin(state: dict, shop: dict, pinned: bool, actor: str = "관리진") -> dict:
    """📌 상점을 상점 목록 맨 위에 고정하거나 풀기 (관리진)."""
    if bool(shop.get("pinned")) == bool(pinned):
        raise ForgeError("이미 상단에 고정된 상점입니다." if pinned else "이미 고정이 해제된 상점입니다.", 409)
    return {
        "v": EVENT_VERSION,
        "action": "shop_pin",
        "id": int(shop["id"]),
        "name": str(shop.get("name") or ""),
        "pinned": bool(pinned),
        "by": actor,
        "at": _now_text(),
    }


def build_shop_notice(state: dict, shop: dict, data: dict, actor: str = "owner") -> dict:
    """📢 상점 공지 저장 — 주인 모드(PIN) 또는 관리진 PIN. 빈 값이면 공지를 지운다."""
    notice = _clean_notice(data.get("notice", ""), MAX_SHOP_NOTICE, "상점 공지")
    return {
        "v": EVENT_VERSION,
        "action": "set_shop_notice",
        "id": int(shop["id"]),
        "name": str(shop.get("name") or ""),
        "notice": notice,
        "by": actor,
        "at": _now_text(),
    }


def _validate_slot_span(data: dict) -> tuple:
    """시작·종료 시간(HH:MM)을 분으로 바꾸고 한 시간대 길이 규칙을 확인한다."""
    start = parse_time_minutes(data.get("start"), field="시작 시간")
    end = parse_time_minutes(data.get("end"), allow_24=True, field="종료 시간")
    if end <= start:
        raise ForgeError("종료 시간은 시작 시간보다 늦어야 합니다.")
    if end - start < 60:
        raise ForgeError("시간대는 1시간 이상으로 열어 주세요.")
    if end - start > 12 * 60:
        raise ForgeError("한 시간대는 12시간까지 열 수 있습니다.")
    return start, end


def build_slot_open(state: dict, shop: dict, data: dict, *, today: Optional[str] = None) -> dict:
    if shop.get("type") != "craft":
        raise ForgeError("대장장이 상점에서만 시간대를 열 수 있습니다.", 400)
    today = today or today_str()
    date = parse_date(data.get("date"))
    if date < today:
        raise ForgeError("지난 날짜에는 시간을 열 수 없습니다.")
    limit = (now_kst().date() + timedelta(days=120)).strftime("%Y-%m-%d")
    if date > limit:
        raise ForgeError("120일 뒤까지만 시간을 열 수 있습니다.")
    start, end = _validate_slot_span(data)
    comment = _clean_text(data.get("comment"), 200, "코멘트")
    for existing in state["slots"].values():
        if int(existing.get("shop_id") or 0) != int(shop["id"]) or existing.get("date") != date:
            continue
        # 마감(closed)한 시간대는 새 시간을 여는 데 걸리지 않는다 — 마감 위에 다시 열 수 있다.
        if existing.get("closed"):
            continue
        if start < hhmm_to_min(existing.get("end")) and end > hhmm_to_min(existing.get("start")):
            raise ForgeError("같은 날짜에 겹치는 시간대가 이미 있습니다.", 409)
    if len([s for s in state["slots"].values() if int(s.get("shop_id") or 0) == int(shop["id"])]) >= MAX_SLOTS_PER_SHOP:
        raise ForgeError("시간대가 너무 많습니다. 지난 시간대를 정리해 주세요.", 409)
    slot_id = int(state["next_slot_id"])
    return {
        "v": EVENT_VERSION,
        "action": "slot_open",
        "id": slot_id,
        "shop_id": int(shop["id"]),
        "date": date,
        "start": fmt_minutes(start),
        "end": fmt_minutes(end),
        "comment": comment,
        "created_at": _now_text(),
    }


def week_monday(value: str) -> str:
    """그 날짜가 속한 주의 월요일(YYYY-MM-DD)."""
    day = datetime.strptime(str(value), "%Y-%m-%d").date()
    return (day - timedelta(days=day.weekday())).strftime("%Y-%m-%d")


def _short_date(value) -> str:
    """'12/08(화)' — 안내 문구용 짧은 날짜."""
    text = str(value or "")
    match = _DATE.match(text)
    if not match:
        return text
    try:
        day = datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return text
    return f"{day.month}/{day.day:02d}({'월화수목금토일'[day.weekday()]})"


def _batch_message(plan: dict, noun: str = "시간대") -> str:
    """'3일 시간대를 열었습니다. 2일은 건너뛰었습니다(12/08(화) — 같은 날짜에 겹치는 …).'"""
    opened = plan.get("events") or []
    skipped = plan.get("skipped") or []
    text = f"{len(opened)}일 {noun}를 열었습니다."
    if skipped:
        groups: Dict[str, List[str]] = {}
        for item in skipped:
            groups.setdefault(str(item.get("reason") or "열 수 없음"), []).append(_short_date(item.get("date")))
        detail = "; ".join(f"{', '.join(dates)} — {reason}" for reason, dates in groups.items())
        text += f" {len(skipped)}일은 건너뛰었습니다({detail})."
    return text


def _open_targets(state: dict, shop: dict, targets: List[dict], *, today: str) -> dict:
    """날짜별 slot_open 이벤트를 만든다 — 겹침·지난 날짜·한도 초과는 건너뛰고 사유를 모은다.

    이벤트를 하나씩 기존 ``slot_open`` 으로 기록하므로 FORGE_LOG 복원·시간대 닫기·상점 삭제와
    100% 호환된다. (새 액션 타입을 복원 코드에 추가할 필요가 없다.)
    """
    work = copy.deepcopy(state)
    events: List[dict] = []
    skipped: List[dict] = []
    for target in targets:
        payload = {
            "date": target.get("date"),
            "start": target.get("start"),
            "end": target.get("end"),
            "comment": target.get("comment") or "",
        }
        try:
            event = build_slot_open(work, shop, payload, today=today)
        except ForgeError as exc:
            skipped.append({
                "date": str(target.get("date") or ""),
                "start": str(target.get("start") or ""),
                "end": str(target.get("end") or ""),
                "reason": exc.message,
            })
            continue
        events.append(event)
        apply_event(work, event)
    return {"events": events, "skipped": skipped, "shop_id": int(shop["id"])}


def _parse_target_dates(raw) -> List[str]:
    """열 날짜 목록(문자열 또는 배열)을 YYYY-MM-DD 목록으로 — 중복 제거·최대 14일."""
    if isinstance(raw, str):
        raw = [part for part in re.split(r"[,\s]+", raw) if part]
    if not isinstance(raw, list) or not raw:
        raise ForgeError("열 날짜를 하나 이상 골라 주세요.")
    if len(raw) > MAX_BATCH_DAYS:
        raise ForgeError(f"한 번에 {MAX_BATCH_DAYS}일까지만 열 수 있습니다.")
    dates: List[str] = []
    for value in raw:
        date = parse_date(value)
        if date not in dates:
            dates.append(date)
    return dates


def merge_block_spans(starts) -> List[tuple]:
    """30분 칸 시작 시각(분) 목록을 연속 구간 [(시작, 끝)] 으로 묶는다.

    예) 960, 990, 1080, 1110 → [(960, 1020), (1080, 1140)]  (16:00~17:00, 18:00~19:00)
    """
    values = sorted({int(value) for value in (starts or [])})
    spans: List[tuple] = []
    for begin in values:
        if spans and spans[-1][1] == begin:
            spans[-1] = (spans[-1][0], begin + BLOCK_MINUTES)
        else:
            spans.append((begin, begin + BLOCK_MINUTES))
    return spans


def _parse_block_starts(data: dict) -> List[int]:
    """주인이 켠 30분 칸 시작 시각들 — 쉼표/공백 문자열도 받는다."""
    raw = data.get("blocks")
    if isinstance(raw, str):
        raw = [part for part in re.split(r"[,\s]+", raw) if part]
    if not isinstance(raw, list) or not raw:
        raise ForgeError("열 시간 칸을 하나 이상 골라 주세요.")
    if len(raw) > 24 * 60 // BLOCK_MINUTES:
        raise ForgeError("시간 칸이 너무 많습니다. 다시 골라 주세요.")
    starts: List[int] = []
    for value in raw:
        begin = parse_time_minutes(value, field="시간 칸")
        if begin not in starts:
            starts.append(begin)
    return sorted(starts)


def build_slot_batch_open(state: dict, shop: dict, data: dict, *, today: Optional[str] = None) -> dict:
    """여러 날짜(최대 14일)에 같은 시간대를 한 번에 연다.

    - 기간 지난 날짜나 이미 겹치는 시간대가 있는 날은 건너뛰고, 연 날짜와 건너뛴 날짜를 함께 돌려준다.
    - 시작·종료 시간 자체가 잘못되면 요청 전체를 거절한다(모든 날짜에 같은 시간을 쓰므로).
    """
    if shop.get("type") != "craft":
        raise ForgeError("대장장이 상점에서만 시간대를 열 수 있습니다.", 400)
    today = today or today_str()
    dates = _parse_target_dates(data.get("dates"))
    start, end = _validate_slot_span(data)
    note = data.get("note") if data.get("note") is not None else data.get("comment")
    comment = _clean_text(note, 200, "메모")
    targets = [{"date": date, "start": fmt_minutes(start), "end": fmt_minutes(end), "comment": comment}
               for date in sorted(dates)]
    plan = _open_targets(state, shop, targets, today=today)
    if not plan["events"]:
        reason = plan["skipped"][0]["reason"] if plan["skipped"] else "열 수 있는 날짜가 없습니다."
        raise ForgeError(f"열 수 있는 날짜가 없습니다. ({reason})", 409)
    return plan


def _skip_summary(skipped: List[dict], noun: str = "칸") -> str:
    """건너뛴 항목을 사유별로 묶은 한 문장 — '3개 칸은 건너뛰었습니다(12/08(화) — 겹치는 …).'"""
    if not skipped:
        return ""
    groups: Dict[str, List[str]] = {}
    for item in skipped:
        label = _short_date(item.get("date"))
        if item.get("start"):
            label += " " + str(item.get("start"))
        groups.setdefault(str(item.get("reason") or "열 수 없음"), []).append(label)
    detail = "; ".join(f"{', '.join(labels)} — {reason}" for reason, labels in groups.items())
    return f" {len(skipped)}개 {noun}은 건너뛰었습니다({detail})."


def build_slot_blocks_open(state: dict, shop: dict, data: dict, *, today: Optional[str] = None) -> dict:
    """주인이 켠 30분 칸들을 연속 구간으로 묶어 날짜별 ``slot_open`` 으로 연다.

    예) 16:00·16:30·18:00·18:30 → 16:00~17:00, 18:00~19:00 두 구간 (17:00~18:00 은 비워 둠).
    날짜별·구간별로 기존 ``slot_open`` 이벤트를 하나씩 남기므로 복원·시간대 닫기·주간 복사와
    100% 호환되고, 예약 화면도 손댈 필요가 없다.
    """
    if shop.get("type") != "craft":
        raise ForgeError("대장장이 상점에서만 시간대를 열 수 있습니다.", 400)
    today = today or today_str()
    dates = _parse_target_dates(data.get("dates"))
    spans = merge_block_spans(_parse_block_starts(data))
    short = [span for span in spans if span[1] - span[0] < 60]
    if short:
        label = ", ".join(fmt_minutes(begin) for begin, _ in short[:4])
        raise ForgeError(
            f"{label} 칸은 30분 한 칸이라 시간대를 열 수 없습니다. 옆 칸까지 함께 켜 주세요."
        )
    long = [span for span in spans if span[1] - span[0] > 12 * 60]
    if long:
        raise ForgeError("한 구간은 12시간까지 열 수 있습니다. 칸을 나눠서 열어 주세요.")
    note = data.get("note") if data.get("note") is not None else data.get("comment")
    comment = _clean_text(note, 200, "메모")
    targets = [
        {"date": date, "start": fmt_minutes(begin), "end": fmt_minutes(end), "comment": comment}
        for date in sorted(dates) for begin, end in spans
    ]
    plan = _open_targets(state, shop, targets, today=today)
    if not plan["events"]:
        reason = plan["skipped"][0]["reason"] if plan["skipped"] else "열 수 있는 칸이 없습니다."
        raise ForgeError(f"열 수 있는 칸이 없습니다. ({reason})", 409)
    plan["spans"] = [{"start": fmt_minutes(begin), "end": fmt_minutes(end)} for begin, end in spans]
    plan["date_count"] = len(dates)
    return plan


def _blocks_message(plan: dict) -> str:
    """'12/08(화) 1일에 16:00~17:00, 18:00~19:00 구간으로 시간대 2개를 열었습니다.'"""
    events = plan.get("events") or []
    spans = plan.get("spans") or []
    days = sorted({str(event.get("date") or "") for event in events})
    span_text = ", ".join(f"{span['start']}~{span['end']}" for span in spans[:4])
    if len(spans) > 4:
        span_text += f" 외 {len(spans) - 4}구간"
    where = _short_date(days[0]) if len(days) == 1 else f"{len(days)}일"
    text = f"{where}에 {span_text} 구간으로 시간대 {len(events)}개를 열었습니다."
    return text + _skip_summary(plan.get("skipped") or [])


def build_slot_copy_week(state: dict, shop: dict, data: dict, *, today: Optional[str] = None) -> dict:
    """이번 주(월~일)에 열린 시간대의 요일·시간을 다음 주 같은 요일에 그대로 연다."""
    if shop.get("type") != "craft":
        raise ForgeError("대장장이 상점에서만 시간대를 열 수 있습니다.", 400)
    today = today or today_str()
    source_start = week_monday(parse_date(data.get("week_start"))) if data.get("week_start") else week_monday(today)
    source_day = datetime.strptime(source_start, "%Y-%m-%d").date()
    source_end = (source_day + timedelta(days=6)).strftime("%Y-%m-%d")
    target_start = (source_day + timedelta(days=7)).strftime("%Y-%m-%d")
    target_end = (source_day + timedelta(days=13)).strftime("%Y-%m-%d")
    raw_note = data.get("note")
    note_override = _clean_text(raw_note, 200, "메모") if raw_note not in (None, "") else ""

    sources = sorted(
        [slot for slot in state["slots"].values()
         if int(slot.get("shop_id") or 0) == int(shop["id"])
         and not slot.get("closed")
         and source_start <= str(slot.get("date") or "") <= source_end],
        key=lambda slot: (str(slot.get("date") or ""), str(slot.get("start") or ""), int(slot.get("id") or 0)),
    )
    if not sources:
        raise ForgeError("이번 주에 열린 시간대가 없습니다. 먼저 이번 주 시간대를 열어 주세요.", 409)

    targets: List[dict] = []
    seen = set()
    for slot in sources:
        date = (datetime.strptime(str(slot["date"]), "%Y-%m-%d").date() + timedelta(days=7)).strftime("%Y-%m-%d")
        start, end = str(slot.get("start") or ""), str(slot.get("end") or "")
        key = (date, start, end)
        if key in seen:
            continue
        seen.add(key)
        targets.append({
            "date": date,
            "start": start,
            "end": end,
            "comment": note_override or str(slot.get("comment") or ""),
        })

    plan = _open_targets(state, shop, targets, today=today)
    if not plan["events"]:
        reason = plan["skipped"][0]["reason"] if plan["skipped"] else "다음 주에 열 수 있는 시간대가 없습니다."
        raise ForgeError(f"다음 주에 열 수 있는 시간대가 없습니다. ({reason})", 409)
    plan["source_count"] = len(sources)
    plan["source_week"] = {"start": source_start, "end": source_end}
    plan["target_week"] = {"start": target_start, "end": target_end}
    return plan


def build_slot_close(state: dict, shop: dict, data: dict) -> dict:
    slot = _slot_of(state, shop, data.get("slot_id"))
    if slot.get("closed"):
        raise ForgeError("이미 닫힌 시간대입니다.", 409)
    active = [r for r in _slot_reservations(state, int(slot["id"])) if r.get("status") == "active"]
    if active:
        raise ForgeError("예약이 남아 있는 시간대는 닫을 수 없습니다. 예약을 먼저 완료·취소해 주세요.", 409)
    return {
        "v": EVENT_VERSION,
        "action": "slot_close",
        "id": int(slot["id"]),
        "shop_id": int(shop["id"]),
        "at": _now_text(),
    }


def build_slot_reopen(state: dict, shop: dict, data: dict, *, today: Optional[str] = None) -> dict:
    """실수로 닫은 시간대를 다시 연다 — 같은 날짜에 이미 열린 다른 시간대와 겹치면 막는다."""
    slot = _slot_of(state, shop, data.get("slot_id"))
    if not slot.get("closed"):
        raise ForgeError("이미 열려 있는 시간대입니다.", 409)
    today = today or today_str()
    if str(slot.get("date") or "") < today:
        raise ForgeError("지난 날짜의 시간대는 다시 열 수 없습니다. 새로 시간을 열어 주세요.")
    start = hhmm_to_min(slot.get("start"))
    end = hhmm_to_min(slot.get("end"))
    for other in state["slots"].values():
        if int(other.get("id") or 0) == int(slot["id"]) or other.get("closed"):
            continue
        if int(other.get("shop_id") or 0) != int(shop["id"]) or other.get("date") != slot.get("date"):
            continue
        if start < hhmm_to_min(other.get("end")) and end > hhmm_to_min(other.get("start")):
            raise ForgeError("같은 날짜에 겹치는 시간대가 이미 열려 있습니다. 먼저 그 시간대를 닫아 주세요.", 409)
    return {
        "v": EVENT_VERSION,
        "action": "slot_reopen",
        "id": int(slot["id"]),
        "shop_id": int(shop["id"]),
        "at": _now_text(),
    }


def build_item_add(state: dict, shop: dict, data: dict) -> dict:
    if shop.get("type") != "goods":
        raise ForgeError("물품 판매 상점에서만 물품을 등록할 수 있습니다.", 400)
    name = _clean_text(data.get("name"), 40, "물품 이름", required=True)
    category = str(data.get("category") or "기타").strip()
    if category not in ITEM_CATEGORIES:
        raise ForgeError("분류는 요리·물약·기타 중에서 골라 주세요.")
    price = _clean_text(data.get("price"), 100, "가격")
    desc = _clean_text(data.get("desc"), 500, "설명")
    stock = _to_int(data.get("stock"), "수량")
    if stock < 1 or stock > 999:
        raise ForgeError("수량은 1~999개로 적어 주세요.")
    if len([i for i in state["items"].values() if int(i.get("shop_id") or 0) == int(shop["id"])]) >= MAX_ITEMS_PER_SHOP:
        raise ForgeError("물품이 너무 많습니다. 쓰지 않는 물품을 정리해 주세요.", 409)
    item_id = int(state["next_item_id"])
    return {
        "v": EVENT_VERSION,
        "action": "item_add",
        "id": item_id,
        "shop_id": int(shop["id"]),
        "name": name,
        "category": category,
        "price": price,
        "desc": desc,
        "stock": stock,
        "created_at": _now_text(),
    }


def build_item_update(state: dict, shop: dict, data: dict) -> dict:
    item = _item_of(state, shop, data.get("item_id"))
    event = {
        "v": EVENT_VERSION,
        "action": "item_update",
        "id": int(item["id"]),
        "shop_id": int(shop["id"]),
        "at": _now_text(),
    }
    if "stock" in data and data.get("stock") is not None:
        stock = _to_int(data.get("stock"), "수량")
        if stock < 0 or stock > 999:
            raise ForgeError("수량은 0~999개로 적어 주세요.")
        event["stock"] = stock
    if "active" in data and data.get("active") is not None:
        event["active"] = bool(data.get("active"))
    if "name" in data:
        event["name"] = _clean_text(data.get("name"), 40, "물품 이름", required=True)
    if "category" in data:
        category = str(data.get("category") or "기타").strip()
        if category not in ITEM_CATEGORIES:
            raise ForgeError("분류는 요리·물약·기타 중에서 골라 주세요.")
        event["category"] = category
    if "price" in data:
        event["price"] = _clean_text(data.get("price"), 100, "가격")
    if "desc" in data:
        event["desc"] = _clean_text(data.get("desc"), 500, "설명")
    if len(event) <= 5:
        raise ForgeError("바꿀 내용이 없습니다.")
    return event


def build_item_delete(state: dict, shop: dict, data: dict, actor: str = "owner") -> dict:
    """물품 삭제 — 상점 삭제·시간대 닫기와 같이 진행 중인 예약이 있으면 막는다.

    예약이 남은 물품은 먼저 완료·취소해야 삭제된다(지난 예약 기록은 물품 이름과 함께 남는다).
    """
    if shop.get("type") != "goods":
        raise ForgeError("물품 판매 상점에서만 물품을 삭제할 수 있습니다.", 400)
    item = _item_of(state, shop, data.get("item_id") if data.get("item_id") not in (None, "") else data.get("id"))
    active = [
        r for r in state["reservations"].values()
        if int(r.get("shop_id") or 0) == int(shop["id"])
        and int(r.get("item_id") or 0) == int(item["id"])
        and r.get("status") == "active"
    ]
    if active:
        raise ForgeError("예약이 남아 있는 물품은 삭제할 수 없습니다. 예약을 먼저 완료·취소해 주세요.", 409)
    return {
        "v": EVENT_VERSION,
        "action": "item_delete",
        "id": int(item["id"]),
        "shop_id": int(shop["id"]),
        "name": str(item.get("name") or ""),
        "by": actor,
        "at": _now_text(),
    }


def _reserve_minutes(data: dict, start: int) -> int:
    """요청에서 이용 시간(분)을 뽑는다 — end > minutes > hours(옛 방식) 순.

    30분 단위(30·60·90·120분)만 허용하고, 슬롯 한도(최대 2시간)를 넘으면 거절한다.
    """
    raw_end = data.get("end")
    if raw_end not in (None, ""):
        end = parse_time_minutes(raw_end, allow_24=True, field="종료 시간")
        minutes = end - start
        if minutes <= 0:
            raise ForgeError("종료 시간은 시작 시간보다 뒤로 정해 주세요.")
    elif str(data.get("minutes") if data.get("minutes") is not None else "").strip() != "":
        minutes = _to_int(data.get("minutes"), "이용 시간")
    else:
        hours = _to_int(data.get("hours") if data.get("hours") is not None else 1, "이용 시간")
        if hours not in (1, MAX_HOURS):
            raise ForgeError("이용 시간은 30분 단위로 골라 주세요. (30분 ~ 2시간)")
        minutes = hours * 60
    if minutes < MIN_RESERVE_MINUTES or minutes % BLOCK_MINUTES != 0:
        raise ForgeError("이용 시간은 30분 단위로 골라 주세요. (30분 ~ 2시간)")
    if minutes > MAX_RESERVE_MINUTES:
        raise ForgeError(f"한 번에 최대 {MAX_RESERVE_MINUTES // 60}시간까지 예약할 수 있습니다.")
    return minutes


def _reserver_link(data: dict) -> dict:
    """예약자 디스코드 연결(선택) — 화면에서 길드원을 골랐을 때만 저장할 값을 만든다.

    고르지 않으면(닉네임만 적는 예전 방식) 빈 dict 라 예약 기록이 전과 똑같이 남는다.
    """
    raw_id = str(data.get("reserver_discord_id") or "").strip()
    if not raw_id:
        return {}
    if not re.fullmatch(r"\d{1,25}", raw_id):
        raise ForgeError("디스코드 멤버를 목록에서 다시 골라 주세요.")
    name = _clean_text(data.get("reserver_discord_name"), 40, "디스코드 닉네임") \
        if str(data.get("reserver_discord_name") or "").strip() else ""
    return {"reserver_discord_id": raw_id, "reserver_discord_name": name}


def build_reserve(state: dict, shop: dict, data: dict, *, today: Optional[str] = None) -> dict:
    if is_order_shop(shop):
        kind = order_kind(shop)
        raise ForgeError(f"{kind['shop']} 상점은 {kind['work']} 의뢰나 바로 구매로 신청해 주세요.", 400)
    if shop.get("closed"):
        raise ForgeError("지금은 상점이 닫혀 있어 예약할 수 없습니다.", 409)
    today = today or today_str()
    user_name = _clean_text(data.get("user_name"), 20, "닉네임", required=True)
    # 상점 유형과 상관없이 같은 닉네임의 진행 중 예약을 여러 건 둘 수 있다(2026-12-17 슬기님 요청).
    # 대장장이(제작)는 이미 예약된 시간과 겹치는지만 보고(_overlaps), 상점당 예약 상한·물품 재고 검사는 그대로 둔다.
    active_count = sum(
        1 for r in state["reservations"].values()
        if int(r.get("shop_id") or 0) == int(shop["id"]) and r.get("status") == "active"
    )
    if active_count >= MAX_RESERVATIONS_PER_SHOP:
        raise ForgeError("예약이 너무 많습니다. 주인에게 문의해 주세요.", 409)
    memo = _clean_text(data.get("memo"), 200, "메모")
    cancel_pin = _clean_pin(data.get("cancel_pin"), "취소용 PIN", 4, 4)
    event = {
        "v": EVENT_VERSION,
        "action": "reserve",
        "id": int(state["next_res_id"]),
        "shop_id": int(shop["id"]),
        "kind": str(shop.get("type")),
        "user_name": user_name,
        "memo": memo,
        "cancel_hash": hash_pin(cancel_pin),
        "created_at": _now_text(),
    }
    event.update(_reserver_link(data))

    if shop.get("type") == "craft":
        slot = _slot_of(state, shop, data.get("slot_id"))
        if slot.get("closed"):
            raise ForgeError("닫힌 시간대에는 예약할 수 없습니다.", 409)
        if str(slot.get("date") or "") < today:
            raise ForgeError("지난 날짜에는 예약할 수 없습니다.", 409)
        slot_start = hhmm_to_min(slot.get("start"))
        slot_end = hhmm_to_min(slot.get("end"))
        start = parse_time_minutes(data.get("start"), field="시작 시간")
        minutes = _reserve_minutes(data, start)
        if start < slot_start or start + minutes > slot_end:
            raise ForgeError("열린 시간대 범위 안에서 예약해 주세요. 다른 시각을 골라 주세요.", 409)
        reservations = _slot_reservations(state, int(slot["id"]))
        if any(_overlaps(start, start + minutes, busy_start, busy_end)
               for busy_start, busy_end in _active_busy(reservations)):
            raise ForgeError("이미 예약된 시간이 포함되어 있습니다.", 409)
        if fmt_minutes(start) not in available_minutes_starts(slot, reservations, minutes):
            raise ForgeError("지난 시각에는 예약할 수 없습니다. 다른 시각을 골라 주세요.", 409)
        event.update({
            "slot_id": int(slot["id"]),
            "start": fmt_minutes(start),
            "end": fmt_minutes(start + minutes),
            "minutes": minutes,
            # 옛 기록·화면과의 호환 — 1시간·2시간일 때만 hours 가 의미 있다.
            "hours": minutes // 60,
            "date": slot.get("date"),
        })
        return event

    item = _item_of(state, shop, data.get("item_id"))
    if not item.get("active", True):
        raise ForgeError("품절된 물품입니다.", 409)
    qty = _to_int(data.get("qty") or 1, "수량")
    if qty < 1 or qty > 99:
        raise ForgeError("수량은 1~99개로 적어 주세요.")
    if int(item.get("stock") or 0) < qty:
        raise ForgeError(f"남은 수량이 부족합니다. (남은 수량 {int(item.get('stock') or 0)}개)", 409)
    event.update({"item_id": int(item["id"]), "qty": qty})
    return event


MAX_CART_ITEMS = 30  # 장바구니 한 번에 담을 수 있는 물품 종류
MAX_CART_QTY = 99  # 물품 한 종류의 최대 수량 — 개별 예약(build_reserve)과 같은 상한


def normalize_cart_items(raw) -> List[dict]:
    """장바구니 ``items`` 를 검증·정리한다 — 같은 물품이 여러 번 오면 수량을 합쳐 한 항목으로 만든다.

    담은 순서를 그대로 지키고, 수량은 1~99개만 받는다. 하나라도 잘못되면 아무 항목도 만들지 않는다.
    """
    if not isinstance(raw, list) or not raw:
        raise ForgeError("장바구니가 비어 있습니다. 예약할 물품을 먼저 담아 주세요.", 400)
    merged: List[dict] = []
    seen = {}
    for entry in raw:
        if not isinstance(entry, dict):
            raise ForgeError("장바구니 항목 형식이 올바르지 않습니다.", 400)
        item_id = _to_int(entry.get("item_id"), "물품 번호")
        raw_qty = entry.get("qty")
        qty = 1 if raw_qty in (None, "") else _to_int(raw_qty, "수량")
        if qty < 1 or qty > MAX_CART_QTY:
            raise ForgeError(f"수량은 1~{MAX_CART_QTY}개로 적어 주세요.")
        if item_id in seen:
            total = int(merged[seen[item_id]]["qty"]) + qty
            if total > MAX_CART_QTY:
                raise ForgeError(f"한 물품은 {MAX_CART_QTY}개까지 예약할 수 있습니다.")
            merged[seen[item_id]]["qty"] = total
            continue
        if len(merged) >= MAX_CART_ITEMS:
            raise ForgeError(
                f"한 번에 {MAX_CART_ITEMS}종까지 담을 수 있습니다. 장바구니를 나눠 예약해 주세요.", 400
            )
        seen[item_id] = len(merged)
        merged.append({"item_id": item_id, "qty": qty})
    return merged


def build_reserve_batch(state: dict, shop: dict, data: dict) -> dict:
    """장바구니(여러 물품)를 한 번에 예약한다 — 검증이 하나라도 실패하면 예약을 하나도 만들지 않는다.

    모든 검사(열린 상점·빈 장바구니·수량·품절·남은 재고·상점당 예약 상한)를 먼저 끝낸 뒤,
    기존 ``reserve`` 이벤트를 물품마다 하나씩 만든다. 그래서 FORGE_LOG 복원·완료/취소·PIN 취소와
    100% 호환되고, 같은 PIN 으로 예약 건별 취소도 그대로 된다.
    """
    if shop.get("type") != "goods":
        raise ForgeError("물품 판매 상점에서만 장바구니로 한꺼번에 예약할 수 있습니다.", 400)
    if shop.get("closed"):
        raise ForgeError("지금은 상점이 닫혀 있어 예약할 수 없습니다.", 409)
    user_name = _clean_text(data.get("user_name"), 20, "닉네임", required=True)
    memo = _clean_text(data.get("memo"), 200, "메모")
    cancel_pin = _clean_pin(data.get("cancel_pin"), "취소용 PIN", 4, 4)
    entries = normalize_cart_items(data.get("items"))
    active_count = len(_active_reservations(state, int(shop["id"])))
    if active_count + len(entries) > MAX_RESERVATIONS_PER_SHOP:
        raise ForgeError("예약이 너무 많습니다. 주인에게 문의해 주세요.", 409)

    planned: List[dict] = []
    for entry in entries:
        item = state["items"].get(int(entry["item_id"]))
        if item is None or int(item.get("shop_id") or 0) != int(shop["id"]):
            raise ForgeError("이 상점에 없는 물품이 담겨 있습니다. 장바구니를 비우고 다시 담아 주세요.", 404)
        name = str(item.get("name") or "물품")
        if not item.get("active", True):
            raise ForgeError(f"'{name}' 은(는) 품절된 물품입니다. 장바구니에서 빼 주세요.", 409)
        stock = int(item.get("stock") or 0)
        if stock < int(entry["qty"]):
            raise ForgeError(f"'{name}' 남은 수량이 부족합니다. (남은 수량 {stock}개)", 409)
        planned.append({"item": item, "qty": int(entry["qty"])})

    created_at = _now_text()
    cancel_hash = hash_pin(cancel_pin)
    link = _reserver_link(data)
    next_id = int(state.get("next_res_id") or 1)
    events = []
    for offset, entry in enumerate(planned):
        events.append({
            "v": EVENT_VERSION,
            "action": "reserve",
            "id": next_id + offset,
            "shop_id": int(shop["id"]),
            "kind": "goods",
            "item_id": int(entry["item"]["id"]),
            "qty": int(entry["qty"]),
            "user_name": user_name,
            "memo": memo,
            "cancel_hash": cancel_hash,
            "created_at": created_at,
            **link,
        })
    return {
        "events": events,
        "shop_id": int(shop["id"]),
        "user_name": user_name,
        "memo": memo,
        "items": [
            {
                "item_id": int(entry["item"]["id"]),
                "name": str(entry["item"].get("name") or "물품"),
                "qty": int(entry["qty"]),
            }
            for entry in planned
        ],
    }


def build_owner_reservation_event(state: dict, shop: dict, data: dict, done: bool) -> dict:
    reservation = _reservation_of(state, shop, data.get("reservation_id"))
    if reservation.get("status") != "active":
        raise ForgeError("이미 처리된 예약입니다.", 409)
    return {
        "v": EVENT_VERSION,
        "action": "done" if done else "cancel",
        "id": int(reservation["id"]),
        "shop_id": int(shop["id"]),
        "closed_at": _now_text(),
        "closed_by": str(data.get("by") or "owner"),
    }


# ---------------------------------------------------------------------------
# 🏦 은행(대출) — 설정 · 신청 · 상환/취소 이벤트 빌더
# ---------------------------------------------------------------------------
def _loan_of(state: dict, shop: dict, loan_id) -> dict:
    loan = state.setdefault("loans", {}).get(_to_int(loan_id, "대출 번호"))
    if loan is None or int(loan.get("shop_id") or 0) != int(shop["id"]):
        raise ForgeError("이 은행의 대출이 아닙니다.", 404)
    return loan


def build_bank_settings(state: dict, shop: dict, data: dict) -> dict:
    """주인 모드에서 총 한도 · 무이자 기간 · 하루 이자율 · 안내 코멘트를 바꾼다."""
    if shop.get("type") != "bank":
        raise ForgeError("은행 상점에서만 대출 조건을 바꿀 수 있습니다.", 400)
    current = bank_settings(shop.get("bank"))
    limit = parse_bank_limit(
        data.get("bank_limit") if data.get("bank_limit") not in (None, "") else current["limit"]
    )
    grace = parse_grace_days(data.get("bank_grace_days"), default=current["grace_days"])
    rate = parse_daily_rate(data.get("bank_daily_rate"), default=current["daily_rate"])
    comment = _clean_notice(
        data.get("bank_comment") if data.get("bank_comment") is not None else current["comment"],
        MAX_BANK_COMMENT,
        "은행 안내",
    )
    borrowed = sum(int(loan.get("amount") or 0) for loan in active_loans(state, int(shop["id"])))
    if limit < borrowed:
        raise ForgeError(
            f"지금 대출 중인 금액({won_label(borrowed)})보다 한도를 낮출 수 없습니다.", 409
        )
    return {
        "v": EVENT_VERSION,
        "action": "bank_settings",
        "id": int(shop["id"]),
        "bank": {"limit": limit, "grace_days": grace, "daily_rate": rate, "comment": comment},
        "at": _now_text(),
    }


def build_loan_apply(state: dict, shop: dict, data: dict, *, today: Optional[str] = None) -> dict:
    """대출 신청 — 남은 한도를 넘으면 막고, 조건(무이자·이자율)은 신청 시점 값을 고정한다."""
    if shop.get("type") != "bank":
        raise ForgeError("은행 상점에서만 대출을 신청할 수 있습니다.", 400)
    if shop.get("closed"):
        raise ForgeError("지금은 은행이 닫혀 있어 대출을 신청할 수 없습니다.", 409)
    today = today or today_str()
    bank = bank_settings(shop.get("bank"))
    loans = active_loans(state, int(shop["id"]))
    if len(loans) >= MAX_LOANS_PER_SHOP:
        raise ForgeError("대출 건수가 너무 많습니다. 은행 주인에게 문의해 주세요.", 409)
    borrowed = sum(int(loan.get("amount") or 0) for loan in loans)
    remaining = max(0, int(bank["limit"]) - borrowed)
    if remaining <= 0:
        raise ForgeError("지금은 남은 대출 한도가 없습니다. 은행 주인에게 문의해 주세요.", 409)
    amount = parse_amount(data.get("amount"), "빌릴 금액")
    if amount < 1:
        raise ForgeError("빌릴 금액은 1원 이상으로 적어 주세요.")
    if amount > remaining:
        raise ForgeError(
            f"남은 대출 가능 금액({won_label(remaining)})보다 많이 빌릴 수 없습니다.", 409
        )
    user_name = _clean_text(data.get("user_name"), 20, "닉네임", required=True)
    memo = _clean_text(data.get("memo"), 200, "메모")
    cancel_pin = _clean_pin(data.get("cancel_pin"), "취소용 PIN", 4, 4)
    return {
        "v": EVENT_VERSION,
        "action": "loan_apply",
        "id": int(state["next_loan_id"]),
        "shop_id": int(shop["id"]),
        "user_name": user_name,
        "amount": amount,
        "memo": memo,
        "date": today,
        "grace_days": int(bank["grace_days"]),
        "daily_rate": float(bank["daily_rate"]),
        "cancel_hash": hash_pin(cancel_pin),
        "created_at": _now_text(),
    }


def build_loan_close(state: dict, shop: dict, data: dict, *, repay: bool,
                     actor: str = "owner", today: Optional[str] = None) -> dict:
    """주인이 대출을 상환 완료(repay)하거나 취소한다 — 그 시점의 이자·총액을 기록으로 남긴다."""
    loan = _loan_of(
        state, shop, data.get("loan_id") if data.get("loan_id") not in (None, "") else data.get("id")
    )
    if loan.get("status") != "active":
        raise ForgeError("이미 상환·취소된 대출입니다.", 409)
    today = today or today_str()
    calc = loan_calc(loan, today)
    event = {
        "v": EVENT_VERSION,
        "action": "loan_repay" if repay else "loan_cancel",
        "id": int(loan["id"]),
        "shop_id": int(shop["id"]),
        "amount": int(loan.get("amount") or 0),
        "days": int(calc["days"]),
        "over_days": int(calc["over_days"]),
        "interest": int(calc["interest"]),
        "total": int(calc["total"]),
        "closed_at": _now_text(),
        "closed_by": actor,
    }
    if repay:
        raw_paid = data.get("paid")
        paid = parse_amount(raw_paid, "상환 금액") if raw_paid not in (None, "") else int(calc["total"])
        if paid < 0:
            raise ForgeError("상환 금액은 0원 이상으로 적어 주세요.")
        event["paid"] = paid
    return event


def build_guest_loan_cancel(loan: dict, *, today: Optional[str] = None) -> dict:
    """신청자 본인 취소 — 무이자 기간 안에서만 가능하다(그 뒤로는 주인이 처리)."""
    if loan.get("status") != "active":
        raise ForgeError("이미 상환·취소된 대출입니다.", 409)
    today = today or today_str()
    calc = loan_calc(loan, today)
    if calc["days"] > int(loan.get("grace_days") if loan.get("grace_days") is not None else BANK_DEFAULTS["grace_days"]):
        raise ForgeError(
            "무이자 기간이 지난 대출은 신청자가 직접 취소할 수 없습니다. 은행 주인에게 문의해 주세요.",
            409,
        )
    return {
        "v": EVENT_VERSION,
        "action": "loan_cancel",
        "id": int(loan["id"]),
        "shop_id": int(loan.get("shop_id") or 0),
        "amount": int(loan.get("amount") or 0),
        "days": int(calc["days"]),
        "over_days": 0,
        "interest": 0,
        "total": 0,
        "paid": 0,
        "closed_at": _now_text(),
        "closed_by": "guest",
    }


# ---------------------------------------------------------------------------
# ⛏️ 광부(광물 의뢰) — 안내 · 광물 추가/수정 · 채광 의뢰 · 완료/취소 이벤트 빌더
# ---------------------------------------------------------------------------
def _ore_of(state: dict, shop: dict, ore_id) -> dict:
    ore = state.setdefault("ores", {}).get(_to_int(ore_id, f"{order_kind(shop)['thing']} 번호"))
    if ore is None or int(ore.get("shop_id") or 0) != int(shop["id"]):
        raise ForgeError(f"이 상점의 {order_kind(shop)['thing']}이 아닙니다.", 404)
    return ore


def _mine_order_of(state: dict, shop: dict, order_id) -> dict:
    order = state.setdefault("mine_orders", {}).get(_to_int(order_id, "의뢰 번호"))
    if order is None or int(order.get("shop_id") or 0) != int(shop["id"]):
        raise ForgeError(f"이 상점의 {order_kind(shop)['work']} 의뢰가 아닙니다.", 404)
    return order


def _require_miner(shop: dict, message: str = "의뢰 상점에서만 쓸 수 있는 기능입니다.") -> dict:
    """의뢰 상점(여명·채집물·수렵)인지 확인하고, 그 유형의 말을 돌려준다."""
    if not is_order_shop(shop):
        raise ForgeError(message, 400)
    return order_kind(shop)


def build_mine_settings(state: dict, shop: dict, data: dict) -> dict:
    """주인 모드에서 광부 안내 문구를 바꾼다."""
    kind = _require_miner(shop, "의뢰 상점에서만 안내를 바꿀 수 있습니다.")
    current = mine_settings(shop.get("mine"))
    comment = _clean_notice(
        data.get("mine_comment") if data.get("mine_comment") is not None else current["comment"],
        MAX_MINE_COMMENT,
        f"{kind['worker']} 안내",
    )
    return {
        "v": EVENT_VERSION,
        "action": "mine_shop_settings",
        "id": int(shop["id"]),
        "mine": {"comment": comment},
        "at": _now_text(),
    }


def build_mine_ore_add(state: dict, shop: dict, data: dict) -> dict:
    """받을 광물을 새로 추가한다 — 같은 이름은 한 번만."""
    kind = _require_miner(shop, "의뢰 상점에서만 품목을 추가할 수 있습니다.")
    name = _clean_ore_name(data.get("name"), f"{kind['thing']} 이름")
    price = _clean_text(data.get("price"), MAX_ORE_PRICE, "가격/조건")
    ores = _shop_ores(state, int(shop["id"]))
    if any(str(ore.get("name") or "").casefold() == name.casefold() for ore in ores):
        raise ForgeError(f"같은 이름의 {kind['thing']}이 이미 있습니다. 목록에서 수정해 주세요.", 409)
    if len(ores) >= MAX_ORES_PER_SHOP:
        raise ForgeError(f"{kind['thing']}은 상점당 {MAX_ORES_PER_SHOP}종까지 등록할 수 있습니다.", 409)
    return {
        "v": EVENT_VERSION,
        "action": "mine_ore_add",
        "id": int(state.get("next_ore_id") or 1),
        "shop_id": int(shop["id"]),
        "name": name,
        "price": price,
        "created_at": _now_text(),
    }


def build_mine_ore_update(state: dict, shop: dict, data: dict) -> dict:
    """광물 이름·가격/조건·받기/중단(active)을 바꾼다."""
    kind = _require_miner(shop, "의뢰 상점에서만 품목을 수정할 수 있습니다.")
    ore = _ore_of(
        state, shop, data.get("ore_id") if data.get("ore_id") not in (None, "") else data.get("id")
    )
    event = {
        "v": EVENT_VERSION,
        "action": "mine_ore_update",
        "id": int(ore["id"]),
        "shop_id": int(shop["id"]),
        "at": _now_text(),
    }
    if data.get("name") is not None:
        name = _clean_ore_name(data.get("name"), f"{kind['thing']} 이름")
        others = [other for other in _shop_ores(state, int(shop["id"])) if int(other["id"]) != int(ore["id"])]
        if any(str(other.get("name") or "").casefold() == name.casefold() for other in others):
            raise ForgeError(f"같은 이름의 {kind['thing']}이 이미 있습니다.", 409)
        event["name"] = name
    if data.get("price") is not None:
        event["price"] = _clean_text(data.get("price"), MAX_ORE_PRICE, "가격/조건")
    if data.get("active") is not None:
        event["active"] = bool(data.get("active"))
    if len(event) <= 5:
        raise ForgeError("바꿀 내용이 없습니다.")
    return event


def build_mine_order_create(state: dict, shop: dict, data: dict, *, today: Optional[str] = None) -> dict:
    """'이 광물에 여명 몇 개를 맡길까요' 채광 의뢰 · '경매장 시가로 몇 개 살까요' 바로 구매 — 받기 중단된 광물은 막는다."""
    kind = _require_miner(shop, "의뢰 상점에서만 의뢰할 수 있습니다.")
    if shop.get("closed"):
        raise ForgeError(f"지금은 {kind['shop']} 상점이 휴점 중이라 {kind['work']} 의뢰와 바로 구매를 받지 않습니다.", 409)
    mode = _clean_mine_mode(data.get("mode") if data.get("mode") not in (None, "")
                            else data.get("order_kind"))
    user_name = _clean_text(data.get("user_name"), 20, "닉네임", required=True)
    # 같은 광부 상점에서 같은 닉네임의 진행 중 의뢰도 여러 건 둘 수 있다(2026-12-17 슬기님 요청).
    # 상점당 의뢰 상한(MAX_MINE_ORDERS_PER_SHOP)·휴점·받기 중단 광물 검사는 그대로 둔다.
    if len(active_mine_orders(state, int(shop["id"]))) >= MAX_MINE_ORDERS_PER_SHOP:
        raise ForgeError(f"의뢰가 너무 많습니다. {kind['worker']}에게 문의해 주세요.", 409)
    if data.get("ore_id") not in (None, ""):
        ore = _ore_of(state, shop, data.get("ore_id"))
    else:
        name = _clean_ore_name(data.get("ore_name"), f"{kind['thing']} 이름")
        ore = None
        for candidate in _shop_ores(state, int(shop["id"])):
            if str(candidate.get("name") or "").casefold() == name.casefold():
                ore = candidate
                break
        if ore is None and kind["free"]:
            # 채집물·수렵 의뢰는 목록에 없는 것도 의뢰자가 직접 적어 부탁할 수 있다.
            ore = {"id": 0, "name": name, "active": True}
        if ore is None:
            raise ForgeError(f"그 {kind['thing']}은 이 상점에서 받지 않습니다. 목록에서 다시 골라 주세요.", 404)
    if not ore.get("active", True):
        raise ForgeError(f"지금은 그 {kind['thing']}을 받지 않습니다. 다른 {kind['thing']}을 골라 주세요.", 409)
    raw_qty = data.get("qty") if data.get("qty") not in (None, "") else 1
    if mode == MINE_MODE_BUY:
        try:
            qty = _to_int(raw_qty, "구매 수량")
        except ForgeError:
            raise ForgeError(f"구매 수량은 1~{MAX_MINE_QTY:,}개로 적어 주세요.")
        if qty < 1 or qty > MAX_MINE_QTY:
            raise ForgeError(f"구매 수량은 1~{MAX_MINE_QTY:,}개로 적어 주세요.")
    else:
        qty = _to_int(raw_qty, "여명 개수")
        if qty < 1 or qty > MAX_MINE_QTY:
            raise ForgeError(f"여명 수량은 1~{MAX_MINE_QTY:,}개로 적어 주세요.")
    memo = _clean_text(data.get("memo"), 200, "메모")
    cancel_pin = _clean_pin(data.get("cancel_pin"), "취소용 PIN", 4, 4)
    return {
        "v": EVENT_VERSION,
        "action": "mine_order_create",
        "id": int(state.get("next_order_id") or 1),
        "shop_id": int(shop["id"]),
        "ore_id": int(ore["id"]),
        "ore_name": str(ore.get("name") or ""),
        "qty": qty,
        "mode": mode,
        "user_name": user_name,
        "memo": memo,
        "date": (today or today_str()),
        "cancel_hash": hash_pin(cancel_pin),
        "created_at": _now_text(),
    }


def build_owner_mine_event(state: dict, shop: dict, data: dict, done: bool, actor: str = "owner") -> dict:
    """주인의 ⛏️ 채광 완료 / 의뢰 취소."""
    kind = _require_miner(shop, "의뢰 상점에서만 의뢰를 처리할 수 있습니다.")
    event = {
        "action": "mine_order_done" if done else "mine_order_cancel",
        "closed_at": _now_text(),
        "closed_by": actor,
    }
    order = _mine_order_of(state, shop, data.get("order_id") if data.get("order_id") not in (None, "") else data.get("id"))
    if order.get("status") != "active":
        raise ForgeError(f"이미 처리된 {kind['work']} 의뢰입니다.", 409)
    return {
        "v": EVENT_VERSION,
        **event,
        "id": int(order["id"]),
        "shop_id": int(shop["id"]),
        "ore_name": str(order.get("ore_name") or ""),
        "qty": int(order.get("qty") or 0),
        "user_name": str(order.get("user_name") or ""),
    }


def build_guest_mine_cancel(order: dict) -> dict:
    """의뢰자 본인 취소 — 대기 중인 의뢰만, 정한 4자리 PIN 으로."""
    if order.get("status") != "active":
        raise ForgeError("이미 처리된 의뢰입니다.", 409)
    return {
        "v": EVENT_VERSION,
        "action": "mine_order_cancel",
        "id": int(order["id"]),
        "shop_id": int(order.get("shop_id") or 0),
        "ore_name": str(order.get("ore_name") or ""),
        "qty": int(order.get("qty") or 0),
        "closed_at": _now_text(),
        "closed_by": "guest",
    }


# ---------------------------------------------------------------------------
# 💬 공개 건의함 — 누구나 '익명'으로 남기고, 관리진이 상태·답변을 달면 모두가 같이 본다.
# ---------------------------------------------------------------------------
def suggestion_status(value, default: str = "open") -> str:
    """저장된 상태값을 안전하게 읽는다 — 로그에 낯선 값이 있어도 기본값으로 돌린다."""
    text = str(value or "").strip()
    return text if text in SUGGESTION_STATUSES else default


def _clean_suggestion_status(value, default: str = "open") -> str:
    text = str(value or "").strip() or default
    if text not in SUGGESTION_STATUSES:
        raise ForgeError(
            "건의 상태는 " + " · ".join(SUGGESTION_STATUSES.values()) + " 중에서 골라 주세요."
        )
    return text


def suggestion_payload(item: dict) -> dict:
    """건의 카드 하나 — 삭제용 PIN 해시는 절대 싣지 않고, 지울 수 있는지만 알린다."""
    status = suggestion_status(item.get("status"))
    return {
        "id": int(item.get("id") or 0),
        "author": ANONYMOUS_AUTHOR,
        "content": str(item.get("content") or ""),
        "status": status,
        "status_label": SUGGESTION_STATUSES[status],
        "reply": str(item.get("reply") or ""),
        "reply_at": str(item.get("reply_at") or ""),
        "created_at": str(item.get("created_at") or ""),
        "updated_at": str(item.get("updated_at") or ""),
        "deletable": bool(str(item.get("pin_hash") or "")),
    }


def suggestion_list_payload(state: dict) -> dict:
    """최신순(번호 큰 것부터) 건의 목록 + 상태별 개수."""
    rows = [
        suggestion_payload(item)
        for item in (state.get("suggestions") or {}).values()
        if isinstance(item, dict)
    ]
    rows.sort(key=lambda row: -row["id"])
    counts = {key: 0 for key in SUGGESTION_STATUSES}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    summary = {"total": len(rows)}
    summary.update(counts)
    return {"suggestions": rows, "count": len(rows), "summary": summary}


def build_suggestion_create(state: dict, data: dict) -> dict:
    """건의 남기기 — 닉네임은 받지 않고 늘 '익명'.

    삭제용 4자리 PIN 은 선택: 적어 두면 본인이 지울 수 있고, 비우면 관리진만 지울 수 있다.
    """
    if len(state.get("suggestions") or {}) >= MAX_SUGGESTIONS:
        raise ForgeError("건의함이 가득 찼습니다. 관리진이 오래된 건의를 정리한 뒤 다시 남겨 주세요.", 409)
    content = _clean_notice(data.get("content"), MAX_SUGGESTION_CONTENT, "건의 내용", required=True)
    raw_pin = data.get("cancel_pin")
    if raw_pin in (None, ""):
        raw_pin = data.get("pin")
    pin = str(raw_pin if raw_pin is not None else "").strip()
    pin_hash = hash_pin(_clean_pin(pin, "삭제용 PIN", 4, 4)) if pin else ""
    suggestion_id = int(state.get("next_suggestion_id") or 1)
    return {
        "v": EVENT_VERSION,
        "action": "suggestion_create",
        "id": suggestion_id,
        "author": ANONYMOUS_AUTHOR,
        "content": content,
        "pin_hash": pin_hash,
        "created_at": _now_text(),
    }


def build_suggestion_update(state: dict, data: dict, actor: str = "관리진") -> dict:
    """관리진 응대 — 상태 변경(접수됨/확인 중/반영 완료/보류)과 답변 저장."""
    suggestion_id = _to_int(data.get("id"), "건의 번호")
    item = (state.get("suggestions") or {}).get(suggestion_id)
    if item is None:
        raise ForgeError("건의를 찾을 수 없습니다.", 404)
    wants_status = data.get("status") not in (None, "")
    wants_reply = "reply" in data
    if not wants_status and not wants_reply:
        raise ForgeError("바꿀 상태나 관리진 답변을 함께 보내 주세요.")
    event = {
        "v": EVENT_VERSION,
        "action": "suggestion_update",
        "id": int(item["id"]),
        "updated_at": _now_text(),
        "updated_by": actor,
    }
    if wants_status:
        event["status"] = _clean_suggestion_status(data.get("status"))
    if wants_reply:
        # 빈 답변을 보내면 답변을 지운다(줄바꿈은 그대로 남긴다).
        event["reply"] = _clean_notice(data.get("reply"), MAX_SUGGESTION_REPLY, "관리진 답변")
    return event


def build_suggestion_delete(state: dict, suggestion_id, actor: str = "guest") -> dict:
    sid = _to_int(suggestion_id, "건의 번호")
    if (state.get("suggestions") or {}).get(sid) is None:
        raise ForgeError("건의를 찾을 수 없습니다.", 404)
    return {
        "v": EVENT_VERSION,
        "action": "suggestion_delete",
        "id": sid,
        "deleted_by": actor,
        "deleted_at": _now_text(),
    }


def build_settings(state: dict, data: dict, actor: str, *, admin_pin_hash: Optional[str] = None) -> dict:
    # 사이트 공지는 여러 줄로 적을 수 있다 — _clean_text 로 뭉개지 말고 줄바꿈을 남긴다.
    notice = _clean_notice(data.get("notice", state["settings"].get("notice")), 500, "공지 문구")
    event = {
        "v": EVENT_VERSION,
        "action": "settings",
        "notice": notice,
        "updated_at": _now_text(),
        "updated_by": actor,
    }
    if admin_pin_hash:
        event["admin_pin_hash"] = admin_pin_hash
    return event


# ---------------------------------------------------------------------------
# 웹 앱
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# 📅 길드 일정 캘린더
#   · 관리진이 내전·파티·길드 행사를 등록(매주 반복 가능)하고, 길드원은 닉네임 + 4자리 PIN 으로 참가/대기/취소
#   · 달력에는 대장장이 상점의 열린 시간(상점마다 다른 색)·휴가자·디스코드 내전/파티 모집을 함께 모아 보여 준다
# ---------------------------------------------------------------------------
CAL_KINDS = {"scrim": "내전", "party": "파티 모집", "event": "길드 행사"}
MAX_CAL_EVENTS = 600
MAX_CAL_TITLE = 40
MAX_CAL_PLACE = 40
MAX_CAL_DESC = 500
MAX_CAL_CAPACITY = 200
MAX_CAL_REPEAT_WEEKS = 12
MAX_CAL_PEOPLE = 300
MAX_CAL_PARTY_SIZE = 50
MAX_CAL_PARTIES = 30
CAL_FORGE_COLORS = 10  # 대장장이 색 가짓수 — guild.js 의 FORGE_COLORS 길이와 같다
_CAL_HHMM = re.compile(r"^(\d{1,2}):(\d{2})$")


def _cal_time(value, field: str, *, allow_24: bool = False, required: bool = True) -> str:
    text = str(value or "").strip()
    if not text and not required:
        return ""
    match = _CAL_HHMM.match(text)
    if not match:
        raise ForgeError(f"{field}은(는) HH:MM 형식으로 적어 주세요.")
    hour, minute = int(match.group(1)), int(match.group(2))
    if minute > 59 or hour > 24 or (hour == 24 and (minute or not allow_24)):
        raise ForgeError(f"{field}이(가) 올바르지 않습니다.")
    return f"{hour:02d}:{minute:02d}"


def _cal_kind(value) -> str:
    kind = str(value or "event").strip()
    if kind not in CAL_KINDS:
        raise ForgeError("일정 종류는 내전·파티 모집·길드 행사 가운데 골라 주세요.")
    return kind


def _cal_person_key(name) -> str:
    return str(name or "").strip().casefold()


def _cal_party_size(data: dict) -> int:
    """파티당 인원 — 정하면 신청 순서대로 1파티·2파티…로 나눠 받는다(0 이면 한 명단)."""
    raw = data.get("party_size")
    if raw in (None, "", 0, "0"):
        return 0
    size = _to_int(raw, "파티당 인원")
    if size < 2 or size > MAX_CAL_PARTY_SIZE:
        raise ForgeError(f"파티당 인원은 2~{MAX_CAL_PARTY_SIZE}명으로 적거나 비워 주세요.")
    return size


def _cal_party_counts(people: list) -> Dict[int, int]:
    counts: Dict[int, int] = {}
    for person in people:
        number = int(person.get("party") or 0)
        if number:
            counts[number] = counts.get(number, 0) + 1
    return counts


def cal_parties_payload(people: list, size: int = 0) -> List[dict]:
    """파티별 명단 — 파티장(연 사람)이 맨 앞. 파티장이 빠지면 다음 사람이 파티장."""
    groups: Dict[int, List[dict]] = {}
    for person in people:
        number = int(person.get("party") or 0)
        if number:
            groups.setdefault(number, []).append(person)
    rows = []
    for number in sorted(groups):
        members = groups[number]
        leader = next((p for p in members if p.get("leader")), members[0])
        names = [str(leader.get("name") or "")] + [str(p.get("name") or "") for p in members if p is not leader]
        rows.append({
            "no": number,
            "leader": names[0],
            "members": names,
            "count": len(names),
            "full": bool(size and len(names) >= size),
        })
    return rows


def build_cal_create(state: dict, data: dict, *, today: Optional[str] = None, actor: str = "관리진") -> dict:
    """일정 등록 — repeat_weeks 가 2 이상이면 같은 요일·시간으로 매주 하나씩(같은 series 로 묶어) 만든다."""
    today = today or today_str()
    kind = _cal_kind(data.get("kind"))
    title = _clean_text(data.get("title"), MAX_CAL_TITLE, "제목", required=True)
    date = parse_date(data.get("date"))
    if date < today:
        raise ForgeError("지난 날짜에는 일정을 만들 수 없습니다.", 409)
    start = _cal_time(data.get("start"), "시작 시간")
    end = _cal_time(data.get("end"), "끝 시간", allow_24=True, required=False)
    if end and hhmm_to_min(end) <= hhmm_to_min(start):
        raise ForgeError("끝 시간은 시작 시간보다 늦어야 합니다.")
    place = _clean_text(data.get("place"), MAX_CAL_PLACE, "장소")
    desc = _clean_notice(data.get("desc"), MAX_CAL_DESC, "설명")
    raw_capacity = data.get("capacity")
    capacity = 0 if raw_capacity in (None, "", 0, "0") else _to_int(raw_capacity, "인원 제한")
    if capacity < 0 or capacity > MAX_CAL_CAPACITY:
        raise ForgeError(f"인원 제한은 1~{MAX_CAL_CAPACITY}명으로 적거나 비워 주세요.")
    weeks = _to_int(data.get("repeat_weeks") or 1, "반복 주 수")
    if weeks < 1 or weeks > MAX_CAL_REPEAT_WEEKS:
        raise ForgeError(f"반복은 1~{MAX_CAL_REPEAT_WEEKS}주로 정해 주세요.")
    if len(state.get("cal_events") or {}) + weeks > MAX_CAL_EVENTS:
        raise ForgeError("일정이 너무 많습니다. 지난 일정을 정리한 뒤 다시 만들어 주세요.", 409)
    first = datetime.strptime(date, "%Y-%m-%d").date()
    next_id = int(state.get("next_cal_id") or 1)
    entries = [
        {"id": next_id + i, "date": (first + timedelta(weeks=i)).strftime("%Y-%m-%d")}
        for i in range(weeks)
    ]
    return {
        "v": EVENT_VERSION,
        "action": "cal_create",
        "series": next_id,
        "entries": entries,
        "kind": kind,
        "title": title,
        "start": start,
        "end": end,
        "place": place,
        "desc": desc,
        "capacity": capacity,
        "party_size": _cal_party_size(data),
        "created_by": actor,
        "created_at": _now_text(),
    }


def _cal_event_of(state: dict, event_id) -> dict:
    item = (state.get("cal_events") or {}).get(_to_int(event_id, "일정 번호"))
    if item is None:
        raise ForgeError("일정을 찾을 수 없습니다.", 404)
    return item


def build_cal_delete(state: dict, data: dict, actor: str = "관리진") -> dict:
    """일정 삭제 — series=True 면 같은 반복 묶음에서 이 일정과 그 뒤 일정을 함께 지운다."""
    item = _cal_event_of(state, data.get("id"))
    ids = [int(item["id"])]
    if data.get("series") and int(item.get("series") or 0):
        ids = sorted(
            int(other["id"]) for other in state["cal_events"].values()
            if int(other.get("series") or 0) == int(item["series"])
            and str(other.get("date") or "") >= str(item.get("date") or "")
        )
    return {
        "v": EVENT_VERSION,
        "action": "cal_delete",
        "ids": ids,
        "deleted_by": actor,
        "deleted_at": _now_text(),
    }


def build_cal_join(state: dict, data: dict, *, today: Optional[str] = None) -> dict:
    """참가 신청 — 정원이 차 있으면 대기로 들어간다. 같은 닉네임은 한 번만."""
    today = today or today_str()
    people, date, capacity, target_id = _cal_target(state, data.get("id"))
    if date < today:
        raise ForgeError("지난 일정에는 참가할 수 없습니다.", 409)
    name = _clean_text(data.get("user_name"), 20, "닉네임", required=True)
    pin = _clean_pin(data.get("pin"), "취소용 PIN", 4, 4)
    if any(_cal_person_key(person.get("name")) == _cal_person_key(name) for person in people):
        raise ForgeError("이미 이 일정에 참가(또는 대기) 중입니다.", 409)
    if len(people) >= MAX_CAL_PEOPLE:
        raise ForgeError("참가 신청이 너무 많습니다.", 409)
    party_size = _cal_target_party_size(state, target_id)
    if party_size:
        # 파티장이 파티를 여는 일정 — party 가 'new'(또는 비어 있으면) 새 파티를 열고 연 사람이 파티장,
        # 번호면 그 파티에 들어간다(파티당 인원이 차면 거절).
        counts = _cal_party_counts(people)
        raw_party = str(data.get("party") or "new").strip()
        if raw_party == "new":
            if len(counts) >= MAX_CAL_PARTIES:
                raise ForgeError("이 시간에는 파티를 더 열 수 없습니다.", 409)
            number = max(counts or {0: 0}) + 1
            leader = True
        else:
            number = _to_int(raw_party, "파티 번호")
            if number not in counts:
                raise ForgeError("그 파티를 찾을 수 없습니다. 새로고침 후 다시 골라 주세요.", 404)
            if counts[number] >= party_size:
                raise ForgeError(f"{number}파티는 이미 {party_size}명이 다 찼습니다. 다른 파티를 고르거나 새 파티를 열어 주세요.", 409)
            leader = False
        return {
            "v": EVENT_VERSION,
            "action": "cal_join",
            "id": target_id,
            "name": name,
            "pin_hash": hash_pin(pin),
            "wait": False,
            "party": number,
            "leader": leader,
            "at": _now_text(),
        }
    joined = sum(1 for person in people if not person.get("wait"))
    wants_wait = bool(data.get("wait"))
    wait = wants_wait or bool(capacity and joined >= capacity)
    return {
        "v": EVENT_VERSION,
        "action": "cal_join",
        "id": target_id,
        "name": name,
        "pin_hash": hash_pin(pin),
        "wait": wait,
        "at": _now_text(),
    }


def build_cal_leave(state: dict, data: dict) -> dict:
    people, _date, _capacity, target_id = _cal_target(state, data.get("id"))
    name = _clean_text(data.get("user_name"), 20, "닉네임", required=True)
    pin = _clean_pin(data.get("pin"), "취소용 PIN", 4, 4)
    person = next(
        (p for p in people if _cal_person_key(p.get("name")) == _cal_person_key(name)),
        None,
    )
    if person is None:
        raise ForgeError("이 일정에서 그 닉네임을 찾을 수 없습니다.", 404)
    if not verify_pin(pin, person.get("pin_hash", "")):
        raise ForgeError("취소용 PIN이 올바르지 않습니다.", 403)
    return {"v": EVENT_VERSION, "action": "cal_leave", "id": target_id, "name": str(person.get("name") or "")}


# ---- 🔁 요일 반복 규칙 (예: 매주 화·목·토 21:00 / 월·수·금 15:00·19:00, 기간 '계속') ----
MAX_CAL_RULES = 60
MAX_CAL_RULE_STARTS = 4
MAX_CAL_RULE_WEEKS = 52
_CAL_OCC = re.compile(r"^r(\d+)-(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})$")


def cal_occ_id(rule_id: int, date: str, start: str) -> str:
    """반복 일정 한 번(날짜·시각)의 번호 — 'r3-2026-12-17-2100'."""
    return f"r{int(rule_id)}-{date}-{str(start).replace(':', '')}"


def parse_cal_occ_id(value) -> Optional[tuple]:
    match = _CAL_OCC.match(str(value or "").strip())
    if not match:
        return None
    return int(match.group(1)), match.group(2), f"{match.group(3)}:{match.group(4)}"


def _cal_weekdays(raw) -> List[int]:
    if not isinstance(raw, (list, tuple)):
        raise ForgeError("반복할 요일을 골라 주세요.")
    days = set()
    for value in raw:
        day = _to_int(value, "요일")
        if not 0 <= day <= 6:
            raise ForgeError("요일이 올바르지 않습니다.")
        days.add(day)
    if not days:
        raise ForgeError("반복할 요일을 하나 이상 골라 주세요.")
    return sorted(days)


def _cal_starts(data: dict) -> List[str]:
    raw = data.get("starts")
    if raw in (None, "", []):
        raw = [data.get("start")]
    if not isinstance(raw, (list, tuple)):
        raw = [raw]
    starts = sorted({_cal_time(value, "시작 시간") for value in raw if str(value or "").strip()})
    if not starts:
        raise ForgeError("시작 시간을 적어 주세요.")
    if len(starts) > MAX_CAL_RULE_STARTS:
        raise ForgeError(f"하루 시작 시간은 {MAX_CAL_RULE_STARTS}개까지 정할 수 있습니다.")
    return starts


def build_cal_rule_create(state: dict, data: dict, *, today: Optional[str] = None, actor: str = "관리진") -> dict:
    """요일 반복 일정 — 날짜마다 일정을 만들어 두지 않고 규칙 하나로 저장해 달력에서 펼친다."""
    today = today or today_str()
    kind = _cal_kind(data.get("kind"))
    title = _clean_text(data.get("title"), MAX_CAL_TITLE, "제목", required=True)
    weekdays = _cal_weekdays(data.get("weekdays"))
    starts = _cal_starts(data)
    from_date = parse_date(data.get("date") or today)
    if from_date < today:
        from_date = today
    duration = 0
    end = _cal_time(data.get("end"), "끝 시간", allow_24=True, required=False)
    if end:
        duration = hhmm_to_min(end) - hhmm_to_min(starts[0])
        if duration <= 0:
            raise ForgeError("끝 시간은 (첫) 시작 시간보다 늦어야 합니다.")
        if len(starts) > 1 and any(hhmm_to_min(s) + duration > 24 * 60 for s in starts):
            raise ForgeError("마지막 시작 시간에 진행 시간을 더하면 자정을 넘습니다. 끝 시간을 비우거나 줄여 주세요.")
    weeks = _to_int(data.get("weeks") or 0, "반복 기간")
    if weeks < 0 or weeks > MAX_CAL_RULE_WEEKS:
        raise ForgeError(f"반복 기간은 '계속' 또는 1~{MAX_CAL_RULE_WEEKS}주로 정해 주세요.")
    until = ""
    if weeks:
        until = (datetime.strptime(from_date, "%Y-%m-%d") + timedelta(weeks=weeks, days=-1)).strftime("%Y-%m-%d")
    raw_capacity = data.get("capacity")
    capacity = 0 if raw_capacity in (None, "", 0, "0") else _to_int(raw_capacity, "인원 제한")
    if capacity < 0 or capacity > MAX_CAL_CAPACITY:
        raise ForgeError(f"인원 제한은 1~{MAX_CAL_CAPACITY}명으로 적거나 비워 주세요.")
    if len(state.get("cal_rules") or {}) >= MAX_CAL_RULES:
        raise ForgeError("반복 일정이 너무 많습니다. 안 쓰는 반복 일정을 지운 뒤 다시 만들어 주세요.", 409)
    return {
        "v": EVENT_VERSION,
        "action": "cal_rule_create",
        "id": int(state.get("next_cal_rule_id") or 1),
        "kind": kind,
        "title": title,
        "weekdays": weekdays,
        "starts": starts,
        "duration": duration,
        "from": from_date,
        "until": until,
        "place": _clean_text(data.get("place"), MAX_CAL_PLACE, "장소"),
        "desc": _clean_notice(data.get("desc"), MAX_CAL_DESC, "설명"),
        "capacity": capacity,
        "party_size": _cal_party_size(data),
        "created_by": actor,
        "created_at": _now_text(),
    }


def _cal_rule_of(state: dict, rule_id) -> dict:
    rule = (state.get("cal_rules") or {}).get(_to_int(rule_id, "반복 일정 번호"))
    if rule is None:
        raise ForgeError("반복 일정을 찾을 수 없습니다.", 404)
    return rule


def cal_rule_occurs(rule: dict, date: str, start: str) -> bool:
    if start not in (rule.get("starts") or []):
        return False
    if date < str(rule.get("from") or "") or (rule.get("until") and date > str(rule["until"])):
        return False
    try:
        weekday = datetime.strptime(date, "%Y-%m-%d").weekday()
    except ValueError:
        return False
    if weekday not in (rule.get("weekdays") or []):
        return False
    return cal_occ_id(rule["id"], date, start) not in (rule.get("skips") or [])


def build_cal_rule_delete(state: dict, data: dict, actor: str = "관리진") -> dict:
    """반복 일정 삭제 — scope 'one' 은 그 날(그 시각)만 빼고, 'all' 은 반복 자체를 지운다."""
    occ = parse_cal_occ_id(data.get("id"))
    if occ is None:
        raise ForgeError("반복 일정 번호가 올바르지 않습니다.")
    rule = _cal_rule_of(state, occ[0])
    if str(data.get("scope") or "one") == "all":
        return {"v": EVENT_VERSION, "action": "cal_rule_delete", "id": int(rule["id"]),
                "deleted_by": actor, "deleted_at": _now_text()}
    if not cal_rule_occurs(rule, occ[1], occ[2]):
        raise ForgeError("그 날에는 이 반복 일정이 없습니다.", 404)
    return {"v": EVENT_VERSION, "action": "cal_rule_skip", "id": int(rule["id"]),
            "occ": cal_occ_id(rule["id"], occ[1], occ[2]), "deleted_by": actor, "deleted_at": _now_text()}


def _cal_target(state: dict, raw_id) -> tuple:
    """참가 대상 — (사람 목록이 들어 있는 곳, 날짜, 정원, 이벤트에 쓸 id). 단발 일정·반복 일정 모두."""
    occ = parse_cal_occ_id(raw_id)
    if occ is None:
        item = _cal_event_of(state, raw_id)
        return item.get("people") or [], str(item.get("date") or ""), int(item.get("capacity") or 0), int(item["id"])
    rule = _cal_rule_of(state, occ[0])
    if not cal_rule_occurs(rule, occ[1], occ[2]):
        raise ForgeError("그 날에는 이 반복 일정이 없습니다.", 404)
    key = cal_occ_id(rule["id"], occ[1], occ[2])
    return (rule.get("people") or {}).get(key) or [], occ[1], int(rule.get("capacity") or 0), key


def _cal_people_ref(state: dict, target_id, create: bool = False) -> Optional[list]:
    """apply 단계에서 사람 목록(수정 가능한 list)을 찾는다."""
    occ = parse_cal_occ_id(target_id)
    if occ is None:
        item = (state.get("cal_events") or {}).get(int(target_id or 0))
        return None if item is None else item.setdefault("people", [])
    rule = (state.get("cal_rules") or {}).get(occ[0])
    if rule is None:
        return None
    people = rule.setdefault("people", {})
    if create:
        return people.setdefault(str(target_id), [])
    return people.get(str(target_id))


def _cal_rule_capacity(state: dict, target_id) -> int:
    occ = parse_cal_occ_id(target_id)
    if occ is None:
        item = (state.get("cal_events") or {}).get(int(target_id or 0)) or {}
    else:
        item = (state.get("cal_rules") or {}).get(occ[0]) or {}
    return int(item.get("capacity") or 0)


def _cal_target_party_size(state: dict, target_id) -> int:
    occ = parse_cal_occ_id(target_id)
    if occ is None:
        item = (state.get("cal_events") or {}).get(int(target_id or 0)) or {}
    else:
        item = (state.get("cal_rules") or {}).get(occ[0]) or {}
    return int(item.get("party_size") or 0)


def cal_rule_occurrences(rule: dict, start: str, end: str) -> List[dict]:
    """규칙을 기간 안의 날짜·시각 일정으로 펼친다(화면용, PIN 해시 제외)."""
    rows = []
    lo = max(start, str(rule.get("from") or start))
    hi = min(end, str(rule.get("until") or end)) if rule.get("until") else end
    if lo > hi:
        return rows
    day = datetime.strptime(lo, "%Y-%m-%d").date()
    last = datetime.strptime(hi, "%Y-%m-%d").date()
    duration = int(rule.get("duration") or 0)
    party_size = int(rule.get("party_size") or 0)
    capacity = 0 if party_size else int(rule.get("capacity") or 0)
    weekday_names = "·".join(_WEEKDAY_KO[d] for d in rule.get("weekdays") or [])
    while day <= last:
        date = day.strftime("%Y-%m-%d")
        if day.weekday() in (rule.get("weekdays") or []):
            for clock in rule.get("starts") or []:
                key = cal_occ_id(rule["id"], date, clock)
                if key in (rule.get("skips") or []):
                    continue
                people = (rule.get("people") or {}).get(key) or []
                joined = [str(p.get("name") or "") for p in people if not p.get("wait")]
                rows.append({
                    "party_size": party_size,
                    "parties": cal_parties_payload(people, party_size) if party_size else [],
                    "id": key,
                    "series": 0,
                    "rule_id": int(rule["id"]),
                    "repeat_label": f"매주 {weekday_names} {' · '.join(rule.get('starts') or [])}",
                    "source": "site",
                    "kind": str(rule.get("kind") or "event"),
                    "kind_label": CAL_KINDS.get(str(rule.get("kind") or "event"), "길드 행사"),
                    "title": str(rule.get("title") or ""),
                    "date": date,
                    "start": clock,
                    "end": fmt_minutes(hhmm_to_min(clock) + duration) if duration else "",
                    "place": str(rule.get("place") or ""),
                    "desc": str(rule.get("desc") or ""),
                    "capacity": capacity,
                    "joined": joined,
                    "waiting": [str(p.get("name") or "") for p in people if p.get("wait")],
                    "full": bool(capacity and len(joined) >= capacity),
                })
        day += timedelta(days=1)
    return rows


def cal_rule_list_payload(state: dict) -> List[dict]:
    rows = []
    for rule in (state.get("cal_rules") or {}).values():
        rows.append({
            "id": int(rule["id"]),
            "kind": str(rule.get("kind") or "event"),
            "title": str(rule.get("title") or ""),
            "weekdays": list(rule.get("weekdays") or []),
            "starts": list(rule.get("starts") or []),
            "from": str(rule.get("from") or ""),
            "until": str(rule.get("until") or ""),
        })
    rows.sort(key=lambda r: r["id"])
    return rows


def apply_cal_event(state: dict, event: dict) -> bool:
    """캘린더 이벤트면 상태에 반영하고 True 를 돌려준다."""
    action = event.get("action")
    events = state.setdefault("cal_events", {})
    if action == "cal_create":
        for entry in event.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            event_id = int(entry.get("id") or 0)
            if not event_id:
                continue
            events[event_id] = {
                "id": event_id,
                "series": int(event.get("series") or 0) if len(event.get("entries") or []) > 1 else 0,
                "date": str(entry.get("date") or ""),
                "kind": str(event.get("kind") or "event"),
                "title": str(event.get("title") or ""),
                "start": str(event.get("start") or ""),
                "end": str(event.get("end") or ""),
                "place": str(event.get("place") or ""),
                "desc": str(event.get("desc") or ""),
                "capacity": int(event.get("capacity") or 0),
                "party_size": int(event.get("party_size") or 0),
                "people": [],
                "created_at": str(event.get("created_at") or ""),
            }
            state["next_cal_id"] = max(int(state.get("next_cal_id") or 1), event_id + 1)
        return True
    if action == "cal_delete":
        for event_id in event.get("ids") or []:
            events.pop(int(event_id or 0), None)
        return True
    if action == "cal_rule_create":
        rule_id = int(event.get("id") or 0)
        if rule_id:
            state.setdefault("cal_rules", {})[rule_id] = {
                "id": rule_id,
                "kind": str(event.get("kind") or "event"),
                "title": str(event.get("title") or ""),
                "weekdays": [int(d) for d in event.get("weekdays") or []],
                "starts": [str(s) for s in event.get("starts") or []],
                "duration": int(event.get("duration") or 0),
                "from": str(event.get("from") or ""),
                "until": str(event.get("until") or ""),
                "place": str(event.get("place") or ""),
                "desc": str(event.get("desc") or ""),
                "capacity": int(event.get("capacity") or 0),
                "party_size": int(event.get("party_size") or 0),
                "skips": [],
                "people": {},
                "created_at": str(event.get("created_at") or ""),
            }
            state["next_cal_rule_id"] = max(int(state.get("next_cal_rule_id") or 1), rule_id + 1)
        return True
    if action == "cal_rule_delete":
        state.setdefault("cal_rules", {}).pop(int(event.get("id") or 0), None)
        return True
    if action == "cal_rule_skip":
        rule = state.setdefault("cal_rules", {}).get(int(event.get("id") or 0))
        if rule is not None:
            occ = str(event.get("occ") or "")
            if occ and occ not in rule.setdefault("skips", []):
                rule["skips"].append(occ)
            rule.setdefault("people", {}).pop(occ, None)
        return True
    if action == "cal_join":
        people = _cal_people_ref(state, event.get("id"), create=True)
        if people is not None:
            key = _cal_person_key(event.get("name"))
            if not any(_cal_person_key(p.get("name")) == key for p in people):
                people.append({
                    "name": str(event.get("name") or ""),
                    "pin_hash": str(event.get("pin_hash") or ""),
                    "wait": bool(event.get("wait")),
                    "party": int(event.get("party") or 0),
                    "leader": bool(event.get("leader")),
                    "at": str(event.get("at") or ""),
                })
        return True
    if action == "cal_leave":
        current = _cal_people_ref(state, event.get("id"))
        if current is not None:
            key = _cal_person_key(event.get("name"))
            leaving = next((p for p in current if _cal_person_key(p.get("name")) == key), None)
            people = [p for p in current if _cal_person_key(p.get("name")) != key]
            if leaving is not None and leaving.get("leader"):
                # 파티장이 빠지면 같은 파티의 다음 사람이 파티장을 넘겨받는다(아무도 없으면 파티가 사라진다).
                heir = next((p for p in people if int(p.get("party") or 0) == int(leaving.get("party") or 0)), None)
                if heir is not None:
                    heir["leader"] = True
            # 참가자가 빠지면 대기 1번이 자리를 넘겨받는다.
            capacity = 0 if _cal_target_party_size(state, event.get("id")) else _cal_rule_capacity(state, event.get("id"))
            joined = sum(1 for p in people if not p.get("wait"))
            for person in people:
                if not capacity or joined >= capacity:
                    break
                if person.get("wait"):
                    person["wait"] = False
                    joined += 1
            current[:] = people
        return True
    return False


def cal_event_payload(item: dict) -> dict:
    """화면용 일정 — PIN 해시는 빼고 참가자 이름만."""
    people = item.get("people") or []
    joined = [str(p.get("name") or "") for p in people if not p.get("wait")]
    waiting = [str(p.get("name") or "") for p in people if p.get("wait")]
    party_size = int(item.get("party_size") or 0)
    capacity = 0 if party_size else int(item.get("capacity") or 0)
    return {
        "party_size": party_size,
        "parties": cal_parties_payload(people, party_size) if party_size else [],
        "id": int(item.get("id") or 0),
        "series": int(item.get("series") or 0),
        "source": "site",
        "kind": str(item.get("kind") or "event"),
        "kind_label": CAL_KINDS.get(str(item.get("kind") or "event"), "길드 행사"),
        "title": str(item.get("title") or ""),
        "date": str(item.get("date") or ""),
        "start": str(item.get("start") or ""),
        "end": str(item.get("end") or ""),
        "place": str(item.get("place") or ""),
        "desc": str(item.get("desc") or ""),
        "capacity": capacity,
        "joined": joined,
        "waiting": waiting,
        "full": bool(capacity and len(joined) >= capacity),
    }


def month_range(month: Optional[str] = None, today: Optional[str] = None) -> tuple:
    """'YYYY-MM' → (그 달 달력 첫 칸 월요일, 마지막 칸 일요일, 'YYYY-MM')."""
    today = today or today_str()
    text = str(month or "").strip() or today[:7]
    match = re.fullmatch(r"(\d{4})-(\d{2})", text)
    if not match or not 1 <= int(match.group(2)) <= 12 or not 2000 <= int(match.group(1)) <= 2100:
        raise ForgeError("달은 YYYY-MM 형식으로 적어 주세요.")
    first = datetime(int(match.group(1)), int(match.group(2)), 1).date()
    nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    last = nxt - timedelta(days=1)
    grid_start = first - timedelta(days=first.weekday())
    grid_end = last + timedelta(days=6 - last.weekday())
    return grid_start.strftime("%Y-%m-%d"), grid_end.strftime("%Y-%m-%d"), text


def forge_color_map(state: dict) -> Dict[int, int]:
    """대장장이 상점마다 고정 색 번호 — 상점을 만든 순서대로 0,1,2… (색 가짓수만큼 돌아간다)."""
    craft_ids = sorted(int(s["id"]) for s in state["shops"].values() if s.get("type") == "craft")
    return {shop_id: idx % CAL_FORGE_COLORS for idx, shop_id in enumerate(craft_ids)}


def calendar_forge_rows(state: dict, start: str, end: str) -> List[dict]:
    """기간 안에 열린(마감 안 된) 대장장이 시간대 — 상점 색 번호와 예약된 분을 함께."""
    colors = forge_color_map(state)
    rows = []
    for slot in state["slots"].values():
        date = str(slot.get("date") or "")
        if slot.get("closed") or not (start <= date <= end):
            continue
        shop = state["shops"].get(int(slot.get("shop_id") or 0))
        if not shop or shop.get("type") != "craft" or shop.get("closed"):
            continue
        booked = sum(
            reservation_minutes(r) for r in _slot_reservations(state, int(slot["id"]))
            if r.get("status") == "active"
        )
        total = max(0, hhmm_to_min(slot.get("end")) - hhmm_to_min(slot.get("start")))
        rows.append({
            "shop_id": int(shop["id"]),
            "shop_name": str(shop.get("name") or ""),
            "owner": str(shop.get("owner") or ""),
            "color": colors.get(int(shop["id"]), 0),
            "slot_id": int(slot["id"]),
            "date": date,
            "start": str(slot.get("start") or ""),
            "end": str(slot.get("end") or ""),
            "booked_minutes": booked,
            "total_minutes": total,
        })
    rows.sort(key=lambda row: (row["date"], row["start"], row["color"]))
    return rows


def calendar_forge_shops(state: dict) -> List[dict]:
    colors = forge_color_map(state)
    shops = [
        {"id": int(s["id"]), "name": str(s.get("name") or ""), "owner": str(s.get("owner") or ""),
         "color": colors[int(s["id"])], "closed": bool(s.get("closed"))}
        for s in state["shops"].values() if s.get("type") == "craft"
    ]
    shops.sort(key=lambda row: row["id"])
    return shops


_RECRUIT_TIME = re.compile(r"(오전|오후|저녁|밤|새벽)?\s*(\d{1,2})\s*(?::|시)\s*(\d{1,2})?\s*분?")
_RECRUIT_MD = re.compile(r"(\d{1,2})\s*(?:/|월)\s*(\d{1,2})\s*일?")


def parse_recruit_when(text, created_at) -> tuple:
    """디스코드 모집 글의 자유 문구 '시간' 에서 (날짜, 'HH:MM') 을 최대한 읽어 낸다. 못 읽으면 빈 값."""
    raw = str(text or "")
    try:
        base = datetime.strptime(str(created_at or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        base = now_kst().date()
    date = None
    md = _RECRUIT_MD.search(raw)
    if md:
        month, day = int(md.group(1)), int(md.group(2))
        try:
            date = base.replace(month=month, day=day)
            if date < base - timedelta(days=60):  # 12월에 '1/3' 이라 쓰면 다음 해
                date = date.replace(year=date.year + 1)
        except ValueError:
            date = None
        raw = raw[:md.start()] + " " + raw[md.end():]
    elif "모레" in raw:
        date = base + timedelta(days=2)
    elif "내일" in raw:
        date = base + timedelta(days=1)
    clock = ""
    tm = _RECRUIT_TIME.search(raw)
    if tm:
        hour, minute = int(tm.group(2)), int(tm.group(3) or 0)
        if tm.group(1) in ("오후", "저녁", "밤") and hour < 12:
            hour += 12
        if hour <= 24 and minute < 60:
            clock = f"{hour % 24:02d}:{minute:02d}"
    if date is None and clock:
        date = base
    return (date.strftime("%Y-%m-%d") if date else ""), clock


def recruit_calendar_rows(recruits, guild_id: int, start: str, end: str, *, today: Optional[str] = None) -> dict:
    """봇 메모리의 내전·파티 모집(RECRUITS) → 달력 칸(dated) / 날짜를 못 읽은 모집(undated)."""
    today = today or today_str()
    dated, undated = [], []
    for record in list((recruits or {}).values()):
        if not isinstance(record, dict):
            continue
        try:
            if int(record.get("guild_id") or 0) != int(guild_id):
                continue
        except (TypeError, ValueError):
            continue
        created = str(record.get("created_at") or "")
        date, clock = parse_recruit_when(record.get("time"), created)
        kind = "party" if record.get("kind") == "party" else "scrim"
        game = str(record.get("game") or "")
        type_name = str(record.get("type") or "")
        title = (f"{game} 내전" if game else "내전") if kind == "scrim" else (type_name or "파티 모집")
        people = record.get("participants") or []
        standby = record.get("standby") or []

        def _names(rows):
            out = []
            for person in rows:
                if isinstance(person, dict):
                    out.append(str(person.get("name") or ""))
                elif isinstance(person, (list, tuple)) and len(person) > 1:
                    out.append(str(person[1] or ""))
            return out

        row = {
            "id": int(record.get("message_id") or 0),
            "source": "discord",
            "kind": kind,
            "kind_label": CAL_KINDS[kind],
            "title": title,
            "date": date,
            "start": clock,
            "end": "",
            "time_text": str(record.get("time") or ""),
            "place": "",
            "desc": str(record.get("memo") or record.get("goal") or ""),
            "host": str(record.get("host_name") or ""),
            "capacity": int(record.get("max") or 0),
            "joined": _names(people),
            "waiting": _names(standby),
            "closed": bool(record.get("closed")),
            "full": len(people) >= int(record.get("max") or 0) > 0,
            "created_at": created,
        }
        if date:
            if start <= date <= end:
                dated.append(row)
        elif not row["closed"] and created[:10] >= (
            datetime.strptime(today, "%Y-%m-%d") - timedelta(days=3)
        ).strftime("%Y-%m-%d"):
            undated.append(row)
    dated.sort(key=lambda r: (r["date"], r["start"] or "99:99"))
    undated.sort(key=lambda r: r["created_at"], reverse=True)
    return {"dated": dated, "undated": undated[:20]}


def calendar_payload(state: dict, *, month: Optional[str] = None, today: Optional[str] = None,
                     vacations: Optional[List[dict]] = None, recruits=None, guild_id: int = 0) -> dict:
    today = today or today_str()
    start, end, month_text = month_range(month, today)
    events = [
        cal_event_payload(item) for item in (state.get("cal_events") or {}).values()
        if start <= str(item.get("date") or "") <= end
    ]
    for rule in (state.get("cal_rules") or {}).values():
        events.extend(cal_rule_occurrences(rule, start, end))
    rec = recruit_calendar_rows(recruits, guild_id, start, end, today=today)
    events.extend(rec["dated"])
    events.sort(key=lambda r: (r["date"], r["start"] or "99:99", r["title"]))
    # 다가오는 일정 — 사이트 일정 + 날짜를 읽은 디스코드 모집, 오늘부터 30일
    horizon = (datetime.strptime(today, "%Y-%m-%d") + timedelta(days=30)).strftime("%Y-%m-%d")
    upcoming = [
        cal_event_payload(item) for item in (state.get("cal_events") or {}).values()
        if today <= str(item.get("date") or "") <= horizon
    ]
    for rule in (state.get("cal_rules") or {}).values():
        upcoming.extend(cal_rule_occurrences(rule, today, horizon))
    upcoming.extend(r for r in recruit_calendar_rows(recruits, guild_id, today, horizon, today=today)["dated"]
                    if not r["closed"])
    upcoming.sort(key=lambda r: (r["date"], r["start"] or "99:99"))
    vac_rows = []
    for row in vacations or []:
        vac_rows.append({
            "name": str(row.get("name") or ""),
            "start": str(row.get("start") or "")[:10] or today,
            "until": str(row.get("until") or "")[:10],
        })
    return {
        "month": month_text,
        "range": {"start": start, "end": end},
        "today": today,
        "kinds": CAL_KINDS,
        "events": events,
        "undated_recruits": rec["undated"],
        "upcoming": upcoming[:8],
        "rules": cal_rule_list_payload(state),
        "forge": calendar_forge_rows(state, start, end),
        "forge_shops": calendar_forge_shops(state),
        "vacations": vac_rows,
        "updated_at": _now_text(),
    }


class GuildWeb:
    def __init__(self, app, bot, bot_globals, *, runner=None, testing: bool = False):
        self.app = app
        self.bot = bot
        self.b = bot_globals or {}
        self.runner = runner
        try:
            self.guild_id = int(self.b.get("GUILD_ID") or 0)
        except (TypeError, ValueError):
            self.guild_id = 0
        self._resolved_key = 0

        secret = os.environ.get("WEB_SESSION_SECRET", "")
        if len(secret) < 32:
            secret = secrets.token_urlsafe(32)
            LOG.warning(
                "WEB_SESSION_SECRET(32자 이상)이 없어 임시 세션 키를 사용합니다. 재배포 뒤 새로고침하면 됩니다."
            )
        if not app.secret_key:
            app.secret_key = secret
        app.config.setdefault("SESSION_COOKIE_SECURE", not testing)
        app.config.setdefault("SESSION_COOKIE_HTTPONLY", True)
        app.config.setdefault("SESSION_COOKIE_SAMESITE", "Lax")
        app.config.setdefault("PERMANENT_SESSION_LIFETIME", timedelta(days=7))
        app.config.setdefault("MAX_CONTENT_LENGTH", 64 * 1024)

        self._register_routes()

    # ---------------- 환경/PIN ----------------
    def admin_pin_source(self) -> dict:
        """관리진 PIN 우선순위: GUILD_ADMIN_PIN → 사이트에서 정한 PIN → MINIAPP_API_TOKEN."""
        env_pin = (os.environ.get("GUILD_ADMIN_PIN") or "").strip()
        if env_pin:
            return {"pin": env_pin, "source": "GUILD_ADMIN_PIN", "hashed": False}
        with _STATE_LOCK:
            stored = str(self._state()["settings"].get("admin_pin_hash") or "")
        if stored:
            return {"pin": "", "source": "SITE", "hashed": True}
        token = (os.environ.get("MINIAPP_API_TOKEN") or "").strip()
        if token:
            return {"pin": token, "source": "MINIAPP_API_TOKEN", "hashed": False}
        return {"pin": "", "source": "", "hashed": False}

    def _check_admin_pin(self, pin) -> bool:
        admin = self.admin_pin_source()
        if not admin["source"]:
            raise ForgeError(
                "관리진 PIN이 아직 없습니다. 사이트에서 처음 PIN을 정하거나, "
                "서버 환경변수 GUILD_ADMIN_PIN 에 숫자 PIN을 넣어 주세요.",
                503,
            )
        given = str(pin if pin is not None else "").strip()
        if not given:
            raise ForgeError("관리진 PIN이 올바르지 않습니다.", 403)
        if admin["hashed"]:
            ok = verify_pin(given, admin["pin"] or self._state()["settings"].get("admin_pin_hash", ""))
        else:
            ok = hmac.compare_digest(given, admin["pin"])
        if not ok:
            raise ForgeError("관리진 PIN이 올바르지 않습니다.", 403)
        return True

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

    async def _member_directory(self) -> List[dict]:
        """비-봇 길드원 이름부 (민감정보 제외: id · 표시 이름 · 사용자명만)."""
        guild = await self._guild()
        return guild_member_directory(guild)

    def _resolve_discord_member(self, raw_id, fallback_name: str = "") -> tuple:
        """골라 온 디스코드 ID 를 길드원 이름부로 확인해 (id, 닉네임) 을 돌려준다."""
        discord_id = str(raw_id if raw_id is not None else "").strip()
        if not discord_id:
            return "", ""
        if not re.fullmatch(r"\d{1,25}", discord_id):
            raise ForgeError("디스코드 멤버를 목록에서 다시 골라 주세요.")
        try:
            directory = self._call(self._member_directory())
        except Exception:
            LOG.warning("길드원 목록을 읽지 못해 받은 닉네임을 그대로 씁니다.", exc_info=True)
            directory = []
        names = {row["id"]: row["display_name"] for row in directory}
        if names:
            if discord_id not in names:
                raise ForgeError("이 서버에서 그 디스코드 멤버를 찾을 수 없습니다. 목록에서 다시 골라 주세요.", 404)
            return discord_id, names[discord_id]
        return discord_id, _clean_text(fallback_name, 40, "디스코드 닉네임")

    async def _send_dm(self, discord_id: str, embed):
        """봇 계정으로 디스코드 유저에게 DM 한 장을 보낸다."""
        user = None
        get_user = getattr(self.bot, "get_user", None)
        if callable(get_user):
            user = get_user(int(discord_id))
        if user is None:
            user = await self.bot.fetch_user(int(discord_id))
        if user is None:
            raise RuntimeError("디스코드 유저를 찾을 수 없습니다.")
        await user.send(embed=embed)

    def _dm_owner(self, shop: dict, embed) -> dict:
        """상점 주인에게 DM — 어떤 이유로든 예약/설정 처리를 실패시키지 않는다."""
        discord_id = str(shop.get("owner_discord_id") or "").strip()
        if not discord_id:
            return {"ok": False, "reason": "not_linked", "message": "디스코드 알림이 연결되어 있지 않습니다."}
        try:
            self._call(self._send_dm(discord_id, embed))
        except discord.Forbidden:
            LOG.info("상점 주인(%s)이 DM을 막아 두어 알림을 보내지 못했습니다.", discord_id)
            return {"ok": False, "reason": "forbidden", "message": "주인이 디스코드 DM을 받지 않도록 설정해 두었습니다."}
        except BotNotReady as exc:
            return {"ok": False, "reason": "bot_not_ready", "message": str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."}
        except Exception as exc:
            LOG.warning("상점 주인 DM 발송 실패: %s", type(exc).__name__, exc_info=True)
            return {"ok": False, "reason": type(exc).__name__, "message": "디스코드 DM을 보내지 못했습니다."}
        return {"ok": True}

    def _csrf_token(self) -> str:
        token = session.get("csrf")
        if not token:
            token = secrets.token_urlsafe(32)
            session["csrf"] = token
            session.permanent = True
        return token

    def _check_csrf(self) -> bool:
        token = request.headers.get("X-CSRF-Token", "")
        expected = str(session.get("csrf", ""))
        if not token or not expected:
            return False
        try:
            return hmac.compare_digest(token, expected)
        except TypeError:
            return False

    # ---------------- PIN 무차별 대입 방지 ----------------
    @staticmethod
    def _client_id() -> str:
        forwarded = request.headers.get("X-Forwarded-For", "")
        ip = (forwarded.split(",")[0].strip() if forwarded else "") or (request.remote_addr or "")
        return ip or "unknown"

    def _pin_key(self, scope: str) -> str:
        return scope + "|" + self._client_id()

    def _pin_blocked(self, key: str) -> bool:
        now = now_kst().timestamp()
        with _PIN_ATTEMPTS_LOCK:
            entry = _PIN_ATTEMPTS.get(key)
            if not entry:
                return False
            if now - entry.get("first", now) > _PIN_WINDOW_SECONDS:
                _PIN_ATTEMPTS.pop(key, None)
                return False
            return int(entry.get("count", 0)) >= _PIN_MAX_FAILURES

    def _pin_note_failure(self, key: str) -> None:
        now = now_kst().timestamp()
        with _PIN_ATTEMPTS_LOCK:
            entry = _PIN_ATTEMPTS.get(key) or {"count": 0, "first": now}
            if now - entry.get("first", now) > _PIN_WINDOW_SECONDS:
                entry = {"count": 0, "first": now}
            entry["count"] = int(entry.get("count", 0)) + 1
            _PIN_ATTEMPTS[key] = entry

    def _pin_clear(self, key: str) -> None:
        with _PIN_ATTEMPTS_LOCK:
            _PIN_ATTEMPTS.pop(key, None)

    def _public_settings(self) -> dict:
        with _STATE_LOCK:
            settings = dict(self._state()["settings"])
        settings.pop("admin_pin_hash", None)
        return settings

    # ---------------- 데이터 페이로드 ----------------
    def _vacation_rows(self, guild, names: Dict[str, str]) -> List[dict]:
        """오늘 이후까지 이어지는 휴가(통화 면제) — 휴가 현황 탭과 📅 길드 일정이 함께 쓴다."""
        b = self.b
        today = now_kst().date()
        exemptions = (b.get("VOICE_EXEMPTIONS") or {}).get(guild.id, {}) or {}

        # 휴가 현황에는 '지금 서버에 있는, 관리진이 아닌' 멤버만 보여 준다.
        #  · 디스코드 서버를 나간 멤버는 표시하지 않는다(봇 메모리에 남은 기록 포함).
        #  · 관리진은 휴가 현황에서 뺀다.
        #  · 명부가 비어 있으면(봇 초기 로딩) 오판을 막기 위해 필터를 건너뛴다.
        member_by_id = {
            str(getattr(member, "id", "")): member
            for member in (getattr(guild, "members", None) or [])
            if not getattr(member, "bot", False)
        }
        staff_fn = b.get("is_staff_member") or is_staff_member

        vacations = []
        for uid, info in exemptions.items():
            if not isinstance(info, dict):
                continue
            member = member_by_id.get(str(uid))
            if member_by_id and member is None:
                continue  # 서버를 나간 멤버
            if member is not None:
                try:
                    if staff_fn(member):
                        continue  # 관리진
                except Exception:
                    pass
            reason_text = str(info.get("reason") or "")
            if any(keyword in reason_text for keyword in STAFF_EXEMPT_REASONS):
                continue  # 관리진 몫으로 등록된 면제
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
        return vacations

    async def _snapshot_payload(self) -> dict:
        guild = await self._guild()
        b = self.b
        with _STATE_LOCK:
            state = copy.deepcopy(self._state())
        directory = await self._member_directory()
        names = {row["id"]: row["display_name"] for row in directory}
        vacations = self._vacation_rows(guild, names)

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

        suggestions = suggestion_list_payload(state)

        return {
            "vacations": vacations,
            "ledger": ledger,
            "ledger_summary": {"total": len(ledger), "active": active_count, "done": len(ledger) - active_count},
            "voice_ranking": self._voice_payload(guild),
            "warnings": self._warnings_payload(names),
            "suggestions": suggestions["suggestions"],
            "suggestion_summary": suggestions["summary"],
            "members": directory,
            "settings": self._public_settings(),
            "today": today_str(),
            "updated_at": _now_text(),
        }

    def _voice_payload(self, guild) -> dict:
        """이번 주·오늘 누적 통화 시간 순위 (bot.py 의 VOICE_DAILY_CACHE / VOICE_ACTIVE_SESSIONS 기반)."""
        b = self.b
        records = (b.get("VOICE_DAILY_CACHE") or {}).get(guild.id, {}) or {}
        sessions = b.get("VOICE_ACTIVE_SESSIONS") or {}
        goal_fn = b.get("get_user_weekly_goal")
        exempt_fn = b.get("is_voice_exempt")
        late_joiner_fn = b.get("is_late_week_joiner")
        target_fn = b.get("is_target_member")
        try:
            base_goal = int(b.get("DEFAULT_WEEKLY_GOAL_SEC") or 39600)
        except (TypeError, ValueError):
            base_goal = 39600

        now = now_kst()
        today_date = now.date()
        monday = today_date - timedelta(days=today_date.weekday())
        week_days = [(monday + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
        days_so_far = week_days[: today_date.weekday() + 1]
        today_text = today_date.strftime("%Y-%m-%d")

        def seconds_of(day: str, uid: str) -> int:
            try:
                return max(0, int((records.get(day) or {}).get(uid, 0) or 0))
            except (TypeError, ValueError):
                return 0

        rows = []
        for member in getattr(guild, "members", []) or []:
            if getattr(member, "bot", False):
                continue
            if callable(target_fn):
                try:
                    if not target_fn(member):
                        continue
                except Exception:
                    pass
            uid = str(member.id)
            live = 0
            session = sessions.get(member.id) or sessions.get(uid) or {}
            if isinstance(session, dict) and session.get("active") and session.get("guild_id") == guild.id:
                started = session.get("start_time")
                if isinstance(started, datetime):
                    try:
                        live = max(0, int((now - started).total_seconds()))
                    except Exception:
                        live = 0
            week_sec = sum(seconds_of(day, uid) for day in days_so_far) + live
            today_sec = seconds_of(today_text, uid) + live

            goal_sec, goal_reason = base_goal, ""
            if callable(goal_fn):
                try:
                    goal_sec, goal_reason = goal_fn(guild.id, member.id, now)
                except Exception:
                    goal_sec, goal_reason = base_goal, ""
            try:
                goal_sec = max(0, int(goal_sec or 0))
            except (TypeError, ValueError):
                goal_sec = base_goal

            is_exempt = False
            if callable(exempt_fn):
                try:
                    is_exempt = bool(exempt_fn(guild.id, member.id))
                except Exception:
                    is_exempt = False

            # 목요일 이후 중도 가입자는 이번 주 주간 결산 경고 대상이 아니라 화면에 '면제'로 표시한다.
            late_joiner = False
            if callable(late_joiner_fn):
                try:
                    late_joiner = bool(late_joiner_fn(member, now))
                except Exception:
                    late_joiner = False

            channel = getattr(getattr(member, "voice", None), "channel", None)
            rows.append({
                "id": uid,
                "name": getattr(member, "display_name", None) or getattr(member, "name", "") or f"길드원({uid})",
                "today_sec": int(today_sec),
                "week_sec": int(week_sec),
                "goal_sec": int(goal_sec),
                "goal_reason": str(goal_reason or ""),
                "achieved": bool(goal_sec > 0 and week_sec >= goal_sec),
                "is_exempt": is_exempt,
                "late_joiner": late_joiner,
                "live": bool(live) or bool(getattr(channel, "name", "")),
                "in_voice": str(getattr(channel, "name", "") or ""),
            })
        rows.sort(key=lambda item: (-item["week_sec"], -item["today_sec"], item["name"]))
        return {
            "members": rows[:80],
            "count": len(rows),
            "week_goal_sec": base_goal,
            "week_days": week_days,
            "active_count": sum(1 for item in rows if item["live"]),
            "today": today_text,
            "updated_at": _now_text(),
        }

    def _warnings_payload(self, names: Dict[str, str]) -> dict:
        """경고를 보유한 길드원 (이름·누적 수·최근 사유/일시)."""
        cache = self.b.get("WARN_CACHE") or {}
        rows = []
        total = 0
        if isinstance(cache, dict):
            for uid, items in cache.items():
                if not isinstance(items, list) or not items:
                    continue
                total += len(items)
                latest = items[-1] if isinstance(items[-1], dict) else {}
                rows.append({
                    "id": str(uid),
                    "name": names.get(str(uid)) or f"길드원({uid})",
                    "count": len(items),
                    "latest_reason": str(latest.get("reason") or ""),
                    "latest_date": str(latest.get("date") or ""),
                })
        rows.sort(key=lambda item: (-item["count"], item["name"]))
        return {"total": total, "count": len(rows), "members": rows}

    async def _persist(self, event: dict) -> None:
        guild = await self._guild()
        await self._log_event(guild, event)

    async def _log_event(self, guild, event: dict) -> None:
        # 모모봇: 봇이 저장 함수를 넘겨 주면 그쪽(SQLite + 디스코드 백업 채널)에 저장한다.
        persist = self.b.get("persist_forge_event")
        if callable(persist):
            payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            if len("FORGE_LOG:" + payload) > 2048:
                raise RuntimeError("로그 데이터가 너무 커서 저장할 수 없습니다.")
            await persist(guild, event)
            return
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
            title=f"🏪 [길드 상점 DB 로그] {str(event.get('action', '')).upper()}",
            color=discord.Color(0x4F46E5),
            timestamp=now_kst(),
        )
        embed.set_footer(text=footer)
        await channel.send(embed=embed)

    async def _diagnose_payload(self) -> dict:
        """디스코드 DB 채널 동기화 상태 진단 (읽기 전용, 상태를 바꾸지 않는다)."""
        guild = await self._guild()
        channel_id = int(self.b.get("WARN_LOG_CHANNEL_ID") or 0)
        bot_user_id = getattr(getattr(self.bot, "user", None), "id", None)
        info = {
            "guild_id": str(getattr(guild, "id", "")),
            "channel_id": str(channel_id),
            "bot_user_id": str(bot_user_id or ""),
            "messages": 0,
            "bot_messages": 0,
            "forge_logs": 0,
            "ledger_logs": 0,
            "forge_actions": [],
            "error": "",
            "ledger_memory": len((self.b.get("LEDGER_RECORDS") or {}).get(guild.id, {}) or {}),
            "exempt_memory": len((self.b.get("VOICE_EXEMPTIONS") or {}).get(guild.id, {}) or {}),
            "voice_cache": len((self.b.get("VOICE_DAILY_CACHE") or {}).get(guild.id, {}) or {}),
            "shop_memory": len(self._state()["shops"]),
        }
        if not channel_id:
            info["error"] = "WARN_LOG_CHANNEL_ID 가 설정되지 않았습니다."
            return info
        channel = guild.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except Exception as exc:
                info["error"] = f"채널 조회 실패: {type(exc).__name__}"
                return info
        if channel is None:
            info["error"] = "채널을 찾을 수 없습니다."
            return info
        try:
            async for message in channel.history(limit=50):
                info["messages"] += 1
                author_id = getattr(getattr(message, "author", None), "id", None)
                if bot_user_id and author_id == bot_user_id:
                    info["bot_messages"] += 1
                for embed in getattr(message, "embeds", []) or []:
                    footer = str(getattr(getattr(embed, "footer", None), "text", "") or "")
                    if footer.startswith("FORGE_LOG:"):
                        info["forge_logs"] += 1
                        if len(info["forge_actions"]) < 10:
                            try:
                                event = json.loads(footer[len("FORGE_LOG:"):])
                                info["forge_actions"].append(
                                    f"v{event.get('v')}:{event.get('action')}#{event.get('id')}"
                                )
                            except Exception:
                                info["forge_actions"].append("broken")
                        if info["messages"] and len(info["forge_actions"]) >= 10 and info["forge_logs"] >= 10:
                            pass
                    elif footer.startswith("LEDGER_LOG:"):
                        info["ledger_logs"] += 1
        except Exception as exc:
            info["error"] = f"채널 읽기 실패: {type(exc).__name__}: {exc}"
        return info

    async def _resync_payload(self) -> dict:
        """봇의 DB 채널 동기화를 한 번 다시 실행하고 결과(또는 예외)를 돌려준다."""
        guild = await self._guild()
        fetch = self.b.get("fetch_database_from_channel")
        if not callable(fetch):
            return {"ok": False, "error": "fetch_database_from_channel 을 찾을 수 없습니다."}
        try:
            await fetch(guild)
        except Exception as exc:
            return {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "trace": traceback.format_exc()[-900:],
            }
        state = self._state()
        return {
            "ok": True,
            "shops": len(state["shops"]),
            "slots": len(state["slots"]),
            "items": len(state["items"]),
            "reservations": len(state["reservations"]),
            "ledger": len((self.b.get("LEDGER_RECORDS") or {}).get(guild.id, {}) or {}),
            "exempt": len((self.b.get("VOICE_EXEMPTIONS") or {}).get(guild.id, {}) or {}),
        }

    async def _ledger_done(self, record_id: int, actor: str) -> dict:
        guild = await self._guild()
        records = (self.b.get("LEDGER_RECORDS") or {}).get(guild.id, {}) or {}
        record = records.get(int(record_id))
        if not isinstance(record, dict):
            raise ForgeError(f"#{record_id}번 장부 내역을 찾을 수 없습니다.", 404)
        if record.get("status") == "done":
            raise ForgeError(f"#{record_id}번 장부는 이미 상환 완료 상태입니다.", 409)
        log_ledger = self.b.get("log_ledger_action")
        if not callable(log_ledger):
            raise RuntimeError("이 봇에서는 장부 기능이 지원되지 않습니다.")
        done_date = _now_text()
        await log_ledger(guild, "done", {"id": int(record_id), "date": done_date})
        record["status"] = "done"
        record["done_date"] = done_date
        return {
            "id": int(record_id),
            "item": record.get("item", ""),
            "lender_name": record.get("lender_name", ""),
            "borrower_name": record.get("borrower_name", ""),
            "done_date": done_date,
            "done_by": actor,
        }

    # ---------------- 라우트 ----------------
    def _register_routes(self) -> None:
        app = self.app
        if "guild_index" in app.view_functions:
            return
        app.add_url_rule("/guild", "guild_index", self.index, methods=["GET"])
        app.add_url_rule("/guild/", "guild_index_slash", self.index, methods=["GET"])
        app.add_url_rule("/guild/api/session", "guild_api_session", self.api_session, methods=["GET"])
        app.add_url_rule("/guild/api/shops", "guild_api_shops", self.api_shops, methods=["GET"])
        app.add_url_rule("/guild/api/shop", "guild_api_shop", self.api_shop, methods=["GET"])
        app.add_url_rule("/guild/api/snapshot", "guild_api_snapshot", self.api_snapshot, methods=["GET"])
        app.add_url_rule("/guild/api/tax", "guild_api_tax", self.api_tax, methods=["GET"])
        app.add_url_rule("/guild/api/members", "guild_api_members", self.api_members, methods=["GET"])
        app.add_url_rule("/guild/api/shop/create", "guild_api_shop_create", self.api_shop_create, methods=["POST"])
        app.add_url_rule("/guild/api/shop/unlock", "guild_api_shop_unlock", self.api_shop_unlock, methods=["POST"])
        app.add_url_rule("/guild/api/shop/action", "guild_api_shop_action", self.api_shop_action, methods=["POST"])
        app.add_url_rule("/guild/api/shops/<int:shop_id>/notice", "guild_api_shop_notice",
                         self.api_shop_notice, methods=["POST"])
        app.add_url_rule("/guild/api/reserve", "guild_api_reserve", self.api_reserve, methods=["POST"])
        app.add_url_rule("/guild/api/reserve-batch", "guild_api_reserve_batch", self.api_reserve_batch,
                         methods=["POST"])
        app.add_url_rule("/guild/api/cancel", "guild_api_cancel", self.api_cancel, methods=["POST"])
        app.add_url_rule("/guild/api/bank/loan", "guild_api_bank_loan", self.api_bank_loan, methods=["POST"])
        app.add_url_rule("/guild/api/bank/cancel", "guild_api_bank_cancel", self.api_bank_cancel, methods=["POST"])
        app.add_url_rule("/guild/api/mine/order", "guild_api_mine_order", self.api_mine_order, methods=["POST"])
        app.add_url_rule("/guild/api/mine/cancel", "guild_api_mine_cancel", self.api_mine_cancel, methods=["POST"])
        app.add_url_rule("/guild/api/admin", "guild_api_admin", self.api_admin, methods=["POST"])
        app.add_url_rule("/guild/api/suggestions", "guild_api_suggestions", self.api_suggestions, methods=["GET"])
        app.add_url_rule("/guild/api/suggestion", "guild_api_suggestion", self.api_suggestion, methods=["POST"])
        app.add_url_rule("/guild/api/suggestion/delete", "guild_api_suggestion_delete",
                         self.api_suggestion_delete, methods=["POST"])
        app.add_url_rule("/guild/api/calendar", "guild_api_calendar", self.api_calendar, methods=["GET"])
        app.add_url_rule("/guild/api/calendar/join", "guild_api_calendar_join", self.api_calendar_join,
                         methods=["POST"])
        app.add_url_rule("/guild/api/calendar/leave", "guild_api_calendar_leave", self.api_calendar_leave,
                         methods=["POST"])
        app.add_url_rule("/guild/api/ledger/done", "guild_api_ledger_done", self.api_ledger_done, methods=["POST"])
        app.after_request(self._security_headers)

    def _security_headers(self, response):
        if request.path.startswith("/guild"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "same-origin"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            )
        return response

    def index(self):
        base = PUBLIC_BASE_URL
        return render_template(
            "guild.html",
            og_url=f"{base}/guild",
            og_image=f"{base}/static/og-guild.png",
        )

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

    # --- 공통 POST 처리 ---
    def _post_json(self):
        """CSRF + JSON 검증. 오류 응답을 돌려주거나 (data, None) 을 돌려준다."""
        if not self._check_csrf():
            return None, (jsonify(error="보안 토큰이 만료되었습니다. 새로고침 후 다시 시도해 주세요."), 403)
        if not request.is_json:
            return None, (jsonify(error="JSON 요청만 허용됩니다."), 415)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return None, (jsonify(error="올바른 JSON 데이터가 아닙니다."), 400)
        return data, None

    def _run_action(self, builder, *, success: str, payload_builder=None, after=None):
        """상태 잠금 → 이벤트 생성 → DB 로그 기록 → 상태 반영.

        ``after(event)`` 는 잠금을 풀고 난 뒤 (예: 주인 DM 알림) 실행되며, 돌려준 dict 는 응답에 합쳐진다.
        그 안에서 나는 오류는 이미 적용된 상태를 건드리지 않는다.
        """
        event = None
        try:
            with _ACTION_LOCK:
                with _STATE_LOCK:
                    event = builder(self._state())
                self._call(self._persist(event))
                with _STATE_LOCK:
                    apply_event(self._state(), event)
                result = payload_builder() if payload_builder else None
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except RuntimeError as exc:
            self.app.logger.exception("guild action failed: %s", (event or {}).get("action", "?"))
            return jsonify(error=str(exc) or "저장에 실패했습니다. 잠시 후 다시 시도해 주세요."), 503
        except Exception:
            self.app.logger.exception("guild action failed")
            return jsonify(error="작업에 실패했습니다. 잠시 후 다시 시도해 주세요."), 503
        extra = None
        if callable(after):
            try:
                extra = after(event) or None
            except Exception:
                self.app.logger.exception("guild action after-hook failed")
        body = {
            "ok": True,
            "message": success,
            "event": {k: v for k, v in (event or {}).items() if "hash" not in k and "salt" not in k},
        }
        if result is not None:
            body.update(result)
        if extra:
            body.update(extra)
        return jsonify(body)

    # --- API ---
    def _run_batch(self, builder, *, success, payload_builder=None):
        """한 요청으로 여러 이벤트(날짜별 slot_open)를 기록·반영한다.

        이벤트마다 기존 ``slot_open`` FORGE_LOG 를 남기므로 복원·삭제가 그대로 호환된다.
        중간에 기록이 실패하면 이미 연 날짜는 되돌리지 않고, 몇 일이 열렸는지와 함께 알린다
        (되돌리는 별도 취소 로그를 남기면 오히려 기록과 상태가 어긋나기 때문).
        """
        plan = None
        opened = []
        try:
            with _ACTION_LOCK:
                with _STATE_LOCK:
                    plan = builder(self._state())
                for event in plan.get("events") or []:
                    self._call(self._persist(event))
                    with _STATE_LOCK:
                        apply_event(self._state(), event)
                    opened.append(event)
                result = payload_builder() if payload_builder else None
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except RuntimeError as exc:
            self.app.logger.exception("guild batch action failed")
            if opened:
                return jsonify(
                    ok=False,
                    error=f"{len(opened)}일은 열렸지만 나머지는 저장하지 못했습니다({str(exc) or '디스코드 기록 실패'}). 새로고침해 확인해 주세요.",
                    batch=self._batch_payload(opened, (plan or {}).get("skipped") or []),
                ), 503
            return jsonify(error=str(exc) or "저장에 실패했습니다. 잠시 후 다시 시도해 주세요."), 503
        except Exception:
            self.app.logger.exception("guild batch action failed")
            if opened:
                return jsonify(
                    ok=False,
                    error=f"{len(opened)}일은 열렸지만 나머지는 저장하지 못했습니다. 새로고침해 확인해 주세요.",
                    batch=self._batch_payload(opened, (plan or {}).get("skipped") or []),
                ), 503
            return jsonify(error="작업에 실패했습니다. 잠시 후 다시 시도해 주세요."), 503
        message = success(plan) if callable(success) else success
        body = {
            "ok": True,
            "message": message,
            "batch": self._batch_payload(opened, (plan or {}).get("skipped") or []),
        }
        if result is not None:
            body.update(result)
        return jsonify(body)

    @staticmethod
    def _batch_payload(opened, skipped) -> dict:
        return {
            "opened": [{"id": int(event["id"]), "date": event.get("date", ""),
                        "start": event.get("start", ""), "end": event.get("end", "")}
                       for event in opened],
            "skipped": list(skipped),
        }

    def _shop_batch_action(self, shop_id, builder, *, success):
        def run(state):
            shop = state["shops"].get(int(shop_id))
            if shop is None:
                raise ForgeError("상점을 찾을 수 없습니다.", 404)
            return builder(state, shop)

        def payload():
            return {"detail": shop_detail_payload(copy.deepcopy(self._state()), int(shop_id), owner=True)}

        return self._run_batch(run, success=success, payload_builder=payload)

    def _restoring(self) -> bool:
        """기동 직후 DB 로그 복원이 아직 끝나지 않았는가.

        봇이 서버에 붙는 순간(session.ready=true)과 로그 채널을 다 읽어 상점·공지를
        되살리는 순간 사이에는 상태가 비어 있다. 그동안 방문자에게 기본 예약 안내가
        보이지 않도록 '업데이트 중'으로 알리고, 복원이 끝나면 스스로 내린다.
        """
        try:
            key = int(self._key())
        except Exception:
            key = 0
        if key in _RESTORED_GUILDS:
            return False
        return (time.monotonic() - _app_started_at) <= RESTORE_GRACE_SECONDS

    def api_session(self):
        admin = self.admin_pin_source()
        payload = {
            "ready": True,
            "restoring": self._restoring(),
            "version": EVENT_VERSION,
            "csrf": self._csrf_token(),
            "guild_name": "",
            "settings": self._public_settings(),
            "admin": {
                "configured": bool(admin["source"]),
                "source": admin["source"],
                "needs_setup": not bool(admin["source"]),
            },
        }
        try:
            guild = self._call(self._guild())
        except Exception:
            guild = None
            payload["ready"] = False
        if guild is not None:
            payload["guild_name"] = getattr(guild, "name", "") or ""
        # ⏰ 예약 5분 전 DM 알림이 실제로 돌고 있는지 — 배포 확인용(읽기 전용).
        status = self.b.get("reserve_reminder_status")
        if callable(status):
            try:
                payload["reserve_reminder"] = status()
            except Exception:
                payload["reserve_reminder"] = {"running": False}
        return jsonify(payload)

    def api_shops(self):
        with _STATE_LOCK:
            data = shop_list_payload(copy.deepcopy(self._state()))
        return jsonify(data)

    def api_shop(self):
        shop_id = request.args.get("id", "")
        try:
            with _STATE_LOCK:
                data = shop_detail_payload(copy.deepcopy(self._state()), _to_int(shop_id, "상점 번호"))
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        return jsonify(data)

    def api_snapshot(self):
        try:
            data = self._call(self._snapshot_payload())
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except RuntimeError as exc:
            return jsonify(error=str(exc) or "길드 데이터를 읽을 수 없습니다."), 503
        return jsonify(data)

    async def _tax_payload(self, week: str) -> dict:
        guild = await self._guild()
        state = (self.b.get("TAX_STATES") or {}).get(guild.id)
        if state is None:
            raise BotNotReady("세금 기록을 아직 불러오는 중입니다. 잠시 후 다시 시도해 주세요.")
        current = guild_tax.week_of(now_kst())
        if week not in guild_tax.available_weeks(state, current):
            week = current
        return {**guild_tax.week_payload(state, week, current), "updated_at": _now_text()}

    def api_tax(self):
        """`/guild/api/tax?week=YYYY-MM-DD` — 마을 세금 한 주치 현황(읽기)."""
        try:
            return jsonify(self._call(self._tax_payload(str(request.args.get("week") or ""))))
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except RuntimeError as exc:
            return jsonify(error=str(exc) or "길드 데이터를 읽을 수 없습니다."), 503

    def api_members(self):
        """상점 주인 디스코드 연결용 — 비-봇 길드원 목록(id · 표시 이름 · 사용자명)."""
        try:
            members = self._call(self._member_directory())
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except Exception as exc:
            return jsonify(error=str(exc) or "길드원 목록을 읽을 수 없습니다."), 503
        return jsonify(members=members, count=len(members))

    def api_shop_create(self):
        data, error = self._post_json()
        if error:
            return error
        data = dict(data)
        try:
            discord_id, discord_name = self._resolve_discord_member(
                data.get("owner_discord_id"), data.get("owner_discord_name")
            )
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        data["owner_discord_id"] = discord_id
        data["owner_discord_name"] = discord_name

        def builder(state):
            return build_shop_create(state, data)

        try:
            with _ACTION_LOCK:
                with _STATE_LOCK:
                    event = builder(self._state())
                self._call(self._persist(event))
                with _STATE_LOCK:
                    apply_event(self._state(), event)
                    detail = shop_detail_payload(copy.deepcopy(self._state()), int(event["id"]), owner=True)
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except Exception:
            self.app.logger.exception("shop create failed")
            return jsonify(error="상점을 열지 못했습니다. 잠시 후 다시 시도해 주세요."), 503
        return jsonify(
            ok=True,
            message=(
                f"'{event['name']}' 상점을 열었습니다. 상점 비밀번호로 주인 모드를 열 수 있습니다."
                if not event.get("owner_discord_id")
                else f"'{event['name']}' 상점을 열었습니다. 🔔 디스코드 알림도 @{event.get('owner_discord_name', '')} 님으로 연결했습니다."
            ),
            shop=detail["shop"],
            detail=detail,
        )

    def api_shop_unlock(self):
        data, error = self._post_json()
        if error:
            return error
        try:
            shop_id = _to_int(data.get("shop_id"), "상점 번호")
            pin = _clean_pin(data.get("pin"), "상점 비밀번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        key = self._pin_key(f"shop:{shop_id}")
        if self._pin_blocked(key):
            return jsonify(error="비밀번호를 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
        with _STATE_LOCK:
            shop = self._state()["shops"].get(int(shop_id))
        if shop is None:
            return jsonify(error="상점을 찾을 수 없습니다."), 404
        if not verify_pin(pin, shop.get("pin_hash", "")):
            self._pin_note_failure(key)
            return jsonify(error="상점 비밀번호가 올바르지 않습니다."), 403
        self._pin_clear(key)
        with _STATE_LOCK:
            detail = shop_detail_payload(copy.deepcopy(self._state()), int(shop_id), owner=True)
        return jsonify(ok=True, message=f"'{shop.get('name', '')}' 주인 모드를 열었습니다.", detail=detail)

    def api_shop_notice(self, shop_id):
        """📢 상점별 공지 저장 — 그 상점 주인(상점 PIN) 또는 관리진(관리진 PIN)만.

        요청: ``{"notice": "..."}`` (빈 문자열이면 공지 삭제), ``{"pin": "상점 PIN"}`` 또는
        ``{"admin_pin": "관리진 PIN"}`` 중 하나. 응답에는 항상 최신 ``detail`` 이 함께 온다.
        """
        data, error = self._post_json()
        if error:
            return error
        try:
            shop_id = _to_int(shop_id, "상점 번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        if "notice" not in data:
            return jsonify(error="저장할 공지 내용(notice)을 보내 주세요."), 400
        with _STATE_LOCK:
            shop = self._state()["shops"].get(int(shop_id))
        if shop is None:
            return jsonify(error="상점을 찾을 수 없습니다."), 404

        actor = "owner"
        is_owner = True
        if str(data.get("admin_pin") or "").strip():
            # 관리진 PIN — 관리진 모드에서 남의 상점 공지도 고칠 수 있다.
            key = self._pin_key("admin")
            if self._pin_blocked(key):
                return jsonify(error="관리진 PIN을 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
            try:
                self._check_admin_pin(data.get("admin_pin"))
            except ForgeError as exc:
                if exc.status == 403:
                    self._pin_note_failure(key)
                return jsonify(error=exc.message), exc.status
            self._pin_clear(key)
            actor = "관리진"
            is_owner = False
        else:
            try:
                pin = _clean_pin(data.get("pin"), "상점 비밀번호")
            except ForgeError:
                return jsonify(error="상점 비밀번호 또는 관리진 PIN이 필요합니다."), 403
            key = self._pin_key(f"shop:{shop_id}")
            if self._pin_blocked(key):
                return jsonify(error="비밀번호를 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
            if not verify_pin(pin, shop.get("pin_hash", "")):
                self._pin_note_failure(key)
                return jsonify(error="상점 비밀번호가 올바르지 않습니다."), 403
            self._pin_clear(key)

        def run(state):
            current = state["shops"].get(int(shop_id))
            if current is None:
                raise ForgeError("상점을 찾을 수 없습니다.", 404)
            return build_shop_notice(state, current, data, actor)

        def payload():
            return {"detail": shop_detail_payload(copy.deepcopy(self._state()), int(shop_id), owner=is_owner)}

        def after(event):
            return {"message": "상점 공지를 저장했습니다." if (event or {}).get("notice") else "상점 공지를 지웠습니다."}

        return self._run_action(run, success="상점 공지를 저장했습니다.", payload_builder=payload, after=after)

    def api_shop_action(self):
        data, error = self._post_json()
        if error:
            return error
        try:
            shop_id = _to_int(data.get("shop_id"), "상점 번호")
            pin = _clean_pin(data.get("pin"), "상점 비밀번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        key = self._pin_key(f"shop:{shop_id}")
        if self._pin_blocked(key):
            return jsonify(error="비밀번호를 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
        with _STATE_LOCK:
            shop = self._state()["shops"].get(int(shop_id))
        if shop is None:
            return jsonify(error="상점을 찾을 수 없습니다."), 404
        if not verify_pin(pin, shop.get("pin_hash", "")):
            self._pin_note_failure(key)
            return jsonify(error="상점 비밀번호가 올바르지 않습니다."), 403
        self._pin_clear(key)

        action = str(data.get("action") or "")
        if action == "shop_link_discord":
            return self._shop_link_discord(shop_id, data)
        if action == "shop_send_summary_dm":
            return self._shop_summary_dm(shop_id)
        handlers = {
            "slot_open": lambda state, shop: build_slot_open(state, shop, data),
            "slot_close": lambda state, shop: build_slot_close(state, shop, data),
            "slot_reopen": lambda state, shop: build_slot_reopen(state, shop, data),
            "item_add": lambda state, shop: build_item_add(state, shop, data),
            "item_update": lambda state, shop: build_item_update(state, shop, data),
            "item_delete": lambda state, shop: build_item_delete(state, shop, data),
            "shop_close": lambda state, shop: build_shop_state(state, shop, True),
            "shop_delete": lambda state, shop: build_shop_delete(state, shop, "owner"),
            "shop_reopen": lambda state, shop: build_shop_state(state, shop, False),
            "reservation_done": lambda state, shop: build_owner_reservation_event(state, shop, data, True),
            "reservation_cancel": lambda state, shop: build_owner_reservation_event(state, shop, data, False),
            "bank_settings": lambda state, shop: build_bank_settings(state, shop, data),
            "loan_repay": lambda state, shop: build_loan_close(state, shop, data, repay=True, actor="owner"),
            "loan_cancel": lambda state, shop: build_loan_close(state, shop, data, repay=False, actor="owner"),
            "mine_settings": lambda state, shop: build_mine_settings(state, shop, data),
            "mine_ore_add": lambda state, shop: build_mine_ore_add(state, shop, data),
            "mine_ore_update": lambda state, shop: build_mine_ore_update(state, shop, data),
            "mine_order_done": lambda state, shop: build_owner_mine_event(state, shop, data, True),
            "mine_order_cancel": lambda state, shop: build_owner_mine_event(state, shop, data, False),
        }
        handler = handlers.get(action)
        if action == "slot_batch_open":
            return self._shop_batch_action(
                shop_id,
                lambda state, shop: build_slot_batch_open(state, shop, data),
                success=lambda plan: _batch_message(plan),
            )
        if action == "slot_blocks_open":
            return self._shop_batch_action(
                shop_id,
                lambda state, shop: build_slot_blocks_open(state, shop, data),
                success=_blocks_message,
            )
        if action == "slot_copy_week":
            return self._shop_batch_action(
                shop_id,
                lambda state, shop: build_slot_copy_week(state, shop, data),
                success=lambda plan: (
                    f"이번 주 {int(plan.get('source_count') or 0)}개 시간대를 다음 주 같은 요일로 복사했습니다. "
                    + _batch_message(plan)
                ),
            )
        if handler is None:
            return jsonify(error="지원하지 않는 작업입니다."), 400

        kind = order_kind(shop)
        with _STATE_LOCK:
            message = {
                "slot_open": "제작 시간을 열었습니다.",
                "slot_close": "제작 시간을 닫았습니다.",
                "slot_reopen": "제작 시간을 다시 열었습니다. 이제 예약을 받을 수 있습니다.",
                "item_add": "물품을 등록했습니다.",
                "item_update": "물품 정보를 바꿨습니다.",
                "item_delete": "물품을 삭제했습니다.",
                "shop_close": "상점을 닫았습니다. 새 예약을 받지 않습니다.",
                "shop_delete": "상점을 삭제했습니다.",
                "shop_reopen": "상점을 다시 열었습니다.",
                "reservation_done": "예약을 완료 처리했습니다.",
                "reservation_cancel": "예약을 취소했습니다.",
                "bank_settings": "은행 대출 조건을 저장했습니다.",
                "loan_repay": "대출을 상환 완료 처리했습니다.",
                "loan_cancel": "대출을 취소 처리했습니다.",
                "mine_settings": f"{kind['worker']} 안내를 저장했습니다.",
                "mine_ore_add": f"{kind['thing']}을 추가했습니다. 이제 {kind['work']} 의뢰를 받을 수 있어요.",
                "mine_ore_update": f"{kind['thing']} 정보를 바꿨습니다.",
                "mine_order_done": f"의뢰를 {kind['icon']} {kind['work']} 완료 처리했습니다.",
                "mine_order_cancel": f"{kind['work']} 의뢰를 취소했습니다.",
            }[action]

        def run(state):
            current = state["shops"].get(int(shop_id))
            if current is None:
                raise ForgeError("상점을 찾을 수 없습니다.", 404)
            return handler(state, current)

        def payload():
            if action == "shop_delete":
                return None
            return {"detail": shop_detail_payload(copy.deepcopy(self._state()), int(shop_id), owner=True)}

        def after(event):
            """상환 완료 응답에는 그 시점의 원금·이자·총액을, 완료·취소 응답에는 신청 방식에 맞는 말을 담는다."""
            if action in ("mine_order_done", "mine_order_cancel") and isinstance(event, dict):
                with _STATE_LOCK:
                    order = copy.deepcopy(
                        self._state().get("mine_orders", {}).get(int(event.get("id") or 0)) or {}
                    )
                if mine_mode_of(order) == MINE_MODE_BUY:
                    return {"message": "바로 구매를 🛒 구매 완료 처리했습니다." if action == "mine_order_done"
                            else "바로 구매 신청을 취소했습니다."}
                return None
            if action != "loan_repay" or not isinstance(event, dict):
                return None
            return {
                "message": (
                    f"대출을 상환 완료 처리했습니다. (원금 {won_label(event.get('amount'))} · "
                    f"이자 {won_label(event.get('interest'))} · 총 {won_label(event.get('total'))})"
                )
            }

        return self._run_action(run, success=message, payload_builder=payload, after=after)

    # ---------------- 🔔 주인 디스코드 DM 알림 ----------------
    def _shop_link_discord(self, shop_id: int, data: dict):
        """상점 주인 디스코드 연결/변경/해제 — 연결하면 진행 중인 예약 요약 DM 을 한 번 보낸다."""
        try:
            discord_id, discord_name = self._resolve_discord_member(
                data.get("owner_discord_id"), data.get("owner_discord_name")
            )
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status

        def run(state):
            shop = state["shops"].get(int(shop_id))
            if shop is None:
                raise ForgeError("상점을 찾을 수 없습니다.", 404)
            return build_shop_link_discord(state, shop, discord_id, discord_name)

        event = None
        try:
            with _ACTION_LOCK:
                with _STATE_LOCK:
                    event = run(self._state())
                self._call(self._persist(event))
                with _STATE_LOCK:
                    apply_event(self._state(), event)
                    live = copy.deepcopy(self._state())
            detail = shop_detail_payload(live, int(shop_id), owner=True)
            shop_now = live["shops"].get(int(shop_id)) or {}
            pending = pending_reservations(live, int(shop_id))
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except Exception:
            self.app.logger.exception("shop link discord failed")
            return jsonify(error="디스코드 알림 설정을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요."), 503

        if not discord_id:
            return jsonify(
                ok=True,
                message="디스코드 알림 연결을 해제했습니다. 이제 예약 DM이 오지 않습니다.",
                detail=detail,
                dm={"ok": False, "reason": "unlinked"},
            )

        dm = None
        name = str(shop_now.get("owner_discord_name") or "")
        if pending:
            dm = self._dm_owner(shop_now, build_summary_dm_embed(live, shop_now, pending))
            if dm.get("ok"):
                message = f"🔔 @{name} 님으로 디스코드 알림을 연결했습니다. 현재 예약 {len(pending)}건을 요약 DM으로 보냈습니다."
            else:
                message = (
                    f"🔔 @{name} 님으로 디스코드 알림을 연결했습니다. "
                    f"다만 현재 예약 {len(pending)}건 요약 DM은 보내지 못했습니다 "
                    f"({dm.get('message') or '발송 실패'})."
                )
        else:
            message = f"🔔 @{name} 님으로 디스코드 알림을 연결했습니다. 새 예약·취소 때 바로 DM으로 알려 드릴게요."
        return jsonify(ok=True, message=message, detail=detail, dm=dm)

    def _shop_summary_dm(self, shop_id: int):
        """📨 현재 예약 내역을 주인 디스코드로 한 번 더 보낸다."""
        with _STATE_LOCK:
            live = copy.deepcopy(self._state())
        shop = live["shops"].get(int(shop_id))
        if shop is None:
            return jsonify(error="상점을 찾을 수 없습니다."), 404
        detail = shop_detail_payload(live, int(shop_id), owner=True)
        if not str(shop.get("owner_discord_id") or "").strip():
            return jsonify(error="먼저 🔔 디스코드 알림을 연결해 주세요."), 400
        pending = pending_reservations(live, int(shop_id))
        if not pending:
            return jsonify(
                ok=True,
                message="지금은 진행 중인 예약이 없습니다. 보낼 요약이 없어 DM을 보내지 않았습니다.",
                detail=detail,
                dm={"ok": False, "reason": "empty"},
            )
        dm = self._dm_owner(shop, build_summary_dm_embed(live, shop, pending))
        if dm.get("ok"):
            message = f"📨 현재 예약 {len(pending)}건을 디스코드 DM으로 보냈습니다."
        else:
            message = f"예약 {len(pending)}건 요약 DM을 보내지 못했습니다 ({dm.get('message') or '발송 실패'})."
        return jsonify(ok=True, message=message, detail=detail, dm=dm)

    def _resolve_reserver(self, data: dict) -> dict:
        """예약자 디스코드 연결(선택)을 길드원 이름부로 확인한다.

        고르지 않았으면 그대로 둔다. 봇이 잠깐 준비되지 않았거나 이름부를 못 읽어도
        예약 자체는 그대로 받는다(그때는 닉네임 fallback 으로 5분 전 알림을 찾는다).
        """
        raw_id = str(data.get("reserver_discord_id") or "").strip()
        if not raw_id:
            data["reserver_discord_id"] = ""
            data["reserver_discord_name"] = ""
            return data
        try:
            discord_id, discord_name = self._resolve_discord_member(
                raw_id, data.get("reserver_discord_name")
            )
        except ForgeError as exc:
            LOG.warning("예약자 디스코드 연결을 확인하지 못해 닉네임만 저장합니다: %s", exc.message)
            discord_id, discord_name = "", ""
        except Exception:
            LOG.warning("예약자 디스코드 연결을 확인하지 못했습니다.", exc_info=True)
            discord_id, discord_name = "", ""
        data["reserver_discord_id"] = discord_id
        data["reserver_discord_name"] = discord_name
        return data

    def api_reserve(self):
        data, error = self._post_json()
        if error:
            return error
        data = self._resolve_reserver(dict(data))
        try:
            shop_id = _to_int(data.get("shop_id"), "상점 번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status

        def run(state):
            shop = _shop_of(state, shop_id)
            return build_reserve(state, shop, data)

        def payload():
            return shop_detail_payload(copy.deepcopy(self._state()), int(shop_id))

        try:
            with _ACTION_LOCK:
                with _STATE_LOCK:
                    event = run(self._state())
                self._call(self._persist(event))
                with _STATE_LOCK:
                    apply_event(self._state(), event)
                    detail = payload()
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except Exception:
            self.app.logger.exception("reserve failed")
            return jsonify(error="예약을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요."), 503

        if event.get("kind") == "craft":
            message = (
                f"{_short_date(event.get('date'))} {event['start']}~{event['end']} "
                f"({duration_label(int(event.get('minutes') or reservation_minutes(event)))}) 예약이 완료되었습니다."
            )
        else:
            message = f"{data.get('item_name') or '물품'} {event['qty']}개 예약이 완료되었습니다."
        # 예약은 이미 저장됐다 — 주인 DM 이 실패해도 예약 응답은 성공으로 돌린다.
        dm = None
        try:
            with _STATE_LOCK:
                live = copy.deepcopy(self._state())
            shop_now = live["shops"].get(int(shop_id)) or {}
            reservation_now = live["reservations"].get(int(event.get("id") or 0)) or {}
            if str(shop_now.get("owner_discord_id") or "").strip():
                dm = self._dm_owner(shop_now, build_reserve_dm_embed(live, shop_now, reservation_now))
        except Exception:
            self.app.logger.exception("reserve DM notify failed")
            dm = {"ok": False, "reason": "error"}
        return jsonify(ok=True, message=message, detail=detail, dm=dm)

    def _rollback_batch(self, events: List[dict], shop_id: int) -> bool:
        """일괄 예약 저장이 중간에 실패하면 이미 기록한 예약을 ``cancel`` 로그로 되돌린다(재고 복구).

        예약과 같은 모양의 취소 이벤트를 남기므로 FORGE_LOG·메모리 상태가 서로 어긋나지 않는다.
        되돌리기도 실패하면 False — 그때는 이미 기록된 예약만 살아 있고 화면에도 그대로 보인다.
        """
        for event in reversed(events):
            cancel = {
                "v": EVENT_VERSION,
                "action": "cancel",
                "id": int(event["id"]),
                "shop_id": int(shop_id),
                "closed_at": _now_text(),
                "closed_by": "system",
            }
            try:
                self._call(self._persist(cancel))
                with _STATE_LOCK:
                    apply_event(self._state(), cancel)
            except Exception:
                self.app.logger.exception("reserve batch rollback failed")
                return False
        return True

    def api_reserve_batch(self):
        """🛒 장바구니 일괄 예약 — 검증이 모두 통과해야 예약을 기록한다(원자적)."""
        data, error = self._post_json()
        if error:
            return error
        data = self._resolve_reserver(dict(data))
        try:
            shop_id = _to_int(data.get("shop_id"), "상점 번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status

        plan = None
        written: List[dict] = []
        try:
            with _ACTION_LOCK:
                with _STATE_LOCK:
                    shop = _shop_of(self._state(), shop_id)
                    plan = build_reserve_batch(self._state(), shop, data)
                try:
                    for event in plan["events"]:
                        self._call(self._persist(event))
                        with _STATE_LOCK:
                            apply_event(self._state(), event)
                        written.append(event)
                except Exception:
                    self._rollback_batch(written, int(shop_id))
                    raise
                with _STATE_LOCK:
                    detail = shop_detail_payload(copy.deepcopy(self._state()), int(shop_id))
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except Exception:
            self.app.logger.exception("reserve batch failed")
            return jsonify(error="장바구니 예약을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요."), 503

        items = plan.get("items") or []
        total = sum(int(item.get("qty") or 0) for item in items)
        message = f"🛒 {len(items)}종 · 모두 {total}개를 한꺼번에 예약했습니다."
        # 예약은 이미 저장됐다 — 주인 DM 이 실패해도 예약 응답은 성공으로 돌린다.
        # 여러 건이어도 묶음 임베드 한 장만 보낸다.
        dm = None
        try:
            with _STATE_LOCK:
                live = copy.deepcopy(self._state())
            shop_now = live["shops"].get(int(shop_id)) or {}
            if str(shop_now.get("owner_discord_id") or "").strip():
                dm = self._dm_owner(shop_now, build_batch_reserve_dm_embed(shop_now, plan))
        except Exception:
            self.app.logger.exception("reserve batch DM notify failed")
            dm = {"ok": False, "reason": "error"}
        return jsonify(
            ok=True,
            message=message,
            detail=detail,
            dm=dm,
            batch={
                "shop_id": int(shop_id),
                "count": len(items),
                "total": total,
                "items": items,
                "reservations": [int(event["id"]) for event in plan["events"]],
            },
        )

    def api_cancel(self):
        """예약자 본인 취소 — 예약할 때 정한 4자리 PIN 으로 확인한다."""
        data, error = self._post_json()
        if error:
            return error
        try:
            reservation_id = _to_int(data.get("id"), "예약 번호")
            pin = _clean_pin(data.get("pin"), "취소용 PIN", 4, 4)
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        key = self._pin_key(f"res:{reservation_id}")
        if self._pin_blocked(key):
            return jsonify(error="PIN을 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
        with _STATE_LOCK:
            reservation = self._state()["reservations"].get(int(reservation_id))
        if reservation is None:
            return jsonify(error="예약을 찾을 수 없습니다."), 404
        if reservation.get("status") != "active":
            return jsonify(error="이미 취소·완료된 예약입니다."), 409
        if not verify_pin(pin, reservation.get("cancel_hash", "")):
            self._pin_note_failure(key)
            return jsonify(error="취소용 PIN이 올바르지 않습니다."), 403
        self._pin_clear(key)

        def run(state):
            current = state["reservations"].get(int(reservation_id))
            if current is None or current.get("status") != "active":
                raise ForgeError("이미 취소·완료된 예약입니다.", 409)
            return {
                "v": EVENT_VERSION,
                "action": "cancel",
                "id": int(current["id"]),
                "shop_id": int(current.get("shop_id") or 0),
                "closed_at": _now_text(),
                "closed_by": "guest",
            }

        def after(event):
            """예약자 본인 취소 — 상점 주인에게 취소 DM (실패해도 취소는 그대로 성공)."""
            with _STATE_LOCK:
                live = copy.deepcopy(self._state())
            shop = live["shops"].get(int(event.get("shop_id") or 0)) or {}
            if not str(shop.get("owner_discord_id") or "").strip():
                return {}
            reservation = live["reservations"].get(int(event.get("id") or 0)) or {}
            reservation["closed_by"] = "guest"
            return {"dm": self._dm_owner(shop, build_cancel_dm_embed(live, shop, reservation))}

        return self._run_action(run, success="예약을 취소했습니다.", after=after)

    # ---------------- 🏦 은행(대출) ----------------
    def api_bank_loan(self):
        """대출 신청 — 닉네임 · 빌릴 금액(원) · 메모 · 취소용 4자리 PIN."""
        data, error = self._post_json()
        if error:
            return error
        try:
            shop_id = _to_int(data.get("shop_id"), "상점 번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status

        def run(state):
            shop = _shop_of(state, shop_id)
            return build_loan_apply(state, shop, data)

        def payload():
            return shop_detail_payload(copy.deepcopy(self._state()), int(shop_id))

        try:
            with _ACTION_LOCK:
                with _STATE_LOCK:
                    event = run(self._state())
                self._call(self._persist(event))
                with _STATE_LOCK:
                    apply_event(self._state(), event)
                    detail = payload()
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except Exception:
            self.app.logger.exception("bank loan apply failed")
            return jsonify(error="대출 신청을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요."), 503

        message = (
            f"{event['user_name']} 님의 {won_label(event['amount'])} 대출 신청을 접수했습니다. "
            f"({bank_terms_label(event)})"
        )
        # 대출은 이미 저장됐다 — 주인 DM 이 실패해도 응답은 성공으로 돌린다.
        dm = None
        try:
            with _STATE_LOCK:
                live = copy.deepcopy(self._state())
            shop_now = live["shops"].get(int(shop_id)) or {}
            loan_now = live["loans"].get(int(event.get("id") or 0)) or {}
            if str(shop_now.get("owner_discord_id") or "").strip():
                dm = self._dm_owner(shop_now, build_loan_dm_embed(live, shop_now, loan_now, kind="apply"))
        except Exception:
            self.app.logger.exception("bank loan DM notify failed")
            dm = {"ok": False, "reason": "error"}
        return jsonify(ok=True, message=message, detail=detail, dm=dm)

    def api_bank_cancel(self):
        """대출 신청자 본인 취소 — 무이자 기간 안에서만, 신청할 때 정한 4자리 PIN 으로."""
        data, error = self._post_json()
        if error:
            return error
        try:
            loan_id = _to_int(data.get("id"), "대출 번호")
            pin = _clean_pin(data.get("pin"), "취소용 PIN", 4, 4)
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        key = self._pin_key(f"loan:{loan_id}")
        if self._pin_blocked(key):
            return jsonify(error="PIN을 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
        with _STATE_LOCK:
            loan = copy.deepcopy(self._state().setdefault("loans", {}).get(int(loan_id)))
        if loan is None:
            return jsonify(error="대출을 찾을 수 없습니다."), 404
        if loan.get("status") != "active":
            return jsonify(error="이미 상환·취소된 대출입니다."), 409
        try:
            build_guest_loan_cancel(loan)
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        if not verify_pin(pin, loan.get("cancel_hash", "")):
            self._pin_note_failure(key)
            return jsonify(error="취소용 PIN이 올바르지 않습니다."), 403
        self._pin_clear(key)

        def run(state):
            current = state.setdefault("loans", {}).get(int(loan_id))
            if current is None or current.get("status") != "active":
                raise ForgeError("이미 상환·취소된 대출입니다.", 409)
            return build_guest_loan_cancel(current)

        def payload():
            return {"detail": shop_detail_payload(copy.deepcopy(self._state()), int(loan.get("shop_id") or 0))}

        def after(event):
            """대출 취소 — 은행 주인에게 취소 DM (실패해도 취소는 그대로 성공)."""
            with _STATE_LOCK:
                live = copy.deepcopy(self._state())
            shop = live["shops"].get(int(event.get("shop_id") or 0)) or {}
            if not str(shop.get("owner_discord_id") or "").strip():
                return {}
            loan_now = live["loans"].get(int(event.get("id") or 0)) or {}
            return {"dm": self._dm_owner(shop, build_loan_dm_embed(live, shop, loan_now, kind="cancel"))}

        return self._run_action(run, success="대출 신청을 취소했습니다.", payload_builder=payload, after=after)

    # ---------------- ⛏️ 광부(광물 채광 의뢰) ----------------
    def api_mine_order(self):
        """채광 의뢰·바로 구매 신청 — 광물 · 수량 · 닉네임 · 메모 · 취소용 4자리 PIN, mode 로 방식 구분."""
        data, error = self._post_json()
        if error:
            return error
        try:
            shop_id = _to_int(data.get("shop_id"), "상점 번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status

        def run(state):
            shop = _shop_of(state, shop_id)
            return build_mine_order_create(state, shop, data)

        try:
            with _ACTION_LOCK:
                with _STATE_LOCK:
                    event = run(self._state())
                self._call(self._persist(event))
                with _STATE_LOCK:
                    apply_event(self._state(), event)
                    detail = shop_detail_payload(copy.deepcopy(self._state()), int(shop_id))
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except Exception:
            self.app.logger.exception("mine order create failed")
            return jsonify(error="의뢰를 저장하지 못했습니다. 잠시 후 다시 시도해 주세요."), 503

        kind = order_kind(detail.get("shop"))
        if event.get("mode") == MINE_MODE_BUY:
            message = (
                f"{event['ore_name']} · {int(event['qty']):,}개 바로 구매(경매장 시가) 신청을 접수했습니다. "
                f"가격은 경매장 시가 기준으로 정산되고, {kind['worker_ga']} 구매 완료를 누르면 표시가 바뀝니다."
            )
        else:
            message = (
                f"{event['ore_name']} · 여명 {int(event['qty']):,}개 {kind['work']} 의뢰를 접수했습니다. "
                f"{kind['worker_ga']} {kind['verb']} {kind['work']} 완료를 누르면 표시가 바뀝니다."
            )
        # 의뢰는 이미 저장됐다 — 주인 DM 이 실패해도 응답은 성공으로 돌린다.
        dm = None
        try:
            with _STATE_LOCK:
                live = copy.deepcopy(self._state())
            shop_now = live["shops"].get(int(shop_id)) or {}
            order_now = live.get("mine_orders", {}).get(int(event.get("id") or 0)) or {}
            if str(shop_now.get("owner_discord_id") or "").strip():
                dm = self._dm_owner(shop_now, build_mine_order_dm_embed(live, shop_now, order_now, kind="apply"))
        except Exception:
            self.app.logger.exception("mine order DM notify failed")
            dm = {"ok": False, "reason": "error"}
        return jsonify(ok=True, message=message, detail=detail, dm=dm)

    def api_mine_cancel(self):
        """의뢰자 본인 취소 — 신청할 때 정한 4자리 PIN 으로."""
        data, error = self._post_json()
        if error:
            return error
        try:
            order_id = _to_int(data.get("id"), "의뢰 번호")
            pin = _clean_pin(data.get("pin"), "취소용 PIN", 4, 4)
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        key = self._pin_key(f"mine:{order_id}")
        if self._pin_blocked(key):
            return jsonify(error="PIN을 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
        with _STATE_LOCK:
            order = copy.deepcopy(self._state().setdefault("mine_orders", {}).get(int(order_id)))
            kind = order_kind(self._state()["shops"].get(int((order or {}).get("shop_id") or 0)))
        if order is None:
            return jsonify(error="의뢰를 찾을 수 없습니다."), 404
        if order.get("status") != "active":
            return jsonify(error="이미 처리된 의뢰입니다."), 409
        if not verify_pin(pin, order.get("cancel_hash", "")):
            self._pin_note_failure(key)
            return jsonify(error="취소용 PIN이 올바르지 않습니다."), 403
        self._pin_clear(key)

        def run(state):
            current = state.setdefault("mine_orders", {}).get(int(order_id))
            if current is None or current.get("status") != "active":
                raise ForgeError("이미 처리된 의뢰입니다.", 409)
            return build_guest_mine_cancel(current)

        def payload():
            return {"detail": shop_detail_payload(copy.deepcopy(self._state()), int(order.get("shop_id") or 0))}

        def after(event):
            """의뢰 취소 — 광부 주인에게 취소 DM (실패해도 취소는 그대로 성공)."""
            with _STATE_LOCK:
                live = copy.deepcopy(self._state())
            shop = live["shops"].get(int(event.get("shop_id") or 0)) or {}
            if not str(shop.get("owner_discord_id") or "").strip():
                return {}
            order_now = live.get("mine_orders", {}).get(int(event.get("id") or 0)) or {}
            return {"dm": self._dm_owner(shop, build_mine_order_dm_embed(live, shop, order_now, kind="cancel"))}

        success = ("바로 구매 신청을 취소했습니다." if mine_mode_of(order) == MINE_MODE_BUY
                   else f"{kind['work']} 의뢰를 취소했습니다.")
        return self._run_action(run, success=success, payload_builder=payload, after=after)

    # ---------------- 💬 공개 건의함 (익명) ----------------
    def api_suggestions(self):
        """건의 목록 — 누구나 본다(PIN 해시는 빼고, 최신순)."""
        with _STATE_LOCK:
            data = suggestion_list_payload(copy.deepcopy(self._state()))
        return jsonify(data)

    def api_suggestion(self):
        """건의 남기기 — 닉네임·로그인 받지 않고 늘 '익명'. 삭제용 4자리 PIN 은 선택."""
        data, error = self._post_json()
        if error:
            return error

        def run(state):
            return build_suggestion_create(state, data)

        def payload():
            return suggestion_list_payload(copy.deepcopy(self._state()))

        return self._run_action(
            run,
            success="건의를 남겼습니다. 관리진이 확인하면 이 카드에 상태와 답변이 표시됩니다.",
            payload_builder=payload,
        )

    def api_suggestion_delete(self):
        """내가 남긴 건의 삭제 — 남길 때 정한 4자리 PIN 으로 확인한다."""
        data, error = self._post_json()
        if error:
            return error
        try:
            suggestion_id = _to_int(data.get("id"), "건의 번호")
            pin = _clean_pin(data.get("pin"), "삭제용 PIN", 4, 4)
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        key = self._pin_key(f"sug:{suggestion_id}")
        if self._pin_blocked(key):
            return jsonify(error="PIN을 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
        with _STATE_LOCK:
            item = copy.deepcopy((self._state().get("suggestions") or {}).get(int(suggestion_id)))
        if item is None:
            return jsonify(error="건의를 찾을 수 없습니다."), 404
        if not str(item.get("pin_hash") or ""):
            return jsonify(error="이 건의는 PIN 없이 남겨서 스스로 삭제할 수 없습니다. 관리진에게 알려 주세요."), 403
        if not verify_pin(pin, item.get("pin_hash", "")):
            self._pin_note_failure(key)
            return jsonify(error="삭제용 PIN이 올바르지 않습니다."), 403
        self._pin_clear(key)

        def run(state):
            return build_suggestion_delete(state, suggestion_id, "guest")

        def payload():
            return suggestion_list_payload(copy.deepcopy(self._state()))

        return self._run_action(run, success="건의를 삭제했습니다.", payload_builder=payload)

    def api_admin(self):
        data, error = self._post_json()
        if error:
            return error
        action = str(data.get("action") or "")
        if action == "set_pin" and not self.admin_pin_source()["source"]:
            # 아직 PIN 이 하나도 없을 때만 사이트에서 처음 PIN 을 정할 수 있다.
            return self._admin_set_pin(data)
        key = self._pin_key("admin")
        if self._pin_blocked(key):
            return jsonify(error="관리진 PIN을 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
        try:
            self._check_admin_pin(data.get("pin"))
        except ForgeError as exc:
            if exc.status == 403:
                self._pin_note_failure(key)
            return jsonify(error=exc.message), exc.status
        self._pin_clear(key)

        if action == "verify":
            return jsonify(ok=True)
        if action == "notice":
            return self._admin_notice(data)
        if action == "set_pin":
            return self._admin_set_pin(data)
        if action == "ledger_done":
            return self._admin_ledger_done(data)
        if action == "tax_roster":
            return self._admin_tax_roster(data)
        if action == "shop_delete":
            return self._admin_shop_delete(data)
        if action == "suggestion_update":
            return self._admin_suggestion_update(data)
        if action == "suggestion_delete":
            return self._admin_suggestion_delete(data)
        if action == "shop_pin":
            return self._admin_shop_pin(data)
        if action == "cal_create":
            return self._admin_cal_create(data)
        if action == "cal_delete":
            return self._admin_cal_delete(data)
        if action == "cal_rule_create":
            return self._admin_cal_rule_create(data)
        if action == "cal_rule_delete":
            return self._admin_cal_rule_delete(data)
        if action == "resync":
            try:
                result = self._call(self._resync_payload())
            except Exception:
                self.app.logger.exception("guild resync failed")
                return jsonify(error="다시 동기화하지 못했습니다."), 503
            return jsonify(ok=True, resync=result)
        if action == "diagnose":
            try:
                info = self._call(self._diagnose_payload())
            except BotNotReady as exc:
                return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
            except Exception:
                self.app.logger.exception("guild diagnose failed")
                return jsonify(error="진단에 실패했습니다."), 503
            return jsonify(ok=True, diagnose=info)
        return jsonify(error="지원하지 않는 관리진 작업입니다."), 400

    def _admin_set_pin(self, data):
        try:
            new_pin = _clean_pin(data.get("new_pin"), "새 관리진 PIN")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status

        def run(state):
            return build_settings(state, {}, "관리진", admin_pin_hash=hash_pin(new_pin))

        return self._run_action(
            run,
            success="관리진 PIN을 저장했습니다. 다음부터는 이 PIN으로 열어 주세요.",
            payload_builder=lambda: {
                "settings": self._public_settings(),
                "admin": {"configured": True, "source": "SITE", "needs_setup": False},
            },
        )

    def _admin_notice(self, data):
        actor = "관리진"

        def run(state):
            return build_settings(state, data, actor)

        return self._run_action(
            run,
            success="공지 문구를 저장했습니다.",
            payload_builder=lambda: {"settings": self._public_settings()},
        )

    # ---------------- 📅 길드 일정 ----------------
    async def _calendar_discord(self) -> dict:
        """디스코드 쪽 데이터(휴가자·내전/파티 모집). 봇이 아직 준비 전이면 빈 값."""
        guild = await self._guild()
        directory = await self._member_directory()
        names = {row["id"]: row["display_name"] for row in directory}
        return {
            "guild_id": int(getattr(guild, "id", 0) or 0),
            "vacations": self._vacation_rows(guild, names),
            "recruits": self.b.get("RECRUITS") or {},
        }

    def _calendar_body(self, month=None) -> dict:
        try:
            extra = self._call(self._calendar_discord())
            discord_ok = True
        except Exception:
            extra = {"guild_id": 0, "vacations": [], "recruits": {}}
            discord_ok = False
        with _STATE_LOCK:
            state = copy.deepcopy(self._state())
        body = calendar_payload(
            state, month=month, vacations=extra["vacations"],
            recruits=extra["recruits"], guild_id=extra["guild_id"],
        )
        body["discord"] = discord_ok
        return body

    def api_calendar(self):
        """`/guild/api/calendar?month=YYYY-MM` — 달력 한 달치(앞뒤 주 포함)."""
        try:
            return jsonify(self._calendar_body(request.args.get("month")))
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status

    def api_calendar_join(self):
        """참가/대기 신청 — 닉네임 + 취소용 4자리 PIN."""
        data, error = self._post_json()
        if error:
            return error
        month = str(data.get("month") or "") or None

        def run(state):
            return build_cal_join(state, data)

        def payload():
            return {"calendar": self._calendar_body(month)}

        return self._run_action(run, success="참가 신청했습니다.", payload_builder=payload)

    def api_calendar_leave(self):
        """참가 취소 — 신청할 때 정한 4자리 PIN 으로 확인한다."""
        data, error = self._post_json()
        if error:
            return error
        event_id = str(data.get("id") or "").strip()[:40]
        if not event_id:
            return jsonify(error="일정 번호가 올바르지 않습니다."), 400
        key = self._pin_key(f"cal:{event_id}")
        if self._pin_blocked(key):
            return jsonify(error="PIN을 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
        with _STATE_LOCK:
            try:
                build_cal_leave(copy.deepcopy(self._state()), data)
            except ForgeError as exc:
                if exc.status == 403:
                    self._pin_note_failure(key)
                return jsonify(error=exc.message), exc.status
        self._pin_clear(key)
        month = str(data.get("month") or "") or None

        def run(state):
            return build_cal_leave(state, data)

        def payload():
            return {"calendar": self._calendar_body(month)}

        return self._run_action(run, success="참가를 취소했습니다.", payload_builder=payload)

    def _admin_cal_create(self, data):
        month = str(data.get("month") or "") or None

        def run(state):
            return build_cal_create(state, data)

        def payload():
            return {"calendar": self._calendar_body(month)}

        weeks = str(data.get("repeat_weeks") or "1")
        success = "일정을 만들었습니다." if weeks in ("", "1") else f"일정 {weeks}개를 매주 반복으로 만들었습니다."
        return self._run_action(run, success=success, payload_builder=payload)

    def _admin_cal_rule_create(self, data):
        month = str(data.get("month") or "") or None

        def run(state):
            return build_cal_rule_create(state, data)

        def payload():
            return {"calendar": self._calendar_body(month)}

        return self._run_action(run, success="요일 반복 일정을 만들었습니다.", payload_builder=payload)

    def _admin_cal_rule_delete(self, data):
        month = str(data.get("month") or "") or None
        scope_all = str(data.get("scope") or "one") == "all"

        def run(state):
            return build_cal_rule_delete(state, data)

        def payload():
            return {"calendar": self._calendar_body(month)}

        success = "반복 일정을 통째로 지웠습니다." if scope_all else "이 날 일정만 뺐습니다."
        return self._run_action(run, success=success, payload_builder=payload)

    def _admin_cal_delete(self, data):
        month = str(data.get("month") or "") or None

        def run(state):
            return build_cal_delete(state, data)

        def payload():
            return {"calendar": self._calendar_body(month)}

        return self._run_action(run, success="일정을 삭제했습니다.", payload_builder=payload)

    def _admin_suggestion_update(self, data):
        """관리진 응대 — 건의 상태(접수됨/확인 중/반영 완료/보류)와 답변을 저장한다."""
        def run(state):
            return build_suggestion_update(state, data, "관리진")

        def payload():
            return suggestion_list_payload(copy.deepcopy(self._state()))

        return self._run_action(
            run,
            success="건의 상태·답변을 저장했습니다.",
            payload_builder=payload,
        )

    def _admin_suggestion_delete(self, data):
        try:
            suggestion_id = _to_int(data.get("id"), "건의 번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status

        def run(state):
            return build_suggestion_delete(state, suggestion_id, "관리진")

        def payload():
            return suggestion_list_payload(copy.deepcopy(self._state()))

        return self._run_action(run, success="건의를 삭제했습니다.", payload_builder=payload)

    def _admin_shop_delete(self, data):
        try:
            shop_id = _to_int(data.get("shop_id"), "상점 번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status

        def run(state):
            shop = state["shops"].get(shop_id)
            if shop is None:
                raise ForgeError("상점을 찾을 수 없습니다.", 404)
            return build_shop_delete(state, shop, "admin")

        return self._run_action(run, success="상점을 삭제했습니다.")

    def _admin_shop_pin(self, data):
        """📌 상점 목록 맨 위 고정 / 고정 해제 (관리진 PIN)."""
        try:
            shop_id = _to_int(data.get("shop_id"), "상점 번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        raw = data.get("pinned")
        if isinstance(raw, str):
            pinned = raw.strip().lower() in ("1", "true", "on", "yes", "y")
        else:
            pinned = bool(raw)

        def run(state):
            shop = state["shops"].get(shop_id)
            if shop is None:
                raise ForgeError("상점을 찾을 수 없습니다.", 404)
            return build_shop_pin(state, shop, pinned, "관리진")

        return self._run_action(
            run,
            success="상점을 목록 맨 위에 고정했습니다." if pinned else "상점 고정을 해제했습니다.",
            payload_builder=lambda: {
                "shop": shop_detail_payload(copy.deepcopy(self._state()), shop_id)["shop"],
            },
        )

    async def _save_tax_roster(self, base_gold, merchant_qty, members) -> dict:
        guild = await self._guild()
        state = (self.b.get("TAX_STATES") or {}).get(guild.id)
        log_tax = self.b.get("log_tax_action")
        if state is None or not callable(log_tax):
            raise BotNotReady("세금 기록을 아직 불러오는 중입니다. 잠시 후 다시 시도해 주세요.")
        week = guild_tax.week_of(now_kst())
        for event in guild_tax.plan_roster(state, week, base_gold, merchant_qty, members):
            log_tax(guild, event["action"], event)
        return await self._tax_payload(week)

    def _admin_tax_roster(self, data):
        """기본 목표 골드(`base_gold`)·포션상인 농작물 수량(`merchant_qty`)과, 고친 사람(`members`)의 반값·담당 작물·수량을 저장한다."""
        try:
            with _ACTION_LOCK:
                tax = self._call(self._save_tax_roster(data.get("base_gold"), data.get("merchant_qty"), data.get("members")))
        except guild_tax.TaxError as exc:
            return jsonify(error=str(exc)), 400
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except Exception:
            self.app.logger.exception("tax roster save failed")
            return jsonify(error="세금 설정을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요."), 503
        return jsonify(ok=True, message="세금 설정을 저장했습니다. 이번 주부터 적용됩니다.", tax=tax)

    def _admin_ledger_done(self, data):
        try:
            record_id = _to_int(data.get("id"), "장부 번호")
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        try:
            with _ACTION_LOCK:
                result = self._call(self._ledger_done(record_id, "관리진"))
        except ForgeError as exc:
            return jsonify(error=exc.message), exc.status
        except BotNotReady as exc:
            return jsonify(error=str(exc) or "디스코드 봇이 아직 준비되지 않았습니다."), 503
        except Exception:
            self.app.logger.exception("ledger done failed: #%s", record_id)
            return jsonify(error="장부를 처리하지 못했습니다. 잠시 후 다시 시도해 주세요."), 503
        return jsonify(ok=True, message=f"장부 #{record_id}번을 상환 완료 처리했습니다.", ledger=result)

    def api_ledger_done(self):
        """`/guild/api/ledger/done` — 관리진 PIN + 장부 번호."""
        data, error = self._post_json()
        if error:
            return error
        key = self._pin_key("admin")
        if self._pin_blocked(key):
            return jsonify(error="관리진 PIN을 너무 여러 번 틀렸습니다. 잠시 후 다시 시도해 주세요."), 429
        try:
            self._check_admin_pin(data.get("pin") if data.get("pin") is not None else data.get("admin_pin"))
        except ForgeError as exc:
            if exc.status == 403:
                self._pin_note_failure(key)
            return jsonify(error=exc.message), exc.status
        self._pin_clear(key)
        return self._admin_ledger_done(data)


def init_guild_web(app, bot, bot_globals, *, runner=None, testing: bool = False) -> Optional[GuildWeb]:
    """봇의 Flask 앱에 /guild 사이트를 붙인다. 어떤 경우에도 예외로 봇을 죽이지 않는다."""
    if "guild_index" in app.view_functions:
        return None
    try:
        return GuildWeb(app, bot, bot_globals, runner=runner, testing=testing)
    except Exception:
        LOG.exception("길드 웹사이트(/guild) 마운트에 실패했습니다. 봇은 계속 동작합니다.")
        return None
