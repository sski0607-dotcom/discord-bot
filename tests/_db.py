"""테스트마다 빈 SQLite DB를 쓰게 하는 도우미."""
import os
import tempfile

import storage


def use_fresh_db(app=None) -> str:
    """새 임시 DB로 바꾸고 테이블을 만든다. app(momo_app)을 주면 설정 캐시도 비운다."""
    path = os.path.join(tempfile.mkdtemp(prefix="momo-test-"), "bot.sqlite3")
    os.environ["DATABASE_PATH"] = path
    storage.init_db()
    if app is not None:
        app.GUILD_SETTINGS_CACHE.clear()
    return path


def events(guild_id: int, prefix: str) -> list:
    """SQLite에 쌓인 이벤트 중 prefix가 같은 것의 내용을 순서대로 돌려준다."""
    import json
    out = []
    for footer in storage.get_event_footers(guild_id):
        if footer.startswith(prefix + ":"):
            out.append(json.loads(footer[len(prefix) + 1:]))
    return out
