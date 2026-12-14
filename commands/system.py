"""MOMO 시스템 (동기화) 카테고리: 슬래시 명령어와 그 기능(버튼·모달·헬퍼)을 한 파일에 둡니다."""

from momo_app import *  # noqa: F401,F403  공통 설정·헬퍼·상태 (momo_app.py)
from commands._context import bot  # 실행 중 교체된 bot도 항상 따라가는 참조

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # IntelliJ/PyCharm 자동완성·이동용. 실행할 때는 momo_app이 이름을 연결해 줍니다.
    from features.database import (  # noqa: F401
        fetch_database_from_channel,
    )

__all__ = [
    'manual_sync',
    'clean_sync',
]


# =====================================================================
# 슬래시 명령어
# =====================================================================

@bot.command(name="동기화")
@commands.guild_only()
@commands.check(lambda ctx: is_momo_admin(ctx.author))
async def manual_sync(ctx):
    try:
        synced_count = await momo_sync_guild_commands(ctx.guild, force=True)
        _, v_records = await fetch_database_from_channel(ctx.guild)
        VOICE_DAILY_CACHE[ctx.guild.id] = v_records
        await ctx.send(f"✅ 이 서버에 **{synced_count}개**의 슬래시 명령어를 등록했습니다! 디스코드 새로고침(Ctrl+R) 후 확인해 보세요.")
    except Exception as e:
        await ctx.send(f"❌ 동기화 실패: {e}")


@bot.command(name="초기화")
@commands.is_owner()
async def clean_sync(ctx):
    try:
        await ctx.bot.http.bulk_upsert_global_commands(ctx.bot.user.id, [])
        await ctx.send("🧹 전역에 남아있던 중복 찌꺼기 명령어를 삭제했습니다! 이제 `!동기화`를 입력하세요.")
    except Exception as e:
        await ctx.send(f"❌ 초기화 실패: {e}")


@manual_sync.error
@clean_sync.error
async def sync_permission_error(ctx, error):
    if isinstance(error, commands.CheckFailure):
        await ctx.send("❌ 이 명령어를 실행할 권한이 없습니다. 전역 초기화는 봇 소유자만 사용할 수 있습니다.")
