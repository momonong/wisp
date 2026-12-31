import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import { webcrypto } from 'node:crypto';

async function load({revealPane,initialSession='chat-a',request,navigate,settings,localStorage,focusedUsage,openSession,openWorkspace,composerHost,document,streamdown,userAgent='',protocol='https:',origin,nativeHome=false,viewport={width:1400,height:900,narrow:false},touch=false}={}){
  let session=initialSession,profile='',epoch=1;
  let hookIndex=0,states,effects,pendingEffects;
  const timers=new Set();
  const useState=initial=>{
    const index=hookIndex++,rootStates=states;
    if(!(index in rootStates))rootStates[index]=initial;
    return [rootStates[index],next=>{rootStates[index]=typeof next==='function'?next(rootStates[index]):next;}];
  };
  const useEffect=(effect,deps)=>{
    const index=hookIndex++,old=effects[index];
    if(!old||deps.some((value,i)=>value!==old.deps[i]))pendingEffects.push(()=>{
      old?.cleanup?.();effects[index]={deps,cleanup:effect()};
    });
  };
  const useRef=initial=>useState({current:initial})[0];
  const atom=get=>({get});
  const sdk={host:{revealPane,request,navigate,settings,openSession,openWorkspace,composer:composerHost,state:{focusedStoredSessionId:atom(()=>session),profile:atom(()=>profile),focusedSessionProfile:atom(()=>profile),focusedUsage:atom(()=>focusedUsage),viewport:atom(()=>viewport)}},gatewayActivationEpoch:()=>epoch,
    useGatewayActivationEpoch:()=>epoch,useValue:a=>a.get(),Button:'button',Textarea:'textarea',TRANSCRIPT_DIRECTIVE_AREA:'transcript.directives',
    Popover:'popover-shell',PopoverContent:'popover-content',PopoverTrigger:'popover-trigger',Dialog:'dialog-shell',DialogContent:'dialog-content',DialogTitle:'dialog-title',DialogTrigger:'dialog-trigger',
    ...(streamdown?{Streamdown:streamdown}:{})};
  const window={navigator:{userAgent},location:{protocol,origin},matchMedia:()=>({matches:touch}),localStorage};
  if(nativeHome){
    window.top=window;
    window.wispDesktop={tasks:async()=>[]};
    window.dispatchEvent=()=>{};
  }
  const context=vm.createContext({Event,console,crypto:webcrypto,window,document,setTimeout,clearTimeout,setInterval:fn=>{timers.add(fn);return fn;},clearInterval:fn=>timers.delete(fn),URLSearchParams});
  const jsx=(type,props,...children)=>({type,props:{...props,children:children.length?children:props?.children}});
  const modules={
    '@hermes/plugin-sdk':new vm.SyntheticModule(Object.keys(sdk),function(){for(const[k,v]of Object.entries(sdk))this.setExport(k,v);},{context}),
    react:new vm.SyntheticModule(['createElement','useState','useEffect','useRef'],function(){
      this.setExport('createElement',jsx);this.setExport('useState',useState);this.setExport('useEffect',useEffect);
      this.setExport('useRef',useRef);
    },{context})};
  const module=new vm.SourceTextModule(await readFile('wisp/extensions/core/desktop/plugin.js','utf8'),{context});
  await module.link(name=>modules[name]);await module.evaluate();
  const mountElement=element=>{
    const root={states:[],effects:[],pendingEffects:[]};
    return {render:()=>{
      hookIndex=0;({states,effects,pendingEffects}=root);
      const tree=element.type(element.props);
      while(pendingEffects.length)pendingEffects.shift()();
      return tree;
    },poll:async()=>{for(const timer of [...timers])await timer();},flush:()=>new Promise(resolve=>setImmediate(resolve))};
  };
  return {api:module.namespace,window,switchProfile:next=>{profile=next;epoch++;},switchSession:()=>{session='chat-b';epoch++;},focusSession:next=>{session=next;},mount:ctx=>{
    const contributions=[];module.namespace.default.register({...ctx,register:c=>contributions.push(c)});
    return mountElement(contributions[0].render());
  },mountElement,mountDirective:(ctx,id)=>{
    const contributions=[];module.namespace.default.register({...ctx,register:c=>contributions.push(c)});
    return mountElement(contributions.find(entry=>entry.id==='task-card').data.render({attrs:{id},sessionId:session}));
  },mountMail:(ctx,id)=>{
    const contributions=[];module.namespace.default.register({...ctx,register:c=>contributions.push(c)});
    const inline=id!==undefined;
    const entry=contributions.find(c=>c.id===(inline?'mail-card':'gmail'));
    return mountElement(inline?entry.data.render({attrs:id?{id}:{},sessionId:session}):entry.render());
  },mountMemories:ctx=>{
    const contributions=[];module.namespace.default.register({...ctx,register:c=>contributions.push(c)});
    return mountElement(contributions.find(c=>c.id==='memories').render());
  },mountCase:(ctx,id)=>{
    const contributions=[];module.namespace.default.register({...ctx,register:c=>contributions.push(c)});
    const entry=contributions.find(c=>c.id==='case-card');
    assert(entry,'Register the Wisp case transcript directive');
    return mountElement(entry.data.render({attrs:id?{id}:{},sessionId:session}));
  },mountCaseStatus:ctx=>{
    const contributions=[];module.namespace.default.register({...ctx,register:c=>contributions.push(c)});
    return mountElement(contributions.find(c=>c.id==='case-status').render());
  },mountNotices:ctx=>{
    const contributions=[];module.namespace.default.register({...ctx,register:c=>contributions.push(c)});
    const entry=contributions.find(c=>c.id==='case-notices');
    assert.equal(entry?.area,'titleBar.center');
    return mountElement(entry.render());
  },mountProjects:ctx=>{
    const contributions=[];module.namespace.default.register({...ctx,register:c=>contributions.push(c)});
    return mountElement(contributions.find(c=>c.id==='conversation-projects').render());
  },mountOverview:ctx=>mountElement({type:module.namespace.SourceOverview,props:{ctx}}),
    mountCard:props=>mountElement({type:module.namespace.TaskCard,props}),
    mountGeneralGoal:props=>mountElement({type:module.namespace.GeneralGoalForm,props}),
    mountMailCard:props=>mountElement({type:module.namespace.MailCard,props}),
    mountNotes:props=>mountElement({type:module.namespace.TaskNotes,props})};
}

function nodes(tree){
  if(Array.isArray(tree))return tree.flatMap(nodes);
  return tree&&typeof tree==='object'?[tree,...(tree.props?.children??[]).flatMap(nodes)]:[];
}
function content(tree){return nodes(tree).flatMap(node=>(node.props?.children??[]).filter(child=>typeof child==='string')).join(' ');}

test('Wisp raises the native chat text size once and respects later user changes',async()=>{
  const saved=new Map(), writes=[];
  let scale=110;
  const {api}=await load({localStorage:{getItem:key=>saved.get(key)??null,setItem:(key,value)=>saved.set(key,value)},
    settings:{get:key=>{assert.equal(key,'chatTextScale');return scale;},set:(key,value)=>{writes.push([key,value]);scale=value;}}});
  api.default.register({register(){}});
  assert.deepEqual(writes,[['chatTextScale',125]]);
  scale=100;
  api.default.register({register(){}});
  assert.equal(scale,100);
  assert.equal(writes.length,1);
});

test('Android web workspace settings link to the two installed Wisp device settings',async()=>{
  for(const [userAgent,protocol,visible] of [
    ['Mozilla/5.0 (Linux; Android 15)','https:',true],
    ['Mozilla/5.0 (X11; Linux x86_64)','https:',false],
    ['Android','file:',false]
  ]){
    const {api}=await load({userAgent,protocol});
    const pages=[];
    api.default.register({register(){},registerSettingsPage:page=>pages.push(page)});
    assert.equal(pages.length,visible?1:0);
    if(visible){
      assert.equal(pages[0].title,'Wisp 手機設定');
      const links=nodes(pages[0].render()).filter(node=>node.type==='a');
      assert.deepEqual(links.map(node=>[content(node),node.props.href]),[
        ['變更連線位置','intent://settings/connection#Intent;scheme=wisp;package=me.momonong.wisp;end'],
        ['應用程式更新','intent://settings/updates#Intent;scheme=wisp;package=me.momonong.wisp;end']
      ]);
    }
  }
});

test('Hermes Projects owns workspace grouping and a prior label still finds the original chat',async()=>{
  const calls=[];const opened=[];
  const tester=await load({request:async(method,params)=>{
    calls.push(method);
    assert.equal(method,'projects.tree');
    return {projects:[{id:'native-project',label:'Hermes 研究',sessionIds:['chat-a']}]};
  },openSession:async(id)=>opened.push(id)});
  const entry={id:'chat-a',key:'chat-root',title:'原本的對話',project:'舊手動標籤',group:'舊手動標籤',source:'manual'};
  const mounted=tester.mountProjects({rest:async()=>({items:[entry],focused:entry,next_offset:null})});
  const dialog=mounted.render();
  assert.equal(typeof dialog.props.onOpenChange,'function');
  dialog.props.onOpenChange(true);
  mounted.render();await mounted.flush();
  let tree=mounted.render();
  assert.deepEqual(calls,['projects.tree']);
  assert.match(content(tree),/目前對話 · Hermes 研究/);
  assert.match(content(tree),/舊手動標籤/);
  nodes(tree).find(node=>node.props?.type==='search').props.onChange({target:{value:'舊手動標籤'}});
  tree=mounted.render();
  await findButton(tree,'原本的對話').props.onClick();
  assert.deepEqual(opened,['chat-a']);
});
function card(tree){return nodes(tree).find(node=>node.props?.task)?.props;}

const caseId='c'.repeat(32);
const caseDraft={id:'d'.repeat(32),version:1,status:'DRAFT',recipient:'support@example.invalid',
  subject:'商品保固申請',body:'您好，使用情境為【待補】。'};
const waitingCase={task_id:caseId,session_id:'chat-a',thread_id:'synthetic-thread',
  subject:'商品保固申請',lifecycle_state:'WAITING_EXTERNAL',next_action:'WAIT_FOR_REPLY',
  updated_at:1796170000,next_check_at:Date.now()/1000+3600,last_checked_at:1796170100,version:2};
const needsReply={...waitingCase,lifecycle_state:'ACTION_REQUIRED_USER',next_action:'CONFIRM_DRAFT',version:3,
  next_check_at:1,draft:caseDraft,questions:['請問是在什麼情境下使用？']};
test('global pending notices survive chat switches but never show a prior profile result',async()=>{
  const calls=[],opened=[];
  let delayed;
  const {mountNotices,switchProfile,focusSession}=await load({initialSession:null,
    openSession:async (...args)=>opened.push(args)});
  const response={count:1,pending:[{task_id:caseId,session_id:'original-case',
    kind:'REPLY_RECEIVED',case_version:3,occurred_at:1796170100}]};
  const view=mountNotices({rest:async path=>{
    calls.push(path);
    if(calls.length===2)return new Promise(resolve=>{delayed=resolve;});
    return calls.length===1?response:{count:0,pending:[]};
  }});
  view.render();await view.flush();
  assert.match(content(view.render()),/案件待辦 1/);
  focusSession('chat-b');
  let tree=view.render();
  assert.match(content(tree),/案件待辦 1/);
  nodes(tree).find(n=>n.type==='popover-shell').props.onOpenChange(true);
  tree=view.render();
  await nodes(tree).find(n=>n.type==='button'&&content(n).includes('收到回信')).props.onClick();
  assert.equal(opened[0][0],'original-case');
  const ticking=view.poll();
  switchProfile('separate-profile');
  assert.equal(view.render(),null);
  delayed(response);
  await ticking;
  await view.flush();
  assert.equal(view.render(),null);
  assert.deepEqual(calls,['/case-notifications','/case-notifications','/case-notifications']);
});

test('the original case directive shows who is waiting and updates after checking mail',async()=>{
  const {mountCase}=await load();
  const calls=[];
  const flow=mountCase({rest:async(path,options)=>{
    calls.push({path,options});return {case:options?.method==='POST'?needsReply:waitingCase};
  }},caseId);
  flow.render();await flow.flush();
  const waiting=content(flow.render());
  for(const text of ['等待對方回覆','最後更新','下次排程查信','上次查信'])assert.match(waiting,new RegExp(text));
  assert.equal(calls[0].path,`/cases/${caseId}?session_id=chat-a`);
  await findButton(flow.render(),'立即檢查最新來信').props.onClick();
  const latest=content(flow.render());
  assert.match(latest,/等待你確認/);
  assert.match(latest,/排程已到，待查信/);
  assert.match(latest,/請問是在什麼情境下使用/);
  assert.match(latest,/使用情境為【待補】/);
  assert.equal(calls[1].path,`/cases/${caseId}/check`);
  assert.equal(calls[1].options.body.session_id,'chat-a');
});

test('the case waiting label appears in the composer status and expanded case card',async()=>{
  const {mountCase,mountCaseStatus}=await load();
  const label='等待維修窗口確認 <strong>回信</strong>';
  let current={...waitingCase,waiting_label:label};
  const ctx={rest:async()=>({case:current})};
  const banner=mountCaseStatus(ctx);
  const inline=mountCase(ctx,caseId);
  const statusText=tree=>content(nodes(tree).find(n=>n.type==='strong'&&n.props.role==='status'));
  banner.render();inline.render();await banner.flush();
  assert.equal(statusText(banner.render()),label);
  assert.equal(statusText(inline.render()),label);
  findButton(banner.render(),'查看案件現況').props.onClick();
  assert.equal(statusText(banner.render()),label);

  current={...needsReply,waiting_label:label};
  await banner.poll();
  assert.equal(statusText(banner.render()),'等待你確認');
  assert.equal(statusText(inline.render()),'等待你確認');
});

test('the original case asks for the Gmail receipt with a read-only request',async()=>{
  const {mountCase,switchSession}=await load();
  const calls=[];
  const flow=mountCase({rest:async(path,options)=>{
    calls.push({path,options});
    return path.includes('/send-receipt?')?
      {receipt:{status:'VERIFIED',source:'gmail-oauth',draft_version:2}}:
      {case:{...waitingCase,sent_message_id:'synthetic-sent'}};
  }},caseId);
  flow.render();await flow.flush();
  const button=findButton(flow.render(),'核對 Gmail 寄件收據');
  assert(button);
  await button.props.onClick();
  assert.deepEqual(calls[1],{path:`/cases/${caseId}/send-receipt?session_id=chat-a`,options:undefined});
  assert.match(content(flow.render()),/Gmail 已核對第 2 版寄件收據/);
  switchSession();
  await button.props.onClick();
  assert.equal(calls.length,2);
});

test('case facts regenerate a reviewable draft in the original chat without sending it',async()=>{
  const {mountCase}=await load();
  const calls=[];
  const old={...needsReply,latest_inbound:{id:'reply',body:'不予保固。'}};
  const revised={...old,draft:{...old.draft,version:2,body:'請工程人員檢驗。',advocacy:{summary:'爭取個案免費檢驗與換新'}}};
  const flow=mountCase({rest:async(path,options)=>{calls.push({path,options});return {case:options?revised:old};}});
  flow.render();await flow.flush();
  const open=findButton(flow.render(),'補充已確認的事實');
  assert(open);open.props.onClick();
  assert(!findButton(flow.render(),'檢閱並寄出'));
  const form=flow.render();const item=nodes(form).find(n=>n.props?.name==='item');
  item.props.onChange({target:{value:'轉接線'}});
  await findButton(flow.render(),'依事實更新草稿').props.onClick();
  assert.equal(calls.length,2);
  assert.equal(calls[1].path,'/cases/'+caseId+'/advocacy');
  assert.equal(calls[1].options.body.session_id,'chat-a');
  assert.equal(calls[1].options.body.version,1);
  assert.equal(calls[1].options.body.facts.item,'轉接線');
  assert.match(content(flow.render()),/爭取個案免費檢驗與換新/);
  assert(findButton(flow.render(),'檢閱並寄出'));
});

test('a reopened case shows the draft and sends only the explicitly confirmed version',async()=>{
  const {mountCase}=await load();
  const calls=[];
  const flow=mountCase({rest:async(path,options)=>{
    calls.push({path,options});return {case:options?.method==='POST'?waitingCase:needsReply};
  }});
  flow.render();await flow.flush();
  assert.equal(calls[0].path,'/sessions/chat-a/case');
  const begin=findButton(flow.render(),'檢閱並寄出');
  await begin.props.onClick();
  assert.equal(calls.length,1);
  const confirm=findButton(flow.render(),'確認寄出');
  assert(confirm);
  await confirm.props.onClick();
  assert.equal(calls[1].path,`/cases/${caseId}/send`);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[1].options.body)),{
    session_id:'chat-a',draft_id:caseDraft.id,version:caseDraft.version,
  });
  assert.match(content(flow.render()),/等待對方回覆/);
});

test('a suspended mail connection preserves draft and prevents actions from another conversation',async()=>{
  const {mountCase,switchSession}=await load();
  const calls=[];
  const flow=mountCase({rest:async(path,options)=>{
    calls.push({path,options});return {case:{...needsReply,last_check_error:'GMAIL_NOT_READY'}};
  }},caseId);
  flow.render();await flow.flush();
  assert.match(content(flow.render()),/本機暫時無法查信/);
  assert.match(content(flow.render()),/使用情境為【待補】/);
  const check=findButton(flow.render(),'立即檢查最新來信');
  switchSession();
  await check.props.onClick();
  assert.equal(calls.length,1);
  assert.doesNotMatch(content(flow.render()),/使用情境/);
});

test('new mail cancels the stale close confirmation',async()=>{
  const {mountCase}=await load();
  const calls=[];
  let current=waitingCase;
  const flow=mountCase({rest:async(path,options)=>{
    calls.push({path,options});
    return {case:options?.method==='POST'?{...current,lifecycle_state:'RESOLVED',draft:null}:current};
  }},caseId);
  flow.render();await flow.flush();
  findButton(flow.render(),'結案').props.onClick();
  assert(findButton(flow.render(),'確認結案'));
  current=needsReply;
  await flow.poll();
  assert.equal(findButton(flow.render(),'確認結案'),undefined);
  findButton(flow.render(),'結案').props.onClick();
  await findButton(flow.render(),'確認結案').props.onClick();
  assert.equal(calls.at(-1).path,'/cases/'+caseId+'/resolve');
  assert.equal(calls.at(-1).options.body.version,needsReply.version);
});

const overviewFixture={sources:{hermes_default:{provider:'agy',model:'hydrogen'},config_status:'read',
  development_sources:[{id:'hermes-openai-codex',label:'ChatGPT／Codex 訂閱',protocol:'responses'}],authentication_checked:false,
  automatic_fallback:false,platform_supported:true,runtime_configured:true,executor:'OpenCode'},usage:{scope:'current-session',
  task_count:2,requests_used:8,dispatch_committed:7,unknown_tasks:1,unattributed_requests:0,
  request_states:{reserved:0,inflight:0,completed:6,failed:0,unknown:1,cancelled:1,unrecognized:0},
  by_model:[{provider:'hermes-openai-codex',model:'example-model',task_count:2,requests_used:8,dispatch_committed:7}],
  account_quota:null,tokens:null,cost:null}};

test('source and usage panel is a local read with no claim of account quota or integration',async()=>{
  const {api,mountOverview,switchSession}=await load();
  assert.equal(typeof api.SourceOverview,'function');
  const calls=[];const flow=mountOverview({rest:async(...args)=>{calls.push(args);return overviewFixture;}});
  const button=nodes(flow.render()).find(node=>node.type==='button');
  assert.equal(calls.length,0);
  await button.props.onClick();const text=content(flow.render());
  assert.equal(calls.length,1);assert.match(calls[0][0],/overview\?session_id=chat-a/);
  assert.equal(calls[0].length,1);
  for(const pattern of [/hydrogen/,/example-model/,/目標文件.*你下載並交給 agy/,/Broker 開發接點尚未接通/,/未查詢/,/不是.*帳戶/])assert.match(text,pattern);
  switchSession();assert.doesNotMatch(content(flow.render()),/example-model|hydrogen/);
});

test('a late usage response cannot be displayed in another session',async()=>{
  const {api,mountOverview,switchSession}=await load();
  assert.equal(typeof api.SourceOverview,'function');
  let finish;const flow=mountOverview({rest:()=>new Promise(resolve=>{finish=resolve;})});
  const request=nodes(flow.render()).find(node=>node.type==='button').props.onClick();
  switchSession();flow.render();finish(overviewFixture);await request;
  assert.doesNotMatch(content(flow.render()),/example-model|hydrogen/);
});

test('execution controls fail closed on missing or blocked capability while review and cancel remain available',async()=>{
  const {mountCard}=await load();
  const task={objective_id:'fixture',objective:'fixture',approval_version:1,status:'PROPOSED',provider:'hermes-openai-codex',model:'fixture',
    requests_used:0,limits:{max_requests:8,max_seconds:600},repo:'/fixture',allowed_paths:['app.py'],read_paths:['app.py'],
    allowed_commands:[{id:'test',argv:['python3','app.py']}],requests:[],permissions:[],checks:[],events:[]};
  const disabled={ready:false,issues:[{code:'EXECUTOR_PLATFORM_NOT_VERIFIED',message:'Windows 尚未驗證'}]};
  for(const capabilities of [undefined,{development:disabled,verification:disabled}]){
    const flow=mountCard({task:{...task,capabilities},act:()=>{},busy:false});
    const tree=flow.render();
    assert.equal(nodes(tree).find(n=>n.type==='button'&&content(n)==='批准開發').props.disabled,true);
    assert.equal(nodes(tree).find(n=>n.type==='button'&&content(n)==='拒絕提案').props.disabled,false);
    assert.match(content(tree),/尚未|無法/);
  }
  const ready={ready:true,issues:[],kernel_isolation_verified:false};
  const running=mountCard({task:{...task,status:'RUNNING',capabilities:{development:disabled,verification:disabled}},act:()=>{},busy:false});
  assert.equal(nodes(running.render()).find(n=>n.type==='button'&&content(n)==='取消這個任務').props.disabled,false);
  const good=mountCard({task:{...task,capabilities:{development:ready,verification:ready}},act:()=>{},busy:false});
  assert.equal(nodes(good.render()).find(n=>n.type==='button'&&content(n)==='批准開發').props.disabled,false);
});

