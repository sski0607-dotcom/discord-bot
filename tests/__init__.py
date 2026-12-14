"""테스트 공통 준비.

테스트가 실제 봇 DB(data/bot.sqlite3)를 건드리지 않도록, 어떤 테스트 파일보다 먼저
DATABASE_PATH를 임시 파일로 바꿔 둡니다.
"""
import os
import tempfile

_TEST_DB_DIR = tempfile.mkdtemp(prefix="momo-test-")
os.environ["DATABASE_PATH"] = os.path.join(_TEST_DB_DIR, "bot.sqlite3")
