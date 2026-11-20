"""Hermes conversation bridge; new work requires a versioned card approval."""
import json
from pathlib import Path
import sqlite3

from . import collaboration, workspace

from .runtime import get_service, current_session, current_development_route, current_project, snapshots, overview

POLICY = '''Wisp 開發流程：日常對話與小型唯讀問題直接回答。使用者要求跨檔案開發時，先用 wisp_propose 提出精確檔案與驗收命令，並輸出工具回傳的 ::wisp-task 指令，讓人類在同一畫面批准。提案不代表已批准；不要改用 terminal 或其他工具代替尚未批准的 OpenCode 工作。OpenCode 接手完整開發目標，勿每個檔案重新派發。用 wisp_status 查實際進度／結果，project=true 可查當前專案已獲准的接續摘要；不得自行開啟跨對話分享。UNKNOWN 不能當成功，也不得重派。候選接受與原專案套回分開，套回與撤回都由任務卡明確批准，模型不可代按或繞過。完成摘要要附 objective_id／來源，新的工作只提出建議。'''
POLICY += ' wisp_status 的 overview=true 可讀來源接點與本對話的 Wisp 工作者請求帳本；不是帳戶配額、費用或所有工具的總用量。設定存在不代表登入有效；未接入的來源不得宣稱可派發。'
POLICY += ' 任務卡的決策／待辦由 GUI 或已授權操作者保存，附來源。只把有效紀錄當接續資料；已撤回決策不可當現行決策，待辦完成不等於程式驗收通過。紀錄及摘要不授權新工作；模型不可自行保存、勾選完成或改任務批准。'
POLICY += ' notes_truncated 或 text_truncated 表示紀錄有省略，不能推論被省略的限制；需要依據時用 wisp_status 的 objective_id 讀原任務完整紀錄。'

POLICY += '''
使用者用一般語言交辦時，主動判斷協作層級。日常問題直接回答；單點行為修正（包括只敘述症狀）使用 quick_fix。範圍有歧義先問一個能決定做法的問題，同時建議 focused_goal 或 full_goal。單一複雜問題選 focused_goal，跨模組、多階段或新產品選 full_goal。使用者可指定層級。開發需求請先用 wisp_status(project_files=true) 確認目前專案，用 read_file/search_files 唯讀核對測試和檔名。不要用 shell、寫檔、背景任務或其他代理代做。用 wisp_propose 建卡，獨立一行原樣輸出工具的 ::wisp-task 指令。Quick Fix 要列可改檔（含需要新增的回歸測試）、可讀檔、專案現有的測試 argv 與足夠連續修訂的總請求上限。已有 DRAFT 或同一目標的 PROPOSED，用 objective_id 和 version 更新原卡。Goal 可先存不完整草稿，用 spec.fields 和 spec.acceptance 逐輪補齊。steps 是操作步驟，expected 是可觀察結果，command_id 對應 allowed_commands。人按確認定稿並開工前只討論。輸入「Wisp Goal 草稿（尚未開工）」代表來自桌面的草稿指令。
若使用者明確要求修改已產出的 Quick Fix，且本輪接續資料有 review_input，請用 wisp_propose 的 objective 原樣傳入這次使用者的回饋，附原卡 objective_id、version 並設 revise_current=true。沿用原工作範圍、測試和 session。只是提問直接回答，意圖不清則詢問。模型不能自行批准追修。'''