test('source overview distinguishes static prerequisites from kernel isolation and reports the blocker',async()=>{
  const {mountOverview}=await load();
  const blocked={ready:false,issues:[{code:'CHECK_ISOLATION_UNAVAILABLE',message:'缺少 bwrap；不會改用無隔離模式。'}],kernel_isolation_verified:false};
  const fixture={...overviewFixture,sources:{...overviewFixture.sources,capabilities:{development:blocked,verification:blocked}}};
  const flow=mountOverview({rest:async()=>fixture});
  await nodes(flow.render()).find(n=>n.type==='button').props.onClick();
  const text=content(flow.render());
  assert.match(text,/bwrap/);assert.match(text,/核心.*尚未|尚未.*核心/);
  assert.doesNotMatch(text,/執行環境已配置/);
});

test('offline verification and revision scope planning can proceed without model runtime',async()=>{
  const {mountCard}=await load();
  const task={objective_id:'fixture',objective:'fixture',approval_version:1,status:'FAILED',process_status:'PROCESS_TERMINATED',
    provider:'hermes-openai-codex',model:'fixture',requests_used:1,limits:{max_requests:8,max_seconds:600},repo:'/fixture',
    allowed_paths:['app.py'],read_paths:['app.py'],allowed_commands:[{id:'test',argv:['python3','app.py']}],requests:[],permissions:[],checks:[],events:[],
    capabilities:{development:{ready:false,issues:[{code:'EXECUTOR_RUNTIME_MISSING',message:'尚未配置模型執行環境。'}]},verification:{ready:true,issues:[]}}};
  const actions=[];const flow=mountCard({task,busy:false,act:async(t,action)=>{
    actions.push(action);return {files:['app.py'],max_seconds:120,commands:task.allowed_commands,token:'x'};
  }});
  const button=label=>nodes(flow.render()).find(n=>n.type==='button'&&content(n)===label);
  nodes(flow.render()).find(n=>n.type==='textarea').props.onChange({target:{value:'fix this'}});
  assert.equal(button('檢查追修範圍').props.disabled,false);
  assert.equal(button('預覽重新驗證').props.disabled,false);
  await button('預覽重新驗證').props.onClick();
  assert.equal(button('批准離線檢查（不呼叫模型）').props.disabled,false);
  task.capabilities.verification={ready:false,issues:[{code:'CHECK_ISOLATION_UNAVAILABLE',message:'缺少隔離工具。'}]};
  assert.equal(button('批准離線檢查（不呼叫模型）').props.disabled,true);
  assert.deepEqual(actions,['preview_verify']);
});

test('notes require explicit save and retain the same operation ID after a lost response',async()=>{
  const {mountNotes}=await load();const calls=[];let success=false;
  const props={task:{objective_id:'fixture',notes:[]},busy:false,act:async(task,action,extra)=>{
    calls.push({action,...extra});return success?{status:'PROPOSED',notes:[]}:null;
  }};
  const flow=mountNotes(props);
  const button=()=>nodes(flow.render()).find(n=>n.type==='button'&&content(n)==='保存這筆紀錄');
  assert.equal(button().props.disabled,true);
  nodes(flow.render()).find(n=>n.type==='textarea').props.onChange({target:{value:'Keep existing login'}});
  assert.equal(calls.length,0);assert.equal(button().props.disabled,false);
  await button().props.onClick();await button().props.onClick();
  assert.equal(calls[0].action,'record_note');assert.match(calls[0].note_id,/^[a-f0-9]{32}$/);
  assert.equal(calls[0].note_id,calls[1].note_id);
  assert.equal(nodes(flow.render()).find(n=>n.type==='textarea').props.value,'Keep existing login');
  success=true;await button().props.onClick();
  assert.equal(nodes(flow.render()).find(n=>n.type==='textarea').props.value,'');
  assert.match(content(flow.render()),/不.*執行.*工作/);
});

test('task note controls preserve withdrawn decisions and only change note status',async()=>{
  const {mountNotes}=await load();const calls=[];
  const source={session_id:'chat-a',objective_id:'fixture',approval_version:1,channel:'gui'};
  const task={objective_id:'fixture',notes:[
    {id:'a'.repeat(32),kind:'todo',status:'open',text:'Need acceptance',revision:2,source,created_at:1},
    {id:'b'.repeat(32),kind:'decision',status:'withdrawn',text:'OLD_DECISION',revision:2,source,created_at:1}]};
  const flow=mountNotes({task,busy:false,act:async(t,action,extra)=>{calls.push({action,...extra});return t;}});
  const tree=flow.render();assert.match(content(tree),/OLD_DECISION/);assert.match(content(tree),/已撤回/);
  const button=nodes(tree).find(n=>n.type==='button'&&content(n)==='標記完成');await button.props.onClick();
  assert.deepEqual(calls,[{action:'update_note',note_id:'a'.repeat(32),note_revision:2,note_status:'done'}]);
  assert.equal(nodes(tree).filter(n=>n.type==='button'&&content(n)==='撤回這筆決策').length,0);
});

test('action failure persists through polling and explains the conflict',async()=>{
  const {mount}=await load();
  const task={objective_id:'x',approval_version:1};
  const flow=mount({rest:async(path,options)=>{if(options)throw Error('SOURCE_CHANGED');return {tasks:[task]};}});
  flow.render();await flow.flush();
  await card(flow.render()).act(task,'apply');
  assert.match(content(flow.render()),/SOURCE_CHANGED/);
  await flow.poll();
  const text=content(flow.render());
  assert.match(text,/SOURCE_CHANGED/);
  assert.match(text,/來源.*變更|來源.*改變/);
  assert.doesNotMatch(text,/後端已啟用/);
});

test('action errors and success notices never leak into the next session',async()=>{
  for(const reject of [true,false]){
    const {mount,switchSession}=await load();
    const task={objective_id:'x',approval_version:1,status:'ACCEPTED',integration:{status:'APPLIED'}};
    const flow=mount({rest:async(path,options)=>{if(options){if(reject)throw Error('CANDIDATE_CHANGED');return task;}return {tasks:[task]};}});
    flow.render();await flow.flush();await card(flow.render()).act(task,'apply');
    assert.match(content(flow.render()),reject?/CANDIDATE_CHANGED/:/已套回/);
    switchSession();
    assert.doesNotMatch(content(flow.render()),/CANDIDATE_CHANGED|已套回/);
  }
});

test('recovered polling clears only fetch errors; an explicit action clears the old action error',async()=>{
  const {mount}=await load();let fetchFails=true,actionFails=true;
  const task={objective_id:'x',approval_version:1};
  const flow=mount({rest:async(path,options)=>{
    if(options){if(actionFails)throw Error('VERSION_CONFLICT');return task;}
    if(fetchFails)throw Error('FETCH_OFFLINE');return {tasks:[task]};
  }});
  flow.render();await flow.flush();assert.match(content(flow.render()),/FETCH_OFFLINE/);
  fetchFails=false;await flow.poll();assert.doesNotMatch(content(flow.render()),/FETCH_OFFLINE/);
  await card(flow.render()).act(task,'approve');assert.match(content(flow.render()),/VERSION_CONFLICT/);
  actionFails=false;await card(flow.render()).act(task,'approve');assert.doesNotMatch(content(flow.render()),/VERSION_CONFLICT/);
});

test('stale session actions cannot send or publish into another session',async()=>{
  const {api,switchSession}=await load();const scope=api.currentScope();let calls=0;
  switchSession();
  await assert.rejects(api.performAction({rest:async()=>{calls++;}},scope,{objective_id:'x',approval_version:1},'approve'),/對話/);
  assert.equal(calls,0);
});

test('a delayed poll cannot overwrite a discussed draft or strip its capability snapshot',async()=>{
  const {mount}=await load();
  const task={objective_id:'x',status:'DRAFT',approval_version:2,capabilities:{development:{ready:true}}};
  let pollCalls=0,completePoll;
  const flow=mount({rest:async(path,options)=>{
    if(options){
      assert.equal(options.body.action,'discuss');
      assert.equal(options.body.version,2);
      return {objective_id:'x',status:'DRAFT',approval_version:3};
    }
    if(path.startsWith('/workspaces'))return neutralWorkspaces;
    if(++pollCalls===1)return {tasks:[task]};
    return new Promise(resolve=>{completePoll=resolve;});
  }});
  flow.render();await flow.flush();
  const poll=flow.poll();
  await card(flow.render()).act(task,'discuss');
  assert.equal(card(flow.render()).task.capabilities?.development.ready,true);
  completePoll({tasks:[task]});await poll;
  assert.equal(card(flow.render()).task.approval_version,3);
});

test('unknown and failed checks never enable acceptance',async()=>{
  const {api}=await load();
  const task={status:'REVIEW',approval_version:1,candidate_fingerprint:'one',requests:[],allowed_commands:[{id:'test'}],checks:[{id:'test',version:1,fingerprint:'one',exit_code:0}]};
  assert.equal(api.canAccept(task),true);
  for(const changed of [{...task,status:'TERMINATION_UNKNOWN'},{...task,checks:[]},{...task,candidate_fingerprint:'changed'},
    {...task,requests:[{status:'unknown'}]}])assert.equal(api.canAccept(changed),false);
});

test('desktop registers development, Gmail and memory panes and scoped chat contributions',async()=>{
  const {api}=await load();const contributions=[];
  api.default.register({register:c=>contributions.push(c)});
  assert.deepEqual(Array.from(contributions,c=>c.area),['panes','transcript.directives','composer.middleware','panes','panes',
    'transcript.directives','transcript.directives','composer.top','composer.actions']);
  assert.equal(contributions[0].title,'Wisp 任務');
  assert.equal(contributions[1].data.name,'wisp-task');
  assert.equal(typeof contributions[2].data.handler,'function');
  assert.equal(contributions[3].title,'Wisp Gmail');
  assert.equal(contributions[4].title,'Goal 偏好');
  assert.equal(contributions[5].data.name,'wisp-mail');
  assert.equal(contributions[5].data.render({attrs:{id:'invalid'},sessionId:'chat-a'}),null);
  assert.equal(contributions[6].data.name,'wisp-case');
  assert.equal(contributions[6].data.render({attrs:{id:'invalid'},sessionId:'chat-a'}),null);
});

function composer(api,rest){
  const contributions=[];
  api.default.register({rest,register:entry=>contributions.push(entry)});
  const middleware=contributions.find(entry=>entry.area==='composer.middleware');
  assert.ok(middleware,'the composer middleware must be registered');
  return middleware.data.handler;
}

test('goal draft intercepts the slash command and preserves the full brief and attachments',async()=>{
  const revealed=[];
  const {api}=await load({revealPane:id=>revealed.push(id)});const calls=[];
  const submit=composer(api,(...args)=>calls.push(args));
  const attachments=[{id:'attachment-1'}];
  for(const [text,brief] of [
    ['/goal draft  範圍\n\n  驗收條件  ',' 範圍\n\n  驗收條件  '],
    ['  /goal\tDRAFT\r\n請先釐清','請先釐清'],
    ['/goal draft','']
  ]){
    const rewritten=await submit({text,attachments});
    assert.equal(rewritten.text,`Wisp Goal 草稿（尚未開工）\n${brief}`);
    assert.equal(rewritten.attachments,attachments);
  }
  for(const text of ['/goal','/goal draftiness','/goal draft-foo','  /clear']){
    const input={text,attachments};
    assert.equal(await submit(input),input);
  }
  assert.deepEqual(calls,[]);
  assert.deepEqual(revealed,Array(3).fill('wisp-core:workflow'));
  const failedPane=await load({revealPane:()=>{throw Error('Pane unavailable');}});
  const stillSafe=await composer(failedPane.api)({text:'/goal draft',attachments});
  assert.equal(stillSafe.text,'Wisp Goal 草稿（尚未開工）\n');
});

test('the daily slash command explicitly selects a no-repo draft',async()=>{
  const revealed=[];
  const {api}=await load({revealPane:id=>revealed.push(id)});
  const submit=composer(api,()=>assert.fail('the composer must not launch a worker'));
  const input={text:'/goal daily 整理耳機送修流程',attachments:[]};
  const result=await submit(input);
  assert.equal(result.text,'Wisp 日常 Goal 草稿（尚未開工）\n整理耳機送修流程');
  assert.equal(result.attachments,input.attachments);
  assert.deepEqual(revealed,['wisp-core:workflow']);
});

test('the Wisp pane creates a daily draft with two individual deliverables before approval',async()=>{
  const {mount}=await load();
  const {mountGeneralGoal}=await load();
  const calls=[];
  const draft={...baseTask,workspace_mode:'general',repo:null,status:'DRAFT'};
  const workflow=mount({rest:async(path,body)=>{
    calls.push([path,body]);
    if(path.startsWith('/workspaces'))return neutralWorkspaces;
    return path==='/general-goals'?draft:{tasks:[]};
  }});
  workflow.render();
  await workflow.flush();
  const formEntry=nodes(workflow.render()).find(node=>node.type?.name==='GeneralGoalForm');
  assert.ok(formEntry);
  const form=mountGeneralGoal(formEntry.props);
  findButton(form.render(),'建立日常 Goal').props.onClick();
  assert.equal(findButton(form.render(),'建立草稿').props.disabled,true);
  findButton(form.render(),'新增交付物').props.onClick();
  const byType=type=>nodes(form.render()).filter(node=>node.type===type);
  byType('textarea')[0].props.onChange({target:{value:'整理耳機保固送修'}});
  byType('input')[0].props.onChange({target:{value:'行動清單'}});
  byType('textarea')[1].props.onChange({target:{value:'確認每項準備工作'}});
  byType('input')[1].props.onChange({target:{value:'客服信草稿'}});
  byType('textarea')[2].props.onChange({target:{value:'核對主旨與故障情形'}});
  byType('select')[0].props.onChange({target:{value:'full_goal'}});
  byType('select')[2].props.onChange({target:{value:'html'}});
  assert.equal(findButton(form.render(),'建立草稿').props.disabled,false);
  await byType('form')[0].props.onSubmit({preventDefault(){}});
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1))),['/general-goals',{method:'POST',body:{
    session_id:'chat-a',alignment:true,mode:'full_goal',objective:'整理耳機保固送修',deliverables:[
      {title:'行動清單',format:'markdown',expected:'確認每項準備工作'},
      {title:'客服信草稿',format:'html',expected:'核對主旨與故障情形'}
    ]
  }}]);
  assert.equal(card(workflow.render()).task.status,'DRAFT');
  assert.equal(calls.some(([path])=>path==='/action'),false);
  assert.ok(findButton(form.render(),'建立日常 Goal'));
});

test('composer awaits same-session review recording without changing the submitted draft',async()=>{
  const {api}=await load();
  const task={objective_id:'quick-1',session_id:'chat-a',approval_version:3,status:'REVIEW'};
  const input={text:'失敗時應該可以重試  ',attachments:[{id:'attachment-1'}]};
  const calls=[];
  let finishRecording,released=false;
  const submit=composer(api,async(path,options)=>{
    calls.push({path,options});
    return options?new Promise(resolve=>{finishRecording=resolve;}):{tasks:[task]};
  });
  const submission=submit(input).then(draft=>{released=true;return draft;});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(released,false);
  assert.deepEqual(calls.map(call=>call.path),['/tasks?session_id=chat-a','/review-input']);
  assert.equal(calls[1].options.method,'POST');
  assert.deepEqual({...calls[1].options.body},{session_id:'chat-a',text:input.text});
  finishRecording({recorded:true});
  assert.equal(await submission,input);

  // An older backend may still return a receipt. Keep all response metadata out of the chat.
  const oldBackend=composer(api,async(path,options)=>options?
    {receipt:'a'.repeat(32),task_id:task.objective_id,version:task.approval_version}:{tasks:[task]});
  assert.equal(await oldBackend(input),input);
});

test('composer keeps normal messages when review is ambiguous, unavailable, or stale',async()=>{
  const task={objective_id:'quick-1',session_id:'chat-a',approval_version:3,status:'REVIEW',mode:'quick_fix'};
  const input={text:'可以解釋目前的測試嗎？'};
  for(const tasks of [[],[{...task,mode:'focused_goal'}],[task,{...task,objective_id:'quick-2'}],[{...task,session_id:'chat-b'}]]){
    const {api}=await load();const calls=[];
    const submit=composer(api,async(path)=>{calls.push(path);return {tasks};});
    assert.equal(await submit(input),input);
    assert.deepEqual(calls,['/tasks?session_id=chat-a']);
  }
  for(const response of [new Error('OFFLINE'),{recorded:false},null]){
    const {api}=await load();
    const submit=composer(api,async(path)=>{
      if(path!=='/review-input')return {tasks:[task]};
      if(response instanceof Error)throw response;
      return response;
    });
    assert.equal(await submit(input),input);
  }
  for(const switchDuring of ['read','receipt']){
    const {api,switchSession}=await load();let posted=false;
    const submit=composer(api,async(path)=>{
      if(path!=='/review-input'){
        if(switchDuring==='read')switchSession();
        return {tasks:[task]};
      }
      posted=true;
      switchSession();
      return {recorded:true};
    });
    assert.equal(await submit(input),input);
    assert.equal(posted,switchDuring==='receipt');
  }
});

const developmentReady={development:{ready:true},verification:{ready:true}};
const baseTask={objective_id:'fixture',session_id:'chat-a',objective:'避免重複儲存',approval_version:2,
  status:'PROPOSED',provider:'hermes-openai-api',model:'fixture',requests_used:0,limits:{max_requests:8,max_seconds:600},
  repo:'/fixture',allowed_paths:['app.py'],read_paths:['app.py'],allowed_commands:[{id:'test',argv:['python3','app.py']}],
  requests:[],permissions:[],checks:[],events:[],capabilities:developmentReady};
const acceptance=[{steps:'連按儲存兩次',expected:'只送出一次',command_id:'test'}];
const findButton=(tree,label)=>nodes(tree).find(node=>node.type==='button'&&content(node)===label);
const controls=tree=>nodes(tree).find(node=>node.type==='footer'&&node.props['aria-label']==='任務操作');
const mailCard=tree=>nodes(tree).find(node=>node.props?.draft)?.props;
const mailDraft={id:'a'.repeat(32),session_id:'chat-a',version:1,status:'DRAFT',recipient:'fixture@example.test',
  subject:'會議改期 <原信>',body:'王先生您好，\n\n可以改到週五。\n<img src=evil>',thread_id:'original-thread',message_id:'original-message'};
const gmailReady={state:'ready',ready:true,message:'Gmail 授權可用'};

test('Gmail card shows the full plain-text reply and requires explicit versioned edit and send controls',async()=>{
  const {mountMailCard}=await load();
  const actions=[];
  const act=async(draft,action,body)=>{actions.push({draft,action,body});return draft;};
  const flow=mountMailCard({draft:mailDraft,act,mailStatus:gmailReady,docked:true});
  const tree=flow.render();
  const details=nodes(tree).find(node=>node.props?.['aria-label']==='草稿內容');
  const footer=nodes(tree).find(node=>node.type==='footer');
  for(const value of ['收件人',mailDraft.recipient,'原郵件串主旨',mailDraft.subject,'回覆正文',mailDraft.body])
    assert.ok(content(details).includes(value),value);
  assert.equal(nodes(tree).some(node=>node.type==='img'),false);
  assert.equal(findButton(footer,'授權寄出').props.style.minHeight,'44px');
  assert.match(footer.props.style.paddingBlockEnd,/safe-area-inset-bottom/);
  assert.deepEqual(actions,[]);
  findButton(footer,'修改草稿').props.onClick();
  let editor=nodes(flow.render()).find(node=>node.type==='textarea');
  assert.equal(editor.props.value,mailDraft.body);
  assert.equal(editor.props.maxLength,32000);
  editor.props.onChange({target:{value:'不同回覆'}});
  assert.equal(findButton(flow.render(),'授權寄出'),undefined);
  findButton(flow.render(),'取消修改').props.onClick();
  assert.deepEqual(actions,[]);
  findButton(flow.render(),'修改草稿').props.onClick();
  editor=nodes(flow.render()).find(node=>node.type==='textarea');
  assert.equal(editor.props.value,mailDraft.body);
  editor.props.onChange({target:{value:'確認修改後的完整正文'}});
  await findButton(flow.render(),'保存草稿').props.onClick();
  assert.equal(actions[0].action,'edit');
  assert.equal(actions[0].draft.version,1);
  assert.equal(actions[0].body,'確認修改後的完整正文');
});

test('Gmail missing and refreshable expired credentials show the profile paths and login command',async()=>{
  const paths={client_path:'/fixture/oauth/client.json',token_path:'/fixture/oauth/token.json',login_command:'fixture-gmail-login'};
  for(const [state,ready,message] of [
    ['missing_client',false,'缺少 Gmail OAuth 用戶端設定'],
    ['expired_refreshable',true,'登入已過期，寄送時會刷新']
  ]){
    const {mountMail}=await load();
    const flow=mountMail({rest:async path=>path==='/gmail/status'?{state,ready,message,...paths}:{drafts:[mailDraft]}});
    flow.render();await flow.flush();
    const tree=flow.render();
    for(const value of [message,...Object.values(paths)])assert.ok(content(tree).includes(value),value);
    const props=mailCard(tree);
    assert.equal(props.mailStatus.ready,ready);
    const {mountMailCard}=await load();
    const card=mountMailCard(props).render();
    assert.equal(findButton(card,'授權寄出').props.disabled,!ready);
    assert.equal(findButton(card,'修改草稿').props.disabled,false);
  }
});

