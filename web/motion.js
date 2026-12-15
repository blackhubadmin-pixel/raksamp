// Only mount players for intersecting cards. All procedural effects share one clock.
(()=>{
 const weak=(navigator.deviceMemory||8)<=4||(navigator.hardwareConcurrency||8)<=4
 const limit=weak?4:9, visible=new Set(), active=new Map(), cache=new Map()
 const reduce=matchMedia('(prefers-reduced-motion: reduce)')
 let raf=0,last=0, frame=0, pending=0
 const jobs=[]
 function drain(){
  while(jobs.length&&pending<(weak?1:3)){
   const job=jobs.shift()
   pending++
   job().finally(()=>{pending--;drain()})
  }
 }
 function load(file){
  if(cache.has(file))return cache.get(file)
  const promise=fetch('media/'+file,{cache:'force-cache'}).then(async r=>{
   if(!r.ok)throw Error('Missing media')
   if(file.endsWith('.webm'))return r.blob()
   if(file.endsWith('.tgs')){
    const stream=r.body.pipeThrough(new DecompressionStream('gzip'))
    return new Response(stream).json()
   }
   return r.json()
  })
  cache.set(file,promise)
  if(cache.size>(weak?5:12))cache.delete(cache.keys().next().value)
  return promise.catch(e=>{cache.delete(file);throw e})
 }
 // Text-only identity for missing files. Do not assign a collection image.
 function draw(p,t){
  const {ctx:x,seed,el}=p
  const hue=seed%360
  const a=t*.0018+(seed%17)
  x.clearRect(0,0,128,128)
  const shine=x.createLinearGradient(0,0,128,110)
  for(const [i,l] of [[0,94],[.5,64+15*Math.sin(a)],[1,87]])shine.addColorStop(i,'hsl('+hue+' 92% '+l+'%)')
  x.textAlign='center'
  x.fillStyle=shine
  const text=el.querySelector('b').textContent
  x.font='800 '+(text.length>3?31:44)+'px Geologica, sans-serif'
  x.fillText(text,64,76,122)
  if(!p.compact){
   x.fillStyle='rgba(224,233,255,.82)'
   x.font='600 15px Geologica, sans-serif'
   x.fillText(el.querySelector('i').textContent,64,100)
  }
  el.dataset.playing='demo'
 }
 function tick(t){
  raf=0
  if(t-last>=(weak?65:40)){
   last=t;frame++
   for(const p of active.values())if(p.ctx)draw(p,t)
  }
  if(active.size&&!document.hidden)raf=requestAnimationFrame(tick)
 }
 function fallback(p){
  const node=document.createElement('canvas')
  node.width=node.height=128;p.node=node;p.ctx=node.getContext('2d')
  p.el.append(node)
 }
 async function startMedia(p,file){
  const alive=()=>active.get(p.el)===p
  if(!alive())return
  try{
   const asset=await load(file)
   if(!alive())return
   if(asset instanceof Blob){
    const v=document.createElement('video')
    p.node=v;v.muted=true;v.playsInline=true;v.loop=true
    p.url=URL.createObjectURL(asset);v.src=p.url
    p.el.append(v);await v.play()
    if(alive())p.el.dataset.playing='webm'
   }else{
    const host=document.createElement('span')
    p.node=host;p.el.append(host)
    p.player=lottie.loadAnimation({container:host,renderer:'svg',loop:true,autoplay:true,animationData:JSON.parse(JSON.stringify(asset))})
    p.player.setSubframe(false)
    p.el.dataset.playing=file.endsWith('.tgs')?'tgs':'json'
   }
  }catch{
   if(alive()){p.node?.remove();fallback(p)}
  }
 }
 function mount(el){
  const p={el,compact:!!el.closest('.live-empty,.drifts'),seed:parseInt(el.dataset.seed,16)}
  active.set(el,p)
  if(el.dataset.file){jobs.push(()=>startMedia(p,el.dataset.file));drain()}
  else fallback(p)
 }
 function stop(el,p){
  active.delete(el)
  p.player?.destroy()
  if(p.url){p.node.pause?.();URL.revokeObjectURL(p.url)}
  p.node?.remove()
  delete el.dataset.playing
 }
 function update(){
  const modal=document.querySelector('dialog[open]')
  const blocked=document.hidden||reduce.matches||document.body.classList.contains('drawer-open')
  const candidates=blocked?[]:[...visible].filter(el=>el.isConnected&&!el.matches('.textgift,.currency')&&(!el.querySelector("img")||el.dataset.file)&&(!modal||modal.contains(el)))
  const rank=el=>el.closest('.track,.stage,.won')?0:el.closest('.drifts')?(el.dataset.file?1.5:3):el.closest('.live-empty')?(el.parentElement.matches(':first-child')?.5:2):1
  candidates.sort((a,b)=>rank(a)-rank(b))
  const wanted=new Set(candidates.slice(0,limit))
  for(const [el,p] of active)if(!wanted.has(el))stop(el,p)
  for(const el of wanted)if(!active.has(el))mount(el)
  if(!raf&&active.size)raf=requestAnimationFrame(tick)
 }
 const io=new IntersectionObserver(entries=>{
  for(const e of entries){
   if(e.target.isConnected&&e.isIntersecting&&e.intersectionRatio>.08)visible.add(e.target)
   else visible.delete(e.target)
  }
  update()
 },{threshold:[0,.09]})
 function each(n,fn){
  if(n.nodeType!==1)return
  if(n.matches('.motion'))fn(n)
  else if(!n.closest('.motion'))n.querySelectorAll('.motion').forEach(fn)
 }
 new MutationObserver(records=>{
  let changed=false
  for(const r of records){
   if(r.type==='attributes'){if(r.target===document.body||r.target.tagName==='DIALOG')changed=true;continue}
   for(const n of r.removedNodes)each(n,el=>{visible.delete(el);io.unobserve(el);changed=true})
   for(const n of r.addedNodes)each(n,el=>io.observe(el))
  }
  if(changed)update()
 }).observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:['open','class']})
 document.addEventListener('visibilitychange',update)
 reduce.addEventListener('change',update)
})()
