// Tool discovery is descriptive. Only the local adapter can request an allowlisted read.
const labels={
 rank_models:'模型比选',canvas:'画布与计划',generate_images:'生成图片',generate_video:'生成视频',
 review_media:'抽帧看图',record_review:'画面审核',record_decision:'用户选版',badcases:'问题样本',
 finish_production:'成片验收',canvas_status:'本机历史与进度',download_asset:'下载素材',import_reference:'导入参考素材'
}
const memoryKey='studio-public-mcp-declaration-v1'
function changes(c){
 if(!c?.version||!Array.isArray(c.tools)||!c.fingerprint)return ''
 try{
  const next={version:c.version,tools:c.tools,interfaces:c.interfaces||{},models:[...(c.models?.image||[]),...(c.models?.video||[])],limits:c.limits||{}}
  const previous=JSON.parse(localStorage.getItem(memoryKey)||'null')
  localStorage.setItem(memoryKey,JSON.stringify(next))
  if(!previous)return ''
  const notes=[]
  if(previous.version!==next.version)notes.push('版本由 '+previous.version+' 更新至 '+next.version)
  for (const [group,word] of [['tools','工具'],['models','型号']]){
   const added=next[group].filter(n=>!previous[group].includes(n))
   const removed=previous[group].filter(n=>!next[group].includes(n))
   if(added.length)notes.push('新增'+word+' '+added.join('、'))
   if(removed.length)notes.push('本次未声明'+word+' '+removed.join('、'))
  }
  if(previous.interfaces){
   for(const name of next.tools){
    const prev=previous.interfaces[name],item=next.interfaces[name]
    if(!prev||!item||prev.signature===item.signature)continue
    const delta=[]
    for(const [field,added,removed] of [['fields','新增参数','不再声明'],['required','新增必填','取消必填']]){
     const a=item[field].filter(k=>!prev[field].includes(k))
     const b=prev[field].filter(k=>!item[field].includes(k))
     if(a.length)delta.push(added+' '+a.join('、'))
     if(b.length)delta.push(removed+' '+b.join('、'))
    }
    notes.push((Object.hasOwn(labels,name)?labels[name]:name)+' · '+(delta.join('，')||'输入声明已更新，使用前请核对'))
   }
  }
  if(previous.limits){
   const names={minSeconds:'最短时长',maxSeconds:'最长时长',videoReferences:'视频多参上限',imageReferences:'图片引用上限',imageRatios:'图片画幅',ratios:'视频画幅'}
   for(const [k,label] of Object.entries(names)){
    const before=previous.limits[k],now=next.limits[k]
    const fmt=v=>Array.isArray(v)?v.join('、')||'未声明':v??'未声明'
    if(fmt(before)!==fmt(now))notes.push(label+'由 '+fmt(before)+' 变为 '+fmt(now))
   }
  }
  return notes.join('。')
 }catch{return ''}
}