test('Gmail directive without an ID only reads and displays authorization settings',async()=>{
  const {mountMail}=await load();
  const paths=[];
  const flow=mountMail({rest:async path=>{
    paths.push(path);
    return {state:'missing_token',ready:false,message:'Gmail 尚未登入',token_path:'/fixture/token.json',login_command:'login-fixture'};
  }},'');
  flow.render();await flow.flush();
  const tree=flow.render();
  assert.match(content(tree),/Gmail 尚未登入.*\/fixture\/token\.json.*login-fixture/);
  assert.equal(mailCard(tree),undefined);
  assert.deepEqual(paths,['/gmail/status']);
});

test('Gmail explicit authorization sends once with scope and version, then retains the sent receipt',async()=>{
  const {mountMail,switchSession}=await load();
  let finish;
  const calls=[];
  const flow=mountMail({rest:async(path,options)=>{
    calls.push({path,options});
    if(options)return new Promise(resolve=>{finish=resolve;});
    if(path==='/gmail/status')return gmailReady;
    return {drafts:[mailDraft]};
  }});
  flow.render();await flow.flush();
  const {act}=mailCard(flow.render());
  assert.equal(calls.some(call=>call.options),false);
  const sent=act(mailDraft,'send');
  await act(mailDraft,'send');
  const posts=calls.filter(call=>call.options);
  assert.equal(posts.length,1);
  assert.equal(posts[0].path,`/gmail/drafts/${mailDraft.id}/send`);
  assert.equal(posts[0].options.method,'POST');
  assert.deepEqual({...posts[0].options.body},{session_id:'chat-a',version:1});
  finish({...mailDraft,version:2,status:'SENT',sent_message_id:'sent-receipt'});
  await sent;
  assert.equal(mailCard(flow.render()).draft.sent_message_id,'sent-receipt');
  switchSession();flow.render();await flow.flush();
  await act(mailDraft,'send');
  assert.equal(calls.filter(call=>call.options).length,1);
});

test('Gmail draft edits save only the body and invalidate older approval versions',async()=>{
  const {mountMail}=await load();
  const posts=[];
  const body='確認修改後的回覆內容。';
  const updated={...mailDraft,version:2,body};
  const flow=mountMail({rest:async(path,options)=>{
    if(options){posts.push({path,body:{...options.body}});return updated;}
    return path==='/gmail/status'?gmailReady:{drafts:[mailDraft]};
  }});
  flow.render();await flow.flush();
  await mailCard(flow.render()).act(mailDraft,'edit',body);
  const current=mailCard(flow.render());
  assert.equal(current.draft.body,body);
  await current.act(mailDraft,'send');
  assert.deepEqual(posts,[{path:`/gmail/drafts/${mailDraft.id}/edit`,body:{session_id:'chat-a',version:1,body}}]);
});

test('Gmail reopening any dispatched draft blocks send and permits edits only after a definite rejection',async()=>{
  for(const status of ['SENDING','SENT','SEND_UNKNOWN','SEND_REJECTED']){
    const {mountMailCard}=await load();
    const draft={...mailDraft,status,sent_message_id:status==='SENT'?'sent-receipt':null,
      outgoing_message_id:'<stable-message@example.test>',error:status.startsWith('SEND_')?'Gmail 寄送失敗證據':null};
    const tree=mountMailCard({draft,mailStatus:gmailReady,act:()=>assert.fail('render may not write')}).render();
    assert.equal(findButton(tree,'授權寄出'),undefined);
    assert.equal(Boolean(findButton(tree,'修改草稿')),status==='SEND_REJECTED');
    assert.match(content(tree),/stable-message@example\.test/);
    if(status==='SENT'){
      assert.match(content(tree),/已寄出/);
      assert.match(content(tree),/sent-receipt/);
    }
    if(status.startsWith('SEND_'))assert.match(content(tree),/Gmail 寄送失敗證據/);
  }
});

test('Gmail rejected reply gets a new approval version only after a manual edit',async()=>{
  const {mountMail}=await load();
  const draft={...mailDraft,status:'SEND_REJECTED',version:2,error:'Gmail 已拒絕'};
  const revised={...mailDraft,version:3,body:'修訂回覆'};
  const sent={...revised,version:4,status:'SENT'};
  const posts=[];
  const flow=mountMail({rest:async(path,options)=>{
    if(options){posts.push({path,body:{...options.body}});return path.endsWith('/edit')?revised:sent;}
    return path==='/gmail/status'?gmailReady:{drafts:[draft]};
  }});
  flow.render();await flow.flush();
  const original=mailCard(flow.render());
  await original.act(draft,'send');
  assert.deepEqual(posts,[]);
  await original.act(draft,'edit',revised.body);
  assert.deepEqual(posts,[{path:`/gmail/drafts/${draft.id}/edit`,body:{session_id:'chat-a',version:2,body:revised.body}}]);
  const latest=mailCard(flow.render());
  assert.equal(latest.draft.version,3);
  assert.equal(latest.draft.status,'DRAFT');
  await latest.act(draft,'send');
  assert.equal(posts.length,1);
  await latest.act(revised,'send');
  assert.deepEqual(posts[1],{path:`/gmail/drafts/${draft.id}/send`,body:{session_id:'chat-a',version:3}});
  assert.equal(mailCard(flow.render()).draft.status,'SENT');
});

test('Gmail send preflight failures recheck authorization and invalidate previous readiness',async()=>{
  for(const problem of ['HTTP 401 GMAIL_UNAUTHORIZED','HTTP 503 GMAIL_CONFIG_UNAVAILABLE']){
    const {mountMail}=await load();
    let reads=0;
    const blocked={state:'expired',ready:false,message:'Gmail 登入已過期',
      token_path:'/fixture/oauth/token.json',login_command:'fixture-gmail-login'};
    const flow=mountMail({rest:async(path,options)=>{
      if(options)throw Error(problem);
      if(path==='/gmail/status')return ++reads===1?gmailReady:blocked;
      return {drafts:[mailDraft]};
    }});
    flow.render();await flow.flush();
    await mailCard(flow.render()).act(mailDraft,'send');
    assert.equal(mailCard(flow.render()).mailStatus,null);
    await flow.flush();
    const tree=flow.render();
    assert.equal(reads,2);
    assert.equal(mailCard(tree).mailStatus.ready,false);
    assert.match(content(tree),/Gmail 登入已過期.*fixture-gmail-login/);
  }
});

test('Gmail compact transcript expands the durable draft for its own conversation only',async()=>{
  const {mountMail,switchSession}=await load({viewport:{width:768,height:1024,narrow:false}});
  const calls=[];
  const flow=mountMail({rest:async path=>{calls.push(path);return path==='/gmail/status'?gmailReady:mailDraft;}},mailDraft.id);
  flow.render();await flow.flush();
  let tree=flow.render();
  assert.ok(findButton(tree,'展開 Gmail 草稿'));
  assert.equal(mailCard(tree),undefined);
  nodes(tree).find(node=>node.type==='dialog-shell').props.onOpenChange(true);
  tree=flow.render();
  assert.equal(mailCard(tree).draft.id,mailDraft.id);
  assert.equal(mailCard(tree).docked,true);
  assert.ok(calls.includes(`/gmail/drafts/${mailDraft.id}?session_id=chat-a`));
  switchSession();assert.equal(mailCard(flow.render()),undefined);
});

test('compact review keeps unified diff and evidence in the scroller and the actions in a safe footer',async()=>{
  const {mountCard}=await load();
  const patch='--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-original\n+'+'long'.repeat(200)+'\n';
  const task={...baseTask,status:'REVIEW',changes:['app.py'],diff:patch,checks:[{
    id:'test',version:2,fingerprint:'candidate',exit_code:0,stdout:'PASS',
  }],candidate_fingerprint:'candidate'};
  const act=async()=>{};
  const tree=mountCard({task,act,docked:true}).render();
  const viewport=nodes(tree).find(node=>node.props?.['aria-label']==='任務內容');
  const footer=controls(tree);
  assert.equal(viewport.props.style.overflowY,'auto');
  assert.ok(!nodes(viewport).includes(footer));
  assert.match(footer.props.style.paddingBlockEnd,/safe-area-inset-bottom/);
  const button=findButton(footer,'批准套用');
  assert.equal(button.props.style.minWidth,'44px');
  assert.equal(button.props.style.minHeight,'44px');
  assert.ok(findButton(footer,'繼續調整'));
  const unified=nodes(viewport).find(node=>node.type==='pre'&&node.props.children.includes(patch));
  assert.equal(unified.props.style.whiteSpace,'pre-wrap');
  assert.equal(unified.props.style.overflowWrap,'anywhere');
  assert.match(content(viewport),/PASS/);
});

test('compact source preview and final apply stay distinct and use the current approval version',async()=>{
  const {mountCard}=await load();
  const task={...baseTask,status:'ACCEPTED',completion:{}};
  const calls=[];
  const preview={objective_id:task.objective_id,approval_version:2,token:'a'.repeat(64),ready:true,
    repo:'/fixture',files:['app.py'],conflicts:[]};
  const act=async(current,action,extra)=>{
    calls.push([current.approval_version,action,extra]);
    return action==='preview_apply'?preview:task;
  };
  const flow=mountCard({task,act,docked:true});
  const footer=()=>controls(flow.render());
  assert.equal(findButton(footer(),'確認套回這些檔案'),undefined);
  await findButton(footer(),'預覽套回範圍').props.onClick();
  assert.equal(findButton(footer(),'確認套回這些檔案').props.disabled,false);
  task.approval_version=3;
  assert.ok(findButton(footer(),'確認套回這些檔案')?.props.disabled??true);
  assert.deepEqual(calls,[[2,'preview_apply',undefined]]);
});

test('compact approval footer displays the exact pending command before sending its ID and version',async()=>{
  const {mountCard}=await load();
  const task={...baseTask,status:'WAITING_APPROVAL',permissions:[
    {id:'first',version:2,decision:'pending',argv:['node','first.js']},
    {id:'second',version:2,decision:'pending',argv:['node','second.js']},
    {id:'stale',version:1,decision:'pending',argv:['node','stale.js']}]};
  const calls=[];
  const flow=mountCard({task,docked:true,act:async(current,action,extra)=>{calls.push([current.approval_version,action,extra]);}});
  let footer=controls(flow.render());
  assert.match(content(footer),/first\.js/);
  const select=nodes(footer).find(node=>node.type==='select');
  select.props.onChange({target:{value:'second'}});
  footer=controls(flow.render());
  assert.match(content(footer),/\["node","second\.js"\]/);
  assert.doesNotMatch(content(footer),/stale\.js/);
  await findButton(footer,'允許這次命令').props.onClick();
  assert.deepEqual(calls.map(([version,action,extra])=>[version,action,{...extra}]),[[2,'check',{request_id:'second',allow:true}]]);
});

test('iPad portrait pane shows one task and can switch to another card in the same chat',async()=>{
  const {mount}=await load({viewport:{width:820,height:1180,narrow:false}});
  const second={...baseTask,objective_id:'task-2',objective:'另一個任務'};
  const flow=mount({rest:async()=>({tasks:[baseTask,second]})});
  flow.render();await flow.flush();
  let tree=flow.render();
  assert.equal(nodes(tree).filter(node=>node.props?.task).length,1);
  assert.equal(card(tree).docked,true);
  const picker=nodes(tree).find(node=>node.type==='select'&&node.props['aria-label']==='選擇任務');
  picker.props.onChange({target:{value:second.objective_id}});
  tree=flow.render();
  assert.equal(card(tree).task.objective_id,second.objective_id);
});

for(const [width,touch] of [[1400,false],[1180,true],[390,true]])test(`project chat at ${width}px shows the decision before the technical card`,async()=>{
  const {mountDirective,switchSession}=await load({viewport:{width,height:820,narrow:width<500},touch});
  const task={...baseTask,status:'REVIEW',objective_id:'d'.repeat(32),objective:'斷線後保留原問題和新草稿'};
  const paths=[];
  const flow=mountDirective({rest:async path=>{paths.push(path);return task;}},task.objective_id);
  flow.render();await flow.flush();
  let tree=flow.render();
  assert.match(content(tree),/Wisp · 等你檢閱成果/);
  assert.match(content(tree),/斷線後保留原問題和新草稿/);
  assert.match(content(tree),/決定是否採用|哪些驗收項目/);
  assert.ok(findButton(tree,'查看任務卡'));
  assert.equal(card(tree),undefined);
  nodes(tree).find(node=>node.type==='dialog-shell').props.onOpenChange(true);
  tree=flow.render();
  assert.equal(card(tree).docked,true);
  assert.equal(card(tree).task.objective_id,task.objective_id);
  assert.deepEqual(paths,[`/tasks/${task.objective_id}?session_id=chat-a`]);
  switchSession();
  assert.equal(card(flow.render()),undefined);
});

test('goal draft displays both spec tiers, required actions, and a ready-only start gate',async()=>{
  const {mountCard}=await load();const calls=[];
  const act=async(task,action,extra)=>{calls.push({version:task.approval_version,action,...extra});return task;};
  const task={...baseTask,status:'DRAFT',mode:'focused_goal',spec_ready:false,spec:{fields:{
    boundary:'儲存連按',scope:'只調整按鈕',approach:'送出時停用'},acceptance}};
  const flow=mountCard({task,busy:false,act});
  let rendered=flow.render();
  for(const value of ['小型 Goal','草稿・尚未開工','問題邊界','儲存連按','只調整按鈕','送出時停用',
    '操作步驟','連按儲存兩次','預期結果','只送出一次','驗證測試','python3'])assert.ok(content(rendered).includes(value),value);
  assert.deepEqual(calls,[]);
  assert.equal(nodes(rendered).some(node=>node.props['aria-label']==='目標確認'),false);
  assert.equal(findButton(rendered,'確認定稿並開工').props.disabled,true);
  assert.equal(findButton(rendered,'批准開發'),undefined);
  await findButton(rendered,'繼續討論修改').props.onClick();
  assert.match(content(flow.render()),/原對話/);
  findButton(flow.render(),'切換協作層級').props.onClick();
  await findButton(flow.render(),'大型 Goal').props.onClick();
  assert.deepEqual(calls,[{version:2,action:'discuss'},{version:2,action:'switch_mode',mode:'full_goal'}]);
  task.mode='full_goal';
  task.spec={fields:{audience:'編輯者',deliverable:'儲存工作流程',architecture:'前後端分工',
    interface:'提交介面契約',milestones:'兩階段交付',stop_conditions:'測試失敗即停止'},acceptance};
  task.spec_ready=true;
  rendered=flow.render();
  for(const value of ['大型 Goal','編輯者','儲存工作流程','前後端分工','提交介面契約','兩階段交付','測試失敗即停止'])
    assert.ok(content(rendered).includes(value),value);
  assert.equal(findButton(rendered,'確認定稿並開工').props.disabled,false);
  await findButton(rendered,'確認定稿並開工').props.onClick();
  assert.deepEqual(calls.at(-1),{version:2,action:'lock_goal'});
  task.capabilities={development:{ready:false}};
  assert.equal(findButton(flow.render(),'確認定稿並開工').props.disabled,true);
});

const alignmentPreference={id:'pref-summary',label:'摘要格式',text:'兩行摘要',scope:'personal',choice:'suggested',
  source:{title:'上次交付驗收',date:'2026-12-01',reference:'原對話的驗收紀錄'}};
const deliveryActions=[
  {kind:'preview',target:{artifact:'release.md',endpoint:''},authorized:false},
  {kind:'merge',target:{repository:'team/wisp',source:'feat/goal',destination:'main'},authorized:false},
  {kind:'push',target:{repository:'team/wisp',remote:'origin',destination:'feat/goal'},authorized:false},
  {kind:'deploy',target:{host:'test-host',service:'wisp',release:'build-42'},authorized:false},
];
const findControl=(tree,label)=>nodes(tree).find(node=>node.props['aria-label']===label);

test('a pinned Playbook preference keeps the full revision accessible without filling the card',async()=>{
  const {mountCard}=await load();
  const reference='guides/engineering.md:42 · '+'a'.repeat(40);
  const row={...alignmentPreference,source:{title:'Agent Playbook',date:'2026-12-07',reference}};
  const task={...baseTask,status:'DRAFT',mode:'focused_goal',spec_ready:true,
    goal_alignment:{questions:[],preferences:[row],actions:[]}};
  const tree=mountCard({task,busy:false,act:async()=>{}}).render();
  assert.ok(content(tree).includes('guides/engineering.md:42 · aaaaaaaa'));
  assert.ok(!content(tree).includes('a'.repeat(40)));
  assert.ok(nodes(tree).some(node=>node.props.title===reference));
});

test('the repo Goal records a future preference in the selected project scope',async()=>{
  const {mountCard}=await load();const actions=[];
  const task={...baseTask,status:'DRAFT',mode:'focused_goal',spec_ready:false,
    goal_alignment:{questions:[{text:'哪個分支是驗收基準？',blocking:true},{text:'要附截圖嗎？',blocking:false}],
      preferences:[alignmentPreference],actions:[]}};
  const flow=mountCard({task,busy:false,act:async(current,action,extra)=>{
    actions.push(JSON.parse(JSON.stringify({version:current.approval_version,action,...extra})));return current;
  }});
  let tree=flow.render();
  for(const line of ['待你確認','哪個分支是驗收基準？','選填','要附截圖嗎？','上次交付驗收','2026-12-01','原對話的驗收紀錄'])
    assert.ok(content(tree).includes(line),line);
  assert.equal(findButton(tree,'確認定稿並開工').props.disabled,true);
  assert.ok(findButton(tree,'繼續討論修改'));
  assert.equal(findControl(tree,'摘要格式').props.value,'兩行摘要');
  findControl(tree,'摘要格式').props.onChange({target:{value:' 先列決策，再列證據 '}});
  tree=flow.render();
  findControl(tree,'摘要格式的預設範圍').props.onChange({target:{value:'project'}});
  await findButton(flow.render(),'以後都這樣').props.onClick();
  assert.deepEqual(actions,[{version:2,action:'set_goal_preference',
    goal_preference:{id:'pref-summary',text:'先列決策，再列證據',mode:'future',scope:'project'}}]);
});

test('the repo Goal saves exact delivery targets and requires renewed consent after target edits',async()=>{
  const {mountCard}=await load();const actions=[];
  const task={...baseTask,status:'DRAFT',mode:'full_goal',spec_ready:true,
    goal_alignment:{questions:[],preferences:[],actions:deliveryActions}};
  const flow=mountCard({task,busy:false,act:async(current,action,extra)=>{
    actions.push(JSON.parse(JSON.stringify({version:current.approval_version,action,...extra})));return current;
  }});
  let tree=flow.render();
  for(const kind of ['私人預覽','合併','推送','正式部署'])assert.equal(findControl(tree,`授權${kind}`).props.checked,false);
  assert.equal(findButton(tree,'確認定稿並開工').props.disabled,false);
  const change=(label,value)=>findControl(flow.render(),label).props.onChange({target:{value}});
  const consent=(kind,checked)=>findControl(flow.render(),`授權${kind}`).props.onChange({target:{checked}});
  consent('私人預覽',true);
  assert.equal(findButton(flow.render(),'儲存交付授權').props.disabled,true);
  assert.equal(findButton(flow.render(),'確認定稿並開工').props.disabled,true);
  findButton(flow.render(),'放棄交付授權編輯').props.onClick();
  assert.equal(findControl(flow.render(),'授權私人預覽').props.checked,false);
  assert.equal(findButton(flow.render(),'確認定稿並開工').props.disabled,false);
  consent('合併',true);
  change('合併 · 目的分支',' release/dec ');
  assert.equal(findControl(flow.render(),'授權合併').props.checked,false);
  consent('合併',true);
  tree=flow.render();
  assert.match(content(tree),/release\/dec/);
  const save=findButton(tree,'儲存交付授權');
  assert.equal(save.props.disabled,false);
  assert.equal(findButton(tree,'確認定稿並開工').props.disabled,true);
  await save.props.onClick();
  assert.deepEqual(actions,[{version:2,action:'set_goal_actions',goal_actions:deliveryActions.map(row=>row.kind==='merge'?
    {...row,target:{...row.target,destination:'release/dec'},authorized:true}:row)}]);
  task.approval_version=3;
  assert.equal(findControl(flow.render(),'授權合併').props.checked,false);
  assert.equal(findControl(flow.render(),'合併 · 目的分支').props.value,'main');
  await save.props.onClick();
  assert.equal(actions.length,1);
});

test('goal delivery keeps locked acceptance entries and exposes each test command and real result',async()=>{
  const {mountCard}=await load();
  const second={steps:'重新開啟',expected:'按鈕仍可用',command_id:'second'};
  const pending={steps:'切換對話',expected:'仍保留設定',command_id:'third'};
  const task={...baseTask,mode:'full_goal',status:'REVIEW',
    spec:{fields:{audience:'後來的草稿'},acceptance:[]},
    locked_spec:{fields:{audience:'核准的使用者'},acceptance:[...acceptance,second,pending]},
    acceptance_results:[{...acceptance[0],argv:['python3','app.py'],result:'passed',
      evidence:{id:'test',exit_code:0,stdout:'CHECK_OK',stderr:''}},
    {...second,argv:['python3','reload.py'],result:'failed',
      evidence:{id:'second',exit_code:1,stdout:'',stderr:'CHECK_FAILED'}},
    {...pending,argv:['python3','switch.py'],result:'pending',evidence:null}]};
  const tree=mountCard({task,busy:false}).render();
  const rendered=content(tree);
  assert.match(rendered,/核准的使用者/);
  assert.doesNotMatch(rendered,/後來的草稿/);
  const items=nodes(tree).filter(node=>node.type==='details');
  const passed=items.find(item=>content(item.props.children[0]).includes('連按儲存兩次'));
  const failed=items.find(item=>content(item.props.children[0]).includes('重新開啟'));
  const awaitingTest=items.find(item=>content(item.props.children[0]).includes('切換對話'));
  assert.match(content(passed),/通過.*python3.*CHECK_OK/);
  assert.match(content(failed),/未通過.*reload.py.*CHECK_FAILED/);
  assert.match(content(awaitingTest),/待驗證.*switch.py/);
  const output=nodes(passed).find(node=>node.type==='pre');
  assert.equal(output.props.style.background,'var(--ui-bg-quaternary)');
  assert.equal(output.props.style.color,'var(--ui-text-primary)');
});

