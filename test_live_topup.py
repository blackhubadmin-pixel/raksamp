"""Run alone: python test_live_topup.py (isolated SQLite; no Telegram API)."""
import os, secrets, unittest
from unittest.mock import patch
from aiohttp.test_utils import AioHTTPTestCase
os.environ.update(DB_PATH=':memory:', BOT_TOKEN='', WEBAPP_URL='', ALLOW_GUEST='1')
import main

class LiveTopupTest(AioHTTPTestCase):
    async def get_application(self):
        return main.app

    async def test_shared_results_and_cooldown(self):
        a,b=secrets.token_hex(24),secrets.token_hex(24)
        async def post(user,op,status=200,**data):
            r=await self.client.post('/api',json=dict(guest=user,op=op,**data))
            body=await r.json()
            self.assertEqual(r.status,status,body)
            return body

        first=await post(a,'state')
        second=await post(b,'state')
        self.assertEqual(first['live'],second['live'])
        self.assertEqual(first['live']['recent'],[])
        self.assertEqual(first['topupCooldown'],10800)
        rev=first['state']['rev']
        await post(a,'credit',400,rev=rev,amount=50001)
        funded=await post(a,'credit',rev=rev,amount=50000)
        self.assertEqual(funded['state']['balance'],first['state']['balance']+50000)
        self.assertEqual(funded['live']['recent'],[])
        await post(a,'credit',400,rev=funded['state']['rev'],amount=1)

        sample=main.fresh()
        main.topup(sample,100,now=20000)
        with self.assertRaises(ValueError):
            main.topup(sample,100,now=30799)
        main.topup(sample,50000,now=30800)
        self.assertEqual(sample['lastTopupAt'],30800)

        daily=next(c for c in main.cases if c['key']=='DAILY')
        models=daily['pool'][:2]
        payload=dict(key='DAILY',n=2,rev=funded['state']['rev'],operationId=secrets.token_hex(16))
        with patch.object(main,'draw',side_effect=models):
            opened=await post(a,'open',**payload)
            replay=await post(a,'open',**payload)
        observer=await post(b,'sync')
        self.assertEqual(opened['live'],replay['live'])
        self.assertEqual(opened['live'],observer['live'])
        self.assertEqual(len(observer['live']['recent']),2)
        self.assertEqual([x['model'] for x in observer['live']['recent']],models[::-1])
        self.assertEqual(observer['live']['top']['value'],max(main.gifts[i]['value'] for i in models))
        self.assertEqual(observer['state']['balance'],second['state']['balance'])
        self.assertEqual(observer['state']['bag'],{})
        for event in observer['live']['recent']:
            self.assertEqual(set(event),{'id','at','model','value','kind'})
        self.assertEqual(main.live_snapshot(now=observer['live']['recent'][0]['at']+86400)['top'],None)

if __name__=='__main__':
    unittest.main()
