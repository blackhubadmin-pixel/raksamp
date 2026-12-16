import os, json, sqlite3, time, hmac, hashlib, secrets, asyncio, re
from urllib.parse import parse_qsl, urlsplit, urlunsplit
from datetime import datetime, timezone
from pathlib import Path
from aiohttp import web, ClientSession, ClientTimeout
from catalog import cases,gifts,web as root

token=os.getenv('BOT_TOKEN','').strip()
# Use one content revision for the Telegram entry point and local JS/CSS.
template=(root/'index.html').read_text(encoding='utf-8')
asset_pattern=re.compile(r'((?:src|href)=")([A-Za-z0-9_./-]+\.(?:js|css))"')
digest=hashlib.sha256(template.encode())
for _,asset in asset_pattern.findall(template):
    digest.update((root/asset).read_bytes())
revision=digest.hexdigest()[:12]
html=asset_pattern.sub(lambda m:f'{m[1]}{m[2]}?v={revision}"',template)

def launch_url(raw):
    if not raw:return ''
    parts=urlsplit(raw)
    query='&'.join(x for x in parts.query.split('&') if x and x.partition('=')[0]!='cm_rev')
    return urlunsplit(parts._replace(query=(query+'&' if query else '')+'cm_rev='+revision))

url=launch_url(os.getenv('WEBAPP_URL','').strip())
guest=os.getenv('ALLOW_GUEST','0' if token else '1')=='1'
dbpath=Path(os.getenv('DB_PATH','data/mint.sqlite3'))
dbpath.parent.mkdir(parents=True,exist_ok=True)
db=sqlite3.connect(dbpath)
db.execute('PRAGMA journal_mode=WAL')
db.execute('CREATE TABLE IF NOT EXISTS players (uid TEXT PRIMARY KEY, data TEXT NOT NULL)')
db.execute('CREATE TABLE IF NOT EXISTS admins (uid TEXT PRIMARY KEY, granted_by TEXT NOT NULL)')
db.execute('CREATE TABLE IF NOT EXISTS admin_audit (id INTEGER PRIMARY KEY, at INTEGER NOT NULL, actor TEXT NOT NULL, target TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL)')
db.execute('CREATE TABLE IF NOT EXISTS bot_menus (chat_id TEXT PRIMARY KEY, message_id INTEGER NOT NULL)')
db.execute('CREATE TABLE IF NOT EXISTS live_events (id INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, model INTEGER NOT NULL, value INTEGER NOT NULL, kind TEXT NOT NULL)')
db.execute('CREATE INDEX IF NOT EXISTS live_events_day ON live_events(at)')
db.execute('CREATE TABLE IF NOT EXISTS simulation_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
db.execute('CREATE TABLE IF NOT EXISTS promo_codes (code TEXT PRIMARY KEY, amount INTEGER NOT NULL, model INTEGER, quantity INTEGER NOT NULL, max_uses INTEGER NOT NULL, uses INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1)')
db.execute('CREATE TABLE IF NOT EXISTS promo_redemptions (code TEXT NOT NULL, uid TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(code,uid))')
for legacy_code in ('DEMO','MINT'):
    db.execute('INSERT OR IGNORE INTO promo_codes(code,amount,model,quantity,max_uses) VALUES (?,1000,NULL,0,0)',(legacy_code,))
db.commit()
owners={x.strip() for x in os.getenv('OWNER_IDS','').split(',') if re.fullmatch('[1-9][0-9]{0,15}',x.strip())}

def is_admin(uid):
    return uid.startswith('t') and (uid[1:] in owners or db.execute('SELECT 1 FROM admins WHERE uid=?',(uid,)).fetchone() is not None)

def admin_log(actor,target,action,detail):
    db.execute('INSERT INTO admin_audit(at,actor,target,action,detail) VALUES (?,?,?,?,?)',(int(time.time()),actor,target,action,json.dumps(detail,ensure_ascii=False)))

def check(ok,msg='Проверьте выбор'):
    if not ok: raise ValueError(msg)

def identify(data):
    raw=data.get('auth','')
    if not raw:
        g=data.get('guest','')
        check(guest and re.fullmatch('[a-f0-9]{48}',g),'Откройте приложение из Telegram')
        return 'g'+hashlib.sha256(g.encode()).hexdigest(),'Гость'
    d=dict(parse_qsl(raw,keep_blank_values=True,strict_parsing=True))
    sig=d.pop('hash','')
    key=hmac.digest(b'WebAppData',token.encode(),'sha256')
    msg='\n'.join(k+'='+d[k] for k in sorted(d))
    check(token and hmac.compare_digest(sig,hmac.digest(key,msg.encode(),'sha256').hex()),'Неверная подпись Telegram')
    check(-60<time.time()-int(d['auth_date'])<86400,'Заново откройте приложение в Telegram')
    u=json.loads(d['user'])
    return 't'+str(int(u['id'])),u.get('first_name','Игрок')[:30]

def fresh():
    return dict(balance=50000,bag={},log=[],opens=0,sales=0,points=0,claimed=[],day='',friends=0,fast=False,rev=0)

TOPUP_LIMIT=50000  # virtual currency in hundredths
TOPUP_COOLDOWN=10800

# Recent successful foreground Mini App requests. Count Telegram users, not tabs.
ONLINE_TTL=15
active_users={}

def online_count(uid,now=None):
    now=time.monotonic() if now is None else now
    for user,last in list(active_users.items()):
        if now-last>=ONLINE_TTL:
            del active_users[user]
    if uid.startswith('t'):
        active_users[uid]=now
    return len(active_users)

def topup(s,amount,now=None):
    now=int(time.time()) if now is None else now
    check(type(amount)==int and 0<amount<=TOPUP_LIMIT,'Пополнение: от 0,01 до 500 виртуальных TON')
    remaining=max(0,int(s.get('lastTopupAt',0))+TOPUP_COOLDOWN-now)
    check(not remaining,f'Следующее пополнение через {(remaining+59)//60} мин.')
    s['balance']+=amount
    s['lastTopupAt']=now
    s['maxTopup']=max(s.get('maxTopup',0),amount)

def publish_live(s,op,won,now=None):
    if op not in ('open','upgrade','craft') or not won:
        return
    now=int(time.time()) if now is None else now
    models=s['lastOpen']['drops'] if op=='open' else s['bag']
    db.executemany('INSERT INTO live_events(at,model,value,kind) VALUES (?,?,?,?)',
                   [(now,models[k],gifts[models[k]]['value'],op) for k in won])
    # Keep today's results for TOP DAY and the latest history for quiet periods.
    db.execute('DELETE FROM live_events WHERE at<? AND id < (SELECT COALESCE(MAX(id),0)-1000 FROM live_events)',(now//86400*86400,))

def live_snapshot(now=None):
    now=int(time.time()) if now is None else now
    fields='id,at,model,value,kind'
    def event(row):
        return dict(zip(('id','at','model','value','kind'),row)) if row else None
    recent=[event(r) for r in db.execute('SELECT '+fields+' FROM live_events ORDER BY id DESC LIMIT 9')]
    best=event(db.execute('SELECT '+fields+' FROM live_events WHERE at>=? ORDER BY value DESC,id DESC LIMIT 1',(now//86400*86400,)).fetchone())
    return dict(recent=recent,top=best,day=now//86400)

def claim_deposit_case(s,c,n):
    check(n==1,'Бонусный кейс можно открыть только один раз')
    claimed=s.setdefault('depositClaims',[])
    check(c['key'] not in claimed,'Этот кейс уже открыт')
    check(s.get('maxTopup',0)>=c['cost'],'Сначала пополните виртуальный баланс на требуемую сумму')
    claimed.append(c['key'])

RTP_MODES=('low','medium','high')
RTP_KINDS=('cases','upgrades')

def global_rtp():
    row=db.execute("SELECT value FROM simulation_settings WHERE key='rtp'").fetchone()
    return json.loads(row[0]) if row else dict(cases='medium',upgrades='medium')

def effective_rtp(s):
    defaults=global_rtp()
    overrides=s.get('rtpOverride',{})
    return {k:overrides.get(k) if overrides.get(k) in RTP_MODES else defaults[k] for k in RTP_KINDS}

def free_case(case):
    return case['cost']==0 or case['category']=='deposit'

def case_weights(case,mode):
    if mode=='medium':
        return [0 if free_case(case) and gifts[i]['type']!='TON' else w for i,w in zip(case['pool'],case['weights'])]
    scale=max(100,case['cost'],sorted(gifts[i]['value'] for i in case['pool'])[len(case['pool'])//2])
    result=[]
    for i,w in zip(case['pool'],case['weights']):
        if free_case(case) and gifts[i]['type']!='TON':
            result.append(0)
            continue
        v=gifts[i]['value']
        # Shift the expected value among eligible outcomes.
        numerator=(scale+v)**2
        denominator=scale**2
        if mode=='low': numerator,denominator=denominator,numerator
        result.append(max(1,w*numerator//denominator))
    return result

CASE_ODDS={mode:{c['key']:case_weights(c,mode) for c in cases} for mode in RTP_MODES}

def draw(case):
    weights=[0 if free_case(case) and gifts[i]['type']!='TON' else w for i,w in zip(case['pool'],case['weights'])]
    check(sum(weights)>0,'Нет доступных наград')
    ticket=secrets.randbelow(sum(weights))
    for i,weight in zip(case['pool'],weights):
        if ticket<weight:
            return i
        ticket-=weight
    raise RuntimeError('Invalid case weights')

def base_upgrade_bp(value,goal):
    # Basis points. Integer rounding is identical to the UI, including ties.
    check(0<value<goal,'Выберите подарок с ненулевой ценой и более дорогую цель')
    if 95*value>=goal:
        base=100*((190*value+goal)//(2*goal))
    else:
        base=max(1,(19000*value+goal)//(2*goal))
    return base

def upgrade_bp(value,goal,mode='medium'):
    base=base_upgrade_bp(value,goal)
    check(1900<=base<=7500,'Выберите подарок с базовым шансом от 19% до 75%')
    # RTP adjusts only eligible pairs, never their eligibility.
    span=5600
    if mode=='low': return 1900+((base-1900)**2+span//2)//span
    if mode=='high': return 7500-((7500-base)**2+span//2)//span
    return base

def change(s,d,player_uid=None):
    op=d['op']
    old=s['balance']
    won=[]
    def add(i):
        uid=secrets.token_hex(8)
        s['bag'][uid]=i
        won.append(uid)
    def take(n):
        ids=d['ids']
        check(isinstance(ids,list) and len(ids)==len(set(ids))==n and all(k in s['bag'] for k in ids),'Выберите нужное число подарков')
        return sum(gifts[s['bag'].pop(k)]['value'] for k in ids)
    def target():
        i=d['target']
        check(type(i)==int and 0<=i<len(gifts))
        return i,gifts[i]['value']
    if op=='open':
        c=next((x for x in cases if x['key']==d['key']),None)
        n=d['n']
        check(c and type(n)==int and n in (1,2,3,4,5))
        mode=effective_rtp(s)['cases']
        check(d.get('rtpMode','medium')==mode,'Режим симуляции изменился. Обновите условия кейса.')
        c=dict(c,weights=CASE_ODDS[mode][c['key']])
        if c['category']=='deposit':
            claim_deposit_case(s,c,n)
        else:
            check(s['balance']>=n*c['cost'],'Недостаточно виртуальных GRAM')
            s['balance']-=n*c['cost']
        # Keep the ordered receipt separate from inventory. Only real item IDs can be sold.
        drops={}
        for _ in range(n):
            model=draw(c)
            if gifts[model]['type']=='TON':
                s['balance']+=gifts[model]['value']
                won.append('credit-'+secrets.token_hex(8))
            else:
                add(model)
            drops[won[-1]]=model
        s['lastOpen']=dict(key=c['key'],drops=drops,rev=s['rev']+1)
        s['opens']+=n
        title=c['name']+' × '+str(n)
    elif op=='sell':
        n=len(d['ids'])
        check(1<=n<=100)
        title='Продажа · '+', '.join(gifts[s['bag'][i]]['name'] for i in d['ids'])
        s['balance']+=take(n)
        s['sales']+=n
    elif op=='upgrade':
        i,v=target()
        ids=d['ids']
        check(isinstance(ids,list) and len(ids)==1 and ids[0] in s['bag'])
        source=s['bag'][ids[0]]
        check(v>gifts[source]['value'],'Выберите цель дороже исходного подарка')
        mode=effective_rtp(s)['upgrades']
        check(d.get('rtpMode','medium')==mode,'Режим симуляции изменился. Проверьте шанс заново.')
        threshold=upgrade_bp(gifts[source]['value'],v,mode)
        check(d.get('chanceBp',threshold)==threshold,'Шанс изменился. Выберите подарки заново')
        check(gifts[i]['type']=='GIFT','Выберите подарок')
        turn=s.get('upgrades',0)
        s['upgrades']=turn+1
        take(1)
        ticket=secrets.randbelow(10000)
        s['lastUpgrade']=dict(ticket=ticket,threshold=threshold,rev=s['rev']+1)
        if ticket<threshold:
            add(i)
            title='Успешный апгрейд'
        else:
            title='Неудачный апгрейд · сгорел '+gifts[source]['name']
    elif op=='craft':
        value=take(3)
        idx=min(range(len(gifts)),key=lambda i:abs(gifts[i]['value']-value))
        add(idx)
        title='Крафт'
    elif op=='fast':
        s['fast']=not s['fast']
        return []
    elif op=='credit':
        topup(s,d.get('amount'))
        title='Пополнение виртуального баланса'
    elif op=='friend':
        check(s['friends']<3,'Все друзья добавлены')
        s['friends']+=1
        title='Новый друг'
    elif op=='daily':
        today=datetime.now(timezone.utc).date().isoformat()
        check(s['day']!=today,'Бонус уже получен')
        s['day']=today
        s['balance']+=500
        title='Ежедневный бонус'
    elif op=='promo':
        code=normalize_promo(d.get('code'))
        check(player_uid is not None,'Откройте приложение')
        row=db.execute('SELECT amount,model,quantity,max_uses,uses,active FROM promo_codes WHERE code=?',(code,)).fetchone()
        check(row and row[5],'Промокод не найден или отключён')
        amount,model,quantity,limit,uses,_=row
        check(not (code in ('DEMO','MINT') and 'promo' in s['claimed']),'Промокод уже активирован')
        check(not db.execute('SELECT 1 FROM promo_redemptions WHERE code=? AND uid=?',(code,player_uid)).fetchone(),'Промокод уже активирован')
        check(not limit or uses<limit,'Лимит активаций исчерпан')
        db.execute('INSERT INTO promo_redemptions VALUES (?,?,?)',(code,player_uid,int(time.time())))
        db.execute('UPDATE promo_codes SET uses=uses+1 WHERE code=?',(code,))
        s['balance']+=amount
        if model is not None:
            for _ in range(quantity): add(model)
        if code in ('DEMO','MINT'): s['claimed'].append('promo')
        title='Промокод · '+code
    elif op in ('opens','sales'):
        check(op not in s['claimed'],'Уже активировано')
        check(s[op]>0,'Задание ещё не выполнено')
        s['claimed'].append(op)
        s['balance']+=200
        title='Награда за задание'
    else:raise ValueError('Неизвестная операция')
    if op in ('open','craft','upgrade'):s['points']+=10*max(1,len(won))
    if won:
        models=drops if op=='open' else s['bag']
        title+=' · '+', '.join(gifts[models[k]]['name'] for k in won)
    s['log']=[[int(time.time()),title,s['balance']-old]]+s['log'][:199]
    return won

async def api(req):
    try:
        check(req.content_type=='application/json')
        d=await req.json()
        uid,name=identify(d)
        with db:
            if d['op'] not in ('state','sync'):
                db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT data FROM players WHERE uid=?',(uid,)).fetchone()
            s=json.loads(row[0]) if row else fresh()
            out=dict(name=name,state=s,today=datetime.now(timezone.utc).date().isoformat(),isAdmin=is_admin(uid),serverTime=int(time.time()))
            if d['op'] in ('state','sync'):
                if uid.startswith('t') and not row:
                    db.execute('INSERT OR IGNORE INTO players VALUES (?,?)',(uid,json.dumps(s,ensure_ascii=False)))
                if d['op']=='state': out.update(cases=cases,gifts=gifts)
            else:
                opid=d.get('operationId')
                if opid is not None:
                    check(isinstance(opid,str) and re.fullmatch('[a-f0-9]{32}',opid))
                prior=s.get('lastAction',{})
                if opid and prior.get('id')==opid:
                    check(prior['op']==d['op'] and d['rev']==s['rev']-1)
                    out['won']=prior['won']
                else:
                    check(type(d['rev'])==int and d['rev']==s['rev'],'Данные изменились. Обновите страницу')
                    out['won']=change(s,d,uid)
                    publish_live(s,d['op'],out['won'])
                    s['rev']+=1
                    s['lastAction']=dict(id=opid,op=d['op'],won=out['won']) if opid else {}
                    db.execute('INSERT OR REPLACE INTO players VALUES (?,?)',(uid,json.dumps(s,ensure_ascii=False)))
            out['live']=live_snapshot()
            out['topupCooldown']=TOPUP_COOLDOWN
            out['rtp']=effective_rtp(s)
            if d['op']=='state' or d.get('knownCaseMode')!=out['rtp']['cases']:
                out['caseOdds']=CASE_ODDS[out['rtp']['cases']]
        out['online']=online_count(uid)
        return web.json_response(out,headers={'Cache-Control':'no-store'})
    except (ValueError,TypeError,KeyError,AttributeError,IndexError) as e:
        return web.json_response({'error':str(e) if type(e)==ValueError else 'Ошибка запроса'},status=400)

def normalize_promo(raw):
    check(isinstance(raw,str),'Введите промокод')
    code=raw.strip().upper()
    check(re.fullmatch(r'[A-Z0-9_-]{1,24}',code),'Код: 1–24 латинских буквы, цифры, дефис или подчёркивание')
    return code

def list_promos():
    columns=('code','amount','model','quantity','maxUses','uses','active')
    return [dict(zip(columns,row)) for row in db.execute('SELECT code,amount,model,quantity,max_uses,uses,active FROM promo_codes ORDER BY rowid DESC')]

async def admin_api(req):
    try:
        check(req.content_type=='application/json')
        d=await req.json()
        actor,_=identify(d)
        if not is_admin(actor):
            return web.json_response({'error':'Нет доступа'},status=403)
        op=d.get('op')
        if op in ('promo_list','promo_create','promo_toggle'):
            with db:
                if op!='promo_list':
                    db.execute('BEGIN IMMEDIATE')
                    code=normalize_promo(d.get('code'))
                    if op=='promo_create':
                        amount=d.get('amount',0); model=d.get('model'); quantity=d.get('quantity',0); limit=d.get('maxUses',0)
                        check(type(amount)==int and 0<=amount<=10000000000,'Некорректная сумма')
                        check(type(limit)==int and 0<=limit<=1000000,'Некорректный лимит')
                        check(type(quantity)==int and 0<=quantity<=20,'Количество подарков: 1–20')
                        if model is None: check(quantity==0,'Выберите подарок')
                        else: check(type(model)==int and 0<=model<len(gifts) and gifts[model]['type']=='GIFT' and quantity>0,'Выберите виртуальный подарок')
                        check(amount>0 or quantity>0,'Укажите награду')
                        check(not db.execute('SELECT 1 FROM promo_codes WHERE code=?',(code,)).fetchone(),'Такой промокод уже существует')
                        db.execute('INSERT INTO promo_codes(code,amount,model,quantity,max_uses) VALUES (?,?,?,?,?)',(code,amount,model,quantity,limit))
                        admin_log(actor,'all','promo_create',dict(code=code,amount=amount,model=model,quantity=quantity,maxUses=limit))
                    else:
                        active=d.get('active')
                        check(type(active)==bool,'Некорректный статус')
                        check(db.execute('UPDATE promo_codes SET active=? WHERE code=?',(int(active),code)).rowcount==1,'Промокод не найден')
                        admin_log(actor,'all','promo_toggle',dict(code=code,active=active))
                out={'promos':list_promos()}
            return web.json_response(out,headers={'Cache-Control':'no-store'})
        if op in ('rtp_global_get','rtp_global_set'):
            with db:
                if op=='rtp_global_set':
                    db.execute('BEGIN IMMEDIATE')
                    kind=d.get('kind'); mode=d.get('mode')
                    check(kind in RTP_KINDS and mode in RTP_MODES,'Некорректный режим')
                    previous=global_rtp()
                    check(d.get('previous')==previous[kind],'Настройки изменились. Обновите раздел.')
                    settings=dict(previous,**{kind:mode})
                    db.execute("INSERT OR REPLACE INTO simulation_settings VALUES ('rtp',?)",(json.dumps(settings),))
                    admin_log(actor,'all','rtp_global',dict(kind=kind,old=previous[kind],new=mode))
                out={'globalRtp':global_rtp()}
            return web.json_response(out,headers={'Cache-Control':'no-store'})
        target=d.get('telegramId','')
        check(isinstance(target,str) and re.fullmatch('[1-9][0-9]{0,15}',target),'Введите Telegram ID')
        uid='t'+target
        op=d.get('op')
        with db:
            if op!='find': db.execute('BEGIN IMMEDIATE')
            check(is_admin(actor),'Нет доступа')
            row=db.execute('SELECT data FROM players WHERE uid=?',(uid,)).fetchone()
            if not row:
                return web.json_response({'error':'Пользователь не найден. Он должен открыть Mini App.'},status=404)
            s=json.loads(row[0])
            if op!='find':
                check(type(d.get('rev'))==int and d['rev']==s['rev'],'Данные изменились. Найдите пользователя заново.')
                before=s['balance']
                detail={}
                if op in ('add_balance','subtract_balance'):
                    amount=d.get('amount')
                    check(type(amount)==int and 0<amount<=10000000000,'Некорректная сумма')
                    if op=='subtract_balance':
                        check(amount<=s['balance'],'Недостаточно виртуального баланса')
                        amount=-amount
                    s['balance']+=amount
                    detail={'delta':amount}
                elif op=='clear_balance':
                    s['balance']=0
                    detail={'delta':-before}
                elif op=='add_gift':
                    i=d.get('model')
                    check(type(i)==int and 0<=i<len(gifts) and gifts[i]['type']=='GIFT','Выберите виртуальный подарок')
                    k=secrets.token_hex(8)
                    while k in s['bag']: k=secrets.token_hex(8)
                    s['bag'][k]=i
                    detail={'item':k,'model':i}
                elif op=='rtp_individual':
                    kind=d.get('kind'); mode=d.get('mode')
                    check(kind in RTP_KINDS and (mode in RTP_MODES or mode=='inherit'),'Некорректный режим')
                    overrides=s.setdefault('rtpOverride',{})
                    detail={'kind':kind,'old':overrides.get(kind,'inherit'),'new':mode}
                    if mode=='inherit': overrides.pop(kind,None)
                    else: overrides[kind]=mode
                elif op=='clear_gifts':
                    detail={'count':len(s['bag'])}
                    check(detail['count']>0,'Инвентарь уже пуст')
                    s['bag'].clear()
                elif op=='remove_gift':
                    k=d.get('item')
                    check(isinstance(k,str) and k in s['bag'],'Подарок не найден')
                    detail={'item':k,'model':s['bag'].pop(k)}
                else:
                    raise ValueError('Неизвестная операция')
                labels={'add_balance':'Начисление','subtract_balance':'Списание','clear_balance':'Обнуление баланса','add_gift':'Выдача подарка','remove_gift':'Удаление подарка','clear_gifts':'Удаление всех подарков','rtp_individual':'Изменение режима симуляции'}
                title='Администратор · '+labels[op]
                if 'model' in detail: title+=' · '+gifts[detail['model']]['name']
                if 'count' in detail: title+=' · '+str(detail['count'])
                s['log']=[[int(time.time()),title,s['balance']-before]]+s['log'][:199]
                s['rev']+=1
                s['lastAction']={}
                db.execute('UPDATE players SET data=? WHERE uid=?',(json.dumps(s,ensure_ascii=False),uid))
                admin_log(actor,uid,op,detail)
            out={'telegramId':target,'balance':s['balance'],'bag':s['bag'],'rev':s['rev'],'rtpOverride':s.get('rtpOverride',{}),'rtp':effective_rtp(s),'globalRtp':global_rtp()}
        return web.json_response(out,headers={'Cache-Control':'no-store'})
    except (ValueError,TypeError,KeyError,AttributeError,IndexError) as e:
        return web.json_response({'error':str(e) if type(e)==ValueError else 'Некорректный запрос. Обновите раздел.'},status=400)

async def bot():
    async with ClientSession(timeout=ClientTimeout(total=45)) as session:
        async def call(method,**data):
            async with session.post('https://api.telegram.org/bot'+token+'/'+method,json=data) as r:
                body=await r.json()
                if not body['ok']: raise RuntimeError(str(body.get('description',r.status)))
                return body['result']
        async def show_menu(chat_id):
            text='🎁 <b>IlonMint</b>\n\nОткрой приложение, чтобы посмотреть коллекцию и виртуальный баланс.\n\nВиртуальные предметы и средства. Без реальных платежей и вывода.'
            markup={'inline_keyboard':[[dict(text='Открыть IlonMint',web_app=dict(url=url))]]}
            row=db.execute('SELECT message_id FROM bot_menus WHERE chat_id=?',(str(chat_id),)).fetchone()
            message_id=row[0] if row else None
            if message_id:
                try:
                    await call('unpinChatMessage',chat_id=chat_id,message_id=message_id)
                except RuntimeError:
                    pass  # Only remove the previously recorded bot menu pin.
                try:
                    await call('editMessageText',chat_id=chat_id,message_id=message_id,text=text,parse_mode='HTML',reply_markup=markup)
                except RuntimeError as e:
                    if 'message is not modified' not in str(e).lower(): message_id=None
            if message_id is None:
                sent=await call('sendMessage',chat_id=chat_id,text=text,parse_mode='HTML',reply_markup=markup)
                message_id=sent['message_id']
                with db:
                    db.execute('INSERT OR REPLACE INTO bot_menus VALUES (?,?)',(str(chat_id),message_id))

        offset=0
        ready=False
        while True:
            try:
                if not ready:
                    try:
                        await call('setMyName',name='IlonMint')
                    except RuntimeError:
                        print('Не удалось обновить имя бота в Telegram',flush=True)
                    await call('setChatMenuButton',menu_button=dict(type='web_app',text='IlonMint',web_app=dict(url=url)))
                    await call('setMyCommands',commands=[dict(command='start',description='Открыть меню IlonMint'),dict(command='play',description='Открыть приложение'),dict(command='help',description='Помощь')])
                    ready=True
                for event in await call('getUpdates',offset=offset,timeout=25,allowed_updates=['message','callback_query']):
                    offset=event['update_id']+1
                    callback=event.get('callback_query')
                    if callback:
                        data=callback.get('data')
                        chat=callback.get('message',{}).get('chat',{})
                        sender=str(callback.get('from',{}).get('id',''))
                        answer='Откройте меню в личном чате с ботом.'
                        if chat.get('type')=='private' and str(chat.get('id'))==sender:
                            if data=='menu:balance':
                                row=db.execute('SELECT data FROM players WHERE uid=?',('t'+sender,)).fetchone()
                                if row:
                                    value=json.loads(row[0])['balance']
                                    answer=f'Виртуальный баланс: {value/100:.2f} TON'
                                else: answer='Сначала откройте приложение.'
                            elif data=='menu:help':
                                answer='Откройте IlonMint. Все средства и подарки виртуальные. Пополнение до 500 виртуальных TON раз в три часа.'
                        await call('answerCallbackQuery',callback_query_id=callback['id'],text=answer,show_alert=True)
                        continue
                    m=event.get('message',{})
                    parts=m.get('text','').split()
                    cmd=parts[0].split('@')[0] if parts else ''
                    if m.get('chat',{}).get('type')=='private' and cmd in ('/setadmin','/deladmin'):
                        sender=str(m.get('from',{}).get('id',''))
                        if sender not in owners:
                            answer='Команда доступна только владельцу.'
                        elif len(parts)!=2 or not re.fullmatch('[1-9][0-9]{0,15}',parts[1]):
                            answer='Формат: '+cmd+' TELEGRAM_ID'
                        elif parts[1] in owners:
                            answer='Права владельца управляются через OWNER_IDS.'
                        else:
                            uid='t'+parts[1]
                            with db:
                                if cmd=='/setadmin':
                                    db.execute('INSERT OR IGNORE INTO admins VALUES (?,?)',(uid,'t'+sender))
                                    answer='Администратор назначен: '+parts[1]
                                else:
                                    db.execute('DELETE FROM admins WHERE uid=?',(uid,))
                                    answer='Права администратора отозваны: '+parts[1]
                                admin_log('t'+sender,uid,cmd,{})
                        await call('sendMessage',chat_id=m['chat']['id'],text=answer)
                        continue
                    if m.get('chat',{}).get('type')=='private' and cmd in ('/start','/help','/play'):
                        await show_menu(m['chat']['id'])
            except Exception as e:
                print('Bot API:',type(e).__name__, 'Проверьте токен, домен и отсутствие webhook',flush=True)
                await asyncio.sleep(6)

async def lifecycle(app):
    task=None
    if token and url.startswith('https://'):task=asyncio.create_task(bot())
    else:print('Web only. Для бота нужны BOT_TOKEN и WEBAPP_URL с HTTPS.',flush=True)
    yield
    if task:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
    db.close()

app=web.Application(client_max_size=32768)
app.cleanup_ctx.append(lifecycle)
async def index(req):
    return web.Response(text=html,content_type='text/html',headers={
        'Cache-Control':'no-store','X-IlonMint-Revision':revision})
app.router.add_get('/index.html',index)
app.router.add_post('/api',api)
app.router.add_post('/api/admin',admin_api)
app.router.add_get('/',index)
app.router.add_static('/',root)
if __name__=='__main__':web.run_app(app,host=os.getenv('HOST','0.0.0.0'),port=int(os.getenv('PORT','8000')),access_log=None)
