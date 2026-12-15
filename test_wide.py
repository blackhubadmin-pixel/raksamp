"""Additional independent mobile UI flows."""
import sys,os,subprocess,tempfile,time,urllib.request
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:8423/'
with tempfile.TemporaryDirectory() as d:
 p=subprocess.Popen([sys.executable,'main.py'],env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',HOST='127.0.0.1',PORT='8423',DB_PATH=d+'/db'))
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
   t.set_viewport_size(dict(width=1280,height=900))
   for j in range(len(ev('C'))):
    ev("c=C["+str(j)+"];navigate('case')")
    assert ev("document.documentElement.scrollWidth===innerWidth && $('.case-stats').scrollWidth<=$('.case-stats').clientWidth+1")
   ev("c=C.find(x=>x.key==='BAD');navigate('case')")
   shot('desktop-case')
   for n in [2,5]:
    a('qty:'+str(n))
    t.click('[data-act=open]')
    t.wait_for_selector('.track')
    shot('wide'+str(n))
    t.wait_for_function('!busy')
    shot('results'+str(n));a('close')
   for width in [320,350,360,384,390,430,760,1024,1280]:
    t.set_viewport_size(dict(width=width,height=820))
    ev("navigate('upgrade');choose(keys()[0]);render()")
    assert ev("document.documentElement.scrollWidth===innerWidth && $$('.slot').every(x=>x.scrollWidth<=x.clientWidth+1)".replace('$$','all')),width
    if width==350:shot('compact')
   assert not errors,errors[:3]
   print('42 desktop layouts, 2 and 5, upgrade widths OK')
   b.close()
 finally:p.terminate();p.wait()
