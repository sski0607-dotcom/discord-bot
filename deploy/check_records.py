"""서버를 옮긴 뒤 기록이 그대로인지 볼 때 쓰는 요약. 읽기만 하고, 영어와 숫자만 출력한다.

    curl -fsSL <이 파일 주소> | python3
"""
import hashlib
import json
import sys
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:10000/guild/api"


def get(path):
    if BASE.startswith("http"):
        return json.load(urllib.request.urlopen(BASE + path, timeout=30))
    name = path.strip("/").replace("?id=", "-").replace("?week=", "-week-").replace("/", "-")
    return json.load(open(f"{BASE}/{name}.json", encoding="utf-8"))


def mark(value):
    def strip(v):
        if isinstance(v, dict):
            return {k: strip(x) for k, x in v.items() if k != "updated_at"}
        return [strip(x) for x in v] if isinstance(v, list) else v
    return hashlib.sha256(json.dumps(strip(value), sort_keys=True).encode()).hexdigest()[:6]


if BASE.startswith("http"):
    session = get("/session")
    print("ready", session["ready"], "restoring", session["restoring"], "loaded", session["reserve_reminder"]["running"])
snap = get("/snapshot")
print("time", snap["updated_at"], "members", len(snap["members"]), "vacations", len(snap["vacations"]))
print("ledger", mark(snap["ledger"]), snap["ledger_summary"]["total"], "warnings", mark(snap["warnings"]), snap["warnings"]["total"])
for week in ("2026-12-24", "2026-12-31"):
    tax = get("/tax?week=" + week)
    print("tax", week, mark(tax["summary"]), "potions", sum(m["potion_given"] or 0 for m in tax["members"]))
print("shops", " ".join(f"{s['id']}:{mark(get('/shop?id=' + str(s['id'])))}" for s in get("/shops")["shops"]))
people = snap["voice_ranking"]["members"]
print("goals", sorted({m["goal_sec"] for m in people}), "live", sum(bool(m["live"]) for m in people))
print("voice", " ".join(f"{m['id'][-4:]}:{m['week_sec'] // 60}" for m in people))
