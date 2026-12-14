"""쨈미나이봇 서버 전용 기본값.

이 코드는 모모봇 코드를 바탕으로 만든 쨈미나이봇 전용 버전입니다.
예전 쨈미나이봇(bot.py)에 코드로 박혀 있던 채널·역할 값을 여기서 기본값으로 넣어 줍니다.
Render 환경변수나 .env 에 같은 이름의 값이 있으면 그 값이 우선입니다.
(토큰·PIN 같은 비밀 값은 여기에 넣지 않습니다)
"""
import json
import os

# 예전 쨈미나이봇 DB 로그 채널 — 이제 디스코드 백업 채널로도 씁니다. 지우면 안 됩니다.
JEMINI_DB_CHANNEL_ID = "1569705414839242884"

JEMINI_DEFAULTS = {
    # 🏪 길드 사이트(/guild) 켜기
    "GUILD_WEB_ENABLED": "1",
    # 💾 기록을 DB 채널에도 남기고, 켤 때 DB 가 비어 있으면 채널에서 되살리기
    "DISCORD_BACKUP_CHANNEL_ID": JEMINI_DB_CHANNEL_ID,
    # 🌱 미니앱 API(/miniapp/api) — MINIAPP_API_TOKEN 이 있을 때만 실제로 열립니다
    "MOMO_ENABLE_LEGACY_MINIAPP": "1",
    # ⚙️ 예전에 코드에 박혀 있던 채널·역할 설정 (처음 켤 때 /설정 값으로 한 번 옮겨짐)
    "LEGACY_WARN_LOG_CHANNEL_ID": JEMINI_DB_CHANNEL_ID,
    "LEGACY_MEMBER_LOG_CHANNEL_ID": "1559201050643140669",
    "LEGACY_ANNOUNCEMENT_CHANNEL_ID": "1559080610335817779",
    "LEGACY_AFK_VOICE_CHANNEL_ID": "1569698118004514836",
    "LEGACY_JTC_TRIGGER_CHANNEL_ID": "1572255938457378886",
    "LEGACY_COMMAND_LOG_CHANNEL_ID": "1572255298436206745",
    "LEGACY_COMMAND_CHANNEL_RULES": json.dumps({
        "통화시간": 1569704533905383475,
        "경고확인": 1571529725241987232,
        "장부등록": 1572248610614284348,
        "장부목록": 1572248610614284348,
        "장부완료": 1572248610614284348,
        "장부삭제": 1572248610614284348,
    }, ensure_ascii=False),
    "LEGACY_TRACKED_ROLE_NAMES": "길드원,수습생",
    "LEGACY_VERIFICATION_ROLE_NAMES": "길드원,수습생,커뮤니티",
    # 👥 /설정 역할 칸 (비어 있을 때만 한 번 채움)
    "LEGACY_GUILD_MEMBER_ROLE_NAMES": "길드원",
    "LEGACY_PROBATION_ROLE_NAMES": "수습생",
    "LEGACY_COMMUNITY_ROLE_NAMES": "커뮤니티",
    # 예전 쨈미나이봇이 관리진으로 보던 역할 이름 낱말
    "LEGACY_STAFF_ROLE_KEYWORDS": "관리,운영진,길드장,부길드장,길마,부길마,서버장,매니저,스태프,staff,admin",
}


def apply_jemini_defaults() -> None:
    for key, value in JEMINI_DEFAULTS.items():
        if not (os.environ.get(key) or "").strip():
            os.environ[key] = value
