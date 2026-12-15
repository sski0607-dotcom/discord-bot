"""쨈미나이 패치노트 카테고리: 게임 패치노트를 모아서 요약하고, 우리 서버와 길드 사이트에 올린다.

패치노트는 공식 서버의 포럼 채널(인증한 사람만 보임)에 글 하나 + 이어지는 메시지 여러 개로
올라온다. 우리 봇은 그 서버에 없으므로 두 가지 방법으로 받는다.

  1. 우클릭 메뉴 "패치노트 담기" — 봇을 '내 앱(사용자 설치)'으로 추가해 두면 어느 서버에서든
     메시지를 우클릭 → 앱 → 패치노트 담기 로 하나씩 모은다. 다 모았으면 안내의
     [요약 올리기] 버튼을 누른다.
  2. 붙여넣기 — `/패치노트설정` 에서 정한 입력 채널에 글 전체를 복사해 붙여넣는다
     (길어서 message.txt 로 바뀌어도 읽는다).

요약은 GEMINI_API_KEY 가 있으면 Gemini 로, 없으면 굵은 소제목·첫 줄만 뽑는 간단 요약으로 한다.
결과는 `/패치노트설정` 의 알림 채널에 임베드로 올리고, PATCH_NOTE 기록으로 저장해 길드
사이트(/guild 의 📋 패치노트 탭)에서도 보인다.

어느 서버의 관리진만 쓸 수 있는지: PATCH_NOTE_GUILD_ID → GUILD_ID → (GUILD_WEB_ENABLED=1 이면) 봇의 첫 서버.
셋 다 없으면(공개용 봇) 이 기능은 꺼져 있고 우클릭 메뉴도 등록하지 않는다.
"""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

__all__ = [
    'PATCH_NOTE_PREFIX',
    'PATCH_NOTE_CHANNEL_KEY',
    'PATCH_NOTE_INPUT_CHANNEL_KEY',
    'PATCH_NOTE_PENDING',
    'patch_note_home_guild_id',
    'patch_note_message_text',
    'patch_note_rule_summary',
    'patch_note_summarize',
    'patch_note_list',
    'patch_note_publish',
    'patch_note_embed',
    'momo_is_user_install_command',
    'momo_sync_global_user_commands',
    'PatchNoteCollectView',
    'patch_note_collect',
    'patch_note_settings',
]

