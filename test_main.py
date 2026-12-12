import hashlib
import hmac
import json
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch
import main


def signed(uid=1):
    d={"auth_date":str(int(time.time())),"user":json.dumps({"id":uid,"first_name":"Demo"})}
    check="\n".join(f"{k}={v}" for k,v in sorted(d.items()))
    key=hmac.new(b"WebAppData",b"test-token",hashlib.sha256).digest()
    d["hash"]=hmac.new(key,check.encode(),hashlib.sha256).hexdigest()
    return {"X-Telegram-Init-Data":urlencode(d),"X-Neon-Storage-Version":"110"}


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.p=patch.multiple(main,DB=str(Path(self.tmp.name)/"test.sqlite3"),TOKEN="test-token")
        self.p.start()
        main.init_db()
        self.c=main.app.test_client()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_auth(self):
        self.assertEqual(self.c.get("/api/state").status_code,401)
        self.assertEqual(self.c.get("/api/state",headers=signed()).json["balance"],50000)

    def test_catalog(self):
        d=self.c.get("/api/catalog").json
        self.assertEqual(len(d["cases"]),22)
        self.assertGreaterEqual(len(d["gifts"]),100)
        self.assertTrue(all(c["preview_slugs"] for c in d["cases"]))

    def test_open_idempotent(self):
        data={"case_id":"case_01","request_id":str(uuid.uuid4())}
        a=self.c.post("/api/open",json=data,headers=signed())
        b=self.c.post("/api/open",json=data,headers=signed())
        self.assertEqual(a.status_code,200)
        self.assertEqual(a.json,b.json)
        self.assertEqual(b.json["state"]["balance"],49601)
        self.assertEqual(b.json["state"]["total"],1)

    def test_separate_users_and_bonus(self):
        for _ in range(2):
            a=self.c.post("/api/bonus",json={},headers=signed(1))
            self.assertEqual(a.json["balance"],60000)
        b=self.c.get("/api/state",headers=signed(2))
        self.assertEqual(b.json["balance"],50000)


    def test_v109_player_registration_and_gifts(self):
        url="/api/v108/player"
        self.assertEqual(self.c.get(url).status_code,401)
        a=self.c.get(url,headers=signed(11))
        self.assertEqual(a.status_code,200)
        self.assertEqual(a.json["telegram_id"],11)
        self.assertIsNone(a.json["username"])
        self.assertEqual(a.json["stars"],0)
        gift={"gift_id":str(uuid.uuid4()),"image":"assets/gifts/a.png","name":"Gift","price":100,"variant":"Black"}
        data={"revision":0,"stars":1234,"tickets":56,"lastDaily":0,"subscribed":True,"taskClaimed1000":True,"inventory":[gift]}
        b=self.c.put(url,json=data,headers=signed(11))
        self.assertEqual(b.status_code,200)
        self.assertEqual(b.json["stars"],1234)
        self.assertEqual(b.json["tickets"],56)
        self.assertEqual(b.json["inventory"][0]["gift_id"],gift["gift_id"])
        self.assertTrue(b.json["inventory"][0]["catalog_id"])
        self.assertEqual(self.c.get(url,headers=signed(12)).json["inventory"],[])
        self.assertEqual(self.c.put(url,json=data,headers=signed(11)).status_code,409)
        self.assertEqual(self.c.get(url,headers=signed(11)).json,b.json)
        data.update(revision=1,inventory=[])
        self.assertEqual(self.c.put(url,json=data,headers=signed(11)).json["inventory"],[])
        self.assertEqual(self.c.get(url,headers=signed(12)).json["stars"],0)

    def test_v109_reject_invalid_snapshot(self):
        url="/api/v108/player"
        self.assertEqual(self.c.put(url,json={},headers=signed(20)).status_code,400)
        data={"revision":0,"stars":-1,"tickets":0,"lastDaily":0,"subscribed":False,"taskClaimed1000":False,"inventory":[]}
        self.assertEqual(self.c.put(url,json=data,headers=signed(20)).status_code,400)
        self.assertEqual(self.c.get(url,headers=signed(20)).json["stars"],0)


    def test_gstars_private_admin_only_and_replay(self):
        from admin_commands import handle_admin_command, ADMIN_ID
        url="/api/v108/player"
        self.c.get(url,headers=signed(55))
        def message(text, sender=ADMIN_ID, chat_type="private", mid=1):
            return {"text":text,"from":{"id":sender},"chat":{"id":sender,"type":chat_type},"message_id":mid}
        for msg in [message("/gstars 55 100",sender=56),message("/gstars 55 100",chat_type="group"),
                    {**message("/gstars 55 100"),"chat":{"id":56,"type":"private"}}]:
            self.assertEqual(handle_admin_command(msg,main.players),(True,None))
        self.assertEqual(handle_admin_command(message("/start"),main.players),(False,None))
        for bad in ["0","-1","2100000001","1.5","1e9"]:
            self.assertIn("Использование",handle_admin_command(message("/gstars 55 "+bad),main.players)[1])
        self.assertIn("не найден",handle_admin_command(message("/gstars 999999 100"),main.players)[1])
        self.assertEqual(self.c.get(url,headers=signed(55)).json["stars"],0)
        a=handle_admin_command(message("/gstars 55 2100000000"),main.players)
        self.assertIn("Начислено",a[1])
        b=handle_admin_command(message("/gstars 55 2100000000"),main.players)
        self.assertIn("Уже начислено",b[1])
        self.assertIn("уже обработана",handle_admin_command(message("/gstars 55 1"),main.players)[1])
        state=self.c.get(url,headers=signed(55)).json
        self.assertEqual(state["stars"],2100000000)
        self.assertEqual(state["revision"],1)
        self.assertEqual(self.c.get(url,headers=signed(56)).json["stars"],0)
        old={"revision":0,"stars":0,"tickets":0,"lastDaily":0,"subscribed":False,"taskClaimed1000":False,"inventory":[]}
        self.assertEqual(self.c.put(url,json=old,headers=signed(55)).status_code,409)
        self.assertEqual(self.c.get(url,headers=signed(55)).json["stars"],2100000000)
        with main.players.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM admin_star_grants").fetchone()[0],1)

    def test_gstars_reject_balance_overflow(self):
        from admin_commands import ADMIN_ID
        main.players.register(55,None)
        with main.players.connect() as db:
            db.execute("UPDATE players SET stars=? WHERE telegram_id=55",(9007199254740991,))
        self.assertEqual(main.players.grant_stars(ADMIN_ID,2,55,1),{"status":"overflow"})


    def test_daily_topup_limit_and_moscow_reset(self):
        from players_db import topup_window
        from datetime import datetime, timezone
        reset = int(datetime(2026,12,11,3,0,tzinfo=timezone.utc).timestamp())
        self.assertEqual(topup_window(reset-1)[1],reset)
        self.assertEqual(topup_window(reset)[1],reset+86400)
        url="/api/v108/topup"
        self.assertEqual(self.c.get(url).status_code,401)
        with patch("players_db.time.time",return_value=reset-1):
            h=signed(81)
            self.assertEqual(self.c.get(url,headers=h).json["remaining"],20000)
            for bad in [0,-1,20001,True,1.5]:
                self.assertEqual(self.c.post(url,json={"amount":bad,"revision":0},headers=h).status_code,400)
            first=self.c.post(url,json={"amount":50,"revision":0},headers=h)
            self.assertEqual(first.status_code,200)
            self.assertEqual(first.json["stars"],50)
            self.assertEqual(first.json["remaining"],19950)
            self.assertEqual(first.json["reset_at"],reset)
            self.assertEqual(self.c.post(url,json={"amount":19951,"revision":1},headers=h).status_code,429)
            second=self.c.post(url,json={"amount":10000,"revision":1},headers=h)
            self.assertEqual(second.status_code,200)
            self.assertEqual(second.json["remaining"],9950)
            self.assertEqual(self.c.post(url,json={"amount":10000,"revision":1},headers=h).status_code,429)
            self.assertEqual(self.c.post(url,json={"amount":1,"revision":1},headers=h).status_code,409)
            final=self.c.post(url,json={"amount":9950,"revision":2},headers=h)
            self.assertEqual(final.status_code,200)
            self.assertEqual(final.json["stars"],20000)
            self.assertEqual(final.json["remaining"],0)
            self.assertFalse(final.json["available"])
            self.assertEqual(self.c.post(url,json={"amount":1,"revision":3},headers=h).status_code,429)
            self.assertEqual(self.c.get(url,headers=signed(82)).json["remaining"],20000)
        with patch("players_db.time.time",return_value=reset):
            h=signed(81)
            self.assertEqual(self.c.get(url,headers=h).json["remaining"],20000)
            next_day=self.c.post(url,json={"amount":20000,"revision":3},headers=h)
            self.assertEqual(next_day.status_code,200)
            self.assertEqual(next_day.json["stars"],40000)
            self.assertEqual(next_day.json["revision"],4)
            self.assertFalse(next_day.json["available"])

    def test_v110_reset_old_gifts_once(self):
        url="/api/v108/player"
        h=signed(93)
        self.c.get(url,headers=h)
        data={"revision":0,"stars":500,"tickets":10,"lastDaily":0,"subscribed":False,"taskClaimed1000":False,
              "inventory":[{"gift_id":str(uuid.uuid4()),"image":"assets/gifts/a.png","name":"Gift","price":100}]}
        self.assertEqual(self.c.put(url,json=data,headers=h).status_code,200)
        with main.players.connect() as db:
            db.execute("DELETE FROM player_migrations WHERE name=?",("reset_pre_v110_gifts",))
        state=self.c.get(url,headers=h).json
        self.assertEqual(state["inventory"],[])
        self.assertEqual(state["stars"],500)
        self.assertEqual(state["tickets"],10)
        self.assertEqual(state["revision"],2)
        stale=dict(h)
        stale.pop("X-Neon-Storage-Version")
        data["revision"]=2
        self.assertEqual(self.c.put(url,json=data,headers=stale).status_code,409)
        self.assertEqual(self.c.put(url,json=data,headers=h).status_code,200)
        self.assertEqual(len(self.c.get(url,headers=h).json["inventory"]),1)

    def test_demo_upgrade_full_default(self):
        from admin_commands import handle_admin_command, ADMIN_ID
        player_url="/api/v108/player"
        chance_url="/api/v108/upgrade-chance"
        uid=94
        h=signed(uid)
        initial=self.c.get(player_url,headers=h).json
        self.assertIsNone(initial["upgradeChanceOverride"])
        def message(text, sender=ADMIN_ID, mid=1, chat_type="private"):
            return {"text":text,"from":{"id":sender},"chat":{"id":sender,"type":chat_type},"message_id":mid}
        self.assertEqual(handle_admin_command(message("/gupgrade full 94",sender=56),main.players),(True,None))
        self.assertEqual(handle_admin_command(message("/gupgrade full 94",chat_type="group"),main.players),(True,None))
        self.assertIn("Использование",handle_admin_command(message("/gupgrade 94 70"),main.players)[1])
        self.assertIn("100%",handle_admin_command(message("/gupgrade full 94"),main.players)[1])
        self.assertEqual(self.c.get(chance_url,headers=h).json["upgradeChanceOverride"],100)
        self.assertEqual(self.c.get(player_url,headers=h).json["upgradeChanceOverride"],100)
        self.assertIsNone(self.c.get(player_url,headers=signed(95)).json["upgradeChanceOverride"])
        self.assertEqual(self.c.get(chance_url).status_code,401)
        self.assertIn("default",handle_admin_command(message("/gupgrade default 94",sender=7645489004),main.players)[1])
        self.assertIsNone(self.c.get(chance_url,headers=h).json["upgradeChanceOverride"])
        self.assertIn("уже обработана",handle_admin_command(message("/gupgrade full 94"),main.players)[1])
        self.assertIsNone(self.c.get(player_url,headers=h).json["upgradeChanceOverride"])
        self.assertEqual(self.c.get(player_url,headers=h).json["revision"],initial["revision"])
