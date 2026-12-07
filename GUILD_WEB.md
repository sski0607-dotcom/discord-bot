# ⚒️ 길드 웹사이트 (`/guild`)

`bot.py` 의 Flask 앱에 `guild_web.py` 로 마운트되는 길드원용 웹사이트입니다.
기존 `/`(헬스체크) 와 `/miniapp/api/*` 는 그대로 동작합니다.

- 주소: `https://jemini-bot-2.onrender.com/guild`
- 파일: `guild_web.py`(서버), `templates/guild.html`, `static/guild.css`, `static/guild.js`
- 테스트: `python -m unittest tests.test_guild_web -v`

## 기능

| 탭 | 내용 |
| --- | --- |
| ⚒️ 대장장이 예약 | 대장장이가 날짜·시작·종료·코멘트로 제작 시간을 열고 닫음. 길드원은 대장장이별로 열린 시간에서 1시간/2시간을 골라 예약. 서버에서 겹침 차단(409), 본인 예약 취소, 대장장이의 취소/완료, 관리진 전체 관리 |
| 🏖️ 휴가 현황 | `VOICE_EXEMPTIONS` 의 현재 휴가(오늘까지 유효) 목록 |
| 📒 대여 장부 | `LEDGER_RECORDS` 전체/미상환/완료 필터, 디스코드 #대여장부 DB 연동 배지·새로고침, 관리진의 `상환 완료` 처리 |
| 🛡️ 관리진 설정 | 대장장이 역할명(기본 `대장장이`), 비로그인 공개 열람(기본 꺼짐), 1회 최대 예약 시간(1·2시간), 공지 문구 |

## 로그인 / 권한

- Discord OAuth2(`identify`)로 로그인하고, 봇이 보는 길드 멤버 정보로 역할을 판별합니다.
- 관리진: `administrator` · `manage_guild` · `moderate_members` · `kick_members` 보유자
- 대장장이: 설정된 역할명이 역할 이름에 포함된 길드원 (관리진 포함)
- 일반 길드원: 길드 멤버 전체
- 필요 환경변수(기존 `admin_web.py` 와 동일): `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, `DISCORD_REDIRECT_URI`, `GUILD_ID`
  - 세션 유지를 위해 `WEB_SESSION_SECRET`(32자 이상)을 권장합니다. 없으면 임시 키를 쓰므로 재배포 시 다시 로그인해야 합니다.
  - `DISCORD_REDIRECT_URI` 가 `/admin/callback` 이어도 되도록 `/guild/callback`, `/admin/callback`, 환경변수 경로를 모두 같은 핸들러로 연결합니다.
  - 위 값이 없어도 봇은 죽지 않고 `/guild` 로그인만 503 안내를 보여줍니다.

## 영구 저장 (DB 채널)

모든 변경은 `WARN_LOG_CHANNEL_ID` 채널에 아래 형식의 임베드로 기록됩니다.

```
footer: FORGE_LOG:{"action":"slot_open|slot_close|reserve|cancel|done|settings", ...}
```

`bot.fetch_database_from_channel()` 이 이 로그를 읽어 `guild_web.rebuild_forge_state()` 로 상태를 다시 만들기 때문에
Render 재배포/재시작 뒤에도 슬롯·예약·설정이 유지됩니다. (봇 기동 시 `on_ready` 가 자동 호출)

## API

- `GET /guild` 페이지
- `GET /guild/login`, `GET /guild/logout(POST)` OAuth
- `GET /guild/api/session` 로그인·역할·설정
- `GET /guild/api/snapshot` 휴가·장부 (비로그인은 `public_view` 가 켜졌을 때만) — `ledger_summary`(`total`/`active`/`done`) 포함
- `GET /guild/api/forge` 슬롯·예약·가능 시각
- `POST /guild/api/action` `{action: slot_open|slot_close|reserve|reservation_cancel|reservation_done|settings_update}`
  - 로그인 세션에는 `X-CSRF-Token` 헤더 필요
- `POST /guild/api/ledger/done` `{id: 장부번호}` — 관리진 전용, CSRF 필요
  - `bot.py` 의 `log_ledger_action(guild, 'done', {id, date})` 를 그대로 호출해 `#대여장부` DB 채널(`LEDGER_LOG`)에 기록하고 `LEDGER_RECORDS` 를 `status='done'`, `done_date=...` 로 갱신
  - 이미 완료된 건은 `409`, 없는 번호는 `404`, 관리진이 아니면 `403`
