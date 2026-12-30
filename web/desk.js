// The desk prepares local writing, records what came back, and leaves decisions to the director.
const fmt=n=>n?'v'+n:'初始稿'
const returns={ready:'交付完整',partial:'部分完成',blocked:'缺少条件',failed:'执行失败'}
const reviews={accept:'收下成果',revise:'退回修改',resume:'继续本任务',withdraw:'撤回交接'}
const intentions={continue:'继续本镜',outline:'只梳理剧情',analysis:'只分析参考',adapt:'整理改编方案',storyboard:'只做分镜',assets:'只核对素材',prompt:'整理提示词',review:'审阅现有结果',revision:'按意见返修'}
const actions={handoff:'查看交接',refresh:'核对快照',shot:'前往镜头工作台',revision:'打开返修',issue:'定位问题',save:'保存分镜',issues:'查看待补',confirm:'核对底稿',selection:'查看选稿',refs:'指定参考素材'}
const roles={subject:'角色',look:'造型',place:'场景',prop:'道具',light:'光色',style:'风格',composition:'构图',motion:'动作',start:'首帧',end:'尾帧',other:'其他'}
export const sourceRoles={image:roles,video:{camera:'运镜',motion:'动作轨迹',acting:'表演',rhythm:'剪辑节奏',source:'源片'},
 audio:{voice:'音色',speech:'对白',sound:'音效',rhythm:'节奏'}}
export const sourceTypes={image:'图片',video:'视频',audio:'音频'}
export const priority={must:'硬性要求',normal:'主要问题',minor:'细节优化'}
const phase={independent:'可独立准备',missing:'本段待补',tail:'接上段尾帧',upstream:'上游待补'}
const split=s=>s.split(/\r?\n/).map(v=>v.trim()).filter(Boolean)
const blank=(ctx)=>`<div id="abandon" hidden><strong>有未保存的内容</strong><div class="actions">
 ${ctx.btn('leaveDraft','放弃修改','','small danger')}${ctx.btn('keepDraft','继续编辑','','small primary')}</div></div>`
