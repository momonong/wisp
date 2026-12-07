// Launch in a private loopback network namespace with the pinned Hermes checkout.
import assert from 'node:assert/strict';
import {execFileSync,spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdir,mkdtemp,readFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {dirname,join,resolve} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {fileURLToPath} from 'node:url';

const source=resolve(dirname(fileURLToPath(import.meta.url)),'../..');
const [engine,python,playwrightRoot,chrome,dist,output]=process.argv.slice(2);
assert([engine,python,playwrightRoot,chrome,dist,output].every(Boolean),'engine / python / Playwright root / browser / PWA dist / output');
const require=createRequire(import.meta.url);
const {chromium}=require(require.resolve('playwright',{paths:[playwrightRoot]}));
const profile=await mkdtemp(join(tmpdir(),'wisp-workbench-profile-'));
const runtime=join(profile,'runtime');
const backendFixture=join(source,'wisp/tests/workbench_browser_fixture.py');
const secretaryPython=process.env.WISP_WORKBENCH_SECRETARY_PYTHON;
const secretaryBase=process.env.WISP_WORKBENCH_SECRETARY_BASE;
assert(Boolean(secretaryPython)===Boolean(secretaryBase));
await mkdir(output,{recursive:true});
await mkdir(runtime,{mode:0o700});
const gateway=spawn(python,['-B',backendFixture,source,profile,dist],{
  env:{PATH:process.env.PATH,PYTHONPATH:engine,HERMES_HOME:profile,PYTHONDONTWRITEBYTECODE:'1',TERM:'dumb',
    XDG_RUNTIME_DIR:runtime,...(secretaryPython?{WISP_WORKBENCH_SECRETARY_PYTHON:secretaryPython,WISP_WORKBENCH_SECRETARY_BASE:secretaryBase}:{})},
  stdio:['pipe','ignore','pipe']
});
const closed=once(gateway,'close');
let gatewayOutput='';
gateway.stderr.on('data',data=>{gatewayOutput=(gatewayOutput+data).slice(-2048);});
async function handoff(){
  for(let attempt=0;attempt<160;attempt++){
    if(gateway.exitCode!==null)throw new Error('Fixture stopped during startup: '+gatewayOutput);
    try{return JSON.parse(await readFile(join(profile,'browser-handoff.json'),'utf8'));}
    catch(error){if(error.code!=='ENOENT'&&!(error instanceof SyntaxError))throw error;}
    await delay(200);
  }
  throw new Error('Gateway startup timed out');
}
async function acquireBrowser(){
  try{
    const ready=await handoff();
    return {ready,browser:await chromium.launch({executablePath:chrome,args:['--disable-dev-shm-usage']})};
  }catch(error){
    gateway.stdin.end();
    await Promise.race([closed,delay(6000,null,{ref:false}).then(()=>{gateway.kill();return closed;})]);
    throw error;
  }
}
const {ready,browser}=await acquireBrowser();
const page=await browser.newPage({viewport:{width:1440,height:900},colorScheme:'dark',locale:'zh-TW',timezoneId:'Asia/Taipei'});
const sockets={opened:0,requests:0,replies:0};
let pageErrors=0;
const causes=[];
page.on('pageerror',error=>{pageErrors++;causes.push(error.name);});
page.on('websocket',socket=>{
  if(!socket.url().startsWith(ready.origin.replace(/^http/,'ws')))return;
  sockets.opened++;
  socket.on('framesent',()=>sockets.requests++);
  socket.on('framereceived',()=>sockets.replies++);
});
await page.route('**/*',route=>new URL(route.request().url()).origin===ready.origin?route.continue():route.abort());
const nav=page.getByRole('navigation',{name:'Wisp 案件導航'});
const rail=page.getByRole('complementary',{name:'決策檢查台'});
const decide=()=>nav.getByRole('button',{name:/杉丘線材保固詢問/});
const screenshot=async name=>page.screenshot({path:join(output,name+'.png'),animations:'disabled'});
const shown=async (locator,limit=15000)=>locator.waitFor({state:'visible',timeout:limit});
let secretaryReceipt;
async function verifySecretary(){
  const snapshot=()=>JSON.parse(execFileSync(python,['-B',backendFixture,'--fingerprint',profile],
    {encoding:'utf8',env:{PATH:process.env.PATH,HERMES_HOME:profile,PYTHONPATH:engine}}));
  const desktop=page.viewportSize();
  await page.setViewportSize({width:390,height:844});
  await page.getByRole('button',{name:'檢閱',exact:true}).click();
  await page.setViewportSize(desktop);
  const catalogue=page.waitForResponse(response=>new URL(response.url()).pathname.endsWith('/secretary/engines'));
  const before=snapshot();
  await rail.getByRole('button',{name:'本機秘書',exact:true}).click();
  const {engines}=await (await catalogue).json();
  assert.deepEqual(engines.map(({id,status,device,max_output_tokens})=>[id,status,device,max_output_tokens]),
    [['local-secretary-v1','configured','cpu',1024]]);
  await rail.getByRole('textbox',{name:'要分析的內容'}).fill(
    '店家建議先安排維修再報價。請幫我寫一段回覆，先要求書面報價和檢測依據。尚未同意付款或開始維修。');
  const started=performance.now();
  const reviewPost=request=>request.method()==='POST'&&new URL(request.url()).pathname.endsWith('/secretary/review');
  const received=Promise.race([
    page.waitForResponse(response=>reviewPost(response.request()),{timeout:500000}),
    page.waitForEvent('requestfailed',{predicate:reviewPost,timeout:500000}).then(request=>{
      throw new Error('Local review request did not reach the browser: '+request.failure()?.errorText);
    })
  ]);
  await rail.getByRole('button',{name:'產出草稿',exact:true}).click();
  const response=await received;
  assert.equal(response.status(),200,'expected successful response from CPU review');
  const result=await response.json();
  const milliseconds=performance.now()-started;
  assert.equal(result.engine,'local-secretary-v1');
  assert.equal(result.action_required,true);
  const fields=['intent','facts','gaps','gap_ids','protections','protection_ids','risk','basis','recommendation','draft'].sort();
  assert.deepEqual(Object.keys(result.review).sort(),fields);
  const visibleDraft=rail.getByRole('region',{name:'建議草稿',exact:true});
  const visibleBasis=rail.getByRole('region',{name:'判斷依據',exact:true});
  await shown(visibleDraft);
  assert.equal(await visibleDraft.locator('p').textContent(),result.review.draft);
  assert(result.review.gaps.length>0&&result.review.protections.length>0);
  for(const [name,items] of [['待確認資料',result.review.gaps],['應保留的限制',result.review.protections]]){
    await shown(rail.getByRole('heading',{name,exact:true}));
    const list=rail.getByRole('list',{name,exact:true});
    assert.equal(await list.evaluate(element=>getComputedStyle(element).listStyleType),'disc');
    assert.deepEqual(await list.getByRole('listitem').allTextContents(),items);
    assert.equal(await visibleDraft.getByRole('list',{name,exact:true}).count(),0);
  }
  await shown(visibleBasis);
  assert.equal(await visibleBasis.locator('p').textContent(),result.review.basis);
  assert.equal(await visibleDraft.getByRole('heading',{name:'判斷依據',exact:true}).count(),0);
  const after=snapshot();
  assert.deepEqual(after,before);
  await screenshot('workbench-local-secretary');
  await page.setViewportSize({width:390,height:844});
  await shown(visibleDraft);
  await visibleBasis.scrollIntoViewIfNeeded();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&
    document.querySelector('.wisp-desk-review-scroll').scrollWidth<=innerWidth));
  await screenshot('workbench-local-secretary-mobile');
  await rail.getByRole('button',{name:'回到對話'}).click();
  await page.setViewportSize(desktop);
  await rail.getByRole('button',{name:'案件檢閱',exact:true}).click();
  await shown(rail.getByText('等待你確認',{exact:true}));
  secretaryReceipt={engine:result.engine,device:'cpu',status:response.status(),
    max_output_tokens:1024,fields,visible_draft_matches_response:true,
    seconds:Math.round(milliseconds/10)/100,
    review_sections:{draft_separate:true,visible_bullets:['待確認資料','應保留的限制'],
      visible_basis:true,desktop_width:desktop.width,mobile_width:390,mobile_horizontal_overflow:false},
    case_records_unchanged:after.cases===before.cases,
    isolated_mailbox_unchanged:after.mailbox===before.mailbox,
    send_count_before:before.sent_count,send_count_after:after.sent_count};
}
try {
  try{
    await page.goto(ready.launch);
    await shown(decide(),20000);
  }catch(error){
    const diagnostic=await page.evaluate(()=>({
      text:document.body.innerText.split('\n').slice(0,15),desk:Boolean(document.querySelector('[data-wisp-desk]')),
      root:Boolean(document.querySelector('#root')),path:location.pathname
    }));
    throw new Error('Actual renderer did not open the workbench: '+JSON.stringify(diagnostic)+' / '+gatewayOutput.slice(-300),{cause:error});
  }
  await decide().click();
  await shown(rail.getByText('證據引用',{exact:true}));
  const constraints=rail.getByRole('region',{name:'約束比對',exact:true});
  await shown(constraints.getByText('2 項須核對',{exact:true}));
  await shown(constraints.getByText('不接受兩年綁約',{exact:true}));
  await shown(constraints.getByText('預算上限 600 元',{exact:true}));
  assert.equal(await constraints.getByText('草稿缺少',{exact:true}).count(),2);
  await shown(rail.getByText('訂單 SC-740',{exact:false}).first());
  await shown(rail.getByText('第 2 版新增',{exact:true}));
  await shown(page.getByText('我已在原案件保存詢問內容。',{exact:false}).first());
  await screenshot('workbench-constraints-desktop');
  assert(sockets.opened>=1&&sockets.requests>0&&sockets.replies>0,'expected active Hermes gateway protocol');
  assert(await nav.getByRole('button',{name:/日用燈具換貨追蹤/}).isVisible());
  assert(await nav.getByRole('button',{name:'日常事務'}).isVisible());
  assert.equal(await page.locator('[data-tour="sessions-sidebar"]').isVisible(),false);
  const dimensions=await page.evaluate(()=>{
    const box=selector=>{
      const {left,right,width}=document.querySelector(selector).getBoundingClientRect();
      return {left,right,width};
    };
    return {navigation:box('#wisp-desk-navigation'),center:box('#root'),review:box('#wisp-desk-inspector'),width:innerWidth};
  });
  assert(Math.abs(dimensions.navigation.right-dimensions.center.left)<=1,JSON.stringify(dimensions));
  assert(Math.abs(dimensions.review.left-dimensions.center.right)<=1,JSON.stringify(dimensions));
  assert(dimensions.center.width>600);
  await screenshot('workbench-wide');
  await nav.getByRole('button',{name:'所有對話'}).click();
  await shown(page.locator('[data-tour="sessions-sidebar"]'));
  await nav.getByRole('button',{name:'收合對話列表'}).click();
  await nav.getByRole('button',{name:'日常事務'}).click();
  const workspace=page.getByRole('navigation',{name:'Wisp 工具'});
  await shown(workspace);
  await workspace.getByRole('button',{name:'返回對話'}).click();
  if(secretaryPython)await verifySecretary();

  await page.setViewportSize({width:900,height:1100});
  await shown(nav);
  assert.equal(await rail.isVisible(),false);
  await page.getByRole('button',{name:'檢閱',exact:true}).click();
  await shown(rail);
  await screenshot('workbench-tablet');
  await rail.getByRole('button',{name:'回到對話'}).click();

  await page.setViewportSize({width:390,height:844});
  await page.getByRole('button',{name:'案件',exact:true}).click();
  await shown(nav);
  await screenshot('workbench-mobile-inbox');
  await decide().click();
  await page.getByRole('button',{name:'檢閱',exact:true}).click();
  await shown(rail);
  await screenshot('workbench-mobile-review');
  await shown(constraints.getByText('2 項須核對',{exact:true}));
  await constraints.scrollIntoViewIfNeeded();
  assert(await constraints.evaluate(el=>el.scrollWidth<=el.clientWidth));
  await screenshot('workbench-constraints-mobile');
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert(await rail.getByRole('button',{name:'退回修改',exact:true}).isVisible());
  await rail.getByRole('button',{name:'退回修改',exact:true}).click();
  await rail.getByRole('textbox',{name:'退回修改意見'}).fill('請保留原保固並先問書面免扣款方案。');
  await rail.getByRole('button',{name:'帶回原對話'}).click();
  await rail.waitFor({state:'hidden'});
  await shown(page.getByText('請保留原保固並先問書面免扣款方案。',{exact:false}).first());
  await page.getByRole('button',{name:'檢閱',exact:true}).click();
  await shown(constraints.getByText('2 項須核對',{exact:true}));
  execFileSync(python,['-B',backendFixture,'--append-constraint',profile],
    {env:{PATH:process.env.PATH,HERMES_HOME:profile,PYTHONPATH:engine}});
  await rail.getByRole('button',{name:'檢閱並寄出',exact:true}).click();
  await shown(rail.getByText('草稿有約束待核對。請先確認內容符合你原先的要求。',{exact:true}));
  await shown(constraints.getByText('不得把保固縮成半年',{exact:true}));
  await shown(constraints.getByText('3 項須核對',{exact:true}));
  await constraints.scrollIntoViewIfNeeded();
  await screenshot('workbench-constraints-refreshed');
  const mailbox=()=>readFile(join(profile,'fixture_mailbox.json'),'utf8').then(JSON.parse);
  assert.equal((await mailbox()).sent.length,1,'first confirmation step must not send');
  await rail.getByRole('button',{name:'取消寄送',exact:true}).click();
  assert.equal((await mailbox()).sent.length,1,'cancel cannot send');
  await rail.getByRole('button',{name:'檢閱並寄出',exact:true}).click();
  await rail.getByRole('button',{name:'確認寄出',exact:true}).click();
  await shown(rail.getByText('等待對方回覆',{exact:true}).first());
  const sent=(await mailbox()).sent;
  assert.equal(sent.length,2);
  assert(sent[1].body.includes('保留線材的現行保固'));
  assert.equal(sent[1].threadId,sent[0].threadId);
  await page.reload();
  await page.setViewportSize({width:375,height:760});
  await shown(decide());
  await decide().click();
  await page.getByRole('button',{name:'檢閱',exact:true}).click();
  await shown(rail.getByText('等待對方回覆',{exact:true}).first());
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.setViewportSize({width:844,height:390});
  await shown(rail.getByRole('button',{name:'回到對話'}));
  assert.equal(pageErrors,0,JSON.stringify(causes));
  console.log(JSON.stringify({browser:'Chromium over pinned Hermes Webapp',sockets,dimensions,pageErrors,
    ...(secretaryReceipt?{local_secretary:secretaryReceipt}:{}),
    assertions:['original transcript','real case review and persisted diff','read-only constraint comparison on desktop and mobile','desktop/tablet/mobile','scoped feedback in composer',
      'workspace tools and original session list','two-step send and cancel','new user restriction is refreshed before sending',
      'sent only to synthetic provider in original thread','waiting status after reload']},null,2));
} finally {
  await browser.close();
  gateway.stdin.end();
  await Promise.race([closed,delay(6000,null,{ref:false}).then(()=>{gateway.kill();return closed;})]);
}
