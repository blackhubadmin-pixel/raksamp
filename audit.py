"""Generate compact offline reports. No remote fetching or account data."""
import csv,hashlib
from catalog import gifts,cases,web
used=set()
missing=[]
photos=[]
for i,g in enumerate(gifts):
    if g['type']!='GIFT':continue
    where=[c['name'] for c in cases if i in c['pool']]
    row=[g['id'],g['collection'],g['model'] or 'Original',len(where),', '.join(where)]
    if not g.get('picture'):
        missing.append(row)
        continue
    path=web/'media'/g['picture']
    sha=hashlib.sha256(path.read_bytes()).hexdigest()
    assert sha==path.stem and sha not in used
    used.add(sha)
    photos.append(row+[path.name])
for name,rows in [('missing',missing),('included',photos)]:
    with (web.parent/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
        out=csv.writer(f,delimiter=';')
        out.writerow(['ID','Коллекция','Модель','Вхождения','Кейсы']+(['Файл'] if name=='included' else []))
        out.writerows(sorted(rows,key=lambda a:a[1:3]))
print(len(used),'distinct images',len(missing),'missing',sum(r[3] for r in photos),'pictured occurrences',sum(any(gifts[i].get('picture') for i in c['pool']) for c in cases),'cases')
