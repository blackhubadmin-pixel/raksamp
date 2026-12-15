"""Visual and functional checks against the supplied 694 px reference."""
import sys,os,subprocess,tempfile,time,urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:8417/'
with tempfile.TemporaryDirectory() as d:
 p=subprocess.Popen([sys.executable,'main.py'],env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',HOST='127.0.0.1',PORT='8417',DB_PATH=d+'/db'))
 try:
  for i in range(60):
   try:urllib.request.urlopen(base);break
   except OSError:time.sleep(.1)
  with sync_playwright() as pw:
   b=pw.chromium.launch(executable_path=os.getenv('CHROMIUM','/usr/bin/chromium'),args=['--no-sandbox'])
   t=b.new_page(viewport=dict(width=384,height=765),device_scale_factor=694/384,has_touch=True,is_mobile=True)
   ev=t.evaluate
   errors=[]
   t.on('pageerror',lambda e:errors.append(str(e)))
   t.goto(base)
   t.wait_for_function('!!S')
   ev("c=C.find(x=>x.key==='BLACKANDWHITE');navigate('case')")
   t.wait_for_timeout(650)
   t.screenshot(path='screens/black-white.png')
   print(ev("""['.top','.title','.case-panel','.case-stats','.open-case','.instant','.quantities','.contents','.nav'].map(q=>{let r=document.querySelector(q).getBoundingClientRect();return [q,Math.round(r.top*694/384+155),Math.round(r.height*694/384)]})"""),flush=True)
   assert ev("""async()=>{let d=document.querySelector('.drift'),x=d.getBoundingClientRect().x;await new Promise(r=>setTimeout(r,200));return x!==d.getBoundingClientRect().x}""")
   for width in [320,384,430]:
    t.set_viewport_size(dict(width=width,height=780))
    for j in range(42):
     ev("c=C["+str(j)+"];navigate('case')")
     assert ev("""document.documentElement.scrollWidth<=innerWidth&&['.case-stats','.title','.quantities','.commands'].every(q=>{let el=document.querySelector(q);return el.scrollWidth<=el.clientWidth+1})&&getComputedStyle(document.querySelector('.cover')).clipPath!=='none'&&document.querySelectorAll('.quantities button').length===5"""),(width,j)
   print('126 layouts OK',flush=True)
   t.set_viewport_size(dict(width=384,height=765))
   ev("c=C.find(x=>x.key==='BLACKANDWHITE');navigate('case')")
   for n in range(1,6):
    t.click('[data-act="qty:'+str(n)+'"]')
    t.click('[data-act=instant]')
    t.wait_for_function('!busy')
    assert ev('document.querySelectorAll("dialog[open] .tile").length')==n
    t.click('dialog [data-act=close]')
   assert ev('keys().length===15 && S.balance===50000')
   assert not errors,errors[:3]
   print('1 to 5 quick opens OK')
   b.close()
 finally:p.terminate();p.wait()
