"""Integration with isolated local test media. Requires ffmpeg and Playwright."""
import os,tempfile,subprocess,sys,shutil,json,time,gzip,urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:8413/'
def prepare(root):
    for name in ['demo_sequences.json','main.py','catalog.py','import_media.py','sync_catalog.py']:
        shutil.copy(name,root)
    shutil.copytree('web',root/'web')
    gifts=json.loads((root/'web/gifts.json').read_text())
    own=root/'own'
    own.mkdir()
    def val(k):return dict(a=0,k=k)
    movement=dict(a=1,k=[dict(t=0,s=[10,40,0],e=[78,40,0],i=dict(x=.6,y=1),o=dict(x=.4,y=0)),dict(t=48,s=[78,40,0])])
    layer=dict(ty=1,ind=1,ip=0,op=48,st=0,sr=1,sw=20,sh=20,sc='#45c4ee',ks=dict(o=val(100),r=val(0),p=movement,a=val([0,0,0]),s=val([100,100,100])))
    raw=json.dumps(dict(v='5.9.0',fr=24,ip=0,op=48,w=100,h=100,assets=[],layers=[layer])).encode()
    (own/(gifts[0]['name']+'.json')).write_bytes(raw)
    (own/(next(k for c in json.loads((root/'web/cases.json').read_text()) for k,i in zip(c['itemIds'],c['pool']) if i==1)+'.tgs')).write_bytes(gzip.compress(raw))
    subprocess.run(['ffmpeg','-loglevel','error','-f','lavfi','-i','testsrc2=size=128x128:rate=15','-t','2','-c:v','libvpx',str(own/(gifts[2]['id']+'.webm'))],check=True)
    subprocess.run([sys.executable,'import_media.py','own'],cwd=root,check=True)
def test(t):
    t.set_default_timeout(6000)
    ev=t.evaluate
    errors=[]
    t.on('pageerror',lambda e: errors.append(str(e)))
    t.goto(base)
    t.wait_for_function('!!S')
    def motion(sel):
        q=sel+' .motion[data-playing=demo] canvas'
        t.wait_for_selector(q)
        script="""async q=>{const es=[...document.querySelectorAll(q)];let start=es.map(e=>e.toDataURL());await new Promise(r=>setTimeout(r,115));return es.some((el,i)=>el.isConnected&&start[i]!==el.toDataURL())}"""
        assert any(ev(script,q) for _ in range(5)),sel
        print(sel,'frames change',flush=True)
    t.wait_for_function("document.querySelector('.live-empty img')?.naturalWidth>0")
    ev("feed(G.findIndex(g=>!g.picture&&!g.media))")
    motion('.live-empty')
    ev("c=C[0];navigate('case')")
    t.wait_for_function("all('#view .grid .photo img').some(img=>img.naturalWidth>0)")
    ev("""window.landing=[];new MutationObserver(()=>{for(let node of document.querySelectorAll('.landed')){let a=node.getBoundingClientRect(),b=document.querySelector('#reels').getBoundingClientRect();landing.push([Math.abs(a.x+a.width/2-b.x-b.width/2),node.dataset.seed])}}).observe(view,{subtree:true,attributes:true,attributeFilter:['class']})""")
    ev("document.querySelector('[data-act=open]').click()")
    motion('.track')
    motion('dialog')
    print('landing',ev('landing[0]'),flush=True)
    assert ev('landing[0][0]<1 && landing[0][1]===G[S.bag[keys()[0]]].id.slice(0,8)')
    ev("dialog.close();navigate('profile')")
    motion('#view')
    ev("navigate('inventory')")
    motion('#view')
    ev("navigate('upgrade');selected=[keys()[0]];render()")
    motion('.stage')
    ev("navigate('craft');selected=[keys()[0]];render()")
    motion('.stage')
    ev("navigate('catalog')")
    for mode in ('json','tgs'):
        q='[data-playing='+mode+'] svg g[transform]'
        t.wait_for_selector(q)
        assert ev("""async q=>{let x=document.querySelector(q).closest('svg');let a=x.innerHTML;await new Promise(r=>setTimeout(r,250));return a!==x.innerHTML}""",q),mode
    t.wait_for_function('document.querySelector("video")?.currentTime>0.1')
    print('JSON, TGS, WebM OK',flush=True)
    ev('scrollTo(0,2600)')
    t.wait_for_timeout(500)
    t.wait_for_function("all('.shelf img').some(img=>img.naturalWidth&&img.getBoundingClientRect().top>0&&img.getBoundingClientRect().bottom<innerHeight)")
    assert ev('!document.querySelector("video") && document.querySelectorAll("[data-playing]").length<=9')
    ev("document.querySelector('#open-menu').click()")
    t.wait_for_function('!document.querySelector("[data-playing]")')
    assert not errors,errors[:5]
    print('offscreen and drawer OK')
with tempfile.TemporaryDirectory() as d:
    root=Path(d)
    prepare(root)
    p=subprocess.Popen([sys.executable,'main.py'],cwd=root,env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',HOST='127.0.0.1',PORT='8413',DB_PATH=str(root/'test.db')))
    try:
        for i in range(60):
            try:urllib.request.urlopen(base);break
            except OSError:time.sleep(.1)
        with sync_playwright() as pw:
            b=pw.chromium.launch(executable_path=os.getenv('CHROMIUM','/usr/bin/chromium'),args=['--no-sandbox'])
            test(b.new_page(viewport=dict(width=390,height=844),is_mobile=True,has_touch=True))
            b.close()
    finally:p.terminate();p.wait()
