import { createElement as h, useEffect, useRef, useState } from 'react';
import * as hermesSdk from '@hermes/plugin-sdk';

const {host,useValue,Button,Textarea,Dialog,DialogContent,DialogTitle,DialogTrigger,
  gatewayActivationEpoch,useGatewayActivationEpoch,TRANSCRIPT_DIRECTIVE_AREA,Streamdown,
  Popover,PopoverContent,PopoverTrigger}=hermesSdk;

const labels={DRAFT:'草稿・尚未開工',PROPOSED:'等你批准',RUNNING:'OpenCode 開發中',VERIFYING:'離線驗證中',WAITING_APPROVAL:'等待命令批准',REVIEW:'等待你驗收',ACCEPTED:'候選已接受',
  WAITING_CHECKPOINT:'等待階段檢查點決定',
  WAITING_SCOPE_APPROVAL:'等待範圍擴張批准',SCOPE_APPROVED:'擴張已批准・等待接續',SCOPE_RECOVERY_REQUIRED:'候選需要核對',
  REJECTED:'提案已拒絕',FAILED:'執行未通過',CANCEL_REQUESTED:'已要求取消',PROCESS_TERMINATED:'程序已停止',TERMINATION_UNKNOWN:'結果尚未確認'};
const modes={daily:'日常交辦',quick_fix:'動態微調',focused_goal:'小型 Goal',full_goal:'大型 Goal'};
const dailyGoalFields={
  focused_goal:{boundary:'目標與限制',scope:'交付範圍',approach:'處理方式'},
  full_goal:{audience:'目標對象',deliverable:'交付內容',architecture:'處理流程',interface:'驗收方式',milestones:'階段計畫',stop_conditions:'停止條件'}
};
const goalFields={
  focused_goal:{boundary:'問題邊界',scope:'改動範圍',approach:'實作方式'},
  full_goal:{audience:'目標對象',deliverable:'成品樣貌',architecture:'技術架構',interface:'介面契約',milestones:'分階段驗收',stop_conditions:'停止條件'}
};
const box={padding:'14px',borderBottom:'1px solid var(--ui-stroke-secondary)',fontSize:'15px',lineHeight:1.65,minWidth:0};
const muted={color:'var(--ui-text-secondary)'};
const wrap={overflowWrap:'anywhere'};
const actionsRow={display:'flex',gap:'8px',marginTop:'12px',flexWrap:'wrap'};
const touchTarget={minWidth:'44px',minHeight:'44px',maxWidth:'100%',whiteSpace:'normal'};
const scrollArea={minWidth:0,minHeight:0,overflowY:'auto',overflowX:'hidden'};
const taskLayout={display:'flex',flexDirection:'column',height:'100%',minHeight:0,minWidth:0,overflow:'hidden'};
const selectStyle={...touchTarget,width:'100%',background:'var(--ui-bg-secondary)',color:'inherit',
  padding:'8px',border:'1px solid var(--ui-stroke-secondary)'};
const footerStyle={flex:'0 0 auto',minWidth:0,maxHeight:'50%',overflowY:'auto',padding:'8px 12px',
  paddingBlockEnd:'max(12px, env(safe-area-inset-bottom, 0px))',borderTop:'1px solid var(--ui-stroke-secondary)',
  background:'var(--ui-bg-primary)'};
const workflowStyle={color:'var(--ui-text-primary)',fontFamily:'inherit'};
const active=new Set(['RUNNING','WAITING_APPROVAL','VERIFYING','CANCEL_REQUESTED']);

export function objectivePreview(objective){
  const text=objective.replace(/\s+/g,' ').trim();
  return text.length>180?text.slice(0,180)+'…':text;
}
export function canVerify(task){
  const stopped=['FAILED','REVIEW','PROCESS_TERMINATED'].includes(task.status) && !task.completion;
  return task.workspace_mode!=='general' && (stopped||task.verification_upgrade_required===true) && task.process_status==='PROCESS_TERMINATED' &&
    !task.requests.some(r=>['unknown','inflight','reserved'].includes(r.status));
}

export function currentScope(){
  const session=host.state.focusedStoredSessionId.get();
  const profile=host.state.profile.get();
  const owner=host.state.focusedSessionProfile.get();
  const epoch=gatewayActivationEpoch();
  const connection=host.state.connectionId?.get(),ownerConnection=host.state.focusedSessionOwner?.get()?.connectionId;
  return {session,profile,owner,epoch,connection,ownerConnection,
    key:JSON.stringify([session,profile,owner,epoch,connection,ownerConnection])};
}
function responseStatus(error){
  const message = String(error?.message ?? '');
  const prefix = message.match(/^(?:HTTP\s+)?([1-5]\d\d)(?=[:\s]|$)/i);
  return error?.status ?? error?.statusCode ?? (prefix ? Number(prefix[1]) : undefined);
}
function transientReadError(error){
  const message = String(error?.message ?? '');
  const status = responseStatus(error);
  if(status !== undefined){
    if(message.includes('GMAIL_CONFIG_UNAVAILABLE'))return false;
    return [408,429,502,503,504].includes(status);
  }
  if(['TimeoutError','AbortError'].includes(error?.name))return true;
  return /^(?:Failed to fetch|Load failed|fetch failed|NetworkError when attempting to fetch resource\.?|net::ERR_(?:CONNECTION_RESET|CONNECTION_REFUSED|TIMED_OUT|NETWORK_CHANGED))$/i.test(message);
}

// A retry goes to the SDK's current connection. Keep its original scope and
// drop it after any mutation. Document/approval reads always need independent
// snapshots, even when a background poll of the very same path is in flight.
export function gatewayReads(ctx, wait=ms=>new Promise(resolve=>setTimeout(resolve,ms))){
  const pending = new Map();
  let generation = 0;
  function invalidate(){
    generation++;
    pending.clear();
  }
  return async function request(path, options){
    const method = String(options?.method ?? 'GET').toUpperCase();
    if(method !== 'GET'){
      invalidate();
      try { return await ctx.rest(path, options); }
      finally { invalidate(); }
    }
    if(options && Object.keys(options).some(key=>key !== 'method'))return ctx.rest(path, options);
    const share = path === '/case-notifications';
    const scopeKey = share || path === '/case-push' ? caseNoticeScope : () => currentScope().key;
    const scope = scopeKey();
    const revision = generation;
    if(share && pending.has(scope))return pending.get(scope);
    async function read(){
      for(let attempt=0;;attempt++){
        try { return await ctx.rest(path, options); }
        catch(error){
          if(attempt >= 2 || !transientReadError(error))throw error;
          await wait(400 * (2 ** attempt) * (1 + Math.random()/4));
          if(scopeKey() !== scope || revision !== generation)throw error;
        }
      }
    }
    const result = read();
    if(share)pending.set(scope,result);
    try { return await result; }
    finally { if(share && pending.get(scope) === result)pending.delete(scope); }
  };
}
function sameScope(scope){
  return currentScope().key===scope.key && !!scope.session && (scope.profile||'default')===(scope.owner||'default') &&
    (!scope.connection||!scope.ownerConnection||scope.connection===scope.ownerConnection);
}
function useScope(){
  useValue(host.state.focusedStoredSessionId);useValue(host.state.profile);useValue(host.state.focusedSessionProfile);
  if(host.state.connectionId)useValue(host.state.connectionId);
  if(host.state.focusedSessionOwner)useValue(host.state.focusedSessionOwner);
  useGatewayActivationEpoch();
  return currentScope();
}

function rewriteGoalDraft(draft){
  const command=draft.text.match(/^\s*\/goal[ \t]+(draft|daily)(?=\s|$)(?:[ \t]|\r?\n)?/i);
  if(!command)return draft;
  const prefix=command[1].toLowerCase()==='daily'?'Wisp 日常 Goal 草稿（尚未開工）':'Wisp Goal 草稿（尚未開工）';
  return {...draft,text:`${prefix}\n${draft.text.slice(command[0].length)}`};
}

