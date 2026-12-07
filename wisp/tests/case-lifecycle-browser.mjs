// Run with the Hermes Python and local Playwright/esbuild/React installations.
// WISP_TEST_HERMES_SOURCE, WISP_TEST_PYTHON and WISP_CHROME work as in gmail-browser.mjs.
// WISP_TEST_REACT_ROOT may override the dependency root for React and esbuild.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const directory = dirname(fileURLToPath(import.meta.url));
const source = resolve(join(directory, '..', '..'));
const session = 'wisp-browser-fixture-case';
const advocacyMode = process.env.WISP_TEST_CASE_ADVOCACY === '1';
const request = '幫我聯絡杉丘保固，詢問線材接頭鬆脫怎麼處理。';
// Generated cable illustration. The fixture includes no real photograph.
const photo = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAJAAAABYCAMAAAAtI45TAAAALVBMVEUeLkUkOVQZJjhDOTxgRj9PSU63bkZbRD2MX0RbanervsSy' +
  'xco4QVFtVElHXW3/bG8tAAABtUlEQVRo3u3Z646DIBAFYIpiRwv7/o+7ZNMoCuKoZI7ZzPlrwS9cx9QYjUYjlxcsD+OUSVhPLkJ7' +
  'MhGaswWhNZkIjVGQghSkIDRGQQpSkILQmH8MMseRBFlepEAmvqvrj9LFX7H6vw+y1g2cvHljdBtkbc/ycEUNQEzPQHHSjtf6XZCx' +
  'HZvDWur3QcwZi+8e8+QiKVAcoOmTZ8r2nhSot+OnlLEpyLvQnQf9zJlaghx99/Jp0DSn2Qj5ML/oAqj5lH3H5imgzT2BBnkaHgUK' +
  '2YugoO2tTs7Hc+h9FtRs26+HJ2L+2uO2fbp6gp/bo64On3LS9qDLNVk+5FftMeVH4nGbR5ACbfFQ9swyt1nLEnbZXqHwlCtyzYr8' +
  'xeOKPUh/Bi3b3e/0IfuhuHi4vZTD4xyDZg9xe7yZA9Ag7amDluM5XOm7OcgBPDVQQHgqIKofP9Kgyu2FAKWls6ynDEprQ3+n9yYg' +
  'n3LEjp89kF8XzpLbKwetP0kByycFlQoYwPDUQCS9mg9AiNnaBxGMUwRh1s4OiBxo6WxBRKF3ryf8P3Wt8JXyPED0NND1rxUpD5Rk' +
  'NBqNXH4B03VPZH9cH9YAAAAASUVORK5CYII=','base64');
const output = process.env.WISP_TEST_OUTPUT && resolve(process.env.WISP_TEST_OUTPUT);
const lookup = root => root ? { paths:[root] } : undefined;
const browserDependencies = lookup(process.env.WISP_PLAYWRIGHT_ROOT);
const renderDependencies = lookup(process.env.WISP_TEST_REACT_ROOT ?? process.env.WISP_PLAYWRIGHT_ROOT);

const sdk = `
import React from 'react';
const h = React.createElement;
const atom = value => ({get:()=>value});
export const TRANSCRIPT_DIRECTIVE_AREA = 'transcript.directives';
export const host = {state:{focusedStoredSessionId:atom(${JSON.stringify(session)}), profile:atom('fixture'),
  focusedSessionProfile:atom('fixture'), viewport:atom({width:1180,height:900,narrow:false})},
  openSession:async id=>{location.hash='/'+encodeURIComponent(id);}};
const popover = React.createContext(null);
export const Popover = ({children,onOpenChange,open})=>h(popover.Provider,{value:{onOpenChange,open}},children);
export const PopoverTrigger = ({children})=>{
  const {open,onOpenChange}=React.useContext(popover);
  return React.cloneElement(children,{'aria-expanded':open,onClick:()=>onOpenChange(!open)});
};
export const PopoverContent = ({align,...props})=>h('section',{role:'dialog',...props});
export const useValue = state => state.get();
export const gatewayActivationEpoch = () => 1;
export const useGatewayActivationEpoch = gatewayActivationEpoch;
export const Button = React.forwardRef(({variant,size,...props},ref)=>h('button',{type:'button','data-variant':variant,...props,ref}));
export const Textarea = React.forwardRef((props,ref)=>h('textarea',{...props,ref}));
`;

