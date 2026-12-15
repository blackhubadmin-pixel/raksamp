"""Integration tests with isolated SQLite and a synthetic Telegram signature."""
import json,os,unittest,time,hmac,secrets,urllib.parse
from aiohttp.test_utils import AioHTTPTestCase
os.environ.update(DB_PATH=':memory:',BOT_TOKEN=secrets.token_hex(20),WEBAPP_URL='',ALLOW_GUEST='1')
import main

class TestDemo(AioHTTPTestCase):
    async def get_application(self):
        return main.app

    async def test_flow(self):
        async def post(d,status=200):
            r=await self.client.post('/api',json=d)
            body=await r.json()
            self.assertEqual(r.status,status,body)
            return body
        def sign(ts):
            d=dict(auth_date=str(ts),user=json.dumps(dict(id=3,first_name='Test')))
            k=hmac.digest(b'WebAppData',main.token.encode(),'sha256')
            d['hash']=hmac.digest(k,('\n'.join(k+'='+v for k,v in sorted(d.items()))).encode(),'sha256').hex()
            return urllib.parse.urlencode(d)
        auth=sign(int(time.time()))
        self.assertEqual((await post(dict(op='state',auth=auth)))['name'],'Test')
        await post(dict(op='state',auth=auth+'f'),400)
        await post(dict(op='state',auth=sign(100)),400)
        g=secrets.token_hex(24)
        s=(await post(dict(guest=g,op='state')))['state']
        await post(dict(guest=g,op='open',key='PRINCE',n=5,rev=s['rev']),400)
        for _ in range(7):
            s=(await post(dict(guest=g,op='credit',rev=s['rev'])))['state']
        for c in main.cases:
            d=dict(guest=g,op='open',key=c['key'],n=5,rev=s['rev'])
            r=await post(d)
            s=r['state']
            self.assertEqual([s['bag'][i] for i in r['won']],c['sequence'])
            self.assertEqual(s['balance'],120000)
        await post(d,400)
        k=next(iter(s['bag']))
        await post(dict(guest=g,op='sell',ids=[k,k],rev=s['rev']),400)
        self.assertEqual((await post(dict(guest=g,op='state')))['state'],s)
        self.assertFalse((await post(dict(op='state',auth=auth)))['state']['bag'])
        for op in ('daily','promo','opens'):
            d=dict(guest=g,op=op,code='DEMO',rev=s['rev'])
            s=(await post(d))['state']
            await post(dict(d,rev=s['rev']),400)
if __name__=='__main__':unittest.main()