PATCH_NOTE_PREFIX = "PATCH_NOTE"
PATCH_NOTE_CHANNEL_KEY = "patch_note_channel_id"
PATCH_NOTE_INPUT_CHANNEL_KEY = "patch_note_input_channel_id"
PATCH_NOTE_GLOBAL_SYNC_KEY = "user_install_command_sync_hash"
PATCH_NOTE_MODEL = os.getenv("PATCH_NOTE_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
PATCH_NOTE_MAX_INPUT_CHARS = 60000        # 패치노트 한 건 상한 (여러 메시지를 합친 글자 수)
PATCH_NOTE_PENDING_TTL = 60 * 60          # 담아 둔 메시지는 1시간 지나면 비운다
PATCH_NOTE_COLOR = discord.Color.from_rgb(120, 144, 255)

# 사람별로 담아 둔 메시지: {user_id: {"updated": ts, "title": str, "url": str, "messages": {id: text}}}
PATCH_NOTE_PENDING: Dict[int, dict] = {}


def patch_note_home_guild_id() -> int:
    """요약을 올릴 우리 서버. PATCH_NOTE_GUILD_ID → GUILD_ID → (길드 사이트를 켰으면) 봇의 첫 서버.

    길드 사이트(/guild)와 같은 규칙이다. 셋 다 없으면 0(기능 꺼짐) — 공개용 봇은 여기에 해당한다.
    """
    raw = os.getenv("PATCH_NOTE_GUILD_ID", "").strip()
    try:
        if raw and int(raw):
            return int(raw)
    except ValueError:
        pass
    if GUILD_ID:
        return int(GUILD_ID)
    if os.getenv("GUILD_WEB_ENABLED", "0").strip() == "1":
        guilds = getattr(bot, "guilds", None) or []
        if guilds:
            return int(guilds[0].id)
    return 0


# ---------------------------------------------------------------------------
# 메시지에서 글 뽑기
# ---------------------------------------------------------------------------

def _component_texts(component) -> List[str]:
    """새 디스코드 메시지 구성요소(텍스트 표시·컨테이너)에 들어 있는 글을 모두 꺼낸다."""
    out: List[str] = []
    content = getattr(component, "content", None)
    if isinstance(content, str) and content.strip():
        out.append(content)
    for attr in ("children", "components"):
        for child in getattr(component, attr, None) or []:
            out.extend(_component_texts(child))
    accessory = getattr(component, "accessory", None)
    if accessory is not None:
        out.extend(_component_texts(accessory))
    return out


def patch_note_message_text(message) -> str:
    """메시지 한 개의 본문(일반 글 + 임베드 + 새 구성요소)을 한 덩어리 글로 만든다."""
    parts: List[str] = []
    if getattr(message, "content", None):
        parts.append(message.content)
    for embed in getattr(message, "embeds", None) or []:
        if getattr(embed, "title", None):
            parts.append(f"## {embed.title}")
        if getattr(embed, "description", None):
            parts.append(embed.description)
        for field in getattr(embed, "fields", None) or []:
            parts.append(f"**{field.name}**\n{field.value}")
    for component in getattr(message, "components", None) or []:
        parts.extend(_component_texts(component))
    # 다른 서버에서 '전달'된 메시지는 원본 내용이 스냅샷으로 들어 있다.
    for snapshot in getattr(message, "message_snapshots", None) or []:
        text = patch_note_message_text(snapshot)
        if text:
            parts.append(text)
    return "\n".join(part.strip() for part in parts if part and part.strip())


# ---------------------------------------------------------------------------
# 요약
# ---------------------------------------------------------------------------

_SUMMARY_SYSTEM = (
    "너는 한국어 게임 길드의 공지 담당이다. 게임 패치노트를 길드원이 30초 안에 읽을 수 있게 요약한다.\n"
    "- title: '12/17 패치 | 활·도끼 개편' 처럼 날짜와 핵심을 담은 40자 이내 제목.\n"
    "- highlights: 길드원 플레이에 영향이 큰 변경부터 3~8개. 한 줄(70자 이내)씩, 수치 변화는 '380 → 없음'처럼 "
    "숫자를 남긴다. 직업·무기 상향/하향은 꼭 넣고, 단순 문구 수정·자잘한 버그는 뺀다.\n"
    "- 패치노트에 없는 내용은 절대 지어내지 않는다. 존댓말 대신 '~함/~됨' 체로 짧게 쓴다."
)

_SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "highlights": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "highlights"],
    "additionalProperties": False,
}

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_BULLET_RE = re.compile(r"^\s*(?:[-*•·]|\d+[.)])\s+")
_DATE_RE = re.compile(r"(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})")


def _clean_line(line: str) -> str:
    line = _BULLET_RE.sub("", line)
    line = _BOLD_RE.sub(r"\1", line)
    line = line.lstrip("#").strip()
    return line.replace("__", "").strip()


def patch_note_rule_summary(text: str, title: str = "") -> dict:
    """AI 없이 쓰는 간단 요약: 소제목마다 첫 번째 항목 한 줄씩 (최대 8줄)."""
    highlights: List[str] = []
    heading = ""
    used_heading = False
    for raw in (text or "").splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        is_bullet = bool(_BULLET_RE.match(raw))
        is_heading = (stripped.startswith("#")
                      or (not is_bullet and _BOLD_RE.fullmatch(stripped) is not None)
                      or (not is_bullet and len(stripped) <= 25 and not stripped.endswith(("다.", "요.", "."))))
        if is_heading:
            heading = _clean_line(stripped)
            used_heading = False
            continue
        if is_bullet and not used_heading and raw[:1] not in (" ", "\t"):
            line = _clean_line(stripped)
            if not line:
                continue
            highlights.append(f"[{heading}] {line}" if heading else line)
            used_heading = True
        if len(highlights) >= 8:
            break
    if not highlights:
        highlights = [_clean_line(line) for line in (text or "").splitlines() if _clean_line(line)][:5]
    return {"title": (title or "새 패치노트").strip()[:80], "highlights": [h[:120] for h in highlights]}


