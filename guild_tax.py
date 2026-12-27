"""💰 마을 세금 계산 — 봇 명령어(commands/tax.py)와 길드 사이트(guild_web.py)가 함께 쓴다.

디스코드·Flask 를 모르는 순수 계산만 둔다. 상태는 TAX_LOG 기록을 처음부터 적용해 만든다.

- 한 주는 월요일(KST)에 시작하고, 신고는 주(`week`, 월요일 날짜)에 묶인다.
- 대상은 `/설정` 에서 고른 역할을 가진 멤버다. 역할이 바뀔 때마다 들어오고 나간 기록을 남긴다.
- 목표 골드는 모두 같은 '기본 목표'이고, 사람마다 '반값'(기본의 50%)을 고를 수 있다.
- 대상·목표는 바뀐 주와 함께 남겨서, 나중에 바꿔도 지난주 결과는 그대로다.
- 휴가 일수만큼 그 주 목표 골드를 1/7 씩 깎고, 7일 모두 휴가면 골드는 0 이다. 반값은 먼저 반으로 나눈 뒤 깎는다.
  작물은 휴가여도 깎지 않는다.
- 승인된(`approved`) 신고만 납부로 더한다.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List

DEFAULT_GOLD = 1_200_000
MAX_GOLD = 10_000_000_000
MAX_QTY = 1_000_000
WEEKS_SHOWN = 8

STATUS_ORDER = {"none": 0, "partial": 1, "pending": 2, "done": 3, "vacation": 4}


class TaxError(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 입력 오류."""


def new_state() -> dict:
    # base: {week: 기본 목표 골드}
    # members: {user_id: {week: {"name", "crop", "qty", "half", "out"(대상에서 빠짐)}}}
    # vacations: {user_id: {휴가인 날짜 "YYYY-MM-DD", ...}}
    return {"base": {}, "members": {}, "vacations": {}, "records": {}, "next_id": 1}


def _at_week(versions: dict, week: str) -> Any:
    """그 주에 적용되는 값 — week 이전(같은 주 포함)에 마지막으로 바뀐 것."""
    weeks = [value for value in versions if value <= week]
    return versions[max(weeks)] if weeks else None


def week_of(when: datetime) -> str:
    return (when - timedelta(days=when.weekday())).strftime("%Y-%m-%d")


