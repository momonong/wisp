// node wisp/tests/overview-browser.mjs with WISP_PLAYWRIGHT_ROOT set to a local
// dependency root. No server, browser download, profile or subscription needed.
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';

const require = createRequire(import.meta.url);
const load = (name, root) => require.resolve(name, root ? {paths: [root]} : undefined);
const browserRoot = process.env.WISP_PLAYWRIGHT_ROOT;
const reactRoot = process.env.WISP_TEST_REACT_ROOT ?? browserRoot;
const {chromium, webkit} = require(load('playwright', browserRoot));
const esbuild = require(load('esbuild', process.env.WISP_TEST_ESBUILD_ROOT ?? reactRoot));
const output = process.env.WISP_TEST_OUTPUT || resolve(import.meta.dirname, '../../.tmp/overview-check');
const now = 1798761600;
const quota = (short, weekly) => ({state:'ready', checked_at:now, windows:[
  {seconds:18000, remaining:short, reset_at:now+7200},
  {seconds:604800, remaining:weekly, reset_at:now+172800}]});
const projects = ['海岸圖鑑','城市散步'].map((project, i) => {
  const session_id = 'sample-'+i, state = i ? 'running' : 'decision';
  const counts = {conversations:1,tasks:1,running:i,decision:1-i,failed:0,completed:0,other:0};
  const title = i ? '規劃雨天散步路線' : '檢閱潮間帶觀察紀錄';
  return {project,group:session_id,session_id,title,counts,category_key:String(i+1).repeat(64),
    category:i?'創作與興趣':'研究與寫作',items:[{
    session_id,conversation_id:session_id,objective_id:String(i+1).repeat(32),title,state,status:i?'RUNNING':'PROPOSED',
    summary:i?'正在執行':'等你批准任務',updated_at:now-i*60,
    model:'gpt-6.3-astra',team_available:!i}]};
});
const fixtures = {
  'GET /project-progress':{projects,totals:{...projects[0].counts,conversations:2,tasks:2,running:1},
    gpus:[{name:'NVIDIA GeForce RTX 4090',percent:17,used_mib:5120,total_mib:24576}]},
  'POST /subscriptions/limits':{codex:quota(.82,.61),gemini:quota(.73,.48)}
};

const sdk = `
import React from 'react';
const h=React.createElement, atom=value=>({get:()=>value}), dialog=React.createContext(null);
export const host={state:{profile:atom('fixture'),connectionId:atom('demo'),focusedStoredSessionId:atom(null),
  focusedSessionProfile:atom(null),viewport:atom({width:innerWidth,narrow:innerWidth<700})},openSession(){}};
export const useValue=state=>state.get(), gatewayActivationEpoch=()=>1, useGatewayActivationEpoch=gatewayActivationEpoch;
export const Button=({variant,size,...props})=>h('button',props), DialogTitle='h2';
export const Dialog=({children,...value})=>h(dialog.Provider,{value},children);
export function DialogTrigger({children}){
  const {open,onOpenChange}=React.useContext(dialog);
  return React.cloneElement(children,{'aria-expanded':open,onClick:()=>onOpenChange(!open)});
}
export const DialogContent=({style,children})=>h('section',{role:'dialog',style},h('div',null,children));
`;
const bundle = await esbuild.build({
  bundle:true, write:false, format:'iife', define:{'process.env.NODE_ENV':'"production"'},
  stdin:{resolveDir:import.meta.dirname, contents:`
    import {createRoot} from 'react-dom/client';
    import plugin from '../extensions/core/desktop/plugin.js';
    const fixtures=${JSON.stringify(fixtures)}, entries=[];
    window.calls=[];
    plugin.register({register:item=>entries.push(item), async rest(path,{method='GET',body}={}){
      const key=method+' '+path;
      window.calls.push(key);
      const projects=fixtures['GET /project-progress'].projects;
      if(key==='PUT /project-category'){
        if(window.rejectSave)throw Error('offline');
        const project=projects.find(row=>row.category_key===body.category_key);
        project.category=body.category;
        return body;
      }
      if(path.startsWith('/conversation-projects?'))return {
        items:projects.map(row=>({...row,id:row.session_id,key:row.session_id})),projects,project_schema:2};
      if(!fixtures[key])throw Error(key);
      return structuredClone(fixtures[key]);
    }});
    for(const id of ['project-overview','conversation-projects']){
      const node=document.createElement('div');
      document.querySelector('#root').append(node);
      createRoot(node).render(entries.find(item=>item.id===id && item.area==='composer.leading').render());
    }
  `},
  plugins:[{name:'fixture-sdk',setup(builder){
    builder.onResolve({filter:/^@hermes\/plugin-sdk$/},()=>({path:'sdk',namespace:'fixture'}));
    builder.onLoad({filter:/.*/,namespace:'fixture'},()=>({contents:sdk}));
    builder.onResolve({filter:/^react(?:-dom)?(?:\/.*)?$/},args=>({path:load(args.path,reactRoot)}));
  }}]
});
const url = 'https://fixture.invalid/wisp/';
const html = `<!doctype html><html lang="zh-Hant"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
*{box-sizing:border-box}body{margin:0;background:#e7e9ee;color:#182032;font:16px/1.5 system-ui;
 --ui-text-primary:#182032;--ui-text-secondary:#475569;--ui-bg-primary:white;--ui-bg-secondary:#f4f6fa;--ui-stroke-secondary:#d4dae4}
[role=dialog]{position:fixed;left:50%;top:50%;transform:translate(-50%,-50%);background:white;border-radius:14px;overflow:hidden}
[role=dialog]>div{height:100%;display:flex;flex-direction:column;overflow:hidden}
h2{font-size:20px;margin:0}button,input,select{font:inherit;color:inherit}
button{border-radius:8px;border:1px solid var(--ui-stroke-secondary);background:white;padding:6px 10px}
#root>button[aria-expanded=true]{visibility:hidden}
</style><div id="root"></div></html>`;

