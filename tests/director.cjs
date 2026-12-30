// Disposable browser acceptance with synthetic projects and an in-memory clipboard.
// --local-index checks the optional private library without taking screenshots.
const {chromium}=require('playwright')
const {spawn,execFileSync}=require('node:child_process')
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),assert=require('node:assert/strict')
const base=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'studio-direction-'))
const dir=path.join(temp,'data'),out=process.env.STUDIO_SHOTS,args=['-B',path.join(base,'app.py'),'--offline','--data',dir]
if(out)fs.mkdirSync(out,{recursive:true})
const local=process.argv.includes('--local-index')
const run=(...x)=>execFileSync('python3',[...args,...x],{encoding:'utf8'})
const cli=(name,data={})=>JSON.parse(run('call',name,JSON.stringify(data)))
const where={project:'demo',episode:'E01'},plan=()=>cli('plan',where)
const fixture=JSON.parse(execFileSync('python3',['-B','-c',`import json
from studio import techniques as t
t.get=lambda:(t.EXAMPLES,'演示专项')
print(json.dumps(t.search({})))`],{cwd:base,encoding:'utf8'}))
const sample={status:'ready',label:'演示项目 · 复盘',total:3,matched:3,categories:{镜头:2,声音:1},actions:{检查:1,参考:1,暂缓:1},
 items:[
 {id:'A01',category:'镜头',title:'灯光与人物动作的先后',action:'检查',usage:'光扫过海面后，人物才回头。先静音核对动作，再对照声源。',reason:'叙事留白可提前动作，需要导演结合上下镜判断。',sources:['demo/story.md:8-12'],checks:['example-001','example-002']},
 {id:'A02',category:'镜头',title:'追踪持信的手',action:'参考',usage:'以手部特写前后两镜为准。',reason:'全景很难核实指尖的动作。',sources:['demo/hands.md:7'],checks:['example-004']},
 {id:'A03',category:'声音',title:'实录船鸣',action:'暂缓',usage:'先保留码头的空间方位。',reason:'尚无实录声轨，不能判断最终听感。',sources:['demo/sound.md:2'],checks:[]}
 ],checkTitles:Object.fromEntries(fixture.items.map(x=>[x.id,x.title]))}
