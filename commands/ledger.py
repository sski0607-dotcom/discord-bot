"""MOMO 대여 장부 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from features.database import (  # noqa: F401
        fetch_database_from_channel,
        log_ledger_action,
    )

__all__ = [
    'LedgerDoneView',
    'add_ledger_entry',
    'list_ledger_entries',
    'complete_ledger_entry',
    'delete_ledger_entry',
]


# =====================================================================
# 기능 코드: 대여 장부 버튼·모달·헬퍼
# =====================================================================

# --- 📒 [대여 장부 상환 완료 버튼 UI] ---
class LedgerDoneView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="✅ 상환 완료 처리", style=discord.ButtonStyle.success, custom_id="btn_ledger_done")
    async def mark_done(self, interaction: discord.Interaction, button: discord.ui.Button):
        # 3초 응답 제한을 먼저 해제한 뒤 실제 처리를 진행한다.
        await interaction.response.defer()
        try:
            await self._process_done(interaction)
        except Exception as e:
            await send_error_log(interaction.guild, "LedgerDoneView Error", traceback.format_exc())
            try:
                await interaction.followup.send(f"❌ 상환 완료 처리 중 오류가 발생했습니다: `{e}`", ephemeral=True)
            except Exception:
                pass

    async def _process_done(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
            return

        message = interaction.message
        embed = message.embeds[0] if message and message.embeds else None
        if not embed or not embed.footer or not embed.footer.text:
            await interaction.followup.send("❌ 장부 정보를 읽을 수 없습니다.", ephemeral=True)
            return

        footer_text = embed.footer.text.strip()
        if not footer_text.startswith("LEDGER_ID:"):
            await interaction.followup.send("❌ 장부 고유 번호를 찾을 수 없습니다.", ephemeral=True)
            return
        try:
            lid = int(footer_text.replace("LEDGER_ID:", "").strip())
        except ValueError:
            await interaction.followup.send("❌ 장부 고유 번호를 찾을 수 없습니다.", ephemeral=True)
            return

        if guild.id not in LEDGER_RECORDS:
            await fetch_database_from_channel(guild)

        rec = LEDGER_RECORDS.get(guild.id, {}).get(lid)
        if not rec:
            await interaction.followup.send("⚠️ 이미 삭제되었거나 존재하지 않는 장부 번호입니다.", ephemeral=True)
            return
        if rec.get("status") == "done":
            # /장부완료·미니앱 등 다른 경로로 이미 완료된 경우: 안내만 하고, 이 메시지의 버튼도 정리한다.
            self._render_done(embed, lid, rec.get("done_date", "") or "기록됨", interaction.user.display_name)
            await message.edit(embed=embed, view=self._disabled_view())
            await interaction.followup.send("✅ 이미 상환 완료 처리된 내역입니다. (이 메시지도 완료 상태로 정리했습니다.)", ephemeral=True)
            return

        uid_str = str(interaction.user.id)
        if not (
            is_admin_or_mod(interaction)
            or uid_str == str(rec.get("lender_id", ""))
            or uid_str == str(rec.get("author_id", ""))
        ):
            await interaction.followup.send("❌ **빌려준 사람 본인**, **등록자**, 또는 **관리진**만 상환 완료 처리를 할 수 있습니다!", ephemeral=True)
            return

        now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
        try:
            await log_ledger_action(guild, "done", {"id": lid, "date": now_str})
        except Exception:
            # DB 로그 기록에 실패하면 메모리만 바뀌어 어긋나므로, 완료 처리 자체를 되돌리고 알린다.
            await send_error_log(guild, "LedgerDoneView log_ledger_action", traceback.format_exc())
            await interaction.followup.send("❌ 장부 DB 로그를 남기지 못해 상환 완료 처리를 하지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
            return

        self._render_done(embed, lid, now_str, interaction.user.display_name)
        await message.edit(embed=embed, view=self._disabled_view())
        await interaction.followup.send(f"✅ 장부 **`#{lid}`**번 내역을 **상환 완료** 처리했습니다.", ephemeral=True)

    @staticmethod
    def _render_done(embed: discord.Embed, lid: int, when: str, actor_name: str):
        embed.color = MOMO_THEME_COLOR
        embed.title = f"✅ [대여 장부 #{lid} - 상환 완료]"
        if not any(f.name == "상환 완료일" for f in embed.fields):
            embed.add_field(name="상환 완료일", value=f"{when} ({actor_name})", inline=False)

    @staticmethod
    def _disabled_view() -> discord.ui.View:
        # 등록된 영구 뷰 인스턴스를 직접 비활성화하면 다른 장부 메시지의 버튼까지 잠기므로,
        # 이 메시지만 비활성 버튼을 가진 새 뷰로 덮어쓴다.
        edit_view = discord.ui.View(timeout=None)
        edit_view.add_item(discord.ui.Button(
            label="✅ 상환 완료 처리",
            style=discord.ButtonStyle.success,
            custom_id="btn_ledger_done",
            disabled=True
        ))
        return edit_view


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="장부등록", description="빌려준 사람과 빌린 사람을 지정하여 대여 장부에 기록합니다.")
@app_commands.describe(
    빌려준사람="아이템이나 재화를 빌려준 멤버",
    빌린사람="아이템이나 재화를 빌린(갚아야 할) 멤버",
    품목="대여한 품목 또는 금액 (예: 500만 골드, 전설 도끼 1개)",
    메모="상환 기한이나 추가 메모 (선택)"
)
async def add_ledger_entry(interaction: discord.Interaction, 빌려준사람: discord.Member, 빌린사람: discord.Member, 품목: str, 메모: Optional[str] = ""):
    await interaction.response.defer()
    guild = interaction.guild
    if guild is None:
        await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if guild.id not in LEDGER_RECORDS:
        await fetch_database_from_channel(guild)

    ledger_map = LEDGER_RECORDS.get(guild.id, {}) or {}
    try:
        max_id = max([int(k) for k in ledger_map.keys()] or [0])
    except (TypeError, ValueError):
        max_id = 0
    lid = max(LEDGER_NEXT_ID.get(guild.id, 1), max_id + 1)
    now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")

    payload = {
        "id": lid,
        "lender_id": str(빌려준사람.id),
        "lender_name": 빌려준사람.display_name,
        "borrower_id": str(빌린사람.id),
        "borrower_name": 빌린사람.display_name,
        "item": 품목.strip(),
        "memo": (메모 or "").strip(),
        "date": now_str,
        "author_id": str(interaction.user.id)
    }
    await log_ledger_action(guild, "add", payload)
    LEDGER_NEXT_ID[guild.id] = lid + 1

    embed = discord.Embed(
        title=f"📒 [대여 장부 #{lid}] 신규 등록",
        color=MOMO_THEME_COLOR
    )
    embed.add_field(name="📤 빌려준 사람", value=f"{빌려준사람.mention} (`{빌려준사람.display_name}`)", inline=True)
    embed.add_field(name="📥 빌린 사람", value=f"{빌린사람.mention} (`{빌린사람.display_name}`)", inline=True)
    embed.add_field(name="📦 대여 품목 / 금액", value=f"**{품목.strip()}**", inline=False)
    if 메모 and 메모.strip():
        embed.add_field(name="📝 메모 / 기한", value=메모.strip(), inline=False)
    embed.add_field(name="📅 등록 일시", value=f"{now_str} (작성: {interaction.user.display_name})", inline=False)
    embed.set_footer(text=f"LEDGER_ID:{lid}")

    await interaction.followup.send(
        content=f"{빌려준사람.mention} ➔ {빌린사람.mention}",
        embed=embed,
        view=LedgerDoneView()
    )


@bot.tree.command(name="장부목록", description="현재 대여 장부 내역을 조회합니다. (특정 유저 지정 시 빌려준/빌린 내역 분리 조회)")
@app_commands.describe(
    유저="특정 멤버와 관련된 장부만 조회할 경우 선택 (비워두면 전체 조회)",
    완료포함="이미 상환 완료된 내역까지 함께 볼지 여부 (기본: 미상환만 표시)"
)
async def list_ledger_entries(interaction: discord.Interaction, 유저: Optional[discord.Member] = None, 완료포함: Optional[bool] = False):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    if guild is None:
        await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if guild.id not in LEDGER_RECORDS:
        await fetch_database_from_channel(guild)

    records = list(LEDGER_RECORDS.get(guild.id, {}).values())
    if not 완료포함:
        records = [r for r in records if r.get("status") == "active"]

    records.sort(key=lambda r: int(r["id"]), reverse=True)

    if 유저:
        u_str = str(유저.id)
        lent_lines = []
        borrowed_lines = []
        for r in records:
            badge = "✅완료" if r.get("status") == "done" else "⏳미상환"
            memo_tag = f" *({r['memo']})*" if r.get("memo") else ""
            if r.get("lender_id") == u_str:
                lent_lines.append(f"• **`#{r['id']}`** [{badge}] ➔ <@{r['borrower_id']}> : **{r['item']}**{memo_tag} (`{r['date'][:10]}`)")
            if r.get("borrower_id") == u_str:
                borrowed_lines.append(f"• **`#{r['id']}`** [{badge}] ⬅ <@{r['lender_id']}> : **{r['item']}**{memo_tag} (`{r['date'][:10]}`)")

        embed = discord.Embed(
            title=f"📒 {유저.display_name} 님의 대여 장부 현황",
            color=MOMO_THEME_COLOR
        )
        embed.add_field(
            name=f"📤 빌려준 내역 (받을 것: {len(lent_lines)}건)",
            value="\n".join(lent_lines[:20]) if lent_lines else "내역 없음",
            inline=False
        )
        embed.add_field(
            name=f"📥 빌린 내역 (갚을 것: {len(borrowed_lines)}건)",
            value="\n".join(borrowed_lines[:20]) if borrowed_lines else "내역 없음",
            inline=False
        )
        await interaction.followup.send(embed=embed, ephemeral=True)
        return

    if not records:
        await interaction.followup.send("✨ 현재 미상환 대여 장부 내역이 없습니다!", ephemeral=True)
        return

    lines = []
    for r in records[:40]:
        badge = "✅" if r.get("status") == "done" else "⏳"
        memo_tag = f" *({r['memo']})*" if r.get("memo") else ""
        lines.append(f"{badge} **`#{r['id']}`** <@{r['lender_id']}> ➔ <@{r['borrower_id']}> : **{r['item']}**{memo_tag} (`{r['date'][:10]}`)")

    embed = discord.Embed(
        title=f"📒 길드 대여 장부 목록 ({'전체' if 완료포함 else '미상환'} 총 {len(records)}건)",
        color=MOMO_THEME_COLOR
    )
    add_chunked_fields(embed, "장부 내역 (📤빌려준사람 ➔ 📥빌린사람)", lines)
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="장부완료", description="장부 번호를 입력하여 대여 내역을 상환 완료 처리합니다.")
@app_commands.describe(번호="상환 완료할 장부 번호 (예: 1)")
async def complete_ledger_entry(interaction: discord.Interaction, 번호: int):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    if guild is None:
        await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if guild.id not in LEDGER_RECORDS:
        await fetch_database_from_channel(guild)

    rec = LEDGER_RECORDS.get(guild.id, {}).get(번호)
    if not rec:
        await interaction.followup.send(f"❌ `#{번호}`번 장부 내역을 찾을 수 없습니다.", ephemeral=True)
        return

    if rec.get("status") == "done":
        await interaction.followup.send(f"⚠️ `#{번호}`번 장부는 이미 상환 완료 상태입니다.", ephemeral=True)
        return

    uid_str = str(interaction.user.id)
    if not (
        is_admin_or_mod(interaction)
        or uid_str == str(rec.get("lender_id", ""))
        or uid_str == str(rec.get("author_id", ""))
    ):
        await interaction.followup.send("❌ **빌려준 사람 본인**, **등록자**, 또는 **관리진**만 상환 완료 처리를 할 수 있습니다!", ephemeral=True)
        return

    now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    try:
        await log_ledger_action(guild, "done", {"id": 번호, "date": now_str})
    except Exception:
        await send_error_log(guild, "complete_ledger_entry log_ledger_action", traceback.format_exc())
        await interaction.followup.send("❌ 장부 DB 로그를 남기지 못해 상환 완료 처리를 하지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return
    await interaction.followup.send(f"✅ 장부 **`#{번호}`**번 (<@{rec['lender_id']}> ➔ <@{rec['borrower_id']}> : **{rec['item']}**) 내역이 **상환 완료** 처리되었습니다!", ephemeral=True)


@bot.tree.command(name="장부삭제", description="잘못 등록된 장부 내역을 삭제합니다.")
@app_commands.describe(번호="삭제할 장부 번호 (예: 1)")
async def delete_ledger_entry(interaction: discord.Interaction, 번호: int):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    if guild is None:
        await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if guild.id not in LEDGER_RECORDS:
        await fetch_database_from_channel(guild)

    rec = LEDGER_RECORDS.get(guild.id, {}).get(번호)
    if not rec:
        await interaction.followup.send(f"❌ `#{번호}`번 장부 내역을 찾을 수 없습니다.", ephemeral=True)
        return

    uid_str = str(interaction.user.id)
    if not (
        is_admin_or_mod(interaction)
        or uid_str == str(rec.get("lender_id", ""))
        or uid_str == str(rec.get("author_id", ""))
    ):
        await interaction.followup.send("❌ **빌려준 사람 본인**, **등록자**, 또는 **관리진**만 장부를 삭제할 수 있습니다!", ephemeral=True)
        return

    try:
        await log_ledger_action(guild, "delete", {"id": 번호})
    except Exception:
        await send_error_log(guild, "delete_ledger_entry log_ledger_action", traceback.format_exc())
        await interaction.followup.send("❌ 장부 DB 로그를 남기지 못해 장부를 삭제하지 못했습니다. 잠시 후 다시 시도해 주세요.", ephemeral=True)
        return
    await interaction.followup.send(f"🗑️ 장부 **`#{번호}`**번 내역이 삭제되었습니다.", ephemeral=True)
