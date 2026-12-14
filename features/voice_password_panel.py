from __future__ import annotations

from typing import Callable, Iterable, Optional

import discord


PASSWORD_PANEL_MARKER = "MOMO_JTC_PASSWORD_PANEL_V1"
PASSWORD_PANEL_CUSTOM_ID = "momo:jtc:password-room-select:v1"


class PasswordRoomSelect(discord.ui.Select):
    """Persistent dropdown listing currently password-protected temporary voice rooms."""

    def __init__(self, modal_factory, password_rooms: Iterable[discord.VoiceChannel] = ()):
        rooms = list(password_rooms)[:25]
        options = [
            discord.SelectOption(
                label=room.name[:100],
                value=str(room.id),
                description="비밀번호 인증 후 입장",
                emoji="🔐",
            )
            for room in rooms
        ]
        disabled = not options
        if not options:
            options = [
                discord.SelectOption(
                    label="현재 비밀번호 통화방이 없습니다",
                    value="none",
                    description="방장이 통화방에 비밀번호를 설정하면 여기에 표시됩니다.",
                )
            ]

        super().__init__(
            placeholder="입장할 비밀번호 통화방을 선택하세요",
            min_values=1,
            max_values=1,
            options=options,
            disabled=disabled,
            custom_id=PASSWORD_PANEL_CUSTOM_ID,
            row=0,
        )
        self.modal_factory = modal_factory

    async def callback(self, interaction: discord.Interaction):
        selected = self.values[0] if self.values else "none"
        if selected == "none":
            await interaction.response.send_message(
                "현재 비밀번호가 설정된 통화방이 없습니다.",
                ephemeral=True,
            )
            return

        try:
            room_id = int(selected)
        except (TypeError, ValueError):
            await interaction.response.send_message(
                "통화방 선택 정보가 올바르지 않습니다. 패널을 새로고침해 주세요.",
                ephemeral=True,
            )
            return

        await interaction.response.send_modal(self.modal_factory(room_id))
        await self._reset_selection(interaction)

    async def _reset_selection(self, interaction: discord.Interaction):
        """디스코드는 이미 고른 항목을 다시 고르면 이벤트를 보내지 않는다.
        비밀번호를 틀린 뒤 같은 방을 다시 고를 수 있도록, 패널 메시지를 같은 내용으로
        다시 그려 드롭다운의 선택 표시를 지운다."""
        message = getattr(interaction, "message", None)
        if message is None:
            return
        fresh = PasswordRoomSelect(self.modal_factory, ())
        fresh.options = [
            discord.SelectOption(
                label=option.label,
                value=option.value,
                description=option.description,
                emoji=option.emoji,
            )
            for option in self.options
        ]
        fresh.disabled = self.disabled
        view = discord.ui.View(timeout=None)
        view.add_item(fresh)
        try:
            await message.edit(view=view)
        except discord.HTTPException:
            pass


class PasswordRoomPanelView(discord.ui.View):
    """Restart-persistent view for the waiting-room password panel."""

    def __init__(
        self,
        modal_factory,
        password_rooms: Iterable[discord.VoiceChannel] = (),
    ):
        super().__init__(timeout=None)
        self.add_item(PasswordRoomSelect(modal_factory, password_rooms))


async def ensure_password_room_panel(
    *,
    waiting_room: discord.VoiceChannel,
    password_rooms: Iterable[discord.VoiceChannel],
    modal_factory,
    stored_message_id: Optional[int],
    save_message_id: Callable[[int], None],
) -> bool:
    """Create or update exactly one marked persistent panel in the voice waiting-room chat."""
    guild = waiting_room.guild
    rooms = sorted(
        list(password_rooms),
        key=lambda room: (getattr(room, "position", 0), room.name.casefold()),
    )
    view = PasswordRoomPanelView(modal_factory, rooms)

    embed = discord.Embed(
        title="🔐 쨈미나이 · 비밀번호 통화방 입장",
        description=(
            "비밀번호가 설정된 통화방에 입장하려면 아래 목록에서 방을 선택하세요.\n"
            "비밀번호 입력창이 열리면 비밀번호를 입력하고 인증을 완료하면 자동으로 이동합니다.\n\n"
            "먼저 이 대기실에 입장한 상태에서 이용해 주세요."
        ),
        color=discord.Color.from_rgb(151, 130, 224),
    )
    if rooms:
        visible = [f"• 🔐 {room.name}" for room in rooms[:25]]
        embed.add_field(
            name=f"인증 가능한 통화방 ({len(rooms)}개)",
            value="\n".join(visible)[:1024],
            inline=False,
        )
        if len(rooms) > 25:
            embed.set_footer(text="목록에는 최대 25개 통화방만 표시됩니다.")
    else:
        embed.add_field(
            name="현재 인증 가능한 통화방",
            value="비밀번호가 설정된 통화방이 없습니다. 방장이 통화방 관리에서 비밀번호를 설정하면 자동으로 표시됩니다.",
            inline=False,
        )
    embed.set_footer(text=PASSWORD_PANEL_MARKER)

    message = None
    if stored_message_id:
        try:
            message = await waiting_room.fetch_message(int(stored_message_id))
        except discord.NotFound:
            message = None
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(
                f"[JTC 비밀번호 패널 기존 메시지 조회 실패] guild={guild.id}: {exc}",
                flush=True,
            )

    # DB에 메시지 ID가 없거나 오래된 경우, 기존 패널을 찾아 중복 게시를 방지한다.
    if message is None:
        try:
            async for candidate in waiting_room.history(limit=50, oldest_first=False):
                if candidate.author.bot and any(
                    (item.footer.text or "") == PASSWORD_PANEL_MARKER
                    for item in candidate.embeds
                ):
                    message = candidate
                    break
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(
                f"[JTC 비밀번호 패널 기존 패널 검색 실패] guild={guild.id}: {exc}",
                flush=True,
            )

    try:
        if message is not None:
            await message.edit(
                content=None,
                embed=embed,
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            message = await waiting_room.send(
                embed=embed,
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        save_message_id(message.id)
        print(
            f"[JTC 비밀번호 패널 동기화] guild={guild.id} "
            f"channel={waiting_room.id} message={message.id} rooms={len(rooms)}",
            flush=True,
        )
        return True
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(
            f"[JTC 비밀번호 패널 전송/수정 실패] guild={guild.id} "
            f"channel={waiting_room.id}: {type(exc).__name__}: {exc}",
            flush=True,
        )
        return False