let proc,browser,url,p,shots=0,simulate='',breakdownReads=0,large=false,readyTool=0
let failPlan=false,failWrite=false,lag=false
const layout=[],errors=[],external=[]
async function start(){
 proc=spawn('python3',[...args,'serve','--port','0'],{stdio:['ignore','pipe','inherit']})
 url=await new Promise((resolve,reject)=>{
  proc.stdout.once('data',s=>resolve(String(s).match(/http:\/\/127\.0\.0\.1:\d+\//)[0]))
  proc.once('error',reject)
  proc.once('exit',c=>reject(Error('server '+c)))
 })
}
async function stop(){
 if(!proc||proc.exitCode!=null)return
 const gone=new Promise(r=>proc.once('exit',r))
 proc.kill('SIGTERM');await gone;proc=null
}
const L=s=>p.locator(s),V=s=>L(s).filter({visible:true}).first(),wait=s=>V(s).waitFor()
const press=s=>V(s).click(),act=k=>press('[data-act="'+k+'"]'),escape=()=>p.keyboard.press('Escape')
const key=(a,v)=>'[data-dir="'+a+'"]'+(v==null?'':'[data-key="'+v+'"]')
const click=(a,v)=>press(key(a,v)),part=k=>click('part',k),side=k=>click('side',k)
const field=(name,index)=>V('[data-field="'+name+'"]'+(index==null?'':'[data-line="'+index+'"]'))
const fill=(k,v,i)=>field(k,i).fill(String(v)),select=(k,v,i)=>field(k,i).selectOption(v)
const text=async(sel,str)=>{await wait(sel);assert.ok((await V(sel).innerText()).includes(str),sel+' / '+str)}
const settled=async()=>{await wait('.dir-work');await p.waitForFunction(()=>!document.querySelector('.dir-state')?.textContent.includes('正在核对')&&!document.querySelector('.dir-work[inert]')&&!!document.querySelector('.dir-edit-head'))}
const preview=async()=>{await settled();assert.equal(await L('.dir-alert').isVisible(),false,await L('.dir-alert').innerText())}
const nav=async target=>{
 if(!await L('#sidebar').isVisible())await act('nav')
 await press('[data-nav="'+target+'"]');await wait('[data-view="'+target+'"]')
 if(target==='director')await preview()
}
const waitChange=async fn=>{
 const res=p.waitForResponse(r=>r.url()===url+'api/state')
 await fn()
 assert.ok((await res).ok())
 await p.waitForFunction(()=>!document.querySelector('#modal[open]'))
 await preview()
}
const submit=()=>press('#modal [type=submit]')
const save=async()=>{await preview();await waitChange(()=>press('#director-tools [data-dir=save]'))}
const copyValue=()=>p.evaluate(()=>window.copied)
async function setup(touch=false){
 p=await browser.newPage({viewport:{width:touch?390:1440,height:touch?844:900},locale:'zh-CN',reducedMotion:'reduce',
   serviceWorkers:'block',hasTouch:touch,deviceScaleFactor:touch?2:1,isMobile:touch})
 p.setDefaultTimeout(6000)
 await p.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async x=>{window.copied=x}}}))
 p.on('pageerror',e=>errors.push(String(e)))
 await p.route('**/*',async r=>{
  const u=r.request().url()
  if(!u.startsWith(url)){external.push(u);return r.abort()}
  const endpoint=u.slice(url.length)
  if(large&&endpoint==='style.css'){
   const response=await r.fetch()
   return r.fulfill({response,body:(await response.text())+'\n:root{font-size:20px}'})
  }
  if(endpoint==='api/comparison'&&simulate==='compare-fail')return r.abort('failed')
  if(endpoint==='api/plan'&&simulate==='missing-shot'){
   const response=await r.fetch(),plan=await response.json()
   plan.writeBlock='快照暂缺已保存的镜头 S02，保留底稿。'
   plan.missingShots=['S02'];return r.fulfill({response,json:plan})
  }
  if(endpoint==='api/plan'&&failPlan)return r.abort('failed')
  if(endpoint==='api/plan'&&lag){
   const promise=lag;lag=false
   const response=await r.fetch();await promise
   return r.fulfill({response})
  }
  if(endpoint==='api/breakdown')breakdownReads++
  if(endpoint==='api/action'&&failWrite)return r.fulfill({status:503,json:{error:'写入暂不可用，草稿保留'}})
  if(endpoint==='api/techniques'&&!local)return r.fulfill({json:fixture})
  if(endpoint==='api/methods'){
   if(simulate==='missing')return r.fulfill({json:{status:'missing'}})
   if(simulate==='oops')return r.abort()
   if(!local)return r.fulfill({json:sample})
  }
  if(endpoint==='api/state'&&(readyTool||['names','unverified','held','held-approved','no-shot'].includes(simulate))){
   const response=await r.fetch(),state=await response.json()
   if(readyTool){
    Object.assign(state.connector,{status:'ready',message:'演示接口 · 仅测试本机能力变化',version:'0.0.1',fingerprint:'test'+readyTool,
     tools:['canvas_status','rank_models','generate_video',...(readyTool===2?['new-example']:[])],
     interfaces:{generate_video:{fields:['model','seconds',...(readyTool===2?['motionMode']:[])],required:['model'],signature:'sample'+readyTool}},
     models:{image:['演示图片'],video:['演示视频',...(readyTool===2?['新型号']:[])]},
     limits:{ratios:['1:1'],minSeconds:4,maxSeconds:readyTool===1?8:7,videoReferences:2}})
   }
   if(['unverified','held','held-approved','no-shot'].includes(simulate)){
    const demo=state.projects[0],f=demo.feedback[0],c=demo.candidates[0]
    Object.assign(demo,{source:'qijing',readonly:false})
    const reason='原版本的画面依据已变化，请复核。'
    if(simulate==='unverified'){
     const v=demo.jobs.find(j=>j.key==='shot-3-v2')
     Object.assign(v,{artifactKnown:false,reasons:['缺少产物校验记录'],review:null})
    }else if(simulate==='no-shot'){
     demo.candidates=[];f.shot='@unassigned'
    }else{
     f.outdatedReason=c.holdReason=reason
     if(simulate==='held-approved')c.state='approved'
    }
   }
   if(simulate==='names'){
    const demo=state.projects[0]
    demo.title='海上的灯'.repeat(18);demo.episodes[0].title='雾中等待的那封信'.repeat(9)
    demo.episodes[0].shots[2].title='LIGHT_HOUSE_'.repeat(12)
    demo.jobs.forEach(j=>j.label='A'.repeat(64))
   }
   return r.fulfill({response,json:state})
  }
  return r.continue()
 })
 await p.goto(url);await wait('[data-act=openDirector]')
}
async function view(width,height){await p.setViewportSize({width,height:height||(width===320?720:width<600?844:width===768?1024:width===1024?768:900)})}
async function capture(name,screen=true){
 await p.evaluate(async()=>{
  await document.fonts.ready
  await Promise.all(Array.from(document.images,x=>x.decode().catch(()=>{})))
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))
 })
 const width=p.viewportSize().width
 const broken=await p.evaluate(()=>{
  const problems=[]
  if(document.documentElement.scrollWidth>innerWidth+1)problems.push('document')
  const q='main,#headline,#page,#director-tools,.actions,.cap,.dir-stat,.dir-reel,.dir-split,.dir-inputs,.dir-field,.dir-inspect,.dir-edit,.dir-review,.dir-verse,.dir-impact,.dir-step,.dir-tab,.dir-work,.cue,.cue-map,.dir-clip,.dir-ref-source,.delivery,.delivery-shot,.delivery-totals,.tabs,.btn,.specialties,.check-list article,dialog,.dialog-body,.md-layout,.md-filters,.md-reading,.md-list button,.md-checks button,.connection-measures,.declared-tools,.dir-basis,.version-grid,.version-report,.history-mode'
  for(const b of document.querySelectorAll(q)){
   if(!b.clientWidth)continue
   const delta=b.scrollWidth-b.clientWidth
   if(delta>3&&!['auto','scroll','hidden'].includes(getComputedStyle(b).overflowX))
     problems.push((b.id||b.className||b.nodeName)+'+'+delta)
  }
  return [...new Set(problems)]
 })
 if(broken.length)layout.push([name,width,...broken])
 if(out&&screen&&!local){
  await p.screenshot({path:path.join(out,width+'-'+name+'.png'),fullPage:!(await L('dialog[open]').count()),animations:'disabled',caret:'hide'})
  shots++
 }
}
async function widths(label,list=[1440,1024,768,390,320]){
 const orig=p.viewportSize()
 for(const w of list){await view(w);await capture(label)}
 await p.setViewportSize(orig)
}

