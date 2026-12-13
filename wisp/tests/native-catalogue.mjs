// Exercise the native home renderer with fixture project and task snapshots.
// Run with WISP_PLAYWRIGHT_ROOT pointing to a project with Playwright.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFile} from 'node:fs/promises'

const require = createRequire(import.meta.url)
const {chromium} = require(require.resolve('playwright', {paths: [process.env.WISP_PLAYWRIGHT_ROOT || process.cwd()]}))
const assets = new Map()
for (const name of ['wisp-home.js', 'wisp-home.css', 'pwa/wisp-icon-512.png']) {
  assets.set(name, await readFile(new URL('../' + name, import.meta.url)))
}
const browser = await chromium.launch({executablePath:process.env.WISP_CHROME || '/usr/bin/google-chrome'})
try {
  const page = await browser.newPage({reducedMotion:'reduce'})
  page.setDefaultTimeout(3500)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/*', route => {
    const path = new URL(route.request().url()).pathname.slice(1)
    if (!path) return route.fulfill({contentType:'text/html',body:
      '<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<link rel="stylesheet" href="/wisp-home.css"><script src="/wisp-home.js"></script><div id="root"></div></html>'})
    if(path==='assets/icon.png') return route.fulfill({contentType:'image/png',body:assets.get('pwa/wisp-icon-512.png')})
    if(!assets.has(path)) return route.abort()
    return route.fulfill({contentType:path.endsWith('.js')?'text/javascript':'text/css',body:assets.get(path)})
  })
  await page.addInitScript(() => {
    window.rows = [
      {session:'morning',title:'週末露營裝備檢查表',status:'REVIEW'},
      {session:'r2',title:'社區圖書館借閱書單',status:'APPLIED'},
      {session:'r3',title:'咖啡機維修進度',status:'APPLIED',lifecycleState:'WAITING_EXTERNAL'},
      {session:'r4',title:'工作坊器材借用',status:'APPLIED',lifecycleState:'ACTION_REQUIRED_USER',noticeAt:1796000000},
      {session:'r5',title:'週五的通勤安排',status:'DRAFT'},
      {session:'r6',title:'封存的草稿',archived:true,status:'REVIEW'},
      {session:null,title:'離線測試收據',status:'TERMINATION_UNKNOWN'}
    ]
    window.wispDesktop={tasks:async()=>window.rows}
    window.creates=[]
    window.failCreate=true
    window.wispHomeProjects={
      scope:()=> 'fixture',
      list:async(_scope,offset,archived)=>{
        if(archived)return {items:[
          {id:'r6',key:'r6',group:'manual:study',project:'研究',title:'封存的草稿'}
        ],next_offset:null}
        const projects=[{group:'hermes:lab',project:'工作坊'},{group:'hermes:empty',project:'空的專案'}]
        if(offset===0)return {projects,items:[
          {id:'r4',key:'r4',group:'hermes:lab',project:'工作坊',title:'安排器材借用',summary:'核對可借用時段並保存聯絡紀錄'},
          {id:'r2',key:'r2',group:null,project:null,title:'查找圖書館藏書'}
        ],next_offset:2}
        return {projects,items:[
          {id:'r3',key:'r3',group:'hermes:lab',project:'工作坊',title:'跟進設備維修'}
        ],next_offset:null}
      },
      open:async(_scope,id)=>{location.hash='/'+id},
      create:async(_scope,target)=>{
        window.creates.push(target)
        if(window.failCreate){window.failCreate=false;throw Error('TRANSIENT')}
        location.hash='/new-dialog'
      },
      settings:()=>{location.hash='/settings'}
    }
  })
  await page.goto('https://wisp.invalid/')
  const home=page.locator('#wisp-home')
  const folders=home.getByRole('list',{name:'專案資料夾'})
  await folders.getByRole('button',{name:'工作坊'}).waitFor()
  assert.equal(await home.getByRole('heading',{name:'專案'}).count(),1)
  assert.equal(await home.getByRole('list',{name:'任務卡'}).count(),0)
  assert.equal(await home.getByRole('textbox',{name:'專案名稱'}).count(),0)
  await folders.getByRole('button',{name:'工作坊'}).click()
  const conversations=home.getByRole('list',{name:'工作坊的對話'})
  await conversations.getByText('安排器材借用').waitFor()
  await conversations.getByText('核對可借用時段並保存聯絡紀錄').waitFor()
  await home.getByRole('button',{name:'載入更多對話'}).click()
  await conversations.getByText('跟進設備維修').waitFor()
  await conversations.getByText('安排器材借用').click()
  assert.equal(new URL(page.url()).hash,'#/r4')
  await page.locator('#wisp-controls button').click()
  await conversations.getByText('安排器材借用').waitFor()
  await home.getByRole('button',{name:'新對話',exact:true}).click()
  await home.getByRole('alert').getByText(/無法完成新對話/).waitFor()
  await home.getByRole('button',{name:'新對話',exact:true}).click()
  await page.locator('#wisp-controls button').waitFor()
  assert.equal(new URL(page.url()).hash,'#/new-dialog')
  assert.deepEqual(await page.evaluate(()=>window.creates),
    [{group:'hermes:lab',project:'工作坊'},{group:'hermes:lab',project:'工作坊'}])
  await page.locator('#wisp-controls button').click()
  await home.getByRole('button',{name:'返回專案列表'}).click()
  await home.getByRole('button',{name:'已封存對話',exact:true}).click()
  await folders.getByRole('button',{name:'研究'}).click()
  await home.getByText('封存的草稿').waitFor()
  assert.equal(await home.getByRole('button',{name:'新對話',exact:true}).count(),0)
  await home.getByRole('button',{name:'返回專案列表'}).click()
  await home.getByRole('button',{name:'返回未封存對話'}).click()
  await folders.getByRole('button',{name:'空的專案'}).click()
  await home.getByText('這個專案還沒有對話。', {exact:true}).waitFor({state:'hidden'})
  await home.getByRole('button',{name:'載入更多對話'}).click()
  await home.getByText('這個專案還沒有對話。',{exact:true}).waitFor()
  await home.getByRole('button',{name:'返回專案列表'}).click()
  await home.getByRole('button',{name:'新增專案對話'}).click()
  await home.getByRole('textbox',{name:'專案名稱'}).fill('新的專案')
  await home.getByRole('button',{name:'建立對話'}).click()
  await page.locator('#wisp-controls button').waitFor()
  assert.deepEqual(await page.evaluate(()=>window.creates.at(-1)),{project:'新的專案'})
  await page.locator('#wisp-controls button').click()
  await home.getByRole('button',{name:'設定',exact:true}).click()
  await page.locator('#wisp-controls button').waitFor()
  assert.equal(new URL(page.url()).hash,'#/settings')
  await page.locator('#wisp-controls button').click()
  await home.getByRole('button',{name:'我的任務',exact:true}).click()
  const list=home.getByRole('list',{name:'任務卡'})
  const filter=home.getByRole('button',{name:/待我處理/})
  await list.getByText('週末露營裝備檢查表').waitFor()
  assert.equal(await list.getByRole('button').count(),6)
  assert.equal(await filter.count(),1)
  const output=process.env.WISP_TEST_OUTPUT
  for (const [width,height,scheme] of [[1440,900,'light'],[1024,800,'dark'],[768,940,'light'],[390,844,'dark'],[375,740,'light'],[740,375,'dark']]) {
    await page.setViewportSize({width,height})
    await page.emulateMedia({colorScheme:scheme})
    await page.evaluate(()=>document.fonts.ready)
    assert(await home.evaluate(el=>el.scrollWidth<=el.clientWidth))
    await home.getByRole('button',{name:'專案',exact:true}).click()
    await folders.getByRole('button',{name:'工作坊'}).waitFor()
    assert(await home.evaluate(el=>el.scrollWidth<=el.clientWidth))
    assert(await folders.locator('button').evaluateAll(nodes=>nodes.every(el=>el.getBoundingClientRect().height>=44)))
    await home.getByRole('button',{name:'我的任務',exact:true}).click()
    await list.getByText('週末露營裝備檢查表').waitFor()
    assert(await list.locator('button').evaluateAll(nodes=>nodes.every(el=>el.getBoundingClientRect().height>=44)))
    if (output) await page.screenshot({path:output+'/catalogue-'+width+'.png'})
  }
  await filter.click()
  assert.equal(await filter.getAttribute('aria-pressed'),'true')
  assert.equal(await list.getByRole('button').count(),3)
  assert.equal(await list.getByText('咖啡機維修進度').count(),0)
  await list.getByText('離線測試收據').click()
  await list.getByText(/此卡未連結/).waitFor()
  await home.locator('[data-archive]').click()
  assert.equal(await list.getByRole('button').count(),1)
  await list.getByText('封存的草稿').waitFor()
  await home.locator('[data-archive]').click()
  assert.equal(await list.getByRole('button').count(),6)
  await home.getByText('案件待辦 1').click()
  await home.getByRole('list',{name:'案件待辦'}).getByRole('button').click()
  assert.equal(new URL(page.url()).hash,'#/r4')
  await page.locator('#wisp-controls button').click()
  await list.getByText('週末露營裝備檢查表').click()
  assert.equal(new URL(page.url()).hash,'#/morning')
  await page.evaluate(()=>{window.rows=[]})
  await page.locator('#wisp-controls button').click()
  await home.getByText(/尚無未封存任務/).waitFor()
  assert.equal(await filter.count(),0)
  assert.deepEqual(errors,[])
  console.log('Native home OK: projects, summary, paging, same-folder return, existing and new project creation, archived chats, settings, task filters, cases, task archive, empty state, six viewport sizes.')
} finally {
  await browser.close()
}
