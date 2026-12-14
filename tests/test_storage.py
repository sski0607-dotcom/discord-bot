import os
import tempfile
import unittest
from pathlib import Path


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        os.environ["DATABASE_PATH"] = str(Path(self.temp_dir.name) / "bot.sqlite3")
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import storage
        self.storage = storage
        self.storage.init_db()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_settings_are_isolated_by_guild(self):
        self.storage.set_setting(100, "announcement_channel_id", 1234)
        self.storage.set_setting(200, "announcement_channel_id", 5678)
        self.assertEqual(self.storage.get_setting(100, "announcement_channel_id"), 1234)
        self.assertEqual(self.storage.get_setting(200, "announcement_channel_id"), 5678)
        self.assertEqual(self.storage.get_setting(300, "announcement_channel_id"), None)

    def test_events_are_isolated_and_ordered(self):
        self.storage.append_event(100, "WARN_DATA", {"user_id": 1, "action": "add"})
        self.storage.append_event(100, "WARN_DATA", {"user_id": 1, "action": "remove"})
        self.storage.append_event(200, "WARN_DATA", {"user_id": 2, "action": "add"})
        events = self.storage.get_event_footers(100)
        self.assertEqual(len(events), 2)
        self.assertIn('"action":"add"', events[0])
        self.assertIn('"action":"remove"', events[1])
        self.assertEqual(len(self.storage.get_event_footers(200)), 1)

    def test_legacy_import_is_idempotent(self):
        args = (100, "VOICE_LOG", '{"user_id":9,"duration":30}', "2026-12-09T10:00:00+09:00", 999)
        self.assertTrue(self.storage.append_legacy_event(*args))
        self.assertFalse(self.storage.append_legacy_event(*args))
        self.assertEqual(len(self.storage.get_event_footers(100)), 1)
        self.assertFalse(self.storage.legacy_migration_done(100, 888))
        self.storage.mark_legacy_migration(100, 888, 1)
        self.assertTrue(self.storage.legacy_migration_done(100, 888))


if __name__ == "__main__":
    unittest.main()
