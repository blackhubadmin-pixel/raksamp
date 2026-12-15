"""Run from project root with playwright and Chromium installed."""
import os,subprocess,sys,time,tempfile,urllib.request,json
from pathlib import Path
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:8412/'
tmp=tempfile.TemporaryDirectory()
def start():
 p=subprocess.Popen([sys.executable,'main.py'],env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',HOST='127.0.0.1',PORT='8412',DB_PATH=tmp.name+'/db'))
 for j in range(80):
  try:urllib.request.urlopen(base,timeout=1);return p
  except OSError:time.sleep(.08)
 raise RuntimeError('server')
def stop(p):
 p.terminate();p.wait()
p=start()
shots=Path('screens');shots.mkdir(exist_ok=True)
try:
 with sync_playwright() as pw:
  b=pw.chromium.launch(executable_path=os.getenv('CHROMIUM','/usr/bin/chromium'),args=['--no-sandbox'])
  t=b.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
  errors=[]
  t.on('pageerror',lambda e: errors.append(str(e)))
  t.on('response',lambda r: errors.append(r.url) if r.status>=400 else None)
  t.set_default_timeout(4000)
  t.goto(base)
  def ev(q):return t.evaluate(q)
  def shot(k):
   t.wait_for_timeout(350);t.screenshot(path=str(shots/(k+'.png')))
  def click(q):
   t.locator(q).first.click();t.wait_for_function('!busy',timeout=8000)
  def a(x):click('[data-act="'+x+'"]:visible')
  def menu(k):
   a('menu');click('#drawer [data-act="go:'+k+'"]')
  t.wait_for_function('!!S')
  shot('menu')
  print('menu',ev('[C.length,G.length,document.querySelectorAll(".case").length,document.body.scrollWidth]'),flush=True)
  assert ev('C.every(c=>c.count===c.pool.length)&&[...document.images].every(x=>x.loading==="lazy"||x.naturalWidth)')
  a('case:DAILY');shot('daily')
  t.locator('[data-act=open]').click();t.wait_for_timeout(900);shot('spin');t.wait_for_function('!busy',timeout=6000);shot('result')
  assert ev('S.bag[keys()[0]]===c.sequence[0]')
  a('close');a('qty:5');a('instant');a('close')
  assert ev('keys().length===6&&S.balance===50000')
  a('go:profile');shot('profile');a('go:inventory');shot('bag');click('#view .tile');click('dialog .soft')
  assert ev('keys().length===5')
  a('deposit');a('credit')
  menu('bonus');shot('bonus');a('daily');a('go:friends');a('friend');shot('friends')
  menu('promo');t.fill('#code','DEMO');a('promo')
  menu('tasks');shot('tasks');a('opens');a('sales')
  menu('leader');shot('leader');menu('history');shot('history')
  menu('catalog');t.fill('#search','Vintage Cigar');assert t.locator('#view .tile:visible').count()
  click('#view .tile:visible');a('close')
  a('go:craft')
  for j in range(3):click('.tile:not(.picked)')
  shot('craft');a('play');a('close')
  a('go:upgrade');click('.tile');shot('upgrade');a('play');a('close')
  old=ev('S')
  stop(p);p=start();t.reload();t.wait_for_function('!!S')
  assert old==ev('S')
  print('restart OK',flush=True)
  for width in [320,390,430]:
   t.set_viewport_size(dict(width=width,height=780))
   for key in ev('Object.keys(titles)'):
    ev('navigate("'+key+'")')
    assert ev('document.documentElement.scrollWidth<=innerWidth'),(width,key)
   ev('navigate("cases")')
   shot('home'+str(width))
  for key in ev('C.map(c=>c.key)'):
   ev('c=C.find(x=>x.key==="'+key+'");navigate("case")')
   assert ev('document.querySelectorAll("#view .tile").length===c.count')
  ev('navigate("catalog")')
  ev('''async()=>{const imgs=Array.from(document.images)
   for(let j=0;j<imgs.length;j+=8)await Promise.all(imgs.slice(j,j+8).map(x=>{x.loading='eager';return x.decode()}))
  }''')
  assert ev('[...document.images].every(x=>x.loading==="lazy"||x.naturalWidth)')
  assert not errors,errors[:5]
  print('42 cases, all screens, images OK')
  b.close()
finally:
 if p.poll() is None:stop(p)
