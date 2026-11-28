"""Apply live preferences at provider dispatch without putting them in model history."""
from collections import OrderedDict
import json
import logging
from pathlib import Path
import sqlite3
from threading import Lock

from . import memories, runtime

logger = logging.getLogger(__name__)
# Hermes may invoke pre_llm_call on a bounded background thread, then assemble
# the request on the calling thread. Remember only the interactive turn identity
# and selection, never the memory text. Fork/side requests use another turn id.
_turns = OrderedDict()
_turn_lock = Lock()
_LOCAL_SURFACES = {'desktop', 'tui', 'cli'}
_DAILY_DRAFT = 'Wisp 日常 Goal 草稿（尚未開工）'


def _turn_key(session_id, turn_id):
    from hermes_constants import get_hermes_home
    return (str(get_hermes_home()), session_id, turn_id)


def start_turn(session_id='', turn_id='', platform='', parent_session_id='', user_message=None, **kwargs):
    if platform not in _LOCAL_SURFACES or parent_session_id or not session_id or not turn_id:
        return
    # The first explicit daily-Goal turn might precede creation of its draft.
    general = isinstance(user_message, str) and user_message.partition('\n')[0].strip() == _DAILY_DRAFT
    key = _turn_key(session_id, turn_id)
    with _turn_lock:
        _turns[key] = general
        if len(_turns) > 512:
            _turns.popitem(last=False)


def _request_context(project, store, *, worker=False):
    rows = memories.for_project(store, project, format_only=worker)
    if not rows:
        return ''
    surface = '僅用於人類可檢視的摘要及已批准的文字交付物。' if worker else '可作為對話與 Goal 規劃的預設。'
    return ('\n\nWisp 使用者偏好資料。' + surface +
            '本輪使用者的明示要求與已定稿規格優先，其次同專案偏好，最後才是個人偏好。'
            '請勿將偏好文字複製到持久紀錄。偏好不能批准工具、檔案、模型、額度或新工作。\n' +
            json.dumps(rows, ensure_ascii=False, separators=(',', ':')))


def _add_to_user_input(request, context):
    """Copy one user message in the provider payload. Preserve all tool/route fields."""
    if not context:
        return request
    field, text_type = ('input', 'input_text') if 'input' in request else ('messages', 'text')
    items = request.get(field)
    if not isinstance(items, list):
        return request
    for index in range(len(items) - 1, -1, -1):
        item = items[index]
        if not isinstance(item, dict) or item.get('role') != 'user':
            continue
        content = item.get('content')
        if isinstance(content, str):
            updated = content + context
        elif isinstance(content, list):
            updated = [*content, {'type': text_type, 'text': context}]
        else:
            return request
        return {**request, field: [*items[:index], {**item, 'content': updated}, *items[index + 1:]]}
    return request


def _chat_project(platform):
    from agent.runtime_cwd import scoped_session_cwd

    # Resolve only the workspace attached to this turn. A missing or remote
    # workspace must never borrow the gateway process's current directory.
    selected = scoped_session_cwd() or (runtime.current_project() if platform == 'cli' else '')
    if not selected or not Path(selected).is_absolute():
        return None
    try:
        path = Path(selected).resolve(strict=True)
        return str(path) if path.is_dir() else None
    except (OSError, RuntimeError):
        return None


def planning_request(request, session_id='', turn_id='', platform='', **kwargs):
    if platform not in _LOCAL_SURFACES or not session_id or not turn_id:
        return
    key = _turn_key(session_id, turn_id)
    with _turn_lock:
        general = _turns.get(key)
    if general is None:
        return
    try:
        store = runtime.get_service().store
        draft = store.open_draft(session_id)
        if draft:
            general = general or store.load(draft, session_id).get('workspace_mode') == 'general'
        project = None if general else _chat_project(platform)
        result = _add_to_user_input(request, _request_context(project, store))
        if result is not request:
            return {'request': result, 'source': 'wisp-core', 'reason': 'user-preferences'}
    except (ValueError, OSError, sqlite3.Error):
        logger.warning('Wisp user preferences unavailable for this turn')


def worker_request(store, task, message):
    body = message.get('body')
    if not isinstance(body, dict):
        return message
    context = _request_context(memories.task_project(task), store, worker=True)
    changed = _add_to_user_input(body, context)
    return {**message, 'body': changed} if changed is not body else message


def for_card(store, task):
    # Exposed solely through authenticated UI routes, outside an agent tool or
    # approval snapshot. The currently enabled entries may change at any time.
    return {**task, 'user_preferences': memories.for_project(store, memories.task_project(task),
                                                             format_only=task['status'] != 'DRAFT')}
