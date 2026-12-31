"""쨈미나이 마을 세금 카테고리: 채널에 올려 두는 버튼 패널과 그 모달·헬퍼. 슬래시 명령어는 관리진·포션상인용 `/포션지급` 하나입니다.

채널에 올려 둔 세금 패널의 버튼으로 마을원이 신고하고, 관리진이 승인 버튼을 눌러야 납부로 더해집니다.
대상 역할과 패널·승인 채널은 `/설정 → 운영·기능 → 세금 패널`, 목표·반값·담당 작물은 길드 사이트의 세금 탭에서 정합니다.
계산은 guild_tax.py 에 있습니다.
"""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

import guild_tax

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from features.database import (  # noqa: F401
        fetch_database_from_channel,
        log_tax_action,
    )

__all__ = [
    'TAX_PANEL_SETTING_KEY',
    'TAX_REVIEW_SETTING_KEY',
    'TaxPanelView',
    'TaxReportModal',
    'TaxReviewView',
    'TaxUndoView',
    'TaxCancelView',
    'PotionView',
    'PotionPanelView',
    'POTION_PANEL_SETTING_KEY',
    'deploy_potion_panel',
    'refresh_potion_panel',
    'check_tax_potions',
    'deploy_tax_panel',
    'TAX_ROLE_SETTING_KEY',
    'TAX_MERCHANT_ROLE_SETTING_KEY',
    'sync_tax_members',
]

TAX_PANEL_SETTING_KEY = "tax_panel"  # {"channel_id", "message_id"}
POTION_PANEL_SETTING_KEY = "tax_potion_panel"  # {"channel_id", "message_id"}
TAX_REVIEW_SETTING_KEY = "tax_review_channel_id"
TAX_ROLE_SETTING_KEY = "tax_role_ids"
TAX_MERCHANT_ROLE_SETTING_KEY = "tax_merchant_role_ids"  # 골드 없이 농작물만 내는 포션상인
TAX_FOOTER_PREFIX = "TAX_ID:"
TAX_STATUS_LABELS = {"none": "⬜ 미제출", "partial": "🟡 일부 제출", "pending": "⏳ 승인 대기", "done": "✅ 완료",
                     "vacation": "🏖️ 휴가 (면제)"}
TAX_RECORD_LABELS = {"approved": "이미 승인된", "rejected": "이미 반려된", "canceled": "이미 취소된"}
TAX_NOT_TARGET = "❌ 세금 대상이 아니라서 신고할 것이 없습니다."
TAX_EXEMPT = "🏖️ 7일 모두 휴가인 주라 세금이 면제입니다. 신고하지 않으셔도 됩니다."
TAX_NOT_VACATION_REASONS = ("관리진", "운영진", "스태프")  # 휴가가 아니라 관리진 통화 면제로 등록된 기록
POTION_DENIED = "❌ **관리진**과 **포션상인**만 사용할 수 있습니다."
TAX_NO_PING = discord.AllowedMentions.none()


# =====================================================================
# 기능 코드: 세금 패널·신고 모달·승인 버튼
# =====================================================================

async def _tax_state(guild) -> dict:
    if guild.id not in TAX_STATES:
        await fetch_database_from_channel(guild)
    return TAX_STATES.setdefault(guild.id, guild_tax.new_state())


def sync_tax_members(guild) -> int:
    """지금 세금 역할이나 포션상인 역할을 가진 멤버와 그 사람들의 휴가로 대상·목표를 맞춘다. 바뀐 기록 수를 돌려준다.

    둘 다 가졌으면 포션상인으로 본다.

    기록을 아직 못 읽었거나 고른 역할을 서버에서 찾을 수 없으면, 모두를 빼 버리지 않도록 아무것도 하지 않는다.
    """
    state = TAX_STATES.get(guild.id)
    role_ids = _configured_role_ids(guild.id, TAX_ROLE_SETTING_KEY)
    merchant_ids = _configured_role_ids(guild.id, TAX_MERCHANT_ROLE_SETTING_KEY)
    if state is None or any(ids and not any(guild.get_role(role_id) for role_id in ids) for ids in (role_ids, merchant_ids)):
        return 0
    holders = {}
    for member in guild.members if role_ids or merchant_ids else ():
        if member.bot:
            continue
        merchant = any(role.id in merchant_ids for role in member.roles)
        if merchant or any(role.id in role_ids for role in member.roles):
            name = re.sub(r"^\s*[\[【][^\]】]*[\]】]\s*", "", member.display_name).strip()
            holders[str(member.id)] = (name or member.display_name, merchant)
    events = guild_tax.plan_sync(state, _tax_week(), holders)
    vacations = {}
    for user_id in holders:
        info = VOICE_EXEMPTIONS.get(guild.id, {}).get(user_id) or {}
        staff = any(word in str(info.get("reason") or "") for word in TAX_NOT_VACATION_REASONS)
        period = None if staff else parse_exempt_period(info)
        vacations[user_id] = tuple(day.isoformat() for day in period) if period else ("", "")
    events += guild_tax.plan_vacations(state, datetime.now(KST).strftime("%Y-%m-%d"), vacations)
    for event in events:
        log_tax_action(guild, event["action"], event)
    return len(events)