def _gemini_api_key() -> str:
    return (os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", "")).strip()


async def patch_note_summarize(text: str, title: str = "") -> dict:
    """{"title", "highlights", "method"} 를 돌려준다. Gemini 가 안 되면 간단 요약으로 대신한다."""
    text = (text or "")[:PATCH_NOTE_MAX_INPUT_CHARS]
    api_key = _gemini_api_key()
    if api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            response = await client.aio.models.generate_content(
                model=PATCH_NOTE_MODEL,
                contents=f"<title>{title}</title>\n<patch_note>\n{text}\n</patch_note>",
                config=types.GenerateContentConfig(
                    system_instruction=_SUMMARY_SYSTEM,
                    response_mime_type="application/json",
                    response_json_schema=_SUMMARY_SCHEMA,
                    max_output_tokens=4000,
                ),
            )
            raw = getattr(response, "text", None) or ""
            if raw:
                data = json.loads(raw)
                highlights = [str(h).strip() for h in data.get("highlights") or [] if str(h).strip()]
                if highlights:
                    return {
                        "title": (str(data.get("title") or "").strip() or title or "새 패치노트")[:80],
                        "highlights": highlights[:8],
                        "method": "ai",
                    }
            print("[패치노트] AI 요약 결과가 비어 간단 요약으로 대신합니다.", flush=True)
        except Exception:
            print("[패치노트] AI 요약 실패, 간단 요약으로 대신합니다:\n" + traceback.format_exc(), flush=True)
    result = patch_note_rule_summary(text, title)
    result["method"] = "rule"
    return result


# ---------------------------------------------------------------------------
# 저장·게시
# ---------------------------------------------------------------------------

def patch_note_list(guild_id: Optional[int] = None, limit: int = 20) -> List[dict]:
    """저장된 요약을 최신순으로 (길드 사이트의 패치노트 탭이 읽는다)."""
    guild_id = int(guild_id or patch_note_home_guild_id() or 0)
    if not guild_id:
        return []
    items: List[dict] = []
    head = PATCH_NOTE_PREFIX + ":"
    for footer in storage.get_event_footers(guild_id):
        if not footer.startswith(head):
            continue
        try:
            items.append(json.loads(footer[len(head):]))
        except ValueError:
            continue
    items.reverse()
    return items[:max(1, int(limit))]


def patch_note_embed(entry: dict) -> discord.Embed:
    lines = "\n".join(f"• {line}" for line in entry.get("highlights") or [])
    embed = discord.Embed(title=f"📋 {entry.get('title') or '패치노트 요약'}", description=lines[:4000],
                          color=PATCH_NOTE_COLOR)
    if entry.get("source_url"):
        embed.add_field(name="원문", value=f"[패치노트 원문 보기]({entry['source_url']})", inline=False)
    footer = "AI 요약 · 정확한 수치는 원문을 확인하세요" if entry.get("method") == "ai" else "핵심 항목 자동 정리"
    embed.set_footer(text=footer)
    return embed


async def patch_note_publish(text: str, *, title: str = "", source_url: str = "",
                             source_ids: Optional[List[int]] = None, author_name: str = "") -> dict:
    """요약해서 저장하고 알림 채널에 올린다. {"ok", "error", "entry", "channel_id"} 를 돌려준다."""
    guild_id = patch_note_home_guild_id()
    if not guild_id:
        return {"ok": False, "error": "패치노트를 올릴 서버(GUILD_ID)가 설정되지 않았어요."}
    if not (text or "").strip():
        return {"ok": False, "error": "요약할 내용이 없어요."}
    source_ids = sorted(int(i) for i in source_ids or [])
    if source_ids:
        for old in patch_note_list(guild_id, limit=50):
            if old.get("source_ids") and int(old["source_ids"][0]) == source_ids[0]:
                return {"ok": False, "error": f"이미 올린 패치노트예요: {old.get('title')}"}

    summary = await patch_note_summarize(text, title)
    entry = {
        "title": summary["title"],
        "highlights": summary["highlights"],
        "method": summary.get("method", "rule"),
        "source_title": (title or "")[:120],
        "source_url": source_url or "",
        "source_ids": [str(i) for i in source_ids],
        "posted_by": author_name or "",
        "created_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
    }
    storage.append_event(guild_id, PATCH_NOTE_PREFIX, entry)

    channel_id = get_guild_setting(guild_id, PATCH_NOTE_CHANNEL_KEY)
    posted = False
    if channel_id:
        channel = bot.get_channel(int(channel_id))
        if channel is None:
            try:
                channel = await bot.fetch_channel(int(channel_id))
            except Exception:
                channel = None
        if channel is not None:
            try:
                await channel.send(embed=patch_note_embed(entry))
                posted = True
            except Exception:
                print("[패치노트] 알림 채널 전송 실패:\n" + traceback.format_exc(), flush=True)
    return {"ok": True, "entry": entry, "channel_id": int(channel_id or 0), "posted": posted}


def _publish_result_text(result: dict) -> str:
    if not result.get("ok"):
        return f"❌ {result.get('error')}"
    entry = result["entry"]
    where = f"<#{result['channel_id']}>" if result.get("posted") else "길드 사이트(알림 채널은 `/패치노트설정`에서 지정)"
    return f"✅ **{entry['title']}** 요약을 {where}에 올렸어요."


# ---------------------------------------------------------------------------
# 권한
# ---------------------------------------------------------------------------

async def _home_admin(user) -> bool:
    """우리 서버(PATCH_NOTE_GUILD_ID / GUILD_ID)의 관리진인지 — 다른 서버에서 눌러도 이걸로 본다."""
    guild = bot.get_guild(patch_note_home_guild_id()) if patch_note_home_guild_id() else None
    if guild is None:
        return False
    member = guild.get_member(user.id)
    if member is None:
        try:
            member = await guild.fetch_member(user.id)
        except Exception:
            return False
    return is_momo_admin(member)


# ---------------------------------------------------------------------------
# 우클릭 "패치노트 담기" + [요약 올리기] 버튼
# ---------------------------------------------------------------------------

def _pending_for(user_id: int) -> dict:
    now = time.time()
    for uid in [uid for uid, row in PATCH_NOTE_PENDING.items() if now - row.get("updated", 0) > PATCH_NOTE_PENDING_TTL]:
        PATCH_NOTE_PENDING.pop(uid, None)
    return PATCH_NOTE_PENDING.setdefault(int(user_id), {"updated": now, "title": "", "url": "", "messages": {}})


def _pending_status(row: dict) -> str:
    count = len(row["messages"])
    chars = sum(len(t) for t in row["messages"].values())
    title = f"\n글 제목: **{row['title']}**" if row.get("title") else ""
    return (f"📥 패치노트 메시지 **{count}개** 담음 ({chars:,}자){title}\n"
            "이어지는 메시지도 우클릭 → 앱 → **패치노트 담기**로 더 담고, 다 담았으면 **요약 올리기**를 눌러 주세요.")


class PatchNoteCollectView(discord.ui.View):
    def __init__(self, owner_id: int):
        super().__init__(timeout=PATCH_NOTE_PENDING_TTL)
        self.owner_id = int(owner_id)

    @discord.ui.button(label="요약 올리기", style=discord.ButtonStyle.primary, emoji="📋")
    async def publish(self, interaction: discord.Interaction, button: discord.ui.Button):
        row = PATCH_NOTE_PENDING.get(interaction.user.id)
        if not row or not row["messages"]:
            await interaction.response.edit_message(content="담아 둔 메시지가 없어요. 패치노트를 우클릭해서 다시 담아 주세요.", view=None)
            return
        await interaction.response.edit_message(content="⏳ 요약하는 중이에요… (10초 정도 걸려요)", view=None)
        ids = sorted(row["messages"])
        text = "\n\n".join(row["messages"][i] for i in ids)
        result = await patch_note_publish(text, title=row.get("title", ""), source_url=row.get("url", ""),
                                          source_ids=ids, author_name=str(interaction.user))
        if result.get("ok"):
            PATCH_NOTE_PENDING.pop(interaction.user.id, None)
        await interaction.edit_original_response(content=_publish_result_text(result),
                                                 view=None if result.get("ok") else PatchNoteCollectView(self.owner_id))

    @discord.ui.button(label="비우기", style=discord.ButtonStyle.secondary)
    async def reset(self, interaction: discord.Interaction, button: discord.ui.Button):
        PATCH_NOTE_PENDING.pop(interaction.user.id, None)
        await interaction.response.edit_message(content="🧹 담아 둔 메시지를 비웠어요.", view=None)


@bot.tree.context_menu(name="패치노트 담기")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def patch_note_collect(interaction: discord.Interaction, message: discord.Message):
    if not patch_note_home_guild_id():
        await interaction.response.send_message("❌ 이 봇에서는 패치노트 기능이 꺼져 있어요.", ephemeral=True)
        return
    if not await _home_admin(interaction.user):
        await interaction.response.send_message("❌ 길드 관리진만 패치노트를 올릴 수 있어요.", ephemeral=True)
        return
    text = patch_note_message_text(message)
    if not text:
        await interaction.response.send_message("❌ 이 메시지에서 글을 찾지 못했어요.", ephemeral=True)
        return
    row = _pending_for(interaction.user.id)
    row["updated"] = time.time()
    row["messages"][int(message.id)] = text
    channel = getattr(message, "channel", None) or interaction.channel
    is_thread = isinstance(channel, discord.Thread) or getattr(channel, "type", None) in (
        discord.ChannelType.public_thread, discord.ChannelType.private_thread, discord.ChannelType.news_thread)
    thread_name = (getattr(channel, "name", "") or "") if is_thread else ""
    if int(message.id) == min(row["messages"]) or not row.get("url"):
        row["url"] = message.jump_url
    # 포럼 글이면 글 제목(스레드 이름)이 곧 패치노트 제목이다. 없으면 본문 첫 줄의 날짜 줄을 쓴다.
    if thread_name:
        row["title"] = thread_name
    elif not row.get("title"):
        first_line = next((_clean_line(l) for l in text.splitlines() if _clean_line(l)), "")
        if _DATE_RE.search(first_line):
            row["title"] = first_line[:120]
    await interaction.response.send_message(_pending_status(row), view=PatchNoteCollectView(interaction.user.id),
                                            ephemeral=True)


# ---------------------------------------------------------------------------
# 붙여넣기 입력 채널
# ---------------------------------------------------------------------------

async def _attachment_texts(message: discord.Message) -> List[str]:
    out = []
    for att in message.attachments or []:
        name = (att.filename or "").lower()
        if not (name.endswith(".txt") or name.endswith(".md") or (att.content_type or "").startswith("text/")):
            continue
        if att.size and att.size > 200_000:
            continue
        try:
            out.append((await att.read()).decode("utf-8", errors="replace"))
        except Exception:
            continue
    return out


@bot.listen("on_message")
async def patch_note_input_listener(message: discord.Message):
    if message.author.bot or not message.guild or message.guild.id != patch_note_home_guild_id():
        return
    input_id = get_guild_setting(message.guild.id, PATCH_NOTE_INPUT_CHANNEL_KEY)
    if not input_id or int(input_id) != message.channel.id:
        return
    if not is_momo_admin(message.author):
        return
    text = "\n\n".join(t for t in [patch_note_message_text(message), *await _attachment_texts(message)] if t)
    if len(text.strip()) < 30:
        return
    first_line = next((_clean_line(l) for l in text.splitlines() if _clean_line(l)), "")
    title = first_line if _DATE_RE.search(first_line) else ""
    try:
        await message.add_reaction("⏳")
    except Exception:
        pass
    result = await patch_note_publish(text, title=title, author_name=str(message.author))
    try:
        await message.remove_reaction("⏳", bot.user)
        await message.add_reaction("✅" if result.get("ok") else "❌")
        if not result.get("ok"):
            await message.reply(_publish_result_text(result), mention_author=False, delete_after=15)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 사용자 설치 명령어(우클릭 메뉴)는 '전역'으로만 등록한다
# ---------------------------------------------------------------------------

def momo_is_user_install_command(command) -> bool:
    installs = getattr(command, "allowed_installs", None)
    return bool(installs is not None and getattr(installs, "user", False))


async def momo_sync_global_user_commands(force: bool = False) -> Optional[int]:
    """사용자 설치 명령어만 전역으로 등록한다 (다른 서버에서도 우클릭 메뉴가 보이게).

    서버용 슬래시 명령어는 지금처럼 서버마다 따로 등록하므로, 전역에는 이것들만 올린다.
    패치노트 기능이 꺼진 봇(GUILD_ID 없음)은 아무 것도 하지 않는다. 바뀐 게 없으면 None.
    """
    if not patch_note_home_guild_id():
        return None
    commands_ = [cmd for cmd in bot.tree.get_commands() if momo_is_user_install_command(cmd)]
    payload = [cmd.to_dict(bot.tree) for cmd in commands_]
    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
                            .encode("utf-8")).hexdigest()
    if not force and storage.get_setting(0, PATCH_NOTE_GLOBAL_SYNC_KEY) == digest:
        return None
    application_id = bot.application_id or (bot.user.id if bot.user else None)
    if not application_id:
        return None
    await bot.http.bulk_upsert_global_commands(application_id, payload=payload)
    storage.set_setting(0, PATCH_NOTE_GLOBAL_SYNC_KEY, digest)
    return len(payload)


