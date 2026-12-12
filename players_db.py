"""Private persistence for Neon Case's simulated v108 economy.

The browser submits its own demo snapshot. These values are NOT financial
balances and must never be used for real payments or withdrawals.
"""
import hashlib
import logging
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from contextlib import contextmanager
from flask import jsonify, request

MAX_SAFE = 9007199254740991
MAX_ITEMS = 3000
MAX_TOPUP = 20_000
DAY_SECONDS = 86_400
RESET_UTC = 3 * 3600  # 06:00 Moscow (UTC+3)

def topup_window(now):
    day = (int(now) - RESET_UTC) // DAY_SECONDS
    return day, (day + 1) * DAY_SECONDS + RESET_UTC

IMAGE = re.compile(r"assets/[A-Za-z0-9_./-]{1,240}\Z")
VARIANTS = {"": "", "Black": "black", "Onyx Black": "onyx_black"}
GRADIENTS = {"Black": "radial-gradient(circle, rgb(59, 61, 64), rgb(5, 5, 5))",
             "Onyx Black": "radial-gradient(circle, rgb(77, 82, 84), rgb(49, 54, 56))"}

class PlayerDB:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connect(self):
        path = Path(self.path())
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS players(
                telegram_id INTEGER PRIMARY KEY,
                username TEXT,
                stars INTEGER NOT NULL DEFAULT 0,
                tickets INTEGER NOT NULL DEFAULT 0,
                last_daily INTEGER NOT NULL DEFAULT 0,
                subscribed INTEGER NOT NULL DEFAULT 0,
                task_claimed INTEGER NOT NULL DEFAULT 0,
                revision INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                last_seen INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS player_gifts(
                telegram_id INTEGER NOT NULL REFERENCES players(telegram_id) ON DELETE CASCADE,
                gift_id TEXT NOT NULL,
                catalog_id TEXT NOT NULL,
                image TEXT NOT NULL, name TEXT NOT NULL,
                variant TEXT NOT NULL, price INTEGER NOT NULL,
                position INTEGER NOT NULL,
                PRIMARY KEY(telegram_id,gift_id)
            );
            CREATE INDEX IF NOT EXISTS player_gifts_position
                ON player_gifts(telegram_id,position);
            CREATE TABLE IF NOT EXISTS admin_star_grants(
                admin_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                telegram_id INTEGER NOT NULL REFERENCES players(telegram_id),
                amount INTEGER NOT NULL CHECK(amount BETWEEN 1 AND 2100000000),
                balance_after INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY(admin_id,message_id)
            );
            CREATE TABLE IF NOT EXISTS daily_demo_topups(
                telegram_id INTEGER NOT NULL REFERENCES players(telegram_id),
                day INTEGER NOT NULL,
                amount INTEGER NOT NULL CHECK(amount BETWEEN 1 AND 20000),
                created_at INTEGER NOT NULL,
                PRIMARY KEY(telegram_id,day)
            );
            CREATE TABLE IF NOT EXISTS demo_upgrade_chances(
                telegram_id INTEGER PRIMARY KEY REFERENCES players(telegram_id) ON DELETE CASCADE,
                chance INTEGER NOT NULL CHECK(chance BETWEEN 0 AND 100)
            );
            CREATE TABLE IF NOT EXISTS demo_upgrade_audit(
                admin_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                telegram_id INTEGER NOT NULL REFERENCES players(telegram_id),
                chance INTEGER CHECK(chance BETWEEN 0 AND 100),
                created_at INTEGER NOT NULL,
                PRIMARY KEY(admin_id,message_id)
            );
            CREATE TABLE IF NOT EXISTS player_migrations(
                name TEXT PRIMARY KEY, applied_at INTEGER NOT NULL
            );
            """)
            # One-time reset requested by the owner; preserve balance, tickets and grants.
            db.execute("BEGIN IMMEDIATE")
            marker=db.execute("INSERT OR IGNORE INTO player_migrations(name,applied_at) VALUES(?,?)",
                              ("reset_pre_v110_gifts",int(time.time())))
            if marker.rowcount:
                db.execute("DELETE FROM player_gifts")
                db.execute("UPDATE players SET revision=revision+1")
            db.commit()
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def prepare(db, uid, username):
        if type(uid) is not int or not 0 < uid <= MAX_SAFE:
            raise ValueError("Invalid Telegram ID")
        username = username if isinstance(username, str) and re.fullmatch(r"[A-Za-z0-9_]{1,64}", username) else None
        now = int(time.time())
        db.execute("""INSERT INTO players(telegram_id,username,created_at,last_seen)
            VALUES(?,?,?,?) ON CONFLICT(telegram_id) DO UPDATE SET
            username=excluded.username,last_seen=excluded.last_seen""", (uid,username,now,now))

    def register(self, uid, username):
        with self.connect() as db:
            self.prepare(db,uid,username)

    def grant_stars(self, admin_id, message_id, uid, amount):
        # This method is called only after checking the Telegram sender.
        if type(amount) is not int or not 1 <= amount <= 2_100_000_000:
            raise ValueError("Invalid grant amount")
        if any(type(v) is not int or not 0 < v <= MAX_SAFE for v in (admin_id,message_id,uid)):
            raise ValueError("Invalid grant identity")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT telegram_id,amount,balance_after FROM admin_star_grants WHERE admin_id=? AND message_id=?",
                (admin_id,message_id)).fetchone()
            if existing:
                if existing["telegram_id"] != uid or existing["amount"] != amount:
                    return {"status":"conflict"}
                return {"status":"duplicate","balance":existing["balance_after"]}
            player = db.execute("SELECT stars FROM players WHERE telegram_id=?", (uid,)).fetchone()
            if not player:
                return {"status":"missing"}
            balance = player["stars"] + amount
            if balance > MAX_SAFE:
                return {"status":"overflow"}
            db.execute("UPDATE players SET stars=?,revision=revision+1 WHERE telegram_id=?", (balance,uid))
            db.execute("""INSERT INTO admin_star_grants
                (admin_id,message_id,telegram_id,amount,balance_after,created_at)
                VALUES(?,?,?,?,?,?)""", (admin_id,message_id,uid,amount,balance,int(time.time())))
            return {"status":"ok","balance":balance}

    def set_upgrade_chance(self, admin_id, message_id, uid, chance):
        if any(type(v) is not int or not 0 < v <= MAX_SAFE for v in (admin_id,message_id,uid)):
            raise ValueError("Invalid admin action identity")
        if chance is not None and (type(chance) is not int or chance != 100):
            raise ValueError("Invalid demo chance")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old=db.execute("SELECT telegram_id,chance FROM demo_upgrade_audit WHERE admin_id=? AND message_id=?",
                           (admin_id,message_id)).fetchone()
            if old:
                return {"status":"duplicate" if old["telegram_id"]==uid and old["chance"]==chance else "conflict"}
            if not db.execute("SELECT 1 FROM players WHERE telegram_id=?",(uid,)).fetchone():
                return {"status":"missing"}
            if chance is None:
                db.execute("DELETE FROM demo_upgrade_chances WHERE telegram_id=?",(uid,))
            else:
                db.execute("""INSERT INTO demo_upgrade_chances(telegram_id,chance) VALUES(?,?)
                    ON CONFLICT(telegram_id) DO UPDATE SET chance=excluded.chance""",(uid,chance))
            db.execute("INSERT INTO demo_upgrade_audit(admin_id,message_id,telegram_id,chance,created_at) VALUES(?,?,?,?,?)",
                       (admin_id,message_id,uid,chance,int(time.time())))
            return {"status":"ok"}

    @staticmethod
    def upgrade_chance(db,uid):
        row=db.execute("SELECT chance FROM demo_upgrade_chances WHERE telegram_id=?",(uid,)).fetchone()
        return 100 if row and row["chance"] == 100 else None

    @staticmethod
    def read(db,uid):
        p = db.execute("SELECT * FROM players WHERE telegram_id=?", (uid,)).fetchone()
        gifts = []
        for row in db.execute("SELECT * FROM player_gifts WHERE telegram_id=? ORDER BY position", (uid,)):
            g = {k:row[k] for k in ("gift_id","catalog_id","image","name","variant","price")}
            g["backdrop"] = VARIANTS[g["variant"]]
            if g["variant"]:
                g["variantGradient"] = GRADIENTS[g["variant"]]
            gifts.append(g)
        return {"telegram_id":uid,"username":p["username"],"revision":p["revision"],
                "stars":p["stars"],"tickets":p["tickets"],"lastDaily":p["last_daily"],
                "subscribed":bool(p["subscribed"]),"taskClaimed1000":bool(p["task_claimed"]),
                "inventory":gifts,"upgradeChanceOverride":PlayerDB.upgrade_chance(db,uid),"demo":True}

    @staticmethod
    def validate(data):
        if not isinstance(data,dict):
            raise ValueError("Invalid snapshot")
        def number(key):
            v = data.get(key)
            if type(v) is not int or not 0 <= v <= MAX_SAFE:
                raise ValueError("Invalid "+key)
            return v
        rev,stars,tickets,daily = (number(k) for k in ("revision","stars","tickets","lastDaily"))
        if type(data.get("subscribed")) is not bool or type(data.get("taskClaimed1000")) is not bool:
            raise ValueError("Invalid flags")
        items = data.get("inventory")
        if not isinstance(items,list) or len(items)>MAX_ITEMS:
            raise ValueError("Invalid inventory")
        seen=set()
        gifts=[]
        for item in items:
            if not isinstance(item,dict):
                raise ValueError("Invalid gift")
            try:
                gid=str(uuid.UUID(item.get("gift_id","")))
            except (ValueError,TypeError,AttributeError):
                raise ValueError("Invalid gift ID") from None
            image=item.get("image")
            variant=item.get("variant") or ""
            name=item.get("name") or "Подарок"
            price=item.get("price")
            if (gid in seen or not isinstance(image,str) or not IMAGE.fullmatch(image)
                or ".." in image.split("/") or "//" in image or not isinstance(variant,str)
                or variant not in VARIANTS or type(price) is not int or not 0<price<=MAX_SAFE
                or not isinstance(name,str) or len(name)>160 or any(c in name for c in '<>&"')
                or any(ord(c)<32 for c in name)):
                raise ValueError("Invalid gift")
            seen.add(gid)
            catalog_id=hashlib.sha256((image.rsplit("/",1)[-1]+"|"+variant).encode()).hexdigest()[:24]
            gifts.append((gid,catalog_id,image,name,variant,price))
        return rev,stars,tickets,daily,int(data["subscribed"]),int(data["taskClaimed1000"]),gifts

    @staticmethod
    def topup_status(db,uid,now):
        day,reset=topup_window(now)
        used=db.execute("SELECT amount FROM daily_demo_topups WHERE telegram_id=? AND day=?", (uid,day)).fetchone()
        spent=used["amount"] if used else 0
        remaining=max(0,MAX_TOPUP-spent)
        return {"available":remaining>0,"used":spent,"remaining":remaining,
                "max_amount":MAX_TOPUP,"reset_at":reset,"server_time":int(now)}

    def routes(self,app,verify):
        @app.route("/api/v108/upgrade-chance",methods=["GET"])
        def demo_upgrade_chance():
            try:
                uid,username=verify(request.headers.get("X-Telegram-Init-Data",""))
            except (ValueError,KeyError,TypeError,OverflowError):
                return jsonify(error="Открой Mini App через Telegram"),401
            with self.connect() as db:
                return jsonify(upgradeChanceOverride=self.upgrade_chance(db,uid),demo=True)

        @app.errorhandler(sqlite3.Error)
        def database_error(error):
            logging.getLogger("neon-case").exception("SQLite operation failed")
            return jsonify(error="Ошибка SQLite на сервере. Проверь журнал BotHost.",code="sqlite_error"),503

        @app.errorhandler(413)
        def request_too_large(error):
            return jsonify(error="Размер запроса превышает лимит сервера.",code="request_too_large"),413

        @app.route("/api/v108/topup",methods=["GET","POST"])
        def demo_topup():
            try:
                uid,username=verify(request.headers.get("X-Telegram-Init-Data",""))
            except (ValueError,KeyError,TypeError,OverflowError):
                return jsonify(error="Открой Mini App через Telegram"),401
            if request.method=="POST":
                body=request.get_json(silent=True)
                if not isinstance(body,dict):
                    return jsonify(error="Некорректный запрос"),400
                amount,revision=body.get("amount"),body.get("revision")
                if type(amount) is not int or not 1<=amount<=MAX_TOPUP or type(revision) is not int or revision<0:
                    return jsonify(error="От 1 до 20 000 тестовых звёзд"),400
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                self.prepare(db,uid,username)
                now=int(time.time())
                status=self.topup_status(db,uid,now)
                if request.method=="GET":
                    return jsonify(status)
                if amount>status["remaining"]:
                    return jsonify(error="Суточный лимит: осталось %s звёзд. Сброс в 06:00 МСК." % status["remaining"],**status),429
                p=db.execute("SELECT stars,revision FROM players WHERE telegram_id=?",(uid,)).fetchone()
                if p["revision"]!=revision:
                    return jsonify(error="Баланс изменился. Переоткрой Mini App.",**status),409
                if p["stars"]>MAX_SAFE-amount:
                    return jsonify(error="Превышен допустимый баланс",**status),400
                day,_=topup_window(now)
                db.execute("""INSERT INTO daily_demo_topups(telegram_id,day,amount,created_at)
                    VALUES(?,?,?,?) ON CONFLICT(telegram_id,day) DO UPDATE SET
                    amount=daily_demo_topups.amount+excluded.amount""",(uid,day,amount,now))
                db.execute("UPDATE players SET stars=stars+?,revision=revision+1 WHERE telegram_id=?",(amount,uid))
                return jsonify(stars=p["stars"]+amount,revision=revision+1,**self.topup_status(db,uid,now))


        @app.route("/api/v108/player",methods=["GET","PUT"])
        def demo_player():
            try:
                uid,username=verify(request.headers.get("X-Telegram-Init-Data",""))
            except (ValueError,KeyError,TypeError,OverflowError):
                return jsonify(error="Открой Mini App через Telegram"),401
            if request.method=="PUT":
                if request.headers.get("X-Neon-Storage-Version") != "110":
                    return jsonify(error="Устаревшая версия приложения. Переоткрой Mini App.",code="old_client"),409
                # The app-wide limit is set before reading the body in main.py.
                try:
                    rev,stars,tickets,daily,sub,task,gifts=self.validate(request.get_json(silent=True))
                except ValueError:
                    return jsonify(error="Некорректное демо-состояние"),400
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                self.prepare(db,uid,username)
                if request.method=="PUT":
                    current=db.execute("SELECT revision FROM players WHERE telegram_id=?",(uid,)).fetchone()[0]
                    if current!=rev:
                        return jsonify(error="Версия состояния изменилась",revision=current),409
                    db.execute("""UPDATE players SET stars=?,tickets=?,last_daily=?,
                        subscribed=?,task_claimed=?,revision=revision+1 WHERE telegram_id=?""",
                        (stars,tickets,daily,sub,task,uid))
                    db.execute("DELETE FROM player_gifts WHERE telegram_id=?",(uid,))
                    db.executemany("""INSERT INTO player_gifts
                        (telegram_id,gift_id,catalog_id,image,name,variant,price,position)
                        VALUES(?,?,?,?,?,?,?,?)""",[(uid,*g,i) for i,g in enumerate(gifts)])
                return jsonify(self.read(db,uid))
