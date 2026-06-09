from __future__ import annotations

import json
import os
import random
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request, Response

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "app.db"
DATA_PATH = BASE_DIR / "kanji_grade_data.json"

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False

DATA = json.loads(DATA_PATH.read_text(encoding="utf-8"))["grades"]
ITEM_NAMES = [
    "虹のうろこ",
    "伝説の羽",
    "王者のツメ",
    "流星のしっぽ",
    "光る宝玉",
    "闇夜のマント",
    "雷鳴の角",
]
DRAGON_STAGES = [
    {"face": "🥚", "name": "ふわたまエッグ", "desc": "いちばん最初の かわいい卵"},
    {"face": "🐲", "name": "ぷちドラ", "desc": "生まれたてで かわいい"},
    {"face": "🐉", "name": "ツノドラ", "desc": "ツノがのびて ちょっとかっこいい"},
    {"face": "🐉", "name": "バトルドラ", "desc": "うろこが強そうになった"},
    {"face": "🐉", "name": "ストームドラ", "desc": "空をかける 迫力ドラゴン"},
    {"face": "🐉", "name": "キングドラ", "desc": "王のような風格のドラゴン"},
    {"face": "🐉", "name": "六聖ドラゴン", "desc": "6属性をあやつる 最強クラス"},
]
ELEMENTS = [
    {"id": "fire", "name": "炎", "icon": "🔥", "color": "#ff6b3d"},
    {"id": "water", "name": "水", "icon": "💧", "color": "#3b82f6"},
    {"id": "thunder", "name": "雷", "icon": "⚡", "color": "#facc15"},
    {"id": "wind", "name": "風", "icon": "🌪️", "color": "#22c55e"},
    {"id": "dark", "name": "闇", "icon": "🌑", "color": "#4b5563"},
    {"id": "light", "name": "光", "icon": "✨", "color": "#f8fafc"},
]


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = db()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            grade INTEGER NOT NULL DEFAULT 1,
            correct INTEGER NOT NULL DEFAULT 0,
            wrong INTEGER NOT NULL DEFAULT 0,
            streak INTEGER NOT NULL DEFAULT 0,
            attrs_json TEXT NOT NULL DEFAULT '["fire"]',
            items_json TEXT NOT NULL DEFAULT '[]',
            reward_dates_json TEXT NOT NULL DEFAULT '[]',
            last_played TEXT NOT NULL DEFAULT ''
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS progress (
            user_id INTEGER NOT NULL,
            grade INTEGER NOT NULL,
            used_json TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY (user_id, grade)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_questions (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            grade INTEGER NOT NULL,
            qtype TEXT NOT NULL,
            kanji TEXT NOT NULL,
            reading TEXT NOT NULL,
            answer TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            player_name TEXT NOT NULL,
            ts TEXT NOT NULL,
            date TEXT NOT NULL,
            grade INTEGER NOT NULL,
            qtype TEXT NOT NULL,
            kanji TEXT NOT NULL,
            reading TEXT NOT NULL,
            selected TEXT NOT NULL,
            answer TEXT NOT NULL,
            result TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


@app.before_request
def _ensure_db() -> None:
    init_db()


def row_to_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "grade": row["grade"],
        "correct": row["correct"],
        "wrong": row["wrong"],
        "streak": row["streak"],
        "attrs": json.loads(row["attrs_json"] or '["fire"]'),
        "items": json.loads(row["items_json"] or "[]"),
        "reward_dates": json.loads(row["reward_dates_json"] or "[]"),
        "last_played": row["last_played"],
    }


def get_user(user_id: int) -> dict[str, Any] | None:
    conn = db()
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return row_to_user(row) if row else None


def get_pool(grade: int) -> list[dict[str, Any]]:
    return DATA[str(grade)]


def today_str() -> str:
    return date.today().isoformat()


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def stage_of(user: dict[str, Any]) -> int:
    return min(user["correct"] // 100, len(DRAGON_STAGES) - 1)


def attr_limit(user: dict[str, Any]) -> int:
    return min(stage_of(user) + 1, len(ELEMENTS))


def ensure_progress(conn: sqlite3.Connection, user_id: int, grade: int) -> list[str]:
    row = conn.execute(
        "SELECT used_json FROM progress WHERE user_id=? AND grade=?", (user_id, grade)
    ).fetchone()
    if row:
        return json.loads(row[0] or "[]")
    conn.execute(
        "INSERT OR REPLACE INTO progress (user_id, grade, used_json) VALUES (?, ?, '[]')",
        (user_id, grade),
    )
    conn.commit()
    return []


def save_progress(conn: sqlite3.Connection, user_id: int, grade: int, used: list[str]) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO progress (user_id, grade, used_json) VALUES (?, ?, ?)",
        (user_id, grade, json.dumps(used, ensure_ascii=False)),
    )
    conn.commit()


def unique_values(pool: list[dict[str, Any]], key: str, exclude: str) -> list[str]:
    vals: list[str] = []
    seen = {exclude}
    shuffled = pool[:]
    random.shuffle(shuffled)
    for item in shuffled:
        value = item[key]
        if value in seen:
            continue
        seen.add(value)
        vals.append(value)
    return vals


def pick_item(conn: sqlite3.Connection, user_id: int, grade: int, require_unique_reading: bool) -> dict[str, Any]:
    pool = get_pool(grade)
    used = ensure_progress(conn, user_id, grade)
    used_set = set(used)
    available = [item for item in pool if item["kanji"] not in used_set]
    if not available:
        used = []
        available = pool[:]
    if require_unique_reading:
        counts: dict[str, int] = {}
        for item in pool:
            counts[item["reading"]] = counts.get(item["reading"], 0) + 1
        uniq = [item for item in available if counts.get(item["reading"], 0) == 1]
        if uniq:
            available = uniq
    item = random.choice(available)
    used.append(item["kanji"])
    save_progress(conn, user_id, grade, used)
    return item


def make_question(conn: sqlite3.Connection, user: dict[str, Any]) -> dict[str, Any]:
    grade = user["grade"]
    pool = get_pool(grade)
    qtype = "read" if random.random() < 0.5 else "write"
    if qtype == "read":
        item = pick_item(conn, user["id"], grade, False)
        opts = [item["reading"], *unique_values(pool, "reading", item["reading"])[:3]]
        random.shuffle(opts)
        answer = item["reading"]
    else:
        item = pick_item(conn, user["id"], grade, True)
        opts = [item["kanji"], *unique_values(pool, "kanji", item["kanji"])[:3]]
        random.shuffle(opts)
        answer = item["kanji"]
    qid = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO pending_questions (id, user_id, grade, qtype, kanji, reading, answer, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (qid, user["id"], grade, qtype, item["kanji"], item["reading"], answer, now_iso()),
    )
    conn.commit()
    remaining = remaining_count(conn, user["id"], grade)
    return {
        "question_id": qid,
        "type": qtype,
        "grade": grade,
        "kanji": item["kanji"],
        "reading": item["reading"],
        "options": opts,
        "remaining": remaining,
    }


def remaining_count(conn: sqlite3.Connection, user_id: int, grade: int) -> int:
    used = ensure_progress(conn, user_id, grade)
    pool = get_pool(grade)
    return len([item for item in pool if item["kanji"] not in set(used)])


def daily_counts(conn: sqlite3.Connection, user_id: int) -> dict[str, int]:
    rows = conn.execute(
        "SELECT date, COUNT(*) AS c FROM logs WHERE user_id=? GROUP BY date", (user_id,)
    ).fetchall()
    return {row["date"]: row["c"] for row in rows}


def consecutive_days(counts: dict[str, int]) -> int:
    d = date.today()
    streak = 0
    while counts.get(d.isoformat(), 0) > 0:
        streak += 1
        d -= timedelta(days=1)
    return streak


def last7_count(counts: dict[str, int]) -> int:
    total = 0
    for i in range(7):
        d = (date.today() - timedelta(days=i)).isoformat()
        total += counts.get(d, 0)
    return total


def maybe_grant_weekly_reward(conn: sqlite3.Connection, user: dict[str, Any], counts: dict[str, int]) -> dict[str, Any] | None:
    streak = consecutive_days(counts)
    today = today_str()
    reward_dates = user["reward_dates"]
    items = user["items"]
    if streak > 0 and streak % 7 == 0 and today not in reward_dates:
        reward = {
            "name": ITEM_NAMES[len(items) % len(ITEM_NAMES)],
            "date": today,
            "streak": streak,
        }
        reward_dates.append(today)
        items.append(reward)
        conn.execute(
            "UPDATE users SET items_json=?, reward_dates_json=? WHERE id=?",
            (
                json.dumps(items, ensure_ascii=False),
                json.dumps(reward_dates, ensure_ascii=False),
                user["id"],
            ),
        )
        conn.commit()
        return reward
    return None


def record_log(
    conn: sqlite3.Connection,
    user: dict[str, Any],
    qrow: sqlite3.Row,
    selected: str,
    result: str,
) -> dict[str, Any] | None:
    ts = now_iso()
    day = today_str()
    correct = user["correct"]
    wrong = user["wrong"]
    streak = user["streak"]
    if result == "せいかい":
        correct += 1
        streak += 1
    else:
        wrong += 1
        streak = 0
    conn.execute(
        "UPDATE users SET correct=?, wrong=?, streak=?, last_played=? WHERE id=?",
        (correct, wrong, streak, ts, user["id"]),
    )
    conn.execute(
        "INSERT INTO logs (user_id, player_name, ts, date, grade, qtype, kanji, reading, selected, answer, result) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user["id"],
            user["name"],
            ts,
            day,
            qrow["grade"],
            qrow["qtype"],
            qrow["kanji"],
            qrow["reading"],
            selected,
            qrow["answer"],
            result,
        ),
    )
    conn.execute("DELETE FROM pending_questions WHERE id=?", (qrow["id"],))
    conn.commit()
    updated = get_user(user["id"])
    counts = daily_counts(conn, user["id"])
    return maybe_grant_weekly_reward(conn, updated, counts)


