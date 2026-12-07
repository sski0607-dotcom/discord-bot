# 🏪 길드 웹사이트 (`/guild`)

`bot.py` 의 Flask 앱에 `guild_web.py` 로 마운트되는 길드원용 웹사이트입니다.
기존 `/`(헬스체크) 와 `/miniapp/api/*` 는 그대로 동작합니다.

- 주소: `https://jemini-bot-2.onrender.com/guild`
- 사이트 이름: **黑夜 · 月影 | 두 개의 길드, 하나의 밤** (탭 제목·상단 헤더·푸터 공통. 디스코드 서버 이름은 쓰지 않습니다)
- 파일: `guild_web.py`(서버), `templates/guild.html`, `static/guild.css`, `static/guild.js`
- 테스트: `python -m unittest discover -s tests -v`
- 디자인: 밝은 라이트 테마(아이보리·스카이 배경, 화이트 카드, 인디고·엠버·에메랄드 포인트)

## 누가 쓸 수 있나

**디스코드 로그인이 없습니다.** 링크를 아는 사람은 누구나 열어서 상점·예약·휴가·장부를 보고 예약할 수 있습니다.
권한은 두 종류의 PIN 으로만 나뉩니다.

| 구분 | 여는 방법 | 할 수 있는 일 |
| --- | --- | --- |
| 상점 주인 | 상점별 **상점 PIN** | 그 상점의 시간대 열기/닫기, 물품 등록/수량·품절, 예약 완료·취소, 상점 닫기/열기 |
| 관리진 | **관리진 PIN** | 공지 문구 저장, 대여 장부 `상환 완료`, 관리진 PIN 변경 |
| 예약자 | 예약할 때 정한 **취소용 4자리 PIN** | 자기 예약 취소 |

### 관리진 PIN 순서

1. 환경변수 `GUILD_ADMIN_PIN` (숫자 4~20자리)
2. 사이트에서 정한 PIN (`관리진` 탭 → 관리진 PIN 바꾸기, `settings.admin_pin_hash` 로 저장)
3. 환경변수 `MINIAPP_API_TOKEN` (긴 토큰 그대로 입력)

셋 다 없으면 사이트가 "관리진 PIN 을 처음 정하세요" 로 안내하고, 그때는 사이트에서 처음 PIN 을 정할 수 있습니다.
`GUILD_ADMIN_PIN` 이 있으면 그 값이 항상 우선입니다.

## 기능

| 탭 | 내용 |
| --- | --- |
| 🏪 상점 · 예약 | 누구나 `+ 상점 만들기`(상점 이름 · 주인 닉네임 · 유형 · 상점 PIN). 유형 ① **제작·대장장이(craft)**: 날짜·시작~종료 시간대를 열고, 방문자는 상단 **날짜 탭**에서 날짜를 고른 뒤 **30분 단위 블록**(1시간=2칸, 최대 2시간=4칸)을 이어서 눌러 예약(30분이라도 겹치면 자동 차단) ② **물품 판매(goods)**: 품목명·분류(요리/물약/기타)·가격·설명·수량 등록, 예약은 닉네임+물품+수량(남은 수량 실시간 차감, 초과 거부). 주인 모드에서 물품 카드의 **수정**(이름·분류·가격·남은 수량·설명)·**삭제** |
| 🏖️ 휴가 현황 | `VOICE_EXEMPTIONS` 의 현재 휴가(오늘까지 유효) 목록 — **지금 서버에 있는 길드원만** 보이고, **관리진**(서버 관리 권한 또는 관리진 역할: `관리`·`운영진`·`길드장`·`길마` 등, 또는 사유에 `관리진`·`운영진`·`스태프`가 적힌 면제)과 **디스코드 서버를 나간 사람**의 휴가는 자동으로 표시에서 빠집니다 |
| 🎙️ 통화 순위 | `VOICE_DAILY_CACHE`·`VOICE_ACTIVE_SESSIONS` 기반 이번 주/오늘 누적 통화 시간 순위(목표·달성·통화 중 표시, 오늘/이번 주 정렬 전환, 새로고침) |
| ⚠️ 경고 내역 | `WARN_CACHE` 기반 경고 보유 길드원(누적 횟수·최근 사유/일시) |
| 📒 대여 장부 | `LEDGER_RECORDS` 전체/미상환/완료 필터, `#대여장부 DB와 실시간 연동 중` 배지 · `새로고침`, 관리진 PIN 을 열면 `상환 완료` 버튼 |
| 🛡️ 관리진 | 관리진 PIN 을 연 뒤에만 보입니다. 공지 문구, 장부 상환 완료 안내, 관리진 PIN 변경 |

