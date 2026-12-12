import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qsl, urlsplit

import requests
from flask import Flask, jsonify, request, send_from_directory
from waitress import serve

ROOT = Path(__file__).resolve().parent
TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
DB = os.getenv("DB_PATH", "neon_case.sqlite3")
INITIAL = 50000
CATALOG = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))["cases"]
CASES = {c["id"]: c for c in CATALOG}
GIFTS = json.loads((ROOT / "gifts.json").read_text(encoding="utf-8"))["gifts"]
GIFT_MAP = {g["slug"]: g for g in GIFTS}
def demo_pool(case):
    return [GIFT_MAP[slug] for slug in case["preview_slugs"]]

from menu_assets import register_menu_assets

app = Flask(__name__, static_folder=None)
register_menu_assets(app)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
log = logging.getLogger("neon-case")


def verify_init(raw, token, now=None, player=False):
    if not raw or len(raw) > 16000 or not token:
        raise ValueError("Открой Mini App через Telegram")
    pairs = parse_qsl(raw, strict_parsing=True, keep_blank_values=True, max_num_fields=50)
    data = dict(pairs)
    if len(pairs) != len(data):
        raise ValueError("Некорректная авторизация")
    supplied = data.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    expected = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(supplied, expected):
        raise ValueError("Некорректная авторизация")
    now = time.time() if now is None else now
    age = now - int(data["auth_date"])
    if age < -60 or age > 86400:
        raise ValueError("Сессия истекла. Открой приложение заново")
    user = json.loads(data["user"])
    uid = user["id"]
    if type(uid) is not int or uid <= 0:
        raise ValueError("Некорректный пользователь")
    if player:
        return uid, user.get("username")
    return uid, str(user.get("first_name", "Игрок"))[:80]


from players_db import PlayerDB
from admin_commands import handle_admin_command
players = PlayerDB(lambda: os.getenv("PLAYERS_DB_PATH") or str(Path(DB).with_name("neon_players.sqlite3")))
players.routes(app, lambda raw: verify_init(raw, TOKEN, player=True))


