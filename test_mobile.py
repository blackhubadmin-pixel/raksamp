"""Throttle CPU and measure the animation in an emulated narrow viewport."""
import os,subprocess,sys,time,tempfile,urllib.request
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:8414/'
with tempfile.TemporaryDirectory() as d:
 p=subprocess.Popen([sys.executable,'main.py'],env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',HOST='127.0.0.1',PORT='8414',DB_PATH=d+'/db'))
 try:
  for i in range(60):
   try:urllib.request.urlopen(base);break
   except OSError:time.sleep(.1)
  with sync_playwright() as pw:
   b=pw.chromium.launch(executable_path=os.getenv('CHROMIUM','/usr/bin/chromium'),args=['--no-sandbox'])
   t=b.new_page(viewport=dict(width=320,height=700),has_touch=True,is_mobile=True)
   t.add_init_script('Object.defineProperty(navigator,"hardwareConcurrency",{get:()=>4})')
   t.context.new_cdp_session(t).send('Emulation.setCPUThrottlingRate',{'rate':3})
   t.goto(base)
   t.wait_for_function('!!S')
   t.evaluate("c=C[0];navigate('case')")
   for count in (1,5):
    t.evaluate("""count=>{
      dialog.close();n=count;render();window.framesLog=[];window.errorsPx=[];window.maxPlayers=0
      window.landingWatch?.disconnect();window.landingWatch=new MutationObserver(()=>{
       const box=document.querySelector('#reels')?.getBoundingClientRect()
       for(const el of document.querySelectorAll('.landed')){
        const r=el.getBoundingClientRect()
        errorsPx.push(Math.abs(count>=3?r.top+r.height/2-box.y-box.height/2:r.left+r.width/2-box.x-box.width/2))
       }
      });landingWatch.observe(view,{subtree:true,attributes:true,attributeFilter:['class']})
      document.querySelector('[data-act=open]').click()
      function sample(t){
       if(!busy)return
       if(document.querySelector('.track:not(:has(.landed))'))framesLog.push(t)
       maxPlayers=Math.max(maxPlayers,document.querySelectorAll('[data-playing]').length)
       requestAnimationFrame(sample)
      }
      requestAnimationFrame(sample)
    }""",count)
    t.wait_for_function('!busy',timeout=20000)
    stats=t.evaluate('''()=>({count:n,frames:framesLog.length,fps:Math.round((framesLog.length-1)*1000/(framesLog.at(-1)-framesLog[0])),maxPlayers,maxOffset:Math.max(...errorsPx),landed:errorsPx.length})''')
    print(stats,flush=True)
    assert stats['frames']>5 and stats['maxPlayers']<=4 and stats['maxOffset']<=1 and stats['landed']>=count
   b.close()
 finally:p.terminate();p.wait()