test('diff review shows round history and approval requests a versioned preview before apply',async()=>{
  const {mountCard}=await load();
  const check={id:'test',version:2,exit_code:0,fingerprint:'candidate',stdout:'ROUND_TWO_OK'};
  const task={...baseTask,status:'REVIEW',round:2,native_session:'oc-session',changes:['app.py'],diff:'+ new guard',
    candidate_fingerprint:'candidate',checks:[check],feedback:[{version:2,text:'失敗時可重試'}],
    round_history:[{round:1,changes:['form.py'],diff:'+ prior guard',checks:[{...check,stdout:'ROUND_ONE_OK'}],
      feedback:'',native_session:'oc-session'}]};
  const calls=[];
  const preview={objective_id:task.objective_id,approval_version:task.approval_version,ready:true,token:'a'.repeat(64),
    repo:'/fixture',files:['app.py'],conflicts:[]};
  const act=async(current,action,extra)=>{
    calls.push({status:current.status,version:current.approval_version,action,...extra});
    if(action==='accept'){task.status='ACCEPTED';task.completion={};return {...task};}
    if(action==='preview_apply')return preview;
    return task;
  };
  const flow=mountCard({task,busy:false,act});
  let tree=flow.render();
  for(const value of ['Round 2','app.py','+ new guard','ROUND_TWO_OK','Round 1','form.py','+ prior guard','ROUND_ONE_OK','失敗時可重試'])
    assert.ok(content(tree).includes(value),value);
  assert.equal(findButton(tree,'批准套用').props.disabled,false);
  assert.equal(findButton(tree,'繼續調整').props.disabled,false);
  await findButton(tree,'批准套用').props.onClick();
  assert.deepEqual(calls,[{status:'REVIEW',version:2,action:'accept'},{status:'ACCEPTED',version:2,action:'preview_apply'}]);
  tree=flow.render();
  assert.equal(findButton(tree,'確認套回這些檔案').props.disabled,false);
  await findButton(tree,'確認套回這些檔案').props.onClick();
  assert.deepEqual(calls.at(-1),{status:'ACCEPTED',version:2,action:'apply',preview_token:preview.token});
  assert.match(content(flow.render()),/Round 1/);
});

test('continue adjusting opens local feedback without accepting or applying the candidate',async()=>{
  const {mountCard}=await load();
  const task={...baseTask,status:'REVIEW',changes:['app.py'],diff:'+ pending'};
  const actions=[];
  const flow=mountCard({task,busy:false,act:async(current,action,extra)=>{actions.push({action,...extra});return current;}});
  const tree=flow.render();
  assert.match(content(tree),/Round 1/);
  assert.equal(findButton(tree,'批准套用').props.disabled,true);
  findButton(tree,'繼續調整').props.onClick();
  assert.deepEqual(actions,[]);
  const editor=nodes(flow.render()).find(node=>node.type==='textarea');
  editor.props.onChange({target:{value:'錯誤後可再試一次'}});
  await findButton(flow.render(),'批准這次修正').props.onClick();
  assert.deepEqual(actions,[{action:'revise',feedback:'錯誤後可再試一次'}]);
});

test('source application requires accepted state and preview matching its version',async()=>{
  const {api}=await load();
  assert.equal(typeof api.canApply,'function');
  const task={objective_id:'x',approval_version:2,status:'ACCEPTED',requests:[]};
  const preview={objective_id:'x',approval_version:2,ready:true,token:'a'.repeat(64)};
  assert.equal(api.canApply(task,preview),true);
  for(const changed of [{...task,status:'REVIEW'},{...task,approval_version:3},{...task,integration:{status:'APPLYING'}},
    {...task,requests:[{status:'unknown'}]}])assert.equal(api.canApply(changed,preview),false);
  assert.equal(api.canApply(task,{...preview,ready:false}),false);
  assert.equal(api.canApply(task,{...preview,objective_id:'other'}),false);
});

test('progress text distinguishes source application from acceptance and budget stop',async()=>{
  const {api}=await load();
  assert.equal(typeof api.integrationMessage,'function');
  assert.match(api.integrationMessage({status:'ACCEPTED'}),/尚未套用/);
  assert.match(api.integrationMessage({integration:{status:'APPLIED'}}),/已套回/);
  assert.match(api.integrationMessage({integration:{status:'RECOVERY_REQUIRED',conflicts:['app.py']}}),/保留/);
  assert.equal(typeof api.failureMessage,'function');
  assert.match(api.failureMessage({error:'REQUEST_LIMIT'}),/額度/);
});

test('long objectives remain readable and offline verification cannot recover unknown requests',async()=>{
  const {api}=await load();
  assert.equal(api.objectivePreview('Short objective'),'Short objective');
  assert.equal(api.objectivePreview('字'.repeat(8000)).length,181);
  const task={status:'FAILED',process_status:'PROCESS_TERMINATED',requests:[{status:'completed'}],completion:null};
  assert.equal(api.canVerify(task),true);
  for(const modified of [{...task,status:'TERMINATION_UNKNOWN'},{...task,status:'VERIFYING'},
    {...task,requests:[{status:'unknown'}]},{...task,completion:{}}])assert.equal(api.canVerify(modified),false);
});

test('verification badges require current version and fingerprint and reflect unknown termination',async()=>{
  const {api}=await load();
  const task={approval_version:2,candidate_fingerprint:'new',verification:{status:'PASSED',approval_version:1,fingerprint:'old'}};
  assert.doesNotMatch(api.verificationMessage(task),/現存候選已通過/);
  task.verification={status:'PASSED',approval_version:2,fingerprint:'new'};
  assert.match(api.verificationMessage(task),/現存候選已通過/);
  task.verification={status:'TERMINATION_UNKNOWN'};
  assert.match(api.verificationMessage(task),/尚未確認/);
  assert.doesNotMatch(api.verificationMessage(task),/正在執行/);
});

const scopeRequest={id:'a'.repeat(32),status:'pending',round:2,
  original:{read_paths:['app.py','settings.py'],allowed_paths:['app.py'],
    allowed_commands:[{id:'test',argv:['python3','app.py']}],max_requests:8},
  added:{read_paths:['test_store.py'],allowed_paths:['store.py'],
    allowed_commands:[{id:'test_store',argv:['python3','-m','unittest','test store.py']}],additional_requests:4},
  reason:'儲存重試需要同時調整資料層與資料層測試',feedback:'修正儲存時的重試'};
const scopeReview={...baseTask,approval_version:2,round:1,native_session:'oc-round-one',
  changes:['app.py'],diff:'+ first guard',checks:[{id:'test',version:2,exit_code:0,stdout:'FIRST_ROUND_PASSED'}]};

test('scope approval compares both permissions and preserves first-round evidence while waiting',async()=>{
  const {mountCard}=await load();
  const task={...scopeReview,status:'WAITING_SCOPE_APPROVAL',scope_request:scopeRequest};
  const calls=[];
  for(const docked of [false,true]){
    const tree=mountCard({task,docked,act:async(current,action,extra)=>{
      calls.push([current.objective_id,current.approval_version,action,{...extra}]);
    }}).render();
    const section=label=>nodes(tree).find(node=>node.type==='section'&&node.props['aria-label']===label);
    const original=section('原核准範圍'),added=section('本輪新增項目');
    assert.ok(original,'original scope is visible');
    assert.ok(added,'added scope is visible');
    assert.match(content(original),/settings\.py.*app\.py.*\["python3","app\.py"\].*8 次/s);
    assert.match(content(added),/test_store\.py.*store\.py.*\["python3","-m","unittest","test store\.py"\].*4 次/s);
    assert.match(content(tree),/儲存重試需要同時調整資料層與資料層測試/);
    const evidence=section('Diff 驗收');
    assert.match(content(evidence),/Round 1.*oc-round-one.*\+ first guard.*FIRST_ROUND_PASSED/s);
    assert.equal(findButton(tree,'批准套用'),undefined);
    assert.equal(findButton(tree,'繼續調整'),undefined);
    const actionArea=docked?controls(tree):tree;
    const approve=findButton(actionArea,'批准擴張並繼續');
    const reject=findButton(actionArea,'拒絕擴張（保留第一輪）');
    assert.equal(approve.props.disabled,false);
    assert.equal(reject.props.disabled,false);
    assert.equal(calls.length,docked?2:0);
    await approve.props.onClick();
    await reject.props.onClick();
  }
  assert.deepEqual(calls,[
    ['fixture',2,'approve_scope',{request_id:scopeRequest.id}],['fixture',2,'reject_scope',{request_id:scopeRequest.id}],
    ['fixture',2,'approve_scope',{request_id:scopeRequest.id}],['fixture',2,'reject_scope',{request_id:scopeRequest.id}]]);
});

test('scope decisions reopen with an audit trail and can resume the saved approval before launch',async()=>{
  const {mountCard}=await load();
  const rejected={...scopeRequest,status:'rejected',actor:'human',decided_at:1700000000};
  const approved={...scopeRequest,id:'b'.repeat(32),status:'approved',actor:'human',decided_at:1700000100};
  const task={...scopeReview,status:'REVIEW',scope_history:[rejected]};
  const actions=[];
  const act=async(current,action,extra)=>actions.push([current.approval_version,action,{...extra}]);
  let tree=mountCard({task,act}).render();
  assert.match(content(tree),/範圍擴張紀錄.*已拒絕.*GUI 操作.*儲存重試/s);
  assert.match(content(tree),/Round 1.*oc-round-one.*\+ first guard.*FIRST_ROUND_PASSED/s);
  assert.ok(findButton(tree,'繼續調整'));
  assert.equal(findButton(tree,'拒絕擴張（保留第一輪）'),undefined);
  tree=mountCard({task:{...task,status:'SCOPE_APPROVED',scope_request:approved,scope_history:[rejected,approved]},act}).render();
  assert.match(content(tree),/已批准.*GUI 操作.*儲存重試/s);
  assert.equal(findButton(tree,'拒絕擴張（保留第一輪）'),undefined);
  await findButton(tree,'繼續已批准的追修').props.onClick();
  assert.deepEqual(actions,[[2,'approve_scope',{request_id:approved.id}]]);
});

test('an unavailable executor blocks scope approval but preserves the ability to refuse',async()=>{
  const {mountCard}=await load();
  const task={...scopeReview,status:'WAITING_SCOPE_APPROVAL',scope_request:scopeRequest,
    capabilities:{development:{ready:false,issues:[{message:'尚未配置模型執行環境。'}]}}};
  const tree=mountCard({task,act:()=>{}}).render();
  assert.match(content(tree),/尚未配置模型執行環境/);
  assert.equal(findButton(tree,'批准擴張並繼續').props.disabled,true);
  assert.equal(findButton(tree,'拒絕擴張（保留第一輪）').props.disabled,false);
});

test('an exhausted request budget still permits feedback asking for scope expansion',async()=>{
  const {mountCard}=await load();
  const task={...scopeReview,status:'REVIEW',requests_used:8};
  const calls=[];
  const flow=mountCard({task,act:async(current,action,extra)=>calls.push({action,...extra})});
  const adjust=findButton(flow.render(),'繼續調整');
  assert.equal(adjust.props.disabled,false);
  adjust.props.onClick();
  const tree=flow.render();
  assert.match(content(tree),/增加 4 次模型請求/);
  nodes(tree).find(node=>node.type==='textarea').props.onChange({target:{value:'增加 4 次模型請求以修正儲存重試'}});
  await findButton(flow.render(),'批准這次修正').props.onClick();
  assert.deepEqual(calls,[{action:'revise',feedback:'增加 4 次模型請求以修正儲存重試'}]);
});

test('round evidence distinguishes the latest edits from the cumulative patch',async()=>{
  const {mountCard}=await load();
  const task={...scopeReview,status:'REVIEW',round:2,changes:['app.py','store.py'],diff:'+ first guard\n+ second guard',
    round_changes:['store.py'],round_diff:'+ second guard',
    checks:[{id:'test_store',version:3,exit_code:0,stdout:'SECOND_ROUND_PASSED'}],
    round_history:[{round:1,changes:scopeReview.changes,diff:scopeReview.diff,checks:scopeReview.checks,
      native_session:scopeReview.native_session}]};
  const tree=mountCard({task,act:()=>{}}).render();
  const evidence=nodes(tree).find(node=>node.props['aria-label']==='Diff 驗收');
  const detail=title=>nodes(evidence).find(node=>node.type==='details'&&
    node.props.children.some(child=>child.type==='summary'&&content(child)===title));
  const roundDiff=detail('Round 2 新增修改 Diff');
  const totalDiff=detail('累計候選 Diff');
  assert.ok(roundDiff,'an incremental patch is available for this round');
  assert.match(content(roundDiff),/store\.py.*\+ second guard/s);
  assert.doesNotMatch(content(roundDiff),/app\.py|first guard/);
  assert.match(content(totalDiff),/\+ first guard\n\+ second guard/);
  assert.match(content(detail('Round 1')),/FIRST_ROUND_PASSED/);
  assert.match(content(evidence),/SECOND_ROUND_PASSED/);
});

const checkpointId='e'.repeat(32);
const stagePlan=[{title:'資料檢查',instruction:'找出重複任務的來源',allowed_paths:['app.py'],command_ids:['test']},
  {title:'介面修正',instruction:'顯示錯誤狀態',allowed_paths:['form.py'],command_ids:['check_form']}];
const stagedGoal={...baseTask,mode:'full_goal',status:'WAITING_CHECKPOINT',stage_index:0,seconds_used:17.5,
  execution_state:{kind:'waiting',waiting_for:'checkpoint'},locked_spec:{fields:{},acceptance,stages:stagePlan},
  allowed_commands:[...baseTask.allowed_commands,{id:'check_form',argv:['node','--test','form test.mjs']}],
  checkpoint:{id:checkpointId,stage_index:0,title:'資料檢查',summary:'已找到重複提交的來源',diff:'+ guard duplicate',
    checks:[{id:'test',exit_code:0,stdout:'STAGE_ONE_OK'}],seconds_used:17.5,checks_ready:true,
    decision_prompt:'確認是否開始介面修正',held:false}};

test('a staged Goal displays each approved edit and test scope before starting',async()=>{
  const {mountCard}=await load();
  const {locked_spec,...task}=stagedGoal;
  const tree=mountCard({task:{...task,status:'DRAFT',stage_index:undefined,checkpoint:null,spec:locked_spec,spec_ready:true},act:()=>{}}).render();
  const plan=nodes(tree).find(node=>node.props?.['aria-label']==='階段計畫');
  assert.ok(plan,'approved stages are reviewable in the draft');
  assert.match(content(plan),/資料檢查.*找出重複任務的來源.*app\.py.*\["python3","app\.py"\]/s);
  assert.match(content(plan),/介面修正.*顯示錯誤狀態.*form\.py.*\["node","--test","form test\.mjs"\]/s);
  assert.equal(findButton(tree,'確認定稿並開工').props.disabled,false);
});

test('a checkpoint shows its own stage evidence and frozen time even on reopen',async()=>{
  const {mountCard}=await load();
  const calls=[];
  const act=async(task,action,extra)=>calls.push([task.approval_version,action,{...extra}]);
  const flow=mountCard({task:stagedGoal,act,docked:true});
  const first=flow.render();
  const checkpoint=nodes(first).find(node=>node.props?.['aria-label']==='階段檢查點暫停卡');
  assert.ok(checkpoint,'checkpoint renders independently of cumulative candidate evidence');
  assert.match(content(checkpoint),/資料檢查.*已找到重複提交的來源.*\+ guard duplicate.*STAGE_ONE_OK.*17\.5.*計時暫停.*確認是否開始介面修正/s);
  const actions=controls(first);
  for(const title of ['確認並進入下一階段','在本階段繼續調整','暫停保留'])assert.equal(findButton(actions,title).props.disabled,false);
  assert.equal(findButton(actions,'取消這個任務'),undefined);
  await findButton(actions,'暫停保留').props.onClick();
  const reloaded={...stagedGoal,approval_version:3,checkpoint:{...stagedGoal.checkpoint,held:true}};
  const second=mountCard({task:reloaded,act,docked:true}).render();
  assert.match(content(second),/已暫停保留.*17\.5/s);
  assert.equal(findButton(controls(second),'暫停保留').props.disabled,true);
  await findButton(controls(second),'確認並進入下一階段').props.onClick();
  assert.deepEqual(calls,[[2,'checkpoint',{request_id:checkpointId,decision:'hold'}],[3,'checkpoint',{request_id:checkpointId,decision:'next'}]]);
});

test('adjusting a checkpoint takes feedback and failed checks only gate advancement',async()=>{
  const {mountCard}=await load();
  const task={...stagedGoal,checkpoint:{...stagedGoal.checkpoint,checks_ready:false}};
  const calls=[];
  const flow=mountCard({task,act:async(current,action,extra)=>{calls.push([current.stage_index,action,{...extra}]);return current;}});
  let tree=flow.render();
  assert.equal(findButton(tree,'確認並進入下一階段').props.disabled,true);
  findButton(tree,'在本階段繼續調整').props.onClick();
  tree=flow.render();
  assert.equal(calls.length,0);
  assert.equal(findButton(tree,'送出調整並繼續').props.disabled,true);
  const text=nodes(tree).find(node=>node.type==='textarea'&&node.props['aria-label']==='本階段的調整回饋');
  text.props.onChange({target:{value:'  修正失敗測試的重試行為  '}});
  await findButton(flow.render(),'送出調整並繼續').props.onClick();
  assert.deepEqual(calls,[[0,'checkpoint',{request_id:checkpointId,decision:'adjust',feedback:'修正失敗測試的重試行為'}]]);
});

test('active execution and a completed stage keep timing and stage evidence distinct',async()=>{
  const {mountCard}=await load();
  const completed={...stagedGoal.checkpoint,decision:'next',decided_at:1700000200,actor:'human'};
  const task={...stagedGoal,status:'RUNNING',stage_index:1,checkpoint:null,checkpoint_history:[completed],
    execution_state:{kind:'active',waiting_for:null}};
  const tree=mountCard({task,act:()=>{}}).render();
  assert.match(content(tree),/有效執行時間.*17\.5.*計時中/s);
  assert.match(content(tree),/第 2 \/ 2 階段 · 介面修正/);
  assert.match(content(tree),/階段檢查點紀錄.*資料檢查.*STAGE_ONE_OK/s);
  assert.equal(findButton(tree,'確認並進入下一階段'),undefined);
});

const reviewToken='a'.repeat(64),artifactSha='b'.repeat(64);
const reportMeta={path:'reports/review 中文.md',label:'修改報告',media_type:'text/markdown',size:44,sha256:artifactSha,available:true,version:2};
const reportItem={type:'manual_review',id:'inspect-report',steps:'查看修改說明',expected:'說明原始行為與差異',artifact_paths:[reportMeta.path]};
const mixedTask={...baseTask,status:'REVIEW',mode:'focused_goal',candidate_fingerprint:'current',diff:'+ guard',
  locked_spec:{fields:{},artifacts:[{path:reportMeta.path,label:reportMeta.label}],acceptance:[...acceptance,reportItem]},
  acceptance_results:[{...acceptance[0],type:'command',result:'passed',argv:['python3','app.py'],evidence:{exit_code:0,stdout:'AUTO_OK'}},
    {...reportItem,result:'pending',review_token:reviewToken,evidence:null}],artifacts:[reportMeta],
  checks:[{id:'test',version:2,fingerprint:'current',exit_code:0}]};

test('mixed and manual-only acceptance require current passes and available current artifacts',async()=>{
  const {api}=await load();
  assert.equal(api.canAccept(mixedTask),false);
  const [command,review]=mixedTask.acceptance_results;
  const passed={...mixedTask,acceptance_results:[command,{...review,result:'passed'}]};
  assert.equal(api.canAccept(passed),true);
  for(const artifact of [{...reportMeta,available:false},{...reportMeta,version:1},{...reportMeta,sha256:''}]){
    assert.equal(api.canAccept({...passed,artifacts:[artifact]}),false);
  }
  assert.equal(api.canAccept({...passed,checks:[{...passed.checks[0],exit_code:1}]}),false);
  assert.equal(api.canAccept({...passed,allowed_commands:[],checks:[],
    locked_spec:{...passed.locked_spec,acceptance:[reportItem]},acceptance_results:[passed.acceptance_results[1]]}),true);
});