const css = `
:root { font: 15px/1.55 system-ui, sans-serif; color: #eaeae9; background: #191b1c;
  --ui-text-primary:#f1f1f0; --ui-text-secondary:#b4b8b7; --ui-bg-secondary:#252829; --ui-stroke-secondary:#47494b; }
body { margin:0; } main { width:min(740px,calc(100% - 40px)); margin:28px auto; }
h1 { font-size:20px; margin:0; } main > header { margin-bottom:20px; }
main > header p { margin:0; color:var(--ui-text-secondary); }
article { margin-block:14px; } article[data-role=user] { border-inline-start:2px solid #8999af; padding-inline-start:12px; }
article > p { margin:0; white-space:pre-line; }
article > time { color:var(--ui-text-secondary); font-size:13px; }
button,input,textarea { color:inherit; font:inherit; }
button { padding:7px 12px; border:1px solid var(--ui-stroke-secondary); background:#252829; border-radius:6px; cursor:pointer; }
button[data-variant=default] { background:#a0bde8; color:#171c25; border-color:#a0bde8; }
button[data-variant=ghost] { background:transparent; }
button:disabled { opacity:.55; cursor:default; } button:focus-visible, textarea:focus-visible { outline:2px solid #a0bde8; outline-offset:2px; }
textarea { box-sizing:border-box; width:100%; background:#252829; border:1px solid var(--ui-stroke-secondary); padding:8px; border-radius:6px; }
form { border-top:1px solid var(--ui-stroke-secondary); padding-top:12px; margin-top:20px; }
form > label { display:block; } form > button { margin-top:5px; } a { color:inherit; }
`;

async function bundle() {
  const esbuild = require(require.resolve('esbuild', renderDependencies));
  const plugin = join(source, 'wisp/extensions/core/desktop/plugin.js');
  const result = await esbuild.build({
    bundle:true, write:false, format:'iife', logLevel:'silent',
    define:{'process.env.NODE_ENV':'"production"'},
    stdin:{resolveDir:dirname(plugin),contents:`
      import React,{useEffect,useState} from 'react';
      import {createRoot} from 'react-dom/client';
      import plugin from ${JSON.stringify(plugin.replaceAll('\\','/'))};
      const h=React.createElement, contributions=[];
      const session=${JSON.stringify(session)};
      const dates=new Intl.DateTimeFormat('zh-TW',{dateStyle:'medium',timeStyle:'short'});
      async function json(path, options={}) {
        const request={...options};
        if(options.body!==undefined){
          request.headers={'Content-Type':'application/json'};
          request.body=JSON.stringify(options.body);
        }
        const response=await fetch(path,request);
        const data=await response.json();
        if(!response.ok)throw new Error(data.detail??response.status);
        return data;
      }
      plugin.register({rest:(path,options)=>json('/api/plugins/wisp-core'+path,options),register:item=>contributions.push(item)});
      const directive=contributions.find(item=>item.id==='case-card').data;
      const notices=contributions.find(item=>item.id==='case-notices'&&item.area==='titleBar.center');
      document.head.append(Object.assign(document.createElement('style'),{textContent:${JSON.stringify(css)}}));
      function Transcript(){
        const [turns,setTurns]=useState([]),[text,setText]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
        useEffect(()=>{void json('/__fixture/transcript').then(setTurns,error=>setError(error.message));},[]);
        const messages=turns.map((turn,index)=>{
            const card=turn.role==='assistant'&&turn.text.match(/(?:^|\\n)::wisp-case\\{(?:id="([a-f0-9]{32})")?\\}/);
            const date=new Date(turn.timestamp*1000);
            return h('article',{key:index,'data-role':turn.role,'aria-label':turn.role==='user'?'你':'Wisp'},
              turn.role==='user'&&h('time',{dateTime:date.toISOString()},dates.format(date)),
              h('p',null,card?turn.text.replace(card[0],'').trim():turn.text),
              card&&directive.render({attrs:card[1]?{id:card[1]}:{},sessionId:session}));
        });
        const pairs=[];
        for(let index=0;index<messages.length;index+=2)
          pairs.push(h('section',{key:index,'aria-label':'對話回合'},messages[index],messages[index+1]));
        return h('main',null,h('header',null,h('h1',null,'杉丘保固案件'),
          h('p',null,'Wisp · 合成客服驗收'),h('section',{'aria-label':'標題列'},notices.render())),
          ...pairs,h('form',{onSubmit:async event=>{
            event.preventDefault();
            setBusy(true);setError('');
            try{setTurns(await json('/__fixture/transcript',{method:'POST',body:{text}}));setText('');}
            catch(error){setError(error.message);}
            finally{setBusy(false);}
          }},h('label',null,'原對話',h('textarea',{value:text,onChange:event=>setText(event.target.value),rows:2})),
            h('button',{type:'submit',disabled:busy||!text.trim()},'送出')),
          error&&h('p',{role:'alert'},error));
      }
      createRoot(document.getElementById('root')).render(h(Transcript));
    `},
    plugins:[{name:'fixture-sdk', setup(build) {
      build.onResolve({filter:/^@hermes\/plugin-sdk$/},()=>({path:'sdk',namespace:'fixture'}));
      build.onLoad({filter:/.*/,namespace:'fixture'},()=>({contents:sdk}));
      build.onResolve({filter:/^react(?:-dom)?(?:\/.*)?$/},args=>({path:require.resolve(args.path,renderDependencies)}));
    }}]
  });
  return result.outputFiles[0].text;
}

