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
    return {"X-Telegram-Init-Data":urlencode(d)}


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