test('manual reviews show both verdict controls, retained comment, and bound contextual revision',async()=>{
  const {mountCard}=await load();
  const [command,review]=mixedTask.acceptance_results;
  const task={...mixedTask};
  const calls=[];
  const act=async(current,action,extra)=>{calls.push([current.approval_version,action,{...extra}]);return current;};
  const flow=mountCard({task,act});
  let tree=flow.render();
  assert.match(content(tree),/驗證測試.*\["python3","app\.py"\].*AUTO_OK.*人工驗收.*查看修改說明.*說明原始行為與差異/s);
  assert.ok(findButton(tree,'符合預期'));
  const editor=nodes(tree).find(n=>n.type==='textarea'&&n.props['aria-label']==='查看修改說明的驗收意見');
  editor.props.onChange({target:{value:'  請補上失敗前後的比較  '}});
  await findButton(flow.render(),'需要調整').props.onClick();
  task.acceptance_results=[command,{...review,result:'changes_requested',evidence:{comment:'請補上失敗前後的比較',actor:'human',at:1700000000,verdict:'changes_requested'}}];
  tree=flow.render();
  assert.match(content(tree),/請補上失敗前後的比較.*GUI 操作/s);
  await findButton(tree,'依此意見追修').props.onClick();
  assert.deepEqual(calls,[[2,'manual_review',{review_id:reportItem.id,review_token:reviewToken,verdict:'changes_requested',comment:'請補上失敗前後的比較'}],
    [2,'revise_manual',{review_id:reportItem.id,review_token:reviewToken}]]);
  task.status='ACCEPTED';
  tree=flow.render();
  assert.equal(findButton(tree,'符合預期'),undefined);
  assert.equal(findButton(tree,'需要調整'),undefined);
  assert.ok(findButton(tree,'開啟 修改報告'));
});

test('artifact preview renders formatted Markdown text and discards superseded responses',async()=>{
  const {mountCard}=await load();
  const task={...mixedTask,artifacts:[reportMeta]};
  let resolvePayload;
  const loadArtifact=async()=>new Promise(resolve=>{resolvePayload=resolve;});
  const flow=mountCard({task,loadArtifact,act:()=>{}});
  const open=()=>findButton(flow.render(),'開啟 修改報告').props.onClick();
  const payload={...reportMeta,encoding:'utf-8',content:'# 核對結果\n\n**可核對報告**和`test`\n\n<img src="https://bad.invalid/x" onerror="bad()">\n[離站](https://bad.invalid)'};
  const late=open();
  task.artifacts=[{...reportMeta,sha256:'d'.repeat(64)}];flow.render();
  resolvePayload(payload);await late;
  assert.doesNotMatch(content(flow.render()),/核對結果/);
  task.artifacts=[reportMeta];flow.render();
  const read=open();resolvePayload(payload);await read;
  const capture=nodes(flow.render()).find(node=>node.props?.['aria-label']==='交付物預覽 修改報告');
  assert.ok(capture);
  assert.ok(nodes(capture).some(node=>node.type==='h3'&&content(node)==='核對結果'));
  assert.ok(nodes(capture).some(node=>node.type==='strong'&&content(node)==='可核對報告'));
  assert.ok(nodes(capture).some(node=>node.type==='code'&&content(node)==='test'));
  assert.match(content(capture),/<img/);
  assert.equal(nodes(capture).some(node=>node.type==='img'||node.type==='a'||node.props?.dangerouslySetInnerHTML),false);
});

test('artifact REST read is profile-scoped and checks returned metadata before rendering',async()=>{
  const {api,switchSession}=await load();
  const scope=api.currentScope();
  let finish;
  const request=api.performArtifactRead({rest:async(path)=>{
    const query=new URLSearchParams(path.split('?')[1]);
    assert.deepEqual(Object.fromEntries(query),{session_id:'chat-a',task_id:mixedTask.objective_id,version:'2',path:reportMeta.path,sha256:artifactSha});
    return new Promise(resolve=>{finish=resolve;});
  }},scope,mixedTask,reportMeta);
  switchSession();finish({...reportMeta,encoding:'utf-8',content:'same bytes'});
  assert.equal(await request,null);
});

test('artifact-only delivery is accepted without previewing writes to the source project',async()=>{
  const {mountCard,api}=await load();
  const task={...mixedTask,changes:[],allowed_commands:[],checks:[],locked_spec:{...mixedTask.locked_spec,acceptance:[reportItem]},
    acceptance_results:[{...mixedTask.acceptance_results[1],result:'passed'}]};
  const calls=[];
  const flow=mountCard({task,act:async(current,action)=>{
    calls.push(action);
    if(action==='accept')Object.assign(task,{status:'ACCEPTED',completion:{source_apply_required:false}});
    return task;
  }});
  const button=findButton(flow.render(),'接受交付');
  assert.ok(button,'an artifact-only Goal has a delivery action');
  assert.equal(button.props.disabled,false);
  assert.equal(findButton(flow.render(),'批准套用'),undefined);
  await button.props.onClick();
  assert.deepEqual(calls,['accept']);
  assert.match(content(flow.render()),/交付已接受/);
  assert.doesNotMatch(content(flow.render()),/預覽套回範圍|原專案尚未套用/);
  assert.equal(api.canApply(task,{ready:true,objective_id:task.objective_id,approval_version:2,token:reviewToken}),false);
});

test('a carried artifact is identified by its prior approved version',async()=>{
  const {mountCard}=await load();
  const carried={...reportMeta,carried_from_version:1};
  const task={...mixedTask,artifacts:[carried]};
  const flow=mountCard({task,act:()=>{}});
  assert.match(content(flow.render()),/沿用版本 1 的交付物/);
  task.artifacts=[{...carried,available:false}];
  assert.doesNotMatch(content(flow.render()),/沿用版本 1 的交付物/);
});

test('model settings open Hermes while native chat tokens and Wisp worker receipts stay separate',async()=>{
  const routes=[];
  const {mountOverview}=await load({navigate:route=>routes.push(route),focusedUsage:{input:12,output:3,total:15,calls:1}});
  const selection={current:{provider:'hermes-openai-api',label:'OpenAI API',model:'gpt-6.2-sol',reasoning_effort:'high'}};
  const count={requests:2,chat_requests:1,worker_requests:1,openai_api_requests:2,subscription_requests:0,
    requests_with_total_tokens:1,legacy_unattributed_slots:0,tokens:{input_tokens:0,output_tokens:0,total_tokens:0}};
  const payload={...overviewFixture,sources:{...overviewFixture.sources,model_selection:selection},
    ledger:{totals:count,current_session:count,date_timezone:'UTC',
      by_date:[{date:'2026-11-29',...count}],by_task:[{task_id:'task-a',...count}]}};
  const calls=[];
  const flow=mountOverview({rest:async(...args)=>{calls.push(args);return payload;}});
  const modelSettings=findButton(flow.render(),'開啟 Hermes 模型設定');
  assert.ok(modelSettings);
  modelSettings.props.onClick();
  assert.deepEqual(routes,['/settings?tab=config:model']);
  await findButton(flow.render(),'讀取來源與用量').props.onClick();
  const tree=flow.render();
  assert.match(content(tree),/OpenAI API.*gpt-6\.2-sol.*high/);
  assert.deepEqual(calls,[['/overview?session_id=chat-a']]);
  assert.equal(nodes(tree).some(n=>n.type==='form'),false);
  const text=content(tree);
  assert.match(text,/Hermes 聊天用量.*輸入 12.*輸出 3/);
  assert.match(text,/0 tokens/);
  assert.match(text,/1 筆未回報/);
  assert.match(text,/2026-11-29/);
  assert.match(text,/task-a/);
});

test('memory manager requires explicit save, supports disable and delete, and hides data after a scope change',async()=>{
  const {mountMemories,switchSession}=await load();
  const record={id:'a'.repeat(32),version:1,scope:'personal',category:'format',enabled:true,
    content:'附上檢核方塊',source_session_id:'chat-a',updated_at:1760000000};
  const calls=[];
  const flow=mountMemories({rest:async(path,{method='GET',body}={})=>{
    calls.push({path,method,body});
    if(method==='GET')return {memories:[]};
    if(method==='POST')return record;
    if(method==='PATCH')return {...record,version:2,enabled:false};
    if(method==='DELETE')return {deleted:true};
  }});
  const button=label=>nodes(flow.render()).find(node=>node.type==='button'&&content(node)===label);
  flow.render();await flow.flush();
  button('新增記憶').props.onClick();
  nodes(flow.render()).find(node=>node.type==='textarea').props.onChange({target:{value:record.content}});
  assert.deepEqual(calls.map(call=>call.method),['GET']);
  await button('儲存記憶').props.onClick();
  const submitted=calls.find(call=>call.method==='POST');
  assert.equal(submitted.path,'/memories');
  assert.equal(submitted.body.session_id,'chat-a');
  assert.equal(submitted.body.content,record.content);
  assert.match(content(flow.render()),/附上檢核方塊/);
  await button('停用').props.onClick();
  assert.match(content(flow.render()),/已停用/);
  button('刪除').props.onClick();
  assert.equal(calls.some(call=>call.method==='DELETE'),false);
  await button('確認刪除').props.onClick();
  assert.equal(calls.find(call=>call.method==='DELETE').body.version,2);
  assert.doesNotMatch(content(flow.render()),/附上檢核方塊/);
  switchSession();assert.doesNotMatch(content(flow.render()),/附上檢核方塊/);
});

const neutralWorkspaces={selection:{primary:null,references:[]},selection_unavailable:false,recent:[],bookmarks:[]};

test('workspace picker starts neutral and keeps read-only references in daily mode',async()=>{
  const {mount}=await load();
  const project='/home/fixture/projects/demo',reference='/home/fixture/Documents';
  let saved=neutralWorkspaces;
  const calls=[];
  const flow=mount({rest:async(path,options)=>{
    calls.push([path,options]);
    if(path.startsWith('/tasks'))return {tasks:[]};
    if(path.startsWith('/workspaces/browse')){
      const current=new URLSearchParams(path.split('?')[1]).get('path');
      return current?{path:current,parent:null,selectable:true,directories:[]}:
        {path:null,parent:null,selectable:false,directories:[{name:'Documents',path:reference,selectable:true}]};
    }
    if(path==='/workspaces/bookmarks'){
      saved={...saved,bookmarks:options.body.enabled?[options.body.path]:[]};
    }else if(path==='/workspaces'&&options?.method==='PUT'){
      const {primary,references}=options.body;
      saved={...saved,selection:{primary,references},recent:[project,reference]};
    }
    return saved;
  }});
  const render=()=>flow.render(),click=label=>findButton(render(),label).props.onClick();
  render();await flow.flush();
  assert.match(content(render()),/日常事務模式/);
  assert.ok(nodes(render()).find(node=>node.type?.name==='GeneralGoalForm'));
  assert.equal(calls.some(([path])=>path.startsWith('/workspaces/browse')),false);
  await click('瀏覽資料夾');
  await click('Documents');
  await click('加入唯讀參考');
  assert.deepEqual(JSON.parse(JSON.stringify(saved.selection)),{primary:null,references:[reference]});
  assert.match(content(render()),/日常事務模式/);
  assert.ok(nodes(render()).find(node=>node.type?.name==='GeneralGoalForm'));
  await click('加入書籤');
  assert.deepEqual(saved.bookmarks,[reference]);
  await click('移除書籤');
  assert.deepEqual(saved.bookmarks,[]);
  const recent=nodes(render()).find(node=>node.type==='button'&&node.props['aria-label']===`設為主寫入：${project}`);
  await recent.props.onClick();
  assert.match(content(render()),/主寫入/);
  assert.equal(nodes(render()).find(node=>node.type?.name==='GeneralGoalForm'),undefined);
  await click('清除主寫入');
  assert.deepEqual(JSON.parse(JSON.stringify(saved.selection)),{primary:null,references:[reference]});
  assert.match(content(render()),/日常事務模式/);
});

test('a late picker response cannot show a previous session selection',async()=>{
  const {mount,switchSession}=await load();
  let complete;
  const flow=mount({rest:async path=>{
    if(path.startsWith('/tasks'))return {tasks:[]};
    if(path.includes('chat-a'))return new Promise(resolve=>{complete=resolve;});
    return neutralWorkspaces;
  }});
  flow.render();
  switchSession();flow.render();await flow.flush();
  complete({...neutralWorkspaces,selection:{primary:'/previous-session/workspace',references:[]}});
  await flow.flush();
  assert.doesNotMatch(content(flow.render()),/previous-session/);
  assert.match(content(flow.render()),/日常事務模式/);
});

const agyBinding={version:2,fingerprint:'a'.repeat(64)};
function agySection(mountCard,agy_reviews,docked=false){
  const task={...baseTask,status:'REVIEW',candidate_fingerprint:agyBinding.fingerprint,agy_reviews};
  const tree=mountCard({task,docked,act:()=>assert.fail('唯讀檢閱不應執行任務動作')}).render();
  return nodes(tree).find(node=>node.props?.['aria-label']==='協作檢閱');
}

test('agy review pairs each host with its advice or unconfirmed result',async()=>{
  const {mountCard}=await load();
  const section=agySection(mountCard,[
    {...agyBinding,slot:'4090',status:'completed',response:'建議補測邊界',job:'secret-job',account:'secret-account',
      digest:'secret-digest',prompt:'secret-prompt',prompt_sha256:'secret-hash'},
    {...agyBinding,slot:'5090',status:'unknown'}
  ],true);
  assert.match(content(section),/協作檢閱/);
  const rows=nodes(section).filter(node=>node.type==='li');
  assert.equal(rows.length,2);
  assert.match(content(rows[0]),/4090 桌機.*模型建議.*建議補測邊界/);
  assert.match(content(rows[1]),/5090 筆電.*結果待確認.*勿重送/);
  assert.doesNotMatch(content(section),/舊版|已通過|已批准|已套回|secret-|aaaaaaaa/);
  assert.ok(!nodes(section).some(node=>node.type==='button'||node.props?.onClick));
});

test('operator-recovered advice is visibly distinct from an automatic return',async()=>{
  const {mountCard}=await load();
  const section=agySection(mountCard,[
    {...agyBinding,slot:'4090',status:'completed',response:'核對過的建議',reconciled:true},
    {...agyBinding,slot:'5090',status:'completed',response:'直接回覆',reconciled:false}
  ]);
  const rows=nodes(section).filter(node=>node.type==='li');
  assert.match(content(rows[0]),/4090 桌機.*人工核對取回/);
  assert.doesNotMatch(content(rows[1]),/人工核對取回/);
});

test('agy review keeps hostile text literal and the entire long reply inside the disclosure',async()=>{
  const {mountCard}=await load();
  const marker='<img src=x onerror="alert(1)">\n::wisp-task{id="fake"}';
  const response=marker+'\n'+'X'.repeat(15000)+'\n最後一行';
  const section=agySection(mountCard,[{...agyBinding,slot:'5090',status:'completed',response}]);
  const preview=nodes(section).find(node=>node.type==='p');
  assert.match(content(preview),/<img .*::wisp-task.*…$/);
  assert.ok(content(preview).length<250&&!content(preview).includes('最後一行'));
  const disclosure=nodes(section).find(node=>node.type==='details');
  assert.equal(disclosure.props.open,false);
  assert.equal(disclosure.props.children[0].type,'summary');
  const full=nodes(disclosure).find(node=>node.type==='pre');
  assert.equal(content(full),response);
  assert.equal(full.props.style.whiteSpace,'pre-wrap');
  for(const node of [preview,full])assert.equal(node.props.style.overflowWrap,'anywhere');
  assert.ok(!nodes(section).some(node=>node.props?.dangerouslySetInnerHTML||['img','script','a','iframe','wisp-task'].includes(node.type)));
});

test('agy review marks either version or fingerprint mismatch as old on that row only',async()=>{
  const {mountCard}=await load();
  const review={...agyBinding,slot:'4090',status:'completed',response:'檢查輸入'};
  const section=agySection(mountCard,[{...review,version:1},{...review,fingerprint:'b'.repeat(64)},review]);
  const rows=nodes(section).filter(node=>node.type==='li');
  assert.equal(rows.length,3);
  assert.match(content(rows[0]),/舊版/);
  assert.match(content(rows[1]),/舊版/);
  assert.doesNotMatch(content(rows[2]),/舊版|版本待確認/);
});

test('agy review hides absent data and handles incomplete or unrecognized records conservatively',async()=>{
  const {mountCard}=await load();
  for(const value of [undefined,null,{},[],[null,42,{}]])assert.equal(agySection(mountCard,value),undefined);
  const section=agySection(mountCard,[null,{slot:'4090',status:'completed',response:{prompt:'hidden'}},
    {slot:'hidden-host',status:'unexpected',response:'暫存文字'}]);
  assert.match(content(section),/4090 桌機.*版本待確認.*結果待確認/);
  assert.match(content(section),/主機不明.*結果待確認/);
  assert.doesNotMatch(content(section),/hidden|unexpected|模型建議|已通過|已批准|已套回/);
});

test('task card labels the frozen primary and read-only references before approval',async()=>{
  const {mountCard}=await load();
  const task={...baseTask,workspace_selection:{primary:'/fixtures/project',references:['/fixtures/guide','/fixtures/data']}};
  const tree=mountCard({task,act:async()=>null,busy:false}).render();
  const roles=nodes(tree).find(node=>node.props?.['aria-label']==='任務卡工作區');
  assert.ok(roles);
  assert.match(content(roles),/主寫入.*\/fixtures\/project/);
  assert.match(content(roles),/唯讀參考.*\/fixtures\/guide.*\/fixtures\/data/);
});

test('the composer provides a workspace entry even before the first chat message',async()=>{
  const reveals=[],contributions=[];
  const {api}=await load({initialSession:null,revealPane:id=>reveals.push(id)});
  api.default.register({register:c=>contributions.push(c)});
  const entry=contributions.find(c=>c.id==='workspace-entry');
  assert.equal(entry?.area,'composer.actions');
  const button=entry.render().type();
  assert.equal(content(button),'Wisp');
  button.props.onClick();
  assert.deepEqual(reveals,['wisp-core:workflow']);
});

test('native review pages by session GET, supports legacy first pages and rejects stale pages',async()=>{
  const {api,window,switchProfile}=await load({protocol:'file:',nativeHome:true});
  const session='a & b',calls=[];
  const tasks=Array.from({length:6},(_,i)=>({title:`Task ${i}`}));
  let page={session_id:session,tasks,more:true};
  api.default.register({register(){},onDispose(){},rest:async(path,options)=>{
    assert.equal(options,undefined);
    calls.push(path);
    return page;
  }});
  const bridge=window.wispHomeProjects,scope=bridge.scope();
  const path='/conversation-review?session_id=a%20%26%20b';
  const legacy=await bridge.review(scope,session);
  assert.equal(legacy.more,true);
  assert.equal(legacy.next_offset,undefined);
  page={...page,next_offset:6};
  const first=await bridge.review(scope,session,0);
  assert.equal(first.next_offset,6);
  page={...page,next_offset:12};
  const second=await bridge.review(scope,session,first.next_offset);
  assert.equal(second.next_offset,12);
  page={session_id:session,tasks:[{title:'Oldest'}],more:false,next_offset:null};
  const last=await bridge.review(scope,session,second.next_offset);
  assert.equal(last.tasks[0].title,'Oldest');
  assert.equal(last.next_offset,null);
  assert.deepEqual(calls,[path,path,path+'&offset=6',path+'&offset=12']);
  const pending=bridge.review(scope,session,12);
  switchProfile('another');
  await assert.rejects(pending,/PROFILE_CHANGED/);
  await assert.rejects(bridge.review(scope,session,12),/PROFILE_CHANGED/);
  assert.equal(calls.length,5);
});

test('native review rejects invalid offsets and inconsistent pagination responses',async()=>{
  const {api,window}=await load({protocol:'file:',nativeHome:true});
  const session='review',tasks=Array.from({length:6},()=>({}));
  let page,calls=0;
  api.default.register({register(){},onDispose(){},rest:async()=>{calls++;return page;}});
  const bridge=window.wispHomeProjects,scope=bridge.scope();
  for(const offset of [-1,1.5,'6',null,NaN,Infinity,Number.MAX_SAFE_INTEGER+1])
    await assert.rejects(bridge.review(scope,session,offset),/PAGE_INVALID/);
  assert.equal(calls,0);
  const full={session_id:session,tasks,more:true,next_offset:12};
  page=full;
  await assert.rejects(bridge.review(scope,session),/REVIEW_INVALID/);
  for(page of [
    {...full,session_id:'other'}, {...full,tasks:null}, {...full,tasks:tasks.slice(1)},
    {...full,tasks:[...tasks,{}]}, {...full,more:'true'}, {...full,more:false},
    {session_id:session,tasks,more:true}, {session_id:session,tasks,more:false},
    ...[null,0,6,7,13,12.5,'12',Number.MAX_SAFE_INTEGER+1].map(next_offset=>({...full,next_offset}))
  ]) await assert.rejects(bridge.review(scope,session,6),/REVIEW_INVALID/);
});

test('native review sends only a session GET and rejects stale profile or mismatched scope',async()=>{
  const {api,window,switchProfile}=await load({protocol:'file:',nativeHome:true});
  let session='x & y',calls=0;
  api.default.register({register(){},onDispose(){},rest:async(path,options)=>{
    calls++;
    assert.equal(path,'/conversation-review?session_id=x%20%26%20y');
    assert.equal(options,undefined);
    return {session_id:session,tasks:[]};
  }});
  const bridge=window.wispHomeProjects,scope=bridge.scope();
  assert.equal(bridge.currentSession(),'chat-a');
  await assert.rejects(bridge.review(scope,''),/SESSION_INVALID/);
  assert.equal((await bridge.review(scope,session)).session_id,session);
  session='other';
  await assert.rejects(bridge.review(scope,'x & y'),/REVIEW_INVALID/);
  const pending=bridge.review(scope,'x & y');
  switchProfile('new-profile');
  await assert.rejects(pending,/PROFILE_CHANGED/);
  await assert.rejects(bridge.review(scope,session),/PROFILE_CHANGED/);
  assert.equal(calls,3);
});