예약 폼에는 **예약자 본인 닉네임**(`게임/디스코드 닉네임`)과 **취소용 4자리 PIN** 이 필수이고, 예약 내역 카드에 닉네임이 그대로 보입니다.

### 📅 주간 스케줄 한 번에 열기 (제작 상점 주인)

제작 상점의 주인 모드 안에 있는 주간 스케줄 카드로 같은 시간대를 여러 요일에 한 번에 엽니다.

- **이번 주 / 다음 주 토글** — 실제 날짜 범위(`12/07(월) ~ 12/13(일)`)를 보여 주고, 지난 요일은 눌리지 않습니다.
- **요일 칩 다중 선택** — `월`~`일`을 눌러 고르고 시작 시간 · 종료 시간 · 메모를 정해 `선택한 요일 한 번에 열기`.
- **`이번 주 시간표 → 다음 주로 복사`** — 이번 주에 열린(마감되지 않은) 슬롯들의 요일·시간·코멘트를 다음 주 같은 요일에 한 번에 엽니다.
- 이미 열린 시간대와 겹치는 날, 지난 날짜, 120일 제한을 넘는 날은 **건너뛰고** `3일 열었습니다. 2일은 건너뛰었습니다(12/08(화) — 같은 날짜에 겹치는 시간대가 이미 있습니다.)` 처럼 함께 알려 줍니다. 한 번에 14일까지.
- 저장은 날짜별 기존 `slot_open` 이벤트로 남기므로 복원·시간대 닫기·상점 삭제와 그대로 호환됩니다.

### ❓ 이용 가이드 (튜토리얼)

헤더의 `❓ 이용 가이드` 버튼을 누르면 단계별 튜토리얼 모달이 열립니다. 좁은 화면(≤760px)에서는 헤더가 두 줄로 늘어나지 않도록 헤더 버튼 대신 **상점 · 예약** 상단 액션 바의 전체 너비 `❓ 이용 가이드` 버튼을 보여 줍니다(한 손으로 누르기 쉬운 44px 높이).

1. **상점 열기** — `+ 상점 만들기` → 상점 이름 · 주인 닉네임 · 유형(`제작 · 대장장이` / `물품 판매`) → **상점 관리용 PIN** 정하고 생성
2. **시간 · 물품 등록 (주인 모드)** — `🔓 주인 모드` + 상점 PIN → 제작은 `📅 주간 스케줄 한 번에 열기`(이번 주/다음 주 · 월~일 다중 선택 · `이번 주 시간표 → 다음 주로 복사`), 물품은 이름 · 분류 · 가격 · 수량 등록
3. **예약 · 취소 (길드원)** — 상단 날짜 탭 → 30분 단위 블록 터치(1시간이면 2칸) → 닉네임 + **취소용 4자리 PIN** 으로 예약(최대 2시간), 내 예약 옆 `취소` + 4자리 PIN 으로 취소. 물품 상점은 수량을 골라 예약

상점이 하나도 없을 때, 그리고 제작·물품 상점에 아직 등록된 내용이 없을 때는 안내 문구 아래 `❓ 방법 보기` 버튼으로 같은 가이드를 바로 엽니다.
닫기는 `닫기` · `알겠습니다` · 바깥(배경) 클릭 · `Esc` 로 됩니다.

### 🔔 상점 주인 디스코드 DM 알림

상점 주인이 자기 디스코드를 한 번 연결해 두면, 예약이 들어오거나 예약자가 취소할 때마다 **☾ 쨈미나이 봇이 DM(Embed)** 으로 알려 줍니다.