# ---------------------------------------------------------------------------
# 슬래시 명령어
# ---------------------------------------------------------------------------

@bot.tree.command(name="패치노트설정", description="[관리진 전용] 패치노트 요약을 올릴 채널과 붙여넣기 입력 채널을 정합니다.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(알림채널="요약 임베드를 올릴 채널", 입력채널="패치노트 전문을 붙여넣으면 요약해 주는 채널 (선택)")
async def patch_note_settings(interaction: discord.Interaction, 알림채널: discord.TextChannel,
                              입력채널: Optional[discord.TextChannel] = None):
    if not interaction.guild or not is_momo_admin(interaction.user):
        await interaction.response.send_message("❌ 관리진만 설정할 수 있어요.", ephemeral=True)
        return
    set_guild_setting(interaction.guild.id, PATCH_NOTE_CHANNEL_KEY, 알림채널.id)
    if 입력채널 is not None:
        set_guild_setting(interaction.guild.id, PATCH_NOTE_INPUT_CHANNEL_KEY, 입력채널.id)
    lines = [f"✅ 패치노트 요약은 {알림채널.mention} 에 올라가요."]
    if 입력채널 is not None:
        lines.append(f"📝 {입력채널.mention} 에 패치노트 전문을 붙여넣으면 요약해서 올려요. (관리진 글만)")
    if interaction.guild.id != patch_note_home_guild_id():
        lines.append("⚠️ 이 서버는 패치노트를 받는 서버(GUILD_ID)가 아니라서 실제로는 쓰이지 않아요.")
    if not _gemini_api_key():
        lines.append("ℹ️ GEMINI_API_KEY 가 없어서 지금은 AI 없이 소제목별 첫 줄만 뽑아 정리해요.")
    await interaction.response.send_message("\n".join(lines), ephemeral=True)
