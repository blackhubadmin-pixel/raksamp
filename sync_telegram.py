"""Public Telegram collectibles via Gift Changes. Local PNG cache, no login."""
import asyncio, json,io,hashlib,sys,os
from pathlib import Path
from urllib.parse import quote
from collections import defaultdict, Counter
import aiohttp
from PIL import Image
from import_images import catalog,norm,web,report
from sync_catalog import write
standard={'Ring':'5170690322832818290','Trophy':'5168043875654172773','Gift':'5170250947678437525','Bouquet':'5170314324215857265'}
cache=Path(os.environ.get('GIFT_CACHE','.gift-cache'))
cache.mkdir(exist_ok=True)
gs=catalog()
by_name=defaultdict(list)
ids=defaultdict(list)
stats=Counter()
async def read(session,url):
    async with session.get(url,timeout=aiohttp.ClientTimeout(total=24)) as r:
        if r.status==429:
            await asyncio.sleep(max(4,int(r.headers.get('Retry-After','10'))))
        r.raise_for_status()
        data=await r.read()
        if len(data)>6_000_000:raise ValueError('oversize')
        return data
async def main():
    async with aiohttp.ClientSession(trust_env=True,connector=aiohttp.TCPConnector(limit=6)) as session:
        async def meta(file,remote):
            p=cache/file
            if not p.exists():
                data=await read(session,'https://cdn.changes.tg/gifts/'+remote+'.json')
                json.loads(data)
                p.write_bytes(data)
            return json.loads(p.read_bytes())
        for doc,x in (await meta('documents.json','documents')).items():
            if x['current']:by_name[norm(x['gift']),norm(x['model'])].append((doc,x))
        for k,name in (await meta('ids.json','id-to-name')).items():ids[norm(name)].append((k,name))
        sem=asyncio.Semaphore(6)
        async def job(g):
            if g['type']!='GIFT' or g.get('picture'):return
            pair=norm(g['collection']),norm(g['model'])
            if not g['collection'] and g['model'] in standard:
                key=standard[g['model']]
                route='original/'+key
                identity={'giftId':key}
            elif g['model']:
                found=by_name[pair]
                if len(found)!=1:return
                doc,x=found[0]
                route='model/'+quote(x['gift'],safe='')+'/'+quote(x['model'],safe='')
                identity={'documentId':doc,'giftId':x['giftId']}
            else:
                found=ids[pair[0]]
                if len(found)!=1:return
                key,name=found[0]
                route='original/'+quote(name,safe='')
                identity={'giftId':key}
            p=cache/(g['id']+'.png')
            async with sem:
                try:
                    if not p.exists():
                        data=await read(session,'https://api.changes.tg/'+route+'.png?size=512')
                        await asyncio.sleep(.2)
                    else:data=p.read_bytes()
                    with Image.open(io.BytesIO(data)) as im:
                        if im.format!='PNG' or not 256<=im.width==im.height<=1024:raise ValueError('size')
                        im.load()
                        if not im.convert('RGBA').getchannel('A').getbbox():raise ValueError('empty')
                    p.write_bytes(data)
                    h=hashlib.sha256(data).hexdigest()+'.png'
                    if any(j.get('picture')==h for j in gs):raise ValueError('duplicate')
                    (web/'media'/h).write_bytes(data)
                    g.update(picture=h,**identity)
                    stats['ok']+=1
                    if stats['ok']%20==0:
                        write(web/'gifts.json',gs)
                        print(dict(stats),flush=True)
                except Exception as e:
                    code=str(getattr(e,'status',type(e).__name__))
                    stats[code]+=1
                    if stats[code]<4:print(g['name'],code,str(e)[:110],flush=True)
        await asyncio.gather(*(job(g) for g in gs))
        write(web/'gifts.json',gs)
        report(gs,json.loads((web/'cases.json').read_text()))
        print(stats)
if __name__=='__main__':asyncio.run(main())