- 연결 지점 — **상점 만들기 폼**의 `🔔 디스코드 DM 알림 (선택)` 또는 **주인 모드**의 `🔔 디스코드 DM 알림` 카드. 길드원 목록(`/guild/api/members`, 비-봇만)에서 닉네임을 검색해 고릅니다.
- 상점에는 `owner_discord_id` · `owner_discord_name` 이 저장되고 `shop_create` / `shop_link_discord` FORGE_LOG 로 남아 **재시작·복원 후에도 유지**됩니다(`""` 로 연결 해제).
- **연결하는 순간** 진행 중인(대기/확정) 예약이 있으면 그 요약 DM 을 한 번 보냅니다. `📨 현재 예약 내역 DM으로 받기`(`shop_send_summary_dm`)로 언제든 다시 받아 볼 수 있습니다.
- DM 내용: 상점 이름 · 예약자 닉네임 · 날짜/시간(또는 품목·수량) · 메모(있을 때) · 사이트 링크(`https://jemini-bot-2.onrender.com/guild`).
- **DM 이 실패해도 예약·취소 처리는 절대 실패하지 않습니다.** `discord.Forbidden`(유저가 DM 차단) · 유저 없음 · `BotNotReady` 모두 응답의 `dm {ok, reason, message}` 로만 알리고 상태 변경은 그대로 끝납니다.
- 받으려면 디스코드 **서버 개인정보 설정 → 서버 멤버가 보내는 개인 메시지**가 켜져 있어야 합니다.

### 📋 내 상점 예약 목록 한눈에 보기 (주인 모드)

주인 모드 맨 위 카드에 진행 중인 예약을 **제작은 날짜·시간 순, 물품은 뒤에 최근 순**으로 모아 예약자 · 날짜/시간(또는 품목·수량) · 메모 · 상태(`대기`) 순으로 보여 주고, 각 줄에서 `완료` / `취소` 를 바로 처리합니다. 0건이면 `현재 들어온 예약이 없습니다`.

### 📌 상점 상단 고정 (관리진)

관리진 PIN 을 연 상태에서 상점 상세의 `📌 상단 고정` 버튼으로 그 상점을 목록 맨 위에 고정합니다(다시 누르면 `📌 고정 해제`). 고정된 상점은 목록에서 `📌 고정` 배지와 앰버색 테두리로 표시되고, 여러 개면 최근에 연 상점이 먼저 옵니다. `shop_pin` 이벤트로 기록되어 복원 후에도 유지됩니다.

## 보안

- 상점 PIN·예약 취소 PIN·관리진 PIN 은 `hashlib.sha256(salt:pin)` 해시로만 저장하고 응답 JSON·화면에 절대 싣지 않습니다(`admin_pin_hash` 도 공개 설정에서 제거).
- 모든 쓰기 요청은 `X-CSRF-Token` 헤더(세션 쿠키와 짝) 검증, JSON 만 허용.
- PIN 오입력은 IP·대상별 10분에 8회까지, 넘으면 `429`.
- CSP `default-src 'self'`, `X-Frame-Options: DENY`, `Cache-Control: no-store`.

## 영구 저장 (DB 채널)

모든 변경은 `WARN_LOG_CHANNEL_ID` 채널에 아래 형식의 임베드로 기록됩니다.

```
footer: FORGE_LOG:{"v":2,"action":"shop_create|shop_close|shop_reopen|shop_pin|shop_link_discord|slot_open|slot_close|item_add|item_update|item_delete|reserve|cancel|done|settings", ...}
```

`bot.fetch_database_from_channel()` 이 이 로그를 읽어 `guild_web.rebuild_forge_state()` 로 상태를 다시 만들기 때문에
Render 재배포/재시작 뒤에도 상점·시간대·물품·예약·설정(관리진 PIN 해시 포함)이 유지됩니다. (봇 기동 시 `on_ready` 가 자동 호출)

로그인 없이 쓰는 사이트이므로 상태는 메모리에 있고, 복원은 위 FORGE_LOG 만으로 이루어집니다.
같은 채널의 `LEDGER_LOG`(장부)·`VOICE_*` 로그는 기존 그대로 `bot.py` 가 읽습니다.

### 🏖️ 나간 멤버 휴가 자동 정리 (봇)

- `on_member_remove` — 멤버가 서버를 나가면 그 멤버의 휴가(면제)를 즉시 지우고, DB 로그 채널에 `VOICE_EXEMPT:{"action":"remove"}` 를 남겨 재시작·복원 뒤에도 되살아나지 않게 합니다.
- 사이트 휴가 현황은 표시 단계에서도 `guild.members` 에 없는 멤버를 걸러 내므로, 봇이 꺼져 있는 동안 나간 멤버의 기록도 화면에는 보이지 않습니다.
- 기동(`on_ready`) 시 일괄 정리는 **하지 않습니다.** 배포·재시작 직후에는 멤버 캐시가 덜 차 있고 길드 조회도 일시적으로 실패할 수 있어,
  실제로 서버에 있는 멤버의 기록까지 지워질 위험이 있었기 때문입니다(2026-12-07 확인). `prune_departed_exemptions()` 는 필요할 때 수동으로 부르는 용도로만 남겨 둡니다.

