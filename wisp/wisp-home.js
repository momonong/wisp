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
  controls.innerHTML = '<button type="button"><img src="../assets/icon.png" width="26" height="26" alt=""><strong>Wisp</strong>返回首頁</button>'
  const home = document.createElement('main')
  home.id = 'wisp-home'
  home.setAttribute('lang', 'zh-Hant')
  // Only static paths from this shell are interpolated. User labels stay in textContent.
  const icon = path => `<svg class="wisp-icon" viewBox="0 0 24 24" width="18" height="18" fill="none"
    stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"
    aria-hidden="true"><path d="${path}"/></svg>`
  const folderPath = 'M3 7V6a2 2 0 0 1 2-2h5l3 3h6a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z'
  home.innerHTML = `<div class="wisp-inner">
    <header class="wisp-monitor">
      <div class="wisp-screen">
        <svg viewBox="0 0 33 10" width="132" height="40" role="img" aria-label="Wisp" fill="currentColor" shape-rendering="crispEdges">
          <path d="M0 0h2v6h1V4h1V2h2v2h1v2h1V0h2v7H9v2H7V8H6V6H4v2H3v1H1V7H0zM12 0h2v2h-2zM11 3h3v4h1v2h-4V7h1V5h-1zM17 2h6v2h-5v1h4v1h1v2h-1v1h-6V7h5V6h-4V5h-1V3h1z"/>
          <path fill-rule="evenodd" d="M25 2h6v1h1v4h-1v1h-4v2h-2zm2 2v2h3V4z"/>
        </svg>
        <div class="wisp-guest" aria-hidden="true"><img src="../assets/icon.png" alt="" width="160" height="160"></div>
      </div>
    </header>
    <section>
      <div class="wisp-heading"><h1 tabindex="-1" class="wisp-sr-only">專案</h1>
        <div class="wisp-home-actions">
          <button type="button" data-enter>${icon('M20 14a4 4 0 0 1-4 4H9l-5 3V7a4 4 0 0 1 4-4h8a4 4 0 0 1 4 4Z M8 9h8 M8 13h5')}進入對話</button>
          <button type="button" data-settings aria-label="設定" title="設定">${icon('M9.5 3 10 1.8h4l.5 1.2.6 1.8 2.2 1.3 2.4-.4 2 3.5-1.7 2v2l1.7 2-2 3.5-2.4-.4-2.2 1.3-.6 2.6h-5l-.6-2.6-2.2-1.3-2.4.4-2-3.5 1.7-2v-2l-1.7-2 2-3.5 2.4.4 2.2-1.3Z M15.6 12a3.6 3.6 0 1 1-7.2 0 3.6 3.6 0 0 1 7.2 0Z')}<span>設定</span></button>
        </div>
      </div>
      <div class="wisp-toolbar">
        <nav aria-label="Wisp 首頁" class="wisp-home-nav">
          <button type="button" data-view="projects" aria-pressed="true">專案</button>
          <button type="button" data-view="tasks" aria-pressed="false">我的任務</button>
          <details data-case-notices hidden><summary><span role="status"></span></summary>
            <ul aria-label="案件待辦"></ul></details>
        </nav>
        <div class="wisp-project-tools">
          <button type="button" data-folders hidden>${icon('M20 12H4m7-7-7 7 7 7')}返回專案列表</button>
          <button type="button" data-archived-chats aria-pressed="false">${icon('M3 4h18v4H3Z M5 8v12h14V8 M10 12h4')}<span>已封存對話</span></button>
          <button type="button" data-new-project>${icon(folderPath + ' M12 10v7 M8.5 13.5h7')}新增專案對話</button>
          <button type="button" data-new-chat>${icon('M5 12h14 M12 5v14')}新對話</button>
        </div>
      </div>
      <p data-home-error role="alert" hidden></p>
      <div data-projects>
        <form data-project-form hidden>
          <label>專案名稱 <input name="project" maxlength="80" required></label>
          <button type="submit">建立對話</button>
          <button type="button" data-cancel>取消</button>
        </form>
        <div class="wisp-project-workspace">
          <aside data-project-rail hidden>
            <h2>切換專案</h2>
            <ul aria-label="切換專案"></ul>
          </aside>
          <div class="wisp-conversations">
            <div class="wisp-project-filters">
              <label class="wisp-category">
                <select aria-label="篩選專案類別" hidden></select>
                ${icon('m6 9 6 6 6-6')}
              </label>
              <label class="wisp-search">
                ${icon('M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0Z M15 15l6 6')}
                <input type="search" aria-label="搜尋已載入的類別、專案和對話" placeholder="搜尋類別、專案或對話" autocomplete="off">
              </label>
              <button type="button" data-toggle-sections hidden>全部收合</button>
            </div>
            <p role="status" aria-live="polite"></p>
            <ul class="wisp-project-list" aria-label="專案資料夾"></ul>
            <button type="button" data-more hidden>載入更多對話</button>
            <button type="button" data-retry hidden>重新讀取</button>
          </div>
          <aside data-review hidden aria-label="對話檢閱">
            <div class="wisp-review-header">
              <h2 tabindex="-1">對話檢閱</h2>
              <button type="button" data-resume>回到原對話</button>
              <button type="button" data-refresh-review>更新</button>
              <button type="button" data-close-review>關閉</button>
            </div>
            <div data-review-content aria-live="polite"></div>
          </aside>
        </div>
      </div>
      <div data-tasks hidden>
        <div class="wisp-catalogue-meta">
          <p role="status" aria-live="polite"></p>
          <button type="button" data-focus hidden aria-pressed="false">待我處理</button>
          <button type="button" data-archive hidden></button>
        </div>
        <ul aria-label="任務卡"></ul>
      </div>
    </section></div>`
  document.body.append(controls, home)
  const heading = home.querySelector('h1')
  const taskPanel = home.querySelector('[data-tasks]')
  const status = taskPanel.querySelector('[role=status]')
  const list = taskPanel.querySelector('ul')
  const launch = home.querySelector('[data-enter]')
  const settings = home.querySelector('[data-settings]')
  const projectPanel = home.querySelector('[data-projects]')
  const projectStatus = projectPanel.querySelector('[role=status]')
  const projectList = projectPanel.querySelector('.wisp-project-list')
  const search = projectPanel.querySelector('input[type=search]')
  const categoryFilter = projectPanel.querySelector('.wisp-project-filters select')
  const toggleSections = projectPanel.querySelector('[data-toggle-sections]')
  const rail = projectPanel.querySelector('[data-project-rail]')
  const review = projectPanel.querySelector('[data-review]')
  const reviewContent = review.querySelector('[data-review-content]')
  let selected = null
  let reviewGeneration = 0
  let followReview = false
  let lastReview = null
  let previewFirst = false
  const homeError = home.querySelector('[data-home-error]')
  const projectTools = home.querySelector('.wisp-project-tools')
  const foldersButton = projectTools.querySelector('[data-folders]')
  const archivedChats = projectTools.querySelector('[data-archived-chats]')
  const newChat = projectTools.querySelector('[data-new-chat]')
  const newProject = projectTools.querySelector('[data-new-project]')
  const form = projectPanel.querySelector('form')
  const more = projectPanel.querySelector('[data-more]')
  const retry = projectPanel.querySelector('[data-retry]')
  let view = 'projects'
  let projectScope
  let folder = null
  let archivedProjects = false
  let projectRows = []
  let projectFolders = []
  const collapsedCategories = new Set()
  let collapseStorageKey, foldSync, refreshSectionButtons
  let nextPage = null
  let projectLoad = 0
  let projectReadPending = false
  let actionPending = false
  const notices = home.querySelector('[data-case-notices]')
  const noticeList = notices.querySelector('ul')
  const noticeCount = notices.querySelector('[role=status]')
  const back = controls.querySelector('button')
  const reviewHost = review.parentElement
  const toggle = document.createElement('button')
  toggle.type = 'button'
  toggle.hidden = true
  toggle.textContent = '檢閱進度'
  review.id = 'wisp-review'
  toggle.setAttribute('aria-controls', review.id)
  toggle.setAttribute('aria-expanded', 'false')
  controls.append(toggle)
  let chatReview
  function clearChatReview() {
    chatReview = null
    window.clearInterval(watchChat)
    toggle.hidden = true
    closeReview()
    reviewHost.append(review)
  }

  // Never keep one conversation's decisions next to a different chat.
  function checkChatReview() {
    if (!chatReview) return
    const {bridge, scope, row} = chatReview
    if (window.wispHomeProjects !== bridge || scope !== bridge.scope()) return clearChatReview()
    if (bridge.currentSession?.() !== row.id) {
      if (!toggle.hidden) clearChatReview()
      return
    }
    if (!toggle.hidden) return
    toggle.hidden = false
    controls.append(review)
    if (window.matchMedia('(min-width: 1150px)').matches) inspect(row)
  }
  toggle.onclick = () => {
    checkChatReview()
    if (!chatReview || toggle.hidden) return
    if (review.hidden) inspect(chatReview.row, true)
    else closeReview(true)
  }
  review.addEventListener('keydown', event => {
    if (event.key === 'Escape' && chatReview) closeReview(true)
  })
  window.addEventListener('hashchange', checkChatReview)
  window.addEventListener('focus', checkChatReview)
  // Only watch the native host while the chat is open. Several desktop
  // navigation actions switch the focused session without changing the URL.
  let watchChat
  const archive = home.querySelector('[data-archive]')
  const attention = home.querySelector('[data-focus]')
  let pendingOnly = false
  let catalogue = []
  let archivedView = false
  let listing = false
  let noticeKey = null
  const states = {DRAFT:'草稿', PROPOSED:'待批准', REVIEW:'待檢閱', ACCEPTED:'已接受',
    DOCUMENT_SAVED:'文件已保存', APPLIED:'已套回本機', TERMINATION_UNKNOWN:'執行結果待確認', FAILED:'未完成', RUNNING:'執行中',
    REJECTED:'已拒絕', ROLLED_BACK:'已撤回', VERIFYING:'驗證中', WAITING_APPROVAL:'待批准',
    RECOVERY_REQUIRED:'待處理衝突', APPLYING:'套回中', ROLLING_BACK:'撤回中',
    WAITING_SCOPE_APPROVAL:'待批准範圍', WAITING_CHECKPOINT:'待確認階段', PROCESS_TERMINATED:'已停止',
    SCOPE_APPROVED:'可繼續', SCOPE_RECOVERY_REQUIRED:'待核對範圍', CANCEL_REQUESTED:'停止中'}
  const caseStates = {WAITING_EXTERNAL:'等待對方回覆', ACTION_REQUIRED_USER:'等待你確認',
    ACTION_REQUIRED_ASSISTANT:'Wisp 處理中', RESOLVED:'案件已結案'}
  const decisions = new Set(['PROPOSED','REVIEW','WAITING_APPROVAL','WAITING_CHECKPOINT',
    'WAITING_SCOPE_APPROVAL','SCOPE_RECOVERY_REQUIRED','TERMINATION_UNKNOWN','SCOPE_APPROVED'])
  const needsAttention = task => task.lifecycleState ? task.lifecycleState === 'ACTION_REQUIRED_USER' : decisions.has(task.status)
  const noticeDates = new Intl.DateTimeFormat('zh-TW', {dateStyle:'short',timeStyle:'short'})
  let generation = 0

  function chat(session) {
    clearChatReview()
    ++generation
    ++projectLoad
    projectReadPending = false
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
    title.className = 'wisp-task-title'
    title.textContent = projectRows.find(row => row.id === task.session || row.key === task.session)?.title ||
      task.title || '未命名任務'
    const state = document.createElement('small')
    state.textContent = notice && Number.isFinite(task.noticeAt)
      ? noticeDates.format(new Date(task.noticeAt * 1000))
      : caseStates[task.lifecycleState] || states[task.status] || task.status || ''
    const code = task.lifecycleState || task.status
    row.dataset.state = code
    if (needsAttention(task)) row.dataset.pending = ''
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

  function setHeading(name, isTab) {
    // The selected tab already names the top-level page. Keep its focus target for screen readers.
    heading.textContent = name
    heading.classList.toggle('wisp-sr-only', isTab)
  }

  function renderList() {
    const archivedCount = catalogue.filter(task => task.archived).length
    const current = catalogue.filter(task => Boolean(task.archived) === archivedView)
    const pending = current.filter(needsAttention)
    if (archivedView || !pending.length) pendingOnly = false
    const visible = pendingOnly ? pending : current
    attention.hidden = archivedView || !pending.length
    attention.textContent = '待我處理 ' + pending.length
    attention.setAttribute('aria-pressed', String(pendingOnly))
    archive.hidden = archivedCount === 0
    const prefix = document.createElement('span')
    prefix.className = 'wisp-wide'
    prefix.textContent = '查看'
    if (archivedView) archive.textContent = '返回未封存任務'
    else archive.replaceChildren(prefix, '已封存 ' + archivedCount)
    archive.setAttribute('aria-expanded', String(archivedView))
    if (view === 'tasks') setHeading(archivedView ? '已封存任務' : '我的任務', !archivedView)
    status.textContent = visible.length ? visible.length + (pendingOnly ? ' 張待處理' : ' 張任務卡') : '尚無未封存任務，可從對話開始交辦。'
    list.replaceChildren(...visible.map(task => cardRow(task)))
  }
  attention.onclick = () => {
    pendingOnly = !pendingOnly
    renderList()
  }
  archive.onclick = () => {
    archivedView = !archivedView
    renderList()
  }

  function setError(message = '') {
    homeError.textContent = message
    homeError.hidden = !message
  }

  function projectRow({label, taskHint, summary, isFolder, onClick}) {
    const row = document.createElement('li')
    const action = document.createElement('button')
    const caption = document.createElement('span')
    const title = document.createElement('span')
    title.textContent = label
    caption.className = 'wisp-project-caption'
    caption.append(title)
    if (taskHint || summary) {
      const detail = document.createElement('span')
      detail.className = 'wisp-project-summary'
      detail.textContent = [taskHint, summary].filter(Boolean).join(' · ')
      caption.append(detail)
    }
    row.className = isFolder ? 'wisp-project-folder' : 'wisp-project-chat'
    action.type = 'button'
    action.onclick = onClick
    if (isFolder) action.insertAdjacentHTML('afterbegin', icon(folderPath))
    action.append(caption)
    row.append(action)
    return row
  }

  function openConversation(row) {
    openFromProjects(bridge => bridge.open(projectScope, row.id), '無法開啟對話，請重新讀取後重試。', row)
  }

  function markSelection() {
    for (const button of projectList.querySelectorAll('[data-inspect]')) {
      const active = button.dataset.inspect === selected?.id
      button.setAttribute('aria-expanded', String(active))
      button.textContent = active ? '收合' : '檢閱'
      button.setAttribute('aria-label', button.textContent + '「' + button.dataset.label + '」')
    }
  }

  function closeReview(restoreFocus = false) {
    if (restoreFocus) (chatReview ? toggle : projectList.querySelector('[aria-expanded=true]'))?.focus()
    document.body.classList.remove('wisp-reading')
    toggle.setAttribute('aria-expanded', 'false')
    toggle.textContent = '檢閱進度'
    ++reviewGeneration
    selected = null
    followReview = false
    lastReview = null
    review.hidden = true
    reviewContent.replaceChildren()
    markSelection()
  }
  review.querySelector('[data-close-review]').onclick = () => closeReview(true)
  review.querySelector('[data-refresh-review]').onclick = () => inspect(selected)
  review.querySelector('[data-resume]').onclick = () => openConversation(selected)
  const compactSearch = window.matchMedia('(max-width: 520px)')
  function updateSearchHint() {
    search.placeholder = folder ? '搜尋這個專案的對話' : compactSearch.matches ? '搜尋' : '搜尋類別、專案或對話'
  }
  compactSearch.addEventListener('change', updateSearchHint)
  categoryFilter.onchange = renderProjects
  search.oninput = renderProjects
  home.addEventListener('keydown', event => {
    if (view !== 'projects') return
    if (event.key === 'Escape' && !review.hidden && event.target !== search) closeReview(true)
    if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey &&
        !event.target.closest('input,select,textarea,[contenteditable]')) {
      event.preventDefault()
      search.focus()
    }
  })

  function addText(parent, tag, value, className) {
    const el = document.createElement(tag)
    el.textContent = value
    if (className) el.className = className
    parent.append(el)
    return el
  }

  function renderCard(parent, task, first) {
    const card = document.createElement('details')
    card.open = first
    parent.append(card)
    const title = document.createElement('summary')
    card.append(title)
    const status = task.integration_status || task.status
    addText(title, 'small', task.delivery?.label || states[status] || '狀態待確認', 'wisp-review-state')
    const local = task.delivery?.kind === 'local'
    const engineeringTitle = local && !/[\u3400-\u9fff]/u.test(task.title) && /[\u3400-\u9fff]/u.test(selected?.title || '')
    addText(title, 'strong', engineeringTitle ? '修改了 ' + task.file_count + ' 個檔案' : task.title)
    if (!local) addText(card, 'p', task.next_step, 'wisp-review-next')
    const checks = []
    if (task.tests.required) checks.push(`檢查通過 ${task.tests.passed} / ${task.tests.required}`)
    if (task.manual_acceptance?.required)
      checks.push(`人工驗收 ${task.manual_acceptance.passed} / ${task.manual_acceptance.required}`)
    if (checks.length) addText(card, 'p', checks.join('　'), 'wisp-review-counts')
    for (const note of task.notes) {
      const source = note.source === 'gui' ? '手動紀錄' : note.source === 'delegated-operator' ? '代理紀錄' : '來源未明'
      addText(card, 'small', (note.kind === 'decision' ? '決定' : '待辦') + ' · ' + source)
      addText(card, 'p', note.text)
    }
    if (task.notes_truncated) addText(card, 'small', '完整紀錄可在原任務卡查看。')
    if (task.file_count) {
      addText(card, 'h3', `變更檔案 · ${task.file_count}`)
      for (const file of task.files) addText(card, 'code', file)
      if (task.file_count > task.files.length) addText(card, 'small', '其餘檔案請見原任務卡。')
    }
    if (task.diff) {
      const patch = document.createElement('details')
      card.append(patch)
      addText(patch, 'summary', task.diff_truncated ? '展開差異節錄' : '展開差異')
      const diff = document.createElement('pre')
      patch.append(diff)
      for (const line of task.diff.split('\n')) {
        const kind = line.startsWith('+') && !line.startsWith('+++') ? 'wisp-added' :
          line.startsWith('-') && !line.startsWith('---') ? 'wisp-removed' : ''
        addText(diff, 'span', line || ' ', kind)
      }
      if (task.diff_truncated) addText(patch, 'small', '僅列出前 8,000 字，完整差異請見原任務卡。')
    }
    if (local) {
      const origin = document.createElement('details')
      origin.className = 'wisp-review-origin'
      addText(origin, 'summary', '查看原始任務和套回範圍')
      if (engineeringTitle) addText(origin, 'p', task.title)
      addText(origin, 'p', task.next_step)
      card.append(origin)
    }
  }

  function renderHistory(parent, rows) {
    if (!rows?.length) return
    const panel = document.createElement('details')
    parent.append(panel)
    addText(panel, 'summary', '專案記憶 · 本人原句')
    addText(panel, 'small', '由模型分類，僅供回顧。請以最近的決定為準。')
    for (const row of rows) {
      const change = row.revises.length ? (row.partial ? ' · 部分修訂 ' : ' · 已取代 ') + row.revises.join('、') : ''
      addText(panel, 'small', row.kind + ' · ' + row.source + ' · ' + row.id + change)
      addText(panel, 'p', row.quote)
      if (row.prior) {
        const before = document.createElement('details')
        panel.append(before)
        addText(before, 'summary', '改口前的原句 · ' + row.prior.source)
        addText(before, 'p', row.prior.quote)
      }
    }
  }

  const changing = new Set(['RUNNING','VERIFYING','CANCEL_REQUESTED','APPLYING','ROLLING_BACK'])
  const readingReview = () => reviewContent.contains(document.activeElement) ||
    Boolean(reviewContent.querySelector('details details[open]'))

  function activeReview(row, bridge, scope) {
    if (review.hidden || selected !== row) return false
    if (window.wispHomeProjects !== bridge || bridge?.scope() !== scope || projectScope !== scope) {
      projectBridgeChanged()
      return false
    }
    if (chatReview && bridge.currentSession?.() !== row.id) {
      clearChatReview()
      return false
    }
    return true
  }

  const reviewCount = (count, more) => more ? `已讀取 ${count} 張任務卡，還有更多` : `已讀取全部 ${count} 張任務卡`

  function addReviewPager(parent, offset, hint, row, bridge, scope) {
    const pager = document.createElement('div')
    pager.dataset.reviewPager = ''
    parent.append(pager)
    const label = '載入較早的任務卡'
    const button = addText(pager, 'button', label)
    button.type = 'button'
    const status = addText(pager, 'p', '', 'wisp-review-hint')
    const paused = '已暫停自動更新。按「更新」回到最新。'
    button.onclick = async () => {
      if (button.disabled || !reviewContent.contains(button) || !activeReview(row, bridge, scope)) return
      // Invalidate an in-flight first-page poll before it can replace the list.
      const current = ++reviewGeneration
      followReview = false
      const focused = document.activeElement === button
      button.disabled = true
      button.textContent = '正在讀取較早的任務卡…'
      hint.textContent = reviewCount(offset, true)
      status.textContent = paused
      try {
        const result = await bridge.review(scope, row.id, offset)
        if (current !== reviewGeneration || !activeReview(row, bridge, scope)) return
        if (result.session_id !== row.id) throw new Error('WISP_HOME_REVIEW_CHANGED')
        const cards = document.createDocumentFragment()
        for (const task of result.tasks) renderCard(cards, task, false)
        const first = cards.querySelector('summary')
        // The reader may have scrolled or opened a diff while waiting.
        const top = review.scrollTop
        pager.before(cards)
        hint.textContent = reviewCount(offset + result.tasks.length, result.more)
        status.textContent = hint.textContent + '。' + paused
        if (result.more) {
          offset = result.next_offset
          button.textContent = label
          button.disabled = false
        } else button.remove()
        if (focused && document.activeElement === document.body) first?.focus({preventScroll:true})
        review.scrollTop = top
      } catch {
        if (current !== reviewGeneration || !activeReview(row, bridge, scope)) return
        status.textContent = '暫時無法讀取較早的任務卡。' + paused
        button.textContent = '重試' + label
        button.disabled = false
        if (focused && document.activeElement === document.body) button.focus({preventScroll:true})
      }
    }
  }

  async function inspect(row, focus = false, automatic = false) {
    previewFirst = false
    const current = ++reviewGeneration
    const bridge = window.wispHomeProjects
    const scope = projectScope
    followReview = false
    if (!automatic) {
      selected = row
      markSelection()
      review.hidden = false
      if (chatReview) {
        document.body.classList.add('wisp-reading')
        toggle.setAttribute('aria-expanded', 'true')
        toggle.textContent = '收起檢閱'
      }
      review.scrollTop = 0
      reviewContent.replaceChildren()
      addText(reviewContent, 'h3', row.title || '未命名對話')
      if (row.summary) addText(reviewContent, 'p', row.summary, 'wisp-review-description')
      addText(reviewContent, 'p', '正在讀取任務卡…', 'wisp-review-hint')
      if (focus) review.querySelector('h2').focus()
    }
    const hint = reviewContent.querySelector('.wisp-review-hint')
    try {
      const result = await bridge.review(scope, row.id)
      if (current !== reviewGeneration || !activeReview(row, bridge, scope)) return
      if (result.session_id !== row.id) throw new Error('WISP_HOME_REVIEW_CHANGED')
      // Keep an open patch or keyboard selection stable while its owner is reading.
      if (automatic && readingReview()) { followReview = true; return }
      const tasks = [...result.tasks].sort((a, b) => Number(needsAttention(b)) - Number(needsAttention(a)))
      followReview = !archivedProjects && tasks.some(task => changing.has(task.integration_status || task.status))
      const signature = JSON.stringify([tasks, result.history_quotes, result.more, result.next_offset])
      if (automatic && lastReview === signature) return
      lastReview = signature
      const cards = document.createDocumentFragment()
      tasks.forEach((task, index) => renderCard(cards, task, index === 0))
      const count = reviewCount(tasks.length, result.more)
      hint.textContent = tasks.length ? count + (followReview ? ' · 自動更新中' : '') : '這段對話還沒有任務卡。'
      if (result.more) {
        if (result.next_offset == null) hint.textContent += '。請更新工作區以讀取較早的任務卡。'
        else addReviewPager(cards, result.next_offset, hint, row, bridge, scope)
      }
      renderHistory(cards, result.history_quotes)
      for (const card of reviewContent.querySelectorAll(':scope > details')) card.remove()
      reviewContent.querySelector('[data-review-pager]')?.remove()
      const description = reviewContent.querySelector('.wisp-review-description')
      if (description) description.hidden = tasks.length > 0 && (tasks[0].delivery?.result === row.summary || /方向待確認|尚無足夠內容/.test(row.summary))
      reviewContent.append(cards)
    } catch {
      if (current !== reviewGeneration || !activeReview(row, bridge, scope)) return
      followReview = false
      hint.textContent = automatic ? '更新中斷，以下是上次紀錄。請按更新重試。' :
        '暫時無法讀取任務卡。可按更新重試，或回到原對話。'
    }
  }

  function conversationRow(row) {
    const label = row.title || '未命名對話'
    const item = projectRow({label, taskHint:row.task_hint, summary:row.summary, onClick:() => openConversation(row)})
    const button = addText(item, 'button', '檢閱')
    button.type = 'button'
    button.dataset.inspect = row.id
    button.dataset.label = label
    button.onclick = () => selected?.id === row.id && !review.hidden ? closeReview() : inspect(row, true)
    return item
  }

  const validRevision = value => Number.isSafeInteger(value) && value >= 0
  const validFolds = data => validRevision(data?.revision) && /^[a-f0-9]{32}$/.test(data.workspace) && Array.isArray(data.collapsed) &&
    data.collapsed.every(name => typeof name === 'string')
  const homeFoldKey = name => JSON.stringify([false,false,name || '未設類別'])
  const foldError = '收合狀態尚未同步，連線恢復後會再試。'

  function restoreCategoryFolds(scope) {
    collapsedCategories.clear()
    foldSync = {revision:null, queue:[], busy:false}
    collapseStorageKey = null
    try {
      // The native bridge scope also includes a transient gateway activation epoch.
      // Keep that epoch for request validation, but never for saved UI preferences.
      const parts = JSON.parse(scope)
      if (!Array.isArray(parts) || parts.length !== 3) return
      collapseStorageKey = 'wisp.project-folds.v1:' + JSON.stringify(parts.slice(0, 2))
      foldSync.workspace = localStorage.getItem(collapseStorageKey + ':workspace')
      const saved = JSON.parse(localStorage.getItem(collapseStorageKey) || '[]')
      if (Array.isArray(saved)) {
        for (const key of saved) {
          if (typeof key !== 'string') continue
          try {
            const parts = JSON.parse(key)
            if (Array.isArray(parts) && typeof parts[2] === 'string') collapsedCategories.add(key)
          } catch { /* Ignore a damaged entry without losing pending writes. */ }
        }
      }
      const queue = JSON.parse(localStorage.getItem(collapseStorageKey + ':pending') || '[]')
      if (Array.isArray(queue)) foldSync.queue = queue.filter(item => validRevision(item?.revision) &&
        item.changes && typeof item.changes === 'object' && !Array.isArray(item.changes) &&
        Object.keys(item.changes).length && Object.values(item.changes).every(value => typeof value === 'boolean'))
    } catch {
      setError('無法讀取上次的收合狀態。')
    }
  }

  function saveCategoryFolds() {
    if (!collapseStorageKey) return
    try {
      const pendingKey = collapseStorageKey + ':pending'
      if (foldSync.workspace) localStorage.setItem(collapseStorageKey + ':workspace', foldSync.workspace)
      if (foldSync.queue.length) localStorage.setItem(pendingKey, JSON.stringify(foldSync.queue))
      else localStorage.removeItem(pendingKey)
      if (collapsedCategories.size) localStorage.setItem(collapseStorageKey, JSON.stringify([...collapsedCategories]))
      else localStorage.removeItem(collapseStorageKey)
    } catch {
      setError('無法在本機儲存收合狀態。')
    }
  }

  function queueFolds(entries, initialize = false) {
    if (initialize && entries.length > 256) {
      setError('本機已收合的類別超過 256 個，無法一次匯入。')
      return false
    }
    // Keep just the final choice per category while offline. Never mutate
    // a batch awaiting its acknowledgement or change its base revision.
    const tail = foldSync.queue.at(-1)
    if (tail && !initialize && !tail.initialize && tail !== foldSync.sending && tail.revision === foldSync.revision) {
      entries = [...new Map([...Object.entries(tail.changes), ...entries])]
      foldSync.queue.pop()
    }
    for (let i = 0; i < entries.length; i += 256) {
      const changes = Object.fromEntries(entries.slice(i, i + 256))
      foldSync.queue.push({revision:foldSync.revision, changes, ...(initialize ? {initialize:true} : {})})
    }
    return true
  }

  function acceptFolds(data) {
    const state = foldSync
    if (state.workspace && state.workspace !== data.workspace) {
      state.queue = []
      state.revision = 0
    }
    state.workspace = data.workspace
    if (data.revision < state.revision) data = state.snapshot
    state.snapshot = data
    const first = state.revision === null
    state.revision = data.revision
    // The old local list also stores the sidebar and archive. Only migrate the active home.
    const local = [...collapsedCategories].filter(key => key.startsWith('[false,false,'))
    if (first && !data.revision && local.length && !state.queue.length) {
      const entries = local.map(key => JSON.parse(key)[2]).map(name => [name === '未設類別' ? '' : name, true])
      if (!queueFolds(entries, true)) {
        state.revision = null
        return
      }
    }
    for (const key of local) collapsedCategories.delete(key)
    for (const name of data.collapsed) collapsedCategories.add(homeFoldKey(name))
    // Keep later clicks visible while an earlier request is being acknowledged.
    for (const {changes} of state.queue) {
      for (const [name, folded] of Object.entries(changes)) {
        if (folded) collapsedCategories.add(homeFoldKey(name))
        else collapsedCategories.delete(homeFoldKey(name))
      }
    }
    saveCategoryFolds()
    refreshSectionButtons?.()
  }

  async function syncFolds(read = false) {
    const state = foldSync, bridge = window.wispHomeProjects, scope = projectScope
    const current = () => state === foldSync && bridge === window.wispHomeProjects && scope === bridge.scope()
    if (!bridge?.folds || state?.revision == null || state.busy || !current()) return
    state.busy = true
    try {
      while (read || state.queue.length) {
        const sent = state.queue[0], workspace = state.workspace
        state.sending = sent
        const data = await bridge.folds(scope, sent && {...sent, workspace})
        if (!current() || workspace !== state.workspace) return
        if (!validFolds(data)) throw Error('WISP_HOME_FOLDS_INVALID')
        read = false
        if (!sent && state.workspace === data.workspace && data.revision === state.revision) continue
        if (sent) {
          if (!Array.isArray(data.accepted)) throw Error('WISP_HOME_FOLDS_INVALID')
          state.queue.shift()
          // Advance rapid repeated clicks only for acknowledged keys. Unrelated
          // edits keep their original base so a newer remote change wins.
          state.queue = state.queue.flatMap(item => {
            if (item.revision !== sent.revision) return [item]
            const same = [], other = []
            for (const [name, value] of Object.entries(item.changes)) {
              const updated = data.accepted.includes(name)
              if (updated) same.push([name,value])
              else other.push([name,value])
            }
            const next = []
            if (same.length) next.push({revision:data.revision, changes:Object.fromEntries(same)})
            if (other.length) next.push({revision:item.revision, changes:Object.fromEntries(other)})
            return next
          })
        }
        acceptFolds(data)
        if (homeError.textContent === foldError) setError()
      }
    } catch {
      // A failed poll leaves the last known preferences visible. Writes stay queued.
      if (current() && state.queue.length && homeError.hidden) setError(foldError)
    } finally {
      state.sending = null
      state.busy = false
    }
  }

  function pollFolds() {
    if (document.hidden || home.hidden || view !== 'projects' || folder || archivedProjects) return
    if (!retry.hidden && !projectFolders.length && !projectRows.length && window.wispHomeProjects) loadProjects()
    else syncFolds(true)
  }

  const categoryName = row => row.category || '未設類別'

  function folderSections(rows, inRail, revealMatches = false) {
    const sections = new Map()
    for (const row of rows) {
      // The unfiled conversation shortcut is not a project.
      const name = row.group === null ? null : categoryName(row)
      if (!sections.has(name)) sections.set(name, [])
      const item = projectRow({label:row.project,isFolder:true,onClick:() => selectFolder(row)})
      if (inRail && row.group === folder.group) item.firstChild.setAttribute('aria-current','page')
      sections.get(name).push(item)
    }
    const toggles = []
    const anyOpen = () => toggles.some(({list}) => !list.hidden)
    const updateLabel = () => {
      toggleSections.textContent = anyOpen() ? '全部收合' : '全部展開'
    }
    const shared = !inRail && !archivedProjects && !revealMatches
    const save = changed => {
      if (shared && foldSync.revision !== null) {
        queueFolds(changed.map(({name,list}) => [name === '未設類別' ? '' : name, list.hidden]))
      }
      saveCategoryFolds()
      if (shared) syncFolds()
    }
    refreshSectionButtons = shared ? () => {
      for (const {key,show} of toggles) show(!collapsedCategories.has(key))
      updateLabel()
    } : null
    const result = Array.from(sections, ([name, items], index) => {
      if (name === null) return items[0]
      const section = document.createElement('li')
      section.className = 'wisp-project-section'
      const title = addText(section, inRail ? 'h3' : 'h2', '')
      const button = addText(title, 'button', '', 'wisp-section-toggle')
      button.type = 'button'
      button.insertAdjacentHTML('afterbegin', icon('m9 6 6 6-6 6'))
      addText(button, 'strong', name)
      addText(button, 'span', String(items.length))
      const list = document.createElement('ul')
      list.id = 'wisp-category-' + (inRail ? 'rail-' : '') + index
      list.setAttribute('aria-label', name + '的專案')
      list.append(...items)
      section.append(list)
      button.setAttribute('aria-controls', list.id)
      const key = JSON.stringify([archivedProjects, inRail, name])
      const show = open => {
        list.hidden = !open
        button.setAttribute('aria-expanded', String(open))
      }
      show(revealMatches || !collapsedCategories.has(key))
      const expand = open => {
        show(open)
        if (revealMatches) return
        if (open) collapsedCategories.delete(key)
        else collapsedCategories.add(key)
      }
      const toggle = {list, name, key, show, expand}
      toggles.push(toggle)
      button.onclick = () => {
        expand(list.hidden)
        if (!revealMatches) save([toggle])
        if (!inRail) updateLabel()
      }
      return section
    })
    toggleSections.hidden = inRail || revealMatches || toggles.length < 2
    if (toggleSections.hidden) toggleSections.onclick = null
    else {
      toggleSections.onclick = () => {
        const open = !anyOpen()
        for (const toggle of toggles) toggle.expand(open)
        save(toggles)
        updateLabel()
      }
      updateLabel()
    }
    return result
  }

  function renderProjects() {
    if (view !== 'projects') return
    setHeading(folder?.project || (archivedProjects ? '已封存對話' : '專案'), !folder && !archivedProjects)
    foldersButton.hidden = !folder
    archivedChats.hidden = Boolean(folder)
    archivedChats.querySelector('span').textContent = archivedProjects ? '返回未封存對話' : '已封存對話'
    archivedChats.setAttribute('aria-pressed', String(archivedProjects))
    newChat.hidden = archivedProjects
    newProject.hidden = archivedProjects || Boolean(folder)
    projectList.setAttribute('aria-label', folder ? `${folder.project}的對話` : '專案資料夾')
    const groups = new Map(projectFolders.map(row => [row.group, row]))
    for (const row of projectRows) {
      if (!groups.has(row.group)) groups.set(row.group, {
        group:row.group,project:row.project || '未分類',category:row.category
      })
    }
    home.classList.toggle('wisp-in-project', Boolean(folder))
    rail.hidden = !folder
    updateSearchHint()
    const query = search.value.trim().toLocaleLowerCase()
    const matches = text => text?.toLocaleLowerCase().includes(query)
    const found = row => matches(row.title) || matches(row.summary)
    const folders = [...groups.values()].sort((a,b) => Number(a.group === null) - Number(b.group === null))
    const categories = new Set(folders.map(categoryName))
    const current = categoryFilter.value
    categoryFilter.hidden = Boolean(folder) || !folders.some(row => row.category)
    categoryFilter.replaceChildren(new Option('全部類別',''), ...Array.from(categories, name => new Option(name,name)))
    if (categories.has(current)) categoryFilter.value = current
    const filter = categoryFilter.hidden ? '' : categoryFilter.value
    const matchingGroups = new Set(query ? projectRows.filter(found).map(row => row.group) : [])
    const rows = folder ? projectRows.filter(row => row.group === folder.group && (!query || found(row)))
      : folders.filter(row => (!filter || filter === categoryName(row)) &&
          (!query || matches(row.project) || (row.group !== null && matches(categoryName(row))) || matchingGroups.has(row.group)))
    rail.querySelector('ul').replaceChildren(...(folder ? folderSections(folders, true) : []))
    projectList.replaceChildren(...(folder ? rows.map(conversationRow) : folderSections(rows, false, Boolean(query || filter))))
    markSelection()
    if (projectReadPending) projectStatus.textContent = '正在讀取專案對話…'
    else if (retry.hidden) projectStatus.textContent = query || filter ?
      (rows.length ? `已載入的${folder ? '對話' : '專案'}中有 ${rows.length} 筆符合` : '已載入的內容中沒有相符項目。')
      : rows.length ? '' : nextPage !== null ? '可載入更多對話。' : folder ? '這個專案還沒有對話。' : '目前沒有對話。'
    more.hidden = nextPage === null
    more.disabled = projectReadPending
    if (selected && !rows.some(row => row.id === selected.id)) closeReview()
    if (folder && previewFirst && !projectReadPending && rows.length) {
      previewFirst = false
      if (!archivedProjects && window.matchMedia('(min-width: 1000px)').matches) inspect(rows[0])
    }
  }

  function selectFolder(value) {
    closeReview()
    previewFirst = Boolean(value)
    const query = search.value.trim().toLocaleLowerCase()
    if (folder || !value || value.project.toLocaleLowerCase().includes(query) ||
        categoryName(value).toLocaleLowerCase().includes(query)) search.value = ''
    if (folder && value && categoryFilter.value !== categoryName(value)) categoryFilter.value = ''
    folder = value && {group:value.group,project:value.project}
    if (!folder) pollFolds()
    form.hidden = true
    setError()
    renderProjects()
    heading.focus({preventScroll:true})
  }

  async function loadProjects(offset = 0) {
    if (projectReadPending || home.hidden || view !== 'projects') return
    const bridge = window.wispHomeProjects
    retry.hidden = true
    if (!bridge) {
      folder = null
      search.value = ''
      projectRows = []
      projectFolders = []
      nextPage = null
      renderProjects()
      projectStatus.textContent = '正在連接 Wisp 專案…'
      return
    }
    const scope = bridge.scope()
    if (projectScope !== scope) {
      if (projectScope !== undefined) folder = null
      search.value = ''
      form.reset()
      form.hidden = true
      projectScope = scope
      restoreCategoryFolds(scope)
      projectRows = []
      projectFolders = []
      nextPage = null
      offset = 0
    }
    const current = ++projectLoad
    projectReadPending = true
    renderProjects()
    try {
      const page = await bridge.list(scope, offset, archivedProjects)
      if (projectLoad !== current) return
      if (bridge !== window.wispHomeProjects || bridge.scope() !== scope) return projectBridgeChanged()
      const loaded = new Map((offset ? projectRows : []).map(row => [row.key,row]))
      for (const row of page.items) loaded.set(row.key, row)
      projectRows = [...loaded.values()]
      const folders = new Map((offset ? projectFolders : []).map(row => [row.group,row]))
      for (const row of page.projects ?? []) folders.set(row.group, row)
      projectFolders = [...folders.values()]
      nextPage = page.next_offset ?? null
      if (!archivedProjects && !offset) {
        if (bridge.folds && validFolds(page.project_folds)) {
          acceptFolds(page.project_folds)
          syncFolds()
        } else foldSync.revision = null
      }
    } catch {
      if (projectLoad !== current) return
      retry.hidden = false
      retry.onclick = () => loadProjects(offset)
      projectStatus.textContent = '暫時無法讀取專案對話。'
    } finally {
      if (projectLoad === current) {
        projectReadPending = false
        renderProjects()
        if (more.hidden && document.activeElement === more) heading.focus({preventScroll:true})
      }
    }
  }

  function projectBridgeChanged() {
    if (home.hidden) return checkChatReview()
    if (view !== 'projects') return
    closeReview()
    previewFirst = Boolean(folder)
    ++projectLoad
    projectReadPending = false
    loadProjects()
    if (!window.wispHomeProjects) {
      clearTimeout(bridgeTimer)
      bridgeTimer = setTimeout(() => {
        if (window.wispHomeProjects || view !== 'projects' || home.hidden) return
        retry.hidden = false
        retry.onclick = projectBridgeChanged
        projectStatus.textContent = 'Wisp 專案暫時無法連線。可從對話開啟 Wisp 工作區。'
      }, 5000)
    }
  }
  let bridgeTimer

  async function openFromProjects(run, error, row = null) {
    if (actionPending) return
    const bridge = window.wispHomeProjects
    setError()
    if (!bridge) {
      setError('Wisp 專案暫時無法連線。')
      return
    }
    actionPending = true
    try {
      const scope = projectScope
      await run(bridge)
      if (bridge !== window.wispHomeProjects || scope !== bridge.scope()) return projectBridgeChanged()
      chat(null)
      if (row && bridge.currentSession) {
        chatReview = {bridge, scope, row}
        watchChat = window.setInterval(checkChatReview, 250)
        checkChatReview()
      }
      form.reset()
      form.hidden = true
    } catch {
      setError(error)
    } finally {
      actionPending = false
    }
  }

  async function loadTasks() {
    const current = ++generation
    status.textContent = '正在讀取任務…'
    list.replaceChildren()
    attention.hidden = true
    archive.hidden = true
    try {
      const tasks = await window.wispDesktop.tasks()
      if (current !== generation) return
      catalogue = tasks
      renderList()
      renderNotices(catalogue)
    } catch {
      if (current !== generation) return
      status.textContent = '暫時無法讀取任務。'
      const retryButton = document.createElement('button')
      retryButton.type = 'button'
      retryButton.textContent = '重新讀取'
      retryButton.onclick = loadTasks
      status.append(' ', retryButton)
    }
  }

  function changeView(value, focus = true) {
    clearChatReview()
    home.classList.remove('wisp-in-project')
    view = value
    document.body.classList.remove('wisp-in-chat')
    controls.hidden = true
    workbench.inert = true
    home.hidden = false
    projectPanel.hidden = projectTools.hidden = view !== 'projects'
    taskPanel.hidden = view !== 'tasks'
    for (const button of home.querySelectorAll('[data-view]'))
      button.setAttribute('aria-pressed', String(button.dataset.view === view))
    setError()
    if (view === 'projects') projectBridgeChanged()
    else {
      setHeading(archivedView ? '已封存任務' : '我的任務', !archivedView)
      loadTasks()
    }
    if (focus) heading.focus({preventScroll:true})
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
      if (view !== 'tasks' || list.contains(focus) || JSON.stringify(tasks) === JSON.stringify(catalogue)) return
      catalogue = tasks
      renderList()
    } catch {
      // Keep the last snapshot visible until this profile can be read again.
    } finally {
      listing = false
    }
  }
  const create = target => openFromProjects(bridge => bridge.create(projectScope, target),
    '無法完成新對話。請檢查專案名稱後重試。')
  for (const button of home.querySelectorAll('[data-view]'))
    button.onclick = () => changeView(button.dataset.view)
  window.addEventListener('wisp-home-projects-change', projectBridgeChanged)
  window.addEventListener('focus', pollFolds)
  window.addEventListener('online', pollFolds)
  document.addEventListener('visibilitychange', pollFolds)
  foldersButton.onclick = () => selectFolder(null)
  archivedChats.onclick = () => {
    archivedProjects = !archivedProjects
    search.value = ''
    projectRows = []
    projectFolders = []
    nextPage = null
    projectBridgeChanged()
    heading.focus({preventScroll:true})
  }
  more.onclick = () => loadProjects(nextPage)
  newChat.onclick = () => create(folder)
  newProject.onclick = () => {
    form.hidden = false
    form.elements.project.focus()
  }
  form.querySelector('[data-cancel]').onclick = () => {
    form.hidden = true
    form.reset()
    newProject.focus()
  }
  form.onsubmit = event => {
    event.preventDefault()
    const project = form.elements.project.value.trim()
    if (project) create({project})
  }
  settings.onclick = () => {
    if (window.wispHomeProjects)
      openFromProjects(bridge => bridge.settings(), '無法開啟設定，請重試。')
    else {
      location.hash = '/settings'
      chat(null)
    }
  }
  launch.onclick = () => chat(null)
  back.onclick = () => changeView(view)
  window.setInterval(() => {
    refresh()
    pollFolds()
    if (home.hidden) checkChatReview()
    if ((home.hidden && !chatReview) || view !== 'projects') return
    if (window.wispHomeProjects?.scope() !== projectScope) projectBridgeChanged()
    else if (selected && followReview && !document.hidden && !readingReview()) inspect(selected, false, true)
  }, 15000)
  changeView('projects', !location.hash)
  refresh()
}
