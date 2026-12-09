'use strict';
const $=id=>document.getElementById(id);
const tg=window.Telegram?.WebApp;
if(tg){tg.ready();tg.expand();try{tg.setHeaderColor('#111019');tg.setBackgroundColor('#111019');}catch(_){}}
let catalog=[],prizes=[],state=null,filter='all',selected=null,busy=false,pending=null;
const fmt=new Intl.NumberFormat('ru-RU');
const make=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e;};
async function api(path,body){
 const opt={headers:{'X-Telegram-Init-Data':tg?.initData||''},cache:'no-store'};
 if(body!==undefined){opt.method='POST';opt.headers['Content-Type']='application/json';opt.body=JSON.stringify(body);}
 const r=await fetch('/api/'+path,opt);const d=await r.json();if(!r.ok)throw Error(d.error||'Ошибка сервера');return d;
}
function renderState(s){
 state=s;$('balance').textContent=fmt.format(s.balance);$('name').textContent=s.name;$('stats').textContent='Открытий: '+s.total;
 $('bonus').disabled=!s.can_bonus;$('bonus').textContent=s.can_bonus?'Ежедневные 10 000 демо-очков':'Бонус уже получен';
 const items=$('items');items.replaceChildren();
 if(!s.items.length)items.append(make('p','muted','Коллекция пока пуста.'));
 for(const p of s.items){const el=make('article','item');el.append(make('div','art',p.icon),make('strong','',p.name),make('div','muted',p.rarity));items.append(el);}
}
function renderCases(){
 const root=$('cases');root.replaceChildren();let visible=catalog.filter(c=>filter==='all'||(filter==='standard'?!c.tag:c.tag===filter));
 $('count').textContent=visible.length;
 for(const c of visible){const b=make('button','case'),art=make('div','art',c.icon),m=make('div','case-meta');if(c.tag)art.append(make('span','tag',c.tag));m.append(make('strong','',c.name),make('span','price','◇ '+fmt.format(c.price)));b.append(art,m);b.onclick=()=>showCase(c);root.append(b);}
}
function showCase(c){
 selected=c;pending=null;$('caseName').textContent=c.name;$('caseArt').textContent=c.icon;$('casePrice').textContent=fmt.format(c.price)+' условных очков';$('result').textContent='';
 $('open').disabled=!state;$('open').textContent=state?'Открыть демо':'Открой через Telegram';
 $('prizes').replaceChildren();for(const p of prizes){const el=make('div','prize');el.append(make('b','',p.icon),make('span','',p.name));$('prizes').append(el);}
 $('modal').showModal();
}
$('close').onclick=()=>{if(!busy)$('modal').close();};
$('modal').addEventListener('cancel',e=>{if(busy)e.preventDefault();});
$('open').onclick=async()=>{
 if(!state||!selected||busy)return;
 busy=true;$('open').disabled=true;$('close').disabled=true;$('result').textContent='Открываем…';
 pending=pending||crypto.randomUUID();
 try{
  const d=await api('open',{case_id:selected.id,request_id:pending});pending=null;renderState(d.state);
  $('caseArt').classList.remove('spin');void $('caseArt').offsetWidth;$('caseArt').classList.add('spin');
  $('caseArt').textContent=d.prize.icon;$('result').textContent=d.prize.name+' добавлен в коллекцию';
  tg?.HapticFeedback?.notificationOccurred('success');
 }catch(e){$('result').textContent=e.message;}
 finally{busy=false;$('open').disabled=false;$('close').disabled=false;}
};
$('bonus').onclick=async()=>{if(!state)return;$('bonus').disabled=true;try{renderState(await api('bonus',{}));}catch(e){$('notice').textContent=e.message;$('bonus').disabled=false;}};
document.querySelectorAll('[data-filter]').forEach(b=>b.onclick=()=>{filter=b.dataset.filter;document.querySelectorAll('[data-filter]').forEach(x=>x.classList.toggle('active',x===b));renderCases();});
document.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>{['home','inventory','profile'].forEach(id=>$(id).hidden=id!==b.dataset.page);document.querySelectorAll('[data-page]').forEach(x=>x.classList.toggle('active',x===b));window.scrollTo(0,0);});
(async()=>{try{const d=await api('catalog');catalog=d.cases;prizes=d.prizes;renderCases();}catch(e){$('notice').textContent=e.message;return;}try{renderState(await api('state'));}catch(e){$('notice').textContent='Просмотр каталога. '+e.message;$('bonus').disabled=true;}})();