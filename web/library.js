// All records are rendered as text. Neither a skill nor a preference can run a tool.
import {connectionPanel} from './connection.js'
const library = {kind: '', query: '', id: null, pending: null}
const kinds = {skill: 'Skill', knowledge: '知识'}
const last = doc => doc.versions.at(-1)
const date = value => {
  const d = new Date(value)
  return !value || isNaN(d) ? '时间未知' :
    d.toLocaleString('zh-CN', {year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false})
}

async function save(box, ctx, action, payload, success) {
  if (box.getAttribute('aria-busy') === 'true') return
  box.setAttribute('aria-busy', 'true')
  box.inert = true
  const error=box.querySelector('.save-error')
  if(error)error.textContent=''
  const button=box.querySelector('form [type=submit]')
  const original=button?.textContent
  if(button)button.textContent='保存中…'
  try {
    const result = await ctx.mutate(action, payload)
    ctx.toast(success)
    return result
  } catch {
    // The common request handler reports the error. Leave the draft available.
  } finally {
    box.removeAttribute('aria-busy')
    box.inert = false
    if(button&&!button.closest('.committed'))button.textContent=original
  }
}

function onSubmit(form, handler) {
  form.onsubmit = e => {
    e.preventDefault()
    const payload = Object.fromEntries(new FormData(form))
    for (const [name, val] of Object.entries(payload)) {
      if (!val.trim()) {
        const el = form.elements.namedItem(name)
        el.setCustomValidity('请填写内容')
        el.reportValidity()
        el.oninput = () => el.setCustomValidity('')
        return
      }
    }
    return handler(payload)
  }
}