export function connectionPanel(c,{esc,date,btn,status}){
 const state=c?.status||'unavailable'
 const ready=state==='ready'
 const [label,color]=({ready:['本机只读','green'],limited:['部分可用','amber'],offline:['离线模式','neutral']})[state]||['未接通','amber']
 const head=`<div class="lib-heading"><h3>奇镜 MCP ${c?.version?' · v'+esc(c.version):''} ${status(label,color)}</h3>
  ${state==='offline'?'':btn('refresh','重新检测','re','small')}</div>`
 const notes=changes(c)
 const intro=`<div class="connection-summary"><span>${esc(c?.message||'未找到兼容的本机安装，继续使用已有快照。')}</span>${c?.checkedAt&&state!=='offline'?' <small>核对于 '+esc(date(c.checkedAt))+'</small>':''}</div>`
 if(!c?.tools?.length)return `<section class="panel lib-card connector">${head}${intro}</section>`
 const h=c.history||{},v=c.costs||{},limits=c.limits||{},models=c.models||{}
 const measure=(title,report,meta)=>`<div><span>${title}</span><strong>${report.checked?esc(report.matches)+' / '+esc(report.checked):'暂无'}</strong><small>${esc(meta)}</small></div>`
 const info=(name,list)=>list?.length?`<dt>${name}</dt><dd>${list.map(esc).join('、')}</dd>`:''
 const tool=t=>{
  const item=c.interfaces?.[t]
  const row=`<b>${esc(Object.hasOwn(labels,t)?labels[t]:'新声明的工具')}</b><code>${esc(t)}</code><span>${t==='canvas_status'&&ready?'仅本机历史':'未在导演台执行'}</span>`
  if(!item?.fields?.length)return `<div>${row}</div>`
  const optional=item.fields.filter(k=>!item.required.includes(k))
  const params=(name,keys)=>keys.length?`<p><b>${name}</b><code>${keys.map(esc).join(' · ')}</code></p>`:''
  return `<details class="tool-inputs"><summary>${row}</summary>
    <div>${params('必填',item.required)}${params('其他',optional)}</div></details>`
 }
 const duration=limits.minSeconds!=null&&limits.maxSeconds!=null?limits.minSeconds+'–'+limits.maxSeconds+' 秒':''
 return `<section class="panel lib-card connector">${head}${intro}
  ${notes?'<p class="connection-news">'+esc(notes)+'</p>':''}
  <div class="connection-measures">
  <div><span>本机接口声明</span><strong>${c.tools.length} 项工具</strong><small>图像 ${models.image?.length??'未知'} 款 · 视频 ${models.video?.length??'未知'} 款</small></div>
  ${measure('历史进度一致',h,h.checked?'共核对 '+h.jobs+' 个版本':'无本机历史对照')}
  ${measure('费用与本机算法一致',v,v.adjusted?'按 MCP 规则更新 '+v.adjusted+' 项':v.checked?'按任务核对已用和预留':'未核对账目')}</div>
  <div class="session-compare"><p class="lib-caption">当前对话可用的工具可能更少。请通过 Codex 核对本次挂载。</p>${btn('compareTools','核对会话工具','','small')}</div>
  <details class="declared"><summary>工具与模型清单</summary>
   <p class="lib-caption">可展开查看输入字段。仅列出本机声明的主要参数，不含私密字段和传入值。实际权限、价格和进度由 Codex 调用奇镜核对。</p>
   <div class="declared-tools">${c.tools.map(tool).join('')}</div>
   <dl>${info('图像',models.image)}${info('视频',models.video)}${info('画幅',limits.ratios)}
   ${info('视频参数',[duration,limits.videoReferences?'多参最多 '+limits.videoReferences+' 张':''].filter(Boolean))}
   ${info('核对信息',[c.protocol?'协议 '+c.protocol:'',c.fingerprint?'源码标记 '+c.fingerprint:'',c.progressOnly?'支持单查进度':''].filter(Boolean))}</dl>
   <p class="lib-caption">参数为接口通用范围，具体型号可能更窄。工具更新不会自动获得权限。${c.tools.includes('badcases')?'奇镜问题样本没有自动加入经验库。':''}</p>
  </details></section>`
}

export function checkCapability(conn,clip,sheet){
 if(conn?.status!=='ready'||!clip)return []
 const l=conn.limits||{},info=[],image=sheet.goal==='image'
 if(!image&&clip.seconds!=null&&l.minSeconds>0&&l.maxSeconds>0&&
    (clip.seconds<l.minSeconds||clip.seconds>l.maxSeconds)){
  info.push('本段 '+clip.seconds+' 秒，超出本机奇镜视频接口声明的 '+l.minSeconds+'–'+l.maxSeconds+' 秒范围。')
 }
 const cap=image?l.imageReferences:l.videoReferences
 if(cap>0&&clip.refs.length>cap)info.push('本段引用 '+clip.refs.length+' 张，超过接口通用上限 '+cap+' 张。')
 const ratios=image?l.imageRatios:l.ratios
 if(sheet.ratio&&ratios?.length&&!ratios.includes(sheet.ratio))info.push('奇镜接口没有声明 '+sheet.ratio+' 画幅。')
 return info
}