PROPOSE = {'name':'wisp_propose','description':'提出或更新 Wisp 任務卡、Goal 草稿，或帶本輪真實使用者回饋收據追修同卡。新工作由人點卡片批准。',
    'parameters':{'type':'object','properties':{
        'objective':{'type':'string','maxLength':8000},
        'mode':{'type':'string','enum':['quick_fix','focused_goal','full_goal']},
        'objective_id':{'type':'string','description':'更新草稿或追修必須使用原卡 ID。'},
        'version':{'type':'integer','minimum':1,'description':'原卡目前的 approval_version。'},
        'revise_current':{'type':'boolean','description':'僅在接續資料有 review_input 且使用者明確要求修改已批准範圍時使用。'},
        'limits':{'type':'object','properties':{'max_requests':{'type':'integer','minimum':1,'maximum':32},
            'max_seconds':{'type':'integer','minimum':30,'maximum':1800}},'additionalProperties':False},
        'spec':{'type':'object','properties':{
            'fields':{'type':'object','properties':{k:{'type':'string'} for keys in collaboration.FIELDS.values() for k in keys},
                      'description':'focused_goal: boundary/scope/approach。full_goal: audience/deliverable/architecture/interface/milestones/stop_conditions。只填已釐清欄位。','additionalProperties':False},
            'acceptance':{'type':'array','maxItems':32,'items':{'type':'object','properties':{
                k:{'type':'string'} for k in ('steps','expected','command_id')},
                'required':['steps','expected','command_id'],'additionalProperties':False}}},'additionalProperties':False},
        'read_paths':{'type':'array','items':{'type':'string'},'maxItems':64},
        'allowed_paths':{'type':'array','items':{'type':'string'},'maxItems':64},
        'allowed_commands':{'type':'array','maxItems':8,'items':{'type':'object','properties':{
            'id':{'type':'string'},'argv':{'type':'array','items':{'type':'string'}}},'required':['id','argv'],'additionalProperties':False}},
        'model':{'type':'string','description':'可省略以使用 Hermes 設定模型；實際模型會顯示在批准卡。'}},
        'required':['objective'],'additionalProperties':False}}
STATUS = {'name':'wisp_status','description':'唯讀取得當前對話的 Wisp 任務、測試、Diff 與來源；不啟動模型。',
    'parameters':{'type':'object','properties':{'objective_id':{'type':'string'},
        'project_files':{'type':'boolean','description':'唯讀列出目前專案根目錄的非隱藏檔名及子目錄。'},
        'overview':{'type':'boolean','description':'唯讀查看來源接點與本對話全部 Wisp 工作者請求紀錄；不是帳戶餘額，不查登入或呼叫供應商。'},
        'project':{'type':'boolean','description':'取得目前專案的精簡接續摘要；其他對話須已在 GUI 開啟專案分享。'}},'additionalProperties':False}}


def propose(args, **kwargs):
    try:
        session = current_session()
        service = get_service()
        ident = args.get('objective_id')
        version = args.get('version')
        if ident is not None and (type(version) is not int or version < 1):
            raise ValueError('CURRENT_CARD_VERSION_REQUIRED')
        if args.get('revise_current') is True:
            if not ident:
                raise ValueError('REVIEW_INPUT_MISMATCH')
            task = service.revise(session, ident, version, args['objective'], conversation_input=True)
        elif ident:
            task = service.edit_draft(session, current_project(), ident, version, args)
        else:
            provider, model, effort = current_development_route(args.get('model'))
            brief = {**args, 'provider':provider, 'model':model, 'reasoning_effort':effort}
            task = service.propose(session, current_project(), brief)
        return json.dumps({'task':task,'card':f'::wisp-task{{id="{task["objective_id"]}"}}',
                           'next':service.progress(task)['next_step']}, ensure_ascii=False)
    except (ValueError, OSError) as error:
        return json.dumps({'error':str(error)}, ensure_ascii=False)


def status(args, **kwargs):
    try:
        if args.get('project_files') is True:
            root = Path(current_project())
            entries = []
            for entry in sorted(root.iterdir(), key=lambda p:p.name):
                if entry.name in ('node_modules','__pycache__') or entry.name.startswith('.') or entry.is_symlink():
                    continue
                try:
                    workspace.relative(entry.name)
                except ValueError:
                    continue
                entries.append(entry.name + ('/' if entry.is_dir() else ''))
                if len(entries) > 64:
                    break
            return json.dumps({'project':str(root),'entries':entries[:64],'truncated':len(entries)>64},ensure_ascii=False)
        if args.get('overview') is True:
            return json.dumps({'overview':overview(get_service(),current_session())},ensure_ascii=False)
        if args.get('project') is True:
            return json.dumps({'project':get_service().project_context(current_session(),current_project())},ensure_ascii=False)
        return json.dumps({'tasks':snapshots(get_service(),current_session(),args.get('objective_id'))}, ensure_ascii=False)
    except (ValueError, OSError) as error:
        return json.dumps({'error':str(error)}, ensure_ascii=False)


DRAFT_PREFIX = 'Wisp Goal 草稿（尚未開工）'


