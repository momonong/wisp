"""Translate supported Hermes requests to the Quota Broker Families contract."""

import base64
import json
import re
from types import SimpleNamespace

from . import case_advice


MAX_TEXT_BYTES = 96 * 1024
MAX_IMAGE_BYTES = 1024 * 1024
MAX_PARTS = 32
MAX_ARGS_BYTES = 65536
MAX_OUTPUT_TOKENS = 1024
FUNCTION_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_-]{0,127}')
CALL_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
CLASSIFY = re.compile(r'^\s*(?:(?:please\s+)?classify\b|(?:請\s*)?(?:(?:幫我|替我)\s*)?'
                      r'(?:分類|歸類|[把將][^\n]{1,60}(?:分類成|歸類成)))', re.IGNORECASE)
CLASSIFIER_INSTRUCTIONS = ('根據使用者提供的類別作分類，使用與使用者相同的語言。每個項目預設只選最合適的一個類別。'
                           '只有使用者明確允許複選才列多個。資訊不足時明說。只需簡短回答，使用者要求時再說明理由。')
IMAGE_URL = re.compile(r'data:(image/png|image/jpeg);base64,([A-Za-z0-9+/=]+)')


def classify(value):
    return isinstance(value, str) and len(value.encode('utf-8', 'replace')) <= 900 and bool(CLASSIFY.match(value))


def _text(value, *, empty=False, limit=MAX_TEXT_BYTES):
    if not isinstance(value, str) or (not empty and not value.strip()) or '\0' in value:
        raise ValueError('BROKER_CONTENT_INVALID')
    if len(value.encode('utf-8')) > limit:
        raise ValueError('BROKER_CONTENT_LIMIT')
    return value


def _list(value):
    if not isinstance(value, list) or len(value) > MAX_PARTS:
        raise ValueError('BROKER_PARTS_LIMIT')
    return value


def _object(value):
    if not isinstance(value, dict):
        raise ValueError('BROKER_CONTENT_INVALID')
    return value


def _call(value):
    value = _object(value)
    function = _object(value.get('function', value))
    name, ident = function.get('name'), value.get('call_id', value.get('id'))
    if not (isinstance(name, str) and FUNCTION_NAME.fullmatch(name)
            and isinstance(ident, str) and CALL_ID.fullmatch(ident)):
        raise ValueError('BROKER_TOOL_CALL_INVALID')
    arguments = _text(function.get('arguments'), limit=MAX_ARGS_BYTES)
    try:
        parsed = json.loads(arguments)
    except (ValueError, RecursionError):
        raise ValueError('BROKER_TOOL_CALL_INVALID') from None
    if not isinstance(parsed, dict):
        raise ValueError('BROKER_TOOL_CALL_INVALID')
    return {'id': ident, 'type':'function', 'function':{'name':name, 'arguments':arguments}}