function renderDocs(box, ctx) {
  const {data:{docs}, esc, icon, empty} = ctx
  const matches = () => {
    const terms = library.query.trim().toLowerCase().split(/\s+/)
    return docs.filter(d => {
      if (library.kind && library.kind !== d.kind) return false
      const text = [d.title, d.source, last(d).body].join(' ').toLowerCase()
      return terms.every(t => text.includes(t))
    })
  }
  if (library.pending) {
    const change = library.pending
    const target = change.id
      ? docs.find(d => d.id === change.id && last(d).n > change.base)
      : docs.find(d => d.title === change.title && d.kind === change.kind
        && last(d).body.trim() === change.body.trim() && !change.ids.has(d.id))
    // An edit or a rollback can remove the words that matched the original search.
    if (target) {
      if (!matches().includes(target)) library.query = ''
      if (library.kind && library.kind !== target.kind) library.kind = target.kind
      library.id = target.id
    }
  }

  async function saveVersion(action, payload, message) {
    library.pending = payload.id ? payload : {...payload, ids:new Set(docs.map(d => d.id))}
    await save(box, ctx, action, payload, message)
    library.pending = null
  }

  box.innerHTML = `
    <div class="lib-toolbar">
      <label class="search lib-search">${icon('search')}
        <input type="search" aria-label="搜索私有库" placeholder="搜索标题、正文或来源" value="${esc(library.query)}">
      </label>
      <button type="button" class="btn primary lib-new">${icon('plus')} 新建条目</button>
    </div>
    <div class="lib-docs">
      <div class="lib-nav" role="group" aria-label="私有条目">
        <div class="lib-tabs" role="group" aria-label="分类筛选">
          ${Object.entries({'':'全部', ...kinds}).map(([key,text]) =>
            `<button type="button" data-kind="${key}">${text}</button>`).join('')}
        </div>
        <div class="lib-count" aria-live="polite"></div>
        <div class="lib-list"></div>
      </div>
      <section class="lib-reader" aria-label="条目详情"></section>
    </div>`
  const list = box.querySelector('.lib-list')
  const reader = box.querySelector('.lib-reader')
  const input = box.querySelector('input[type=search]')
  const newButton = box.querySelector('.lib-new')
  const tabs = box.querySelectorAll('[data-kind]')
  const note = '仅保存在本机私有库，不修改原文件，也不会自动注册到 Codex。'

  function edit(doc) {
    const current = doc && last(doc)
    const kind = doc?.kind || library.kind || 'skill'
    // Freeze document selection while editing so a filter cannot discard the draft.
    box.querySelector('.lib-nav').inert = true
    input.disabled = newButton.disabled = true
    reader.innerHTML = `
      <form class="lib-form">
        <h3>${doc ? '编辑私有副本' : '新建私有条目'}</h3>
        ${doc ? `<p>${esc(doc.title)} · v${Number(current.n)}</p>` : `
          <label>类别<select name="kind">${Object.entries(kinds).map(([k,v]) =>
            `<option value="${k}" ${k === kind ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
          <label>标题<input type="text" name="title" required maxlength="80" placeholder="如：室内夜戏的主光方向"></label>`}
        <label>正文<textarea name="body" class="lib-editor" maxlength="12000" required
          placeholder="写下适用条件、具体做法和复核方法">${esc(current?.body || '')}</textarea></label>
        <p class="lib-caption">${note}</p>
        <div class="save-error" role="alert"></div><div class="lib-actions">
          <button type="button" class="btn lib-cancel">取消</button>
          <button type="submit" class="btn primary">${doc ? '保存新版本' : '保存条目'}</button>
        </div>
      </form>`
    reader.querySelector('.lib-cancel').onclick = () => ctx.guard(()=>{
      box.querySelector('.lib-nav').inert = false
      input.disabled = newButton.disabled = false
      draw()
      ;(doc?reader.querySelector('.lib-edit'):newButton)?.focus()
    })
    reader.querySelector('input,textarea').focus()
    onSubmit(reader.querySelector('form'), async payload => {
      if (doc) {
        if (payload.body.trim() === current.body.trim()) return ctx.toast('正文没有变化')
        Object.assign(payload, {id:doc.id, base:current.n})
      } else {
        payload.title = payload.title.trim()
      }
      await saveVersion('doc_save', payload, doc ? '已保存为新版本' : '已添加到私有库')
    })
  }

  function read(doc, version) {
    if (!doc) {
      reader.innerHTML = empty('没有匹配的条目','search','试试更短的关键词或切换分类。','<button class="btn small clear-library">清除筛选</button>')
      reader.querySelector('.clear-library').onclick=()=>{
        input.value=library.query=library.kind=''
        draw()
        input.focus()
      }
      return
    }
    const current = last(doc)
    const selected = version || current
    const historical = current.n !== selected.n
    reader.innerHTML = `
      <div class="lib-meta">
        <span class="lib-badge">${kinds[doc.kind]}</span>
        <span>${historical?`历史版本 · v${Number(selected.n)}`:'私有副本'}</span>
        <span>${date(selected.at)}</span>
      </div>
      <h3>${esc(doc.title)}</h3>
      <p class="lib-caption">来源 · ${esc(doc.source || '本地新建')}</p>
      <div class="lib-versions">
        <label>${icon('history')}<select aria-label="版本记录">
          ${[...doc.versions].reverse().map(v => `<option value="${Number(v.n)}" ${v.n === selected.n ? 'selected' : ''}>
            v${Number(v.n)} · ${v.n === current.n ? '当前版本' : date(v.at)}</option>`).join('')}
        </select></label>
        <button type="button" class="btn small lib-edit">
          ${historical ? icon('history') + ' 回退到此版本' : icon('edit') + ' 编辑副本'}
        </button>
      </div>
      <div class="lib-restore" hidden>
        <p>将 v${Number(selected.n)} 的正文存为 v${Number(current.n) + 1}，已有版本全部保留。</p>
        <div class="lib-actions">
          <button type="button" class="btn small lib-cancel">取消</button>
          <button type="button" class="btn small primary lib-approve">确认回退</button>
        </div>
      </div>
      <div class="lib-body">${esc(selected.body)}</div>
      ${historical?`<details class="compare"><summary>对照当前版本 v${Number(current.n)}</summary><div class="lib-body">${esc(current.body)}</div></details>`:''}
      <p class="lib-caption">${note}</p>`
    reader.querySelector('select').onchange = e => {
      read(doc, doc.versions.find(v => v.n === Number(e.target.value)))
      reader.querySelector('select').focus({preventScroll:true})
    }
    const restore = reader.querySelector('.lib-restore')
    reader.querySelector('.lib-edit').onclick = () => {
      if (!historical) return edit(doc)
      restore.hidden = false
      restore.querySelector('.lib-approve').focus()
    }
    restore.querySelector('.lib-cancel').onclick = () => { restore.hidden = true; reader.querySelector('.lib-edit').focus() }
    restore.querySelector('.lib-approve').onclick = () =>
      saveVersion('doc_restore', {id:doc.id, base:current.n, n:selected.n}, '旧版内容已存为新的当前版本')
  }

  function draw() {
    const docsShown = matches()
    const selected = docsShown.find(d => d.id === library.id) || docsShown[0]
    library.id = selected?.id
    tabs.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.kind === library.kind)))
    box.querySelector('.lib-count').textContent = `私有库 · ${docsShown.length} 条`
    list.innerHTML = docsShown.map(d => `
      <button type="button" class="lib-item" aria-pressed="${d.id === library.id}">
        <span>${esc(d.title)}</span><small>${kinds[d.kind]} · v${Number(last(d).n)}</small>
      </button>`).join('')
    list.querySelectorAll('button').forEach((b,i) => {
      b.onclick = () => {
        library.id = docsShown[i].id
        list.querySelectorAll('button').forEach(item => item.setAttribute('aria-pressed', String(item === b)))
        read(docsShown[i])
        if (box.clientWidth<=740) reader.scrollIntoView({block:'start'})
      }
    })
    read(selected)
    const marked=list.querySelector('[aria-pressed=true]')
    if(marked)list.scrollTop=marked.offsetTop-list.offsetTop
  }
  input.oninput = () => {library.query = input.value; draw()}
  tabs.forEach(b => { b.onclick = () => {library.kind = b.dataset.kind; draw()} })
  newButton.onclick = () => edit()
  draw()
  if(library.pending)reader.querySelector('.lib-edit')?.focus({preventScroll:true})
}

function renderCatalog(box, ctx) {
  const {data:{catalog}, project, esc, icon} = ctx
  const locked = !project || project.readonly
  const groups = [...new Set(catalog.map(c => c.type))]
  const byType = type => catalog.filter(c => c.type === type)
  const settings = [['image','图像'], ['video','视频'], ['executor','执行器']]
  const choices = (field,type) => {
    const opts = byType(type),name=project?.prefs[field]
    if(name&&!opts.some(c=>c.name===name))opts.unshift({name,type,unlisted:true})
    return opts
  }
  box.innerHTML = `
    <section class="panel lib-card">
      <div class="lib-heading">
        <h3>项目偏好</h3>
        <span class="lib-caption">${esc(project?.title || '未选择项目')}</span>
      </div>
      ${locked ? '<p class="lib-message">请切换到可编辑项目后设置偏好。下方可查阅能力目录。</p>' : `
        <form>
          <div class="lib-options">${settings.map(([field,type]) =>
            `<label>${type === '执行器' ? '执行器偏好' : type + '模型'}
              <select name="${field}" required>${choices(field,type).map(c =>
                `<option value="${esc(c.name)}" ${c.name === project.prefs[field] ? 'selected' : ''}>${esc(c.name)}${c.unlisted?' · 当前未声明':c.source==='mcp'?' · 本机声明':''}${type === '执行器' && ['仅配置','未接入'].includes(c.status) ? ' · ' + c.status : ''}</option>`
              ).join('')}</select>
            </label>`).join('')}
          </div>
          <div class="save-error" role="alert"></div><div class="lib-save">
            <p class="lib-caption" id="prefs-hint" role="status">由 Codex 主控。偏好仅在本项目保存，不会接通服务、发起生成或授权扣费。</p>
            <button type="submit" class="btn primary" disabled>保存偏好</button>
          </div>
        </form>`}
    </section>
    ${connectionPanel(ctx.data.connector,ctx)}
    <section class="panel lib-card lib-directory">
      <div class="lib-heading">
        <h3>能力目录</h3>
        <label><select aria-label="能力分类"><option value="">全部能力</option>
          ${groups.map(type => `<option value="${esc(type)}">${esc(type)}</option>`).join('')}
        </select></label>
      </div>
      <p class="lib-caption">目录按本机接入情况标注。独立调用的工具由 Codex 单独使用，模型可用性与费用以平台当次回执为准。</p>
      <div class="lib-services"></div>
    </section>`
  const form = box.querySelector('form')
  if (form) {
    form.onchange = () => {
      const values = new FormData(form)
      const same=settings.every(([field])=>values.get(field)===project.prefs[field])
      ctx.changeDraft(!same)
      form.querySelector('button').disabled = same
      const planned=values.get('executor')
      box.querySelector('#prefs-hint').textContent=(same?'':'有未保存的修改。')+(planned==='Codex'?'由 Codex 主控。':planned+' 尚未接入，仍由 Codex 主控。')+'偏好仅在本项目保存，不会接通服务、发起生成或授权扣费。'
    }
    onSubmit(form, payload => save(box, ctx, 'prefs', {project:project.id, ...payload}, '已保存项目偏好'))
  }
  const filter = box.querySelector('.lib-directory select')
  filter.value=library.service||''
  if(form)form.onchange()
  const services = box.querySelector('.lib-services')
  function draw() {
    const visible = filter.value ? byType(filter.value) : catalog
    services.innerHTML = '<div class="lib-service-head" aria-hidden="true"><span>类别</span><span>名称</span><span>接入状态</span><span>使用范围</span></div>'+visible.map(c => `
      <div class="lib-service">
        <div class="lib-service-type">${esc(c.type)}</div>
        <strong>${esc(c.name)}</strong>
        <span class="lib-status ${c.status === '已接通' ? 'lib-connected' : ''}">${esc(c.status)}</span>
        <span class="lib-description">${esc(c.detail)}</span>
      </div>`).join('')
  }
  filter.onchange = ()=>{library.service=filter.value;draw()}
  draw()
}

function renderMemory(box, ctx) {
  const {project, esc, icon} = ctx
  const locked = !project || project.readonly
  const sections = [
    {
      action:'memory', title:'项目记忆', add:'新增记忆', glyph:'book',
      description:'记录角色、场景和连续性约定，供下一镜查阅。',
      entries:project?.memories || [], placeholder:'如：林夏的惯用手',
      fields:[['body','记忆内容','写下需要延续的设定及适用镜号']]
    },
    {
      action:'experiment', title:'对照实验', add:'记录实验', glyph:'flask',
      description:'保留两种方案的差异、观察结果和下一步判断。',
      entries:project?.experiments || [], placeholder:'如：逆光场景的主体辨识度',
      fields:[['a','方案 A','固定条件与基准版本'],['b','方案 B','改变了什么，其他条件如何保持'],['result','观察与结论','对比证据、局限和采用建议']]
    }
  ]
  box.innerHTML = `
    ${locked ? '<p class="lib-message">当前项目仅供查阅。切换到可编辑项目后可新增笔记。</p>' : ''}
    <div class="lib-notes">
      ${sections.map(({title, add, glyph, description, entries, placeholder, fields}) => `
        <section class="panel lib-card">
          <div class="lib-heading">
            <h3>${title} <span class="lib-badge">${entries.length}</span></h3>
            ${locked ? '' : `<button type="button" class="btn small lib-new">${icon('plus')} ${add}</button>`}
          </div>
          <p class="lib-caption">${description}</p>
          ${locked ? '' : `
            <template><form class="lib-form">
              <label>标题<input type="text" name="title" maxlength="80" required placeholder="${placeholder}"></label>
              ${fields.map(([field,label,hint]) => `
                <label>${label}<textarea name="${field}" required maxlength="2000" rows="${field === 'body' ? 5 : 3}" placeholder="${hint}"></textarea></label>`).join('')}
              <div class="save-error" role="alert"></div><div class="lib-actions">
                <button type="button" class="btn lib-cancel">取消</button>
                <button type="submit" class="btn primary">保存${title}</button>
              </div>
            </form></template>`}
          <div class="lib-entries">
            ${entries.length ? [...entries].sort((a,b) => String(b.at).localeCompare(String(a.at))).map((entry,i) =>
              `<details ${i === 0 ? 'open' : ''}>
                <summary>${esc(entry.title)}<small>${date(entry.at)}</small></summary>
                ${fields.map(([key,label]) => `
                  ${fields.length > 1 ? `<strong>${label}</strong>` : ''}
                  <p class="lib-entry-text">${esc(entry[key])}</p>`).join('')}
              </details>`).join('') : `<div class="lib-empty">${locked?`本项目暂无${title}`:fields.length>1?'暂无实验记录。可先比较两版构图或表演节奏。':'暂无记忆。可先记下人物外观或场景约定。'}</div>`}
          </div>
        </section>`).join('')}
    </div>
    <p class="lib-caption">笔记仅保留在当前项目中。记下实验不会运行模型，也不会将结论写入经验库。</p>`
  if (locked) return
  box.querySelectorAll('.lib-card').forEach((panel, i) => {
    const {action,title} = sections[i]
    const form = panel.querySelector('template').content.querySelector('form')
    const add = panel.querySelector('.lib-new')
    const entries = panel.querySelector('.lib-entries')
    const showEditor = active => {
      entries.hidden = add.hidden = active
      if (active) {
        panel.append(form)
        form.querySelector('input').focus()
      } else {
        form.remove()
        add.focus()
      }
    }
    add.onclick = () => {
      // The outside page refreshes after a save. Never leave a second unsaved form open.
      const other = box.querySelector('form')
      if (other) {
        other.querySelector('input').focus()
        ctx.toast('请先保存或取消正在编辑的笔记')
        return
      }
      showEditor(true)
    }
    form.querySelector('.lib-cancel').onclick = () => ctx.guard(()=>{
      form.reset()
      showEditor(false)
    })
    onSubmit(form, payload => save(box, ctx, action, {project:project.id, ...payload}, '已保存' + title))
  })
}

export function renderLibrary(page, root, ctx) {
  const box = document.createElement('div')
  box.className = 'lib-root'
  root.replaceChildren(box)
  const render = {docs:renderDocs, catalog:renderCatalog, memory:renderMemory}[page]
  render(box, ctx)
  box.addEventListener('input',e=>{
    if(e.target.closest('.lib-form'))ctx.changeDraft(true)
  })
}