async function chooseFromMethod(item,check){
 await part('checks');await click('addCheck');await wait('.check-list article')
 await L('.specialties select').selectOption('video')
 await L('.specialties input').fill(check);await wait('.check-list article')
 await press('[data-find-method]');await wait('.md-list button')
 await press('.md-return');await wait('.check-list article')
 assert.equal(await L('.specialties input').inputValue(),check)
 assert.equal(await L('.specialties select').inputValue(),'video')
 await press('[data-find-method]');await wait('.md-list button')
 await L('.md-filters input').fill(item);await press('.md-list button:has-text("'+item+'")')
 await press('[data-method-check="'+check+'"]');await wait('.check-list article')
 await press('[data-back]');await wait('.md-detail')
 assert.equal(await L('.md-filters input').inputValue(),item)
 await press('[data-method-check="'+check+'"]');await wait('.check-list article')
 await widths('apply-check',[1440,390,320])
 await press('[data-check="'+check+'"]');await preview()
 assert.equal(await L('.dir-checks article').count(),1)
 assert.equal(await field('result').inputValue(),'pending')
 assert.equal(plan().sheet.rows[2].checks.length,0)
}
async function reviewLocks(){
 for(const mode of ['unverified','held','held-approved','no-shot']){
  simulate=mode;await p.reload();await wait('.cinema')
  if(mode==='unverified'){
   await text('.shot-panel','缺少产物校验记录')
   assert.equal(await L('[data-act=review]').count(),0)
   await capture('unverified')
   await press('.shot-panel [data-act=job]');await wait('dialog[open]')
   assert.equal(await L('dialog [data-act=review]').count(),0);await escape()
  }else{
   await nav('feedback')
   if(mode==='no-shot'){
    await press('[data-act=queue][data-val=reviews]');await text('#reviewItems','未标镜号')
    assert.equal(await L('[data-act=nominate],[data-act=toEdit]').count(),0)
   }else{
    if(mode==='held-approved')await press('[data-act=queue][data-val=all]')
    await text('.candidate','暂停批准和复用')
    for(const index of ['.case-summary','.candidate>.cap'])await text(index+' .status.amber',mode==='held-approved'?'暂停复用':'待复核')
    assert.equal(await L('[data-act=approved],[data-act=reuse]').count(),0)
    await wait(mode==='held-approved'?'[data-act=revoked]':'[data-act=rejected]')
    await widths(mode,[1440,390])
    await press('[data-act=queue][data-val=reviews]');await text('#reviewItems','画面依据已变化')
    assert.equal(await L('[data-act=nominate],[data-act=toEdit]').count(),0)
   }
   await nav('shots')
  }
 }
 simulate='';await p.reload();await wait('.cinema')
 console.log('PASS 缺少产物核验、证据已变与未标镜号的提名、返修、审批及复用限制')
}
async function library(){
 await nav('docs');await act('methods')
 await wait('.methods-root[aria-busy=false]')
 if(local){
  const stats=cli('methods'),checks=cli('techniques')
  assert.equal(stats.status,'ready')
  assert.equal(await L('.md-list button').count(),stats.total)
  const item=stats.items.find(x=>x.checks.length&&stats.checkTitles[x.checks[0]])
  assert.ok(item)
  await L('.md-filters input').fill(item.id);await press('.md-list button');await press('.md-sources summary')
  await press('[data-method-check]');await wait('.check-list article')
  assert.equal(await L('.specialties input').inputValue(),item.checks[0])
  await press('[data-back]');await wait('.md-list button');assert.equal(await L('.md-filters input').inputValue(),item.id)
  await L('.md-filters input').fill('');await act('close');await act('checklist');await wait('.check-list article')
  assert.ok((await L('.check-count').innerText()).includes(String(checks.total)))
  await view(390);await L('.specialties input').fill(checks.items.at(-1).id);await wait('.check-list article');assert.equal(await L('.check-list article').count(),1)
  await act('close');await act('methods');await wait('.md-list button');await press('.md-list button');await wait('.md-detail');await press('.md-back')
  await escape();await nav('director')
  const picked=process.env.STUDIO_TEST_METHOD?stats.items.find(x=>x.id===process.env.STUDIO_TEST_METHOD):stats.items.find(x=>x.checks.some(k=>k.startsWith('video-')&&stats.checkTitles[k]))
  assert.ok(picked);await chooseFromMethod(picked.id,process.env.STUDIO_TEST_CHECK||picked.checks.find(k=>k.startsWith('video-')))
  return console.log('PASS 本机资料、关联专项、来源、筛选和返回，无截图',stats.total,checks.total)
 }
 await press('.md-sources summary')
 await widths('methods',[1440,768,390,320])
 await L('.md-filters input').fill('灯光');await press('.md-sources summary');await press('[data-method-check=example-001]');await wait('.check-list article')
 await text('.check-list article','光束与视线')
 await press('[data-back]');await wait('.md-list button')
 assert.equal(await L('.md-filters input').inputValue(),'灯光')
 assert.equal(await L('.md-sources').evaluate(b=>b.open),true)
 await L('.md-filters input').fill('海风无信');await wait('.md-no-match:not([hidden])');await press('[data-reset]')
 await view(390)
 await L('.md-filters select[data-filter=action]').selectOption('暂缓');assert.equal(await L('.md-list button').count(),1)
 await press('.md-list button');await text('.md-detail','实录声轨');await capture('methods-mobile')
 await press('.md-back');await press('[data-reset]');await press('.md-list button');await press('[data-method-check=example-002]')
 await text('.check-list','对白的听者');await press('[data-back]');await text('.md-detail','灯光');await escape()
 for(const mode of ['missing','oops']){
  simulate=mode;await act('methods');await wait('[data-retry]');await capture('methods-'+mode)
  simulate='';await press('[data-retry]');await wait('.md-list button');await escape()
 }
 await view(1440);await nav('catalog');await text('.connector','离线模式')
 for(readyTool=1;readyTool<=2;readyTool++){
  await p.reload();await text('.connector','本机只读');await press('.declared summary')
  if(readyTool===2){
   await text('.connection-news','新型号');await text('.connection-news','最长时长');await text('.declared-tools','new-example')
   await text('.connection-news','新增参数 motionMode')
   await press('.tool-inputs summary');await text('.tool-inputs','必填');await widths('connector')
   await act('compareTools');await wait('#handoff');await capture('compare-tools')
   await act('copyTools');assert.match(await copyValue(),/compare_tools/)
   assert.doesNotMatch(await copyValue(),/雾港|S03|demo/)
  }
 }
 readyTool=2;await nav('director');await text('.dir-prompt','接口通用上限')
 readyTool=0;await p.reload();await preview()
 console.log('PASS 资料检索、出处、关联专项往返、空库重试、同版本的 MCP 能力变化与上限提醒')
}
async function editor(){
 await assert.doesNotReject(preview())
 assert.equal(await L('.dir-cut').count(),5)
 await text('.dir-stat','22 秒');await text('.dir-edit-head','灯塔回望')
 await widths('editor')
 for(const w of [350,374,375,499,500,501,599,600,601,699,700,701,829,830,831,979,980,981,999,1000,1001,1079,1080,1081,1159,1160,1161,1600]){
  await view(w);await capture('boundary',false)
 }
 await view(1440);await press('[data-act=rail]');await capture('rail');await act('rail')
 await click('settings');await widths('settings',[1440,390,320])
 await select('goal','image');await submit();await preview()
 assert.equal(await L('[data-field=sound]').count(),0)
 assert.equal(await L('.dir-segment').count(),5)
 await capture('image');await click('settings');await select('goal','story');await submit();await preview()
 await click('sheet');await widths('sheet');await press('[data-copy-all]')
 assert.match(await copyValue(),/图片顺序/)
 await press('[data-copy-table]');assert.match(await copyValue(),/镜号\t景别角度/);await escape()
 await V('.dir-cut[data-key=S03]').focus();await p.keyboard.press('ArrowLeft');await text('.dir-edit-head','S02')
 await p.keyboard.press('ArrowRight');await text('.dir-edit-head','S03')
 await part('refs');await widths('refs')
 await click('upRef',1);await preview()
 await text('.dir-bind>div:first-of-type','look')
 await click('shot','S04');await text('.dir-verse.current','@图片1')
 await click('shot','S03')
 await field('role').selectOption('start');await preview();await click('issues');await text('.dir-issues','首帧')
 await capture('reference-risk');await press('.dir-issues button:has-text("首帧")')
 await field('role').selectOption('prop');await preview()
 await text('.prop-action','受力点')
 await side('impact');await press('[data-shared=port] summary')
 await text('[data-shared=port] .shared-episode:last-of-type','S06')
 assert.equal(await L('.prop-note:visible').count(),1)
 await p.waitForFunction(()=>{const thumb=document.querySelector('[data-shared=port] .shared-episode:last-of-type button'),pane=document.querySelector('.dir-review');return thumb.getBoundingClientRect().bottom<=pane.getBoundingClientRect().bottom+1})
 await widths('shared',[1440,390,320])
 const extract=await field('extract').inputValue()
 await fill('extract',extract+'，手腕');await preview();await wait('[data-shared=port][open] .shared-episode')
 await fill('extract',extract);await preview()
 await press('[data-shared=port] button:has-text("S06")');await text('dialog','尚未保存');await escape()
 await field('role').selectOption('look');await preview()
 await click('shot','S01');await side('impact');await widths('impact',[1440,390])
 await text('.dir-impact ol','C02');await click('shot','S03')
 await part('frame');await side('prompt')
 const original=await field('action').inputValue()
 await fill('action','邮差抬头，切到反打。');await preview();await side('issues')
 await press('.dir-issues button:has-text("切到反打")')
 assert.equal(await field('action').evaluate(x=>x===document.activeElement),true)
 await side('prompt')
 await fill('action','邮差听到汽笛，再向左回头。')
 await click('shot','S04');await click('shot','S03')
 assert.match(await field('action').inputValue(),/汽笛/)
 await fill('action',original)
 await press('[data-nav=assets]');await text('dialog','尚未保存');await escape()
 await L('#episode').selectOption('E02');await text('dialog','尚未保存');await escape()
 assert.equal(await L('#episode').inputValue(),'E01')
 await save();assert.equal(plan().version,1)
 await click('confirm');await waitChange(submit)
 await click('handoff');assert.match(await copyValue(),/已确认 v1/);assert.equal(plan().confirmed,true)
 await click('revoke');await L('[name=reason]').fill('补剧本的听者反应');await waitChange(submit);assert.equal(plan().state,'revoked')
 console.log('PASS 实际切镜、键盘、引用调序与尾帧冲突、画面设计、影响范围、导出、丢稿保护、本机确认和撤回')
}
async function checks(){
 await part('checks');await click('addCheck');await wait('.check-list article')
 await widths('checks-library',[1440,390,320])
 await escape();await chooseFromMethod('A01','example-001')
 await preview();await text('.dir-step','待补')
 await select('result','pass');await fill('note','第 2 秒光束出现后，人物才回头。')
 await preview();await widths('checks')
 // A fresh check can already become stale while editing the same unsaved sheet.
 await part('frame')
 const before=await field('action').inputValue()
 await fill('action','灯塔还没亮，她就转身了。');await preview()
 await part('checks');await wait('[data-dir=recheck]');await part('frame')
 await fill('action',before);await preview()
 await part('checks');assert.equal(await L('[data-dir=recheck]').count(),0)
 await save();await part('frame')
 await fill('action','灯塔扫过海面，邮差侧身看向左方。');await preview()
 await click('issues');await text('.dir-issues','复看');await press('.dir-issues button:has-text("复看")')
 await wait('[data-dir=recheck]');await widths('stale',[1440,390]);await click('recheck');await preview()
 await save();assert.equal(plan().blockers,0)
 await click('history');await press('[data-history="1"]');await wait('[data-restore]');await widths('history')
 simulate='compare-fail';await press('[data-history-view=diff]');await wait('[data-retry-diff]')
 await text('.history-diff','没有写入')
 simulate='';await press('[data-retry-diff]');await text('.version-grid','人物才回头')
 await text('.version-grid','看向左方');await widths('compare')
 await press('[data-scope=shot]');await text('.version-grid','S03')
 const cmp=cli('comparison',{...where,version:1,shot:'S03'})
 assert.equal(cmp.toVersion,3);assert.equal(cmp.rows[0].shot,'S03');assert.ok(!cmp.singleVariable)
 await press('[data-history-view=sheet]');await wait('.history-sheet .dir-table')
 await press('[data-history-view=diff]');await wait('.version-grid')
 await press('[data-restore]');await waitChange(()=>press('[data-commit]'))
 assert.equal(plan().version,4);assert.equal(plan().state,'draft');assert.equal(plan().sheet.rows[2].checks.length,0)
 await part('revision');await side('impact')
 if(await L('[data-dir=takeNote]').count())await click('takeNote')
 else await field('target').selectOption('shot-3-v2')
 await fill('keep','灯塔位置、雾的层次和红风衣');await fill('fix','把转头动作延后半拍');await fill('evidence','第 2 秒，人物先于光束回头。')
 await select('decision','skip');await preview();await text('.dir-step','不采纳')
 await select('priority','must');await select('decision','adopt');await preview()
 await widths('revision')
 await click('compareIntent');await text('.intent-check','第 2 秒，人物先于光束回头。')
 await text('.intent-check','延后半拍');await widths('intent',[1440,768,390,320])
 await press('[data-frame]');await wait('[data-field=action]');await part('revision')
 assert.equal(await field('keep').inputValue(),'灯塔位置、雾的层次和红风衣')
 await side('prompt');await text('.dir-verse.current','半拍')
 await save();assert.equal(plan().clips[1].revisionTargets[0],'S03')
 await click('sheet');await press('[data-copy-all]');assert.match(await copyValue(),/硬性要求[\s\S]*先于光束/);await escape()
 simulate='missing-shot';await p.reload();await settled()
 await text('.dir-alert','S02');assert.equal(await L('#director-tools [data-dir=save]').isDisabled(),true)
 await capture('missing-shot')
 await click('history');await press('[data-history="1"]');await wait('[data-restore]')
 assert.equal(await L('[data-restore]').isDisabled(),true);await escape()
 simulate='';await p.reload();await preview()
 console.log('PASS 按需核对、保留依据、改动复核、历史恢复、保留和只改、返修取舍')
}


