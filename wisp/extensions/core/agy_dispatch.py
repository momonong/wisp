"""Local supervisor API for advisory reviews of a fixed Wisp candidate.

The supervisor supplies approved hosts, a globally unique job ID, public text
and (for imports) an independently checked receipt hash. Store serializes the
reservation ledger per card. Nothing here registers a tool or acts on advice.
"""
import hashlib
import json
import re
import uuid

from . import agy_worker


_SLOTS = ('4090', '5090')
_HOST_FIELDS = {'salt', 'account', 'model', 'ready'}
_SOURCE_FIELDS = {'kind', 'session_id', 'authorizing_thread_id', 'authorization_reference'}
_BINDING = ('job', 'slot', 'account', 'model', 'digest')
_RESULT = ('conversation_id', 'usage', 'response')
_RECEIPT_FIELDS = {*_BINDING, *_RESULT, 'status'}


def _hex(value, size):
    return (type(value) is str and len(value) == size
            and re.fullmatch('[0-9a-f]+', value) is not None)


def _digest(data):
    text = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _select(hosts, requested, *, order=_SLOTS):
    if type(hosts) is not dict or (requested is not None and type(requested) is not str):
        raise ValueError('invalid_route')
    ready = {}
    accounts = set()
    salt = None
    for slot, host in hosts.copy().items():
        if type(slot) is not str or slot not in _SLOTS or type(host) is not dict:
            raise ValueError('invalid_host')
        host = host.copy()
        if (host.keys() != _HOST_FIELDS or not _hex(host['salt'], 32)
                or not _hex(host['account'], 24) or type(host['ready']) is not bool
                or type(host['model']) is not str or host['model'] not in agy_worker._MODELS):
            raise ValueError('invalid_host')
        if host['account'] in accounts or (salt is not None and salt != host['salt']):
            raise ValueError('ambiguous_accounts')
        salt = host['salt']
        accounts.add(host['account'])
        if host['ready']:
            ready[slot] = host
    for slot in (order if requested is None else (requested,)):
        if slot in ready:
            return slot, ready[slot]
    raise ValueError('no_ready_host')


def choose(hosts, *, requested=None, work=None, primary='4090'):
    """Prefer primary unless testing or documenting. Manual choices never fall back."""
    if type(primary) is not str or primary not in _SLOTS:
        raise ValueError('invalid_primary')
    if work is not None and (type(work) is not str or work not in (
            'implementation', 'test', 'documentation')):
        raise ValueError('invalid_work')
    order = _SLOTS if primary == _SLOTS[0] else _SLOTS[::-1]
    if work in ('test', 'documentation'):
        order = order[::-1]
    return _select(hosts, requested, order=order)[0]


def _nonblank(value):
    return type(value) is str and bool(value.strip())


def _update(store, session, ident, version, change, event):
    if not _nonblank(session) or not _nonblank(ident) or type(version) is not int or version < 1:
        raise ValueError('invalid_scope')

    def checked(task):
        source = task.get('source')
        if (task.get('session_id') != session or task.get('objective_id') != ident
                or type(task.get('approval_version')) is not int or task['approval_version'] != version
                or task.get('workspace_mode') is not None or not _nonblank(task.get('repo'))
                or type(source) is not dict or source.keys() != _SOURCE_FIELDS
                or source['kind'] != 'delegated-operator' or source['session_id'] != session
                or not _nonblank(source['authorizing_thread_id'])
                or not _nonblank(source['authorization_reference'])):
            raise ValueError('task_scope_mismatch')
        integration = task.get('integration')
        applied = (task.get('status') == 'ACCEPTED' and type(integration) is dict
                   and integration.get('status') == 'APPLIED')
        fingerprint = task.get('candidate_fingerprint')
        if task.get('status') != 'REVIEW' and not applied:
            raise ValueError('candidate_unavailable')
        if not _hex(fingerprint, 64):
            raise ValueError('invalid_fingerprint')
        reviews = task.get('agy_reviews', [])
        if type(reviews) is not list or any(type(row) is not dict for row in reviews):
            raise ValueError('invalid_reviews')
        if change(reviews, fingerprint) is False:
            return False
        task['agy_reviews'] = reviews

    store.update(ident, checked, session=session, version=version, event=event)


