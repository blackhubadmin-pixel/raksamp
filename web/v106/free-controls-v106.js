(()=>{'use strict';
const D=window.NEON_FREE_DATA,A=D.assets,paid=window.NEON_PAID_CASES||[],star='assets/star.52d3d82d53c4e99522a3.png',channel='https://t.me/dyrkatesta',screen=document.querySelector('#fc-screen'),sheet=document.querySelector('#fc-sheet'),fmt=n=>Number(n).toLocaleString('ru-RU'),KEY='neon-case-free-v9',DAY=86400000,TICKET_COST=10,TASK_REWARD=1000;
const store=window.NeonPlayerStore||localStorage;
let state={tickets:0,lastDaily:0,subscribed:false,taskClaimed1000:false,inventory:[]};try{const x=JSON.parse(store.getItem(KEY)||'null');if(x){state={...state,...x};if(!Number.isSafeInteger(state.tickets)||state.tickets<0)state.tickets=0;if(!Array.isArray(state.inventory))state.inventory=[];if(!Number.isFinite(state.lastDaily))state.lastDaily=0}}catch{}
let finishSpin=null, leaveSpin=null, selectedGift=null;
let page='',kind='daily',selectedPaid=null,catalogScroll=0,spinning=false,animation=null,visited=false,taskVisited=false,taskBack='';
const save=()=>{try{store.setItem(KEY,JSON.stringify(state))}catch{}};
const img=(src,cls='')=>`<img ${cls?`class="${cls}"`:''} src="${src}" alt="">`;
const btn=(label,action,extra='')=>`<button type="button" class="fc-btn ${extra}" data-fc="${action}">${label}</button>`;
const header=()=>`<header class="fc-head"><button type="button" class="fc-back" data-fc="back" aria-label="Назад"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M20 12H4m7-7-7 7 7 7" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg><span>Назад</span></button><span class="fc-brand">Neon Case <small>DEMO</small></span></header>`;
const balances=()=>`<div class="fc-balances"><button class="fc-balance" data-fc="topup">${img(star)}<span data-fc-stars>${fmt(window.NeonTopup.getBalance())}</span><span class="fc-plus">+</span></button><button class="fc-balance" data-fc="need">${img(A.ticket)}<span data-fc-tickets>${fmt(state.tickets)}</span><span class="fc-plus">+</span></button></div>`;
const variantChip=p=>p.variant?`<span class="pc-variant ${p.backdrop==='black'?'pc-black':'pc-onyx'}" style="background-image:${p.variantGradient||'none'}">${p.variant}</span>`:'';
const prize=p=>`<div class="fc-prize ${p.image?'fc-gift':'fc-stars'}">${p.image?img(p.image)+variantChip(p)+`<span class="fc-price">${img(star)}${fmt(p.price)}</span>`:img(star)+`<span>${fmt(p.price)}</span>`}</div>`;
// Fixed-size raster background boxes; no SVG or IMG elements in case controls.
const controlIcon=src=>`<span class="fc-control-v101" aria-hidden="true" style="display:inline-block!important;box-sizing:border-box!important;width:24px!important;height:24px!important;min-width:24px!important;max-width:24px!important;min-height:24px!important;max-height:24px!important;flex:0 0 24px!important;overflow:hidden!important;margin:0!important;padding:0!important;border:0!important;background:transparent url('${src}') center / contain no-repeat!important;"></span>`;
const gearIcon=controlIcon('data:image/png;base64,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');
const giftIcon=controlIcon('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAGAAAABgCAYAAADimHc4AAAABmJLR0QA/wD/AP+gvaeTAAAE9klEQVR4nO2dzWsdVRjGf2+VkFprNSBIExQ3Kt0o0tKKi9b6B7SbCi5K7NqNddHYIogbQYTmPzALd0pp0yK4EPEroCIYQdS6kEijXZR8tGlqa6yPizMFbTOTmbnv3HvPnfODu7jDnOeceZ8752vOnAuJRCKRSCQSiUQikWgfkoYknZS0mH1OShqKRT96JE3qTqYc9afW0Z/00o8eSQvrBEiSxh20x3O0FzzKPhAUGHBV0o4OdHdkGsmAInKqoFv8IGlLDc0tWdo8UhV0C0mbJc0WBOvdGppTG5h6TxPXEi2SHpN0pSBopdsDSS8W6HRUrQ00HoHzNLKVqIOqQw1UZa2jkyB2Yl7iP6hGNaJU7/tSJaB1DOsXrJPEkh4ADgIHgCeAMaBynz0yVoF54CfgLHDGzJbqitUyQNJm4ChwDNhWN/MB4TLwNjBpZterJq5sgKQxYBp4umraAedb4KCZ/V4lUSUDsuB/BYxWSdci5oE9VUzYVPbErNqZJgW/iDHgtKThsglKGwC8Sqp2yrALeMVVUdKIpMsF3bzTkvapxqxlbCjMsj4n6WxBPJYk3e+Z6ZGCzCbcMooMSSe6MvbIfuHrccYtk0iRdC4nNqc8Mzmfk8k+t0wiRaE6Wo+fPTNZycnkXrdMIkXS1pzYrJRJX6UXtB4dTWUMCHkx+KdM4rIG/JFzfGfJ9IPMrpzjeTH7H2UN+DHn+NGS6QeZvBjkxaw6Ku6GnnDLKDIkvV4QF9du6Iik5YLMzkna34ZGOWt0n5f0YUE8FlVyIFa6EZV0HHirdsnbxTEze6fMiVUMGAa+IDW8G/E1sNfMbpQ5uep09ChhOnqsRsHawAXCdHSpHhBUHAdk89y7gW8qFqwNfAc8WyX4UGMglmWwFzhOeBzXdpaBCeAZM7tQNbHHQ/kDgNta/sh4CZg2s+W6Ai5TCZLkoRMbZtZx/DqdC0p0SKwG/EWod0ezz2vZsXZSMCJsijuewkma6HYhPGIXaxuw3cwu3laGh4CLOec3gkcbEKUBeRfeL+WoQqxtwMCQDOgxyYAekwzoMcmAHpMM6DHJgB6TDKiPy5jDy4A2zoYmA3pMqZVvG5EMqE9f3QEuv4bI6CsD2ngHpCqox/TVHfC3k05M3PQQ8TLgTyedmLjmIeJlwKqTTky4XLOXAVeddGLC5ZrTHVCfvroDkgE18TKgjZugLnqIeBkw76QTE795iHgZMOekExNzHiJeBsw66cSEyzV7LczaSqgT7/bQ24g+WJi1BoyYWcddUZc7wMxWCO+PtYXPPIIPvo8k33fU6nc+8BJy2+tBYVfaOeBBL80CRm9/F0vhBcJu9MYWgEfMrK/GAZjZNeBNL70NOFzyWBO84RV8dyRtkjTThaX5NxTeB9iefSayY03zpSTXlSTu281IepzwsvKgbei6DOw2s188Rd3XBZnZecJ2xoP0ytAacMg7+NDQwiwz+xQ4Qih47KwB42b2cRPije54JWk/cArw28Kxu6wAL5jZR01l0OjSRDP7BNgDzDSZT0PMADubDH7XUOgdvSzpUhd6Kp1ySaGsXVk329VN9xQGa4eBQ4T9Jroyd1SCNeBzwmj+PTPr2iKDnu16qDCB9yTwFPAo8DChrdgGDBP+COI+4C5giOp/DLFK6IndBK5k368TNhhZImwt8yvwPTDrNbeTSCQSiUQikUgkEok+518Drv6Sj7UolQAAAABJRU5ErkJggg==');
const ticketIcon=controlIcon('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAGAAAABgCAYAAADimHc4AAAABmJLR0QA/wD/AP+gvaeTAAAFQ0lEQVR4nO2cXYgWVRjHf/+srDQtMth2pcyyqOyDLgq8UCPrwrroKpASKgsMi+hCNkK66C6okJAyL4w+rKg7KSyFsjXpIqjsg6ysDHErqou0zHXTp4uZxY/2fefMzJndnZnnB8PyDs858+d59pyZ85wPcBzHcRzHcRzHcRzHcRzHcRzHcSpFZQqbWS+wALgYmJ1e04EzgcnAGcDpwGldRUij6jAzK6MvAgeBf4ADwBCwH/gT+CG9dgEfSBos+oBCATCzq4EngJuL1nGciIkbgBAM2Az0S9qRt3Bu55nZCuApkv/wKNQ8ACMMAQ9Lei5PoZPyGJtZP7CGiM5vEJOBZ81sZZ5CwS3AzBYDb+UpEyyiGS1gBANuk7QxxDjImWY2FfgO6CkhrLOIZgUAYBCYI+lAlmFoF/QAFTm/ofQCK0IMQ1vATuDSMoq6imheCwDYKemyLKPMAJjZHODbKJI6iWhmAAAulLS7m0FIF3RNHC2t5Nosg5AAnBtBSFuZkWUQEoDon50tYlKWQUgAfo4gpK38kmUQEoCPIwjpSprUO/FeX9XPHQM+yTLIDICkPcD2KHI6szTwXp0YkPRTllHoOGARScavqvfBIeAx4OX091LgceDUip5XNQbcKOn9LMM8uaB1wH1lVLWItZLuDzHME4ApwA7goqKqWsJu4CpJ+0OMg9PRkv4G7gGGi+lqBcPA0lDnQ875AEkDwPK8qlrEg5I+zFMgVwAAJK0nmZRxjme1pOfzFio6JzwJ2AgsLlK+gWwGbpH0b96CuVsAgKTDwB3AV0XKj8IhoB/oS69H0nt14Evg9iLOL42ZnW9me608/aPU3R+h3qrZY2Yzy/iw9MDKzOYC24CzSlTTK+m4nJOZ9TCx81D7gPlFlqIcS5SRrZktBN6h4GqJGk7IDJP0+VvKVlToHXAikrYCd5EMwZuOAffGcD5ECgCApNdJ8jlNZ5Wkl2JVFj25ZmavAktyiahPF7RB0p0xK6wiADOAveTIZNYkAENAn6Q/YlYarQsaQdLvxBsfTCS+iO18qCAAKblaltVjRqySuZDoAUi7oMtzFqvDjNhcMztnvEVkYmavFRhRDlky8u1Nr/703kTjlfH2b1fMbNV4e2gMeDSmz6L1a2a2BNgQs84JigF3S3oxRmWxUhE3AJtoz8aNYeBWSZvLVhQjGXclMEC5ZFwd2U+SjPusTCVld0nOBD4CSqVka8wgMC9k/U8nCn+GmtnZJDNBbXU+JBsx3jazwq2/UADM7GTgTSBzA0IgdZ4RuwJ4I/XJ2GBmayJ/2tV1RuxYnhkr5y+rQPx5ozynp4LnVE3uJTt5czYLgC3AKXkf1FVEPbKhIQyTrAndFlogz9LEacDnwAUFhHUX0ZwAQFVLE4GnqcD5DWQW8GSocejy9JtIPjkroWEtAJJ0xSJJ72UZhgZgOzCvrKqOIpoXAIBtkuZnGYXsE54F/BhDUUcRzQwAwKysUXLIOyBzr6vTkSj7hP/3je4Ek3m+RkgA6t4NjCeHswxCAvBbBCFtJdN3IQH4NIKQtpLpu5B9wruAb6LIaRdfZ52UAuEj4RfKaWkl60OMQgdiU0iOLKvki6iB44C9wCXRjixLt6guA46UFNYGjgDLQpwP+fYJbyKZqXK6s1LSu6HGRQ5uXQ6sxg9uPZGDwEOS1uUpVGSf8FrgOpJ1QN4lJT7YBFyf1/lQfllKD7CQ5PyI2enf6cA0klmzqRw9xLuziInbAkYO7f6LZLZrH8nh3d9z9PDurZJ+HTeFjuM4juM4juM4juM4juM4juM4Tnf+A+9WLqKKG123AAAAAElFTkSuQmCC');
const whiteStar=controlIcon('data:image/png;base64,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');
const spinLabel=()=>kind==='paid'?`<span>Крутить за</span>${whiteStar}<span>${selectedPaid.price}</span>`:kind==='daily'?'Крутить бесплатно':`<span>Крутить за</span>${ticketIcon}<span>10</span>`;
const chevron=up=>`<div class="fc-chevron"><svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="${up?'M6 15l6-6 6 6':'M6 9l6 6 6-6'}" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></div>`;
const tg=window.Telegram?.WebApp;
const nativeBack=tg&& (tg.initData||(tg.platform&&tg.platform!=='unknown')) && typeof tg.BackButton?.show==='function' && typeof tg.BackButton?.hide==='function' && typeof tg.BackButton?.onClick==='function' && (!tg.isVersionAtLeast||tg.isVersionAtLeast('6.1')) ? tg.BackButton : null;
let nativeBackBound=false;
function syncBack(){
 if(!nativeBack||!nativeBackBound)return;
 const visible=(!screen.hidden&&page!=='paid-list'&&page!=='profile')||(sheet.open&&!sheet.classList.contains('np-gift-sheet'));
 try{if(visible)nativeBack.show();else nativeBack.hide();
 screen.classList.toggle('fc-native-back',visible&&!screen.hidden&&page!=='paid-list');
 }catch(_){screen.classList.remove('fc-native-back')}
}
function goBack(){
 if(sheet.open){closeSheet();return}
 if(screen.hidden)return;
 if(spinning){if(!leaveSpin)return;leaveSpin()}
 if(page==='upgrade'){upgradeStake=[];upgradeTarget=null;upgradeResult=null;if(upgradeOrigin==='profile')profile();else hide()}
 else if(page==='roulette')hide();
 else if(page==='tasks'&&taskBack)roulette(taskBack);
 else hide();
}
function closeSheet(){if(sheet.open)sheet.close();sheet.classList.remove('np-gift-sheet','nu-picker','nu-target-picker');selectedGift=null;syncBack()}
function showSheet(title,body,close=true){closeSheet();sheet.innerHTML=`${close?'<button type="button" class="fc-x" data-fc="dismiss" aria-label="Закрыть">×</button>':''}${title?`<h2>${title}</h2>`:''}${body}`;sheet.showModal();syncBack()}
function inert(on){for(const s of ['.panel','.header','.bottom'])document.querySelector(s).inert=on}
function cancelMotion(){if(animation){animation.cancel();animation=null}}
function hide(){if(spinning)return;caseWinGift=null;cancelMotion();closeSheet();screen.hidden=true;screen.classList.remove('pc-catalog-mode','fc-profile-mode','nu-mode');screen.innerHTML='';page='';inert(false);syncBack()}
function list(){hide();showSheet('Бесплатно',`<button class="fc-banner" data-fc="contests">${img(A['999karat'])}<span><b>Получайте подарки за участие!</b><small>Розыгрыши — скоро</small></span><span>›</span></button><div class="fc-casegrid">${['daily','tickets'].map(k=>`<button class="fc-casecard" data-fc="${k}">${img(A[k])}<span class="fc-caseinfo">${k==='daily'?'Daily':'Tickets'}<span ${k==='tickets'?'class="fc-ticket-price"':''}>${img(k==='daily'?star:A.ticket)}${k==='daily'?'0':'10'}</span></span></button>`).join('')}</div>`)}
function base(p,neutral,html){caseWinGift=null;cancelMotion();closeSheet();page=p;screen.classList.toggle('fc-neutral',neutral);screen.classList.toggle('pc-catalog-mode',p==='paid-list');screen.classList.toggle('fc-profile-mode',p==='profile');screen.classList.toggle('nu-mode',p==='upgrade');screen.classList.remove('pc-paid');screen.style.removeProperty('--pc-bg');screen.hidden=false;screen.innerHTML=header()+html;inert(true);syncBack()}
function paidCatalog(reset=false){
 if(reset)catalogScroll=0;selectedPaid=null;kind='paid';
 base('paid-list',true,`<section class="pc-sheet" role="dialog" aria-modal="true" aria-labelledby="pc-heading"><div class="pc-sheet-head"><h2 id="pc-heading">Кейсы</h2><button class="pc-close" type="button" data-fc="back" aria-label="Закрыть"><span aria-hidden="true"></span></button></div><div class="pc-scroll"><div class="pc-catalog">${paid.map((c,i)=>`<button type="button" class="pc-card" data-fc="paid-case" data-index="${i}" aria-label="${c.name}, ${c.price} тестовых звёзд"><div class="pc-art">${img(c.image)}${c.tags.length?`<div class="pc-tags">${c.tags.map(t=>`<span class="${t==='Black'?'pc-black':t==='Onyx'?'pc-onyx':'pc-new'}">${t}</span>`).join('')}</div>`:''}</div><div class="pc-meta"><h3>${c.name}</h3><span class="pc-cost">${img(star)}<span>${fmt(c.price)}</span></span></div></button>`).join('')}</div></div></section>`);
 screen.querySelector('.pc-scroll').scrollTop=catalogScroll;
}
function nav(){let nav=document.querySelector('.bottom').cloneNode(true);nav.removeAttribute('inert');nav.inert=false;nav.className='fc-tasknav';nav.querySelectorAll('.tab').forEach(b=>{b.classList.toggle('active',b.dataset.section===(page==='tasks'?'Задания':'Профиль'));b.removeAttribute('aria-current');if(b.classList.contains('active'))b.setAttribute('aria-current','page');b.dataset.fc='nav';});return nav}
function taskScreen(back=''){taskBack=back;base('tasks',true,balances()+`<div class="fc-scroll"><h2>Задания</h2><p>Зарабатывайте билеты, выполняя несложные задания. Эти билеты можно использовать для открытия бесплатного кейса.</p><div class="fc-task">${img(A.robot)}<div class="fc-task-info">Подпишитесь на наш канал<small>${img(A.ticket)} ${TASK_REWARD}</small></div><button class="fc-btn" data-fc="task-start" ${state.taskClaimed1000?'disabled':''}>${state.taskClaimed1000?'✓ Готово':'Начать'}</button></div><p style="font-size:11px">Тестовое задание · @dyrkatesta</p></div>`);screen.append(nav())}
const profilePlus='<svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9.75" fill="currentColor"/><path d="M8 12h8m-4-4v8" stroke="#626468" stroke-width="1.5" stroke-linecap="round"/></svg>';
const profileCopy='<svg width="24" height="24" viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="4.5" y="2.5" width="12.5" height="15.5" rx="3" stroke="currentColor" stroke-width="1.8"/><path d="M19.5 8v10a3.5 3.5 0 0 1-3.5 3.5H10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
const profileGram='<img class="np-ton" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAMAAACdt4HsAAAAwFBMVEUwofX9/v4AAAAom/EA//9mufcsl+ctmepVqv8sluUAf/8smOfU6/wslNQAAP8sk+ONy/k/f78skd1Gq/Y/f/8sluRYs/cAVaoAf391wPis2fook+Q/v/8al/QzZswtj94qkt+d0vq+4vwAf78shdIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABXbaq4AAAAQHRSTlP+/wD6Af+LzwNrArL/EAE1/wQp/wRb/wMC//8TBP8FJ2D//wQXAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAv2+ypgAAAntJREFUeNq1l2lj2yAMhmVEwAc+4txp1nbd/v9vHNjNgZAcJ+n0IW1c3qeWEEgClZheh89+YyqLg9nKbNrwbK3T1ZDIc6V2rbEIkaE17U6pXN8DeHldWGDNFvWwYAJQalUbBNHQ/FW6lAFLpYoJ+YAohmU8IFe9hbtme5U3HMC/2r1/f3mJUqeAfaMMzDSjmj0FaF1XMNuqWusYoMv3B/SBcPZiBDS5ekjvCedIjoD1fP+vcVhfAbkq4GH7HJMyAErV4uMA7FU5Apq8tPCE2X0+Ap5yIFgRnACfAW/UAX8HMK+cPMQ3nw3gjwbdAYTOuYyYcx1gshNLBbqp6d2xzQTb0pV1o+FEI4CrTLQV0iicQP8hW4BfMuCLAOxSg2qJ/pBN2IEQWh9EGkLuzX9ffiWBNApIEuEx1btf17AeY4DdwUf0BBf8e193dRGv72Fz14HMr+tuv93aBsw9B7IO/dY6wQkD1XQKuW7Ye4TFkU2nCqIY0gR2WzifAP/z2w8XRfF2W9IUcCsGECUDRoAum+NCCIoA4E9BCGLk3EoC8FlAtzHOhBggEA6ILpMyieQ2S7hNZaL3cnqYF9OHaUEPNNCKJMRB0Ht5UpKmCIneyzcwn5DqvbzH2QRGjx+wY6oST2D0YEtg6zJH4PThSqOXqkRg9eFS1Us7h8Drw7V+EkprTOD1Y2FJShtDEPRDaWOKa0IQ9GNx5co7IUj67/I+0WCMBEl/bjA8YW9FgnOi3pah0xubrF5ahADin9pzkxWc+HyyQ/qpRvP1Vtc32/VjzfZ73Gy/3u6/PnC8PvIMkZw7dP2vsW/O4FlPDp6vj74/MHxfxv82Hv97afz/B3V8HO5gDNs5AAAAAElFTkSuQmCC" alt="" width="20" height="20">';
function profileInventory(gifts){
 if(!gifts.length)return '<div class="np-empty"><p>У вас ничего нет</p><button type="button" class="np-add-empty" aria-disabled="true">'+profilePlus+'Добавить подарок</button></div>';
 const total=gifts.reduce((a,p)=>a+(Number.isFinite(Number(p.price))?Math.max(0,Number(p.price)):0),0);
 const estimate=(total*.0163).toLocaleString('ru-RU',{minimumFractionDigits:2,maximumFractionDigits:2});
 return `<div class="np-values" aria-label="Тестовая стоимость подарков"><span>${img(star)}${fmt(total)}</span><span title="Условная демо-оценка, не рыночный курс">${profileGram}${estimate}</span></div><div class="np-grid"><button type="button" class="np-add-card" aria-disabled="true">${profilePlus}<span>Добавить<br>подарок</span></button>${gifts.map(p=>`<button type="button" class="np-gift" data-fc="profile-gift" data-index="${state.inventory.indexOf(p)}" aria-label="${escapeText(giftName(p))}">${img(escapeText(p.image))}${p.variant?`<span class="np-variant ${p.backdrop==='black'?'pc-black':'pc-onyx'}">${escapeText(p.variant)}</span>`:''}</button>`).join('')}</div>`;
}
function profile(){
 const gifts=state.inventory.filter(p=>p&&typeof p.image==='string'&&p.image.startsWith('assets/'));
 base('profile',true,`<div class="np-scroll">${balances()}<section class="np-ref" aria-label="Демонстрационная реферальная статистика"><h2>Приглашай друзей и<br>получай <span>10%</span> от их<br>пополнений!</h2><p>А так же по ${img(A.ticket)} 5 за каждого, но не более 30 в день</p><div class="np-stats"><div><strong>67</strong><small>Приглашено</small></div><div><strong>6,7</strong><small>Заработано</small></div></div><div class="np-ref-actions"><button type="button" aria-disabled="true">Пригласить</button><button type="button" aria-label="Копировать" aria-disabled="true">${profileCopy}</button></div></section><section class="np-inventory"><h2>Ваши подарки${gifts.length?` <span>· ${gifts.length}</span>`:''}</h2>${profileInventory(gifts)}</section></div>`);
 screen.append(nav());
}
function giftName(p){return window.NEON_WIN_NAMES?.[p.image.split('/').pop()]||p.name||'Подарок'}
const giftLock='<svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 10V7a6 6 0 0 1 12 0v3" fill="none" stroke="currentColor" stroke-width="2.6"/><rect x="3" y="9" width="18" height="13" rx="4" fill="currentColor"/><circle cx="12" cy="15" r="2" fill="#626468"/></svg>';
function openGift(index){
 if(page!=='profile'||!Number.isSafeInteger(index)||index<0)return;
 const p=state.inventory[index];
 if(!p||typeof p.image!=='string'||!p.image.startsWith('assets/'))return;
 closeSheet();
 selectedGift={index,item:p};
 const amount=Number(p.price);
 const valid=Number.isSafeInteger(amount)&&amount>0;
 const price=valid?fmt(amount):'0';
 const estimate=((valid?amount:0)*.0163).toLocaleString('ru-RU',{minimumFractionDigits:2,maximumFractionDigits:2});
 sheet.classList.add('np-gift-sheet');
 sheet.innerHTML=`<button type="button" class="fc-x np-detail-close" data-fc="dismiss" aria-label="Закрыть"><span aria-hidden="true"></span></button><div class="np-detail-art">${img(escapeText(p.image))}</div><h2>${escapeText(giftName(p))}</h2>${p.variant?`<div class="np-detail-variant"><span class="${p.backdrop==='black'?'pc-black':'pc-onyx'}">${escapeText(p.variant)}</span></div>`:''}<div class="np-detail-values" aria-label="Тестовая стоимость"><span>${img(star)}${price}</span><span title="Условная демо-оценка">${profileGram}${estimate}</span></div><div class="np-detail-actions">${btn('Улучшить','gift-upgrade')}<button type="button" class="fc-btn fc-secondary" data-fc="gift-sell" ${valid?'':'disabled'}>Продать за ${whiteStar}<span>${price}</span></button><button type="button" class="fc-btn fc-secondary np-withdraw" disabled>Вывести <span class="np-lock">${giftLock}Никогда</span></button></div><p class="np-detail-note" hidden role="status"></p>`;
 sheet.showModal();syncBack();
}
function sellGift(){
 if(page!=='profile'||!sheet.open||!selectedGift)return;
 const {index,item}=selectedGift;
 if(state.inventory[index]!==item)return;
 const amount=Number(item.price),balance=window.NeonTopup.getBalance();
 if(!Number.isSafeInteger(amount)||amount<=0||!Number.isSafeInteger(balance)||balance>Number.MAX_SAFE_INTEGER-amount)return;
 const button=sheet.querySelector('[data-fc="gift-sell"]');
 if(button)button.disabled=true;
 // Consume the current selection before crediting so repeated clicks cannot duplicate the sale.
 selectedGift=null;
 if(!window.NeonTopup.creditReward(amount)){selectedGift={index,item};if(button)button.disabled=false;return}
 const scroll=screen.querySelector('.np-scroll')?.scrollTop||0;
 state.inventory.splice(index,1);save();closeSheet();profile();
 const panel=screen.querySelector('.np-scroll');if(panel)panel.scrollTop=scroll;
}

let upgradeStake=[],upgradeTarget=null,upgradeResult=null,upgradeOrigin='home';
const upValid=p=>p&&typeof p.image==='string'&&p.image.startsWith('assets/')&&Number.isSafeInteger(Number(p.price))&&Number(p.price)>0;
const upSum=()=>upgradeStake.reduce((sum,i)=>sum+Number(state.inventory[i]?.price||0),0);
const upEligible=(sum,p)=>sum>0&&upValid(p)&&sum*5<=Number(p.price)*4;
const upChance=()=>upgradeTarget&&upEligible(upSum(),upgradeTarget)?upSum()/Number(upgradeTarget.price)*100:0;
const upTypes=[['regular','Обычные'],['onyx_black','Onyx Black'],['black','Black']];
function upType(p){
 const value=String(p.variant||p.backdrop||'').toLowerCase().replace(/[_-]/g,' ').trim();
 return value.includes('onyx')?'onyx_black':value.includes('black')?'black':'regular';
}
const upCatalog=()=>{
 const unique=new Map();
 for(const p of [...paid.flatMap(c=>c.prizes||[]),...Object.values(D.prizes||{}).flat(),...(window.NEON_GIFTS||[]).map(p=>({...p,price:Number(p.value||p.price)}))]){
  if(!upValid(p))continue;
  const type=upType(p),key=p.image.split('/').pop()+'|'+type,price=Number(p.price),previous=unique.get(key);
  if(!previous||price<previous.price)unique.set(key,{...p,price,variant:type==='regular'?'':type==='black'?'Black':'Onyx Black',backdrop:type==='regular'?'':type});
 }
 return [...unique.values()].sort((a,b)=>a.price-b.price);
};
let upCategory='regular';
const upPlus=(label,action,disabled=false)=>`<button type="button" class="nu-plus" data-fc="${action}" ${disabled?'disabled':''}>${profilePlus}<span>${label}</span></button>`;
function upItem(p,action,index){return `<button type="button" class="nu-item" data-fc="${action}" data-index="${index}" aria-label="${escapeText(giftName(p))}">${img(escapeText(p.image))}${p.variant?`<span class="nu-variant ${p.backdrop==='black'?'pc-black':'pc-onyx'}">${escapeText(p.variant)}</span>`:''}<span class="nu-price">${img(star)}${fmt(p.price)}</span></button>`}
function startUpgrade(index=null){
 if(spinning)return;
 upgradeOrigin=page==='profile'?'profile':'home';
 upgradeStake=Number.isSafeInteger(index)&&upValid(state.inventory[index])?[index]:[];
 upgradeTarget=null;upgradeResult=null;upCategory='regular';renderUpgrade();
}
function renderUpgrade(){
 upgradeStake=upgradeStake.filter(i=>upValid(state.inventory[i])).slice(0,5);
 const sum=upSum();if(!upEligible(sum,upgradeTarget))upgradeTarget=null;
 const chance=upChance(),risk=chance>0?(chance>=65?'Хороший шанс':chance>=35?'Умеренный риск':'Высокий риск'):'';
 const arc=chance*3.6;
 const left=upgradeStake.map(i=>upItem(state.inventory[i],'nu-remove',i)).join('')+(upgradeStake.length<5?upPlus('Ставка','nu-stake'):'');
 const label=!sum?'Выбрать свой подарок':!upgradeTarget?'Выбрать цель':'Улучшить';
 base('upgrade',true,`<div class="nu-scroll"><div class="fc-balances"><button class="fc-balance" data-fc="topup">${img(star)}<span data-fc-stars>${fmt(window.NeonTopup.getBalance())}</span><span class="fc-plus">+</span></button></div><div class="nu-center"><div class="nu-wheel"><svg viewBox="0 0 310 310" aria-hidden="true"><circle cx="155" cy="155" r="140" fill="none" stroke="#ffffff1a" stroke-width="30"/><circle class="nu-arc" opacity="${chance?1:0}" cx="155" cy="155" r="140" fill="none" stroke="#1fc27e" stroke-width="30" pathLength="100" stroke-dasharray="${chance} 100" transform="rotate(${90-arc/2} 155 155)"/></svg><div class="nu-chance"><span>Шанс</span><strong>${chance?chance.toFixed(2).replace('.',','):'0'}%</strong>${risk?`<small class="${chance>=65?'nu-risk-good':''}">${risk}</small>`:''}</div><div class="nu-pointer-orbit" style="transform:rotate(${chance?180:0}deg)"><svg viewBox="0 0 29 29" aria-hidden="true"><path fill="white" d="M6.74 22.41 4.52 18.59Q3 16.5 4.52 14.36L9.16 6.4Q14.3-4.6 19.52 6.4L24.16 14.36Q25.7 16.5 24.16 18.59L21.94 22.41ZM14.32 18.89a3.47 3.47 0 0 0 1-6.8V8a1 1 0 0 0-2 0v4.09a3.47 3.47 0 0 0 1 6.8ZM6.74 24.41h15.2v1q0 3.38-3.4 3.38h-8.4q-3.4 0-3.4-3.38Z" fill-rule="evenodd"/></svg></div></div><div class="nu-slots"><div class="nu-stakes ${upgradeStake.length?'nu-selected':''}" data-count="${upgradeStake.length}">${left}</div><div class="nu-target">${upgradeTarget?upItem(upgradeTarget,'nu-target',0):upPlus('Цель','nu-target',!sum)}</div></div><div class="nu-quick">${['X2','X4','X8','35%','55%','75%'].map((v,i)=>`<button type="button" data-fc="nu-quick" data-index="${i}" ${sum?'':'disabled'}>${v}</button>`).join('')}</div></div></div><div class="nu-actions">${btn(label,'nu-run')}</div>`);
}
let upTargets=[];
function renderTargetPicker(){
 const entries=upTargets.map((p,i)=>({p,i})).filter(({p})=>upType(p)===upCategory);
 const host=sheet.querySelector('.nu-target-list');
 if(!host)return;
 host.innerHTML=entries.length?`<div class="nu-picker-grid">${entries.map(({p,i})=>upItem(p,'nu-pick-target',i)).join('')}</div>`:'<div class="nu-empty"><p>Нет подходящих подарков</p></div>';
 host.scrollTop=0;
 sheet.querySelectorAll('[data-fc="nu-category"]').forEach(b=>{const active=b.dataset.type===upCategory;b.classList.toggle('active',active);b.setAttribute('aria-pressed',String(active))});
}
function upgradePicker(target=false){
 if(target&&!upSum())return;
 if(!target&&upgradeStake.length>=5)return;
 closeSheet();sheet.classList.add('nu-picker');
 if(target){
  upTargets=upCatalog().filter(p=>upEligible(upSum(),p));
  if(upgradeTarget)upCategory=upType(upgradeTarget);
  sheet.classList.add('nu-target-picker');
  sheet.innerHTML=`<div class="nu-picker-head"><button type="button" class="fc-x" data-fc="dismiss" aria-label="Закрыть">×</button><h2>Выберите цель</h2><div class="nu-category-tabs" role="group" aria-label="Тип подарков">${upTypes.map(([type,label])=>`<button type="button" data-fc="nu-category" data-type="${type}" aria-pressed="false">${label}</button>`).join('')}</div></div><div class="nu-target-list"></div>`;
  renderTargetPicker();
 }else{
  const entries=state.inventory.map((p,i)=>({p,i})).filter(({p,i})=>upValid(p)&&!upgradeStake.includes(i));
  sheet.innerHTML=`<button type="button" class="fc-x" data-fc="dismiss" aria-label="Закрыть">×</button><h2>Выберите ставку</h2>${entries.length?`<div class="nu-picker-grid">${entries.map(({p,i})=>upItem(p,'nu-pick-stake',i)).join('')}</div>`:`<div class="nu-empty"><p>У вас ничего нет</p><button type="button" class="np-add-empty" aria-disabled="true">${profilePlus}Добавить подарок</button></div>`}`;
 }
 sheet.showModal();syncBack();
}
function upgradeQuick(index){
 const sum=upSum();if(!sum)return;
 const factor=[2,4,8,100/35,100/55,100/75][index];if(!factor)return;
 const eligible=upCatalog().filter(p=>upEligible(sum,p));
 upgradeTarget=eligible.reduce((best,p)=>!best||Math.abs(p.price-sum*factor)<Math.abs(best.price-sum*factor)?p:best,null);
 renderUpgrade();
}
function upgradeRun(){
 if(spinning)return;
 if(!upgradeStake.length){upgradePicker();return}
 if(!upgradeTarget){upgradePicker(true);return}
 const chance=upChance(),target=upgradeTarget;
 if(!chance||chance>80||upgradeStake.length>5||new Set(upgradeStake).size!==upgradeStake.length||!upgradeStake.every(i=>upValid(state.inventory[i])))return;
 const random=Math.random(),success=random<chance/100;
 // Demo-only inventory, resolve once before playing the animation.
 const indices=upgradeStake.slice().sort((a,b)=>b-a);
 for(const i of indices)state.inventory.splice(i,1);
 const reward=success?{...target,price:Number(target.price),gift_id:window.NeonGiftId()}:null;
 if(reward)state.inventory.push(reward);
 save();upgradeResult={success,reward};
 upgradeStake=[];upgradeTarget=null;
 spinning=true;screen.querySelectorAll('button').forEach(b=>b.disabled=b.dataset.fc!=='back');
 const orbit=screen.querySelector('.nu-pointer-orbit');
 const width=chance*3.6;
 const stop=success?180-width/2+(random/(chance/100))*width:(180+width/2+((random-chance/100)/(1-chance/100))*(360-width))%360;
 let done=false;
 function finish(show){if(done)return;done=true;leaveSpin=null;finishSpin=null;cancelMotion();spinning=false;if(show)showUpgradeResult()}
 leaveSpin=()=>finish(false);
 try{animation=orbit.animate([{transform:'rotate(180deg)'},{transform:'rotate('+(180+360*5+((stop-180+360)%360))+'deg)'}],{duration:6400,easing:'cubic-bezier(.12,.68,.12,1)',fill:'forwards'});animation.finished.then(()=>finish(true)).catch(()=>finish(true))}catch(_){finish(true)}
}
function showUpgradeResult(){
 const r=upgradeResult;if(!r)return;
 if(!r.success){upgradeResult=null;renderUpgrade();showUpgradeLoss();return;}
 base('upgrade',true,`<div class="nu-result ${r.success?'nu-success':'nu-fail'}"><div class="nu-result-inner"><h1>${r.success?'Вы выиграли!':'Не повезло!'}</h1>${r.reward?`<div class="nu-result-art"><div class="fc-rays"></div>${img(escapeText(r.reward.image))}</div><h2>${escapeText(giftName(r.reward))}</h2>${r.reward.variant?`<span class="nu-result-variant ${r.reward.backdrop==='black'?'pc-black':'pc-onyx'}">${escapeText(r.reward.variant)}</span>`:''}`:'<p>Тестовая ставка не сыграла</p>'}<div class="nu-result-buttons">${r.reward?btn('Поделиться <span class="win-x2">X2 шанс</span>','win-share','win-share')+btn('Продать за <svg class="nu-sell-star" width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M8.72211 7.50194L11.1473 2.67049C11.4277 2.11345 12.106 1.88988 12.6593 2.17029C12.8753 2.28018 13.0496 2.45828 13.1595 2.67807L15.452 7.339C15.6377 7.72173 16.0053 7.97941 16.4259 8.02867L21.2195 8.60465C21.8712 8.68423 22.3373 9.27916 22.2615 9.93473C22.2274 10.2038 22.1062 10.4539 21.9129 10.6433L18.1198 14.3835C17.9644 14.535 17.8924 14.7472 17.9189 14.9632L18.5517 20.0107C18.6427 20.7345 18.1311 21.3938 17.4111 21.4848C17.1383 21.5189 16.8655 21.4696 16.623 21.337L12.6176 19.1467C12.3258 18.9876 11.9772 18.9838 11.6854 19.1353L7.53224 21.265C6.94868 21.5643 6.23628 21.3294 5.93692 20.742C5.82323 20.5222 5.78534 20.2759 5.81945 20.0334L6.14912 17.7143C6.31206 16.5813 7.0131 15.5961 8.02865 15.0769L12.6365 12.7237C12.7578 12.6631 12.807 12.5115 12.7464 12.3865C12.6972 12.2917 12.5948 12.2349 12.4887 12.25L6.85016 13.061C5.98997 13.1822 5.11841 12.9397 4.44011 12.3865L2.56437 10.8555C2.03007 10.4198 1.94291 9.624 2.37869 9.08591C2.58332 8.83581 2.8751 8.67286 3.19341 8.63118L8.00592 8.01351C8.31286 7.97183 8.5819 7.78236 8.72211 7.50194Z"/><path fill="currentColor" d="M12.989 3.53063C12.5001 3.42074 11.981 3.65568 11.746 4.12557L9.31705 8.95703C9.17685 9.23744 8.91159 9.42691 8.60086 9.46859L3.78835 10.09C3.47762 10.1317 3.19342 10.2833 2.99258 10.522L4.77359 11.9772C5.33442 12.4357 6.06198 12.6365 6.77817 12.5342L12.413 11.7271C12.7464 11.6816 13.0723 11.8483 13.2201 12.1477C13.4134 12.5304 13.2618 13.0003 12.8791 13.1973L11.4088 13.9476L13.0837 13.7051C13.1898 13.69 13.2959 13.7468 13.3414 13.8415C13.4058 13.9666 13.3527 14.1182 13.2315 14.1788L8.6236 16.532C7.60804 17.0511 6.90701 18.0364 6.74406 19.1694L6.52807 20.6738C6.72512 20.8708 7.03585 20.9239 7.29352 20.7913L11.4391 18.6616C11.89 18.4305 12.4243 18.4381 12.8677 18.6806L16.8731 20.8708C17.0171 20.9504 17.1838 20.9807 17.3467 20.9618C17.7711 20.9087 18.0781 20.5146 18.025 20.0789L17.396 15.0276C17.3505 14.6487 17.4794 14.2735 17.7484 14.0083L21.5416 10.2682C21.606 10.2037 21.6553 10.1279 21.6894 10.0446L17.0208 9.48375C16.6002 9.43449 16.2364 9.17302 16.047 8.79408L15.8651 8.41893C15.4824 8.2522 15.1678 7.95663 14.9784 7.5739L12.989 3.53063Z"/></svg> '+fmt(r.reward.price),'nu-sell','fc-secondary'):''}${btn('Продолжить','nu-continue','fc-secondary')}</div></div></div>`);
}
function showUpgradeLoss(){
 const previous=screen.querySelector('.nu-loss-toast');if(previous)previous.remove();
 const toast=document.createElement('div');toast.className='nu-loss-toast';toast.setAttribute('role','status');
 toast.innerHTML='<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="8" fill="white"/><path d="m7 7 6 6m0-6-6 6" fill="none" stroke="#941d20" stroke-width="1.8" stroke-linecap="round"/></svg><span>Вы проиграли!</span>';
 screen.append(toast);
 setTimeout(()=>toast.remove(),2100);
}
function upgradeSell(){
 const p=upgradeResult?.reward,i=state.inventory.indexOf(p);if(i<0||!upValid(p))return;
 const amount=Number(p.price);if(window.NeonTopup.getBalance()>Number.MAX_SAFE_INTEGER-amount)return;
 if(!window.NeonTopup.creditReward(amount))return;
 state.inventory.splice(i,1);save();upgradeResult=null;renderUpgrade();
}

function remaining(){return Math.max(0,state.lastDaily+DAY-Date.now())}
function clock(ms){let s=Math.ceil(ms/1000);return [Math.floor(s/3600),Math.floor(s/60)%60,s%60].map(n=>String(n).padStart(2,'0')).join(':')}
function refresh(){screen.querySelectorAll('[data-fc-stars]').forEach(e=>e.textContent=fmt(window.NeonTopup.getBalance()));screen.querySelectorAll('[data-fc-tickets]').forEach(e=>e.textContent=fmt(state.tickets));let b=screen.querySelector('[data-fc="spin"]');if(b&&!spinning){let wait=kind==='daily'?remaining():0;b.disabled=wait>0;b.innerHTML=wait?`Через ${clock(wait)}`:spinLabel();}}
const pool=()=>kind==='paid'?selectedPaid.prizes:D.prizes[kind];
function roulette(k){kind=k;base('roulette',false,balances()+`<div class="fc-live">LIVE</div><div class="fc-wheel">${chevron(false)}<div class="fc-clip"><div class="fc-line"></div></div>${chevron(true)}</div><div class="fc-actions"><div class="fc-two">${btn(`${gearIcon}<span>Настройки</span>`,'settings','fc-secondary fc-iconbtn')}${btn(`${giftIcon}<span>Призы</span>`,'prizes','fc-secondary fc-iconbtn')}</div>${btn(spinLabel(),'spin')}</div>`);if(k==='paid'){screen.classList.add('pc-paid');screen.style.setProperty('--pc-bg',selectedPaid.background)}refresh();startIdle()}
function centerX(index){const clip=screen.querySelector('.fc-clip'),line=screen.querySelector('.fc-line');const first=line.firstElementChild;const width=first?first.getBoundingClientRect().width:140;const gap=parseFloat(getComputedStyle(line).columnGap)||24;return clip.clientWidth/2-width/2-index*(width+gap)}
function startIdle(){cancelMotion();const line=screen.querySelector('.fc-line');if(!line)return;const items=pool();if(!items.length)return;const count=items.length;const step=kind==='paid'?1:7;const seq=Array.from({length:count*2+12},(_,i)=>items[(i*step+3)%count]);line.innerHTML=seq.map(prize).join('');const x=centerX(5),end=centerX(5+count);animation=line.animate([{transform:`translateX(${x}px)`},{transform:`translateX(${end}px)`}],{duration:Math.abs(end-x)/98.4*1000,iterations:Infinity,easing:'linear',fill:'both'})}
function conditions(){visited=false;showSheet('Выполните условия',`<p>Чтобы крутить этот кейс</p><button class="fc-condition" data-fc="visit">${img(A.robot)}<span><b>Подпишитесь на канал</b><small>И вернитесь сюда</small></span><span class="fc-arr">›</span></button>${btn('Готово','condition-done')}<p style="font-size:11px;margin:10px 0 0">Тестовое подтверждение подписки</p>`)}
function need(){showSheet('Получите билеты',`<p>Они необходимы для открытия бесплатного кейса. Их можно заработать, выполняя задания.</p>${img(A.ticket,'fc-ticket-big')}${btn('Задания','tasks')}`)}
function openChannel(){if(window.Telegram?.WebApp?.openTelegramLink)window.Telegram.WebApp.openTelegramLink(channel);else window.open(channel,'_blank','noopener,noreferrer')}
// Demo odds: all Plush Pepe variants share a 1-in-10,000,000 chance per case.
const PEPE_ROLL=10000000;
function isPlushPepe(p){
 const file=typeof p.image==='string'?p.image.split('/').pop():'';
 return file==='0e9bb6ac5f920b28cc08.png'||[p.name,p.slug,window.NEON_WIN_NAMES?.[file]].some(n=>typeof n==='string'&&n.toLowerCase().replace(/[^a-z]/g,'')==='plushpepe');
}
function rarePepeRoll(){
 const n=new Uint32Array(1),limit=Math.floor(4294967296/PEPE_ROLL)*PEPE_ROLL;
 do{crypto.getRandomValues(n)}while(n[0]>=limit);
 return n[0]%PEPE_ROLL===0;
}
// Price-relative demo weights. Free/ticket cases use a 1000-star reference.
function dropWeight(p){
 if(!p.image)return 1;
 const base=kind==='paid'?Math.max(1,Number(selectedPaid.price)||1):1000;
 const ratio=Number(p.price)/base;
 return ratio>=50?.25:ratio>=25?.4:ratio>=10?.6:ratio>=5?.8:1;
}
function weightedPick(items){
 if(!items.length)return null;
 const weights=items.map(dropWeight);
 let roll=Math.random()*weights.reduce((a,b)=>a+b,0);
 for(let i=0;i<items.length;i++){roll-=weights[i];if(roll<0)return items[i]}
 return items[items.length-1];
}
function normalGroups(items){
 if(kind==='paid')return [{items,prob:1}];
 const stars=items.filter(p=>!p.image),gifts=items.filter(p=>p.image);
 if(!stars.length||!gifts.length)return [{items,prob:1}];
 const giftChance=kind==='tickets'?.78:.10;
 return [{items:gifts,prob:giftChance},{items:stars,prob:1-giftChance}];
}
function pick(){
 let a=pool();const rare=a.filter(isPlushPepe),normal=a.filter(p=>!isPlushPepe(p));
 if(rare.length){if(!normal.length||rarePepeRoll())return rare[Math.floor(Math.random()*rare.length)];a=normal}
 if(!a.length)return null;
 const groups=normalGroups(a);
 return weightedPick(groups.length===1?groups[0].items:Math.random()<groups[0].prob?groups[0].items:groups[1].items);
}
function prizeOdds(p){
 const a=pool(),rare=a.filter(isPlushPepe),normal=a.filter(x=>!isPlushPepe(x));
 const rareChance=rare.length?(normal.length?1/PEPE_ROLL:1):0;
 if(isPlushPepe(p))return rareChance/rare.length;
 const group=normalGroups(normal).find(g=>g.items.includes(p));
 return group?(1-rareChance)*group.prob*dropWeight(p)/group.items.reduce((sum,x)=>sum+dropWeight(x),0):0;
}
function prizeWithOdds(p){
 const percent=prizeOdds(p)*100;
 const label=percent.toLocaleString('ru-RU',{maximumFractionDigits:8,minimumFractionDigits:0});
 return prize(p).replace('</div>',`<span class="fc-drop-odds">${label}%</span></div>`);
}
function spin(){if(spinning||page!=='roulette')return;if(kind==='daily'){if(remaining()>0)return;if(!state.subscribed){conditions();return}}else if(kind==='tickets'&&state.tickets<TICKET_COST){need();return}else if(kind==='paid'&&window.NeonTopup.getBalance()<selectedPaid.price){showSheet('Недостаточно звёзд',`<p>Для открытия ${selectedPaid.name} нужно ${fmt(selectedPaid.price)} тестовых звёзд.</p>${btn('Пополнить тестовый баланс','topup')}`);return}const chosen=pick();if(!chosen)return;const result=Object.freeze({...chosen,...(chosen.image?{gift_id:window.NeonGiftId()}:{})});if(kind==='paid'&&!window.NeonTopup.debitTest(selectedPaid.price))return;
 spinning=true;const line=screen.querySelector('.fc-line');const current=new DOMMatrixReadOnly(getComputedStyle(line).transform).m41;cancelMotion();const items=pool();const previous=Array.from(line.children).map(e=>e.outerHTML);const target=170;const seq=Array.from({length:190},(_,i)=>i===target?prize(result):(previous[i]||prize(items[(i*(kind==='paid'?1:7)+3)%items.length])));line.innerHTML=seq.join('');line.style.transform=`translateX(${current}px)`;
 screen.querySelectorAll('button').forEach(b=>b.disabled=b.dataset.fc!=='back');const skip=screen.querySelector('[data-fc="spin"]');skip.textContent='Пропустить анимацию';skip.dataset.fc='skip';skip.disabled=false;
 // Commit once, before any animation or skip.
 if(kind==='daily')state.lastDaily=Date.now();else if(kind==='tickets')state.tickets-=TICKET_COST;if(result.image)state.inventory.push(result);save();if(!result.image)window.NeonTopup.creditReward(result.price);refresh();
 // The winner is immutable and is never derived from the current reel frame.
 const end=centerX(target);let completed=false, abandoned=false, revealTimer=null;
 const reveal=()=>{
   if(abandoned)return;
   revealTimer=null;leaveSpin=null;spinning=false;win(result);
 };
 // The reward was already committed above. Leaving only cancels the presentation.
 leaveSpin=()=>{
   abandoned=true;completed=true;finishSpin=null;leaveSpin=null;
   if(revealTimer!==null){clearTimeout(revealTimer);revealTimer=null}
   cancelMotion();spinning=false;
 };
 const complete=(skipped=false)=>{
   if(completed||abandoned)return;
   completed=true;finishSpin=null;skip.disabled=true;
   line.style.transform=`translateX(${end}px)`;
   cancelMotion();
   if(skipped){reveal();return}
   revealTimer=setTimeout(reveal,180);
 };
 finishSpin=()=>complete(true);
 try{
   const run=line.animate([{transform:`translateX(${current}px)`},{transform:`translateX(${end}px)`}],{duration:4000,easing:'cubic-bezier(0.33, 1, 0.68, 1)',fill:'forwards'});
   animation=run;
   run.finished.then(()=>complete(false)).catch(()=>{if(!completed)complete(true)});
 }catch(_){complete(true)}
}
function escapeText(v){return String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
let caseWinGift=null;
const CASE_WIN_PALETTES={
 regular:{header:'#173d8b',bottom:'#15377e',background:'radial-gradient(ellipse 115% 68% at 50% 48%,#2459b9 0%,#1b469b 52%,#14377e 100%)',ray:'rgba(75,133,241,.42)'},
 onyx_black:{header:'#35393c',bottom:'#303437',background:'radial-gradient(ellipse 115% 68% at 50% 48%,#65696c 0%,#474d50 52%,#303437 100%)',ray:'rgba(169,177,183,.34)'},
 black:{header:'#222426',bottom:'#1f2123',background:'radial-gradient(ellipse 115% 68% at 50% 48%,#414346 0%,#2c2e30 52%,#1f2123 100%)',ray:'rgba(128,131,136,.30)'}
};
const caseSellStar='<svg class="win-sell-star" width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M8.72211 7.50194L11.1473 2.67049C11.4277 2.11345 12.106 1.88988 12.6593 2.17029C12.8753 2.28018 13.0496 2.45828 13.1595 2.67807L15.452 7.339C15.6377 7.72173 16.0053 7.97941 16.4259 8.02867L21.2195 8.60465C21.8712 8.68423 22.3373 9.27916 22.2615 9.93473C22.2274 10.2038 22.1062 10.4539 21.9129 10.6433L18.1198 14.3835C17.9644 14.535 17.8924 14.7472 17.9189 14.9632L18.5517 20.0107C18.6427 20.7345 18.1311 21.3938 17.4111 21.4848C17.1383 21.5189 16.8655 21.4696 16.623 21.337L12.6176 19.1467C12.3258 18.9876 11.9772 18.9838 11.6854 19.1353L7.53224 21.265C6.94868 21.5643 6.23628 21.3294 5.93692 20.742C5.82323 20.5222 5.78534 20.2759 5.81945 20.0334L6.14912 17.7143C6.31206 16.5813 7.0131 15.5961 8.02865 15.0769L12.6365 12.7237C12.7578 12.6631 12.807 12.5115 12.7464 12.3865C12.6972 12.2917 12.5948 12.2349 12.4887 12.25L6.85016 13.061C5.98997 13.1822 5.11841 12.9397 4.44011 12.3865L2.56437 10.8555C2.03007 10.4198 1.94291 9.624 2.37869 9.08591C2.58332 8.83581 2.8751 8.67286 3.19341 8.63118L8.00592 8.01351C8.31286 7.97183 8.5819 7.78236 8.72211 7.50194Z"/><path fill="currentColor" d="M12.989 3.53063C12.5001 3.42074 11.981 3.65568 11.746 4.12557L9.31705 8.95703C9.17685 9.23744 8.91159 9.42691 8.60086 9.46859L3.78835 10.09C3.47762 10.1317 3.19342 10.2833 2.99258 10.522L4.77359 11.9772C5.33442 12.4357 6.06198 12.6365 6.77817 12.5342L12.413 11.7271C12.7464 11.6816 13.0723 11.8483 13.2201 12.1477C13.4134 12.5304 13.2618 13.0003 12.8791 13.1973L11.4088 13.9476L13.0837 13.7051C13.1898 13.69 13.2959 13.7468 13.3414 13.8415C13.4058 13.9666 13.3527 14.1182 13.2315 14.1788L8.6236 16.532C7.60804 17.0511 6.90701 18.0364 6.74406 19.1694L6.52807 20.6738C6.72512 20.8708 7.03585 20.9239 7.29352 20.7913L11.4391 18.6616C11.89 18.4305 12.4243 18.4381 12.8677 18.6806L16.8731 20.8708C17.0171 20.9504 17.1838 20.9807 17.3467 20.9618C17.7711 20.9087 18.0781 20.5146 18.025 20.0789L17.396 15.0276C17.3505 14.6487 17.4794 14.2735 17.7484 14.0083L21.5416 10.2682C21.606 10.2037 21.6553 10.1279 21.6894 10.0446L17.0208 9.48375C16.6002 9.43449 16.2364 9.17302 16.047 8.79408L15.8651 8.41893C15.4824 8.2522 15.1678 7.95663 14.9784 7.5739L12.989 3.53063Z"/></svg>';
function win(p){
 if(screen.querySelector('.fc-win'))return;
 const el=document.createElement('div');
 const type=p.image?upType(p):'regular',palette=CASE_WIN_PALETTES[type];
 caseWinGift=p.image&&state.inventory.includes(p)?p:null;
 el.className='fc-win win-v105 case-win-result '+(p.image?'win-gift':'win-stars')+' win-theme-'+type;
 el.dataset.winType=type;
 el.style.setProperty('--case-win-bg',palette.background);
 el.style.setProperty('--case-win-edge',palette.bottom);
 el.style.setProperty('--case-win-header',palette.header);
 el.style.setProperty('--win-ray',palette.ray);
 const name=p.image?giftName(p):fmt(p.price)+' stars';
 const variant=type==='black'?'Black':type==='onyx_black'?'Onyx Black':'';
 el.innerHTML=`<div class="fc-win-inner"><h1>Вы выиграли!</h1><div class="win-art"><div class="fc-rays"></div>${img(escapeText(p.image||star))}</div><div class="win-info"><h3>${escapeText(name)}</h3>${variant?`<span class="win-variant ${type==='black'?'pc-black':'pc-onyx'}">${variant}</span>`:''}</div><div class="win-buttons">${p.image?btn('Поделиться <span class="win-x2">X2 шанс</span>','win-share','win-share'):''}${caseWinGift?btn('Продать за '+caseSellStar+' '+fmt(p.price),'win-sell','fc-secondary'):''}${btn('Продолжить','win-close','fc-secondary')}</div></div>`;
 screen.append(el);
 for(const b of screen.querySelectorAll('.fc-actions button'))b.disabled=true;
 const back=screen.querySelector('.fc-back');if(back)back.disabled=false;
}
function sellCaseWin(){
 if(page!=='roulette'||spinning||!screen.querySelector('.case-win-result')||!caseWinGift)return;
 const item=caseWinGift,index=state.inventory.indexOf(item);
 if(index<0||!item.gift_id)return;
 const amount=Number(item.price),balance=window.NeonTopup.getBalance();
 if(!Number.isSafeInteger(amount)||amount<=0||!Number.isSafeInteger(balance)||balance>Number.MAX_SAFE_INTEGER-amount)return;
 const button=screen.querySelector('[data-fc="win-sell"]');
 caseWinGift=null;if(button)button.disabled=true;
 if(!window.NeonTopup.creditReward(amount)){caseWinGift=item;if(button)button.disabled=false;return}
 state.inventory.splice(index,1);save();roulette(kind);
}
function open(s){if(spinning)return;if(s==='Кейсы')paidCatalog(true);else if(s==='Бесплатно')list();else if(s==='Задания')taskScreen();else if(s==='Профиль')profile();else if(s==='Апгрейд')startUpgrade()}
function click(e){const b=e.target.closest('[data-fc]');if(!b||b.disabled)return;if(b.dataset.fc==='back'){goBack();return}if(b.dataset.fc==='skip'){finishSpin?.();return}if(spinning)return;switch(b.dataset.fc){case 'dismiss':closeSheet();break;case 'profile-gift':openGift(Number(b.dataset.index));break;case 'gift-sell':sellGift();break;case 'gift-upgrade':{const i=selectedGift?.index;if(Number.isSafeInteger(i))startUpgrade(i);break}case 'nu-stake':upgradePicker();break;case 'nu-target':upgradePicker(true);break;case 'nu-remove':upgradeStake=upgradeStake.filter(i=>i!==Number(b.dataset.index));renderUpgrade();break;case 'nu-pick-stake':{const i=Number(b.dataset.index);if(upgradeStake.length<5&&!upgradeStake.includes(i)&&upValid(state.inventory[i]))upgradeStake.push(i);renderUpgrade();break}case 'nu-category':{const type=b.dataset.type;if(sheet.open&&sheet.classList.contains('nu-target-picker')&&upTypes.some(t=>t[0]===type)){upCategory=type;renderTargetPicker()}break}case 'nu-pick-target':{const p=upTargets[Number(b.dataset.index)];if(upEligible(upSum(),p)&&upType(p)===upCategory)upgradeTarget=p;renderUpgrade();break}case 'nu-quick':upgradeQuick(Number(b.dataset.index));break;case 'nu-run':upgradeRun();break;case 'nu-continue':upgradeResult=null;renderUpgrade();break;case 'nu-sell':upgradeSell();break;case 'daily':case 'tickets':roulette(b.dataset.fc);break;case 'paid-case':{const c=paid[Number(b.dataset.index)];if(!c)return;catalogScroll=screen.querySelector('.pc-scroll').scrollTop;selectedPaid=c;roulette('paid');break}case 'prizes':showSheet('Возможные призы',`${pool().some(isPlushPepe)?'<p>Plush Pepe: 0,00001% за открытие (все варианты вместе).</p>':''}<p>Шанс каждого приза указан ниже. Дорогие подарки выпадают реже.</p><div class="fc-prizegrid">${pool().map(prizeWithOdds).join('')}</div>${btn('Закрыть','dismiss','fc-secondary')}`);break;case 'settings':showSheet('Настройки',btn('Закрыть','dismiss','fc-secondary'));break;case 'spin':spin();break;case 'visit':visited=true;openChannel();break;case 'condition-done':if(!visited){sheet.querySelector('p').textContent='Сначала откройте канал и вернитесь сюда.';return}state.subscribed=true;save();closeSheet();break;case 'need':need();break;case 'tasks':taskScreen(page==='roulette'?kind:'');break;case 'task-start':taskVisited=false;showSheet('Подпишитесь на канал',`<p>Откройте @dyrkatesta и вернитесь за тестовыми билетами.</p><button class="fc-condition" data-fc="task-visit">${img(A.robot)}<span><b>@dyrkatesta</b><small>Telegram</small></span><span class="fc-arr">›</span></button>${btn('Готово','task-done')}<p style="font-size:11px;margin:10px 0 0">Тестовое подтверждение · ${TASK_REWARD} билетов</p>`);break;case 'task-visit':taskVisited=true;openChannel();break;case 'task-done':if(!taskVisited){sheet.querySelector('p').textContent='Сначала откройте канал.';return}if(!state.taskClaimed1000){state.taskClaimed1000=true;state.tickets+=TASK_REWARD;save()}taskScreen(taskBack);break;case 'win-share':showSheet('Демо-режим','<p>В тестовом режиме публикация отключена, шанс выпадения не меняется.</p>'+btn('Закрыть','dismiss','fc-secondary'));break;case 'win-sell':sellCaseWin();break;case 'win-close':roulette(kind);break;case 'topup':hide();window.NeonTopup.open();break;case 'nav':{const s=b.dataset.section;if(s==='Задания'){if(page!=='tasks')taskScreen();}else if(s==='Профиль'){if(page!=='profile')profile();}else{hide();document.querySelector(`.bottom [data-section="${s}"]`)?.click();}break}case 'contests':hide();document.querySelector('.bottom [data-section="Конкурсы"]')?.click();break}}
screen.addEventListener('click',click);sheet.addEventListener('click',e=>{if(e.target===sheet){const r=sheet.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeSheet()}click(e)});window.addEventListener('keydown',e=>{if(e.key==='Escape'&&!sheet.open&&!screen.hidden){e.preventDefault();goBack()}});
sheet.addEventListener('close',()=>{if(!sheet.open){sheet.classList.remove('np-gift-sheet','nu-picker','nu-target-picker');selectedGift=null}syncBack()});
if(nativeBack){try{nativeBack.onClick(goBack);nativeBackBound=true;syncBack()}catch(_){}}
setInterval(refresh,500);window.NeonFree={open};
})();
