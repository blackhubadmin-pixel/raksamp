"""Additional independent mobile UI flows."""
import sys,os,subprocess,tempfile,time,urllib.request
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:8429/'
with tempfile.TemporaryDirectory() as d:
 p=subprocess.Popen([sys.executable,'main.py'],env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',HOST='127.0.0.1',PORT='8429',DB_PATH=d+'/db'))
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
   ev("c=C.find(x=>x.key==='BLACKANDWHITE');navigate('case')")
   ev("document.querySelector('.rhead').scrollIntoView();window.scrollBy(0,-135)")
   t.wait_for_function("all('#view .ritem .photo img').slice(0,9).every(i=>i.naturalWidth)")
   shot('case-gifts')
   assert ev("G.filter(x=>x.picture).length===new Set(G.filter(x=>x.picture).map(x=>x.picture)).size")
   ev("c=C.find(x=>x.key==='RABOTYAGIN');navigate('case')")
   assert t.locator('.rgrid .textgift').count()==1
   count=ev('''async()=>{
    const models=G.filter(x=>x.picture)
    for(let i=0;i<models.length;i+=6)await Promise.all(models.slice(i,i+6).map(async g=>{
     const image=new Image()
     image.src='media/'+g.picture
     await image.decode()
     if(image.naturalWidth<512)throw Error(g.name)
    }))
    return models.length
   }''')
   print('Decoded',count)
   assert not errors,errors[:5]
   b.close();print('Gallery and non-Telegram prize OK')
 finally:p.terminate();p.wait()
