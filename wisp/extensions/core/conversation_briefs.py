"""Profile-local titles and summaries for a conversation's first settled direction."""

from collections import OrderedDict, defaultdict
from contextlib import closing, contextmanager
from datetime import datetime
import re
import sqlite3
from threading import Lock
import unicodedata

MAX_TITLE = 52
MAX_SUMMARY = 160
TURN_WINDOW = 12
MESSAGE_WINDOW = 20
MAX_EXCERPT = 800
SCHEMA = """CREATE TABLE IF NOT EXISTS conversation_briefs (
    session TEXT PRIMARY KEY, title TEXT NOT NULL, summary TEXT NOT NULL
)"""
TOOL_NAME = 'wisp_conversation_brief'
SCHEMA_TOOL = {'name': TOOL_NAME, 'description': '為目前對話記下首次定案的目標與一句摘要，只更新對話清單。',
    'parameters': {'type': 'object', 'required': ['title', 'summary', 'human_turn'], 'additionalProperties': False,
        'properties': {'title': {'type': 'string', 'maxLength': MAX_TITLE},
                       'summary': {'type': 'string', 'maxLength': MAX_SUMMARY},
                       'human_turn': {'type': 'integer', 'minimum': 1, 'maximum': TURN_WINDOW,
                                      'description': '清楚定案的使用者訊息序號，最新一則為 1，往上遞增。'}}}}

POLICY = '''
只有對話接續提示列出可供核對的使用者訊息序號時，才考慮呼叫 wisp_conversation_brief。找到對話中使用者首次明確交代的成果，或討論後首次明確選定的方向，使用那一則的序號。使用者在討論中明確選了方案時，依前面選項寫出實際目標，避免「方案 B」這類無法獨立辨識的標題。寒暄、問題、假設、仍待釐清的意圖、助手建議和單純認同都不能視為定案。只有目標已明確才呼叫，一個對話記一次，有沒有任務卡皆可。標題用使用者的語言與簡短動作和成果，省掉分組已表達的專案、階段和模型名稱。摘要用一句話說明要達成的成果，保留辨識所需的限制，勿逐字照抄訊息、加入憑證、私人識別資料或把定案寫成已批准執行。這是清單資料，照常回覆使用者。
'''

_GREETING = re.compile(r'^(?:hi|hello|hey|good (?:morning|evening)|你好|您好|嗨|哈囉|哈啰|早安|午安|晚安)[!！,，、。 .]*$', re.I)
_GENERIC = re.compile(r'^(?:chat|new (?:chat|conversation)|untitled|bot chat|hello|hi|你好|嗨|新(?:增)?對話|未命名(?:對話)?|聊天)[.。!！ ]*$', re.I)
_UNSETTLED = re.compile(r'^(?:(?:我)?(?:想問|想了解|想先|想討論|先討論|先聊|先分析|先比較|只是想|在想|在考慮|還沒|尚未|不確定|要不要|能不能|可不可以|可以先|是不是|如果|假設|也許|或許|可能|建議|有沒有)|'
                        r'(?:i (?:wonder|might|was thinking)|just (?:asking|curious)|if |maybe|perhaps|what if|should we|could we|can we|let.s discuss|let.s explore)\b)', re.I)
_SETTLED = re.compile(r'^(?:我(?:們)?(?:的目標是|決定|確定要|希望|選擇|選)|(?:已)?確認(?:方向|目標)(?:是|為|[:：])?|(?:那)?就(?:先)?(?:用|採用|做|照|選|是)|採用|'
                      r'(?:let.s go with|i(?:.ve| have)? decided(?: to| on)?|we(?:.ve| have)? decided(?: to| on)?|the goal is|i(?:.m| am) choosing|i choose|we choose)\s+)', re.I)
_DIRECT = re.compile(r'^(?:(?:請|麻煩)(?:你)?|(?:我想請你|我想要|我要)|(?:幫|替)我|修(?:好|復|正)|實作|新增|加上|建立|製作|整理|完成|部署|找出|改(?:用|成|善)|選(?:擇)?\s*'
                     r'|(?:please|fix|build|create|make|add|implement|prepare|design|update|write|switch|use|go with|choose)\b)', re.I)
_CHOICE = re.compile(r'^(?:(?:第\s*)?([甲乙丙丁一二三四1234a-d])\s*(?:個|項|方案|選項)?|(?:option|方案|選項)\s*([a-d1-4]))[ .。!！]*$', re.I)
_STARTER = re.compile(r'^(?:(?:hi|hello|hey|你好|您好|嗨|哈囉)[,，!！.。 ]+|(?:我想請你|我想要先|我想要|我想|我希望|我們來|請你幫我|請幫我|麻煩你|幫我|想請你|請你|請)\s*|'
                      r'(?:(?:could|can|would) you|i.d like (?:you )?to|i want (?:you )?to|please|help me)\s+)', re.I)