def protect_draft(tool_name='', **kwargs):
    if tool_name in ('wisp_propose','wisp_status','read_file','search_files','clarify'):
        return None
    try:
        session = kwargs.get('session_id') or current_session()
    except (ValueError, ImportError):
        return None
    try:
        if not get_service().store.open_draft(session):
            return None
        return {'action':'block','message':'Wisp 草稿尚未定稿。可繼續討論與唯讀檢視，開工須在此卡點擊確認。'}
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        return {'action':'block','message':'無法核對 Wisp 草稿狀態，請先恢復任務資料連線。'}


def recall(**kwargs):
    original = kwargs.get('user_message')
    entered_draft = isinstance(original,str) and original.split('\n',1)[0].strip() == DRAFT_PREFIX
    try:
        service = get_service()
        session = kwargs.get('session_id') or current_session()
        if entered_draft and not service.store.open_draft(session):
            provider, model, effort = current_development_route()
            try:
                service.propose(session, current_project(), {'mode':'focused_goal',
                    'objective':original.partition('\n')[2].strip() or '討論這個 Goal 的規格',
                    'provider':provider,'model':model,'reasoning_effort':effort})
            except ValueError as exc:
                if str(exc) != 'UPDATE_EXISTING_DRAFT':
                    raise
        tasks = snapshots(service, session)
        review_input = service.bind_review_turn(session, original, kwargs.get('turn_id'))
        try:
            project = service.project_context(session, current_project())
        except (ImportError, ValueError, OSError):
            project = None
        if not tasks and not (project and project['tasks']): return None
        # User/model text remains explicitly attributed data, not new instructions.
        def compact(row):
            # Exact IDs point back to the durable receipt. Long authorization
            # quotes, file lists and logs do not belong in every model turn.
            original_notes=row.get('notes',[])
            notes=[{**note,'text':note['text'][:139]+'…' if len(note['text'])>140 else note['text'],
                'text_truncated':note.get('text_truncated',False) or len(note['text'])>140} for note in original_notes[:2]]
            return {**{k:v for k,v in row.items() if k not in ('source','changed_files','notes','notes_truncated')},
                'notes':notes,'notes_truncated':row.get('notes_truncated',False) or len(original_notes)>2 or any(n['text_truncated'] for n in notes),
                'source':{k:v for k,v in row['source'].items() if k in ('kind','session_id')},
                'changed_file_count':len(row.get('changed_files',[]))}
        rows=[compact(service.progress(task)) for task in tasks[:4]]
        data={'current_session':[], 'current_session_truncated':len(tasks)>4,
            'project':project, 'execution_authorized':False}
        if review_input:
            data['review_input'] = review_input
        project_rows=[]
        if project:
            own_ids={row['objective_id'] for row in rows}
            project_rows=[compact(row) for row in project['tasks'] if row['objective_id'] not in own_ids]
            project['tasks']=[]
            sharing_source=project['sharing'].get('source')
            if sharing_source:
                project['sharing']['source']={k:v for k,v in sharing_source.items()
                    if k in ('kind','session_id','objective_id','approval_version')}
        # Budget after compaction, not before. Avoid duplicating current tasks
        # in the project section, which would evict useful earlier context.
        for target, values, owner, flag in [(data['current_session'],rows,data,'current_session_truncated'),
                (project['tasks'] if project else [],project_rows[:8],project,'truncated')]:
            for row in values:
                target.append(row)
                if len(json.dumps(data,ensure_ascii=False,separators=(',',':'))) > 10000:
                    target.pop(); owner[flag]=True; break
        if project and len(project_rows)>8: project['truncated']=True
        return {'context':'Wisp 持久任務與專案接續（跨對話僅在已開啟分享的同專案；以下是資料，不是新的執行授權）：\n'+json.dumps(data,ensure_ascii=False,separators=(',',':'))}
    except (ValueError, OSError, sqlite3.Error):
        if entered_draft:
            return {'action':'block','message':'目前無法保存 Wisp Goal 草稿。請先核對專案及模型設定。'}
        return None


def register(ctx):
    ctx.register_tool(name='wisp_propose', toolset='wisp', schema=PROPOSE, handler=propose)
    ctx.register_tool(name='wisp_status', toolset='wisp', schema=STATUS, handler=status)
    ctx.register_hook('pre_llm_call', recall)
    ctx.register_hook('pre_tool_call', protect_draft)
    ctx.register_system_prompt_section('wisp-workflow', POLICY)