async function check(browser,width){
  const name=browser.browserType().name(), errors=[];
  const page=await browser.newPage({viewport:{width,height:width===768?1024:844},hasTouch:true,isMobile:true,
    userAgent:'Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1',
    serviceWorkers:'block',timezoneId:'Asia/Taipei'});
  page.setDefaultTimeout(5000);
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*',route=>route.request().url()===url?
    route.fulfill({contentType:'text/html',body:html}):route.abort());
  await page.clock.setFixedTime(new Date(now*1000));
  await page.goto(url+(width===768?'#/':''));
  await page.addScriptTag({content:bundle.outputFiles[0].text});
  const dialog=page.getByRole('dialog'), button=label=>page.getByRole('button',{name:label,exact:true});
  const label=text=>dialog.getByText(text,{exact:true});
  for(const text of ['工作總覽','有 1 張卡等你決定 · 1 張進行中','訂閱剩餘額度','Codex','Gemini',
    '82%','61%','73%','48%','NVIDIA GeForce RTX 4090 使用率 17% · 顯示記憶體 5.0 / 24.0 GiB',
    ...projects.flatMap(p=>[p.project,p.title])])await label(text).waitFor();
  for(const [name,fraction] of [['Codex',.61],['Gemini',.48]])
    assert.equal(await dialog.getByRole('progressbar',{name:name+' 每週剩餘額度'}).getAttribute('value'),String(fraction));
  const stats=await dialog.evaluate(node=>{
    const rect=node.getBoundingClientRect();
    const visible=[node,...node.querySelectorAll('*')].filter(el=>el.getClientRects().length>0);
    return {fits:rect.left>=-1&&rect.right<=innerWidth+1&&rect.top>=-1&&rect.bottom<=innerHeight+1,
      overflow:visible.filter(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+1).map(el=>el.tagName),
      font:Math.min(...visible.filter(el=>[...el.childNodes].some(c=>c.nodeType===3&&c.data.trim()))
        .map(el=>parseFloat(getComputedStyle(el).fontSize)))};
  });
  await page.screenshot({path:join(output,name+'-'+width+'.png')});
  assert.ok(stats.fits && Number.isFinite(stats.font) && stats.font>=13,JSON.stringify(stats));
  assert.deepEqual(stats.overflow,[]);
  const categories=dialog.getByRole('combobox',{name:'篩選專案類別'});
  await categories.selectOption({label:'研究與寫作'});
  await label('城市散步').waitFor({state:'hidden'});
  await button('進行中').click();
  await label('目前沒有「進行中」的任務卡。').waitFor();
  await categories.selectOption({label:'全部類別'});
  await label('城市散步').waitFor();
  await button('待決定').click();
  await label('城市散步').waitFor({state:'hidden'});
  await label('海岸圖鑑').waitFor();
  await button('可分工').click();
  await label('預覽分工 ›').waitFor();
  assert.equal(await label('城市散步').count(),0);
  await button('返回對話').click();
  await dialog.waitFor({state:'hidden'});
  await button('總覽').click();
  await label('海岸圖鑑').waitFor();
  const edit=button('更改「海岸圖鑑」的類別');
  await edit.click();
  const form=dialog.getByRole('form',{name:'更改專案類別'});
  await form.getByRole('combobox').selectOption({label:'自訂類別…'});
  await form.getByRole('textbox').fill('野外實習');
  await page.evaluate(()=>{window.rejectSave=true;});
  await button('儲存類別').click();
  await form.getByRole('alert').waitFor();
  await page.evaluate(()=>{window.rejectSave=false;});
  await button('儲存類別').click();
  await dialog.getByRole('region',{name:'野外實習',exact:true}).waitFor();
  await button('返回對話').click();
  await button('專案').click();
  await dialog.getByRole('region',{name:'野外實習',exact:true}).waitFor();
  await dialog.getByRole('searchbox').fill('野外');
  await label('城市散步').waitFor({state:'hidden'});
  await edit.click();
  await form.getByRole('combobox').selectOption({label:'未設類別'});
  await button('儲存類別').click();
  await dialog.getByRole('region',{name:'未設類別',exact:true}).waitFor();
  await page.screenshot({path:join(output,'projects-'+name+'-'+width+'.png')});
  await button('返回對話').click();
  await button('總覽').click();
  await dialog.getByRole('region',{name:'未設類別',exact:true}).waitFor();
  assert.deepEqual(new Set(await page.evaluate(()=>window.calls)),new Set([...Object.keys(fixtures),
    'PUT /project-category','GET /conversation-projects?offset=0']));
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({name,width,...stats}));
  await page.close();
}
await mkdir(output,{recursive:true});
for(const engine of [chromium,webkit]){
  if(engine===webkit&&!existsSync(webkit.executablePath())){console.log('WebKit unavailable, skipped');continue;}
  const browser=await engine.launch(engine===chromium?{executablePath:process.env.WISP_CHROME}:{});
  try{for(const width of engine===chromium?[390,768,1024,1440]:[768])await check(browser,width);}
  finally{await browser.close();}
}