export const service=async(ctx,method,body)=>await (await ctx.request('/api/'+method,body)).json()
export const taskLabel=(p,episode,shot)=>{
 const task=p.activeHandoffs?.find(t=>t.episode===episode&&t.shot===shot)
 return task?'交接 · '+(task.state==='ready'?'待验收':task.stateLabel):'镜头交接'
}
export function localError(ctx,message){
 const alert=ctx.modal.querySelector('#dialog-error')
 if(!alert)return
 alert.textContent=message
 if(message)alert.scrollIntoView({block:'nearest'})
}
export function curtain(ctx,title,cls){
 ctx.show(title,`<section class="desk ${cls}" aria-busy="true"><p role="status" class="desk-load">正在核对本机版本…</p></section>${blank(ctx)}`,true)
 return ctx.modal.querySelector('.desk')
}
// On a phone the evidence comes first. Keep a single way to reach the response
// below it without opening the keyboard or losing the current scroll position.
export function jumpLink(ctx,label,target,returnLabel='回到开头'){
 const head=ctx.modal.querySelector('.dialog-cap')
 head.querySelector('.desk-jump')?.remove()
 if(!target)return
 const b=document.createElement('button')
 b.type='button';b.className='btn small plain desk-jump';b.textContent=label
 head.querySelector('h2').after(b)
 target.tabIndex=-1
 const near=()=>target.getBoundingClientRect().top-head.getBoundingClientRect().bottom
 const reached=()=>ctx.modal.scrollTop>30&&(near()<72||
  ctx.modal.scrollTop+ctx.modal.clientHeight>=ctx.modal.scrollHeight-3)
 const update=()=>{
  if(!target.isConnected||!b.isConnected)return
  b.textContent=reached()?returnLabel:label
 }
 ctx.modal.onscroll=update
 b.onclick=()=>{
  if(reached()){ctx.modal.scrollTop=0;return}
  ctx.modal.scrollTop+=near()-12
  target.focus({preventScroll:true})
 }
}
export function failure(ctx,box,error,retry){
 if(!box.isConnected||!ctx.modal.open)return
 box.setAttribute('aria-busy','false')
 box.innerHTML=ctx.empty('暂时无法读取','alert',error.message,'<button type="button" class="btn small" data-retry>重试</button>')
 box.querySelector('[data-retry]').onclick=retry
}
export function protect(ctx,form,submit){
 form.oninput=form.onchange=()=>{
  form.dataset.dirty='true'
  ctx.modal.querySelector('#abandon').hidden=true
 }
 form.onsubmit=async ev=>{
  ev.preventDefault()
  if(form.inert||!form.isConnected)return
  localError(ctx,'')
  if(ctx.busy())return localError(ctx,'请等本机记录同步后再试。')
  const fd=new FormData(form)
  form.inert=true
  form.setAttribute('aria-busy','true')
  ctx.modal.querySelector('#abandon').hidden=true
  try{await submit(Object.fromEntries(fd),fd,ev.submitter)}
  catch(err){
   if(form.isConnected&&ctx.modal.open&&!ctx.modal.querySelector('#dialog-error').textContent)localError(ctx,err.message)
  }finally{form.inert=false;form.setAttribute('aria-busy','false')}
 }
}
async function copyField(ctx,button,field){
 const text=field.value
 try{
  await navigator.clipboard.writeText(text)
  if(!button.isConnected)return
  const label=button.innerHTML
  button.innerHTML=ctx.icon('check')+' 已复制'
  button.disabled=true
  setTimeout(()=>{button.innerHTML=label;button.disabled=false},1800)
 }catch{
  if(!field.isConnected)return
  const fold=field.closest('details')
  if(fold)fold.open=true
  field.hidden=false;field.focus();field.select()
  localError(ctx,'浏览器未允许自动复制。已选中内容，请手动复制。')
 }
}
export function shotHeading(ctx,loc,n,tail=''){
 const shot=ctx.episode.shots.find(s=>s.id===loc.shot)
 const {esc}=ctx
 return `<div class="desk-heading"><div>${esc(ctx.project.title)} <span>/</span> ${esc(ctx.episode.title)} <span>/</span> <code>${esc(loc.shot)}</code>　<b>${esc(shot?.title)}</b></div>
 <div>${fmt(n)}${tail?' · '+esc(tail):''}</div></div>`
}
export function editList(ctx,edits){
 const {esc}=ctx
 return edits.map(ed=>`<div class="desk-edit"><b>${esc(ed.shot)}　${priority[ed.priority]}</b>
 <dl><dt>依据</dt><dd>${esc(ed.evidence)}</dd><dt>保留</dt><dd>${esc(ed.keep)}</dd><dt>只改</dt><dd>${esc(ed.fix)}</dd></dl></div>`).join('')
}
function rounds(ctx,task,all){
 const {esc,date}=ctx
 const rows=all?task.rounds:task.rounds.slice(0,-1)
 return rows.map(r=>{
  const h=r.report
  return `<section class="desk-round">
   <div class="cap"><h4>第 ${r.attempt} 轮 · ${h?returns[h.status]:'未回报'}</h4><small>${date(r.at)}</small></div>
   ${r.note?`<p>本轮要求　${esc(r.note)}</p>`:''}
   ${h?reportDetail(ctx,task,h):''}
   ${r.decision?`<p class="desk-verdict">${reviews[r.decision]}　${esc(r.reason)}　${date(r.decidedAt)}</p>`:''}</section>`
 }).join('')
}
function reportDetail(ctx,task,h){
 const {esc}=ctx
 return `<div class="desk-proof">
  <h4>交付正文</h4><p>${esc(h.result||'暂无交付正文')}</p>
  <h4>逐条证据</h4>
  ${task.criteria.map((c,i)=>`<div class="desk-proof-row"><span>${i+1}. ${esc(c)}</span><p>${esc(h.evidence[i]||'未提供')}</p></div>`).join('')}
  ${h.remaining.length?`<p class="desk-warn">待办　${esc(h.remaining.join('\n'))}</p>`:''}
  ${h.errors.length?`<p class="desk-warn">错误　${esc(h.errors.join('\n'))}</p>`:''}
 </div>`
}
function history(ctx,tasks){
 if(!tasks.length)return ''
 const {esc,date}=ctx
 return `<section class="desk-history"><h3>过往交接 <small>${tasks.length}</small></h3>
   ${tasks.map(t=>`<details><summary>${fmt(t.version)}　${esc(t.label)} · ${esc(t.owner)}　${esc(t.stateLabel)}　${date(t.at)}</summary>
    <div class="desk-archive"><p>${esc(t.goal)}</p><p>交付　${esc(t.output)}</p>
    ${t.stale?'<p class="desk-warn">本次依据已变化，仅作历史查阅。</p>':''}
    ${rounds(ctx,t,true)}</div></details>`).join('')}</section>`
}
function specForm(ctx,box,data,initial,commit){
 const {esc}=ctx,stage=data.stageOptions.find(t=>t.id===initial)||data.stageOptions[0]
 const stored=new Map()
 box.innerHTML=`<form class="dialog-form desk-brief">
   <div class="pair"><label>本次只做<select name="stage">${data.stageOptions.map(t=>`<option value="${t.id}"${t===stage?' selected':''}>${esc(t.label)}</option>`).join('')}</select></label>
    <label>承接者<input name="owner" value="${esc(data.owner)}" required maxlength="80" placeholder="Codex 或其他智能体"></label></div>
   <label>目标<textarea name="goal" rows="2" maxlength="1000" required></textarea></label>
   <label>交付内容<input name="output" maxlength="500" required></label>
   <div class="desk-requirements">
   <div class="cap"><label for="desk-criteria">验收要求</label><small data-count aria-live="polite"></small></div>
   ${data.suggestions.length?`<details class="desk-criteria">
    <summary>从本镜加入验收 <small>${data.suggestions.length} 项可选</small></summary>
    <p class="meta">只带入选中的文字。收下回报后，仍需由你核对原件并记录专项结论。</p>
    ${data.suggestions.map((s,i)=>`<div><p>${esc(s.text)}</p>
     ${Array.from(s.text).length>300?'<small>超过 300 字，请手动摘录</small>':
       `<button type="button" class="btn small" data-criterion="${i}" aria-label="加入验收 · ${esc(s.title)}">加入验收</button>`}</div>`).join('')}
   </details>`:''}
   <textarea id="desk-criteria" name="criteria" rows="4" aria-describedby="desk-limit" required maxlength="2407"></textarea>
   <small id="desk-limit">每行一项，每项最多 300 字</small></div>
   <div class="buttons"><span class="desk-foot">保存在本机，自行复制任务书给承接者。</span><button class="btn primary" type="submit">建立交接</button></div>
 </form>`
 const f=box.querySelector('form'),field=name=>f.elements.namedItem(name)
 const criteria=field('criteria'),extra=[...f.querySelectorAll('[data-criterion]')]
 const normalize=t=>t.replace(/\s+/g,' ').trim().toLowerCase()
 function count(){
  const items=split(criteria.value).map(normalize)
  f.querySelector('[data-count]').textContent=items.length+' / 8 项'
  for(const b of extra){
   const present=items.includes(normalize(data.suggestions[b.dataset.criterion].text))
   b.disabled=present||items.length>=8
   b.textContent=present?'已加入':b.disabled?'已满 8 项':'加入验收'
  }
 }
 const choices=f.querySelector('.desk-criteria')
 if(choices)choices.ontoggle=()=>{
  const target=choices.querySelector('div')
  if(choices.open&&target&&target.getBoundingClientRect().bottom>f.querySelector('.buttons').getBoundingClientRect().top)
   choices.scrollIntoView({block:'start'})
 }
 for(const b of extra)b.onclick=()=>{
  const value=criteria.value.trimEnd(),text=data.suggestions[b.dataset.criterion].text
  criteria.value=(value?value+'\n':'')+text
  criteria.dispatchEvent(new Event('input',{bubbles:true}))
  criteria.scrollTop=criteria.scrollHeight
 }
 criteria.oninput=count
 let id=stage.id
 function restore(t){
  const state=stored.get(t.id)||{...t,criteria:t.criteria.join('\n')}
  for(const k of ['goal','output','criteria'])field(k).value=state[k]
  id=t.id
  count()
 }
 restore(stage)
 field('stage').onchange=()=>{
  stored.set(id,Object.fromEntries(new FormData(f)))
  restore(data.stageOptions.find(t=>t.id===field('stage').value))
 }
 protect(ctx,f,x=>commit('handoff_open',{...x,criteria:split(x.criteria)}))
}
function taskCopy(ctx,task){
 const {esc,icon}=ctx
 return `<div class="desk-copy">
  <button type="button" class="btn small" data-brief>${icon('copy')} 复制任务书</button>
  <details><summary>查看任务书与回报模板</summary>
   <textarea class="desk-code" aria-label="本轮任务书" rows="7" readonly>${esc(task.brief)}</textarea>
  </details>
 </div>`
}
function manual(ctx,t){
 const {esc}=ctx
 return `<label>实际进度<select name="status">${Object.entries(returns).map(([v,l])=>`<option value="${v}">${l}</option>`).join('')}</select></label>
  <label>交付正文<textarea name="result" rows="4" maxlength="16000"></textarea></label>
  ${t.criteria.map((c,i)=>`<label>${i+1}. ${esc(c)}<textarea name="evidence" rows="2" maxlength="1000" placeholder="填写对应证据或原稿位置"></textarea></label>`).join('')}
  <div class="pair"><label>待办或缺少的条件<textarea name="remaining" rows="2" placeholder="每行一项" maxlength="4007"></textarea></label>
   <label>错误原因<textarea name="errors" rows="2" placeholder="每行一项" maxlength="4007"></textarea></label></div>`
}
function liveTask(ctx,box,t,commit){
 const {esc,icon,status}=ctx
 let mode=t.canReport?'json':'decision'
 const last=t.rounds.at(-1)
 box.innerHTML=`<div class="desk-task">
   <div class="desk-task-sheet">
    <div class="cap"><h3>${esc(t.label)} · 第 ${t.attempt} 轮</h3>${status(t.stale?'需重核':t.stateLabel,t.stale?'amber':t.canAccept?'green':'blue')}</div>
    <p class="meta">${esc(t.owner)}　·　${fmt(t.version)}</p>
    <h4>目标</h4><p>${esc(t.goal)}</p>
    <h4>交付内容</h4><p>${esc(t.output)}</p>
    <h4>验收要求</h4><ol>${t.criteria.map(c=>`<li>${esc(c)}</li>`).join('')}</ol>
    ${last.note?`<h4>本轮要求</h4><p>${esc(last.note)}</p>`:''}
    ${t.canReport?taskCopy(ctx,t):''}
    ${t.rounds.length>1?`<details class="desk-prior"><summary>查看此前 ${t.rounds.length-1} 轮</summary>${rounds(ctx,t,false)}</details>`:''}
   </div>
   <div class="desk-task-answer">
    <h3>${t.canReport?'登记回报':t.report?'复核交付':'处理交接'}</h3>
    <p class="${t.stale?'desk-warn':'meta'}">${esc(t.next)}</p>
    ${t.report?reportDetail(ctx,t,t.report):''}
    <form class="dialog-form">
     ${t.canReport?`<div class="desk-switch" role="group" aria-label="填写方式">
      <button type="button" data-mode="json">粘贴 JSON</button><button type="button" data-mode="manual">逐项登记</button>
      <button type="button" data-mode="decision">撤回交接</button></div>
     <div class="desk-form" data-panel="json"><label>本轮回报<textarea name="json" rows="8" class="desk-code" maxlength="256000" placeholder="只粘贴承接者返回的完整 JSON。镜号、版本和轮次必须匹配。"></textarea></label></div>
     <div class="desk-form" data-panel="manual" hidden>${manual(ctx,t)}</div>`:''}
     <div data-panel="decision" hidden><label>${t.canAccept?'导演意见（收下时可留空）':t.canResume?'如何继续，或为什么撤回':'撤回原因'}
       <textarea rows="3" name="reason" maxlength="800" placeholder="${t.canAccept||t.canResume?'注明保留项、修改范围和复查方式':'说明原因，历史回报会保留'}"></textarea></label></div>
     <div class="buttons" data-report-buttons><button type="submit" class="btn primary" value="report">登记回报</button></div>
     <div class="buttons" data-decision-buttons>${Object.entries(reviews).reverse().map(([id,label])=>t['can'+id[0].toUpperCase()+id.slice(1)]?
       `<button type="submit" class="btn ${id==='withdraw'?'danger':id==='revise'?'':'primary'}" value="${id}">${label}</button>`:'').join('')}</div>
    </form>
   </div></div>`
 const f=box.querySelector('form')
 jumpLink(ctx,t.canReport?'填回报':'看回报',box.querySelector('.desk-task-answer h3'),'看要求')
 if(t.canReport){
  const btn=box.querySelector('[data-brief]')
  btn.onclick=()=>copyField(ctx,btn,box.querySelector('.desk-copy textarea'))
 }
 const choose=value=>{
  mode=value
  for(const panel of f.querySelectorAll('[data-panel]'))panel.hidden=panel.dataset.panel!==mode
  for(const b of f.querySelectorAll('[data-mode]'))b.setAttribute('aria-pressed',String(b.dataset.mode===mode))
  f.querySelector('[data-report-buttons]').hidden=mode==='decision'
  f.querySelector('[data-decision-buttons]').hidden=mode!=='decision'
  f.querySelector('[value=report]').disabled=mode==='decision'
  for(const b of f.querySelectorAll('[data-decision-buttons] button'))b.disabled=mode!=='decision'
  localError(ctx,'')
 }
 for(const b of f.querySelectorAll('[data-mode]'))b.onclick=()=>choose(b.dataset.mode)
 choose(mode)
 protect(ctx,f,(x,fd,btn)=>{
  const alternate=[...f.querySelectorAll('[data-panel][hidden] textarea')].some(field=>field.value.trim())
  if(alternate)throw Error('其他填写方式还有未保存的文字。请先保留或清空，再提交本栏。')
  if(mode==='decision'){
   const decision=btn?.value
   if(!decision||decision==='report')return
   return commit('handoff_review',{id:t.id,decision,reason:x.reason})
  }
  const report=mode==='json'?x.json:{...t.template,status:x.status,result:x.result,evidence:fd.getAll('evidence'),remaining:split(x.remaining),errors:split(x.errors)}
  return commit('handoff_report',{report})
 })
}
function finished(ctx,box,data,initial,commit){
 const {esc,icon,modal}=ctx
 const latest=data.history[0],adopt=latest.accepted&&!latest.stale&&data.canOpen
 box.innerHTML=`<div class="desk-finished">
   <div class="cap"><h3>${esc(latest.label)} · ${esc(latest.owner)}</h3>${ctx.status(latest.stateLabel,latest.accepted?'green':'neutral')}</div>
   <p class="meta">${fmt(latest.version)}　·　第 ${latest.attempt} 轮　·　${ctx.date(latest.rounds.at(-1).decidedAt)}</p>
   ${latest.stale?'<p class="desk-warn">当前依据与当时不同。可查阅历史，不能直接带入本镜。</p>':''}
   ${latest.accepted?reportDetail(ctx,latest,latest.report):''}
   ${latest.rounds.at(-1).reason?`<p class="desk-verdict">导演意见　${esc(latest.rounds.at(-1).reason)}</p>`:''}
   <div class="actions">${adopt?`<button type="button" class="btn primary" data-adopt>对照并带回分镜 ${icon('arrowRight')}</button>`:''}
    ${data.canOpen?'<button type="button" class="btn" data-fresh>新建交接</button>':''}
   </div>
 </div>`
 const fresh=box.querySelector('[data-fresh]')
 if(fresh)fresh.onclick=()=>{
  specForm(ctx,box,data,initial||data.defaultStage,commit)
  box.querySelector('select')?.focus()
 }
 if(adopt)box.querySelector('[data-adopt]').onclick=()=>{
  modal.close()
  ctx.editShot(latest.shot,{id:latest.id,base:data.base})
 }
}
export async function previewAdoption(ctx,loc,receipt,plan,row,limits,take,signal){
 const {esc,modal}=ctx
 const box=curtain(ctx,'对照已收下的成果','desk-adopt')
 const valid=data=>data.base===receipt.base&&data.history[0]?.id===receipt.id&&data.history[0].accepted&&!data.history[0].stale&&
    !data.active&&data.canOpen&&data.planBase===plan.base&&data.signature===plan.signature
 const message='当前分镜或交接依据已变，请重新查看原交接。'
 try{
  const data=await service(ctx,'handoff',loc)
  if(signal.aborted||!box.isConnected||!modal.open)return
  if(!valid(data))throw Error(message)
  const task=data.history[0],result=task.report.result
  const choices={action:'画面与动作',intent:'导演意图',entry:'起幅',...plan.workflow!=='image'&&{exit:'落幅',camera:'运镜',sound:'声音'}}
  box.setAttribute('aria-busy','false')
  box.innerHTML=shotHeading(ctx,loc,data.version,task.label)+
    `<form class="dialog-form"><label>这次只改<select name="target">${Object.entries(choices).map(([k,l])=>`<option value="${k}">${l}</option>`).join('')}</select></label>
      <div class="desk-original"><h4>原稿</h4><p></p></div>
      <label>新稿 · 可摘取或改写<textarea name="result" rows="5" required>${esc(result)}</textarea></label>
      <small class="desk-length"></small>
      <div class="buttons"><span class="desk-foot">只带入所选字段，已保存的版本不变。</span>${ctx.btn('close','取消')}<button type="submit" class="btn primary">带回草稿</button></div>
     </form>`
  const f=box.querySelector('form'),select=f.elements.namedItem('target'),text=f.elements.namedItem('result')
  const original=f.querySelector('.desk-original p'),caption=f.querySelector('.desk-length')
  function update(){
   const key=select.value,length=Array.from(text.value.trim()).length
   const invalid=length>limits[key]||!length||text.value.trim()===row[key]
   f.querySelector('[type=submit]').disabled=invalid
   original.textContent=row[key]||'未填写'
   caption.classList.toggle('desk-warn',length>limits[key])
   caption.textContent=(length>limits[key]?'请先缩短本段。':text.value.trim()===row[key]?'与原稿相同。':'')+length+' / '+limits[key]+' 字'
  }
  select.onchange=text.oninput=update
  update()
  select.focus({preventScroll:true})
  protect(ctx,f,async x=>{
   const latest=await service(ctx,'handoff',loc)
   if(signal.aborted||!box.isConnected||!modal.open)return
   if(!valid(latest))throw Error(message)
   if(!Object.hasOwn(choices,x.target)||!x.result.trim()||Array.from(x.result.trim()).length>limits[x.target])throw Error('请核对新稿和字段长度。')
   modal.close();take(x.target,x.result.trim())
  })
 }catch(error){failure(ctx,box,error,()=>openHandoff(ctx,loc))}
}
export async function openHandoff(ctx,loc,initial,receipt=''){
 const {modal,esc}=ctx
 const box=curtain(ctx,'镜头交接','desk-handoff')
 try{
  const data=await service(ctx,'handoff',loc)
  if(!box.isConnected||!modal.open)return
  const commit=async(action,payload)=>{
   await ctx.mutate(action,{...loc,base:data.base,...payload})
   if(!box.isConnected||!modal.open)return
   const done=action==='handoff_open'?'已建立交接，请复制任务书。':action==='handoff_report'?'已登记本轮回报。':
    ({withdraw:'已撤回交接，历史记录已保留。',accept:'已收下本轮成果，分镜未改动。',resume:'已续接原任务，上一轮成果已带入任务书。',revise:'已退回修改，请复制新一轮任务书。'})[payload.decision]
   await openHandoff(ctx.current(),loc,'',done)
  }
  box.setAttribute('aria-busy','false')
  box.innerHTML=shotHeading(ctx,loc,data.version,data.confirmed?'底稿已确认':'本机工作稿')+
    (receipt?`<p class="desk-receipt" role="status">${esc(receipt)}</p>`:'')+
    (data.selection?`<details class="desk-pick-note"${!data.active&&!data.history.length||data.selection.state!=='active'?' open':''}>
       <summary>选稿依据 · ${data.selection.edits.length?'本镜 '+data.selection.edits.length+' 条意见':data.selection.winner?'采用 v'+data.selection.winner:'全部退回'}</summary>
       <p>${esc(data.selection.notice)}</p>${editList(ctx,data.selection.edits)}</details>`:'')+
    (data.writeBlock?`<p class="desk-warn">${esc(data.writeBlock)}</p>`:'')+
    '<div class="desk-current"></div>'+history(ctx,data.history)+`<p class="desk-note">${esc(data.notice)}</p>`
  const target=box.querySelector('.desk-current')
  if(data.active)liveTask(ctx,target,data.active,commit)
  else if(data.history.length)finished(ctx,target,data,initial,commit)
  else if(data.canOpen)specForm(ctx,target,data,initial||data.defaultStage,commit)
  box.querySelector('[data-brief],select[name=stage],[data-adopt],[data-fresh]')?.focus({preventScroll:true})
 }catch(e){failure(ctx,box,e,()=>openHandoff(ctx,loc,initial,receipt))}
}

