"""Additional independent mobile UI flows."""
import sys,os,subprocess,tempfile,time,urllib.request
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:8418/'
with tempfile.TemporaryDirectory() as d:
 p=subprocess.Popen([sys.executable,'main.py'],env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',HOST='127.0.0.1',PORT='8418',DB_PATH=d+'/db'))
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
   assert ev("document.querySelectorAll('.tab').length===3")
   a('case:PRINCE');a('qty:3')
   assert t.is_disabled('.open-case') and t.is_disabled('.instant')
   shot('low-balance')
   a('qty:2')
   assert not t.is_disabled('.open-case')
   a('instant');a('close');a('go:profile');a('go:inventory')
   t.select_option('#sort','up')
   assert ev("Array.from(document.querySelectorAll('.shelf .tile'),e=>G[e.dataset.index].value).every((v,i,a)=>i===0||a[i-1]<=v)")
   hit('.shelf .tile');shot('item-menu');hit('dialog [data-act^=use]')
   a('shelf:bag')
   a('shelf:target')
   t.select_option('#sort','up')
   hit('.shelf .tile')
   t.click('[data-act=play]')
   shot('wheel')
   t.wait_for_function('!busy')
   assert t.is_visible('.success')
   shot('success');a('close')
   hit('.shelf .tile')
   old=ev('S.bag')
   a('play')
   assert t.is_visible('.failure') and ev('S.bag')==old
   shot('failure');a('close')
   t.reload();t.wait_for_function('!!S')
   assert ev('S.upgrades===2&&S.balance===50000')
   assert not errors,errors[:5]
   b.close();print('Balance, three tabs, filters, both results and persistence OK')
 finally:p.terminate();p.wait()
