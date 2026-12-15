"""Resumable import of your own local media or an HTTPS manifest you control."""
from pathlib import Path
import unicodedata,gzip,hashlib,json,re,sys,urllib.request,urllib.parse,shutil
from sync_catalog import web,write
LIMIT=12*1024*1024
def validate(b,ext):
    if len(b)>LIMIT:raise ValueError('File too large')
    if ext=='webm':
        if not b.startswith(bytes.fromhex('1a45dfa3')):raise ValueError('WebM header')
        return
    if ext=='tgs':
        import io
        with gzip.GzipFile(fileobj=io.BytesIO(b)) as f:b=f.read(LIMIT+1)
    if len(b)>LIMIT:raise ValueError('Too large after decompression')
    a=json.loads(b)
    if not a.get('layers') or not (0<a['fr']<=120 and 0<a['op']-a.get('ip',0)<=3600):raise ValueError('Invalid Lottie')
    if a.get('fonts') or any(x.get('u') or x.get('p') for x in a.get('assets',[])):raise ValueError('Use self-contained vector data')
def norm(name):
    return ''.join(ch for ch in unicodedata.normalize("NFKC",name).casefold() if ch.isalnum())
def match(folder,gifts,formats=('webm','json','tgs')):
    aliases={}
    def register(key,uid):
        if key:aliases.setdefault(norm(key),set()).add(uid)
    for g in gifts:
        uid=g['id']
        register(uid,uid)
        register(g.get('name'),uid)
        if g.get('collection'):
            register(g['collection']+' '+(g.get('model') or 'Original'),uid)
    if (web/'cases.json').exists():
        for c in json.loads((web/'cases.json').read_text()):
            for i,k in zip(c['pool'],c['itemIds']):register(k,gifts[i]['id'])
    files={}
    for path in folder.rglob('*'):
        if not path.is_file() or path.suffix[1:].lower() not in formats or path.name=='manifest.json':continue
        uidset=aliases.get(norm(path.stem),set())
        if path.parent!=folder:
            label=path.parent.parent.name if path.parent.name.lower() in ('tgs','json','webm') and path.parent.parent!=folder else path.parent.name
            uidset=aliases.get(norm(label+' '+path.stem),uidset if path.stem in {x['id'] for x in gifts} else set())
        if len(uidset)!=1:
            print('Unknown or ambiguous',path.name)
            continue
        uid=next(iter(uidset))
        if uid in files and files[uid].read_bytes()!=path.read_bytes():raise ValueError('Two different files for '+uid)
        files[uid]=path
    return files

def install(folder,images=False):
    key='picture' if images else 'media'
    formats=('png','webp','jpg','jpeg') if images else ('webm','json','tgs')
    folder=Path(folder)
    dest=web/'media'
    dest.mkdir(exist_ok=True)
    gifts=json.loads((web/'gifts.json').read_text())
    known={g['id']:g for g in gifts}
    files=match(folder,gifts,formats)
    manifest=folder/'manifest.json'
    remote=json.loads(manifest.read_text()) if manifest.exists() else {}
    if set(remote)-known.keys():raise ValueError('Unknown gift id')
    cache=folder/'.parts'
    failed=0
    for uid,g in known.items():
        try:
            if uid in files:
                p=files[uid]
                ext=p.suffix[1:].lower()
            elif uid in remote:
                row=remote[uid]
                url=row['url']
                u=urllib.parse.urlsplit(url)
                ext=row['format']
                digest=row['sha256']
                if u.scheme!='https' or u.username or u.password or ext not in formats or not re.fullmatch('[a-f0-9]{64}',digest):raise ValueError('Bad manifest')
                if g.get(key)==digest+'.'+ext and (dest/g[key]).exists():continue
                cache.mkdir(exist_ok=True)
                p=cache/digest
                if not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest()!=digest:
                    offset=p.stat().st_size if p.exists() else 0
                    req=urllib.request.Request(url,headers={'Range':f'bytes={offset}-'} if offset else {})
                    with urllib.request.urlopen(req,timeout=25) as f:
                        if not f.url.startswith('https://'):raise ValueError('HTTPS only')
                        with p.open('ab' if f.status==206 else 'wb') as out:
                            while chunk:=f.read(65536):
                                if out.tell()+len(chunk)>LIMIT:raise ValueError('Too large')
                                out.write(chunk)
            else:continue
            if p.stat().st_size>LIMIT:raise ValueError('Too large')
            b=p.read_bytes()
            h=hashlib.sha256(b).hexdigest()
            if uid not in files and h!=digest:
                p.unlink()
                raise ValueError('Checksum mismatch')
            if images:
                from PIL import Image
                from io import BytesIO
                with Image.open(BytesIO(b)) as im:
                    if im.format.lower()!=('jpeg' if ext=='jpg' else ext) or not 64<=min(im.size)<=max(im.size)<=4096:
                        raise ValueError('Image format or dimensions')
                    im.load()
                if any(x!=g and (x.get(key) or '').startswith(h+'.') for x in gifts):
                    raise ValueError('Duplicate picture')
            else:validate(b,ext)
            name=h+'.'+ext
            if not (dest/name).exists():
                temp=dest/(h+'.part')
                temp.write_bytes(b)
                temp.replace(dest/name)
            if g.get(key)!=name:
                g[key]=name
                write(web/'gifts.json',gifts)
        except Exception as e:
            failed+=1
            print(uid,type(e).__name__)
    print(sum(bool(g.get(key)) for g in gifts),'mapped;',failed,'failed')
    return failed
if __name__=='__main__':sys.exit(bool(install(sys.argv[1])))
