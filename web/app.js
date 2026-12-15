'use strict'
const $=q=>document.querySelector(q), all=q=>[...document.querySelectorAll(q)]
const view=$('#view'),home=$('#cases-page'),drawer=$('#drawer'),coin=$('.coin').outerHTML
const titles={cases:'Кейсы',upgrade:'Апгрейд',craft:'Крафт',profile:'Профиль',inventory:'Инвентарь',catalog:'Каталог подарков',bonus:'Бонусы',friends:'Друзья',promo:'Промокоды',tasks:'Задания',history:'История операций',admin:'Админ-панель'}
const tabs=Object.keys(titles).slice(0,3)
let isAdmin=false,adminPlayer=null,adminId='',serverOffset=0,syncPending=false,topupCooldown=10800
let rtp={cases:'medium',upgrades:'medium'},caseOdds={},adminTab='users',adminGlobal=null,adminPromos=[]
const rtpLabels={low:'Низкое',medium:'Среднее',high:'Высокое',inherit:'Общее'}
let S,C,G,today,username,page='cases',c,n=1,selected=[],target=20,busy=false,scroll=0,live=[],timer
const tg=window.Telegram?.WebApp
const auth=tg?.initData||new URLSearchParams(location.hash.slice(1)).get('tgWebAppData')||''
let guest=''
if(!auth){
 try{guest=localStorage.demoKey|| (localStorage.demoKey=Array.from(crypto.getRandomValues(new Uint8Array(24)),x=>x.toString(16).padStart(2,'0')).join(''))}catch{}
}
function telegram(event,data={}){
 const obj={eventType:event,eventData:data}
 if(window.TelegramWebviewProxy) TelegramWebviewProxy.postEvent(event,JSON.stringify(data))
 else if(window.external?.notify) window.external.notify(JSON.stringify(obj))
 else if(parent!==window)parent.postMessage(JSON.stringify(obj),'https://web.telegram.org')
}
// Telegram owns the floating back/close, minimize and overflow controls.
function updateTelegramInsets(){
 const root=document.documentElement
 const fullscreen=Boolean(tg?.isFullscreen)
 root.classList.toggle('tg-fullscreen',fullscreen)
 for(const edge of ['top','right','bottom','left']){
  const safe=Math.max(0,Number(tg?.safeAreaInset?.[edge])||0)
  const content=Math.max(0,Number(tg?.contentSafeAreaInset?.[edge])||0)
  root.style.setProperty('--mini-'+edge,fullscreen?(safe+content)+'px':'0px')
 }
}
function updateNativeBack(){
 if(!tg||!auth)return
 try{
  if(page!=='cases'||!drawer.hidden||dialog.open)tg.BackButton.show()
  else tg.BackButton.hide()
 }catch{}
}
if(tg&&auth){
 try{tg.ready();tg.expand()}catch{}
 try{tg.setHeaderColor(tg.isVersionAtLeast('6.9')?'#111428':'bg_color')}catch{}
 try{tg.setBackgroundColor('#070914')}catch{}
 try{tg.BackButton.hide()}catch{}
 if(tg.isVersionAtLeast('8.0')){
  for(const name of ['fullscreenChanged','safeAreaChanged','contentSafeAreaChanged','viewportChanged','fullscreenFailed']){
   try{tg.onEvent(name,updateTelegramInsets)}catch{}
  }
  updateTelegramInsets()
  // Ask only once; if the user later exits fullscreen, respect that choice.
  if(['android','android_x','ios'].includes(tg.platform)&&!tg.isFullscreen){
   try{tg.requestFullscreen()}catch{}
  }
 }
}else if(auth){
 telegram('web_app_ready')
 telegram('web_app_expand')
}
const fmt=v=>(v/100).toFixed(2).replace('.',',')
const money=v=>'<span class="cash">'+coin+fmt(v)+'</span>'
const btn=(a,label,style='blue',disabled=false)=>'<button class="btn '+style+'" data-act="'+a+'" '+(disabled?'disabled':'')+'>'+label+'</button>'
const go=(p,label=titles[p])=>btn('go:'+p,label+' <b>›</b>','line')
const tiers=['Обычный','Необычный','Редкий','Эпический','Легендарный']
const suppliedArt={
 ton:'https://h6mmqmecwb.cdn.twcstorage.ru/Gift/Tons-gift.webp',
 signature:'https://h6mmqmecwb.cdn.twcstorage.ru/Gift/rabotyagin_2.webp'
}
const giftImage=g=>g.type==='TON'&&g.value>0?suppliedArt.ton:g.id==='09ae7c433062713e'?suppliedArt.signature:g.picture?'media/'+g.picture:''
const byPrice=(a,b)=>G[a].value-G[b].value||G[a].name.localeCompare(G[b].name,'ru')||a-b
const orderedBag=()=>keys().sort((a,b)=>byPrice(S.bag[a],S.bag[b]))
document.addEventListener('error',e=>{
 if(e.target instanceof HTMLImageElement&&e.target.classList.contains('supplied-image')){
  e.target.hidden=true
  e.target.parentElement?.classList.add('asset-failed')
 }
},true)
function pic(i){
 const g=G[i]
 if(g.type==='TON')return '<span class="motion currency" data-model="'+i+'">'+(g.value?'<img class="supplied-image ton-gift-art" loading="lazy" decoding="async" src="'+giftImage(g)+'" alt="" aria-hidden="true"><span class="asset-fallback">'+coin+'</span><b>'+fmt(g.value)+'</b>':'0,00')+'</span>'
 if(g.id==='09ae7c433062713e')return '<span class="motion photo supplied-signature" data-model="'+i+'"><img class="supplied-image" loading="lazy" decoding="async" src="'+giftImage(g)+'" alt="'+g.name+'"><span class="asset-fallback">'+g.name+'</span></span>'
 const initials=(g.collection||g.name).split(' ').map(x=>x[0]).join('').slice(0,3).toUpperCase()
 if(g.picture)return '<span class="motion photo" data-model="'+i+'" data-seed="'+g.id.slice(0,8)+'" data-file="'+(g.media||'')+'"><img loading="lazy" decoding="async" src="media/'+g.picture+'" alt="'+g.name+'"></span>'
 if(g.type==='GIFT'&&!g.media)return '<span class="motion textgift" data-model="'+i+'" data-seed="'+g.id.slice(0,8)+'" aria-label="'+g.name+'">'+g.name+'</span>'
 const label=initials
 return '<span class="motion" role="img" aria-label="'+g.name+'" data-model="'+i+'" data-seed="'+g.id.slice(0,8)+'" data-file="'+(g.media||'')+'" style="--tone:'+parseInt(g.id.slice(0,6),16)%360+'"><span class="stamp"><b>'+label+'</b><i>'+g.id.slice(0,5).toUpperCase()+'</i></span></span>'
}
const tile=(i,action='',sub='',on=false)=>'<button data-index="'+i+'" class="tile '+(on?'picked':'')+'" style="--h:'+[212,155,201,269,41][G[i].rarity]+'" '+(action?'data-act="'+action+'"':'')+'>'+pic(i)+'<strong>'+G[i].name+'</strong>'+money(G[i].value)+(sub?'<small>'+sub+'</small>':'')+'</button>'
const grid=list=>'<div class="grid">'+list.join('')+'</div>'
const keys=()=>Object.keys(S.bag).reverse()
const panel=x=>'<div class="bonus-card">'+x+'</div>'
const hint=x=>'<p class="hint">'+x+'</p>'
const empty=()=>panel('Пока нет подарков'+hint('Откройте бесплатный кейс DAILY.')+go('cases'))
const quick=()=>btn('fast',(S.fast?'✓ ':'')+'Быстрая анимация','chip '+(S.fast?'sel':''))
const heading=x=>'<h3>'+x+'</h3>'
const options=(a,v,act,suffix='')=>'<div class="opts">'+a.map(x=>btn(act+':'+x,x+suffix,'chip '+(x===v?'sel':''))).join('')+'</div>'
function toast(t){
 let el=$('#msg')
 clearTimeout(timer);el.textContent=t;el.hidden=false;timer=setTimeout(()=>el.hidden=true,3200)
}
document.body.insertAdjacentHTML('beforeend','<dialog></dialog><div id="msg" hidden></div>')
const dialog=$('dialog')
if(tg&&auth){
 try{tg.BackButton.onClick(()=>{
  if(dialog.open){dialog.close();updateNativeBack();return}
  if(!drawer.hidden){closeDrawer();return}
  if(page!=='cases')history.back()
 })}catch{}
 dialog.addEventListener('close',updateNativeBack)
}
function modal(x){
 dialog.innerHTML='<button data-act="close" class="cross" aria-label="Закрыть">×</button>'+x
 if(!dialog.open)dialog.showModal()
 updateNativeBack()
}
function pending(id){
 try{if(id)sessionStorage.setItem('cm.pending',id);else sessionStorage.removeItem('cm.pending')}catch{}
}
async function request(op,extra={}){
 const writing=op!=='state'
 const operationId=writing?Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join(''):undefined
 const body=JSON.stringify({auth,guest,op,rev:S?.rev,operationId,knownCaseMode:rtp.cases,...extra})
 if(writing)pending(operationId)
 const send=()=>fetch('/api',{method:'POST',headers:{'Content-Type':'application/json'},body,keepalive:writing,signal:AbortSignal.timeout(15000)})
 let response
 try{response=await send()}catch(error){
  if(!writing)throw error
  response=await send() // identical ID and revision on transport failure
 }
 let r=await response.json()
 if(writing)pending(null)
 if(!response.ok)throw Error(r.error)
 S=r.state;today=r.today;username=r.name
 if(Number.isFinite(r.serverTime))serverOffset=r.serverTime-Math.floor(Date.now()/1000)
 isAdmin=r.isAdmin===true
 const adminLink=$('#admin-link');if(adminLink)adminLink.hidden=!isAdmin
 if(r.cases){C=r.cases;G=r.gifts}
 if(r.rtp)rtp=r.rtp
 if(r.caseOdds)caseOdds=r.caseOdds
 if(Number.isFinite(r.topupCooldown))topupCooldown=r.topupCooldown
 updateLiveFeed(r.live);updateOnline(r.online)
 if(r.cases)for(const card of all('.case[data-case]')){
  const entry=C.find(x=>x.key===card.dataset.case)
  if(entry?.cost)card.querySelector('.price').innerHTML=entry.category==='deposit'?'За пополнение '+coin+fmt(entry.cost):coin+fmt(entry.cost)
 }
 all('.top .amount,.drawer .amount').forEach(el=>el.textContent=fmt(S.balance))
 all('.uname').forEach(el=>el.textContent=username)
 return r.won
}
const palette=['#8292b7','#36b889','#29bfff','#a45dff','#ff9e42']

