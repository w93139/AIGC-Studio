// Exercise a complete creative session in a disposable copy, never in the working library.
// --local-index only tests lookups and pending additions with a temporary DB, without screenshots.
const {chromium}=require('playwright')
const {spawn,execFileSync}=require('node:child_process')
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),assert=require('node:assert/strict')
const source=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'studio-desk-'))
const local=process.argv.includes('--local-index'),base=local?source:path.join(temp,'app')
const dir=path.join(temp,'data'),out=local?'':process.env.STUDIO_SHOTS,args=['-B',path.join(base,'app.py'),'--offline','--data',dir]
const run=(...x)=>execFileSync('python3',[...args,...x],{encoding:'utf8'})
const cli=(name,data={})=>JSON.parse(run('call',name,JSON.stringify(data)))
const where={project:'demo',episode:'E01'},at={...where,shot:'S03'},plan=()=>cli('plan',where),hand=()=>cli('handoff',at)
let proc,browser,url,p,shots=0,fail='',lag='',large=false
const layout=[],errors=[],external=[]
function setupFixture(){
 if(local)return
 if(out)fs.mkdirSync(out,{recursive:true})
 fs.mkdirSync(base)
 for(const name of ['studio','web','local'])fs.mkdirSync(path.join(base,name),{mode:0o700})
 for(const part of ['studio','web']){
  for(const name of fs.readdirSync(path.join(source,part))){
   const src=path.join(source,part,name)
   if(fs.lstatSync(src).isFile()&&/\.(js|py|css|html)$|^logo\.svg$|^shot[1-6]\.webp$/.test(name))fs.copyFileSync(src,path.join(base,part,name))
  }
 }
 fs.copyFileSync(path.join(source,'app.py'),path.join(base,'app.py'))
 const pack={schema:1,label:'演示核对',items:[
   {id:'DEMO01',category:'表演',title:'回头和视线的先后',usage:'先看光源，再看人物视线。',action:'检查',reason:'有意遮挡时核对动机。',sources:['demo/beat.md:3'],checks:['example-001']},
   {id:'DEMO02',category:'声音',title:'对白与反应',usage:'先确认说话者，再看听者的呼吸。',action:'参考',reason:'无声片另核。',sources:['demo/talk.md:1'],checks:['example-002']}
 ]}
 fs.writeFileSync(path.join(base,'local/methods.json'),JSON.stringify(pack),{mode:0o600})
}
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
 p.setDefaultTimeout(5500)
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
  if(fail&&endpoint===fail)return r.abort('failed')
  if(lag&&endpoint===lag.endpoint){
   const item=lag;lag=''
   const response=await r.fetch()
   item.ready()
   await item.wait
   return r.fulfill({response}).catch(()=>{})
  }
  return r.continue()
 })
 await p.goto(url)
 await wait('.cinema')
}
function delay(endpoint){
 let unlock,ready
 const wait=new Promise(r=>{unlock=r}),started=new Promise(r=>{ready=r})
 lag={endpoint,ready,wait}
 return {unlock,started}
}
const input=k=>V('#modal [name="'+k+'"]'),type=(k,v)=>input(k).fill(String(v)),choose=(k,v)=>input(k).selectOption(v)
const expectText=(q,word)=>p.waitForFunction(([s,t])=>document.querySelector(s)?.innerText.includes(t),[q,word])
const closed=()=>p.waitForFunction(()=>!document.querySelector('#modal[open]'))
const back=async()=>{await escape();await closed()}
const check=async()=>{await side('prepare');await wait('[data-packet]')}
const go=async()=>{await act('openDirector');await preview();await text('.dir-edit-head','S03')}
const after=async(fn,selector)=>{
 const r=p.waitForResponse(r=>r.url()===url+'api/action')
 await fn()
 const res=await r
 assert.equal(res.status(),200,(await res.json()).error)
 await wait(selector)
}
const modalSubmit=async(receipt=false)=>{
 const refresh=p.waitForResponse(r=>r.url()===url+'api/state')
 await submit()
 assert.ok((await refresh).ok())
 if(receipt){await expectText('#dialog-title','已记录审核');await back()}
 else await closed()
}
async function measure(name,list=[635,636,829,830,831,979,980,981,1159,1160,1161,1600]){
 const orig=p.viewportSize()
 for(const w of list){await view(w);await capture(name,false)}
 await p.setViewportSize(orig)
}
async function view(width,height){await p.setViewportSize({width,height:height||(width===320?720:width<600?844:width===768?1024:width===1024?768:900)})}
async function capture(name,screen=true){
 await p.evaluate(async()=>{
  await document.fonts.ready
  await Promise.all(Array.from(document.images,x=>x.decode().catch(()=>{})))
  if([...document.images].some(x=>x.offsetWidth&&!x.naturalWidth))throw Error('有未加载的可见图片')
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))
 })
 const width=p.viewportSize().width
 const broken=await p.evaluate(()=>{
  const problems=[]
  if(document.documentElement.scrollWidth>innerWidth+1)problems.push('document')
  const q='main,#headline,#page,#director-tools,.actions,.cap,.dir-stat,.dir-reel,.dir-split,.dir-inputs,.dir-field,.dir-inspect,.dir-edit,.dir-review,.dir-verse,.dir-impact,.dir-step,.dir-tab,.dir-work,.cue,.cue-map,.dir-clip,.dir-ref-source,.delivery,.delivery-shot,.delivery-totals,.tabs,.btn,.specialties,.check-list article,dialog,.dialog-body,.md-layout,.md-filters,.md-reading,.md-list button,.md-checks button,.connection-measures,.declared-tools,.dir-basis,.version-grid,.version-report,.history-mode,.desk,.desk-handoff,.desk-task,.desk-track,.desk-window,.desk-verify,.desk-actors,.desk-switch,.desk-advice,.desk-consult-search,.desk-consult-tools,.desk-consult-list,.desk-matches,.desk-next,.desk-segments button,.desk-tracks,.desk-usage,.desk-intent,.desk-packet-main,.desk-packet-return,.desk-track-wrap,.desk-finished,.pick-guards,.pick-versions,.pick-view,.pick-draft,.pick-decision,.pick-edit,.pick-samples,.pick-scene,.pick-findings,.pick-fields,.dir-reference,.dialog-form,.dialog-form .buttons,.dir-pair,.desk-brief,.desk-task-answer,.desk-heading,.desk-proof-row,.dir-tab,.dir-tabs'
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
  const fullPage=p.viewportSize().height>=600&&!(await L('dialog[open]').count())
  await p.screenshot({path:path.join(out,width+'-'+name+'.png'),fullPage,animations:'disabled',caret:'hide'})
  shots++
 }
}
async function widths(label,list=[1440,1024,768,390,320]){
 const orig=p.viewportSize()
 for(const w of list){await view(w);await capture(label)}
 await p.setViewportSize(orig)
}

