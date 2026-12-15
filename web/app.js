'use strict'
const $=q=>document.querySelector(q), all=q=>[...document.querySelectorAll(q)]
const view=$('#view'),home=$('#cases-page'),drawer=$('#drawer'),coin=$('.coin').outerHTML
const titles={cases:'Кейсы',upgrade:'Апгрейд',craft:'Крафт',profile:'Профиль',inventory:'Инвентарь',catalog:'Каталог подарков',bonus:'Бонусы',friends:'Друзья',promo:'Промокоды',tasks:'Задания',leader:'Лидерборд',history:'История операций'}
const tabs=Object.keys(titles).slice(0,3)
let S,C,G,today,username,page='cases',c,n=1,selected=[],target=20,busy=false,scroll=0,live=[],timer
const auth=new URLSearchParams(location.hash.slice(1)).get('tgWebAppData')||''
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
telegram('web_app_ready')
telegram('web_app_expand')
const fmt=v=>(v/100).toFixed(2).replace('.',',')
const money=v=>'<span class="cash">'+coin+fmt(v)+'</span>'
const btn=(a,label,style='blue',disabled=false)=>'<button class="btn '+style+'" data-act="'+a+'" '+(disabled?'disabled':'')+'>'+label+'</button>'
const go=(p,label=titles[p])=>btn('go:'+p,label+' <b>›</b>','line')
const tiers=['Обычный','Необычный','Редкий','Эпический','Легендарный']
function pic(i){
 const g=G[i],initials=(g.collection||g.name).split(' ').map(x=>x[0]).join('').slice(0,3).toUpperCase()
 if(g.picture)return '<span class="motion photo" data-model="'+i+'" data-seed="'+g.id.slice(0,8)+'" data-file="'+(g.media||'')+'"><img loading="lazy" decoding="async" src="media/'+g.picture+'" alt="'+g.name+'"></span>'
 if(g.type==='GIFT'&&!g.media)return '<span class="motion textgift" data-model="'+i+'" data-seed="'+g.id.slice(0,8)+'" aria-label="'+g.name+'">'+g.name+'</span>'
 const label=g.type==='TON'?fmt(g.value):initials
 return '<span class="motion" role="img" aria-label="'+g.name+'" data-model="'+i+'" data-seed="'+g.id.slice(0,8)+'" data-file="'+(g.media||'')+'" style="--tone:'+parseInt(g.id.slice(0,6),16)%360+'"><span class="stamp"><b>'+label+'</b><i>'+(g.type==='TON'?'TON':g.id.slice(0,5).toUpperCase())+'</i></span></span>'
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
function modal(x){
 dialog.innerHTML='<button data-act="close" class="cross" aria-label="Закрыть">×</button>'+x
 if(!dialog.open)dialog.showModal()
}
async function request(op,extra={}){
 let response=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({auth,guest,op,rev:S?.rev,...extra}),signal:AbortSignal.timeout(15000)})
 let r=await response.json()
 if(!response.ok)throw Error(r.error)
 S=r.state;today=r.today;username=r.name
 if(r.cases){C=r.cases;G=r.gifts}
 all('.top .amount,.drawer .amount').forEach(el=>el.textContent=fmt(S.balance))
 all('.uname').forEach(el=>el.textContent=username)
 return r.won
}
const palette=['#8292b7','#36b889','#29bfff','#a45dff','#ff9e42']
const amount=v=>new Intl.NumberFormat('ru-RU',{minimumFractionDigits:2,maximumFractionDigits:2}).format(v/100)
const priceTag=v=>'<span class="cash">'+coin+amount(v)+'</span>'
let topGift,featured=[],cursor=0
function feed(i=Math.floor(Math.random()*G.length)){
 if(!arguments.length&&featured.length)i=featured[cursor++%featured.length]
 if(topGift===undefined)topGift=G.reduce((best,g,k)=>Math.abs(g.value-7550)<Math.abs(G[best].value-7550)?k:best,0)
 if(G[i].value>G[topGift].value)topGift=i
 live.unshift(i);live.length=Math.min(9,live.length)
 function card(v,top=false){
  const value=G[v].value
  let price=((value>=1000?Math.floor(value/10)*10:value)/100).toLocaleString('ru-RU',{minimumFractionDigits:value>=1000?1:2,maximumFractionDigits:value>=1000?1:2})
  return '<button data-act="info:'+v+'" class="'+(top?'best':'event')+'" style="--tint:'+(top?'#ffcd61':palette[G[v].value>=2500?3:2])+'">'+pic(v)+(top?'<b>ТОП ДНЯ</b>':'')+'<span class="cash">'+coin+price+'</span></button>'
 }
 const box=$('.live-empty')
 if(!box.children.length)box.innerHTML=card(topGift,true)+'<div class="events"></div>'
 if(box.firstElementChild.dataset.act!=='info:'+topGift)box.firstElementChild.outerHTML=card(topGift,true)
 const list=box.lastElementChild
 list.insertAdjacentHTML('afterbegin',card(i))
 if(list.children.length>9)list.lastElementChild.remove()
}
function closeDrawer(){drawer.hidden=true;document.body.classList.remove('drawer-open');$('#open-menu').setAttribute('aria-expanded','false')}
function navigate(p,back=false){
 if(page==='cases')scroll=window.scrollY
 closeDrawer();dialog.close();selected=[];shelf='bag';target=-1;n=1;page=p
 if(p!=='case'&&!titles[p])page='cases'
 if(!back)history.pushState({page,key:c?.key},'')
 render();window.scrollTo(0,page==='cases'?scroll:0)
}
function caseName(c){return c.key==='BLACKANDWHITE'?'BLACK and WHITE':c.name}
function balanceState(){
 if(page!=='case')return
 const low=S.balance<c.cost*n
 for(const button of all('.commands .open-case,.commands .instant'))button.disabled=low
 $('.commands').classList.toggle('low',low)
}
function casePage(){
 const groups=tiers.map((t,r)=>c.pool.filter(i=>G[i].rarity===r).length)
 const min=c.pool.find(i=>G[i].value>0)??c.pool[0],max=c.pool.at(-1)
 const samples=c.pool.filter(i=>G[i].type==='GIFT')
 const cloudPool=samples.length?samples:c.pool
 const images=cloudPool.filter(i=>G[i].picture)
 const reference=[['Loot Bag','Magic Potion','Signet Ring','Light Sword','Witch Hat'],['Signet Ring','Bow Tie','Electric Skull','Jester Hat','Pet Snake'],['Light Sword','Bow Tie','Mad Pumpkin','Witch Hat','Loot Bag']]
 const clouds=[0,1,2].map((r)=>{
  let icons=Array.from({length:7},(_,k)=>{
   let i=cloudPool[(k*3+r*5)%cloudPool.length]
   if(c.key==='BLACKANDWHITE')i=c.pool.find(g=>G[g].collection===reference[r][k%5])??i
   if(images.length&&!G[i].picture)i=images[(r+k/3)%images.length]
   if(!G[i].picture&&!G[i].media)return '<i class="unpictured" aria-hidden="true"></i>'
   return '<i style="--turn:'+((k*23+r*11)%23-11)+'deg">'+pic(i)+'</i>'
  }).join('')
  return '<div class="drift">'+icons+icons+'</div>'
 }).join('')
 const meter=groups.map((count,r)=>count?'<span style="flex:'+count+';background:'+palette[r]+'"></span>':'').join('')
 const labels=groups.map((count,r)=>count?'<span style="--tone:'+palette[r]+'">'+tiers[r]+' <b>'+count+'</b></span>':'').join('')
 return '<article class="case-panel" style="--caseTone:'+(c.key==='BLACKANDWHITE'?'#d7dbe6':c.color)+'">'+
 '<div class="hero"><div class="drifts" aria-hidden="true">'+clouds+'</div><div class="floor"></div><img class="cover" data-key="'+c.key+'" src="assets/'+c.key+'.webp" alt="'+c.name+'"><div id="reels" hidden></div>'+
 '<div class="case-stats"><span>Предметов</span><strong>'+c.count+'</strong><i></i><span>Призы</span><strong>'+coin+amount(G[min].value)+' – '+amount(G[max].value)+'</strong></div></div>'+
 '<div class="commands">'+btn('open','Открыть '+(c.cost?priceTag(c.cost*n):'<span class="cash">Бесплатно</span>'),'open-case')+
 btn('instant','Быстрое открытие','instant')+
 '<div class="quantities">'+[1,2,3,4,5].map(x=>btn('qty:'+x,'×'+x,'number '+(n===x?'sel':''))).join('')+'</div></div></article>'+
 '<div class="heading contents"><h2>Содержимое</h2><span class="count">'+c.count+'</span><span class="line"></span></div>'+
 '<div class="rarity"><div>Состав по редкости</div><div class="scale">'+meter+'</div><div class="legend">'+labels+'</div></div>'+
 grid(c.pool.map(i=>tile(i,'info:'+i)).reverse())
}
function friends(){
 const el=$('#bonus-page .bonus-card').cloneNode(true)
 el.querySelector('.stats-grid b').textContent=S.friends
 el.querySelector('.withdraw').textContent='Вывод недоступен'
 el.querySelector('.earnings b').textContent='0,00'
 el.querySelector('.action-row').innerHTML=btn('friend','Добавить демо-друга','blue',S.friends>=3)
 el.querySelector('p').textContent='Локальный пример. Сообщения и приглашения не отправляются.'
 return el.outerHTML+['Алиса','Марк','Мира'].slice(0,S.friends).map(x=>'<div class="entry">'+x+'<small>Присоединился</small></div>').join('')
}
function promo(){
 const el=$('#bonus-page .promo-card').cloneNode(true)
 el.querySelector('p').textContent='Код DEMO добавит 10 виртуальных GRAM.'
 el.querySelector('.action-row').outerHTML='<input id="code" maxlength="24" placeholder="Введите код" aria-label="Промокод">'+btn('promo',S.claimed.includes('promo')?'Активирован':'Активировать','blue',S.claimed.includes('promo'))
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
const wide=matchMedia('(min-width:350px)')
wide.addEventListener('change',()=>{if(page==='upgrade'&&!busy)render()})
function filters(){
 return '<div class="filters"><input type="search" id="search" placeholder="Поиск модели" aria-label="Поиск"><select id="sort" aria-label="Сортировка"><option value="default">По умолчанию</option><option value="up">Сначала дешевле</option><option value="down">Сначала дороже</option><option value="az">По названию</option></select><select id="tier" aria-label="Редкость"><option value="">Любая редкость</option>'+tiers.map((x,r)=>'<option value="'+r+'">'+x+'</option>').join('')+'</select><label><input id="pictured" type="checkbox">С изображением</label></div>'
}
function listing(mode){
 const choices=mode==='target'||mode==='catalog'
 const items=choices?G.map((g,i)=>[i,i]):keys().map(k=>[k,S.bag[k]])
 const rank=i=>G[i].media?2:G[i].picture?1:0
 if(choices)items.sort((a,b)=>rank(b[1])-rank(a[1]))
 const floor=mode==='target'&&selected.length?G[S.bag[selected[0]]].value:-1
 const list=items.filter(([k,i])=>G[i].value>floor)
 const act=({target:'target',catalog:'info',inventory:'item',bag:'pick'})[mode]
 const rows=list.map(([k,i])=>tile(i,act+':'+k,'',mode==='target'?target===i:selected.includes(k)))
 return '<div class="shelf">'+filters()+grid(rows)+'<p id="none" '+(rows.length?'hidden':'')+'>Подходящих предметов нет</p></div>'
}
function filterItems(){
 const box=$('.filters')?.parentNode.querySelector('.grid')
 if(!box)return
 const q=$('#search').value.toLowerCase().trim(),r=$('#tier').value,sort=$('#sort').value
 const list=[...box.children]
 const item=el=>G[+el.dataset.index]
 let count=0
 for(const [j,el] of list.entries()){
  el.dataset.order??=j
  const g=item(el)
  el.hidden=($("#pictured").checked&&!g.picture)||!g.name.toLowerCase().includes(q)||(r!==''&&g.rarity!==+r)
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
 return '<section class="identity"><div class="portrait"></div><h2 class="uname"></h2>'+money(S.balance)+'<div class="figures">'+[[S.opens,'Открытия'],[S.upgrades||0,'Апгрейды'],[S.points,'Очки']].map(([v,t])=>'<div><strong>'+v+'</strong>'+t+'</div>').join('')+'</div></section>'+
 '<div class="bar"><h3>Инвентарь <span>'+k.length+'</span></h3>'+btn('go:inventory','Все ›','chip')+'</div>'+
 (k.length?grid(k.slice(0,3).map(u=>tile(S.bag[u],'item:'+u))):empty())+
 '<div class="actions">'+['history','catalog','bonus','leader'].map(p=>go(p)).join('')+'</div>'+quick()
}
function giftMenu(k){
 const i=S.bag[k],g=G[i]
 modal('<div class="won">'+tile(i)+'</div>'+hint(tiers[g.rarity]+' · '+g.id.slice(0,8).toUpperCase())+
 btn('use:'+k,'В апгрейд')+btn('combine:'+k,'В крафт','violet')+btn('sell:'+k,'Продать за '+money(g.value),'soft'))
}
function choose(k){
 selected=[k]
 const v=G[S.bag[k]].value
 const photos=G.some(g=>g.picture&&g.value>v)
 target=G.reduce((best,g,i)=>g.value>v&&(!photos||g.picture)&&(best<0||Math.abs(g.value-v*2)<Math.abs(G[best].value-v*2))?i:best,-1)
 shelf='target'
}
function upgrade(){
 const left=selected.length?S.bag[selected[0]]:-1
 const valid=left>=0&&target>=0&&G[target].value>G[left].value
 const ratio=valid?Math.max(1,Math.min(99,Math.round(100*G[left].value/G[target].value))):0
 const slot=(i,t,where)=>'<button data-act="shelf:'+where+'" class="slot '+where+'">'+(i<0?'<b>+</b><small>'+t+'</small>':pic(i)+'<strong>'+G[i].name+'</strong>'+money(G[i].value))+'</button>'
 const gauge='<div class="dial" style="--pct:'+ratio+'%;--glow:'+(ratio>=50?'#3ccaff':ratio>=30?'#ffcd66':'#ff557e')+'"><div class="ticks"></div><div class="needle"><i></i></div><strong>'+ratio+'<small>%</small></strong><em>От цены</em></div>'
 const both=wide.matches
 const inventory=()=>keys().length?'<div class="stock">'+grid(keys().map(k=>tile(S.bag[k],'pick:'+k,'',selected.includes(k))))+'</div>':empty()
 const picker=both?'<div class="pair"><section>'+heading('Инвентарь · '+keys().length)+inventory()+'</section><section>'+heading('Желаемый подарок')+listing('target')+'</section></div>':null
 return '<div class="stage exchange">'+slot(left,'Ваш подарок','bag')+gauge+slot(valid?target:-1,'Цель','target')+'</div>'+
 '<div class="upgrade-actions">'+btn('play','Апгрейд','blue',!valid)+btn('fast','ϟ','quick '+(S.fast?'on':''))+'</div>'+
 hint(valid?'Отношение цен · тестовый исход задан заранее':left<0?'Выберите подарок из инвентаря':'Нужна более дорогая цель')+
 (valid?'<div class="stepper">'+btn('step:-1','−','chip')+'<span>Цена цели '+money(G[target].value)+'</span>'+btn('step:1','+','chip')+'</div>':'')+
 (picker??('<div class="segments">'+btn('shelf:bag','Инвентарь · '+keys().length,shelf==='bag'?'current':'')+btn('shelf:target','Цель',shelf==='target'?'current':'')+'</div>'+
 (shelf==='bag'&&!keys().length?empty():listing(shelf))))
}
async function rotateUpgrade(win){
 window.scrollTo(0,0)
 const dial=$('.dial')
 all('.slot,.upgrade-actions .btn,.stepper button').forEach(el=>el.disabled=true)
 dial.closest('.exchange').classList.add('rolling')
 $('.upgrade-actions .blue').disabled=true
 const fraction=parseFloat(dial.style.getPropertyValue('--pct'))/100
 const deg=360*(4+fraction/2+(win?0:.5))
 await $('.needle').animate([
  {transform:'rotate(0deg)',offset:0,easing:'cubic-bezier(.45,0,.7,.5)'},
  {transform:'rotate('+deg*.20+'deg)',offset:.21,easing:'cubic-bezier(.23,.66,.29,1)'},
  {transform:'rotate('+deg+'deg)',offset:1}
 ],{duration:reduced()?370:3550,fill:'forwards'}).finished
 dial.classList.add(win?'hit':'miss')
 dial.querySelector('strong').innerHTML=pic(target)
 dial.querySelector('em').textContent=win?'Успех':'Неудача'
 await new Promise(r=>setTimeout(r,reduced()?200:950))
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
function body(){
 switch(page){
 case 'case':return casePage()
 case 'profile':return profile()
 case 'inventory':return keys().length?'<div class="bar"><strong>'+keys().length+' шт.</strong>'+money(keys().reduce((a,k)=>a+G[S.bag[k]].value,0))+'</div>'+listing('inventory'):empty()
 case 'catalog':return credits+listing('catalog')
 case 'history':return S.log.length?S.log.map(([t,x,v])=>'<div class="entry"><div>'+x+'<small>'+new Date(t*1000).toLocaleString('ru')+'</small></div><b>'+(v>0?'+':'')+fmt(v)+'</b></div>').join(''):hint('Операций пока нет')
 case 'bonus':return panel(heading('Ежедневный бонус')+hint('Обновляется в 00:00 UTC')+btn('daily',S.day===today?'Уже получен':'Получить '+money(500),'blue',S.day===today))+go('friends')+go('promo')+go('tasks')
 case 'friends':return friends()
 case 'promo':return promo()
 case 'tasks':return tasks()
 case 'leader':return $('#leader-page').innerHTML+hint('Демо-рейтинг · 10 очков за открытие или действие в режиме')+[['Мира',450],['Марк',310],['Алиса',90],['Вы',S.points]].sort((a,b)=>b[1]-a[1]).map(([x,y],j)=>'<div class="entry '+(x==='Вы'?'sel':'')+'">'+(j+1)+'. '+x+'<b>'+y+'</b></div>').join('')
 default:return game()
 }
}
function render(){
 view.dataset.page=page;view.classList.toggle('detail',page==='case');home.hidden=page!=='cases';view.hidden=!home.hidden
 all('.tab').forEach((el,i)=>el.classList.toggle('active',tabs[i]===page||i===0&&page==='case'))
 if(!home.hidden){view.replaceChildren();return}
 view.innerHTML='<div class="title"><button data-act="back" aria-label="Назад">‹</button><h2>'+(page==='case'?caseName(c):titles[page])+'</h2></div>'+body()
 if($('.pair .stock')&&shelf==='bag'){
  $('.pair .shelf').className='targets'
  $('.pair .stock').classList.add('shelf')
 }
 all('.uname').forEach(el=>el.textContent=username)
 if($('.portrait'))$('.portrait').textContent=username.slice(0,1).toUpperCase()
 balanceState()
}
const reduced=()=>S.fast||matchMedia('(prefers-reduced-motion: reduce)').matches
async function spin(ids,fast=false){
 const short=fast||matchMedia('(prefers-reduced-motion: reduce)').matches,reels=$('#reels'),hero=reels?.parentNode
 if(!reels)return
 window.scrollTo(0,0)
 const vertical=ids.length>=3, stop=short?9:32
 all('.commands button').forEach(el=>el.disabled=true)
 if(!short)await $('.cover').animate([{opacity:1},{opacity:0,transform:'scale(.86)',filter:'blur(5px)'}],{duration:195}).finished
 $('.cover').hidden=true
 hero.classList.add('spinning')
 reels.hidden=false
 reels.className=(vertical?'columns':'rows')+(short?' quickspin':'')
 reels.style.setProperty('--lanes',ids.length)
 reels.style.setProperty('--size',(vertical?Math.floor((hero.clientWidth-6*(ids.length+1))/ids.length):Math.floor(hero.clientWidth*.20))+'px')
 const rows=ids.map((k,j)=>{
  let row=document.createElement('div')
  row.className='track'
  row.innerHTML=Array.from({length:stop+6},(_,ix)=>{
   const i=ix===stop?S.bag[k]:c.pool[(ix*7+j+Math.floor(ix/3))%c.pool.length]
   return '<div class="cell" style="--rim:'+palette[G[i].rarity]+'">'+pic(i)+'</div>'
  }).join('')
  reels.append(row)
  return row
 })
 const size=vertical?'offsetHeight':'offsetWidth'
 const translate=d=>(vertical?'translateY(':'translateX(')+(-d)+'px)'
 const center=el=>{
  const r=el.getBoundingClientRect()
  return vertical?r.y+r.height/2:r.x+r.width/2
 }
 const distance=row=>center(row.children[stop].firstElementChild)-center(reels)
 const ends=rows.map(distance)
 const marker=document.createElement('span')
 marker.className='marker'
 reels.append(marker)
 await Promise.all(rows.map(async(row,j)=>{
  const d=ends[j],extra=short?0:row.children[stop][size]*.055
  const frames=[
   {transform:translate(0),offset:0,easing:'cubic-bezier(.45,0,.7,.42)'},
   {transform:translate(.19*d),offset:.18,easing:'cubic-bezier(.24,.81,.39,1)'},
   {transform:translate(d+extra),offset:.93,easing:'ease-in-out'},
   {transform:translate(d),offset:1}]
  const anim=row.animate(frames,{duration:short?520+j*28:3730+j*135,fill:'forwards'})
  await anim.finished
  row.style.transform=translate(d+distance(row))
  anim.cancel()
  row.children[stop].firstElementChild.classList.add('landed')
  row.classList.add('settled')
 }))
 await new Promise(resolve=>setTimeout(resolve,short?115:465))
}
function result(ids,fromBag=false){
 const v=ids.reduce((a,k)=>a+G[S.bag[k]].value,0)
 const repeat=page==='case'?btn('repeat','Ещё раз '+priceTag(c.cost*n),'blue',S.balance<c.cost*n):''
 const cards=ids.map((k,j)=>'<div style="--j:'+j+'">'+tile(S.bag[k])+(ids.length>1?btn('sell:'+k,'Продать','sell-one'):'')+'</div>').join('')
 modal('<h2>'+(fromBag?'Инвентарь':'Поздравляем!')+'</h2><div class="won prizes">'+cards+'</div>'+hint('Сохранено в инвентаре')+'<div class="after">'+repeat+btn('sell:'+ids.join(','),(ids.length>1?'Продать всё ':'Продать ')+money(v),'soft sell-all')+'</div>'+btn('close','Оставить','keep'))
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
$('.drawer-links').insertAdjacentHTML('beforeend',['profile','inventory','catalog','history','friends','promo','tasks'].map(p=>go(p)).join(''))
document.addEventListener('keydown',e=>{
 if(e.key==='Escape')closeDrawer()
 if(e.key==='Enter'&&e.target.matches('[role=button]:not(button)'))e.target.click()
})
document.addEventListener('input',e=>{if(e.target.closest('.filters'))filterItems()})
let deferred
window.addEventListener('popstate',e=>{
 const state=e.state||{page:'cases'}
 if(busy){deferred=state;return}
 c=C?.find(x=>x.key===state.key)
 if(S)navigate(state.page,true)
})
async function run(action){
 const [a,arg]=action.split(':')
 switch(a){
 case 'menu':drawer.hidden=false;document.body.classList.add('drawer-open');$('#open-menu').setAttribute('aria-expanded','true');return
 case 'hide':return closeDrawer()
 case 'close':
  if($('.outcome')&&!dialog.open){selected=[];shelf='bag';target=-1;render();return}
  return dialog.close()
 case 'repeat':dialog.close();return run('open')
 case 'go':return navigate(arg)
 case 'back':return history.back()
 case 'case':c=C.find(x=>x.key===arg);return navigate('case')
 case 'deposit':return modal('<h2>Демо-баланс</h2>'+money(S.balance)+hint('Только виртуальные GRAM. Без оплаты, переводов и вывода.')+btn('credit','Добавить 100 GRAM'))
 case 'info':return modal('<div class="won">'+tile(+arg)+'</div>'+hint(tiers[G[+arg].rarity])+btn('close','Понятно'))
 case 'item':return giftMenu(arg)
 case 'use':navigate('upgrade');choose(arg);return render()
 case 'combine':navigate('craft');selected=[arg];return render()
 case 'shelf':{
  shelf=arg
  if(!$('.pair'))return render()
  const lane=$(arg==='bag'?'.pair section:first-child':'.pair section:last-child')
  lane.scrollIntoView({block:'center',behavior:reduced()?'instant':'smooth'})
  lane.animate([{boxShadow:'0 0 0 2px #4ccaff'},{boxShadow:'0 0 0 0 transparent'}],{duration:700})
  return
 }
 case 'qty':
  n=+arg
  all('.quantities button').forEach((el,i)=>el.classList.toggle('sel',i+1===n))
  if(c.cost)$('.open-case').innerHTML='Открыть '+priceTag(c.cost*n)
  balanceState();return
 case 'pick':
  if(selected.includes(arg))selected=selected.filter(k=>k!==arg)
  else if(page==='upgrade'){choose(arg);window.scrollTo(0,0)}
  else if(selected.length<3)selected.push(arg)
  else return toast('Уже выбрано три подарка')
  render();if(selected.length===3)window.scrollTo(0,0);return
 case 'step':{
  const price=G[target].value,dir=+arg
  const next=G.map((g,i)=>i).filter(i=>G[i].value>G[S.bag[selected[0]]].value&&(G[i].value-price)*dir>0).sort((a,b)=>dir*(G[a].value-G[b].value))[0]
  if(next!==undefined){target=next;render()}
  return
 }
 case 'target':target=+arg;render();window.scrollTo(0,0);return
 }
 const op=a==='play'?page:a==='instant'?'open':a
 const remaining=a==='sell'&&dialog.open&&$('.prizes')?all('.prizes .sell-one').map(el=>el.dataset.act.split(':')[1]).filter(k=>!arg.split(',').includes(k)):[]
 const payload=op==='open'?{n,key:c.key}:a==='play'?{ids:selected,target}:a==='sell'?{ids:arg.split(',')}:a==='promo'?{code:$('#code').value}:{}
 const ids=await request(op,payload)
 dialog.close()
 if(op==='fast'){render();return}
 if(op==='open')await spin(ids,a==='instant')
 if(op==='upgrade'){
  const win=ids.length>0
  await rotateUpgrade(win)
  if(win)feed(S.bag[ids[0]])
  $('.upgrade-actions').outerHTML='<div class="outcome" role="status"><strong class="'+(win?'success':'failure')+'">'+(win?'Успешный апгрейд':'Апгрейд не удался')+'</strong><span>'+(win?G[target].name:'Исходный подарок сохранён')+'</span>'+btn('close',win?'Забрать':'Продолжить')+'</div>'
  while($('.outcome').nextElementSibling)$('.outcome').nextElementSibling.remove()
  $('.outcome button').focus({preventScroll:true})
  return
 }
 if(op==='craft'&&!reduced())await $('.stage').animate([{transform:'scale(1)'},{transform:'scale(.84)',filter:'brightness(2)'},{transform:'scale(1)'}],{duration:680}).finished
 selected=[];shelf='bag';target=-1;render()
 if(remaining.length)return result(remaining)
 if(ids.length){feed(S.bag[ids[0]]);result(ids)}
 else if(a!=='fast')toast(a==='sell'?'Продано за виртуальные GRAM':'Готово')
}
document.addEventListener('click',async e=>{
 const el=e.target.closest('[data-act]')
 if(!el||busy||!S)return
 busy=true
 try{await run(el.dataset.act)}
 catch(err){
  dialog.close();toast(err.message)
  try{await request('state');selected=[];render()}catch{}
 }
 finally{
  busy=false
  if(deferred){let d=deferred;deferred=null;c=C.find(x=>x.key===d.key);navigate(d.page,true)}
 }
})
const credits='<p class="sources">Изображения Telegram · спасибо @GiftChanges и @GiftChangesAPI</p>'
home.insertAdjacentHTML('beforeend',credits)
async function start(){
 await request('state')
 history.replaceState({page:'cases'},'')
 featured=G.map((g,i)=>i).filter(i=>G[i].picture).sort((a,b)=>G[b].value-G[a].value)
 if(featured.length){
  topGift=featured[0]
  featured=featured.slice(1)
  for(const id of featured.slice(0,9))feed(id)
 }else for(let j=0;j<9;j++)feed()
 setInterval(()=>{if(!document.hidden&&!busy)feed()},4700)
 render()
}
start().catch(e=>{modal('<h2>Не удалось загрузить</h2><p></p><button class="btn blue" id="retry">Повторить</button>');$('dialog p').textContent=e.message;$('#retry').onclick=()=>location.reload()})
