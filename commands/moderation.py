"""쨈미나이 공지·경고 관리 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from features.database import (  # noqa: F401
        fetch_database_from_channel,
        log_warning_action,
    )

__all__ = [
    'NoticeModal',
    'NoticePaginationView',
    'check_notice_reactions',
    'create_notice',
    'clear_messages',
    'extract_role_mentions',
    'warn_user',
    'check_warnings',
    'show_all_warnings',
    'remove_warn',
    'clear_warn',
]


# =====================================================================
# 기능 코드: 공지·경고 관리 버튼·모달·헬퍼
# =====================================================================

# --- 📢 공지사항 모달 UI ---
class NoticeModal(discord.ui.Modal, title="📢 공지사항 작성"):
    notice_title = discord.ui.TextInput(label="공지 제목", placeholder="예: 길드 레이드 안내", required=True, max_length=50)
    notice_content = discord.ui.TextInput(label="공지 본문", placeholder="내용을 입력하세요.", style=discord.TextStyle.paragraph, required=True, max_length=1500)
    notice_footer = discord.ui.TextInput(label="추가 안내 (선택)", placeholder="예: 필독 부탁드립니다!", required=False, max_length=100)

    async def on_submit(self, interaction: discord.Interaction):
        if not is_momo_admin(interaction.user):
            await interaction.response.send_message("❌ 관리진만 공지를 작성할 수 있습니다.", ephemeral=True)
            return
        await interaction.response.defer()
        embed = discord.Embed(title=f"📢 {self.notice_title.value}", description=self.notice_content.value, color=MOMO_THEME_COLOR)
        if self.notice_footer.value:
            embed.add_field(name="📌 전달사항", value=self.notice_footer.value, inline=False)
        embed.set_footer(text=f"작성자: {interaction.user.display_name} • {discord.utils.utcnow().strftime('%Y-%m-%d %H:%M')} UTC")
        await interaction.followup.send(embed=embed)

# --- 📑 공지 미확인자 페이지네이션 View ---
class NoticePaginationView(discord.ui.View):
    def __init__(self, author_id: int, base_embed: discord.Embed, chunks: List[List[str]], total_unreacted: int):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.base_embed = base_embed
        self.chunks = chunks
        self.total_unreacted = total_unreacted
        self.current_page = 0
        self.max_page = len(chunks) - 1
        self.update_buttons()

    def update_buttons(self):
        self.prev_btn_action.disabled = (self.current_page == 0)
        self.next_btn_action.disabled = (self.current_page == self.max_page)

    def get_current_embed(self) -> discord.Embed:
        embed = self.base_embed.copy()
        current_chunk = self.chunks[self.current_page]
        start_idx = self.current_page * 25 + 1
        end_idx = start_idx + len(current_chunk) - 1

        embed.add_field(
            name=f"⚠️ 미반응 멤버 명단 ({start_idx}~{end_idx}명 / 총 {self.total_unreacted}명)",
            value=" ".join(current_chunk),
            inline=False
        )
        embed.set_footer(text=f"페이지 {self.current_page + 1} / {self.max_page + 1} (하단 버튼으로 이동)")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("❌ 명령어를 실행한 관리자만 페이지를 넘길 수 있습니다.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="◀ 이전", style=discord.ButtonStyle.secondary, custom_id="notice_prev_btn")
    async def prev_btn_action(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page > 0:
            self.current_page -= 1
            self.update_buttons()
            await interaction.response.edit_message(embed=self.get_current_embed(), view=self)

    @discord.ui.button(label="다음 ▶", style=discord.ButtonStyle.primary, custom_id="notice_next_btn")
    async def next_btn_action(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page < self.max_page:
            self.current_page += 1
            self.update_buttons()
            await interaction.response.edit_message(embed=self.get_current_embed(), view=self)


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="공지미확인", description="[관리자 전용] 공지 채널의 @everyone 공지에 이모지를 안 단 길드원 목록을 확인합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(메시지id="특정 공지 글을 확인할 경우 메시지 ID 입력 (비워두면 본인의 가장 최근 @everyone 공지)")
async def check_notice_reactions(interaction: discord.Interaction, 메시지id: Optional[str] = None):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    guild = interaction.guild
    announcement_channel_id = get_guild_setting(guild.id, "announcement_channel_id")
    channel = guild.get_channel(int(announcement_channel_id)) if announcement_channel_id else None
    if not channel and announcement_channel_id:
        try:
            channel = await bot.fetch_channel(int(announcement_channel_id))
        except Exception as e:
            await interaction.followup.send(f"❌ 공지 채널을 찾을 수 없습니다. ({e})", ephemeral=True)
            return
    if channel is None:
        await interaction.followup.send("❌ 공지 채널이 설정되지 않았습니다. `/설정`의 채널 설정에서 공지 채널을 먼저 지정하세요.", ephemeral=True)
        return

    target_message: Optional[discord.Message] = None
    if 메시지id:
        try:
            target_message = await channel.fetch_message(int(메시지id.strip()))
        except Exception:
            await interaction.followup.send("❌ 지정한 메시지 ID의 글을 찾을 수 없습니다.", ephemeral=True)
            return
    else:
        async for msg in channel.history(limit=50):
            if msg.author.id == interaction.user.id and ("@everyone" in msg.content or msg.mention_everyone):
                target_message = msg
                break
        if not target_message:
            async for msg in channel.history(limit=50):
                if "@everyone" in msg.content or msg.mention_everyone:
                    target_message = msg
                    break

    if not target_message:
        await interaction.followup.send("❌ 공지 채널에서 `@everyone` 태그가 포함된 공지 글을 찾지 못했습니다.", ephemeral=True)
        return

    reacted_user_ids = set()
    for reaction in target_message.reactions:
        async for u in reaction.users(limit=None):
            reacted_user_ids.add(u.id)

    target_members = [m for m in guild.members if not m.bot and is_target_member(m)]
    unreacted_members = [m for m in target_members if m.id not in reacted_user_ids]

    summary_content = (target_message.content[:40] + "...") if len(target_message.content) > 40 else target_message.content
    msg_link = f"https://discord.com/channels/{guild.id}/{channel.id}/{target_message.id}"

    base_embed = discord.Embed(
        title="📢 [공지 이모지 확인 현황]",
        description=f"🔗 [해당 공지 바로가기]({msg_link})\n📝 **공지 요약:** {summary_content or '(임베드 공지)'}",
        color=MOMO_THEME_COLOR
    )
    base_embed.add_field(name="👥 전체 대상 인원", value=f"{len(target_members)}명", inline=True)
    base_embed.add_field(name="✅ 확인 (이모지 등록)", value=f"{len(target_members) - len(unreacted_members)}명", inline=True)
    base_embed.add_field(name="❌ 미확인 (미반응)", value=f"**{len(unreacted_members)}명**", inline=True)

    if not unreacted_members:
        base_embed.add_field(name="🎉 전원 확인 완료!", value="모든 길드원/수습생이 공지에 이모지를 남겼습니다.", inline=False)
        await interaction.followup.send(embed=base_embed, ephemeral=True)
        return

    mentions = [m.mention for m in unreacted_members]
    chunk_size = 25
    chunks = [mentions[i:i + chunk_size] for i in range(0, len(mentions), chunk_size)]

    if len(chunks) == 1:
        base_embed.add_field(name=f"⚠️ 미반응 멤버 명단 ({len(unreacted_members)}명)", value=" ".join(chunks[0]), inline=False)
        await interaction.followup.send(embed=base_embed, ephemeral=True)
    else:
        view = NoticePaginationView(
            author_id=interaction.user.id,
            base_embed=base_embed,
            chunks=chunks,
            total_unreacted=len(unreacted_members)
        )
        await interaction.followup.send(embed=view.get_current_embed(), view=view, ephemeral=True)


@bot.tree.command(name="공지", description="[관리자 전용] 팝업창을 열어 공지사항을 작성합니다.")
@app_commands.default_permissions(manage_guild=True)
async def create_notice(interaction: discord.Interaction):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 공지를 작성할 수 있습니다.", ephemeral=True)
        return
    await interaction.response.send_modal(NoticeModal())


@bot.tree.command(name="청소", description="[관리자 전용] 지정한 개수만큼 메시지를 삭제합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(개수="삭제할 메시지 개수 (1~100개)")
async def clear_messages(interaction: discord.Interaction, 개수: int):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    if 개수 < 1 or 개수 > 100:
        await interaction.response.send_message("❌ 1~100개 사이로 지정해 주세요.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        deleted = await interaction.channel.purge(limit=개수)
        await interaction.followup.send(f"🧹 메시지 **{len(deleted)}개**를 삭제했습니다.", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("⚠️ 봇에 '메시지 관리' 권한이 없습니다.", ephemeral=True)


@bot.tree.command(name="멤버멘션추출", description="[관리자 전용] 특정 역할을 가진 멤버들의 닉네임을 복사용 텍스트로 출력합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(역할="목록을 추출할 역할")
async def extract_role_mentions(interaction: discord.Interaction, 역할: discord.Role):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    members = [m for m in 역할.members if not m.bot]
    if not members:
        await interaction.response.send_message(f"❌ **{역할.name}** 역할을 가진 유저가 없습니다.", ephemeral=True)
        return
    name_list = "\n".join([m.display_name for m in members])
    msg = f"📋 **{역할.name}** 멤버 닉네임 목록 (총 {len(members)}명):\n\n```text\n{name_list}\n```"
    await interaction.response.send_message(msg, ephemeral=True)


@bot.tree.command(name="경고", description="[관리자 전용] 유저에게 경고를 부여합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="대상 멤버", 사유="경고 사유")
async def warn_user(interaction: discord.Interaction, 유저: discord.Member, 사유: str):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    if 유저.bot:
        await interaction.followup.send("❌ 봇에게는 부여할 수 없습니다.", ephemeral=True)
        return

    now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    warn_entry = {"reason": 사유, "moderator": interaction.user.display_name, "date": now_str}
    await log_warning_action(interaction.guild, 유저.id, "add", warn_entry)

    warnings, _ = await fetch_database_from_channel(interaction.guild)
    count = len(warnings.get(str(유저.id), []))

    embed = discord.Embed(title="⚠️ 경고가 부여되었습니다", description=f"{유저.mention} 님에게 경고가 1회 누적되었습니다.", color=MOMO_THEME_COLOR)
    embed.add_field(name="👤 대상자", value=유저.display_name, inline=True)
    embed.add_field(name="🚨 누적 횟수", value=f"**{count}회**", inline=True)
    embed.add_field(name="📝 사유", value=사유, inline=False)
    await interaction.channel.send(content=유저.mention, embed=embed)
    await interaction.followup.send(f"✅ {유저.display_name} 님에게 경고를 부여했습니다. (누적: {count}회)", ephemeral=True)


@bot.tree.command(name="경고확인", description="경고 내역을 확인합니다.")
@app_commands.describe(유저="조회할 대상 멤버 (비워두면 본인)")
async def check_warnings(interaction: discord.Interaction, 유저: Optional[discord.Member] = None):
    await interaction.response.defer(ephemeral=True)
    target = 유저 if 유저 else interaction.user
    warnings, _ = await fetch_database_from_channel(interaction.guild)
    records = warnings.get(str(target.id), [])
    count = len(records)
    if count == 0:
        await interaction.followup.send(f"✨ **{target.display_name}** 님은 경고가 없습니다! (0회)", ephemeral=True)
        return
    lines = [f"**{i}.** {r['reason']} *({r['moderator']} • {r['date']})*" for i, r in enumerate(records, 1)]
    embed = discord.Embed(title=f"📋 {target.display_name} 님의 경고 내역", description=f"총 누적: **{count}회**\n\n" + "\n".join(lines), color=MOMO_THEME_COLOR)
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="경고목록", description="[관리자 전용] 현재 경고를 보유 중인 모든 유저의 목록을 확인합니다.")
@app_commands.default_permissions(manage_guild=True)
async def show_all_warnings(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    warnings, _ = await fetch_database_from_channel(interaction.guild)
    active_warns = {uid: recs for uid, recs in warnings.items() if len(recs) > 0}
    if not active_warns:
        await interaction.followup.send("✨ 현재 서버에 경고를 받은 유저가 한 명도 없습니다!", ephemeral=True)
        return
    warn_lines = []
    for uid, records in active_warns.items():
        member = interaction.guild.get_member(int(uid))
        name = member.display_name if member else f"(서버 탈퇴/ID: {uid})"
        warn_lines.append(f"• <@{uid}> (**{name}**) : **{len(records)}회**")
    embed = discord.Embed(title="🚨 [관리자] 서버 경고 누적 유저 목록", description=f"총 **{len(warn_lines)}명**의 유저가 경고를 보유 중입니다.\n\n" + "\n".join(warn_lines), color=MOMO_THEME_COLOR)
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="경고차감", description="[관리자 전용] 경고를 차감합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="대상 멤버", 개수="차감할 개수 (1 이상)")
async def remove_warn(interaction: discord.Interaction, 유저: discord.Member, 개수: Optional[int] = 1):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    count_to_deduct = 개수 if 개수 is not None else 1
    if count_to_deduct <= 0:
        await interaction.followup.send("❌ 차감할 개수는 **1 이상**의 양수여야 합니다.", ephemeral=True)
        return
    warnings, _ = await fetch_database_from_channel(interaction.guild)
    u_id = str(유저.id)
    if u_id not in warnings or len(warnings[u_id]) == 0:
        await interaction.followup.send("❌ 차감할 경고가 없습니다.", ephemeral=True)
        return
    deduct = min(count_to_deduct, len(warnings[u_id]))
    await log_warning_action(interaction.guild, 유저.id, "remove", {"count": deduct})
    new_count = len(warnings[u_id]) - deduct
    await interaction.followup.send(f"✅ **{유저.display_name}** 님의 경고가 **{deduct}회** 차감되었습니다. (현재: **{new_count}회**)", ephemeral=True)


@bot.tree.command(name="경고초기화", description="[관리자 전용] 경고를 초기화합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(유저="대상 멤버")
async def clear_warn(interaction: discord.Interaction, 유저: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if not is_admin_or_mod(interaction):
        await interaction.followup.send("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    await log_warning_action(interaction.guild, 유저.id, "clear", {})
    await interaction.followup.send(f"🧹 **{유저.display_name}** 님의 모든 경고가 초기화되었습니다.", ephemeral=True)
