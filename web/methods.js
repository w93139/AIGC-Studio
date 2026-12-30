// All source locations are inert text. The only cross-reference goes to the local checklist.
const normalize = s => s.normalize('NFKC').toLowerCase()

export async function openMethods(ctx, previous = {}) {
  const {modal, show, icon, esc, empty} = ctx
  show(ctx.checkShot?'为 '+ctx.checkShot+' 查找专项':'资料取舍', `<section class="methods-root" aria-busy="true">
    <p class="md-load" role="status">正在读取本机资料…</p>
  </section>`, true)
  const root = modal.querySelector('.methods-root')
  const get = selector => root.querySelector(selector)
  const live = () => root.isConnected && modal.open
  function returnLink() {
    if (!ctx.returnToChecks) return
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'btn small plain md-return'
    button.innerHTML = icon('arrowLeft') + (ctx.returnLabel || ' 返回专项库')
    button.onclick = ctx.returnToChecks
    const nav=get('.md-nav')||root
    nav.prepend(button)
  }
  function unavailable(title, note) {
    root.setAttribute('aria-busy', 'false')
    root.innerHTML = empty(title, 'book', note, '<button type="button" class="btn small" data-retry>重新读取</button>')
    returnLink()
    get('[data-retry]').onclick = () => openMethods(ctx, previous)
  }
  let data
  try {
    data = await (await ctx.request('/api/methods')).json()
    if (!live()) return
    if (data.status === 'missing') {
      unavailable('这台设备还没有资料取舍记录', '记录单独保存在本机。恢复个人资料后可重新读取，其他工作区功能可以照常使用。')
      return
    }
    if (data.status !== 'ready' || !Array.isArray(data.items)) {
      unavailable('资料取舍记录暂不可用', '请核对本机资料的格式和读取权限。为避免遗漏，当前未显示不完整的记录。')
      return
    }
  } catch {
    if (live()) unavailable('无法读取资料取舍', '请检查本机服务，连接恢复后重新读取。')
    return
  }

  root.innerHTML = `<div class="md-nav">
    <button type="button" class="md-back btn small plain">${ctx.returnToChecks?'议题列表':icon('arrowLeft')+'返回列表'}</button>
  </div>
  <div class="md-filters">
    <label class="search">${icon('search')}<input type="search" placeholder="搜索议题、编号、来源或专项" aria-label="搜索资料取舍" maxlength="150"></label>
    <select aria-label="资料类别" data-filter="category"></select>
    <select aria-label="处理建议" data-filter="action"></select>
  </div>
  <div class="md-count"><span role="status"></span>
    <button type="button" class="btn small plain" data-reset>重置筛选</button></div>
  <div class="md-layout">
    <div class="md-list" role="group" aria-label="资料议题"></div>
    <article class="md-detail" aria-label="取舍详情">
      <div class="md-reading"></div>
    </article>
    <div class="md-no-match" hidden>${empty('没有匹配的议题', 'search', '试试更短的关键词，或重置筛选。')}</div>
  </div>`
  returnLink()
  const search = get('input'), category = get('[data-filter=category]'), action = get('[data-filter=action]')
  const list = get('.md-list'), detail = get('.md-detail'), reading = get('.md-reading'), back = get('.md-back')
  const counter = get('[role=status]'), reset = get('[data-reset]'), blank = get('.md-no-match')
  const records = data.items.map(item => ({
    item, text: normalize([item.id, item.category, item.action, item.title, item.usage, item.reason,
      ...item.sources, ...item.checks, ...item.checks.map(k => data.checkTitles[k] || '')].join(' '))
  }))
  let rows = [], selected = previous.id, selection, listTop = previous.list || 0
  search.value = previous.query || ''

  function filterOptions(control, counts, name, value) {
    control.innerHTML = `<option value="">${name}</option>` + Object.entries(counts).map(([key, n]) =>
      `<option value="${esc(key)}">${esc(key)} · ${n}</option>`).join('')
    if (Object.hasOwn(counts, value)) control.value = value
  }
  filterOptions(category, data.categories, '全部类别', previous.category)
  filterOptions(action, data.actions, '全部建议', previous.action)

  function inspect(item) {
    const verify = item.action === '验收'
    const point = ctx.checkShot && ['检查','参考','验收'].includes(item.action)
    const sources = item.sources.map(location => {
      const [file, range] = location.split(':')
      return `<li><code>${esc(file)}</code><span>第 ${esc(range.replace('-', '–'))} 行</span></li>`
    }).join('')
    const links = item.checks.map(key => {
      const title = data.checkTitles[key]
      return `<button type="button" data-method-check="${esc(key)}"${title ? '' : ' disabled'}>
        <span>${esc(title || '本机未找到该专项')}</span><code>${esc(key)}</code>${title ? icon('chev') : ''}</button>`
    }).join('')
    reading.innerHTML = `<div class="md-meta">${esc(item.category)} · ${esc(item.id)}<span>${verify ? '待核验的情境' : '处理建议 · ' + esc(item.action)}</span></div>
      <h3 tabindex="-1">${esc(item.title)}</h3>
      <h4>${verify ? '核验方式' : '可用部分'}</h4><p>${esc(item.usage)}</p>
      <h4>${verify ? '失败判据' : '取舍原因与适用范围'}</h4><p>${esc(item.reason)}</p>
      ${point?`<div class="md-locator"><button type="button" class="btn small" data-method-locator>${icon('copy')} 复制方法定位</button>
        <small role="status">给本机助手，只含镜头位置和方法编号</small></div>`:''}
      <details class="md-sources"><summary>资料来源 · ${item.sources.length} 处</summary><ul>${sources}</ul></details>
      ${links ? `<h4>关联专项 · ${item.checks.length} 项${ctx.checkShot?'　查看后可加入本镜':''}</h4><div class="md-checks">${links}</div>` :
        '<p class="md-none">没有关联专项</p>'}`
    if(point){
      const button=get('[data-method-locator]'), status=get('.md-locator small')
      const value=JSON.stringify({project:ctx.project.id,episode:ctx.episode.id,shot:ctx.checkShot,focus:item.id})
      button.onclick=async()=>{
        try{
          await navigator.clipboard.writeText(value)
          status.textContent='已复制，可交给本机助手查阅'
        }catch{
          status.textContent='请手动复制下方定位'
          const area=get('.md-locator textarea')||document.createElement('textarea')
          area.setAttribute('aria-label','本镜方法定位')
          area.readOnly=true
          area.rows=3
          area.value=value
          button.parentNode?.append(area)
          area.select()
        }
      }
    }
    detail.scrollTop = 0
  }

  function choose(index, open = false, focus = false) {
    if (index < 0 || index >= rows.length) return
    const current = list.children[index]
    if (selection !== current) {
      if (selection) {
        selection.tabIndex = -1
        selection.setAttribute('aria-pressed', 'false')
      }
      selection = current
      selected = rows[index].id
      current.tabIndex = 0
      current.setAttribute('aria-pressed', 'true')
      inspect(rows[index])
    }
    if (focus) current.focus({preventScroll:true})
    const top = current.offsetTop, bottom = top + current.offsetHeight
    if (top < list.scrollTop) list.scrollTop = top
    else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight
    if (open) {
      listTop = list.scrollTop
      root.dataset.pane = 'read'
    }
    if (open && back.offsetWidth) {
      modal.scrollTop = 0
      back.focus({preventScroll:true})
    }
  }

  function filter() {
    root.dataset.pane = 'list'
    const words = normalize(search.value).trim().split(/\s+/).filter(Boolean)
    const hits = records.filter(({text}) => words.every(w => text.includes(w))).map(({item}) => item)
    const byCategory = item => !category.value || item.category === category.value
    const byAction = item => !action.value || item.action === action.value
    for (const [control, field, within] of [[category, 'category', byAction], [action, 'action', byCategory]]) {
      const counts = new Map()
      for (const item of hits) {
        if (within(item)) counts.set(item[field], (counts.get(item[field]) || 0) + 1)
      }
      for (const option of control.options) {
        if (option.value) option.textContent = option.value + ' · ' + (counts.get(option.value) || 0)
      }
    }
    rows = hits.filter(byCategory).filter(byAction)
    const needle = normalize(search.value.trim())
    if(needle){
      const rank = item => normalize(item.id)===needle?3:normalize(item.title).includes(needle)?2:
        normalize(item.category)===needle?1:0
      rows.sort((a,b)=>rank(b)-rank(a))
    }
    counter.textContent = `${data.label} · ${rows.length} / ${data.total} 条 · 取舍建议不代表功能进度`
    reset.hidden = !(search.value || category.value || action.value)
    list.hidden = detail.hidden = !rows.length
    blank.hidden = !!rows.length
    list.innerHTML = rows.map((r, i) => `<button type="button" tabindex="-1" data-method-row="${i}" aria-pressed="false">
      <span>${esc(r.title)}</span><small>${esc(r.id)} · ${esc(r.category)}<b>${esc(r.action)}</b></small></button>`).join('')
    selection = null
    list.scrollTop = 0
    choose(Math.max(0, rows.findIndex(x => x.id === selected)))
  }

  search.oninput = category.onchange = action.onchange = filter
  reset.onclick = () => {
    search.value = category.value = action.value = ''
    selected = null
    filter()
    search.focus()
  }
  search.onkeydown = e => {
    if (e.isComposing || !selection || !['ArrowDown', 'Enter'].includes(e.key)) return
    e.preventDefault()
    choose(Number(selection.dataset.methodRow), e.key === 'Enter', true)
  }
  list.onclick = e => {
    const button = e.target.closest('[data-method-row]')
    if (button) choose(Number(button.dataset.methodRow), true)
  }
  list.onkeydown = e => {
    if (!selection || e.altKey || e.ctrlKey || e.metaKey) return
    const i = Number(selection.dataset.methodRow)
    const index = {ArrowUp:i - 1, ArrowDown:i + 1, Home:0, End:rows.length - 1}[e.key]
    if (!Number.isInteger(index)) return
    e.preventDefault()
    choose(index, false, true)
  }
  back.onclick = () => {
    root.dataset.pane = 'list'
    list.scrollTop = listTop
    selection?.focus({preventScroll:true})
    selection?.scrollIntoView({block:'nearest'})
  }
  reading.onclick = e => {
    const button = e.target.closest('[data-method-check]')
    if (!button || button.disabled) return
    const state = {id:selected, query:search.value, category:category.value, action:action.value,
      check:button.dataset.methodCheck, list:back.offsetWidth ? listTop : list.scrollTop, detail:detail.scrollTop,
      sources:get('.md-sources').open}
    ctx.openCheck(state.check, () => openMethods(ctx, state))
  }
  root.setAttribute('aria-busy', 'false')
  filter()
  if (previous.check && selected === previous.id && selection) {
    list.scrollTop = previous.list
    root.dataset.pane = 'read'
    get('.md-sources').open = previous.sources
    detail.scrollTop = previous.detail
    const button = [...reading.querySelectorAll('[data-method-check]')].find(x => x.dataset.methodCheck === previous.check)
    if (button && !button.disabled) button.focus({preventScroll:true})
    else reading.querySelector('h3').focus()
  } else if(previous.open&&selected===previous.id&&selection){
    choose(Number(selection.dataset.methodRow),true)
    if(!back.offsetWidth)reading.querySelector('h3').focus({preventScroll:true})
  } else if (!matchMedia('(pointer:coarse)').matches) search.focus()
}
