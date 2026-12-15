"""Additional independent mobile UI flows."""
import sys,os,subprocess,tempfile,time,urllib.request
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:8420/'
with tempfile.TemporaryDirectory() as d:
 p=subprocess.Popen([sys.executable,'main.py'],env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',HOST='127.0.0.1',PORT='8420',DB_PATH=d+'/db'))
 try:
  for i in range(60):
   try:urllib.request.urlopen(base);break
   except OSError:time.sleep(.1)
  with sync_playwright() as pw:
   b=pw.chromium.launch(executable_path=os.getenv('CHROMIUM','/usr/bin/chromium'),args=['--no-sandbox'])
   t=b.new_page(viewport=dict(width=390,height=844),has_touch=True,is_mobile=True)
   ev=t.evaluate
   errors=[]
   t.on('pageerror',lambda e:errors.append(str(e)))
   t.set_default_timeout(9000)
   t.goto(base)
   t.wait_for_function('!!S')
   def hit(q):
    t.locator(q).first.click()
    t.wait_for_function('!busy')
   def a(k):hit('[data-act="'+k+'"]:visible')
   def shot(k):
    t.wait_for_timeout(450)
    t.screenshot(path='screens/'+k+'.png')
   ev("""window.offsets=[];new MutationObserver(records=>{
     for(const {target:e} of records)if(e.matches('.landed')){
       const box=e.closest('#reels'),a=e.getBoundingClientRect(),r=box.getBoundingClientRect()
       offsets.push(Math.abs(box.matches('.columns')?a.y+a.height/2-r.y-r.height/2:a.x+a.width/2-r.x-r.width/2))
     }
   }).observe(view,{subtree:true,attributes:true,attributeFilter:['class']})""")
   def images(q):
    assert ev("""async q=>{
     const items=all(q+' .photo img')
     for(let j=0;j<items.length;j+=8){
      await Promise.all(items.slice(j,j+8).map(async img=>{
       img.loading='eager'
       try{await img.decode()}catch(err){throw new Error(img.alt+' '+img.src+' '+err)}
      }))
     }
     return items.length>0&&items.every(img=>img.naturalWidth&&img.src.endsWith(G[img.parentNode.dataset.model].picture))
    }""",q),q
   images('.live-empty')
   ev("navigate('catalog')")
   t.check('#pictured')
   assert t.locator('.shelf .tile:visible').count()==ev('G.filter(g=>g.picture).length')
   images('.shelf')
   shot('photos')
   hits=0
   for j in range(42):
    ev("c=C["+str(j)+"];navigate('case')")
    assert ev("""all('#view .grid .tile').every((el,k)=>+el.dataset.index===c.pool[c.pool.length-k-1]&&!!el.querySelector('img')===!!G[el.dataset.index].picture)""")
    if ev("c.pool.some(i=>G[i].picture)"):
     hits+=1
     images('.drifts');images('#view .grid')
   print('Cases with photos',hits,flush=True)
   ev("c=C.find(x=>x.key==='BAD');navigate('case')")
   session=t.context.new_cdp_session(t)
   import base64
   from pathlib import Path
   frames=[]
   def receive(event):
    session.send('Page.screencastFrameAck',{'sessionId':event['sessionId']})
    frames.append((event['metadata']['timestamp'],event['data']))
   if os.getenv('RECORD'):
    session.on("Page.screencastFrame",receive)
    session.send("Page.startScreencast",dict(format='jpeg',quality=89,everyNthFrame=1))
   a('qty:3');shot('before-opening')
   t.click('[data-act=open]');t.wait_for_selector('.track')
   images('#reels');shot('columns')
   t.wait_for_function('!busy')
   images('.prizes')
   shot('three');t.wait_for_timeout(1150)
   a('close')
   for screen in ['profile','inventory','craft','upgrade']:
    ev("navigate('"+screen+"')")
    images('#view')
   hit('.shelf .tile[data-index="190"]')
   a('target:195')
   images('.stage');shot('photo-upgrade')
   t.click('[data-act=play]')
   t.wait_for_selector('.dial.hit',timeout=8000)
   t.screenshot(path='screens/hit.png')
   t.wait_for_function('!busy')
   images('.dial.hit');t.wait_for_timeout(1000)
   a('close')
   ev("c=C.find(x=>x.key==='BLOODY');navigate('case')")
   a('qty:2');t.wait_for_timeout(700);a('instant');shot('two');t.wait_for_timeout(850);a('close')
   if frames:
    session.send("Page.stopScreencast")
    out=Path(os.environ['RECORD']).resolve()
    out.mkdir(exist_ok=True)
    with (out/'frames.txt').open('w') as f:
     for i,(stamp,frame) in enumerate(frames):
      (out/f'{i}.jpg').write_bytes(base64.b64decode(frame))
      dur=frames[i+1][0]-stamp if i+1<len(frames) else 0.6
      print(f"file '{i}.jpg'\nduration {max(.001,dur):.5f}",file=f)
     print(f"file '{i}.jpg'",file=f)
   for n in (1,4,5):
    a('qty:'+str(n));a('instant');a('close')
   print('Offset',ev('[offsets.length,Math.max(...offsets)]'),flush=True)
   assert ev('offsets.length===15&&Math.max(...offsets)<=1')
   a('qty:2');a('instant');hit('.sell-one')
   assert t.locator('.prizes .tile').count()==1
   a('repeat')
   assert t.locator('.prizes .tile').count()==2
   hit('.sell-all')
   t.set_viewport_size(dict(width=1200,height=960))
   ev("navigate('upgrade')")
   hit('.pair .tile[data-index="173"]');a('target:182');t.wait_for_timeout(2100)
   assert ev("document.querySelector('.dial').getBoundingClientRect().bottom<document.querySelector('.upgrade-actions').getBoundingClientRect().top")
   shot('desktop')
   assert ev('document.documentElement.scrollWidth<=innerWidth')
   assert not errors,errors[:3]
   b.close()
 finally:p.terminate();p.wait()
