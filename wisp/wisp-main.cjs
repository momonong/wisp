// Wisp owns the native application identity, task catalogue and profile. The
// installed desktop engine supplies the local chat renderer and native IPC.
const {app, ipcMain} = require('electron')
const {DatabaseSync} = require('node:sqlite')
const {existsSync} = require('node:fs')
const path = require('node:path')
const {pathToFileURL} = require('node:url')

app.setName('Wisp')
app.setDesktopName('wisp.desktop')
const entry = pathToFileURL(path.join(app.getAppPath(), 'dist/index.html')).href
const home = process.env.HERMES_HOME

function localMain(frame) {
  return frame && !frame.parent && frame.url.split('#')[0] === entry
}

function cards() {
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
        json_extract(t.body,'$.status') AS status, json_extract(t.body,'$.integration.status') AS applied,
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

ipcMain.handle('wisp:list-tasks', event => {
  if (!localMain(event.senderFrame)) throw new Error('WISP_DESKTOP_FRAME')
  return cards()
})

app.on('browser-window-created', (_, win) => {
  win.webContents.on('did-finish-load', () => {
    if (localMain(win.webContents.mainFrame)) win.setTitle('Wisp')
  })
  win.on('page-title-updated', (event, title) => {
    if (!localMain(win.webContents.mainFrame)) return
    event.preventDefault()
    win.setTitle(title === 'Hermes' || title === 'Wisp' ? 'Wisp' : 'Wisp · ' + title)
  })
})

import(pathToFileURL(path.join(app.getAppPath(), 'dist/electron-main.mjs')).href)
  .catch(() => app.exit(1))