@app.get("/")
def index() -> Response:
    return Response(INDEX_HTML, mimetype="text/html")


@app.get("/api/meta")
def api_meta() -> Response:
    counts = {g: len(v) for g, v in DATA.items()}
    return jsonify({"grade_counts": counts, "elements": ELEMENTS, "dragon_stages": DRAGON_STAGES})


@app.get("/api/users")
def api_users() -> Response:
    conn = db()
    rows = conn.execute("SELECT * FROM users ORDER BY name COLLATE NOCASE").fetchall()
    users = [row_to_user(r) for r in rows]
    conn.close()
    return jsonify(users)


@app.post("/api/users")
def api_create_user() -> Response:
    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    if not name:
        return jsonify({"error": "名前を入力してください"}), 400
    conn = db()
    try:
        cur = conn.execute(
            "INSERT INTO users (name, grade, attrs_json, items_json, reward_dates_json) VALUES (?, 1, '[\"fire\"]', '[]', '[]')",
            (name,),
        )
        conn.commit()
        user = get_user(cur.lastrowid)
        return jsonify(user)
    except sqlite3.IntegrityError:
        return jsonify({"error": "同じ名前のアカウントがすでにあります"}), 400
    finally:
        conn.close()


@app.post("/api/users/<int:user_id>/grade")
def api_set_grade(user_id: int) -> Response:
    payload = request.get_json(silent=True) or {}
    grade = int(payload.get("grade", 1))
    grade = max(1, min(6, grade))
    conn = db()
    conn.execute("UPDATE users SET grade=? WHERE id=?", (grade, user_id))
    conn.commit()
    conn.close()
    return jsonify(get_user(user_id))


