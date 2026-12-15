"""Additional independent mobile UI flows."""
import sys,os,subprocess,tempfile,time,urllib.request
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:8420/'
with tempfile.TemporaryDirectory() as d:
 # Isolated fixtures for both sides of the threshold. No fixture mode in the app.
 script="""import main
from unittest.mock import patch
rolls=iter([3777,8644])
# Choose the same two illustrated models as the uploaded mobile clip for screenshots.
sample=iter([269,9,18,269,9])
draw=main.draw
def fixture_draw(c):
    if c['key']=='RABOTYAGIN':
        return next(sample)
    return draw(c)
main.draw=fixture_draw
original=main.secrets.randbelow
def test_roll(n):
    return next(rolls) if n==10000 else original(n)
with patch.object(main.secrets,'randbelow',test_roll):
    main.web.run_app(main.app,host='127.0.0.1',port=8420,access_log=None)
"""
 p=subprocess.Popen([sys.executable,'-c',script],env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',HOST='127.0.0.1',PORT='8420',DB_PATH=d+'/db'))
 try:
  for i in range(60):
   try:urllib.request.urlopen(base);break
   except OSError:time.sleep(.1)
  with sync_playwright() as pw:
   b=pw.chromium.launch(executable_path=os.getenv('CHROMIUM','/usr/bin/chromium'),args=['--no-sandbox'])
   t=b.new_page(viewport=dict(width=360,height=720),has_touch=True,is_mobile=True)
   ev=t.evaluate
   errors=[]
   t.on('console',lambda msg:errors.append(msg.text) if msg.type=='error' else None)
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
   ev("""window.stops=[];new MutationObserver(rs=>{
     for(const {target:e} of rs)if(e.matches('.rstop')){
       const box=e.closest('.rlane'),a=e.getBoundingClientRect(),r=box.getBoundingClientRect()
       stops.push([performance.now(),Math.abs(a.y+a.height/2-r.y-r.height/2),+e.firstChild.dataset.model])
     }
   }).observe(view,{subtree:true,attributes:true,attributeFilter:['class']})""")
   ev("c=C.find(x=>x.key==='RABOTYAGIN');navigate('case')")
   a('qty:2')
   ev("window.scrollTo({top:0,behavior:'instant'})")
   t.wait_for_timeout(300)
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
   shot('case')
   a('qty:3')
   t.wait_for_timeout(500)
   t.click('[data-act=open]')
   t.wait_for_selector('.rspin')
   t.wait_for_function("$('.rbelt')?.getAnimations()[0]?.startTime!=null")
   ev("window.rollStart=$('.rbelt').getAnimations()[0].startTime")
   t.wait_for_timeout(2200)
   t.screenshot(path='screens/spin.png')
   t.wait_for_function('!busy')
   shot('triple')
   assert ev("all('.rsell .coin').length===3")
   assert ev("""$(".sellGroup .rcash").textContent===fmt(sumOf(prizes))""")
   print('stops',ev('stops.map(([t,d,i])=>[t-rollStart,d,i])'),flush=True)
   assert ev("stops.length===3&&stops.every(([t,d,i],j)=>d<1&&i===S.bag[prizes[j]])")
   t.wait_for_timeout(400)
   a('qty:2')
   a('instant')
   shot('result')
   t.wait_for_timeout(400)
   hit('.rsell')
   assert ev('prizes.length===1')
   ev("$('#msg').hidden=true")
   shot('single')
   hit('.rctrl .ry')
   assert ev('prizes.length===0&&keys().length===3')
   ev("navigate('inventory')")
   shot('inventory')
   t.wait_for_timeout(650)
   hit('.rinv .rmain')
   hit('dialog [data-act^="use:"]')
   shot('choice')
   a('shelf:target')
   ev("$('.rtabs').scrollIntoView({block:'center',behavior:'instant'})")
   shot('targets')
   hit('.rstock [data-index="354"] .rmain')
   ev("window.scrollTo({top:0,behavior:'instant'})")
   shot('upgrade')
   t.click('[data-act=play]')
   t.wait_for_selector('.rok')
   shot('success')
   t.wait_for_function('!busy')
   hit('.rstock .rmain')
   a('shelf:target')
   a('factor:2')
   t.wait_for_timeout(600)
   a('fast')
   t.click('[data-act=play]')
   t.wait_for_selector('.rfail')
   shot('failure')
   t.wait_for_function('!busy')
   a('fast')
   assert ev('keys().length===2&&S.upgrades===2')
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
   t.reload()
   t.wait_for_function('!!S')
   ev("""window.stops=[];new MutationObserver(rs=>{
     for(const {target:e} of rs)if(e.matches('.rstop')){
       const box=e.closest('.rlane'),a=e.getBoundingClientRect(),r=box.getBoundingClientRect()
       stops.push([performance.now(),Math.abs(a.y+a.height/2-r.y-r.height/2),+e.firstChild.dataset.model])
     }
   }).observe(view,{subtree:true,attributes:true,attributeFilter:['class']})""")
   assert ev('keys().length===2&&S.upgrades===2')
   ev("navigate('profile')")
   hit('.rinv details summary')
   t.fill('#search','no_such_model')
   assert t.locator('.rinv .ritem:visible').count()==0
   ev("navigate('inventory')")
   a('sellall');a('allconfirmed')
   assert ev('!keys().length')
   for w in [360,375,390,393,414,430]:
    t.set_viewport_size(dict(width=w,height=720))
    print(w,ev("""async()=>{let models=new Set()
     for(const x of C){
       c=x;n=1;prizes=[];page='case';render()
       const items=all('.ritem')
       if(items.length!==c.count||document.documentElement.scrollWidth>innerWidth)throw Error(c.key)
       await $('.cover').decode()
       for(const el of items){
        const i=+el.dataset.index
        if(!c.pool.includes(i))throw Error('pool')
        if(G[i].picture){
         const img=el.querySelector('img')
         if(!img.src.endsWith(G[i].picture))throw Error('model')
         models.add(i)
        }
       }
     }
     return [C.length,models.size]
    }"""),flush=True)
    ev("c=C.find(x=>x.key==='BLACKANDWHITE');navigate('case')")
    a('qty:5')
    a('instant')
    assert ev('prizes.length===5&&stops.every(([t,d])=>d<1)')
    shot('five'+str(w))
   for n in (1,4):
    a('qty:'+str(n));a('instant')
    assert ev('prizes.length')==n
   ev("navigate('upgrade')")
   hit('.rstock .rmain');a('shelf:target')
   hit('.rstock details summary');t.fill('#search','bow')
   assert ev("all('.rstock .ritem:not([hidden])').every(el=>G[el.dataset.index].name.toLowerCase().includes('bow'))")
   # Temporary UI fixtures in this browser only. Production prices and data never change.
   t.set_viewport_size(dict(width=360,height=720))
   ev("navigate('upgrade');S.bag={a:18};choose('a');target=354;render()")
   shot('pair')
   assert ev("$('.rring').dataset.bp==='6800'")
   ev("window.scrollTo(0,320)")
   shot('slots')
   ev("navigate('upgrade')")
   shot('empty-upgrade')
   ev("navigate('inventory');S.bag={a:63,b:446};render()")
   shot('pairbag')
   ev("S.balance=0;c=C.find(x=>x.key==='RABOTYAGIN');navigate('case')")
   assert t.locator('[data-act=open]').is_disabled()
   ev('navigate("cases")')
   style='''()=>all('.nav,.nav .tab,.nav svg').map(el=>{const s=getComputedStyle(el);return [s.width,s.height,s.fontSize,s.gap,s.borderRadius]})'''
   original=ev(style)
   ev("navigate('case');c=C.find(x=>x.key==='RABOTYAGIN');S.bag={gift:490};prizes=['gift'];render()")
   assert ev("$('.rwon .textgift').innerText.includes('РАБОТЯГИНА')")
   ev("navigate('craft');S.bag={a:18,b:9,c:269};render()")
   for k in ('a','b','c'):a('pick:'+k)
   assert ev("!document.querySelector('[data-act=play]').disabled")
   for page in ['case','upgrade','craft','inventory','profile','catalog','history','bonus','friends','tasks','leader','promo']:
    ev('(p)=>navigate(p)',page)
    assert ev(style)==original,page
    assert ev("!/(демо|demo)/i.test(document.body.innerText)"),page
    if page=='profile':assert t.locator('.simnote:visible').count()==1
   print(errors,flush=True)
   assert not errors
   b.close()
 finally:
  p.terminate();p.wait()
