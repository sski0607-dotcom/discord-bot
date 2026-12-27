# MOMO 봇 폴더 구조

카테고리 하나 = 파이썬 파일 하나. 어떤 기능을 고치려면 그 카테고리 파일 하나만 열면 됩니다.

```
bot.py                  실행 진입점 (python bot.py)
momo_app.py             봇 생성, 공통 설정·권한 헬퍼, 공유 상태, 이벤트(on_ready 등), 반복 작업
commands/               카테고리별 파일: 슬래시 명령어 + 그 버튼·모달·헬퍼
  voice.py                통화방 (개인 통화방, 통화시간, 주간 목표, 휴가 계산)
  vacation.py             휴가 신청·승인
  verification.py         인증 신청·관리자 검토
  scrim.py                내전 역할 패널, 내전·파티 모집
  ticket.py               티켓 문의
  settings.py             /설정 화면 전체 (운영 기준, 기능 스위치, 자동 설정 포함)
  moderation.py           공지·경고 관리
  games.py                사다리 게임
  utilities.py            밥추천·날씨 등
  loadout.py              무기·직업 선택
  ledger.py               대여 장부
  tax.py                  마을 세금 버튼 패널 (신고·승인·현황, 명령어 없음)
  system.py               !동기화, !초기화
  probation.py            수습 관리
  _context.py             bot 참조 도우미 (건드릴 일 없음)
features/               명령어 없이 여러 곳에서 같이 쓰는 기능
  database.py             서버별 DB 기록 저장·복원
  server_logs.py          서버 로그 (입·퇴장, 채널/역할, 채팅 삭제·수정)
  miniapp.py              미니앱 API (/miniapp/api/*)
  discord_backup.py       디스코드 채널 백업 (DISCORD_BACKUP_CHANNEL_ID 있을 때만)
  guild_site.py           쨈미나이 길드 사이트(/guild) 연결부 + 예약 5분 전 DM 알림 루프 (GUILD_WEB_ENABLED=1 일 때만)
guild_web.py, templates/guild.html, static/guild.*   쨈미나이 길드 사이트 본체 (꺼 두면 불러오지 않음)
  voice_password_panel.py 비밀번호 통화방 패널
guild_tax.py            마을 세금 계산 (명령어와 사이트가 함께 씀)
storage.py, subscription.py   (기존 그대로)
tests/                  테스트 (실제 DB 대신 임시 DB를 씀)
```

## 각 카테고리 파일의 모양

```python
from momo_app import *                 # 공통 설정·헬퍼·상태
from commands._context import bot      # bot 참조

if TYPE_CHECKING:                      # IDE 자동완성용 (실행에는 영향 없음)
    from commands.settings import SettingsBaseView

__all__ = [...]                        # 이 파일이 만든 이름 목록 (새로 만들면 여기에 추가)

# 기능 코드: 버튼·모달·헬퍼
# 슬래시 명령어
```

## 새 기능을 추가할 때

1. 기존 카테고리면 해당 `commands/카테고리.py` 안에 추가하고, 새로 만든 함수·클래스 이름을 맨 위 `__all__`에 넣습니다.
2. 새 카테고리면 `commands/새이름.py`를 위 모양대로 만들고 `momo_app.py` 맨 아래 `_MOMO_MODULES` 목록에 `'commands.새이름'`을 추가합니다.
   (`tests/test_command_module_layout.py`의 카테고리 목록·명령어 개수도 함께 고쳐 주세요.)
3. 다른 카테고리의 이름을 쓰면 실행에는 문제가 없지만, IDE 밑줄이 거슬리면 `if TYPE_CHECKING:` 아래에 import를 한 줄 추가하면 됩니다.

## IntelliJ IDEA에서 실행

1. File → Project Structure → SDK에서 프로젝트의 `.venv` 파이썬을 선택합니다.
2. Run → Edit Configurations → `+` → Python
   - Script path: 프로젝트 폴더의 `bot.py`
   - Working directory: 프로젝트 폴더 (`.env`가 있는 곳)
3. 테스트: 같은 방식으로 `+` → Python tests → Unittests, Target을 `tests` 폴더로 두거나
   터미널에서 `.venv\Scripts\python -m unittest discover -s tests -t .`
   (테스트는 자동으로 임시 DB를 써서, 실제 `data/bot.sqlite3`는 건드리지 않습니다.)
