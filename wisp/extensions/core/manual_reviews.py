"""Per-item human decisions on an immutable delivery of one Goal."""
import copy
import time
import uuid

from . import workspace as ws


def criteria(task):
    return [row for row in (task.get('locked_spec') or {}).get('acceptance', [])
            if row.get('type') == 'manual_review']


def _criterion_fingerprint(item):
    return ws.fingerprint({key: item[key] for key in ('type', 'id', 'steps', 'expected', 'artifact_paths')})


def _binding(task, item):
    lookup = {row['path']: row for row in task.get('artifacts', [])}
    hashes = {}
    for path in item['artifact_paths']:
        entry = lookup.get(path)
        hashes[path] = (entry['sha256'] if entry and entry['available']
                        and entry['version'] == task['approval_version'] else None)
    return {'approval_version': task['approval_version'], 'candidate_fingerprint': task.get('candidate_fingerprint'),
            'artifact_sha256': hashes}


def result(task, item):
    binding = _binding(task, item)
    last = next((r for r in reversed(task.get('manual_reviews', [])) if r['review_id'] == item['id']), None)
    # General Goals created before criterion hashes still have an immutable
    # locked spec. Read those receipts without rewriting the historical record.
    criterion_fingerprint = _criterion_fingerprint(item)
    same_criterion = last and last.get('criterion_fingerprint', criterion_fingerprint) == criterion_fingerprint
    current = last if same_criterion and all(last[k] == v for k, v in binding.items()) else None
    inherited = (task.get('_artifact_revision_reviews') or {}).get(item['id'])
    document = task.get('document_revision')
    carried = (not current and same_criterion and inherited and document
               and document['path'] not in item['artifact_paths']
               and last['id'] == inherited['decision_id']
               and last['artifact_sha256'] == binding['artifact_sha256']
               and inherited['criterion_fingerprint'] == criterion_fingerprint)
    if carried:
        current = last
    token = ws.fingerprint([task['objective_id'], item, binding, last['id'] if last else None])
    return {**item, 'result': current['verdict'] if current else 'pending',
            'evidence': copy.deepcopy(current), 'review_token': token,
            **({'carried_from_version': last['approval_version']} if carried else {})}


def carry(task, target):
    decisions = {}
    for item in criteria(task):
        if target in item['artifact_paths']:
            continue
        evidence = result(task, item)['evidence']
        if evidence:
            decisions[item['id']] = {'decision_id': evidence['id'],
                                     'criterion_fingerprint': _criterion_fingerprint(item)}
    return decisions


def item_result(task, ident):
    item = next((item for item in criteria(task) if item['id'] == ident), None)
    if item is None:
        raise ValueError('MANUAL_REVIEW_NOT_FOUND')
    return result(task, item)


def record(task, ident, token, verdict, comment):
    if verdict not in ('passed', 'changes_requested') or not isinstance(comment, str) or len(comment) > 2000:
        raise ValueError('INVALID_MANUAL_REVIEW')
    comment = comment.strip()
    row = item_result(task, ident)
    current = row['evidence']
    if (current and current['approval_version'] == task['approval_version']
            and current['submitted_token'] == token and current['verdict'] == verdict
            and current['comment'] == comment):
        return False
    if token != row['review_token']:
        raise ValueError('MANUAL_REVIEW_STALE')
    if task.get('workspace_mode') == 'general' and verdict == 'changes_requested' and not comment:
        raise ValueError('FEEDBACK_REQUIRED')
    binding = _binding(task, row)
    if verdict == 'passed' and not all(binding['artifact_sha256'].values()):
        raise ValueError('ARTIFACT_REQUIRED')
    task.setdefault('manual_reviews', []).append({
        'id': uuid.uuid4().hex, 'review_id': ident, 'actor': 'human', 'at': time.time(),
        'session_id': task['session_id'], 'round': task.get('round', 1), 'verdict': verdict,
        'comment': comment, 'submitted_token': token, **binding,
        **({'criterion_fingerprint': _criterion_fingerprint(row)}
           if task.get('workspace_mode') == 'general' else {}),
    })


def revision(task, ident, token):
    row = item_result(task, ident)
    if token != row['review_token']:
        raise ValueError('MANUAL_REVIEW_STALE')
    if row['result'] != 'changes_requested':
        raise ValueError('MANUAL_REVISION_NOT_REQUESTED')
    evidence = row['evidence']
    text = evidence['comment'] or f"{row['steps']}\n{row['expected']}"
    return text, {'review_id': ident, 'decision_id': evidence['id'], 'steps': row['steps'],
                  'expected': row['expected'], 'artifact_paths': list(row['artifact_paths'])}
