// Browser acceptance with synthetic data. No task, media or network service is needed.
// STUDIO_SHOTS may point to a private directory outside the application for PNGs.
const {chromium}=require('playwright')
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path'),os=require('node:os')
const {spawn}=require('node:child_process')
const app=path.resolve(__dirname,'..')
const scratch=fs.mkdtempSync(path.join(os.tmpdir(),'studio-visual-'))
const images=process.env.STUDIO_SHOTS||path.join(scratch,'inspect')
fs.mkdirSync(images,{recursive:true})
const server=spawn('python3',['-B',path.join(app,'app.py'),'--offline','--data',path.join(scratch,'local'),'serve','--port','0'],{stdio:['ignore','pipe','inherit']})
const start=new Promise((resolve,reject)=>{
 server.stdout.once('data',data=>resolve(String(data).match(/http:\/\/127\.0\.0\.1:\d+\//)[0]))
 server.once('error',reject)
 server.once('exit',code=>reject(Error('server exit '+code)))
})
const widths=[1440,1024,768,390,320]
const views='shots assets feedback experience docs memory catalog data'.split(' ')
let browser,p,url,saved=0
const errors=[],outside=[],layouts=[]
const viewport=w=>p.setViewportSize({width:w,height:w===320?720:w<600?844:w===768?1024:w===1024?768:900})
const all=s=>p.locator(s), el=s=>all(s).filter({visible:true}).first()
const click=s=>el(s).click(), act=a=>click('[data-act="'+a+'"]'), check=s=>el(s).waitFor({state:'visible'})
const button=name=>p.getByRole('button',{name,exact:true}).filter({visible:true}).first().click()
const contains=async(s,t)=>assert.ok((await el(s).innerText()).includes(t),s+' should contain '+t)
const esc=()=>p.keyboard.press('Escape')
const waitDraw=async()=>p.evaluate(async()=>{
 await document.fonts.ready
 await Promise.all([...document.images].map(img=>img.decode().catch(()=>{})))
 await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))
})
async function nav(route){
 if(!await all('#sidebar').isVisible())await act('nav')
 await click('[data-nav="'+route+'"]')
 await check('[data-view="'+route+'"]')
}
async function inspect(name,capture=true){
 await waitDraw()
 const broken=await p.evaluate(()=>{
  const list=[]
  if(document.documentElement.scrollWidth>innerWidth+1)list.push('document')
  const query='main,#page,.btn,.actions,.bar,.dialog-body,.lib-item,.panel,.lib-root,.cap,.job,.case,.record,.lib-versions,.lib-actions,.source,.status,#headline,.graph,.shot,.job-facts,.lib-service,.audit,.tabs,.budget,.lib-reader,#header,.snap-filters,.sources,dialog,.dialog-form,.lib-heading,.left,.shot-name,.strip-title,.node'
  for(const box of document.querySelectorAll(query)){
   if(!box.clientWidth)continue
   const overflow=box.scrollWidth-box.clientWidth
   if(overflow>2&&getComputedStyle(box).overflowX==='visible')list.push((box.id||box.className||box.tagName)+'+'+overflow)
  }
  const listTitle=document.querySelector('.strip-title h3'),end=document.querySelector('.strip-end')
  if(listTitle&&end&&getComputedStyle(end).position==='absolute'&&listTitle.getBoundingClientRect().right>end.getBoundingClientRect().left+1)list.push('overlap:shot heading')
  return list
 })
 const w=p.viewportSize().width
 if(broken.length)layouts.push([w,name,...broken])
 if(!capture)return
 const modal=await all('dialog[open]').count()
 await p.screenshot({path:path.join(images,w+'-'+name+'.png'),fullPage:!modal,animations:'disabled',caret:'hide'})
 saved++
}
async function widthsFor(name,chosen=widths){
 const old=p.viewportSize()
 for(const w of chosen){await viewport(w);await inspect(name)}
 await p.setViewportSize(old);await waitDraw()
}
async function submit(){
 await Promise.all([p.waitForResponse(r=>r.url()===url+'api/state'),click('#modal [type=submit]')])
 await p.waitForFunction(()=>!document.querySelector('#modal[open] form'))
}
function mockHistory(state){
 const clone=structuredClone(state.projects.find(x=>x.id==='demo'))
 const title='本机样本 · 旧版测试记录'
 Object.assign(clone,{id:'qj-offline-history',title,mode:'legacy',source:'qijing',readonly:true,spent:120.25,reserved:32,budget:null,total:120.25,available:null,sinceOpen:120.25,settled:120.25,memories:[],experiments:[],feedback:[],candidates:[],uses:[]})
 clone.episodes=[{id:'@unassigned',title:'未标剧集',shots:[{id:'@unassigned',title:'未标镜号',jobs:clone.jobs.map(x=>x.key),needs:[],reasons:[]}]}]
 state.snapshot='合成快照 · 用于只读布局检查'
 state.projects.push(clone)
 return state
}
function mockLong(state){
 const x=state.projects.find(x=>x.id==='demo')
 x.title='灯影与海上回声的另一种可能性'.repeat(5)
 x.episodes[0].title='演示用长剧集名称'.repeat(8)
 const shot=x.episodes[0].shots[2]
 shot.title='当夕阳的光线扫过栏杆与海雾'.repeat(6)
 shot.id='S-'+('1234567890'.repeat(3))
 const j=x.jobs.find(j=>j.key==='shot-3-v2')
 j.label='STORYBOARD_'.repeat(7)
 j.model='Example_Model_'.repeat(5)
 j.estimated=1000000000
 x.spent=1000000000.1234;x.reserved=12345.4567;x.budget=1000000000
 const example=x.candidates.find(item=>item.state==='pending')
 x.candidates=Array.from({length:12},(_,i)=>({...example,shot:shot.id,scene:'超长场景标题和非常具体的使用条件'.repeat(5)+i,id:'case-'+i,boundary:'A'.repeat(250)}))
 x.feedback[0].shot=shot.id
 x.feedback[0].note='低角度侧后方拍摄，注意雨衣下摆和人物视线。'.repeat(6)
 state.docs[0].title='LONGTITLE_'.repeat(8)
 state.docs[0].versions.at(-1).body='非常长的测试正文'.repeat(125)
 return state
}
async function run(){
 url=await start
 browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',args:['--disable-background-networking','--no-first-run','--disable-sync']})
 p=await browser.newPage({viewport:{width:1440,height:900},reducedMotion:'reduce',locale:'zh-CN',acceptDownloads:true,serviceWorkers:'block'})
 p.setDefaultTimeout(5000)
 p.on('pageerror',e=>errors.push(String(e)))
 let style='normal',blockLoad,blockSave,posts=0,failLoad=false,failSave=false
 await p.route('**/*',async r=>{
  const u=r.request().url()
  if(u.startsWith('blob:')||u.startsWith('data:'))return r.continue()
  if(!u.startsWith(url)){outside.push(u);return r.abort()}
  if(style==='large-type'&&u===url+'style.css'){
   const response=await r.fetch()
   return r.fulfill({response,body:(await response.text())+'\n:root{font-size:20px}'})
  }
  if(u===url+'api/state'){
   if(blockLoad)await blockLoad
   if(failLoad)return r.fulfill({status:503,json:{error:'模拟本机服务稍后可用'}})
   if(style==='reviewOrder'){
    const response=await r.fetch(),state=await response.json()
    const demo=state.projects.find(x=>x.id==='demo')
    demo.jobs.find(x=>x.key==='board-3').review=null
    demo.jobs.find(x=>x.key==='shot-3-v2').review='pass'
    return r.fulfill({response,json:state})
   }
   if(style==='history'||style==='long'){
    const response=await r.fetch(),state=await response.json()
    return r.fulfill({response,json:style==='history'?mockHistory(state):mockLong(state)})
   }
  }
  if(u===url+'api/action'){
   posts++
   if(blockSave)await blockSave
   if(failSave)return r.fulfill({status:400,json:{error:'模拟保存失败，请检查后重试'}})
  }
  return r.continue()
 })
 let unlock
 blockLoad=new Promise(res=>unlock=res)
 await p.goto(url,{waitUntil:'domcontentloaded'})
 await check('.boot')
 await inspect('loading')
 failLoad=true;blockLoad=null;unlock()
 await check('.boot-failed')
 await widthsFor('load-error',[1440,390])
 failLoad=false
 await act('refresh');await check('.shot.chosen')
 failLoad=true;await act('refresh')
 await check('#notice');await contains('.cap','灯塔回望')
 await widthsFor('refresh-error',[1440,390])
 failLoad=false;await click('#notice button');await all('#notice').waitFor({state:'hidden'})
 console.log('PASS 加载、初次失败、重试、保留上次读取结果')
 for(const view of views){
  await nav(view);await widthsFor(view)
  for(const w of [360,374,600,601,800,801,980,981,1199,1200,1728]){
   await viewport(w);await inspect('edge-'+view,false)
  }
  await viewport(1440)
 }
 console.log('PASS 已逐页截图并扫描响应断点')
 await nav('shots')
 const mediaSample={name:'offline-preview.png',mimeType:'image/png',buffer:await el('.frame img').screenshot()}
 const beforePreview=posts
 await contains('.evidence','上版意见')
 await contains('.current-version','样片 v2')
 assert.deepEqual(await all('.graph .node').evaluateAll(xs=>xs.map(x=>x.dataset.val)),['board-3','port','look'])
 await act('rail');await check('body.expanded');await inspect('wide-nav')
 await p.reload();await check('body.expanded .shot.chosen')
 await act('rail');await check('body:not(.expanded)')
 await all('#screenFile').setInputFiles(mediaSample)
 await check('.local-screen img')
 const originalPreview=await el('.local-screen img').getAttribute('src')
 assert.match(originalPreview,/^blob:/)
 await widthsFor('screen-media',[1440,390])
 await click('[data-val=history]')
 assert.equal(await el('.local-screen img').getAttribute('src'),originalPreview)
 await click('[data-val=tree]')
 await act('releaseFile')
 await check('.still img')
 assert.equal(await all('.local-screen img').count(),0)
 await all('#screenFile').setInputFiles(mediaSample)
 await check('.local-screen img')
 await click('[data-act=step][aria-label=下一镜]')
 await contains('.cap','迟来的信')
 assert.equal(await all('.local-screen img').count(),0)
 await click('[data-act=step][aria-label=下一镜]');await contains('.cap','渡轮离岸')
 assert.equal(await el('[data-act=step][aria-label=下一镜]').isDisabled(),true)
 assert.equal(await all('.current [data-act=review]').count(),0)
 await click('[data-val=versions]');await act('review')
 assert.equal(await el('[name=job]').inputValue(),'board-5')
 await esc()
 await click('.shot[data-val=S03]')
 await all('#screenFile').setInputFiles({name:'bad.png',mimeType:'image/png',buffer:Buffer.from('not an image')})
 await containsAfter('#toast','无法预览');await check('.still img')
 await all('#screenFile').setInputFiles(mediaSample)
 await check('.local-screen img')
 await nav('assets');await nav('shots');await check('.still img')
 assert.equal(await all('.local-screen img').count(),0)
 assert.equal(posts,beforePreview,'preview and navigation must not write')
 console.log('PASS 暗场选项、导航记忆、逐镜切换、上游链、在途版本限制、临时媒体释放和失败恢复')
 await el('.shot.chosen').focus()
 await p.keyboard.press('ArrowDown')
 await contains('.cap','迟来的信')
 assert.equal(await p.evaluate(()=>document.activeElement.dataset.val),'S04')
 await p.keyboard.press('ArrowUp');await contains('.cap','灯塔回望')
 await el('#filter').selectOption('待审核')
 assert.equal(await all('.shot').count(),1)
 await widthsFor('shot-filter',[1440,320])
 await act('allShots')
 await p.keyboard.press('Control+k');await check('#projsearch')
 assert.equal(await p.evaluate(()=>document.activeElement.id),'projsearch')
 await widthsFor('switch',[1440,390])
 await el('#projsearch').fill('没有这部电影')
 await inspect('project-empty')
 await act('clearProject');await esc()
 await viewport(390);await act('nav');await inspect('nav')
 assert.ok(await p.evaluate(()=>document.querySelector('.work').inert))
 await esc()
 assert.equal(await p.evaluate(()=>document.activeElement.dataset.act),'nav')
 await act('nav');await p.mouse.click(370,300)
 assert.equal(await all('body.menu').count(),0)
 await act('nav');await viewport(1440);await waitDraw()
 assert.equal(await p.evaluate(()=>document.querySelector('.work').inert),false)
 for(const a of ['newProject','cost','review','addJob','addShot','addEpisode','handoff','expand']){
  await act(a);await widthsFor(a,[1440,390,320])
  if(a==='expand'){
   await viewport(390)
   await act('zoom')
   assert.ok(await el('.picture').evaluate(e=>e.scrollWidth>e.clientWidth))
   await inspect('zoom')
   await act('zoom')
   assert.ok(await el('.picture').evaluate(e=>e.scrollWidth<=e.clientWidth+1))
   await viewport(1440)
  }
  if(a==='addJob'){
   await viewport(320);await waitDraw()
   const b=await el('#modal [type=submit]').boundingBox()
   assert.ok(b.y>=0&&b.y+b.height<=720,'submit remains visible on compact devices')
   await viewport(1440)
  }
  await esc()
 }
 await click('.links summary');await widthsFor('dependency',[1440,390])
 await click('[data-val=versions]');await widthsFor('versions',[1440,390])
 await click('.job[data-val="shot-3-v2"]');await widthsFor('version',[1440,390,320])
 await act('relatedJob');await contains('#modal','board-3');await inspect('upstream')
 await act('previousJob');await contains('#modal','shot-3-v2')
 await all('#preview').setInputFiles(mediaSample)
 await check('#media img');await widthsFor('preview',[1440,390]);await esc()
 await all('#media img').waitFor({state:'detached'})
 await click('[data-val=history]');await widthsFor('history',[1440,390]);await click('[data-val=tree]')
 await act('addShot')
 await el('#modal [name=shot]').fill('S03')
 await el('#modal [name=title]').fill('草稿仍在这里')
 await click('#modal [type=submit]');await check('#dialog-error')
 await contains('#dialog-error','已有该镜号')
 assert.equal(await all('#modal [name=title]').inputValue(),'草稿仍在这里')
 await widthsFor('field-error',[1440,390])
 await esc();await check('#abandon');await inspect('keep-draft');await act('keepDraft')
 assert.equal(await all('#modal [name=shot]').inputValue(),'S03')
 await esc();await act('leaveDraft')
 console.log('PASS 焦点、切镜、抽屉、定位、版本往返、媒体与表单失败保护')
 await nav('assets')
 await p.keyboard.press('/')
 assert.equal(await p.evaluate(()=>document.activeElement.id),'jobsearch')
 await el('#jobsearch').fill('S03 HappyWan')
 assert.equal(await all('.job').count(),2)
 await el('#assetState').selectOption('历史版')
 assert.equal(await all('.job').count(),1)
 await widthsFor('asset-filter',[1440,390])
 await el('#jobsearch').fill('NO_MATCH')
 await check('#assetList .empty')
 await widthsFor('empty-search',[1440,390,320])
 await act('clearAssets')
 assert.equal(await all('.job').count(),15)
 await nav('shots')
 style='reviewOrder'
 await el('#header [data-act=refresh]').focus()
 await p.keyboard.press('Enter')
 await p.waitForFunction(()=>!document.body.classList.contains('reading'))
 assert.equal(await p.evaluate(()=>document.activeElement.dataset.act),'refresh')
 await act('review')
 assert.equal(await el('[name=job]').inputValue(),'shot-3-v2','use most recent active version by default')
 await esc()
 await click('.node[data-val=board-3]');await click('#modal [data-act=review]')
 assert.equal(await el('[name=job]').inputValue(),'board-3','honour an explicit version')
 await esc()
 style='normal'
 await act('refresh');await p.waitForFunction(()=>!document.body.classList.contains('reading'))
 await act('review')
 await el('[name=verdict]').selectOption('pass')
 await el('[name=note]').fill('先让灯光扫过海面，再回望。')
 const before=posts
 blockSave=new Promise(res=>unlock=res)
 await click('#modal [type=submit]')
 await check('#modal form[inert]')
 await contains('#modal','保存中')
 await p.evaluate(()=>document.querySelector('#modal form').requestSubmit())
 await inspect('saving')
 assert.equal(posts,before+1)
 const done=p.waitForResponse(r=>r.url()===url+'api/state')
 blockSave=null;unlock();await done
 await check('#modal [data-act=nominate]')
 assert.equal(posts,before+1)
 await widthsFor('saved-review',[1440,390])
 await click('#modal [data-act=nominate]')
 for(const [name,value] of Object.entries({scene:'黄昏 · 视线引导',evidence:'第 2 秒，光束先照亮海面，接着她才回头。',intent:'让她的转身有明确动机。',keep:'保留人物位置和低饱和海面。',fix:'光束落到海面后半拍再转头。',boundary:'适用于以光线触发动作的镜头，不用于主动回望。'}))
  await el('#modal [name='+name+']').fill(value)
 await widthsFor('nomination',[1440,390])
 await submit()
 await contains('#headline .receipt','已提交候选')
 assert.equal(await all('#toast').isVisible(),false,'do not overlay the next review on mobile')
 await widthsFor('queue',[1440,390,320])
 await act('approved');await widthsFor('approval',[1440,390]);await submit()
 await contains('#headline .receipt','上条经验已入库')
 await check('.conflict')
 await click('.conflict summary');await widthsFor('overlap',[1440,390])
 await click('[data-val=all]');await el('#reviewState').selectOption('approved')
 assert.equal(await all('.case').count(),1)
 await el('#reviewSearch').fill('没有匹配的版本')
 await act('clearReview');assert.equal(await all('.case').count(),2)
 await click('[data-val=reviews]');await widthsFor('notes',[1440,390])
 await nav('experience');await widthsFor('approved',[1440,390,320])
 await el('#scenes').fill('黄昏')
 await el('#expkind').selectOption('success')
 await el('#episode').selectOption('E02')
 await contains('#hits','暂无匹配')
 assert.equal(await el('#expkind').inputValue(),'success')
 assert.equal(await el('#scenes').inputValue(),'黄昏')
 await el('#episode').selectOption('E01')
 await act('reuse');await widthsFor('reuse',[1440,390]);await esc()
 await act('revoked');await widthsFor('revoked',[1440,390]);await esc()
 await nav('feedback');await click('[data-val=pending]');await act('rejected')
 await widthsFor('reject',[1440,390]);await esc()
 console.log('PASS 素材组合筛选、防重复保存、同场景对照、审批前后和按集检索')
 await nav('docs');await button('编辑副本')
 const changed='海风吹动信纸的瞬间，保留纸张折痕和逆光方向。'
 await el('.lib-editor').fill(changed)
 await click('[data-nav=memory]')
 await check('[data-act=discard]')
 await widthsFor('unsaved',[1440,390]);await esc()
 assert.equal(await el('.lib-editor').inputValue(),changed)
 failSave=true;await button('保存新版本');await containsAfter('.save-error','模拟保存失败')
 assert.equal(await all('.lib-editor').inputValue(),changed)
 await widthsFor('doc-error',[1440,390]);failSave=false
 await button('保存新版本');await check('.lib-versions')
 await el('.lib-versions select').selectOption('1')
 await click('.compare summary')
 await contains('.compare',changed)
 await widthsFor('compare',[1440,390,320])
 await button('回退到此版本');await widthsFor('restore',[1440,390])
 await button('确认回退');await all('.compare').waitFor({state:'detached'})
 assert.equal(await el('.lib-versions select').inputValue(),'3')
 await el('.lib-search input').fill('空查找')
 await button('清除筛选');await button('新建条目');await widthsFor('new-doc',[1440,390]);await button('取消')
 await nav('catalog');await el('[name=executor]').selectOption('Mira')
 await contains('#prefs-hint','尚未接入')
 await widthsFor('unconnected',[1440,390])
 await click('[data-nav=assets]');await act('discard');await check('#jobsearch')
 await nav('catalog')
 assert.equal(await el('[name=executor]').inputValue(),'Codex')
 await nav('memory');await button('记录实验')
 const experiment={title:'渡轮离岸的构图',a:'码头居中，渡轮从右侧离开。',b:'码头靠左，渡轮驶向开阔海面。',result:'选 B。海面留白延续上一个镜头的视线方向。'}
 for(const [k,v] of Object.entries(experiment))await el('.lib-form [name='+k+']').fill(v)
 await widthsFor('experiment',[1440,390]);await button('保存对照实验')
 await check('.lib-entries p:has-text("选 B")');await widthsFor('notebook',[1440,390])
 await button('新增记忆')
 await el('.lib-form [name=title]').fill('信纸的折痕')
 await el('.lib-form [name=body]').fill('只有正中一条纵向折痕。')
 failLoad=true;await button('保存项目记忆')
 await containsAfter('#notice','已写入本机');await widthsFor('saved-stale',[1440,390])
 failLoad=false;await click('#notice button');await check('.lib-entries summary:has-text("信纸的折痕")')
 assert.equal(await all('.lib-entries summary:has-text("信纸的折痕")').count(),1)
 await nav('data');await el('#auditScope').selectOption('all');await widthsFor('audit',widths)
 await el('#auditQuery').fill('回退');assert.equal(await all('#audit .audit').count(),1)
 await act('refresh');await p.waitForFunction(()=>!document.body.classList.contains('reading'))
 assert.equal(await all('#audit .audit').count(),1)
 await el('#auditQuery').fill('');await click('.sources summary');await click('.sync-guide summary')
 await contains('.sync-guide','12 导出离线资料包')
 await contains('.sync-guide','13 恢复')
 await contains('.sync-guide','不随私库同步')
 await widthsFor('backup',[1440,1024,768,601,600,390,320])
 console.log('PASS 私有库草稿保护、旧版对照回退、偏好、实验、写后读取失败与审计筛选')
 style='history';await act('refresh');await p.waitForFunction(()=>!document.body.classList.contains('reading'))
 await act('projects');await click('[data-act=project][data-val=qj-offline-history]');await check('.snap-filters')
 await widthsFor('snapshot')
 await click('[data-act=historyFilter][data-val=在途]')
 assert.equal(await all('.job').count(),1)
 await contains('.job','预留');await contains('.budget','未知')
 await widthsFor('in-flight',[1440,390,320])
 await viewport(390)
 assert.equal(await el('#legacyFilter').inputValue(),'在途')
 await el('#legacyFilter').selectOption('全部版本');assert.equal(await all('.job').count(),15)
 await el('#legacyFilter').selectOption('在途')
 await viewport(1440)
 await act('cost');await widthsFor('snapshot-cost',[1440,390]);await esc()
 await click('.job');assert.equal(await all('#modal [data-act=review],#modal [data-act=pick]').count(),0)
 await esc();await nav('catalog');assert.equal(await all('#page form').count(),0)
 await nav('feedback');await widthsFor('readonly',[1440,390])
 const position=await p.evaluate(()=>localStorage.getItem('studio-position'))
 style='normal'
 const priorToDisconnect=posts
 await act('refresh')
 await check('.unavailable')
 assert.equal(await all('#toast').isVisible(),false)
 await contains('.unavailable','上次选择的项目暂时不可读')
 assert.equal(await all('[data-act=review], [data-act=addJob], [data-act=addShot]').count(),0)
 await widthsFor('unavailable',[1440,390,320])
 await p.reload();await check('.unavailable')
 assert.equal(await p.evaluate(()=>localStorage.getItem('studio-position')),position)
 await act('projects');await check('.projectList');await esc()
 style='history'
 await act('refresh');await check('[data-view=feedback]')
 assert.equal(await p.evaluate(()=>localStorage.getItem('studio-position')),position)
 await contains('#header','本机样本')
 assert.equal(posts,priorToDisconnect)
 console.log('PASS 项目暂不可读时保留位置、停止编辑、刷新及重载后准确恢复')
 await act('projects')
 await click('.project-item[data-val=demo]')
 style='long'
 await act('refresh');await p.waitForFunction(()=>!document.body.classList.contains('reading'))
 await click('[data-act=shot][data-val^="S-"]')
 await widthsFor('long-shots')
 await nav('assets');await widthsFor('long-assets',[1440,390,320])
 await click('.job[data-val=shot-3-v2]');await widthsFor('long-version',[1440,390,320]);await esc()
 await nav('feedback');await widthsFor('long-queue',[1440,390,320])
 await all('.case').first().focus();await p.keyboard.press('End')
 assert.equal(await all('.case').last().getAttribute('aria-pressed'),'true')
 await el('#reviewSearch').fill('使用条件11')
 assert.equal(await all('.case').count(),1)
 await nav('docs');await widthsFor('long-docs',[1440,390,320])
 await nav('catalog');await widthsFor('long-prefs',[1440,390,320])
 console.log('PASS 合成旧任务、只读限制、未知与预留、超长记录和末项过滤')
 style='large-type'
 await p.reload();await check('#header .switch')
 for(const view of views){
  await nav(view);await widthsFor('big-'+view,[1024,320])
 }
 await nav('shots')
 await viewport(390);await act('nav');await inspect('big-drawer');await esc()
 await p.setViewportSize({width:390,height:430});await act('review')
 await el('#modal [name=note]').focus()
 await inspect('short-viewport');await esc()
 console.log('PASS 125% 基础字号与短视口采样')
 style='normal'
 const touch=await browser.newPage({viewport:{width:390,height:844},screen:{width:390,height:844},deviceScaleFactor:2,isMobile:true,hasTouch:true,reducedMotion:'reduce'})
 touch.setDefaultTimeout(4500)
 touch.on('pageerror',e=>errors.push(String(e)))
 await touch.route('**/*',r=>{
  if(!r.request().url().startsWith(url)){outside.push(r.request().url());return r.abort()}
  return r.continue()
 })
 await touch.goto(url)
 await touch.locator('.shot[data-val=S04]').tap()
 assert.match(await touch.locator('#inspector h2').innerText(),/迟来的信/)
 await touch.locator('[data-act=nav]').tap()
 await touch.locator('[data-nav=docs]').tap()
 await touch.locator('[data-kind=knowledge]').tap()
 await touch.locator('.lib-item').last().tap()
 assert.equal(await touch.locator('.lib-item').last().getAttribute('aria-pressed'),'true')
 await touch.screenshot({path:path.join(images,'390-touch.png'),scale:'css',fullPage:true});saved++
 await touch.close()
 console.log('PASS 独立双倍像素移动模拟触控、切镜、打开导航与选择知识条目')
 assert.deepEqual(outside,[])
 assert.deepEqual(errors,[])
 assert.deepEqual(layouts,[])
 console.log('PASS '+saved+' 张 Chrome 截图，无页面异常、意外外部请求或检测到的布局溢出')
}
async function containsAfter(selector,value){
 await p.waitForFunction(([s,t])=>document.querySelector(s)?.textContent.includes(t),[selector,value])
}
run().catch(async e=>{
 console.error('浏览器验收失败',e.stack,'\n布局检查',layouts,'\n页面异常',errors)
 if(p)await p.screenshot({path:path.join(images,'failed.png')}).catch(()=>{})
 process.exitCode=1
}).finally(async()=>{
 if(browser)await browser.close()
 server.kill('SIGTERM')
 fs.rmSync(scratch,{recursive:true,force:true})
})
