"""쨈미나이 무기·직업 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

__all__ = [
    'WEAPONS',
    'JOBS',
    'LOADOUT_WEAPONS_SETTING_KEY',
    'LOADOUT_JOBS_SETTING_KEY',
    'LOADOUT_MAX_ITEMS',
    'LOADOUT_NAME_MAX_LENGTH',
    'LOADOUT_NONE_JOB',
    'LOADOUT_NONE_ALIASES',
    'loadout_weapons',
    'loadout_jobs',
    'parse_loadout_names',
    'set_loadout_lists',
    'reset_loadout_lists',
    'build_loadout_panel_embed',
    'deploy_loadout_panel',
    'loadout_weapon_autocomplete',
    'loadout_job_autocomplete',
    'process_loadout_selection',
    'WeaponSelect',
    'JobSelect',
    'LoadoutConfirmButton',
    'LoadoutSelectView',
    'LoadoutButton',
    'LoadoutPanelView',
    'select_weapon_and_job',
    'direct_set_loadout',
    'send_loadout_panel',
]


# =====================================================================
# 기능 코드: 무기·직업 버튼·모달·헬퍼
# =====================================================================

# --- 무기 및 직업 관리 ---
# 서버마다 /설정 → 운영 · 기능 → 무기·직업 에서 목록을 직접 정합니다.
# 아래 목록은 아직 목록을 정하지 않은 서버에서 쓰는 기본값입니다.
WEAPONS = ["검", "창", "도끼", "활", "클로", "메이스"]
JOBS = ["요리사", "대장장이", "낚시꾼", "연금술사"]
LOADOUT_WEAPONS_SETTING_KEY = "loadout_weapons"
LOADOUT_JOBS_SETTING_KEY = "loadout_jobs"
LOADOUT_MAX_ITEMS = 10          # 패널 버튼 줄(한 줄 5개 × 2줄)에 맞춘 개수
LOADOUT_NAME_MAX_LENGTH = 20
LOADOUT_NONE_JOB = "없음 (전투직)"
LOADOUT_NONE_ALIASES = (LOADOUT_NONE_JOB, "전투직", "없음")


def _loadout_guild_id(guild_or_id) -> Optional[int]:
    guild_id = getattr(guild_or_id, "id", guild_or_id)
    try:
        return int(guild_id) if guild_id is not None else None
    except (TypeError, ValueError):
        return None


def _loadout_list(guild_or_id, key: str, default: List[str]) -> List[str]:
    guild_id = _loadout_guild_id(guild_or_id)
    if guild_id is None:
        return list(default)
    saved = get_guild_setting(guild_id, key)
    if not isinstance(saved, list):
        return list(default)
    return [str(item) for item in saved if str(item).strip()]


def loadout_weapons(guild_or_id) -> List[str]:
    """이 서버의 무기 목록. 정하지 않았으면 기본 목록."""
    return _loadout_list(guild_or_id, LOADOUT_WEAPONS_SETTING_KEY, WEAPONS)


def loadout_jobs(guild_or_id) -> List[str]:
    """이 서버의 직업 목록. 정하지 않았으면 기본 목록."""
    return _loadout_list(guild_or_id, LOADOUT_JOBS_SETTING_KEY, JOBS)


def parse_loadout_names(raw: str) -> List[str]:
    """쉼표나 줄바꿈으로 구분한 이름을 목록으로 바꾼다. 문제가 있으면 ValueError."""
    names: List[str] = []
    for part in re.split(r"[,\n]", raw or ""):
        name = " ".join(part.split())
        if not name:
            continue
        if len(name) > LOADOUT_NAME_MAX_LENGTH:
            raise ValueError(f"`{name}`: 이름은 {LOADOUT_NAME_MAX_LENGTH}자 이하로 입력하세요.")
        if "[" in name or "]" in name:
            raise ValueError(f"`{name}`: 대괄호 [ ] 는 닉네임 태그에 쓰여서 넣을 수 없습니다.")
        if name in LOADOUT_NONE_ALIASES or name.lower() == "none":
            raise ValueError(f"`{name}`: 직업 해제용 이름이라 쓸 수 없습니다.")
        if name in names:
            continue
        names.append(name)
    if len(names) > LOADOUT_MAX_ITEMS:
        raise ValueError(f"최대 {LOADOUT_MAX_ITEMS}개까지 넣을 수 있습니다. (지금 {len(names)}개)")
    return names


def set_loadout_lists(guild_id: int, weapons: Optional[List[str]] = None, jobs: Optional[List[str]] = None) -> None:
    """무기·직업 목록을 저장한다. 두 목록에 같은 이름이 있으면 ValueError."""
    new_weapons = loadout_weapons(guild_id) if weapons is None else list(weapons)
    new_jobs = loadout_jobs(guild_id) if jobs is None else list(jobs)
    overlap = [name for name in new_weapons if name in new_jobs]
    if overlap:
        raise ValueError("무기와 직업에 같은 이름이 있습니다: " + ", ".join(overlap))
    if weapons is not None:
        set_guild_setting(guild_id, LOADOUT_WEAPONS_SETTING_KEY, new_weapons)
    if jobs is not None:
        set_guild_setting(guild_id, LOADOUT_JOBS_SETTING_KEY, new_jobs)


def reset_loadout_lists(guild_id: int) -> None:
    delete_guild_setting(guild_id, LOADOUT_WEAPONS_SETTING_KEY)
    delete_guild_setting(guild_id, LOADOUT_JOBS_SETTING_KEY)


async def process_loadout_selection(interaction: discord.Interaction, weapon_name: Optional[str], job_name: Optional[str]):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    member = interaction.user
    if not guild:
        await interaction.followup.send("❌ 서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return
    WEAPONS = loadout_weapons(guild)
    JOBS = loadout_jobs(guild)
    if (weapon_name and weapon_name not in WEAPONS) or (job_name and job_name not in JOBS and job_name not in LOADOUT_NONE_ALIASES):
        await interaction.followup.send("❌ 허용된 무기·직업만 선택할 수 있습니다.", ephemeral=True)
        return
    for name in (weapon_name, job_name):
        if name in WEAPONS + JOBS:
            existing = discord.utils.get(guild.roles, name=name)
            if existing and not is_self_service_role_allowed(guild, existing):
                await interaction.followup.send("❌ 운영용 또는 권한이 있는 역할은 직접 선택할 수 없습니다.", ephemeral=True)
                return

    if weapon_name:
        for w in WEAPONS:
            r = discord.utils.get(guild.roles, name=w)
            if r and r in member.roles and is_self_service_role_allowed(guild, r):
                try:
                    await member.remove_roles(r)
                except discord.Forbidden:
                    pass
        new_w_role = discord.utils.get(guild.roles, name=weapon_name) or await guild.create_role(name=weapon_name, permissions=discord.Permissions.none())
        if is_self_service_role_allowed(guild, new_w_role):
            try:
                await member.add_roles(new_w_role)
            except discord.Forbidden:
                pass

    if job_name:
        for j in JOBS:
            r = discord.utils.get(guild.roles, name=j)
            if r and r in member.roles and is_self_service_role_allowed(guild, r):
                try:
                    await member.remove_roles(r)
                except discord.Forbidden:
                    pass

        if job_name in JOBS:
            new_j_role = discord.utils.get(guild.roles, name=job_name) or await guild.create_role(name=job_name, permissions=discord.Permissions.none())
            if is_self_service_role_allowed(guild, new_j_role):
                try:
                    await member.add_roles(new_j_role)
                except discord.Forbidden:
                    pass

    active_weapon = weapon_name
    if not active_weapon:
        for w in WEAPONS:
            r = discord.utils.get(guild.roles, name=w)
            if r and r in member.roles:
                active_weapon = w
                break

    active_job = job_name
    if not active_job:
        for j in JOBS:
            r = discord.utils.get(guild.roles, name=j)
            if r and r in member.roles:
                active_job = j
                break

    chosen_tag = active_job if (active_job and active_job in JOBS) else active_weapon
    prefix = f"[{chosen_tag}] " if chosen_tag else ""
    cleaned_name = re.sub(r'^\[.*?\]\s*', '', member.display_name).strip()
    new_nickname = f"{prefix}{cleaned_name}"[:32]

    try:
        await member.edit(nick=new_nickname)
        nickname_msg = f"닉네임이 **{new_nickname}**(으)로 변경되었습니다!"
    except discord.Forbidden:
        nickname_msg = "(⚠️ 서버장 또는 봇보다 높은 역할이라 닉네임 자동 변경 불가)"

    summary = []
    if active_weapon:
        summary.append(f"무기: **{active_weapon}**")
    if active_job and active_job in JOBS:
        summary.append(f"직업: **{active_job}**")
    else:
        summary.append("직업: **전투직(없음)**")

    await interaction.followup.send(
        f"✅ 설정 완료! ({', '.join(summary)})\n🏷️ 적용된 태그: **{prefix.strip() or '없음'}**\n{nickname_msg}",
        ephemeral=True
    )

class WeaponSelect(discord.ui.Select):
    def __init__(self, weapons: Optional[List[str]] = None):
        weapons = WEAPONS if weapons is None else weapons
        options = [discord.SelectOption(label=w, description=f"{w} 무기 선택") for w in weapons]
        super().__init__(placeholder="🗡️ 무기를 선택하세요", min_values=1, max_values=1, options=options, row=0, custom_id="loadout_weapon_select")

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_weapon = self.values[0]
        await interaction.response.send_message(f"무기 **[{self.values[0]}]**(을)를 선택하셨습니다.", ephemeral=True)

class JobSelect(discord.ui.Select):
    def __init__(self, jobs: Optional[List[str]] = None):
        jobs = JOBS if jobs is None else jobs
        options = [
            discord.SelectOption(label=LOADOUT_NONE_JOB, description="생활직업 없음 (무기 태그 우선 적용)", value=LOADOUT_NONE_JOB)
        ] + [discord.SelectOption(label=j, description=f"{j} 직업 선택", value=j) for j in jobs]
        super().__init__(placeholder="🛠️ 직업을 선택하세요", min_values=1, max_values=1, options=options, row=1, custom_id="loadout_job_select")

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_job = self.values[0]
        await interaction.response.send_message(f"직업 **[{self.values[0]}]**(을)를 선택하셨습니다.", ephemeral=True)

class LoadoutConfirmButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="✅ 선택 완료 및 적용", style=discord.ButtonStyle.success, row=2, custom_id="loadout_confirm_btn")

    async def callback(self, interaction: discord.Interaction):
        view: LoadoutSelectView = self.view
        if not view.selected_weapon and not view.selected_job:
            await interaction.response.send_message("❌ 무기나 직업 중 최소 하나를 드롭다운에서 선택해 주세요!", ephemeral=True)
            return
        await process_loadout_selection(interaction, view.selected_weapon, view.selected_job)

class LoadoutSelectView(discord.ui.View):
    """guild를 주면 그 서버 목록으로, 없으면 기본 목록으로 만든다."""

    def __init__(self, guild=None):
        super().__init__(timeout=None)
        self.selected_weapon: Optional[str] = None
        self.selected_job: Optional[str] = None
        weapons = loadout_weapons(guild)
        if weapons:
            self.add_item(WeaponSelect(weapons))
        self.add_item(JobSelect(loadout_jobs(guild)))
        self.add_item(LoadoutConfirmButton())

class LoadoutButton(discord.ui.DynamicItem[discord.ui.Button], template=r"btn_loadout_(?P<category>weapon|job)_(?P<name>.+)"):
    """패널 버튼. custom_id에 무기·직업 이름이 들어 있어서 서버마다 목록이 달라도, 재시작해도 동작한다."""

    def __init__(self, category: str, item_name: str, label: Optional[str] = None,
                 style: discord.ButtonStyle = discord.ButtonStyle.secondary, row: Optional[int] = None):
        self.category = category
        self.item_name = item_name
        key = "none" if (category == "job" and item_name == LOADOUT_NONE_JOB) else item_name
        super().__init__(discord.ui.Button(
            label=label or item_name, style=style, row=row,
            custom_id=f"btn_loadout_{category}_{key}"[:100],
        ))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        category = match["category"]
        name = match["name"]
        if category == "job" and name == "none":
            name = LOADOUT_NONE_JOB
        return cls(category, name, label=item.label, style=item.style, row=item.row)

    async def callback(self, interaction: discord.Interaction):
        if self.category == "weapon":
            await process_loadout_selection(interaction, weapon_name=self.item_name, job_name=None)
        else:
            await process_loadout_selection(interaction, weapon_name=None, job_name=self.item_name)

class LoadoutPanelView(discord.ui.View):
    """guild를 주면 그 서버 목록으로 패널 버튼을 만든다. (무기 0~1줄, 직업 2~3줄, 해제 4줄)"""

    def __init__(self, guild=None):
        super().__init__(timeout=None)
        for idx, w in enumerate(loadout_weapons(guild)[:LOADOUT_MAX_ITEMS]):
            self.add_item(LoadoutButton("weapon", w, label=f"🗡️ {w}", style=discord.ButtonStyle.primary, row=idx // 5))
        for idx, j in enumerate(loadout_jobs(guild)[:LOADOUT_MAX_ITEMS]):
            self.add_item(LoadoutButton("job", j, label=f"🛠️ {j}", style=discord.ButtonStyle.success, row=2 + idx // 5))
        self.add_item(LoadoutButton("job", LOADOUT_NONE_JOB, label="⚔️ 전투직(직업해제)", style=discord.ButtonStyle.secondary, row=4))


def build_loadout_panel_embed(guild: discord.Guild) -> discord.Embed:
    weapons = loadout_weapons(guild)
    jobs = loadout_jobs(guild)
    lines = ["아래 버튼을 클릭하면 본인의 **무기/직업 역할과 닉네임 태그**가 즉시 변경됩니다!\n"]
    if weapons:
        lines.append("• **🗡️ 파란색 버튼** : 주무기 선택 (" + " · ".join(f"`{w}`" for w in weapons) + ")")
    if jobs:
        lines.append("• **🛠️ 초록색 버튼** : 생활직업 선택 (" + " · ".join(f"`{j}`" for j in jobs) + ")")
    lines.append("• **⚔️ 회색 버튼** : 생활직업 해제 (`전투직` - 무기 태그가 닉네임에 표시됨)")
    embed = discord.Embed(title="⚔️ 무기 & 생활직업 선택", description="\n".join(lines), color=MOMO_THEME_COLOR)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text="원하는 버튼을 누르면 본인에게만 완료 안내가 표시됩니다.")
    return embed


async def deploy_loadout_panel(guild: discord.Guild, channel: discord.TextChannel) -> str:
    """채널에 무기·직업 버튼 패널을 보내고 결과 안내 문구를 돌려준다."""
    if not loadout_weapons(guild) and not loadout_jobs(guild):
        return "❌ 무기와 직업 목록이 모두 비어 있습니다. 먼저 목록을 정해 주세요."
    try:
        await channel.send(embed=build_loadout_panel_embed(guild), view=LoadoutPanelView(guild))
    except discord.Forbidden:
        return f"⚠️ {channel.mention} 채널에 메시지를 보낼 권한이 없습니다."
    return f"✅ {channel.mention} 채널에 무기/직업 상시 선택 버튼 패널을 전송했습니다!"


async def _loadout_name_autocomplete(names: List[str], current: str, extra: List[str] = ()) -> List[app_commands.Choice[str]]:
    current = (current or "").strip()
    pool = list(names) + list(extra)
    return [app_commands.Choice(name=n, value=n) for n in pool if current in n][:25]


async def loadout_weapon_autocomplete(interaction: discord.Interaction, current: str):
    return await _loadout_name_autocomplete(loadout_weapons(interaction.guild), current)


async def loadout_job_autocomplete(interaction: discord.Interaction, current: str):
    return await _loadout_name_autocomplete(loadout_jobs(interaction.guild), current, ["전투직"])


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="무기직업선택", description="드롭다운 메뉴로 사용할 무기와 직업을 선택합니다.")
async def select_weapon_and_job(interaction: discord.Interaction):
    embed = discord.Embed(
        title="⚔️ 무기 & 직업 선택",
        description=(
            "아래 드롭다운에서 **무기**와 **직업**을 선택한 뒤\n"
            "**[선택 완료 및 적용]** 버튼을 눌러주세요!\n\n"
            "🏷️ **태그 표기 규칙:**\n"
            "• 직업이 있으면 **[직업]** 태그가 우선 표기됩니다.\n"
            "• 직업이 없거나 **'없음 (전투직)'**을 선택하면 **[무기]** 태그가 표기됩니다."
        ),
        color=MOMO_THEME_COLOR
    )
    await interaction.response.send_message(embed=embed, view=LoadoutSelectView(interaction.guild), ephemeral=True)


@bot.tree.command(name="무기직업", description="무기와 직업을 직접 텍스트로 지정합니다.")
@app_commands.describe(무기="선택할 무기 (서버에서 정한 목록)", 직업="선택할 직업 (서버에서 정한 목록, 또는 전투직)")
@app_commands.autocomplete(무기=loadout_weapon_autocomplete, 직업=loadout_job_autocomplete)
async def direct_set_loadout(interaction: discord.Interaction, 무기: Optional[str] = None, 직업: Optional[str] = None):
    if not 무기 and not 직업:
        await interaction.response.send_message("❌ 무기나 직업 중 최소 하나를 입력해 주세요!", ephemeral=True)
        return
    WEAPONS = loadout_weapons(interaction.guild)
    JOBS = loadout_jobs(interaction.guild)
    if 무기 and 무기 not in WEAPONS:
        await interaction.response.send_message(f"❌ 올바른 무기를 입력해 주세요. (가능: {', '.join(WEAPONS)})", ephemeral=True)
        return
    if 직업 and 직업 not in JOBS and 직업 not in ["전투직", "없음"]:
        await interaction.response.send_message(f"❌ 올바른 직업을 입력해 주세요. (가능: {', '.join(JOBS)}, 전투직)", ephemeral=True)
        return
    await process_loadout_selection(interaction, 무기, 직업)


@bot.tree.command(name="무기직업패널전송", description="[관리자 전용] 채널에 누구나 상시 클릭할 수 있는 무기·직업 선택 버튼 패널을 설치합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(채널="버튼 패널을 고정해 둘 텍스트 채널")
async def send_loadout_panel(interaction: discord.Interaction, 채널: discord.TextChannel):
    if not is_admin_or_mod(interaction):
        await interaction.response.send_message("❌ 관리자만 사용할 수 있습니다.", ephemeral=True)
        return

    notice = await deploy_loadout_panel(interaction.guild, 채널)
    await interaction.response.send_message(notice, ephemeral=True)