- `v` 가 2가 아닌 예전(단일 대장장이) 로그는 복원할 때 무시하고, 예전 `settings` 의 공지 문구만 이어받습니다.

## API

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| GET | `/guild` | 페이지 |
| GET | `/guild/api/session` | `csrf`, `ready`, `guild_name`, 공개 `settings`, `admin {configured, source, needs_setup}` |
| GET | `/guild/api/shops` | 상점 목록(열린 시간·물품·예약 수 포함) |
| GET | `/guild/api/shop?id=` | 상점 상세(시간대·가능 시각·물품·예약) |
| GET | `/guild/api/snapshot` | 휴가·장부·`ledger_summary`·`voice_ranking`·`warnings`·`members`(비-봇 길드원 `id`·`display_name`·`username`)·공지 |
| GET | `/guild/api/members` | 디스코드 연결용 길드원 목록(`members`, `count`) — 봇 제외 |
| POST | `/guild/api/shop/create` | `{name, owner, type, pin, owner_discord_id?, owner_discord_name?}` |
| POST | `/guild/api/shop/unlock` | `{shop_id, pin}` → 주인 모드 상세 |
| POST | `/guild/api/shop/action` | `{shop_id, pin, action: slot_open\\|slot_batch_open\\|slot_copy_week\\|slot_close\\|item_add\\|item_update\\|item_delete\\|shop_close\\|shop_reopen\\|reservation_done\\|reservation_cancel\\|shop_link_discord\\|shop_send_summary_dm\\|shop_delete, ...}` — `shop_link_discord` 는 `{owner_discord_id, owner_discord_name?}` (`""` 면 해제) |
| POST | `/guild/api/shop/action` (일괄) | `slot_batch_open`: `{dates: ["YYYY-MM-DD", ...], start, end, note}` — 최대 14일, 응답 `batch.opened / batch.skipped` · `slot_copy_week`: `{}` — 이번 주 → 다음 주 |
| POST | `/guild/api/reserve` | `{shop_id, user_name, memo, cancel_pin, ...}` — craft: `slot_id, start, end`(권장) 또는 `minutes`(30·60·90·120) 또는 옛 `hours`(1·2) / goods: `item_id, qty` |
| POST | `/guild/api/cancel` | `{id, pin}` — 예약자 본인 취소(취소용 4자리 PIN) |
| POST | `/guild/api/admin` | `{pin, action: verify\\|notice\\|set_pin\\|ledger_done\\|shop_delete\\|shop_pin, ...}` — `shop_pin` 은 `{shop_id, pinned: true\\|false}` |
| POST | `/guild/api/ledger/done` | `{pin, id}` — 관리진 PIN 으로 장부 상환 완료 (`/guild/api/admin` 의 `ledger_done` 과 동일) |

상점 삭제(`shop_delete`)는 상점 주인 PIN 또는 관리진 PIN 으로 가능하고, 진행 중인 예약이 있으면 `409` 로 막힙니다.

물품 수정(`item_update`)은 `{item_id, name?, category?, price?, desc?, stock?, active?}` 중 보낸 값만 바꾸고(분류는 요리·물약·기타만), 물품 삭제(`item_delete`)는 `{item_id}` 입니다. 삭제는 상점 삭제와 같게 **그 물품에 진행 중인 예약이 있으면 `409`** 로 막히며, 이미 완료·취소된 예약 기록은 취소·완료 상태 그대로 남습니다(지운 물품은 목록에 없으므로 그 예약 줄의 품목 이름은 `물품` 으로 보입니다). 삭제한 물품 이름은 `item_delete` FORGE_LOG 에 남고, 이 로그로 복원되므로 재시작·복원 뒤에도 되살아나지 않습니다.

모든 POST 는 `X-CSRF-Token` 헤더가 필요합니다. `/guild/api/admin` 의 첫 `set_pin` 만 PIN 이 하나도 없을 때 인증 없이 허용됩니다.