let liveDay=-1,liveLatest=-1,liveSignature=''
let lastOnlineUpdate=0
function updateOnline(count){
 if(!Number.isSafeInteger(count)||count<0)return
 lastOnlineUpdate=Date.now()
 const el=$('#online-count')
 if(el)el.textContent=count.toLocaleString('ru-RU')
}
function checkOnlineFreshness(){
 if(lastOnlineUpdate&&Date.now()-lastOnlineUpdate>15000){
  const el=$('#online-count')
  if(el)el.textContent='—'
 }
}
function updateLiveFeed(snapshot){
 if(!G||!snapshot||!Array.isArray(snapshot.recent))return
 const latest=snapshot.recent[0]?.id||0
 if(snapshot.day<liveDay||latest<liveLatest)return
 const sig=JSON.stringify([snapshot.day,snapshot.top?.id,snapshot.recent.map(x=>x.id)])
 if(sig===liveSignature)return
 liveDay=snapshot.day;liveLatest=latest;liveSignature=sig
 const box=$('.live-empty')
 if(!box)return
 function card(event,top=false){
  const v=event.model
  if(!G[v])return ''
  const title={open:'Открытие кейса',upgrade:'Успешный апгрейд',craft:'Крафт'}[event.kind]||'Виртуальный подарок'
  return '<button data-act="info:'+v+'" data-live-id="'+event.id+'" title="'+title+'" class="'+(top?'best':'event')+'" style="--tint:'+(top?'#ffcd61':palette[event.value>=2500?3:2])+'">'+pic(v)+(top?'<b>ТОП ДНЯ</b>':'')+'<span class="cash">'+coin+fmt(event.value)+'</span></button>'
 }
 if(!snapshot.recent.length){box.textContent='Пока нет событий';return}
 const previous=box.querySelector('.events')
 const oldScroll=previous?.scrollLeft||0
 box.innerHTML=(snapshot.top?card(snapshot.top,true):'')+'<div class="events">'+snapshot.recent.map(e=>card(e)).join('')+'</div>'
 const events=box.querySelector('.events');if(events&&oldScroll)events.scrollLeft=oldScroll
}
function closeDrawer(){drawer.hidden=true;document.body.classList.remove('drawer-open');$('#open-menu').setAttribute('aria-expanded','false');updateNativeBack()}
let generation=0
function navigate(p,back=false){
 generation++
 // Cancel only the presentation. Settlement belongs to the server transaction.
 if(busy?.animating){
  view.getAnimations({subtree:true}).forEach(a=>a.cancel())
  busy=false
 }
 prizes=[];limit=20;$('#msg').hidden=true
 if(page==='cases')scroll=window.scrollY
 closeDrawer();dialog.close();selected=[];shelf='bag';target=-1;n=1;page=p
 if(p==='case'&&S.lastOpen?.key===c.key&&S.lastOpen.rev===S.rev){
  prizes=Object.keys(S.lastOpen.drops);n=prizes.length
 }
 if(p!=='case'&&!titles[p])page='cases'
 if(!back)history.pushState({page,key:c?.key},'')
 render();window.scrollTo(0,page==='cases'?scroll:0)
}
function caseName(c){return c.key==='RABOTYAGIN'?'Rabotyagin':c.key==='BLACKANDWHITE'?'BLACK and WHITE':c.name}
const glyph=(name,d,size=20)=>'<svg width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-label="'+name+'" role="img"><path d="'+d+'"/></svg>'
const pointer='<svg viewBox="0 0 30 28" aria-hidden="true"><defs><linearGradient id="needleGold" x2="0" y2="1"><stop stop-color="#fff1be"/><stop offset=".58" stop-color="#ffd36c"/><stop offset="1" stop-color="#e7a839"/></linearGradient></defs><path fill="url(#needleGold)" d="M12.5 2Q15-.6 17.5 2L29 14Q31 19 26 19H21V23Q21 27 17 27H13Q9 27 9 23V19H4Q-1 19 1 14Z"/></svg>'
const bolt='<svg width="20" height="20" viewBox="0 0 24 24" aria-label="Быстрая анимация" role="img"><path fill="currentColor" d="M10 1h6.3c1.7 0 2.4 1.1 1.7 2.8L15.5 10H19c1.5 0 2.2 1.6 1.2 2.8l-9.3 10c-1.1 1.1-2.9.4-2.6-1.3L10 14H5.7c-1.6 0-2.3-1.4-1.7-2.8L7.7 3Q8.4 1 10 1"/></svg>'
const addIcon=glyph('Выбрать','M5 12h14M12 5v14',24)
const removeIcon=glyph('Убрать','M6 6l12 12M6 18 18 6',17)
const shuffleIcon=glyph('Перемешать','M3 6h2q2 0 4 3m6 7q1.5 2 3 2h3m-3-3 3 3-3 3M3 18h2q2 0 4-3l6-7q1-2 3-2h3m-3-3 3 3-3 3',17)
let prizes=[],limit=20
const rb=(act,label,cl='',off=false)=>'<button type="button" class="rb '+cl+'" data-act="'+act+'" '+(off?'disabled':'')+'>'+label+'</button>'
const badge=v=>'<span class="rcash">'+coin+fmt(v)+'</span>'
const modelOf=k=>S.bag[k]??S.lastOpen?.drops[k]
const sumOf=ks=>ks.reduce((s,k)=>s+G[modelOf(k)].value,0)
const figure=i=>'<span class="rart" style="--art:'+(giftImage(G[i])?'url('+giftImage(G[i])+')':'none')+'">'+pic(i)+'</span>'
const card=(i,act,extra='',on=false)=>'<div data-rarity="'+G[i].rarity+'" class="ritem '+(on?'rchosen':'')+'" data-index="'+i+'"><button class="rmain" aria-label="'+G[i].name+' · '+tiers[G[i].rarity]+' · '+fmt(G[i].value)+'" data-act="'+act+'">'+figure(i)+'<span>'+G[i].name+'</span>'+badge(G[i].value)+'</button>'+extra+'</div>'
const cards=items=>'<div class="rgrid">'+items.join('')+'</div>'
function inventory(){
 const ks=orderedBag()
 return '<section class="rinv"><div class="rrow">Инвентарь <small>'+ks.length+'</small>'+rb('sellall','Продать все','',!ks.length)+'</div>'+
 (ks.length?cards(ks.map(k=>card(S.bag[k],'item:'+k,rb('sell:'+k,'Продать')+rb('withdraw','Вывести','ry')))):empty())+
 '<details><summary>Фильтры</summary>'+filters()+'</details><div id="none" hidden>Ничего не найдено</div></section>'
}
function reveal(){
 const count=prizes.length
 return '<div class="rwin" data-count="'+count+'"><strong>Поздравляем'+(count>1?', всё ваше':'')+'!</strong><div>Стоимость: '+badge(sumOf(prizes))+'</div><div class="rwon" data-size="'+count+'">'+prizes.map((k,j)=>{
  const i=modelOf(k),g=G[i]
  if(g.type==='TON')return '<div style="--j:'+j+'">'+figure(i)+'<span>TON</span><strong class="credited">'+(g.value?'Зачислено':'Без начисления')+'</strong></div>'
  return '<div style="--j:'+j+'">'+figure(i)+'<span>'+(g.type==='GIFT'&&!giftImage(g)?'':g.collection||g.name)+'</span>'+rb('sell:'+k,'Продать <b>'+coin+fmt(g.value)+'</b>','rsell')+'</div>'
 }).join('')+'</div></div>'
}
const depositCase=()=>c?.category==='deposit'
const depositClaimed=()=>Boolean(S.depositClaims?.includes(c?.key))
const depositEligible=()=>!depositClaimed()&&(S.maxTopup||0)>=c.cost
const topupRemaining=()=>Math.max(0,(S.lastTopupAt||0)+topupCooldown-Math.floor(Date.now()/1000)-serverOffset)
const topupTime=()=>{const t=topupRemaining();return String(Math.floor(t/3600)).padStart(2,'0')+':'+String(Math.floor(t/60)%60).padStart(2,'0')+':'+String(t%60).padStart(2,'0')}
function depositModal(){
 return modal('<h2>Виртуальное пополнение</h2>'+money(S.balance)+hint('Без оплаты и вывода. Одно пополнение до 500 виртуальных TON каждые 3 часа.')+
 '<input id="topup-amount" inputmode="decimal" value="500" aria-label="Сумма виртуального пополнения" style="width:100%;padding:12px;border-radius:10px;border:1px solid #ffffff24;background:#0b0d1c;color:inherit;font:inherit">'+
 '<p class="hint" id="topup-clock">'+(topupRemaining()?'Следующее пополнение через '+topupTime():'Пополнение доступно')+'</p>'+
 btn('credit','Пополнить виртуальный баланс','blue',topupRemaining()>0))
}
function openingLabel(){
 if(depositCase())return depositClaimed()?'Уже открыт':depositEligible()?'Открыть бесплатно':'Пополните на '+fmt(c.cost)+' TON'
 return 'Открыть'+(n>1?' ×'+n:'')+' '+(c.cost?badge(c.cost*n):'бесплатно')
}
function caseProbability(i){
 const w=caseOdds[c.key]||c.weights
 const total=w.reduce((a,b)=>a+b,0)
 const p=c.pool.reduce((a,v,j)=>a+(v===i?w[j]:0),0)/total*100
 return p>0&&p<0.0001?'&lt;0,0001%':p.toFixed(4).replace('.',',')+'%'
}
const freeCase=()=>c.cost===0||c.category==='deposit'
function caseModeInfo(){
 const w=caseOdds[c.key]||c.weights
 const total=w.reduce((a,b)=>a+b,0)
 const expected=c.pool.reduce((a,i,j)=>a+G[i].value*w[j],0)/total
 const rows=[...new Set(c.pool)].sort(byPrice).map(i=>'<div class="odds-row"><span>'+adminEsc(G[i].name)+'</span><b>'+caseProbability(i)+'</b></div>').join('')
 return '<details class="case-odds-details"><summary>Условия и шансы · '+rtpLabels[rtp.cases]+'</summary>'+hint('Виртуальная симуляция. Средняя стоимость результата: '+fmt(expected)+' TON. Не гарантия выигрыша.')+'<div class="odds-list">'+rows+'</div></details>'
}
function casePage(){
 prizes=prizes.filter(k=>k in S.bag||G[S.lastOpen?.drops[k]]?.type==='TON')
 const sellable=prizes.filter(k=>Object.hasOwn(S.bag,k))
 const low=depositCase()?!depositEligible():S.balance<c.cost*n
 return '<article class="rcase"><div class="rhero" style="--glow:'+c.color+'">'+(prizes.length?reveal():'<img class="cover" data-key="'+c.key+'" src="assets/'+c.key+'.webp" alt="'+c.name+'">')+'</div>'+
 '<div class="rctrl">'+(prizes.length?(depositCase()?rb('again','Уже открыт','rdim',true):rb('again','Открыть ещё'))+(sellable.length?rb('sell:'+sellable.join(','),(sellable.length>1?'Продать все':'Продать подарок')+badge(sumOf(sellable)),'ry sellGroup'):rb('qty:'+n,'Готово','ry sellGroup')):
 rb('open',openingLabel(),'',low)+rb('instant','Быстрое открытие','ry',low)+(depositCase()&&!depositClaimed()&&!depositEligible()?rb('deposit','Пополнить виртуальный баланс','rdim'):''))+
 (depositCase()?hint(depositClaimed()?'Бонусный кейс уже получен':'Один раз за всё время после одного пополнения на '+fmt(c.cost)+' TON или больше.'):'<div class="rqty">'+[1,2,3,4,5].map(x=>rb('qty:'+x,'×'+x,x===n?'':'rdim')).join('')+'</div>')+'</div></article>'+
 caseModeInfo()+(freeCase()?hint('Награды — виртуальные TON. Подарки в каталоге показаны для ознакомления.'): '')+'<div class="rhead">Содержимое <small>'+new Set(c.pool).size+'</small></div>'+cards([...new Set(c.pool)].sort(byPrice).map(i=>card(i,'info:'+i,freeCase()&&G[i].type!=='TON'?'<small class="rtp-odds">Для просмотра</small>':'')))
}
const pause=ms=>new Promise(r=>setTimeout(r,ms))
// Vertical tracks. Position expressed in pitches remaining before the centreline.
async function spin(ids,fast=false,epoch=generation){
 const hero=$('.rhero'),scale=matchMedia('(prefers-reduced-motion: reduce)').matches ? .06 : (fast||S.fast ? .24 : 1)
 all('.rctrl button').forEach(el=>el.disabled=true)
 const lanes=ids.map((k,j)=>{
  const lane=document.createElement('div')
  lane.className='rlane'
  const pool=c.pool.filter(i=>(!freeCase()||G[i].type==='TON')&&(giftImage(G[i])||G[i].type==='TON'))
  if(!pool.length)pool.push(...c.pool.filter(i=>!freeCase()||G[i].type==='TON'))
  lane.innerHTML='<div class="rbelt">'+Array.from({length:23},(_,p)=>'<div class="rcell">'+pic(p===20?modelOf(k):pool[(p+7*j)%pool.length])+'</div>').join('')+'</div><i></i>'
  return lane
 })
 const rotor=document.createElement('div')
 rotor.className='rspin'
 rotor.dataset.count=ids.length
 rotor.append(...lanes)
 // Decode shared local textures before movement instead of loading mid-spin.
 const seen=new Map()
 for(const img of rotor.querySelectorAll('img')){
  img.loading='eager'
  if(!seen.has(img.src))seen.set(img.src,img.decode().catch(()=>{}))
 }
 await Promise.race([Promise.all(seen.values()),pause(400)])
 if(epoch!==generation)return
 const spinner=$('.rctrl [aria-busy]')
 if(spinner){
  spinner.removeAttribute('aria-busy')
  spinner.innerHTML=spinner.dataset.act==='instant'?'Быстрое открытие':openingLabel()
 }
 hero.replaceChildren(rotor)
 await Promise.all(lanes.map(async(lane,j)=>{
  const belt=lane.firstChild
  const winner=belt.children[20]
  // 19 pitches. Match velocity at the join and reach zero at the centre.
  const motion=belt.animate([
   {transform:'translate3d(0,-100%,0)',offset:0,easing:'cubic-bezier(.33,.22,.67,.56)'},
   {transform:'translate3d(0,-268%,0)',offset:.035,easing:'cubic-bezier(.28,.99,.57,1)'},
   {transform:'translate3d(0,-2000%,0)',offset:1}
  ],{duration:(3450+j*380)*scale,fill:'forwards'})
  await motion.finished
  if(epoch!==generation)return
  winner.classList.add('rstop')
  lane.classList.add('rland')
 }))
 await pause(58*scale)
}

