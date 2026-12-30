import {icon} from './icons.js'
import {renderDirector,openBreakdown,openChecks} from './director.js'
import {openMethods} from './methods.js'
import {renderLibrary} from './library.js'
import {openHandoff,taskLabel} from './desk.js'

const $=s=>document.querySelector(s)
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const row=(...a)=>a.filter(Boolean).join('')
const find=(a,id)=>a.find(v=>v.id===id)
const fmt=n=>n==null?'未知':String(n)
const date=t=>t&&Number.isFinite(Date.parse(t))?new Date(t).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'时间未知'
const btn=(action,label,glyph,cls='',value='')=>`<button type="button" class="btn ${cls}" data-act="${action}" data-val="${esc(value)}">${glyph?icon(glyph):''}${esc(label)}</button>`
const tool=(action,title,glyph,value='')=>`<button type="button" class="tool" aria-label="${esc(title)}" title="${esc(title)}" data-act="${action}" data-val="${esc(value)}">${icon(glyph)}</button>`
const empty=(msg,glyph='inbox',detail='',action='')=>`<div class="empty">${icon(glyph)}<div><strong>${esc(msg)}</strong>${detail?`<p>${esc(detail)}</p>`:''}</div>${action}</div>`
const search=(id,label,placeholder,value='')=>`<label class="search">${icon('search')}<input id="${id}" type="search" aria-label="${esc(label)}" placeholder="${esc(placeholder)}" value="${esc(value)}"></label>`
const choicesHTML=(items,value)=>items.map(([k,label])=>`<option value="${esc(k)}"${value===k?' selected':''}>${esc(label)}</option>`).join('')
const toggle=(type,k,label,value,n)=>`<button type="button" data-act="${type}" data-val="${esc(k)}" class="${value===k?'selected':''}" aria-pressed="${value===k}">${esc(label)}${n==null?'':`<small>${n}</small>`}</button>`
const chip=(name,cls='')=>`<span class="chip ${cls}">${esc(name)}</span>`
const lines=(obj)=>`<dl>${Object.entries(obj).filter(([,v])=>v).map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>`
const names={shots:'镜头工作台',director:'分镜编排',assets:'素材与版本',feedback:'审核中心',experience:'经验库',docs:'技能与知识库',memory:'项目笔记',catalog:'能力与偏好',data:'数据与审计'}
const modes={legacy:'旧版任务',production:'正式制作',explore:'概念探索',unknown:'模式未知'}
const roles={storyboard:'分镜',video:'视频',face:'定脸',scene:'场景',character:'定妆',turnaround:'三视图',effect:'特效',prop:'道具',scene_view:'换机位',expression:'表情',image:'图片',video_ref:'参考视频',audio:'参考音频'}
const phases={done:'已完成',pending:'在途',failed:'失败',planned:'计划中',unknown:'结果未知',retired:'已停用',submitting:'提交中',saving:'保存中'}
const choices={reset:'已失效',approve:'已选定',reject:'已否决',superseded:'已替换'}
const stateNames={pending:'待审批',approved:'已通过',revoked:'已撤销',rejected:'已拒绝'}
let historyFilter='全部版本', assetState='', expKind='', auditScope='project', auditQuery='', reviewQuery='', reviewState='', pickId='',writing=false, reading=false, returnPoint, discardNext, dirty=false
let reviewingDelivery=false,deliveryFilter=''
let staleWrite=false,disposeDirector,editFeedback,adoption,editorPart='frame',inspectorPart='prompt'
const layout=matchMedia('(max-width:980px)')
const narrow=matchMedia('(max-width:800px)')
const side=$('#sidebar')
const shortcut=/Mac|iPad|iPhone/.test(navigator.platform)?'⌘ K':'Ctrl K'