async function start(profile) {
  const python = process.env.WISP_TEST_PYTHON ?? 'python3';
  assert(process.env.WISP_TEST_HERMES_SOURCE, 'Set WISP_TEST_HERMES_SOURCE to the pinned Hermes checkout');
  const child = spawn(python,['-IB',join(directory,'case_browser_fixture.py'),'--source',source,
    '--hermes-source',process.env.WISP_TEST_HERMES_SOURCE,'--profile',profile]);
  const closed = once(child,'close');
  const lines = createInterface({input:child.stdout});
  child.stderr.pipe(process.stderr);
  const started = Promise.race([
    once(lines,'line').then(([line])=>JSON.parse(line)),
    closed.then(([code])=>{throw new Error('Case fixture stopped before startup: '+code);}),
    delay(15000,null,{ref:false}).then(()=>{throw new Error('Case fixture startup timed out');})
  ]);
  try {
    const {origin} = await started;
    assert.match(origin,/^http:\/\/127\.0\.0\.1:[0-9]+$/);
    return {origin,async close(){
      child.stdin.end();
      const [code] = await Promise.race([closed,delay(5000,null,{ref:false}).then(()=>{child.kill();return closed;})]);
      assert.equal(code,0,'Case fixture shut down cleanly');
      lines.close();
    }};
  } catch(error) {
    child.kill();
    await closed;
    lines.close();
    throw error;
  }
}

async function open(chromium,origin,javascript,viewport) {
  const browser = await chromium.launch({executablePath:process.env.WISP_CHROME});
  try {
    const page = await browser.newPage({viewport,timezoneId:'Asia/Taipei',locale:'zh-TW'});
    await page.clock.setFixedTime(new Date((await call(origin,'receipt')).clock*1000));
    page.setDefaultTimeout(8000);
    page.on('pageerror',error=>process.stderr.write(error.message+'\n'));
    await page.route('**/*',route=>{
      const url = new URL(route.request().url());
      if(url.origin!==origin)return route.abort();
      return url.pathname==='/__fixture/bundle.js'
        ?route.fulfill({body:javascript,contentType:'text/javascript'}):route.continue();
    });
    await page.goto(origin);
    return {browser,page};
  } catch(error) {
    await browser.close();
    throw error;
  }
}