test('native fold requests stay on the current profile and reject delayed responses',async()=>{
  const {api,window,switchProfile}=await load({protocol:'file:',nativeHome:true});
  const requests=[];
  api.default.register({register(){},rest:async(path,options)=>{
    requests.push([path,options?.method,options?.body]);
    if(requests.length===3)switchProfile('different');
    return {revision:1,collapsed:['工具']};
  }});
  const bridge=window.wispHomeProjects, scope=bridge.scope();
  const update={revision:0,changes:{工具:true}};
  assert.equal((await bridge.folds(scope,update)).revision,1);
  assert.deepEqual((await bridge.folds(scope)).collapsed,['工具']);
  assert.deepEqual(requests,[['/project-folds','PUT',update],['/project-folds',undefined,undefined]]);
  await assert.rejects(bridge.folds(scope),/WISP_HOME_PROFILE_CHANGED/);
  await assert.rejects(bridge.folds(scope,update),/WISP_HOME_PROFILE_CHANGED/);
  assert.equal(requests.length,3);
});

test('the native project bridge uses canonical pages and retries the same new chat after an assignment failure',async()=>{
  const opened=[],requests=[],assignments=[],paths=[],settings=[];
  const {api,window,switchProfile}=await load({protocol:'file:',nativeHome:true,
    request:async(method,params)=>{
      requests.push([method,params]);
      assert.equal(method,'session.create');
      if(requests.length===1)throw Error('CREATE_RESULT_UNAVAILABLE');
      return {session_id:'e76bc421',stored_session_id:'20261012_131400_b1ace2'};
    },openSession:async(id,options)=>opened.push([id,options]),navigate:path=>settings.push(path)});
  let dispose;
  api.default.register({register(){},onDispose:fn=>{dispose=fn;},rest:async(path,options)=>{
    paths.push(path);
    if(options?.method==='PUT'){
      assignments.push(options.body);
      if(assignments.length===1)throw Error('OFFLINE_ASSIGNMENT');
      return {id:options.body.session_id,group:options.body.group};
    }
    return {items:[],projects:[{group:'hermes:canonical',project:'研究工作'}],next_offset:null,project_schema:2};
  }});
  const bridge=window.wispHomeProjects;
  const scope=bridge.scope();
  const target={group:'hermes:canonical',project:'研究工作'};
  const archivedPage=await bridge.list(scope,20,true);
  assert.equal(archivedPage.projects[0].group,target.group);
  assert.equal(paths[0],'/conversation-projects?offset=20&archived=true');
  await assert.rejects(bridge.create(scope,target),/CREATE_RESULT_UNAVAILABLE/);
  await assert.rejects(bridge.create(scope,target),/OFFLINE_ASSIGNMENT/);
  assert.equal(opened.length,0);
  await bridge.create(scope,target);
  assert.equal(requests.length,2);
  assert.equal(requests[0][1].idempotency_key,requests[1][1].idempotency_key);
  assert.match(requests[0][1].idempotency_key,/^[a-f0-9-]{36}$/);
  assert.equal(requests[0][1].messages,undefined);
  assert.equal(JSON.stringify(assignments[0]),JSON.stringify({
    session_id:'20261012_131400_b1ace2',mode:'named',label:'研究工作',group:'hermes:canonical',select:true,pending:true
  }));
  assert.deepEqual(assignments[1],assignments[0]);
  assert.equal(opened[0][0],assignments[0].session_id);
  bridge.settings();
  assert.deepEqual(settings,['/settings']);
  switchProfile('new-profile');
  await assert.rejects(bridge.open(scope,assignments[0].session_id),/WISP_HOME_PROFILE_CHANGED/);
  assert.equal(opened.length,1);
  dispose();
  assert.equal(window.wispHomeProjects,undefined);
});

test('canonical project dialog keeps distinct same-name folders and displays the saved summary',async()=>{
  const {api,mountElement}=await load({request:async()=>assert.fail('canonical page did not need Hermes overlay'),
    openSession:async()=>{}});
  const requests=[],entries=[];
  const chat={id:'chat-a',key:'chat-a',title:'整理資料',summary:'建立可交接的資料表',project:null,group:null,source:'unfiled'};
  const groups=[{group:'hermes:real',project:'同名資料夾'},{group:'manual:saved',project:'同名資料夾'}];
  api.default.register({register:entry=>entries.push(entry),rest:async(path,options)=>{
    if(!options?.method)return {items:[chat],focused:chat,projects:groups,project_schema:2};
    requests.push(options.body);
    return {...chat,project:'同名資料夾',group:options.body.group,source:'selected'};
  }});
  const view=mountElement(entries.find(entry=>entry.id==='conversation-projects').render());
  view.render().props.onOpenChange(true);
  view.render();await view.flush();
  assert.match(content(view.render()),/建立可交接的資料表/);
  findButton(view.render(),'變更目前對話分類').props.onClick();
  const chooser=nodes(view.render()).find(node=>node.type==='select');
  assert.deepEqual(nodes(chooser).filter(node=>node.type==='option').map(item=>item.props.value),
    ['', 'hermes:real','manual:saved']);
  chooser.props.onChange({target:{value:'hermes:real'}});
  nodes(view.render()).find(node=>node.type==='form').props.onSubmit({preventDefault(){}});
  await view.flush();
  assert.equal(JSON.stringify(requests[0]),JSON.stringify({
    session_id:'chat-a',mode:'named',label:'同名資料夾',group:'hermes:real',select:true
  }));
});

test('mobile project dialog reclassifies a saved chat and opens it through its own profile',async()=>{
  const opened=[],requests=[],entries=[];
  const {api,mountElement}=await load({touch:true,viewport:{width:390,height:780,narrow:true},
    openSession:async (...args)=>opened.push(args)});
  const original={id:'chat-a',key:'chat-a',title:'對話一',project:'Wisp',group:'wisp',source:'workspace'};
  const moved={...original,project:'實驗室',group:'實驗室',source:'manual'};
  api.default.register({register:entry=>entries.push(entry),rest:async(path,options)=>{
    requests.push({path,options});
    return options?.method==='PUT'?moved:{items:[original],focused:original,next_offset:null};
  }});
  const view=mountElement(entries.find(entry=>entry.id==='conversation-projects').render());
  view.render().props.onOpenChange(true);
  view.render();await view.flush();
  let tree=view.render();
  assert.match(content(tree),/目前對話 · Wisp/);
  assert.match(content(tree),/沿用原 Wisp 工作區分類/);
  findButton(tree,'變更目前對話分類').props.onClick();
  tree=view.render();
  nodes(tree).find(node=>node.type==='input'&&node.props.value==='Wisp').props.onChange({target:{value:'實驗室'}});
  nodes(view.render()).find(node=>node.type==='form').props.onSubmit({preventDefault(){}});
  await view.flush();
  tree=view.render();
  assert.match(content(tree),/目前對話 · 實驗室/);
  assert.equal(requests[1].path,'/conversation-projects');
  assert.equal(JSON.stringify(requests[1].options.body),JSON.stringify({session_id:'chat-a',mode:'named',label:'實驗室'}));
  await findButton(tree,'對話一').props.onClick();
  assert.equal(opened[0][0],'chat-a');
  assert.equal(view.render().props.open,false);
});

test('a late project catalogue response never appears after switching profile',async()=>{
  const entries=[];
  const {api,mountElement,switchProfile}=await load({openSession:async()=>{}});
  let previous;
  api.default.register({register:entry=>entries.push(entry),rest:async path=>{
    if(path.includes('focused=chat-a')&&!previous)return new Promise(resolve=>{previous=resolve;});
    return {items:[],focused:null,next_offset:null};
  }});
  const view=mountElement(entries.find(entry=>entry.id==='conversation-projects').render());
  view.render().props.onOpenChange(true);
  view.render();
  switchProfile('other');
  view.render();
  previous({items:[{id:'old',key:'old',title:'Old profile title',group:null}],focused:null,next_offset:null});
  await view.flush();
  assert.doesNotMatch(content(view.render()),/Old profile title/);
  assert.match(content(view.render()),/還沒有對話/);
});

test('an explicit blank session creates one durable chat without sending a prompt or inheriting cwd',async()=>{
  const creates=[],opens=[];
  const {mount}=await load({initialSession:null,request:async(method,params)=>{
    creates.push([method,params]);
    if(creates.length===1)throw Error('RESPONSE_UNAVAILABLE');
    return {stored_session_id:'persisted-chat'};
  },openSession:async id=>{
    opens.push(id);
    if(opens.length===1)throw Error('TEMPORARY_OPEN_FAILURE');
  }});
  const flow=mount({rest:async()=>{throw Error('Unexpected workspace request before binding a session');}});
  const create=()=>findButton(flow.render(),'建立空白對話');
  await create().props.onClick();
  assert.match(content(flow.render()),/無法開啟空白對話/);
  await create().props.onClick();
  assert.match(content(flow.render()),/無法開啟空白對話/);
  await create().props.onClick();
  assert.deepEqual(opens,['persisted-chat','persisted-chat']);
  assert.deepEqual(creates.map(([method])=>method),['session.create','session.create']);
  assert.match(creates[0][1].request_id,/^[a-f0-9-]{36}$/);
  assert.equal(creates[0][1].source,'desktop');
  assert.deepEqual(creates[1][1],creates[0][1]);
  assert.deepEqual(Object.keys(creates[0][1]).sort(),['request_id','source']);
});

test('going back to a fresh draft creates a different stored chat after a successful open',async()=>{
  const creates=[],opens=[];
  const {mount,focusSession}=await load({initialSession:null,request:async(method,params)=>{
    creates.push([method,params]);
    return {stored_session_id:`persisted-chat-${creates.length}`};
  },openSession:async id=>{
    opens.push(id);
    focusSession(id);
  }});
  const flow=mount({rest:async path=>path.startsWith('/tasks')?{tasks:[]}:neutralWorkspaces});
  const create=()=>findButton(flow.render(),'建立空白對話');
  await create().props.onClick();
  flow.render();
  focusSession(null);
  const button=create();
  assert.equal(button.props.disabled,false);
  await button.props.onClick();
  assert.deepEqual(opens,['persisted-chat-1','persisted-chat-2']);
  assert.equal(creates.length,2);
  assert.notEqual(creates[0][1].request_id,creates[1][1].request_id);
});

test('a complete path outside the truncated results is checked by the browse API before selection',async()=>{
  const {mount}=await load();
  const entered='/home/fixture/projects/另一個資料夾';
  const calls=[];
  const flow=mount({rest:async(path,options)=>{
    calls.push([path,options]);
    if(path.startsWith('/tasks'))return {tasks:[]};
    if(path.startsWith('/workspaces/browse')){
      const target=new URLSearchParams(path.split('?')[1]).get('path');
      return {path:target,parent:null,selectable:!!target,directories:[],truncated:!target};
    }
    return neutralWorkspaces;
  }});
  flow.render();await flow.flush();
  await findButton(flow.render(),'瀏覽資料夾').props.onClick();
  const form=nodes(flow.render()).find(node=>node.type==='form'&&node.props['aria-label']==='開啟完整資料夾路徑');
  assert.ok(form);
  assert.match(content(form),/完整資料夾路徑/);
  await form.props.onSubmit({preventDefault(){},currentTarget:{elements:{namedItem:()=>({value:entered})}}});
  assert.equal(calls.at(-1)[0],'/workspaces/browse?session_id=chat-a&path='+encodeURIComponent(entered));
  assert.match(content(flow.render()),/另一個資料夾/);
  assert.ok(findButton(flow.render(),'設為主寫入'));
});

const inlineId='e'.repeat(32);
const intakeSpec={artifacts:[{path:'letter.md',label:'客服信'},{path:'steps.md',label:'核對清單'}],
  pending_inputs:['序號先保留待填。'],acceptance:[
    {id:'letter',type:'manual_review',artifact_paths:['letter.md'],expected:'說明寄件原因'},
    {id:'steps',type:'manual_review',artifact_paths:['steps.md'],expected:'列出核對項目'}]};
const intakeDraft={...baseTask,objective_id:inlineId,objective:'準備送修資料',approval_version:3,mode:'focused_goal',workspace_mode:'general',
  status:'DRAFT',spec_ready:true,spec:intakeSpec,repo:null,allowed_commands:[]};
const intakeArtifacts=intakeSpec.artifacts.map((item,index)=>({...item,available:true,version:3,
  sha256:(index===0?'a':'b').repeat(64),media_type:'text/markdown'}));
const letterToken='c'.repeat(64), changedToken='d'.repeat(64);
const intakeReview={...intakeDraft,status:'REVIEW',locked_spec:intakeSpec,artifacts:intakeArtifacts,candidate_fingerprint:'9'.repeat(64),
  acceptance_results:[{...intakeSpec.acceptance[0],result:'pending',review_token:letterToken},
    {...intakeSpec.acceptance[1],result:'passed',review_token:'f'.repeat(64),carried_from_version:2,
      evidence:{id:'original-receipt',approval_version:2,verdict:'passed'}}],
  document_revision:{path:'letter.md',review_id:'letter',decision_id:'past-revision',from_version:2}};
const inlineContent=async(loadResult,task,ctx={})=>{
  const flow=loadResult.mountDirective({rest:async()=>task,...ctx},inlineId);
  flow.render();await flow.flush();
  return {flow,tree:flow.render()};
};
const openDocument=(tree,label='客服信')=>{
  const button=findButton(tree,label);
  assert.ok(button,`找不到「${label}」`);
  return button.props.onClick();
};
const documentResult=(artifact=intakeArtifacts[0])=>({...artifact,encoding:'utf-8',content:'文件內文',round_diff:'--- a/letter.md\n+++ b/letter.md\n@@ -1 +1 @@\n-舊內容\n+本文件差異\n'});

test('general directive renders the draft in place and opens work only once on explicit confirmation',async()=>{
  const workspaces=[],actions=[];let task=intakeDraft;
  const loadResult=await load({openWorkspace:id=>{workspaces.push(id);return ()=>{};}});
  const ctx={rest:async(path,options)=>{
    if(options){actions.push(options.body);task={...task,status:'RUNNING',approval_version:4};}
    return task;
  }};
  const {flow,tree}=await inlineContent(loadResult,task,ctx);
  assert.match(content(tree),/準備送修資料.*預計交付 2 份文件.*客服信.*核對清單.*序號先保留待填/s);
  assert.equal(findButton(tree,'展開 Wisp 任務'),undefined);
  assert.equal(findControl(tree,'目標確認'),undefined);
  assert.deepEqual(actions,[]);
  const start=findButton(tree,'確認開工').props.onClick;
  await Promise.all([start(),start()]);
  assert.equal(actions.length,1);
  assert.equal(actions[0].action,'lock_goal');
  assert.equal(actions[0].version,3);
  assert.match(content(flow.render()),/準備中/);
  assert.deepEqual(workspaces,[]);
});

test('the general transcript saves a preference for this Goal and shows locked evidence without controls',async()=>{
  const actions=[];
  let task={...intakeDraft,goal_alignment:{questions:[],preferences:[alignmentPreference],actions:deliveryActions}};
  const ctx={rest:async(path,options)=>{
    if(options){
      actions.push(JSON.parse(JSON.stringify(options.body)));
      task={...task,approval_version:4,goal_alignment:{...task.goal_alignment,
        preferences:[{...alignmentPreference,choice:'once',text:options.body.goal_preference.text}]}};
    }
    return task;
  }};
  const {flow,tree}=await inlineContent(await load(),task,ctx);
  assert.match(content(tree),/上次交付驗收.*原對話的驗收紀錄/s);
  assert.equal(findControl(tree,'摘要格式的預設範圍'),undefined);
  findControl(tree,'授權合併').props.onChange({target:{checked:true}});
  assert.equal(findButton(flow.render(),'確認開工').props.disabled,true);
  findButton(flow.render(),'放棄交付授權編輯').props.onClick();
  assert.equal(findButton(flow.render(),'確認開工').props.disabled,false);
  findControl(tree,'摘要格式').props.onChange({target:{value:'改用條列摘要'}});
  assert.equal(findButton(flow.render(),'確認開工').props.disabled,true);
  assert.equal(findControl(flow.render(),'授權合併').props.disabled,true);
  findButton(flow.render(),'放棄偏好編輯').props.onClick();
  assert.equal(findButton(flow.render(),'確認開工').props.disabled,false);
  assert.equal(findControl(flow.render(),'摘要格式').props.value,'兩行摘要');
  findControl(flow.render(),'摘要格式').props.onChange({target:{value:'改用條列摘要'}});
  await findButton(flow.render(),'只改這次').props.onClick();
  assert.deepEqual(actions,[{session_id:'chat-a',task_id:inlineId,version:3,action:'set_goal_preference',
    goal_preference:{id:'pref-summary',text:'改用條列摘要',mode:'once',scope:'personal'}}]);
  assert.match(content(flow.render()),/本次採用/);
  task={...task,status:'RUNNING',approval_version:5,locked_spec:intakeSpec,goal_alignment:{...task.goal_alignment,
    actions:deliveryActions.map(row=>row.kind==='deploy'?{...row,authorized:true}:row)}};
  await flow.poll();
  const locked=flow.render();
  assert.match(content(locked),/改用條列摘要/);
  assert.match(content(locked),/test-host.*wisp.*build-42/s);
  assert.equal(findControl(locked,'摘要格式'),undefined);
  assert.equal(findControl(locked,'授權正式部署'),undefined);
  assert.equal(findButton(locked,'只改這次'),undefined);
  assert.equal(findButton(locked,'儲存交付授權'),undefined);
});

test('the inline Goal saves a pending withdrawal before accepting a reviewed delivery',async()=>{
  const actions=[];
  let task={...intakeReview,acceptance_results:intakeReview.acceptance_results.map(row=>({...row,result:'passed'})),
    goal_alignment:{questions:[],preferences:[],delivery_editable:true,delivery_revision:2,
      actions:deliveryActions.map(row=>row.kind==='deploy'?{...row,authorized:true}:row)}};
  const ctx={rest:async(path,options)=>{
    if(options){
      actions.push(JSON.parse(JSON.stringify(options.body)));
      task={...task,goal_alignment:{...task.goal_alignment,delivery_revision:3,actions:options.body.goal_actions}};
    }
    return task;
  }};
  const {flow,tree}=await inlineContent(await load(),task,ctx);
  assert.match(content(tree),/文件都已簽核。按「簽核並保存交付」/);
  assert.equal(findButton(tree,'簽核並保存交付').props.disabled,false);
  findControl(tree,'授權正式部署').props.onChange({target:{checked:false}});
  assert.equal(findButton(flow.render(),'簽核並保存交付').props.disabled,true);
  await findButton(flow.render(),'儲存交付授權').props.onClick();
  assert.equal(actions[0].goal_action_revision,2);
  assert.equal(actions[0].goal_actions.find(row=>row.kind==='deploy').authorized,false);
  assert.equal(findButton(flow.render(),'簽核並保存交付').props.disabled,false);
});

test('an old daily draft can explicitly select the profile subscription and still needs approval',async()=>{
  const actions=[];
  let task={...intakeDraft,provider:'hermes-openai-api',model:'gpt-6.2-sol',
    subscription_choice:{model:'gpt-6.2-astra',reasoning_effort:'xhigh'}};
  const loadResult=await load();
  const ctx={rest:async(path,options)=>{
    if(options){
      actions.push(options.body);
      if(options.body.action==='select_subscription'){
        task={...task,provider:'hermes-openai-codex',model:'gpt-6.2-astra',approval_version:4,subscription_choice:null};
      }
    }
    return task;
  }};
  const {flow,tree}=await inlineContent(loadResult,task,ctx);
  assert.match(content(tree),/OpenAI API/);
  await findButton(tree,'草稿改用訂閱 · gpt-6.2-astra').props.onClick();
  assert.deepEqual(actions.map(({action,version})=>[action,version]),[['select_subscription',3]]);
  const updated=flow.render();
  assert.match(content(updated),/ChatGPT／Codex 訂閱 · gpt-6.2-astra/);
  assert.ok(findButton(updated,'確認開工'));
  await findButton(updated,'確認開工').props.onClick();
  assert.deepEqual(actions.map(({action,version})=>[action,version]),[['select_subscription',3],['lock_goal',4]]);
});

test('draft adjustment inserts into the origin composer without submitting or overwriting typed text',async()=>{
  const inserts=[],focuses=[];let current='原本已打好的文字';
  const loadResult=await load({composerHost:{getDraft:async id=>{assert.equal(id,'chat-a');return current;},
    insertText:async(id,text)=>{inserts.push([id,text]);return true;},focus:id=>focuses.push(id),
    submit:()=>assert.fail('adjustment must never submit')}});
  const {flow,tree}=await inlineContent(loadResult,intakeDraft);
  await findButton(tree,'調整需求').props.onClick();
  assert.deepEqual(inserts,[]);
  assert.deepEqual(focuses,['chat-a']);
  current='';
  await findButton(flow.render(),'調整需求').props.onClick();
  assert.equal(inserts[0][0],'chat-a');
  assert.match(inserts[0][1],/準備送修資料/);
  assert.match(content(flow.render()),/自行送出/);
});

