"""Headless mobile browser emulation, no Telegram credentials or device required."""
import os,subprocess,sys,tempfile,time,urllib.request
from playwright.sync_api import sync_playwright
port='8439' if os.getenv('ENGINE')=='webkit' else '8438'
base=f'http://127.0.0.1:{port}/'
with tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
 p=subprocess.Popen([sys.executable,'main.py'],env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',HOST='127.0.0.1',PORT=port,DB_PATH=d+'/db'))
 try:
  for _ in range(70):
   try:urllib.request.urlopen(base);break
   except OSError:time.sleep(.1)
  engine=os.getenv('ENGINE','chromium')
  ios=engine=='webkit'
  b=pw.webkit.launch(executable_path=pw.webkit.executable_path) if ios else pw.chromium.launch(executable_path=os.environ.get('CHROMIUM','/usr/bin/chromium'),args=['--no-sandbox'])
  cfg=pw.devices['iPhone 13' if ios else 'Pixel 5'].copy()
  cfg.pop('default_browser_type',None)
  t=b.new_page(**cfg)
  errors=[]
  t.on('pageerror',lambda e:errors.append(str(e)))
  t.on('console',lambda e:errors.append(e.text) if e.type=='error' else None)
  t.set_default_timeout(12000)
  ev=t.evaluate
  t.goto(base)
  t.wait_for_function('!!C&&!!S&&!!G')
  print(engine,b.version,ev('devicePixelRatio'),flush=True)
  for w,h in [(360,720),(375,812),(390,844),(393,852),(414,896),(430,932)]:
   t.set_viewport_size(dict(width=w,height=h))
   ev("""()=>{c=C.find(x=>x.key==='RABOTYAGIN');S.bag={a:18,b:354};navigate('case')}""")
   for stage,script in [('case','n=2;render()'),('result','prizes=keys();render()'),('upgrade',"navigate('upgrade');choose('a');target=354;render()"),('inventory',"navigate('inventory')"),('home',"navigate('cases')")]:
    ev(script)
    t.wait_for_timeout(350)
    if w==393 or w==430:
     t.evaluate('document.fonts.ready.then(()=>true)')
     t.wait_for_timeout(850)
    report=ev("""()=>{let errs=[]
      if(document.documentElement.scrollWidth>innerWidth)errs.push('viewport')
      for(const e of all('#view .rb,#view .rmain,#view .rcash,.toolbar,.nav .tab')){
        if(e.offsetWidth&&e.scrollWidth>e.clientWidth+2)errs.push(e.className+':'+e.scrollWidth+'>'+e.clientWidth)
      }
      const nav=$('.nav').getBoundingClientRect()
      if(Math.abs(nav.bottom-innerHeight)>1)errs.push('nav '+nav.bottom+' '+innerHeight)
      if(page==='upgrade'){
        const r=$('.rring').getBoundingClientRect()
        if(Math.abs(r.width-r.height)>1||Math.abs(r.x+r.width/2-innerWidth/2)>1)errs.push('circle')
      }
      return errs
    }""")
    assert not report,(engine,w,stage,report[:4])
    if w==393 or (w==430 and stage=='inventory'):
     t.screenshot(path=f'screens/{engine}-{w}-{stage}.png',scale='css')
   print(w,'ok',flush=True)
  ev("S.bag={};c=C.find(x=>x.key==='BLACKANDWHITE');navigate('case')")
  t.click('.rctrl [data-act=open]')
  t.wait_for_selector('.rspin')
  t.click('.nav .tab:nth-child(2)')
  t.wait_for_function("page==='upgrade'&&!busy&&keys().length===1")
  ev("choose(keys()[0]);target=desired()[0];render()")
  t.click('.rplay [data-act=play]')
  t.wait_for_selector('.rolling')
  t.wait_for_selector('.rok,.rfail')
  assert ev("!!$('.rok')===(S.lastUpgrade.ticket<S.lastUpgrade.threshold)")
  t.wait_for_function('!busy')
  assert ev("keys().length===Number(S.lastUpgrade.ticket<S.lastUpgrade.threshold)")
  assert not errors,errors[:4]
  b.close()
 finally:
  p.terminate();p.wait()