def _tax_now() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M")


def _tax_week() -> str:
    return guild_tax.week_of(datetime.now(KST))


def _tax_week_label(week: str) -> str:
    start = datetime.strptime(week, "%Y-%m-%d")
    end = start + timedelta(days=6)
    return f"{start.month}/{start.day}(목) ~ {end.month}/{end.day}(수)"


def _tax_info(state: dict, week: str, user_id) -> Optional[dict]:
    """신고할 수 있는 사람의 그 주 목표. 지금 역할이 없거나 그 주에 대상이 아니었으면 None."""
    key = str(user_id)
    if key not in guild_tax.roster_for(state, _tax_week()):
        return None
    return guild_tax.roster_for(state, week).get(key)


def _tax_amount_text(gold: int, qty: int, crop: str) -> str:
    parts = []
    if gold:
        parts.append(f"{guild_tax.format_gold(gold)} 골드")
    if qty:
        parts.append(f"{crop or '농작물'} {qty:,}개")
    return " · ".join(parts) or "없음"


def _potion_received(row: dict) -> str:
    return f"받은 포션 {row['potion_given']}셋 · 남은 포션 **{max(0, row['potion_sets'] - row['potion_given'])}셋**"


def _tax_left_text(row: dict) -> str:
    return f"남은 {_tax_amount_text(row['gold_left'], row['qty_left'], row['crop'])}"


def _tax_member_embed(state: dict, user_id: str, week: str) -> discord.Embed:
    row = next(r for r in guild_tax.member_rows(state, week) if r["id"] == user_id)
    embed = discord.Embed(title=f"💰 {row['name']} 님의 세금", description=_tax_week_label(week), color=MOMO_THEME_COLOR)
    embed.add_field(name="상태", value=TAX_STATUS_LABELS[row["status"]], inline=False)
    if row["vacation"]:
        embed.add_field(name="휴가", value=f"🏖️ 이번 주 {row['vacation']}일", inline=False)
    exempt = row["status"] == "vacation"  # 7일 모두 휴가면 보여 줄 목표가 없다
    if row["merchant"]:
        embed.add_field(name="종류", value="🧪 포션상인 (농작물만)")
    elif not exempt:
        embed.add_field(name="세금 (반값)" if row["half"] else "세금", value=f"{row['gold_paid']:,} / {row['gold_goal']:,} 골드\n남은 세금 **{row['gold_left']:,}**")
    if not exempt:
        embed.add_field(name=row["crop"] or "농작물", value=(
            f"{row['qty_paid']:,} / {row['qty_goal']:,}개\n남은 수량 **{row['qty_left']:,}**" if row["qty_goal"] else "미정"))
    if not exempt and not row["merchant"]:
        embed.add_field(name="받을 최상급 포션", value=f"**{row['potion_sets']} / {row['potion_goal']}셋**\n{_potion_received(row)}"
                        + ("" if row["status"] == "done" else "\n골드와 작물을 다 내면 받습니다."))
    history = [r for r in state["records"].values()
               if r["week"] == week and r["user_id"] == user_id and r["status"] in ("approved", "pending")]
    if history:
        embed.add_field(name="신고 내역", inline=False, value="\n".join(
            f"{'✅' if r['status'] == 'approved' else '⏳'} `#{r['id']}` "
            f"{_tax_amount_text(r['gold'], r['qty'], r['crop'])} (`{r['date']}`)" for r in history[-10:]))
    return embed


