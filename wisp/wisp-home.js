(() => {
  if (!window.wispDesktop || location.search || window.top !== window) return
  // The bundled Wisp workbench is opt-in in the generic engine. Give the
  // dedicated app its default before the engine reads the decision store.
  seedPluginChoice()
  document.addEventListener('DOMContentLoaded', render, {once:true})
})()

function seedPluginChoice() {
  const key = 'hermes.desktop.pluginDecisions.v2'
  try {
    const stored = localStorage.getItem(key)
    const decisions = stored ? JSON.parse(stored) : Object.fromEntries(
      JSON.parse(localStorage.getItem('hermes.desktop.disabledPlugins.v1') || '[]').map(id => [id, false]))
    if (decisions && typeof decisions === 'object' && !Array.isArray(decisions) && !Object.hasOwn(decisions, 'wisp-core')) {
      localStorage.setItem(key, JSON.stringify({...decisions, 'wisp-core': true}))
    }
  } catch {
    // Preserve inaccessible or malformed preferences; the task catalogue still works.
  }
}

function render() {
  const workbench = document.getElementById('root')
  const controls = document.createElement('footer')
  controls.id = 'wisp-controls'
  controls.innerHTML = '<strong>Wisp</strong><button type="button">我的任務</button>'
  const home = document.createElement('main')
  home.id = 'wisp-home'
  home.setAttribute('lang', 'zh-Hant')
  home.innerHTML = `<div class="wisp-inner"><header><img src="../assets/icon.png" alt="" width="32" height="32"><strong>Wisp</strong>
    <details data-case-notices hidden><summary><span role="status"></span></summary>
    <ul aria-label="案件待辦"></ul></details></header>
    <section><div class="wisp-heading"><h1 tabindex="-1">我的任務</h1><button type="button">進入對話</button></div>
    <div class="wisp-catalogue-meta"><p role="status" aria-live="polite"></p><button type="button" data-archive hidden></button></div><ul aria-label="任務卡"></ul></section></div>`
  document.body.append(controls, home)
  const status = home.querySelector('.wisp-catalogue-meta [role=status]')
  const list = home.querySelector('ul[aria-label="任務卡"]')
  const launch = home.querySelector('.wisp-heading button')
  const notices = home.querySelector('[data-case-notices]')
  const noticeList = notices.querySelector('ul')
  const noticeCount = notices.querySelector('[role=status]')
  const back = controls.querySelector('button')
  const archive = home.querySelector('[data-archive]')
  let catalogue = []
  let archivedView = false
  let listing = false
  let noticeKey = null
  const states = {DRAFT:'草稿', PROPOSED:'待批准', REVIEW:'待檢閱', ACCEPTED:'已接受',
    APPLIED:'已套用', TERMINATION_UNKNOWN:'執行結果待確認', FAILED:'未完成', RUNNING:'執行中',
    REJECTED:'已拒絕', ROLLED_BACK:'已撤回'}
  const caseStates = {WAITING_EXTERNAL:'等待對方回覆', ACTION_REQUIRED_USER:'等待你確認',
    ACTION_REQUIRED_ASSISTANT:'Wisp 處理中', RESOLVED:'案件已結案'}
  const noticeDates = new Intl.DateTimeFormat('zh-TW', {dateStyle:'short',timeStyle:'short'})
  let generation = 0

  function chat(session) {
    ++generation
    notices.open = false
    home.hidden = true
    workbench.inert = false
    document.body.classList.add('wisp-in-chat')
    controls.hidden = false
    if (session) location.hash = '/' + encodeURIComponent(session)
    back.focus({preventScroll: true})
  }

  function cardRow(task, notice = false) {
    const row = document.createElement('li')
    const action = document.createElement('button')
    action.type = 'button'
    const title = document.createElement('span')
    title.textContent = task.title || '未命名任務'
    const state = document.createElement('small')
    state.textContent = notice && Number.isFinite(task.noticeAt)
      ? noticeDates.format(new Date(task.noticeAt * 1000))
      : caseStates[task.lifecycleState] || states[task.status] || task.status || ''
    action.append(title, state)
    row.append(action)
    if (task.session) action.addEventListener('click', () => chat(task.session))
    else {
      const detail = document.createElement('p')
      detail.hidden = true
      detail.textContent = (task.objective || '') + '\n此卡未連結聊天紀錄。'
      action.setAttribute('aria-expanded', 'false')
      action.addEventListener('click', () => {
        detail.hidden = !detail.hidden
        action.setAttribute('aria-expanded', String(!detail.hidden))
      })
      row.append(detail)
    }
    return row
  }

  function renderNotices(tasks) {
    const pending = tasks.filter(task => task.session && task.lifecycleState === 'ACTION_REQUIRED_USER')
      .sort((a, b) => (b.noticeAt ?? 0) - (a.noticeAt ?? 0))
    const key = JSON.stringify(pending)
    if (key === noticeKey) return
    noticeKey = key
    const insideNotices = noticeList.contains(document.activeElement)
    const label = '案件待辦 ' + pending.length
    if (noticeCount.textContent !== label) noticeCount.textContent = label
    notices.hidden = pending.length === 0
    if (!pending.length) notices.open = false
    noticeList.replaceChildren(...pending.map(task => cardRow(task, true)))
    if (insideNotices) (pending.length ? notices.querySelector('summary') : launch).focus({preventScroll:true})
  }

  function renderList() {
    const archivedCount = catalogue.filter(task => task.archived).length
    const visible = catalogue.filter(task => Boolean(task.archived) === archivedView)
    archive.hidden = archivedCount === 0
    archive.textContent = archivedView ? '返回未封存任務' : '查看已封存（' + archivedCount + '）'
    archive.setAttribute('aria-expanded', String(archivedView))
    home.querySelector('h1').textContent = archivedView ? '已封存任務' : '我的任務'
    status.textContent = visible.length ? visible.length + ' 張任務卡' : '尚無未封存任務，可從對話開始交辦。'
    list.replaceChildren(...visible.map(task => cardRow(task)))
  }
  archive.onclick = () => {
    archivedView = !archivedView
    renderList()
  }

  async function show() {
    archivedView = false
    archive.hidden = true
    home.querySelector('h1').textContent = '我的任務'
    const current = ++generation
    catalogue = []
    renderNotices(catalogue)
    document.body.classList.remove('wisp-in-chat')
    controls.hidden = true
    workbench.inert = true
    home.hidden = false
    home.querySelector('h1').focus({preventScroll:true})
    status.textContent = '正在讀取任務…'
    list.replaceChildren()
    try {
      const tasks = await window.wispDesktop.tasks()
      if (current !== generation) return
      catalogue = tasks
      renderList()
      renderNotices(catalogue)
    } catch {
      if (current !== generation) return
      status.textContent = '暫時無法讀取任務。'
      const retry = document.createElement('button')
      retry.textContent = '重新讀取'
      retry.onclick = show
      status.append(' ', retry)
    }
  }
  async function refresh() {
    if (listing || home.hidden || document.hidden) return
    listing = true
    const current = generation
    try {
      const tasks = await window.wispDesktop.tasks()
      if (current !== generation) return
      renderNotices(tasks)
      const focus = document.activeElement
      if (list.contains(focus) || JSON.stringify(tasks) === JSON.stringify(catalogue)) return
      catalogue = tasks
      renderList()
    } catch {
      // Keep the last snapshot visible until this profile can be read again.
    } finally {
      listing = false
    }
  }
  window.setInterval(refresh, 15000)
  back.onclick = show
  launch.onclick = () => chat(null)
  show()
}
