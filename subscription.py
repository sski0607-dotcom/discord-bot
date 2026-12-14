"""MOMO server-level subscription plans and feature entitlements.

FREE is the only released plan in this version. STANDARD and PREMIUM are
defined for future rollout, but effective_plan() intentionally falls back
to FREE until those plans are marked as released.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

PLAN_ORDER = ("free", "standard", "premium")

PLAN_INFO = {
    "free": {
        "name": "FREE",
        "label": "무료",
        "release_status": "available",
        "description": "Discord 안에서 길드 운영에 필요한 기본 기능을 제공합니다.",
    },
    "standard": {
        "name": "STANDARD",
        "label": "스탠다드",
        "release_status": "coming_soon",
        "description": "관리자 웹 대시보드와 상점·예약 등 웹 운영 기능을 제공합니다.",
    },
    "premium": {
        "name": "PREMIUM",
        "label": "프리미엄",
        "release_status": "coming_soon",
        "description": "은행·대출, 광물·나무 의뢰 등 고급 경제 기능을 제공합니다.",
    },
}

# Feature identifiers are stable API keys. UI labels can change without
# changing stored subscription data or permission checks.
FEATURE_CATALOG = {
    # FREE: current Discord bot functionality
    "bot.verification": "가입 인증 및 신청서",
    "bot.welcome": "가입 환영 및 승급 DM",
    "bot.roles": "역할·무기·직업 선택",
    "bot.voice_rooms": "임시 통화방",
    "bot.voice_tracking": "통화 시간 집계 및 출결",
    "bot.voice_goals": "주간 목표·예외·휴가 관리",
    "bot.member_counter": "서버 인원수 채널",
    "bot.logs": "서버·통화·채팅 관리 로그",
    "bot.weekly_report": "주간 결산",
    "bot.tickets": "문의 티켓",
    "bot.recruitment": "내전·파티 모집",
    "bot.warnings": "경고 관리",
    "bot.probation": "수습생 등록·연장·승급",
    "bot.ledger": "Discord 대여 장부",
    "bot.notices": "공지·미확인 확인",
    "bot.utilities": "밥 추천·날씨·사다리 등 편의 명령어",
    "bot.settings": "서버별 설정 센터",

    # STANDARD: web management and basic guild website
    "web.admin_dashboard": "관리자 웹 대시보드",
    "web.guild_site": "길드원 웹사이트",
    "web.shop": "상점 및 물품 판매",
    "web.reservations": "제작·물품 예약",
    "web.suggestions": "익명 건의함",
    "web.vacation": "웹 휴가 현황",
    "web.ledger": "웹 대여 장부",
    "web.schedule": "상점 운영 일정 관리",
    "web.notifications": "상점 주인 알림",

    # PREMIUM: advanced economy and order workflows
    "web.bank": "은행·대출",
    "web.mining": "광물·나무 의뢰",
    "web.market_buy": "경매장 시가 기준 바로 구매",
    "web.batch_schedule": "주간 일정 일괄 등록",

    # Planned, not currently assigned to any plan
    "web.analytics": "운영 통계 및 분석 (추후 개발)",
}

FREE_FEATURES = frozenset({
    "bot.verification",
    "bot.welcome",
    "bot.roles",
    "bot.voice_rooms",
    "bot.voice_tracking",
    "bot.voice_goals",
    "bot.member_counter",
    "bot.logs",
    "bot.weekly_report",
    "bot.tickets",
    "bot.recruitment",
    "bot.warnings",
    "bot.probation",
    "bot.ledger",
    "bot.notices",
    "bot.utilities",
    "bot.settings",
})

STANDARD_FEATURES = frozenset({
    "web.admin_dashboard",
    "web.guild_site",
    "web.shop",
    "web.reservations",
    "web.suggestions",
    "web.vacation",
    "web.ledger",
    "web.schedule",
    "web.notifications",
})

PREMIUM_FEATURES = frozenset({
    "web.bank",
    "web.mining",
    "web.market_buy",
    "web.batch_schedule",
})

PLAN_FEATURES = {
    "free": FREE_FEATURES,
    "standard": STANDARD_FEATURES,
    "premium": PREMIUM_FEATURES,
}

# Do not switch these flags on until the paid product and billing workflow
# have been tested and publicly announced.
RELEASED_PLANS = frozenset({"free"})


def normalize_plan(plan: Any) -> str:
    value = str(plan or "free").strip().lower()
    return value if value in PLAN_INFO else "free"


def get_plan_features(plan: Any) -> frozenset[str]:
    """Return inherited features for a plan, including lower tiers."""
    selected = normalize_plan(plan)
    result = set(FREE_FEATURES)
    if selected in ("standard", "premium"):
        result.update(STANDARD_FEATURES)
    if selected == "premium":
        result.update(PREMIUM_FEATURES)
    return frozenset(result)


def has_feature(plan: Any, feature_key: str) -> bool:
    return str(feature_key) in get_plan_features(plan)


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def effective_plan(subscription: Mapping[str, Any] | None, *, now: datetime | None = None) -> str:
    """Resolve the effective plan; inactive/expired/unreleased paid plans fall back to FREE."""
    if not isinstance(subscription, Mapping):
        return "free"

    plan = normalize_plan(subscription.get("plan_key", subscription.get("plan", "free")))
    status = str(subscription.get("status") or "active").lower()
    if status not in {"active", "trialing"}:
        return "free"
    if plan not in RELEASED_PLANS:
        return "free"

    raw_expiry = subscription.get("expires_at")
    expiry = _parse_datetime(raw_expiry)
    if raw_expiry and expiry is None:
        # 잘못된 만료일은 유료 권한을 열어 주지 않도록 안전하게 FREE 처리한다.
        return "free"
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    else:
        current = current.astimezone(timezone.utc)
    if expiry and expiry <= current:
        return "free"
    return plan


def feature_labels(plan: Any) -> list[str]:
    return [
        FEATURE_CATALOG[key]
        for key in sorted(get_plan_features(plan))
        if key in FEATURE_CATALOG
    ]


def plan_status_label(plan: Any) -> str:
    info = PLAN_INFO[normalize_plan(plan)]
    return "출시 중" if info["release_status"] == "available" else "출시 준비 중"
