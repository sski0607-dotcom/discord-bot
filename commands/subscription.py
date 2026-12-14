"""MOMO 구독 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

__all__ = [
    'momo_subscription_info',
]


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.tree.command(name="구독정보", description="현재 서버의 MOMO 구독 등급과 이용 가능 기능을 확인합니다.")
@app_commands.guild_only()
async def momo_subscription_info(interaction: discord.Interaction):
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message("서버 안에서만 사용할 수 있습니다.", ephemeral=True)
        return

    record = momo_get_subscription(guild.id)
    effective = momo_subscription.effective_plan(record)
    info = momo_subscription.PLAN_INFO[effective]
    raw_plan = momo_subscription.normalize_plan(record.get("plan_key", "free"))

    embed = discord.Embed(
        title="☾ MOMO 구독 정보",
        description=f"**{guild.name}** 서버에 적용된 구독 정보입니다.",
        color=MOMO_THEME_COLOR,
    )
    embed.add_field(name="현재 이용 등급", value=f"**{info['name']} · {info['label']}**", inline=True)
    embed.add_field(name="구독 상태", value="🟢 활성", inline=True)
    embed.add_field(name="시작일", value=str(record.get("started_at") or "기록 없음")[:10], inline=True)

    free_features = momo_subscription.feature_labels("free")
    feature_text = "\n".join(f"• {label}" for label in free_features)
    if len(feature_text) > 1000:
        feature_text = feature_text[:997] + "..."
    embed.add_field(name="FREE 포함 기능", value=feature_text or "기본 봇 기능", inline=False)
    embed.add_field(
        name="추가 요금제",
        value=(
            "STANDARD — 웹 관리자 대시보드·상점·예약 기능 (출시 준비 중)\n"
            "PREMIUM — 은행·대출·광물·나무 의뢰 등 (출시 준비 중)"
        ),
        inline=False,
    )
    embed.set_footer(text="현재 MOMO는 FREE 요금제만 운영합니다. 유료 요금제는 아직 판매하지 않습니다.")
    await interaction.response.send_message(embed=embed, ephemeral=True)
