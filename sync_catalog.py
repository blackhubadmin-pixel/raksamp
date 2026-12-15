"""Public metadata only. Preserve integer inventory keys across refreshes."""
from pathlib import Path
import json,sys,hashlib,urllib.request,decimal
from collections import Counter

root=Path(__file__).parent
web=root/'web'
def write(path,obj):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=1),encoding='utf-8')
    tmp.replace(path)

def cents(price):
    return int(decimal.Decimal(str(price)).quantize(decimal.Decimal('.01'),rounding=decimal.ROUND_HALF_UP)*100)

def sync(input_path=None):
    if input_path:
        src=json.loads(Path(input_path).read_text())
    else:
        with urllib.request.urlopen('https://casemint.tech/api/v1/case',timeout=30) as f:
            src=json.load(f)
    cases=json.loads((web/'cases.json').read_text())
    gifts=json.loads((web/'gifts.json').read_text())
    lookup={(g['collection'],g['model']):i for i,g in enumerate(gifts)}
    by_name={c['name'].replace(' ','').upper():c for c in cases}
    seen=set()
    counts=Counter()
    for group in src:
        for case in group['cases']:
            c=by_name[case['name'].replace(' ','').upper()]
            if cents(case['price'])!=c['cost']:raise ValueError('Цена кейса изменилась, проверьте V4')
            c['caseId']=case['id']
            rows=[]
            for row in case['items']:
                v=row['item']
                key=(v['collection'],v['model'] or '')
                if key not in lookup:
                    if any(ch in ''.join(key) for ch in '<>&"'):raise ValueError('Unexpected label')
                    lookup[key]=len(gifts)
                    gifts.append(dict(collection=key[0],model=key[1],name=' '.join(key).strip(),media=None))
                i=lookup[key]
                price=v['price']
                g=gifts[i]
                if i in seen and g['price']!=price:raise ValueError('Conflicting prices')
                stable=hashlib.sha256(json.dumps(key,ensure_ascii=False).encode()).hexdigest()[:16]
                tier=sum(price>=bound for bound in (5,25,100,500))
                g.update(id=stable,animated=bool(v.get('tgs')),type=v['type'],price=price,value=cents(price),rarity=tier)
                g.pop('key',None)
                link=v.get('tgs') or ''
                g['sourceStatus']='unlisted' if not link else 'listed' if link.startswith('https://h6mmqmecwb.cdn.twcstorage.ru/') else 'malformed'
                seen.add(i)
                counts['linked' if g['animated'] else 'unlinked']+=1
                rows.append((i,row['id']))
            rows.sort(key=lambda x:gifts[x[0]]['value'])
            c.update(pool=[x[0] for x in rows],itemIds=[x[1] for x in rows],count=len(rows))
    if len(cases)!=sum(len(g['cases']) for g in src):raise ValueError('Catalog changed')
    write(web/'gifts.json',gifts)
    write(web/'cases.json',cases)
    report(gifts,cases)
    print(len(seen),"distinct entries")

def report(gifts,cases):
    import csv
    with (root/'coverage.csv').open('w',encoding='utf-8-sig',newline='') as fp:
        out=csv.writer(fp,delimiter=';')
        out.writerow(['id','name','price','rarity','case_entries','tgs_metadata','source_status','media_local','collection','model','type','static_local','filename'])
        occurrences=Counter(i for c in cases for i in c['pool'])
        for i,g in enumerate(gifts):
            out.writerow([g['id'],g['name'],g['price'],g['rarity'],occurrences[i],int(g['animated']),g['sourceStatus'],int(bool(g.get('media'))),g['collection'],g['model'],g['type'],int(bool(g.get('picture'))),g.get('picture','')])
if __name__=='__main__':sync(*sys.argv[1:])
