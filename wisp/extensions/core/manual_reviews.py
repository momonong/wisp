"""Per-item human decisions on an immutable delivery of one Goal."""
import copy
import time
import uuid

from . import workspace as ws


def criteria(task):
    return [row for row in (task.get('locked_spec') or {}).get('acceptance', [])
            if row.get('type') == 'manual_review']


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
    current = last if last and all(last[k] == v for k, v in binding.items()) else None
    token = ws.fingerprint([task['objective_id'], item, binding, last['id'] if last else None])
    return {**item, 'result': current['verdict'] if current else 'pending',
            'evidence': copy.deepcopy(current), 'review_token': token}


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
    if (current and current['submitted_token'] == token and current['verdict'] == verdict
            and current['comment'] == comment):
        return False
    if token != row['review_token']:
        raise ValueError('MANUAL_REVIEW_STALE')
    binding = _binding(task, row)
    if verdict == 'passed' and not all(binding['artifact_sha256'].values()):
        raise ValueError('ARTIFACT_REQUIRED')
    task.setdefault('manual_reviews', []).append({
        'id': uuid.uuid4().hex, 'review_id': ident, 'actor': 'human', 'at': time.time(),
        'session_id': task['session_id'], 'round': task.get('round', 1), 'verdict': verdict,
        'comment': comment, 'submitted_token': token, **binding,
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