@app.post("/api/users/<int:user_id>/attrs")
def api_set_attrs(user_id: int) -> Response:
    payload = request.get_json(silent=True) or {}
    attrs = payload.get("attrs") or []
    user = get_user(user_id)
    if not user:
        return jsonify({"error": "user not found"}), 404
    limit = attr_limit(user)
    allowed_ids = {e["id"] for e in ELEMENTS}
    attrs = [a for a in attrs if a in allowed_ids][:limit]
    if not attrs:
        attrs = ["fire"]
    conn = db()
    conn.execute("UPDATE users SET attrs_json=? WHERE id=?", (json.dumps(attrs, ensure_ascii=False), user_id))
    conn.commit()
    conn.close()
    return jsonify(get_user(user_id))


@app.get("/api/users/<int:user_id>/summary")
def api_summary(user_id: int) -> Response:
    user = get_user(user_id)
    if not user:
        return jsonify({"error": "user not found"}), 404
    conn = db()
    counts = daily_counts(conn, user_id)
    remaining = remaining_count(conn, user_id, user["grade"])
    conn.close()
    summary = {
        **user,
        "today_count": counts.get(today_str(), 0),
        "week_count": last7_count(counts),
        "day_streak": consecutive_days(counts),
        "remaining": remaining,
        "stage": DRAGON_STAGES[stage_of(user)],
        "attr_limit": attr_limit(user),
    }
    return jsonify(summary)


@app.get("/api/users/<int:user_id>/calendar")
def api_calendar(user_id: int) -> Response:
    year = int(request.args.get("year", date.today().year))
    month = int(request.args.get("month", date.today().month))
    user = get_user(user_id)
    if not user:
        return jsonify({"error": "user not found"}), 404
    conn = db()
    counts = daily_counts(conn, user_id)
    conn.close()
    rewards = set(user["reward_dates"])
    first = date(year, month, 1)
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    days = []
    d = first
    while d < next_month:
        ds = d.isoformat()
        days.append({"date": ds, "count": counts.get(ds, 0), "reward": ds in rewards})
        d += timedelta(days=1)
    return jsonify({"year": year, "month": month, "days": days, "today": today_str()})


@app.get("/api/users/<int:user_id>/question")
def api_question(user_id: int) -> Response:
    user = get_user(user_id)
    if not user:
        return jsonify({"error": "user not found"}), 404
    conn = db()
    question = make_question(conn, user)
    conn.close()
    return jsonify(question)


@app.post("/api/users/<int:user_id>/answer")
def api_answer(user_id: int) -> Response:
    payload = request.get_json(silent=True) or {}
    qid = payload.get("question_id")
    selected = str(payload.get("selected", ""))
    conn = db()
    qrow = conn.execute("SELECT * FROM pending_questions WHERE id=? AND user_id=?", (qid, user_id)).fetchone()
    if not qrow:
        conn.close()
        return jsonify({"error": "question not found"}), 404
    user = get_user(user_id)
    result = "せいかい" if selected == qrow["answer"] else "まちがい"
    reward = record_log(conn, user, qrow, selected, result)
    summary = api_summary(user_id).json
    conn.close()
    return jsonify({"result": result, "answer": qrow["answer"], "reward": reward, "summary": summary})


@app.post("/api/users/<int:user_id>/skip")
def api_skip(user_id: int) -> Response:
    payload = request.get_json(silent=True) or {}
    qid = payload.get("question_id")
    conn = db()
    qrow = conn.execute("SELECT * FROM pending_questions WHERE id=? AND user_id=?", (qid, user_id)).fetchone()
    if not qrow:
        conn.close()
        return jsonify({"error": "question not found"}), 404
    user = get_user(user_id)
    reward = record_log(conn, user, qrow, "スキップ", "スキップ")
    summary = api_summary(user_id).json
    conn.close()
    return jsonify({"result": "スキップ", "answer": qrow["answer"], "reward": reward, "summary": summary})


@app.post("/api/users/<int:user_id>/timeout")
def api_timeout(user_id: int) -> Response:
    payload = request.get_json(silent=True) or {}
    qid = payload.get("question_id")
    conn = db()
    qrow = conn.execute("SELECT * FROM pending_questions WHERE id=? AND user_id=?", (qid, user_id)).fetchone()
    if not qrow:
        conn.close()
        return jsonify({"error": "question not found"}), 404
    user = get_user(user_id)
    reward = record_log(conn, user, qrow, "", "時間切れ")
    summary = api_summary(user_id).json
    conn.close()
    return jsonify({"result": "時間切れ", "answer": qrow["answer"], "reward": reward, "summary": summary})