function friends(){
 const el=$('#bonus-page .bonus-card').cloneNode(true)
 el.querySelector('.stats-grid b').textContent=S.friends
 el.querySelector('.withdraw').textContent='Вывод недоступен'
 el.querySelector('.earnings b').textContent='0,00'
 el.querySelector('.action-row').innerHTML=btn('friend','Добавить друга','blue',S.friends>=3)
 el.querySelector('p').textContent='Локальный пример. Сообщения и приглашения не отправляются.'
 return el.outerHTML+['Алиса','Марк','Мира'].slice(0,S.friends).map(x=>'<div class="entry">'+x+'<small>Присоединился</small></div>').join('')
}
function promo(){
 const el=$('#bonus-page .promo-card').cloneNode(true)
 el.querySelector('p').textContent='Введите промокод, чтобы получить виртуальный баланс или подарки.'
 el.querySelector('.action-row').outerHTML='<input id="code" maxlength="24" placeholder="Введите код" aria-label="Промокод">'+btn('promo','Активировать','blue')
 return el.outerHTML
}
function tasks(){
 const el=$('#bonus-page .tasks').cloneNode(true)
 el.querySelectorAll('.task-row').forEach((row,j)=>{
  const k=j?'sales':'opens'
  row.querySelector('b').textContent=j?'Продать подарок':'Открыть кейс'
  row.querySelector('.task-info span').innerHTML='+2,00 '+coin
  row.querySelector('.done').outerHTML=btn(k,S.claimed.includes(k)?'Готово':'Забрать','chip',!S[k]||S.claimed.includes(k))
 })
 return el.outerHTML
}
let shelf='bag'