async function dialogue(){
 await part('frame');await side('prompt')
 await press('.dir-beats summary')
 await fill('speaker','邮差');await fill('dialogue','等一等！');await fill('listener','船长侧耳')
 await click('addLine');await preview()
 assert.equal(await field('dialogue',0).inputValue(),'等一等！')
 await click('singleLine');assert.equal(await field('listener').inputValue(),'船长侧耳')
 await click('addLine');await fill('start',0,0);await fill('end',1,0)
 await click('addLine');await select('kind','off',1);await fill('speaker','船长',1)
 await fill('dialogue','上船吧。',1);await fill('listener','邮差停下脚步',1)
 await fill('start',0.5,1);await fill('end',6,1);await preview()
 await side('issues');await text('.dir-issues','重叠');await text('.dir-issues','超出本镜')
 await press('.dir-issues button:has-text("超出本镜")')
 assert.equal(await p.evaluate(()=>document.activeElement.dataset.line),'1')
 assert.equal(await p.evaluate(()=>document.activeElement.dataset.field),'end')
 await fill('end',4,1);await fill('dialogue','等一等，他还没有来！',0);await preview()
 await text('.dir-issues','第 1 句');await text('.cue-time','已排 1 秒')
 await L('.cue-map').evaluate(x=>x.scrollIntoView({block:'center'}))
 await widths('dialogue-risk',[1440,1024,390,320])
 await click('upLine',1);assert.equal(await field('kind',0).inputValue(),'off')
 await click('downLine',0);await click('removeLine',1);await text('dialog','上船吧');await escape()
 await fill('dialogue','等一等！',0);await fill('end',2,0);await fill('start',2,1)
 await preview();await side('prompt');await text('.dir-verse.current','船长侧耳')
 await click('toCues')
 await L('.dir-lines').evaluate(x=>x.scrollIntoView({block:'start'}))
 await widths('dialogue')
 await click('copy')
 assert.match(await copyValue(),/镜内 2–4 秒 · 画外音 · 船长/)
 await click('sheet');await press('[data-copy-table]');assert.match(await copyValue(),/上船吧。/)
 await press('[data-copy-all]');assert.match(await copyValue(),/船长侧耳/);await escape()
 await save()
 assert.equal(plan().sheet.rows[2].lines.length,2)
 await click('settings');await select('goal','image');await submit();await preview()
 assert.doesNotMatch(await L('.dir-prompt').innerText(),/上船吧/)
 await click('settings');await select('goal','story');await submit();await preview()
 await text('.dir-prompt','上船吧')
 await click('import')
 const input=L('.draft-import textarea')
 const source='邮差：「你回来了？」船长（画外音）：「嗯。」心声·邮差：「等到了。」旁白：「潮水退了。」'
 const raw='S11 | 中景 | 邮差在码头停住 | '+source+' | 固定 | 8秒'
 await input.fill(raw.replace('S11','S03'));await submit();await wait('.breakdown-result .blocked')
 await text('.breakdown-result','已存在');await capture('import-conflict')
 await input.fill(raw);await submit();await wait('.breakdown-result details')
 await press('.breakdown-result summary');await widths('import',[1440,390,320])
 assert.ok(breakdownReads>=2);assert.equal(plan().sheet.rows.length,5)
 await waitChange(submit);await text('.dir-edit-head','S11')
 await click('splitLines');await widths('split',[1440,390,320]);await escape()
 assert.equal(await field('sound').inputValue(),source)
 await click('splitLines');await press('[data-accept]');await preview()
 assert.equal(await L('.cue').count(),4)
 assert.equal(await field('sound').inputValue(),'')
 for(const [n,k] of ['on','off','thought','narration'].entries()){
  assert.equal(await field('kind',n).inputValue(),k)
  await fill('start',n*2,n);await fill('end',n*2+2,n)
 }
 await fill('sound','海浪轻轻拍着木栈桥');await save()
 const ctx=cli('context',{...where,shot:'S11'})
 assert.equal(ctx.shot.origin.text,raw)
 assert.equal(ctx.direction.row.lines.length,4)
 assert.equal(ctx.direction.row.sound,'海浪轻轻拍着木栈桥')
 assert.equal(ctx.direction.clip.prompt.split('你回来了？').length,2)
 console.log('PASS 单句转换、时窗与叠声、超时定位、调整顺序、图稿隐藏声轨、导入冲突、四类声源、原稿与听者保留')
}

