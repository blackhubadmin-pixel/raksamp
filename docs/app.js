'use strict';
const $ = id => document.getElementById(id);
const tg = window.Telegram?.WebApp;
if (tg) { tg.ready(); tg.expand(); try {tg.setHeaderColor('#101116');tg.setBackgroundColor('#101116');} catch (_) {} }
let data = null, filter = 'all', busy = false, history = [], toastTimer;
const fmt = new Intl.NumberFormat('ru-RU');
const storageKey = 'dyrkatesta-history-v1';
try {history = JSON.parse(localStorage.getItem(storageKey) || '[]'); if (!Array.isArray(history)) history = [];} catch (_) {}
function node(tag, cls, text) { const el = document.createElement(tag); if (cls) el.className = cls; if (text !== undefined) el.textContent = text; return el; }
function toast(text) {$('toast').textContent=text;$('toast').style.display='block';clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').style.display='none',1800);}
async function copy(text) {try {await navigator.clipboard.writeText(text);toast('IP скопирован');} catch (_) {toast('Не удалось скопировать');}}
function render(){
  const root=$('servers');root.replaceChildren();
  if (!data) return;
  let rows=data.servers.filter(s=>filter==='all'||s.name.toLowerCase().startsWith(filter));
  if ($('sort').value==='online') rows.sort((a,b)=>(b.players??-1)-(a.players??-1));
  if(!rows.length){root.append(node('p','muted','В этом разделе пока нет серверов.'));return;}
  for(const s of rows){
    const c=node('article','server'), top=node('div','card-top');
    top.append(node('span','server-name',s.name),node('span','status '+s.status,s.status==='online'?'● ОНЛАЙН':s.status==='ping'?'● IP ОТВЕЧАЕТ':'● НЕТ ДАННЫХ'));c.append(top);
    const players=node('div','players'), known=s.players!==null&&s.capacity>0;
    players.append(node('strong','',known?fmt.format(s.players):'—'),node('small','',known?'/ '+fmt.format(s.capacity):'онлайн неизвестен'));
    const pct=known?Math.round(s.players/s.capacity*100):0;
    if(known) players.append(node('span','percent',pct+'%'));c.append(players);
    const track=node('div','track'), bar=node('div');bar.style.width=Math.max(0,Math.min(100,pct))+'%';track.append(bar);c.append(track);
    const bottom=node('div','card-bottom');
    const peak=Math.max(-1,...history.map(p=>p.values?.[s.name]??-1));
    bottom.append(node('span','','Пик в этой сессии: '+(peak<0?'—':fmt.format(peak))));
    const address=s.ip+(s.port?':'+s.port:'');const btn=node('button','copy',address+' ⧉');btn.type='button';btn.addEventListener('click',()=>copy(address));bottom.append(btn);c.append(bottom);root.append(c);
  }
}
function draw(){
  const svg=$('chart');svg.replaceChildren();
  const ns='http://www.w3.org/2000/svg', make=(tag,attrs)=>{const el=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);return el;};
  for(let y=10;y<=90;y+=20)svg.append(make('line',{x1:0,x2:320,y1:y,y2:y,stroke:'#292c36','stroke-dasharray':'3 4'}));
  const points=history.filter(p=>Number.isFinite(p.total));
  if(points.length<2)return;
  const max=Math.max(1,...points.map(p=>p.total)), span=Math.max(1,points.at(-1).time-points[0].time);
  const coords=points.map(p=>[4+312*(p.time-points[0].time)/span,90-80*p.total/max]);
  svg.append(make('path',{d:'M '+coords.map(x=>x.join(' ')).join(' L '),fill:'none',stroke:'#fa3858','stroke-width':3,'stroke-linecap':'round','stroke-linejoin':'round'}));
  $('history-note').textContent='Локальная история за 24 ч. · '+points.length+' замеров; не серверный архив.';
}
async function refresh(){
  if(busy)return;busy=true;$('refresh').disabled=true;
  try{
    const base=String(window.MONITOR_API||'').replace(/\/$/,'');
    if(!base&&location.hostname.endsWith('github.io'))throw new Error('Для GitHub Pages необходимо указать HTTPS-адрес API в config.js.');
    const res=await fetch(base+'/api/servers',{cache:'no-store',signal:AbortSignal.timeout(25000)});
    if(!res.ok)throw new Error('HTTP '+res.status);
    const d=await res.json();if(!Array.isArray(d.servers))throw new Error('Некорректный ответ');
    data=d;
    $('total').textContent=d.total===null?'—':fmt.format(d.total);
    $('available').textContent=d.answered+'/'+d.servers.length;
    $('timestamp').textContent=new Date(d.updated_at*1000).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});
    $('live').textContent='● ПОЛУЧЕНО';$('live').classList.add('ok');
    $('notice').textContent=d.answered===d.servers.length?'Обновление каждые 30 секунд':'Часть серверов не ответила. Сумма учитывает только полученные данные.';
    history=history.filter(p=>p&&Number.isFinite(p.time)&&p.time>=Date.now()/1000-86400).slice(-2879);
    if(!history.length||history.at(-1).time!==d.updated_at){history.push({time:d.updated_at,total:d.total,values:Object.fromEntries(d.servers.map(s=>[s.name,s.players]))});try{localStorage.setItem(storageKey,JSON.stringify(history));}catch(_){}}
    draw();render();
  }catch(e){$('live').textContent='● НЕТ СВЯЗИ';$('live').classList.remove('ok');$('notice').textContent=(data?'Данные устарели. ':'')+e.message;}
  finally{busy=false;$('refresh').disabled=false;}
}
document.querySelectorAll('[data-filter]').forEach(b=>b.addEventListener('click',()=>{filter=b.dataset.filter;document.querySelectorAll('[data-filter]').forEach(x=>x.classList.toggle('active',x===b));render();}));
$('sort').addEventListener('change',render);$('refresh').addEventListener('click',refresh);draw();refresh();setInterval(()=>{if(!document.hidden)refresh();},30000);
