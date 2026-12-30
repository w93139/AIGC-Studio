// Compare the same shot in two or three saved scripts. No production version is selected.
import {sourceRoles,priority as priorities,curtain,editList,failure,jumpLink,localError,protect,service} from './desk.js'

const guards={shots:'镜号与顺序',dialogue:'原句与说话人',duration:'总时长',refs:'参考素材',timing:'逐镜时序',camera:'景别与运镜'}
const levels={hard:'硬性冲突',local:'局部复核',watch:'提醒'}
const tones={normal:'自然',slow:'迟缓',quick:'急促'}
const voices={on:'画内对白',off:'画外音',thought:'心声',narration:'旁白'}
const locks=items=>items.map(k=>guards[k]).join('、')||'未额外锁定'
const values=d=>({versions:d.versions,reference:d.reference,locks:d.locks})

function controls(data){
 const list=Array.from({length:data.latest},(_,i)=>data.latest-i)
 const select=(label,k,chosen,optional=false)=>`<label>${label}<select name="${k}" aria-label="${label}">
  ${optional?'<option value="">不加入</option>':''}${list.map(n=>`<option value="${n}"${n===chosen?' selected':''}>v${n}</option>`).join('')}</select></label>`
 return `<details class="pick-config"><summary>比较条件　<b>${data.versions.map(n=>'v'+n).join(' / ')}</b>　参照 v${data.reference} <span>锁定　${locks(data.locks)}</span></summary>
   <div class="cap pick-draft" hidden><small>已有未保存的决定。改比较条件前，请先记录或放弃这次输入。</small>
    <button type="button" class="btn small" data-clear>放弃本次输入</button></div>
   <form class="pick-controls">
    <div class="pick-versions">${select('参照稿','reference',data.reference)}${['候选一','候选二','候选三'].map((label,i)=>select(label,'versions',data.versions[i],i===2)).join('')}</div>
    <div class="pick-guards">${Object.entries(guards).map(([k,t])=>`<label><input type="checkbox" name="locks" value="${k}"${data.locks.includes(k)?' checked':''}>${t}</label>`).join('')}</div>
    <div class="cap"><small>参照稿可以独立于候选。锁定项改变后需要重新对照。</small><div class="actions"><button type="reset" class="btn small plain">还原条件</button><button type="submit" class="btn small">重新对照</button></div></div>
   </form></details>`
}
function findings(ctx,items){
 const {esc}=ctx
 return items.map(f=>`<p class="pick-finding ${f.kind}"><b>${levels[f.kind]}${f.shot?' · '+esc(f.shot):''}</b>　${esc(f.message)}</p>`).join('')
}
function summary(ctx,d){
 const {esc,status}=ctx
 return `<div class="pick-findings">
  ${d.candidates.map(c=>{
   const rows=[...c.hard,...c.local,...c.watch].filter(f=>!f.common)
   return `<div>
    <div class="cap"><h3>v${c.version}${c.version===d.reference?'<small>　参照</small>':''}</h3>${status(c.status,c.hard.length?'red':c.local.length?'amber':'neutral')}</div>
    <small>${c.shots.length} 镜 · ${c.clips} 段${c.seconds!=null?' · '+c.seconds+' 秒':''}</small>
    ${rows.length?findings(ctx,rows.slice(0,2))+(rows.length>2?`<details><summary>其余 ${rows.length-2} 条</summary>${findings(ctx,rows.slice(2))}</details>`:''):'<p class="meta">未发现此稿独有的问题。</p>'}
    ${c.changes.length?`<details><summary>${c.changes.length} 镜与参照不同</summary>
      ${c.changes.map(a=>`<button type="button" data-focus="${esc(a.shot)}"><code>${esc(a.shot)}</code>${esc(a.fields.join('、'))}</button>`).join('')}</details>`:''}
   </div>`
  }).join('')}
 </div>${d.common.length?`<details class="pick-common"${d.common.some(f=>f.kind==='hard')?' open':''}><summary>各稿共有的问题 · ${d.common.length}</summary>${findings(ctx,d.common)}</details>`:''}
 <p class="pick-advice">${esc(d.suggestion)}</p>`
}
function excerpts(ctx,data){
 const {esc}=ctx
 const line=c=>[c.start==null?'':c.start+'–'+(c.end??'?')+' 秒',voices[c.kind],c.speaker,tones[c.pace],c.dialogue?'「'+c.dialogue+'」':'',c.listener?'听者　'+c.listener:''].filter(Boolean).join('　')
 function sample(x){
  const r=x.row
  if(!r)return '<p class="meta">这份稿中没有本镜。</p>'
  const audio=[...r.lines||[],r].map(c=>c.dialogue?line(c):'').filter(Boolean).concat(r.sound||'').filter(Boolean).join('\n')
  const field=(title,text)=>text?`<p><b>${title}</b>${esc(text)}</p>`:''
  const refs=[...r.refs||[],...r.media||[]]
  return `<div class="pick-scene">
   ${field('镜头',[r.scale,r.camera,r.seconds!=null?r.seconds+' 秒':''].filter(Boolean).join(' · '))}
   ${field('画面',r.action||'未填写')}${field('意图',r.intent)}${field('声音',audio)}
   ${r.entry||r.exit||refs.length?`<details><summary>接点与参考 · ${refs.length}</summary>${field('起幅',r.entry)}${field('落幅',r.exit)}
    ${refs.map(ref=>field(ref.key,[sourceRoles[ref.kind||'image']?.[ref.role],ref.owner,ref.start==null?'':'镜内 '+ref.start+'–'+(ref.end??'?')+' 秒',ref.offset==null?'':'入点 '+ref.offset+' 秒',
     ref.extract?'提取'+ref.extract:'',ref.ignore?'忽略'+ref.ignore:''].filter(Boolean).join(' · '))).join('')}</details>`:''}
  </div>`
 }
 return `<div class="pick-samples">${data.excerpts.map(x=>{
  const candidate=data.candidates.find(c=>c.version===x.version)
  const fields=candidate?.changes.find(y=>y.shot===data.focus)?.fields
  return `<div><div class="cap"><h4>v${x.version}${x.version===data.reference?' · 参照':''}</h4>${fields?.length?`<small>改动　${esc(fields.join('、'))}</small>`:candidate&&x.version!==data.reference?'<small>本镜无改动</small>':''}</div>${sample(x)}</div>`
 }).join('')}</div>`
}
function history(ctx,data,receipt){
 if(!data.history.length)return ''
 const {esc,date}=ctx
 return `<section class="desk-history pick-history"><h3>导演决定 <small>${data.history.length}</small></h3>
  ${data.history.map((h,i)=>{
   const earlier=h.winner&&h.winner!==data.latest
   const locate=i===0&&h.winner&&!earlier&&!h.stale
   return `<details ${i===0&&(receipt||h.stale||earlier||!h.winner)?'open':''}><summary>${date(h.at)}　${h.winner?'采用 v'+h.winner:'全部退回'}　${h.edits.length?h.edits.length+' 条修改意见':''}${h.stale?' · 旧依据':''}</summary>
    <div class="desk-archive">
     <small>候选 ${h.versions.map(n=>'v'+n).join(' / ')}　参照 v${h.reference}　锁定 ${locks(h.locks)}</small>
     <p>${esc(h.reason)}</p>
     ${h.stale?`<p class="desk-warn">${esc(h.staleReason)}</p>`:earlier?`<p class="desk-warn">当前底稿仍为 v${data.latest}。如需以 v${h.winner} 为基础，请到历史中核对后恢复为新稿。</p>`:''}
     ${h.edits.map((ed,k)=>editList(ctx,[ed])+
       (h.review[k]?`<p class="meta">${esc(h.review[k].message)}</p>`:'')+
       (locate?`<button type="button" class="btn small" data-edit-shot="${esc(ed.shot)}">前往 ${esc(ed.shot)} 修改</button>`:'')).join('')}
     ${h.otherShots.length?`<p class="desk-warn">另有改动　${esc(h.otherShots.join('、'))}。请核对是否超出原范围。</p>`:''}
    </div></details>`
  }).join('')}</section>`
}
function decision(ctx,d){
 const {esc}=ctx
 return `<form class="dialog-form pick-decision"><div class="pair">
  <label>导演选择<select name="winner" required><option value="">请选择</option>
  ${d.candidates.map(c=>`<option value="${c.version}"${c.eligible?'':' disabled'}>采用 v${c.version}${c.eligible?'':' · 有硬性冲突'}</option>`).join('')}
  <option value="return">全部退回</option></select></label>
  <label>取舍理由<textarea name="reason" rows="2" required maxlength="600" placeholder="哪处表演、叙事或接点影响了选择？"></textarea></label></div>
  <p class="desk-warn pick-old" hidden></p><div class="pick-edits" hidden></div>
  <div class="buttons"><button type="button" class="btn small" data-add-edit hidden>${ctx.icon('plus')} 增加修改意见</button>
   <span class="desk-foot">保留底稿 v${d.latest}</span>
   <button type="submit" class="btn primary">记录选稿</button></div>
  <p class="meta">${esc(d.notice)}</p></form>`
}
function addEdit(ctx,box,candidate,sid){
 const {esc}=ctx
 const item=document.createElement('div')
 item.className='pick-edit'
 item.innerHTML=`<div class="cap"><div class="left">
  <select name="shot" aria-label="修改镜号">${candidate.shots.map(k=>`<option value="${esc(k)}"${k===sid?' selected':''}>${esc(k)}</option>`).join('')}</select>
  <select name="priority" aria-label="返修优先级">${Object.entries(priorities).map(([k,t])=>`<option value="${k}"${k==='normal'?' selected':''}>${t}</option>`).join('')}</select></div>
  <button type="button" class="tool" data-remove aria-label="移除这条修改意见" title="移除这条修改意见">${ctx.icon('close')}</button></div>
   <div class="pick-fields">${[['evidence','依据'],['keep','保留'],['fix','只改']].map(([k,t])=>`<label>${t}<textarea name="${k}" rows="2" required maxlength="600"></textarea></label>`).join('')}</div>`
 box.append(item)
 return item
}
export async function openSelection(ctx,loc,sid,criteria={},receipt=''){
 const {esc,modal}=ctx
 const box=curtain(ctx,'分镜选稿','desk-selection')
 let data
 try{
  data=await service(ctx,'selection',{...loc,...criteria,focus:sid})
  if(!box.isConnected||!modal.open)return
 }catch(error){return failure(ctx,box,error,()=>openSelection(ctx,loc,sid,criteria,receipt))}
 box.setAttribute('aria-busy','false')
 if(!data.available){
  box.innerHTML=ctx.empty('先保存两份分镜','history',data.notice,ctx.btn('close','回到编排',null,'small'))
  return
 }
 const shots=[...new Set([...data.candidates.flatMap(c=>c.shots),...data.candidates.flatMap(c=>c.changes.map(a=>a.shot)),sid])]
 const head=`<div class="desk-heading"><div>${esc(ctx.project.title)}　/　${esc(ctx.episode.title)}</div><div>当前 v${data.latest}　·　${data.candidates.length} 份候选</div></div>`
 box.innerHTML=head+(receipt?`<p class="desk-receipt" role="status">${esc(receipt)}</p>`:'')+history(ctx,data,receipt)+controls(data)+
  `<div class="pick-view">
    <div class="cap"><h3>逐镜对照</h3>
    <div class="left"><button type="button" class="tool" data-move="-1" aria-label="上一镜">${ctx.icon('arrowLeft')}</button>
     <select aria-label="对照镜号" data-excerpt>${shots.map(k=>`<option value="${esc(k)}"${k===sid?' selected':''}>${esc(k)}</option>`).join('')}</select>
     <button type="button" class="tool" data-move="1" aria-label="下一镜">${ctx.icon('arrowRight')}</button></div></div>
     <div class="pick-focus">${excerpts(ctx,data)}</div>
  </div>`+summary(ctx,data)+decision(ctx,data)
 const $=q=>box.querySelector(q)
 const f=$('.pick-decision'),config=$('.pick-controls'),focus=$('[data-excerpt]'),add=$('[data-add-edit]'),chosen=f.elements.namedItem('winner')
 const save=f.querySelector('[type=submit]')
 jumpLink(ctx,'写决定',f,'看对照')
 const params=()=>{
  const values=new FormData(config)
  return {versions:values.getAll('versions').filter(Boolean).map(Number),reference:Number(values.get('reference')),locks:values.getAll('locks')}
 }
 let altered=false,loading=false,mismatch=false
 function availability(){
  altered=JSON.stringify(values(data))!==JSON.stringify(params())
  save.disabled=loading||altered||mismatch
  config.inert=!!f.dataset.dirty&&!altered
  $('.pick-draft').hidden=!config.inert
  for(const field of f.querySelectorAll('input,textarea,select,[data-add-edit]'))if(!f.dataset.dirty)field.disabled=altered
  config.querySelector('[type=submit]').disabled=!!f.dataset.dirty||loading
  $('.pick-config').classList.toggle('changed',altered)
  $('.pick-config summary span').textContent=altered?'条件已修改，需重新对照':'锁定　'+locks(data.locks)
  for(const b of box.querySelectorAll('[data-move]'))b.disabled=loading||!shots[shots.indexOf(sid)+Number(b.dataset.move)]
  focus.disabled=loading
 }
 config.oninput=()=>availability()
 config.onreset=()=>queueMicrotask(availability)
 config.onsubmit=async ev=>{
  ev.preventDefault()
  if(loading||f.dataset.dirty)return
  const args=params()
  if(new Set(args.versions).size!==args.versions.length)return localError(ctx,'请选择不同的候选版本。')
  await openSelection(ctx,loc,sid,args)
 }
 async function readFocus(id){
  if(loading||!shots.includes(id))return
  loading=true;availability();localError(ctx,'')
  const pane=$('.pick-focus')
  pane.setAttribute('aria-busy','true')
  try{
   const fresh=await service(ctx,'selection',{...loc,...values(data),focus:id})
   if(!box.isConnected||!modal.open)return
   if(fresh.signature!==data.signature){mismatch=true;throw Error('比较依据已经改变，请先保留意见，再重新打开选稿。')}
   pane.innerHTML=excerpts(ctx,fresh)
   sid=id
  }catch(error){if(box.isConnected&&modal.open)localError(ctx,error.message)}
  finally{
   loading=false;pane.setAttribute('aria-busy','false')
   focus.value=sid;availability()
  }
 }
 focus.onchange=()=>readFocus(focus.value)
 for(const b of box.querySelectorAll('[data-move]'))b.onclick=()=>readFocus(shots[shots.indexOf(sid)+Number(b.dataset.move)])
 for(const b of box.querySelectorAll('[data-focus]'))b.onclick=()=>{readFocus(b.dataset.focus);$('.pick-view').scrollIntoView({block:'nearest'})}
 for(const b of box.querySelectorAll('[data-edit-shot]'))b.onclick=()=>{
  if(f.dataset.dirty)return localError(ctx,'请先保留正在填写的新决定。')
  modal.close();ctx.editShot(b.dataset.editShot)
 }
 const edits=$('.pick-edits')
 let winner=''
 const clear=$('[data-clear]')
 function cancelClear(){
  clear.classList.remove('danger');clear.textContent='放弃本次输入'
 }
 clear.onclick=()=>{
  if(loading||!config.inert)return
  if(!clear.classList.contains('danger')){
   clear.classList.add('danger');clear.textContent='确认放弃决定和意见'
   return
  }
  f.reset();winner='';edits.replaceChildren();delete f.dataset.dirty
  cancelClear();localError(ctx,'');syncWinner();availability()
  config.querySelector('select').focus()
 }
 f.addEventListener('input',cancelClear)
 const syncWinner=()=>{
  add.hidden=edits.hidden=!Number(winner)
  add.disabled=edits.children.length>=5
  const warn=$('.pick-old')
  warn.hidden=!Number(winner)||Number(winner)===data.latest
  warn.textContent=warn.hidden?'':'选中了旧稿。记录后仍需到历史核对，恢复为新稿才能继续编辑。'
 }
 chosen.onchange=()=>{
  if(edits.children.length){
   chosen.value=winner
   localError(ctx,'已有针对当前候选的意见。请先保留并移除这些意见，再切换采用稿。')
   return
  }
  winner=chosen.value;syncWinner()
 }
 add.onclick=()=>{
  const candidate=data.candidates.find(c=>c.version===Number(winner)&&c.eligible)
  if(!candidate||edits.children.length>=5)return
  const item=addEdit(ctx,edits,candidate,sid)
  f.dataset.dirty='true';availability();syncWinner()
  const remove=item.querySelector('[data-remove]')
  remove.onclick=()=>{
   if([...item.querySelectorAll('textarea')].some(t=>t.value)&&!remove.hasAttribute('data-confirm')){
    remove.dataset.confirm='true'
    remove.className='btn small danger'
    remove.textContent='确认移除'
    remove.setAttribute('aria-label','确认移除')
    return
   }
   item.remove();syncWinner();add.focus()
  }
  item.querySelector('textarea').focus()
 }
 protect(ctx,f,async(x,fd)=>{
  if(!winner||save.disabled||x.winner!==winner)throw Error('请重新核对选择和条件。')
  const changes=fd.getAll('shot').map((shot,i)=>Object.fromEntries(['shot','priority','evidence','keep','fix'].map(k=>[k,fd.getAll(k)[i]])))
  const chosenVersion=winner==='return'?null:Number(winner)
  box.inert=true
  try{
   await ctx.mutate('selection_decide',{...loc,...values(data),signature:data.signature,winner:chosenVersion,reason:x.reason,edits:changes})
   if(box.isConnected&&modal.open)await openSelection(ctx.current(),loc,sid,values(data),chosenVersion?'已记录采用 v'+winner+'，当前底稿未切换。':'已记录全部退回，原稿与意见已保留。')
  }finally{box.inert=false}
 })
 f.addEventListener('input',availability)
 f.addEventListener('change',availability)
 availability()
 if(!receipt)focus.focus({preventScroll:true})
}
