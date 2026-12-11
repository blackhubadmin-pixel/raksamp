(()=>{'use strict';
const BAL='neon-case-test-balance-v7',FREE='neon-case-free-v9';
const init=window.Telegram?.WebApp?.initData||'';
const initial=()=>({tickets:0,lastDaily:0,subscribed:false,taskClaimed1000:false,inventory:[]});
const safeGet=k=>{try{return localStorage.getItem(k)}catch{return null}};
const safeSet=(k,v)=>{try{localStorage.setItem(k,v)}catch{}};
const safeDelete=k=>{try{localStorage.removeItem(k)}catch{}};
const parse=(s,def)=>{try{return JSON.parse(s)||def}catch{return def}};
const uid=()=>{if(crypto.randomUUID)return crypto.randomUUID();const b=crypto.getRandomValues(new Uint8Array(16));b[6]=(b[6]&15)|64;b[8]=(b[8]&63)|128;const h=[...b].map(x=>x.toString(16).padStart(2,'0')).join('');return h.slice(0,8)+'-'+h.slice(8,12)+'-'+h.slice(12,16)+'-'+h.slice(16,20)+'-'+h.slice(20)};
window.NeonGiftId=uid;
const newIds=items=>{const ids=new Set();return (Array.isArray(items)?items:[]).filter(p=>p&&p.image&&p.price>0).map(p=>{let id=p.gift_id;if(typeof id!=='string'||!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(id)||ids.has(id))id=uid();ids.add(id);return {...p,price:Number(p.price),gift_id:id}})};
const scripts=['app.js?v=108','gifts.js?v=7','topup.js?v=1093','free-data.js?v=9','paid-data.js?v=10','win-names-v105.js','free-controls-v106.js?v=109'];
function loadScript(src){return new Promise((resolve,reject)=>{const s=document.createElement('script');s.src=src;s.onload=resolve;s.onerror=()=>reject(Error('Не удалось загрузить приложение'));document.body.append(s)})}
const panel=document.querySelector('.panel'),bottom=document.querySelector('.bottom'),header=document.querySelector('.header');
function lock(on){for(const el of [panel,bottom,header])if(el)el.inert=on}
let notice;
function status(text,blocking=false){
 if(!text){notice?.remove();notice=null;return}
 if(!notice){notice=document.createElement('div');notice.className='player-db-notice';notice.setAttribute('role','status');document.body.append(notice)}
 notice.replaceChildren(document.createTextNode(text));notice.classList.toggle('blocking',blocking);
 if(blocking){const b=document.createElement('button');b.textContent='Обновить';b.onclick=()=>location.reload();notice.append(b);lock(true)}
}
async function api(method,data,path='/api/v108/player'){
 const body=data===undefined?undefined:JSON.stringify(data);
 const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),15000);
 try{const response=await fetch(path,{method,headers:{'X-Telegram-Init-Data':init,'Content-Type':'application/json'},body,cache:'no-store',signal:controller.signal,keepalive:!!body&&body.length<30000});
 const result=await response.json();
 if(!response.ok){const e=Error(result.error||'HTTP '+response.status);e.status=response.status;e.data=result;throw e}
 return result
 }finally{clearTimeout(timer)}
}
async function start(){
 lock(true);
 if(!init){
  window.NeonPlayerStore={getItem:safeGet,setItem:safeSet};
 }else{
  status('Загрузка тестового инвентаря…');
  const remote=await api('GET');
  let revision=remote.revision,stars=remote.stars,free={tickets:remote.tickets,lastDaily:remote.lastDaily,subscribed:remote.subscribed,taskClaimed1000:remote.taskClaimed1000,inventory:remote.inventory};
  const draftKey='neon-player-draft-v109:'+remote.telegram_id;
  const draft=parse(safeGet(draftKey),null);
  let dirty=false,busy=false,queued=false,blocked=false,retry=null,topupBusy=false;
  function snapshot(){return {revision,stars,...free}}
  function backup(){safeSet(draftKey,JSON.stringify(snapshot()))}
  if(draft&&draft.revision===revision){stars=draft.stars;free={...free,...draft,inventory:newIds(draft.inventory)};delete free.stars;delete free.revision;dirty=true}
  else if(draft){safeSet(draftKey+':conflict',JSON.stringify(draft));safeDelete(draftKey)}
  // Never transfer another account's local progress silently.
  if(!dirty&&revision===0&&!safeGet('neon-v109-legacy-claimed')){
   const legacyStars=Number(safeGet(BAL)||0),legacy=parse(safeGet(FREE),initial());
   if(legacyStars>0||legacy.tickets>0||legacy.inventory?.length){
    if(confirm('Перенести прежний локальный ДЕМО-баланс и подарки в текущий аккаунт Telegram? Подтверди, только если они твои.')){
     stars=Number.isSafeInteger(legacyStars)&&legacyStars>=0?legacyStars:0;
     free={...initial(),...legacy,inventory:newIds(legacy.inventory)};
     dirty=true;safeSet('neon-v109-legacy-claimed',String(remote.telegram_id));
    }
   }
  }
  function schedule(){
   if(blocked||queued||busy||topupBusy)return;
   queued=true;queueMicrotask(()=>{queued=false;flush()});
  }
  async function flush(){
   if(!dirty||busy||blocked||topupBusy)return;
   busy=true;dirty=false;const sent=snapshot();
   try{
    const result=await api('PUT',sent);revision=result.revision;
    if(dirty)backup();else safeDelete(draftKey);
    status('');
   }catch(e){
    dirty=true;backup();
    if(e.status===409||e.status===401||e.status===400||e.status===413){
     blocked=true;status(e.status===409?'Открыта другая версия прогресса. Локальная копия сохранена. Обнови приложение.':'Не удалось сохранить демо-прогресс. Локальная копия сохранена. Обнови приложение.',true);
    }else{status('Нет связи с базой. Демо-прогресс сохранён локально.');clearTimeout(retry);retry=setTimeout(()=>{retry=null;flush()},5000)}
   }finally{busy=false;if(dirty&&!blocked&&!retry)schedule()}
  }
  window.NeonPlayerStore={
   getItem(k){if(k===BAL)return String(stars);if(k===FREE)return JSON.stringify(free);return null},
   setItem(k,v){
    if(k===BAL){const n=Number(v);if(!Number.isSafeInteger(n)||n<0||n===stars)return;stars=n}
    else if(k===FREE){const n=parse(v,null);if(!n)return;const next={tickets:n.tickets,lastDaily:n.lastDaily,subscribed:!!n.subscribed,taskClaimed1000:!!n.taskClaimed1000,inventory:newIds(n.inventory)};if(JSON.stringify(next)===JSON.stringify(free))return;free=next}
    else return;
    dirty=true;backup();schedule()
   }
  };
  window.NeonDailyTopup={
   status:()=>api('GET',undefined,'/api/v108/topup'),
   async claim(amount){
    if(topupBusy||blocked)throw Error('Обнови Mini App и повтори.');
    if(!Number.isSafeInteger(amount)||amount<1||amount>20000)throw Error('От 1 до 20 000 звёзд.');
    // Commit pending demo state before the separate atomic server grant.
    const deadline=Date.now()+16000;
    while(busy&&Date.now()<deadline)await new Promise(resolve=>setTimeout(resolve,50));
    if(busy||blocked)throw Error('Сохранение прогресса ещё не завершено.');
    if(dirty){clearTimeout(retry);retry=null;await flush()}
    if(dirty||busy||blocked||topupBusy)throw Error('Сначала дождись сохранения прогресса.');
    topupBusy=true;
    try{
     const result=await api('POST',{amount,revision},'/api/v108/topup');
     if(dirty){blocked=true;backup();status('Прогресс изменился при пополнении. Переоткрой Mini App.',true);throw Error('Переоткрой Mini App.')}
     revision=result.revision;stars=result.stars;safeDelete(draftKey);return result;
    }catch(e){
     if(!e.status||e.status===409||e.status===401){
      blocked=true;status('Не удалось подтвердить актуальный баланс. Переоткрой Mini App.',true);
     }
     throw e;
    }finally{topupBusy=false;if(dirty&&!blocked)schedule()}
   }
  };
  if(dirty){backup();schedule()}
  window.addEventListener('online',()=>{clearTimeout(retry);retry=null;schedule()});
  document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='hidden'){if(dirty)backup();schedule()}});
  status('');
 }
 for(const script of scripts)await loadScript(script);
 if(!notice?.classList.contains('blocking'))lock(false);
}
start().catch(()=>status('Не удалось подключиться к базе игроков. Открой приложение заново.',true));
})();
