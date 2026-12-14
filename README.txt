MOMO 봇 점검 수정본
기준 코드: 2026-12-10에 전달된 bot.py 및 storage.py

포함 파일
- bot.py: 확인된 오류와 서버 초기화 보완 사항 반영
- storage.py: 사용자가 전달한 SQLite 모듈 그대로 포함

반영한 수정
1. /설정 명령어 등록
   - bot.tree.command 앞에 빠져 있던 @를 추가했습니다.
2. 명령어 전용 채널 설정 화면
   - CommandChannelSettingsView에서 정의되지 않은 channel_kind 참조를 제거했습니다.
3. 실행 중 신규 서버 초대 처리
   - on_guild_join 이벤트를 추가했습니다.
   - 새 서버의 설정 로드, 레거시 설정/이벤트 이전, 캐시 복원, 인원수 채널 갱신,
     기존 통화 세션 초기화, 임시 통화방 복원, 슬래시 명령어 동기화를 수행합니다.
4. 레거시 이벤트의 서버 ID 검증
   - 설정 및 감사 플래그 이벤트의 payload guild_id가 현재 이벤트를 읽는 서버와
     일치하는지 확인합니다. 불일치 이벤트는 다른 서버 설정에 반영하지 않습니다.
5. 미니앱 대상 서버 오선택 방지
   - GUILD_ID가 없을 때 bot.guilds[0]을 임의 선택하던 동작을 제거했습니다.
   - 미니앱을 사용할 경우 GUILD_ID를 명시해야 하며, 해당 서버를 찾지 못하면 오류를 반환합니다.

검증
- bot.py / storage.py Python compile 검사 통과
- /설정 데코레이터 AST 검사 통과
- CommandChannelSettingsView의 미정의 channel_kind 참조 제거 확인
- 임시 SQLite DB로 서버 2개의 설정 및 이벤트 조회 분리 테스트 통과
- 레거시 이벤트 중복 가져오기 방지 테스트 통과
- 실제 Discord 서버에 접속한 통합 테스트는 수행하지 않았습니다.

중요: 아직 판매용 멀티테넌트 웹 대시보드 완성본은 아닙니다.
- 현재 미니앱 API는 GUILD_ID로 지정한 단일 서버만 대상으로 합니다.
- API 인증은 MINIAPP_API_TOKEN 공통 토큰 방식이며, Discord OAuth2 로그인 및
  요청 사용자별 서버 소유자/관리자 권한 검증은 구현되어 있지 않습니다.
- 여러 고객 서버가 각자 자기 서버만 관리하는 웹 대시보드로 판매하려면
  OAuth2 로그인, 사용자의 서버 목록 확인, guild_id별 권한 검증, API 작업자 식별을
  추가해야 합니다. 공통 API 토큰을 브라우저 코드에 넣으면 안 됩니다.

배포 전 주의
- 기존 bot.py, storage.py, SQLite DB를 먼저 백업하세요.
- 두 파일을 프로젝트의 기존 bot.py / storage.py와 교체하세요.
- Render에서는 SQLite 파일이 재시작/재배포 후에도 유지되도록 Persistent Disk를 연결하고
  DATABASE_PATH를 해당 디스크 경로로 지정해야 합니다.
- 미니앱을 사용하는 기존 단일 서버 배포는 GUILD_ID를 반드시 지정하세요.
