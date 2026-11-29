"""Keep daily Goal drafts visible in the Desktop turn that produced them."""
from collections import OrderedDict
import json
import re
from threading import Lock


_MAX_TURNS = 512
_turns = OrderedDict()
_lock = Lock()
_CARD = re.compile(r'(?<!\S)::wisp-task\{([^{}\n]{0,2048})\}')
_ATTRIBUTE = re.compile(r"""([a-z][\w-]{0,63})=(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE | re.ASCII)


def _turn_key(session_id, turn_id):
    if not session_id or not turn_id:
        return None
    from hermes_constants import hermes_home_key
    return (hermes_home_key(), session_id, turn_id)


def start_turn(session_id='', turn_id='', platform='', parent_session_id='', **kwargs):
    # The terminal tool hook has no platform field. Mark only the actual
    # Desktop turn, excluding detached agents that can reuse a chat's ID.
    if platform != 'desktop' or parent_session_id:
        return
    key = _turn_key(session_id, turn_id)
    if key is None:
        return
    with _lock:
        _turns.setdefault(key, {})
        if len(_turns) > _MAX_TURNS:
            _turns.popitem(last=False)


def _directive(ident):
    return f'::wisp-task{{id="{ident}"}}'


def observe_proposal(tool_name='', result=None, status='', session_id='', turn_id='', **kwargs):
    if tool_name != 'wisp_propose' or status != 'ok' or not isinstance(result, str):
        return
    key = _turn_key(session_id, turn_id)
    with _lock:
        if key not in _turns:
            return
    try:
        payload = json.loads(result)
    except ValueError:
        return
    task = payload.get('task') if isinstance(payload, dict) and 'error' not in payload else None
    if not isinstance(task, dict) or task.get('session_id') != session_id or task.get('status') != 'DRAFT':
        return
    ident = task.get('objective_id')
    if (task.get('workspace_mode') != 'general' or not isinstance(ident, str)
            or not re.fullmatch(r'[0-9a-f]{32}', ident) or payload.get('card') != _directive(ident)):
        return
    with _lock:
        cards = _turns.get(key)
        if cards is not None:
            cards.setdefault(ident, None)


def _take_turn(session_id, turn_id):
    key = _turn_key(session_id, turn_id)
    with _lock:
        return _turns.pop(key, {})


def end_turn(session_id='', turn_id='', platform='', **kwargs):
    if platform == 'desktop':
        _take_turn(session_id, turn_id)


def _displayed_cards(parser, text):
    tokens = parser.parse(text)
    found = set()
    for block, inline in zip(tokens, tokens[1:]):
        # Desktop resolves directives only inside plain text Markdown paragraphs.
        if (block.type != 'paragraph_open' or block.hidden or inline.type != 'inline'
                or any(child.type not in ('text', 'softbreak') for child in inline.children)):
            continue
        plain = ''.join('\n' if child.type == 'softbreak' else child.content for child in inline.children)
        if len(plain) > 4800:
            continue
        for match in _CARD.finditer(plain):
            attrs = {name.lower(): double or single for name, double, single in _ATTRIBUTE.findall(match[1])}
            if 'id' in attrs:
                found.add(attrs['id'])
    return found


def ensure_card(response_text='', session_id='', turn_id='', platform='', **kwargs):
    if platform != 'desktop':
        return None
    cards = _take_turn(session_id, turn_id)
    if not cards or not isinstance(response_text, str) or not response_text.strip():
        return None
    from markdown_it import MarkdownIt
    parser = MarkdownIt('commonmark')
    shown = _displayed_cards(parser, response_text)
    missing = [ident for ident in cards if ident not in shown]
    if not missing:
        return None
    additions = '\n\n'.join(_directive(ident) for ident in missing)
    rewritten = response_text + '\n\n' + additions
    if set(missing) <= _displayed_cards(parser, rewritten):
        return rewritten
    # An unclosed Markdown code fence can swallow a directive in the suffix.
    return additions + '\n\n' + response_text
