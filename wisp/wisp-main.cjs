// Wisp owns the native application identity, task catalogue and profile. The
// installed desktop engine supplies the local chat renderer and native IPC.
const {DatabaseSync} = require('node:sqlite')
const {existsSync, readFileSync} = require('node:fs')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const {homedir} = require('node:os')
const {execFile} = require('node:child_process')
const {promisify} = require('node:util')

function cards(home) {
  const dbPath = path.join(home, 'plugin-data/wisp-core/tasks.sqlite3')
  if (!existsSync(dbPath)) return []
  const tasks = new DatabaseSync(dbPath, {readOnly: true})
  let chats
  try {
    const chatPath = path.join(home, 'state.db')
    chats = existsSync(chatPath) && new DatabaseSync(chatPath, {readOnly: true})
    // Profiles created before Hermes added soft archiving have no archived column.
    const supportsArchive = chats && chats.prepare('PRAGMA table_info(sessions)').all().some(column => column.name === 'archived')
    const session = chats && chats.prepare(supportsArchive
      ? 'SELECT title, archived FROM sessions WHERE id=?' : 'SELECT title, 0 AS archived FROM sessions WHERE id=?')
    // The native catalogue also works with profiles that have yet to open a case.
    const supportsCases = tasks.prepare("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='case_lifecycles'").get()
    const lifecycle = supportsCases ? "json_extract(c.body,'$.lifecycle_state')" : 'NULL'
    const caseJoin = supportsCases ? 'LEFT JOIN case_lifecycles c ON c.task_id=t.id AND c.session_id=t.session' : ''
    const supportsNotices = tasks.prepare("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='case_notice_events'").get()
    const noticeAt = supportsNotices
      ? '(SELECT occurred_at FROM case_notice_events WHERE task_id=t.id ORDER BY case_version DESC LIMIT 1)'
      : (supportsCases ? "json_extract(c.body,'$.updated_at')" : 'NULL')
    return tasks.prepare(`SELECT t.session, json_extract(t.body,'$.objective') AS objective,
        json_extract(t.body,'$.status') AS status, CASE WHEN json_extract(t.body,'$.integration.status')='APPLIED' AND
          (json_extract(t.body,'$.integration.kind')='profile_delivery'
           OR json_type(t.body,'$.completion.source_apply_required')='false')
          THEN 'DOCUMENT_SAVED' ELSE json_extract(t.body,'$.integration.status') END AS applied,
        ${lifecycle} AS lifecycle_state, ${noticeAt} AS notice_at
      FROM tasks t ${caseJoin} ORDER BY t.rowid DESC`).all().map(row => {
      const chat = session && session.get(row.session)
      return {objective: String(row.objective || ''), status: row.applied || row.status, lifecycleState: row.lifecycle_state, noticeAt: row.notice_at,
        title: chat?.title || String(row.objective || '').slice(0, 100), session: chat ? row.session : null, archived: chat?.archived === 1}
    })
  } finally {
    if (chats) chats.close()
    tasks.close()
  }
}

function wslCards() {
  // The catalogue runs inside Ubuntu so SQLite retains native locking.
  const config = JSON.parse(readFileSync(path.join(homedir(), '.config/wisp/config.json'), 'utf8'))
  if (config.schema_version !== 1 || !path.isAbsolute(config.hermes_home)) throw new Error('WISP_PROFILE')
  return cards(config.hermes_home)
}

function desktop() {
  const {app, ipcMain} = require('electron')
  const windows = process.platform === 'win32'
  const root = app.getAppPath()
  const entry = pathToFileURL(path.join(root, 'dist/index.html')).href
  const localMain = frame => frame && !frame.parent && frame.url.split('#')[0] === entry
  const appId = 'org.momonong.wisp'
  const icon = path.join(process.resourcesPath, 'icon.ico')
  app.setName('Wisp')
  if (!windows) app.setDesktopName('wisp.desktop')
  if (windows) app.once('ready', () => app.setAppUserModelId(appId))

  ipcMain.handle('wisp:list-tasks', async event => {
    if (!localMain(event.senderFrame)) throw new Error('WISP_DESKTOP_FRAME')
    if (!windows) return cards(process.env.HERMES_HOME)
    const script = process.env.WISP_WSL_CATALOGUE
    if (!script) return []
    try {
      const {stdout} = await promisify(execFile)(
        path.join(process.env.SystemRoot, 'System32', 'wsl.exe'),
        ['-d', 'Ubuntu', '--exec', '/usr/bin/node', script, '--wsl-catalogue'],
        {encoding:'utf8', windowsHide:true, timeout:5000, maxBuffer:4 * 1024 * 1024}
      )
      return JSON.parse(stdout)
    } catch {
      throw new Error('WISP_CATALOGUE_UNAVAILABLE')
    }
  })

  app.on('browser-window-created', (_, win) => {
    if (windows) {
      win.setIcon(icon)
      win.setAppDetails({
        appId, appIconPath: icon, relaunchDisplayName: 'Wisp',
        relaunchCommand: process.env.WISP_WINDOWS_RELAUNCH,
      })
    }
    win.webContents.on('did-finish-load', () => {
      if (localMain(win.webContents.mainFrame)) win.setTitle('Wisp')
    })
    win.on('page-title-updated', (event, title) => {
      if (!localMain(win.webContents.mainFrame)) return
      event.preventDefault()
      win.setTitle(title === 'Hermes' || title === 'Wisp' ? 'Wisp' : 'Wisp · ' + title)
    })
  })

  import(pathToFileURL(path.join(root, 'dist/electron-main.mjs')).href)
    .catch(error => { console.error(error); app.exit(1) })
}

if (process.versions.electron) desktop()
else if (process.platform === 'linux' && process.argv[2] === '--wsl-catalogue') {
  process.stdout.write(JSON.stringify(wslCards()))
}
