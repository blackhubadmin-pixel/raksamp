(()=>{'use strict';
const screen=document.querySelector('#topup-screen'),scroll=screen.querySelector('.tu-scroll'),methods=[...screen.querySelectorAll('.tu-method')],money=screen.querySelector('.tu-money'),giftPanel=screen.querySelector('.tu-gifts'),grid=screen.querySelector('.tu-grid'),input=screen.querySelector('input'),sizer=screen.querySelector('.tu-number span'),number=screen.querySelector('.tu-number'),submit=screen.querySelector('.tu-submit'),modal=screen.querySelector('.tu-modal'),star='assets/star.52d3d82d53c4e99522a3.png',fmt=new Intl.NumberFormat('ru-RU'),key='neon-case-test-balance-v7';
const MAX_TOPUP=20000;
let mode=0,amount=200,balance=0,pending=null,opened=false,returnFocus=null;
let quota=null,quotaClock=0,checking=false,claiming=false,quotaError='',nextCheck=0;
const daily=window.NeonDailyTopup;
const quotaNote=document.createElement('p');quotaNote.className='tu-quota';quotaNote.setAttribute('role','status');submit.parentElement.insertBefore(quotaNote,submit);
const store=window.NeonPlayerStore||localStorage;
try{const saved=Number(store.getItem(key));if(Number.isSafeInteger(saved)&&saved>=0)balance=saved}catch{}
function updateBalance(){const b=document.querySelector('.balance');b.querySelector('span:not(.topup)').textContent=fmt.format(balance);b.setAttribute('aria-label',`Тестовый баланс: ${fmt.format(balance)} звёзд. Пополнить тестовый баланс`);try{store.setItem(key,String(balance))}catch{}}
function remainingStars(){return quota?Math.max(0,Math.min(MAX_TOPUP,Number(quota.remaining)||0)):MAX_TOPUP}
function setAmount(raw,format=false){const digits=String(raw).replace(/\D/g,'');const parsed=Number(digits)||0;const cap=remainingStars();amount=Math.min(cap,parsed);const text=format||parsed>cap?String(amount):digits;input.value=text;sizer.textContent=text||'0';const len=(text||'0').length;number.style.setProperty('--tu-number-size',`${Math.min(72, (scroll.clientWidth-32-76)/(Math.max(len,1)*.65))}px`);updateSubmit()}
function remainingQuota(){return quota?Math.max(0,Math.ceil(quota.reset_at-quota.server_time-(performance.now()-quotaClock)/1000)):0}
function applyQuota(value){quota=value;quotaClock=performance.now();quotaError='';if(amount>remainingStars()||amount===0&&remainingStars()>0)setAmount(amount>0?amount:Math.min(200,remainingStars()),true)}
async function checkQuota(){
 if(checking||claiming)return;
 checking=true;quotaError='';nextCheck=performance.now()+5000;updateSubmit();
 try{if(!daily)throw Error('Открой Mini App через Telegram');applyQuota(await daily.status())}
 catch(e){quotaError=e.message||'Не удалось проверить лимит';quota=null}
 finally{checking=false;updateSubmit()}
}
function updateSubmit(){let text='Пополнить';if(mode===0)text+=` ${fmtMoney(amount*.0172)} GRAM`;if(mode===3||mode===4)text+=` ${fmtMoney(amount*.013)}$`;submit.textContent=text;const blocked=!quota?.available||checking||claiming||remainingQuota()===0;
 submit.disabled=amount<=0||amount>remainingStars()||mode===2||blocked;
 input.disabled=checking||claiming||!!quota&&!quota.available;
 screen.querySelectorAll('[data-add]').forEach(b=>b.disabled=checking||claiming||!!quota&&!quota.available||amount>=remainingStars());
 submit.title='Общий суточный лимит тестовых пополнений — 20 000 звёзд. Сброс в 06:00 МСК.';
 if(claiming)quotaNote.textContent='Начисляем тестовые звёзды…';else if(checking)quotaNote.textContent='Проверяем лимит…';else if(quotaError)quotaNote.textContent=quotaError;else if(quota&&!quota.available){const n=remainingQuota(),h=Math.floor(n/3600),m=Math.floor(n%3600/60),sec=n%60;quotaNote.textContent='Лимит исчерпан (0 из 20 000 ⭐). До сброса: '+[h,m,sec].map(x=>String(x).padStart(2,'0')).join(':')+' (06:00 МСК)';submit.textContent='Пополнение недоступно'}else quotaNote.textContent=quota?'Осталось сегодня: '+fmt.format(remainingStars())+' из 20 000 ⭐ · сброс в 06:00 МСК':'До 20 000 ⭐ в сутки · сброс в 06:00 МСК'}
function fmtMoney(v){return v.toLocaleString('ru-RU',{maximumFractionDigits:2})}
function selectMode(i){mode=i;methods.forEach((b,j)=>b.setAttribute('aria-selected',String(j===i)));money.hidden=i===2;giftPanel.hidden=i!==2;screen.querySelector('.tu-demo-wallet').hidden=i!==0;scroll.scrollTop=0;updateSubmit()}
function open(){if(opened)return;opened=true;returnFocus=document.activeElement;screen.hidden=false;document.querySelector('.panel').inert=true;document.querySelector('.bottom').inert=true;document.querySelector('.header').inert=true;selectMode(0);setAmount(200,true);screen.querySelector('.tu-back').focus({preventScroll:true});history.pushState({neonTopup:true},'');checkQuota()}
function close(fromHistory=false){if(!opened||claiming)return;if(modal.open)modal.close('cancel');pending=null;opened=false;screen.hidden=true;for(const sel of ['.panel','.bottom','.header'])document.querySelector(sel).inert=false;returnFocus?.focus({preventScroll:true});if(!fromHistory&&history.state?.neonTopup)history.back()}
window.addEventListener('popstate',()=>{if(opened&&!history.state?.neonTopup)close(true)});
window.NeonTopup={open,close,getBalance:()=>balance,debitTest:(n)=>{if(!Number.isSafeInteger(n)||n<=0||n>balance)return false;balance-=n;updateBalance();return true;},creditReward:(n)=>{if(!Number.isSafeInteger(n)||n<=0)return false;balance=Math.min(Number.MAX_SAFE_INTEGER,balance+n);updateBalance();return true;}};screen.querySelector('.tu-back').addEventListener('click',()=>close());methods.forEach((b,i)=>b.addEventListener('click',()=>selectMode(i)));input.addEventListener('input',()=>setAmount(input.value));input.addEventListener('blur',()=>setAmount(amount,true));screen.querySelectorAll('[data-add]').forEach(b=>b.addEventListener('click',()=>setAmount(Math.min(remainingStars(),amount+Number(b.dataset.add)),true)));
function ask(title,description,value){if(modal.open||mode===2||!quota?.available||checking||claiming||!Number.isSafeInteger(value)||value<=0||value>remainingStars())return;pending=value;modal.querySelector('.tu-modal-title').textContent=title;modal.querySelector('.tu-modal-text').textContent=description;const art=modal.querySelector('.tu-modal-art');art.hidden=true;modal.querySelector('.tu-confirm').hidden=!value;modal.querySelector('.tu-cancel').textContent=value?'Отмена':'Закрыть';modal.returnValue='cancel';modal.showModal()}
submit.addEventListener('click',()=>{if(mode!==2&&amount>0&&amount<=remainingStars())ask('Тестовое пополнение',`Начислить ${fmt.format(amount)} внутренних звёзд? Это демонстрация, никаких платежей не будет.`,amount)});
const frag=document.createDocumentFragment();for(const gift of window.NEON_GIFTS){const b=document.createElement('div');b.className='tu-gift';b.setAttribute('aria-label',`Подарок: ${gift.price} звёзд`);const img=document.createElement('img');img.src=gift.image;img.alt='';img.loading='lazy';const price=document.createElement('span');price.className='tu-price';const icon=document.createElement('img');icon.src=star;icon.alt='';price.append(icon,document.createTextNode(gift.price));b.append(img,price);frag.append(b)}grid.append(frag);
screen.querySelector('.tu-add-gift').addEventListener('click',()=>{screen.querySelector('.tu-catalog').scrollIntoView({behavior:'smooth',block:'start'});grid.focus({preventScroll:true})});
modal.addEventListener('close',async()=>{
 const value=pending;pending=null;
 if(modal.returnValue!=='confirm'||!Number.isSafeInteger(value)||value<1||value>remainingStars()||claiming||!quota?.available||!daily)return;
 claiming=true;updateSubmit();
 try{const result=await daily.claim(value);balance=result.stars;applyQuota(result);updateBalance();claiming=false;close()}
 catch(e){if(e.data&&typeof e.data.available==='boolean')applyQuota(e.data);quotaError=e.status===429?'':(e.message||'Не удалось начислить звёзды');if(!e.status||e.status===409||e.status===401)quota=null}
 finally{claiming=false;updateSubmit()}
});
setInterval(()=>{if(opened&&!claiming&&!checking){if((!quota||remainingQuota()===0)&&performance.now()>=nextCheck)checkQuota();else updateSubmit()}},1000);modal.addEventListener('click',e=>{if(e.target===modal)modal.close('cancel')});window.addEventListener('resize',()=>{if(opened)setAmount(input.value)});updateBalance();
})();
