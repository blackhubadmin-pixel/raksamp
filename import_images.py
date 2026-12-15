"""Install model-specific stills from authorized folders, HTTPS manifests or capture ZIPs."""
from import_media import norm,install,LIMIT
from sync_catalog import web,report
from pathlib import Path
from urllib.parse import unquote,urlsplit
from tempfile import TemporaryDirectory
import zipfile,sys,json,re

def catalog():
    return json.loads((web/'gifts.json').read_text())

def capture(path,folder):
    pairs={}
    for g in catalog():
        if g['type']=='GIFT':
            pairs.setdefault((norm(g['collection']),norm(g['model'] or 'Original')),set()).add(g['id'])
    with zipfile.ZipFile(path) as z:
        for index in z.infolist():
            if not index.filename.endswith('.json') or index.file_size>32*1024*1024:continue
            data=json.loads(z.read(index))
            if not isinstance(data,dict):continue
            for src,file in data.get('asset_map',{}).items():
                if not src.startswith('https://'):continue
                url=urlsplit(src)
                if url.hostname not in ('storage.portal-market.com','portal-market.com','cdn.changes.tg'):continue
                m=re.search(r'/gifts/(?:models/)?([^/]+)/(?:models/)?png/([^/]+)\.png$',unquote(url.path))
                base=re.fullmatch(r'/default_collections/([^/]+)/image.webp',unquote(url.path)) if url.hostname=='portal-market.com' else None
                if not (base or m):continue
                pair=(base[1],'Original') if base else m.groups()
                ids=pairs.get(tuple(map(norm,pair)),set())
                if len(ids)!=1 or z.getinfo(file).file_size>LIMIT:continue
                out=folder/(next(iter(ids))+('.webp' if base else '.png'))
                blob=z.read(file)
                if out.exists() and out.read_bytes()!=blob:raise ValueError('Conflicting files for '+out.stem)
                out.write_bytes(blob)

if __name__=='__main__':
    source=Path(sys.argv[1]).resolve(strict=True)
    with TemporaryDirectory() as tmp:
        if source.is_file():
            capture(source,Path(tmp))
            source=Path(tmp)
        failures=install(source,images=True)
    gs=catalog()
    cases=json.loads((web/'cases.json').read_text())
    report(gs,cases)
    print(sum(bool(gs[i].get('picture')) for c in cases for i in c['pool']),'illustrated positions')
    sys.exit(bool(failures))
