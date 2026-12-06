// Exercise Wisp's renderer against the task catalogue bridge without opening a user's profile.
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
  })
  await page.goto('https://wisp.invalid/')
  const home=page.locator('#wisp-home')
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
  console.log('Native catalogue OK: filters, cases, archive, missing chat, return, empty state, six viewport sizes.')
} finally {
  await browser.close()
}