async function call(origin,name,method='GET') {
  const response=await fetch(origin+'/__fixture/'+name,{method,signal:AbortSignal.timeout(8000)});
  assert.equal(response.status,200,name);
  return response.json();
}

async function submit(page,text) {
  await page.getByRole('textbox',{name:'原對話'}).fill(text);
  await page.getByRole('button',{name:'送出',exact:true}).click();
  await page.getByRole('textbox',{name:'原對話'}).waitFor();
}
const status=(card,name)=>card.getByRole('status').filter({hasText:name}).first().waitFor();
const card=page=>page.getByRole('region',{name:'客服案件'});
const screenshot=async(locator,name)=>output&&locator.screenshot({path:join(output,name+'.png')});

async function verifyNativeShelf(browser, origin) {
  const page = await browser.newPage({viewport:{width:390,height:740},colorScheme:'dark'});
  page.on('pageerror',error=>process.stderr.write('native shelf '+error.message+'\n'));
  const assets = new Map(await Promise.all(['wisp-home.js','wisp-home.css'].map(async name=>
    [name,await readFile(join(source,'wisp',name),'utf8')])));
  await page.addInitScript(()=>{
    window.wispDesktop={async tasks(){
      const response=await fetch('/api/plugins/wisp-core/case-notifications');
      const {pending}=await response.json();
      return pending.map(item=>({session:item.session_id,lifecycleState:'ACTION_REQUIRED_USER',
        title:'杉丘保固案件',archived:false,noticeAt:item.occurred_at}));
    }};
  });
  await page.route('**/*',route=>{
    const url = new URL(route.request().url());
    if(url.origin!==origin)return route.abort();
    const asset=url.pathname.slice(1);
    if(assets.has(asset))return route.fulfill({body:assets.get(asset),
      contentType:asset.endsWith('.js')?'text/javascript; charset=utf-8':'text/css; charset=utf-8'});
    if(url.pathname==='/__fixture/native-home')return route.fulfill({contentType:'text/html',body:
      '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'+
      '<link rel="stylesheet" href="/wisp-home.css"><script src="/wisp-home.js"></script><div id="root"></div>'});
    if(url.pathname==='/assets/icon.png')return route.fulfill({path:join(source,'wisp/pwa/wisp-icon-512.png')});
    return route.continue();
  });
  await page.goto(origin+'/__fixture/native-home');
  const shelf=page.locator('#wisp-home');
  const button=shelf.getByText('案件待辦 1',{exact:true});
  await button.click();
  const notice=shelf.getByRole('list',{name:'案件待辦'}).getByRole('button',{name:/杉丘保固案件/});
  await notice.waitFor();
  await screenshot(shelf.locator('.wisp-inner'),'synthetic-native-case-notice');
  await notice.click();
  await page.waitForFunction(session=>location.hash==='#/'+session,session);
  assert.equal(await shelf.isVisible(),false);
  await page.close();
}