_SENTENCE = re.compile(r'[。！？!?]|\.(?:\s|$)')
_SECRET = re.compile(r'[\w.+-]+@[\w.-]+\.[a-z]{2,}|https?://|(?:^|\s)(?:[a-z]:\\|/[a-z._-]+/)|[a-f0-9]{32,}|'
                     r'(?:api[ _-]?key|access[ _-]?token|password|密碼|權杖)\s*[:=：]\s*\S+|\b(?:sk-|ghp_|gho_|bearer\s+)\w{8,}', re.I)
_LEADING_ACK = re.compile(r'^(?:好(?:的|啊|呀|喔)?|可以|沒問題|對(?:啊|呀|喔)?|同意|ok(?:ay)?|yes|sounds good)[,，、!！。:.： ]+', re.I)
_turns = OrderedDict()
_turn_lock = Lock()


def _plain(value):
    if not isinstance(value, str):
        return ''
    return ' '.join(''.join(' ' if unicodedata.category(c).startswith('C') else c for c in value).split())


def _first_clause(value):
    return re.split(r'[。！？!?；;\n]|\.(?:\s|$)', value, maxsplit=1)[0].strip(' 、，,:：.\t')


def compact_heading(text):
    """Return a short display heading from a task or topic, with no raw multiline input."""
    if not isinstance(text, str):
        return ''
    for line in text[:MAX_EXCERPT].splitlines():
        line = _plain(line).strip(' #>*-`')
        if not line or _GREETING.fullmatch(line) or _GENERIC.fullmatch(line) or _SECRET.search(line):
            continue
        line = _first_clause(_STARTER.sub('', line))
        if not line or _GENERIC.fullmatch(line):
            continue
        if len(line) > MAX_TITLE:
            head = line[:MAX_TITLE - 1].rstrip()
            breakpoint = max(head.rfind('，'), head.rfind('、'), head.rfind(', '), head.rfind(' '))
            if breakpoint >= MAX_TITLE // 2 or (breakpoint > 0 and head.isascii()):
                head = head[:breakpoint]
            return head + '…'
        return line
    return ''


def _statements(value):
    if not isinstance(value, str):
        return
    for sentence in re.split(r'(?<=[。！？!?])\s*|(?<=\.)\s+', _plain(value[:MAX_EXCERPT])):
        clause = _LEADING_ACK.sub('', sentence).strip()
        if clause and not clause.endswith(('?', '？')) and not _UNSETTLED.match(clause):
            yield clause.rstrip('.。!！').rstrip()


def _direction(value):
    """Conservative offline recognition. Short or referential choices need model context."""
    for clause in _statements(value):
        prefix = _SETTLED.match(clause)
        if prefix:
            outcome = clause[prefix.end():].strip(' ：:,，')
            if (len(outcome) >= 6 and not _CHOICE.fullmatch(outcome)
                    and not _UNSETTLED.match(outcome) and not _SECRET.search(outcome)):
                return outcome
    return ''


def _eligible(value, previous_assistant):
    for clause in _statements(value):
        prefix = _SETTLED.match(clause) or _DIRECT.match(clause)
        if not prefix:
            continue
        outcome = clause[prefix.end():].strip(' ：:,，')
        if choice := _CHOICE.fullmatch(outcome):
            token = next(group for group in choice.groups() if group is not None)
            if re.search(
                    rf'(?:方案|選項|option|第)\s*{re.escape(token)}(?![a-z0-9])|(?<![a-z0-9]){re.escape(token)}[.)、:：]',
                    previous_assistant, re.I):
                return True
        elif len(outcome) >= 3 and not _UNSETTLED.match(outcome):
            return True
    return False


def _turn_candidates(user_message, history):
    # The pre-call history's final user message is the current input, which is
    # also supplied separately in its original form. Only keep eligible indices.
    visible = list(history or ())[-3 * TURN_WINDOW:]
    if visible and visible[-1].get('role') == 'user':
        visible.pop()
    visible.append({'role': 'user', 'content': user_message})
    candidates, ordinal, previous_assistant = [], 0, ''
    for message in visible:
        role = message.get('role')
        if role not in ('user', 'assistant'):
            continue
        if message.get('_compressed_summary') or message.get('display_kind') in ('sidecar', 'compaction'):
            continue
        content = message.get('content')
        if role == 'assistant':
            previous_assistant = content[:MAX_EXCERPT] if isinstance(content, str) else ''
            continue
        ordinal += 1
        if _eligible(content, previous_assistant):
            candidates.append(ordinal)
        previous_assistant = ''
    return tuple(ordinal - index + 1 for index in reversed(candidates) if ordinal - index < TURN_WINDOW)