def reserve(store, session, ident, version, *, hosts, prompt, job, requested=None):
    """Commit unknown before giving the supervisor a packet for one attempt.

    Only the supplied public prompt goes to the worker. Never select a second
    host in response to a reservation conflict, timeout or worker error.
    """
    slot, host = _select(hosts, requested)
    if not _hex(job, 32) or not agy_worker._text(prompt, 12000):
        raise ValueError('invalid_job')
    packet = dict(job=job, slot=slot, salt=host['salt'], account=host['account'],
                  model=host['model'], prompt=prompt)
    digest = _digest(packet)
    prompt_sha256 = hashlib.sha256(prompt.encode('utf-8')).hexdigest()

    def append(reviews, fingerprint):
        for row in reviews:
            if row.get('job') == job:
                raise ValueError('duplicate_job')
            pending = row.get('status') == 'unknown'
            local = row.get('slot') == 'local'
            if (row.get('prompt_sha256') == prompt_sha256
                    and (row.get('version') == version or (local and pending))):
                raise ValueError('duplicate_work')
            if pending and (row.get('slot') == slot or (local and row.get('provider') == 'gemini')):
                raise ValueError('slot_pending')
        reviews.append(dict(job=job, slot=slot, account=packet['account'], model=packet['model'],
                            digest=digest, version=version, fingerprint=fingerprint,
                            prompt_sha256=prompt_sha256, status='unknown'))

    _update(store, session, ident, version, append, 'agy-reserved')
    return packet, digest


def _checked_receipt(receipt, expected_sha256):
    if type(receipt) is not dict or not _hex(expected_sha256, 64):
        raise ValueError('invalid_receipt')
    data = receipt.copy()
    if (data.keys() != _RECEIPT_FIELDS or type(data['usage']) is not dict
            or any(type(v) is not str for k, v in data.items() if k != 'usage')
            or data['status'] != 'completed' or not _hex(data['job'], 32)
            or data['slot'] not in _SLOTS or not _hex(data['account'], 24)
            or data['model'] not in agy_worker._MODELS or not _hex(data['digest'], 64)
            or not agy_worker._text(data['response'], 16000)):
        raise ValueError('invalid_receipt')
    cid = data['conversation_id']
    if len(cid) != 36 or str(uuid.UUID(cid)) != cid.lower():
        raise ValueError('invalid_conversation_id')
    data['usage'] = data['usage'].copy()
    for key, count in data['usage'].items():
        if (type(key) is not str or key not in agy_worker._TOKENS
                or type(count) is not int or count < 0):
            raise ValueError('invalid_usage')
    if _digest(data) != expected_sha256:
        raise ValueError('receipt_hash_mismatch')
    return data


def complete(store, session, ident, version, receipt, *, expected_sha256, reconciliation_sha256=None):
    """Attach text as advice only. An exact replay skips both write and event."""
    data = _checked_receipt(receipt, expected_sha256)
    if reconciliation_sha256 is not None and not _hex(reconciliation_sha256, 64):
        raise ValueError('invalid_reconciliation')

    def attach(reviews, fingerprint):
        matches = [row for row in reviews if row.get('job') == data['job']]
        if len(matches) != 1:
            raise ValueError('reservation_mismatch')
        row = matches[0]
        if (type(row.get('version')) is not int or row['version'] != version
                or row.get('fingerprint') != fingerprint
                or any(row.get(key) != data[key] for key in _BINDING)):
            raise ValueError('reservation_mismatch')
        if (row.get('status') == 'completed' and all(row.get(k) == data[k] for k in _RESULT)
                and row.get('reconciliation_sha256') == reconciliation_sha256):
            return False
        if row.get('status') != 'unknown':
            raise ValueError('receipt_conflict')
        row.update(status='completed', **{key: data[key] for key in _RESULT})

        if reconciliation_sha256 is not None:
            row['reconciliation_sha256'] = reconciliation_sha256

    event = 'agy-reconciled' if reconciliation_sha256 is not None else 'agy-completed'
    _update(store, session, ident, version, attach, event)


def run_local(store, session, ident, version, *, hosts, prompt, job, slot, state_dir):
    """One explicit local attempt; any failure leaves the reservation pending."""
    if type(slot) is not str or slot not in _SLOTS:
        raise ValueError('local_slot_required')
    packet, digest = reserve(store, session, ident, version, hosts=hosts, prompt=prompt,
                             job=job, requested=slot)
    receipt = agy_worker.run_job(packet, slot=slot, digest=digest, state_dir=state_dir)
    if type(receipt) is not dict or receipt.get('job') != job:
        raise ValueError('wrong_local_job')
    complete(store, session, ident, version, receipt, expected_sha256=_digest(receipt))
    return receipt