function filters(){
 return '<div class="filters"><input type="search" id="search" placeholder="Поиск модели" aria-label="Поиск"><select id="sort" aria-label="Сортировка"><option value="default">По умолчанию</option><option value="up">Сначала дешевле</option><option value="down">Сначала дороже</option><option value="az">По названию</option></select><select id="tier" aria-label="Редкость"><option value="">Любая редкость</option>'+tiers.map((x,r)=>'<option value="'+r+'">'+x+'</option>').join('')+'</select><label><input id="pictured" type="checkbox">С изображением</label></div>'
}
function listing(mode){
 const choices=mode==='target'||mode==='catalog'
 const items=choices?G.map((g,i)=>[i,i]):keys().map(k=>[k,S.bag[k]])
 items.sort((a,b)=>byPrice(a[1],b[1]))
 const floor=mode==='target'&&selected.length?G[S.bag[selected[0]]].value:-1
 const list=items.filter(([k,i])=>mode!=='target'||(G[i].type==='GIFT'&&(floor<0||upgradeEligible(floor,G[i].value))))
 const act=({target:'target',catalog:'info',inventory:'item',bag:'pick'})[mode]
 const rows=list.map(([k,i])=>tile(i,act+':'+k,'',mode==='target'?target===i:selected.includes(k)))
 return '<div class="shelf">'+filters()+grid(rows)+'<p id="none" '+(rows.length?'hidden':'')+'>Подходящих предметов нет</p></div>'
}
function filterItems(){
 const box=$('.rstock .rgrid,.rinv .rgrid')||$('.filters')?.parentNode.querySelector('.grid')
 if(!box)return
 const q=$('#search').value.toLowerCase().trim(),r=$('#tier').value,sort=$('#sort').value
 const list=[...box.children]
 const item=el=>G[+el.dataset.index]
 let count=0
 for(const [j,el] of list.entries()){
  el.dataset.order??=j
  const g=item(el)
  el.hidden=($("#pictured").checked&&!giftImage(g))||!g.name.toLowerCase().includes(q)||(r!==''&&g.rarity!==+r)
  if(!el.hidden)count++
 }
 $('#none').hidden=!!count
 if(box.dataset.sort===sort)return
 box.dataset.sort=sort
 list.sort((a,b)=>sort==='az'?item(a).name.localeCompare(item(b).name):sort==='up'?item(a).value-item(b).value:sort==='down'?item(b).value-item(a).value:+a.dataset.order- +b.dataset.order)
 box.replaceChildren(...list)
}
function profile(){
 const k=keys()
 return '<section class="identity"><div class="portrait"></div><h2 class="uname"></h2><small class="simnote">Независимая симуляция · без реальных платежей</small>'+money(S.balance)+'<div class="figures">'+[[S.opens,'Открытия'],[S.upgrades||0,'Апгрейды'],[S.points,'Очки']].map(([v,t])=>'<div><strong>'+v+'</strong>'+t+'</div>').join('')+'</div></section>'+
 inventory()+go('inventory','Все подарки')+
 '<div class="actions">'+['history','catalog','bonus'].map(p=>go(p)).join('')+'</div>'+quick()
}
function giftMenu(k){
 const i=S.bag[k],g=G[i]
 modal('<div class="won">'+tile(i)+'</div>'+hint(tiers[g.rarity]+' · '+g.id.slice(0,8).toUpperCase())+
 btn('use:'+k,'В апгрейд')+btn('combine:'+k,'В крафт','violet')+btn('sell:'+k,'Продать за '+money(g.value),'soft'))
}
function choose(k){
 selected=[k];if(target<0||!upgradeEligible(G[S.bag[k]].value,G[target]?.value))target=-1;shelf='bag';limit=20
}
function desired(){
 const v=G[S.bag[selected[0]]]?.value||0
 return G.map((_,i)=>i).filter(i=>G[i].type==='GIFT'&&(!v||upgradeEligible(v,G[i].value))).sort(byPrice)
}
// Exact integer threshold mirrored by main.upgrade_bp and checked by the server.
function baseUpgradeBp(value,goal){
 if(!value||!(goal>value))return 0
 return 95*value>=goal ? 100*Math.floor((190*value+goal)/(2*goal)) : Math.max(1,Math.floor((19000*value+goal)/(2*goal)))
}
function upgradeEligible(value,goal){
 const bp=baseUpgradeBp(value,goal)
 return bp>=1900&&bp<=7500
}
function upgradeBp(value,goal){
 const base=baseUpgradeBp(value,goal),span=5600
 if(base<1900||base>7500)return 0
 if(rtp.upgrades==='low')return 1900+Math.floor(((base-1900)**2+span/2)/span)
 if(rtp.upgrades==='high')return 7500-Math.floor(((7500-base)**2+span/2)/span)
 return base
}
function upgrade(){
 const src=S.bag[selected[0]],v=G[src]?.value||0
 if(v&&target>=0&&!upgradeEligible(v,G[target]?.value))target=-1
 const bp=upgradeBp(v,G[target]?.value),pct=bp/100
 const left=shelf==='bag',list=left?orderedBag():desired()
 const slot=(i,which)=>'<div class="rslot '+(G[i]?'rfilled':'')+'">'+
 (G[i]?rb('clear:'+which,removeIcon,'rclear')+'<button data-act="slot:'+which+'">'+figure(i)+'<span>'+G[i].name+'</span>'+badge(G[i].value)+'</button>':
 '<button data-act="slot:'+which+'"><b>'+addIcon+'</b>Выберите подарок<br>из инвентаря'+(which==='target'?'<br>сервиса':'')+'</button>')+'</div>'
 const tag=left?'Ваш инвентарь':'Желаемый подарок'
 return '<details class="case-odds-details"><summary>Условия апгрейда · '+rtpLabels[rtp.upgrades]+'</summary>'+hint('Виртуальная симуляция. Показанный шанс действует на эту попытку.')+'</details><section class="rmachine"><div class="rring" data-bp="'+bp+'" data-pct="'+pct+'" style="--pct:'+pct+'%"><div class="rneedle">'+pointer+'</div><div class="rlabel">'+String(pct).replace('.',',')+'<small>%</small><span>ШАНС</span></div></div>'+
 '<div class="rplay">'+rb('play','Начать апгрейд','',!bp)+rb('fast',bolt,S.fast?'ry':'rdim')+'</div></section>'+
 '<div class="rslots">'+slot(src,'bag')+slot(target,'target')+'</div>'+
 '<div class="rtabs">'+['bag','target'].map((k,j)=>rb('shelf:'+k,j?'Желаемый подарок':'Ваш инвентарь',shelf===k?'ractive':'rdim')).join('')+'</div>'+
 '<section class="rstock"><div class="rrow">'+tag+'<small>'+Math.min(limit,list.length)+'</small></div>'+
 (left?'':'<div class="rmults">'+[2,3,5].map(x=>rb('factor:'+x,'×'+x,'rdim',!v)).join('')+rb('factor:mix',shuffleIcon,'rdim',!v)+'</div>')+
 (list.length?cards(list.slice(0,limit).map(k=>card(left?S.bag[k]:k,(left?'pick:':'target:')+k,'',left?selected.includes(k):target===k))):left?empty():hint('Нет подарков с базовым шансом от 19% до 75%'))+
 (list.length>limit?rb('more','Показать ещё','rdim'):'')+
 '<details><summary>Фильтры</summary>'+filters()+'</details><div id="none" hidden>Ничего не найдено</div></section>'
}
async function rotateUpgrade(win,epoch=generation){
 const ring=$('.rring'),play=$('.rplay button')
 // The angle is the actual server ticket; the half-step avoids an exact boundary.
 const end=(S.lastUpgrade.ticket+.5)*.036
 const machine=$('.rmachine')
 machine.classList.add('rolling')
 $('.rplay button:last-child').disabled=true
 const fast=S.fast,ms=matchMedia('(prefers-reduced-motion: reduce)').matches?120:fast?950:1850
 play.removeAttribute('aria-busy');play.disabled=true;play.textContent='Крутим...'
 $('.rlabel span').textContent='КРУТИМ...'
 // One continuous compositor curve. Keep the pointer visible at rest before revealing.
 const turns=fast?360:720
 await $('.rneedle').animate([{transform:'rotate(0deg)'},{transform:'rotate('+(turns+end)+'deg)'}],
  {duration:ms,easing:fast?'cubic-bezier(.16,.88,.25,1)':'cubic-bezier(.14,.86,.27,1)',fill:'forwards'}).finished
 await pause(110)
 if(epoch!==generation)return
 machine.classList.remove('rolling')
 ring.classList.add(win?'rok':'rfail')
 play.textContent=win?'Апгрейд успешно выполнен':'Не повезло'
 $('.rlabel').innerHTML=win?'<b>'+glyph('Успех','M5 12l5 5L20 7',25)+'</b>Апгрейд успешно<br>выполнен':'<b>'+glyph('Неудача','M4 4l16 16M20 4 4 20',25)+'</b>Неудача,<br>попробуйте ещё раз'
 $('.rslot').classList.remove('rfilled');$('.rslot').innerHTML='<button><b>'+addIcon+'</b>Выберите подарок<br>из инвентаря</button>'
 $('.rslot').querySelector('button').disabled=true
 await pause(1550)
}

