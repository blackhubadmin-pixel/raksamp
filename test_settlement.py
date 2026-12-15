"""Settlement and navigation in a fresh browser, including a real SQLite restart."""
import sys,os,subprocess,tempfile,time,urllib.request
from playwright.sync_api import sync_playwright
base='http://127.0.0.1:8437/'
script="""import main
draw=main.draw
sequence=iter([1,18,1,1,18,18])
main.draw=lambda c: next(sequence) if c['key']=='DAILY' else draw(c)
original=main.secrets.randbelow
rolls=iter([9999,0])
main.secrets.randbelow=lambda n:next(rolls) if n==10000 else original(n)
main.web.run_app(main.app,host='127.0.0.1',port=8437,access_log=None)
"""
def start(db):
    p=subprocess.Popen([sys.executable,'-c',script],env=dict(os.environ,BOT_TOKEN='',ALLOW_GUEST='1',DB_PATH=db))
    for _ in range(80):
        try:urllib.request.urlopen(base);return p
        except OSError:time.sleep(.1)
    p.terminate()
    raise RuntimeError('No web server')
with tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
    p=start(d+'/test.db')
    try:
        b=pw.chromium.launch(executable_path=os.getenv('CHROMIUM','/usr/bin/chromium'),args=['--no-sandbox'])
        t=b.new_page(viewport=dict(width=390,height=844),is_mobile=True,has_touch=True,device_scale_factor=2)
        t.set_default_timeout(6500)
        errors=[]
        t.on('pageerror',lambda e:errors.append(str(e)))
        t.on('console',lambda msg:errors.append(msg.text) if msg.type=='error' else None)
        ev=t.evaluate
        wait=t.wait_for_function
        def hit(a):
            t.locator('[data-act="'+a+'"]:visible').first.click()
        def ready():
            wait("!!S&&!!C&&!!G&&!busy&&$('.live-empty .event')")
        def reload():
            t.reload();ready()
        t.goto(base);ready()
        hit('case:DAILY');hit('qty:3');hit('open')
        wait("!!$('.rspin')")
        assert ev("S.balance===50040&&keys().length===1&&$('.top .amount').textContent==='500,40'")
        hit('back')
        wait("page==='cases'&&!busy")
        hit('case:DAILY')
        assert ev("S.opens===3&&all('.credited').length===2&&all('.rsell').length===1")
        t.wait_for_timeout(580)
        t.screenshot(path='screens/mixed.png')
        reload()
        hit('case:DAILY')
        assert ev("S.opens===3&&S.balance===50040&&keys().length===1")
        t.click('.sellGroup')
        wait('!busy')
        assert ev("!keys().length&&S.balance===50040+G[18].value")
        hit('qty:1');hit('open');wait("!!$('.rspin')")
        hit('go:upgrade')
        wait("page==='upgrade'&&!busy")
        assert ev("!keys().length&&S.balance===50060+G[18].value")
        hit('go:cases');hit('case:DAILY')
        assert ev("!$('.rsell')&&$('.credited')&&S.opens===4")
        hit('qty:2');hit('open');wait("!!$('.rspin')")
        reload()
        assert ev("S.opens===6&&keys().length===2")
        before=ev('S.balance')
        def begin():
            ev("navigate('upgrade');choose(keys()[0]);target=354;render()")
            hit('play');wait("!!$('.rolling')")
        begin()
        assert ev('S.lastUpgrade.ticket===9999&&keys().length===1')
        hit('go:cases')
        wait("page==='cases'&&!busy")
        reload()
        assert ev('keys().length===1&&S.upgrades===1&&S.balance')==before
        begin()
        assert ev('S.lastUpgrade.ticket===0&&keys().length===1&&S.bag[keys()[0]]===354')
        reload()
        assert ev('keys().length===1&&S.upgrades===2&&S.bag[keys()[0]]===354&&S.balance')==before
        state=ev('S')
        p.terminate();p.wait();p=start(d+'/test.db')
        reload()
        assert ev('S')==state
        assert not errors,errors
        print('OK mixed, TON only, sale, Back, bottom tabs, upgrade loss/win, reload, process restart')
        b.close()
    finally:
        p.terminate();p.wait()