async function composerDraft(ctx,draft){
  const rewritten=rewriteGoalDraft(draft);
  if(rewritten!==draft){
    try{
      if(typeof host.openWorkspace!=='function')host.revealPane?.('wisp-core:workflow');
    }catch{
      console.warn('Wisp 無法展開任務面板。可從原對話開啟「Wisp 任務」查看草稿。');
    }
    return rewritten;
  }
  const scope=currentScope();
  if(!draft.text.trim()||/^\s*\//.test(draft.text)||!sameScope(scope))return draft;
  try{
    // A fresh read also works after reopening a chat with its Wisp pane closed.
    const {tasks}=await ctx.rest(`/tasks?session_id=${encodeURIComponent(scope.session)}`);
    const reviewing=tasks.filter(task=>task.session_id===scope.session&&task.status==='REVIEW'&&(task.mode??'quick_fix')==='quick_fix');
    if(reviewing.length!==1||!sameScope(scope))return draft;
    // The backend matches this input to the actual next Hermes turn.
    await ctx.rest('/review-input',{method:'POST',body:{session_id:scope.session,text:draft.text}});
  }catch{
    // An unavailable review endpoint must not interrupt chat.
  }
  return draft;
}

export async function performAction(ctx,scope,task,action,extra={}){
  if(!sameScope(scope))throw new Error('對話或連線已切換，請回到原對話後操作。');
  if(action==='resume_team'){
    if(task.session_id!==scope.session||!task.team_can_resume)throw new Error('請核對原對話的任務狀態。');
    const body={session_id:scope.session,task_id:task.objective_id,version:task.approval_version};
    try{await ctx.rest('/subscriptions/team/resume',{method:'POST',body});}
    catch(error){
      throw new Error(error?.status===409?'原卡已變更或無法接續，請核對檔案和請求紀錄。':'接續結果待確認，請先查原卡，勿重送。');
    }
    return null; // the existing poll reloads the whole card, including progress and checks
  }
  const result=await ctx.rest('/action',{method:'POST',body:{session_id:scope.session,task_id:task.objective_id,version:task.approval_version,action,...extra}});
  return sameScope(scope)?result:null;
}

const shaPattern=/^[a-f0-9]{64}$/;
const textMedia=new Set(['text/plain','text/markdown','text/html']);

function artifactReady(task,artifact){
  return artifact?.available===true && artifact.version===task.approval_version && shaPattern.test(artifact.sha256??'');
}
function canViewArtifact(task,artifact){
  return ['REVIEW','ACCEPTED'].includes(task.status) && artifactReady(task,artifact);
}
function matchesArtifact(value,artifact){
  return value?.path===artifact.path && value.sha256===artifact.sha256 && value.version===artifact.version &&
    value.media_type===artifact.media_type && typeof value.content==='string' &&
    (textMedia.has(value.media_type)?value.encoding==='utf-8':
      value.media_type==='image/png'&&value.encoding==='base64'&&/^iVBORw0KGgo[A-Za-z0-9+/]*={0,2}$/.test(value.content));
}
function artifactKey(task,artifact){
  return JSON.stringify([task.objective_id,task.approval_version,task.candidate_fingerprint,artifact.path,artifact.sha256]);
}
export async function performArtifactRead(ctx,scope,task,artifact){
  if(!sameScope(scope)||task.session_id!==scope.session||!canViewArtifact(task,artifact))
    throw new Error('ARTIFACT_NOT_FOUND');
  const query=new URLSearchParams({session_id:scope.session,task_id:task.objective_id,version:task.approval_version,
    path:artifact.path,sha256:artifact.sha256});
  let value;
  try{value=await ctx.rest(`/artifacts?${query}`);}
  catch(error){if(!sameScope(scope))return null;throw error;}
  if(!sameScope(scope))return null;
  if(!matchesArtifact(value,artifact))throw new Error('ARTIFACT_CHANGED');
  return value;
}

export function canAccept(task){
  const spec=task.locked_spec;
  const manual=spec?.acceptance?.filter(item=>item.type==='manual_review')??[];
  const results=task.acceptance_results??[];
  const artifacts=task.artifacts??[];
  const rechecked=task.verification?.status==='PASSED'&&task.verification.approval_version===task.approval_version&&
    task.verification.fingerprint===task.candidate_fingerprint;
  return task.status==='REVIEW' && (!task.team||task.team_verified===true||(!task.project_plan&&rechecked)) &&
    (task.allowed_commands.length>0||manual.length>0) &&
    !task.requests.some(r=>['unknown','inflight','reserved'].includes(r.status)) &&
    task.allowed_commands.every(command=>task.checks.some(c=>c.id===command.id && c.version===task.approval_version &&
      c.exit_code===0 && c.fingerprint===task.candidate_fingerprint)) &&
    manual.every(item=>results.some(row=>row.type==='manual_review'&&row.id===item.id&&row.result==='passed'&&shaPattern.test(row.review_token??''))) &&
    [...(spec?.artifacts??[]).map(artifact=>artifact.path),...manual.flatMap(item=>item.artifact_paths??[])]
      .every(path=>artifactReady(task,artifacts.find(artifact=>artifact.path===path)));
}
export function canApply(task,preview){
  return task.status==='ACCEPTED' && task.completion?.source_apply_required!==false &&
    preview?.ready===true && preview.objective_id===task.objective_id &&
    preview.approval_version===task.approval_version && /^[a-f0-9]{64}$/.test(preview.token??'') &&
    !task.requests.some(r=>['unknown','inflight','reserved'].includes(r.status)) &&
    (!task.integration||task.integration.status==='ROLLED_BACK');
}
export function integrationMessage(task){
  if(task.delivery?.result)return task.delivery.result+' '+task.delivery.next_step;
  if(task.integration?.kind==='profile_delivery'&&task.integration.status==='APPLIED')return '已簽核的交付物已保存，可從本卡重新開啟。';
  if(task.completion?.source_apply_required===false)return '交付已接受。';
  const state=task.integration?.status;
  if(state==='APPLIED')return '已套回本機專案。提交、推送與部署狀態需另行核對。';
  if(state==='ROLLED_BACK')return '本次套用已撤回，原檔與權限已恢復。候選和備份仍保留。';
  if(state==='RECOVERY_REQUIRED')return '套用／回復遇到衝突，已保留後來的修改與原檔備份。請先核對衝突檔案。';
  if(['APPLYING','ROLLING_BACK'].includes(state))return '套用／回復尚未確認完成。若程序已中斷，可用備份回復；不會強制覆寫後來的修改。';
  return '候選與驗收已保存，原專案尚未套用。預覽確認後才能套回。';
}
function verifiedCandidate(task){
  return task.verification?.status==='PASSED' && task.verification.approval_version===task.approval_version &&
    task.verification.fingerprint===task.candidate_fingerprint;
}
export function verificationMessage(task){
  const state=task.verification?.status;
  if(verifiedCandidate(task))return '現存候選已通過離線驗證；模型停止紀錄和已用額度保留。';
  if(state==='PASSED')return '保留舊候選的離線驗證紀錄；目前版本須依現有驗收結果判斷。';
  if(state==='RUNNING')return '正在執行已批准的驗收命令；不呼叫模型。';
  if(state==='TERMINATION_UNKNOWN')return '離線驗證程序是否停止尚未確認，已保留紀錄，不會自動重試。';
  return `離線驗證${state==='CANCELLED'?'已取消':'未通過'}。${task.verification?.error??''}`;
}
export function failureMessage(task){
  if(task.error==='REQUEST_LIMIT' && verifiedCandidate(task))return '模型請求上限紀錄保留。現存候選已另行通過離線驗證，可核對 Diff 後驗收；沒有重派模型。';
  if(task.error==='REQUEST_LIMIT')return '這個任務的請求額度已用完，已保留候選 Diff。先核對現有成果；不會自動重置額度或重新派發。';
  if(task.error==='TASK_DEADLINE')return '這個任務的執行時間已到上限。請先核對保留的候選與請求狀態。';
  return task.error??'';
}
function actionFailure(error){
  const code=String(error.message??error).slice(0,1000);
  const hints=[
    ['NOTE_VERSION_CONFLICT','這筆紀錄已被其他視窗更新。請核對刷新後的內容，再決定是否修改。'],
    ['NOTE_ID_CONFLICT','同一保存操作的內容不一致。請先查看已保存紀錄，避免重複新增。'],
    ['NOTE_LIMIT','這個任務已達 32 筆接續紀錄上限；既有紀錄仍保留，不會刪除歷史。'],
    ['EXECUTOR_PLATFORM_NOT_VERIFIED','Wisp 開發與離線驗收目前只支援 Linux。可繼續使用 Hermes 聊天及查看原成果。'],
    ['EXECUTOR_ARCH_NOT_VERIFIED','目前只驗證 Linux x86_64 執行環境，原任務與候選會保留。'],
    ['CHECK_ISOLATION_UNAVAILABLE','請先補齊所列隔離工具，再重新核對前置條件；不會切換為無隔離執行。'],
    ['EXECUTOR_RUNTIME_MISSING','請重新準備 Wisp 固定版執行環境。既有任務和候選保留。'],
    ['PINNED_RUNTIME_REQUIRED','目前執行環境版本不符，請重新準備固定版本。不要直接更新成任意最新版。'],
    ['SOURCE_CHANGED','來源檔案已改變。請先比對來源與候選 Diff，保留現有編輯；不要強制覆蓋。'],
    ['CANDIDATE_SCOPE_CHANGED','候選超出原核准範圍。請先核對候選檔案，不擴張範圍或直接套回。'],
    ['CANDIDATE_MODE_CHANGED','候選檔案權限與套回規則不符。請核對候選的權限，再重新執行離線驗收。'],
    ['CANDIDATE_CHANGED','候選內容已改變。請重新核對 Diff 與驗收結果，不能沿用舊預覽套回。'],
    ['GOAL_PLAYBOOK_','無法核對 Agent Playbook 的版本或原文。請檢查固定快照與偏好設定。'],
    ['GOAL_PREFERENCES_TOO_LONG','偏好內容過長，這次修改尚未儲存。請縮短後再試。'],
    ['GOAL_PREFERENCE_VERSION_CONFLICT','別的視窗已更新這項預設。請核對最新偏好再儲存。'],
    ['GOAL_DELIVERY_VERSION_CONFLICT','交付授權已更新。請核對最新的目標和授權狀態。'],
    ['GOAL_ACTION_TARGET_INVALID','請核對本卡的交付物、HTTPS 預覽位置或分支及部署目標。'],
    ['GOAL_CODEX_REQUIRED','新 Goal 使用 ChatGPT／Codex 訂閱。請在 Hermes 選取這個來源。'],
    ['VERSION_CONFLICT','批准版本已改變。請核對刷新後的任務卡，再決定下一步。'],
    ['GOAL_SPEC_INCOMPLETE','請在原對話補齊規格、工作範圍與驗收清單。'],
    ['UPDATE_EXISTING_DRAFT','這個對話已有草稿。請先在原任務卡定稿，或繼續討論修改。'],
    ['INVALID_ARTIFACT_MANIFEST','請確認交付物標題沒有空白或控制字元。'],
    ['GENERAL_GOAL_UNSAFE_HTML','HTML 交付物含有不支援的內容。請使用靜態文字、清單或表格。'],
    ['CHECKPOINT_CHECKS_REQUIRED','先核對本階段測試結果，再選擇在本階段繼續調整。'],
    ['MANUAL_REVIEWS_REQUIRED','請先完成這個版本的逐項人工驗收。'],
    ['MANUAL_REVIEW_STALE','候選成果已更新。請重新開啟本輪交付物並核對驗收項目。'],
    ['MANUAL_REVIEW_NOT_FOUND','這個版本的驗收項目已變更，請重新核對任務卡。'],
    ['MANUAL_REVISION_NOT_REQUESTED','請先在這個版本的驗收項目標記需要調整。'],
    ['ARTIFACT_REQUIRED','先核對本輪交付物，並補齊不可用的檔案。'],
    ['ARTIFACT_PREVIEW_CHANGED','交付物已更新，請重新開啟目前版本。'],
    ['ARTIFACT_UNAVAILABLE','這個版本的交付物目前無法開啟。'],
    ['ARTIFACT_PATH_NOT_IN_SCOPE','這個檔案目前不在核准的交付物清單內。'],
    ['ARTIFACT_CHANGED','交付物已更新，請重新開啟目前版本。'],
    ['ARTIFACT_NOT_FOUND','這個版本的交付物目前無法開啟。'],
    ['REVISION_SCOPE_CLARIFICATION_REQUIRED','請補充要調整的功能、檔案或測試。需要額度時可寫「增加 4 次模型請求」。'],
    ['PREVIEW_','預覽已過期或內容已改變。請重新預覽並核對，舊批准不會自動重用。'],
    ['REQUEST_LIMIT','本任務模型額度已用完。請核對保留的候選；不會重置額度或自動重派。'],
    ['BUDGET_EXHAUSTED','本任務已達請求或時間上限。請先核對現有候選與收據，不重置額度。'],
    ['TASK_DEADLINE','本任務已達時間上限。請核對現有候選與收據。'],
    ['REQUEST_UNSETTLED','有請求結果尚未確認。請保留原收據並確認狀態，不要重送。'],
    ['OPENAI_API_KEY_REQUIRED','請在這個 Hermes profile 設定 OpenAI API key。這次未發出模型請求。'],
    ['OPENAI_API_BASE_URL_REFUSED','請在這個 Hermes profile 選擇官方 OpenAI API 端點。'],
    ['WORKER_STILL_RUNNING','工作者仍在執行。請等候完成或透過任務卡取消，再核對停止狀態。'],
    ['APPLY_IN_PROGRESS','同一專案正在套用或回復。請先查看該操作的收據。'],
    ['CHECKS_REQUIRED','目前候選尚未通過必要驗收。請先核對驗收命令與結果。']
  ];
  return `${code}。${hints.find(([match])=>code.includes(match))?.[1]??'請先核對任務狀態與收據；若結果尚未確認，不要重複送出。'}`;
}
function control(label,onClick,{primary=false,disabled=false,style,...props}={}){
  return h(Button,{type:'button',variant:primary?'default':'secondary',size:'touch',onClick,disabled,
    style:{...touchTarget,...style},...props},label);
}
function details(title,children,open=false){return h('details',{open,style:{marginTop:'12px'}},h('summary',{style:{cursor:'pointer',fontWeight:600}},title),children);}

function sourceLabel(provider){
  if(provider==='hermes-openai-codex')return 'Hermes 的 ChatGPT／Codex 訂閱';
  if(provider==='hermes-openai-api')return 'OpenAI API';
  if(provider==='agy')return 'Gemini／agy 訂閱';
  return `尚未辨識的來源：${provider??'未指定'}`;
}
function draftSubscriptionControl(task,act,busy){
  const choice=task.subscription_choice;
  return choice?.model&&control(`草稿改用訂閱 · ${choice.model}`,
    ()=>act(task,'select_subscription'),{disabled:busy,key:'select-subscription'});
}

function capabilityMessage(value){
  if(!value)return '尚未取得執行前置檢查結果，請重新整理任務。';
  if(value.ready)return '檔案與版本前置檢查通過';
  return value.issues?.map(issue=>issue.message).join(' ')||'目前無法執行，請重新整理並核對執行環境。';
}

function ledgerCounts(row){
  const tokens=row.tokens.total_tokens;
  const missing=row.requests-row.requests_with_total_tokens;
  const tokenText=tokens===null?'tokens 未回報':`${tokens.toLocaleString()} tokens`;
  return `OpenAI API ${row.openai_api_requests} 次 · 訂閱 ${row.subscription_requests} 次 · ${tokenText}${missing?`（${missing} 筆未回報）`:''}`;
}

function ledgerView(ledger){
  return h('section',{'aria-label':'開發請求帳本',style:{marginTop:'16px'}},
    h('strong',null,'開發請求帳本'),
    h('p',null,`Profile 任務累計 · ${ledgerCounts(ledger.totals)}`),
    h('p',null,`這個對話 · ${ledgerCounts(ledger.current_session)}`),
    h('p',{style:muted},`這個對話有 ${ledger.current_session.worker_requests} 次任務派送。`),
    ledger.totals.legacy_unattributed_slots>0&&h('p',{style:muted},
      `${ledger.totals.legacy_unattributed_slots} 筆舊名額缺少逐筆紀錄，派送狀態未知。`),
    details(`依日期 · ${ledger.date_timezone}`, ledger.by_date.length?
      h('ul',null,...ledger.by_date.map(row=>h('li',{key:row.date??'unknown'},
        h('strong',null,row.date??'日期未知'),h('p',null,ledgerCounts(row))))):
      h('p',{style:muted},'目前沒有已記錄的請求。')),
    details('依這個對話的任務',ledger.by_task.length?
      h('ul',null,...ledger.by_task.map(row=>h('li',{key:row.task_id},
        h('strong',{title:row.task_id},`任務 ${row.task_id.slice(0,12)}`),h('p',null,ledgerCounts(row))))):
      h('p',{style:muted},'這個對話沒有已派送的任務請求。')),
    h('p',{style:muted},'這份帳本只計開發請求。供應商費用及底層傳輸重試未查詢。'));
}

const subscriptionNames={codex:'Codex',gemini:'Gemini'};
const workNames={implementation:'實作',test:'測試',documentation:'文件',review:'檢閱'};
const quotaGrid={display:'grid',gap:'10px',gridTemplateColumns:'repeat(auto-fit,minmax(min(100%,175px),1fr))',
  marginBlock:'10px',alignItems:'start'};
function quotaTime(unix){
  return new Date(unix*1000).toLocaleString('zh-TW',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
}

function remainingText(fraction){
  const pct=fraction*100;
  return pct>0&&pct<0.1?'不足 0.1%':(Math.floor(pct*10+1e-8)/10)+'%';
}

function quotaView(limits,overview=false){
  if(!limits)return null;
  const grid=overview?{...quotaGrid,gap:'12px 26px',gridTemplateColumns:'repeat(auto-fit,minmax(min(100%,144px),1fr))'}:quotaGrid;
  return h('div',{'aria-label':'訂閱剩餘額度',style:grid},...Object.keys(subscriptionNames).filter(id=>limits[id]).map(id=>{
    const row=limits[id],usable=row.state==='ready',windows=Array.isArray(row.windows)?row.windows:[];
    const label=usable?'可用':row.state==='exhausted'?'暫無可用額度':'查不到額度';
    return h('section',{key:id,style:overview?{...wrap,minWidth:0}:{...wrap,minWidth:0,padding:'12px',border:'1px solid var(--ui-stroke-secondary)',borderRadius:'12px'}},
      h('strong',null,subscriptionNames[id]),h('small',{style:muted},' · '+label),
      ...windows.map(win=>{
        const left=remainingText(win.remaining);
        const period=win.seconds===604800?'每週':win.seconds%3600===0?(win.seconds/3600)+' 小時':win.seconds+' 秒';
        return h('div',{key:win.seconds,style:{marginTop:'10px'}},
          h('div',{style:overview?overviewRow:undefined},period+'剩餘 ',h('strong',null,left)),
          h('progress',{value:win.remaining,max:1,'aria-label':subscriptionNames[id]+' '+period+'剩餘額度',
            style:{display:'block',height:'7px',width:'100%',marginBlock:'6px',accentColor:win.remaining<=0.1?'#b27522':overview?'#1d5fbf':'#25856e'}}),
          h('small',{style:muted},quotaTime(win.reset_at)+' 重置'));
      }),
      h('small',{style:{...muted,display:'block',marginTop:'8px'}},quotaTime(row.checked_at)+' 查詢'));
  }));
}

function subscriptionCounts(group){
  const count=group.worker_requests+group.assignments;
  if(!count)return '尚無派送';
  const missing=count-group.with_total_tokens;
  const parts=[];
  if(group.worker_requests)parts.push('開發請求 '+group.worker_requests+' 次');
  if(group.assignments)parts.push('協作 '+group.assignments+' 件');
  if(group.unconfirmed)parts.push(group.unconfirmed+' 筆待確認');
  if(group.total_tokens!=null)parts.push(group.total_tokens.toLocaleString()+' tokens');
  if(missing)parts.push(missing+' 筆未回報 tokens');
  return parts.join(' · ');
}

function subscriptionLedger(rows){
  if(!rows)return null;
  return h('section',{'aria-label':'兩家訂閱的本機紀錄',style:{marginBlock:'14px'}},
    h('strong',null,'Wisp 訂閱用量'),
    ...Object.keys(subscriptionNames).map(id=>h('div',{key:id,style:{marginTop:'10px'}},
      h('b',null,subscriptionNames[id]),
      h('div',null,'這個對話 · '+subscriptionCounts(rows.current_session[id])),
      h('div',{style:muted},'工作區累計 · '+subscriptionCounts(rows.profile[id])))),
    h('p',{style:muted},'開發請求按次計，協作按件計。每件可能有多次底層請求，帳戶額度以各家回報為準。'));
}


export function SourceOverview({ctx}){
  const scope=useScope();
  const [quota,setQuota]=useState(null),reading=useRef(null);
  const live=quota?.key===scope.key?quota:null;
  const lookup=async()=>{
    if(!sameScope(scope)||reading.current===scope.key)return;
    reading.current=scope.key;
    setQuota({key:scope.key,loading:true});
    try{
      const limits=await ctx.rest('/subscriptions/limits',{method:'POST',body:{}});
      if(!limits?.codex||!limits?.gemini)throw Error();
      if(sameScope(scope))setQuota({key:scope.key,limits});
    }catch{
      if(sameScope(scope))setQuota({key:scope.key,failed:true});
    }finally{if(reading.current===scope.key)reading.current=null;}
  };

  const chatUsage=host.state.focusedUsage?useValue(host.state.focusedUsage):null;
  const [data,setData]=useState(null),[pending,setPending]=useState(null),[error,setError]=useState(null);
  const busy=pending?.key===scope.key;
  const read=async()=>{
    if(!sameScope(scope)||busy)return;
    const operation={key:scope.key};setPending(operation);setError(null);
    try{
      const value=await ctx.rest(`/overview?session_id=${encodeURIComponent(scope.session)}`);
      if(sameScope(scope)){
        setData({key:scope.key,value,at:new Date().toLocaleTimeString()});
      }
    }catch(e){if(sameScope(scope))setError({key:scope.key,message:String(e.message??e).slice(0,1000)});}
    finally{setPending(current=>current===operation?null:current);}
  };
  const value=data?.key===scope.key?data.value:null;
  const sources=value?.sources,usage=value?.usage;
  const current=sources?.model_selection?.current;
  if(!sameScope(scope))return h('p',{style:muted},'請先開啟已儲存的對話，再查看來源與用量。');
  return h('section',{'aria-label':'模型來源與用量',style:{...wrap,paddingTop:'8px'}},
    h('p',{style:muted},'模型與聊天用量由 Hermes 提供。Wisp 保存每張任務的派送紀錄。'),
    typeof host.navigate==='function'&&control('開啟 Hermes 模型設定',()=>{
      if(sameScope(scope))host.navigate('/settings?tab=config:model');
    },{variant:'ghost'}),
    h('p',{style:muted},chatUsage&&(Number.isFinite(chatUsage.input)||Number.isFinite(chatUsage.output))
      ?`Hermes 聊天用量 · 輸入 ${chatUsage.input??'未回報'} · 輸出 ${chatUsage.output??'未回報'} tokens`
      :'Hermes 聊天用量 · 尚未回報'),
    h('div',{style:actionsRow},
      control(busy?'讀取中…':value?'重新整理來源與用量':'讀取來源與用量',read,{disabled:busy}),
      control(live?.loading?'查詢中…':live?.limits?'更新訂閱額度':'查詢兩家訂閱額度',lookup,{disabled:!!live?.loading})),
    h('small',{style:muted},'查詢額度會連線到 Codex 與 Gemini，不會送出對話或開發工作。'),
    live?.failed&&h('p',{role:'alert'},'查詢沒有完成，請確認工作區連線。'),
    quotaView(live?.limits),
    subscriptionLedger(value?.ledger?.subscriptions),
    error?.key===scope.key&&h('p',{role:'alert'},`無法更新：${error.message}。若已有數值，仍是上次讀取結果。`),
    value&&h('div',null,
      h('p',{style:muted},`讀取時間：${data.at}`),
      current&&h('p',{'aria-label':'Hermes 模型預設'},
        `${current.label} · ${current.model??sources.hermes_default.model??'未選擇模型'} · ${current.reasoning_effort??'預設推理強度'}`),
      sources.model_selection&&!current&&h('p',{style:muted},'請先在 Hermes 選用官方 OpenAI API 或 ChatGPT／Codex 訂閱來源。'),
      value.ledger&&ledgerView(value.ledger),
      h('strong',null,'來源接點'),
      h('p',null,`Hermes 預設：${sources.hermes_default.provider??'未讀到來源'} / ${sources.hermes_default.model??'未讀到模型'}`),
      h('p',{style:muted},'這是 profile 預設設定；個別聊天可另選模型。開發任務以批准卡上的來源為準。'),
      h('p',null,`開發執行器：${sources.executor}。登入有效性未查驗。`),
      h('p',null,`開發前置條件：${capabilityMessage(sources.capabilities?.development)}`),
      h('p',null,`離線驗收前置條件：${capabilityMessage(sources.capabilities?.verification)}`),
      h('p',{style:muted},'此檢查不啟動程序；核心隔離政策尚未由此檢查實測，執行驗收仍須通過原有隔離。'),
      h('ul',null,...sources.development_sources.map(source=>h('li',{key:source.id},`${source.label}：開發接點已實作`))),
      h('p',null,value.ledger?.subscriptions?'開工前可用「訂閱分工開發」。檢閱時可用「用訂閱協作」徵詢建議。':
        '要交給 agy 的工作，可在對話中請 Wisp 整理成目標文件，再由你下載並交給 agy。'),
      h('p',null,'API Quota Broker 開發接點尚未接通。'),
      h('strong',null,'這個對話的開發用量'),
      h('p',null,`${usage.task_count} 個任務 · 已用 ${usage.requests_used} 次請求名額 · ${usage.dispatch_committed} 次已進入派送階段`),
      h('p',null,`已回應 ${usage.request_states.completed} · 失敗 ${usage.request_states.failed} · 請求未知 ${usage.request_states.unknown} · 處理中 ${usage.request_states.inflight}`),
      h('p',null,`未送出保留 ${usage.request_states.reserved} · 送出前取消 ${usage.request_states.cancelled} · 任務結果未知 ${usage.unknown_tasks}`),
      (usage.unattributed_requests>0||usage.request_states.unrecognized>0)&&h('p',{role:'alert'},`另有 ${usage.unattributed_requests} 個名額缺少逐筆紀錄、${usage.request_states.unrecognized} 筆未辨識狀態；不能視為未使用。`),
      ...usage.by_model.map(row=>h('div',{key:JSON.stringify([row.provider,row.model]),style:{borderTop:'1px solid var(--ui-stroke-secondary)',padding:'8px 0'}},
        h('strong',null,row.model),h('p',{style:muted},sourceLabel(row.provider)),h('p',null,`${row.task_count} 個任務 · ${row.requests_used} 次名額 · ${row.dispatch_committed} 次進入派送`))),
      h('p',{style:muted},'這是本對話 Wisp 工作者的本地紀錄，不是供應商帳戶剩餘額度。保留／取消仍計入原任務上限；已進入派送不代表實際計費。'),
      h('p',{style:muted},'供應商費用未查詢。')));
}

export function TaskNotes({task,act,busy}){
  const [kind,setKind]=useState('todo'),[text,setText]=useState(''),[attempt,setAttempt]=useState(null);
  const notes=task.notes??[];
  const save=async()=>{
    if(busy||!text.trim()||notes.length>=32)return;
    // A retry after a lost response uses the same operation ID and payload.
    // Editing the draft explicitly begins a different save operation.
    const payload=attempt??{note_id:crypto.randomUUID().replaceAll('-',''),note_kind:kind,note_text:text.trim()};
    setAttempt(payload);
    const result=await act(task,'record_note',payload);
    if(result){setText('');setAttempt(null);}
  };
  return h('section',{'aria-label':'決策與待辦紀錄',style:wrap},
    h('p',{style:muted},'保存與這個任務有關的決策、未完成事項，供原對話或已開啟分享的同專案接續。這不會執行新工作，也不代表任務通過驗收。'),
    notes.length===0&&h('p',null,'尚無接續紀錄。'),
    ...notes.map(note=>h('article',{key:note.id,style:{borderTop:'1px solid var(--ui-stroke-secondary)',padding:'10px 0'}},
      h('strong',null,note.kind==='todo'?`待辦 · ${note.status==='done'?'已完成':'未完成'}`:`決策 · ${note.status==='withdrawn'?'已撤回':'有效紀錄'}`),
      h('p',{style:{whiteSpace:'pre-wrap',margin:'6px 0'}},note.text),
      note.kind==='todo'&&control(note.status==='done'?'重新開啟待辦':'標記完成',()=>act(task,'update_note',{
        note_id:note.id,note_revision:note.revision,note_status:note.status==='done'?'open':'done'}),{disabled:busy}),
      note.kind==='decision'&&note.status==='active'&&control('撤回這筆決策',()=>act(task,'update_note',{
        note_id:note.id,note_revision:note.revision,note_status:'withdrawn'}),{disabled:busy}),
      details('紀錄來源',h('p',{style:muted},`${note.source.channel==='gui'?'GUI 保存':'委託操作者保存'} · ${new Date(note.created_at*1000).toLocaleString()} · 原批准版本 ${note.source.approval_version} · 紀錄修訂 ${note.revision} · 對話 ${note.source.session_id} · 任務 ${note.source.objective_id}`)))),
    h('label',{style:{display:'block',marginTop:'10px'}},'紀錄類型 ',h('select',{value:kind,disabled:busy,onChange:e=>{setKind(e.target.value);setAttempt(null);},
      style:{background:'var(--ui-bg-secondary)',color:'inherit',padding:'8px',border:'1px solid var(--ui-stroke-secondary)'}},
      h('option',{value:'todo'},'待辦事項'),h('option',{value:'decision'},'決策紀錄'))),
    h('label',{style:{display:'block',marginTop:'8px'}},'紀錄內容',h(Textarea,{value:text,disabled:busy,maxLength:1000,rows:3,
      onChange:e=>{setText(e.target.value);setAttempt(null);},style:{width:'100%',margin:'6px 0'}})),
    h('p',{style:muted},`每筆最多 1000 字；本任務 ${notes.length} / 32 筆。舊紀錄保留，不自動套用為個人偏好。`),
    control('保存這筆紀錄',save,{disabled:busy||!text.trim()||notes.length>=32}));
}

function fileList(files){
  return h('ul',null,...files.map(name=>h('li',{key:name},h('code',{style:{...wrap,whiteSpace:'pre-wrap'}},name))));
}

function scopeColumn(title,{read_paths=[],allowed_paths=[],allowed_commands=[]},limit){
  const paths=(label,files)=>h('div',null,h('strong',null,label),
    files.length?fileList(files):h('p',{style:muted},'無'));
  return h('section',{'aria-label':title,style:{minWidth:0,...wrap}},
    h('h4',{style:{margin:'0 0 8px'}},title),
    paths('可讀取的檔案',read_paths),paths('可修改的檔案',allowed_paths),
    h('strong',null,'驗收指令'),
    allowed_commands.length?h('ul',null,...allowed_commands.map(({id,argv})=>
      h('li',{key:id},h('span',{style:muted},id),' ',h('code',{style:{whiteSpace:'pre-wrap'}},JSON.stringify(argv))))):h('p',{style:muted},'無'),
    h('p',null,limit));
}

function scopeComparison({original,added,reason,feedback}){
  return h('div',null,
    h('div',{style:{display:'grid',gridTemplateColumns:'repeat(auto-fit, minmax(min(100%, 205px), 1fr))',gap:'12px'}},
      scopeColumn('原核准範圍',original,`模型請求上限 ${original.max_requests} 次`),
      scopeColumn('本輪新增項目',added,`增加 ${added.additional_requests??0} 次模型請求 · 批准後上限 ${original.max_requests+(added.additional_requests??0)} 次`)),
    h('strong',null,'新增原因'),h('p',{style:{...wrap,whiteSpace:'pre-wrap',marginTop:0}},reason),
    feedback&&details('這次追修的回饋',h('p',{style:{...wrap,whiteSpace:'pre-wrap'}},feedback)));
}

function scopeDecisionLabel(record){
  return `Round ${record.round} · ${record.status==='approved'?'已批准':'已拒絕'}`;
}

function scopeDecisionDetails(record){
  const actor={human:'GUI 操作','delegated-operator':'委託操作者'}[record.actor]??record.actor;
  return h('div',null,
    h('p',{style:muted},[actor,record.decided_at&&new Date(record.decided_at*1000).toLocaleString()].filter(Boolean).join(' · ')),
    scopeComparison(record));
}

function checkOutput(check){
  const output=[check.stdout,check.stderr,check.code].filter(Boolean).join('\n');
  return h('pre',{style:{whiteSpace:'pre-wrap',...wrap,maxHeight:'180px',overflow:'auto',
    background:'var(--ui-bg-quaternary)',color:'var(--ui-text-primary)'}},output||'（無輸出）');
}

function checkDetails(checks,open){
  if(!checks.length)return h('p',{style:muted},'尚無測試結果。');
  return details('自動化測試',h('div',null,...checks.map(check=>h('div',{key:check.id,style:{padding:'8px 0'}},
    h('strong',null,`${check.id}：${check.exit_code===0?'通過':'未通過'}（exit ${check.exit_code??'未知'}）`),checkOutput(check)))),open);
}

function patchPreview(diff,docked=false){
  return h('pre',{style:{whiteSpace:docked?'pre-wrap':'pre',overflowWrap:docked?'anywhere':undefined,
    overflow:docked?'visible':'auto',maxHeight:docked?undefined:'360px',fontSize:'12px',
    background:'var(--ui-bg-quaternary)',padding:'10px'}},diff);
}

function roundDetails(record,open,feedback=record.feedback,docked=false,general=false){
  const {changes=[],checks=[],diff,round,round_diff,round_changes=[]}=record;
  const hasRoundDiff=round>1&&typeof round_diff==='string';
  return h('div',null,
    record.native_session&&h('p',{style:{...muted,...wrap}},`OpenCode session ${record.native_session}`),
    feedback&&h('p',{style:{...wrap,whiteSpace:'pre-wrap'}},'本輪回饋',h('br'),feedback),
    hasRoundDiff&&details(general?'本次修訂前後差異':`Round ${round} 新增修改 Diff`,h('div',null,
      round_changes.length>0&&fileList(round_changes),
      round_diff?patchPreview(round_diff,docked):h('p',{style:muted},'本輪沒有檔案變更。')),open),
    h('strong',null,general?`文件修改（${changes.length}）`:`${hasRoundDiff?'累計':''}修改檔案（${changes.length}）`),
    changes.length>0?fileList(changes):h('p',{style:muted},'沒有檔案變更。'),
    diff&&details(general?'累計文件差異':hasRoundDiff?'累計候選 Diff':docked?'候選 Diff（Unified）':'候選 Diff',
      patchPreview(diff,docked),open&&!hasRoundDiff),
    !general&&checkDetails(checks,open));
}

function markdownInline(text){
  return text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/g).map((part,index)=>{
    if(part.startsWith('**')&&part.endsWith('**')&&part.length>4)return h('strong',{key:index},part.slice(2,-2));
    if(part.startsWith('`')&&part.endsWith('`')&&part.length>2)return h('code',{key:index},part.slice(1,-1));
    return part;
  });
}

function legacyMarkdownPreview(content){
  return content.split(/\r?\n\s*\r?\n/).map((block,index)=>{
    const heading=block.match(/^#{1,6}\s+([^\n]+)(?:\r?\n([\s\S]+))?$/);
    if(heading)return h('div',{key:index},h('h3',null,...markdownInline(heading[1])),heading[2]&&h('p',null,...markdownInline(heading[2])));
    const lines=block.split(/\r?\n/);
    if(lines.every(line=>/^[-*+]\s/.test(line)))
      return h('ul',{key:index},...lines.map((line,i)=>h('li',{key:i},...markdownInline(line.slice(2)))));
    if(block.startsWith('```')&&block.endsWith('```'))
      return h('pre',{key:index,style:{whiteSpace:'pre-wrap'}},lines.slice(1,-1).join('\n'));
    return h('p',{key:index},...markdownInline(block));
  });
}

const markdownTableCss=`
  .wisp-document-markdown .wisp-markdown-table {
    margin-block: 12px;
    border: 1px solid var(--ui-stroke-secondary);
    border-radius: 6px;
  }
  .wisp-document-markdown table {
    width: 100%;
    border-collapse: collapse;
    line-height: 1.55;
    font-variant-numeric: tabular-nums;
  }
  .wisp-document-markdown :is(th, td) {
    box-sizing: border-box;
    min-inline-size: 7rem;
    padding: 8px 12px;
    border-block-end: 1px solid var(--ui-stroke-secondary);
    vertical-align: top;
    overflow-wrap: anywhere;
    text-align: start;
  }
  .wisp-document-markdown thead { background: var(--ui-bg-quaternary); }
  .wisp-document-markdown th { font-weight: 600; }
  .wisp-document-markdown tbody tr:nth-child(even) {
    background: color-mix(in srgb, var(--ui-bg-quaternary) 55%, transparent);
  }
  .wisp-document-markdown tbody tr:last-child td { border-block-end: 0; }
`;

const markdownPreviewComponents={
  table:({children})=>h('div',{className:'wisp-markdown-table',role:'region',tabIndex:0,'aria-label':'文件表格',
    style:{overflowX:'auto',maxWidth:'100%'}},h('table',null,children)),
  th:({align,style,children})=>h('th',{scope:'col',style:{textAlign:style?.textAlign??align}},children),
  td:({align,style,children})=>h('td',{style:{textAlign:style?.textAlign??align}},children),
  strong:({children})=>h('strong',null,children),
  a:({children})=>h('span',null,children),
  img:({alt})=>h('span',null,alt)
};

const noRawHtmlPlugins=[];
function markdownArtifact(content){
  if(!Streamdown)return h('div',{style:{whiteSpace:'pre-wrap'}},legacyMarkdownPreview(content));
  // The host supplies CommonMark and GFM. Keep raw HTML as text by omitting its HTML parser.
  return h('div',{className:'wisp-document-markdown',style:{minWidth:0,maxWidth:'100%'}},
    h('style',null,markdownTableCss),
    h(Streamdown,{mode:'static',controls:false,lineNumbers:false,rehypePlugins:noRawHtmlPlugins,
      components:markdownPreviewComponents},content));
}

const htmlElements=new Set(['article','section','div','p','span','br','blockquote','h1','h2','h3','h4','h5','h6',
  'strong','b','em','i','pre','code','ul','ol','li','dl','dt','dd','table','caption','thead','tbody','tfoot','tr','th','td','hr']);
const hiddenHtml=new Set(['script','noscript','style','template','iframe','embed','object','svg','math']);
const previewCellStyle={padding:'8px 12px',verticalAlign:'top',textAlign:'start',
  borderBottom:'1px solid var(--ui-stroke-secondary)'};
const htmlPreviewStyles={
  table:{width:'100%',borderCollapse:'collapse',marginBlock:'12px',lineHeight:1.55},
  caption:{textAlign:'start',fontWeight:600,paddingBlockEnd:'8px'},
  th:{...previewCellStyle,background:'var(--ui-bg-quaternary)',fontWeight:600},
  td:previewCellStyle
};

function staticHtmlPreview(content){
  const template=document.createElement('template');
  // Template contents are inert. Build an all-new tree without source attributes or URLs.
  template.innerHTML=content;
  let remaining=1500;
  let truncated=false;
  const children=(parent,depth,prefix='')=>{
    if(!parent.childNodes.length)return [];
    if(depth>32||remaining<=0){truncated=true;return [];}
    if(parent.childNodes.length>remaining)truncated=true;
    return Array.from(parent.childNodes).slice(0,remaining).flatMap((node,index)=>{
      if(--remaining<0){truncated=true;return [];}
      if(node.nodeType===3)return [node.textContent];
      if(node.nodeType!==1||hiddenHtml.has(node.localName))return [];
      const key=`${prefix}${index}`;
      const nested=children(node,depth+1,`${key}/`);
      return htmlElements.has(node.localName)?[h(node.localName,{key,style:htmlPreviewStyles[node.localName]},...nested)]:nested;
    });
  };
  const preview=children(template.content,0);
  return h('div',null,...preview,truncated&&h('p',{role:'status'},'靜態預覽只顯示前段內容。'),
    details('查看完整 HTML 原文',h('pre',{style:{whiteSpace:'pre-wrap',...wrap}},content)));
}

function artifactContent(value,label){
  if(value.media_type==='image/png')return h('img',{src:`data:image/png;base64,${value.content}`,alt:label,
    style:{maxWidth:'100%',maxHeight:'420px',objectFit:'contain'}});
  if(value.media_type==='text/markdown')return markdownArtifact(value.content);
  if(value.media_type==='text/html'){
    try{return staticHtmlPreview(value.content);}
    catch{/* If the host prevents inert template parsing, show the source as text. */}
  }
  return h('pre',{style:{whiteSpace:'pre-wrap',...wrap}},value.content);
}

function goalSpecification(task,fields,renderManual,renderArtifact){
  const general=task.workspace_mode==='general';
  const spec=task.locked_spec??task.spec;
  if(!spec)return null;
  const locked=!!task.locked_spec;
  const acceptance=spec.acceptance??[];
  const manualPaths=new Set(acceptance.filter(item=>item.type==='manual_review').flatMap(item=>item.artifact_paths??[]));
  const additionalArtifacts=(spec.artifacts??[]).filter(artifact=>!manualPaths.has(artifact.path));
  return h('section',{'aria-label':locked?'已鎖定規格':'規格摘要',style:{...wrap,marginTop:'12px'}},
    h('strong',null,locked?'已鎖定規格':'規格摘要'),
    h('dl',null,...Object.entries(fields).map(([key,label])=>h('div',{key},
      h('dt',{style:{fontWeight:600}},label),
      h('dd',{style:{margin:'0 0 6px',whiteSpace:'pre-wrap'}},spec.fields?.[key]||'待釐清')))),
    spec.stages?.length>0&&h('section',{'aria-label':'階段計畫'},
      h('strong',null,locked?'已核准的階段計畫':'階段計畫'),
      h('ol',{style:{paddingInlineStart:'20px'}},...spec.stages.map((stage,index)=>{
        const commands=stage.command_ids??[];
        const paths=stage.allowed_paths??[];
        return h('li',{key:index},details(stage.title,h('div',null,
          h('p',{style:{whiteSpace:'pre-wrap'}},stage.instruction),
          h('strong',null,general?'本階段可製作的交付物':'本階段可修改的檔案'),
          paths.length?fileList(general?paths.map(path=>spec.artifacts?.find(item=>item.path===path)?.label??path):paths):
            h('p',{style:muted},'無'),
          !general&&h('div',null,h('strong',null,'本階段測試'),
            commands.length?h('ul',null,...commands.map(id=>{
              const command=task.allowed_commands.find(row=>row.id===id);
              return h('li',{key:id},h('code',{style:{whiteSpace:'pre-wrap'}},command?JSON.stringify(command.argv):id));
            })):h('p',{style:muted},'無'))),!locked||task.stage_index===index));
      }))),
    additionalArtifacts.length>0&&h('section',{'aria-label':'交付物'},h('strong',null,'交付物'),
      ...additionalArtifacts.map(artifact=>renderArtifact(artifact.path,'delivery'))),
    h('strong',null,locked?'定稿驗收清單':'驗收清單'),
    acceptance.length===0&&h('p',{style:muted},'請在原對話補充驗收項目。'),
    h('ol',{style:{paddingInlineStart:'20px'}},...acceptance.map((item,index)=>{
      if(item.type==='manual_review'){
        const result=locked?task.acceptance_results?.find(row=>row.type==='manual_review'&&row.id===item.id):null;
        return h('li',{key:item.id,style:{marginBottom:'12px'}},renderManual(item,result));
      }
      const result=locked?task.acceptance_results?.find(row=>row.command_id===item.command_id):null;
      const argv=result?.argv??task.allowed_commands.find(command=>command.id===item.command_id)?.argv;
      const evidence=result?.evidence;
      const test=h('div',null,h('strong',null,'驗證測試'),h('p',null,h('code',null,argv?JSON.stringify(argv):item.command_id||'待釐清')),
        evidence&&h('div',null,h('p',null,`退出碼 ${evidence.exit_code??'未知'}`),checkOutput(evidence)));
      const itemDetails=h('div',{style:{whiteSpace:'pre-wrap'}},
        h('strong',null,'操作步驟'),h('p',null,item.steps),h('strong',null,'預期結果'),h('p',null,item.expected),test);
      const status={passed:'通過',failed:'未通過',pending:'待驗證'}[result?.result]??'待驗證';
      return h('li',{key:`${item.command_id}-${index}`,style:{marginBottom:'8px'}},
        locked?details(`${status} · ${item.steps}`,itemDetails):itemDetails);
    })));
}

const goalActionFields={
  preview:{label:'私人預覽',fields:{artifact:'交付物',endpoint:'預覽端點'}},
  merge:{label:'合併',fields:{repository:'儲存庫',source:'來源分支',destination:'目的分支'}},
  push:{label:'推送',fields:{repository:'儲存庫',remote:'遠端名稱',destination:'目的分支'}},
  deploy:{label:'正式部署',fields:{host:'主機',service:'服務',release:'發布版本'}}
};
const goalPreferenceScopes={personal:'個人',project:'這個專案'};
const goalPreferenceChoices={suggested:'建議帶入',once:'本次採用',default:'已設為預設'};
const goalChangeSections={objective:'目標',mode:'協作層級',limits:'執行上限',read_paths:'可讀檔案',
  allowed_paths:'可寫檔案',allowed_commands:'可執行的驗收',acceptance:'驗收清單',artifacts:'交付物',
  questions:'待確認問題',stages:'階段計畫',pending_inputs:'待補資料'};
const goalRowStyle={...wrap,borderTop:'1px solid var(--ui-stroke-secondary)',paddingBlock:'8px'};
const goalInputStyle={...selectStyle,boxSizing:'border-box',display:'block',fontSize:'16px',marginTop:'4px'};

function goalQuestions(questions){
  return questions.length>0&&h('div',null,h('strong',null,'待你確認'),
    h('ul',{style:{paddingInlineStart:'18px',marginBlock:'4px 8px'}},...questions.map((question,index)=>
      h('li',{key:index},question.text,' ',h('small',{style:muted},question.blocking?'開工前需確認':'選填')))));
}

function goalPreference(row,{value,scope,edit,save,editable,project,busy}){
  const reference=row.source?.reference;
  const short=row.source?.title==='Agent Playbook'?reference?.replace(/([a-f0-9]{8})[a-f0-9]{32}$/,'$1'):reference;
  const source=[row.source?.title,row.source?.date,short].filter(Boolean).join(' · ');
  const description=h('div',{style:muted,title:reference},[goalPreferenceChoices[row.choice],goalPreferenceScopes[row.scope],source]
    .filter(Boolean).join(' · '));
  return h('div',{key:row.id,style:goalRowStyle},
    h('strong',null,row.label),description,
    editable?h(Textarea,{'aria-label':row.label,value,rows:2,disabled:busy,style:goalInputStyle,
      onChange:event=>edit({text:event.target.value})}):h('p',{style:{margin:'4px 0',whiteSpace:'pre-wrap'}},row.text),
    editable&&h('div',{style:{...actionsRow,alignItems:'end',marginTop:'8px'}},
      control('只改這次',()=>save('once',row.scope),{disabled:busy||!value.trim()}),
      project&&h('label',null,'預設適用範圍',h('select',{'aria-label':`${row.label}的預設範圍`,value:scope,
        disabled:busy,style:goalInputStyle,onChange:event=>edit({scope:event.target.value})},
        ...Object.entries(goalPreferenceScopes).map(([key,label])=>h('option',{key,value:key},label)))),
      control('以後都這樣',()=>save('future',scope),{disabled:busy||!value.trim()})));
}

function goalActionTarget(row,fields){
  return h('dl',{style:{display:'flex',flexWrap:'wrap',gap:'4px 12px',margin:'4px 0'}},
    ...Object.entries(fields).filter(([key])=>row.target[key]).map(([key,label])=>h('div',{key},
      h('dt',{style:muted},label),h('dd',{style:{margin:0}},h('code',null,row.target[key])))));
}

function goalActionPlan(rows,{editable,busy,change,save,discard,dirty,saved,sources}){
  if(!rows.length)return null;
  const complete=rows.every(row=>!row.authorized||Object.values(row.target).every(value=>value.trim()));
  const status=dirty?' · 尚未儲存':saved?` · 已授權 ${saved} 項`:'';
  return details(`交付動作與授權${status}`,h('div',null,
    ...rows.map(row=>{
      const {label,fields}=goalActionFields[row.kind];
      const source=sources[row.kind];
      const history=source&&h('small',{style:muted},[source.title,source.date,source.reference].filter(Boolean).join(' · '));
      if(!editable)return h('div',{key:row.kind,style:goalRowStyle},
        h('strong',null,label),' ',h('small',{style:muted},row.authorized?'已授權':'未授權'),
        goalActionTarget(row,fields),history);
      return h('div',{key:row.kind,role:'group','aria-label':label,style:goalRowStyle},h('strong',null,label),
        history&&h('div',null,history),
        h('div',{style:{display:'grid',gap:'8px',gridTemplateColumns:'repeat(auto-fit, minmax(min(100%, 11rem), 1fr))'}},
          ...Object.entries(fields).map(([key,field])=>h('label',{key,style:{minWidth:0}},field,
            h('input',{type:'text','aria-label':`${label} · ${field}`,value:row.target[key],disabled:busy,
              autoComplete:'off',spellCheck:false,style:goalInputStyle,onChange:event=>{
                const value=event.target.value;
                change(row.kind,current=>({...current,target:{...current.target,[key]:value},authorized:false}));
              }})))),
        h('label',{style:{display:'flex',gap:'8px',alignItems:'center',minHeight:'44px',width:'fit-content'}},
          h('input',{type:'checkbox','aria-label':`授權${label}`,checked:row.authorized,disabled:busy,onChange:event=>{
            const checked=event.target.checked;
            change(row.kind,current=>({...current,authorized:checked}));
          }}),`授權${label}`),
        row.authorized&&goalActionTarget(row,fields));
    }),
    editable&&h('p',{style:{...muted,margin:'4px 0 8px'}},complete?
      '儲存後會記錄本版授權。修改目標後，請重新勾選。':'請填齊已勾選動作的目標，或取消勾選。'),
    editable&&h('div',{style:actionsRow},
      control('儲存交付授權',save,{disabled:busy||!dirty||!complete}),
      dirty&&control('放棄交付授權編輯',discard,{disabled:busy}))));
}

function useGoalAlignment(task,act,busy,scopeKey){
  const [edit,setEdit]=useState(null);
  const latest=useRef(null);
  const alignment=task?.goal_alignment;
  const draftEditable=!!alignment&&task.status==='DRAFT'&&!task.locked_spec;
  const deliveryEditable=draftEditable||alignment?.delivery_editable===true;
  const key=deliveryEditable?JSON.stringify([scopeKey,task.objective_id,task.session_id,task.approval_version,alignment]):null;
  latest.current={key,busy};
  if(!alignment)return {content:null,unsavedActions:false};
  const current=deliveryEditable&&edit?.key===key?edit:null;
  const initialRows=(alignment.actions??[]).filter(row=>Object.hasOwn(goalActionFields,row.kind)).map(row=>({
    kind:row.kind,authorized:row.authorized===true,
    target:Object.fromEntries(Object.keys(goalActionFields[row.kind].fields).map(field=>[field,row.target?.[field]??'']))
  }));
  const goodToEdit=()=>deliveryEditable&&latest.current.key===key&&!latest.current.busy;
  const update=change=>{
    if(goodToEdit())setEdit(previous=>change(previous?.key===key?previous:{key,preferences:{},actions:null}));
  };
  const changeAction=(kind,change)=>update(previous=>({...previous,
    actions:(previous.actions??initialRows).map(row=>row.kind===kind?change(row):row)}));
  const actionRows=current?.actions??initialRows;
  const payload=actionRows.map(row=>({...row,
    target:Object.fromEntries(Object.entries(row.target).map(([key,value])=>[key,value.trim()]))}));
  const dirty=!!current?.actions&&JSON.stringify(payload)!==JSON.stringify(initialRows);
  const saveActions=()=>{
    if(goodToEdit()&&dirty&&payload.every(row=>!row.authorized||Object.values(row.target).every(Boolean)))
      return act(task,'set_goal_actions',{goal_actions:payload,
        ...(!draftEditable?{goal_action_revision:alignment.delivery_revision}: {})});
  };
  const sources=Object.fromEntries((alignment.actions??[]).filter(row=>row.source).map(row=>[row.kind,row.source]));
  const editingPreference=(alignment.preferences??[]).find(row=>{
    const edit=current?.preferences?.[row.id];
    return edit&&((edit.text??row.text)!==row.text||(edit.scope??row.scope)!==row.scope);
  });
  const preferences=(alignment.preferences??[]).map(row=>{
      const preference=Object.hasOwn(current?.preferences??{},row.id)?current.preferences[row.id]:null;
      const value=preference?.text??row.text,scope=task.repo?(preference?.scope??row.scope):'personal';
      return goalPreference(row,{value,scope,editable:draftEditable,project:!!task.repo,
        busy:busy||dirty||(!!editingPreference&&editingPreference.id!==row.id),
        edit:change=>update(previous=>({...previous,preferences:{...previous.preferences,
          [row.id]:{...previous.preferences[row.id],...change}}})),
        save:(mode,requested)=>{
          const text=value.trim();
          if(draftEditable&&goodToEdit()&&text)return act(task,'set_goal_preference',{goal_preference:{
            id:row.id,text,mode,scope:task.repo?requested:'personal'
          }});
        }});
    });
  const changes=alignment.draft_changes;
  const fields=(task.workspace_mode==='general'?dailyGoalFields:goalFields)[task.mode]??{};
  const adjusted=changes&&[...changes.fields.map(key=>fields[key]),...changes.sections.map(key=>goalChangeSections[key])]
    .filter(Boolean);
  const content=h('section',{'aria-label':'目標確認',style:{...wrap,marginBlock:'12px'}},
    goalQuestions(alignment.questions??[]),
    draftEditable&&alignment.preferences_too_long&&h('p',{role:'alert'},'預填偏好總長超過上限，請縮短後再開工。'),
    draftEditable&&adjusted?.length>0&&h('p',{style:muted},`第 ${changes.version} 版已更新 ${adjusted.join('、')}`),
    preferences.length>1?details(`帶入的偏好 · ${preferences.length} 項`,h('div',null,...preferences)):preferences[0],
    editingPreference&&h('div',{style:actionsRow},h('p',{role:'status',style:muted},
      `「${editingPreference.label}」尚未儲存。請選「只改這次」或「以後都這樣」。`),
      control('放棄偏好編輯',()=>update(previous=>({...previous,preferences:{}})),{disabled:busy})),
    goalActionPlan(actionRows,{editable:deliveryEditable,busy:busy||!!editingPreference,change:changeAction,save:saveActions,dirty,
      discard:()=>update(previous=>({...previous,actions:null})),saved:initialRows.filter(row=>row.authorized).length,sources}));
  return {content,unsavedActions:dirty,unsavedPreference:!!editingPreference};
}

const unsavedGoalActionsHint=()=>h('p',{style:muted},'請儲存交付授權，或放棄本次編輯後再繼續。');

function executionTime(task,seconds=task.execution_seconds??task.seconds_used,paused=task.execution_state?.kind==='waiting'){
  if(!Number.isFinite(seconds))return null;
  const display=new Intl.NumberFormat('zh-TW',{maximumFractionDigits:1}).format(seconds);
  const timer=paused?' · 計時暫停':task.execution_state?.kind==='active'?' · 計時中':'';
  return h('p',{style:muted},`有效執行時間 ${display} / ${task.limits.max_seconds} 秒${timer}`);
}

function checkpointEvidence(checkpoint,open,docked,general){
  return h('div',null,
    checkpoint.summary&&h('p',{style:{...wrap,whiteSpace:'pre-wrap'}},checkpoint.summary),
    checkpoint.diff?details(general?'本階段文件差異':'本階段 Diff',patchPreview(checkpoint.diff,docked),open):
      !general&&h('p',{style:muted},'本階段沒有檔案變更。'),
    !general&&checkDetails(checkpoint.checks??[],open));
}

const briefTasks={
  implementation:'請提供可供檢閱的最小實作建議和驗證方式。',
  review:'請找出最可能漏掉的邊界情況，並說明影響和修正方式。',
  test:'請設計離線測試，列出操作、輸入與預期結果。',
  documentation:'請起草簡短操作說明，包含如何確認成功。'
};

function draftAssignment(task,work){
  const goal=task.objective?.trim();
  if(!goal)return '';
  const lines=[goal];
  const criteria=task.locked_spec?.acceptance;
  if(Array.isArray(criteria)){
    for(const entry of criteria){
      const expected=typeof entry?.expected==='string'?entry.expected.trim():'';
      if(expected&&!lines.includes(expected))lines.push(expected);
    }
  }
  const body=lines.join('\n');
  // Do not substitute a partial goal or quietly include a path or code block.
  if(body.length>3500||/[\x00-\x08\x0b-\x1f]|::wisp-|@|```|(?:^|[\s(])(?:\/|[A-Za-z]:\\)|https?:\/\/|(?:password|token|api[_-]?key)\s*[:=]|(?:github_pat_|ghp_|sk-)[\w-]{10,}|PRIVATE KEY|bearer\s+\S/i.test(body))return '';
  return [briefTasks[work],'工作目標',goal,...(lines.length>1?['預期結果',...lines.slice(1).map(line=>'・'+line)]:[])].join('\n');
}


const routingReason={
  manual:'依你指定的服務派送',
  preferred:'依工作類型選擇',
  low:'首選服務剩餘不超過 10%，另一家額度較充足',
  exhausted:'首選服務暫無可用額度',
  unknown:'查不到首選服務的額度'
};
const blockReason={
  public_text_only:'請移除帳號、密碼、識別資料或控制指令，只保留能分享的工作內容。',
  preview_changed:'預覽已失效，請確認登入及內容後重新預覽。',
  quota_changed:'額度已改變，請重新預覽。',
  duplicate:'這張卡已經有相同工作，請查看原本的協作紀錄。',
  pending:'這家服務還有一筆工作待確認，請先查看原本的協作紀錄。'
};
const subscriptionReceiptLabel={
  completed:'已完成。回覆保存在這張卡的協作檢閱。',
  inflight:'正在等候回覆，請勿重送。',
  absent:'尚未查到派送紀錄，請稍後查詢原工作。',
  unknown:'結果待確認，請勿重送。'
};

export function SubscriptionReview({ctx,task}){
  const scope=useScope();
  const [work,setWork]=useState('review'),[requested,setRequested]=useState(''),[prompt,setPrompt]=useState('');
  const [plan,setPlan]=useState(null),[note,setNote]=useState(''),[busy,setBusy]=useState(false);
  const [pending,setPending]=useState(null),lock=useRef(false),approved=useRef(null);
  const current=()=>sameScope(scope)&&scope.session===task.session_id;
  const post=(path,body)=>ctx.rest('/subscriptions/'+path,{method:'POST',body});
  const change=(set,value)=>{
    if(lock.current||!current())return;
    approved.current=null;setPlan(null);setNote('');set(value);
  };
  const fillGoal=()=>{
    if(!current()||lock.current||prompt)return;
    const draft=draftAssignment(task,work);
    if(!draft){setNote('原目標過長或可能含私人資料，請自行撰寫可分享的內容。');return;}
    change(setPrompt,draft);
    setNote('已帶入原卡目標與可用的預期結果。分享前請檢查並移除私人內容。');
  };
  const run=async(action)=>{
    if(!current()||lock.current)return;
    lock.current=true;setBusy(true);setNote('');
    try{await action();}
    catch(error){
      if(current())setNote(error?.status===401?'登入已失效，請重新登入後查看原卡。':'無法確認狀態，請核對原卡的協作紀錄。');
    }finally{
      lock.current=false;
      if(current())setBusy(false);
    }
  };
  const preview=()=>run(async()=>{
    approved.current=null;setPlan(null);
    const spec={task_id:task.objective_id,session_id:scope.session,version:task.approval_version,
      fingerprint:task.candidate_fingerprint,work,requested:requested||null,prompt:prompt.trim()};
    const data=await post('preview',spec);
    if(!current())return;
    if(data.blocked){setNote(blockReason[data.blocked]||'任務狀態已改變，請重新開啟原卡。');return;}
    const fresh={...data,spec};
    setPlan(fresh);
    if(data.selection)approved.current=fresh;
    else setNote('目前選擇的服務沒有可確認的額度，工作尚未送出。');
  });
  const finish=(job,result)=>{
    if(!current())return;
    const status=result?.status;
    if(status==='completed'){setPending(null);setPrompt('');}
    else setPending(job);
    setNote(subscriptionReceiptLabel[status]||subscriptionReceiptLabel.unknown);
  };
  const check=async job=>finish(job,await post('receipt',{session_id:scope.session,task_id:task.objective_id,job}));
  const send=()=>run(async()=>{
    if(!plan?.selection||approved.current!==plan)return;
    const {spec,selection}=plan;
    approved.current=null;setPlan(null);setPending(selection.job);
    let result;
    try{result=await post('send',{spec,selection});}
    catch(error){
      if(!current())return;
      if(error?.status===401)throw error;
      return check(selection.job);
    }
    if(!current())return;
    if(result.blocked&&result.blocked!=='unconfirmed'){
      setPending(null);setNote(blockReason[result.blocked]||'任務已改變，請核對原卡。');return;
    }
    finish(selection.job,result);
  });
  if(!current())return null;
  const locked=busy||!!pending,selection=plan?.selection;
  const windows=plan?.limits?.[selection?.service]?.windows;
  const lowest=windows?.length?Math.min(...windows.map(win=>win.remaining)):null;
  const select=(label,options,value,set)=>h('label',null,label,h('select',{style:selectStyle,value,disabled:locked,
    onChange:e=>change(set,e.target.value)},...Object.entries(options).map(([id,name])=>h('option',{key:id,value:id},name))));
  return details('用訂閱協作',h('section',{'aria-label':'用訂閱協作',style:{...wrap,paddingBlock:'8px'}},
    h('p',{style:muted},'只分享下方文字。回覆留在原卡，不會改檔或代你批准。'),
    h('div',{style:quotaGrid},select('工作類型',workNames,work,setWork),
      select('服務',{'':'依額度自動選擇',...subscriptionNames},requested,setRequested)),
    !requested&&!selection&&h('p',{style:muted},'實作與檢閱優先用 Codex，測試與文件優先用 Gemini。'),
    h('label',null,'可以交給服務的內容',h(Textarea,{rows:4,maxLength:12000,value:prompt,disabled:locked,
      style:{...wrap,width:'100%',boxSizing:'border-box',marginBlock:'6px'},placeholder:'寫下獨立的小工作，請移除機密和個人資料',
      onChange:e=>change(setPrompt,e.target.value)})),
    selection&&h('div',{role:'status',style:{marginTop:'8px'}},
      h('strong',null,subscriptionNames[selection.service]+' 負責'+workNames[work]),
      lowest!==null&&h('span',null,' · 最低剩餘 '+remainingText(lowest)),
      h('div',{style:muted},selection.model),
      h('div',null,routingReason[plan.reason]+'。預覽有效兩分鐘，確認後不再改派。')),
    h('div',{style:actionsRow},
      !prompt&&!locked&&task.objective&&control('從本卡起草',fillGoal),
      pending?control(busy?'等待回覆…':'查詢原工作',()=>run(()=>check(pending)),{disabled:busy}):
        control(busy?'查詢中…':selection?'重新預覽':'預覽分派',preview,{disabled:busy||!prompt.trim()}),
      selection&&control('確認交給 '+subscriptionNames[selection.service],send,{disabled:busy,primary:true})),
    note&&h('p',{role:'status'},note),
    plan?.limits&&(selection?details('額度與重置時間',quotaView(plan.limits)):quotaView(plan.limits))));
}


function agyReviews(task){
  if(!Array.isArray(task.agy_reviews))return null;
  const hasText=value=>typeof value==='string'&&value.trim().length>0;
  const reviews=task.agy_reviews.filter(row=>row&&[row.slot,row.status,row.response].some(hasText));
  if(!reviews.length)return null;
  return h('section',{'aria-label':'協作檢閱',style:{...wrap,minWidth:0,marginTop:'12px'}},
    h('strong',null,'協作檢閱'),
    h('ul',{style:{paddingInlineStart:'20px'}},...reviews.map((row,index)=>{
      const host=row.slot==='local'&&subscriptionNames[row.provider]?
        subscriptionNames[row.provider]+' · '+(workNames[row.work]||'協作'):row.slot==='4090'?'4090 桌機':row.slot==='5090'?'5090 筆電':'主機不明';
      const hasVersion=Number.isInteger(row.version)&&Number.isInteger(task.approval_version);
      const hasFingerprint=hasText(row.fingerprint)&&hasText(task.candidate_fingerprint);
      const stale=(hasVersion&&row.version!==task.approval_version)||
        (hasFingerprint&&row.fingerprint!==task.candidate_fingerprint);
      const version=stale?' · 舊版':hasVersion&&hasFingerprint?'':' · 版本待確認';
      const text=typeof row.response==='string'?row.response:'';
      const chars=Array.from(text.trim().replace(/\s+/g,' '));
      const preview=chars.length>120?chars.slice(0,120).join('')+'…':chars.join('');
      const recovered=row.reconciled===true?' · 人工核對取回':'';
      const status=row.status==='inflight'?'正在等候回覆':row.status==='completed'&&preview?'模型建議（僅供參考）'+recovered:'結果待確認，請勿重送';
      return h('li',{key:index,style:{marginTop:'8px'}},
        h('strong',null,`${host}${version} · ${status}`),
        preview&&h('p',{style:{...wrap,margin:'4px 0'}},preview),
        preview&&details('查看完整回覆',h('pre',{style:{...wrap,whiteSpace:'pre-wrap'}},text)));
    })));
}

const teamIssue={
  TEAM_PRIVATE_CONTENT:'內容可能含有私人資料，請先縮小範圍或移除敏感資料。',
  TEAM_CARD_REQUIRED:'請先確認專案、訂閱模型、檔案與測試範圍。',
  TEAM_SOURCE_TYPE:'這張卡含有不支援的檔案格式，請改用小型文字檔。',
  TEAM_CONTEXT_LIMIT:'檔案與目標超過 64 KB，請縮小本次範圍。',
  TEAM_REQUEST_LIMIT:'這份分工超過原卡的請求上限。'
};

const partStates={running:'處理中',received:'已收回',stopped:'已停止',unknown:'結果待確認'};
function assignmentList(parts){
  return h('ol',{style:{...wrap,paddingInlineStart:'1.4em',marginBlock:'8px'}},
    ...parts.map((part,i)=>h('li',{key:i,style:{paddingBlock:'3px'}},
      h('strong',null,subscriptionNames[part.service]||'待分派'), ' · ',workNames[part.work],
      part.state&&' · '+(partStates[part.state]||'待確認'),
      part.remaining?.[part.service]!=null&&' · 派送時最低剩餘 '+remainingText(part.remaining[part.service]),
      part.goal&&(part.goal.length>84
        ?details('查看步驟目標',h('p',{style:wrap},part.goal))
        :h('div',{style:wrap},part.goal)),
      ...part.paths.map(path=>h('div',{key:path,style:{...muted,...wrap}},path)))));
}

function taskStatusLabel(task){
  if(task.team){
    if(task.status==='RUNNING')return task.team.state==='started'?'等待主機執行':'訂閱分工中';
    if(task.status==='ACCEPTED'&&task.integration?.status==='APPLIED')return '已套回專案';
  }
  return labels[task.status]??task.status;
}

function goalProgress(task){
  if(!task.project_plan)return null;
  const team=task.team,planner=team.planner,checks=team.baseline_checks||[],red=team.regression;
  const failed=checks.filter(r=>r.exit_code!==0).length;
  const batches=team.batches||[];
  const finished=batches.filter(batch=>batch.every(i=>team.parts[i]?.state==='received')).length;
  return h('div',{style:{...wrap,marginBlock:'8px'}},
    h('div',null,'本機檢索 '+task.project_plan.indexed+' 個程式與測試檔',
      planner?.service&&' · '+subscriptionNames[planner.service]+(planner.state==='received'?' 已排定步驟':' 負責規劃')),
    batches.length>0&&h('div',null,'已完成 '+finished+' / '+batches.length+' 批',
      team.resumes>0?' · 已接續 '+team.resumes+' 次':''),
    checks.length>0&&h('div',{style:muted},failed?'修改前有 '+failed+' 項檢查失敗。':'原有檢查未發現錯誤。'),
    red&&h('div',null,'新增測試已重現問題，測試數從 '+red.original_count+' 增至 '+red.count+'。'),
    team.format_errors?.length>0&&h('div',{style:muted},'已要求修正回覆格式 '+team.format_errors.length+' 次。'),
    ...(team.repairs||[]).map((repair,i)=>h('div',{key:i},
      '第 '+(i+1)+' 次修正 · ',subscriptionNames[repair.service]||'待分派',
      ' · ',repair.state==='received'?'已收回':repair.state==='running'&&task.status==='RUNNING'?'處理中':'待核對',
      h('div',{style:muted},(repair.paths||[]).join('、')))));
}

function receivedPrefix(parts){
  if(!Array.isArray(parts)||!parts.length)return null;
  const text=value=>typeof value==='string'&&value.trim().length>0;
  let received=0;
  for(const [index,part] of parts.entries()){
    if(!part||typeof part!=='object'||Array.isArray(part)||
      !text(part.work)||!Object.hasOwn(workNames,part.work)||
      (part.service===undefined?
        part.state!==undefined||!text(part.goal):
        !text(part.service)||!Object.hasOwn(subscriptionNames,part.service))||
      !Array.isArray(part.paths)||!part.paths.length||!part.paths.every(text)||
      (part.state!==undefined&&(!text(part.state)||!Object.hasOwn(partStates,part.state)))||
      (part.goal!=null&&typeof part.goal!=='string')||
      (part.remaining?.[part.service]!=null&&!Number.isFinite(part.remaining[part.service]))||
      (part.results!==undefined&&(!Array.isArray(part.results)||
        !part.results.every(result=>text(result?.id)&&Number.isInteger(result.exit_code)))))return null;
    if(part.state==='received'){
      if(index!==received)return null;
      received++;
    }
  }
  return received;
}
function teamReceipt(task){
  const parts=task.team.parts||[];
  const resuming=task.status==='RUNNING'&&task.team.state==='resuming';
  const received=resuming?receivedPrefix(parts):0;
  return h('section',{'aria-label':'訂閱分工結果',style:{...wrap,marginBlock:'12px'}},
    h('strong',null,resuming?
      (received?`正在接續原任務，已收回 ${received}/${parts.length} 份修改，尚未重新送出模型請求。`:
        '正在核對上次保存的進度，尚未重新送出模型請求。'):task.status==='RUNNING'&&task.team.state==='started'?
      '正在等候主機負載檢查，尚未送出模型請求。':task.team_summary||'訂閱分工開發'),
    received!==null&&details('查看實際分工',h('div',null,goalProgress(task),
      (!task.project_plan||task.team.planner?.state==='received')&&assignmentList(parts),
      ...parts.flatMap(part=>(part.results||[]).map(result=>
        h('div',{key:result.id},subscriptionNames[part.service]+' 啟動 '+(task.project_plan?'離線測試':result.id),
          result.exit_code===0?' · 通過':' · 未通過'))),
      task.team_verified===true&&task.team.fingerprint===task.candidate_fingerprint&&
        h('p',{style:muted},'Wisp 已在同一份合併結果重跑指定檢查。'))));
}

export function TeamDevelopment({ctx,task,busy,enabled,expanded=false}){
  const scope=useScope(),lock=useRef(false),preview=useRef(null),sent=useRef(false);
  const [requested,setRequested]=useState(''),[plan,setPlan]=useState(null),[note,setNote]=useState('');
  const [working,setWorking]=useState(false);
  const current=()=>sameScope(scope)&&scope.session===task.session_id;
  if(!current())return null;
  const post=(action,data)=>ctx.rest('/subscriptions/team/'+action,{method:'POST',body:{
    session_id:scope.session,task_id:task.objective_id,version:task.approval_version,...data}});
  const locked=busy||!enabled||working||sent.current;
  async function perform(confirm){
    if(locked||lock.current||sent.current||!current())return;
    if(confirm&&(!plan?.confirmation||preview.current!==plan))return;
    lock.current=true;setWorking(true);setNote('');preview.current=null;
    try{
      if(confirm){
        sent.current=true;
        const result=await post('approve',{confirmation:plan.confirmation});
        if(!current())return;
        setPlan(null);
        setNote(result?.status==='RUNNING'?'已開始分工，進度會更新在原卡。':'請從原卡核對執行結果。');
      }else{
        setPlan(null);
        const result=await post('preview',{requested:requested||null});
        if(!current())return;
        if(result?.blocked){setNote(teamIssue[result.blocked]||'任務已變更，請核對原卡。');return;}
        if(!result?.confirmation)setNote('目前沒有可用的訂閱額度，未派送工作。');
        preview.current=result;setPlan(result);
      }
    }catch(error){
      if(!current())return;
      setPlan(null);
      if(confirm&&responseStatus(error)===409){
        sent.current=false;setNote('預覽已失效或任務已變更，請先核對原卡。');
      }else setNote(confirm?'送出結果待確認，請查原卡，勿重送。':'無法預覽分工，請核對連線與任務狀態。');
    }finally{
      lock.current=false;if(current())setWorking(false);
    }
  }
  const confirmation=plan?.confirmation;
  const project=task.project_plan;
  return details('訂閱分工開發',h('section',{'aria-label':'訂閱分工開發',style:{...wrap,paddingBlock:'8px'}},
    project?h('div',null,
      h('strong',null,'已在本機檢索 '+project.indexed+' 個程式與測試檔'),
      h('p',null,'整批批准後，Wisp 會先測原版，再規劃、分工、合併重驗。最後由你檢閱。'),
      h('p',{style:muted},'規劃 1 次，預留 '+project.max_repairs+' 次修正。所有步驟共用 '+task.limits.max_requests+' 次請求。'),
      project.regression&&h('p',{style:muted},'若原有測試全部成功，先補一份能重現問題的測試。'))
      :h('p',{style:muted},'整張卡批准一次。Wisp 依剩餘用量分工，合併重驗後交給你檢閱。'),
    h('label',null,'分派方式',h('select',{style:selectStyle,value:requested,disabled:locked,
      onChange:e=>{
        if(locked||lock.current||!current())return;
        preview.current=null;setRequested(e.target.value);setPlan(null);setNote('');
      }},h('option',{value:''},'自動分工'),h('option',{value:'codex'},'只用 Codex'),h('option',{value:'gemini'},'只用 Gemini'))),
    quotaView(plan?.limits),
    confirmation&&h('div',null,
      h('strong',null,project?'以下檔案可分派修改':'預計分工'),assignmentList(plan.plan),
      h('p',null,'可接手的服務為 ',confirmation.services.map(key=>subscriptionNames[key]+(plan.models?.[key]?'（'+plan.models[key]+'）':'')).join('、'),'。各服務都能讀取本卡目標、規格與驗收預期、下列檔案及前一步的改動。'),
      !project&&h('div',{style:muted},'可修改 · '+task.allowed_paths.join('、')),
      h('div',{style:muted},'唯讀 · '+((task.read_paths||[]).filter(p=>!task.allowed_paths.includes(p)).join('、')||'無')),
      h('p',null,project?'測試在離線環境執行，失敗時會分享必要的錯誤摘要。原專案維持不變。':'指定檢查會在隔離環境跑兩次，原專案保持不變。'),
      ...task.allowed_commands.map(c=>h('code',{key:c.id,style:{display:'block',...wrap}},c.argv.map(arg=>/^[\w./-]+$/.test(arg)?arg:JSON.stringify(arg)).join(' '))),
      h('p',{style:muted},project?'實際步驟依規劃決定。限時 '+Math.floor(task.limits.max_seconds/60)+' 分鐘，預覽有效兩分鐘。':
        '本批預計 '+plan.plan.length+' 次模型請求，原卡上限 '+task.limits.max_requests+' 次、'+task.limits.max_seconds+' 秒。預覽有效兩分鐘。',
        requested?'只用指定服務。':'派送前重查額度，只調整還沒送出的工作。')),
    h('div',{style:actionsRow},
      !sent.current&&control(working?'查詢中…':confirmation?'重新預覽':'預覽分工',()=>perform(false),{disabled:locked}),
      confirmation&&control('批准整批開發',()=>perform(true),{primary:true,disabled:locked})),
    note&&h('p',{role:'status'},note)),Boolean(project)||expanded);
}

export function TaskCard({task,ctx,act,busy,copyPatch,loadArtifact,docked=false,before,casePanel,showTeam=false}){
  const [feedback,setFeedback]=useState('');
  const [loadedPreview,setPreview]=useState(null),[project,setProject]=useState(null),[confirmUndo,setConfirmUndo]=useState(null),[loadedVerify,setVerifyPreview]=useState(null);
  const [modeVersion,setModeVersion]=useState(null),[discussionVersion,setDiscussionVersion]=useState(null),[revisionVersion,setRevisionVersion]=useState(null);
  const [commandId,setCommandId]=useState(null);
  const [checkpointEdit,setCheckpointEdit]=useState(null);
  const [artifactView,setArtifactView]=useState(null),[reviewComments,setReviewComments]=useState({});
  const artifactGeneration=useRef(0),latestTask=useRef(task);
  const alignment=useGoalAlignment(task,act,busy);
  latestTask.current=task;
  useEffect(()=>()=>{artifactGeneration.current++;},[]);
  const applyTarget=useRef(null),verifyTarget=useRef(null);
  const preview=loadedPreview?.objective_id===task.objective_id&&loadedPreview.approval_version===task.approval_version?loadedPreview:null;
  const verifyPreview=loadedVerify?.version===task.approval_version?loadedVerify.result:null;
  useEffect(()=>{
    if(docked&&preview)applyTarget.current?.scrollIntoView({block:'start'});
  },[docked,preview]);
  useEffect(()=>{
    if(docked&&verifyPreview)verifyTarget.current?.scrollIntoView({block:'start'});
  },[docked,verifyPreview]);
  const loadPreview=async(current=task)=>{setPreview(null);const result=await act(current,'preview_apply');if(result)setPreview(result);};
  const approveApply=async()=>{
    if(busy||alignment.unsavedActions||!canAccept(task))return;
    const accepted=await act(task,'accept');
    if(accepted?.status==='ACCEPTED'&&accepted.completion?.source_apply_required!==false)await loadPreview(accepted);
  };
  const loadProject=async()=>{const result=await act(task,'project_context');if(result)setProject(result);};
  const shareProject=async()=>{const result=await act(task,'share_project',{allow:!project.sharing.enabled});if(result)setProject(result);};
  const previewVerify=async()=>{
    setVerifyPreview(null);
    const result=await act(task,'preview_verify');
    if(result)setVerifyPreview({version:task.approval_version,result});
  };
  const canRevise=['REVIEW','FAILED'].includes(task.status) && !task.requests.some(r=>['reserved','inflight','unknown'].includes(r.status));
  const requestLimitReached=task.requests_used>=task.limits.max_requests;
  const pending=task.permissions.filter(p=>p.version===task.approval_version && p.decision==='pending');
  const development=task.capabilities?.development,verification=task.capabilities?.verification;
  const general=task.workspace_mode==='general';
  const mode=task.mode??'quick_fix',fields=(general?dailyGoalFields:goalFields)[mode];
  const draft=task.status==='DRAFT',review=task.status==='REVIEW',proposed=task.status==='PROPOSED';
  const artifactOnly=general||(task.locked_spec?.artifacts?.length??0)>0&&task.changes?.length===0;
  const deliveryAccepted=task.status==='ACCEPTED'&&task.completion?.source_apply_required===false;
  const checkpointWaiting=task.status==='WAITING_CHECKPOINT';
  const checkpoint=checkpointWaiting?task.checkpoint:null;
  const stages=(task.locked_spec??task.spec)?.stages??[];
  const currentStage=stages[task.stage_index];
  const checkpointHistory=task.checkpoint_history??[];
  const adjusting=!!checkpoint?.id&&checkpointEdit?.id===checkpoint.id&&checkpointEdit.version===task.approval_version;
  const canContinueCheckpoint=!busy&&development?.ready===true;
  const decideCheckpoint=(decision,payload={})=>act(task,'checkpoint',{request_id:checkpoint.id,decision,...payload});
  const checkpointActions=checkpointWaiting&&/^[a-f0-9]{32}$/.test(checkpoint?.id??'')&&[
    control('確認並進入下一階段',()=>decideCheckpoint('next'),
      {key:'checkpoint-next',primary:true,disabled:!canContinueCheckpoint||checkpoint.checks_ready!==true||adjusting}),
    control('在本階段繼續調整',()=>setCheckpointEdit({id:checkpoint.id,version:task.approval_version,text:''}),
      {key:'checkpoint-adjust',disabled:!canContinueCheckpoint||adjusting,'aria-expanded':adjusting}),
    control('暫停保留',()=>decideCheckpoint('hold'),{key:'checkpoint-hold',disabled:busy||checkpoint.held===true}),
    adjusting&&control('送出調整並繼續',async()=>{
      const updated=await decideCheckpoint('adjust',{feedback:checkpointEdit.text.trim()});
      if(updated)setCheckpointEdit(null);
    },{key:'checkpoint-submit',primary:true,disabled:!canContinueCheckpoint||!checkpointEdit.text.trim()}),
    adjusting&&control('取消編輯',()=>setCheckpointEdit(null),{key:'checkpoint-dismiss',disabled:busy})];
  const readyToLock=draft&&!!fields&&task.spec_ready===true&&development?.ready===true&&!alignment.unsavedActions&&!alignment.unsavedPreference;
  const selectingMode=modeVersion===task.approval_version;
  const editingRevision=revisionVersion===task.approval_version;
  const history=task.round_history??[];
  const scopeHistory=task.scope_history??[];
  const scope=task.scope_request;
  const scopePending=task.status==='WAITING_SCOPE_APPROVAL';
  const scopeRecovery=task.status==='SCOPE_RECOVERY_REQUIRED';
  const scopeApproved=task.status==='SCOPE_APPROVED'||scopeRecovery;
  const scopeWaiting=scopePending||scopeApproved;
  const scopeActions=scopeWaiting&&scope?.original&&scope?.added&&/^[a-f0-9]{32}$/.test(scope.id??'')&&[
    control(scopePending?'批准擴張並繼續':'繼續已批准的追修',()=>act(task,'approve_scope',{request_id:scope.id}),
      {key:'approve-scope',primary:true,disabled:busy||development?.ready!==true}),
    scopePending&&control('拒絕擴張（保留第一輪）',()=>act(task,'reject_scope',{request_id:scope.id}),
      {key:'reject-scope',disabled:busy})];
  const selectedCommand=pending.find(command=>command.id===commandId)??pending[0];
  const canPreviewApply=task.completion&&!deliveryAccepted&&(!task.integration||task.integration.status==='ROLLED_BACK');
  const canRollback=!deliveryAccepted&&['APPLIED','APPLYING','ROLLING_BACK','RECOVERY_REQUIRED'].includes(task.integration?.status);
  const declaredArtifacts=(task.locked_spec??task.spec)?.artifacts??[];
  const artifacts=task.artifacts??[];
  const renderArtifact=(path,location)=>{
    const metadata=artifacts.find(artifact=>artifact.path===path);
    const label=declaredArtifacts.find(artifact=>artifact.path===path)?.label??path;
    const enabled=canViewArtifact(task,metadata)&&typeof loadArtifact==='function';
    const key=enabled?JSON.stringify([location,artifactKey(task,metadata)]):null;
    const view=key&&artifactView?.key===key?artifactView:null;
    const open=async()=>{
      if(!enabled)return;
      const generation=++artifactGeneration.current;
      setArtifactView({key,loading:true});
      const current=()=>{
        const taskNow=latestTask.current;
        const currentArtifact=taskNow.artifacts?.find(artifact=>artifact.path===path);
        return generation===artifactGeneration.current && canViewArtifact(taskNow,currentArtifact) &&
          artifactKey(taskNow,currentArtifact)===artifactKey(task,metadata);
      };
      try{
        const value=await loadArtifact(task,metadata);
        if(current()&&value)setArtifactView(matchesArtifact(value,metadata)?{key,value}:{key,error:'交付物已更新，請重新開啟。'});
      }catch(error){
        if(current())setArtifactView({key,error:actionFailure(error)});
      }
    };
    return h('div',{key:path,style:{margin:'8px 0',minWidth:0}},!general&&h('code',{style:wrap},path),' ',
      control(`開啟 ${label}`,open,{disabled:!enabled||busy||view?.loading===true}),
      artifactReady(task,metadata)&&Number.isSafeInteger(metadata.carried_from_version)&&
        h('p',{style:muted},`沿用版本 ${metadata.carried_from_version} 的交付物`),
      ['REVIEW','ACCEPTED'].includes(task.status)&&!artifactReady(task,metadata)&&h('p',{style:muted},'這個版本的交付物目前無法開啟。'),
      view?.loading&&h('p',{role:'status'},'正在讀取交付物…'),
      view?.error&&h('p',{role:'alert',style:wrap},view.error),
      view?.value&&h('section',{'aria-label':`交付物預覽 ${label}`,style:{...wrap,padding:'8px',margin:'8px 0',
        maxHeight:'480px',overflow:'auto',background:'var(--ui-bg-quaternary)'}},
        control('關閉預覽',()=>{artifactGeneration.current++;setArtifactView(null);}),
        artifactContent(view.value,label)));
  };
  const renderManual=(item,row)=>{
    const result=row?.result??'pending';
    const status={passed:'符合預期',changes_requested:'需要調整',pending:'待你驗收'}[result]??'待你驗收';
    const token=row?.review_token;
    const comment=reviewComments[item.id]?.token===token?reviewComments[item.id]?.text??'':'';
    const reviewEnabled=review&&shaPattern.test(token??'');
    const files=(item.artifact_paths??[]).every(path=>artifactReady(task,artifacts.find(artifact=>artifact.path===path)));
    const identity={review_id:item.id,review_token:token};
    const verdict=async value=>{
      const updated=await act(task,'manual_review',{...identity,verdict:value,comment:comment.trim()});
      if(updated)setReviewComments(previous=>({...previous,[item.id]:null}));
    };
    const evidence=row?.evidence;
    return h('section',{'aria-label':`人工驗收 ${item.steps}`,style:{borderTop:'1px solid var(--ui-stroke-secondary)',paddingTop:'8px'}},
      h('strong',null,`人工驗收 · ${item.steps}`),h('p',{style:muted},status),
      h('p',{style:{whiteSpace:'pre-wrap'}},item.expected),
      ...(item.artifact_paths??[]).map(path=>renderArtifact(path,item.id)),
      evidence?.comment&&h('p',{style:{whiteSpace:'pre-wrap'}},evidence.comment),
      evidence&&h('p',{style:muted},[evidence.actor==='human'?'GUI 操作':evidence.actor,
        evidence.at&&new Date(evidence.at*1000).toLocaleString()].filter(Boolean).join(' · ')),
      reviewEnabled&&h('div',null,h('label',null,'驗收意見',
        h(Textarea,{'aria-label':`${item.steps}的驗收意見`,rows:2,maxLength:2000,disabled:busy,value:comment,
          onChange:e=>setReviewComments(previous=>({...previous,[item.id]:{token,text:e.target.value}})),
          style:{width:'100%',margin:'6px 0',fontSize:docked?'16px':undefined}})),
        h('div',{style:actionsRow},
          control('符合預期',()=>verdict('passed'),{disabled:busy||!files}),
          control('需要調整',()=>verdict('changes_requested'),{disabled:busy}),
          result==='changes_requested'&&control('依此意見追修',()=>act(task,'revise_manual',identity),{disabled:busy}))));
  };
  const approveRevision=control(development?.ready===true?'批准這次修正':'檢查追修範圍',async()=>{
    const result=await act(task,'revise',{feedback});
    if(result){setFeedback('');setRevisionVersion(null);}
  },{primary:docked,disabled:busy||!canRevise||!feedback.trim()});
  const editFeedback=h('div',null,h('label',null,'需要調整的地方',
    h(Textarea,{value:feedback,onChange:e=>setFeedback(e.target.value),maxLength:8000,rows:3,
      autoFocus:editingRevision,style:{width:'100%',margin:'8px 0',fontSize:docked?'16px':undefined}})),
    h('p',{style:muted},general?'會沿用本卡的交付清單及剩餘額度。':'Wisp 會先核對檔案、測試與額度。需要新增項目時會請你確認。'),
    requestLimitReached&&h('p',{style:muted},general?'本任務的請求額度已用完。':'本任務的請求額度已用完。可在回饋中寫「增加 4 次模型請求」並說明原因。'),
    !(docked&&review)&&approveRevision);
  const proposedActions=(draft||proposed)&&[
    draft&&fields&&control('確認定稿並開工',()=>act(task,'lock_goal'),{key:'lock',primary:true,disabled:busy||!readyToLock}),
    draft&&control('繼續討論修改',async()=>{
      const updated=await act(task,'discuss');
      if(updated)setDiscussionVersion(updated.approval_version);
    },{key:'discuss',disabled:busy||alignment.unsavedPreference}),
    draftSubscriptionControl(task,act,busy),
    proposed&&!task.project_plan&&control('批准開發',()=>act(task,'approve'),{key:'approve',primary:true,disabled:busy||development?.ready!==true}),
    proposed&&control('拒絕提案',()=>act(task,'reject'),{key:'reject',disabled:busy}),
    draft&&general&&control('放棄草稿',()=>act(task,'switch_mode',{mode:'daily'}),{key:'discard',disabled:busy}),
    !general&&!task.project_plan&&control(selectingMode&&docked?'返回任務操作':'切換協作層級',()=>setModeVersion(selectingMode?null:task.approval_version),
      {key:'mode',disabled:busy||alignment.unsavedPreference,'aria-expanded':selectingMode})];
  const modeActions=selectingMode&&Object.entries(modes).filter(([value])=>value!==mode).map(([value,label])=>
    control(label,async()=>{if(await act(task,'switch_mode',{mode:value}))setModeVersion(null);},{disabled:busy||alignment.unsavedPreference,key:value}));
  const cancelAction=active.has(task.status)&&control(task.status==='CANCEL_REQUESTED'?'正在確認停止…':'取消這個任務',
    ()=>act(task,'cancel'),{disabled:busy||task.status==='CANCEL_REQUESTED'});
  const commandActions=command=>[
    control('允許這次命令',()=>act(task,'check',{request_id:command.id,allow:true}),{key:'allow',primary:true,disabled:busy||verification?.ready!==true}),
    control('拒絕命令',()=>act(task,'check',{request_id:command.id,allow:false}),{key:'deny',disabled:busy})];
  const reviewActions=review&&[
    control(artifactOnly?'接受交付':'批准套用',approveApply,
      {key:'accept',primary:true,disabled:busy||alignment.unsavedActions||!canAccept(task)}),
    control('繼續調整',()=>{if(!editingRevision)setFeedback('');setRevisionVersion(editingRevision?null:task.approval_version);},
      {key:'revise',disabled:busy||!canRevise,'aria-expanded':editingRevision})];
  const previewVerifyAction=control('預覽重新驗證',previewVerify,{disabled:busy});
  const verifyAction=verifyPreview&&control('批准離線檢查（不呼叫模型）',async()=>{
    const result=await act(task,'verify',{preview_token:verifyPreview.token});
    if(result)setVerifyPreview(null);
  },{primary:true,disabled:busy||verification?.ready!==true});
  const previewApplyAction=canPreviewApply&&control('預覽套回範圍',()=>loadPreview(),{disabled:busy||task.verification_upgrade_required===true});
  const applyAction=canPreviewApply&&preview&&control('確認套回這些檔案',async()=>{
    const result=await act(task,'apply',{preview_token:preview.token});
    if(result)setPreview(null);
  },{primary:true,disabled:busy||alignment.unsavedActions||!canApply(task,preview)});
  const rollbackEnabled=canRollback&&confirmUndo===task.integration.id;
  const rollbackAction=canRollback&&control('確認撤回／回復',async()=>{
    const result=await act(task,'rollback',{apply_id:task.integration.id});
    if(result){setConfirmUndo(null);setPreview(null);}
  },{disabled:busy||!rollbackEnabled});
  const body=h('div',{style:box},casePanel,
    h('div',{style:{display:'flex',justifyContent:'space-between',gap:'12px',alignItems:'baseline'}},
      h('strong',null,deliveryAccepted?'交付已接受':general&&task.status==='RUNNING'?'正在準備交付':taskStatusLabel(task)),h('span',{style:muted},`批准版本 ${task.approval_version}`)),
    h('p',{style:{...wrap,fontSize:'15px',margin:'10px 0'}},objectivePreview(task.objective)),
    task.objective.length>180&&details('完整交辦與限制',h('p',{style:{...wrap,whiteSpace:'pre-wrap'}},task.objective)),
    h('p',{style:muted},task.project_plan?'專案自主開發':general?`日常事務 · ${modes[mode]??mode}`:modes[mode]??mode),
    task.workspace_selection&&h('section',{'aria-label':'任務卡工作區',style:{...wrap,margin:'8px 0 12px'}},
      h('strong',null,'任務卡工作區'),
      workspaceRoles(task.workspace_selection)),
    draft&&!fields&&h('p',{style:muted},'請在原對話補齊檔案範圍與驗收方式，再提出動態微調任務。'),
    draft&&fields&&task.spec_ready!==true&&h('p',{style:muted},'請先在原對話補齊規格與驗收清單。'),
    draft&&discussionVersion===task.approval_version&&h('p',{role:'status'},'請在原對話輸入要補充或修改的規格。'),
    alignment.content,
    alignment.unsavedActions&&unsavedGoalActionsHint(),
    task.team&&teamReceipt(task),
    task.team_can_resume&&['PROCESS_TERMINATED','FAILED'].includes(task.status)&&h('section',null,
      h('p',{style:muted},'已保存先前的修改。接續時會核對原卡、檔案與剩餘額度。'),
      control('接續剩餘工作',()=>act(task,'resume_team'),{primary:true,disabled:busy||development?.ready!==true})),
    ctx&&task.team_available&&(proposed||draft)&&h(TeamDevelopment,{ctx,task,busy,expanded:showTeam,
      enabled:draft?readyToLock:development?.ready===true,
      key:JSON.stringify([task.session_id,task.objective_id,task.approval_version])}),
    details('執行細節',h('div',null,
      h('p',{style:{...muted,margin:'4px 0'}},`${task.team||task.project_plan?'訂閱分工':`OpenCode · ${task.model}${task.reasoning_effort?` · 推理 ${task.reasoning_effort}`:''}`} · 請求額度 ${task.requests_used} / ${task.limits.max_requests}（含已保留）`),
      !checkpointWaiting&&executionTime(task))),
    !checkpointWaiting&&currentStage&&h('p',{style:wrap},`第 ${task.stage_index+1} / ${stages.length} 階段 · ${currentStage.title}`),
    checkpointWaiting&&h('section',{'aria-label':'階段檢查點暫停卡',style:{background:'var(--ui-bg-quaternary)',padding:'12px',marginTop:'12px'}},
      h('h3',{style:{margin:'0 0 6px',fontSize:'15px'}},'階段檢查點'),
      checkpointActions?h('div',null,
        h('strong',null,`第 ${checkpoint.stage_index+1} 階段 · ${checkpoint.title}`),
        checkpoint.held&&h('p',{role:'status'},'已暫停保留，可從這個檢查點接續。'),
        checkpointEvidence(checkpoint,true,docked,general),
        executionTime(task,checkpoint.seconds_used,true),
        h('p',{style:{...wrap,whiteSpace:'pre-wrap'}},checkpoint.decision_prompt),
        checkpoint.checks_ready!==true&&h('p',{role:'status'},'本階段測試尚未全部通過。可先留在本階段調整。'),
        development?.ready!==true&&h('p',{role:'status'},capabilityMessage(development)),
        adjusting&&h('label',null,'本階段的調整回饋',
          h(Textarea,{'aria-label':'本階段的調整回饋',autoFocus:true,disabled:busy,maxLength:8000,rows:3,
            value:checkpointEdit.text,onChange:e=>setCheckpointEdit({...checkpointEdit,text:e.target.value}),
            style:{width:'100%',margin:'8px 0',fontSize:docked?'16px':undefined}})),
        !docked&&h('div',{style:actionsRow},checkpointActions)):
        h('p',{role:'alert'},'這個檢查點目前無法核對，請重新整理任務。')),
    fields&&goalSpecification(task,fields,renderManual,renderArtifact),
    h(TaskMemoryHints,{task}),
    details('工作範圍與上限',h('div',{style:wrap},
      general?h('p',null,'只能製作這張卡所列的交付物。'):h('div',null,
        h('p',null,'來源：',task.repo),h('p',null,'可修改：',task.allowed_paths.join('、')),
        details(`可讀取範圍 · ${task.read_paths.length} 個檔案`,h('ul',null,...task.read_paths.map(name=>h('li',{key:name},h('code',null,name)))))),
      h('p',null,`模型來源：${sourceLabel(task.provider)}。會使用批准來源的額度；登入有效性在執行時核對。`),
      h('p',null,`執行總上限 ${task.limits.max_seconds} 秒；修正沿用已用額度。`),
      !general&&h('div',null,h('p',null,'驗收命令：'),
        h('ul',null,...task.allowed_commands.map(c=>h('li',{key:c.id},h('code',null,JSON.stringify(c.argv))))),
        h('p',{style:muted},'只修改候選副本，原專案保持原樣。'))),task.status==='PROPOSED'),
    (draft||proposed||canRevise||scopeWaiting) && development?.ready!==true && h('p',{role:'status'},`暫時無法啟動：${capabilityMessage(development)}`),
    !docked&&proposedActions&&h('div',{style:actionsRow},...proposedActions),
    (draft||proposed)&&selectingMode&&h('div',{role:'group','aria-label':'選擇協作層級'},
      !docked&&h('div',{style:actionsRow},modeActions),
      h('p',{style:muted},'切換為日常交辦會關閉這份開發提案。')),
    ...pending.map(p=>h('section',{key:p.id,style:{background:'var(--ui-bg-quaternary)',padding:'12px',marginTop:'12px'}},
      h('strong',null,'驗收命令需要批准'),h('pre',{style:{...wrap,whiteSpace:'pre-wrap'}},JSON.stringify(p.argv)),
      h('p',null,'在候選副本的唯讀隔離環境執行，關閉網路。'),
      verification?.ready!==true&&h('p',{role:'status'},capabilityMessage(verification)),
      !docked&&h('div',{style:actionsRow},commandActions(p)))),
    !docked&&cancelAction&&h('div',{style:actionsRow},cancelAction),
    scopeWaiting&&h('section',{'aria-label':'範圍擴張批准卡',style:{background:'var(--ui-bg-quaternary)',padding:'12px',marginTop:'12px'}},
      h('h3',{style:{margin:'0 0 6px',fontSize:'15px'}},scopePending?'範圍擴張批准':'已保存擴張批准'),
      scopeActions?h('div',null,
        h('p',{style:muted},scopePending?`Round ${scope.round} 等待你的決定，執行計時暫停。`:'可用已批准的範圍接續這次追修。'),
        scopeRecovery&&h('p',{role:'alert',style:wrap},'候選與批准時的紀錄有衝突。已保留修改與批准，可繼續討論。回復批准時的候選內容後再按接續。',
          h('br'),h('code',null,task.candidate_directory),h('br'),task.scope_resume_error),
        scopeComparison(scope),
        !docked&&h('div',{style:actionsRow},scopeActions)):
        h('p',{role:'alert'},'這筆擴張請求目前無法核對，請重新整理任務。')),
    scopeHistory.length>0&&details(`範圍擴張紀錄 · 最近一次 ${scopeDecisionLabel(scopeHistory.at(-1))}`,
      h('ol',{style:{paddingInlineStart:'20px'}},...scopeHistory.map(record=>
        h('li',{key:record.id},details(scopeDecisionLabel(record),scopeDecisionDetails(record)))))),
    checkpointHistory.length>0&&details('階段檢查點紀錄',h('ol',{style:{paddingInlineStart:'20px'}},
      ...checkpointHistory.map(record=>h('li',{key:record.id},details(
        `第 ${record.stage_index+1} 階段 · ${record.title} · ${record.decision==='next'?'已確認並續行':'留在本階段調整'}`,
        h('div',null,checkpointEvidence(record,false,docked,general),executionTime(task,record.seconds_used,true),
          record.feedback&&h('p',{style:{...wrap,whiteSpace:'pre-wrap'}},record.feedback),
          record.decided_at&&h('p',{style:muted},new Date(record.decided_at*1000).toLocaleString()))))))),
    task.status==='TERMINATION_UNKNOWN' && h('p',{role:'status'},'程序或模型結果尚未確認。已停止自動派發，請保留此任務與收據；不會自動重試或改投另一個模型。'),
    task.error && h('p',{role:'alert',style:wrap},failureMessage(task)),
    task.verification && h('p',{role:'status',style:wrap},verificationMessage(task)),
    task.summary && details('執行器摘要',h('p',{style:{...wrap,whiteSpace:'pre-wrap'}},task.summary)),
    ctx&&task.repo&&!general&&!task.case_only&&task.candidate_fingerprint&&
      (task.status==='REVIEW'||(task.status==='ACCEPTED'&&task.integration?.status==='APPLIED'))&&
      h(SubscriptionReview,{ctx,task,key:JSON.stringify([task.session_id,task.objective_id,task.approval_version,task.candidate_fingerprint])}),
    agyReviews(task),
    (review||task.completion||task.diff||task.checks.length>0||history.length>0)&&
      h('section',{'aria-label':general?'交付物的版本差異':'Diff 驗收',style:{marginTop:'12px'}},
        h('h3',{style:{margin:'0 0 6px',fontSize:'15px'}},task.project_plan?'修改與驗收':`Round ${task.round??1}`),
        !checkpointWaiting&&currentStage&&typeof task.stage_diff==='string'&&details(
          general?`第 ${task.stage_index+1} 階段文件差異`:`第 ${task.stage_index+1} 階段 Diff`,task.stage_diff?patchPreview(task.stage_diff,docked):
            h('p',{style:muted},'本階段沒有檔案變更。'),review),
        roundDetails(task,review||(!task.project_plan&&task.status==='ACCEPTED')||scopeWaiting,task.feedback?.at(-1)?.text??'',docked,general),
        !general&&task.diff&&control('複製候選 Patch',()=>copyPatch(task),{disabled:busy}),
        review&&h('div',null,!docked&&h('div',{style:actionsRow},reviewActions),
          !canAccept(task)&&h('p',{style:muted},general?'請完成本版本的逐項簽核。':'目前候選尚未通過全部驗收。'),
          canRevise&&editingRevision&&editFeedback),
        history.length>0&&details('追修歷史',h('div',null,...history.map(record=>h('div',{key:record.round},
          details(`Round ${record.round}`,roundDetails(record,false,record.feedback,docked,general))))))),
    canVerify(task) && details('接手修正與離線驗證',h('div',{ref:verifyTarget},
      task.verification_upgrade_required&&h('p',{role:'status'},'這筆候選使用舊版驗收紀錄。請核對候選檔案權限並重新驗證，再接受套回。'),
      h('p',null,'可在候選目錄手動補完原範圍，再執行已列出的驗收命令。這不會重派模型、重置額度或改寫原停止紀錄。'),
      verification?.ready!==true&&h('p',{role:'status'},`離線驗收暫不能啟動：${capabilityMessage(verification)}`),
      task.candidate_directory&&h('p',{style:wrap},'候選目錄：',h('code',null,task.candidate_directory)),
      !docked&&previewVerifyAction,
      verifyPreview&&h('div',null,h('p',null,`已修改 ${verifyPreview.files.length} 個檔案；總上限 ${verifyPreview.max_seconds} 秒，模型請求 0 次。`),
        h('ul',null,...verifyPreview.commands.map(c=>h('li',{key:c.id},h('code',{style:wrap},JSON.stringify(c.argv))))),
        !docked&&verifyAction)),docked&&!!verifyPreview),
    canRevise&&!review&&details('退回修正',editFeedback),
    task.completion&&!deliveryAccepted&&h('section',{'aria-label':'套回原專案',style:{marginTop:'16px',padding:'12px',background:'var(--ui-bg-quaternary)'}},
      h('strong',null,'套回原專案'),h('p',{role:'status','aria-live':'polite'},integrationMessage(task)),
      !docked&&previewApplyAction,
      preview&&canPreviewApply&&h('div',{ref:applyTarget},
        h('p',{style:wrap},`目的地：${preview.repo}`),h('ul',null,...preview.files.map(name=>h('li',{key:name},h('code',null,name)))),
        preview.conflicts.length>0 && h('p',{role:'alert'},`來源已改變：${preview.conflicts.join('、')}。這次不會覆蓋；候選 Patch 仍可複製。`),
        preview.ready && h('p',null,'將先備份原檔，再套回這份已驗收的候選。'),
        !docked&&applyAction),
      task.integration?.conflicts?.length>0 && h('p',{role:'alert',style:wrap},`需核對：${task.integration.conflicts.join('、')}`),
      task.integration && details('套用收據與原檔備份',h('div',{style:wrap},
        h('p',null,`操作 ${task.integration.id}`),h('p',null,`備份：${task.integration.backup}`),
        h('p',null,`批准來源：${task.integration.actor==='human'?'GUI 操作':'已獲授權的委託操作者'}`))),
      canRollback && details('撤回／回復本次套用',h('div',null,
        h('p',null,'僅恢復仍符合本次候選的檔案；發現後來的編輯會保留並停止。這不會刪除任務或備份。'),
        h('label',{style:{display:'flex',alignItems:'center',gap:'8px',padding:'8px 0',minHeight:'44px'}},
          h('input',{type:'checkbox',checked:rollbackEnabled,onChange:e=>setConfirmUndo(e.target.checked?task.integration.id:null),disabled:busy}),'我要恢復套用前的原檔'),
        !docked&&rollbackAction))),
    details(`決策與待辦 · ${(task.notes??[]).filter(n=>n.status==='open').length} 項未完成`,h(TaskNotes,{task,act,busy})),
    !general&&details('專案接續與進度',h('section',{'aria-label':'專案接續'},
      control(project?'重新整理專案摘要':'讀取專案摘要',loadProject,{disabled:busy}),
      project && h('div',null,
        h('p',{style:wrap},project.repo),
        h('p',null,project.sharing.enabled?'已開啟同專案跨對話接續。新對話可讀取帶來源的任務摘要。':'目前只讀本對話。可開啟同專案跨對話接續；不會讀其他專案或完整聊天。'),
        control(project.sharing.enabled?'關閉跨對話接續':'開啟同專案跨對話接續',shareProject,{disabled:busy}),
        h('p',{style:muted},'摘要只供接續參考，不代表批准新的工作。'),
        ...project.tasks.map(row=>h('div',{key:row.objective_id,style:{borderTop:'1px solid var(--ui-stroke-secondary)',padding:'10px 0'}},
          h('strong',null,row.objective),h('p',null,labels[row.status]??row.status),h('p',null,row.next_step),
          ...(row.notes??[]).map(note=>h('p',{key:note.id,style:wrap},`${note.kind==='todo'?'待辦':'決策'}：${note.text}`)),
          row.notes_truncated&&h('p',{style:muted},'摘要有省略；完整紀錄與來源可在原任務卡查看。'),
          h('p',{style:{...muted,...wrap}},`來源對話 ${row.source.session_id} · 任務 ${row.objective_id}`))),
        project.truncated&&h('p',{style:muted},'顯示最近 20 項任務。')))),
    details('追溯來源',h('div',null,h('p',{style:{...muted,...wrap}},`對話 ${task.session_id} · 任務 ${task.objective_id}`),
      task.native_session&&h('p',{style:{...muted,...wrap}},`OpenCode session ${task.native_session}`),
      h('ol',null,...(task.events??[]).slice(-12).map(event=>h('li',{key:event.seq},`${new Date(event.at*1000).toLocaleTimeString()} · ${event.kind}`))))));
  const label=objectivePreview(task.objective);
  if(!docked)return h('article',{'aria-label':label},body);

  const showVerification=canVerify(task);
  const footer=proposedActions||selectedCommand||cancelAction||scopeActions||checkpointActions||reviewActions||showVerification||canPreviewApply||canRollback;
  return h('article',{style:taskLayout,'aria-label':label},
    h('div',{'aria-label':'任務內容',role:'region',tabIndex:0,style:{...scrollArea,flex:'1 1 auto'}},before,body),
    footer&&h('footer',{'aria-label':'任務操作',style:footerStyle},
      selectedCommand&&h('div',null,
        pending.length>1&&h('select',{'aria-label':'選擇待批准命令',value:selectedCommand.id,disabled:busy,style:selectStyle,
          onChange:e=>setCommandId(e.target.value)},
        ...pending.map(command=>h('option',{key:command.id,value:command.id},command.argv.join(' ')))),
        h('p',{style:{...wrap,margin:'4px 0'}},'驗收命令需要批准'),
        h('pre',{style:{...scrollArea,...wrap,whiteSpace:'pre-wrap',maxHeight:'70px',margin:'4px 0'}},
          JSON.stringify(selectedCommand.argv))),
      selectingMode&&proposedActions&&h('p',{style:{...muted,margin:'4px 0'}},'切換為日常交辦會關閉這份開發提案。'),
      h('div',{style:{...actionsRow,marginTop:0}},
        selectingMode&&proposedActions?modeActions:proposedActions,
        selectingMode&&proposedActions&&proposedActions.at(-1),
        selectedCommand&&commandActions(selectedCommand),cancelAction,scopeActions,checkpointActions,
        editingRevision&&review?approveRevision:reviewActions,
        editingRevision&&review&&control('返回驗收',()=>setRevisionVersion(null),{disabled:busy}),
        showVerification&&(verifyAction||previewVerifyAction),previewApplyAction,applyAction,rollbackAction)));
}

function useDialogFrame(open){
  const [frame,setFrame]=useState(null);
  useEffect(()=>{
    if(!open||typeof window==='undefined'||!window.visualViewport)return;
    // Hermes fits #root to the keyboard, but the SDK dialog portals outside #root.
    const viewport=window.visualViewport;
    const update=()=>{
      if(Math.abs(viewport.scale-1)>0.01||viewport.height<=0)return;
      const zoom=Number.parseFloat(window.getComputedStyle(document.documentElement).zoom)||1;
      setFrame({height:`${Math.max(0,viewport.height/zoom-16)}px`,top:`${(viewport.offsetTop+viewport.height/2)/zoom}px`});
    };
    update();
    viewport.addEventListener('resize',update);
    viewport.addEventListener('scroll',update);
    return()=>{
      viewport.removeEventListener('resize',update);
      viewport.removeEventListener('scroll',update);
      setFrame(null);
    };
  },[open]);
  return frame;
}

function useCompactLayout(){
  const viewport=useValue(host.state.viewport);
  const touch=typeof window!=='undefined'&&window.matchMedia?.('(any-pointer: coarse)')?.matches;
  return viewport.narrow||(viewport.width>0&&viewport.width<=900)||touch;
}

function compactDialog({title,closeLabel='關閉任務',open,onOpenChange,frame,trigger,content,width=760}){
  return h(Dialog,{open,onOpenChange},trigger,
    open&&h(DialogContent,{showCloseButton:false,bodyClassName:'flex flex-1 flex-col overflow-hidden p-0',
      'aria-describedby':undefined,
      style:{...workflowStyle,width:'min(calc(100% - 16px), '+width+'px)',height:'calc(100dvh - 16px)',
        maxWidth:'none',maxHeight:'none',...frame}},
      h('header',{style:{...box,display:'flex',justifyContent:'space-between',alignItems:'center',gap:'8px',flexShrink:0,
        paddingBlockStart:'max(8px, env(safe-area-inset-top, 0px))'}},
        h(DialogTitle,null,title),control(closeLabel,()=>onOpenChange(false))),
      h('div',{style:{...taskLayout,flex:'1 1 auto'}},content)));
}

export function GeneralGoalForm({create,busy}){
  const [open,setOpen]=useState(false);
  const [objective,setObjective]=useState(''),[mode,setMode]=useState('focused_goal');
  const [deliverables,setDeliverables]=useState([{id:1,title:'',format:'markdown',expected:''}]);
  const nextId=useRef(2);
  const newDelivery=()=>({id:nextId.current++,title:'',format:'markdown',expected:''});
  const setField=(id,field,value)=>setDeliverables(rows=>rows.map(row=>row.id===id?{...row,[field]:value}:row));
  const ready=objective.trim()&&deliverables.every(item=>item.title.trim()&&item.expected.trim());
  const inputStyle={...selectStyle,boxSizing:'border-box',display:'block',fontSize:'16px',margin:'4px 0 10px'};
  const submit=async event=>{
    event.preventDefault();
    if(busy||!ready)return;
    const draft=await create({mode,objective:objective.trim(),deliverables:deliverables.map(row=>({
      title:row.title.trim(),format:row.format,expected:row.expected.trim()
    }))});
    if(draft){
      setOpen(false);setObjective('');setMode('focused_goal');setDeliverables([newDelivery()]);
    }
  };
  return h('div',{style:{marginTop:'12px'}},
    control(open?'關閉日常 Goal 表單':'建立日常 Goal',()=>setOpen(value=>!value),
      {disabled:busy,primary:!open,'aria-expanded':open}),
    open&&h('form',{'aria-label':'日常 Goal 草稿',onSubmit:submit,style:{marginTop:'12px'}},
      h('label',null,'目標',
        h(Textarea,{value:objective,onChange:e=>setObjective(e.target.value),autoFocus:true,disabled:busy,
          rows:3,maxLength:8000,required:true,style:inputStyle})),
      h('label',null,'協作層級',
        h('select',{value:mode,onChange:e=>setMode(e.target.value),disabled:busy,style:inputStyle},
          h('option',{value:'focused_goal'},'小型 Goal'),
          h('option',{value:'full_goal'},'大型 Goal（有階段檢查點）'))),
      ...deliverables.map((row,index)=>h('fieldset',{key:row.id,disabled:busy,
        style:{minInlineSize:0,border:'1px solid var(--ui-stroke-secondary)',margin:'0 0 10px',padding:'8px'}},
        h('legend',null,`交付物 ${index+1}`),
        h('label',null,'交付物標題',h('input',{value:row.title,onChange:e=>setField(row.id,'title',e.target.value),
          maxLength:120,required:true,style:inputStyle})),
        h('label',null,'格式',h('select',{value:row.format,onChange:e=>setField(row.id,'format',e.target.value),style:inputStyle},
          h('option',{value:'markdown'},'Markdown'),h('option',{value:'html'},'靜態 HTML'))),
        h('label',null,'簽核條件',h(Textarea,{value:row.expected,onChange:e=>setField(row.id,'expected',e.target.value),
          maxLength:2000,required:true,rows:2,style:inputStyle})),
        deliverables.length>1&&control(`移除交付物 ${index+1}`,()=>setDeliverables(rows=>rows.filter(item=>item.id!==row.id))))),
      h('div',{style:actionsRow},
        control('新增交付物',()=>{
          const delivery=newDelivery();
          setDeliverables(rows=>[...rows,delivery]);
        },{disabled:busy||deliverables.length>=16}),
        control(busy?'正在保存草稿…':'建立草稿',undefined,{type:'submit',primary:true,disabled:busy||!ready}))));
}

function workspaceRoles({primary,references},removeReference){
  return h('dl',{style:{...wrap,margin:'6px 0'}},
    h('dt',{style:{fontWeight:600}},'主寫入'),
    h('dd',{style:{margin:'0 0 6px'}},primary?h('code',null,primary):h('span',{style:muted},'未設定')),
    h('dt',{style:{fontWeight:600}},'唯讀參考'),
    h('dd',{style:{margin:0}},references.length
      ?h('ul',{style:{margin:'4px 0',paddingInlineStart:'18px'}},...references.map(path=>
        h('li',{key:path},h('code',null,path),removeReference?.(path))))
      :h('span',{style:muted},'未設定')));
}

function workspaceError(error){
  const codes={
    WORKSPACE_PATH_DENIED:'這個資料夾超出可選範圍。',
    WORKSPACE_PATH_UNAVAILABLE:'資料夾已移動或無法開啟。請選擇其他資料夾。',
    WORKSPACE_MOUNT_REJECTED:'這個資料夾跨越可瀏覽的掛載邊界。請選擇其他資料夾。',
    WORKSPACE_ISOLATION_UNAVAILABLE:'目前無法驗證資料夾的掛載邊界。',
    WORKSPACE_REFERENCE_DUPLICATE:'這個資料夾已加入唯讀參考。',
    WORKSPACE_ROLES_OVERLAP:'主寫入與唯讀參考不可包含彼此。請選擇不同的資料夾。',
    WORKSPACE_INPUT_INVALID:'選取內容無法保存。一次最多可加入 16 個唯讀參考。',
    WORKSPACE_BOOKMARK_LIMIT:'書籤已滿。移除一筆後即可加入。',
  };
  const message=String(error?.message??error);
  return Object.entries(codes).find(([code])=>message.includes(code))?.[1]??'工作區暫時無法更新，請重試。';
}

function useWorkspacePicker(ctx,scope,enabled){
  const [state,setState]=useState(null),[listing,setListing]=useState(null);
  const [pending,setPending]=useState(null),[error,setError]=useState(null);
  const request=useRef(null);
  const sessionQuery=`session_id=${encodeURIComponent(scope.session)}`;
  const invoke=async(path,options,receive)=>{
    if(!enabled||!sameScope(scope)||request.current?.key===scope.key)return;
    const active={key:scope.key};
    request.current=active;
    setPending(active);
    setError(null);
    try{
      const data=await ctx.rest(path,options);
      if(sameScope(scope)&&request.current===active)receive({key:scope.key,data});
    }catch(failure){
      if(sameScope(scope)&&request.current===active)setError({key:scope.key,text:workspaceError(failure)});
    }finally{
      if(request.current===active){
        request.current=null;
        setPending(null);
      }
    }
  };
  const reload=()=>invoke(`/workspaces?${sessionQuery}`,undefined,setState);
  useEffect(()=>{
    if(enabled)void reload();
    return()=>{if(request.current?.key===scope.key)request.current=null;};
  },[scope.key,enabled]);
  return {
    state:state?.key===scope.key?state.data:null,
    listing:listing?.key===scope.key?listing.data:null,
    busy:pending?.key===scope.key,
    error:error?.key===scope.key?error.text:'',
    reload,
    browse:path=>invoke(`/workspaces/browse?${sessionQuery}${path?`&path=${encodeURIComponent(path)}`:''}`,
      undefined,setListing),
    closeBrowse:()=>setListing(null),
    select:(primary,references)=>invoke('/workspaces',{method:'PUT',body:{session_id:scope.session,primary,references}},setState),
    bookmark:(path,enabled)=>invoke('/workspaces/bookmarks',{method:'PUT',body:{session_id:scope.session,path,enabled}},setState)
  };
}

function workspacePicker(workspace,busy){
  const {state,listing,error,reload,browse,closeBrowse,select,bookmark}=workspace;
  const disabled=busy||workspace.busy;
  if(!state?.selection)return h('section',{'aria-label':'工作區',style:{marginTop:'12px'}},
    h('strong',null,'工作區'),
    h('p',{role:error?'alert':'status'},error||'正在讀取工作區…'),
    error&&control('重新讀取工作區',reload,{disabled}));
  const {selection,selection_unavailable:unavailable,bookmarks=[],recent=[]}=state;
  const {primary,references}=selection;
  const choosePrimary=path=>select(path,references.filter(ref=>ref!==path));
  const folderActions=path=>{
    const saved=bookmarks.includes(path);
    return h('div',{style:actionsRow},
      control('設為主寫入',()=>choosePrimary(path),{primary:true,disabled:disabled||path===primary}),
      control('加入唯讀參考',()=>select(primary,[...references,path]),{disabled:disabled||path===primary||references.includes(path)}),
      control(saved?'移除書籤':'加入書籤',()=>bookmark(path,!saved),{disabled}));
  };
  const quickFolders=(title,paths)=>paths.length>0&&details(title,
    h('ul',{style:{listStyle:'none',padding:0,margin:'4px 0'}},...paths.map(path=>
      h('li',{key:path,style:{...wrap,marginBottom:'6px'}},
        control(path,()=>choosePrimary(path),{disabled:disabled||path===primary,'aria-label':`設為主寫入：${path}`,
          style:{textAlign:'left',overflowWrap:'anywhere'}}),
        control('開啟',()=>browse(path),{disabled,'aria-label':`瀏覽：${path}`})))));
  return h('section',{'aria-label':'工作區',style:{...wrap,marginTop:'12px'},'aria-busy':workspace.busy},
    h('strong',null,'工作區'),
    h('p',{role:'status',style:{margin:'4px 0'}},unavailable?'有已選資料夾無法使用。':primary?'專案模式':'日常事務模式'),
    workspaceRoles(selection,path=>control('移除',()=>select(primary,references.filter(ref=>ref!==path)),
      {disabled,'aria-label':`移除唯讀參考：${path}`,style:{marginInlineStart:'6px'}})),
    error&&h('p',{role:'alert'},error),
    h('div',{style:actionsRow},
      control(listing?'關閉資料夾瀏覽':'瀏覽資料夾',listing?closeBrowse:()=>browse(),{disabled,'aria-expanded':!!listing}),
      primary&&control('清除主寫入',()=>select(null,references),{disabled}),
      unavailable&&control('確認保留可用路徑',()=>select(primary,references),{disabled})),
    listing&&h('div',{'aria-label':'可瀏覽資料夾',style:{marginTop:'10px',padding:'8px',border:'1px solid var(--ui-stroke-secondary)'}},
      listing.path&&control(listing.parent?'上一層':'回到可瀏覽根目錄',()=>browse(listing.parent),{disabled}),
      h('p',{style:{margin:'6px 0'}},listing.path?h('code',null,listing.path):'可瀏覽根目錄'),
      listing.selectable&&folderActions(listing.path),
      h('ul',{style:{...scrollArea,listStyle:'none',padding:0,margin:'6px 0',maxHeight:'280px'}},
        ...listing.directories.map(row=>h('li',{key:row.path},
          control(row.name,()=>browse(row.path),{disabled,style:{textAlign:'left',overflowWrap:'anywhere'}})))),
      listing.directories.length===0&&h('p',{style:muted},'這裡沒有可瀏覽的子資料夾。'),
      listing.truncated&&h('p',{style:muted},'此層只顯示部分項目。可輸入完整路徑前往其他資料夾。'),
      h('form',{key:listing.path,'aria-label':'開啟完整資料夾路徑',onSubmit:event=>{
        event.preventDefault();
        const path=event.currentTarget.elements.namedItem('workspace-path').value;
        if(!disabled&&path)return browse(path);
      }},
      h('label',null,'完整資料夾路徑',h('input',{name:'workspace-path',type:'text',required:true,maxLength:4096,
        disabled,autoComplete:'off',spellCheck:false,style:{...selectStyle,boxSizing:'border-box',fontSize:'16px',margin:'4px 0'}})),
      control('開啟路徑',undefined,{type:'submit',disabled}))),
    quickFolders('最近使用',recent),quickFolders('書籤',bookmarks));
}

function matchesInlineTask(task,current){
  return task.objective_id===current?.objective_id&&task.session_id===current.session_id&&
    task.approval_version===current.approval_version&&task.status===current.status&&
    task.candidate_fingerprint===current.candidate_fingerprint;
}

function documentCriterion(spec,path){
  const matches=spec?.acceptance?.filter(item=>item.type==='manual_review'&&
    item.artifact_paths?.length===1&&item.artifact_paths[0]===path)??[];
  return matches.length===1?matches[0]:null;
}

function documentReceipt(task,path){
  const criterion=documentCriterion(task.locked_spec,path);
  return criterion&&task.acceptance_results?.find(row=>row.type==='manual_review'&&row.id===criterion.id);
}

function receiptLabel(row,version){
  const prior=row?.carried_from_version??row?.evidence?.approval_version;
  if(row?.result==='passed')return Number.isSafeInteger(prior)&&prior<version?`沿用第 ${prior} 版簽核`:'已簽核';
  if(row?.result==='changes_requested')return '已退回';
  return '待簽核';
}

function savedDelivery(task){
  const receipt=task.integration;
  return task.status==='ACCEPTED'&&receipt?.kind==='profile_delivery'&&receipt.status==='APPLIED'&&
    receipt.approval_version===task.approval_version;
}

function archivedArtifact(task,version,path){
  const delivery=task.delivery_history?.find(item=>item.approval_version===version);
  const artifact=delivery?.completion?.artifacts?.find(item=>item.path===path);
  if(!delivery||!artifact)return null;
  const source={...task,status:'ACCEPTED',approval_version:version};
  return canViewArtifact(source,artifact)?{source,artifact,delivery}:null;
}

const inlineGoalStyle={...wrap,...workflowStyle,padding:'14px 16px',marginBlock:'12px',
  border:'1px solid var(--ui-stroke-secondary)',borderRadius:'12px',fontSize:'14px',lineHeight:1.55,
  boxSizing:'border-box',width:'100%',maxWidth:'48rem',minWidth:0};
const documentListStyle={listStyle:'none',padding:0,margin:'10px 0'};
const documentRowStyle={display:'flex',alignItems:'center',justifyContent:'space-between',gap:'4px 12px',
  flexWrap:'wrap',padding:'4px 0',borderTop:'1px solid var(--ui-stroke-secondary)'};
const plainButton={variant:'ghost',style:{paddingInline:'6px',textAlign:'start',justifyContent:'start',...wrap}};
const documentButton={variant:'link',style:{...plainButton.style,paddingInline:0,textDecoration:'underline'}};

function inlineGeneralGoal(task,{act,busy,adjust,showDocument,note,messages,renderCard,casePanel,alignment}){
  const draft=task.status==='DRAFT',review=task.status==='REVIEW',saved=task.status==='ACCEPTED';
  const running=['RUNNING','VERIFYING','CANCEL_REQUESTED'].includes(task.status);
  const latestSaved=task.delivery_history?.at(-1);
  const savedDocuments=latestSaved&&h('div',null,
    h('p',{style:muted},`已保存的第 ${latestSaved.approval_version} 版`),
    h('ul',{'aria-label':'已保存文件',style:documentListStyle},...latestSaved.completion.artifacts.map(item=>
      h('li',{key:item.path,style:documentRowStyle},
        control(item.label,event=>showDocument(item,item.label,event,true),documentButton)))));
  if(!draft&&!review&&!saved&&!running){
    const card=renderCard(task,false,messages);
    return savedDocuments?h('div',null,card,savedDocuments):card;
  }
  const spec=task.locked_spec??task.spec;
  const documents=spec?.artifacts??[];
  if(review&&(documents.some(item=>!documentCriterion(spec,item.path))||
    spec?.acceptance?.some(item=>item.type==='manual_review'&&item.artifact_paths?.length!==1)))
    return renderCard(task,false,messages);
  const pendingInputs=Array.isArray(spec?.pending_inputs)?spec.pending_inputs.filter(text=>typeof text==='string'&&text.trim()):[];
  const signing=documents.map(item=>documentReceipt(task,item.path));
  const signed=signing.filter(row=>row?.result==='passed').length;
  const revision=documents.find(item=>item.path===task.document_revision?.path);
  const status=draft?'草稿待確認':saved?'交付已保存':review?`已簽核 ${signed}／${documents.length} 份`:
    task.status==='CANCEL_REQUESTED'?'正在確認停止':revision?`正在修改「${revision.label??revision.path}」`:'文件準備中';
  const development=task.capabilities?.development;
  return h('section',{'aria-label':'日常 Goal',style:inlineGoalStyle,'aria-busy':busy},casePanel,
    h('small',{role:'status',style:muted},status),
    h('h3',{style:{fontSize:'16px',margin:'4px 0 8px'}},objectivePreview(task.objective)),messages,
    alignment.content,
    review&&documents.length>0&&h('p',{style:{margin:'8px 0 4px'}},canAccept(task)?
      '文件都已簽核。按「簽核並保存交付」即可從原對話再次開啟。':
      '點文件名稱查看成果。請依文件內的驗收條件確認，或寫下要修改的地方。'),
    draft&&documents.length>0&&h('p',{style:{margin:'8px 0 4px',fontWeight:600}},`預計交付 ${documents.length} 份文件`),
    !running&&documents.length>0&&h('ul',{'aria-label':'交付物',style:documentListStyle},...documents.map((item,index)=>{
      const label=item.label??item.path;
      const artifact=task.artifacts?.find(row=>row.path===item.path);
      return h('li',{key:item.path,style:documentRowStyle},
        draft?h('div',{style:{paddingBlock:'5px'}},h('strong',null,label),
          documentCriterion(spec,item.path)?.expected&&h('div',{style:muted},documentCriterion(spec,item.path).expected)):
          canViewArtifact(task,artifact)?control(label,event=>showDocument(artifact,label,event),documentButton):h('strong',null,label),
        !draft&&h('small',{style:muted},canViewArtifact(task,artifact)?receiptLabel(signing[index],task.approval_version):'暫時無法開啟'));
    })),
    draft&&pendingInputs.length>0&&h('div',null,h('strong',null,'待補資料'),
      h('ul',{style:{paddingInlineStart:'18px',marginBlock:'4px 8px'}},...pendingInputs.map((text,index)=>h('li',{key:index},text)))),
    draft&&task.goal_alignment&&dailyGoalFields[task.mode]&&details('規格與驗收',
      goalSpecification(task,dailyGoalFields[task.mode],
        item=>h('div',null,h('p',null,item.steps),h('p',{style:muted},item.expected)),
        path=>h('p',{key:path,style:muted},documents.find(item=>item.path===path)?.label??path))),
    draft&&task.provider&&h('p',{style:muted},
      [sourceLabel(task.provider),task.model,task.reasoning_effort].filter(Boolean).join(' · ')),
    draft&&task.goal_alignment&&task.limits&&h('p',{style:muted},
      `本卡上限 ${task.limits.max_requests} 次模型請求 · 有效執行 ${task.limits.max_seconds} 秒`),
    draft&&task.spec_ready!==true&&h('p',{style:muted},'請補充交付內容與驗收方式。'),
    draft&&development?.ready!==true&&h('p',{style:muted},capabilityMessage(development)),
    alignment.unsavedActions&&unsavedGoalActionsHint(),
    draft&&h('div',{style:actionsRow},
      control('確認開工',()=>act(task,'lock_goal'),{primary:true,
        disabled:busy||task.spec_ready!==true||development?.ready!==true||alignment.unsavedActions||alignment.unsavedPreference}),
      control('調整需求',adjust,{disabled:busy||alignment.unsavedPreference}),draftSubscriptionControl(task,act,busy)),
    draft&&note&&h('p',{role:'status',style:muted},'請在這個對話補充修改內容，確認後自行送出。'),
    running&&h('div',null,h('p',{style:muted},'完成後可在這則回覆開啟文件。'),
      task.status!=='CANCEL_REQUESTED'&&control('取消這個任務',()=>act(task,'cancel'),{disabled:busy})),
    running&&savedDocuments,
    review&&canAccept(task)&&control('簽核並保存交付',()=>act(task,'accept'),
      {primary:true,disabled:busy||alignment.unsavedActions}));
}

function documentMatches(task,target){
  if(task?.workspace_mode!=='general'||task.session_id!==target.scope.session||task.objective_id!==target.taskId)return false;
  const artifact=task.artifacts?.find(item=>item.path===target.path);
  return canViewArtifact(task,artifact)&&artifactKey(task,artifact)===target.id;
}

function documentView(task,target,version){
  if(task?.workspace_mode!=='general'||task.session_id!==target.scope.session||task.objective_id!==target.taskId)return null;
  if(version!==null)return archivedArtifact(task,version,target.path);
  return documentMatches(task,target)
    ?{source:task,artifact:task.artifacts.find(item=>item.path===target.path)}:null;
}

const documentLayout={width:'min(100%, 760px)',marginInline:'auto',padding:'clamp(12px, 3vw, 32px)',
  boxSizing:'border-box',...wrap,fontSize:'15px',lineHeight:1.65};

function documentDiff(diff){
  let inHunk=false;
  const lines=diff.split(/(?<=\n)/).map((line,index)=>{
    if(line.startsWith('@@'))inHunk=true;
    if(inHunk&&line.startsWith('+'))return h('span',{key:index,style:{color:'var(--ui-diff-add-foreground)'}},line);
    if(inHunk&&line.startsWith('-'))return h('span',{key:index,style:{color:'var(--ui-diff-remove-foreground)'}},line);
    return line;
  });
  return patchPreview(h('code',null,lines),true);
}

function DocumentReview({ctx,target,close,inline=false,isOpen}){
  const scope=useScope();
  const [snapshot,setSnapshot]=useState(null),[issue,setIssue]=useState(null),[notice,setNotice]=useState(null);
  const [mode,setMode]=useState('document'),[feedback,setFeedback]=useState(null),[busy,setBusy]=useState(false);
  const [viewingVersion,setViewingVersion]=useState(target.saved?target.version:null);
  const latest=useRef(null),operation=useRef(false),closed=useRef(false),mounted=useRef(false),generation=useRef(0);
  const live=()=>mounted.current&&!closed.current&&(!isOpen||isOpen())&&sameScope(target.scope);
  const readTask=()=>ctx.rest(`/tasks/${encodeURIComponent(target.taskId)}?session_id=${encodeURIComponent(target.scope.session)}`);
  const update=(task,value)=>{
    latest.current={task,value};
    setSnapshot(latest.current);
  };
  useEffect(()=>{
    if(scope.key!==target.scope.key||closed.current)return;
    mounted.current=true;
    let alive=true,polling=false;
    const refresh=async()=>{
      if(!live()||operation.current||polling)return;
      polling=true;
      const started=generation.current;
      const fresh=()=>alive&&live()&&started===generation.current;
      try{
        const task=await readTask();
        if(!fresh())return;
        const view=documentView(task,target,viewingVersion);
        if(!view){update(task,null);return;}
        const cached=latest.current?.value;
        const value=matchesArtifact(cached,view.artifact)?cached:await performArtifactRead(ctx,target.scope,view.source,view.artifact);
        if(fresh()&&value){update(task,value);setIssue(null);}
      }catch(error){
        if(fresh()){
          latest.current=null;setSnapshot(null);setIssue(actionFailure(error));
        }
      }finally{polling=false;}
    };
    void refresh();const timer=setInterval(refresh,1500);
    return()=>{alive=false;mounted.current=false;clearInterval(timer);};
  },[scope.key,target.id,viewingVersion]);
  const decision=async(row,kind,comment='')=>{
    if(!live()||operation.current||viewingVersion!==null||!latest.current?.value)return;
    const previous=latest.current;
    const currentRow=documentReceipt(previous.task,target.path);
    if(!currentRow||currentRow.review_token!==row.review_token||currentRow.result!==row.result)return;
    operation.current=true;generation.current++;setBusy(true);setNotice(null);
    try{
      const task=await readTask();
      if(!live())return;
      if(!documentMatches(task,target)||(kind==='revise_saved_document'?!savedDelivery(task):task.status!=='REVIEW')){
        update(task,null);throw new Error('ARTIFACT_CHANGED');
      }
      const current=documentReceipt(task,target.path);
      update(task,previous.value);
      if(!current||current.review_token!==row.review_token||current.result!==row.result)
        throw new Error('MANUAL_REVIEW_STALE');
      const identity={review_id:current.id,review_token:current.review_token};
      if(kind==='revise_saved_document'){
        const revised=await performAction(ctx,target.scope,task,kind,{...identity,comment});
        if(revised&&live()){
          update(revised,null);
          setFeedback(null);
        }
        return;
      }
      if(kind==='resume'){
        const revised=await performAction(ctx,target.scope,task,'revise_manual',identity);
        if(revised&&live())update(revised,null);
        return;
      }
      const result=await performAction(ctx,target.scope,task,'manual_review',{...identity,verdict:kind,comment});
      if(!live()||!result)return;
      if(!documentMatches(result,target)){
        update(result,null);throw new Error('ARTIFACT_CHANGED');
      }
      update({...result,capabilities:result.capabilities??task.capabilities},previous.value);
      setFeedback(null);
      if(kind==='changes_requested'){
        const receipt=documentReceipt(result,target.path);
        if(receipt?.result!=='changes_requested'||receipt.evidence?.comment!==comment||
           receipt.evidence.submitted_token!==row.review_token||!shaPattern.test(receipt.review_token??''))
          throw new Error('MANUAL_REVIEW_STALE');
        const revised=await performAction(ctx,target.scope,result,'revise_manual',
          {review_id:receipt.id,review_token:receipt.review_token});
        if(revised&&live())update(revised,null);
      }
    }catch(error){if(live())setNotice(actionFailure(error));}
    finally{operation.current=false;setBusy(false);}
  };
  const leave=()=>{closed.current=true;close();};
  const permitted=scope.key===target.scope.key&&sameScope(target.scope);
  const task=permitted?snapshot?.task:null;
  const view=documentView(task,target,viewingVersion);
  const value=view&&matchesArtifact(snapshot?.value,view.artifact)?snapshot.value:null;
  const criterion=documentCriterion(task?.locked_spec,target.path);
  const archivedEvidence=view?.delivery?.completion?.manual_reviews?.find(item=>item.review_id===criterion?.id);
  const row=value&&(view.delivery?{result:archivedEvidence?.verdict,evidence:archivedEvidence}:documentReceipt(task,target.path));
  const tokenValid=shaPattern.test(row?.review_token??'');
  const editable=task?.status==='REVIEW'&&tokenValid&&row.result==='pending';
  const resumable=task?.status==='REVIEW'&&tokenValid&&row.result==='changes_requested'&&!!row.evidence?.id;
  const revisable=task&&savedDelivery(task)&&tokenValid&&row.result==='passed';
  const form=(editable||revisable)&&feedback?.token===row.review_token;
  const allowedToRevise=task?.capabilities?.development?.ready===true;
  const revisionRunning=task?.status==='RUNNING'&&task.document_revision?.path===target.path;
  const pageState=!permitted?'請回到這份文件所屬的對話。':issue?null:
    revisionRunning?'已開始修改，進度會更新在原對話。':task&&!view?'交付物已更新，請返回對話開啟目前版本。':
    !value?'正在讀取文件…':null;
  const artifact=view?.artifact;
  const carriedVersion=[value?.carried_from_version,artifact?.carried_from_version].find(version=>
    Number.isSafeInteger(version)&&version>0&&version<value?.version);
  const contentVersion=carriedVersion??value?.version;
  const diff=!view?.delivery&&!carriedVersion&&task?.document_revision?.path===target.path&&
    typeof value?.round_diff==='string'&&value.round_diff.trim()?value.round_diff:null;
  const history=task?.delivery_history?.filter(item=>archivedArtifact(task,item.approval_version,target.path))??[];
  const selectVersion=version=>{
    setViewingVersion(version);setMode('document');setFeedback(null);setNotice(null);setIssue(null);
  };
  return h('section',{'aria-label':`文件預覽 ${target.label}`,style:inline?inlineGoalStyle:{...taskLayout,...workflowStyle}},
    h('div',{style:inline?{}:scrollArea},h('div',{style:inline?{}:documentLayout},
      control('返回對話',leave,plainButton),
      h('h2',{style:{margin:'8px 0',fontSize:'22px'}},target.label),
      pageState&&h('p',{role:'status',style:muted},pageState),
      permitted&&issue&&h('p',{role:'alert'},issue),
      permitted&&notice&&h('p',{role:'alert'},notice),
      history.length>0&&h('div',{'aria-label':'已保存版本',role:'group',style:actionsRow},
        viewingVersion!==null&&documentMatches(task,target)&&control('目前版本',()=>selectVersion(null),{disabled:busy}),
        ...history.map(item=>control(`第 ${item.approval_version} 版收據`,()=>selectVersion(item.approval_version),
          {key:item.approval_version,'aria-pressed':viewingVersion===item.approval_version,disabled:busy}))),
      value&&h('div',null,
        h('p',{role:'status',style:muted},`第 ${contentVersion} 版 · ${receiptLabel(row,view.source.approval_version)}`),
        view.delivery&&details('保存收據',h('div',null,
          h('p',{style:muted},`交付第 ${view.source.approval_version} 版`,
            view.delivery.integration?.applied_at>0&&` · ${new Date(view.delivery.integration.applied_at*1000).toLocaleString()}`),
          h('p',{style:muted},'文件 SHA-256 ',h('code',null,value.sha256)))),
        diff&&h('div',{'aria-label':'文件檢視',role:'group',style:actionsRow},
          control('文件',()=>setMode('document'),{'aria-pressed':mode==='document',variant:mode==='document'?'secondary':'ghost'}),
          control('Diff',()=>setMode('diff'),{'aria-pressed':mode==='diff',variant:mode==='diff'?'secondary':'ghost'})),
        h('div',{style:{margin:'14px 0',minWidth:0,overflowX:'auto'}},
          diff&&mode==='diff'?documentDiff(diff):artifactContent(value,target.label)),
        criterion?.expected&&h('section',{'aria-label':'這份文件的驗收條件',style:box},
          h('strong',null,'這份文件的驗收條件'),h('p',{style:{whiteSpace:'pre-wrap',margin:'6px 0 0'}},criterion.expected)),
        row?.evidence?.comment&&h('p',{style:{whiteSpace:'pre-wrap'}},row.evidence.comment),
        form&&h('div',null,h('label',null,'要修改的地方',
          h(Textarea,{rows:3,autoFocus:true,maxLength:2000,disabled:busy,value:feedback.text,
            style:{width:'100%',fontSize:'16px'},onChange:event=>setFeedback({token:row.review_token,text:event.target.value})})),
          h('div',{style:actionsRow},
            control(revisable?'送出並開始修訂':'送出修改意見',
              ()=>decision(row,revisable?'revise_saved_document':'changes_requested',feedback.text.trim()),
              {primary:true,disabled:busy||!allowedToRevise||!feedback.text.trim()}),
            control('取消',()=>setFeedback(null),{disabled:busy}))),
        !form&&editable&&h('div',{style:actionsRow},
          control('確認簽核',()=>decision(row,'passed'),{primary:true,disabled:busy}),
          control('退回修改',()=>setFeedback({token:row.review_token,text:''}),{disabled:busy||!allowedToRevise})),
        !form&&revisable&&control('提出修訂',()=>setFeedback({token:row.review_token,text:''}),
          {disabled:busy||!allowedToRevise}),
        resumable&&control('繼續修改',()=>decision(row,'resume'),{primary:true,disabled:busy||!allowedToRevise})))));
}

function workspaceOpener(ctx){
  if(typeof host.openWorkspace!=='function')return null;
  let active=null;
  ctx.onDispose?.(()=>active?.close());
  return (id,title,render,onClose)=>{
    const key=`wisp-core:${id}`;
    if(active?.key===key&&host.paneVisibility?.(`plugin-workspace:${key}`).get()!==false)return true;
    active?.close();
    const tab={key,close:null};
    const isOpen=()=>active===tab;
    try{
      tab.close=host.openWorkspace(key,{title,dock:{pane:'workspace',pos:'center',before:'workspace'},
        render:()=>render(()=>{if(isOpen())tab.close();},isOpen),onClose:()=>{
          if(isOpen())active=null;
          onClose?.();
        }});
      active=tab;
      return true;
    }catch{
      return false;
    }
  };
}

function WorkspaceTools({ctx,openWorkspace,close}){
  const [view,setView]=useState('workspace');
  const views={workspace:'工作區',gmail:'Wisp Gmail',memories:'Goal 偏好'};
  return h('div',{style:taskLayout},
    h('nav',{'aria-label':'Wisp 工具',style:{...box,...actionsRow,marginTop:0}},
      control('返回對話',close,plainButton),
      ...Object.entries(views).map(([id,label])=>control(label,()=>setView(id),{key:id,
        'aria-pressed':view===id,variant:view===id?'secondary':'ghost'}))),
    h('div',{style:{flex:'1 1 auto',minHeight:0}},view==='gmail'?h(GmailWorkflow,{ctx}):
      view==='memories'?h(MemoryManager,{ctx}):h(Workflow,{ctx,openWorkspace})));
}

function WorkspaceEntry({ctx,openWorkspace}={}){
  const open=()=>{
    if(!openWorkspace){host.revealPane?.('wisp-core:workflow');return;}
    if(!openWorkspace('workflow','Wisp',close=>h(WorkspaceTools,{ctx,openWorkspace,close})))
      host.notify?.({kind:'error',message:'無法開啟 Wisp 工作區。請重試。'});
  };
  return control('Wisp',open,{variant:'ghost',title:'查看這段對話的目標與任務',style:{paddingInline:'8px'}});
}

async function projectPage(ctx,{offset=0,focused='',archived=false}={}){
  const params=new URLSearchParams({offset:String(offset)});
  if(focused)params.set('focused',focused);
  if(archived)params.set('archived','true');
  const result=await ctx.rest(`/conversation-projects?${params}`);
  if(result.project_schema===2||typeof host.request!=='function')return result;
  try{
    const {projects}=await host.request('projects.tree',{});
    const owners=new Map();
    for(const project of projects){
      if(project.isNoProject)continue;
      for(const id of project.sessionIds??[])owners.set(id,project);
    }
    const describe=row=>{
      const project=row&&(owners.get(row.id)??owners.get(row.key));
      return project?{...row,project:project.label,group:`hermes:${project.id}`,source:'hermes',
        legacyLabel:row.source==='manual'?(row.project??'未分類'):null}:row;
    };
    return {...result,items:result.items.map(describe),focused:describe(result.focused),owners};
  }catch{
    return result;
  }
}

function projectAssignment(session,mode,label,group,explicit){
  return {session_id:session,mode,
    ...(mode==='named'?{label,...(explicit&&group?{group}:{})}:{}),
    ...(explicit?{select:true}:{})};
}

function registerNativeProjectHome(ctx){
  if(!window.wispDesktop||window.location.protocol!=='file:'||window.top!==window)return;
  const check=scope=>{
    if(scope!==caseNoticeScope())throw new Error('WISP_HOME_PROFILE_CHANGED');
  };
  const checkSession=(scope,session)=>{
    check(scope);
    if(typeof session!=='string'||!session||session.length>256)throw new Error('WISP_HOME_SESSION_INVALID');
  };
  let draft;
  const bridge=Object.freeze({
    scope:caseNoticeScope,
    currentSession(){
      const scope=currentScope();
      return sameScope(scope)?scope.session:null;
    },
    async list(scope,offset,archived){
      check(scope);
      if(!Number.isSafeInteger(offset)||offset<0)throw new Error('WISP_HOME_PAGE_INVALID');
      const page=await projectPage(ctx,{offset,archived:archived===true});
      check(scope);
      return page;
    },
    async folds(scope,body){
      check(scope);
      const result=await ctx.rest('/project-folds',body?{method:'PUT',body}:undefined);
      check(scope);
      return result;
    },
    async review(scope,session,offset=0){
      checkSession(scope,session);
      if(!Number.isSafeInteger(offset)||offset<0)throw new Error('WISP_HOME_PAGE_INVALID');
      const path=`/conversation-review?session_id=${encodeURIComponent(session)}`;
      const result=await ctx.rest(offset?`${path}&offset=${offset}`:path);
      check(scope);
      const pageSize=6;
      if(result?.session_id!==session||!Array.isArray(result.tasks)||result.tasks.length>pageSize)
        throw new Error('WISP_HOME_REVIEW_INVALID');
      // Older workspaces may omit pagination fields, but only on the initial GET.
      const legacy=offset===0&&!Object.hasOwn(result,'next_offset');
      if(typeof result.more!=='boolean'&&!(legacy&&!Object.hasOwn(result,'more')))
        throw new Error('WISP_HOME_REVIEW_INVALID');
      if(!legacy){
        const next=result.next_offset;
        if(result.more ? result.tasks.length!==pageSize||!Number.isSafeInteger(next)||next!==offset+pageSize : next!==null)
          throw new Error('WISP_HOME_REVIEW_INVALID');
      }
      return result;
    },
    async open(scope,session){
      checkSession(scope,session);
      await host.openSession(session,{profile:host.state.profile.get()||undefined});
    },
    async create(scope,target){
      check(scope);
      const project=target?.project?.trim();
      const group=target?.group;
      const mode=group===null?'unfiled':'named';
      if(target&&mode==='named'&&(!project||project.length>80||(group!==undefined&&typeof group!=='string')))
        throw new Error('WISP_HOME_PROJECT_INVALID');
      if(draft?.busy)throw new Error('WISP_HOME_CREATE_PENDING');
      const intent=JSON.stringify([scope,mode,group,project]);
      if(draft?.intent!==intent)draft={intent,id:crypto.randomUUID()};
      const request=draft;
      request.busy=true;
      try{
        if(!request.session){
          const result=await host.request('session.create',{source:'desktop',idempotency_key:request.id,
            ...(host.state.profile.get()?{profile:host.state.profile.get()}:{})});
          if(typeof result?.stored_session_id!=='string'||!result.stored_session_id)
            throw new Error('WISP_HOME_SESSION_INVALID');
          request.session=result.stored_session_id;
        }
        check(scope);
        if(target&&!request.assigned){
          const body=projectAssignment(request.session,mode,project,group,true);
          await ctx.rest('/conversation-projects',{method:'PUT',body:{...body,pending:true}});
          request.assigned=true;
          check(scope);
        }
        await bridge.open(scope,request.session);
        if(draft===request)draft=null;
      }finally{
        request.busy=false;
      }
    },
    settings(){
      host.navigate('/settings');
    }
  });
  window.wispHomeProjects=bridge;
  window.dispatchEvent(new Event('wisp-home-projects-change'));
  ctx.onDispose?.(()=>{
    if(window.wispHomeProjects!==bridge)return;
    delete window.wispHomeProjects;
    window.dispatchEvent(new Event('wisp-home-projects-change'));
  });
}

function conversationGroups(items, query){
  const groups=new Map();
  const search=query.trim().toLocaleLowerCase();
  for(const row of items){
    const title=row.title||'未命名對話';
    const project=row.project||'未分類';
    if(search&&![title,project,row.summary,row.legacyLabel,row.category||'未設類別'].some(text=>text?.toLocaleLowerCase().includes(search)))continue;
    if(!groups.has(row.group))groups.set(row.group,{id:row.group,project,category:row.category,category_key:row.category_key,rows:[]});
    groups.get(row.group).rows.push({...row,title});
  }
  return [...groups.values()].sort((left,right)=>Number(left.id===null)-Number(right.id===null));
}

const overviewRow={display:'flex',justifyContent:'space-between',alignItems:'center',gap:'12px'};
const overviewRule='1px solid var(--ui-stroke-secondary)';
const overviewHeading={margin:0,fontSize:'18px',fontWeight:600};
const overviewMeta={...muted,fontSize:'14px'};
const overviewTabs={all:'全部',decision:'待決定',running:'進行中',failed:'未通過',team:'可分工'};

// A category belongs to a project, independently of its conversations or folder access.
const suggestedCategories=['AI 與開發','研究與寫作','系統與服務','生活與財務','創作與興趣'];
const categoryField={...selectStyle,minWidth:0,fontSize:'16px',borderRadius:'8px',boxSizing:'border-box'};

function useCategories(ctx,scope,projects,onSaved){
  const [filter,setFilter]=useState(null);
  const [draft,setDraft]=useState(null);
  const pending=useRef(null);
  const current=draft?.scope===scope?draft:null;
  const categories=[...new Set(projects.map(p=>p.category||''))].sort((a,b)=>Number(!a)-Number(!b));
  const choices=[...new Set([...suggestedCategories,...categories.filter(Boolean)])];
  const active=filter?.scope===scope&&categories.includes(filter.name)?filter.name:null;
  const enabled=projects.some(p=>p.category_key);
  const reset=()=>{setDraft(null);setFilter(null);};
  const matches=p=>active===null||active===(p.category||'');
  const picker=enabled&&h('select',{'aria-label':'篩選專案類別',disabled:current?.saving,style:{...categoryField,width:'auto',maxWidth:'55%'},
    value:active===null?'*':active?'='+active:'',onChange:e=>{
      const value=e.target.value;
      setFilter(value==='*'?null:{scope,name:value.slice(1)});setDraft(null);
    }},
    h('option',{value:'*'},'全部類別'),
    ...categories.map(name=>h('option',{key:name,value:name?'='+name:''},name||'未設類別')));
  const button=p=>p.category_key&&control('更改類別',()=>{
    setDraft({scope,key:p.category_key,choice:p.category||'',name:''});
  },{variant:'ghost',disabled:!!current?.saving,'aria-label':'更改「'+p.project+'」的類別',
    'aria-expanded':current?.key===p.category_key,style:{flexShrink:0,paddingInline:'8px',fontSize:'14px'}});
  const editor=p=>{
    if(!current||current.key!==p.category_key)return null;
    const custom=current.choice===null;
    const name=custom?current.name.trim():current.choice;
    const save=async event=>{
      event.preventDefault();
      if(pending.current||scope!==caseNoticeScope()||(!name&&custom))return;
      const body={category_key:current.key,category:name};
      pending.current=body;
      setDraft({...current,saving:true,error:false});
      try{
        const saved=await ctx.rest('/project-category',{method:'PUT',body});
        if(scope!==caseNoticeScope())return;
        if(saved?.category_key!==body.category_key||saved.category!==name.normalize('NFC'))throw Error();
        onSaved(saved);
        reset();
      }catch{
        if(scope===caseNoticeScope())setDraft({...current,saving:false,error:true});
      }finally{pending.current=null;}
    };
    return h('form',{onSubmit:save,'aria-label':'更改專案類別',style:{marginBlock:'8px 16px'}},
      h('label',null,'專案類別',h('select',{style:{...categoryField,display:'block',marginTop:'4px'},
        disabled:current.saving,value:custom?'*':name?'='+name:'',onChange:event=>{
          const value=event.target.value;
          setDraft({...current,choice:value==='*'?null:value.slice(1),error:false});
        }},
        h('option',{value:''},'未設類別'),
        ...choices.map(choice=>h('option',{key:choice,value:'='+choice},choice)),
        h('option',{value:'*'},'自訂類別…'))),
      custom&&h('label',{style:{display:'block',marginTop:'8px'}},'類別名稱（最多 20 字）',
        h('input',{autoFocus:true,required:true,maxLength:20,style:categoryField,value:current.name,
          disabled:current.saving,onChange:e=>setDraft({...current,name:e.target.value,error:false})})),
      current.error&&h('p',{role:'alert'},'類別未能確認。請檢查名稱或重新開啟專案。'),
      h('div',{style:actionsRow},control(current.saving?'儲存中…':'儲存類別',undefined,
        {type:'submit',primary:true,disabled:current.saving||(custom&&!name)||name===(p.category||'')}),
        control('取消',()=>setDraft(null),{disabled:current.saving,variant:'ghost'})));
  };
  function sections(rows,render){
    if(!enabled)return rows.map(render).filter(Boolean);
    const sections=new Map();
    for(const project of rows){
      if(!matches(project))continue;
      const row=render(project);
      if(!row)continue;
      const name=project.category||'';
      if(!sections.has(name))sections.set(name,[]);
      sections.get(name).push(row);
    }
    return categories.filter(name=>sections.has(name)).map(name=>{
      const entries=sections.get(name);
      return h('section',{key:name,'aria-label':name||'未設類別'},
        h('div',{style:{...overviewRow,marginTop:'14px',background:'var(--ui-bg-secondary)',padding:'7px 12px',
          borderRadius:'6px',fontSize:'14px'}},
          h('strong',{style:wrap},name||'未設類別'),
          h('span',{style:{...muted,flexShrink:0}},entries.length+' 組')),
        ...entries);
    });
  }
  return {picker,button,editor,sections,reset,matches};
}

function projectRows(project,filter,visit,busy,category){
  const counts=project.counts;
  const items=project.items.filter(item=>filter==='all'||(filter==='team'?item.team_available:item.state===filter));
  if(filter!=='all'&&!items.length)return null;
  const title=project.project||'未分類';
  const row={...touchTarget,...wrap,...overviewRow,background:'transparent',color:'inherit',border:0,
    cursor:'pointer',width:'100%',padding:'10px 0',textAlign:'left',font:'inherit'};
  const card=item=>h('button',{key:item.objective_id,type:'button',style:row,disabled:busy,
    onClick:()=>visit(item.session_id,item)},
    h('span',{style:{minWidth:0}},h('span',{style:{display:'block',fontWeight:500}},item.title),
      h('span',{style:overviewMeta},[item.summary,item.state==='running'&&item.model,
        item.updated_at&&quotaTime(item.updated_at)].filter(Boolean).join(' · '))),
    h('span',{style:{fontSize:'14px',flexShrink:0}},item.team_available?'預覽分工 ›':'看原卡 ›'));
  return h('section',{key:project.group??'',style:{borderBottom:overviewRule,paddingBlock:'12px'},'aria-label':title},
    h('div',{style:overviewRow},
      h('div',{style:{...overviewRow,flexWrap:'wrap',gap:'2px 12px'}},h('h3',{style:{...overviewHeading,...wrap}},title),
        h('span',{style:overviewMeta},counts.conversations+' 段對話')),
      category.button(project)),
    category.editor(project),
    counts.tasks>0&&h('div',{style:overviewMeta},[
      counts.decision&&counts.decision+' 待決定',counts.running&&counts.running+' 進行中',
      counts.failed&&counts.failed+' 未通過',counts.completed+' / '+counts.tasks+' 張已完成'
    ].filter(Boolean).join(' · ')),
    items.length?card(items[0]):h('button',{type:'button',style:row,disabled:busy,onClick:()=>visit(project.session_id)},
      h('span',null,project.title,h('span',{style:{...overviewMeta,display:'block'}},'還沒有任務卡')),
      h('span',{style:{fontSize:'14px',flexShrink:0}},'開對話 ›')),
    items.length>1&&h('details',null,h('summary',{style:{...overviewMeta,cursor:'pointer',lineHeight:'44px'}},
      '其餘 '+(items.length-1)+' 張任務卡'),...items.slice(1).map(card)));
}

// Read the two sources separately. A slow provider must never hold up the
// local project list. Only a visible overview polls, and only for local data.
function useOverviewRead(ctx,scopeKey,enabled,quota){
  const [result,setResult]=useState(null),[generation,refresh]=useState(0);
  useEffect(()=>{
    if(!enabled)return;
    let alive=true,pending=false;
    const current=()=>alive&&caseNoticeScope()===scopeKey;
    const read=async()=>{
      if(!current()||pending||globalThis.document?.hidden)return;
      pending=true;
      if(quota)setResult({scopeKey,loading:true});
      try{
        const value=await (quota?ctx.rest('/subscriptions/limits',{method:'POST',body:{}}):ctx.rest('/project-progress'));
        if(quota?(!value?.codex||!value?.gemini):(!Array.isArray(value?.projects)||!value.totals))throw Error();
        if(current())setResult({scopeKey,value,at:Date.now()});
      }catch{
        if(current())setResult({scopeKey,error:true});
      }finally{pending=false;}
    };
    void read();
    const timer=quota?null:setInterval(read,15000);
    globalThis.document?.addEventListener?.('visibilitychange',read);
    return()=>{
      alive=false;
      if(timer!==null)clearInterval(timer);
      globalThis.document?.removeEventListener?.('visibilitychange',read);
    };
  },[scopeKey,enabled,generation,quota,ctx]);
  return [enabled&&result?.scopeKey===scopeKey?result:null,()=>refresh(n=>n+1)];
}

function ProjectOverview({ctx,entry}){
  const scope=useScope(),key=caseNoticeScope();
  const [open,setOpen]=useState(entry.auto),[filter,setFilter]=useState('all');
  const [target,setTarget]=useState(null),[problem,setProblem]=useState(null);
  const pending=useRef(null);
  const [opening,setOpening]=useState(null);
  const frame=useDialogFrame(open);
  const selected=target?.key===key?target:null;
  const [progress,refresh]=useOverviewRead(ctx,key,open&&!selected,false);
  const [usage,refreshUsage]=useOverviewRead(ctx,key,open&&!selected,true);
  const category=useCategories(ctx,key,progress?.value?.projects??[],refresh);
  useEffect(()=>{entry.auto=false;},[entry]);
  // Hermes can remount the composer while openSession is resolving. Carry
  // only the destination IDs across that transition, never a card or approval.
  useEffect(()=>{
    const next=entry.handoff;
    if(!next)return;
    if(next.key!==key||next.until<Date.now()){entry.handoff=null;return;}
    if(scope.session!==next.session||!sameScope(scope))return;
    setTarget(next);setOpen(true);
  },[entry,key,scope.key]);
  const changeOpen=next=>{
    entry.handoff=null;pending.current=null;setOpening(null);setTarget(null);setProblem(null);setOpen(next);
    category.reset();
  };
  const visit=async(session,item)=>{
    if(pending.current||!session||key!==caseNoticeScope())return;
    const request={key,session,item:item&&{objective_id:item.objective_id},until:Date.now()+15000};
    entry.handoff=item?request:null;
    pending.current=request;setOpening(request);setProblem(null);
    try{
      if(scope.session!==session||!sameScope(scope))
        await host.openSession(session,{profile:scope.profile||undefined});
      if(key!==caseNoticeScope()||pending.current!==request)return;
      const focused=currentScope();
      if(!item){changeOpen(false);return;}
      if(!sameScope(focused)||focused.session!==session)throw Error();
      setTarget(request);
    }catch{
      if(entry.handoff===request)entry.handoff=null;
      if(key===caseNoticeScope()&&pending.current===request)setProblem({key,item});
    }finally{if(pending.current===request){pending.current=null;setOpening(null);}}
  };
  const data=progress?.value,totals=data?.totals;
  const rows=category.sections(data?.projects??[],p=>projectRows(p,filter,visit,opening?.key===key,category));
  const description=totals?(totals.decision?'有 '+totals.decision+' 張卡等你決定':'目前沒有待決定的卡')+
    ' · '+totals.running+' 張進行中':null;
  const error=problem?.key===key&&problem;
  const content=selected?
    (scope.session===selected.session&&sameScope(scope)?
      h(Workflow,{ctx,taskId:selected.item.objective_id,sessionId:selected.session,fromOverview:true}):
      h('p',{style:box,role:'alert'},'目前對話已切換。請返回總覽重新選取。')):
    h('div',{style:{...scrollArea,...wrap,padding:'16px clamp(16px,3vw,30px) max(24px,env(safe-area-inset-bottom))',
      fontSize:'16px',lineHeight:1.55,fontVariantNumeric:'tabular-nums'}},
      h('div',{style:{...overviewRow,marginBottom:'12px'}},
        h('div',null,h('h1',{style:{fontSize:'24px',fontWeight:600,margin:0}},'工作總覽'),
          description&&h('p',{style:{margin:'4px 0',...overviewMeta}},description)),
        control(usage?.loading?'更新中…':'重新整理',()=>{refresh();refreshUsage();},
          {disabled:!!usage?.loading,style:{flexShrink:0}})),
      h('section',{'aria-label':'訂閱',style:{paddingBlock:'12px',borderBlock:overviewRule}},
        h('h2',{style:overviewHeading},'訂閱剩餘額度'),
        usage?.error?h('p',{role:'alert'},'額度暫時讀取失敗，請重新整理。'):
          usage?.value?quotaView(usage.value,true):h('p',{role:'status',style:overviewMeta},'正在向 Codex 和 Gemini 查詢額度…'),
        h('div',{style:overviewMeta},'只計目前主機的訂閱，派工前會重查額度。'),
        data&&(data.gpus?.length?data.gpus.map((gpu,i)=>h('div',{key:i,style:{...overviewMeta,marginTop:'6px'}},
          gpu.name+' 使用率 '+gpu.percent+'% · 顯示記憶體 '+(gpu.used_mib/1024).toFixed(1)+' / '+
            (gpu.total_mib/1024).toFixed(1)+' GiB')):h('div',{style:overviewMeta},'目前主機未回報 GPU 使用率。'))),
      h('div',{style:{...overviewRow,marginTop:'20px'}},
        h('h2',{style:overviewHeading},'專案進度'),
        category.picker),
      data&&h('div',{style:overviewMeta},'共 '+data.projects.length+' 組 · '+new Date(progress.at).toLocaleTimeString('zh-TW')+' 更新'),
      error&&h('p',{role:'alert'},'無法開啟原對話，請確認工作區。',error.item?.conversation_id&&error.item.conversation_id!==error.item.session_id&&
        control('開啟接續對話',()=>visit(error.item.conversation_id))),
      progress?.error?h('p',{role:'alert'},'專案暫時讀取失敗。',control('重試',refresh)):
        !data?h('p',{role:'status'},'正在整理任務卡…'):
        !data.projects.length?h('p',{style:overviewMeta},'這個工作區還沒有未封存的對話。'):
        h('div',null,
          h('div',{role:'group','aria-label':'篩選任務',style:{display:'flex',flexWrap:'wrap',gap:'0 14px',borderBottom:overviewRule}},
            ...Object.entries(overviewTabs).map(([id,label])=>h('button',{key:id,type:'button','aria-pressed':id===filter,
              style:{...touchTarget,border:0,borderBottom:'2px solid '+(id===filter?'currentColor':'transparent'),
                background:'transparent',borderRadius:0,color:'inherit',fontSize:'15px',cursor:'pointer',fontWeight:id===filter?600:400,padding:0},
              onClick:()=>setFilter(id)},label))),
          filter==='team'&&rows.length>0&&h('p',{style:overviewMeta},'選一張卡預覽自動分工。批准整批後，Wisp 會依可用額度安排實作與測試，最後交給你驗收。'),
          rows.length?rows:h('p',{style:overviewMeta},filter==='team'?
            '目前沒有可分工的卡。請回到 4090 的專案對話，選一個工作區，提出開發目標與驗收條件。已開工的卡會沿用原流程。':
            '目前沒有「'+overviewTabs[filter]+'」的任務卡。')));
  return compactDialog({title:selected?'Wisp 任務':'Wisp',closeLabel:selected?'返回總覽':'返回對話',
    open,onOpenChange:next=>{if(!next&&selected){entry.handoff=null;setTarget(null);}else changeOpen(next);},frame,width:900,content,
    trigger:h(DialogTrigger,{asChild:true},control('總覽',undefined,{variant:'ghost',style:{paddingInline:'8px'}}))});
}

function ConversationProjects({ctx}){
  const scope=useScope();
  const [open,setOpen]=useState(false),[query,setQuery]=useState('');
  const [data,setData]=useState(null),[operation,setOperation]=useState(null);
  const [error,setError]=useState(null),[editing,setEditing]=useState(null);
  const [reload,setReload]=useState(0),[collapsed,setCollapsed]=useState([]);
  const frame=useDialogFrame(open);
  const visible=data?.key===scope.key ? data : null;
  const busy=operation?.key===scope.key;
  const editor=editing?.key===scope.key ? editing : null;
  const message=error?.key===scope.key ? error.text : '';
  const focused=sameScope(scope) ? scope.session : '';
  const isCurrent=()=>currentScope().key===scope.key;

  useEffect(()=>{
    if(!open)return;
    let alive=true;
    projectPage(ctx,{focused}).then(result=>{
      if(alive&&isCurrent())setData({key:scope.key,...result});
    }).catch(()=>{
      if(alive&&isCurrent())setError({key:scope.key,text:'無法讀取專案對話，請重試。'});
    });
    return()=>{alive=false;};
  },[open,scope.key,reload]);

  function changeOpen(value){
    setOpen(value);
    setEditing(null);
    setError(null);
    category.reset();
    if(value){setData(null);setQuery('');setCollapsed([]);}
  }

  async function act(run,failure){
    if(busy||!isCurrent())return;
    const pending={key:scope.key};
    setOperation(pending);
    setError(null);
    try{await run();}
    catch{if(isCurrent())setError({key:scope.key,text:failure});}
    finally{setOperation(value=>value===pending?null:value);}
  }

  function loadMore(){
    return act(async()=>{
      const page=await projectPage(ctx,{offset:visible.next_offset,focused});
      if(!isCurrent())return;
      const items=new Map(visible.items.map(row=>[row.key,row]));
      for(const row of page.items)items.set(row.key,row);
      setData({key:scope.key,...page,items:[...items.values()]});
    },'無法載入更多對話，請重試。');
  }

  function save(mode){
    return act(async()=>{
      const body=projectAssignment(editor.row.id,mode,editor.label.trim(),editor.group,visible.project_schema===2);
      const row=await ctx.rest('/conversation-projects',{method:'PUT',body});
      const updated=visible.project_schema!==2&&editor.row.source==='hermes'
        ?{...row,project:editor.row.project,group:editor.row.group,source:'hermes',legacyLabel:row.project}:row;
      if(!isCurrent())return;
      setData(value=>value?.key!==scope.key ? value : {...value,
        items:value.items.map(item=>item.key===row.key?updated:item),
        focused:value.focused?.key===row.key?updated:value.focused});
      setEditing(null);
    },'無法儲存專案分類，請核對名稱後重試。');
  }

  function openConversation(row){
    return act(async()=>{
      await host.openSession(row.id,{profile:scope.profile||undefined});
      const current=currentScope();
      if(current.connection===scope.connection&&current.profile===scope.profile)changeOpen(false);
    },'無法開啟對話，請重試。');
  }

  function edit(row){
    setEditing({key:scope.key,row,label:legacyOnly(row)?row.legacyLabel??'':row.project||''});
    setError(null);
  }

  const legacyOnly=row=>visible?.project_schema!==2&&row.source==='hermes';
  const activeProject=visible?.focused;
  const loadedGroups=conversationGroups(visible?.items??[],query);
  const category=useCategories(ctx,caseNoticeScope(),[...(visible?.items??[]),...(visible?.projects??[])],saved=>{
    const update=row=>row?.category_key===saved.category_key?{...row,category:saved.category}:row;
    setData(value=>value?.key!==scope.key?value:{...value,items:value.items.map(update),
      projects:value.projects?.map(update),focused:update(value.focused)});
    setQuery('');
  });
  const groups=loadedGroups.filter(category.matches);
  const projects=new Map((visible?.projects??[]).map(folder=>[folder.group,folder.project]));
  for(const group of conversationGroups(visible?.items??[],'')){
    if(group.id!==null&&!projects.has(group.id))projects.set(group.id,group.project);
  }
  const inputStyle={...selectStyle,fontSize:'16px',borderRadius:'8px'};
  const contents=h('div',{style:{...scrollArea,flex:'1 1 auto'}},
    activeProject&&h('section',{style:box,'aria-label':'目前對話分類'},
      h('strong',null,`目前對話 · ${activeProject.project||'未分類'}`),
      activeProject.source==='hermes'&&h('small',{style:{...muted,display:'block'}},
        activeProject.legacyLabel?`Hermes Projects · 舊標籤 ${activeProject.legacyLabel}`:'由 Hermes Projects 分組'),
      activeProject.source==='workspace'&&h('small',{style:{...muted,display:'block'}},'沿用原 Wisp 工作區分類'),
      control(legacyOnly(activeProject)?'編輯目前對話舊標籤':'變更目前對話分類',()=>edit(activeProject),{disabled:busy,variant:'ghost'})),
    editor&&h('form',{style:box,onSubmit:event=>{event.preventDefault();if(!busy&&editor.label.trim())save('named');}},
      h('strong',null,editor.row.title||'未命名對話'),
      projects.size>0&&h('label',{style:{display:'block'}},'選擇已有專案',
        h('select',{style:inputStyle,value:editor.group??'',disabled:busy,onChange:event=>{
          const group=event.target.value;
          setEditing({...editor,group,label:projects.get(group)??editor.label});
        }},
          h('option',{value:''},'選擇專案'),...[...projects].map(([group,label])=>h('option',{key:group,value:group},label)))),
      h('label',{style:{display:'block'}},legacyOnly(editor.row)?'舊標籤':'專案名稱',
        h('input',{style:inputStyle,value:editor.label,maxLength:80,disabled:busy,
          onChange:event=>setEditing({...editor,group:null,label:event.target.value})})),
      h('div',{style:actionsRow},control('儲存分類',undefined,{type:'submit',primary:true,disabled:busy||!editor.label.trim()}),
        control(legacyOnly(editor.row)?'清除舊標籤':'依工作區分類',()=>save('workspace'),{disabled:busy}),
        !legacyOnly(editor.row)&&control('移到未分類',()=>save('unfiled'),{disabled:busy}),
        control('取消',()=>setEditing(null),{disabled:busy,variant:'ghost'}))),
    message&&h('div',{role:'alert',style:box},message,
      !visible&&control('重試',()=>{setError(null);setReload(value=>value+1);},{variant:'ghost'})),
    !visible&&!message&&h('p',{role:'status',style:box},'正在載入專案對話…'),
    visible&&visible.project_schema!==2&&!visible.owners&&h('p',{role:'status',style:box},'目前使用保存的 Wisp 分類。Hermes 專案清單暫時無法讀取。'),
    visible&&h('div',{style:{...box,...overviewRow,gap:'8px'}},
      category.picker,
      h('input',{type:'search',style:{...inputStyle,minWidth:0,flex:1},value:query,
        'aria-label':'搜尋已載入的類別、專案或對話',placeholder:'搜尋專案或對話',onChange:event=>setQuery(event.target.value)})),
    visible&&!groups.length&&h('p',{style:box},query||visible.items.length?'找不到符合的已載入對話。':'這個 profile 還沒有對話。'),
    ...category.sections(groups,group=>{
      const expanded=Boolean(query)||!collapsed.includes(group.id);
      return h('section',{key:group.id===null?'unfiled':`project:${group.id}`,style:box},
        h('div',{style:overviewRow},
          h('h3',{style:{margin:0,minWidth:0}},control(`${group.project} · ${group.rows.length}`,()=>setCollapsed(value=>
            expanded?value.concat(group.id):value.filter(id=>id!==group.id)),
            {'aria-expanded':expanded,disabled:!!query,variant:'ghost',style:{...wrap,height:'auto',textAlign:'left'}})),
          category.button(group)),
        category.editor(group),
        expanded&&h('ul',{style:{listStyle:'none',padding:0,margin:0}},...group.rows.map(row=>
          h('li',{key:row.key,style:{display:'flex',alignItems:'center',gap:'8px'}},
            h(Button,{onClick:()=>openConversation(row),disabled:busy,variant:'ghost',
              'aria-current':row.key===visible.focused?.key?'true':undefined,
              style:{...touchTarget,...wrap,flex:'1 1 auto',minWidth:0,height:'auto',display:'grid',textAlign:'left',padding:'6px 8px'}},
              h('span',null,row.title),
              row.summary&&h('small',{style:{...muted,whiteSpace:'nowrap',overflow:'hidden',textOverflow:'ellipsis'}},row.summary)),
            row.legacyLabel&&h('small',{style:{...muted,...wrap}},`舊標籤 ${row.legacyLabel}`),
            control(legacyOnly(row)?'舊標籤':'移至專案',()=>edit(row),{disabled:busy,variant:'ghost',
              'aria-label':legacyOnly(row)?`編輯 ${row.title} 的舊標籤`:`變更 ${row.title} 的分類`})))));
    }),
    visible?.next_offset!=null&&h('div',{style:box},control('載入更多對話',loadMore,{disabled:busy})));
  return compactDialog({title:'專案對話',closeLabel:'返回對話',open,onOpenChange:changeOpen,frame,content:contents,
    trigger:h(DialogTrigger,{asChild:true},control('專案',undefined,{variant:'ghost',style:{paddingInline:'8px'}}))});
}

function Workflow({ctx,taskId,sessionId,openWorkspace,fromOverview=false}){
  const scope=useScope();
  const compact=useCompactLayout();
  const key=JSON.stringify([scope.key,taskId,sessionId]);
  const [data,setData]=useState(null),[fetchError,setFetchError]=useState(null),[actionError,setActionError]=useState(null),
    [operation,setOperation]=useState(null),[notice,setNotice]=useState(null);
  const [selection,setSelection]=useState(null),[expandedScope,setExpandedScope]=useState(null);
  const actionGeneration=useRef(0),operationRef=useRef(null);
  const [selectedDocument,setSelectedDocument]=useState(null);
  const [adjustNote,setAdjustNote]=useState(null);
  const editingDraft=useRef(null),inlineTask=useRef(null);
  const blankRequest=useRef(null);
  const [blankStatus,setBlankStatus]=useState(null);
  const busy=operation?.key===key;
  const permitted=sameScope(scope)&&(!sessionId||scope.session===sessionId);
  const workspace=useWorkspacePicker(ctx,scope,permitted&&!taskId);
  const activeSelection=workspace.state?.selection;
  const daily=!!activeSelection&&!activeSelection.primary&&!workspace.state.selection_unavailable;
  const dialogOpen=!!(taskId&&permitted&&expandedScope===key);
  const frame=useDialogFrame(dialogOpen);
  useEffect(()=>{setExpandedScope(null);},[key]);
  useEffect(()=>{
    let alive=true,polling=false;
    const refresh=async()=>{
      if(!permitted||polling)return;
      polling=true;
      const generation=actionGeneration.current;
      try{
        const response=await ctx.rest(taskId?`/tasks/${encodeURIComponent(taskId)}?session_id=${encodeURIComponent(scope.session)}`:`/tasks?session_id=${encodeURIComponent(scope.session)}`);
        if(alive&&generation===actionGeneration.current&&sameScope(scope)){
          if(taskId&&(response?.objective_id!==taskId||response.session_id!==scope.session))throw new Error('TASK_SCOPE_CHANGED');
          if(taskId)inlineTask.current=response;
          setData({key,tasks:taskId?[response]:response.tasks});setFetchError(null);
        }
      }catch(e){
        if(alive&&generation===actionGeneration.current&&sameScope(scope))setFetchError({key,message:String(e.message??e)});
      }
      finally{polling=false;}
    };
    void refresh();const timer=setInterval(refresh,1500);
    return()=>{alive=false;clearInterval(timer);};
  },[scope.key,taskId,sessionId]);
  const act=async(task,action,extra)=>{
    if(operationRef.current?.key===key||!sameScope(scope))return;
    if(taskId&&task.workspace_mode==='general'&&!matchesInlineTask(task,inlineTask.current))return;
    const pending={key};operationRef.current=pending;setOperation(pending);setActionError(null);setNotice(null);
    actionGeneration.current++;
    try{
      const updated=await performAction(ctx,scope,task,action,extra);
      if(taskId&&updated?.objective_id===taskId&&updated.session_id===scope.session)inlineTask.current=updated;
      if(updated?.status)setData(previous=>previous?.key===key?{key,tasks:previous.tasks.map(t=>
        t.objective_id===updated.objective_id?{capabilities:t.capabilities,notes:t.notes,events:t.events,
          candidate_directory:t.candidate_directory,...updated}:t)}:previous);
      if(updated && ['apply','rollback','share_project'].includes(action))setNotice({key,message:action==='share_project'?'專案接續設定已保存。':integrationMessage(updated)});
      return updated;
    }catch(e){if(sameScope(scope))setActionError({key,message:actionFailure(e)});}
    finally{
      if(operationRef.current===pending)operationRef.current=null;
      actionGeneration.current++;setOperation(current=>current===pending?null:current);
    }
  };
  const createGeneral=async values=>{
    if(busy||workspace.busy||!daily||taskId||!permitted||!sameScope(scope))return null;
    const pending={key};setOperation(pending);setActionError(null);setNotice(null);
    actionGeneration.current++;
    try{
      const draft=await ctx.rest('/general-goals',{method:'POST',body:{...values,session_id:scope.session,alignment:true}});
      if(!sameScope(scope))return null;
      if(draft?.status!=='DRAFT'||draft.workspace_mode!=='general'||draft.session_id!==scope.session)
        throw new Error('GENERAL_GOAL_DRAFT_CHANGED');
      setData(previous=>({key,tasks:[draft,...(previous?.key===key?
        previous.tasks.filter(task=>task.objective_id!==draft.objective_id):[])]}));
      setSelection({key,id:draft.objective_id});
      if(draft.spec_ready===false&&draft.goal_alignment)
        setNotice({key,message:'草稿已保存。請回到原對話核對成果、驗收步驟與這次的限制。'});
      return draft;
    }catch(e){
      if(sameScope(scope))setActionError({key,message:actionFailure(e)});
      return null;
    }finally{
      actionGeneration.current++;
      setOperation(current=>current===pending?null:current);
    }
  };
  const openBlank=async()=>{
    if(taskId||scope.session||currentScope().key!==scope.key)return;
    if(blankRequest.current?.key!==scope.key)blankRequest.current={key:scope.key,id:crypto.randomUUID()};
    const request=blankRequest.current;
    if(request.pending)return;
    request.pending=true;
    const pending={key:scope.key,pending:true};
    setBlankStatus(pending);
    const stillOnDraft=()=>currentScope().key===scope.key&&blankRequest.current===request;
    try{
      if(!request.session){
        const result=await host.request('session.create',{source:'desktop',request_id:request.id});
        if(typeof result?.stored_session_id!=='string'||!result.stored_session_id)
          throw new Error('EMPTY_SESSION_RESULT');
        request.session=result.stored_session_id;
      }
      if(!stillOnDraft())return;
      await host.openSession(request.session,{profile:scope.profile||undefined});
      if(blankRequest.current===request)blankRequest.current=null;
    }catch{
      if(stillOnDraft())setBlankStatus({key:scope.key,error:true});
    }finally{
      request.pending=false;
      setBlankStatus(previous=>previous===pending?null:previous);
    }
  };
  const tasks=data?.key===key?data.tasks:null;
  const readError=fetchError?.key===key?fetchError.message:'';
  const failedAction=actionError?.key===key?actionError.message:'';
  const copyPatch=async task=>{
    if(!sameScope(scope))return;
    setActionError(null);setNotice(null);
    try{const copied=await ctx.os.writeClipboard(task.diff);if(sameScope(scope))setNotice({key,message:copied?'候選 Patch 已複製。來源套用狀態請看任務收據。':'剪貼簿未完成，請重試。'});}
    catch(e){if(sameScope(scope))setActionError({key,message:'無法複製 Patch，請確認剪貼簿權限後再試。來源檔案沒有因此改動。'});}
  };
  const messages=permitted?h('div',null,readError&&h('p',{role:'alert',style:{...box,...wrap}},`進度暫時無法更新：${readError}。請查看 Backend 連線狀態；畫面保留上次讀取的結果。`),
      failedAction&&h('section',{style:{...box,...wrap}},h('p',{role:'alert'},`操作未完成：${failedAction}`),control('關閉操作提示',()=>setActionError(null))),
      notice?.key===key&&h('p',{role:'status',style:box},notice.message),
      tasks===null&&!readError&&h('p',{role:'status',style:box},'正在讀取這個對話的任務…'),
      tasks?.length===0&&h('div',{style:box},h('p',null,'這個對話還沒有 Wisp 任務。'),
        daily&&h('p',{style:muted},'在聊天中描述要處理的日常事務，或建立日常 Goal 安排交付與簽核。'),
        activeSelection?.primary&&!workspace.state.selection_unavailable&&h('p',{style:muted},
          '在聊天中描述主寫入資料夾要修正的問題。Wisp 會先列出可修改檔案與驗收方式，批准時可選擇原本流程，符合條件的卡也能用「訂閱分工開發」。'))):
    (taskId||scope.session)&&h('p',{style:box},'請開啟任務所屬的對話與 profile。');
  const current=permitted&&(tasks?.find(task=>selection?.key===key&&selection.id===task.objective_id)??tasks?.[0]);
  const alignment=useGoalAlignment(taskId&&current?.workspace_mode==='general'?current:null,act,busy||!!readError,key);
  const relatedCase=task=>task.workspace_mode==='general'?
    h(CaseWorkflow,{key:task.objective_id,ctx,taskId:task.objective_id,sessionId:task.session_id,
      canStart:!task.case_only,inTask:!task.case_only}):null;
  const renderCard=(task,docked,before)=>task.case_only?h('div',{key:task.objective_id,style:box},before,relatedCase(task)):
    h(TaskCard,{ctx,key:JSON.stringify([scope.key,task.objective_id]),
    task,act,busy,copyPatch,showTeam:fromOverview,loadArtifact:(current,artifact)=>performArtifactRead(ctx,scope,current,artifact),
    docked,before,casePanel:relatedCase(task)});
  if(taskId&&current?.case_only)return relatedCase(current);
  if(taskId&&current?.workspace_mode==='general'){
    const adjust=async()=>{
      if(!sameScope(scope)||!matchesInlineTask(current,inlineTask.current)||editingDraft.current===key)return;
      editingDraft.current=key;
      try{
        const composer=host.composer;
        if(typeof composer?.getDraft==='function'&&typeof composer?.insertText==='function'){
          const existing=await composer.getDraft(scope.session);
          if(!sameScope(scope)||!matchesInlineTask(current,inlineTask.current))return;
          if(existing?.trim())composer.focus?.(scope.session);
          else await composer.insertText(scope.session,`請調整「${objectivePreview(current.objective)}」的交付需求。我要修改的是：`,{mode:'block'});
        }
      }catch{
        // The direction remains usable as natural text in the original conversation.
      }finally{
        if(editingDraft.current===key)editingDraft.current=null;
      }
      if(sameScope(scope))setAdjustNote({key,version:current.approval_version});
    };
    const showDocument=(artifact,label,event,saved=false)=>{
      if(!sameScope(scope)||!matchesInlineTask(current,inlineTask.current))return;
      const source=saved?archivedArtifact(current,artifact.version,artifact.path)?.source:current;
      if(!source||!canViewArtifact(source,artifact))return;
      const trigger=event?.currentTarget;
      const id=saved?JSON.stringify(['saved',artifact.version,artifact.path,artifact.sha256]):artifactKey(source,artifact);
      const target={scope,id,taskId,path:artifact.path,label,saved,version:artifact.version};
      const restoreFocus=()=>{
        if(sameScope(scope)&&trigger?.isConnected)trigger.focus({preventScroll:true});
      };
      const closeInline=()=>{setSelectedDocument(null);restoreFocus();};
      const opened=openWorkspace?.(`document:${scope.key}:${id}`,label,(close,isOpen)=>h(DocumentReview,{ctx,target,close,isOpen}),
        ()=>setTimeout(restoreFocus,0));
      if(!opened)setSelectedDocument({key,target,close:closeInline});
    };
    if(selectedDocument?.key===key){
      const {target,close}=selectedDocument;
      return h(DocumentReview,{key:target.id,ctx,target,close,inline:true});
    }
    const note=adjustNote?.key===key&&adjustNote.version===current.approval_version;
    return inlineGeneralGoal(current,{act,busy:busy||!!readError,adjust,showDocument,note,messages,renderCard,
      casePanel:relatedCase(current),alignment});
  }
  if(taskId&&!current)return messages;
  if(taskId&&fromOverview)return renderCard(current,true,messages);
  if(taskId){
    const review=current.status==='REVIEW';
    const state=current.delivery?.label ?? (review?'等你檢閱成果':labels[current.status]??'狀態待確認');
    const next=current.delivery?.next_step || (review?(canAccept(current)?'請看這次的成果，決定是否採用或提出修改。':'打開任務卡，查看還有哪些驗收項目要完成。'):
      current.status==='ACCEPTED'?integrationMessage(current):
      current.status==='TERMINATION_UNKNOWN'?'先核對原任務的執行紀錄，避免重複送出。':null);
    const trigger=h('section',{'aria-label':'Wisp 目標進度',style:{...box,...wrap,fontSize:'1rem',lineHeight:1.65}},
      h('strong',{style:{fontSize:'1.125rem'}},`Wisp · ${state}`),
      h('p',{style:{margin:'6px 0'}},objectivePreview(current.objective)),
      next&&h('p',{style:{...muted,margin:'6px 0'}},next),
      !dialogOpen&&messages,
      h(DialogTrigger,{asChild:true},control('查看任務卡',undefined)));
    return compactDialog({title:'Wisp 任務',open:dialogOpen,frame,trigger,
      onOpenChange:open=>setExpandedScope(open&&permitted&&sameScope(scope)?key:null),
      content:dialogOpen?renderCard(current,true,messages):null});
  }
  const header=h('header',{style:box},h('h2',{style:{margin:0,fontSize:'16px',fontWeight:600}},'Wisp 任務'),
    !taskId&&permitted&&workspacePicker(workspace,busy),
    !taskId&&!scope.session&&h('section',{'aria-label':'工作區',style:{marginTop:'12px'}},
      h('strong',null,'工作區'),
      h('p',{role:'status'},'日常事務模式'),
      h('p',{style:muted},'建立空白對話後即可選擇資料夾或安排日常 Goal。'),
      blankStatus?.key===scope.key&&blankStatus.error&&h('p',{role:'alert'},'無法開啟空白對話，請重試。'),
      typeof host.request==='function'&&typeof host.openSession==='function'&&
        control('建立空白對話',openBlank,{disabled:blankStatus?.key===scope.key&&blankStatus.pending===true})),

    !taskId&&permitted&&daily&&h(GeneralGoalForm,{key:scope.key,create:createGeneral,busy:busy||workspace.busy}),
    !taskId&&details('模型來源與用量',h(SourceOverview,{ctx})));
  const picker=!taskId&&tasks?.length>1&&
    h('div',{style:{...box,flexShrink:0}},h('label',{style:{display:'block'}},'選擇任務',
      h('select',{'aria-label':'選擇任務',value:current?.objective_id,disabled:busy,style:selectStyle,
        onChange:e=>setSelection({key,id:e.target.value})},
      ...tasks.map(task=>h('option',{key:task.objective_id,value:task.objective_id},
        `${taskStatusLabel(task)} · ${objectivePreview(task.objective)}`)))));
  if(compact&&current)return h('div',{style:{...taskLayout,...workflowStyle}},picker,
    h('div',{style:{...taskLayout,flex:'1 1 0'}},renderCard(current,true,h('div',null,header,messages))));
  return h('div',{style:{height:'100%',overflow:'auto',...workflowStyle}},header,messages,
    ...(permitted?(tasks??[]):[]).map(task=>renderCard(task,false)));
}

const mailLabels={DRAFT:'草稿・尚未寄出',SENDING:'正在寄出',SENT:'已寄出',
  SEND_UNKNOWN:'寄送結果待確認',SEND_REJECTED:'寄送未完成'};
const mailBodyLimit=32000;
const canEditMail=draft=>['DRAFT','SEND_REJECTED'].includes(draft.status);

const caseStates={
  WAITING_EXTERNAL:'等待對方回覆',
  ACTION_REQUIRED_USER:'等待你確認',
  ACTION_REQUIRED_ASSISTANT:'Wisp 處理中',
  RESOLVED:'案件已結案'
};
const caseActions={
  CONFIRM_DRAFT:'檢閱草稿，補齊資料後再寄出。',
  SEND_IN_PROGRESS:'Wisp 正在處理寄送。',
  CHECK_SEND_RECEIPT:'請核對 Gmail 寄件備份與原信串。',
  WAIT_FOR_REPLY:'Wisp 會依排程檢查最新來信。',
  CLOSED:'結案已記錄。'
};
const caseTaskId=/^[a-f0-9]{32}$/;
const caseMailText={...wrap,whiteSpace:'pre-wrap',maxHeight:'26rem',overflowY:'auto'};
const caseInput={...selectStyle,boxSizing:'border-box',borderRadius:'6px',fontSize:'inherit'};
const caseDates=new Intl.DateTimeFormat('zh-TW',{dateStyle:'medium',timeStyle:'short'});

function caseTime(label,seconds){
  if(!Number.isFinite(seconds))return null;
  const date=new Date(seconds*1000);
  if(!Number.isFinite(date.getTime()))return null;
  return h('span',{key:label},label,' ',h('time',{dateTime:date.toISOString()},caseDates.format(date)));
}

const noticeLabels={DRAFT_READY:'初稿待確認',REPLY_RECEIVED:'收到回信，請檢閱草稿',SEND_REJECTED:'寄送未完成，請檢閱草稿'};

function caseNoticeScope(){
  return JSON.stringify([host.state.profile.get(),host.state.connectionId?.get(),gatewayActivationEpoch()]);
}

const casePushWorker=()=>globalThis.document?.querySelector?.('meta[name="wisp-push-worker"]')?.content;
const casePushPath='/case-push/subscription';

function casePushKey(value){
  return Uint8Array.from(atob(value.replaceAll('-','+').replaceAll('_','/')),char=>char.charCodeAt(0));
}

function samePushKey(subscription,expected){
  const actual=new Uint8Array(subscription.options?.applicationServerKey??[]);
  return actual.length===expected.length&&actual.every((value,index)=>value===expected[index]);
}

function CasePushPreference({ctx,scope}){
  const [settings,setSettings]=useState(null),[problem,setProblem]=useState('');
  const [busy,setBusy]=useState(false),[reload,setReload]=useState(0);
  const supported=window.isSecureContext&&'serviceWorker' in navigator&&'PushManager' in window&&'Notification' in window;
  useEffect(()=>{
    if(!supported)return;
    let current=true;
    const refresh=async()=>{
      try{
        const worker=new URL(casePushWorker(),document.baseURI);
        const base=new URL('./',worker);
        if(worker.origin!==location.origin)throw new Error();
        const [registered,config]=await Promise.all([
          navigator.serviceWorker.register(worker.href,{scope:base.href,updateViaCache:'none'}),
          ctx.rest('/case-push')
        ]);
        const registration=registered.active?registered:await navigator.serviceWorker.ready;
        if(registration.scope!==base.href||registration.active?.scriptURL!==worker.href)throw new Error();
        const key=casePushKey(config.public_key);
        if(key.length!==65||key[0]!==4)throw new Error();
        const subscription=await registration.pushManager.getSubscription();
        if(!current||caseNoticeScope()!==scope)return;
        const mismatch=subscription&&!samePushKey(subscription,key);
        const enabled=subscription&&!mismatch&&(await ctx.rest(casePushPath,{
          method:'POST',body:{endpoint:subscription.endpoint}
        })).enabled===true;
        if(current&&caseNoticeScope()===scope)setSettings({registration,key,subscription,mismatch,enabled,repair:Boolean(subscription&&!enabled)});
      }catch{
        if(current&&caseNoticeScope()===scope)setProblem('裝置通知暫時無法設定。');
      }
    };
    void refresh();
    return()=>{current=false;};
  },[ctx,scope,supported,reload]);
  if(!supported)return h('p',{style:muted},'iPad 請把 Wisp 加到主畫面，再從主畫面開啟。桌面請使用支援 Web Push 的瀏覽器。');
  const toggle=async()=>{
    if(!settings||busy||settings.mismatch||caseNoticeScope()!==scope)return;
    const {registration,key,enabled}=settings;
    let {subscription}=settings;
    setBusy(true);setProblem('');
    try{
      if(enabled){
        await ctx.rest(casePushPath,{method:'DELETE',body:{endpoint:subscription.endpoint}});
        if(caseNoticeScope()===scope)setSettings({...settings,enabled:false});
        await subscription.unsubscribe();
        subscription=null;
      }else{
        if(settings.repair){
          await subscription.unsubscribe();
          subscription=null;
        }
        // Safari ties the permission prompt to this click; prepare the keys and
        // worker in advance so subscribe runs before any network await.
        subscription??=await registration.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key});
        if(caseNoticeScope()!==scope)return;
        setSettings({...settings,subscription,enabled:false,repair:false});
        await ctx.rest(casePushPath,{method:'PUT',body:subscription.toJSON()});
      }
      if(caseNoticeScope()===scope)setSettings({...settings,subscription,enabled:!enabled,repair:false});
    }catch{
      if(caseNoticeScope()!==scope)return;
      setProblem(Notification.permission==='denied'?'通知權限已關閉，請在裝置或瀏覽器設定開啟。':
        '裝置通知操作未完成。iPad 請從主畫面開啟 Wisp 後再試。');
    }finally{if(caseNoticeScope()===scope)setBusy(false);}
  };
  return h('div',{style:{marginTop:'8px'}},
    settings?.mismatch?h('p',{style:muted},'這個裝置已綁定另一組通知金鑰。請在原 Wisp 關閉通知，或清除此網站的通知設定後重試。'):
      h(Button,{variant:'ghost',size:'sm',disabled:busy||(!settings&&!problem)||(!settings?.enabled&&Notification.permission==='denied'),
        onClick:settings?toggle:()=>{setProblem('');setReload(value=>value+1);}},
        settings?.enabled?'關閉此裝置通知':settings||!problem?'開啟此裝置通知':'重新載入通知設定'),
    Notification.permission==='denied'&&!settings?.enabled&&!problem&&h('p',{style:muted},'請先在裝置或瀏覽器設定開啟通知權限。'),
    problem&&h('p',{role:'status',style:muted},problem));
}

function CaseNotices({ctx}){
  const profile=useValue(host.state.profile);
  if(host.state.connectionId)useValue(host.state.connectionId);
  useGatewayActivationEpoch();
  const scope=caseNoticeScope();
  const [snapshot,setSnapshot]=useState(null),[opened,setOpened]=useState(null),[error,setError]=useState(null);
  useEffect(()=>{
    let active=true,reading=false;
    const refresh=async()=>{
      if(reading||caseNoticeScope()!==scope)return;
      reading=true;
      try{
        const data=await ctx.rest('/case-notifications');
        if(active&&caseNoticeScope()===scope)setSnapshot({scope,data});
      }catch{
        // Preserve the last confirmed count while this connection remains active.
      }finally{reading=false;}
    };
    void refresh();
    const timer=setInterval(refresh,15000);
    return()=>{active=false;clearInterval(timer);};
  },[ctx,scope]);
  const data=snapshot?.scope===scope?snapshot.data:null;
  const push=Boolean(casePushWorker());
  const count=data?.count??0;
  if(!count&&!push)return null;
  const title=count?'案件待辦 '+count:'案件通知';
  const open=opened===scope;
  const choose=async item=>{
    if(caseNoticeScope()!==scope)return;
    const session=item.session_id;
    if(typeof session!=='string'||!session||session.length>256)return;
    setError(null);
    try{
      await host.openSession(session,{profile:profile||undefined});
      if(caseNoticeScope()===scope)setOpened(null);
    }catch{
      if(caseNoticeScope()===scope)setError(scope);
    }
  };
  return h(Popover,{open,onOpenChange:visible=>{
    if(caseNoticeScope()===scope){setOpened(visible?scope:null);setError(null);}
  }},
    h(PopoverTrigger,{asChild:true},h(Button,{size:'sm',variant:'ghost','aria-label':title,
      style:{...workflowStyle,whiteSpace:'nowrap',WebkitAppRegion:'no-drag'}},
      h('span',{role:'status','aria-live':'polite'},title))),
    open&&h(PopoverContent,{align:'start', 'aria-label':'案件待辦',
      style:{...workflowStyle,width:'min(20rem, calc(100vw - 2rem))',maxHeight:'55vh',overflow:'auto'}},
      h('ul',{style:{padding:0,margin:0,listStyle:'none'}},...(data?.pending??[]).map(item=>
        h('li',{key:item.task_id},h(Button,{variant:'ghost',onClick:()=>choose(item),
          style:{width:'100%',height:'auto',minHeight:'44px',display:'flex',alignItems:'flex-start',flexDirection:'column',
            justifyContent:'center',whiteSpace:'normal',padding:'6px 8px'}},
          h('span',null,noticeLabels[item.kind]??'案件待確認'),
          h('span',{style:muted},caseTime('待辦時間',item.occurred_at)))))),
      data&&data.count>data.pending.length&&h('p',{style:muted},'顯示最近的 ',data.pending.length,' 件待辦。'),
      push&&h(CasePushPreference,{key:scope,ctx,scope}),
      error===scope&&h('p',{role:'alert'},'無法開啟原對話，請再試一次。')));
}

function caseErrorMessage(error){
  const code=String(error?.message??error);
  if(code.includes('CASE_ADVOCACY_DURATION_INVALID'))return '請用整數月數或由小到大的範圍，例如 1–2。';
  if(code.includes('CASE_ADVOCACY_ITEM_REQUIRED'))return '請指明這些事實對應的品項。';
  if(code.includes('CASE_DRAFT_NEEDS_DETAILS'))return '請先修改草稿，把待補的資料填寫完整。';
  if(code.includes('CASE_SESSION_ALREADY_BOUND'))return '這個對話已有客服案件，可從輸入框上方查看。';
  if(/AUTH|OAUTH|GMAIL_NOT_READY|TOKEN|MISSING_CLIENT/i.test(code))return '請先在 Wisp Gmail 完成信箱授權。';
  if(/VERSION|STALE|CONFLICT/i.test(code))return '案件已有更新。請核對目前的草稿版本。';
  if(/UNKNOWN/i.test(code))return '寄送結果待確認。請先核對 Gmail 寄件收據。';
  return '操作暫時無法完成。請核對案件現況後再試。';
}

function caseReceiptMessage(receipt){
  if(receipt?.status==='VERIFIED'&&receipt.source==='gmail-oauth'&&Number.isInteger(receipt.draft_version))
    return `Gmail 已核對第 ${receipt.draft_version} 版寄件收據。`;
  if(receipt?.status==='PENDING')return 'Gmail 寄送結果仍待確認。';
  if(receipt?.status==='MISMATCH')return 'Gmail 寄件證據與核定草稿不符，請核對原信串。';
  if(receipt?.status==='NO_NATIVE_RECEIPT')return '尚無可核對的原生 Gmail 寄件收據。';
  if(receipt?.status==='NOT_SENT')return '目前沒有可核對的寄件結果。';
  return '暫時無法讀取 Gmail 寄件收據。';
}

function caseField(label,element){
  return h('label',{style:{display:'block',marginBlock:'8px'}},
    h('span',{style:{display:'block',fontWeight:600,marginBottom:'4px'}},label),element);
}

function advocacyFields(facts,change,busy){
  const field=(name,label,attrs={})=>caseField(label,h('input',{name,style:caseInput,
    value:facts[name]??'',disabled:busy,...attrs,onChange:e=>change(name,e.target.value)}));
  const check=(name,label)=>h('label',{style:{display:'block',marginBlock:'6px'}},
    h('input',{type:'checkbox',name,checked:!!facts[name],disabled:busy,
      onChange:e=>change(name,e.target.checked)}),' ',label);
  return h('fieldset',{style:{marginBlock:'10px',padding:'8px 12px',border:'1px solid var(--ui-stroke-secondary)'}},
    h('legend',null,'我能確認的事實'),
    field('item','對應品項',{maxLength:80,autoFocus:true}),
    field('months','實際使用月數',{maxLength:16,placeholder:'例如 1–2'}),
    check('no_pull','使用期間沒有外力拉扯'),check('separation','觀察到接頭與本體分離'),
    field('other_faults','同一案件的其他故障',{maxLength:240}),
    field('fee_limit_twd','可接受的維修費上限（新臺幣，僅供比對）',{type:'number',min:0,max:100000000,step:1}));
}

function CaseWorkflow({ctx,taskId,sessionId,canStart=false,banner=false,inTask=false}){
  const scope=useScope();
  const key=JSON.stringify([scope.key,taskId,sessionId]);
  const enabled=sameScope(scope)&&(!sessionId||sessionId===scope.session);
  const [record,setRecord]=useState(null),[feedback,setFeedback]=useState(null),[pending,setPending]=useState(null);
  const [intent,setIntent]=useState(null),[expanded,setExpanded]=useState(null);
  const [receipt,setReceipt]=useState(null);
  const version=useRef(0),request=useRef(null);
  const valid=value=>value===null||(value?.session_id===scope.session&&
    caseTaskId.test(value.task_id??'')&&(!taskId||value.task_id===taskId));
  useEffect(()=>{
    if(!enabled)return;
    let alive=true,reading=false;
    const refresh=async()=>{
      if(reading||request.current?.key===key||!sameScope(scope))return;
      reading=true;
      const before=version.current;
      try{
        const session=encodeURIComponent(scope.session);
        const response=await ctx.rest(taskId?'/cases/'+taskId+'?session_id='+session:'/sessions/'+session+'/case');
        const latest=response?.case;
        if(!valid(latest))throw new Error('CASE_SCOPE_CHANGED');
        if(alive&&before===version.current&&sameScope(scope)){
          setRecord({key,value:latest});setFeedback(previous=>previous?.kind==='read'?null:previous);
        }
      }catch{
        if(alive&&before===version.current&&sameScope(scope))setFeedback(previous=>
          previous?.key===key&&previous.kind!=='read'?previous:{key,kind:'read',text:'暫時無法重新讀取案件。'});
      }finally{reading=false;}
    };
    void refresh();
    const timer=setInterval(refresh,8000);
    return()=>{alive=false;clearInterval(timer);};
  },[ctx,key,enabled,taskId]);
  if(!enabled)return null;
  const loaded=record?.key===key,current=loaded?record.value:null;
  const message=feedback?.key===key?feedback:null;
  const busy=pending?.key===key;
  const draft=current?.draft;
  const operation=intent?.key===key&&intent.draftId===draft?.id&&intent.version===draft?.version?intent:null;
  const choose=(kind,extra={})=>setIntent({key,kind,draftId:draft?.id,version:draft?.version,...extra});
  const act=async(action,body={})=>{
    const target=current?.task_id??taskId;
    if(!target||request.current?.key===key||!sameScope(scope))return;
    const token={key,action};
    request.current=token;version.current++;setPending(token);setFeedback(null);
    try{
      const response=await ctx.rest('/cases/'+target+'/'+action,{method:'POST',body:{session_id:scope.session,...body}});
      const latest=response?.case;
      if(!latest||!valid(latest))throw new Error('CASE_SCOPE_CHANGED');
      if(sameScope(scope)&&request.current===token){
        setRecord({key,value:latest});
        setIntent(null);
        if(action==='check'&&!latest.last_check_error){
          const checked=latest.last_check_attempt_at!==current.last_check_attempt_at;
          const reconciled=latest.next_action!==current.next_action;
          setFeedback({key,kind:'success',text:checked||reconciled?'查信紀錄已更新。':'查信紀錄尚未更新，請稍候或再查一次。'});
        }
        if(action==='edit')setFeedback({key,kind:'success',text:'草稿已保存。'});
        if(action==='advocacy')setFeedback({key,kind:'success',text:latest.draft?.advocacy?
          '草稿已依案件事實更新，請檢閱。':'案件事實已核對，保留目前回覆供檢閱。'});
      }
    }catch(error){
      if(sameScope(scope)&&request.current===token)setFeedback({key,kind:'action',text:caseErrorMessage(error)});
    }finally{
      if(request.current===token){request.current=null;setPending(null);}
    }
  };
  if(!current){
    if(!loaded)return !banner&&!canStart&&message?h('p',{role:'alert',style:muted},message.text):null;
    if(!canStart)return null;
    const form=operation?.kind==='initial'?operation:null;
    const update=(field,value)=>setIntent({...form,[field]:value});
    if(!form)return control('加入客服信件追蹤',()=>choose('initial',{recipient:'',subject:'',body:''}));
    return h('section',{'aria-label':'建立客服草稿',style:{marginTop:'12px'}},
      caseField('收件人電子郵件',h('input',{type:'email',value:form.recipient,disabled:!!busy,style:caseInput,
        onChange:e=>update('recipient',e.target.value)})),
      caseField('主旨',h('input',{value:form.subject,maxLength:240,disabled:!!busy,style:caseInput,
        onChange:e=>update('subject',e.target.value)})),
      caseField('郵件正文',h(Textarea,{value:form.body,maxLength:mailBodyLimit,rows:6,disabled:!!busy,
        onChange:e=>update('body',e.target.value),style:{width:'100%',fontSize:'inherit'}})),
      message&&h('p',{role:'alert'},message.text),
      h('div',{style:actionsRow},
        control(busy?'正在保存…':'保存案件草稿',()=>act('draft',{recipient:form.recipient.trim(),
          subject:form.subject.trim(),body:form.body}),{primary:true,disabled:!!busy||
          !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.recipient.trim())||!form.subject.trim()||!form.body.trim()}),
        control('取消',()=>setIntent(null),{disabled:!!busy})));
  }
  const checkingReceipt=current.next_action==='CHECK_SEND_RECEIPT';
  const receiptKey=JSON.stringify([key,current.sent_message_id,
    ['SENDING','SEND_UNKNOWN'].includes(draft?.status)?draft.id:null]);
  const receiptMessage=receipt?.key===receiptKey?receipt.text:null;
  const checkReceipt=async()=>{
    if(request.current?.key===key||!sameScope(scope))return;
    const token={key,action:'receipt'};
    request.current=token;version.current++;setPending(token);setReceipt(null);
    try{
      const response=await ctx.rest('/cases/'+current.task_id+'/send-receipt?session_id='+encodeURIComponent(scope.session));
      if(sameScope(scope)&&request.current===token)
        setReceipt({key:receiptKey,text:caseReceiptMessage(response?.receipt)});
    }catch{
      if(sameScope(scope)&&request.current===token)setReceipt({key:receiptKey,text:caseReceiptMessage(null)});
    }finally{
      if(request.current===token){request.current=null;setPending(null);}
    }
  };
  const waitingLabel=current.lifecycle_state==='WAITING_EXTERNAL'&&current.waiting_label;
  const status=checkingReceipt?'寄送結果待確認':waitingLabel||(caseStates[current.lifecycle_state]??'案件現況待確認');
  const next=caseActions[current.next_action]??'請核對案件紀錄。';
  const open=expanded===key;
  if(banner&&!open)return h('section',{'aria-label':'案件現況',style:{...workflowStyle,...wrap,
    display:'flex',alignItems:'center',justifyContent:'space-between',flexWrap:'wrap',gap:'4px 12px',paddingInline:'4px'}},
    h('div',{style:{flex:'1 1 14rem',fontSize:'13px',minWidth:0}},
      h('div',{style:{display:'flex',alignItems:'baseline',flexWrap:'wrap',gap:'2px 10px'}},
        h('strong',{role:'status'},status),h('span',{style:muted},caseTime('最後更新',current.updated_at))),
      h('p',{style:{...muted,margin:0}},next)),
    control('查看案件現況',()=>setExpanded(key),{variant:'ghost','aria-expanded':false}));
  const draftIdentity=draft&&{draft_id:draft.id,version:draft.version};
  const canEdit=current.lifecycle_state==='ACTION_REQUIRED_USER'&&draft&&canEditMail(draft);
  const needsDetails=canEdit&&/〔請補充〕|【(?:使用情境|請填[^】\r\n]*)】/.test(draft.body);
  const editing=canEdit&&operation?.kind==='edit';
  const revising=canEdit&&operation?.kind==='advocacy';
  const confirming=draft?.status==='DRAFT'&&operation?.kind==='send'&&!needsDetails;
  const canResolve=current.lifecycle_state!=='ACTION_REQUIRED_ASSISTANT'&&Number.isInteger(current.version);
  const resolving=operation?.kind==='resolve'&&operation.caseVersion===current.version;
  const checkError=current.last_check_error;
  const questions=Array.isArray(current.questions)?current.questions.filter(q=>typeof q==='string'):[];
  const incoming=current.latest_inbound?.body;
  const panel={...inlineGoalStyle,...(inTask?{marginTop:0,padding:'0 0 12px',border:0,
    borderBottom:'1px solid var(--ui-stroke-secondary)',borderRadius:0}:{}),
    ...(banner?{marginBlock:0,maxWidth:'100%',maxHeight:'45vh',overflowY:'auto'}:{})};
  return h('section',{'aria-label':'客服案件',style:panel,'aria-busy':!!busy},
    h('header',null,
      h('div',{style:{display:'flex',alignItems:'center',justifyContent:'space-between',gap:'8px'}},
        h('strong',{role:'status',style:{fontSize:'15px'}},status),
        banner&&control('收合案件現況',()=>setExpanded(null),{variant:'ghost','aria-expanded':true})),
      current.subject&&h('h3',{style:{margin:'2px 0 6px',fontSize:'16px'}},current.subject),
      h('p',{style:{margin:'4px 0 8px'}},next),
      h('div',{style:{...muted,display:'flex',gap:'4px 16px',flexWrap:'wrap'}},
        caseTime('最後更新',current.updated_at),caseTime('本機上次查信',current.last_checked_at),
        caseTime('外部 Gmail 上次核對',current.last_relay_check_at),
        caseTime(current.next_check_at*1000<=Date.now()?'排程已到，待查信':'下次排程查信',current.next_check_at))),
    checkError&&h('p',{role:'status',style:muted},'Wisp 本機暫時無法查信。 ',caseErrorMessage(checkError)),
    message&&h('p',{role:message.kind==='success'?'status':'alert'},message.text),
    questions.length>0&&h('div',{style:{marginTop:'12px'}},h('strong',null,'對方詢問'),
      h('ul',{style:{paddingInlineStart:'20px',marginBlock:'4px 0'}},...questions.map((question,index)=>h('li',{key:index},question)))),
    incoming&&details('查看最近來信',h('p',{style:caseMailText},incoming)),
    draft&&h('section',{'aria-label':'案件草稿',style:{marginTop:'12px',padding:'12px',borderRadius:'8px',
      background:'var(--ui-bg-secondary)'}},
      h('strong',null,current.thread_id?'回覆草稿':'寄件草稿'),
      draft.advocacy?.summary&&h('p',{style:{marginBlock:'6px'}},draft.advocacy.summary),
      draft.recipient&&h('p',{style:{...muted,margin:'3px 0 8px'}},'收件人 ',draft.recipient),
      draft.subject&&h('p',{style:{...muted,margin:'3px 0 8px'}},'主旨 ',draft.subject),
      editing?caseField('郵件正文',h(Textarea,{value:operation.body,maxLength:mailBodyLimit,rows:8,disabled:!!busy,autoFocus:true,
        onChange:e=>setIntent({...operation,body:e.target.value}),style:{width:'100%',fontSize:'inherit'}})):
        h('p',{style:{...caseMailText,margin:'8px 0 0'}},draft.body),
      draft.status==='SEND_REJECTED'&&h('p',{role:'alert'},'上次寄送未完成。修改並保存草稿後可重新檢閱。'),
      revising&&advocacyFields(operation.facts,(field,value)=>
        setIntent({...operation,facts:{...operation.facts,[field]:value}}),!!busy),
      revising&&h('div',{style:actionsRow},
        control('依事實更新草稿',()=>{
          const facts={...operation.facts};
          if(facts.fee_limit_twd==='')delete facts.fee_limit_twd;
          else if(facts.fee_limit_twd!=null)facts.fee_limit_twd=Number(facts.fee_limit_twd);
          return act('advocacy',{...draftIdentity,facts});
        },{primary:true,disabled:!!busy}),
        control('取消',()=>setIntent(null),{disabled:!!busy})),
      editing&&h('div',{style:actionsRow},
        control(busy?'正在保存…':'保存草稿',()=>act('edit',{...draftIdentity,body:operation.body}),
          {primary:true,disabled:!!busy||!operation.body.trim()||operation.body===draft.body}),
        control('取消修改',()=>setIntent(null),{disabled:!!busy})),
      confirming&&h('div',{style:{marginTop:'12px'}},
        h('p',{role:'status',style:{margin:0}},'確認後會寄出目前顯示的草稿。'),
        h('div',{style:actionsRow},
          control(pending?.action==='send'?'正在寄出…':'確認寄出',()=>act('send',draftIdentity),{primary:true,disabled:!!busy}),
          control('取消寄送',()=>setIntent(null),{disabled:!!busy,autoFocus:true}))),
      canEdit&&!editing&&!confirming&&!revising&&h('div',{style:actionsRow},
        needsDetails&&h('p',{style:{flexBasis:'100%',margin:0}},draft.alternate_body?
          '請先補齊草稿中的資料，或選擇先確認收到。':'請先補齊草稿中的資料。'),
        draft.status==='DRAFT'&&control('檢閱並寄出',()=>choose('send'),{primary:!needsDetails,disabled:!!busy||needsDetails}),
        control('修改草稿',()=>choose('edit',{body:draft.body}),{primary:needsDetails,disabled:!!busy}),
        incoming&&control('補充已確認的事實',()=>choose('advocacy',{
          facts:current.advocacy_evidence&&(current.advocacy_evidence.message_id===current.latest_inbound.id||draft.advocacy?.uses_confirmed_facts)?
            {...current.advocacy_evidence.facts}:{}}),{variant:'ghost',disabled:!!busy}),
        draft.alternate_body&&control('改用先確認收到的回覆',()=>choose('edit',{body:draft.alternate_body}),{disabled:!!busy}))),
    (current.sent_message_id||checkingReceipt)&&h('div',{style:{marginTop:'8px'}},
      control(pending?.action==='receipt'?'正在核對寄件收據…':'核對 Gmail 寄件收據',checkReceipt,
        {variant:'ghost',disabled:!!busy}),
      receiptMessage&&h('p',{role:'status',style:muted},receiptMessage)),
    current.lifecycle_state!=='RESOLVED'&&h('div',{style:actionsRow},
      (current.thread_id||checkingReceipt)&&control(pending?.action==='check'?'正在查信…':
        checkingReceipt?'核對是否已寄出':'立即檢查最新來信',()=>act('check'),{disabled:!!busy}),
      !resolving&&canResolve&&
        control('結案',()=>choose('resolve',{caseVersion:current.version}),{variant:'ghost',disabled:!!busy}),
      resolving&&control('確認結案',()=>act('resolve',{version:operation.caseVersion}),{disabled:!!busy}),
      resolving&&control('取消結案',()=>setIntent(null),{disabled:!!busy})));
}

function gmailConfiguration(status,error,recheck){
  const paths=[['用戶端設定檔',status?.client_path],['登入權杖檔',status?.token_path],['登入指令',status?.login_command]];
  return h('section',{'aria-label':'Gmail 授權狀態',style:{...box,...wrap}},
    h('strong',null,'Gmail 授權狀態'),
    h('p',{role:error||status?.ready===false?'alert':'status'},error||status?.message||'正在檢查 Gmail 授權…'),
    status&&status.state!=='ready'&&h('dl',null,...paths.filter(([,value])=>value).map(([label,value])=>
      h('div',{key:label},h('dt',null,label),h('dd',{style:{margin:'0 0 6px'}},h('code',null,value))))),
    control('重新檢查 Gmail 授權',recheck,{disabled:!error&&!status}));
}

export function MailCard({draft,mailStatus,act,busy,docked=false,before}){
  const [edit,setEdit]=useState(null);
  const editable=canEditMail(draft);
  const editing=editable&&edit?.version===draft.version;
  const actions=editable&&(editing?[
    control('保存草稿',async()=>{
      if(await act(draft,'edit',edit.body))setEdit(null);
    },{key:'save',primary:true,disabled:busy||!edit.body.trim()||edit.body.length>mailBodyLimit}),
    control('取消修改',()=>setEdit(null),{key:'discard',disabled:busy})
  ]:[
    draft.status==='DRAFT'&&control('授權寄出',()=>act(draft,'send'),{key:'send',primary:true,disabled:busy||mailStatus?.ready!==true}),
    control('修改草稿',()=>setEdit({version:draft.version,body:draft.body}),{key:'edit',disabled:busy})
  ]);
  const body=h('div',{style:{...box,...wrap}},
    h('p',{role:'status'},mailLabels[draft.status]??draft.status),
    h('dl',null,
      h('dt',{style:{fontWeight:600}},'收件人'),h('dd',{style:{margin:'0 0 8px'}},draft.recipient),
      h('dt',{style:{fontWeight:600}},'原郵件串主旨'),h('dd',{style:{margin:'0 0 8px'}},draft.subject)),
    editing?h('label',null,h('strong',null,'回覆正文'),
      h(Textarea,{value:edit.body,maxLength:mailBodyLimit,rows:8,disabled:busy,autoFocus:true,
        onChange:e=>setEdit({...edit,body:e.target.value}),style:{width:'100%',margin:'8px 0',fontSize:docked?'16px':undefined}})):
      h('div',null,h('strong',null,'回覆正文'),h('pre',{style:{...wrap,whiteSpace:'pre-wrap',fontFamily:'inherit',fontSize:'inherit',
        margin:'8px 0',padding:'10px',background:'var(--ui-bg-quaternary)',color:'var(--ui-text-primary)'}},draft.body)),
    draft.status==='SEND_UNKNOWN'&&h('p',{role:'alert'},'請核對 Gmail 寄件備份與原郵件串。'),
    draft.error&&h('p',{role:'alert'},draft.error),
    draft.status==='SEND_REJECTED'&&h('p',null,'修改並保存草稿後，可重新授權新版本。'),
    (draft.sent_message_id||draft.outgoing_message_id)&&details('Gmail 寄送收據',h('dl',null,
      draft.sent_message_id&&h('div',null,h('dt',null,'Gmail 訊息 ID'),h('dd',{style:{margin:0}},h('code',null,draft.sent_message_id))),
      draft.outgoing_message_id&&h('div',null,h('dt',null,'寄件 Message-ID'),h('dd',{style:{margin:0}},h('code',null,draft.outgoing_message_id)))),
      draft.status!=='SENT'));
  const label='Gmail 回覆草稿';
  if(!docked)return h('article',{'aria-label':label},before,body,actions&&h('div',{style:{...actionsRow,padding:'0 14px 14px'}},actions));
  return h('article',{'aria-label':label,style:taskLayout},
    h('div',{role:'region','aria-label':'草稿內容',tabIndex:0,style:{...scrollArea,flex:'1 1 auto'}},before,body),
    actions&&h('footer',{'aria-label':'Gmail 草稿操作',style:footerStyle},h('div',{style:{...actionsRow,marginTop:0}},actions)));
}

function GmailWorkflow({ctx,draftId,sessionId,configurationOnly=false}){
  useValue(host.state.focusedStoredSessionId);useValue(host.state.profile);useValue(host.state.focusedSessionProfile);useGatewayActivationEpoch();
  const compact=useCompactLayout();
  const scope=currentScope();
  const key=JSON.stringify([scope.key,draftId,sessionId,configurationOnly]);
  const scoped=sameScope(scope);
  const onTarget=!sessionId||(scoped&&scope.session===sessionId);
  const permitted=!configurationOnly&&scoped&&onTarget;
  const [authorization,setAuthorization]=useState(null),[refreshAuthorization,setRefreshAuthorization]=useState(0);
  const [snapshot,setSnapshot]=useState(null),[readError,setReadError]=useState(null),[actionError,setActionError]=useState(null);
  const [pending,setPending]=useState(null),[selection,setSelection]=useState(null),[expandedScope,setExpandedScope]=useState(null);
  const operation=useRef(null),actionGeneration=useRef(0);
  const dialogOpen=!!(compact&&draftId&&permitted&&expandedScope===key);
  const frame=useDialogFrame(dialogOpen);
  useEffect(()=>{setExpandedScope(null);},[key]);
  useEffect(()=>{
    if(!onTarget)return;
    let alive=true;
    const read=async()=>{
      try{
        const status=await ctx.rest('/gmail/status');
        if(alive&&currentScope().key===scope.key)setAuthorization({key,status});
      }catch(e){
        if(alive&&currentScope().key===scope.key)setAuthorization({key,error:String(e.message??e).slice(0,1000)});
      }
    };
    void read();
    return()=>{alive=false;};
  },[key,refreshAuthorization]);
  useEffect(()=>{
    if(!permitted)return;
    let alive=true,polling=false;
    const refresh=async()=>{
      if(polling||!sameScope(scope))return;
      polling=true;
      const generation=actionGeneration.current;
      try{
        const path=draftId?`/gmail/drafts/${draftId}`:'/gmail/drafts';
        const response=await ctx.rest(`${path}?session_id=${encodeURIComponent(scope.session)}`);
        const rows=draftId?[response]:response.drafts;
        if(alive&&sameScope(scope)&&generation===actionGeneration.current){
          setSnapshot({key,drafts:rows.filter(draft=>draft?.session_id===scope.session&&(!draftId||draft.id===draftId))});
          setReadError(null);
        }
      }catch(e){
        if(alive&&sameScope(scope)&&generation===actionGeneration.current)setReadError({key,message:String(e.message??e).slice(0,1000)});
      }finally{polling=false;}
    };
    void refresh();
    const timer=setInterval(refresh,1500);
    return()=>{alive=false;clearInterval(timer);};
  },[key]);
  const drafts=snapshot?.key===key?snapshot.drafts:null;
  const status=authorization?.key===key?authorization.status:null;
  const statusError=authorization?.key===key?authorization.error:null;
  const busy=pending?.key===key;
  const recheckAuthorization=()=>{
    setAuthorization(null);
    setRefreshAuthorization(value=>value+1);
  };
  const act=async(draft,action,text)=>{
    const allowed=action==='edit'?canEditMail(draft):action==='send'&&draft.status==='DRAFT'&&status?.ready===true;
    if(!allowed||!permitted||!sameScope(scope)||operation.current?.key===key||draft.session_id!==scope.session||
      !/^[a-f0-9]{32}$/.test(draft.id)||!drafts?.some(row=>row.id===draft.id&&row.version===draft.version&&row.status===draft.status))return null;
    const request={key};
    operation.current=request;
    setPending(request);
    setActionError(null);
    actionGeneration.current++;
    try{
      const body={session_id:scope.session,version:draft.version};
      if(action==='edit')body.body=text;
      const updated=await ctx.rest(`/gmail/drafts/${draft.id}/${action}`,{method:'POST',body});
      if(!sameScope(scope)||updated?.id!==draft.id||updated.session_id!==scope.session)return null;
      setSnapshot(previous=>previous?.key===key?{key,drafts:previous.drafts.map(row=>row.id===updated.id?updated:row)}:previous);
      return updated;
    }catch(e){
      if(sameScope(scope))setActionError({key,message:actionFailure(e)});
      return null;
    }finally{
      if(action==='send'&&sameScope(scope))recheckAuthorization();
      actionGeneration.current++;
      if(operation.current===request)operation.current=null;
      setPending(current=>current===request?null:current);
    }
  };
  const current=permitted&&(drafts?.find(draft=>selection?.key===key&&selection.id===draft.id)??drafts?.[0]);
  const wrongScope=h('p',{style:box},'請開啟草稿所屬的對話與 profile。');
  const configuration=onTarget&&gmailConfiguration(status,statusError,recheckAuthorization);
  if(configurationOnly)return configuration||wrongScope;
  const messages=h('div',null,configuration,!permitted&&wrongScope,
    readError?.key===key&&h('p',{role:'alert',style:{...box,...wrap}},`無法讀取 Gmail 草稿。 ${readError.message}`),
    actionError?.key===key&&h('p',{role:'alert',style:{...box,...wrap}},`Gmail 操作未完成。 ${actionError.message}`),
    permitted&&!drafts&&readError?.key!==key&&h('p',{role:'status',style:box},'正在讀取 Gmail 草稿…'),
    drafts?.length===0&&h('p',{style:box},'這個對話沒有 Gmail 回覆草稿。'));
  const renderCard=(draft,docked,before)=>h(MailCard,{key:JSON.stringify([key,draft.id]),draft,docked,busy,act,before,mailStatus:status});
  if(compact&&draftId){
    const trigger=current?h('section',{style:{...box,...wrap}},
      h('strong',null,current.subject),h('p',{style:muted},mailLabels[current.status]??current.status),
      h(DialogTrigger,{asChild:true},control('展開 Gmail 草稿',undefined))):messages;
    return compactDialog({title:'Wisp Gmail',closeLabel:'關閉草稿',open:dialogOpen,frame,trigger,
      onOpenChange:open=>setExpandedScope(open&&permitted&&sameScope(scope)?key:null),
      content:dialogOpen&&current?renderCard(current,true,messages):messages});
  }
  if(compact&&current){
    const picker=drafts.length>1&&h('label',{style:{...box,display:'block',flexShrink:0}},'選擇草稿',
      h('select',{'aria-label':'選擇 Gmail 草稿',value:current.id,disabled:busy,style:selectStyle,onChange:e=>setSelection({key,id:e.target.value})},
      ...drafts.map(draft=>h('option',{key:draft.id,value:draft.id},draft.subject))));
    return h('div',{style:{...taskLayout,...workflowStyle}},picker,
      h('div',{style:{...taskLayout,flex:'1 1 0'}},renderCard(current,true,messages)));
  }
  return h('div',{style:{height:'100%',overflow:'auto',...workflowStyle}},messages,
    ...(permitted?(drafts??[]):[]).map(draft=>renderCard(draft,false)));
}

const memoryCategories={format:'語言與交付格式',preference:'個人偏好',decision:'已確認的決策'};
const blankMemory={scope:'personal',category:'format',content:'',task_id:''};
const memoryFields={
  MEMORY_SENSITIVE_CONTENT:'內容疑似包含憑證或敏感號碼。請移除後再儲存。',
  MEMORY_PROJECT_REQUIRED:'請選擇目前對話中的專案任務。',
  MEMORY_SOURCE_UNAVAILABLE:'目前無法使用所選的來源任務。',
  MEMORY_VERSION_CONFLICT:'這條記憶已被修改。請重新整理後再操作。',
  MEMORY_NOT_FOUND:'這條記憶已刪除。請重新整理。'
};

function TaskMemoryHints({task}){
  const rows=task.user_preferences??[];
  if(!rows.length)return null;
  return details(task.status==='DRAFT'?'規劃參考偏好':'交付格式偏好',
    h('ul',null,...rows.map((row,index)=>h('li',{key:index,style:wrap},row.content))));
}

function MemoryManager({ctx}){
  useValue(host.state.focusedStoredSessionId);useValue(host.state.profile);useValue(host.state.focusedSessionProfile);
  useGatewayActivationEpoch();
  const scope=currentScope();
  const [snapshot,setSnapshot]=useState(null),[editing,setEditing]=useState(null),[projects,setProjects]=useState(null);
  const [confirm,setConfirm]=useState(null),[error,setError]=useState(null),[pending,setPending]=useState(null);
  const operation=useRef(null);
  const rows=snapshot?.key===scope.key?snapshot.rows:null;
  const draft=editing?.key===scope.key?editing.value:null;
  const busy=pending?.key===scope.key;
  const problem=error?.key===scope.key?error.message:null;
  const showError=failure=>{
    const code=Object.keys(memoryFields).find(value=>String(failure?.message??'').includes(value));
    setError({key:scope.key,message:memoryFields[code]??'無法更新記憶。請確認連線後再試。'});
  };
  const run=async operationBody=>{
    if(!sameScope(scope)||operation.current?.key===scope.key)return;
    const current={key:scope.key};
    operation.current=current;setPending(current);setError(null);
    try{
      await operationBody();
    }catch(failure){if(sameScope(scope))showError(failure);}
    finally{
      if(operation.current===current)operation.current=null;
      setPending(value=>value===current?null:value);
    }
  };
  const refresh=()=>run(async()=>{
    const response=await ctx.rest('/memories');
    if(sameScope(scope))setSnapshot({key:scope.key,rows:response.memories});
  });
  useEffect(()=>{void refresh();},[scope.key]);
  const edit=value=>{
    setEditing({key:scope.key,value});
    setConfirm(null);
  };
  const change=patch=>edit({...draft,...patch});
  const chooseScope=kind=>{
    change({scope:kind,task_id:''});
    if(kind==='project'&&projects?.key!==scope.key)void run(async()=>{
      const response=await ctx.rest(`/tasks?session_id=${encodeURIComponent(scope.session)}`);
      if(sameScope(scope))setProjects({key:scope.key,tasks:response.tasks.filter(task=>
        task.session_id===scope.session&&task.workspace_mode!=='general'&&task.repo)});
    });
  };
  const mutate=(method,body)=>run(async()=>{
    const result=await ctx.rest('/memories',{method,body});
    if(!sameScope(scope))return;
    let next;
    if(method==='POST')next=[result,...rows];
    else if(method==='PATCH')next=rows.map(row=>row.id===result.id?result:row);
    else next=rows.filter(row=>row.id!==body.id);
    setSnapshot({key:scope.key,rows:next});setEditing(null);setConfirm(null);
  });
  const identity=row=>({id:row.id,version:row.version});
  const save=()=>{
    const data={category:draft.category,content:draft.content};
    if(draft.id)return mutate('PATCH',{...identity(draft),...data});
    return mutate('POST',{session_id:scope.session,scope:draft.scope,...data,
      ...(draft.scope==='project'?{task_id:draft.task_id}:{})});
  };
  if(!sameScope(scope))return h('p',{style:box},'請在目前的 profile 打開一個已儲存的對話，作為記憶來源。');
  const projectTasks=projects?.key===scope.key?projects.tasks:null;
  return h('div',{style:{height:'100%',overflow:'auto',...workflowStyle}},
    h('header',{style:box},
      h('h2',{style:{margin:0,fontSize:'16px'}},'Goal 偏好'),
      h('p',{style:muted},'一般對話的記憶使用 Hermes。這些偏好只供 Wisp Goal 與已批准的交付工作採用。'),
      h('div',{style:actionsRow},control('新增記憶',()=>edit(blankMemory),{primary:true,disabled:busy||!rows}),
        control('重新整理',refresh,{disabled:busy}))),
    problem&&h('p',{role:'alert',style:box},problem),
    !rows&&!problem&&h('p',{role:'status',style:box},'讀取記憶中…'),
    draft&&h('section',{'aria-label':draft.id?'編輯記憶':'新增記憶',style:box},
      h('label',{style:{display:'block'}},'類別',
        h('select',{style:selectStyle,value:draft.category,disabled:busy,onChange:e=>change({category:e.target.value})},
          ...Object.entries(memoryCategories).map(([id,label])=>h('option',{key:id,value:id},label)))),
      !draft.id&&h('label',{style:{display:'block'}},'適用範圍',
        h('select',{style:selectStyle,value:draft.scope,disabled:busy,onChange:e=>chooseScope(e.target.value)},
          h('option',{value:'personal'},'本 profile 的個人偏好'),h('option',{value:'project'},'同一專案'))),
      !draft.id&&draft.scope==='project'&&h('label',{style:{display:'block'}},'來源任務',
        h('select',{style:selectStyle,value:draft.task_id,disabled:busy,onChange:e=>change({task_id:e.target.value})},
          h('option',{value:''},'選擇目前對話的專案任務'),
          ...(projectTasks??[]).map(task=>h('option',{key:task.objective_id,value:task.objective_id},
            objectivePreview(task.objective)))),
        projectTasks?.length===0&&h('p',{style:muted},'這個對話尚無可綁定的專案任務。')),
      h('label',{style:{display:'block'}},'內容',
        h(Textarea,{value:draft.content,rows:4,maxLength:1000,disabled:busy,
          onChange:e=>change({content:e.target.value}),style:{width:'100%',fontSize:'16px'}})),
      h('div',{style:actionsRow},control('儲存記憶',save,{primary:true,disabled:busy||!draft.content.trim()||
          (!draft.id&&draft.scope==='project'&&!draft.task_id)}),
        control('取消',()=>setEditing(null),{disabled:busy}))),
    rows?.length===0&&!draft&&h('p',{style:box},'這個 profile 還沒有記憶。'),
    ...(rows??[]).map(row=>h('article',{key:row.id,style:{...box,...wrap}},
      h('strong',null,`${memoryCategories[row.category]} · ${row.scope==='personal'?'個人':'專案'}`),
      h('p',{style:{whiteSpace:'pre-wrap',margin:'6px 0'}},row.content),
      row.project&&h('p',{style:muted},row.project),
      h('small',{style:muted},`${row.enabled?'已啟用':'已停用'} · 來源對話 ${row.source_session_id}`,
        row.source_task_id&&` · 任務 ${row.source_task_id}`,` · 更新於 ${new Date(row.updated_at*1000).toLocaleString()}`),
      confirm?.key===scope.key&&confirm.id===row.id?
        h('div',{style:actionsRow},control('確認刪除',()=>mutate('DELETE',identity(row)),{disabled:busy}),
          control('保留',()=>setConfirm(null),{disabled:busy})):
        h('div',{style:actionsRow},control('編輯',()=>edit(row),{disabled:busy}),
          control(row.enabled?'停用':'啟用',()=>mutate('PATCH',{...identity(row),enabled:!row.enabled}),{disabled:busy}),
          control('刪除',()=>{setConfirm({key:scope.key,id:row.id});setEditing(null);},{disabled:busy})))));
}

function setInitialChatTextSize(){
  const key='wisp.chat-readability.v1';
  if(!host.settings)return;
  try{
    const storage=window.localStorage;
    if(!storage||storage.getItem(key)!==null)return;
    const scale=host.settings.get('chatTextScale');
    if(scale<125)host.settings.set('chatTextScale',125);
    storage.setItem(key,'1');
  }catch{/* Older desktops and blocked local storage keep their native appearance settings. */}
}

export default {
  id:'wisp-core',name:'Wisp 開發流程',
  // Hermes still gives an explicit user disable precedence over this default.
  defaultEnabled:typeof window!=='undefined'&&window.location?.origin==='https://wisp.momonong.me',
  register(original){
    setInitialChatTextSize();
    const ctx=Object.create(original,{rest:{value:gatewayReads(original)}});
    if(window.location?.protocol==='https:' && /Android/i.test(window.navigator?.userAgent??'')
        && typeof ctx.registerSettingsPage==='function'){
      const phoneLink=(path,label)=>h('a',{
        href:`intent://settings/${path}#Intent;scheme=wisp;package=me.momonong.wisp;end`,
        style:{...touchTarget,display:'flex',alignItems:'center',color:'inherit',textDecoration:'underline'}
      },label);
      ctx.registerSettingsPage({id:'android',title:'Wisp 手機設定',icon:'device-mobile',
        render:()=>h('section',{style:box},
          h('h2',null,'Wisp 手機設定'),
          h('p',{style:muted},'在這台手機的 Wisp App 中管理。'),
          phoneLink('connection','變更連線位置'),phoneLink('updates','應用程式更新'))});
    }
    const openWorkspace=workspaceOpener(ctx);
    if(!openWorkspace)ctx.register({id:'workflow',area:'panes',title:'Wisp 任務',data:{placement:'right',width:'380px'},render:()=>h(Workflow,{ctx})});
    ctx.register({id:'task-card',area:TRANSCRIPT_DIRECTIVE_AREA,data:{name:'wisp-task',render:({attrs,sessionId})=>
      /^[a-f0-9]{32}$/.test(attrs.id??'')?h(Workflow,{ctx,taskId:attrs.id,sessionId,openWorkspace}):null}});
    ctx.register({id:'composer-draft',area:'composer.middleware',order:0,data:{handler:draft=>composerDraft(ctx,draft)}});
    if(!openWorkspace){
      ctx.register({id:'gmail',area:'panes',title:'Wisp Gmail',data:{placement:'right',width:'380px'},render:()=>h(GmailWorkflow,{ctx})});
      ctx.register({id:'memories',area:'panes',title:'Goal 偏好',data:{placement:'right',width:'380px'},render:()=>h(MemoryManager,{ctx})});
    }
    ctx.register({id:'mail-card',area:TRANSCRIPT_DIRECTIVE_AREA,data:{name:'wisp-mail',render:({attrs,sessionId})=>{
      if(attrs.id===undefined)return h(GmailWorkflow,{ctx,sessionId,configurationOnly:true});
      return /^[a-f0-9]{32}$/.test(attrs.id)?h(GmailWorkflow,{ctx,draftId:attrs.id,sessionId}):null;
    }}});
    ctx.register({id:'case-card',area:TRANSCRIPT_DIRECTIVE_AREA,data:{name:'wisp-case',render:({attrs,sessionId})=>
      attrs.id===undefined||caseTaskId.test(attrs.id)?h(CaseWorkflow,{ctx,taskId:attrs.id,sessionId}):null}});
    ctx.register({id:'case-status',area:'composer.top',render:()=>h(CaseWorkflow,{ctx,banner:true})});
    ctx.register({id:'workspace-entry',area:openWorkspace?'composer.leading':'composer.actions',
      render:()=>h(WorkspaceEntry,{ctx,openWorkspace})});
    registerNativeProjectHome(ctx);
    if(Dialog&&DialogContent&&DialogTitle&&DialogTrigger&&typeof host.openSession==='function'){
      ctx.register({id:'conversation-projects',area:'composer.leading',render:()=>h(ConversationProjects,{ctx})});
      const device=window.navigator;
      const ipad=/iPad/i.test(device?.userAgent??'')||(device?.platform==='MacIntel'&&device.maxTouchPoints>1);
      const entry={auto:ipad&&!window.wispDesktop&&window.location?.protocol==='https:'&&
        !window.location.search&&['','#/'].includes(window.location.hash||'')};
      ctx.register({id:'project-overview',area:'composer.leading',render:()=>h(ProjectOverview,{ctx,entry})});
    }
    if(Popover&&PopoverContent&&PopoverTrigger&&typeof host.openSession==='function')
      ctx.register({id:'case-notices',area:'titleBar.center',render:()=>h(CaseNotices,{ctx})});
  }
};