function game(){
 if(page==='upgrade')return upgrade()
 if(!keys().length)return empty()
 const total=selected.reduce((a,k)=>a+G[S.bag[k]].value,0)
 const valid=selected.length===3
 const result=G.reduce((a,b)=>Math.abs(a.value-total)<=Math.abs(b.value-total)?a:b)
 const slots=Array.from({length:3},(_,j)=>selected[j]?pic(S.bag[selected[j]]):'<span>+</span>').join('')
 return panel('<div class="stage">'+slots+'<b>›</b>'+(valid?pic(G.indexOf(result)):'<span>?</span>')+'</div>'+heading(valid?'Результат · '+result.name:'Выберите три подарка')+btn('play','Создать','blue',!valid))+heading('Инвентарь')+listing('bag')
}
const adminEsc=v=>String(v??'').replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]))
async function adminRequest(op,extra={}){
 const response=await fetch('/api/admin',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({auth,guest,op,telegramId:op==='find'?adminId:adminPlayer?.telegramId,rev:adminPlayer?.rev,...extra}),signal:AbortSignal.timeout(15000)})
 const result=await response.json()
 if(!response.ok){
  if(response.status===403){isAdmin=false;$('#admin-link').hidden=true}
  throw Error(result.error||'Ошибка запроса')
 }
 return result
}
function rtpFields(settings,scope){
 return ['cases','upgrades'].map(k=>{
  const label=k==='cases'?'Кейсы':'Апгрейды'
  const modes=scope==='individual'?['inherit','low','medium','high']:['low','medium','high']
  const active=settings[k]||(scope==='individual'?'inherit':'medium')
  return panel(heading(label)+hint('Текущий режим: '+rtpLabels[active])+modes.map(m=>btn('adminrtp:'+k+'-'+m,rtpLabels[m],m===active?'blue':'soft',m===active)).join(''))
 }).join('')
}
function promoAdminBody(){
 const models=G.map((g,i)=>i).sort(byPrice).filter(i=>G[i].type==='GIFT').map(i=>'<option value="'+i+'">'+adminEsc(G[i].name)+' · '+fmt(G[i].value)+'</option>').join('')
 const rows=adminPromos.map(p=>panel('<strong>'+adminEsc(p.code)+'</strong>'+hint('Награда: '+(p.amount?fmt(p.amount)+' виртуальных TON':'')+(p.amount&&p.quantity?' + ':'')+(p.quantity?adminEsc(G[p.model]?.name||'Подарок')+' × '+p.quantity:''))+hint('Активации: '+p.uses+' / '+(p.maxUses||'∞')+' · '+(p.active?'Активен':'Отключён'))+btn('adminpromotoggle:'+p.code,p.active?'Отключить':'Включить','soft'))).join('')
 return panel(heading('Создать промокод')+'<label for="ap-code">Название кода</label><input id="ap-code" maxlength="24" placeholder="Например, BONUS2026" autocomplete="off">'+
 '<label for="ap-amount">Виртуальные TON (0 — без валюты)</label><input id="ap-amount" inputmode="decimal" value="0">'+
 '<label for="ap-model">Виртуальный подарок</label><select id="ap-model"><option value="">Без подарка</option>'+models+'</select>'+
 '<label for="ap-quantity">Количество подарков (1–20)</label><input id="ap-quantity" inputmode="numeric" value="1">'+
 '<label for="ap-limit">Общий лимит активаций (0 — без лимита)</label><input id="ap-limit" inputmode="numeric" value="0">'+hint('Каждый пользователь может активировать конкретный код только один раз.')+btn('adminpromocreate','Создать'))+heading('Промокоды · '+adminPromos.length)+(rows||hint('Промокодов нет'))
}
function adminBody(){
 if(!isAdmin)return hint('Нет доступа')
 const tabsHtml='<div class="admin-tabs">'+[['users','Пользователи'],['individual','Индивидуальное RTP'],['global','Общее RTP'],['promos','Промокоды']].map(([k,label])=>btn('admintab:'+k,label,adminTab===k?'blue':'soft')).join('')+'</div>'
 const lookup=panel(heading('Поиск пользователя')+'<label for="admin-id">Telegram ID</label><input id="admin-id" inputmode="numeric" autocomplete="off" placeholder="Например, 123456789" value="'+adminEsc(adminId)+'">'+btn('adminfind','Найти'))
 if(adminTab==='promos')return '<div class="admin-panel">'+tabsHtml+promoAdminBody()+'</div>'
 if(adminTab==='individual'){
  const p=adminPlayer
  return '<div class="admin-panel">'+tabsHtml+lookup+(p?panel('<strong>ID '+adminEsc(p.telegramId)+'</strong>'+hint('Действует сейчас: кейсы — '+rtpLabels[p.rtp.cases]+', апгрейды — '+rtpLabels[p.rtp.upgrades]))+rtpFields(p.rtpOverride||{},'individual'):hint('Найдите пользователя по Telegram ID.'))+hint('Только виртуальная симуляция. Игрок видит действующий режим и шансы.')+'</div>'
 }
 if(adminTab==='global'){
  return '<div class="admin-panel">'+tabsHtml+hint('Настройки по умолчанию для всех игроков без индивидуального переопределения.')+(adminGlobal?rtpFields(adminGlobal,'global'):btn('adminloadglobal','Загрузить настройки'))+hint('Только виртуальная симуляция. Высокое не гарантирует выигрыш.')+'</div>'
 }
 const p=adminPlayer
 const modelOptions=G.map((g,i)=>i).sort(byPrice).map(i=>G[i].type==='GIFT'?'<option value="'+i+'">'+adminEsc(G[i].name)+' · '+fmt(G[i].value)+'</option>':'').join('')
 const items=p?Object.entries(p.bag).sort((a,b)=>byPrice(a[1],b[1])).map(([k,i])=>{
  const g=G[i];if(!g)return ''
  return '<div class="admin-item">'+(giftImage(g)?'<img loading="lazy" src="'+adminEsc(giftImage(g))+'" alt="">':'')+'<div><strong>'+adminEsc(g.name)+'</strong><small>'+fmt(g.value)+'</small></div>'+btn('adminremove:'+k,'Удалить','soft')+'</div>'
 }).join(''):''
 return '<div class="admin-panel">'+tabsHtml+lookup+
 (p?panel('<div class="admin-target"><strong>ID '+adminEsc(p.telegramId)+'</strong><small>Виртуальные средства и предметы</small></div>'+heading('Баланс')+'<div class="admin-balance">'+money(p.balance)+'</div><label for="admin-amount">Сумма в единицах баланса</label><input id="admin-amount" inputmode="decimal" placeholder="0,00"><div class="admin-actions">'+btn('adminadd','Выдать')+btn('adminsubtract','Списать','soft')+'</div>'+btn('adminclear','Обнулить баланс','soft'))+
 panel(heading('Выдать подарок')+'<label for="admin-model">Модель из каталога</label><input id="admin-filter" placeholder="Поиск по названию" autocomplete="off"><select id="admin-model" aria-label="Модель подарка">'+modelOptions+'</select>'+btn('admingift','Выдать подарок'))+
 panel(heading('Инвентарь · '+Object.keys(p.bag).length)+btn('adminclearall','Удалить все подарки','soft',!Object.keys(p.bag).length)+(items||hint('Подарков нет'))):hint('Введите ID пользователя, который уже открыл Mini App.'))+'</div>'
}
async function runAdmin(a,arg){
 if(!isAdmin)throw Error('Нет доступа')
 if(a==='admintab'){
  if(!['users','individual','global','promos'].includes(arg))return
  adminTab=arg
  if(arg==='global')adminGlobal=(await adminRequest('rtp_global_get')).globalRtp
  if(arg==='promos')adminPromos=(await adminRequest('promo_list')).promos
  if(page==='admin')render()
  return
 }
 if(a==='adminpromocreate'){
  const code=$('#ap-code').value.trim().toUpperCase()
  if(!/^[A-Z0-9_-]{1,24}$/.test(code))throw Error('Введите код: латинские буквы, цифры, дефис или подчёркивание')
  const raw=$('#ap-amount').value.trim().replace(',','.')
  const modelRaw=$('#ap-model').value
  const q=$('#ap-quantity').value.trim(),l=$('#ap-limit').value.trim()
  if(!/^\d{1,8}(?:\.\d{1,2})?$/.test(raw)||!/^\d{1,7}$/.test(l)||(modelRaw!==''&&!/^\d{1,2}$/.test(q)))throw Error('Проверьте сумму, количество и лимит')
  const [whole,fraction='']=raw.split('.')
  const amount=Number(whole)*100+Number(fraction.padEnd(2,'0'))
  const model=modelRaw===''?null:Number(modelRaw),quantity=model===null?0:Number(q),maxUses=Number(l)
  if(amount===0&&quantity===0)throw Error('Укажите награду')
  adminPromos=(await adminRequest('promo_create',{code,amount,model,quantity,maxUses})).promos
  if(page==='admin'){render();toast('Промокод создан')}
  return
 }
 if(a==='adminpromotoggle'){
  const p=adminPromos.find(x=>x.code===arg)
  if(!p)return
  adminPromos=(await adminRequest('promo_toggle',{code:p.code,active:!p.active})).promos
  if(page==='admin'){render();toast('Статус изменён')}
  return
 }
 if(a==='adminloadglobal'){
  adminGlobal=(await adminRequest('rtp_global_get')).globalRtp
  if(page==='admin')render()
  return
 }
 if(a==='adminrtp'){
  const [kind,mode]=arg.split('-')
  if(!['cases','upgrades'].includes(kind)||!Object.hasOwn(rtpLabels,mode))return
  const label=(kind==='cases'?'Кейсы':'Апгрейды')+' · '+rtpLabels[mode]
  if(adminTab==='global'){
   if(!adminGlobal||mode==='inherit')return
   if(!window.confirm('Изменить общий режим: '+label+'?'))return
   adminGlobal=(await adminRequest('rtp_global_set',{kind,mode,previous:adminGlobal[kind]})).globalRtp
  }else if(adminTab==='individual'&&adminPlayer){
   if(!window.confirm('Изменить режим для '+adminPlayer.telegramId+': '+label+'?'))return
   adminPlayer=await adminRequest('rtp_individual',{kind,mode})
  }else return
  await request('state')
  if(page==='admin'){render();toast('Режим сохранён')}
  return
 }
 if(a==='adminfind'){
  adminId=$('#admin-id').value.trim()
  adminPlayer=null
  try{adminPlayer=await adminRequest('find')}finally{if(page==='admin')render()}
  return
 }
 if(!adminPlayer)throw Error('Сначала найдите пользователя')
 let op,extra={}
 if(a==='adminadd'||a==='adminsubtract'){
  const raw=$('#admin-amount').value.trim().replace(',','.')
  if(!/^\d{1,8}(?:\.\d{1,2})?$/.test(raw))throw Error('Введите корректную сумму')
  const [whole,fraction='']=raw.split('.')
  extra.amount=Number(whole)*100+Number(fraction.padEnd(2,'0'))
  if(extra.amount<=0)throw Error('Введите сумму больше нуля')
  op=a==='adminadd'?'add_balance':'subtract_balance'
 }else if(a==='adminclear'){op='clear_balance'}
 else if(a==='admingift'){
  const raw=$('#admin-model').value
  if(raw==='')throw Error('Выберите подарок')
  extra.model=Number(raw);op='add_gift'
 }else if(a==='adminremove'){extra.item=arg;op='remove_gift'}
 else if(a==='adminclearall'){op='clear_gifts'}
 else throw Error('Неизвестная операция')
 const label={add_balance:'Выдать '+fmt(extra.amount),subtract_balance:'Списать '+fmt(extra.amount),clear_balance:'Обнулить баланс',add_gift:'Выдать подарок',remove_gift:'Удалить подарок',clear_gifts:'Безвозвратно удалить все '+Object.keys(adminPlayer.bag).length+' подарков без компенсации'}[op]
 if(!window.confirm(label+' пользователю '+adminPlayer.telegramId+'?'))return
 try{
  adminPlayer=await adminRequest(op,extra)
  await request('state')
  if(page==='admin'){render();toast('Изменения сохранены')}
 }catch(e){
  adminPlayer=null
  throw e
 }
}
document.head.insertAdjacentHTML('beforeend','<style>.admin-panel .bonus-card{padding:16px;display:grid;gap:12px}.admin-panel .bonus-card h3{margin:0}.admin-panel label,.admin-panel small{font-size:12px;color:#9aa4c8;display:block}.admin-panel input,.admin-panel select{width:100%;min-width:0;background:#0b0d1c;border:1px solid #ffffff24;border-radius:10px;padding:12px;color:#f7f9ff;font:inherit;font-size:14px}.admin-panel .btn{width:100%;margin:0}.admin-actions{display:grid;grid-template-columns:1fr 1fr;gap:8px}.admin-balance{font-size:24px;font-weight:700}.admin-target{display:grid;gap:4px;padding-bottom:10px;border-bottom:1px solid #ffffff15}.admin-item{display:flex;align-items:center;gap:8px;border-top:1px solid #ffffff15;padding-top:10px}.admin-item img{width:46px;height:46px;object-fit:contain;flex:none}.admin-item div{min-width:0;flex:1;overflow-wrap:anywhere;font-size:12px}.admin-item .btn{width:auto;flex:none;font-size:11px;padding:8px}.admin-panel .hint{margin:0}.admin-tabs{display:grid;grid-template-columns:1fr;gap:7px;margin-bottom:12px}.rtp-notice{margin:10px 0;padding:9px 12px;border:1px solid #ffffff18;border-radius:12px;background:#111428}.rtp-notice .hint{margin:3px 0;font-size:12px}.rtp-odds{font-size:11px;color:#aab8d9;text-align:center}</style>')
document.addEventListener('input',e=>{
 if(e.target.id!=='admin-filter')return
 const q=e.target.value.trim().toLocaleLowerCase()
 const select=$('#admin-model')
 select.replaceChildren()
 G.map((g,i)=>i).sort(byPrice).forEach(i=>{
  const g=G[i]
  if(g.type==='GIFT'&&g.name.toLocaleLowerCase().includes(q)){
   const opt=document.createElement('option');opt.value=String(i);opt.textContent=g.name+' · '+fmt(g.value);select.append(opt)
  }
 })
})
function body(){
 switch(page){
 case 'admin':return adminBody()
 case 'case':return casePage()
 case 'profile':return profile()
 case 'inventory':return inventory()
 case 'catalog':return credits+listing('catalog')
 case 'history':return S.log.length?S.log.map(([t,x,v])=>'<div class="entry"><div>'+x+'<small>'+new Date(t*1000).toLocaleString('ru')+'</small></div><b>'+(v>0?'+':'')+fmt(v)+'</b></div>').join(''):hint('Операций пока нет')
 case 'bonus':return panel(heading('Ежедневный бонус')+hint('Обновляется в 00:00 UTC')+btn('daily',S.day===today?'Уже получен':'Получить '+money(500),'blue',S.day===today))+go('friends')+go('promo')+go('tasks')
 case 'friends':return friends()
 case 'promo':return promo()
 case 'tasks':return tasks()
 default:return game()
 }
}
function render(){
 updateNativeBack()
 document.body.classList.toggle('recorded',['case','upgrade','inventory'].includes(page))
 view.dataset.page=page;view.classList.toggle('detail',page==='case');home.hidden=page!=='cases';view.hidden=!home.hidden
 all('.tab').forEach((el,i)=>el.classList.toggle('active',tabs[i]===page||i===0&&page==='case'))
 if(!home.hidden){view.replaceChildren();return}
 view.innerHTML='<div class="title"><button data-act="back" aria-label="Назад">‹</button><h2>'+(page==='case'?caseName(c):titles[page])+'</h2></div>'+body()
 
 if(page==='upgrade'||page==='case')$('.title button').innerHTML=glyph('Назад','M15 5l-7 7 7 7',18)
 all('.uname').forEach(el=>el.textContent=username)
 if($('.portrait'))$('.portrait').textContent=username.slice(0,1).toUpperCase()

}
const reduced=()=>S.fast||matchMedia('(prefers-reduced-motion: reduce)').matches
function result(ids){
 const v=ids.reduce((a,k)=>a+G[S.bag[k]].value,0)
 const cards=ids.map((k,j)=>'<div style="--j:'+j+'">'+tile(S.bag[k])+(ids.length>1?btn('sell:'+k,'Продать','sell-one'):'')+'</div>').join('')
 modal('<h2>Поздравляем!</h2><div class="won prizes">'+cards+'</div>'+hint('Сохранено в инвентаре')+'<div class="after">'+btn('sell:'+ids.join(','),(ids.length>1?'Продать всё ':'Продать ')+money(v),'soft sell-all')+'</div>'+btn('close','Оставить','keep'))
}
function enable(el,act){
 el.dataset.act=act;el.tabIndex=0;el.setAttribute('role','button')
}
all('.case').forEach(el=>enable(el,'case:'+el.dataset.case))
all('.tab').forEach((el,i)=>enable(el,'go:'+tabs[i]))
all('.avatar').forEach(el=>enable(el,'go:profile'));enable($('.plus'),'deposit')
enable($('.balance'),'deposit')
enable($('#open-menu'),'menu')
all('[data-page]').forEach(el=>enable(el,'go:'+el.dataset.page))
all('[data-close]').forEach(el=>el.dataset.act='hide')
$('.drawer-links').insertAdjacentHTML('beforeend',go('promo'))
$('.drawer-links').insertAdjacentHTML('beforeend','<button id="admin-link" hidden class="drawer-link" data-act="go:admin" type="button"><i class="side-icon teal">'+glyph('Админ-панель','M12 22s8-4 8-11V5l-8-3-8 3v6c0 7 8 11 8 11Z M9 12l2 2 4-4')+'</i><span>Админ-панель</span><b>›</b></button>')
document.addEventListener('keydown',e=>{
 if(e.key==='Escape')closeDrawer()
 if(e.key==='Enter'&&e.target.matches('[role=button]:not(button)'))e.target.click()
})
document.addEventListener('input',e=>{
 if(!e.target.closest('.filters'))return
 if($('.rstock')&&limit<G.length+keys().length){
  limit=G.length+keys().length
  const holder=document.createElement('div')
  holder.innerHTML=upgrade()
  if($('.rstock .rgrid'))$('.rstock .rgrid').replaceWith(holder.querySelector('.rgrid'))
  $('.rstock [data-act="more"]')?.remove()
 }
 filterItems()
})
window.addEventListener('popstate',e=>{
 const state=e.state||{page:'cases'}
 c=C?.find(x=>x.key===state.key)
 if(S)navigate(state.page,true)
})
async function run(action){
 const [a,arg]=action.split(':')
 if(a.startsWith('admin'))return runAdmin(a,arg)
 switch(a){
 case 'menu':drawer.hidden=false;document.body.classList.add('drawer-open');$('#open-menu').setAttribute('aria-expanded','true');updateNativeBack();return
 case 'hide':return closeDrawer()
 case 'close':
  return dialog.close()
 case 'go':if(arg==='admin'&&!isAdmin)return toast('Нет доступа');return navigate(arg)
 case 'back':return history.back()
 case 'case':c=C.find(x=>x.key===arg);return navigate('case')
 case 'deposit':return depositModal()
 case 'info':return modal('<div class="won">'+tile(+arg)+'</div>'+hint(tiers[G[+arg].rarity])+btn('close','Понятно'))
 case 'item':return giftMenu(arg)
 case 'use':if(!G[S.bag[arg]].value)return toast('Выберите подарок с ненулевой ценой');navigate('upgrade');choose(arg);return render()
 case 'combine':navigate('craft');selected=[arg];return render()
 case 'withdraw':return toast('Вывод недоступен')
 case 'sellall':return modal('<h2>Продать все подарки?</h2>'+badge(sumOf(keys()))+btn('allconfirmed','Продать все')+btn('close','Отмена','soft'))
 case 'allconfirmed':
  for(const slice=keys();slice.length;)await request('sell',{ids:slice.splice(0,100)})
  dialog.close();return render()
 case 'again':if(depositCase())return toast('Бонусный кейс можно открыть один раз');if(S.balance<c.cost*n)return toast('Недостаточно виртуальных GRAM');prizes=[];render();return run('open')
 case 'qty':if(depositCase()&&+arg!==1)return;prizes=[];n=+arg;return render()
 case 'more':limit+=20;return render()
 case 'clear':
  if(arg==='bag'){selected=[];target=-1}else target=-1
  shelf=arg;return render()
 case 'slot':
 case 'shelf':
  shelf=arg;limit=20;render()
  if(a==='slot')$('.rtabs').scrollIntoView({block:'center',behavior:'smooth'})
  return
 case 'pick':
  if(page==='upgrade'&&!G[S.bag[arg]].value)return toast('Выберите подарок с ненулевой ценой')
  if(selected.includes(arg)){selected=selected.filter(k=>k!==arg);target=-1}
  else if(page==='upgrade')choose(arg)
  else if(selected.length<3)selected.push(arg)
  else return toast('Уже выбрано три подарка')
  render();if(selected.length===3)window.scrollTo(0,0);return
 case 'factor':{
  const list=desired(),v=G[S.bag[selected[0]]].value
  if(!list.length)return
  target=arg==='mix'?list[(list.indexOf(target)+7)%list.length]:list.reduce((i,j)=>Math.abs(G[i].value-v*arg)<Math.abs(G[j].value-v*arg)?i:j)
  render();return window.scrollTo({top:0,behavior:'smooth'})
 }
 case 'target':
  if(!G[+arg]||G[+arg].type!=='GIFT')return
  if(selected.length&&!upgradeEligible(G[S.bag[selected[0]]]?.value,G[+arg].value))return toast('Допустимый базовый шанс: 19–75%')
  target=+arg;render()
  if(selected.length)window.scrollTo({top:0,behavior:'smooth'})
  else {shelf='bag';render();toast('Выберите подарок из инвентаря')}
  return
 }

 const op=a==='play'?page:a==='instant'?'open':a
 const remaining=a==='sell'&&dialog.open&&$('.prizes')?all('.prizes .sell-one').map(el=>el.dataset.act.split(':')[1]).filter(k=>!arg.split(',').includes(k)):[]
 let creditPayload={}
 if(op==='credit'){
  const raw=$('#topup-amount').value.trim().replace(',','.')
  if(!/^\d{1,3}(?:\.\d{1,2})?$/.test(raw))throw Error('Введите сумму от 0,01 до 500 TON')
  const [whole,fraction='']=raw.split('.')
  const amount=Number(whole)*100+Number(fraction.padEnd(2,'0'))
  if(amount<1||amount>50000)throw Error('Максимум 500 TON')
  if(topupRemaining())throw Error('Следующее пополнение через '+topupTime())
  creditPayload={amount}
 }
 const payload=op==='credit'?creditPayload:op==='open'?{n,key:c.key,rtpMode:rtp.cases}:a==='play'?{ids:selected,target,...(op==='upgrade'?{chanceBp:+$('.rring').dataset.bp,rtpMode:rtp.upgrades}:{})}:a==='sell'?{ids:arg.split(',')}:a==='promo'?{code:$('#code').value}:{}
 if(op==='upgrade'||op==='open'){
  const control=op==='upgrade'?$('.rplay button'):$('.rctrl [data-act="'+a+'"]')
  if(control){control.disabled=true;control.setAttribute('aria-busy','true');control.innerHTML='<i class="rwait" aria-label="Загрузка"></i>'}
 }
 const epoch=generation
 const ids=await request(op,payload)
 if(epoch!==generation){render();return}
 if(op==='open'||op==='upgrade')busy.animating=true
 dialog.close()
 if(op==='fast'){render();return}
 if(op==='open'){
  await spin(ids,a==='instant')
  if(epoch!==generation)return
  prizes=ids;render()
  const sale=$('.sellGroup').getBoundingClientRect(),bottom=$('.nav').getBoundingClientRect().top
  if(sale.bottom>bottom-6)window.scrollBy({top:sale.bottom-bottom+10,behavior:reduced()?'instant':'smooth'})
  return
 }
 if(op==='upgrade'){
  await rotateUpgrade(ids.length>0)
  if(epoch!==generation)return
  selected=[];shelf='bag';target=-1;limit=20;render();return
 }
 if(op==='craft'&&!reduced())await $('.stage').animate([{transform:'scale(1)'},{transform:'scale(.84)',filter:'brightness(2)'},{transform:'scale(1)'}],{duration:680}).finished
 selected=[];shelf='bag';target=-1;render()
 if(remaining.length)return result(remaining)
 if(ids.length){result(ids)}
 else if(a!=='fast')toast(a==='sell'?'Продано за виртуальные GRAM':'Готово')
}
document.addEventListener('click',async e=>{
 const el=e.target.closest('[data-act]')
 if(!el||!S)return
 const action=el.dataset.act
 if(busy){
  if(/^(back|menu|hide|go:|case:)/.test(action))await run(action)
  return
 }
 const task={animating:false}
 busy=task
 try{await run(action)}
 catch(err){
  if(busy!==task)return
  dialog.close();toast(err.message)
  try{await request('state');selected=[];target=-1;render()}catch{}
 }
 finally{if(busy===task)busy=false}
})
const credits='<p class="sources">Изображения Telegram · спасибо @GiftChanges и @GiftChangesAPI</p>'
home.insertAdjacentHTML('beforeend',credits)
async function syncLive(){
 if(!S||syncPending||document.hidden)return
 syncPending=true
 const rev=S.rev
 try{
  const response=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({auth,guest,op:'sync',knownCaseMode:rtp.cases}),signal:AbortSignal.timeout(8000)})
  if(!response.ok)return
  const r=await response.json()
  updateLiveFeed(r.live);updateOnline(r.online)
  if(Number.isFinite(r.topupCooldown))topupCooldown=r.topupCooldown
  if(busy||S.rev!==rev||r.state.rev<rev)return
  if(Number.isFinite(r.serverTime))serverOffset=r.serverTime-Math.floor(Date.now()/1000)
  isAdmin=r.isAdmin===true;$('#admin-link').hidden=!isAdmin
  const modeChanged=r.rtp&&(r.rtp.cases!==rtp.cases||r.rtp.upgrades!==rtp.upgrades)
  if(r.rtp)rtp=r.rtp
  if(r.caseOdds)caseOdds=r.caseOdds
  if(r.state.rev===rev&&!modeChanged)return
  const bagChanged=JSON.stringify(S.bag)!==JSON.stringify(r.state.bag)
  S=r.state;today=r.today;username=r.name
  all('.top .amount,.drawer .amount').forEach(el=>el.textContent=fmt(S.balance))
  if(bagChanged){
   selected=selected.filter(k=>Object.hasOwn(S.bag,k))
   if(!selected.length)target=-1
   prizes=prizes.filter(k=>Object.hasOwn(S.bag,k)||G[S.lastOpen?.drops[k]]?.type==='TON')
  }
  if(page==='admin'&&isAdmin)return // preserve administrator's inputs
  if(dialog.open){
   if(bagChanged&&!$('#topup-amount'))dialog.close()
   else if($('#topup-amount')){
    const balance=dialog.querySelector('.cash');if(balance)balance.innerHTML=coin+fmt(S.balance)
   }
  }
  if(page!=='cases')render()
 }catch{}finally{syncPending=false}
}
function updateTopupClock(){
 const clock=$('#topup-clock')
 if(!clock)return
 const remaining=topupRemaining()
 clock.textContent=remaining?'Следующее пополнение через '+topupTime():'Пополнение доступно'
 const button=dialog.querySelector('[data-act="credit"]');if(button&&!busy)button.disabled=remaining>0
}
async function start(){
 let awaiting
 try{awaiting=sessionStorage.getItem('cm.pending')}catch{}
 await Promise.all([request('state'),document.fonts.load('500 16px Geologica','АаЯя0123456789TON').catch(()=>[])])
 if(awaiting){
  for(const ms of [120,350,850,1700]){
   if(S.lastAction?.id===awaiting)break
   await pause(ms);await request('state')
  }
  pending(null)
 }
 history.replaceState({page:'cases'},'')
 setInterval(syncLive,2000)
 setInterval(updateTopupClock,1000)
 setInterval(checkOnlineFreshness,1000)
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)syncLive()})
 window.addEventListener('focus',syncLive)
 render()
}
start().catch(e=>{modal('<h2>Не удалось загрузить</h2><p></p><button class="btn blue" id="retry">Повторить</button>');$('dialog p').textContent=e.message;$('#retry').onclick=()=>location.reload()})