@app.get("/api/ranking")
def api_ranking() -> Response:
    conn = db()
    users = [row_to_user(r) for r in conn.execute("SELECT * FROM users").fetchall()]
    ranked = []
    for user in users:
        counts = daily_counts(conn, user["id"])
        ranked.append(
            {
                "id": user["id"],
                "name": user["name"],
                "grade": user["grade"],
                "week_count": last7_count(counts),
                "today_count": counts.get(today_str(), 0),
                "day_streak": consecutive_days(counts),
            }
        )
    ranked.sort(key=lambda x: (-x["week_count"], -x["today_count"], x["name"]))
    conn.close()
    return jsonify(ranked)


@app.get("/api/admin/accounts")
def api_admin_accounts() -> Response:
    conn = db()
    users = [row_to_user(r) for r in conn.execute("SELECT * FROM users").fetchall()]
    rows = []
    for user in users:
        counts = daily_counts(conn, user["id"])
        rows.append(
            {
                "id": user["id"],
                "name": user["name"],
                "grade": user["grade"],
                "last_played": user["last_played"],
                "solved": user["correct"] + user["wrong"],
                "week_count": last7_count(counts),
                "day_streak": consecutive_days(counts),
                "items": len(user["items"]),
            }
        )
    rows.sort(key=lambda x: (x["last_played"] or ""), reverse=True)
    conn.close()
    return jsonify(rows)