async function verify(profile,javascript) {
  const {chromium}=require(require.resolve('playwright',browserDependencies));
  let server=await start(profile),browser;
  const checkpoints={};
  try {
    let page;
    ({browser,page}=await open(chromium,server.origin,javascript,{width:1180,height:900}));
    await submit(page,request);
    await status(card(page),'等待你確認');
    const notices=page.getByRole('button',{name:'案件待辦 1'});
    await notices.waitFor({timeout:25000});
    assert.equal((await call(server.origin,'receipt')).send_count,0);
    await card(page).getByRole('button',{name:'檢閱並寄出'}).click();
    assert.equal((await call(server.origin,'receipt')).send_count,0);
    await card(page).getByRole('button',{name:'確認寄出',exact:true}).click();
    await status(card(page),'等待對方回覆');
    assert.equal((await call(server.origin,'receipt')).send_count,1);
    await card(page).getByText('下次排程查信',{exact:false}).waitFor();
    const afterSend=await fetch(server.origin+'/api/plugins/wisp-core/sessions/'+session+'/case');
    assert.equal((await afterSend.json()).case.thread_id,'synthetic-sugi-thread');
    await screenshot(page.getByRole('region',{name:'對話回合'}).first(),'synthetic-waiting-external');
    await browser.close();browser=undefined;
    const polled=await call(server.origin,'vendor-response','POST');
    assert.equal(polled.checked,1,'background due path detected the synthetic provider response');
    assert.equal(polled.unavailable,0);
    checkpoints.beforeRestart=await call(server.origin,'receipt');
    assert(checkpoints.beforeRestart.thread_read_count>0);
    await call(server.origin,'next-day','POST');
    await server.close();server=undefined;

    server=await start(profile);
    ({browser,page}=await open(chromium,server.origin,javascript,{width:1180,height:900}));
    await page.getByText(request,{exact:true}).waitFor();
    await page.getByRole('button',{name:'案件待辦 1'}).click();
    const notice=page.getByRole('dialog',{name:'案件待辦'}).getByRole('button',{name:/收到回信，請檢閱草稿/});
    await notice.waitFor();
    await screenshot(page.locator('main > header'),'synthetic-web-case-notice');
    await notice.click();
    await page.waitForFunction(session=>location.hash==='#/'+session,session);
    await verifyNativeShelf(browser,server.origin);
    await submit(page,'現在呢？');
    const reread=page.getByRole('region',{name:'對話回合'}).filter({hasText:'現在呢？'});
    const latest=reread.getByRole('region',{name:'客服案件'});
    await reread.getByRole('article',{name:'Wisp'}).getByText('客服已回覆，正在等你確認回信草稿。',{exact:false}).waitFor();
    await status(latest,'等待你確認');
    if(advocacyMode){
      await latest.getByText('爭取個案免費檢驗與換新',{exact:true}).waitFor();
      await latest.getByRole('button',{name:'補充已確認的事實'}).click();
      await latest.getByLabel('對應品項').fill('線材');
      await latest.getByLabel('實際使用月數').fill('1–2');
      await latest.getByLabel('使用期間沒有外力拉扯').check();
      await latest.getByLabel('觀察到接頭與本體分離').check();
      await latest.getByRole('button',{name:'依事實更新草稿'}).click();
      await latest.getByText('草稿已依案件事實更新，請檢閱。',{exact:true}).waitFor();
      await latest.getByText(/我實際使用這項產品約 1–2 個月/).first().waitFor();
      assert(await latest.getByRole('button',{name:'檢閱並寄出'}).isEnabled());
      await screenshot(latest,'synthetic-advocacy-draft');
    }else{
      await latest.getByText(/在什麼情境下鬆脫/).first().waitFor();
      await latest.getByText(/能否補充接頭近照/).first().waitFor();
      await latest.getByRole('region',{name:'案件草稿'}).getByText('回覆草稿',{exact:true}).waitFor();
      await card(page).last().getByText('排程已到，待查信',{exact:false}).waitFor();
      await screenshot(reread,'synthetic-next-day-reply-draft');
      assert(await latest.getByRole('button',{name:'檢閱並寄出'}).isDisabled());
      await latest.getByRole('button',{name:'改用先確認收到的回覆'}).click();
      assert.match(await latest.getByRole('textbox',{name:'郵件正文'}).inputValue(),/已收到您的說明/);
      await latest.getByRole('button',{name:'保存草稿',exact:true}).click();
      await latest.getByText('草稿已保存。',{exact:true}).waitFor();
      assert(await latest.getByRole('button',{name:'檢閱並寄出'}).isEnabled());
    }
    await page.setViewportSize({width:390,height:844});
    assert(await latest.evaluate(node=>node.scrollWidth<=node.clientWidth+1),'the original inline case fits a narrow chat');
    assert.equal(await page.locator('aside').count(),0);
    checkpoints.afterRestart=await call(server.origin,'receipt');
    assert.notEqual(checkpoints.beforeRestart.pid,checkpoints.afterRestart.pid);
    assert.equal(checkpoints.afterRestart.clock-checkpoints.beforeRestart.clock,86400);
    assert.equal(checkpoints.afterRestart.session_id,checkpoints.beforeRestart.session_id);
    assert.equal(checkpoints.afterRestart.send_count,1,'reply drafting never authorizes another send');
    if(advocacyMode){
      await browser.close();browser=undefined;
      await server.close();server=undefined;
      server=await start(profile);
      ({browser,page}=await open(chromium,server.origin,javascript,{width:1180,height:900}));
      await page.getByText(request,{exact:true}).waitFor();
      const reopened=card(page).last();
      await reopened.getByText(/我實際使用這項產品約 1–2 個月/).first().waitFor();
      await status(reopened,'等待你確認');
      const finalRead=await fetch(server.origin+'/api/plugins/wisp-core/sessions/'+session+'/case');
      const saved=(await finalRead.json()).case;
      assert.equal(saved.draft.version,2);
      assert.equal(saved.draft.status,'DRAFT');
      checkpoints.afterRevisionReopen=await call(server.origin,'receipt');
      assert.notEqual(checkpoints.afterRevisionReopen.pid,checkpoints.afterRestart.pid);
      assert.equal(checkpoints.afterRevisionReopen.send_count,1);
    }else{
      await latest.getByRole('button',{name:'修改草稿',exact:true}).click();
      const picker=latest.getByLabel('加入圖片附件');
      await picker.setInputFiles({name:'錯誤照片.svg',mimeType:'image/svg+xml',buffer:Buffer.from('<svg/>')});
      await latest.getByRole('alert').filter({hasText:'JPEG 或 PNG'}).waitFor();
      assert(await latest.getByRole('button',{name:'保存草稿',exact:true}).isDisabled());
      await picker.setInputFiles({name:'線材接頭.png',mimeType:'image/png',buffer:photo});
      await latest.getByText('線材接頭.png',{exact:true}).waitFor();
      await latest.getByRole('textbox',{name:'郵件正文'}).fill('您好，附上測試用的線材接頭圖片。再麻煩確認，謝謝。');
      await latest.getByRole('button',{name:'保存草稿',exact:true}).click();
      await latest.getByText('草稿已保存。',{exact:true}).waitFor();
      await latest.getByRole('button',{name:'檢閱並寄出'}).click();
      await latest.getByRole('button',{name:'預覽 線材接頭.png'}).click();
      const preview=latest.getByRole('img',{name:'線材接頭.png'});
      await preview.waitFor();
      assert.equal(await preview.evaluate(image=>image.decode().then(()=>image.naturalWidth)),144);
      assert.equal((await call(server.origin,'receipt')).send_count,1);
      await screenshot(latest,'synthetic-case-image-review');
      await latest.getByRole('button',{name:'確認寄出',exact:true}).click();
      await status(latest,'等待對方回覆');
      await latest.getByRole('button',{name:'核對 Gmail 寄件收據'}).click();
      await latest.getByText('Gmail 已核對第 3 版寄件收據與圖片附件。',{exact:true}).waitFor();
      checkpoints.attachmentSent=await call(server.origin,'receipt');
      assert.equal(checkpoints.attachmentSent.send_count,2);
      assert.deepEqual(checkpoints.attachmentSent.attachments,[{
        filename:'線材接頭.png',sha256:createHash('sha256').update(photo).digest('hex'),
      }]);
      await screenshot(latest,'synthetic-case-image-receipt');
    }
    if(output)await writeFile(join(output,'synthetic-browser-receipt.json'),JSON.stringify(checkpoints,null,2)+'\n');
    process.stdout.write('PASS isolated Wisp case browser acceptance\n');
  } finally {
    if(browser)await browser.close();
    if(server)await server.close();
  }
}

const profile=await mkdtemp(join(tmpdir(),'wisp-case-browser-'));
try {
  if(output)await mkdir(output,{recursive:true});
  await verify(profile,await bundle());
} finally {
  await rm(profile,{recursive:true,force:true});
}
