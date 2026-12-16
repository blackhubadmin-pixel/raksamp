"""Integration tests with isolated SQLite and a synthetic Telegram signature."""
import json,os,unittest,time,hmac,secrets,urllib.parse
from aiohttp.test_utils import AioHTTPTestCase
os.environ.update(DB_PATH=':memory:',BOT_TOKEN=secrets.token_hex(20),WEBAPP_URL='',ALLOW_GUEST='1')
import main

class TestOnline(unittest.TestCase):
    def test_unique_active_users_and_expiry(self):
        from unittest.mock import patch
        with patch.object(main,'active_users',{}):
            self.assertEqual(main.online_count('t1',0),1)
            self.assertEqual(main.online_count('t1',2),1)
            self.assertEqual(main.online_count('t2',3),2)
            self.assertEqual(main.online_count('gtest',4),2)
            self.assertEqual(main.online_count('gtest',17),1)
            self.assertEqual(main.online_count('gtest',18),0)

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
            self.assertEqual(response.headers['X-IlonMint-Revision'],rev)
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
        from unittest.mock import patch
        self.assertEqual(main.TOPUP_COOLDOWN,10800)
        self.assertEqual((await post(dict(guest=g,op='sync')))['live']['recent'],[])
        await post(dict(guest=g,op='credit',amount=50001,rev=s['rev']),400)
        now=int(time.time())
        with patch.object(main.time,'time',return_value=now):
            s=(await post(dict(guest=g,op='credit',amount=50000,rev=s['rev'])))['state']
            self.assertEqual(s['balance'],100000)
            await post(dict(guest=g,op='credit',amount=1,rev=s['rev']),400)
        with patch.object(main.time,'time',return_value=now+10799):
            await post(dict(guest=g,op='credit',amount=1,rev=s['rev']),400)
        with patch.object(main.time,'time',return_value=now+10800):
            s=(await post(dict(guest=g,op='credit',amount=50000,rev=s['rev'])))['state']
        # Fund the isolated fixture so every case can be exercised independently of random payouts.
        s['balance']=sum(c['cost']*5 for c in main.cases)+150000
        uid='g'+__import__('hashlib').sha256(g.encode()).hexdigest()
        with main.db:
            main.db.execute('UPDATE players SET data=? WHERE uid=?',(json.dumps(s),uid))
        for c in main.cases:
            if main.free_case(c):
                for mode in main.RTP_MODES:
                    weights=main.CASE_ODDS[mode][c['key']]
                    self.assertGreater(sum(weights),0)
                    self.assertTrue(all(w==0 for i,w in zip(c['pool'],weights) if main.gifts[i]['type']!='TON'))
            n=1 if c['category']=='deposit' else 5
            d=dict(guest=g,op='open',key=c['key'],n=n,rev=s['rev'])
            before=s['balance']
            r=await post(d)
            s=r['state']
            self.assertEqual(len(r['won']),n)
            if c['category']=='deposit': await post(dict(d,rev=s['rev']),400)
            drops=s['lastOpen']['drops']
            if main.free_case(c):
                self.assertTrue(all(main.gifts[i]['type']=='TON' for i in drops.values()))
            self.assertEqual(list(drops),r['won'])
            self.assertTrue(all(i in c['pool'] for i in drops.values()))
            credited=0
            for key,idx in drops.items():
                if main.gifts[idx]['type']=='TON':
                    credited+=main.gifts[idx]['value']
                    self.assertNotIn(key,s['bag'])
                else:self.assertEqual(s['bag'][key],idx)
            self.assertEqual(s['balance'],before+credited-(0 if main.free_case(c) else n*c['cost']))
        await post(d,400)
        from unittest.mock import patch
        op=dict(guest=g,op='open',key='TRASH',n=3,rev=s['rev'],operationId=secrets.token_hex(16))
        with patch.object(main,'draw',side_effect=[0,6,0]):
            one=await post(op)
            retry=await post(op)
            self.assertEqual(retry['won'],one['won'])
            self.assertEqual(retry['state'],one['state'])
            self.assertEqual(retry['live'],one['live'])
        shared=(await post(dict(op='sync',auth=auth)))['live']
        self.assertEqual(shared,one['live'])
        self.assertEqual([e['model'] for e in shared['recent'][:3]],[0,6,0])
        self.assertNotIn('uid',shared['recent'][0])
        self.assertNotIn('name',shared['recent'][0])
        self.assertEqual(one['state']['balance'],s['balance']-3*next(c['cost'] for c in main.cases if c['key']=='TRASH')+2*main.gifts[0]['value'])
        self.assertEqual(len(one['state']['bag']),len(s['bag'])+1)
        s=one['state']
        await post(dict(guest=g,op='sell',ids=one['won'][:1],rev=s['rev']),400)
        sale=dict(guest=g,op='sell',ids=one['won'][1:2],rev=s['rev'],operationId=secrets.token_hex(16))
        sold=await post(sale)
        sale_retry=await post(sale)
        self.assertEqual(sale_retry['state'],sold['state'])
        self.assertEqual(sale_retry['live'],sold['live'])
        self.assertEqual(sold['state']['balance'],s['balance']+main.gifts[6]['value'])
        s=sold['state']
        await post(op,400)
        k=next(iter(s['bag']))
        await post(dict(guest=g,op='sell',ids=[k,k],rev=s['rev']),400)
        self.assertEqual((await post(dict(guest=g,op='state')))['state'],s)
        self.assertFalse((await post(dict(op='state',auth=auth)))['state']['bag'])
        for op in ('daily','promo','opens'):
            d=dict(guest=g,op=op,code='DEMO',rev=s['rev'])
            s=(await post(d))['state']
            await post(dict(d,rev=s['rev']),400)
        async def admin(d,status=200):
            r=await self.client.post('/api/admin',json=dict(d,auth=auth))
            body=await r.json()
            self.assertEqual(r.status,status,body)
            return body
        await admin(dict(op='promo_list'),403)
        with patch.object(main,'owners',{'3'}):
            created=await admin(dict(op='promo_create',code='TESTBONUS',amount=250,model=6,quantity=2,maxUses=1))
            self.assertTrue(any(p['code']=='TESTBONUS' for p in created['promos']))
            await admin(dict(op='promo_create',code='TESTBONUS',amount=250,model=None,quantity=0,maxUses=0),400)
            before=s
            s=(await post(dict(guest=g,op='promo',code='testbonus',rev=s['rev'])))['state']
            self.assertEqual(s['balance'],before['balance']+250)
            self.assertEqual(len(s['bag']),len(before['bag'])+2)
            await post(dict(guest=g,op='promo',code='TESTBONUS',rev=s['rev']),400)
            await post(dict(auth=auth,op='promo',code='TESTBONUS',rev=0),400)
            await admin(dict(op='promo_toggle',code='TESTBONUS',active=False))
            self.assertFalse(next(p for p in (await admin(dict(op='promo_list')))['promos'] if p['code']=='TESTBONUS')['active'])
if __name__=='__main__':unittest.main()
