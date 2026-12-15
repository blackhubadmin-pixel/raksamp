"""Integration tests with isolated SQLite and a synthetic Telegram signature."""
import json,os,unittest,time,hmac,secrets,urllib.parse
from aiohttp.test_utils import AioHTTPTestCase
os.environ.update(DB_PATH=':memory:',BOT_TOKEN=secrets.token_hex(20),WEBAPP_URL='',ALLOW_GUEST='1')
import main

class TestDemo(AioHTTPTestCase):
    async def get_application(self):
        return main.app

    async def check_frontend_revision(self):
        rev=main.revision
        self.assertEqual(main.launch_url('https://demo.example/?x=1&cm_rev=old#start'),
                         f'https://demo.example/?x=1&cm_rev={rev}#start')
        for path in ('/', '/index.html', '/?cm_rev='+rev):
            response=await self.client.get(path)
            self.assertEqual(response.headers['Cache-Control'],'no-store')
            self.assertEqual(response.headers['X-CaseMint-Revision'],rev)
            html=await response.text()
            for asset in ('app.js','reference.css','motion.js','app.css'):
                versioned=asset+'?v='+rev
                self.assertIn('"'+versioned+'"',html)
                file=await self.client.get('/'+versioned)
                self.assertEqual(await file.read(),(main.root/asset).read_bytes())

    async def test_flow(self):
        await self.check_frontend_revision()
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
            self.assertEqual(len(r['won']),5)
            self.assertTrue(all(s['bag'][i] in c['pool'] for i in r['won']))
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