def previous_week(week: str) -> str:
    return (datetime.strptime(week, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")


def parse_gold(value: Any) -> int:
    """'1,200,000' · '120만' · '1.5만 골드' → 골드(정수)."""
    text = re.sub(r"[\s,]", "", str(value if value is not None else ""))
    match = re.fullmatch(r"(\d{1,12}(?:\.\d{1,4})?)(만|억)?(?:골드|골|원|[gG])?", text)
    if not match:
        raise TaxError("골드는 600000, 600,000, 60만 처럼 적어 주세요.")
    digits, _, fraction = match.group(1).partition(".")
    unit = {"만": 10_000, "억": 100_000_000}.get(match.group(2), 1)
    scale = 10 ** len(fraction)
    amount, rest = divmod(int(digits + fraction) * unit, scale)
    if rest:
        raise TaxError("골드는 1골드 단위까지만 적을 수 있어요.")
    if amount > MAX_GOLD:
        raise TaxError("골드가 너무 커요. 숫자를 다시 확인해 주세요.")
    return amount


def parse_qty(value: Any) -> int:
    text = re.sub(r"[\s,]", "", str(value if value is not None else ""))
    match = re.fullmatch(r"(\d{1,9})개?", text)
    if not match or int(match.group(1)) > MAX_QTY:
        raise TaxError("작물 수량은 12 처럼 숫자로 적어 주세요.")
    return int(match.group(1))


def format_gold(amount: int) -> str:
    return f"{int(amount):,}"


def _clean(value: Any, limit: int, label: str) -> str:
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    if len(text) > limit:
        raise TaxError(f"{label}은(는) {limit}자까지 적을 수 있어요.")
    return text


def plan_roster(state: dict, week: str, base_gold: Any, members: Any) -> List[dict]:
    """사이트에서 고친 내용 → 새로 남길 TAX_LOG 기록. 하나라도 잘못되면 TaxError.

    members 는 고친 사람만 [{id, half, crop, qty}]. 작물을 비우면 '미정'이고 수량은 0 이다.
    """
    if not isinstance(members, list):
        raise TaxError("명단 형식이 올바르지 않아요.")
    roster = roster_for(state, week)
    events: List[dict] = []
    gold = parse_gold(base_gold)
    if not gold:
        raise TaxError("기본 목표 골드를 적어 주세요.")
    if gold != base_gold_for(state, week):
        events.append({"action": "base_gold", "gold": gold, "week": week})
    for row in members:
        info = roster.get(str(row.get("id"))) if isinstance(row, dict) else None
        if info is None:
            raise TaxError("그사이 세금 대상이 바뀌었어요. 새로고침한 뒤 다시 고쳐 주세요.")
        try:
            crop = _clean(row.get("crop"), 20, "작물")
            qty = parse_qty(row.get("qty")) if crop else 0
            if crop and not qty:
                raise TaxError("작물을 정했으면 수량도 1개 이상 적어 주세요.")
        except TaxError as exc:
            raise TaxError(f"{info['name']}: {exc}") from None
        change = {"crop": crop, "qty": qty, "half": row.get("half") is True}
        if any(info[field] != value for field, value in change.items()):
            events.append({"action": "member_set", "user_id": info["user_id"], "name": info["name"],
                           **change, "week": week})
    return events


def plan_sync(state: dict, week: str, holders: Dict[str, str]) -> List[dict]:
    """지금 역할을 가진 사람 {user_id: 이름} 과 대상을 비교해, 들어오고 나간 기록을 만든다."""
    roster = roster_for(state, week)
    events = [{"action": "member_join", "user_id": user_id, "name": name, "week": week}
              for user_id, name in holders.items() if roster.get(user_id, {}).get("name") != name]
    events += [{"action": "member_remove", "user_id": user_id, "week": week}
               for user_id in roster if user_id not in holders]
    return events


def _days_after(vacation: set, today: str, start: str, until: str) -> set:
    """오늘 이전에 이미 쉰 날은 남기고, 오늘부터는 지금 등록된 휴가(start~until, 없으면 빈 값)로 바꾼다."""
    days = {day for day in vacation if day < today}
    if start and until:
        first, last = (datetime.strptime(value, "%Y-%m-%d") for value in (start, until))
        days |= {(first + timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range((last - first).days + 1)}
    return days


def plan_vacations(state: dict, today: str, vacations: Dict[str, tuple]) -> List[dict]:
    """세금 대상의 지금 휴가 {user_id: (start, until)} 와 기록을 비교해, 달라진 사람의 기록을 만든다."""
    events = []
    for user_id, (start, until) in vacations.items():
        before = state["vacations"].get(user_id, set())
        if _days_after(before, today, start, until) != before:
            events.append({"action": "vacation", "user_id": user_id, "today": today, "start": start, "until": until})
    return events


def vacation_days(state: dict, week: str, user_id: str) -> int:
    end = (datetime.strptime(week, "%Y-%m-%d") + timedelta(days=6)).strftime("%Y-%m-%d")
    return sum(1 for day in state["vacations"].get(user_id, ()) if week <= day <= end)


def _after_vacation(amount: int, days: int, unit: int) -> int:
    """휴가 days 일을 뺀 몫. unit 단위로 반올림하고, 하루라도 활동하면 최소 1 unit 은 남긴다."""
    if not days or not amount:
        return amount
    if days >= 7:
        return 0
    return max(unit, (amount * (7 - days) * 2 + 7 * unit) // (14 * unit) * unit)


def apply_event(state: dict, event: dict) -> None:
    """TAX_LOG 기록 한 건을 상태에 적용한다. 모르는 기록은 건너뛴다."""
    action = event.get("action")
    if action == "base_gold":
        state["base"][str(event["week"])] = int(event["gold"])
    elif action in ("member_join", "member_set", "member_remove"):
        versions = state["members"].setdefault(str(event["user_id"]), {})
        # 역할을 잃었다가 다시 받아도 예전 작물·반값을 이어서 쓰도록, 빠질 때도 값을 남겨 둔다.
        latest = versions[max(versions)] if versions else {"name": "", "crop": "", "qty": 0, "half": False}
        info = {**latest, "out": action == "member_remove"}
        if action != "member_remove":
            info["name"] = str(event["name"])
        if action == "member_set":
            info.update(crop=str(event["crop"]), qty=int(event["qty"]), half=bool(event["half"]))
        versions[str(event["week"])] = info
    elif action == "vacation":
        user_id = str(event["user_id"])
        state["vacations"][user_id] = _days_after(
            state["vacations"].get(user_id, set()), str(event["today"]), str(event["start"]), str(event["until"]))
    elif action == "report":
        record_id = int(event["id"])
        state["records"][record_id] = {
            "id": record_id,
            "name": str(event["name"]),
            "user_id": str(event.get("user_id") or ""),
            "gold": int(event.get("gold") or 0),
            "qty": int(event.get("qty") or 0),
            "crop": str(event.get("crop") or ""),
            "week": str(event["week"]),
            "memo": str(event.get("memo") or ""),
            "date": str(event.get("date") or ""),
            "status": "pending",
            "by": "",
            "by_date": "",
        }
        state["next_id"] = max(state["next_id"], record_id + 1)
    elif action in ("approve", "reject", "cancel"):
        record = state["records"].get(int(event["id"]))
        if record is not None:
            record["status"] = {"approve": "approved", "reject": "rejected", "cancel": "canceled"}[action]
            record["by"] = str(event.get("by") or "")
            record["by_date"] = str(event.get("date") or "")


def build_state(events: List[dict]) -> dict:
    state = new_state()
    for event in events:
        try:
            apply_event(state, event)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return state


def base_gold_for(state: dict, week: str) -> int:
    return _at_week(state["base"], week) or DEFAULT_GOLD


def roster_for(state: dict, week: str) -> Dict[str, dict]:
    """그 주의 세금 대상 {user_id: {user_id, name, crop, qty, half, vacation, gold}}.

    gold 는 반값과 휴가를 반영한 그 주 목표다.
    """
    base = base_gold_for(state, week)
    roster = {}
    for user_id, versions in state["members"].items():
        info = _at_week(versions, week)
        if info and not info["out"]:
            days = vacation_days(state, week, user_id)
            gold = base // 2 if info["half"] else base
            roster[user_id] = {
                "user_id": user_id, "name": info["name"], "crop": info["crop"], "qty": info["qty"],
                "half": info["half"], "vacation": days,
                # 만 골드 단위로 떨어지는 목표는 깎은 뒤에도 만 골드 단위로 맞춘다.
                "gold": _after_vacation(gold, days, 1 if gold % 10_000 else 10_000),
            }
    return roster


def member_rows(state: dict, week: str) -> List[dict]:
    """그 주의 사람별 현황 — 안 낸 사람이 먼저 온다."""
    roster = roster_for(state, week)
    totals: Dict[str, dict] = {}
    for record in state["records"].values():
        if record["week"] != week or record["status"] not in ("approved", "pending"):
            continue
        total = totals.setdefault(record["user_id"], {
            "gold": 0, "qty": 0, "pending_gold": 0, "pending_qty": 0, "pending": 0, "last_date": "",
        })
        # 담당 작물이 도중에 바뀌면, 예전 작물로 낸 수량은 새 작물 목표에 더하지 않는다.
        same_crop = record["crop"] == roster.get(record["user_id"], {}).get("crop")
        qty = record["qty"] if same_crop else 0
        if record["status"] == "approved":
            total["gold"] += record["gold"]
            total["qty"] += qty
            total["last_date"] = max(total["last_date"], record["date"])
        else:
            total["pending_gold"] += record["gold"]
            total["pending_qty"] += qty
            total["pending"] += 1

    rows = []
    for key, info in roster.items():
        total = totals.get(key) or {}
        gold, qty = total.get("gold", 0), total.get("qty", 0)
        gold_left, qty_left = max(0, info["gold"] - gold), max(0, info["qty"] - qty)
        if info["vacation"] >= 7 and not info["qty"]:
            status = "vacation"
        elif not gold_left and not qty_left:
            status = "done"
        elif total.get("pending"):
            status = "pending"
        elif gold or qty:
            status = "partial"
        else:
            status = "none"
        rows.append({
            "id": key, "name": info["name"], "crop": info["crop"], "half": info["half"],
            "vacation": info["vacation"],
            "gold_goal": info["gold"], "gold_paid": gold, "gold_left": gold_left,
            "qty_goal": info["qty"], "qty_paid": qty, "qty_left": qty_left,
            "pending_gold": total.get("pending_gold", 0), "pending_qty": total.get("pending_qty", 0),
            "last_date": total.get("last_date", ""), "status": status,
        })
    rows.sort(key=lambda row: (STATUS_ORDER[row["status"]], row["name"].casefold()))
    return rows


def pending_records(state: dict) -> List[dict]:
    return sorted((r for r in state["records"].values() if r["status"] == "pending"), key=lambda r: r["id"])


def available_weeks(state: dict, current_week: str) -> List[str]:
    """화면에서 고를 수 있는 주 — 이번 주부터 명단이 처음 생긴 주까지, 최대 WEEKS_SHOWN 개."""
    starts = [week for versions in state["members"].values() for week in versions]
    first = min(starts, default=current_week)
    weeks = [current_week]
    while len(weeks) < WEEKS_SHOWN and previous_week(weeks[-1]) >= first:
        weeks.append(previous_week(weeks[-1]))
    return weeks


def week_payload(state: dict, week: str, current_week: str) -> dict:
    """사이트에 내려보내는 한 주치 현황."""
    rows = member_rows(state, week)
    counts = {status: sum(1 for row in rows if row["status"] == status) for status in STATUS_ORDER}
    return {
        "week": week,
        "current_week": current_week,
        "weeks": available_weeks(state, current_week),
        "summary": {
            "total": len(rows) - counts["vacation"], **counts,
            "gold_paid": sum(row["gold_paid"] for row in rows),
            "gold_goal": sum(row["gold_goal"] for row in rows),
            "qty_paid": sum(row["qty_paid"] for row in rows),
            "qty_goal": sum(row["qty_goal"] for row in rows),
        },
        "base_gold": base_gold_for(state, week),
        "members": rows,
    }