def _tax_all_embed(state: dict, week: str) -> discord.Embed:
    rows = guild_tax.member_rows(state, week)
    if not rows:
        return discord.Embed(title="💰 마을 세금 현황", color=MOMO_THEME_COLOR,
                             description="아직 세금 대상이 없습니다. 관리진이 `/설정 → 운영·기능 → 세금 패널` 에서 대상 역할을 고를 수 있습니다.")
    done = sum(1 for row in rows if row["status"] == "done")
    embed = discord.Embed(
        title="💰 마을 세금 현황", color=MOMO_THEME_COLOR,
        description=f"{_tax_week_label(week)}\n완료 **{done} / {sum(1 for r in rows if r['status'] != 'vacation')}명** · "
                    f"걷힌 세금 **{sum(r['gold_paid'] for r in rows):,}** / {sum(r['gold_goal'] for r in rows):,} 골드")
    # 임베드 하나의 글자 수 한도(6000자)를 넘지 않도록 앞에서부터 담을 수 있는 만큼만 보여 준다.
    budget = 5000
    hidden = 0
    for status in ("none", "partial", "pending", "done", "vacation"):
        lines = []
        for row in (r for r in rows if r["status"] == status):
            line = discord.utils.escape_markdown(row["name"])
            if status in ("partial", "pending"):
                line += f" · {_tax_left_text(row)}"
            if row["vacation"] and status != "vacation":
                line += f" · 🏖️ {row['vacation']}일"
            if len(line) + 1 > budget:
                hidden += 1
                continue
            budget -= len(line) + 1
            lines.append(line)
        count = sum(1 for r in rows if r["status"] == status)
        add_chunked_fields(embed, f"{TAX_STATUS_LABELS[status]} {count}명", lines)
    if hidden:
        embed.set_footer(text=f"{hidden}명은 길드 사이트에서 볼 수 있습니다.")
    return embed


