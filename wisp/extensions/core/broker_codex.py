"""One credentialed Codex request with explicit terminal SSE verification."""

import json
from types import SimpleNamespace

from .model_ledger import token_usage
from .provider import CodexTransport, WORKER_RESPONSES_URL


_FIELDS = {'model','input','instructions','tools','tool_choice','parallel_tool_calls','reasoning',
           'include','text','truncation','prompt_cache_key'}
_REJECTIONS = {400,401,403,404,405,413,415,422}
_TERMINALS = {'response.completed','response.incomplete','response.failed','error'}


def _events(body):
    if not isinstance(body,str):
        return
    for block in body.replace('\r\n','\n').split('\n\n'):
        payload = '\n'.join(line[5:].lstrip(' ') for line in block.splitlines() if line.startswith('data:'))
        if not payload or payload == '[DONE]':
            continue
        decoded = json.loads(payload)
        if not isinstance(decoded,dict):
            raise ValueError('CODEX_SSE_INVALID')
        yield decoded


def _namespace(value):
    if isinstance(value,dict):
        return SimpleNamespace(**{key:_namespace(item) for key,item in value.items()})
    if isinstance(value,list):
        return [_namespace(item) for item in value]
    return value


def parse_sse(body, model):
    status = 'unknown'
    terminals = []
    partial = ''
    seen = []
    upstream_id = None
    usage = None
    try:
        for event in _events(body):
            seen.append(event)
            kind = event.get('type')
            if kind == 'response.output_text.delta' and len(partial) < 4000 and isinstance(event.get('delta'),str):
                partial += event['delta'][:4000-len(partial)]
            if kind in _TERMINALS:
                terminals.append(event)
            response = event.get('response')
            if isinstance(response,dict):
                upstream_id = response.get('id') or upstream_id
                if kind in _TERMINALS:
                    usage = token_usage(response.get('usage'))
        if len(terminals) == 1 and terminals[0].get('type') == 'response.completed':
            wire = terminals[0].get('response')
            if isinstance(wire,dict) and wire.get('status') == 'completed':
                if isinstance(wire.get('output'),list) and wire['output']:
                    response = _namespace(wire)
                else:
                    # Hermes already assembles output-item, argument and text
                    # deltas. Require a terminal success here before using it.
                    from agent.codex_runtime import _consume_codex_event_stream
                    response = _consume_codex_event_stream(seen,model=model)
                valid_items = [item for item in response.output if getattr(item,'status','completed') in (None,'completed')]
                if len(valid_items) == len(response.output) and any(
                    getattr(item,'type','') == 'function_call' or any(
                        isinstance(getattr(part,'text',None),str) and part.text.strip()
                        for part in (getattr(item,'content',None) or []))
                    for item in valid_items
                ):
                    response.model = getattr(response,'model',None) or model
                    return {'status':'completed','model':response.model,'usage':usage,
                            'upstream_id':upstream_id,'response':response}
    except (AttributeError, RuntimeError, TypeError, ValueError, RecursionError):
        pass
    return {'status':status,'code':'codex_partial_response','model':model,'partial':partial,
            'upstream_id':upstream_id,'usage':usage}


def attempt(request, model, *, transport=None):
    body = {key:request[key] for key in _FIELDS if key in request}
    body['model'] = model
    try:
        transport = transport or CodexTransport(model)
        result = transport({'url':WORKER_RESPONSES_URL,'body':body},45)
    except Exception as error:
        # The Hermes credentialed helper detaches the auth frames. A connection
        # setup failure or an explicit sign-in refusal means the POST did not run.
        from hermes_cli.plugin_provider_requests import ProviderNotSignedIn
        import httpx
        if isinstance(error,(ProviderNotSignedIn,PermissionError,httpx.ConnectError,httpx.ConnectTimeout)):
            return {'status':'not_dispatched','attempted':False,'code':'codex_not_dispatched',
                    'fallback':True,'model':model}
        return {'status':'unknown','code':'codex_outcome_unknown','model':model}
    status = result.get('status')
    if status == 200:
        return parse_sse(result.get('body'),model)
    if status == 429 or (status == 503 and result.get('retryable') is True):
        return {'status':'failed','code':'codex_overloaded','fallback':True,'model':model}
    if status in _REJECTIONS:
        return {'status':'failed','code':'codex_rejected','model':model}
    return {'status':'unknown','code':'codex_outcome_unknown','model':model}