def _segments(row):
    from .conversation_projects import lineage
    return lineage(row)


def _conversation(store, session):
    from .conversation_projects import find_conversation, session_db
    with session_db(store) as db:
        return find_conversation(db, session) if db is not None else None


def _chunks(values, size=250):
    values = list(dict.fromkeys(values))
    for start in range(0, len(values), size):
        yield values[start:start + size]


@contextmanager
def _hermes_db(store):
    path = store.root.parent.parent / 'state.db'
    if path.is_symlink() or not path.is_file():
        yield None
        return
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as conn:
        yield conn


def _titles(conn, segments):
    columns = {row[1] for row in conn.execute('PRAGMA table_info(sessions)')}
    if not {'id', 'title'} <= columns:
        return {}
    provenance = 'title_source' if 'title_source' in columns else 'NULL'
    return {session: (title, source) for chunk in _chunks(segments)
            for session, title, source in conn.execute(
                f'SELECT id,substr(title,1,240),{provenance} FROM sessions WHERE id IN ({",".join("?" for _ in chunk)})',
                chunk)}


def _manual_title(titles, segments):
    # Older databases may have a NULL or absent provenance column. Preserve a
    # stored name when it cannot be distinguished from a user-set title.
    for session in reversed(segments):
        title, source = titles.get(session, ('', None))
        if title and source not in ('llm', 'derived') and title.strip():
            return title.strip()
    return ''


def _semantic_title(titles, segments, row):
    for session in reversed(segments):
        raw, source = titles.get(session, (None, None))
        if not isinstance(raw, str) or source != 'llm' or len(raw) > MAX_TITLE:
            continue
        title = compact_heading(raw)
        preview = _plain(row.get('preview')).strip('… .').casefold()
        if title and (not preview or not preview.startswith(title.casefold().strip('… .'))):
            return title
    return ''


def _message_samples(conn, rows):
    samples = defaultdict(list)
    columns = {row[1] for row in conn.execute('PRAGMA table_info(messages)')}
    if not {'id', 'session_id', 'content', 'role'} <= columns:
        return samples
    visible = '(active=1 OR compacted=1)' if {'active', 'compacted'} <= columns else '1'
    human = " AND coalesce(_compressed_summary,0)=0" if '_compressed_summary' in columns else ''
    # Select a bounded window using the engine's session/id index before filtering.
    # Include the early and most recent rows from the first and current segments.
    segments = [sid for row in rows for sid in (_segments(row)[0], row['id'])]
    for chunk in _chunks(segments, 100):
        statement = ' UNION ALL '.join(
            f'SELECT session_id,id,substr(content,1,{MAX_EXCERPT}) FROM ('
            f'SELECT session_id,id,role,content,{visible} AS shown'
            + (',_compressed_summary' if human else '')
            + f' FROM messages WHERE session_id=? ORDER BY id {direction} LIMIT {MESSAGE_WINDOW})'
            f" WHERE shown AND role='user'{human}"
            for _ in chunk for direction in ('ASC', 'DESC'))
        seen = set()
        for session, ident, content in conn.execute(statement, [sid for sid in chunk for _ in range(2)]):
            if ident not in seen and isinstance(content, str):
                seen.add(ident)
                samples[session].append((ident, content))
    return samples


def _format_sentence(prefix, detail, suffix='。'):
    limit = MAX_SUMMARY - len(prefix) - len(suffix)
    text = _first_clause(_plain(detail))
    if _SECRET.search(text):
        text = compact_heading(detail)
    if len(text) > limit:
        text = text[:limit - 1].rstrip() + '…'
    return prefix + text + suffix


def _fallback(row, entry, texts, semantic):
    if semantic:
        return semantic, _format_sentence('先前的對話主題是「', semantic, '」，方向待確認。'), 'hermes_title'
    for text in reversed(texts):
        topic = compact_heading(text)
        if topic and not _LEADING_ACK.match(topic) and len(topic.strip('。！？!? ')) > 2:
            return topic, _format_sentence('正在討論「', topic, '」，方向待確認。'), 'provisional'
    stamp = row.get('started_at')
    day = ''
    if isinstance(stamp, (int, float)):
        try:
            day = datetime.fromtimestamp(stamp).strftime('%m/%d') + ' '
        except (ValueError, OverflowError, OSError):
            pass
    return f'對話 · {day}{entry["key"][-6:]}', '這個對話尚無足夠內容可確認目標。', 'provisional'


