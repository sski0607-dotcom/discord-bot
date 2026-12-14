# -*- coding: utf-8 -*-
"""통화시간 하루 합계 표 검증 — storage.guild_voice_daily

예전처럼 VOICE_LOG 이벤트를 처음부터 다 더한 값과, 하루 합계 표에서 읽은 값이 같아야 한다.
"""
import asyncio
import json
import os
import random
import sqlite3
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("DISCORD_TOKEN", "dummy-token")

import momo_app as B  # noqa: E402
import storage  # noqa: E402
from tests._db import use_fresh_db  # noqa: E402

GID = 321


def old_replay(guild_id):
    """예전 fetch_database_from_channel의 VOICE_LOG 합산 방식."""
    records = {}
    for footer in storage.get_event_footers(guild_id):
        if not footer.startswith("VOICE_LOG:"):
            continue
        try:
            data = json.loads(footer.replace("VOICE_LOG:", "").strip())
            d_str = data["date"]
            u_id = str(data["user_id"])
            dur = int(data.get("duration", 0))
            records.setdefault(d_str, {})
            records[d_str][u_id] = records[d_str].get(u_id, 0) + dur
        except Exception:
            continue
    return records


class VoiceDailyTests(unittest.TestCase):
    def setUp(self):
        self.path = use_fresh_db(B)
        # 다른 테스트가 bot을 바꿔 둘 수 있어서, 통화 기록 알림(dispatch)만 있는 가짜 bot을 쓴다.
        self.bot_patch = patch.object(B, "bot", SimpleNamespace(dispatch=lambda *a, **k: None))
        self.bot_patch.start()
        self.addCleanup(self.bot_patch.stop)

    def test_new_writes_match_old_replay(self):
        rng = random.Random(7)
        guild = SimpleNamespace(id=GID)
        for _ in range(300):
            asyncio.run(B.log_voice_duration(guild, rng.choice([1, 2, 3]), f"2026-12-{rng.randint(1, 9):02d}", rng.randint(1, 900)))
        self.assertEqual(storage.get_voice_daily(GID), old_replay(GID))

    def test_backfill_existing_events_once(self):
        # 업데이트 전 DB 흉내: 합계 표 없이 이벤트만 있는 상태
        events = [
            {"date": "2026-12-01", "user_id": 1, "duration": 60},
            {"date": "2026-12-01", "user_id": "1", "duration": 30},
            {"date": "2026-12-02", "user_id": 2},
            {"user_id": 3, "duration": 10},  # 날짜 없음: 건너뜀
            {"date": "2026-12-03", "user_id": 4, "duration": "abc"},  # 잘못된 값: 건너뜀
        ]
        conn = sqlite3.connect(self.path)
        for payload in events:
            conn.execute("INSERT INTO guild_events (guild_id, prefix, payload_json) VALUES (?, 'VOICE_LOG', ?)",
                         (GID, json.dumps(payload)))
        conn.commit()
        conn.close()
        expected = old_replay(GID)
        self.assertEqual(storage.get_voice_daily(GID), expected)
        self.assertEqual(expected, {"2026-12-01": {"1": 90}, "2026-12-02": {"2": 0}})
        # 두 번째부터는 다시 만들지 않고, 새 기록만 더한다
        storage.append_event(GID, "VOICE_LOG", {"date": "2026-12-01", "user_id": 1, "duration": 10})
        self.assertEqual(storage.get_voice_daily(GID)["2026-12-01"]["1"], 100)
        self.assertEqual(storage.get_voice_daily(GID), old_replay(GID))

    def test_legacy_import_adds_to_daily(self):
        storage.get_voice_daily(GID)  # 백필 완료 상태
        storage.append_legacy_event(GID, "VOICE_LOG", '{"date":"2026-11-30","user_id":9,"duration":45}', None, 1)
        storage.append_legacy_event(GID, "VOICE_LOG", '{"date":"2026-11-30","user_id":9,"duration":45}', None, 1)  # 중복 무시
        self.assertEqual(storage.get_voice_daily(GID), {"2026-11-30": {"9": 45}})

    def test_fetch_database_uses_daily_table(self):
        guild = SimpleNamespace(id=GID, name="t")
        asyncio.run(B.log_voice_duration(guild, 5, "2026-12-10", 120))
        asyncio.run(B.log_voice_duration(guild, 5, "2026-12-10", 30))
        _, voice = asyncio.run(B.fetch_database_from_channel(guild))
        self.assertEqual(voice, {"2026-12-10": {"5": 150}})

    def test_other_guilds_separate(self):
        storage.append_event(GID, "VOICE_LOG", {"date": "d", "user_id": 1, "duration": 5})
        storage.append_event(GID + 1, "VOICE_LOG", {"date": "d", "user_id": 1, "duration": 7})
        self.assertEqual(storage.get_voice_daily(GID), {"d": {"1": 5}})
        self.assertEqual(storage.get_voice_daily(GID + 1), {"d": {"1": 7}})


if __name__ == "__main__":
    unittest.main()