test('a file opens as a main workspace with its own Diff, token-bound sign-off and preserved other receipt',async()=>{
  let opener,closed=0;const actions=[],reads=[];
  const loadResult=await load({openWorkspace:(id,options)=>{
    opener={id,options};return ()=>{closed++;options.onClose?.();};
  }});
  let task=intakeReview;
  const ctx={rest:async(path,options)=>{
    if(path.startsWith('/artifacts')){reads.push(path);return documentResult();}
    if(options){
      actions.push(options.body);
      task={...task,acceptance_results:[{...task.acceptance_results[0],result:'passed',review_token:changedToken},task.acceptance_results[1]]};
    }
    return task;
  }};
  const {tree}=await inlineContent(loadResult,task,ctx);
  assert.match(content(tree),/點文件名稱查看成果/);
  assert.match(content(tree),/沿用第 2 版簽核/);
  const openFile=findButton(tree,'客服信');
  assert.equal(openFile.props.variant,'link');
  assert.equal(openFile.props.style.textDecoration,'underline');
  await openDocument(tree);
  assert.equal(opener?.options.title,'客服信');
  const view=loadResult.mountElement(opener.options.render());
  view.render();await view.flush();
  assert.match(content(view.render()),/文件內文/);
  assert.ok(nodes(view.render()).some(node=>node.props?.['aria-label']==='這份文件的驗收條件'));
  findButton(view.render(),'Diff').props.onClick();
  const diffPreview=view.render();
  assert.match(content(diffPreview),/本文件差異/);
  const diffLines=nodes(diffPreview).filter(node=>node.type==='span');
  assert.equal(diffLines.find(node=>content(node).includes('-舊內容')).props.style.color,'var(--ui-diff-remove-foreground)');
  assert.equal(diffLines.find(node=>content(node).includes('+本文件差異')).props.style.color,'var(--ui-diff-add-foreground)');
  assert.doesNotMatch(content(view.render()),/核對清單/);
  const sign=findButton(view.render(),'確認簽核').props.onClick;
  await Promise.all([sign(),sign()]);
  assert.equal(actions.length,1);
  assert.deepEqual(JSON.parse(JSON.stringify(actions[0])),{session_id:'chat-a',task_id:inlineId,version:3,
    action:'manual_review',review_id:'letter',review_token:letterToken,verdict:'passed',comment:''});
  assert.match(content(view.render()),/已簽核/);
  assert.match(reads[0],/path=letter.md/);
  findButton(view.render(),'返回對話').props.onClick();
  assert.equal(closed,1);
});

test('saved document starts one explicit targeted revision and reopens the signed prior version',async()=>{
  let workspace;
  const comment='追加已確認的保固案件號 TW-4821。';
  const signed={id:'signed-letter',review_id:'letter',approval_version:3,verdict:'passed',comment:''};
  const saved={...intakeReview,status:'ACCEPTED',integration:{kind:'profile_delivery',status:'APPLIED',approval_version:3},
    acceptance_results:[{...intakeReview.acceptance_results[0],result:'passed',evidence:signed},
      intakeReview.acceptance_results[1]]};
  const prior={approval_version:3,completion:{artifacts:intakeArtifacts,manual_reviews:[signed]},
    integration:saved.integration};
  let task=saved;
  const actions=[];
  const {mountElement,...loadResult}=await load({openWorkspace:(_id,options)=>{workspace=options;return ()=>{};}});
  const ctx={rest:async(path,options)=>{
    if(path.startsWith('/artifacts')){
      const version=Number(new URLSearchParams(path.split('?')[1]).get('version'));
      return {...documentResult({...intakeArtifacts[0],version}),content:version===3?'已保存原文':'新版文件'};
    }
    if(options){
      actions.push(options.body);
      task={...task,status:'RUNNING',approval_version:4,artifacts:[],integration:null,delivery_history:[prior],
        document_revision:{path:'letter.md',from_version:3}};
    }
    return task;
  }};
  const {flow,tree}=await inlineContent(loadResult,task,ctx);
  await openDocument(tree);
  const view=mountElement(workspace.render());
  view.render();await view.flush();
  assert.equal(findButton(view.render(),'確認簽核'),undefined);
  findButton(view.render(),'提出修訂').props.onClick();
  assert.deepEqual(actions,[]);
  nodes(view.render()).find(node=>node.type==='textarea').props.onChange({target:{value:comment}});
  const send=findButton(view.render(),'送出並開始修訂').props.onClick;
  await Promise.all([send(),send()]);
  assert.deepEqual(JSON.parse(JSON.stringify(actions)),[{session_id:'chat-a',task_id:inlineId,version:3,
    action:'revise_saved_document',review_id:'letter',review_token:letterToken,comment}]);
  assert.match(content(view.render()),/已開始修改/);
  await flow.poll();
  await openDocument(flow.render());
  const archive=mountElement(workspace.render());
  archive.render();await archive.flush();
  assert.match(content(archive.render()),/第 3 版.*已簽核.*已保存原文/s);
  assert.equal(findButton(archive.render(),'提出修訂'),undefined);
});

test('return for revision records spoken feedback for one file and resumes from its saved receipt after a lost reply',async()=>{
  let workspace,task=intakeReview;
  const actions=[];
  const loadResult=await load({openWorkspace:(_id,options)=>{workspace=options;return ()=>{};}});
  const comment='把寄件日期移到信末。';
  const ctx={rest:async(path,options)=>{
    if(path.startsWith('/artifacts'))return documentResult();
    if(options){
      const body=options.body;actions.push(body);
      if(body.action==='manual_review'){
        task={...task,acceptance_results:[{...task.acceptance_results[0],result:'changes_requested',review_token:changedToken,
          evidence:{id:'saved-return',submitted_token:letterToken,comment,verdict:'changes_requested'}},task.acceptance_results[1]]};
        throw Error('RESPONSE_LOST');
      }
      task={...task,status:'RUNNING',approval_version:4,document_revision:{path:'letter.md',from_version:3}};
    }
    return task;
  }};
  const {tree}=await inlineContent(loadResult,task,ctx);
  await openDocument(tree);
  const view=loadResult.mountElement(workspace.render());
  view.render();await view.flush();
  findButton(view.render(),'退回修改').props.onClick();
  nodes(view.render()).find(node=>node.type==='textarea').props.onChange({target:{value:comment}});
  await findButton(view.render(),'送出修改意見').props.onClick();
  assert.equal(actions.length,1);
  assert.equal(actions[0].comment,comment);
  await view.poll();
  await findButton(view.render(),'繼續修改').props.onClick();
  assert.equal(actions.length,2);
  assert.equal(actions[1].action,'revise_manual');
  assert.equal(actions[1].review_id,'letter');
  assert.equal(actions[1].review_token,changedToken);
  assert.equal(task.acceptance_results[1].evidence.id,'original-receipt');
  assert.match(content(view.render()),/已開始修改/);
  assert.doesNotMatch(content(view.render()),/第 4 版/);
});

test('stale or reopened document controls fail closed across task version and session changes',async()=>{
  let workspace,task=intakeReview;const actions=[];
  const loadResult=await load({openWorkspace:(_id,options)=>{workspace=options;return ()=>{};}});
  const ctx={rest:async(path,options)=>{
    if(path.startsWith('/artifacts'))return documentResult();
    if(options)actions.push(options.body);
    return task;
  }};
  const {tree}=await inlineContent(loadResult,task,ctx);
  await openDocument(tree);
  const view=loadResult.mountElement(workspace.render());
  view.render();await view.flush();
  const sign=findButton(view.render(),'確認簽核').props.onClick;
  task={...task,approval_version:4};
  await view.poll();await sign();
  assert.match(content(view.render()),/交付物已更新/);
  assert.deepEqual(actions,[]);
  task=intakeReview;
  const staleOpen=findButton(tree,'客服信').props.onClick;
  loadResult.switchSession();
  await staleOpen();
  assert.doesNotMatch(content(view.render()),/文件內文/);
  assert.deepEqual(actions,[]);
});

test('an older host opens the same document inline and has no automatic composer send',async()=>{
  const loadResult=await load();
  const review=await inlineContent(loadResult,intakeReview,{rest:async path=>path.startsWith('/artifacts')?documentResult():intakeReview});
  await openDocument(review.tree);
  const child=nodes(review.flow.render()).find(node=>node.type?.name==='DocumentReview');
  assert.ok(child,'older host fallback must stay in this message');
  const view=loadResult.mountElement(child);
  view.render();await view.flush();
  assert.match(content(view.render()),/文件內文/);
  assert.ok(findButton(view.render(),'返回對話'));
});

test('a current host has only an explicit attachment-adjacent workspace entry, with tools still reachable',async()=>{
  const entries=[],opened=[];
  const loadResult=await load({openWorkspace:(id,options)=>{
    opened.push({id,options});return ()=>options.onClose?.();
  }});
  loadResult.api.default.register({register:entry=>entries.push(entry)});
  assert.equal(entries.filter(entry=>entry.area==='panes').length,0);
  const entry=entries.find(row=>row.id==='workspace-entry');
  assert.equal(entry.area,'composer.leading');
  const button=loadResult.mountElement(entry.render()).render();
  assert.equal(opened.length,0);
  findButton(button,'Wisp').props.onClick();
  assert.equal(opened[0].options.title,'Wisp');
  const tools=loadResult.mountElement(opened[0].options.render()).render();
  assert.ok(findButton(tools,'Wisp Gmail'));
  assert.ok(findButton(tools,'Goal 偏好'));
  const input={text:'/goal daily 整理說明'};
  const rewritten=await composer(loadResult.api)(input);
  assert.match(rewritten.text,/Wisp 日常 Goal 草稿/);
  assert.equal(opened.length,1);
});

test('a delayed document poll cannot clear a sign-off or re-enable an old review token',async()=>{
  let workspace,pause,trackPoll=false,taskReads=0,task=intakeReview;
  const actions=[];
  const loadResult=await load({openWorkspace:(_id,options)=>{workspace=options;return ()=>{};}});
  const ctx={rest:async(path,options)=>{
    if(path.startsWith('/artifacts'))return documentResult();
    if(options){
      actions.push(options.body);
      task={...task,acceptance_results:[{...task.acceptance_results[0],result:'passed',review_token:changedToken},
        task.acceptance_results[1]]};
    }
    if(trackPoll&&!options&&path.startsWith('/tasks/')&&++taskReads===2){
      const old=task;
      return new Promise(resolve=>{pause=()=>resolve(old);});
    }
    return task;
  }};
  const {tree}=await inlineContent(loadResult,task,ctx);
  await openDocument(tree);
  const view=loadResult.mountElement(workspace.render());
  view.render();await view.flush();
  // Poll the two mounted widgets in order, delaying only the second GET (the document refresh).
  trackPoll=true;
  const polling=view.poll();await view.flush();assert.equal(typeof pause,'function');
  const sign=findButton(view.render(),'確認簽核').props.onClick;
  await sign();
  assert.match(content(view.render()),/已簽核/);
  pause();await polling;
  assert.match(content(view.render()),/已簽核/);
  assert.equal(findButton(view.render(),'確認簽核'),undefined);
  assert.equal(actions.length,1);
});

test('closing the host tab while feedback is recording does not launch the revision after close',async()=>{
  let workspace,complete,task=intakeReview;
  const actions=[];
  const loadResult=await load({openWorkspace:(_id,options)=>{workspace=options;return ()=>options.onClose();}});
  const ctx={rest:async(path,options)=>{
    if(path.startsWith('/artifacts'))return documentResult();
    if(options){
      const body=options.body;actions.push(body);
      if(body.action==='manual_review'){
        task={...task,acceptance_results:[{...task.acceptance_results[0],result:'changes_requested',review_token:changedToken,
          evidence:{id:'returned',submitted_token:letterToken,comment:body.comment}},task.acceptance_results[1]]};
        return new Promise(resolve=>{complete=()=>resolve(task);});
      }
    }
    return task;
  }};
  const {tree}=await inlineContent(loadResult,task,ctx);
  await openDocument(tree);
  const view=loadResult.mountElement(workspace.render());
  view.render();await view.flush();
  findButton(view.render(),'退回修改').props.onClick();
  nodes(view.render()).find(node=>node.type==='textarea').props.onChange({target:{value:'請補上日期。'}});
  const sending=findButton(view.render(),'送出修改意見').props.onClick();
  await view.flush();
  workspace.onClose();complete();await sending;
  assert.equal(actions.length,1);
  await openDocument(tree);
  const reopened=loadResult.mountElement(workspace.render());
  reopened.render();await reopened.flush();
  assert.ok(findButton(reopened.render(),'繼續修改'));
});

test('a document shows Diff only when its own revision returned nonempty changes',async()=>{
  for(const [task,round_diff] of [
    [{...intakeReview,document_revision:undefined},'+out-of-scope text'],
    [{...intakeReview,document_revision:{path:'steps.md'}},'+other document'],
    [intakeReview,''],
    [intakeReview,'  \n']
  ]){
    const loadResult=await load();
    const review=await inlineContent(loadResult,task,{rest:async path=>path.startsWith('/artifacts')?
      {...documentResult(),round_diff}:task});
    await openDocument(review.tree);
    const view=loadResult.mountElement(nodes(review.flow.render()).find(node=>node.type?.name==='DocumentReview'));
    view.render();await view.flush();
    const tree=view.render();
    assert.match(content(tree),/文件內文/);
    assert.equal(findButton(tree,'Diff'),undefined);
    assert.equal(findButton(tree,'文件'),undefined);
  }
});

test('two carried documents display their own original version and receipt in the main workspace',async()=>{
  const manifest={path:'appendix.md',label:'補充文件'};
  const criterion={id:'appendix',type:'manual_review',artifact_paths:[manifest.path],expected:'附上補充資料'};
  const third={...intakeArtifacts[1],...manifest,sha256:'7'.repeat(64),carried_from_version:1};
  const task={...intakeReview,artifacts:[...intakeArtifacts,third],
    locked_spec:{...intakeSpec,artifacts:[...intakeSpec.artifacts,manifest],acceptance:[...intakeSpec.acceptance,criterion]},
    acceptance_results:[intakeReview.acceptance_results[0],
      {...intakeReview.acceptance_results[1],carried_from_version:1},
      {...criterion,review_token:'6'.repeat(64),result:'passed',evidence:{approval_version:1}}]};
  let workspace;
  const loadResult=await load({openWorkspace:(_id,options)=>{workspace=options;return ()=>options.onClose();}});
  const {tree}=await inlineContent(loadResult,task,{rest:async path=>{
    if(!path.startsWith('/artifacts'))return task;
    if(path.includes('path=steps.md'))return {...documentResult(intakeArtifacts[1]),carried_from_version:1};
    return {...documentResult(third),carried_from_version:undefined};
  }});
  for(const label of ['核對清單','補充文件']){
    await openDocument(tree,label);
    const view=loadResult.mountElement(workspace.render());
    view.render();await view.flush();
    const preview=view.render();
    assert.match(content(preview),/第 1 版 · 沿用第 1 版簽核/);
    assert.equal(findButton(preview,'Diff'),undefined);
    assert.equal(findButton(preview,'確認簽核'),undefined);
    findButton(preview,'返回對話').props.onClick();
  }
});


test('a narrow chat keeps the draft card fluid and announces the planned count from the manifest',async()=>{
  const loadResult=await load({viewport:{width:375,height:812,narrow:true},touch:true});
  const draft={...intakeDraft,spec:{...intakeSpec,artifacts:[...intakeSpec.artifacts,{path:'appendix.md',label:'補充文件'}]}};
  const {tree}=await inlineContent(loadResult,draft);
  assert.equal(tree.props.style.width,'100%');
  assert.equal(tree.props.style.maxWidth,'48rem');
  assert.equal(tree.props.style.boxSizing,'border-box');
  assert.match(content(tree),/預計交付 3 份文件.*補充文件/s);
});


test('static document tables render with local readable styling before the raw HTML disclosure',async()=>{
  const artifact={...intakeArtifacts[0],media_type:'text/html'};
  const task={...intakeReview,artifacts:[artifact,intakeArtifacts[1]]};
  const source='<table style="color:red"><thead><tr><th>項目</th></tr></thead><tbody><tr><td onclick="alert(1)">剩餘期數待填</td></tr></tbody></table>';
  const element=(localName,...childNodes)=>({nodeType:1,localName,childNodes,style:{color:'red'},onclick:'alert(1)'});
  const textNode=textContent=>({nodeType:3,textContent});
  const table=element('table',element('thead',element('tr',element('th',textNode('項目')))),
    element('tbody',element('tr',element('td',textNode('剩餘期數待填')))));
  const document={createElement:tag=>{
    assert.equal(tag,'template');
    return {set innerHTML(value){assert.equal(value,source);},content:{childNodes:[table]}};
  }};
  const loadResult=await load({document});
  const review=await inlineContent(loadResult,task,{rest:async path=>path.startsWith('/artifacts')?
    {...documentResult(artifact),content:source}:task});
  await openDocument(review.tree);
  const view=loadResult.mountElement(nodes(review.flow.render()).find(node=>node.type?.name==='DocumentReview'));
  view.render();await view.flush();
  const previewNodes=nodes(view.render());
  const node=tag=>previewNodes.find(entry=>entry.type===tag);
  assert.equal(node('table').props.style.borderCollapse,'collapse');
  assert.equal(node('th').props.style.textAlign,'start');
  assert.equal(node('td').props.style.padding,'8px 12px');
  assert.equal(node('td').props.onClick,undefined);
  assert.equal(node('table').props.style.color,undefined);
  assert.ok(previewNodes.indexOf(node('table'))<previewNodes.indexOf(node('details')));
  assert.match(content(node('details')),/查看完整 HTML 原文/);
});


test('Markdown document preview uses the host GFM renderer in a static, inert document surface',async()=>{
  function HostMarkdown(){}
  const source=['# 費用估算', '', '| 方案 | 自付金額 |', '| :--- | ---: |',
    '| **轉讓** | `300` 元 |', '| 解約 | 待確認 |'].join('\n');
  const artifact={...intakeArtifacts[0],media_type:'text/markdown'};
  const task={...intakeReview,artifacts:[artifact,intakeArtifacts[1]]};
  const loadResult=await load({streamdown:HostMarkdown});
  const review=await inlineContent(loadResult,task,{rest:async path=>path.startsWith('/artifacts')?
    {...documentResult(artifact),content:source}:task});
  await openDocument(review.tree);
  const view=loadResult.mountElement(nodes(review.flow.render()).find(node=>node.type?.name==='DocumentReview'));
  view.render();await view.flush();
  const markdown=nodes(view.render()).find(node=>node.type===HostMarkdown);
  assert.ok(markdown,'the document preview should use the host GFM renderer');
  assert.equal(markdown.props.children[0],source);
  assert.equal(markdown.props.mode,'static');
  assert.equal(markdown.props.controls,false);
  assert.equal(markdown.props.rehypePlugins.length,0);
  const {table,th,td,a,img}=markdown.props.components;
  const header=th({style:{textAlign:'right'},children:'自付金額'});
  assert.equal(header.props.scope,'col');
  assert.equal(header.props.style.textAlign,'right');
  assert.equal(td({align:'center',children:'方案'}).props.style.textAlign,'center');
  const frame=table({children:header});
  assert.equal(frame.props.tabIndex,0);
  assert.equal(frame.props.style.overflowX,'auto');
  assert.equal(frame.props.children[0].type,'table');
  const link=a({href:'https://example.test',children:'來源'});
  assert.equal(link.type,'span');
  assert.equal(link.props.href,undefined);
  const image=img({src:'https://example.test/image.png',alt:'圖例'});
  assert.equal(image.type,'span');
  assert.equal(image.props.src,undefined);
});

test('gateway read queue coalesces a delayed read and backs off before replay',async()=>{
  const {api}=await load();
  const waits=[],paths=[];
  const ctx={rest:async path=>{
    paths.push(path);
    if(paths.length<3)throw Object.assign(new Error('unavailable'),{status:503});
    return {count:1};
  }};
  const request=api.gatewayReads(ctx,async delay=>{waits.push(delay);});
  const [first,second]=await Promise.all([request('/case-notifications'),request('/case-notifications')]);
  assert.equal(first.count,1);assert.equal(first,second);assert.equal(paths.length,3);
  assert.equal(waits.length,2);assert.ok(waits[1]>waits[0]);
});

test('gateway queue handles a browser transport failure without replaying mutations',async()=>{
  const {api}=await load();let calls=0;
  const error=Object.assign(new Error('Failed to fetch'),{name:'TypeError'});
  const request=api.gatewayReads({rest:async()=>{if(++calls===1)throw error;return true;}},async()=>{});
  assert.equal(await request('/tasks'),true);
  for(const method of ['POST','PUT','PATCH','DELETE']){
    let count=0;
    const write=api.gatewayReads({rest:async()=>{count++;throw error;}},async()=>{});
    await assert.rejects(write('/action',{method,body:{}}));
    assert.equal(count,1);
  }
});

test('gateway reads retain auth and validation errors and stop at the retry bound',async()=>{
  const {api}=await load();
  for(const [err,attempts] of [[new Error('HTTP 401 GMAIL_AUTH_REQUIRED'),1],
    [Object.assign(new Error('forbidden'),{status:403}),1],[new Error('logical conflict'),1],
    [new Error('HTTP 502 BAD_GATEWAY'),3],[new Error('HTTP 504 Gateway Timeout'),3]]){
    let calls=0;
    const read=api.gatewayReads({rest:async()=>{calls++;throw err;}},async()=>{});
    await assert.rejects(read('/overview'),e=>e===err);
    assert.equal(calls,attempts);
  }
});

test('queued read never reaches the newly selected session or profile',async()=>{
  const {api,switchProfile}=await load();let calls=0;
  const read=api.gatewayReads({rest:async()=>{calls++;throw new Error('HTTP 503 unavailable');}},
    async()=>switchProfile('other'));
  await assert.rejects(read('/sessions/first/case'));
  assert.equal(calls,1);
});

test('device notification settings belong to the active profile across chat switches',async()=>{
  const {api,focusSession,switchProfile}=await load({initialSession:null});
  for(const changeProfile of [false,true]){
    let attempts=0;
    const request=api.gatewayReads({rest:async()=>{
      if(++attempts===1)throw new Error('503: busy');
      return 'same device';
    }},async()=>changeProfile?switchProfile('other'):focusSession('next-chat'));
    if(changeProfile)await assert.rejects(request('/case-push'));
    else assert.equal(await request('/case-push'),'same device');
    assert.equal(attempts,changeProfile?1:2);
  }
});