function tracks(ctx,data){
 const {esc}=ctx,map=data.trackMap
 if(!map)return ''
 const t=data.packet.seconds
 const summary=Object.entries(map.coverage).map(([role,range])=>
   `<p>${role==='source'?'源片':'已录对白'}标注 ${range.seconds} 秒　${range.gaps.length?'未标注 '+range.gaps.map(([a,b])=>a+'–'+b).join('、')+' 秒':'覆盖全段'}</p>`).join('')
 const bar=r=>{
  if(!r.valid||!t)return '<span class="desk-warn">时间待核对</span>'
  const x1=1000*r.clipIn/t,x2=1000*r.clipOut/t
  return `<svg class="desk-timebar" viewBox="0 0 1000 12" preserveAspectRatio="none" aria-hidden="true">
   <rect x="${x1}" width="${x2-x1}" height="12"></rect>
   ${data.packet.shots.slice(1).filter(s=>s.start!=null).map(s=>`<rect class="desk-cutline" x="${s.start*1000/t}" width="4" height="12"></rect>`).join('')}</svg>`
 }
 return `<details open class="desk-tracks"><summary>段内取用　${t==null?'时长未定':'0–'+t+' 秒'}</summary>
   ${map.rows.map(r=>{
    const source=r.sourceIn==null?'':r.sourceOut==null?'原件入点 '+r.sourceIn+' 秒':'原速取 '+r.sourceIn+'–'+r.sourceOut+' 秒'
    return `<div class="desk-track ${r.kind}"><div class="cap"><code>${esc(r.shot)} · ${r.kind==='audio'?'音频':'视频'}${r.index}</code>
      <span>${esc(r.label)} ${esc(r.owner)}${r.valid?'　段内 '+r.clipIn+'–'+r.clipOut+' 秒':''}</span></div>${bar(r)}
      <small>${esc([r.key,r.valid?'镜内 '+r.start+'–'+r.end+' 秒':'',source,r.fits===false?'超出原件':r.fits===null?'原长未知':''].filter(Boolean).join(' · '))}</small>
    </div>`
   }).join('')}
   ${summary}<p class="meta">${esc(map.notice)}</p>
 </details>`
}
function packetUses(ctx,s){
 const {esc}=ctx
 if(!s.usage.length)return '<p class="meta">本段无已绑定的参考素材。</p>'
 return `<div class="desk-uses">${s.usage.map(u=>`<div>
   <div><code>${esc(u.token)}</code><strong>${esc(u.key)}</strong><small>${esc(u.shot)}</small></div>
   <p class="meta">${esc([u.owner,u.start==null&&u.end==null?'':'镜内 '+(u.start??'待定')+'–'+(u.end??'待定')+' 秒',
     u.offset==null?'':'入点 '+u.offset+' 秒'].filter(Boolean).join(' · '))}</p>
   <p>提取　${esc(u.extract||'待填写')}</p><p>忽略　${esc(u.ignore||'待填写')}</p>
  </div>`).join('')}</div>`
}
export function openPacket(ctx,loc,args,first){
 const {esc,icon,modal}=ctx
 const box=curtain(ctx,'片段核对稿','desk-packet')
 let data=first
 const packet=first.packet
 const n=packet.shots.length
 box.setAttribute('aria-busy','false')
 box.innerHTML=shotHeading(ctx,loc,data.version,data.confirmed?'已确认':data.canCompare?'本机稿':'预览稿')+
  `<div class="desk-packet-main"><div class="desk-packet-source">
   <div class="cap"><h3>${esc(packet.clip)} · ${n} 镜${packet.seconds!=null?' · '+packet.seconds+' 秒':''}</h3>
    ${ctx.status(data.complete?'本段文字核对通过':'本段待核对',data.complete?'green':'amber')}</div>
   <p class="meta">模型偏好　${esc(packet.model||'未知')}　·　${esc(packet.ratio||'画幅未定')}</p>
   <p class="desk-note">${esc(data.notice)}</p>
   <div class="desk-number">
    <label>引用编号<select aria-label="引用编号"><option value="plain">@图片1</option><option value="underscore">@图片_1</option></select></label>
    <button type="button" class="btn small" data-copy-packet>${icon('copy')} 复制核对稿</button></div>
   <details class="desk-json"><summary>查看核对稿 JSON</summary><textarea class="desk-code" rows="8" readonly aria-label="本地核对稿"></textarea></details>
   ${tracks(ctx,data)}
   ${data.selection?`<p class="desk-advice">${esc(data.selection.notice)}</p>`:''}
   ${packet.revisions.map(ed=>`<h4>返修底版　${esc(ed.target)}</h4>${editList(ctx,[ed])}`).join('')}
   <h4>版本与取用范围</h4>${packetUses(ctx,packet)}
  </div><div class="desk-packet-return"><h3>核对回传</h3>
   ${data.canCompare?`<form class="dialog-form">
    <label>粘贴回传的完整核对稿<textarea class="desk-code" name="packet" rows="8" maxlength="1700000" required placeholder="逐项检查底稿标记、镜号、时间、素材顺序、提示正文和授权边界。"></textarea></label>
    <button type="submit" class="btn primary">与本机稿核对</button>
    <div class="desk-match" role="status"></div>
    <p class="meta">只核对文字与编号是否一致，不验证外部文件或生成效果。文本不会保存。</p>
   </form>`:`<p class="desk-warn">请先保存当前底稿，再打开回传核对。未保存的预览不能作为验收依据。</p>`}
   <details open class="desk-text"><summary>片段提示正文</summary><p></p></details>
   </div></div>`
 const selector=box.querySelector('select'),copy=box.querySelector('[data-copy-packet]')
 jumpLink(ctx,'查回传',box.querySelector('.desk-packet-return h3'),'看核对稿')
 const preview=box.querySelector('.desk-json textarea'),form=box.querySelector('form')
 const result=box.querySelector('.desk-match')
 const valid=x=>{
  if(x.signature!==first.signature||x.base!==first.base||x.packet.basis!==packet.basis||x.packet.confirmed!==packet.confirmed||
    x.packet.model!==packet.model||x.packet.selection?.id!==packet.selection?.id||x.packet.selection?.state!==packet.selection?.state)
     throw Error('底稿、选稿或素材依据已变化。请先保留回传文字，重新读取后核对。')
 }
 const render=()=>{
  preview.value=JSON.stringify(data.packet,null,2)
  selector.value=data.packet.template
  box.querySelector('.desk-text p').textContent=data.packet.prompt
  const tokens=box.querySelectorAll('.desk-uses code')
  for(const [i,u] of data.packet.usage.entries())tokens[i].textContent=u.token
  copy.disabled=!data.mappingValid
  if(!data.mappingValid)localError(ctx,'引用编号未一一对应，请先修正本段引用。')
 }
 render()
 copy.onclick=()=>copyField(ctx,copy,preview)
 selector.onchange=async()=>{
  const notation=selector.value
  selector.disabled=copy.disabled=true
  if(form){form.inert=true;result.textContent=''}
  localError(ctx,'')
  try{
   const next=await service(ctx,'prepare',{...loc,...args,notation})
   if(!box.isConnected||!modal.open)return
   valid(next)
   data=next
  }catch(e){if(box.isConnected&&modal.open)localError(ctx,e.message)}
  finally{
   selector.disabled=false
   if(form)form.inert=false
   if(box.isConnected&&modal.open)render()
  }
 }
 if(form){
  form.querySelector('textarea').oninput=()=>{result.textContent='';localError(ctx,'')}
  protect(ctx,form,async x=>{
   result.textContent='正在核对…'
   selector.disabled=true
   try{
    const next=await service(ctx,'prepare',{...loc,packet:x.packet,notation:data.packet.template})
    if(!box.isConnected||!modal.open)return
    valid(next)
    const {same,differences}=next.comparison
    result.innerHTML=same?`<p class="desk-receipt">逐项一致 · ${fmt(next.version)}　${esc(next.packet.clip)}${next.complete?'':'，本地仍有待补项。'}</p>`:
     `<div class="desk-warn"><b>发现 ${differences.length} 处差异</b><ul>${differences.map(v=>`<li>${esc(v)}</li>`).join('')}</ul></div>`
    result.scrollIntoView({block:'nearest'})
    delete form.dataset.dirty
   }catch(e){result.textContent='';throw e}
   finally{selector.disabled=false}
  })
 }
 selector.focus({preventScroll:true})
}
function previewBalance(ctx,plan,b,accept){
 const {esc,modal}=ctx
 const rows=[b.shot,b.fromShot].map((id,i)=>{
  const shot=plan.sheet.rows.find(r=>r.id===id)
  const need=plan.timing.find(t=>t.shot===id).minimumSeconds
  return `<div class="desk-duration"><code>${esc(id)}</code><p>${esc(shot.action)}</p><small>表演约 ${need} 秒</small>
  <strong>${shot.seconds} → ${i?b.fromSeconds:b.seconds} 秒</strong></div>`
 }).join('')
 ctx.show('预览等量调时',`<p>从 ${esc(b.fromShot)} 调整 ${b.extra} 秒给 ${esc(b.shot)}。全片仍为 ${plan.totalSeconds} 秒。</p>${rows}
  <p class="meta">${esc(b.note)}</p><div class="buttons">${ctx.btn('close','取消')}<button type="button" class="btn primary" data-apply-time>写入草稿</button></div>`,true)
 modal.querySelector('[data-apply-time]').onclick=()=>{modal.close();accept(b)}
}
export async function showPreparation(ctx,box,loc,plan,args,ops){
 const {esc,icon,status}=ctx
 const live=()=>box.isConnected
 box.innerHTML=`<label class="desk-intent"><span>本次目标</span><select>${Object.entries(intentions).map(([k,t])=>
  `<option value="${k}"${k===args.intent?' selected':''}>${t}</option>`).join('')}</select></label><div class="desk-results" aria-busy="true"><p class="meta" role="status">正在核对片段、版本与上游…</p></div>`
 box.querySelector('select').onchange=ev=>ops.intent(ev.target.value)
 const out=box.querySelector('.desk-results')
 try{
  const data=await service(ctx,'prepare',{...loc,...args})
  if(!live())return
  if(data.base!==plan.base||data.signature!==plan.signature||data.confirmed!==plan.confirmed){
   ops.stale();return
  }
  const {route:r,balance:b,packet,selection:pick}=data
  const extra=pick?`<div class="desk-advice"><div class="cap"><h4>导演选稿</h4><button type="button" class="btn small plain" data-pick>查看决定</button></div>
   <p>${esc(pick.notice)}</p>${editList(ctx,pick.edits)}
   ${pick.review.map(v=>`<p>${esc(v.message)}</p>`).join('')}</div>`:''
  out.innerHTML=`<div class="desk-next"><h3>${esc(r.title)}</h3><p>${esc(r.reason)}</p>
   <div class="actions"><button type="button" class="btn small" data-proceed>${r.action==='handoff'&&!data.active?data.accepted?'查看成果':'建立交接':actions[r.action]} ${icon('arrowRight')}</button></div>
  </div>${extra}
  ${data.notes.length?`<div class="desk-advice"><h4>本镜试排 · 建议复看</h4>
    ${data.notes.map(v=>`<button type="button" class="desk-rehearse" data-field-tab="${v.field}">${esc(v.message)}${icon('chev')}</button>`).join('')}</div>`:''}
  ${b?`<div class="desk-advice"><h4>对白与动作超出 ${b.extra} 秒</h4><p>同段 ${esc(b.fromShot)} 有可用时间。调时前请复看表演。</p>
    <button type="button" class="btn small" data-balance>预览调时</button></div>`:''}
  <div class="desk-segments"><div class="cap"><h3>准备顺序</h3><small>${data.group.length} ${plan.workflow==='image'?'张':'段'}</small></div>
   ${data.group.map(item=>`<button type="button" data-go="${esc(item.shots[0])}" ${item.id===packet.clip?'aria-current="true"':''}>
    <code>${esc(item.id)}</code><span>${esc(item.shots.join(' / '))}${item.after?`<small>接 ${esc(item.after)} 尾帧</small>`:''}</span>
    ${status(item.blockers?item.blockers+' 项待补':phase[item.state],['missing','upstream'].includes(item.state)?'amber':'neutral')}</button>`).join('')}
   <p class="meta">此处只排文字准备顺序，尾帧和原件需要另行核实。</p>
  </div>`
  const verify=box.closest('.dir-inspect').querySelector('.desk-verify')
  verify.innerHTML=`<div><h3>${esc(packet.clip)} · ${data.confirmed?'底稿已确认':data.canCompare?'本机稿':'预览稿'}</h3>
    <small>图片 ${packet.images.length}　视频 ${packet.videos.length}　音频 ${packet.audio.length}</small></div>
   <button type="button" class="btn small" data-packet>${icon('checklist')} 核对稿与回传</button>`
  verify.hidden=false
  out.querySelector('[data-proceed]').onclick=()=>ops.proceed(r)
  for(const button of out.querySelectorAll('[data-field-tab]'))button.onclick=()=>ops.part(button.dataset.fieldTab)
  if(pick)out.querySelector('[data-pick]').onclick=ops.selection
  if(b)out.querySelector('[data-balance]').onclick=()=>previewBalance(ctx,plan,b,ops.balance)
  verify.querySelector('[data-packet]').onclick=()=>openPacket(ctx,loc,args,data)
  for(const button of out.querySelectorAll('[data-go]'))button.onclick=()=>ops.select(button.dataset.go)
 }catch(e){
  if(!live())return
  out.innerHTML=`<p class="desk-warn" role="alert">${esc(e.message)}</p><button type="button" class="btn small" data-retry>重新核对</button>`
  out.querySelector('[data-retry]').onclick=()=>showPreparation(ctx,box,loc,plan,args,ops)
 }finally{out.setAttribute('aria-busy','false')}
}