def connect():
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    Path(DB).parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, balance INTEGER NOT NULL,
          bonus_day INTEGER NOT NULL DEFAULT -1);
        CREATE TABLE IF NOT EXISTS collection(
          id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,
          case_id TEXT NOT NULL, item TEXT NOT NULL, created INTEGER NOT NULL,
          request_id TEXT NOT NULL, UNIQUE(uid, request_id));
        """)
        db.execute("CREATE INDEX IF NOT EXISTS collection_user ON collection(uid,id)")


def identity():
    try:
        return verify_init(request.headers.get("X-Telegram-Init-Data", ""), TOKEN)
    except (ValueError, KeyError, TypeError, OverflowError):
        return None


def prepare(db, uid, name):
    db.execute("INSERT OR IGNORE INTO users(id,name,balance) VALUES(?,?,?)",
               (uid, name, INITIAL))
    db.execute("UPDATE users SET name=? WHERE id=?", (name, uid))


def state(db, uid):
    u = db.execute("SELECT name,balance,bonus_day FROM users WHERE id=?", (uid,)).fetchone()
    items = db.execute("SELECT id,case_id,item,created FROM collection WHERE uid=? ORDER BY id DESC LIMIT 200", (uid,)).fetchall()
    total = db.execute("SELECT COUNT(*) FROM collection WHERE uid=?", (uid,)).fetchone()[0]
    return {"name":u["name"], "balance":u["balance"], "total":total,
            "can_bonus":u["bonus_day"] != int(time.time() // 86400),
            "items":[{"id":r["id"],"case_id":r["case_id"],"created":r["created"],**json.loads(r["item"])} for r in items]}


@app.after_request
def headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def index():
    from flask import redirect
    return redirect("/v106/", code=302)


@app.get("/v106/")
def index_v106():
    return send_from_directory(ROOT / "web" / "v106", "index.html")


@app.get("/v106/<path:name>")
def assets_v106(name):
    return send_from_directory(ROOT / "web" / "v106", name)


@app.get("/legacy")
def legacy_index():
    return send_from_directory(ROOT / "web", "index.html")


@app.get("/assets/<path:name>")
def assets(name):
    return send_from_directory(ROOT / "web", name)


@app.get("/health")
def health():
    return jsonify(ok=True, app="neon-case", version="7.0")


@app.get("/api/catalog")
def catalog():
    return jsonify(cases=CATALOG, gifts=GIFTS, demo=True, odds="Plush Pepe: 0,00001% за открытие; остальные призы делят оставшуюся вероятность")


@app.get("/api/state")
def get_state():
    who = identity()
    if not who:
        return jsonify(error="Открой Mini App из Telegram или обнови сессию"), 401
    with connect() as db:
        prepare(db, *who)
        return jsonify(state(db, who[0]))


@app.post("/api/open")
def open_case():
    who = identity()
    if not who:
        return jsonify(error="Открой Mini App из Telegram"), 401
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Некорректный запрос"), 400
    case = CASES.get(body.get("case_id")) if isinstance(body.get("case_id"), str) else None
    try:
        rid = str(uuid.UUID(body.get("request_id", "")))
    except (ValueError, TypeError, AttributeError):
        return jsonify(error="Некорректный запрос"), 400
    if not case:
        return jsonify(error="Кейс не найден"), 404
    uid, name = who
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        prepare(db, uid, name)
        old = db.execute("SELECT item,case_id FROM collection WHERE uid=? AND request_id=?", (uid,rid)).fetchone()
        if old:
            if old["case_id"] != case["id"]:
                return jsonify(error="Повтор запроса с другим кейсом"), 409
            return jsonify(prize=json.loads(old["item"]),state=state(db,uid))
        cur = db.execute("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?", (case["price"],uid,case["price"]))
        if cur.rowcount != 1:
            return jsonify(error="Недостаточно условных очков"), 409
        pool = demo_pool(case)
        rare = [p for p in pool if p.get("slug") == "plushpepe"]
        normal = [p for p in pool if p.get("slug") != "plushpepe"]
        prize = secrets.choice(rare if rare and (not normal or secrets.randbelow(10_000_000) == 0) else normal)
        db.execute("INSERT INTO collection(uid,case_id,item,created,request_id) VALUES(?,?,?,?,?)",
                   (uid,case["id"],json.dumps(prize,ensure_ascii=False),int(time.time()),rid))
        return jsonify(prize=prize,state=state(db,uid))


@app.post("/api/bonus")
def bonus():
    who = identity()
    if not who:
        return jsonify(error="Открой Mini App из Telegram"), 401
    uid, name = who
    day = int(time.time() // 86400)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        prepare(db, uid, name)
        db.execute("UPDATE users SET balance=balance+10000, bonus_day=? WHERE id=? AND bonus_day<>?", (day,uid,day))
        return jsonify(state(db,uid))


def telegram(method, **params):
    try:
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/{method}", json=params, timeout=35)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError("Telegram API rejected request")
        return data["result"]
    except (requests.RequestException, ValueError, KeyError):
        raise RuntimeError("Telegram API unavailable") from None


def bot_loop():
    button = {"text":"Открыть NEON CASE","web_app":{"url":WEBAPP_URL}}
    offset = 0
    while True:
        try:
            telegram("deleteWebhook",drop_pending_updates=False)
            telegram("setChatMenuButton",menu_button={"type":"web_app",**button})
            telegram("setMyCommands",commands=[{"command":"start","description":"Открыть демо"}])
            break
        except RuntimeError as e:
            log.warning("%s",e)
            time.sleep(10)
    while True:
        try:
            updates = telegram("getUpdates",offset=offset,timeout=20,allowed_updates=["message"])
            for update in updates:
                msg = update.get("message", {})
                chat = msg.get("chat", {})
                handled, reply = handle_admin_command(msg, players)
                if handled:
                    if reply is not None:
                        telegram("sendMessage", chat_id=chat["id"], text=reply)
                    offset = update["update_id"] + 1
                    continue
                if chat.get("type") == "private":
                    sender = msg.get("from", {})
                    if not sender.get("is_bot") and type(sender.get("id")) is int and sender["id"] > 0:
                        players.register(sender["id"], sender.get("username"))
                    text = msg.get("text", "").strip()
                    if text.split("@", 1)[0].split(" ", 1)[0] == "/start" or text in ("🎮 BR Online", "/bronline"):
                        telegram("sendMessage", chat_id=chat["id"], text="Меню обновлено: NEON CASE", reply_markup={"remove_keyboard": True})
                    telegram("sendMessage",chat_id=chat["id"],
                             text="NEON CASE — коллекционная демоверсия. Только условные очки, без платежей и вывода. Для сохранения прогресса храним Telegram ID, username, тестовые звёзды, билеты и инвентарь.",
                             reply_markup={"inline_keyboard":[[button]]})
                offset = update["update_id"] + 1
        except (RuntimeError, sqlite3.Error) as e:
            log.warning("Ошибка бота или базы данных: %s",type(e).__name__)
            time.sleep(5)


def main():
    logging.basicConfig(level=logging.INFO)
    if not TOKEN:
        raise SystemExit("Укажи BOT_TOKEN в переменных окружения.")
    url = urlsplit(WEBAPP_URL)
    if url.scheme != "https" or not url.hostname:
        raise SystemExit("Укажи публичный HTTPS WEBAPP_URL.")
    init_db()
    player_path = Path(players.path()).expanduser().resolve()
    existed = player_path.is_file()
    if not existed:
        log.warning("PLAYERS DB: file not found at %s; creating new storage. Check persistent disk / PLAYERS_DB_PATH if restoring a previous deployment.", player_path)
    with players.connect() as db:
        count = db.execute("SELECT COUNT(*) FROM players").fetchone()[0]
        gifts = db.execute("SELECT COUNT(*) FROM player_gifts").fetchone()[0]
    log.info("PLAYERS DB: %s | existing=%s | players=%s | gifts=%s", player_path, existed, count, gifts)
    if not os.getenv("PLAYERS_DB_PATH"):
        log.warning("PLAYERS_DB_PATH is unset; confirm that the current SQLite directory survives BotHost repository updates.")
    log.info("NEON CASE v11.0.9 | HTTP port %s | player storage initialized", os.getenv("PORT", "8000"))
    Thread(target=bot_loop,daemon=True).start()
    serve(app,host="0.0.0.0",port=int(os.getenv("PORT","8000")),threads=4)


if __name__ == "__main__":
    main()