let data,p,e,s,page='shots',tab='tree',queue='pending',pid='',eid='',sid='',timer,filter='all',scene='',assetFilter='',q='',url
const modal=$('#modal'),root=$('#page')
try{document.body.classList.toggle('expanded',localStorage.getItem('studio-wide-nav')==='1')}catch{}
try{[pid,eid,sid,page,tab]=JSON.parse(localStorage.getItem('studio-position'))??['demo','E01','S03','shots','tree']}catch{}
if(!Object.hasOwn(names,page))page='shots'
const toast=message=>{
 const el=$('#toast');el.textContent=message;el.hidden=false;clearTimeout(timer);timer=setTimeout(()=>el.hidden=true,3100)
}
// A previous success notice must not cover the next decision or a failed save.
function dismissToast(){clearTimeout(timer);$('#toast').hidden=true}
for(const event of ['pointerdown','keydown','input','change'])document.addEventListener(event,dismissToast,{capture:true})
function errorMsg(msg){
 dismissToast()
 const live=modal.open?$('#dialog-error'):$('#page form:not([hidden]) .save-error')
 if(!live)return toast(msg)
 live.textContent=msg
 live.scrollIntoView({block:'nearest'})
}
function notice(message){
 const box=$('#notice')
 box.hidden=!message
 box.innerHTML=message?`${icon('alert')}<span>${esc(message)}</span>${btn('refresh','重新读取','re','small')}`:''
}
let scopeKey=''
async function request(path,body){
 let res
 try{
  const headers=scopeKey?{'X-Studio-Scope':scopeKey}:{}
  res=await fetch(path,body?{method:'POST',headers:{...headers,'Content-Type':'application/json','X-Studio':'local'},body:JSON.stringify(body)}:{headers})
 }catch{
  if(['/api/plan','/api/breakdown','/api/comparison','/api/prepare','/api/handoff','/api/selection','/api/consult'].includes(path))throw new Error('暂时无法连接本机服务，本次预览没有写入。请保留输入，连接恢复后重试。')
  throw new Error(body?'无法确认是否已保存。请保留内容并核对本机记录，避免重复提交。':'连接不到本机服务。请检查启动窗口后重试。')
 }
 if(!res.ok)throw new Error((await res.json().catch(()=>({}))).error||'本机返回错误，请重新读取。')
 if(path==='/api/state'&&!scopeKey)scopeKey=res.headers.get('X-Studio-Scope')||''
 return res
}
const readState=async()=>await (await request('/api/state')).json()
const refocus=target=>target?.focus({preventScroll:true})
function blurredButton(){
 const el=document.activeElement
 if(!el||el.closest('dialog'))return
 const {act,val,nav,dir,key}=el.dataset
 const selector=nav?'[data-nav="'+nav+'"]':dir?'[data-dir="'+dir+'"][data-key="'+CSS.escape(key||'')+'"]':
   act?'[data-act="'+act+'"]'+(val===undefined?':not([data-val])':'[data-val="'+CSS.escape(val)+'"]'):null
 const index=selector?[...document.querySelectorAll(selector)].indexOf(el):-1
 return ()=>{
  if(el.isConnected)return el
  if(!selector)return el.id?document.getElementById(el.id):null
  const matches=document.querySelectorAll(selector)
  return matches[index]||matches[0]
 }
}
async function refresh(manual=false){
 if(reading||writing)return
 reading=true
 if(!data)root.innerHTML=`<div class="boot" role="status" aria-busy="true"><img src="/logo.svg" alt="">正在读取本机工作台…</div>`
 document.body.classList.add('reading')
 try{
  const fresh=await readState()
  if(modal.open||dirty||writing)return notice('刷新时仍在编辑，内容已保留。结束编辑后可重新读取。')
  const restore=blurredButton()
  const hasDrawer=document.body.classList.contains('menu')
  staleWrite=false;data=fresh;notice('');render();if(hasDrawer&&$('#sidebar .active'))drawer(true);else refocus(restore?.()||(!p?$('#page [data-act=refresh]'):null))
  if(manual&&p)toast('已刷新本机记录')
 }catch(err){
  if(data)notice('仍显示上次读取的记录。'+err.message)
  else root.innerHTML=`<div class="boot-failed" role="alert">${empty('无法读取本机工作台','alert',err.message,btn('refresh','重新读取','re','primary'))}</div>`
 }finally{reading=false;document.body.classList.remove('reading')}
}
async function mutate(action,payload){
 if(staleWrite){
  errorMsg('上次写入后未能读取最新记录。请先关闭此窗口并重新读取。')
  throw Error('refresh required')
 }
 if(writing||reading){errorMsg('正在同步本机记录，请稍后再试。');throw Error('busy')}
 writing=true
 let answer
 try{
  answer=await(await request('/api/action',{action,payload})).json()
  const fresh=await readState()
  if(action==='project_create'){pid=answer.id;eid=sid='';page='shots';reset()}
  if(action==='episode_add'){eid=answer.id;sid='';reset()}
  if(action==='shot_add'){sid=answer.id;reset()}
  if(action==='shots_import'){sid=answer.id;reset();page='director';editorPart='frame';inspectorPart='prompt'}
  if(['feedback','reuse','choice','job_add'].includes(action))filter='all'
  if(action==='feedback'||action==='reuse')tab='history'
  if(action==='reuse'){sid=payload.shot;page='shots'}
  if(action==='job_add'){tab='versions';q=assetFilter=assetState=''}
  if(action==='nominate'){page='feedback';queue='pending';reviewQuery=reviewState='';pickId=answer.id}
  dirty=false
  data=fresh;notice('');render()
  return answer
 }catch(error){
  if(answer){
   staleWrite=true
   dirty=false
   if(modal.open)modal.close()
   notice('已写入本机，但未能读取最新记录。请重新读取，避免重复提交。')
   const fieldset=$('#page form')
   if(fieldset){
    fieldset.inert=true;fieldset.classList.add('committed')
    const submitted=fieldset.querySelector('[type=submit]')
    if(submitted)submitted.textContent='已保存，等待读取'
   }
   $('#notice').scrollIntoView({block:'center'})
  }else errorMsg(error.message)
  throw error
 }finally{writing=false}
}
function reset(){
 historyFilter='全部版本';tab='tree';queue='pending';scene='';filter='all';editFeedback=null
 assetState=assetFilter=q=expKind=reviewState=reviewQuery=pickId=auditQuery=''
 auditScope='project';reviewingDelivery=false;deliveryFilter=''
}
function selected(){
 p=find(data.projects,pid)||find(data.projects,'demo')||data.projects[0]
 if(p.id!==pid){reset();eid=sid=''}
 pid=p.id
 e=find(p.episodes,eid)||p.episodes[0];eid=e.id
 s=find(e.shots,sid)||e.shots[0];sid=s?.id||''
 if(!['tree','versions','history'].includes(tab))tab='tree'
 if(filter!=='all'&&(!s||shotStatus(s)[0]!==filter))filter='all'
 try{localStorage.setItem('studio-position',JSON.stringify([pid,eid,sid,page,tab]))}catch{}
}
const job=k=>p.jobs.find(j=>j.key===k)
const modelName=j=>j.imported?'本地参考图':j.model||'模型未知'
const jobLabel=j=>j.imported?'导入图片':roles[j.assetType]||roles[j.kind]||'素材'
const mediaIcon=j=>icon(j.kind==='audio'?'play':j.kind==='video'?'video':'image')
const principal=versions=>versions.findLast(j=>!['audio','video_ref'].includes(j.assetType))||versions.at(-1)
const sourceName=x=>x.source==='qijing'?'奇镜快照':x.source==='demo'?'演示项目':'本地项目'
const editable=()=>p.source!=='qijing'
const isVerifiable=j=>!!j&&j.phase==='done'&&!j.needsWriteBack&&j.artifactKnown!==false&&(!j.progress||j.progress==='done')
const reviewable=j=>isVerifiable(j)&&!p.readonly
const canSelect=j=>j.review==='pass'&&j.localChoice!=='approve'&&j.refs.every(k=>job(k)?.usable)
const coordinate=()=>({project:pid,episode:eid,shot:sid})
const pending=()=>p.candidates.filter(c=>c.state==='pending').length
const status=(label,tone)=>`<span class="status ${tone}">${esc(label)}</span>`
function jobState(j){
 if(j.needsWriteBack)return [j.progress==='failed'?'失败待回填':'完成待回填',j.progress==='failed'?'red':'blue']
 if(j.progress==='unknown'||j.phase==='done'&&j.artifactKnown===false)return ['待核对','amber']
 if(!j.active)return ['历史版','neutral']
 if(j.phase!=='done')return [phases[j.phase]||'未知',j.phase==='pending'?'blue':j.phase==='failed'?'red':'neutral']
 if(j.review==='revise'||j.decision==='reject'||j.localChoice==='reject')return ['需返修','red']
 if(!j.review)return ['待审核','amber']
 if(j.reasons.length)return ['待核对','amber']
 return [j.localChoice==='approve'?'已选定':'已通过','green']
}
const jobStatus=j=>status(...jobState(j))
function shotStatus(x){
 if(x.id==='@unassigned')return ['未标镜号','neutral']
 const active=x.jobs.map(job).filter(j=>j?.active)
 if(!active.length)return ['待登记','neutral']
 if(active.some(j=>j.needsWriteBack))return ['待回填','blue']
 if(active.some(j=>j.progress==='unknown'||j.phase==='done'&&j.artifactKnown===false))return ['待核对','amber']
 if(p.source==='qijing'&&active.some(j=>p.feedback.find(f=>!f.outdatedReason&&f.episode===eid&&f.shot===x.id&&f.job===j.key)?.verdict==='revise'))return ['本地返修','red']
 if(active.some(j=>j.review==='revise'||(j.decision==='reject'||j.localChoice==='reject')))return ['需返修','red']
 if(active.some(j=>j.phase==='done'&&!j.review))return ['待审核','amber']
 if(active.some(j=>j.phase==='pending'))return ['在途','blue']
 if(x.reasons.length||active.some(j=>j.reasons.length))return ['待核对','neutral']
 return ['已通过','green']
}
const episodeSelect=()=>`<label class="choose" title="${esc(e.title)}">${icon('film')}<select aria-label="选择剧集" id="episode">${choicesHTML(p.episodes.map(x=>[x.id,x.title]),eid)}</select>${icon('chevron')}</label>`
function render(){
 disposeDirector?.();disposeDirector=null
 document.body.classList.remove('directing')
 if(mediaSession&&(page!=='shots'||mediaSession.id!==JSON.stringify(coordinate())||!find(data.projects,pid)))forgetScreen()
 document.body.classList.remove('screening')
 // A snapshot may be temporarily withheld while the source is saving.
 // Keep the exact project and shot until the user switches or the source returns.
 if(pid&&!find(data.projects,pid)){
  drawer(false,false)
  p=e=s=null
  document.title='项目暂时不可读 · AIGC Studio'
  for(const el of [side,$('#header'),$('#headline')])el.replaceChildren()
  root.dataset.view='unavailable'
  root.innerHTML='<div class="boot-failed unavailable" role="alert">'+empty(
   '上次选择的项目暂时不可读','folder','已保留你的项目和镜头位置。稍后重新读取，或选择其他项目继续。'+
   (String(pid).startsWith('qj-')?' '+data.snapshot:''),
   '<div class="actions">'+btn('projects','切换项目','folder')+btn('refresh','重新读取','re','primary')+'</div>'
  )+'</div>'
  return
 }
 selected()
 if(mediaSession&&mediaSession.id!==JSON.stringify(coordinate()))forgetScreen()
 root.dataset.view=page
 document.title=`${names[page]} · ${p.title} · AIGC Studio`
 const cinema=page==='shots'&&!(p.readonly&&e.shots.length===1&&s?.id==='@unassigned')
 document.body.classList.toggle('screening',cinema)
 const groups=[['项目管理',['shots','director','assets','feedback']],['创作积累',['experience','docs','memory']],['工作台设置',['catalog','data']]]
 const navLabel=k=>names[k]+(k==='feedback'&&pending()?' · '+pending()+' 条待审批':'')
 side.innerHTML=`<div class="brand"><img src="/logo.svg" alt="">AIGC Studio${tool('closeNav','收起导航','close')}</div>
 <nav aria-label="主导航">${groups.map(([label,keys])=>`<div class="group"><div class="hint">${label}</div>${keys.map(k=>`<button data-nav="${k}" title="${navLabel(k)}" aria-label="${navLabel(k)}" ${page===k?'class="active" aria-current="page"':''}>${icon(k==='director'?'film':k)}<span>${names[k]}</span>${k==='feedback'&&pending()?`<b aria-hidden="true">${pending()}</b>`:''}</button>`).join('')}</div>`).join('')}</nav>
 <div class="snapshot-link"><button data-act="projects" aria-label="查看奇镜快照" title="查看奇镜快照 · ${esc(data.snapshot)}">${icon('folder')}<span>奇镜快照</span><b>${data.projects.filter(x=>x.source==='qijing').length}</b></button></div>
 <div class="side-bottom"><button data-nav="data" aria-label="本机工作区，由 Codex 主控" title="本机工作区 · 数据与审计">${icon('monitor')}<span>本机工作区<small>由 Codex 主控</small></span>${icon('chev')}</button></div>`
 $('#header').innerHTML=`<div class="left"><button type="button" data-act="nav" class="tool" aria-expanded="false" aria-controls="sidebar" aria-label="显示导航">${icon('menu')}</button>
 <button class="mast" data-act="rail" aria-pressed="${document.body.classList.contains('expanded')}" aria-label="切换导航文字" title="展开或收起导航文字"><img src="/logo.svg" alt=""><span>AIGC Studio</span>${icon('panel')}</button>
 <button data-act="projects" class="switch" aria-haspopup="dialog" aria-label="切换项目，当前为${esc(p.title)}" title="${esc(p.title)} · 切换项目 (${shortcut})"><strong>${esc(p.title)}</strong>${icon('chevron')}<span class="project-info"><span class="source">${sourceName(p)}${p.readonly?' · 只读':''}</span><span class="meta">${modes[p.mode]}</span></span></button>
 ${cinema?`<span class="divider">/</span>${episodeSelect()}`:''}</div>
 <div class="actions"><button data-act="projects" class="quick" title="切换项目 (${shortcut})">${icon('search')}查找项目 <kbd>${shortcut}</kbd></button>${tool('refresh','刷新本机记录','re')}<button data-act="newProject" class="btn new" title="新建项目" aria-label="新建项目">${icon('plus')}<span>新建项目</span></button></div>`
 $('#headline').innerHTML=cinema?'<h1>镜头工作台</h1>':`<div class="left"><h1>${names[page]}</h1>${!cinema&&['shots','experience','director'].includes(page)?episodeSelect():''}</div>
 ${!cinema&&page==='shots'?budgetButton():''}
 ${page==='assets'?btn('deliveryTab',reviewingDelivery?'所有版本':'逐镜交付',reviewingDelivery?'assets':'checklist','small'):''}
 ${page==='data'?btn('export','导出本地备份','down','primary'):''}
 ${page==='docs'?'<div class="actions">'+btn('methods','资料取舍','book','small')+btn('checklist','专项检查库','checklist','small')+'</div>':''}
 ${page==='director'?'<div class="actions" id="director-tools"></div>':''}`
 if(['docs','memory','catalog'].includes(page))return renderLibrary(page,root,designContext())
 if(page==='director'){
  document.body.classList.add('directing')
  disposeDirector=renderDirector(root,designContext(),{part:editorPart,side:inspectorPart,feedback:editFeedback,adoption})
  editFeedback=null;adoption=null
  return
 }
 if(page==='assets')renderAssets()
 if(page==='shots')renderShots()
 if(page==='feedback')renderFeedback()
 if(page==='experience')renderExperience()
 if(page==='data')renderData()
}
function designContext(){
 return {data,project:p,episode:e,shot:s,esc,date,toast,request,mutate,icon,empty,guard,btn,tool,status,show,modal,jobStatus,
  current:designContext,
  editShot:(id,receipt)=>guard(()=>{sid=id;filter='all';adoption=receipt;editorPart='frame';inspectorPart='prepare';route('director')}),
  openCheck:(id,back)=>openChecks(designContext(),{id,back}),
  changeDraft:value=>{dirty=value},busy:()=>writing||reading||staleWrite,
  selectShot:id=>{sid=id;filter='all';tab='tree';selected()},
  part:key=>{editorPart=key},side:key=>{inspectorPart=key},
  toShot:()=>guard(()=>route('shots')),
  targetShot:(episode,shot)=>guard(()=>{eid=episode;sid=shot;filter='all';tab='tree';editFeedback=null;route('shots')}),
  addShots:()=>openBreakdown(designContext()), jobDetail}
}
function renderHistoryGroup(){
 const groups={
  '全部版本':()=>true,
  '待画面审核':j=>j.active&&isVerifiable(j)&&!j.review,
  '需返修':j=>j.active&&j.review==='revise',
  '在途':j=>j.phase==='pending'&&!j.needsWriteBack,
  ...(p.jobs.some(j=>j.needsWriteBack)?{'待回填':j=>j.needsWriteBack}:{}),
  '画审通过':j=>j.active&&j.review==='pass',
  '有引用':j=>j.refs.length>0,
  '返工版':j=>!!j.revisionOf
 }
 const list=p.jobs.filter(groups[historyFilter])
 root.innerHTML=`<div class="banner">${icon('lock')}<span>本机只读快照 · ${date(p.updated)} 更新 · 未查询云端。此任务仅供查阅。</span>${btn('cost','费用明细','','small')}</div>
 <div class="board"><section class="panel strip old"><div class="strip-title"><h3>版本筛选</h3></div>
 <label class="legacy-pick">版本筛选<select id="legacyFilter">${choicesHTML(Object.entries(groups).map(([k,match])=>[k,k+' · '+p.jobs.filter(match).length]),historyFilter)}</select></label>
 <div class="snap-filters">${Object.entries(groups).map(([k,match])=>`<button data-act="historyFilter" data-val="${k}" class="${historyFilter===k?'on':''}" aria-pressed="${historyFilter===k}">${k}<small>${p.jobs.filter(match).length}</small></button>`).join('')}</div></section>
 <section class="panel inspector"><div class="cap"><div class="left"><h2>${historyFilter}</h2>${chip(list.length+' 项')}</div>${tool('handoff','查看 Codex 分组定位','copy')}</div>
 <div class="info">原记录没有剧集和镜号，版本按登记顺序列出。点击版本可核对模型、审核原因、上下游引用和返工关系。</div>
 ${list.length?jobList(list):empty('此筛选下没有版本','assets')}</section></div>`
}
function budgetButton(){
 return `<button class="budget" data-act="cost" title="查看本机费用明细（积分）"><span>${p.source==='qijing'?'预算已用':'预计已用'} <b>${fmt(p.spent)}</b> / ${fmt(p.budget)}</span><span>预留 <b>${fmt(p.reserved)}</b></span><span>可用 <b>${fmt(p.available)}</b> 积分</span>${icon('chev')}</button>`
}
function budgetPanel(){
 const {budget,spent,reserved}=p
 // A missing estimate is never rendered as a zero-length, confirmed charge.
 const valid=[budget,spent,reserved].every(v=>Number.isFinite(v)&&v>=0)&&budget>0
 const used=valid?Math.min(spent/budget,1):0
 const held=valid?Math.min(reserved/budget,1-used):0
 const title=p.source==='demo'?'演示积分':p.source==='qijing'?'本机快照':'本机估计'
 return `<div class="fund"><div class="cap"><h3>项目预算</h3><small>${title}${p.available<0?' · 已超预算':''}</small></div>
 ${valid?`<svg class="meter" aria-hidden="true" viewBox="0 0 1000 5" preserveAspectRatio="none"><rect width="${used*1000}" height="5"/><rect x="${used*1000}" width="${held*1000}" height="5"/></svg>`:''}${budgetButton()}</div>`
}
function renderShots(){
 if(p.readonly&&e.shots.length===1&&s?.id==='@unassigned')return renderHistoryGroup()
 const group=e.shots.filter(x=>filter==='all'||shotStatus(x)[0]===filter)
 const title=s?.id==='@unassigned'?'未标镜号':s?.title
 const reviews=p.feedback.filter(f=>f.episode===eid&&f.shot===sid)
 const tabs=[['tree','镜头详情'],['versions','素材与版本',s?.jobs.length],['history','审核记录',reviews.length||null]]
 const count=filter==='all'?e.shots.length:`${group.length} / ${e.shots.length}`
 const selectors=['all',...new Set(e.shots.map(x=>shotStatus(x)[0]))]
 const card=x=>`<button class="shot ${x.id===sid?'chosen':''}" data-act="shot" data-val="${esc(x.id)}" aria-pressed="${x.id===sid}" title="${esc(x.title)}">
 ${x.art?`<img class="thumb" src="/shot${Number(x.art)}.webp" alt="">`:`<span class="thumb stub">${icon('film')}</span>`}
 <span class="shot-name"><small>${x.id==='@unassigned'?'无镜号':esc(x.id)}</small><strong>${esc(x.title)}</strong>${status(...shotStatus(x))}</span></button>`
 const strip=`<section class="strip"><div class="strip-title"><h3>镜头列表 <span>${count}</span></h3>
 <div class="actions">${filter!=='all'?btn('allShots',filter,'close','plain small'):''}${editable()?btn('addEpisode','新增剧集','plus','plain small'):''}
 <label class="filter ${filter!=='all'?'on':''}" title="按状态筛选">${icon('filter')}<select id="filter" aria-label="筛选镜头状态">${choicesHTML(selectors.map(k=>[k,k==='all'?'全部状态':k]),filter)}</select></label>
 ${editable()?tool('addShot','添加镜头','plus'):''}</div></div>
 <div class="shots" role="group" aria-label="镜头，方向键切换">${group.map(card).join('')||'<p class="meta">本集还没有镜头</p>'}</div></section>`
 const banner=p.source==='qijing'?`<div class="banner">${icon('lock')}<span>本机只读快照 · ${date(p.updated)} 更新 · 未查询云端${p.readonly?'。旧记录仅查阅。':'。批注只存于工作台。'}</span>${btn('cost','费用明细','','small')}</div>`:''
 if(!s){
  root.innerHTML=banner+`<section class="inspector new-reel">${editable()?'<div class="add-script">'+btn('importShots','导入分镜稿','file','')+'</div>':''}${empty('先添加镜头','film',editable()?'添加镜号和名称后，就能登记素材、核对版本和记录审核。':'此分组暂无镜头。',editable()?btn('addShot','添加镜头','plus','primary'):'')}${strip}${budgetPanel()}</section>`
  return
 }
 const at=group.indexOf(s)
 const active=s.jobs.map(job).filter(j=>j?.active)
 const latest=principal(active)
 const finished=principal(active.filter(reviewable))
 const reviewAction=!p.readonly&&finished?btn('review',finished===latest?'记录审核':'审核已完成版本','pen','primary small',finished.key):''
 const step=(i,label,glyph)=>`<button class="tool" data-act="step" data-val="${esc(group[at+i]?.id)}" aria-label="${label}" title="${label}" ${group[at+i]?'':'disabled'}>${icon(glyph)}</button>`
 const picker=`<label class="file-pick" title="临时查看本机图片或视频">${icon('folder')}<span>本机预览</span><input id="screenFile" type="file" accept="image/*,video/*" aria-label="在此镜临时预览本机媒体"></label>`
 const stage=s.art?`<div class="frame"><img src="/shot${Number(s.art)}.webp" alt="${esc(title)}的演示分镜"></div>`:
 `<div class="bare">${icon('film')}<strong>临时查看本机画面</strong><p>选择这镜的图片或视频，不上传、不入库。离开此镜后清除。</p>${picker}</div>`
 root.innerHTML=banner+`<div class="cinema">
 <section class="inspector" id="inspector">
 <div class="viewport"><div class="cap">
 <div class="left">${s.id!=='@unassigned'?`<span class="sid" title="${esc(s.id)}">${esc(s.id)}</span>`:''}<h2>${esc(title)}</h2>${s.scale?`<small class="scale">${esc(s.scale)}</small>`:''}${status(...shotStatus(s))}${tool('handoff','查看 Codex 镜头定位','copy')}</div>
 <div class="stepper">${step(-1,'上一镜','arrowLeft')}<span>${at+1} / ${group.length}</span>${step(1,'下一镜','arrowRight')}</div></div>
 <div class="scene"><div class="still">${stage}</div><div class="local-screen" hidden></div></div>
 <div class="frame-tools"><div class="left">${!p.readonly&&s.id!=='@unassigned'?btn('openDirector','分镜编排','film','small plain')+btn('openHandoff',taskLabel(p,eid,sid),'','small plain'):''}<span class="frame-source">${s.art?'演示分镜 · '+esc(s.scale):'未关联媒体'}</span></div><div class="actions">${s.art?picker+tool('expand','放大分镜','expand'):''}</div></div>
 ${s.brief?`<p class="brief">${esc(s.brief)}</p>`:''}</div>
 ${strip}</section>
 <section class="shot-panel" aria-label="本镜版本与审核"><div class="tabs" role="group" aria-label="镜头详情">${tabs.map(([k,v,n])=>toggle('tab',k,v,tab,n)).join('')}</div>
 <div class="lower">${tab==='tree'?tree(reviews):
 (reviewAction||editable()?`<div class="other-actions">${reviewAction}${editable()?btn('addJob','登记素材','plus','plain small'):''}</div>`:'')+
 (tab==='versions'?jobList(s.jobs.map(job).reverse()):history())}</div>
 ${budgetPanel()}</section></div>`
 alignShot()
 syncScreen()
}
let mediaSession=null
function forgetScreen(){
 if(mediaSession){
  const {element,url}=mediaSession
  if(element){element.onerror=null;element.pause?.();element.removeAttribute('src')}
  URL.revokeObjectURL(url)
 }
 mediaSession=null
}
function syncScreen(){
 const input=$('#screenFile')
 if(!input)return
 const still=$('.frame img')
 if(still){
  const missing=()=>{
   if(!still.isConnected)return
   const warning=document.createElement('p')
   warning.className='bare'
   warning.textContent='演示分镜暂时不可用。可用本机预览或刷新重试。'
   still.replaceWith(warning)
   $('.frame-tools [data-act=expand]')?.remove()
  }
  still.onerror=missing
  if(still.complete&&!still.naturalWidth)missing()
 }
 const id=JSON.stringify(coordinate())
 input.onchange=()=>{
  const file=input.files[0];input.value=''
  if(!file||page!=='shots'||JSON.stringify(coordinate())!==id)return
  if(!/^(image|video)\//.test(file.type))return toast('请选择浏览器支持的图片或视频。')
  forgetScreen()
  mediaSession={id,url:URL.createObjectURL(file),video:file.type.startsWith('video/')}
  syncScreen()
 }
 if(!mediaSession||mediaSession.id!==id)return
 const local=$('.local-screen'),session=mediaSession
 if(!session.element){
  const media=session.element=document.createElement(session.video?'video':'img')
  media.controls=true;media.playsInline=true;media.alt='本机临时预览'
  media.onerror=()=>{
   if(mediaSession!==session||!media.isConnected)return
   forgetScreen();renderShots();toast('无法预览该文件，请重新选择。')
  }
  media.src=session.url
 }
 local.hidden=false;local.replaceChildren(session.element)
 $('.still').hidden=true
 $('.frame-tools').innerHTML='<span>临时预览 · 请核对版本</span>'+btn('releaseFile','关闭预览','close','plain small')
}
window.addEventListener('resize',alignShot)
function alignShot(){
 const rail=$('.shots'),chosen=$('.shot.chosen')
 if(!chosen)return
 const r=rail.getBoundingClientRect(),c=chosen.getBoundingClientRect()
 rail.scrollLeft+=c.left-r.left-(rail.clientWidth-c.width)/2
}
function versionName(j){
 if(!j)return '未匹配到版本'
 // Append a version suffix only when the identifier itself supplies one.
 const suffix=j.key.match(/(?:^|[-_])(v\d+)$/i)?.[1]
 return j.label+(suffix&&!j.label.toLowerCase().endsWith(suffix.toLowerCase())?' '+suffix:'')
}
function tree(reviews){
 const list=s.jobs.map(job).filter(Boolean)
 if(s.id==='@unassigned'){
  const counts=[['完成',j=>j.phase==='done'],['待画审',j=>j.active&&isVerifiable(j)&&!j.review],['在途',j=>j.phase==='pending'],['返工版',j=>j.revisionOf]]
  return '<div class="actions summary">'+counts.map(([k,match])=>chip(k+' '+list.filter(match).length)).join('')+'</div>'+jobList(list)
 }
 const active=list.filter(j=>j.active),current=principal(active)
 const actions=editable()?btn('addJob','登记素材','plus',current?'plain small':'primary'):''
 const action=reviewable(current)?btn('review','记录审核','pen','primary',current.key):''
 const notes=reviews.slice().sort((a,b)=>String(b.at).localeCompare(String(a.at)))
 const last=(notes.find(f=>f.job===current?.key&&!f.outdatedReason)||notes.find(f=>f.job===current?.revisionOf&&!f.outdatedReason)||notes[0])
 const prior=job(last?.job)
 const title=last?.outdatedReason?'历史意见 · 待复核':last?.job===current?.key?'本版意见':last?.job===current?.revisionOf?'上版意见':'本镜最近意见'
 const noteCard=last?`<section class="evidence"><div class="cap"><h3>${title}</h3>${btn('tab',reviews.length+' 条审核','history','plain small','history')}</div>
 ${last.outdatedReason?`<p class="meta">${esc(last.outdatedReason)}</p>`:'' }<div class="who">${prior&&!last.outdatedReason?`<button data-act="job" data-val="${esc(prior.key)}" title="${esc(prior.key)}">${esc(versionName(prior))}</button>`:esc(last.job)}
 ${last.verdict==='revise'?status('需返修','red'):status('通过','green')}</div>
 <p>${esc(last.note)}</p>${last.fix?`<p class="fix">${esc(last.fix)}</p>`:''}
 ${last.keep?`<p class="keep">${esc(last.keep)}</p>`:''}
 ${last.evidence?`<details><summary>查看证据</summary><p>${esc(last.evidence)}</p></details>`:''}</section>`:''
 const seen=new Set(active.map(j=>j.key)),all=[...active]
 for(let i=0;i<all.length;i++)for(const ref of all[i].refs){
  if(job(ref)&&!seen.has(ref)){seen.add(ref);all.push(job(ref))}
 }
 const links=all.filter(j=>j.refs.length)
 const used=new Set(),parents=[]
 const stack=(current?.refs||[]).map(key=>({key,level:0})).reverse()
 while(stack.length){
  const {key,level}=stack.pop()
  if(used.has(key)||key===current?.key)continue
  used.add(key)
  const ref=job(key)
  parents.push({key,level,ref})
  if(ref)for(let i=ref.refs.length-1;i>=0;i--)stack.push({key:ref.refs[i],level:level+1})
 }
 const other=all.filter(j=>j.key!==current?.key&&!used.has(j.key))
 const showNode=({ref:j,level,key})=>j?`<button class="node ${level?'indented':''}" title="${esc(j.key+' · '+modelName(j))}" data-act="job" data-val="${esc(j.key)}"><span>${level?'':mediaIcon(j)}${esc(j.label)}</span>${jobStatus(j)}</button>`:`<div class="info">未匹配引用 ${esc(key)}</div>`
 const graph=parents.length||other.length?`<section class="graph">
 ${parents.length?`<h3>上游依赖 <small>${parents.length}</small></h3>${parents.map(showNode).join('')}`:''}
 ${other.length?`<h3>其他关联版本 <small>${other.length}</small></h3>${other.map(ref=>showNode({ref})).join('')}`:''}
 ${s.needs.length||links.length?`<details class="links"><summary>工作流与引用顺序${links.length?` · ${links.length} 个版本有引用`:''}</summary>
 ${s.needs.length?`<p>依赖项　${s.needs.map(esc).join(' · ')}</p>`:''}
 ${links.map(j=>`<p><strong>${esc(j.key)}</strong>　←　${j.refs.map(esc).join(' → ')}</p>`).join('')}</details>`:''}</section>`:''
 const blockers=new Set([...s.reasons,...active.flatMap(j=>j.reasons.map(x=>j.label+' · '+x))])
 const focus=current?jobState(current):['待登记','neutral']
 if(isVerifiable(current)&&!current.review&&focus[1]==='amber')focus[0]=current.kind==='audio'?'待声音审核':'待画面审核'
 if(current)blockers.delete(current.label+' · '+focus[0])
 const main=current?`<div class="cap">${status(...focus)}${btn('job','查看版本','chev','small plain',current.key)}</div>
 <div class="current-version"><span>当前版本</span><button data-act="job" data-val="${esc(current.key)}" title="${esc(current.key)}">${esc(versionName(current))}${icon('chev')}</button>
 <span>${current.imported?'素材来源':current.kind==='video'?'视频模型':current.kind==='audio'?'声音模型':'图像模型'}</span><b>${esc(current.imported?'本地参考图':current.model||'未知')}</b>
 <span>${current.phase==='done'?'本版估计':'本版预留'}</span><b>${fmt(current.phase==='done'?current.estimated:current.reserve)} 积分</b></div>`:''
 return `<section class="current">${main}
 ${blockers.size?`<div class="warning ${current?.phase==='pending'?'waiting':''}">${[...blockers].map(esc).join('<br>')}</div>`:''}
 <div class="act-row">${action}${actions}</div></section>${graph}${noteCard}`
}
function locations(){
 const result=new Map()
 for(const ep of p.episodes)for(const x of ep.shots)for(const k of x.jobs){
  if(!result.has(k))result.set(k,[])
  result.get(k).push({episode:ep.title,shot:x.id==='@unassigned'?'未标镜号':x.id,title:x.title})
 }
 return result
}
function jobList(list,places){
 if(!list.length)return empty('暂未登记素材','image',editable()&&s?'登记已有版本，即可核对费用和上游引用。':'当前分组没有可显示的版本。')
 const row=j=>{
  const refs=places?.get(j.key)||[]
  const context=refs.length>1?`共用 · ${refs.length} 镜`:refs[0]?.shot||'未分配'
  const name=modelName(j)
  const cost=j.phase==='done'?'估计':'预留'
  const value=fmt(j.phase==='done'?j.estimated:j.reserve)
  return `<button class="job" data-act="job" data-val="${esc(j.key)}">
   <span class="jobtype">${mediaIcon(j)}${jobLabel(j)}</span>
   <span class="jobmain"><strong><span class="mobile-type">${jobLabel(j)} · </span>${esc(j.label)}</strong><small>${esc(j.key)}${j.revisionOf?'　← '+esc(j.revisionOf):''}</small></span>
   ${places?`<span class="job-place" title="${esc(refs.map(x=>`${x.episode} / ${x.shot} · ${x.title}`).join('、'))}">${esc(context)}</span>`:''}
   <span class="jobmodel">${esc(name)}</span>
   <span class="job-fee"><small>${cost}</small>${value}<span class="unit"> 积分</span></span>${jobStatus(j)}${icon('chev')}</button>`
 }
 return `<div class="jobs ${places?'with-shot':''}"><div class="job-cols" aria-hidden="true"><span>类型</span><span>素材 / 版本编号</span>${places?'<span>镜号</span>':''}<span>模型</span><span>积分</span><span>状态</span></div>${list.map(row).join('')}</div>`
}
function renderDelivery(){
 const d=e.delivery
 if(!d?.applicable){
  root.innerHTML=`<section class="delivery"><div class="cap">${episodeSelect()}</div>${empty('暂无逐镜交付统计','film',d?.notice||'请重新读取本机记录。',btn('deliveryTab','查看所有版本','assets','small'))}</section>`
  return
 }
 const total=d.counts
 const filters=[['','全部镜头',total.total],['passed','画审通过',total.passed],['review','待画审',total.review],['check','待核对或返修',total.check],['pending','在途',total.pending],['missing','未登记',total.missing],['unknown','未知',total.unknown]]
 const color={passed:'green',review:'amber',check:'red',pending:'blue',missing:'neutral',unknown:'neutral'}
 const available=filters.filter(([k,label,n])=>!k||n)
 if(!available.some(([k])=>deliveryFilter===k))deliveryFilter=''
 const matches=d.shots.filter(x=>!deliveryFilter||x.state===deliveryFilter)
 root.innerHTML=`<section class="delivery">
  <div class="cap"><div class="left"><h2>逐镜交付</h2>${episodeSelect()}</div>
  <div class="actions">${btn('goto','分镜编排','film','small plain','director')}</div></div>
  <div class="delivery-totals">
   <div><span>已产出视频</span><strong>${total.produced} <small>/ ${total.total} 镜</small></strong></div>
   <div><span>画审通过</span><strong>${total.passed} <small>镜</small></strong></div>
   <div><span>待画审</span><strong>${total.review} <small>镜</small></strong></div>
   <div><span>待核对或返修</span><strong>${total.check} <small>镜</small></strong></div>
  </div><p class="meta">${esc(d.notice)}</p>
  <div class="tabs" role="group" aria-label="交付状态">${available.map(([key,label,n])=>toggle('deliveryFilter',key,label,deliveryFilter,n)).join('')}</div>
  <div class="delivery-list">${matches.map(r=>{
   const shot=find(e.shots,r.id),version=job(r.job)
   return `<button type="button" data-act="locate" data-val="${esc(JSON.stringify([eid,r.id]))}" class="delivery-shot">
     ${shot?.art?`<img alt="" src="/shot${Number(shot.art)}.webp">`:'<span class="delivery-stub">'+icon('film')+'</span>'}
     <span class="delivery-title"><code>${esc(r.id)}</code><b>${esc(r.title)}</b></span>
     <span class="delivery-versions">${esc(version?.label||(!r.versions.length?'暂无当前视频':r.versions.length+' 个当前视频'))}<small>${esc(version?.key||r.versions.join(' / '))}</small></span>
     <span class="delivery-reasons">${esc(r.reasons.join('　'))}</span>${status(r.label,color[r.state])}${icon('chev')}</button>`
  }).join('')}</div></section>`
}
function renderAssets(){
 if(reviewingDelivery)return renderDelivery()
 const places=locations()
 const filterSelect=(id,title,keys,chosen)=>`<select id="${id}" aria-label="${title}">${choicesHTML([['',title],...[...new Set(keys)].map(k=>[k,k])],chosen)}</select>`
 const states=p.jobs.map(j=>jobState(j)[0])
 if(!states.includes(assetState))assetState=''
 root.innerHTML=`<div class="bar">${search('jobsearch','搜索素材','搜索名称、镜号、模型或版本编号',q)}${filterSelect('kind','全部类型',p.jobs.map(jobLabel),assetFilter)}${filterSelect('assetState','全部状态',states,assetState)}
 ${editable()&&s?btn('addJob','登记素材','plus','primary'):''}</div>
 <div class="result-meta"><span id="assetCount" aria-live="polite"></span>
 <span>${p.source==='qijing'?'本机只读快照 · 未联网检查素材':'本机登记 · 积分为估计值'}</span></div><section id="assetList"></section>`
 const draw=()=>{
  const terms=q.trim().toLowerCase().split(/\s+/)
  const list=p.jobs.filter(j=>{
   if(assetFilter&&jobLabel(j)!==assetFilter||assetState&&jobState(j)[0]!==assetState)return false
   const haystack=[j.label,j.key,modelName(j),j.revisionOf,...(places.get(j.key)||[]).flatMap(x=>[x.episode,x.shot,x.title])].join(' ').toLowerCase()
   return terms.every(t=>haystack.includes(t))
  })
  $('#assetCount').textContent=list.length===p.jobs.length?`共 ${list.length} 个版本`:`显示 ${list.length} / ${p.jobs.length} 个版本`
  $('#assetList').innerHTML=list.length?jobList(list,places):p.jobs.length?
   empty('没有匹配的素材','search','更换搜索词或放宽类型、状态筛选。',btn('clearAssets','清除筛选','','small')):
   empty('还没有素材','assets',editable()&&s?'可登记已有图片、视频或音频的版本信息，媒体保留在原位置。':editable()?'先在镜头工作台添加镜头。':'当前快照没有登记任何版本。',btn('goto','返回镜头工作台','shots','small','shots'))
 }
 $('#jobsearch').oninput=ev=>{q=ev.target.value;draw()}
 $('#kind').onchange=ev=>{assetFilter=ev.target.value;draw()}
 $('#assetState').onchange=ev=>{assetState=ev.target.value;draw()}
 draw()
}
function history(){
 const writes=p.feedback.filter(f=>f.episode===eid&&f.shot===sid)
 const uses=p.uses.filter(u=>u.episode===eid&&u.shot===sid)
 return row(...writes.map(feedbackCard),...uses.map(u=>{
  const c=find(p.candidates,u.candidate)
  return `<div class="record"><span class="meta">${date(u.at)} · 经验引用 · ${shownState(c)}</span><h3>${esc(c.scene)}</h3><p>${esc(u.note)}</p>${c.state==='approved'&&!c.holdReason?btn('candidate','查看经验','book','small',c.id):'<small>此经验已失效，仅保留引用历史。</small>'}</div>`
 }))||empty('此镜头暂无本地审核或引用记录','feedback')
}
function shotRef(f){
 const episode=find(p.episodes,f.episode),shot=episode&&find(episode.shots,f.shot)
 const id=f.shot==='@unassigned'?'未标镜号':f.shot
 const title=[episode?.title,id,shot?.title].filter(Boolean).join(' / ')
 return {episode,shot,id,title}
}
function feedbackCard(f){
 const c=p.candidates.find(c=>c.feedback===f.id&&['approved','pending'].includes(c.state))
 const ref=shotRef(f),hold=f.outdatedReason||f.restrictionReason||(!ref.shot||f.shot==='@unassigned'?'未标镜号的素材意见只保留在本地记录中。':'')
 return `<div class="record"><div class="cap"><div class="left">${chip(f.verdict==='pass'?'通过':'返修',f.verdict==='pass'?'green':'red')}<strong>${esc(ref.id)} · ${esc(f.job)}</strong></div><small>${date(f.at)}</small></div>
 <p>${esc(f.note)}</p>${lines({'审核证据':f.evidence,'创作原意':f.intent,'需要保留':f.keep,'具体做法':f.fix})}
 ${hold?`<p class="meta">${esc(hold)}</p>`:''}
 <div class="actions">${c?btn('candidate','经验'+shownState(c),'book','small',c.id):!hold&&!p.readonly?btn('nominate','提炼经验','plus','small',f.id):''}${f.verdict==='revise'&&!p.readonly&&!hold?btn('toEdit','拟定返修','edit','small',f.id):''}${btn('origin','定位镜头','locate','small plain',f.id)}</div></div>`
}
const held=c=>c.holdReason&&['pending','approved'].includes(c.state)
const shownState=c=>held(c)?(c.state==='approved'?'暂停复用':'待复核'):stateNames[c.state]
const tone=c=>held(c)||c.state==='pending'?'amber':c.state==='approved'?'green':'neutral'
const candidateKind=c=>c.kind==='success'?'成功经验':'错误经验'
function candidateCard(c){
 const f=find(p.feedback,c.feedback)
 const a={...f,...c.supplement}
 const ref=shotRef(f)
 const scope=c.scope==='episode'?ref.episode?.title||'原剧集':'本项目全部剧集'
 const same=p.candidates.filter(v=>v.id!==c.id&&v.state==='approved'&&!v.holdReason&&v.scene===c.scene&&(v.scope==='project'||c.scope==='project'||v.episode===c.episode))
 const conflict=c.state==='pending'&&same.length
 const isSuccess=c.kind==='success',applicable=c.scope==='project'||eid===c.episode
 const canUse=applicable&&!c.holdReason&&e.shots.some(x=>x.id!=='@unassigned')
 const action=p.readonly?'':c.state==='pending'?(c.holdReason?'':btn('approved','批准入库','check','primary',c.id))+btn('rejected','拒绝','','',c.id):c.state==='approved'?row(canUse?btn('reuse','引用到镜头','link','primary',c.id):'',btn('revoked','撤销','undo','',c.id)):''
 return `<article class="record candidate">
 <div class="cap"><div class="left">${chip(candidateKind(c),isSuccess?'green':'red')}<h2>${esc(c.scene)}</h2></div>${status(shownState(c),tone(c))}</div>
 <p class="meta">${esc(ref.title)}　·　${esc(f.job)}　·　${date(c.at)}</p>
 <div class="evidence">
 <div><h3>镜头反馈</h3><p>${esc(a.note)}</p>${lines({'审核证据':a.evidence,'创作原意':a.intent})}</div>
 ${ref.shot?.art?`<figure><img src="/shot${Number(ref.shot.art)}.webp" alt="${esc(ref.shot.title)}的演示分镜"><figcaption>演示分镜 · 仅供定位</figcaption></figure>`:''}
 </div>
 <div class="finding"><h3>${isSuccess?'可复用做法':'返修建议'}</h3>${lines({'需要保留':a.keep,[isSuccess?'成功做法':'修改方法']:a.fix,'复用范围':scope,'适用条件':c.boundary})}</div>
 ${conflict?`<details class="conflict"><summary>已有 ${same.length} 条同场景经验，展开对照后再审批</summary>${same.map(v=>`<p><strong>${esc(v.shot)} · ${candidateKind(v)}</strong>　${esc(v.supplement?.fix||find(p.feedback,v.feedback)?.fix)}<br>${esc(v.boundary)}</p>`).join('')}</details>`:''}
 ${c.history.map(h=>`<p class="meta">导演${stateNames[h.state]} · ${date(h.at)}　${esc(h.reason)}</p>`).join('')}
 ${c.holdReason?`<p class="problem">${esc(c.holdReason)} 仅保留历史，暂停批准和复用。</p>`:''}
 ${c.state==='approved'&&!canUse&&!c.holdReason?`<p class="meta">${!applicable?'该经验仅限原剧集，定位到原镜头后可引用。':'本集还没有可引用的镜头。'}</p>`:''}
 <div class="actions">${action}${btn('origin','定位镜头','locate','plain',f.id)}</div>
 </article>`
}
// Focused queue with one decision at a time. Only the visible record exposes actions.
function casebook(host,items,feedback=false){
 const active=find(items,pickId)||items[0]
 pickId=active.id
 const summary=item=>{
  const f=feedback?item:find(p.feedback,item.feedback)
  const ref=shotRef(f)
  return `<button class="case" data-id="${esc(item.id)}" aria-pressed="${active.id===item.id}">
    <span class="case-key">${esc(ref.id)} · ${esc(f.job)}</span>
    <strong>${esc(feedback?f.note:item.scene)}</strong>
    <span class="case-summary">${feedback?(f.outdatedReason?status('待复核','amber'):status(f.verdict==='pass'?'通过':'返修',f.verdict==='pass'?'green':'red')):status(shownState(item),tone(item))}
    <small>${esc(feedback?ref.episode?.title:candidateKind(item))}</small></span></button>`
 }
 host.innerHTML=`<div class="casebook">
 <section class="case-index"><div class="case-count">${feedback?'镜头反馈':page==='experience'?'适用经验':'经验候选'} <b>${items.length}</b></div>
 <div class="case-list" aria-label="选择记录" role="group">${items.map(summary).join('')}</div></section>
 <section class="case-reader" aria-label="当前记录"></section></div>`
 const reader=host.querySelector('.case-reader')
 const rows=[...host.querySelectorAll('.case')]
 function draw(item){
  if(feedback){
   const ref=shotRef(item)
   reader.innerHTML=`<h2>${esc(ref.title)}</h2>${feedbackCard(item)}`
  }else reader.innerHTML=candidateCard(item)
 }
 rows.forEach((b,i)=>b.onclick=()=>{
  $('#headline .receipt')?.remove()
  pickId=items[i].id
  rows.forEach(r=>r.setAttribute('aria-pressed',String(b===r)))
  draw(items[i])
  if(narrow.matches)reader.scrollIntoView({block:'start'})
 })
 const selected=rows[items.indexOf(active)]
 const list=host.querySelector('.case-list')
 if(list.clientHeight<list.scrollHeight)list.scrollTop=selected.offsetTop-list.offsetTop
 draw(active)
}
function renderFeedback(){
 const reviews=queue==='reviews'
 const tabs=[['pending','待审批',pending()],['all','全部候选',p.candidates.length],['reviews','镜头反馈',p.feedback.length]]
 const items=reviews?p.feedback:p.candidates.filter(c=>queue==='all'||c.state==='pending')
 root.innerHTML=`<div class="tabs queue" role="group" aria-label="审核分类">${tabs.map(([k,v,n])=>toggle('queue',k,v,queue,n)).join('')}</div>
 <div class="bar">${search('reviewSearch','搜索审核记录','搜索场景、镜号、版本或反馈',reviewQuery)}
 ${queue==='all'?`<select id="reviewState" aria-label="候选状态">${choicesHTML([['','全部状态'],...Object.entries(stateNames)],reviewState)}</select>`:''}
 <span class="meta">${p.readonly?'历史任务仅供查阅。':'仅限本项目。批准后可检索复用，平台选版和生成仍需独立授权。'}</span></div><div id="reviewItems"></div>`
 const draw=()=>{
  const words=reviewQuery.trim().toLowerCase().split(/\s+/)
  const hits=items.filter(item=>{
   const f=reviews?item:find(p.feedback,item.feedback)
   const haystack=[item.scene,shotRef(f).title,f.job,f.note].join(' ').toLowerCase()
   return (queue!=='all'||!reviewState||reviewState===item.state)&&words.every(t=>haystack.includes(t))
  })
  const box=$('#reviewItems')
  if(hits.length)return casebook(box,hits,reviews)
  if(items.length)box.innerHTML=empty('没有匹配的记录','search','请更换关键词或清除筛选条件。',btn('clearReview','清除筛选','','small'))
  else if(p.readonly)box.innerHTML=empty('旧任务仅供查阅','lock','历史画审状态保留在对应素材版本中。',btn('goto','查看素材与版本','assets','small','assets'))
  else if(queue==='pending'&&p.candidates.length)box.innerHTML=empty('待审批已清空','checklist','本项目的审批记录可在全部候选中查阅。',btn('queue','查看全部候选','','','all'))
  else if(!reviews&&p.feedback.length)box.innerHTML=empty('暂时没有候选','feedback','从镜头反馈中提炼成功做法或返修建议。',btn('queue','查看镜头反馈','','','reviews'))
  else box.innerHTML=empty('暂无审核记录','checklist','在具体镜头记录审核后，可将反馈提炼为经验候选。',btn('goto','前往镜头工作台','shots','','shots'))
 }
 $('#reviewSearch').oninput=ev=>{$('#headline .receipt')?.remove();reviewQuery=ev.target.value;draw()}
 if($('#reviewState'))$('#reviewState').onchange=ev=>{$('#headline .receipt')?.remove();reviewState=ev.target.value;draw()}
 draw()
}
function renderExperience(){
 const rows=p.candidates.filter(c=>c.state==='approved'&&!c.holdReason&&(c.scope==='project'||c.episode===eid))
 root.innerHTML=`<div class="bar">${search('scenes','按场景检索','按场景检索，如黄昏、视线引导',scene)}
 <select aria-label="经验类型" id="expkind">${choicesHTML([['','全部经验'],['error','错误经验'],['success','成功经验']],expKind)}</select>
 ${!p.readonly?btn('queue',pending()?`审核候选 (${pending()})`:'审核候选','feedback','','pending'):''}</div>
 <div class="result-meta"><span id="hitCount" aria-live="polite"></span><span>仅含本剧通用和当前剧集已批准的经验</span></div><div id="hits"></div>`
 const draw=()=>{
  const hits=rows.filter(c=>(!expKind||c.kind===expKind)&&c.scene.toLowerCase().includes(scene.trim().toLowerCase()))
  $('#hitCount').textContent=`显示 ${hits.length} / ${rows.length} 条`
  const host=$('#hits')
  if(hits.length)return casebook(host,hits)
  const more=p.candidates.some(c=>c.state==='approved')
  let detail='从具体镜头的审核意见提炼候选，由导演批准后即可复用。'
  let action=btn('goto','前往镜头工作台','shots','','shots')
  if(p.readonly){detail='旧任务只保留本机的版本记录。切换到可编辑项目即可积累经验。';action=btn('projects','切换项目','folder')}
  else if(rows.length){detail='更换场景词或清除筛选条件。';action=btn('clearScenes','清除筛选')}
  else if(p.candidates.some(c=>c.state==='approved'&&c.holdReason)){detail='原始证据需复核，相关经验已暂停复用。';action=btn('queue','查看审批记录','feedback','','all')}
  else if(more){detail='其他剧集有专属经验，请在上方切换剧集。';action=btn('queue','查看审批记录','feedback','','all')}
  else if(pending()){detail=`还有 ${pending()} 条经验候选待审批。批准后，可按适用场景检索并引用到镜头。`;action=btn('queue','查看待审批','feedback','primary','pending')}
  host.innerHTML=empty('本集暂无匹配的已批准经验','book',detail,action)
 }
 $('#scenes').oninput=ev=>{scene=ev.target.value;draw()}
 $('#expkind').onchange=ev=>{expKind=ev.target.value;draw()}
 draw()
}
function renderData(){
 root.innerHTML=`<div class="sources">
 <section><h3>工作台数据</h3><p>项目、审核、文档和偏好保存在本机独立数据库。明文备份包含本地记录和审计，请妥善保管。</p>
 <details><summary>备份范围与恢复方式</summary>
 <p>备份包含已保存的分镜和手填内容，不含暂存、个人方法与专项库、媒体、凭据或奇镜原库。</p>
 <p>在项目目录执行以下命令。请将文件名换成实际文件名，目标目录必须为空或不存在。</p><code>python3 -B app.py restore "工作台.backup.json" "恢复验收"</code></details></section>
 <section><div class="cap"><h3>奇镜快照</h3>${btn('refresh','刷新本机记录','re','small plain')}</div>
 <p>${esc(data.snapshot)}</p><p>只读本机记录，未查询云端进度、余额或退款。</p>
 </section></div>
 <details class="sync-guide"><summary>GitHub 加密换机与离线资料包</summary>
 <p>双击项目里的「加密同步.command」。单独保管原恢复密钥，首次启动新电脑上的工作台前先恢复到空目录。</p>
 <dl>
  <dt>工作台与凭据</dt><dd>原电脑选 1 查状态，选 2 加密上传到本人私库。新电脑选 5 导入原密钥，再选 3 恢复、选 1 核对。</dd>
  <dt>个人方法与专项</dt><dd>原电脑选 12 导出离线资料包，单独带走。新电脑导入密钥后选 13 恢复。两份索引不随私库同步。</dd>
 </dl>
 <p>要带走暂存的修改，请先保存分镜。媒体、奇镜原库和平台登录状态需另行处理。网页不连接 GitHub，也不显示密钥。</p>
 </details>
 <section class="activity">
 <div class="bar"><h2>操作记录</h2>
 ${search('auditQuery','搜索操作记录','搜索操作、对象、项目或来源',auditQuery)}
 <select id="auditScope" aria-label="审计范围">${choicesHTML([['project','本项目'],['all','全部本地操作']],auditScope)}</select></div>
 <p id="auditCount" class="meta" aria-live="polite"></p><div id="audit"></div></section>`
 const scope=$('#auditScope')
 const draw=()=>{
  const matching=data.audit.filter(a=>auditScope==='all'||a.project===pid)
  const title=a=>find(data.projects,a.project)?.title||(a.project?'关联快照':'工作台')
  const terms=auditQuery.toLowerCase().trim().split(/\s+/)
  const rows=matching.filter(a=>terms.every(t=>[a.label,a.detail,a.actor,title(a),a.target].join(' ').toLowerCase().includes(t)))
  $('#auditCount').textContent=`显示 ${rows.length} / ${matching.length} 条${auditScope==='project'?' · 文档编辑和备份导出请查看全部本地操作':''}`
  $('#audit').innerHTML=rows.length?`<div class="audit-head" aria-hidden="true"><span>时间</span><span>操作</span><span>对象与摘要</span><span>项目</span><span>来源</span></div>`+rows.map(a=>`<div class="audit"><time title="${esc(a.at)}">${date(a.at)}</time><strong>${esc(a.label)}</strong><span class="audit-detail">${esc(a.detail||'工作台备份')}</span><span class="audit-project">${esc(title(a))}</span><span class="audit-actor">${esc(a.actor)}</span></div>`).join(''):
  auditQuery?empty('没有匹配的操作','search','换个搜索词或清除搜索。',btn('clearAudit','清除搜索')):
  empty('此范围暂无操作记录','history','保存笔记、登记版本或审批经验后，变更会按时间倒序显示。',auditScope==='project'&&data.audit.length?btn('allAudit','查看全部本地操作'):'' )
 }
 scope.onchange=ev=>{auditScope=ev.target.value;draw()}
 $('#auditQuery').oninput=ev=>{auditQuery=ev.target.value;draw()}
 draw()
}
function show(title,html,wide=false){
 modal.onscroll=null
 if(!modal.open)returnPoint=blurredButton()
 if(url){URL.revokeObjectURL(url);url=null}
 modal.className=wide?'wide':''
 modal.innerHTML=`<div class="dialog-cap"><h2 id="dialog-title">${esc(title)}</h2>${tool('close','关闭','close')}</div><div class="dialog-body">${html}<div id="dialog-error" role="alert"></div></div>`
 if(!modal.open)modal.showModal()
 modal.scrollTop=0
 const field=modal.querySelector('[autofocus],form :is(input,select,textarea), #handoff, .picture')
 refocus(field||modal.querySelector('button'))
}
function guard(next){
 if(writing)return
 if(!dirty)return next()
 discardNext=next
 show('有尚未保存的修改',`<p>离开后，当前编辑的内容会丢失。</p><div class="buttons">${btn('discard','放弃修改','','danger')}${btn('close','继续编辑','','primary')}</div>`)
 refocus($('#modal [data-act=close].btn'))
}
function resumeModalDraft(){
 $('#abandon').hidden=true
 const candidates=modal.querySelectorAll('form[data-dirty] :is(input,select,textarea,button):enabled')
 const field=[...candidates].find(el=>el.getClientRects().length&&!el.closest('[inert]')&&!el.readOnly)
 field?.scrollIntoView({block:'nearest'})
 refocus(field||modal.querySelector('[data-act=close]'))
}
function closeModal(){
 if(writing)return
 if($('#abandon:not([hidden])')){
  resumeModalDraft()
  return
 }
 if($('#modal form[data-dirty]')){
  const ask=$('#abandon')
  ask.hidden=false
  ask.scrollIntoView({block:'nearest'})
  refocus(ask.querySelector('[data-act=keepDraft]'))
 }else modal.close()
}
const field=(name,title,placeholder='',required=true,max=80,value='')=>`<label>${esc(title)}<input name="${name}" placeholder="${esc(placeholder)}" value="${esc(value)}" maxlength="${max}" ${required?'required':''}></label>`
const area=(name,title,placeholder='',required=true,max=2000)=>`<label>${esc(title)}<textarea name="${name}" placeholder="${esc(placeholder)}" rows="2" maxlength="${max}" ${required?'required':''}></textarea></label>`
const amount=(name,title)=>`<label>${title}<input type="number" min="0" max="1000000000" step="0.0001" name="${name}" placeholder="留空为未知"></label>`
const select=(name,title,options,current)=>`<label>${esc(title)}<select name="${name}" required>${options.map(([k,v])=>`<option value="${esc(k)}" ${current===k?'selected':''}>${esc(v)}</option>`).join('')}</select></label>`
const note=t=>`<p class="info">${esc(t)}</p>`
function form(title,html,label,action,base={},transform=x=>x){
 show(title,`<form class="dialog-form" data-kind="${action}">${html}
 <div class="buttons">${btn('close','取消')}<button class="btn primary" type="submit">${esc(label)}</button></div></form>
 <div id="abandon" hidden><strong>有未保存的内容</strong><div class="actions">${btn('leaveDraft','放弃修改','','small danger')}${btn('keepDraft','继续编辑','','small primary')}</div></div>`)
 const form=modal.querySelector('form')
 form.oninput=form.onchange=()=>{form.dataset.dirty='true'}
 form.onsubmit=async ev=>{
  ev.preventDefault()
  const submit=form.querySelector('[type=submit]')
  if(submit.disabled)return
  const fd=new FormData(form),x=Object.fromEntries(fd)
  for(const k of ['budget','estimated'])if(k in x)x[k]=x[k]===''?null:Number(x[k])
  $('#dialog-error').textContent=''
  $('#abandon').hidden=true
  submit.disabled=true
  submit.textContent='保存中…'
  form.inert=true
  try{
   const result=await mutate(action,{...base,...transform(x,fd)})
   modal.close()
   if(['project_create','episode_add','shot_add','nominate','reuse','decide'].includes(action))window.scrollTo(0,0)
   if(action==='feedback'&&p){
    const f=find(p.feedback,result.id)
    show('已记录审核',feedbackCard(f)+(f.shot==='@unassigned'||f.outdatedReason||f.restrictionReason?'':note('可将本次意见整理为经验候选，待导演批准后复用。')))
   }else if(p&&(action==='nominate'||action==='decide')&&['feedback','experience'].includes(page)){
    // A floating toast can cover the evidence for the next decision on mobile.
    const receipt=document.createElement('span')
    receipt.className='receipt'
    receipt.setAttribute('role','status')
    $('#headline').append(receipt)
    receipt.textContent=action==='nominate'?'已提交候选，等待审批':
     ({approved:'上条经验已入库',rejected:'已拒绝上条候选',revoked:'已撤销经验'})[base.state]
    refocus($('#main'))
   }else toast(action==='decide'?('经验'+stateNames[base.state]):'已保存到本机')
  }catch{
   form.inert=false
   submit.disabled=false;submit.textContent=label
  }
 }
}
function projects(){
 show('切换项目',`<div class="bar">${search('projsearch','搜索项目','搜索项目名称或编号')}${btn('newProject','新建项目','plus','primary')}</div><div class="projectList"></div>`,true)
 const draw=()=>{
  const text=$('#projsearch').value.trim().toLowerCase()
  const rows=data.projects.filter(x=>[x.title,x.id].join(' ').toLowerCase().includes(text))
  $('.projectList').innerHTML=['local','qijing','demo'].map(src=>{
   const a=rows.filter(x=>x.source===src)
   if(!a.length&&(text||src!=='qijing'))return ''
   return `<p class="hint">${src==='qijing'?'奇镜快照 · '+esc(data.snapshot):src==='demo'?'独立演示数据':'本机项目'}</p>${a.map(x=>`<button data-act="project" data-val="${esc(x.id)}" aria-pressed="${pid===x.id}" class="project-item ${pid===x.id?'chosen':''}">${icon(x.readonly?'lock':'film')}<span><strong>${esc(x.title)}</strong><small>${modes[x.mode]} · ${x.jobs.length} 个版本 · ${date(x.updated)} · ${esc(x.id.slice(-6))}</small></span>${pid===x.id?icon('check'):icon('chev')}</button>`).join('')}`
  }).join('')||empty('没有匹配项目','search','试试更短的名称或清除搜索。',btn('clearProject','清除搜索','','small'))
 }
 $('#projsearch').oninput=draw
 refocus($('#projsearch'));draw()
}
function cost(){
 const external=p.source==='qijing'
 const values=[['预算上限',p.budget],[external?'预算已用':'预计已用',p.spent],['预留',p.reserved],['可用',p.available],['项目累计',p.total]]
 if(external)values.push(['开启后变化',p.sinceOpen],['已结算估计',p.settled])
 show('项目费用 · 积分',`<p class="ledger-title">${esc(p.title)} <small>${sourceName(p)}</small></p>
 <dl class="ledger">${values.map(([name,n],i)=>`<dt>${name}</dt><dd class="${i===3?'balance':''}">${fmt(n)}</dd>`).join('')}</dl>`+
 (external?note((p.costSource==='mcp'?'按已安装奇镜 MCP 的费用规则复算。':p.costSource==='unknown'?'账目不完整，缺项保留未知。':'按本机快照估算，未用 MCP 复核。')+(p.costMismatch?'与本机备用算法有差异，已采用 MCP 结果。':'')+(p.lastChecked?'上次由奇镜核对于 '+date(p.lastChecked)+'。':'')):'')+
 note(external?'预留只计尚未结算且未停用的任务。超分失败可能仍有底片费用，付费取消也可能产生消耗。当前未查询云端余额。':'估计值包含返工前的旧版。缺少估价时显示未知。工作台未连接计费平台。')+
 note('预算、审核和经验批准均不代表付费授权。'))
}
function jobDetail(key,back=[]){
 modal.jobPath=back
 const j=job(key)
 if(!j)return toast('快照中未匹配此引用')
 const downstream=p.jobs.filter(x=>x.refs.includes(key))
 const links=(label,list)=>list.length?`<div class="job-links"><span>${label}</span><div class="actions">${list.map((k,i)=>btn('relatedJob',(label==='引用顺序'?`${i+1}. `:'')+k,'link','small',k)).join('')}</div></div>`:''
 const shots=p.episodes.flatMap(a=>a.shots.filter(b=>b.jobs.includes(key)).map(b=>[a,b]))
 show(j.label,`<div class="left job-summary">${back.length?btn('previousJob','返回上一级','arrowLeft','small plain',back.at(-1)):''}${chip(jobLabel(j))}${jobStatus(j)}</div>
 <div class="job-facts">${lines({'版本':j.key,[j.imported?'来源':'模型']:j.imported?'本地参考图':j.model||'未知','所属镜头':shots.map(([a,b])=>a.title+' / '+(b.id==='@unassigned'?'未标镜号':b.id)).join('、')||'未知','本机任务':phases[j.phase]||'未知','队列状态':j.needsWriteBack?((phases[j.progress]||'未知')+' · 等待画布回填'):'','奇镜上次核对':j.checkedAt?date(j.checkedAt):'','预估积分':fmt(j.estimated),'预留':j.phase!=='done'?fmt(j.reserve):'',[j.kind==='audio'?'声音审核':'画面审核']:j.review==='pass'?'通过':j.review==='revise'?'返修':'未记录','本地选版':editable()?(choices[j.localChoice]||'未选定'):'','平台选版':choices[j.decision]||'无确认记录','原因':j.reasons.join('、')})}</div>
 ${(j.choices||[]).map(x=>`<p class="meta">${date(x.at)} · ${choices[x.choice]} · ${esc(x.reason)}</p>`).join('')}
 ${links('引用顺序',j.refs)}${links('所影响的下游',downstream.map(x=>x.key))}${links('原版',j.revisionOf?[j.revisionOf]:[])}${links('返工版',p.jobs.filter(x=>x.revisionOf===key).map(x=>x.key))}
 ${shots.length?`<div class="actions jump">${shots.map(([a,b])=>btn('locate',b.id==='@unassigned'?'查看原始分组':a.title+' / '+b.id,'locate','small',JSON.stringify([a.id,b.id]))).join('')}</div>`:''}
 <div class="media-preview"><label for="preview">临时查看本机媒体${j.sourceSeconds?' · 原件 '+j.sourceSeconds+' 秒':''}</label><input type="file" accept="image/*,video/*,audio/*" aria-label="选择本机媒体" id="preview"><div id="media"></div>
 <small>仅在当前窗口预览，不上传、不存储。请核对所选文件与版本一致。</small></div>
 <div class="buttons">${editable()&&j.active&&j.phase==='done'?row(j.localChoice!=='reject'?btn('deny','本地否决','','small',key):'',canSelect(j)?btn('pick','本地选定','check','small',key):''):''}${s?.jobs.includes(key)&&editable()&&j.active?btn('revise','登记返工版','plus','',key):''}${s?.jobs.includes(key)&&reviewable(j)?btn('review','记录审核','pen','primary',key):''}</div>`,true)
 modal.dataset.job=key
 modal.classList.add('job-dialog')
 $('#preview').onchange=ev=>{
  const file=ev.target.files[0];if(!file)return
  if(url)URL.revokeObjectURL(url)
  url=URL.createObjectURL(file)
  const el=document.createElement(file.type.startsWith('video/')?'video':file.type.startsWith('audio/')?'audio':'img')
  el.controls=true;el.alt='本机媒体预览'
  el.onerror=()=>{$('#media').textContent='无法预览该文件，请选择浏览器支持的图片、视频或音频。'}
  el.src=url;$('#media').replaceChildren(el)
 }
}
function newJob(prev=''){
 const original=job(prev)
 form('登记素材版本',note(e.title+' / '+s.id+' · '+s.title+'。登记已存在的素材，不生成或上传。')+
 (prev?note('返工自 '+prev+'。旧版本会保留，原有下游需核对引用。'):'')+
 `<div class="pair">${field('key','版本编号','例如 S03-v2')}${field('label','素材名称','例如 回望样片')}</div>`+
 `<div class="pair">${select('assetType','类型',original?[[original.assetType,jobLabel(original)]]:Object.entries(roles))}
 <label hidden>原件时长 / 秒（可选）<input type="number" step="any" inputmode="decimal" min="0.01" max="86400" name="sourceSeconds" placeholder="用于核对截取范围" disabled></label></div>`+
 `<div class="pair">${field('model','实际模型（可选）','未知可留空',false)}${amount('estimated','估计积分（可选）')}</div>
 <div class="refs"><span>依次选择引用版本</span><div id="chosenRefs"></div><select aria-label="加入引用" id="refSelect"><option value="">选择已登记版本…</option>${p.jobs.filter(j=>j.key!==prev&&j.active).map(j=>`<option value="${esc(j.key)}">${esc(j.key)} · ${esc(j.label)}</option>`).join('')}</select></div>`,'登记版本','job_add',{...coordinate(),revisionOf:prev||null},x=>{
  if(x.sourceSeconds)x.sourceSeconds=Number(x.sourceSeconds)
  else delete x.sourceSeconds
  return {...x,refs}
 })
 const type=$('#modal select[name=assetType]'),duration=$('#modal input[name=sourceSeconds]')
 type.onchange=()=>{duration.disabled=duration.parentElement.hidden=!['audio','video','video_ref'].includes(type.value)}
 type.onchange()
 const refs=original?[...original.refs]:[]
 const draw=()=>{
  $('#chosenRefs').innerHTML=refs.map((ref,i)=>`<button type="button" class="btn small" aria-label="移除第 ${i+1} 个引用 ${esc(ref)}">${i+1}. ${esc(ref)} ${icon('close')}</button>`).join('')
  $('#chosenRefs').querySelectorAll('button').forEach((b,i)=>b.onclick=()=>{refs.splice(i,1);$('#modal form').dataset.dirty='true';draw();refocus($('#refSelect'))})
 }
 draw()
 $('#refSelect').onchange=ev=>{const k=ev.target.value;if(k&&!refs.includes(k))refs.push(k);ev.target.value='';draw()}
}
function review(key){
 const versions=s.jobs.map(job).filter(reviewable).reverse()
 if(!versions.length||key&&!versions.some(j=>j.key===key))return toast('请先核对原任务和产物。')
 const mode=p.mode,external=!editable()
 const stamps=new Map(versions.map(j=>[j.key,j.revisionStamp]))
 const target=key||versions.find(j=>j.active)?.key
 form('记录镜头审核',note(e.title+' / '+s.id+' · '+s.title+'。仅记录本地判断，不作平台选版。')+
 select('job','审核版本',versions.map(j=>[j.key,j.label+' · '+j.key+(j.active?'':'（历史）')]),target)+
 select('verdict',versions.some(j=>j.kind==='audio')?'审核结论':'画面结论',[['','请选择审核结论'],['revise','需返修'],['pass','通过']])+
 area('note','审核意见','具体哪里符合或偏离了镜头目标？')+
 `<details><summary>补充经验依据（可在提炼时填写）</summary>${experienceFields({})}</details>`,
 '保存审核','feedback',coordinate(),x=>external?{...x,workflowMode:mode,revisionStamp:stamps.get(x.job)}:x)
}
const experienceFields=(f,req=false)=>[['evidence','审核证据','版本、时间点和可观察的事实'],['intent','创作原意','希望观众看见或感受到什么'],['keep','保留项','机位、光线、人物状态…'],['fix','修正或成功做法','只改变哪一项，如何复查']].map(([k,t,h])=>f[k]?lines({[t]:f[k]}):area(k,t,h,req)).join('')
function nominate(id){
 const f=find(p.feedback,id)
 form('提炼为经验候选',note(f.shot+' / '+f.job+' · '+f.note)+
 `<div class="pair">${select('kind','经验类型',[['error','错误经验'],['success','成功经验']],f.verdict==='pass'?'success':'error')}${select('scope','可复用范围',[['episode','仅原剧集'],['project','本项目所有剧集']])}</div>`+
 field('scene','适用场景','例如 雨夜 · 视线引导',true,100)+experienceFields(f,true)+area('boundary','适用条件与例外','在哪些情况下不应套用？')+
 note('提交后等待导演审批，不会自动修改 Skill 或全局偏好。'),'提交候选','nominate',{project:pid,feedback:id})
}
function decision(id,change){
 const c=find(p.candidates,id)
 const verb={approved:'批准入库',rejected:'拒绝候选',revoked:'撤销经验'}[change]
 form(verb,note(c.scene+' · '+c.boundary)+
 note(change==='approved'?'确认已核对证据与冲突。通过后按原范围检索，不影响其他项目。':change==='revoked'?'撤销后立即停止检索复用，既往引用保留记录。':'拒绝后不进入可复用经验，仍可查阅原反馈。')+
 area('reason',change==='approved'?'审批意见（可选）':'原因','写下判断依据',change!=='approved',500),
 '确认'+verb,'decide',{project:pid,candidate:id,state:change})
}
function reuse(id){
 if(!s)return toast('请先为本集添加镜头')
 const c=find(p.candidates,id)
 form('引用到镜头',note(c.scene+' · '+c.boundary)+select('shot',e.title,e.shots.filter(x=>x.id!=='@unassigned').map(x=>[x.id,x.id+' · '+x.title]),sid)+area('note','本镜应用方式（可选）','写下如何运用这条经验',false),
 '确认引用','reuse',{project:pid,candidate:id,episode:eid})
}
async function download(){
 const response=await request('/api/action',{action:'export'})
 const link=document.createElement('a')
 link.href=URL.createObjectURL(await response.blob())
 link.download='studio-'+new Date().toISOString().replace(/[:.]/g,'-')+'.backup.json'
 link.click()
 setTimeout(()=>URL.revokeObjectURL(link.href),2000)
 await refresh();toast('已请求浏览器保存备份，请私密保管')
}
function revealEditor(){
 const el=document.activeElement,toolbar=$('#modal form .buttons')
 if(!modal.open||!toolbar||!el?.matches('textarea,input,select')||!el.closest('#modal form'))return
 const head=$('.dialog-cap').getBoundingClientRect(),foot=toolbar.getBoundingClientRect()
 const area=el.getBoundingClientRect()
 if(foot.top-head.bottom<area.height+16)return
 if(area.bottom>foot.top-8)modal.scrollTop+=area.bottom-foot.top+8
 else if(area.top<head.bottom+8)modal.scrollTop+=area.top-head.bottom-8
}
modal.addEventListener('focusin',()=>requestAnimationFrame(revealEditor))
window.addEventListener('resize',()=>{if(modal.open)requestAnimationFrame(revealEditor)})
function showFrame(){
 show(s.title,`<div class="picture" tabindex="0" aria-label="分镜预览，原图模式可滚动查看"><img class="large" src="/shot${Number(s.art)}.webp" alt="${esc(s.title)}的演示分镜"></div>
 <div class="picture-tools"><span>演示分镜 · ${esc(s.scale)}</span><button class="btn small" type="button" data-act="zoom" aria-pressed="false">查看原图</button></div>`,true)
 modal.classList.add('big')
}
function toggleZoom(button){
 const box=modal.querySelector('.picture')
 const zoom=box.classList.toggle('native-size')
 button.setAttribute('aria-pressed',String(zoom))
 button.textContent=zoom?'适应窗口':'查看原图'
 if(zoom){
  box.scrollLeft=(box.scrollWidth-box.clientWidth)/2
  box.scrollTop=(box.scrollHeight-box.clientHeight)/2
 }
}
function compareTools(){
 show('核对会话工具',note('复制下方请求给当前 Codex 对话。工作台无法直接读取对话的挂载清单。请求不含项目资料或账号信息。')+
  '<textarea readonly rows="6" id="handoff" aria-label="核对会话工具"></textarea><div class="buttons">'+btn('copyTools','复制核对请求','copy','primary')+'</div>')
 $('#handoff').value='请读取当前对话可用的奇镜 MCP 工具短名，去掉命名空间前缀。在 AIGC Studio 项目目录，用 python3 -B app.py call compare_tools - 从标准输入传入含 tools 数组的 JSON。列出本机与会话的差异和影响。只读核对，不执行生成、登录、下载、上传或改配置。'
}
function handoff(){
 const loc=JSON.stringify(coordinate())
 show('Codex 镜头定位',note('把定位信息粘贴给 Codex，可通过工作台的 context 工具读取此镜的依赖、意见与已批准经验。仅复制本机编号，不会发送消息。')+
  '<textarea readonly rows="4" id="handoff" aria-label="镜头定位"></textarea><div class="buttons">'+btn('copyData','复制定位','copy','primary')+'</div>')
 $('#handoff').value=loc
}
function drawer(open,restore=true){
 const visible=layout.matches&&open
 document.body.classList.toggle('menu',visible)
 $('#scrim').hidden=!visible
 $('.work').inert=visible
 $('.skip').inert=visible
 const trigger=$('[data-act=nav]')
 trigger?.setAttribute('aria-expanded',String(visible))
 if(visible){
  side.setAttribute('role','dialog')
  side.setAttribute('aria-modal','true')
  refocus(side.querySelector('.active'))
 }else{
  side.removeAttribute('role')
  side.removeAttribute('aria-modal')
  if(restore)refocus(trigger)
 }
}
layout.addEventListener('change',()=>drawer(false,false))
$('#scrim').onclick=()=>drawer(false)
function route(dest){
 dismissToast()
 drawer(false,false)
 page=dest;render();window.scrollTo(0,0);refocus($('#main'))
}
function changeShot(id,keyboard=false){
 sid=id;tab='tree';render()
 if(keyboard)refocus($('.shot.chosen'))
 if(narrow.matches&&!keyboard)$('#inspector .cap')?.scrollIntoView({block:'nearest'})
}
document.addEventListener('click',async ev=>{
 const b=ev.target.closest('[data-act],[data-nav]')
 if(!b||writing)return
 if(b.dataset.nav){
  const dest=b.dataset.nav
  drawer(false,false)
  return guard(()=>route(dest))
 }
 const {act:a,val:v}=b.dataset
 try{
  switch(a){
   case 'openDirector':editorPart='frame';inspectorPart='prompt';route('director');break
   case 'deliveryTab':reviewingDelivery=!reviewingDelivery;deliveryFilter='';render();refocus($('[data-act=deliveryTab]'));break
   case 'deliveryFilter':deliveryFilter=v;renderDelivery();refocus($('.delivery .selected'));break
   case 'methods':openMethods(designContext());break
   case 'checklist':openChecks(designContext());break
   case 'importShots':guard(()=>openBreakdown(designContext()));break
   case 'toEdit':{
    const f=find(p.feedback,v)
    if(!f||f.outdatedReason||f.restrictionReason||f.shot==='@unassigned')return
    eid=f.episode;sid=f.shot;editFeedback=f.id;editorPart='revision';inspectorPart='impact'
    modal.close();route('director');break
   }
   case 'nav':drawer(true);break
   case 'rail':{
    const open=document.body.classList.toggle('expanded')
    b.setAttribute('aria-pressed',String(open))
    try{localStorage.setItem('studio-wide-nav',open?'1':'0')}catch{}
    alignShot()
    break
   }
   case 'releaseFile':forgetScreen();renderShots();refocus($('#screenFile'));break
   case 'step':{
    const label=b.getAttribute('aria-label')
    changeShot(v)
    const target=[...document.querySelectorAll('.stepper button')].find(el=>el.getAttribute('aria-label')===label&&!el.disabled)
    refocus(target||$('.shot.chosen'))
    break
   }
   case 'closeNav':drawer(false);break
   case 'close':closeModal();break
   case 'keepDraft':resumeModalDraft();break
   case 'leaveDraft':modal.close();break
   case 'discard':{
    const next=discardNext;discardNext=null;dirty=false;modal.close();next?.();break
   }
   case 'clearProject':$('#projsearch').value='';$('#projsearch').oninput();refocus($('#projsearch'));break
   case 'projects':drawer(false,false);projects();break
   case 'handoff':handoff();break
   case 'openHandoff':openHandoff(designContext(),coordinate());break
   case 'compareTools':compareTools();break
   case 'copyTools':case 'copyData':
    try{await navigator.clipboard.writeText($('#handoff').value);modal.close();toast(a==='copyTools'?'已复制核对请求':'已复制镜头定位')}
    catch{$('#handoff').select();errorMsg('浏览器未允许剪贴板，请手动复制已选文本。')}
    break
   case 'locate': historyFilter='全部版本';[eid,sid]=JSON.parse(v);filter='all';tab='versions';modal.close();route('shots');break
   case 'project':modal.close();guard(()=>{if(pid!==v){pid=v;eid='';sid=v==='demo'?'S03':'';reset()}route('shots')});break
   case 'newProject':{const changed=dirty;guard(()=>{if(changed)render();form('新建本地项目',field('title','项目名称','例如 远方的灯')+select('mode','项目类型',[['production','正式制作'],['explore','概念探索']])+field('episode','首个剧集或分组名称','',true,80,'第 1 集')+amount('budget','预算上限（积分）')+note('只创建本地记录。不会创建云画布、迁移旧任务或授权费用。'),'创建项目','project_create')});break}
   case 'addEpisode':form('新增剧集',field('title','剧集名称','例如 第 2 集 · 回航'),'添加剧集','episode_add',{project:pid});break
   case 'addShot':form('添加镜头',note(e.title)+field('shot','镜号','例如 S01',true,40)+field('title','镜头名称')+area('brief','镜头说明（可选）','景别、表演与声音',false),'保存镜头','shot_add',{project:pid,episode:eid});break
   case 'shot':changeShot(v);break
   case 'allShots':filter='all';render();refocus($('#filter'));break
   case 'historyFilter':historyFilter=v;renderShots();refocus($('.snap-filters .on'));$('.snap-filters .on').scrollIntoView({block:'nearest',inline:'nearest'});break
   case 'cost':cost();break
   case 'tab':tab=v;render();refocus($('.tabs .selected'));break
   case 'expand':showFrame();break
   case 'zoom':toggleZoom(b);break
   case 'job':jobDetail(v);break
   case 'relatedJob':jobDetail(v,[...modal.jobPath,modal.dataset.job].slice(-50));break
   case 'previousJob':jobDetail(v,modal.jobPath.slice(0,-1));break
   case 'addJob':newJob();break
   case 'pick':case 'deny':
    form(a==='pick'?'本地选定':'本地否决',note(v+' · 只影响本地记录。不会授权生成、扣费或代替平台确认。')+area('reason','选版理由','记录这次选择的依据',true,500),'确认保存','choice',{project:pid,job:v,choice:a==='pick'?'approve':'reject'});break
   case 'revise':newJob(v);break
   case 'queue':queue=v;reviewQuery=reviewState=pickId='';route('feedback');refocus($('.tabs .selected'));break
   case 'goto':guard(()=>route(v));break
   case 'allAudit':auditScope='all';renderData();refocus($('#auditScope'));break
   case 'clearAudit':auditQuery='';renderData();refocus($('#auditQuery'));break
   case 'clearReview':reviewQuery=reviewState='';renderFeedback();refocus($('#reviewSearch'));break
   case 'clearScenes':scene=expKind='';renderExperience();refocus($('#scenes'));break
   case 'clearAssets':q=assetFilter=assetState='';renderAssets();refocus($('#jobsearch'));break
   case 'candidate':show('经验详情',candidateCard(find(p.candidates,v)),true);break
   case 'origin':{const f=find(p.feedback,v);eid=f.episode;sid=f.shot;filter='all';tab='history';modal.close();route('shots');break}
   case 'review':review(v);break
   case 'nominate':nominate(v);break
   case 'approved':case 'rejected':case 'revoked':decision(v,a);break
   case 'reuse':reuse(v);break
   case 'export':if(!b.disabled){b.disabled=true;try{await download()}finally{b.disabled=false}}break
   case 'refresh':guard(()=>refresh(true));break
  }
 }catch(err){errorMsg(err.message)}
})
document.addEventListener('change',ev=>{
 if(ev.target.id==='episode'){
  const value=ev.target.value
  ev.target.value=eid
  guard(()=>{
   eid=value;sid='';filter='all';deliveryFilter='';tab='tree';pickId='';historyFilter='全部版本'
   render();refocus($('#episode'))
  })
 }
 if(ev.target.id==='legacyFilter'){
  historyFilter=ev.target.value;renderShots();refocus($('#legacyFilter'))
 }
 if(ev.target.id==='filter'){
  filter=ev.target.value
  if(filter!=='all'&&(!s||shotStatus(s)[0]!==filter))sid=e.shots.find(x=>shotStatus(x)[0]===filter)?.id
  render();refocus($('#filter'))
 }
})
modal.addEventListener('cancel',ev=>{ev.preventDefault();closeModal()})
modal.addEventListener('close',()=>{
 if(modal.open)return
 modal.onscroll=null
 modal.replaceChildren()
 if(url){URL.revokeObjectURL(url);url=null}
 discardNext=null
 if(document.activeElement===document.body)refocus(returnPoint?.()||$('#main'))
})
modal.addEventListener('click',ev=>{
 if(ev.target!==modal)return
 const r=modal.getBoundingClientRect()
 if(ev.clientX<r.left||ev.clientX>r.right||ev.clientY<r.top||ev.clientY>r.bottom)closeModal()
})
window.addEventListener('pagehide',forgetScreen)
window.addEventListener('pageshow',ev=>{if(ev.persisted&&$('.local-screen:not([hidden])'))renderShots()})
window.addEventListener('beforeunload',ev=>{
 if(writing||dirty||$('#modal form[data-dirty]')){ev.preventDefault();ev.returnValue=true}
})
document.addEventListener('keydown',ev=>{
 if(modal.open||!data||writing)return
 if(document.body.classList.contains('menu')){
  if(ev.key==='Escape'){ev.preventDefault();drawer(false)}
  if(ev.key==='Tab'){
   const items=[...side.querySelectorAll('button')].filter(el=>el.offsetHeight)
   if(ev.shiftKey&&ev.target===items[0]){ev.preventDefault();items.at(-1).focus()}
   else if(!ev.shiftKey&&ev.target===items.at(-1)){ev.preventDefault();items[0].focus()}
  }
  return
 }
 if(ev.isComposing||ev.target.matches('input,textarea,[contenteditable]'))return
 if((ev.metaKey||ev.ctrlKey)&&ev.key.toLowerCase()==='k'){ev.preventDefault();projects();return}
 if(ev.target.matches('select')||ev.altKey||ev.metaKey||ev.ctrlKey)return
 if(ev.key==='/'&&$('#page input[type=search]:enabled')){ev.preventDefault();$('#page input[type=search]:enabled').focus()}
 const option=ev.target.closest('.case,.lib-item')
 if(option&&['ArrowDown','ArrowUp','Home','End'].includes(ev.key)){
  ev.preventDefault()
  const opts=[...option.parentElement.querySelectorAll('button')]
  const next=ev.key==='Home'?opts[0]:ev.key==='End'?opts.at(-1):opts[opts.indexOf(option)+(ev.key==='ArrowUp'?-1:1)]
  if(next){next.click();next.focus();next.scrollIntoView({block:'nearest'})}
  return
 }
 const shot=ev.target.closest('.shot')
 if(shot&&['ArrowDown','ArrowRight','ArrowUp','ArrowLeft','Home','End'].includes(ev.key)){
  ev.preventDefault()
  const items=[...document.querySelectorAll('.shot')]
  const next=ev.key==='Home'?items[0]:ev.key==='End'?items.at(-1):items[items.indexOf(shot)+(['ArrowDown','ArrowRight'].includes(ev.key)?1:-1)]
  if(next)changeShot(next.dataset.val,true)
 }
})
refresh()
