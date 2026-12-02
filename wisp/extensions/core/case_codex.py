"""Read a bound Gmail thread using the signed-in local Codex app-server. No model turn."""

import json
import os
import re
from pathlib import Path
import selectors
import signal
import subprocess
import tempfile
import time
import tomllib

from .gmail import MAX_THREAD_CHARS, addresses, case_recipient, headers, identifier

MAX_FRAME = 4_000_000
MAX_MESSAGES = 200
READ_TIMEOUT = 60


class _Connection:
    def __init__(self, process, selector):
        self.process = process
        self.selector = selector
        self.buffer = bytearray()
        self.deadline = time.monotonic() + READ_TIMEOUT
        self.serial = 0

    def send(self, frame):
        self.process.stdin.write(json.dumps(frame).encode() + b'\n')
        self.process.stdin.flush()

    def line(self):
        while b'\n' not in self.buffer:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0 or not self.selector.select(remaining):
                raise ValueError('GMAIL_CONNECTOR_TIMEOUT')
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise ValueError('GMAIL_CONNECTOR_UNAVAILABLE')
            self.buffer.extend(chunk)
            if len(self.buffer) > MAX_FRAME:
                raise ValueError('GMAIL_THREAD_TOO_LARGE')
        line, _, self.buffer = self.buffer.partition(b'\n')
        return json.loads(line)

    def request(self, method, params):
        self.serial += 1
        self.send({'method': method, 'id': self.serial, 'params': params})
        while True:
            frame = self.line()
            if 'method' in frame:
                if 'id' in frame:  # This unattended reader cannot answer approval or elicitation requests.
                    raise ValueError('GMAIL_CONNECTOR_APPROVAL_REQUIRED')
                continue
            if frame.get('id') == self.serial:
                if 'error' in frame or not isinstance(frame.get('result'), dict):
                    raise ValueError('GMAIL_CONNECTOR_UNAVAILABLE')
                return frame['result']

    def gmail(self, thread, tool, args):
        result = self.request('mcpServer/tool/call', {
            'threadId': thread, 'server': 'codex_apps', 'tool': tool, 'arguments': args})
        data = result.get('structuredContent')
        if result.get('isError') or not isinstance(data, dict):
            raise ValueError('GMAIL_CONNECTOR_UNAVAILABLE')
        return data


def _normalize(case, outbound, thread):
    from .case_legacy import _connector_text
    tid = case['thread_id']
    raw = thread.get('messages')
    if (thread.get('id') != tid or not isinstance(raw, list) or not raw
            or thread.get('truncated') or thread.get('has_more') or thread.get('next_page_token')):
        raise ValueError('GMAIL_THREAD_RESPONSE_INVALID')
    if len(raw) > MAX_MESSAGES:
        raise ValueError('GMAIL_THREAD_TOO_LARGE')
    messages = []
    anchors = set()
    size = 0
    seen = set()
    for item in raw:
        mid = identifier(item['id'])
        if item['thread_id'] != tid or mid in seen or not isinstance(item['label_ids'], list):
            raise ValueError('CASE_THREAD_MISMATCH')
        seen.add(mid)
        labels = item['label_ids']
        fields = headers(item['payload'])
        sender, recipient = fields.get('from',''), fields.get('to','')
        if mid in outbound:
            if ('SENT' not in labels or case_recipient(sender).casefold() != case['account']
                    or case_recipient(recipient).casefold() != case['recipient']
                    or fields.get('subject') != outbound[mid]):
                raise ValueError('CASE_SENT_ANCHOR_MISMATCH')
            anchors.add(mid)
            body = ''
        else:
            if set(labels).intersection(('SENT','DRAFT','TRASH','SPAM')):
                continue
            # Unrelated or malformed participants must not block a vendor reply.
            try:
                if (case_recipient(sender).casefold() != case['recipient']
                        or case['account'] not in [a.casefold() for a in addresses(recipient)]):
                    continue
            except ValueError:
                continue
            body = _connector_text(item['payload'])[0]
        size += len(body) + sum(map(len, fields.values()))
        if size > MAX_THREAD_CHARS:
            raise ValueError('GMAIL_THREAD_TOO_LARGE')
        messages.append({'id': mid, 'from': sender, 'to': recipient, 'labels': labels, 'body': body,
                         'subject': fields.get('subject',''), 'internal_date': int(item['internal_date']),
                         'rfc_message_id': fields.get('message-id','')})
    if anchors != outbound.keys():
        raise ValueError('CASE_SENT_ANCHOR_MISSING')
    return {'id': tid, 'account': case['account'],
            'messages': sorted(messages, key=lambda msg: msg['internal_date'])}



def _local_mcp_overrides():
    """Keep user-configured MCP transports out of this fixed Gmail-only call."""
    config = Path.home() / '.codex/config.toml'
    try:
        with config.open('rb') as stream:
            servers = tomllib.load(stream).get('mcp_servers', {})
    except FileNotFoundError:
        return {}
    if not isinstance(servers, dict) or any(not re.fullmatch(r'[a-zA-Z0-9_-]+', name) for name in servers):
        raise ValueError('GMAIL_CONNECTOR_CONFIG_INVALID')
    return {'mcp_servers.' + name + '.enabled': False for name in servers}


def read_bound_thread(executable, case, records):
    if not Path(executable).is_absolute():
        raise ValueError('GMAIL_CONNECTOR_UNAVAILABLE')
    tid = identifier(case['thread_id'])
    outbound = {row['id']: row['subject'] for row in records if row['direction'] == 'outbound'}
    if not case['account'] or not outbound:
        raise ValueError('CASE_SENT_ANCHOR_MISSING')
    # The local client owns its login. The gateway environment may also contain
    # unrelated provider credentials, so only pass local-account/runtime paths.
    env = {k: os.environ[k] for k in ('HOME','XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_RUNTIME_DIR',
                                      'DBUS_SESSION_BUS_ADDRESS','LANG') if k in os.environ}
    env.update(PATH=os.defpath, RUST_LOG='off')
    try:
        overrides = _local_mcp_overrides()
        args = [executable, 'app-server']
        for key in overrides:
            args.extend(('-c', key + '=false'))
        args.extend(('--listen', 'stdio://'))
        with tempfile.TemporaryDirectory(prefix='wisp-mail-read-') as cwd, selectors.DefaultSelector() as sel:
            with subprocess.Popen(args, cwd=cwd, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  start_new_session=True) as proc:
                try:
                    sel.register(proc.stdout, selectors.EVENT_READ)
                    rpc = _Connection(proc, sel)
                    rpc.request('initialize', {'clientInfo': {'name':'wisp_case_poll','version':'1'},
                                               'capabilities': {'experimentalApi':True}})
                    rpc.send({'method':'initialized'})
                    thread = rpc.request('thread/start', {'ephemeral': True, 'cwd': cwd, 'sandbox': 'read-only',
                                         'approvalPolicy': 'never', 'config': {'features.apps': True, **overrides}})['thread']['id']
                    profile = rpc.gmail(thread, 'gmail.get_profile', {})
                    if case_recipient(profile['email']).casefold() != case['account']:
                        raise ValueError('GMAIL_ACCOUNT_CHANGED')
                    raw = rpc.gmail(thread, 'gmail.read_email_thread', {'thread_id': tid,
                                    'max_messages': MAX_MESSAGES + 1})
                    return _normalize(case, outbound, raw)
                finally:
                    proc.stdin.close()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        proc.wait()
    except (OSError, KeyError, TypeError, UnicodeError, json.JSONDecodeError, AttributeError) as exc:
        raise ValueError('GMAIL_CONNECTOR_UNAVAILABLE') from exc