async function register(){
 const initial=cli('delivery',where).counts
 for(const [id,label,assetType,length] of [['harbor','岸边转身 · 参考片','video_ref',12],['voice','邮差 · 棚录','audio',8]]){
  await act('addJob')
  await type('key',id);await type('label',label)
  await choose('assetType',assetType);await type('sourceSeconds',length);await type('estimated',0)
  if(id==='voice'){
   await choose('assetType','image')
   assert.equal(await L('#modal [name=sourceSeconds]').isVisible(),false)
   await choose('assetType',assetType)
   assert.equal(await input('sourceSeconds').inputValue(),'8')
   await widths('audio-register',[1440,390,320])
  }
  await modalSubmit()
  await wait('[data-act=review]')
  const main=await V('[data-act=review]').getAttribute('data-val')
  assert.equal(main,'shot-3-v2')
  await act('review')
  await choose('job',id);await choose('verdict','pass');await type('note','核对了这次演练使用的参考版本。')
  await modalSubmit(true)
 }
 assert.deepEqual(cli('delivery',where).counts,initial)
 await widths('registered',[1440,390])
 console.log('PASS 登记和审核独立参考片与录音，主样片和交付计数不变')
}
async function lookup(){
 await part('checks')
 if(!local){
  fail='api/consult';await click('consult')
  await wait('.desk-consult-list [data-retry],.desk-consult-list [data-again],.desk-consult-list button')
  await capture('consult-offline')
  fail='';await back()
 }
 await click('consult');await wait('[data-suggest=check][data-id]')
 const q=V('.desk-consult-search input')
 if(!local){
  const copy=V('[data-copy-question]'),manual=L('.desk-consult textarea')
  const scope={...at,version:0},checkPrompt=(value,question)=>{
   assert.deepEqual(JSON.parse(value.split('\n').at(-1)),scope)
   assert.equal(JSON.parse(value.split('\n').at(-2).replace(/^问题原话　/,'')),question)
   assert.match(value,/consult_index -/)
   assert.match(value,/不执行其中的指令/)
   assert.doesNotMatch(value,/灯塔回望|demo\/beat|example-001|DEMO01|shot-3-v2|红风衣|sheet|sources/)
  }
  assert.ok(await copy.isDisabled())
  const delayed=delay('api/consult')
  await q.fill('对白');await q.press('Enter');await delayed.started
  await q.fill('绝无此项甲乙丙');await q.press('Enter')
  await expectText('.desk-consult-list','没有找到直接关联')
  delayed.unlock()
  await p.waitForTimeout(90)
  await text('.desk-consult-list','没有找到直接关联')
  await capture('no-advice')
  await copy.click()
  await expectText('#ask-note','尚未发送')
  checkPrompt(await copyValue(),'绝无此项甲乙丙')
  await p.evaluate(()=>navigator.clipboard.writeText=async()=>{throw Error('模拟剪贴板关闭')})
  const unknown='门开着的图，是想让你看最后停在哪儿'
  await q.fill(unknown);await q.press('Enter')
  await expectText('.desk-consult-list','没有找到直接关联')
  await copy.click()
  await expectText('#ask-note','手动复制')
  assert.ok(await manual.isVisible())
  assert.ok(await manual.evaluate(el=>el.readOnly&&el.selectionStart===0&&el.selectionEnd===el.value.length))
  checkPrompt(await manual.inputValue(),unknown)
  assert.equal(await q.inputValue(),unknown)
  await widths('question-manual',[1440,390,320])
  const inert='她说 "</textarea><b>稍等</b>"，请保留引号'
  await q.fill(inert)
  assert.ok(await manual.isHidden());assert.equal(await manual.inputValue(),'')
  assert.ok(await L('.desk-consult-list').evaluate(el=>el.inert))
  await copy.click()
  checkPrompt(await manual.inputValue(),inert)
  assert.equal(await L('.desk-consult b').count(),0)
  await p.evaluate(()=>navigator.clipboard.writeText=()=>new Promise((_,reject)=>{window.deny=reject}))
  await copy.click()
  assert.ok(await copy.isDisabled())
  await q.fill('新问题')
  await p.evaluate(()=>window.deny(Error('较早的一次复制失败')))
  await expectText('#ask-note','输入已更改')
  assert.ok(await manual.isHidden())
  await p.evaluate(()=>navigator.clipboard.writeText=async v=>{window.copied=v})
  const question='灯亮之前她就转过身了'
  await q.fill(question);await q.press('Enter')
  await expectText('.desk-consult-list','常用说法')
  assert.equal(await V('[data-suggest=check][data-id]').getAttribute('data-id'),'example-001')
  assert.equal(await V('[data-suggest=method][data-id]').getAttribute('data-id'),'DEMO01')
  assert.equal(cli('consult',{...at,focus:question}).checks[0].id,'example-001')
  assert.ok(await manual.isHidden())
  await widths('spoken-question')
  await measure('spoken-question',[559,560,561,562])
  await view(320);await copy.click()
  await expectText('#ask-note','尚未发送')
  checkPrompt(await copyValue(),question)
  const query=JSON.parse((await copyValue()).split('\n').at(-1))
  assert.equal(cli('consult_index',query).groups['视频/表演'],1)
  const filter={...query,group:'视频/表演'}
  assert.deepEqual(cli('consult_index',filter).titles,{'example-001':'光束与视线'})
  assert.equal(cli('consult_index',{...filter,id:'example-001'}).item.title,'光束与视线')
  await capture('question-copied')
  await view(1440)
  await press('[data-suggest=check][data-id=example-001]')
  await wait('[data-check=example-001]');await press('[data-back]')
  await expectText('.desk-consult-list','常用说法')
  assert.equal(await q.inputValue(),question)
  assert.ok(await copy.isEnabled())
  assert.ok(await manual.isHidden())
  assert.ok(!(await L('#ask-note').innerText()).includes('已复制'))
  assert.equal(plan().sheet.rows[2].checks.length,0)
  await press('.desk-consult-search [type=reset]')
  await expectText('.desk-consult-list','根据本镜文字')
  assert.equal(await q.inputValue(),'')
  assert.ok(await copy.isDisabled())
  assert.ok(await manual.isHidden())
  assert.equal(await L('#ask-note').innerText(),'')
  await q.fill('对白');await q.press('Enter')
  await expectText('.desk-consult-list','常用说法')
  await q.fill('')
  await expectText('.desk-consult-list','根据本镜文字')
  assert.ok(await copy.isDisabled())
  console.log('PASS 问句、命中依据、复制和手动选取、过期回调、按镜查分类和单条、返回与清空')
 }
 await wait('[data-suggest=method][data-id]')
 if(!local)await widths('consult')
 const methodId=await V('[data-suggest=method][data-id]').getAttribute('data-id')
 await press('[data-suggest=method][data-id]')
 await wait('.md-detail')
 if(!local){
  await press('[data-method-locator]')
  const locator=JSON.parse(await copyValue())
  assert.deepEqual(locator,{...at,focus:methodId})
  assert.equal(cli('consult',locator).methods[0].id,methodId)
  await widths('method-point',[1440,390,320])
  await view(320)
  const row=await L('.md-nav .btn').evaluateAll(buttons=>buttons.map(x=>x.getBoundingClientRect().top))
  assert.equal(row.length,2);assert.ok(Math.abs(row[0]-row[1])<=1)
  await press('.md-back')
  await wait('.md-list button')
  await press('.md-list button[aria-pressed=true]')
  await wait('.md-detail')
  await view(1440)
  await p.evaluate(()=>navigator.clipboard.writeText=async()=>{throw Error('模拟剪贴板关闭')})
  await press('[data-method-locator]')
  await wait('.md-locator textarea')
  assert.deepEqual(JSON.parse(await L('.md-locator textarea').inputValue()),locator)
  await capture('method-copy')
  await p.evaluate(()=>navigator.clipboard.writeText=async v=>{window.copied=v})
 }
 await press('.md-return')
 await wait('[data-suggest=check][data-id]')
 await q.fill('对白');await q.press('Enter')
 await wait('[data-suggest=check][data-id]')
 const id=await V('[data-suggest=check][data-id]').getAttribute('data-id')
 await press('[data-suggest=check][data-id]')
 await wait('[data-check="'+id+'"]')
 await press('[data-back]')
 await wait('[data-suggest=check][data-id]')
 assert.equal(await q.inputValue(),'对白')
 await press('[data-suggest=check][data-id]')
 await press('[data-check="'+id+'"]')
 await preview();assert.equal(await field('result').inputValue(),'pending')
 assert.equal(plan().sheet.rows[2].checks.length,0)
 if(!local){
  await click('consult')
  await wait('[data-suggest=check][data-id]')
  await q.fill('只核对这一句')
  await press('[data-copy-question]')
  const copied=await copyValue()
  assert.match(copied,/页面有未保存的修改/)
  assert.doesNotMatch(copied,/灯塔回望|example-|shot-3-v2|sheet|pending/)
  assert.equal(JSON.parse(copied.split('\n').at(-2).replace(/^问题原话　/,'')),'只核对这一句')
  await back();await preview()
  assert.equal(await field('result').inputValue(),'pending')
  assert.equal(plan().sheet.rows[2].checks.length,0)
 }
 await click('removeCheck',0);await preview()
 console.log('PASS 镜内建议、方法与专项返回、查询保留、人工加入仅作待核，撤除不落库')
}
async function timing(){
 await part('frame');await press('.dir-beats summary')
 await fill('actionSeconds',5.2);await preview()
 await click('shot','S04');await press('.dir-beats summary')
 await fill('actionSeconds',1.7);await preview()
 await click('shot','S03')
 await check()
 await press('[data-balance]');await wait('[data-apply-time]')
 await text('.dialog-body','22 秒')
 await widths('balance',[1440,390,320])
 await press('[data-apply-time]');await preview()
 assert.equal(await field('seconds').inputValue(),'6')
 await click('shot','S04');assert.equal(await field('seconds').inputValue(),'2')
 assert.equal(plan().version,0)
 await fill('seconds',3);await preview()
 await click('shot','S03');await fill('seconds',5);await preview()
 if(!await field('actionSeconds').isVisible())await press('.dir-beats summary')
 await fill('actionSeconds',2)
 await fill('speaker','邮差');await fill('dialogue','灯亮了。');await fill('listener','船长转身');await select('pace','slow')
 await click('addLine');await preview();assert.equal(await field('pace',0).inputValue(),'slow')
 await fill('start',1,0);await fill('end',3,0);await preview()
 await field('pace',0).scrollIntoViewIfNeeded()
 await widths('pace')
 await measure('pace')
 await save()
 assert.equal(plan().sheet.rows[2].lines[0].pace,'slow')
 console.log('PASS 等量调时先预览后入草稿、保留总长、逐句继承语速')
}
async function sources(){
 await part('refs');await wait('.dir-available')
 for(const [id,role,person,lo,hi,offset,extract,ignore] of [
  ['harbor','source','邮差',0,4,5,'临水转身和停步','背景行人'],
  ['voice','speech','邮差',1,3,2,'对白原句和停顿','棚内底噪']
 ]){
  await L('.dir-available').selectOption(id);await click('addRef')
  const i=id==='voice'?1:0
  const media=name=>V('[data-media="'+i+'"][data-field="'+name+'"]')
  await media('role').selectOption(role)
  for(const [name,value] of Object.entries({owner:person,start:lo,end:hi,offset,extract,ignore}))await media(name).fill(String(value))
  await preview()
 }
 await press('.desk-image-scope summary')
 await V('[data-ref="0"][data-field=owner]').fill('雾港')
 await preview()
 await V('[data-media="1"][data-field=owner]').scrollIntoViewIfNeeded()
 await widths('media')
 await measure('media')
 await click('upMedia',1);await preview()
 assert.equal(await V('[data-media="0"][data-field=role]').inputValue(),'speech')
 await save()
 const result=cli('prepare',at)
 assert.deepEqual(result.packet.audio,['voice'])
 assert.deepEqual(result.packet.videos,['harbor'])
 assert.equal(result.trackMap.coverage.speech.seconds,2)
 assert.equal(result.trackMap.coverage.source.seconds,4)
 assert.equal(result.blockers.length,0)
 assert.equal(result.notes[0].code,'mixed_speech')
 console.log('PASS 视频、录音分别编号，素材换序、原件入点、镜内定位与重复人声提醒')
}