@app.get("/api/admin/logs")
def api_admin_logs() -> Response:
    limit = int(request.args.get("limit", 200))
    limit = max(1, min(500, limit))
    conn = db()
    rows = conn.execute(
        "SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    logs = [dict(r) for r in rows]
    return jsonify(logs)


@app.get("/manifest.webmanifest")
def manifest() -> Response:
    data = {
        "name": "ドラゴンかん字 共有Web版",
        "short_name": "ドラゴンかん字",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#eef5ff",
        "theme_color": "#ff8a3d",
        "lang": "ja",
        "icons": []
    }
    return Response(json.dumps(data, ensure_ascii=False), mimetype="application/manifest+json")


@app.get("/sw.js")
def service_worker() -> Response:
    js = """const CACHE='kanji-dragon-mobile-v1';const ASSETS=['/','/api/meta'];self.addEventListener('install',e=>{e.waitUntil(caches.open(CACHE).then(c=>c.addAll(ASSETS)).then(()=>self.skipWaiting()))});self.addEventListener('activate',e=>{e.waitUntil(self.clients.claim())});self.addEventListener('fetch',e=>{if(e.request.method!=='GET')return;e.respondWith(fetch(e.request).catch(()=>caches.match(e.request).then(r=>r||caches.match('/'))))});"""
    return Response(js, mimetype="application/javascript")


INDEX_HTML = r'''
<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<meta name="theme-color" content="#ff8a3d">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="ドラゴンかん字">
<link rel="manifest" href="/manifest.webmanifest">
<title>ドラゴンかん字 共有Web版</title>
<style>
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Hiragino Sans","Yu Gothic",sans-serif;background:#eef5ff;color:#17324d}
.wrap{max-width:1200px;margin:0 auto;padding:12px}.card{background:#fff;border-radius:16px;padding:14px;margin-bottom:12px;box-shadow:0 2px 8px rgba(0,0,0,.08)}
h1,h2,h3,p{margin:0 0 10px}h1{font-size:30px}.small{font-size:13px;line-height:1.7;color:#4a6078}.row{display:flex;gap:8px;flex-wrap:wrap}.grid{display:grid;grid-template-columns:1fr;gap:12px}@media(min-width:980px){.grid{grid-template-columns:1.05fr .95fr}}
input,button,select{font:inherit;-webkit-tap-highlight-color:transparent}input,select{width:100%;padding:14px;border:2px solid #d7e6ff;border-radius:14px;box-sizing:border-box;background:#fff;min-height:52px}button{border:0;border-radius:16px;padding:14px 16px;font-weight:700;cursor:pointer;min-height:54px;touch-action:manipulation}.primary{background:#ff8a3d;color:#fff}.secondary{background:#4f9dff;color:#fff}.ghost{background:#edf5ff;color:#17324d}.full{width:100%}
.tabs{display:flex;gap:8px;flex-wrap:wrap}.tab{padding:10px 14px;border-radius:999px;background:#edf5ff;border:2px solid #d7e6ff;font-weight:800;cursor:pointer}.tab.active{background:#fff4d6;border-color:#ffbf72;color:#844300}.hidden{display:none}
.stats{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}.pill{background:#f7fbff;border:2px solid #d7e6ff;border-radius:14px;padding:10px}.pill .label{font-size:12px;color:#5b7390}.pill .value{font-size:24px;font-weight:800}@media(min-width:700px){.stats{grid-template-columns:repeat(4,1fr)}}
.dragon{color:#fff;border-radius:18px;padding:16px;text-align:center}.dragon-face{font-size:72px;line-height:1;margin:8px 0}.dragon-name{font-size:24px;font-weight:800}.bar{height:12px;background:rgba(255,255,255,.25);border-radius:999px;overflow:hidden;margin-top:10px}.bar>div{height:100%;background:#ffe16b;width:0%}.element-list{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:10px}.element{padding:10px 8px;border-radius:12px;border:2px solid rgba(255,255,255,.4);background:rgba(255,255,255,.18);color:#fff;font-weight:800}.element.active{background:#fff;color:#17324d}
.question{font-size:34px;font-weight:800;line-height:1.4;margin:8px 0 10px;word-break:keep-all}.sub{font-size:15px;color:#536b84}.options{display:grid;grid-template-columns:1fr;gap:10px;margin-top:12px}.option{min-height:72px;font-size:28px;background:#fff;border:3px solid #d7e6ff;color:#17324d}.option.ok{border-color:#16a34a;background:#eefcf2;color:#166534}.option.ng{border-color:#dc2626;background:#fff1f2;color:#991b1b}@media(min-width:700px){.options{grid-template-columns:1fr 1fr}}
.msg{min-height:28px;margin-top:10px;font-weight:800}.good{color:#16a34a}.bad{color:#dc2626}.timerText{font-size:26px;font-weight:800}.timerBar{height:14px;background:#e5efff;border-radius:999px;overflow:hidden;margin-top:6px}.timerFill{height:100%;background:linear-gradient(90deg,#4ade80,#facc15,#fb7185);width:100%}.note{padding:10px 12px;border-radius:12px;background:#eef7ff;color:#24486d;font-size:13px;line-height:1.7;margin-top:8px}.calendar-head{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px}.month-label{font-size:18px;font-weight:800}.calendar{display:grid;grid-template-columns:repeat(7,1fr);gap:6px}.dow,.day{border-radius:12px;padding:8px;text-align:center}.dow{background:#edf5ff;font-size:12px;font-weight:700;color:#54708f}.day{background:#f8fbff;min-height:64px;border:2px solid #e1ecff;display:flex;flex-direction:column;justify-content:flex-start;align-items:center}.day.empty{background:transparent;border:none}.day.active{background:#e7f7ea;border-color:#8ad4a0}.day.today{outline:3px solid #ffb25f}.day .num{font-weight:800}.day .cnt{font-size:12px;margin-top:4px}.day .gift{font-size:14px;margin-top:4px}.table-wrap{overflow:auto}.table{width:100%;border-collapse:collapse;font-size:13px}.table th,.table td{border-bottom:1px solid #e3edf9;padding:8px;text-align:left;vertical-align:top}.table th{background:#f7fbff;position:sticky;top:0}.rank-no{display:inline-block;min-width:24px;text-align:center;border-radius:999px;background:#edf5ff;padding:2px 6px;font-weight:800}.item-list{display:flex;gap:8px;flex-wrap:wrap}.item-badge{background:#fff4cf;border:2px solid #ffd86f;border-radius:999px;padding:8px 10px;font-size:13px;font-weight:700;color:#7a5400}.mobile-only{display:none}.desktop-only{display:block}@media(max-width:699px){body{padding-bottom:84px}.wrap{padding:10px}.card{padding:12px;border-radius:14px}h1{font-size:24px}h2{font-size:20px}.small{font-size:12px}.question{font-size:28px}.timerText{font-size:22px}.dragon-face{font-size:60px}.dragon-name{font-size:22px}.stats{grid-template-columns:repeat(2,1fr)}.element-list{grid-template-columns:repeat(2,1fr)}.table{font-size:12px}.mobile-stack{display:grid;grid-template-columns:1fr;gap:8px}.mobile-only{display:block}.desktop-only{display:none}.sticky-actions{position:fixed;left:0;right:0;bottom:0;z-index:30;background:rgba(255,255,255,.96);backdrop-filter:blur(8px);padding:10px 12px calc(10px + env(safe-area-inset-bottom));box-shadow:0 -2px 10px rgba(0,0,0,.08)}.sticky-actions .row{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px}.sticky-actions button{padding:12px 8px;font-size:14px;min-height:50px}.admin-mobile-note{font-size:12px;color:#5b7390;margin-top:6px}.calendar{gap:4px}.day{min-height:54px;padding:6px}.day .cnt{font-size:11px}}
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>🐉 ドラゴンかん字 共有Web版</h1>
    <p>複数の端末から同じサーバーにアクセスして、プレイヤー・学習ログ・ランキングを共有できる版です。</p>
    <div class="note">このページでは、先生用の<strong>管理画面</strong>と、生徒用の<strong>プレイ画面</strong>を切り替えられます。<br>※ 現在は簡易版のため、アカウントにパスワードはありません。</div>
    <div class="tabs" style="margin-top:10px">
      <button class="tab active" data-tab="play">プレイ</button>
      <button class="tab" data-tab="admin">管理画面</button>
    </div>
  </div>

  <div id="playTab">
    <div class="grid">
      <div>
        <div class="card">
          <h2>プレイヤー設定</h2>
          <div class="row">
            <input id="newName" placeholder="なまえを入れる 例: たろう / さとう塾Aくん">
            <button id="addUser" class="primary full">＋ アカウントを作る</button>
          </div>
          <div style="margin-top:10px"><select id="userSelect"></select></div>
          <div style="margin-top:10px"><select id="gradeSelect">
            <option value="1">1年生</option><option value="2">2年生</option><option value="3">3年生</option>
            <option value="4">4年生</option><option value="5">5年生</option><option value="6">6年生</option>
          </select></div>
        </div>

        <div class="card">
          <h2>ドラゴン</h2>
          <div id="dragonBox" class="dragon">
            <div id="dragonFace" class="dragon-face">🥚</div>
            <div id="dragonName" class="dragon-name">ふわたまエッグ</div>
            <div id="dragonDesc">100問せいかいで うまれるよ</div>
            <div class="bar"><div id="evoBar"></div></div>
            <div id="evoText" class="small" style="color:#fff;margin-top:8px">つぎの進化まであと100</div>
            <div id="attrText" class="small" style="color:#fff;margin-top:8px">えらべる属性: 1こ</div>
            <div id="elements" class="element-list"></div>
          </div>
          <div id="itemList" class="item-list" style="margin-top:8px"></div>
        </div>

        <div class="card">
          <div class="row" style="justify-content:space-between;align-items:center">
            <h2 style="margin:0">クイズ</h2>
            <div>
              <div class="timerText"><span id="timer">20</span>秒</div>
              <div class="timerBar"><div id="timerFill" class="timerFill"></div></div>
            </div>
          </div>
          <div class="row desktop-only" style="margin-top:10px">
            <button id="startBtn" class="primary">▶ スタート</button>
            <button id="pauseBtn" class="ghost">⏸ 止める</button>
            <button id="skipBtn" class="secondary">⏭ とばす</button>
          </div>
          <div class="mobile-only note">スマホでは下の固定ボタンから操作できます。Safari/Chromeの共有メニューから「ホーム画面に追加」もできます。</div>
          <div id="type" class="small" style="margin-top:12px">スタートで開始</div>
          <div id="question" class="question">ここに問題が出ます</div>
          <div id="sub" class="sub">4つからえらんでね</div>
          <div id="options" class="options"></div>
          <div id="msg" class="msg"></div>
        </div>
      </div>

      <div>
        <div class="card">
          <h2>プレイヤー記録</h2>
          <div class="stats">
            <div class="pill"><div class="label">プレイヤー</div><div id="playerName" class="value">-</div></div>
            <div class="pill"><div class="label">学年</div><div id="gradeView" class="value">1</div></div>
            <div class="pill"><div class="label">そう問題数</div><div id="solvedCount" class="value">0</div></div>
            <div class="pill"><div class="label">れんぞく正解</div><div id="streak" class="value">0</div></div>
            <div class="pill"><div class="label">今日の問題数</div><div id="todayCount" class="value">0</div></div>
            <div class="pill"><div class="label">今週の問題数</div><div id="weekCount" class="value">0</div></div>
            <div class="pill"><div class="label">連続日数</div><div id="dayStreak" class="value">0</div></div>
            <div class="pill"><div class="label">のこり漢字</div><div id="leftCount" class="value">0</div></div>
          </div>
        </div>

        <div class="card">
          <h2>カレンダー</h2>
          <div class="calendar-head">
            <button id="prevMonth" class="ghost">◀ 前の月</button>
            <div id="monthLabel" class="month-label"></div>
            <button id="nextMonth" class="ghost">次の月 ▶</button>
          </div>
          <div class="calendar" id="calendarGrid"></div>
        </div>

        <div class="card">
          <h2>1週間ランキング</h2>
          <div class="table-wrap">
            <table class="table"><thead><tr><th>順位</th><th>名前</th><th>学年</th><th>7日間の問題数</th><th>今日</th></tr></thead><tbody id="rankingBody"></tbody></table>
          </div>
        </div>
      </div>
    </div>
  </div>

  <div id="adminTab" class="hidden">
    <div class="card">
      <div class="admin-mobile-note">スマホでは表を横にスクロールできます。</div>
      <h2>アカウント一覧</h2>
      <div class="table-wrap"><table class="table"><thead><tr><th>名前</th><th>学年</th><th>最終プレイ</th><th>総問題数</th><th>今週</th><th>連続日数</th><th>アイテム</th></tr></thead><tbody id="adminAccountBody"></tbody></table></div>
    </div>
    <div class="card">
      <h2>最近の学習ログ</h2>
      <div class="table-wrap"><table class="table"><thead><tr><th>日時</th><th>名前</th><th>学年</th><th>種類</th><th>問題</th><th>選んだ答え</th><th>結果</th></tr></thead><tbody id="adminLogBody"></tbody></table></div>
    </div>
  </div>
</div>
<div class="sticky-actions mobile-only">
  <div class="row">
    <button id="startBtnMobile" class="primary">▶ スタート</button>
    <button id="pauseBtnMobile" class="ghost">⏸ 止める</button>
    <button id="skipBtnMobile" class="secondary">⏭ とばす</button>
  </div>
</div>
<script>
const state={users:[],meta:null,currentUserId:null,summary:null,question:null,timerId:null,endAt:0,calendarYear:new Date().getFullYear(),calendarMonth:new Date().getMonth()+1};
const $=id=>document.getElementById(id);
const pad=n=>String(n).padStart(2,'0');
async function api(url,opts={}){const res=await fetch(url,{headers:{'Content-Type':'application/json'},...opts});const data=await res.json();if(!res.ok)throw new Error(data.error||'error');return data}
function showMsg(text,cls=''){const m=$('msg');m.textContent=text;m.className='msg '+cls}
function resetQuestion(text='4つからえらんでね'){$('type').textContent='スタートで開始';$('question').textContent='ここに問題が出ます';$('sub').textContent=text;$('options').innerHTML='';$('timer').textContent='20';$('timerFill').style.width='100%'}
async function loadMeta(){state.meta=await api('/api/meta')}
async function loadUsers(){state.users=await api('/api/users');renderUsers();if(!state.currentUserId && state.users.length){state.currentUserId=state.users[0].id}if(state.currentUserId){await loadSummary();await loadCalendar();}await loadRanking();await loadAdmin()}
function renderUsers(){const sel=$('userSelect');sel.innerHTML='';state.users.forEach(u=>{const o=document.createElement('option');o.value=u.id;o.textContent=u.name;sel.appendChild(o)});if(state.currentUserId)sel.value=String(state.currentUserId)}
async function createUser(){const name=$('newName').value.trim();if(!name)return;try{const user=await api('/api/users',{method:'POST',body:JSON.stringify({name})});$('newName').value='';state.currentUserId=user.id;await loadUsers();showMsg('アカウントを作りました','good')}catch(e){showMsg(e.message,'bad')}}
async function changeUser(id){state.currentUserId=Number(id);await loadSummary();await loadCalendar();showMsg('プレイヤーを切り替えました')}
async function changeGrade(grade){if(!state.currentUserId)return;await api(`/api/users/${state.currentUserId}/grade`,{method:'POST',body:JSON.stringify({grade:Number(grade)})});await loadUsers();showMsg(`${grade}年生に変更しました`);pauseGame();resetQuestion(`${grade}年生であそべます`) }
async function loadSummary(){if(!state.currentUserId)return;state.summary=await api(`/api/users/${state.currentUserId}/summary`);renderSummary()}
function renderSummary(){const s=state.summary;if(!s)return;$('playerName').textContent=s.name;$('gradeView').textContent=s.grade;$('solvedCount').textContent=s.correct+s.wrong;$('streak').textContent=s.streak;$('todayCount').textContent=s.today_count;$('weekCount').textContent=s.week_count;$('dayStreak').textContent=s.day_streak;$('leftCount').textContent=s.remaining;$('gradeSelect').value=String(s.grade);const stage=s.stage;$('dragonFace').textContent=stage.face;$('dragonName').textContent=stage.name;$('dragonDesc').textContent=stage.desc;const currentBase=Math.floor(s.correct/100)*100;const nextGoal=Math.min((Math.floor(s.correct/100)+1)*100,600);const progress=s.correct>=600?100:((s.correct-currentBase)/100)*100;$('evoBar').style.width=Math.max(0,Math.min(100,progress))+'%';$('evoText').textContent=s.correct>=600?'さいしゅう進化！':`つぎの進化まであと ${nextGoal-s.correct}`;$('attrText').textContent=`えらべる属性: ${s.attr_limit}こ`;
 const colorMap=Object.fromEntries(state.meta.elements.map(e=>[e.id,e.color]));const colors=s.attrs.map(a=>colorMap[a]).filter(Boolean);$('dragonBox').style.background=colors.length<=1?`linear-gradient(135deg,${colors[0]||'#64748b'},#1e293b)`:`linear-gradient(135deg,${colors.join(',')})`;const elBox=$('elements');elBox.innerHTML='';state.meta.elements.forEach(el=>{const b=document.createElement('button');b.className='element'+(s.attrs.includes(el.id)?' active':'');b.textContent=el.icon+' '+el.name;b.onclick=()=>toggleAttr(el.id);elBox.appendChild(b)});const itemBox=$('itemList');itemBox.innerHTML='';if(!s.items.length)itemBox.innerHTML='<div class="small">まだ特別アイテムはありません</div>';else s.items.slice().reverse().forEach(item=>{const d=document.createElement('div');d.className='item-badge';d.textContent=`🎁 ${item.name} (${item.date})`;itemBox.appendChild(d)})}
async function toggleAttr(id){if(!state.summary)return;let attrs=[...(state.summary.attrs||[])];if(attrs.includes(id)){if(attrs.length===1)return;attrs=attrs.filter(x=>x!==id)}else{if(attrs.length>=state.summary.attr_limit){showMsg(`いまは属性を${state.summary.attr_limit}こまで選べます`);return}attrs.push(id)}await api(`/api/users/${state.currentUserId}/attrs`,{method:'POST',body:JSON.stringify({attrs})});await loadSummary()}
async function loadCalendar(){if(!state.currentUserId)return;const data=await api(`/api/users/${state.currentUserId}/calendar?year=${state.calendarYear}&month=${state.calendarMonth}`);$('monthLabel').textContent=`${data.year}年${data.month}月`;const grid=$('calendarGrid');grid.innerHTML='';['日','月','火','水','木','金','土'].forEach(x=>{const e=document.createElement('div');e.className='dow';e.textContent=x;grid.appendChild(e)});const first=new Date(data.year,data.month-1,1);for(let i=0;i<first.getDay();i++){const e=document.createElement('div');e.className='day empty';grid.appendChild(e)};data.days.forEach(day=>{const d=new Date(day.date+'T00:00:00');const cell=document.createElement('div');cell.className='day'+(day.count>0?' active':'')+(day.date===data.today?' today':'');cell.innerHTML=`<div class="num">${d.getDate()}</div><div class="cnt">${day.count?day.count+'問':''}</div><div class="gift">${day.reward?'🎁':''}</div>`;grid.appendChild(cell)})}
async function loadRanking(){const rows=await api('/api/ranking');const body=$('rankingBody');body.innerHTML='';rows.forEach((r,i)=>{const tr=document.createElement('tr');tr.innerHTML=`<td><span class="rank-no">${i+1}</span></td><td>${r.name}</td><td>${r.grade}年</td><td>${r.week_count}</td><td>${r.today_count}</td>`;body.appendChild(tr)})}
async function loadAdmin(){const accounts=await api('/api/admin/accounts');const logs=await api('/api/admin/logs?limit=200');const ab=$('adminAccountBody');ab.innerHTML='';accounts.forEach(a=>{const tr=document.createElement('tr');tr.innerHTML=`<td>${a.name}</td><td>${a.grade}年</td><td>${a.last_played?new Date(a.last_played).toLocaleString('ja-JP'): '-'}</td><td>${a.solved}</td><td>${a.week_count}</td><td>${a.day_streak}</td><td>${a.items}</td>`;ab.appendChild(tr)});const lb=$('adminLogBody');lb.innerHTML='';logs.forEach(log=>{const q=log.qtype==='read'?`${log.kanji}の読み`:`${log.reading}の漢字`;const tr=document.createElement('tr');tr.innerHTML=`<td>${new Date(log.ts).toLocaleString('ja-JP')}</td><td>${log.player_name}</td><td>${log.grade}年</td><td>${log.qtype==='read'?'読み':'書き'}</td><td>${q}</td><td>${log.selected||'-'}</td><td>${log.result}</td>`;lb.appendChild(tr)})}
async function startGame(){if(!state.currentUserId){showMsg('先にアカウントを選んでください','bad');return}await nextQuestion()}
async function nextQuestion(){stopTimer();state.question=await api(`/api/users/${state.currentUserId}/question`);$('type').textContent=state.question.type==='read'?`${state.question.grade}年生・よみをえらぶ問題`:`${state.question.grade}年生・かきをえらぶ問題`;$('question').textContent=state.question.type==='read'?`「${state.question.kanji}」の よみは？`:`「${state.question.reading}」を 漢字で書くと？`;$('sub').textContent=`4つから 1つえらぼう / この学年の残り: ${state.question.remaining}`;const box=$('options');box.innerHTML='';showMsg('');state.question.options.forEach(opt=>{const b=document.createElement('button');b.className='option';b.textContent=opt;b.onclick=()=>answerQuestion(opt);box.appendChild(b)});startTimer()}
function startTimer(){state.endAt=Date.now()+20000;tick();state.timerId=setInterval(tick,100)}
function stopTimer(){if(state.timerId)clearInterval(state.timerId);state.timerId=null}
function tick(){const ms=state.endAt-Date.now();$('timer').textContent=Math.max(0,Math.ceil(ms/1000));$('timerFill').style.width=(Math.max(0,ms)/20000*100)+'%';if(ms<=0){stopTimer();timeoutQuestion()}}
function lockButtons(correct,selected){[...document.querySelectorAll('.option')].forEach(b=>{b.disabled=true;if(b.textContent===correct)b.classList.add('ok');if(selected&&selected!==correct&&b.textContent===selected)b.classList.add('ng')})}
async function answerQuestion(selected){if(!state.question)return;stopTimer();const data=await api(`/api/users/${state.currentUserId}/answer`,{method:'POST',body:JSON.stringify({question_id:state.question.question_id,selected})});lockButtons(data.answer,selected);if(data.result==='せいかい')showMsg(`せいかい！ ${data.answer}`,'good');else showMsg(`おしい！ こたえは ${data.answer}`,'bad');if(data.reward)showMsg(`1週間れんぞく達成！ ${data.reward.name} をゲット！`,'good');await refreshAfterPlay();setTimeout(nextQuestion,900)}
async function timeoutQuestion(){if(!state.question)return;const data=await api(`/api/users/${state.currentUserId}/timeout`,{method:'POST',body:JSON.stringify({question_id:state.question.question_id})});lockButtons(data.answer,'');showMsg(`時間切れ！ こたえは ${data.answer}`,'bad');if(data.reward)showMsg(`1週間れんぞく達成！ ${data.reward.name} をゲット！`,'good');await refreshAfterPlay();setTimeout(nextQuestion,900)}
async function skipQuestion(){if(!state.question)return;stopTimer();const data=await api(`/api/users/${state.currentUserId}/skip`,{method:'POST',body:JSON.stringify({question_id:state.question.question_id})});lockButtons(data.answer,'');showMsg(`スキップ。こたえは ${data.answer}`);if(data.reward)showMsg(`1週間れんぞく達成！ ${data.reward.name} をゲット！`,'good');await refreshAfterPlay();setTimeout(nextQuestion,700)}
function pauseGame(){stopTimer();showMsg('止めたよ。再開はスタート')}
async function refreshAfterPlay(){await loadSummary();await loadCalendar();await loadRanking();await loadAdmin()}
function switchTab(tab){document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('active',t.dataset.tab===tab));$('playTab').classList.toggle('hidden',tab!=='play');$('adminTab').classList.toggle('hidden',tab!=='admin')}

document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>switchTab(t.dataset.tab));
$('addUser').onclick=createUser;$('userSelect').onchange=e=>changeUser(e.target.value);$('gradeSelect').onchange=e=>changeGrade(e.target.value);$('startBtn').onclick=startGame;$('pauseBtn').onclick=pauseGame;$('skipBtn').onclick=skipQuestion;if($('startBtnMobile'))$('startBtnMobile').onclick=startGame;if($('pauseBtnMobile'))$('pauseBtnMobile').onclick=pauseGame;if($('skipBtnMobile'))$('skipBtnMobile').onclick=skipQuestion;
if('serviceWorker' in navigator){window.addEventListener('load',()=>navigator.serviceWorker.register('/sw.js').catch(()=>{}));}
$('prevMonth').onclick=()=>{state.calendarMonth--;if(state.calendarMonth<1){state.calendarMonth=12;state.calendarYear--}loadCalendar()};
$('nextMonth').onclick=()=>{state.calendarMonth++;if(state.calendarMonth>12){state.calendarMonth=1;state.calendarYear++}loadCalendar()};
(async()=>{await loadMeta();await loadUsers();resetQuestion(`${state.currentUserId?'学年を選んでスタートできます':'先にアカウントを作ってください'}`)})().catch(err=>showMsg(err.message,'bad'));
</script>
</body>
</html>
'''


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    app.run(host="0.0.0.0", port=port, debug=False)