def _image(value):
    if isinstance(value, dict):
        value = value.get('url')
    if not isinstance(value, str) or len(value) > 4 * ((MAX_IMAGE_BYTES + 2) // 3) + 32:
        raise ValueError('BROKER_IMAGE_LIMIT')
    match = IMAGE_URL.fullmatch(value)
    if not match:
        raise ValueError('BROKER_INLINE_IMAGE_REQUIRED')
    media, encoded = match.groups()
    data = base64.b64decode(encoded, validate=True)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError('BROKER_IMAGE_LIMIT')
    if not data.startswith(b'\x89PNG\r\n\x1a\n' if media == 'image/png' else b'\xff\xd8\xff'):
        raise ValueError('BROKER_IMAGE_INVALID')
    return {'type':'image', 'mime_type':media, 'data':encoded}


def _content(value, *, empty=False):
    if isinstance(value, str):
        return _text(value, empty=empty)
    if value is None and empty:
        return ''
    parts = []
    for segment in _list(value):
        segment = _object(segment)
        kind = segment.get('type')
        if kind in {'input_text','output_text','text'}:
            if segment.get('text'):
                parts.append({'type':'text','text':_text(segment['text'])})
        elif kind in {'input_image','image_url'}:
            parts.append(_image(segment.get('image_url')))
        else:
            raise ValueError('BROKER_CONTENT_UNSUPPORTED')
    if not parts:
        return _text('', empty=empty)
    return parts


def _messages(request):
    conversation = []
    instructions = request.get('instructions')
    if instructions:
        conversation.append({'role':'system','content':_text(instructions)})
    if request.get('previous_response_id'):
        # The Broker cannot dereference a provider-owned continuation.
        raise ValueError('BROKER_PROVIDER_CONTINUATION_UNSUPPORTED')
    items = request.get('input', request.get('messages'))
    if isinstance(items, str):
        items = [{'role':'user','content':items}]
    for item in _list(items):
        item = _object(item)
        kind = item.get('type', 'message')
        if kind in {'reasoning','compaction'}:
            # Provider-specific encrypted state has no meaning at the Broker.
            continue
        if kind == 'function_call':
            call = _call(item)
            if conversation and conversation[-1]['role'] == 'assistant':
                conversation[-1].setdefault('tool_calls', []).append(call)
            else:
                conversation.append({'role':'assistant','content':'','tool_calls':[call]})
            continue
        if kind == 'function_call_output':
            item = {'role':'tool','tool_call_id':item.get('call_id'),'content':item.get('output')}
        elif kind != 'message':
            raise ValueError('BROKER_CONTENT_UNSUPPORTED')
        role = item.get('role')
        if role not in {'user','system','developer','assistant','tool'}:
            raise ValueError('BROKER_ROLE_UNSUPPORTED')
        calls = [_call(call) for call in _list(item.get('tool_calls') or [])]
        message = {'role':'system' if role == 'developer' else role,
                   'content':_content(item.get('content'), empty=bool(calls) or role == 'tool')}
        if calls:
            if role != 'assistant':
                raise ValueError('BROKER_TOOL_CALL_INVALID')
            message['tool_calls'] = calls
        if role == 'tool':
            ident = item.get('tool_call_id')
            if not isinstance(ident, str) or not CALL_ID.fullmatch(ident):
                raise ValueError('BROKER_TOOL_CALL_INVALID')
            if not message['content']:
                # Families requires nonempty non-assistant content.
                message['content'] = '(empty tool result)'
            message['tool_call_id'] = ident
        conversation.append(message)
    if not any(message['role'] == 'user' for message in conversation):
        raise ValueError('BROKER_USER_MESSAGE_REQUIRED')
    if len(conversation) > MAX_PARTS:
        raise ValueError('BROKER_PARTS_LIMIT')
    return conversation


def _tools(request, allowed_tools):
    tools, names = [], set()
    offered = request.get('tools') or []
    if not isinstance(offered,list):
        raise ValueError('BROKER_TOOL_UNSUPPORTED')
    if allowed_tools is not None:
        offered = [entry for entry in offered if isinstance(entry,dict)
                   and isinstance(entry.get('function',entry),dict)
                   and entry.get('function',entry).get('name') in allowed_tools]
        if request.get('tool_choice') == 'required' and not offered:
            raise ValueError('BROKER_TOOL_UNSUPPORTED')
    for entry in _list(offered):
        entry = _object(entry)
        tool = _object(entry.get('function', entry))
        name = tool.get('name')
        if entry.get('type') != 'function' or not isinstance(name,str) or not FUNCTION_NAME.fullmatch(name) or name in names:
            raise ValueError('BROKER_TOOL_UNSUPPORTED')
        names.add(name)
        function = {'name':name, 'parameters':_object(tool.get('parameters', {'type':'object','properties':{}}))}
        if tool.get('description'):
            function['description'] = _text(tool['description'], limit=16384)
        if type(tool.get('strict')) is bool:
            function['strict'] = tool['strict']
        tools.append({'type':'function','function':function})
    return tools


def _base_task(messages, capability, features, limit, options=None):
    task = {'execution_policy':'local_only', 'provider':'selfhost', 'capability':capability,
            'input':{'messages':messages},'requirements':{'features':features},'max_output_tokens':limit}
    if options:
        task['options'] = options
    return task


def task_for(request, *, light_message=None, allowed_tools=None):
    if light_message is not None:
        messages = [
            {'role':'system','content':CLASSIFIER_INSTRUCTIONS},
            {'role':'user','content':_text(light_message, limit=900)},
        ]
        return _base_task(messages,'text_generation',['case_classify'],96)
    messages, tools = _messages(request), _tools(request,allowed_tools)
    choice = request.get('tool_choice')
    if isinstance(choice,dict):
        name = _object(choice.get('function',choice)).get('name')
        tools = [tool for tool in tools if tool['function']['name'] == name]
        if choice.get('type') != 'function' or not tools:
            raise ValueError('BROKER_TOOL_UNSUPPORTED')
        choice = 'required'
    images = sum(part['type'] == 'image' for message in messages if isinstance(message['content'], list)
                 for part in message['content'])
    if images > 1:
        raise ValueError('BROKER_IMAGE_LIMIT')
    # The transport caps the complete JSON. Count text/schema separately so
    # an admissible inline image can use its binary allowance.
    metadata = [{'role':row['role'],'content':[
        part if part['type'] == 'text' else {'type':'image'} for part in row['content']]
        if isinstance(row['content'],list) else row['content'],
        **{key:row[key] for key in ('tool_calls','tool_call_id') if key in row}} for row in messages]
    if len(json.dumps([metadata, tools], ensure_ascii=False, allow_nan=False).encode('utf-8')) > MAX_TEXT_BYTES:
        raise ValueError('BROKER_CONTENT_LIMIT')
    capability = 'vision' if images else 'text_generation'
    # The Broker catalog names the text capability "text_generation" and its wire feature "text".
    features = ['vision' if images else 'text']
    options = {}
    if tools:
        features.append('function_calling')
        options['tools'] = tools
        if choice in ('auto','required','none'):
            options['tool_choice'] = choice
    if any('tool_calls' in message or message['role'] == 'tool' for message in messages) and not tools:
        features.append('function_calling')
    length = request.get('max_output_tokens',request.get('max_completion_tokens',request.get('max_tokens')))
    limit = min(length, MAX_OUTPUT_TOKENS) if type(length) is int and length > 0 else 512
    # The source execution adapter can use streaming. The encrypted project
    # queue returns a retained result and does not accept options.stream.
    return _base_task(messages,capability,features,limit,options)


def case_task(case):
    facts = case_advice.facts(case)
    options = '\n'.join(f'{number}. {case_advice.TEXT[code]}'
                        for number,code in enumerate(case_advice.choices(facts),1))
    return _base_task([
        {'role':'system','content':'這是客服案件的唯讀下一步建議。根據已確認事實，選最合適的操作。只回答數字 1 或 2。\n'+options},
        {'role':'user','content':json.dumps(facts,ensure_ascii=False)},
    ], 'text_generation', ['case_state'], 16)


def model_output(result, task):
    result = _object(result)
    text = _text(result.get('text',''), empty=True, limit=MAX_TEXT_BYTES)
    calls = [_call(call) for call in _list(result.get('tool_calls') or [])]
    if not text.strip() and not calls:
        raise ValueError('BROKER_EMPTY_RESULT')
    options = task.get('options',{})
    allowed = {tool['function']['name'] for tool in options.get('tools',[])}
    if (options.get('tool_choice') == 'none' and calls) or (options.get('tool_choice') == 'required' and not calls):
        raise ValueError('BROKER_TOOL_RESULT_REFUSED')
    if (any(call['function']['name'] not in allowed for call in calls)
            or len({call['id'] for call in calls}) != len(calls)):
        raise ValueError('BROKER_TOOL_RESULT_REFUSED')
    return text, calls


def hermes_response(text, calls, api_mode, *, key=None):
    """Construct the provider-shaped terminal value consumed by Hermes."""
    if api_mode == 'codex_responses':
        output = []
        if text:
            output.append(SimpleNamespace(type='message', role='assistant', status='completed',
                                           content=[SimpleNamespace(type='output_text',text=text,annotations=[])]))
        for call in calls:
            output.append(SimpleNamespace(type='function_call',call_id=call['id'],
                                           status='completed',**call['function']))
        return SimpleNamespace(id=key, status='completed', output=output, output_text=text, usage=None)
    message = SimpleNamespace(content=text,role='assistant',tool_calls=[
        SimpleNamespace(id=call['id'],type='function',function=SimpleNamespace(**call['function'])) for call in calls])
    return SimpleNamespace(id=key, choices=[SimpleNamespace(index=0,message=message,
                           finish_reason='tool_calls' if calls else 'stop')], usage=None)
