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
    window.profile='fixture'
    window.connection='local'
    window.epoch=1
    const interval=window.setInterval
    window.setInterval=(callback,ms,...args)=>{
      if(ms===15000){window.tick=callback;return 42}
      return interval(callback,ms,...args)
    }
    window.activeReads=0
    window.wispHomeProjects={
      scope:()=>JSON.stringify([window.profile,window.connection,window.epoch]),
      currentSession:()=>location.hash.slice(2),
      review:async(scope,id)=>{
        if (id==='r3' && window.holdReview) await new Promise(resolve=>{window.releaseReview=resolve})
        if (id==='r3' && window.failReview) throw Error('OFFLINE')
        const task={title:'核對預約日期',status:'REVIEW',integration_status:null,
          tests:{passed:1,required:2},manual_acceptance:{passed:0,required:1},
          next_step:'開啟原卡核對成果。',files:['calendar.py'],file_count:1,
          diff:'- old\\n+ <img src=x onerror=alert(1)>',notes:[{kind:'todo',source:'gui',text:'確認場地'}]}
        if (id==='k2') return {session_id:id,history_quotes:[{id:'H0004',source:'T01U002',kind:'需求',
          quote:'保留舊成交紀錄 <img src=x>',revises:['H0001'],partial:true}],tasks:[{...task,title:'讀取測試庫存',
          status:++window.activeReads===1?'RUNNING':'REVIEW'}]}
        const sample={...task,title:'持股與當日買進分開顯示',tests:{passed:3,required:3},
          next_step:'在手機確認股數與觀測時間，再回到原卡驗收。',
          files:['TodayHoldings.kt','MarketSession.kt','PersonalUiTest.kt'],file_count:3,
          notes:[{kind:'decision',source:'gui',text:'以券商庫存為準，買進明細不加回持股。'}],
          diff:'- MarketOverview()\\n+ TodayHoldings()\\n+ MarketOverview()'}
        return {session_id:id,tasks:id==='k1'?[sample]:id==='r4'?[{...task,title:'初稿',status:'ACCEPTED'},task]:
          id==='r3'?[{...task,title:'上一段維修紀錄'}]:[]}
      },
      list:async(_scope,offset,archived)=>{
        if(archived)return {items:[
          {id:'r6',key:'r6',group:'manual:study',project:'研究',title:'封存的草稿'}
        ],next_offset:null}
        const projects=[{group:'demo:k',project:'KaChing',category:'財務'},
          {group:'demo:w',project:'Wisp',category:'工具'},
          {group:'hermes:lab',project:'工作坊',category:'工具'},{group:'hermes:empty',project:'空的專案'}]
        if(offset===0)return {projects,items:[
          {id:'r4',key:'r4',group:'hermes:lab',project:'工作坊',title:'安排器材借用',summary:'核對可借用時段並保存聯絡紀錄'},
          {id:'k1',key:'k1',group:'demo:k',project:'KaChing',title:'手機首頁優先顯示持股',summary:'解鎖時更新庫存，個股保留持有理由。'},
          {id:'k2',key:'k2',group:'demo:k',project:'KaChing',title:'盤後核對成交',summary:'找出缺少的買賣明細。'},
          {id:'k3',key:'k3',group:'demo:k',project:'KaChing',title:'個人研究筆記',summary:'將投資假設連回個股。'},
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
    if (!sessionStorage.syncEnabled) return
    const bridge = window.wispHomeProjects
    const list = bridge.list
    const remote = () => ({workspace:'a'.repeat(32), ...JSON.parse(sessionStorage.getItem('folds') || '{"revision":0,"collapsed":[]}')})
    window.foldWrites = []
    window.foldReads = 0
    bridge.list = async (...args) => {
      if (sessionStorage.failOnce) {
        delete sessionStorage.failOnce
        throw Error('OFFLINE')
      }
      return {...await list(...args), project_folds:remote()}
    }
    bridge.folds = async (scope, body) => {
      if (scope !== bridge.scope()) throw Error('WRONG_SCOPE')
      if (!body) {
        window.foldReads++
        const snapshot = remote()
        if (window.holdRead) await new Promise(resolve => { window.releaseRead = resolve })
        return snapshot
      }
      const {workspace,...change} = body
      if (workspace !== remote().workspace) throw Error('WRONG_WORKSPACE')
      window.foldWrites.push(structuredClone(change))
      if (window.offline) throw Error('OFFLINE')
      if (window.holdFold) await new Promise(resolve => { window.releaseFold = resolve })
      const data = remote()
      if (body.revision !== data.revision) return {...data,accepted:[]}
      const folded = new Set(data.collapsed)
      for (const [name, value] of Object.entries(body.changes)) {
        if (value) folded.add(name)
        else folded.delete(name)
      }
      const next = {revision:data.revision + 1, collapsed:[...folded]}
      sessionStorage.setItem('folds', JSON.stringify(next))
      return {...next, workspace:data.workspace, accepted:Object.keys(body.changes)}
    }
  })
  await page.goto('https://wisp.invalid/')
  const home=page.locator('#wisp-home')
  const folders=home.getByRole('list',{name:'專案資料夾'})
  await folders.getByRole('button',{name:'工作坊'}).waitFor()
  assert.equal(await home.getByRole('heading',{name:'專案'}).count(),1)
  assert.equal(await home.getByRole('list',{name:'任務卡'}).count(),0)
  assert.equal(await home.getByRole('textbox',{name:'專案名稱'}).count(),0)
  const search=home.getByRole('searchbox')
  const categories=home.getByRole('combobox',{name:'篩選專案類別'})
  const visibleFolders=folders.locator('.wisp-project-folder button:visible')
  const tools=folders.getByRole('button',{name:'工具 2',exact:true})
  const finance=folders.getByRole('button',{name:'財務 1',exact:true})
  assert.equal(await folders.getByText('工具',{exact:true}).count(),1)
  assert.equal(await folders.getByRole('heading').count(),3)
  assert.equal(await folders.getByRole('button',{name:'未設類別 1'}).count(),1)
  assert.equal(await visibleFolders.count(),5)
  await home.getByRole('button',{name:'全部收合'}).click()
  assert.equal(await visibleFolders.count(),1)
  await folders.getByRole('button',{name:'未分類'}).waitFor()
  await page.reload()
  await home.getByRole('button',{name:'全部展開'}).waitFor()
  assert.equal(await visibleFolders.count(),1)
  await home.getByRole('button',{name:'全部展開'}).click()
  assert.equal(await visibleFolders.count(),5)
  await tools.press('Enter')
  assert.equal(await tools.getAttribute('aria-expanded'),'false')
  assert(await tools.evaluate(el=>el===document.activeElement && document.getElementById(el.getAttribute('aria-controls')).hidden))
  assert.equal(await visibleFolders.count(),3)
  await page.keyboard.press('Tab')
  assert(await folders.getByRole('button',{name:'未設類別 1'}).evaluate(el=>el===document.activeElement))
  await finance.click()
  assert.equal(await visibleFolders.count(),2)
  await finance.press('Space')
  assert.equal(await visibleFolders.count(),3)
  const switchScope=async (profile,connection,epoch)=>{
    await page.evaluate(values=>{
      Object.assign(window,values)
      window.dispatchEvent(new Event('wisp-home-projects-change'))
    },{profile,connection,epoch})
    await tools.waitFor()
  }
  await switchScope('fixture','local',2)
  assert.equal(await tools.getAttribute('aria-expanded'),'false')
  await switchScope('fixture','second',3)
  assert.equal(await tools.getAttribute('aria-expanded'),'true')
  await switchScope('other','local',4)
  assert.equal(await tools.getAttribute('aria-expanded'),'true')
  await switchScope('fixture','local',5)
  assert.equal(await tools.getAttribute('aria-expanded'),'false')
  await search.fill('聯絡紀錄')
  assert.equal(await folders.getByRole('button',{name:'工具 1'}).getAttribute('aria-expanded'),'true')
  await folders.getByRole('button',{name:'工作坊'}).waitFor()
  await folders.getByRole('button',{name:'工具 1'}).click()
  await folders.getByRole('button',{name:'工具 1'}).click()
  await page.reload()
  await tools.waitFor()
  assert.equal(await tools.getAttribute('aria-expanded'),'false')
  assert.equal(await finance.getAttribute('aria-expanded'),'true')
  assert.equal(await search.inputValue(),'')
  await search.fill('未設類別')
  assert.equal(await visibleFolders.count(),1)
  await folders.getByRole('button',{name:'空的專案'}).click()
  assert.equal(await search.inputValue(),'')
  await home.getByRole('button',{name:'返回專案列表'}).click()
  assert.equal(await tools.getAttribute('aria-expanded'),'false')
  await categories.selectOption({label:'未設類別'})
  assert.equal(await home.locator('[data-toggle-sections]:visible').count(),0)
  assert.equal(await visibleFolders.count(),2)
  assert.equal(await folders.getByRole('button',{name:'未分類'}).count(),1)
  await categories.selectOption({label:'工具'})
  assert.equal(await visibleFolders.count(),2)
  assert.equal(await tools.getAttribute('aria-expanded'),'true')
  await search.fill('庫存')
  assert.equal(await folders.getByRole('button').count(),0)
  await search.fill('工具')
  await folders.getByRole('button',{name:'工作坊'}).click()
  assert.equal(await search.inputValue(),'')
  assert.equal(await categories.count(),0)
  await home.getByRole('button',{name:'返回專案列表'}).click()
  assert.equal(await categories.inputValue(),'工具')
  await categories.selectOption({label:'全部類別'})
  assert.equal(await tools.getAttribute('aria-expanded'),'false')
  await tools.press('Space')
  await page.reload()
  await folders.getByRole('button',{name:'工作坊'}).waitFor()
  assert.equal(await visibleFolders.count(),5)
  await search.fill('財務')
  assert.equal(await visibleFolders.count(),1)
  await folders.getByRole('button',{name:'KaChing'}).waitFor()
  await search.fill('聯絡紀錄')
  assert.equal(await visibleFolders.count(),1)
  await folders.getByRole('button',{name:'工作坊'}).click()
  await search.clear()
  const conversations=home.getByRole('list',{name:'工作坊的對話'})
  await conversations.getByText('安排器材借用').waitFor()
  await conversations.getByText('核對可借用時段並保存聯絡紀錄').waitFor()
  await home.getByRole('button',{name:'載入更多對話'}).click()
  await conversations.getByText('跟進設備維修').waitFor()
  const review=home.getByRole('complementary',{name:'對話檢閱'})
  await review.getByText('檢查通過 1 / 2',{exact:false}).first().waitFor()
  await review.getByText('待辦 · 手動紀錄').first().waitFor()
  assert.equal(await review.locator('[data-review-content] > details[open] strong').first().textContent(),'核對預約日期')
  await review.getByText('展開差異').first().click()
  await review.locator('pre').first().getByText(/onerror/).waitFor()
  assert.equal(await review.locator('img').count(),0)
  await search.fill('維修')
  assert.equal(await conversations.getByRole('listitem').count(),1)
  assert.equal(await review.count(),0)
  await page.evaluate(()=>{window.failReview=true})
  const repair=conversations.getByRole('button',{name:'檢閱「跟進設備維修」'})
  await repair.click()
  await review.getByText(/暫時無法讀取/).waitFor()
  await page.evaluate(()=>{window.failReview=false;window.holdReview=true})
  await review.getByRole('button',{name:'更新'}).click()
  await page.waitForFunction(()=>!!window.releaseReview)
  await search.clear()
  await conversations.getByRole('button',{name:'檢閱「安排器材借用」'}).click()
  await page.evaluate(()=>{window.releaseReview();window.holdReview=false})
  await review.getByText('核對預約日期').waitFor()
  assert.equal(await review.getByText('上一段維修紀錄').count(),0)
  await page.keyboard.press('Escape')
  await review.waitFor({state:'hidden'})
  const rail=home.getByRole('list',{name:'切換專案'})
  const railFinance=rail.getByRole('button',{name:'財務 1'})
  await railFinance.click()
  assert.equal(await rail.getByRole('button',{name:'KaChing'}).count(),0)
  assert.equal(await rail.locator('[aria-current=page]').textContent(),'工作坊')
  await page.reload()
  await folders.getByRole('button',{name:'KaChing'}).waitFor()
  await folders.getByRole('button',{name:'工作坊'}).click()
  assert.equal(await railFinance.getAttribute('aria-expanded'),'false')
  await railFinance.click()
  await rail.getByRole('button',{name:'KaChing'}).click()
  await review.getByText('持股與當日買進分開顯示').waitFor()
  if (process.env.WISP_TEST_OUTPUT) await page.screenshot({path:process.env.WISP_TEST_OUTPUT+'/wisp-review.png'})
  await home.getByRole('button',{name:'檢閱「盤後核對成交」'}).click()
  await review.getByText(/自動更新中/).waitFor()
  await review.getByText('展開差異').click()
  await page.evaluate(()=>window.tick())
  assert.equal(await page.evaluate(()=>window.activeReads),1)
  await review.getByText('展開差異').click()
  await home.getByRole('searchbox').focus()
  await page.evaluate(()=>window.tick())
  await review.getByText('待檢閱',{exact:true}).waitFor()
  await page.evaluate(()=>window.tick())
  assert.equal(await page.evaluate(()=>window.activeReads),2)
  await home.getByRole('button',{name:'盤後核對成交 找出缺少的買賣明細。',exact:true}).click()
  assert.equal(new URL(page.url()).hash,'#/k2')
  const dock=page.locator('#wisp-controls [data-review]')
  const toggle=page.locator('#wisp-controls [aria-controls=wisp-review]')
  if (await dock.isHidden()) await toggle.click()
  await dock.getByText('讀取測試庫存').waitFor()
  await dock.getByText('專案記憶 · 本人原句').click()
  await dock.getByText(/部分修訂 H0001/).waitFor()
  assert.equal(await dock.locator('img').count(),0)
  await dock.getByRole('button',{name:'關閉'}).click()
  await toggle.click()
  await dock.getByText('讀取測試庫存').waitFor()
  await page.evaluate(()=>{location.hash='/another-session'})
  await toggle.waitFor({state:'hidden'})
  assert.equal(await dock.count(),0)
  await page.locator('#wisp-controls > button:first-child').click()
  await home.getByRole('list',{name:'切換專案'}).getByRole('button',{name:'工作坊'}).click()
  await review.getByRole('button',{name:'回到原對話'}).click()
  assert.equal(new URL(page.url()).hash,'#/r4')
  await page.locator('#wisp-controls > button:first-child').click()
  await conversations.getByText('安排器材借用').waitFor()
  await home.getByRole('button',{name:'新對話',exact:true}).click()
  await home.getByRole('alert').getByText(/無法完成新對話/).waitFor()
  await home.getByRole('button',{name:'新對話',exact:true}).click()
  await page.locator('#wisp-controls > button:first-child').waitFor()
  assert.equal(new URL(page.url()).hash,'#/new-dialog')
  assert.deepEqual(await page.evaluate(()=>window.creates),
    [{group:'hermes:lab',project:'工作坊'},{group:'hermes:lab',project:'工作坊'}])
  await page.locator('#wisp-controls > button:first-child').click()
  await home.getByRole('button',{name:'返回專案列表'}).click()
  await home.getByRole('button',{name:'已封存對話',exact:true}).click()
  await folders.getByRole('button',{name:'研究'}).waitFor()
  assert.equal(await categories.count(),0)
  await folders.getByRole('button',{name:'研究'}).click()
  await home.getByRole('button',{name:'封存的草稿',exact:true}).waitFor()
  assert.equal(await review.count(),0)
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
  await page.locator('#wisp-controls > button:first-child').waitFor()
  assert.deepEqual(await page.evaluate(()=>window.creates.at(-1)),{project:'新的專案'})
  await page.locator('#wisp-controls > button:first-child').click()
  await home.getByRole('button',{name:'設定',exact:true}).click()
  await page.locator('#wisp-controls > button:first-child').waitFor()
  assert.equal(new URL(page.url()).hash,'#/settings')
  await page.locator('#wisp-controls > button:first-child').click()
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
    assert(await home.locator('.wisp-home-actions button:visible,.wisp-project-tools button:visible')
      .evaluateAll(nodes=>nodes.length===5 && nodes.every(el=>el.getBoundingClientRect().height>=44)))
    const categoryBox=await categories.boundingBox(), searchBox=await search.boundingBox()
    assert(categoryBox.height>=44 && searchBox.height>=44)
    assert.equal(await search.getAttribute('placeholder'),width<=520?'搜尋':'搜尋類別、專案或對話')
    const bulkBox=await home.getByRole('button',{name:'全部收合'}).boundingBox()
    assert(bulkBox.height>=44 && searchBox.x+searchBox.width<=bulkBox.x)
    assert(Math.abs(categoryBox.y-searchBox.y)<1 && categoryBox.x+categoryBox.width<searchBox.x)
    if(width>=768) {
      const tabs=await home.getByRole('button',{name:'專案',exact:true}).boundingBox()
      const create=await home.getByRole('button',{name:'新對話',exact:true}).boundingBox()
      assert(Math.abs(tabs.y+tabs.height/2-create.y-create.height/2)<1)
    }
    if (output) await page.screenshot({path:output+'/project-categories-'+width+'.png'})
    if (width===1440) await tools.click()
    await folders.getByRole('button',{name:'KaChing'}).click()
    if (width<1000) await home.getByRole('button',{name:'檢閱「手機首頁優先顯示持股」'}).click()
    await review.getByText('持股與當日買進分開顯示').waitFor()
    assert(await home.evaluate(el=>el.scrollWidth<=el.clientWidth))
    assert(await review.evaluate(el=>el.scrollWidth<=el.clientWidth))
    if (output) await page.screenshot({path:output+'/project-review-'+width+'.png'})
    if (width===1440) {
      await page.evaluate(()=>{window.profile='other';window.dispatchEvent(new Event('wisp-home-projects-change'))})
      await review.waitFor({state:'hidden'})
      await folders.getByRole('button',{name:'KaChing'}).waitFor()
      assert.equal(await tools.getAttribute('aria-expanded'),'true')
    } else await home.getByRole('button',{name:'返回專案列表'}).click()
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
  await page.locator('#wisp-controls > button:first-child').click()
  await list.getByText('週末露營裝備檢查表').click()
  assert.equal(new URL(page.url()).hash,'#/morning')
  await page.evaluate(()=>{window.rows=[]})
  await page.locator('#wisp-controls > button:first-child').click()
  await home.getByText(/尚無未封存任務/).waitFor()
  assert.equal(await filter.count(),0)
  await page.evaluate(() => {
    sessionStorage.syncEnabled = 1
    localStorage.setItem('wisp.project-folds.v1:["fixture","local"]', JSON.stringify([
      '[false,false,"未設類別"]','[false,true,"工具"]','[true,false,"財務"]'
    ]))
  })
  await page.reload()
  await tools.waitFor()
  assert.deepEqual(await page.evaluate(()=>window.foldWrites),[{revision:0,initialize:true,changes:{'':true}}])
  await tools.focus()
  await page.evaluate(()=>{
    sessionStorage.setItem('folds', JSON.stringify({revision:2,collapsed:['工具']}))
    window.tick()
  })
  assert.equal(await tools.getAttribute('aria-expanded'),'false')
  assert(await tools.evaluate(el=>el===document.activeElement))
  await search.fill('工具')
  await tools.click()
  await page.evaluate(()=>{
    sessionStorage.setItem('folds', JSON.stringify({revision:3,collapsed:['財務']}))
    window.dispatchEvent(new Event('focus'))
  })
  assert.equal(await search.inputValue(),'工具')
  assert.equal(await tools.getAttribute('aria-expanded'),'false')
  await search.clear()
  assert.equal(await finance.getAttribute('aria-expanded'),'false')
  assert.equal(await tools.getAttribute('aria-expanded'),'true')
  assert.equal(await page.evaluate(()=>window.foldWrites.length),1)
  await page.evaluate(()=>{window.holdFold=true})
  await tools.click()
  await tools.click()
  assert.equal(await tools.getAttribute('aria-expanded'),'true')
  await page.evaluate(()=>{window.holdFold=false;window.releaseFold()})
  assert.deepEqual(await page.evaluate(()=>window.foldWrites.slice(1)),[
    {revision:3,changes:{工具:true}},{revision:4,changes:{工具:false}}
  ])
  assert.equal(await tools.getAttribute('aria-expanded'),'true')
  await page.evaluate(()=>{window.offline=true})
  await finance.click()
  assert.equal(await finance.getAttribute('aria-expanded'),'true')
  await page.evaluate(()=>{
    sessionStorage.setItem('folds', JSON.stringify({revision:6,collapsed:['財務','工具']}))
    sessionStorage.failOnce = 1
  })
  await page.reload()
  await home.locator('[data-retry]').waitFor()
  await page.evaluate(()=>window.dispatchEvent(new Event('online')))
  await tools.waitFor()
  assert.deepEqual(await page.evaluate(()=>window.foldWrites),[{revision:5,changes:{財務:false}}])
  assert.equal(await finance.getAttribute('aria-expanded'),'false')
  assert.equal(await tools.getAttribute('aria-expanded'),'false')
  await page.reload()
  await tools.waitFor()
  assert.equal(await page.evaluate(()=>window.foldWrites.length),0)
  await page.evaluate(()=>{
    sessionStorage.setItem('folds', JSON.stringify({revision:7,collapsed:[]}))
    window.holdRead=true
    window.tick()
    sessionStorage.setItem('folds', JSON.stringify({revision:1,collapsed:['工具']}))
  })
  await switchScope('second','local',3)
  await page.evaluate(()=>window.releaseRead())
  assert.equal(await finance.getAttribute('aria-expanded'),'true')
  assert.equal(await tools.getAttribute('aria-expanded'),'false')
  assert.equal(await page.evaluate(()=>window.foldWrites.length),0)
  assert.deepEqual(errors,[])
  console.log('Native home OK: projects, collapsible category headings, persistent home and sidebar, profile and connection isolation, keyboard, category filtering, search, session review, profile switch, stale responses, summary, paging, same-folder return, existing and new project creation, archived chats, settings, task filters, cases, task archive, empty state, six viewport sizes.')
} finally {
  await browser.close()
}
