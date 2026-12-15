"""Simulate Telegram long polling without network calls."""
import os,asyncio,secrets
from unittest.mock import patch
os.environ.update(DB_PATH=':memory:',BOT_TOKEN=secrets.token_hex(16),WEBAPP_URL='https://demo.example/')
import main

calls=[]
class Fake:
    def __init__(self,**kwargs):pass
    async def __aenter__(self):return self
    async def __aexit__(self,*args):pass
    def post(self,url,json):
        self.method=url.split('/')[-1]
        calls.append((self.method,json))
        return self
    async def json(self):
        if self.method=='getUpdates':
            if calls[-1][1]['offset']:
                raise asyncio.CancelledError
            return dict(ok=True,result=[dict(update_id=k,message=dict(chat=dict(id=1,type='private'),text=cmd)) for k,cmd in enumerate(['/start','/help','/play','hello'])])
        return dict(ok=True,result=True)
with patch.object(main,'ClientSession',Fake):
    try:asyncio.run(main.bot())
    except asyncio.CancelledError:pass
assert [m for m,d in calls]==['setChatMenuButton','getUpdates']+['sendMessage']*3+['getUpdates']
assert calls[-1][1]['offset']==4
assert all(d['reply_markup']['inline_keyboard'][0][0]['web_app']['url']==main.url for m,d in calls if m=='sendMessage')
print('Bot mock OK')