async function more(){
 // Reloading the server must preserve the saved state, without depending on browser storage.
 const old=plan(),budget=cli('context',where).costs
 await p.close();await stop();await start()
 assert.deepEqual(plan(),old)
 const backup=path.join(temp,'manual.json'),recovery=path.join(temp,'restored')
 run('export',backup);run('restore',backup,recovery)
 const copy=JSON.parse(execFileSync('python3',['-B',path.join(base,'app.py'),'--data',recovery,'--offline','call','plan',JSON.stringify(where)],{encoding:'utf8'}))
 assert.deepEqual(copy,old)
 await setup();await nav('assets');await act('deliveryTab');await wait('.delivery-totals')
 const report=cli('delivery',where)
 assert.equal(await L('.delivery-shot').count(),report.counts.total)
 assert.equal(report.counts.produced,4);assert.equal(report.counts.passed,2)
 await widths('delivery')
 await press('[data-act=deliveryFilter][data-val=pending]')
 await text('.delivery-shot','S05');assert.equal(await L('.delivery-shot').count(),1)
 await L('#episode').selectOption('E02');await text('.delivery-shot','未登记')
 await L('#episode').selectOption('E01');await press('.delivery-shot:has-text("S03")')
 await text('.cap','灯塔回望');await act('openDirector');await preview()
 await text('.dir-edit-head','S03')
 await nav('assets');await wait('.delivery-list');await act('deliveryTab');await wait('#assetList')
 await nav('director')
 const previous=await field('action').inputValue()
 const phrase='回望海面 · 继续前行。\n声音　这行也是画面原文。'
 await fill('action',phrase);await preview()
 await text('.dir-verse.current','这行也是画面原文')
 assert.equal(await L('.dir-verse.current em:has-text("声音")').count(),1)
 await click('point');await press('[data-point=keep]');await wait('[data-point=load]')
 await widths('scratch',[1440,390,320]);await press('[data-point=copy]')
 assert.equal(JSON.parse(await copyValue()).sheet.rows[2].action,phrase)
 await escape()
 await press('[data-nav=assets]');await act('discard');await nav('director')
 assert.equal(await field('action').inputValue(),previous)
 await click('point');await press('[data-point=load]');await press('[data-point=yes-load]');await L('#modal').waitFor({state:'hidden'});await preview()
 assert.equal(await field('action').inputValue(),phrase)
 assert.equal(plan().version,old.version)
 await fill('action',previous);await preview()
 assert.equal(await p.evaluate(()=>Object.values(localStorage).some(x=>x.includes('回望海面'))),false)
 failPlan=true;await fill('action','雨中背影');await wait('.dir-alert:not([hidden])')
 assert.ok(await L('#director-tools [data-dir=save]').isDisabled());await capture('plan-offline')
 await click('copyDraft');assert.match(await copyValue(),/雨中背影/)
 failPlan=false;await click('retry');await preview();await text('.dir-verse.current','雨中背影')
 failWrite=true;await press('#director-tools [data-dir=save]');await wait('.dir-alert:not([hidden])')
 assert.equal(plan().version,old.version)
 assert.equal(await field('action').inputValue(),'雨中背影');await capture('write-failure')
 failWrite=false;await click('retry');await preview()
 let release
 lag=new Promise(r=>{release=r})
 const first=p.waitForRequest(r=>r.url()===url+'api/plan')
 await fill('action','先写的台词');await first
 await fill('action','后写的动作');await preview()
 const done=p.waitForResponse(r=>r.url()===url+'api/plan')
 release();await done;await text('.dir-verse.current','后写的动作')
 await fill('action',previous);await preview()
 const patch={...where,shot:'S01',patch:{intent:'另一标签页保存的内容'}}
 const other=cli('plan',patch)
 cli('plan_patch',{...patch,base:other.base,signature:other.signature})
 await fill('action','应保留的旧页草稿');await wait('.dir-alert:not([hidden])')
 await text('.dir-alert','这集已有更新');await click('copyDraft')
 assert.match(await copyValue(),/应保留的旧页草稿/)
 await press('.dir-alert [data-act=refresh]');await waitChange(()=>act('discard'))
 assert.equal(await field('action').inputValue(),previous)
 assert.equal(plan().sheet.rows[0].intent,patch.patch.intent)
 await click('point');await wait('[data-point=copy]');await text('.dir-point','不能整集载入')
 assert.equal(await L('[data-point=load]').count(),0);await capture('scratch-hold')
 await press('[data-point=remove]');await press('[data-point=yes-remove]')
 await p.waitForFunction(()=>document.querySelector('.dir-point')?.textContent.includes('还没有暂存'));await escape()
 assert.deepEqual(cli('context',where).costs,budget)
 await view(1152,488);await capture('short')
 large=true;await p.reload();await preview()
 await widths('larger',[1440,1024,768,390,320])
 large=false;simulate='names';await p.reload();await preview()
 await widths('long',[1440,1024,768,390,320]);await part('refs');await widths('long-refs',[1440,390,320])
 await nav('assets');await act('deliveryTab');await widths('long-delivery',[1440,390,320])
 simulate=''
 console.log('PASS 重启、空目录恢复、逐镜交付、跨集筛选、断网和写入失败、乱序响应与并发写保护、长名称和大字')
}
async function touch(){
 await p.close();await setup(true)
 await V('[data-act=openDirector]').tap();await preview()
 await V('.dir-cut[data-key=S05]').tap();await text('.dir-edit-head','S05')
 await V('[data-dir=part][data-key=refs]').tap()
 await wait('.dir-reference');await V('[data-dir=part][data-key=frame]').tap()
 await V('[data-dir=showPreview]').tap();await text('.dir-prompt','C03')
 await capture('touch')
 await p.close()
 console.log('PASS 双倍像素触控切镜、参考图、返回脚本和预览')
}

;(async()=>{
 try{
  await start()
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',args:['--disable-background-networking','--no-first-run','--disable-sync']})
  await setup()
  if(!local)await reviewLocks()
  await library()
  if(!local){
   await editor();await checks()
   if(typeof dialogue==='function')await dialogue()
   if(typeof more==='function')await more()
   if(typeof touch==='function')await touch()
  }
  assert.deepEqual(external,[])
  assert.deepEqual(errors,[])
  assert.deepEqual(layout,[])
  console.log('PASS 无异常、外部请求和布局外溢，截图',shots,'张')
 }catch(e){
  if(p&&!local&&!p.isClosed()){
   if(out)await p.screenshot({path:path.join(out,'failure.png')}).catch(()=>{})
   console.log('ERRORS',errors,'LAYOUT',layout.slice(0,18))
  }
  console.error(e)
  process.exitCode=1
 }finally{
  if(browser)await browser.close()
  await stop()
  fs.rmSync(temp,{recursive:true,force:true})
 }
})()