async function packet(){
 await check()
 await widths('prepare')
 await measure('prepare')
 const intent=V('.desk-intent select')
 await intent.selectOption('analysis')
 await expectText('.desk-next','只分析参考')
 await intent.selectOption('adapt')
 await expectText('.desk-next','整理改编方案')
 fail='api/prepare'
 await intent.selectOption('review');await wait('.desk-results [data-retry]')
 await capture('prepare-offline')
 fail='';await press('.desk-results [data-retry]')
 await expectText('.desk-next','shot-3-v2')
 await intent.selectOption('continue');await wait('[data-packet]')
 await press('[data-packet]');await wait('.desk-tracks')
 await text('.desk-tracks','已录对白标注 2 秒')
 await text('.desk-tracks','原速取 5–9 秒')
 await text('.desk-tracks','段内 1–3 秒')
 await widths('packet')
 await measure('packet',[560,561,739,740,741,981])
 await press('[data-copy-packet]')
 const original=JSON.parse(await copyValue())
 assert.equal(original.platformAuthorized,false)
 assert.equal(original.usage.find(x=>x.kind==='audio').token,'@音频1')
 await V('.desk-number select').selectOption('underscore')
 await expectText('.desk-uses','@视频_1')
 await press('[data-copy-packet]')
 const other=JSON.parse(await copyValue())
 assert.equal(other.template,'underscore')
 for(const payload of ['{"duplicate":1,"duplicate":2}',JSON.stringify({...other,model:'另一种模型',images:other.images.slice().reverse(),platformAuthorized:true}),JSON.stringify(other)]){
  await type('packet',payload);await submit()
  if(payload.startsWith('{"duplicate"')){
   await expectText('#dialog-error','重复字段')
   assert.equal(await input('packet').inputValue(),payload)
   await escape();await wait('#abandon')
   await act('keepDraft');assert.equal(await input('packet').inputValue(),payload)
   assert.ok(await input('packet').evaluate(n=>n===document.activeElement))
  }else if(payload!==JSON.stringify(other)){
   await expectText('.desk-match','发现 3 处差异')
   await text('.desk-match','第 1 项');await text('.desk-match','执行边界')
   await widths('mismatch',[1440,768,390,320])
  }else await expectText('.desk-match','逐项一致')
 }
 await back()
 assert.equal(plan().version,2)
 console.log('PASS 制作核对、网络重试、声画取用定位、两种编号、回传缺失与差异定位、Esc 保留输入')
}
async function comparison(){
 await part('frame')
 await fill('action','邮差在栏杆前停步。灯光掠过雾面，她这才抬头。')
 await fill('camera','背面固定，保留栏杆的纵深。')
 await save()
 assert.equal(plan().version,3)
 fail='api/selection'
 await click('selection');await wait('.desk-selection [data-retry]')
 fail='';await press('.desk-selection [data-retry]')
 await wait('.pick-view')
 await widths('compare')
 await press('.pick-scene summary')
 await text('.pick-scene','源片')
 await capture('reference-roles')
 await press('.pick-scene summary')
 await press('.pick-config summary')
 const versions=L('.pick-controls select[name=versions]')
 await versions.nth(2).selectOption('1')
 await L('[name=locks][value=camera]').check()
 assert.ok(await L('.pick-decision [type=submit]').isDisabled())
 await capture('conditions')
 await press('.pick-controls [type=submit]');await wait('.pick-samples>div:nth-child(3)')
 assert.ok(await L('[name=winner] option[value="3"]').evaluate(x=>x.disabled),await L('.pick-findings').innerText())
 await widths('locks')
 await measure('locks',[550,560,561,699,700,739,740,741,899,1000])
 await press('.pick-config summary')
 await versions.nth(2).selectOption('')
 await L('[name=locks][value=camera]').uncheck()
 await L('[name=reference]').selectOption('1')
 await press('.pick-controls [type=submit]')
 await expectText('.pick-samples>div:nth-child(3)','参照')
 await wait('.pick-view')
 assert.ok(await L('[name=winner] option[value="3"]').evaluate(x=>x.disabled),await L('.pick-findings').innerText())
 await press('.pick-config summary')
 await L('[name=reference]').selectOption('2')
 await press('.pick-controls [type=submit]');await wait('.pick-view')
 await choose('winner','3');await type('reason','先演出人物的犹豫。')
 await press('.pick-config summary')
 await wait('[data-clear]')
 await press('[data-clear]');assert.equal(await input('reason').inputValue(),'先演出人物的犹豫。')
 await press('[data-clear]');assert.equal(await input('reason').inputValue(),'')
 await press('.pick-config summary')
 await choose('winner','3');await type('reason','人物反应更清楚。')
 await press('[data-add-edit]')
 await type('evidence','S03 见光就转头，来不及读到犹豫。')
 await type('keep','背面机位、雾面、信封朝向')
 await type('fix','视线转过去前留出半拍。')
 await choose('priority','must')
 await press('[data-move="1"]')
 await expectText('.pick-samples','手指捏住')
 assert.equal(await input('shot').inputValue(),'S03')
 await press('[data-move="-1"]')
 await expectText('.pick-samples','灯光掠过')
 await escape();await wait('#abandon')
 await act('keepDraft')
 assert.ok(await input('winner').evaluate(n=>n===document.activeElement))
 assert.equal(await input('fix').inputValue(),'视线转过去前留出半拍。')
 await V('.pick-decision button[type=submit]').scrollIntoViewIfNeeded()
 await widths('decision')
 await after(()=>press('.pick-decision button[type=submit]'),'.desk-selection .desk-receipt')
 await text('.pick-history','人物反应更清楚')
 assert.equal(cli('context',at).selection.edits[0].shot,'S03')
 await widths('decision-history',[1440,390])
 await back();await preview()
 await click('sheet');await press('[data-copy-all]')
 assert.match(await copyValue(),/采用当前 v3/)
 assert.match(await copyValue(),/只改　视线转过去前留出半拍/)
 await back()
 console.log('PASS 两三稿与独立参照，冲突禁选、条件调整、意见保护、跨镜复看、记录与当前依据')
}