async def _tax_error(interaction: discord.Interaction, where: str):
    await send_error_log(interaction.guild, where, traceback.format_exc())
    await interaction.followup.send("❌ 세금 기록을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)


async def _tax_dm(guild, record: dict, text: str):
    """신고한 사람에게 결과를 알린다. DM 을 막아 둔 사람은 조용히 넘어간다."""
    member = guild.get_member(int(record["user_id"])) if record["user_id"].isdigit() else None
    if member is None:
        return
    try:
        await member.send(text)
    except discord.HTTPException:
        pass


async def _tax_submit(interaction: discord.Interaction, info: dict, week: str, gold: int, qty: int, memo: str):
    """신고 한 건을 저장하고 승인 채널에 올린다. interaction 은 이미 defer 된 상태여야 한다."""
    guild = interaction.guild
    raw = get_guild_setting(guild.id, TAX_REVIEW_SETTING_KEY)
    channel = guild.get_channel(int(raw)) if raw else interaction.channel
    if channel is None:
        await interaction.followup.send("❌ 세금 승인 채널을 찾을 수 없습니다. 관리진에게 알려 주세요.", ephemeral=True)
        return
    state = await _tax_state(guild)
    record_id = state["next_id"]
    try:
        log_tax_action(guild, "report", {
            "id": record_id, "name": info["name"], "user_id": info["user_id"], "crop": info["crop"],
            "gold": gold, "qty": qty, "week": week, "memo": memo, "date": _tax_now(),
        })
    except Exception:
        await _tax_error(interaction, "세금 신고 저장")
        return

    embed = discord.Embed(title=f"⏳ 세금 신고 #{record_id}", color=MOMO_THEME_COLOR,
                          description=f"{interaction.user.mention} 님이 신고했습니다. 관리진이 승인하면 납부로 기록됩니다.")
    embed.add_field(name="마을원", value=discord.utils.escape_markdown(info["name"]), inline=True)
    embed.add_field(name="신고 내용", value=f"**{_tax_amount_text(gold, qty, info['crop'])}**", inline=True)
    embed.add_field(name="정산 주", value=_tax_week_label(week), inline=True)
    if memo:
        embed.add_field(name="메모", value=memo, inline=False)
    embed.set_footer(text=f"{TAX_FOOTER_PREFIX}{record_id}")
    try:
        await channel.send(embed=embed, view=TaxReviewView(), allowed_mentions=TAX_NO_PING)
    except discord.HTTPException:
        # 승인 버튼을 못 올리면 아무도 승인할 수 없으므로 신고를 되돌린다.
        log_tax_action(guild, "cancel", {"id": record_id, "by": "쨈미나이", "date": _tax_now()})
        await send_error_log(guild, "세금 승인 메시지 전송", traceback.format_exc())
        await interaction.followup.send("❌ 승인 채널에 글을 올리지 못해 신고하지 못했습니다. 관리진에게 알려 주세요.", ephemeral=True)
        return
    await interaction.followup.send(
        f"✅ 세금 신고 `#{record_id}` ({_tax_amount_text(gold, qty, info['crop'])}) 를 올렸습니다. "
        "관리진이 승인하면 반영됩니다.", ephemeral=True)


class TaxReportModal(discord.ui.Modal):
    def __init__(self, info: dict, week: str):
        super().__init__(title="세금 납부 신고", timeout=600)
        self.week = week
        self.gold = self.qty = None
        self.memo = discord.ui.TextInput(label="메모 (선택)", required=False, max_length=200)
        if not info["merchant"]:  # 포션상인은 농작물만 낸다
            self.gold = discord.ui.TextInput(label="낸 골드", placeholder="예: 1200000 또는 60만", required=False, max_length=20)
            self.add_item(self.gold)
        if info["qty"]:  # 담당 작물이 미정이면 골드만 받는다
            self.qty = discord.ui.TextInput(label=f"낸 {info['crop'] or '농작물'} 개수", placeholder=f"예: {info['qty']}",
                                            required=False, max_length=10)
            self.add_item(self.qty)
        self.add_item(self.memo)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            gold = guild_tax.parse_gold(self.gold.value) if self.gold is not None and self.gold.value.strip() else 0
            qty = guild_tax.parse_qty(self.qty.value) if self.qty is not None and self.qty.value.strip() else 0
            if not gold and not qty:
                raise guild_tax.TaxError("낸 것을 하나 이상 적어 주세요.")
        except guild_tax.TaxError as exc:
            await interaction.followup.send(f"❌ {exc}", ephemeral=True)
            return
        state = await _tax_state(interaction.guild)
        info = _tax_info(state, self.week, interaction.user.id)
        if info is None:
            await interaction.followup.send(TAX_NOT_TARGET, ephemeral=True)
            return
        if info["vacation"] >= 7:
            await interaction.followup.send(TAX_EXEMPT, ephemeral=True)
            return
        if (gold and info["merchant"]) or (qty and not info["qty"]):
            await interaction.followup.send("❌ 그사이 세금 종류가 바뀌었습니다. 버튼을 다시 눌러 주세요.", ephemeral=True)
            return
        await _tax_submit(interaction, info, self.week, gold, qty, self.memo.value.strip())


class TaxPanelView(discord.ui.View):
    """채널에 올려 두는 세금 패널. 재시작해도 custom_id 로 계속 동작한다."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="납부 신고", emoji="💰", style=discord.ButtonStyle.success, custom_id="btn_tax_report")
    async def report(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._open_report(interaction, _tax_week())

    @discord.ui.button(label="내 현황", emoji="🙋", style=discord.ButtonStyle.primary, custom_id="btn_tax_mine")
    async def mine(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild, week = interaction.guild, _tax_week()
        state = await _tax_state(guild)
        info = _tax_info(state, week, interaction.user.id)
        if info is None:
            await interaction.followup.send(TAX_NOT_TARGET, ephemeral=True)
            return
        view = TaxCancelView(guild.id, interaction.user.id)
        kwargs = {"view": view} if view.children else {}
        await interaction.followup.send(embed=_tax_member_embed(state, info["user_id"], week), ephemeral=True, **kwargs)

    @discord.ui.button(label="전체 현황", emoji="📋", style=discord.ButtonStyle.secondary, custom_id="btn_tax_all")
    async def everyone(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        state = await _tax_state(interaction.guild)
        await interaction.followup.send(embed=_tax_all_embed(state, _tax_week()), ephemeral=True)

    @discord.ui.button(label="지난주 몫 신고", emoji="⏪", style=discord.ButtonStyle.secondary, custom_id="btn_tax_report_last")
    async def report_last(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._open_report(interaction, guild_tax.previous_week(_tax_week()))

    @staticmethod
    async def _open_report(interaction: discord.Interaction, week: str):
        # 입력창은 첫 응답으로만 열 수 있어서, 기록을 아직 못 읽었으면 잠시 뒤에 다시 눌러 달라고 한다.
        state = TAX_STATES.get(interaction.guild.id)
        if state is None:
            await interaction.response.send_message("⏳ 기록을 불러오는 중입니다. 잠시 후 다시 눌러 주세요.", ephemeral=True)
            await _tax_state(interaction.guild)
            return
        info = _tax_info(state, week, interaction.user.id)
        if info is None:
            late = week != _tax_week() and _tax_info(state, _tax_week(), interaction.user.id) is not None
            await interaction.response.send_message(
                "❌ 지난주에는 세금 대상이 아니었습니다." if late else TAX_NOT_TARGET, ephemeral=True)
            return
        if info["vacation"] >= 7:
            await interaction.response.send_message(TAX_EXEMPT, ephemeral=True)
            return
        await interaction.response.send_modal(TaxReportModal(info, week))


class TaxCancelSelect(discord.ui.Select):
    def __init__(self, records: List[dict]):
        super().__init__(placeholder="승인 전 신고 취소하기", options=[
            discord.SelectOption(label=f"#{r['id']} · {_tax_amount_text(r['gold'], r['qty'], r['crop'])}"[:100],
                                 description=r["date"], value=str(r["id"])) for r in records[-25:]])

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        guild, record_id = interaction.guild, int(self.values[0])
        record = (await _tax_state(guild))["records"].get(record_id)
        if record is None or record["status"] != "pending" or record["user_id"] != str(interaction.user.id):
            text = f"⚠️ `#{record_id}` 는 이미 처리된 신고입니다."
        else:
            try:
                log_tax_action(guild, "cancel", {"id": record_id, "by": interaction.user.display_name, "date": _tax_now()})
            except Exception:
                await _tax_error(interaction, "세금 신고 취소")
                return
            text = f"🗑️ 세금 신고 `#{record_id}` 를 취소했습니다."
        await interaction.edit_original_response(content=text, embed=None, view=None)


class TaxCancelView(discord.ui.View):
    """'내 현황' 아래에 붙는, 본인의 승인 전 신고 취소 메뉴."""

    def __init__(self, guild_id: int, user_id: int):
        super().__init__(timeout=600)
        records = [r for r in guild_tax.pending_records(TAX_STATES[guild_id]) if r["user_id"] == str(user_id)]
        if records:
            self.add_item(TaxCancelSelect(records))


def _potion_embed(state: dict, week: str, section_limit: int = 1700) -> discord.Embed:
    """그 주 골드와 작물을 다 내서 포션을 받을 사람과, 준 것으로 표시한 포션."""
    rows = guild_tax.member_rows(state, week)
    waiting = [r for r in rows if r["potion_sets"] > r["potion_given"]]
    given = [r for r in rows if r["potion_given"] and r["potion_sets"] <= r["potion_given"]]
    unpaid = [r for r in rows if not r["potion_sets"] and not r["potion_given"] and r["potion_goal"]]

    def name(row):
        return discord.utils.escape_markdown(row["name"])

    def capped(lines):  # 임베드 하나의 글자 수 한도(6000자)를 세 칸이 나눠 쓴다
        shown, budget = [], section_limit
        for line in lines:
            budget -= len(line) + 1
            if budget < 0:
                return shown + [f"외 {len(lines) - len(shown)}명"]
            shown.append(line)
        return shown

    embed = discord.Embed(
        title="🧪 세금 포션 지급 현황" if week == _tax_week() else "🧪 지난주 세금 포션 지급 현황", color=MOMO_THEME_COLOR,
        description=f"{_tax_week_label(week)}\n지급 완료 **{len(given)}명** · 아직 줘야 할 포션 "
                    f"**{sum(r['potion_sets'] - r['potion_given'] for r in waiting)}셋** ({len(waiting)}명)\n"
                    "골드와 작물을 모두 내고 승인된 사람만 받습니다.")
    if waiting:
        add_chunked_fields(embed, f"⏳ 아직 못 받은 사람 {len(waiting)}명", capped([
            f"{name(r)} · **{r['potion_sets'] - r['potion_given']}셋**"
            + (f" (이미 {r['potion_given']}셋 받음)" if r["potion_given"] else "") for r in waiting]))
    if given:
        log = state["potions"][week]
        add_chunked_fields(embed, f"✅ 받은 사람 {len(given)}명", capped([
            f"{name(r)} · {r['potion_given']}셋 ({log[r['id']]['date'][5:]}, {discord.utils.escape_markdown(log[r['id']]['by'])})"
            for r in given]))
    if unpaid:
        add_chunked_fields(embed, f"⬜ 골드나 작물을 아직 다 안 낸 사람 {len(unpaid)}명", capped([
            f"{name(r)} · {_tax_left_text(r)}" for r in unpaid]))
    return embed


def _my_potion_embed(state: dict, user_id: str) -> discord.Embed:
    """누른 사람이 이번 주와 지난주에 받은 포션과 남은 포션."""
    week = _tax_week()
    embed = discord.Embed(title="🧪 내 세금 포션", color=MOMO_THEME_COLOR)
    for label, item in (("이번 주", week), ("지난주", guild_tax.previous_week(week))):
        row = next((r for r in guild_tax.member_rows(state, item) if r["id"] == user_id), None)
        if row is None or row["merchant"]:
            text = "세금 대상이 아니라 받을 포션이 없습니다."
        elif row["status"] == "vacation":
            text = "7일 모두 휴가라 세금이 면제이고 포션도 없습니다."
        else:
            text = f"받을 포션 {row['potion_sets']}셋\n" if row["status"] == "done" else (
                f"골드와 작물을 다 내면 {row['potion_goal']}셋을 받습니다. {_tax_left_text(row)}\n")
            text += _potion_received(row)
            if row["potion_given"]:
                text += f"\n마지막 지급 {state['potions'][item][user_id]['date']}"
        embed.add_field(name=f"{label} · {_tax_week_label(item)}", value=text, inline=False)
    return embed


def _can_give_potions(interaction: discord.Interaction) -> bool:
    """포션은 포션상인(연금술사)도 나눠 주므로, 관리진과 `/설정` 에서 고른 포션상인 역할이 지급을 표시할 수 있다."""
    role_ids = _configured_role_ids(interaction.guild.id, TAX_MERCHANT_ROLE_SETTING_KEY)
    return is_admin_or_mod(interaction) or any(role.id in role_ids for role in interaction.user.roles)


def _potion_waiting(state: dict, week: str) -> bool:
    return any(r["potion_sets"] > r["potion_given"] for r in guild_tax.member_rows(state, week))


def _potion_first_week(state: dict) -> str:
    """먼저 보여 줄 주. 마감 뒤에 나눠 주므로, 지난주에 못 준 포션이 남았으면 지난주부터 보여 준다."""
    week = _tax_week()
    last = guild_tax.previous_week(week)
    return last if _potion_waiting(state, last) else week


class PotionSelect(discord.ui.Select):
    """포션을 준 사람을 고르거나(give), 잘못 표시한 사람을 되돌린다."""

    def __init__(self, rows: List[dict], week: str, give: bool):
        self.week, self.give = week, give
        # 화면에 보인 셋 수를 값에 담아, 고르는 사이 승인이 더 나도 실제로 준 만큼만 기록한다.
        options = [discord.SelectOption(
            label=row["name"][:100], value=f"{row['id']}:{row['potion_sets'] if give else 0}",
            description=f"{row['potion_sets'] - row['potion_given']}셋 주기" if give else f"{row['potion_given']}셋 받음",
        ) for row in rows[:25]]
        super().__init__(placeholder="포션을 준 사람 고르기 (여러 명 가능)" if give else "잘못 표시한 사람 되돌리기",
                         min_values=1, max_values=len(options), options=options)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        if not _can_give_potions(interaction):
            await interaction.followup.send(POTION_DENIED, ephemeral=True)
            return
        state = await _tax_state(interaction.guild)
        try:
            for value in self.values:
                user_id, sets = value.split(":")
                log_tax_action(interaction.guild, "potion", {
                    "user_id": user_id, "sets": int(sets), "week": self.week,
                    "by": interaction.user.display_name, "date": _tax_now()})
        except Exception:
            await _tax_error(interaction, "포션 지급 기록")
            return
        await interaction.edit_original_response(embed=_potion_embed(state, self.week), view=PotionView(state, self.week))
        await refresh_potion_panel(interaction.guild)


class PotionView(discord.ui.View):
    def __init__(self, state: dict, week: str):
        super().__init__(timeout=600)
        rows = guild_tax.member_rows(state, week)
        waiting = [r for r in rows if r["potion_sets"] > r["potion_given"]]
        given = [r for r in rows if r["potion_given"]]
        if waiting:
            self.add_item(PotionSelect(waiting, week, True))
        if given:
            self.add_item(PotionSelect(given, week, False))
        self.week = week
        self.switch.label = "지난주 보기" if week == _tax_week() else "이번 주 보기"

    @discord.ui.button(label="지난주 보기", emoji="📅", style=discord.ButtonStyle.secondary, row=4)
    async def switch(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        state = await _tax_state(interaction.guild)
        week = guild_tax.previous_week(_tax_week()) if self.week == _tax_week() else _tax_week()
        await interaction.edit_original_response(embed=_potion_embed(state, week), view=PotionView(state, week))


@bot.tree.command(name="포션지급", description="[관리진·포션상인 전용] 세금 포션을 누가 받았는지 확인하고, 준 사람을 표시합니다.")
@app_commands.guild_only()
async def check_tax_potions(interaction: discord.Interaction):
    await _open_potions(interaction)


async def _open_potions(interaction: discord.Interaction):
    """지급 표시 메뉴를 누른 사람에게만 보여 준다."""
    if not _can_give_potions(interaction):
        await interaction.response.send_message(POTION_DENIED, ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    state = await _tax_state(interaction.guild)
    week = _potion_first_week(state)
    await interaction.followup.send(embed=_potion_embed(state, week), view=PotionView(state, week), ephemeral=True)


class PotionPanelView(discord.ui.View):
    """채널에 계속 떠 있는 포션 지급 현황. 재시작해도 custom_id 로 계속 동작한다."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="지급 표시 (관리진·포션상인)", emoji="🧪", style=discord.ButtonStyle.success, custom_id="btn_tax_potion_mark")
    async def mark(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _open_potions(interaction)

    @discord.ui.button(label="내 포션", emoji="🙋", style=discord.ButtonStyle.primary, custom_id="btn_tax_potion_mine")
    async def mine(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        state = await _tax_state(interaction.guild)
        await interaction.followup.send(embed=_my_potion_embed(state, str(interaction.user.id)), ephemeral=True)


POTION_PANEL_SHOWN: Dict[int, list] = {}  # {guild_id: 패널에 마지막으로 보여 준 내용}


def _potion_panel_embeds(state: dict) -> List[discord.Embed]:
    """이번 주와 지난주 현황. 지난주에 못 준 포션이 있으면 지난주가 위로 오고, 다 줬으면 아래에 남는다."""
    week = _tax_week()
    last = guild_tax.previous_week(week)
    weeks = [week]
    if any(row["potion_goal"] or row["potion_given"] for row in guild_tax.member_rows(state, last)):
        weeks = [last, week] if _potion_waiting(state, last) else [week, last]
    embeds = [_potion_embed(state, item, 1700 // len(weeks)) for item in weeks]
    embeds[-1].set_footer(text="납부를 승인하거나 포션을 준 것으로 표시하면 1분 안에 저절로 바뀝니다.")
    return embeds


async def refresh_potion_panel(guild) -> None:
    """포션 패널의 내용이 달라졌을 때만 같은 메시지를 고친다. 매분 불려서 주가 바뀌는 것도 따라간다."""
    panel = get_guild_setting(guild.id, POTION_PANEL_SETTING_KEY) or {}
    state = TAX_STATES.get(guild.id)
    channel = guild.get_channel(int(panel["channel_id"])) if panel else None
    if state is None or channel is None:
        return
    embeds = _potion_panel_embeds(state)
    content = [panel["message_id"], *(embed.to_dict() for embed in embeds)]
    if POTION_PANEL_SHOWN.get(guild.id) == content:
        return
    try:
        await channel.get_partial_message(int(panel["message_id"])).edit(embeds=embeds, view=PotionPanelView())
    except discord.NotFound:
        set_guild_setting(guild.id, POTION_PANEL_SETTING_KEY, {})  # 누가 패널을 지웠으면 더 고치지 않는다
        return
    except discord.HTTPException as exc:
        if exc.status >= 500 or exc.status == 429:
            return  # 잠깐의 오류는 다음 번에 다시 고친다
    POTION_PANEL_SHOWN[guild.id] = content


async def _tax_review(interaction: discord.Interaction, action: str, expected: str):
    """승인·반려·승인 취소 버튼의 공통 처리. 신고가 expected 상태일 때만 바꾼다."""
    await interaction.response.defer()
    guild = interaction.guild
    if guild is None or not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ **관리진**만 세금 신고를 처리할 수 있습니다.", ephemeral=True)
        return
    embed = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else None
    footer = (embed.footer.text or "") if embed and embed.footer else ""
    if not footer.startswith(TAX_FOOTER_PREFIX) or not footer[len(TAX_FOOTER_PREFIX):].strip().isdigit():
        await interaction.followup.send("❌ 세금 신고 번호를 읽을 수 없습니다.", ephemeral=True)
        return
    record_id = int(footer[len(TAX_FOOTER_PREFIX):])
    record = (await _tax_state(guild))["records"].get(record_id)
    if record is None:
        await interaction.followup.send(f"❌ 세금 신고 `#{record_id}` 를 찾을 수 없습니다.", ephemeral=True)
        return
    changed = record["status"] == expected
    if changed:
        try:
            log_tax_action(guild, action, {"id": record_id, "by": interaction.user.display_name, "date": _tax_now()})
        except Exception:
            await _tax_error(interaction, "세금 신고 처리")
            return
    else:
        await interaction.followup.send(f"⚠️ {TAX_RECORD_LABELS[record['status']]} 신고입니다. 메시지를 정리했습니다.", ephemeral=True)
    title, color, result = {
        "approved": ("✅ 세금 납부 승인", discord.Color.green(), "승인되었습니다."),
        "rejected": ("↩️ 세금 신고 반려", discord.Color.red(), "반려되었습니다. 내용을 확인하고 다시 신고해 주세요."),
        "canceled": ("🗑️ 세금 신고 취소", discord.Color.light_grey(), "취소되었습니다."),
    }[record["status"]]
    embed.title, embed.color, embed.description = f"{title} #{record_id}", color, None
    embed.add_field(name="처리", value=f"{record['by']} · {record['by_date']}", inline=False)
    await interaction.message.edit(embed=embed, view=TaxUndoView() if record["status"] == "approved" else None)
    if changed:
        await refresh_potion_panel(guild)
        await _tax_dm(guild, record, f"💰 **{guild.name}** 세금 신고 `#{record_id}` "
                                     f"({_tax_amount_text(record['gold'], record['qty'], record['crop'])}) 가 {result}")


class TaxReviewView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="승인", emoji="✅", style=discord.ButtonStyle.success, custom_id="btn_tax_approve")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _tax_review(interaction, "approve", "pending")

    @discord.ui.button(label="반려", emoji="↩️", style=discord.ButtonStyle.danger, custom_id="btn_tax_reject")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _tax_review(interaction, "reject", "pending")


class TaxUndoView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="승인 취소", emoji="🗑️", style=discord.ButtonStyle.secondary, custom_id="btn_tax_undo")
    async def undo(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _tax_review(interaction, "cancel", "approved")


async def deploy_tax_panel(guild, channel) -> str:
    """신고·현황 버튼이 있는 세금 패널을 채널에 올린다."""
    embed = discord.Embed(
        title="💰 마을 세금", color=MOMO_THEME_COLOR,
        description="**납부 신고** · 낸 골드와 작물을 적으면 관리진이 확인하고 승인합니다.\n"
                    "**내 현황** · 남은 세금을 나만 볼 수 있게 보여 줍니다. 승인 전 신고도 여기서 취소합니다.\n"
                    "**전체 현황** · 누가 냈는지 한눈에 봅니다.\n\n정산은 매주 목요일 0시부터 수요일 밤까지입니다.\n"
                    f"🧪 골드와 작물을 모두 내면 {guild_tax.POTION_GOLD // 10000}만 골드마다 최상급 포션 1셋을 드립니다. "
                    "최상급 포션을 상급이나 중급으로 바꿔 받을 수는 없습니다.\n"
                    "🏖️ 휴가 2일마다 30만 골드, 작물 12개, 포션 1셋이 줄어듭니다. 6일을 쉬어도 30만 골드와 작물 12개는 냅니다. "
                    "7일 모두 휴가면 세금은 면제이고 포션도 없습니다.")
    return await _deploy_panel(guild, channel, TAX_PANEL_SETTING_KEY, "세금 패널", [embed], TaxPanelView())


async def deploy_potion_panel(guild, channel) -> str:
    """포션 지급 현황을 채널에 올린다. 그 뒤로는 refresh_potion_panel 이 같은 메시지를 고친다."""
    return await _deploy_panel(guild, channel, POTION_PANEL_SETTING_KEY, "포션 지급 패널",
                               _potion_panel_embeds(await _tax_state(guild)), PotionPanelView())


async def _deploy_panel(guild, channel, setting_key: str, label: str, embeds: List[discord.Embed], view: discord.ui.View) -> str:
    """패널을 올리고 고정한다. 예전 패널이 있으면 지운다. 결과 문구를 돌려준다."""
    try:
        message = await channel.send(embeds=embeds, view=view)
    except discord.HTTPException:
        return f"❌ {channel.mention} 에 메시지를 보낼 수 없습니다. 봇 권한을 확인해 주세요."
    old = get_guild_setting(guild.id, setting_key) or {}
    set_guild_setting(guild.id, setting_key, {"channel_id": channel.id, "message_id": message.id})
    notice = f"✅ {channel.mention} 에 {label}을 올렸습니다."
    try:
        await message.pin()
    except discord.HTTPException:
        notice += " 고정 권한이 없어 메시지 고정은 직접 해 주세요."
    old_channel = guild.get_channel(int(old["channel_id"])) if old else None
    if old_channel is not None:
        try:
            await old_channel.get_partial_message(int(old["message_id"])).delete()
        except discord.HTTPException:
            pass  # 이미 지워졌거나 권한이 없으면 그대로 둔다
    return notice