def enrich(store, rows, entries, *, latest_by_session=None):
    """Add common list metadata without mutating Hermes titles or transcripts."""
    if not rows:
        return
    segments = [_segments(row) for row in rows]
    ids = [session for lineage in segments for session in lineage]
    saved, locked = store.conversation_brief_facts([entry['key'] for entry in entries], ids)
    with _hermes_db(store) as conn:
        titles = _titles(conn, ids) if conn else {}
        for row in rows:
            if row.get('title_source') == 'user':
                titles.setdefault(row['id'], (row.get('title'), 'user'))
        has_direction = [any(session in locked for session in lineage) for lineage in segments]
        manual = [_manual_title(titles, lineage) for lineage in segments]
        candidates = [row for row, entry, direction in zip(rows, entries, has_direction)
                      if entry['key'] not in saved and not direction]
        samples = _message_samples(conn, candidates) if conn else {}

    for row, entry, lineage, named in zip(rows, entries, segments, manual):
        key = entry['key']
        recorded = saved.get(key)
        goals = [locked[session] for session in lineage if session in locked]
        objective = min(goals)[2] if goals else ''
        if recorded:
            title, summary = recorded
            source = 'confirmed'
        elif objective and (heading := compact_heading(objective)):
            title, summary, source = heading, _format_sentence('已確認的目標是', objective), 'locked_goal'
        else:
            texts = [content for _, content in sorted(
                message for session in lineage for message in samples.get(session, ()))]
            direction = next((direction for text in texts if (direction := _direction(text))), '')
            if direction and (heading := compact_heading(direction)):
                title, summary, source = heading, _format_sentence('已選定的方向是', direction), 'historical_direction'
            else:
                title, summary, source = _fallback(row, entry, texts, _semantic_title(titles, lineage, row))
                # A receipt describes the latest task. It cannot set a goal or give permission.
                if latest_by_session:
                    from .progress_text import describe_delivery
                    receipt = max((latest_by_session[sid] for sid in lineage if sid in latest_by_session),
                                  default=None)
                    if receipt:
                        _, _, status, kind, document = receipt
                        delivery = describe_delivery({'integration':{'status':status, 'kind':kind},
                                                      'completion':{'source_apply_required':not document}})
                        if delivery:
                            summary = delivery['result']
        if named:
            title, source = _plain(named), 'manual'
            if len(title) > MAX_TITLE:
                title = title[:MAX_TITLE - 1].rstrip() + '…'
        entry.update(title=title, summary=summary, brief_source=source)


def prepare(store, session, task_id, candidates):
    row = _conversation(store, session)
    if row is None:
        return None
    segments = _segments(row)
    root = segments[0]
    saved, locked = store.conversation_brief_facts([root], segments)
    if saved or locked:
        return None
    with _turn_lock:
        # Only decision indices and lineage metadata are kept, never user text.
        key = (store.root, task_id)
        _turns[key] = (root, candidates)
        _turns.move_to_end(key)
        while len(_turns) > 256:
            _turns.popitem(last=False)
    return {'context': '僅供 Wisp 對話標題核對。可檢視的使用者訊息序號（1 是最新）：'
                       + '、'.join(map(str, candidates))
                       + '。只有在使用者明確交代成果或選定方向時，才呼叫 wisp_conversation_brief。'
                         '以短標題和一句摘要記下第一次定案，照常回覆。'}


def record(store, session, task_id, args):
    if not isinstance(args, dict) or set(args) != {'title', 'summary', 'human_turn'}:
        raise ValueError('CONVERSATION_BRIEF_INVALID')
    title, summary = _plain(args['title']), _plain(args['summary'])
    if (not 2 <= len(title) <= MAX_TITLE or not 6 <= len(summary) <= MAX_SUMMARY
            or _GENERIC.fullmatch(title) or _SECRET.search(title) or _SECRET.search(summary)
            or _SENTENCE.search(title) or _SENTENCE.search(summary.rstrip('.。'))
            or not all(isinstance(args[name], str) and '\n' not in args[name] for name in ('title', 'summary'))
            or type(args['human_turn']) is not int):
        raise ValueError('CONVERSATION_BRIEF_INVALID')
    row = _conversation(store, session)
    if row is None:
        raise ValueError('CONVERSATION_NOT_FOUND')
    segments = _segments(row)
    root = segments[0]
    with _turn_lock:
        proof = _turns.get((store.root, task_id))
    if not proof or proof[0] != root or args['human_turn'] not in proof[1]:
        raise ValueError('CONVERSATION_DIRECTION_UNCONFIRMED')
    _, locked = store.conversation_brief_facts([], segments)
    if locked:
        return {'status': 'locked_goal'}
    summary = summary if summary.endswith(('.', '。')) else summary + ('。' if re.search(r'[\u3400-\u9fff]', summary) else '.')
    if len(summary) > MAX_SUMMARY:
        raise ValueError('CONVERSATION_BRIEF_INVALID')
    created = store.save_conversation_brief(root, title, summary)
    return {'status': 'saved' if created else 'already_saved'}