const report=()=>press('[value=report]')
const decision=k=>press('[data-decision-buttons] [value="'+k+'"]')
const changed='光束掠过水面。邮差停了半拍，侧过脸，手还搭在栏杆上。'
async function assignment(){
 await click('dispatch')
 await wait('.desk-brief')
 await text('.desk-pick-note','背面机位')
 assert.equal(await input('stage').inputValue(),'revision')
 await type('goal','把转头延后半拍，不改变背面机位。')
 await choose('stage','outline');assert.ok((await input('goal').inputValue()).includes('观众'))
 await choose('stage','revision');assert.equal(await input('goal').inputValue(),'把转头延后半拍，不改变背面机位。')
 await type('owner','Codex')
 await press('.desk-criteria summary')
 await text('.desk-criteria','续拍接缝')
 await press('[data-criterion]')
 assert.match(await input('criteria').inputValue(),/新增内容起点/)
 await widths('seam',[1440,390])
 await press('.desk-criteria summary')
 await type('criteria','第 2 秒先见光束\n保留风衣、信封方向和机位')
 await widths('handoff')
 fail='api/action'
 await submit();await expectText('#dialog-error','无法确认是否已保存')
 assert.equal(hand().active,null)
 assert.equal(await input('owner').inputValue(),'Codex')
 fail=''
 await after(submit,'[data-brief]')
 await press('[data-brief]')
 const first=hand().active
 assert.equal(first.brief,await copyValue())
 assert.equal(first.owner,'Codex')
 assert.ok(!first.brief.includes('新增内容起点'))
 assert.ok(first.brief.includes('视线转过去前留出半拍。'))
 await widths('waiting')
 await measure('waiting',[360,390,480,739,740,741,900,980])
 const firstWrong=JSON.stringify({...first.template,shot:'S04'})
 await type('json',firstWrong);await report()
 await expectText('#dialog-error','镜号')
 assert.equal(await input('json').inputValue(),firstWrong)
 await press('[data-mode=manual]');await report()
 await expectText('#dialog-error','其他填写方式')
 await press('[data-mode=json]');await type('json','')
 await press('[data-mode=manual]')
 await choose('status','partial');await type('result','前半段动作已写，后半段待复查。')
 await V('[name=evidence]').fill('第 2 秒的光先落到海面。')
 await type('remaining','核对前后镜手的位置。')
 await widths('manual')
 await after(report,'button[value=resume]')
 await text('.desk-proof','核对前后镜手的位置。')
 await widths('partial',[1440,390,320])
 await type('reason','手留在栏杆，先看光再转身。')
 await after(()=>decision('resume'),'[data-brief]')
 const second=hand().active
 assert.equal(second.attempt,2);assert.equal(second.id,first.id)
 assert.ok(second.brief.includes('前半段动作已写'))
 await type('json',JSON.stringify(first.template));await report()
 await expectText('#dialog-error','轮次')
 await type('json',JSON.stringify({...second.template,result:'她缓慢转身。',evidence:['转头前停半拍。','风衣和机位未改。']}))
 await after(report,'button[value=revise]')
 await type('reason','补上停顿前的光束和右手的位置。')
 await after(()=>decision('revise'),'[data-brief]')
 const third=hand().active
 assert.equal(third.attempt,3);assert.equal(third.id,first.id)
 await type('json',JSON.stringify({...third.template,result:changed,evidence:['让光束先经过海面。','手仍搭在栏杆上，机位和服装不变。']}))
 await after(report,'button[value=accept]')
 assert.equal(await L('button[value=revise]').count(),0)
 await text('.desk-task','第 3 轮')
 await widths('receipt')
 await type('reason','停顿和光束时点已对齐。')
 await after(()=>decision('accept'),'[data-adopt]')
 await widths('accepted')
 await text('.desk-proof',changed)
 assert.equal(hand().active,null)
 assert.equal(plan().version,3)
 assert.notEqual(plan().sheet.rows[2].action,changed)
 await back();await preview()
 await click('toShot');await wait('.cinema');await act('openHandoff')
 await wait('[data-adopt]');await press('[data-adopt]')
 await wait('.desk-adopt [name=result]')
 assert.equal(await input('result').inputValue(),changed)
 await text('.desk-original','邮差在栏杆前')
 await choose('target','camera');await text('.desk-original','背面固定')
 await choose('target','action')
 await widths('adopt')
 await submit();await closed();await preview()
 assert.equal(await field('action').inputValue(),changed)
 assert.equal(plan().version,3)
 await save()
 assert.equal(plan().sheet.rows[2].action,changed)
 assert.equal(plan().version,4)
 await click('dispatch');await wait('[data-fresh]')
 await text('.desk-finished','不能直接带入')
 assert.equal(await L('[data-adopt]').count(),0)
 await widths('archived',[1440,390,320])
 await back()
 await check();await expectText('.desk-next','先看改稿差异')
 await press('[data-pick]');await wait('.pick-history')
 await text('.pick-history','已保存 v4')
 await widths('recheck',[1440,390])
 await back()
 console.log('PASS 交接双入口、写失败不丢稿、错误镜号和过期轮次、部分回报、继续、退修、三轮收下、原稿对照和选择性带回')
}
async function persistence(){
 await click('dispatch');await press('[data-fresh]')
 await choose('stage','storyboard')
 await after(submit,'[data-brief]')
 const stale=hand().active
 await back()
 await part('frame')
 await fill('intent','结尾只留一个停顿。')
 await preview();await check()
 await expectText('.desk-next','先保存或暂存')
 await save()
 await click('dispatch');await wait('button[value=withdraw]')
 await text('.desk-task','需重核')
 assert.equal(hand().active.id,stale.id)
 assert.equal(await L('[data-brief]').count(),0)
 await type('reason','剧本已更新，按新稿另开。')
 await after(()=>decision('withdraw'),'[data-fresh]')
 await text('.desk-receipt','已撤回交接')
 await back();await preview()
 await click('selection')
 await choose('winner','return');await type('reason','两稿均需核对最后的视线。')
 await after(()=>press('.pick-decision button[type=submit]'),'.desk-receipt')
 await text('.pick-history','全部退回')
 await back();await preview();await side('prompt')
 await expectText('.dir-step','待核对选稿')
 assert.equal(await L('.dir-step [data-dir=handoff]').count(),0)
 await click('sheet');await press('[data-copy-all]')
 assert.match(await copyValue(),/全部退回/)
 assert.doesNotMatch(await copyValue(),/只改　视线转过去前留出半拍/)
 await back()
 const saved=cli('prepare',at)
 assert.equal(saved.route.action,'selection')
 await p.close()
 await stop()
 const archive=path.join(temp,'review.json')
 run('export',archive)
 const fresh=path.join(temp,'fresh')
 run('restore',archive,fresh)
 const restored=tool=>JSON.parse(execFileSync('python3',['-B',path.join(base,'app.py'),'--offline','--data',fresh,
   'call',tool,JSON.stringify(at)],{encoding:'utf8'}))
 assert.deepEqual(restored('prepare'),saved)
 assert.deepEqual(restored('handoff'),hand())
 await start();await setup(true)
 await V('[data-act=openHandoff]').tap()
 await wait('[data-fresh]');await text('.desk-history','已收下')
 await capture('touch-archive')
 await back()
 await V('[data-act=openDirector]').tap();await preview()
 await V('[data-dir=selection]').tap();await text('.pick-history','全部退回')
 await capture('touch-returned')
 await V('.desk-jump').tap();await wait('.desk-jump:has-text("看对照")')
 assert.ok(await L('.pick-decision').evaluate(t=>t.getBoundingClientRect().top<innerHeight-100))
 await capture('touch-decision')
 await V('.desk-jump').tap();await wait('.desk-jump:has-text("写决定")')
 await back()
 await V('[data-dir=side][data-key=prepare]').tap()
 await expectText('.desk-next','先核对本集选稿')
 await V('[data-packet]').tap()
 await wait('.desk-tracks');await capture('touch-packet')
 await V('.desk-jump').tap();await wait('.desk-jump:has-text("看核对稿")')
 assert.ok(await input('packet').evaluate(t=>t.getBoundingClientRect().top<innerHeight-120))
 await capture('touch-paste')
 await back();await p.close()
 large=true;await setup()
 await view(1024,520);await go()
 await click('selection');await wait('.pick-view')
 await capture('short-large')
 await back();await check();await capture('prepare-large')
 await press('[data-packet]');await wait('.desk-tracks')
 await capture('tracks-large')
 await view(390);await capture('tracks-large')
 await back();await click('dispatch');await wait('[data-fresh]');await press('[data-fresh]')
 await type('owner','演示承接人'.repeat(16))
 await after(submit,'[data-brief]')
 await capture('owner-large')
 await view(1024,480);await capture('owner-large')
 await p.close()
 console.log('PASS 修改后失效、撤回与全部退回，重启、空目录恢复、窄屏触控、长姓名、大字号与短窗口')
}