test('a mutation invalidates pending gateway joins and never queues a second send',async()=>{
  const {api}=await load();let resolveOld,reads=0,writes=0;
  const read=api.gatewayReads({rest:async(path,opts)=>{
    if(opts?.method==='POST'){writes++;return true;}
    if(++reads===1)return new Promise(resolve=>{resolveOld=resolve;});
    return 'new';
  }},async()=>{});
  const original=read('/case-notifications');await Promise.resolve();
  await read('/send',{method:'POST'});
  assert.equal(await read('/case-notifications'),'new');
  resolveOld('old');await original;assert.equal(reads,2);assert.equal(writes,1);
});

test('installed browser SDK HTTP format and its own GET timeout use backoff',async()=>{
  const {api}=await load();
  for(const transient of [new Error('503: Service Unavailable'),Object.assign(new Error('The operation was aborted.'),{name:'AbortError'})]){
    let count=0;
    const read=api.gatewayReads({rest:async()=>{if(count++===0)throw transient;return 7;}},async()=>{});
    assert.equal(await read('/case-notifications'),7);assert.equal(count,2);
  }
});

test('a caller-owned abort signal and request headers never join a retry',async()=>{
  const {api}=await load();let attempts=0;
  const read=api.gatewayReads({rest:async()=>{attempts++;throw new Error('503: Busy');}},async()=>{});
  for(const opts of [{signal:{}},{headers:{'if-match':'v2'}}]){
    await assert.rejects(read('/case-notifications',opts));
  }
  assert.equal(attempts,2);
});

test('subscription usage panel queries on click and clears on session switch', async () => {
  const { mountOverview, switchSession } = await load();
  const calls = [];
  const flow = mountOverview({
    rest: async (path, options) => {
      calls.push({ path, method: options?.method });
      return {
        codex: { state: 'ready', checked_at: 1760000000, windows: [{ seconds: 604800, remaining: 0.68, reset_at: 1760100000 }] },
        gemini: { state: 'unknown', checked_at: 1760000000, windows: [] },
      };
    },
  });
  const initial = flow.render();
  assert.equal(calls.length, 0);
  const button = nodes(initial).find((n) => n.type === 'button' && content(n).trim() === '查詢兩家訂閱額度');
  assert.ok(button?.props?.onClick);
  await button.props.onClick();
  assert.deepEqual(calls, [{ path: '/subscriptions/limits', method: 'POST' }]);
  const afterClick = content(flow.render());
  for (const pattern of [/68%/, /Gemini/, /查不到額度/]) assert.match(afterClick, pattern);
  assert.doesNotMatch(afterClick, /(?:^|\D)0(?:\.0+)?%/);
  await switchSession();
  assert.doesNotMatch(content(flow.render()), /68%|查不到額度/);
  assert.equal(calls.length, 1);
});


async function subscriptionForm(rest){
  const {api,mountElement,switchSession}=await load();
  const task={session_id:'chat-a',objective_id:'a'.repeat(32),approval_version:3,candidate_fingerprint:'b'.repeat(64)};
  const flow=mountElement({type:api.SubscriptionReview,props:{ctx:{rest},task}});
  const enter=(type,index,value)=>nodes(flow.render()).filter(n=>n.type===type)[index].props.onChange({target:{value}});
  const click=label=>findButton(flow.render(),label).props.onClick();
  return {flow,switchSession,enter,click};
}
const subscriptionSelection={job:'1'.repeat(32),service:'gemini',model:'gemini-4-neon-high',issued:1,approval:'b'.repeat(64)};

test('manual routing requires a fresh preview of the exact brief and a single explicit confirmation',async()=>{
  const calls=[];
  const {flow,enter,click}=await subscriptionForm(async(path,{body,method})=>{
    calls.push({path,body,method});
    if(path.endsWith('preview'))return {selection:subscriptionSelection,reason:'manual'};
    return {status:'completed'};
  });
  enter('select',0,'test');enter('select',1,'gemini');enter('textarea',0,'write a test');
  await click('預覽分派');
  assert.match(content(flow.render()),/依你指定/);
  const old=findButton(flow.render(),'確認交給 Gemini');
  enter('textarea',0,'write a focused test');
  assert.equal(findButton(flow.render(),'確認交給 Gemini'),undefined);
  await old.props.onClick();
  assert.equal(calls.length,1);
  await click('預覽分派');
  const send=findButton(flow.render(),'確認交給 Gemini').props.onClick;
  await Promise.all([send(),send()]);
  assert.equal(calls.length,3);
  const {path,method,body}=calls[2];
  assert.equal(path,'/subscriptions/send');assert.equal(method,'POST');
  assert.equal(body.spec.prompt,'write a focused test');
  assert.equal(body.spec.requested,'gemini');assert.equal(body.spec.work,'test');
  assert.equal(body.spec.session_id,'chat-a');assert.equal(body.spec.version,3);
  assert.match(content(flow.render()),/已完成/);
});

test('response lost after dispatch only checks its original receipt, even on a later login error',async()=>{
  const calls=[];
  const {flow,enter,click}=await subscriptionForm(async(path,{body})=>{
    calls.push(path);
    if(path.endsWith('preview'))return {selection:subscriptionSelection,reason:'low'};
    if(path.endsWith('send'))throw Error('connection lost');
    assert.equal(body.job,subscriptionSelection.job);assert.equal(body.prompt,undefined);
    if(calls.length===3)throw Object.assign(Error(),{status:401});
    return {status:calls.length===4?'inflight':'unknown'};
  });
  enter('textarea',0,'a small job');
  await click('預覽分派');
  assert.match(content(flow.render()),/10%/);
  await click('確認交給 Gemini');
  assert.match(content(flow.render()),/登入已失效/);
  await click('查詢原工作');
  assert.match(content(flow.render()),/正在等候回覆/);
  await click('查詢原工作');
  assert.match(content(flow.render()),/結果待確認/);
  assert.equal(findButton(flow.render(),'預覽分派'),undefined);
  assert.deepEqual(calls.map(p=>p.split('/').at(-1)),['preview','send','receipt','receipt','receipt']);
});

test('a late subscription selection never leaves its original chat',async()=>{
  let complete;
  const {flow,switchSession,enter,click}=await subscriptionForm(()=>new Promise(resolve=>{complete=resolve;}));
  enter('textarea',0,'public text');
  const request=click('預覽分派');
  switchSession();
  complete({selection:subscriptionSelection,reason:'preferred'});
  await request;
  assert.equal(flow.render(),null);
});

test('subscription ledger separates missing counts from zero reported tokens',async()=>{
  const {mountOverview}=await load();
  const row={worker_requests:1,assignments:0,with_total_tokens:1,total_tokens:0,unconfirmed:0};
  const rows={codex:row,gemini:{...row,assignments:2,worker_requests:0,unconfirmed:1,with_total_tokens:0,total_tokens:null}};
  const total={tokens:{total_tokens:null},requests:0,requests_with_total_tokens:0,worker_requests:0};
  const ledger={subscriptions:{profile:rows,current_session:rows},totals:total,current_session:total,by_task:[],by_date:[]};
  const flow=mountOverview({rest:async()=>({...overviewFixture,ledger})});
  await findButton(flow.render(),'讀取來源與用量').props.onClick();
  assert.match(content(flow.render()),/Codex.*開發請求 1 次.*0 tokens.*Gemini.*協作 2 件.*1 筆待確認.*2 筆未回報 tokens/);
});

test('draft only uses approved goals and expected outcomes, without contacting a service',async()=>{
  const {api,mountElement}=await load();
  const calls=[];
  const task={...baseTask,status:'REVIEW',objective:'打開專案後顯示舊工作',
    diff:'PRIVATE_DIFF',notes:[{text:'PRIVATE_NOTE'}],locked_spec:{acceptance:[{
      steps:'PRIVATE_STEPS',expected:'能看見前次紀錄',command_id:'PRIVATE_COMMAND'}]}};
  const form=props=>mountElement({type:api.SubscriptionReview,props:{ctx:{rest:async(...args)=>calls.push(args)},task:props}});
  const flow=form(task);
  const select=nodes(flow.render()).find(n=>n.type==='select');
  select.props.onChange({target:{value:'test'}});
  findButton(flow.render(),'從本卡起草').props.onClick();
  const draft=nodes(flow.render()).find(n=>n.type==='textarea').props.value;
  assert.match(draft,/離線測試.*打開專案後顯示舊工作.*能看見前次紀錄/s);
  assert.doesNotMatch(draft,/PRIVATE|fixture|app\.py/);
  assert.equal(findButton(flow.render(),'從本卡起草'),undefined);
  for(const objective of ['登入 /private/path','a@b.org','token=private','x'.repeat(3501)]){
    const protectedForm=form({...task,objective});
    findButton(protectedForm.render(),'從本卡起草').props.onClick();
    assert.match(content(protectedForm.render()),/自行撰寫/);
    assert.equal(nodes(protectedForm.render()).find(n=>n.type==='textarea').props.value,'');
  }
  assert.equal(calls.length,0);
});

const teamCard={...baseTask,team_available:true,provider:'hermes-openai-codex',model:'gpt-6.3-astra',
  reasoning_effort:'high',allowed_paths:['app.py','view.py'],read_paths:['test.py'],
  allowed_commands:[{id:'unit',argv:['python3','-B','test.py']}]};
const teamPlan={plan:[{work:'implementation',paths:['app.py'],service:'codex'},
  {work:'implementation',paths:['view.py'],service:'gemini'}],
  confirmation:{services:['codex','gemini'],proof:'opaque'}};
async function mountTeam(rest){
  const {api,mountElement,switchSession}=await load();
  const card=mountElement({type:api.TaskCard,props:{ctx:{rest},task:teamCard}});
  const element=nodes(card.render()).find(node=>node.type===api.TeamDevelopment);
  assert.equal(element.props.enabled,true);
  const flow=mountElement(element);
  return {flow,click:label=>findButton(flow.render(),label).props.onClick(),switchSession};
}

test('team previews both services and sends one version-bound approval, without sending source via the client',async()=>{
  const calls=[];
  const {flow,click}=await mountTeam(async(path,{method,body})=>{
    calls.push([path,method,body]);
    return path.endsWith('/preview')?teamPlan:{status:'RUNNING'};
  });
  assert.equal(calls.length,0);
  assert.equal(findButton(flow.render(),'批准整批開發'),undefined);
  await click('預覽分工');
  assert.match(content(flow.render()),/Codex.*app.py.*Gemini.*view.py.*test.py.*python3 -B test.py/s);
  const approve=findButton(flow.render(),'批准整批開發').props.onClick;
  await Promise.all([approve(),approve()]);
  const scope={session_id:'chat-a',task_id:'fixture',version:2};
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[
    ['/subscriptions/team/preview','POST',{...scope,requested:null}],
    ['/subscriptions/team/approve','POST',{...scope,confirmation:teamPlan.confirmation}]]);
  assert.match(content(flow.render()),/已開始分工/);
  assert.equal(findButton(flow.render(),'批准整批開發'),undefined);
});

test('manual override or a conversation change invalidates the old team confirmation',async()=>{
  const calls=[];
  const {flow,click,switchSession}=await mountTeam(async(path,{body})=>{calls.push(body);return teamPlan;});
  await click('預覽分工');
  const approve=findButton(flow.render(),'批准整批開發').props.onClick;
  nodes(flow.render()).find(n=>n.type==='select').props.onChange({target:{value:'gemini'}});
  await approve();
  assert.equal(calls.length,1);
  await click('預覽分工');
  assert.equal(calls[1].requested,'gemini');
  const second=findButton(flow.render(),'批准整批開發').props.onClick;
  await switchSession();await second();
  assert.equal(calls.length,2);
  assert.equal(flow.render(),null);
});

test('overview polls only projects, opens the exact owner and never approves a task on navigation',async()=>{
  const calls=[],opened=[],entries=[];
  const driver=await load({userAgent:'iPad',initialSession:null,origin:'https://wisp.momonong.me',
    openSession:async id=>{opened.push(id);driver.focusSession(id);}});
  assert.equal(driver.api.default.defaultEnabled,true);
  assert.equal((await load({origin:'https://example.com'})).api.default.defaultEnabled,false);
  const counts={tasks:1,conversations:1,decision:1,completed:0,running:0};
  const item={session_id:'owner',conversation_id:'tip',title:'檢查清單',state:'decision',team_available:true,objective_id:'1'.repeat(32)};
  const rest=async path=>{
    calls.push(path);
    if(path==='/project-progress')return {projects:[{counts,project:'範例',items:[item]}],totals:counts};
    throw Error('Provider offline');
  };
  driver.api.default.register({register:c=>entries.push(c),rest});
  const flow=driver.mountElement(entries.find(c=>c.id==='project-overview').render());
  flow.render();await flow.flush();await flow.poll();await flow.flush();
  const row=nodes(flow.render()).find(n=>n.type==='button'&&content(n).includes('檢查清單'));
  await row.props.onClick();
  assert.deepEqual(opened,['owner']);
  assert.deepEqual(calls,['/project-progress','/subscriptions/limits','/project-progress']);
  const task=nodes(flow.render()).find(n=>n.props?.fromOverview);
  assert.equal(task.props.sessionId,'owner');
  assert.equal(task.props.taskId,item.objective_id);
  // A real Hermes session switch replaces the composer and its React state.
  const remount=()=>driver.mountElement(entries.find(c=>c.id==='project-overview').render());
  const restored=remount();
  restored.render();
  const reopened=restored.render();
  assert.equal(nodes(reopened).find(n=>n.props?.fromOverview).props.taskId,item.objective_id);
  nodes(reopened).find(n=>n.type==='dialog-shell').props.onOpenChange(false);
  const next=remount();
  next.render();
  assert(!nodes(next.render()).some(n=>n.props?.fromOverview));
  driver.switchProfile('separate');
  assert(!nodes(flow.render()).some(n=>n.props?.fromOverview));
  assert(!content(flow.render()).includes('檢查清單'));
  await row.props.onClick();
  assert.deepEqual(opened,['owner']);
});

test('iPad opens the normalized home route but leaves deep links alone',async()=>{
  for(const [hash,shouldOpen] of [['#/',true],['#/capabilities?tab=plugins',false]]){
    const driver=await load({openSession:async()=>{}});
    Object.assign(driver.window.navigator,{platform:'MacIntel',maxTouchPoints:5});
    driver.window.location.hash=hash;
    const entries=[],calls=[];
    driver.api.default.register({register:c=>entries.push(c),rest:async path=>{calls.push(path);}});
    const flow=driver.mountElement(entries.find(c=>c.id==='project-overview').render());
    assert.equal(flow.render().props.open,shouldOpen);
    await flow.flush();
    assert.equal(calls.length,shouldOpen?2:0);
  }
});

test('a rejected stale confirmation requires a new preview before approval',async()=>{
  const {flow,click}=await mountTeam(async path=>{
    if(path.endsWith('/preview'))return teamPlan;
    throw Error('HTTP 409: plan changed');
  });
  await click('預覽分工');
  await click('批准整批開發');
  assert.match(content(flow.render()),/預覽已失效/);
  assert.equal(findButton(flow.render(),'批准整批開發'),undefined);
  assert(findButton(flow.render(),'預覽分工'));
});

test('lost team response cannot resubmit using the same button',async()=>{
  let count=0;
  const {flow,click}=await mountTeam(async path=>{
    if(path.endsWith('/preview'))return teamPlan;
    count++;throw Error('unknown');
  });
  await click('預覽分工');
  const approve=findButton(flow.render(),'批准整批開發').props.onClick;
  await approve();await approve();
  assert.equal(count,1);
  assert.match(content(flow.render()),/勿重送/);
  assert.equal(findButton(flow.render(),'預覽分工'),undefined);
});

test('resuming team cards show only a verified consecutive prefix of received changes',async()=>{
  const {api,mountElement}=await load();
  const render=(parts,state='resuming',status='RUNNING')=>{
    const task={...teamCard,team_available:false,status,team:{state,parts},
      team_summary:'不可信摘要：已收回 5/6 份修改'};
    const card=mountElement({type:api.TaskCard,props:{ctx:{},task}});
    return content(card.render());
  };
  const [first,second]=teamPlan.plan;
  const received={...first,state:'received'};
  const parts=[received,{...second,state:'received'},first,second,first,second];
  assert.match(render([received,{work:'implementation',paths:second.paths,goal:'收據金額'}]),/已收回 1\/2 份修改/);
  const progress=render(parts);
  assert.match(progress,/正在接續原任務，已收回 2\/6 份修改，尚未重新送出模型請求。/);
  assert.doesNotMatch(progress,/不可信摘要|5\/6/);
  for(const invalid of [undefined,{},'任意文字',[],teamPlan.plan,[first,received],
    [received,second,received],[received,null],[received,{}],[received,'任意文字'],
    [received,{...second,paths:'任意文字'}],[received,{...second,state:42}],
    [{...received,results:[null]},second]]){
    const text=render(invalid);
    assert.match(text,/正在核對上次保存的進度，尚未重新送出模型請求。/);
    assert.doesNotMatch(text,/不可信摘要|任意文字|已收回/);
  }
  assert.match(render(parts,'started'),/正在等候主機負載檢查，尚未送出模型請求。/);
  assert.match(render(parts,'running'),/不可信摘要/);
  assert.match(render(parts,'resuming','DONE'),/不可信摘要/);
});

test('team results expose actual assignments and the independent check on the card',async()=>{
  const {api,mountElement}=await load();
  const parts=teamPlan.plan.map(part=>({...part,state:'received'}));
  parts[1].results=[{id:'unit',exit_code:0}];
  const task={...teamCard,team_available:false,status:'REVIEW',team:{state:'verified',parts,fingerprint:'a'.repeat(64)},
    candidate_fingerprint:'a'.repeat(64),team_summary:'兩家協作完成',team_verified:true,changes:teamCard.allowed_paths,diff:''};
  const card=mountElement({type:api.TaskCard,props:{ctx:{},task}});
  assert.match(content(card.render()),/兩家協作完成.*Gemini 啟動 unit.*重跑指定檢查/s);
  task.status='RUNNING';
  assert.doesNotMatch(content(card.render()),/OpenCode 開發中/);
});

test('team card never accepts an incomplete worker receipt or mistakes a queued job for dispatch',async()=>{
  const {api,mountElement}=await load();
  const digest='d'.repeat(64);
  const task={...teamCard,team_available:false,status:'REVIEW',candidate_fingerprint:digest,
    checks:[{id:'unit',version:teamCard.approval_version,exit_code:0,fingerprint:digest}],
    team:{state:'verified',parts:teamPlan.plan,fingerprint:digest},team_verified:false};
  assert.equal(api.canAccept(task),false);
  assert.equal(api.canAccept({...task,team_verified:true}),true);
  task.status='RUNNING';task.team.state='started';
  const card=mountElement({type:api.TaskCard,props:{ctx:{},task}});
  assert.match(content(card.render()),/等待主機執行.*尚未送出模型請求/s);
});

test('one project goal exposes the test-first budget and only one batch approval',async()=>{
  const {api,mountElement}=await load();
  const project_plan={indexed:32,checks:['test.py'],regression:'test_goal.py',max_repairs:2};
  const task={...teamCard,project_plan,limits:{max_seconds:1200,max_requests:5}};
  const calls=[];
  const ctx={rest:async path=>{calls.push(path);return teamPlan;}};
  const card=mountElement({type:api.TaskCard,props:{ctx,task}});
  const screen=card.render();
  assert.equal(findButton(screen,'批准開發'),undefined);
  assert.equal(findButton(screen,'切換協作層級'),undefined);
  const flow=mountElement(nodes(screen).find(n=>n.type===api.TeamDevelopment));
  assert.equal(flow.render().props.open,true);
  assert.match(content(flow.render()),/32.*預留.*2.*修正.*5.*重現問題/s);
  assert.equal(calls.length,0);
  await findButton(flow.render(),'預覽分工').props.onClick();
  assert.match(content(flow.render()),/可分派修改.*20 分鐘/s);
  assert.ok(findButton(flow.render(),'批准整批開發'));
  const done={...task,status:'REVIEW',team_available:false,team_verified:true,
    team_summary:'合併重驗完成',team:{parts:teamPlan.plan,planner:{service:'codex',state:'received'},
      regression:{original_count:3,count:4},baseline_checks:[{exit_code:0}],
      repairs:[{service:'gemini',paths:['view.py'],state:'received'}]}};
  const result=mountElement({type:api.TaskCard,props:{ctx,task:done}});
  assert.match(content(result.render()),/已排定步驟.*新增測試.*3.*4.*次修正.*Gemini.*已收回/s);
  assert.equal(calls.length,1);
});

test('a saved project run continues only from its original card and never on render',async()=>{
  const {api,mountElement}=await load();
  const calls=[],scope=api.currentScope();
  const ctx={rest:async (path,{body})=>{calls.push({path,body});return {status:'RUNNING'};}};
  const task={...teamCard,status:'PROCESS_TERMINATED',team_available:false,team_can_resume:true,
    team:{state:'running',batches:[[0],[1]],parts:[{...teamPlan.plan[0],state:'received'},teamPlan.plan[1]]},
    project_plan:{indexed:20,checks:['test.py']},requests_used:2};
  const act=(t,action)=>api.performAction(ctx,scope,t,action);
  const render=t=>mountElement({type:api.TaskCard,props:{ctx,task:t,act}}).render();
  const screen=render(task);
  assert.match(content(screen),/已完成 1 \/ 2 批/);
  const button=findButton(screen,'接續剩餘工作');
  assert.ok(button);
  assert.equal(findButton(render({...task,team_can_resume:false}),'接續剩餘工作'),undefined);
  assert.equal(findButton(render({...task,status:'TERMINATION_UNKNOWN'}),'接續剩餘工作'),undefined);
  assert.equal(calls.length,0);
  await button.props.onClick();
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[{path:'/subscriptions/team/resume',
    body:{session_id:'chat-a',task_id:'fixture',version:2}}]);
  await assert.rejects(act({...task,session_id:'other'},'resume_team'),/對話/);
  assert.equal(calls.length,1);
});
