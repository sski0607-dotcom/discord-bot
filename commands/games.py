"""MOMO 게임 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

__all__ = [
    'ladder_game',
]


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="사다리", description="현재 통화방에 있는 인원으로 사다리 타기를 진행합니다.")
@app_commands.describe(당첨인원="당첨될 인원수", 당첨항목="당첨 항목 이름 (기본값: 🎉 당첨)", 꽝항목="꽝 항목 이름 (기본값: ❌ 꽝)")
async def ladder_game(interaction: discord.Interaction, 당첨인원: int, 당첨항목: str = "🎉 당첨", 꽝항목: str = "❌ 꽝"):
    await interaction.response.defer()
    win_label = 당첨항목.strip()
    lose_label = 꽝항목.strip()
    if not win_label or not lose_label:
        await interaction.followup.send("❌ 항목 이름을 비워둘 수 없습니다.", ephemeral=True)
        return
    if win_label == lose_label:
        await interaction.followup.send("❌ **당첨 항목**과 **꽝 항목** 이름을 서로 다르게 입력해 주세요!", ephemeral=True)
        return
    if not interaction.user.voice or not interaction.user.voice.channel:
        await interaction.followup.send("❌ 먼저 음성 채널(통화방)에 접속한 뒤 사용해 주세요!", ephemeral=True)
        return

    voice_channel = interaction.user.voice.channel
    players = [m.display_name for m in voice_channel.members if not m.bot]
    total_count = len(players)
    if total_count < 2:
        await interaction.followup.send("❌ 통화방에 최소 2명 이상 있어야 합니다.", ephemeral=True)
        return
    if 당첨인원 <= 0 or 당첨인원 >= total_count:
        await interaction.followup.send(f"❌ 당첨 인원은 1명 이상 {total_count - 1}명 이하여야 합니다.", ephemeral=True)
        return

    lose_count = total_count - 당첨인원
    winner_flags = [True] * 당첨인원 + [False] * lose_count
    random.shuffle(winner_flags)

    result_lines = []
    winners = []
    for player, is_winner in zip(players, winner_flags):
        if is_winner:
            result_lines.append(f"👑 **{player}** ➔ **{win_label}**")
            winners.append(player)
        else:
            result_lines.append(f"👤 {player} ➔ {lose_label}")

    embed = discord.Embed(title=f"🪜 [{voice_channel.name}] 사다리 타기 결과", description="\n".join(result_lines), color=MOMO_THEME_COLOR)
    embed.add_field(name="🏆 최종 당첨자", value=", ".join(winners), inline=False)
    await interaction.followup.send(embed=embed)