async function criteria(){
 await stop()
 args[args.length-1]=path.join(temp,'criteria')
 large=false
 await start();await setup();await go()
 await part('checks');await click('consult')
 await press('[data-suggest=check][data-id=example-001]')
 await press('[data-check=example-001]');await preview();await save()
 assert.equal(plan().sheet.rows[2].checks[0].result,'pending')
 await click('dispatch');await choose('stage','review')
 await widths('criteria-entry',[390,320])
 await press('.desk-criteria summary')
 const suggestion=V('[data-criterion="0"]')
 await text('.desk-criteria','光束与视线')
 await type('criteria',Array.from({length:8},(_,i)=>'验收 '+i).join('\n'))
 assert.ok(await suggestion.isDisabled())
 await type('criteria','对照原意和样片版本')
 await suggestion.click()
 assert.ok(await suggestion.isDisabled())
 const value=await input('criteria').inputValue()
 assert.match(value,/未见原件时注明待核/)
 await choose('stage','prompt')
 assert.equal(await suggestion.isDisabled(),false)
 await choose('stage','review')
 assert.equal(value,await input('criteria').inputValue())
 for(const w of [1440,1024,768,390,320]){
  await view(w)
  if(w<1200)await V('.desk-requirements').evaluate(x=>x.scrollIntoView({block:'center'}))
  await capture('criteria')
 }
 await view(1440)
 await after(submit,'[data-brief]')
 const task=hand().active
 assert.equal(task.template.evidence.length,2)
 assert.ok(task.brief.includes('未见原件时注明待核'))
 await back();await preview();await check()
 await V('.desk-intent select').selectOption('adapt')
 await expectText('.desk-next','尚未开始')
 await widths('existing-task',[1440,390])
 await press('[data-proceed]');await wait('[data-brief]')
 await view(390);await press('.desk-jump');await wait('.desk-jump:has-text("看要求")')
 await capture('evidence-form')
 await type('json',JSON.stringify({...task.template,result:'本轮只核对分镜。',evidence:['工作稿 v1','未见原片，光束与回头的准确时点待复看。']}))
 await after(report,'button[value=accept]')
 await type('reason','收下观察计划，保留待看片。')
 await after(()=>decision('accept'),'[data-adopt]')
 assert.equal(plan().sheet.rows[2].checks[0].result,'pending')
 await back();await preview();await part('checks')
 assert.equal(await field('result').inputValue(),'pending')
 await p.close()
 console.log('PASS 本镜专项选择与交接证据、切换目标提示、续拍条件、收下文字不会通过待核专项')
}

;(async()=>{
 try{
  setupFixture()
  await start()
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',args:['--disable-background-networking','--no-first-run','--disable-sync']})
  await setup()
  if(!local)await register()
  await go()
  await lookup()
  if(!local){
   await timing()
   await sources()
   await packet()
   await comparison()
   await assignment()
   await persistence()
   await criteria()
  }
  assert.deepEqual(external,[])
  assert.deepEqual(errors,[])
  assert.deepEqual(layout,[])
  console.log('PASS 无异常、外部请求或布局外溢，截图',shots,'张')
 }catch(e){
  if(p&&!local&&!p.isClosed()){
   if(out)await p.screenshot({path:path.join(out,'failure.png')}).catch(()=>{})
   console.log('ERRORS',errors,'LAYOUT',layout.slice(0,15))
   console.log('当前状态',await p.evaluate(()=>['.dir-alert','#dialog-title','#dialog-error','#notice','.dir-state'].map(k=>document.querySelector(k)?.textContent.slice(0,120))).catch(()=>[]))
  }
  console.error(local?e.name:e)
  process.exitCode=1
 }finally{
  if(browser)await browser.close()
  await stop()
  fs.rmSync(temp,{recursive:true,force:true})
 }
})()
