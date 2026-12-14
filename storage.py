"""Per-guild SQLite storage for the Discord bot.

The bot stores server configuration and append-only event records in SQLite.
For Render, point DATABASE_PATH at a mounted persistent disk path.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

_DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "bot.sqlite3"

# 저장이 일어날 때 알려 줄 함수들 (디스코드 채널 백업 기능이 씀).
# 알림 함수에서 오류가 나도 저장 자체는 절대 실패하지 않게 한다.
_EVENT_LISTENERS: list = []
_SETTING_LISTENERS: list = []


def add_event_listener(fn) -> None:
    """append_event 로 새 기록이 저장될 때마다 fn(guild_id, row_id, prefix, payload) 를 부른다."""
    if fn not in _EVENT_LISTENERS:
        _EVENT_LISTENERS.append(fn)


def add_setting_listener(fn) -> None:
    """서버 설정이 바뀔 때마다 fn(guild_id, key) 를 부른다."""
    if fn not in _SETTING_LISTENERS:
        _SETTING_LISTENERS.append(fn)


def clear_listeners() -> None:
    _EVENT_LISTENERS.clear()
    _SETTING_LISTENERS.clear()


def _notify(listeners: list, *args) -> None:
    for fn in list(listeners):
        try:
            fn(*args)
        except Exception as exc:  # 알림 실패는 저장에 영향을 주지 않는다.
            print(f"[storage] 저장 알림 처리 실패: {exc}")


def database_path() -> Path:
    raw = (os.getenv("DATABASE_PATH") or "").strip()
    path = Path(raw).expanduser() if raw else _DEFAULT_DB_PATH
    if not path.is_absolute():
        path = Path(__file__).resolve().parent / path
    return path


def _connect() -> sqlite3.Connection:
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def _connection() -> Iterator[sqlite3.Connection]:
    """Open a database connection and always close it after the operation.

    sqlite3.Connection's built-in context manager commits or rolls back, but
    does not close the connection. Explicitly closing is important on Windows,
    where an open handle prevents TemporaryDirectory from deleting the DB file.
    """
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with _connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS guild_settings (
                guild_id INTEGER NOT NULL,
                setting_key TEXT NOT NULL,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, setting_key)
            );

            CREATE TABLE IF NOT EXISTS guild_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                prefix TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                source_message_id TEXT,
                UNIQUE (guild_id, source_message_id, prefix)
            );

            CREATE INDEX IF NOT EXISTS idx_guild_events_guild_order
                ON guild_events(guild_id, id);

            CREATE TABLE IF NOT EXISTS guild_ticket_counters (
                guild_id INTEGER PRIMARY KEY,
                last_number INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS legacy_migrations (
                guild_id INTEGER NOT NULL,
                source_channel_id INTEGER NOT NULL,
                imported_count INTEGER NOT NULL DEFAULT 0,
                completed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, source_channel_id)
            );

            CREATE TABLE IF NOT EXISTS guild_subscriptions (
                guild_id INTEGER PRIMARY KEY,
                plan_key TEXT NOT NULL DEFAULT 'free',
                status TEXT NOT NULL DEFAULT 'active',
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TEXT,
                provider TEXT NOT NULL DEFAULT 'free',
                provider_subscription_id TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_guild_subscriptions_plan_status
                ON guild_subscriptions(plan_key, status);

            -- 통화시간 하루 합계. VOICE_LOG 이벤트를 넣을 때 같이 더해 두어,
            -- 통화 기록을 읽을 때 이벤트를 처음부터 다시 훑지 않아도 되게 한다.
            -- 원본 VOICE_LOG 이벤트는 그대로 남는다.
            CREATE TABLE IF NOT EXISTS guild_voice_daily (
                guild_id INTEGER NOT NULL,
                date TEXT NOT NULL,
                user_id TEXT NOT NULL,
                seconds INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, date, user_id)
            );

            CREATE TABLE IF NOT EXISTS guild_voice_daily_backfill (
                guild_id INTEGER PRIMARY KEY,
                completed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )


def get_setting(guild_id: int, key: str, default: Any = None) -> Any:
    with _connection() as conn:
        row = conn.execute(
            "SELECT value_json FROM guild_settings WHERE guild_id = ? AND setting_key = ?",
            (int(guild_id), str(key)),
        ).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row["value_json"])
    except (TypeError, json.JSONDecodeError):
        return default


def get_all_settings(guild_id: int) -> dict[str, Any]:
    with _connection() as conn:
        rows = conn.execute(
            "SELECT setting_key, value_json FROM guild_settings WHERE guild_id = ?",
            (int(guild_id),),
        ).fetchall()
    result: dict[str, Any] = {}
    for row in rows:
        try:
            result[row["setting_key"]] = json.loads(row["value_json"])
        except (TypeError, json.JSONDecodeError):
            continue
    return result


def set_setting(guild_id: int, key: str, value: Any) -> None:
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    with _connection() as conn:
        conn.execute(
            """
            INSERT INTO guild_settings (guild_id, setting_key, value_json, updated_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(guild_id, setting_key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (int(guild_id), str(key), encoded),
        )
    _notify(_SETTING_LISTENERS, int(guild_id), str(key))


def delete_setting(guild_id: int, key: str) -> None:
    with _connection() as conn:
        conn.execute(
            "DELETE FROM guild_settings WHERE guild_id = ? AND setting_key = ?",
            (int(guild_id), str(key)),
        )
    _notify(_SETTING_LISTENERS, int(guild_id), str(key))


VOICE_LOG_PREFIX = "VOICE_LOG"


def _add_voice_daily(conn: sqlite3.Connection, guild_id: int, payload: Any) -> None:
    """VOICE_LOG 한 건을 하루 합계 표에 더한다. 예전 읽기 코드와 같은 규칙으로 잘못된 기록은 건너뛴다."""
    try:
        date_str = payload["date"]
        user_id = str(payload["user_id"])
        duration = int(payload.get("duration", 0))
    except Exception:
        return
    conn.execute(
        """
        INSERT INTO guild_voice_daily (guild_id, date, user_id, seconds) VALUES (?, ?, ?, ?)
        ON CONFLICT(guild_id, date, user_id) DO UPDATE SET seconds = seconds + excluded.seconds
        """,
        (int(guild_id), str(date_str), user_id, duration),
    )


def append_event(guild_id: int, prefix: str, payload: dict[str, Any], created_at: Optional[str] = None) -> int:
    """기록 한 건을 저장하고, 저장된 줄 번호(row id)를 돌려준다."""
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with _connection() as conn:
        cur = conn.execute(
            "INSERT INTO guild_events (guild_id, prefix, payload_json, created_at) VALUES (?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))",
            (int(guild_id), str(prefix), encoded, created_at),
        )
        row_id = int(cur.lastrowid or 0)
        if prefix == VOICE_LOG_PREFIX:
            _add_voice_daily(conn, guild_id, payload)
    _notify(_EVENT_LISTENERS, int(guild_id), row_id, str(prefix), payload)
    return row_id


def set_event_source_message(row_id: int, message_id: int) -> None:
    """이 기록을 디스코드 백업 채널에 올린 메시지 번호를 적어 둔다.

    나중에 채널에서 다시 가져올 때 같은 기록이 두 번 들어가지 않게 하는 표시다.
    """
    with _connection() as conn:
        conn.execute(
            "UPDATE OR IGNORE guild_events SET source_message_id = ? WHERE id = ?",
            (str(int(message_id)), int(row_id)),
        )


def export_backup_settings(guild_id: int) -> dict[str, Any]:
    """디스코드 채널 백업용: 이 서버의 설정 전체와 티켓 번호를 한 묶음으로 꺼낸다."""
    with _connection() as conn:
        row = conn.execute(
            "SELECT last_number FROM guild_ticket_counters WHERE guild_id = ?", (int(guild_id),)
        ).fetchone()
    return {
        "v": 1,
        "settings": get_all_settings(guild_id),
        "ticket_last_number": int(row["last_number"]) if row is not None else 0,
    }


def import_backup_settings(guild_id: int, data: dict[str, Any]) -> int:
    """export_backup_settings 로 만든 묶음을 되살린다. 되살린 설정 개수를 돌려준다.

    저장 알림을 부르지 않는다 (되살리는 것만으로 백업을 또 올리지 않게).
    """
    guild_id = int(guild_id)
    settings = data.get("settings") if isinstance(data, dict) else None
    if not isinstance(settings, dict):
        return 0
    count = 0
    with _connection() as conn:
        for key, value in settings.items():
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            conn.execute(
                """
                INSERT INTO guild_settings (guild_id, setting_key, value_json, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(guild_id, setting_key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (guild_id, str(key), encoded),
            )
            count += 1
        try:
            last_number = int(data.get("ticket_last_number") or 0)
        except (TypeError, ValueError):
            last_number = 0
        if last_number > 0:
            conn.execute(
                """
                INSERT INTO guild_ticket_counters (guild_id, last_number, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(guild_id) DO UPDATE SET
                    last_number = MAX(last_number, excluded.last_number),
                    updated_at = CURRENT_TIMESTAMP
                """,
                (guild_id, last_number),
            )
    return count


def append_legacy_event(
    guild_id: int,
    prefix: str,
    payload_json: str,
    created_at: Optional[str],
    source_message_id: int,
) -> bool:
    """Import one old Discord embed event. Returns True only when newly inserted."""
    try:
        payload = json.loads(payload_json)
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, json.JSONDecodeError):
        return False
    with _connection() as conn:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO guild_events
                (guild_id, prefix, payload_json, created_at, source_message_id)
            VALUES (?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP), ?)
            """,
            (int(guild_id), str(prefix), encoded, created_at, str(source_message_id)),
        )
        inserted = cur.rowcount > 0
        if inserted and prefix == VOICE_LOG_PREFIX:
            _add_voice_daily(conn, guild_id, payload)
        return inserted


def get_event_footers(guild_id: int, exclude_prefixes: tuple[str, ...] = ()) -> list[str]:
    sql = "SELECT prefix, payload_json FROM guild_events WHERE guild_id = ?"
    params: list[Any] = [int(guild_id)]
    if exclude_prefixes:
        sql += " AND prefix NOT IN (" + ",".join("?" for _ in exclude_prefixes) + ")"
        params.extend(str(prefix) for prefix in exclude_prefixes)
    with _connection() as conn:
        rows = conn.execute(sql + " ORDER BY id ASC", params).fetchall()
    return [f"{row['prefix']}:{row['payload_json']}" for row in rows]


def _backfill_voice_daily(conn: sqlite3.Connection, guild_id: int) -> None:
    """이 서버의 하루 합계 표를 VOICE_LOG 이벤트 전체로 한 번 다시 만든다 (업데이트 후 처음 한 번)."""
    done = conn.execute(
        "SELECT 1 FROM guild_voice_daily_backfill WHERE guild_id = ?", (int(guild_id),)
    ).fetchone()
    if done:
        return
    conn.execute("DELETE FROM guild_voice_daily WHERE guild_id = ?", (int(guild_id),))
    rows = conn.execute(
        "SELECT payload_json FROM guild_events WHERE guild_id = ? AND prefix = ? ORDER BY id ASC",
        (int(guild_id), VOICE_LOG_PREFIX),
    ).fetchall()
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        _add_voice_daily(conn, guild_id, payload)
    conn.execute("INSERT INTO guild_voice_daily_backfill (guild_id) VALUES (?)", (int(guild_id),))


def get_voice_daily(guild_id: int) -> dict[str, dict[str, int]]:
    """{날짜: {유저ID: 초}} 형태의 통화시간 하루 합계."""
    with _connection() as conn:
        _backfill_voice_daily(conn, guild_id)
        rows = conn.execute(
            "SELECT date, user_id, seconds FROM guild_voice_daily WHERE guild_id = ? ORDER BY date, user_id",
            (int(guild_id),),
        ).fetchall()
    records: dict[str, dict[str, int]] = {}
    for row in rows:
        records.setdefault(row["date"], {})[row["user_id"]] = int(row["seconds"])
    return records


def legacy_migration_done(guild_id: int, source_channel_id: int) -> bool:
    with _connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM legacy_migrations WHERE guild_id = ? AND source_channel_id = ?",
            (int(guild_id), int(source_channel_id)),
        ).fetchone()
    return row is not None


def mark_legacy_migration(guild_id: int, source_channel_id: int, imported_count: int) -> None:
    with _connection() as conn:
        conn.execute(
            """
            INSERT INTO legacy_migrations (guild_id, source_channel_id, imported_count)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id, source_channel_id) DO UPDATE SET
                imported_count = excluded.imported_count,
                completed_at = CURRENT_TIMESTAMP
            """,
            (int(guild_id), int(source_channel_id), int(imported_count)),
        )


def next_ticket_number(guild_id: int) -> int:
    """Atomically allocate the next sequential ticket number for one guild.

    Each Discord server has an independent sequence beginning at 0001.
    Numbers are never reused, including after a ticket is deleted.
    """
    guild_id = int(guild_id)
    with _connection() as conn:
        # Serialize concurrent ticket creations across processes/connections.
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT last_number FROM guild_ticket_counters WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        number = (int(row["last_number"]) if row is not None else 0) + 1
        conn.execute(
            """
            INSERT INTO guild_ticket_counters (guild_id, last_number, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(guild_id) DO UPDATE SET
                last_number = excluded.last_number,
                updated_at = CURRENT_TIMESTAMP
            """,
            (guild_id, number),
        )
    _notify(_SETTING_LISTENERS, guild_id, "__ticket_counter__")
    return number


# ---------------------------------------------------------------------------
# Per-guild subscription records
# ---------------------------------------------------------------------------
_ALLOWED_PLAN_KEYS = {"free", "standard", "premium"}
_ALLOWED_SUBSCRIPTION_STATUSES = {"active", "trialing", "past_due", "canceled", "expired", "suspended"}


def get_subscription(guild_id: int) -> Optional[dict[str, Any]]:
    """Return one guild's subscription record, or None when not initialized."""
    with _connection() as conn:
        row = conn.execute(
            """
            SELECT guild_id, plan_key, status, started_at, expires_at,
                   provider, provider_subscription_id, updated_at
            FROM guild_subscriptions
            WHERE guild_id = ?
            """,
            (int(guild_id),),
        ).fetchone()
    return dict(row) if row is not None else None


def ensure_subscription(guild_id: int) -> dict[str, Any]:
    """Create a FREE subscription for a new/existing guild without overwriting an existing plan."""
    with _connection() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO guild_subscriptions
                (guild_id, plan_key, status, provider)
            VALUES (?, 'free', 'active', 'default')
            """,
            (int(guild_id),),
        )
        row = conn.execute(
            """
            SELECT guild_id, plan_key, status, started_at, expires_at,
                   provider, provider_subscription_id, updated_at
            FROM guild_subscriptions
            WHERE guild_id = ?
            """,
            (int(guild_id),),
        ).fetchone()
    return dict(row)


def set_subscription(
    guild_id: int,
    plan_key: str,
    *,
    status: str = "active",
    expires_at: Optional[str] = None,
    provider: str = "manual",
    provider_subscription_id: Optional[str] = None,
) -> dict[str, Any]:
    """Internal/admin API for future billing integration; no public Discord command calls this."""
    plan = str(plan_key or "free").strip().lower()
    state = str(status or "active").strip().lower()
    if plan not in _ALLOWED_PLAN_KEYS:
        raise ValueError("지원하지 않는 구독 등급입니다.")
    if state not in _ALLOWED_SUBSCRIPTION_STATUSES:
        raise ValueError("지원하지 않는 구독 상태입니다.")
    with _connection() as conn:
        conn.execute(
            """
            INSERT INTO guild_subscriptions
                (guild_id, plan_key, status, expires_at, provider,
                 provider_subscription_id)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                plan_key = excluded.plan_key,
                status = excluded.status,
                expires_at = excluded.expires_at,
                provider = excluded.provider,
                provider_subscription_id = excluded.provider_subscription_id,
                started_at = CASE
                    WHEN guild_subscriptions.plan_key <> excluded.plan_key
                         OR guild_subscriptions.status <> excluded.status
                    THEN CURRENT_TIMESTAMP
                    ELSE guild_subscriptions.started_at
                END,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                int(guild_id),
                plan,
                state,
                expires_at,
                str(provider)[:40],
                str(provider_subscription_id)[:160] if provider_subscription_id else None,
            ),
        )
    record = get_subscription(guild_id)
    if record is None:
        raise RuntimeError("구독 정보를 저장하지 못했습니다.")
    return record


def list_subscriptions() -> list[dict[str, Any]]:
    """Return subscription records for support/admin diagnostics."""
    with _connection() as conn:
        rows = conn.execute(
            """
            SELECT guild_id, plan_key, status, started_at, expires_at,
                   provider, provider_subscription_id, updated_at
            FROM guild_subscriptions
            ORDER BY guild_id ASC
            """
        ).fetchall()
    return [dict(row) for row in rows]
