"""Private checkpoints for completed, single-file project work. No disk I/O."""
from . import workspace as ws


def _require(condition):
    if not condition:
        raise ValueError('TEAM_PROGRESS_INVALID')


def _plan(t):
    project = t['project_plan']
    parts = t['team']['parts']
    _require(type(project['dependencies']) is dict and type(parts) is list and 1 <= len(parts) <= 8)
    _require(type(t['allowed_paths']) is list and type(t['baseline']) is dict)
    plan, paths = [], []
    count = 0
    for index, row in enumerate(parts):
        spec = {key: row[key] for key in ('work', 'paths', 'goal')}
        _require(type(row['paths']) is list and len(row['paths']) == 1
                 and type(row['goal']) is str and row['goal'].strip())
        path = ws.relative(row['paths'][0])
        _require(path in t['allowed_paths'] and path in t['baseline'] and path not in paths
                 and path not in (t.get('read_paths') or ()))
        if row['work'] == 'test':
            _require(index == 0 and path == project.get('regression'))
        else:
            _require(row['work'] == 'implementation' and path in project['dependencies']
                     and path != project.get('regression'))
        if row.get('state') == 'received':
            _require(index == count)
            count += 1
        else:
            # Unsent rows must still be exactly the planner's instructions.
            _require(row == spec)
        paths.append(path)
        plan.append(spec)
    _require(count > 0)
    return plan, paths, count


def _receipts(t, plan, paths, count):
    team, version = t['team'], t['approval_version']
    requests = t['requests']
    _require(type(requests) is list and type(t['requests_used']) is int
             and t['requests_used'] == len(requests) <= t['limits']['max_requests'])
    ledger = {r['id']: r for r in requests}
    _require(len(ledger) == len(requests) and not team.get('repairs'))

    def match(row, index, state='received'):
        job, service = row['job'], row['service']
        phase = 'plan' if index is None else 'work'
        _require(type(job) is str and job and row['state'] == state
                 and service in ('codex', 'gemini') and service in team.get('services', (service,))
                 and team.get('requested') in (None, service))
        record = ledger.pop(job)
        _require(record['status'] == 'completed' and record['phase'] == phase
                 and type(record['part']) is type(index) and record['part'] == index
                 and record['service'] == service and type(record['version']) is int
                 and record['version'] == version)
        return [row, record]

    receipts = [match(team['planner'], None)]
    rejected = team.get('plan_errors', [])
    _require(type(rejected) is list and len(rejected) <= 1)
    if rejected:
        # Bind the rejected attempt to the planner slot, keeping old checkpoints readable.
        receipts[0] = [match(rejected[0], None, 'invalid'), receipts[0]]
    errors = team.get('format_errors', [])
    _require(type(errors) is list and len(errors) + len(rejected) <= t['project_plan'].get('max_repairs', count))
    retries = {}
    for row in errors:
        index = paths.index(row['paths'][0])
        _require(index < count and index not in retries and 'patch' not in row
                 and all(row[key] == value for key, value in plan[index].items()))
        retries[index] = match(row, index, 'invalid')
    for index in range(count):
        receipts.append([retries.get(index), match(team['parts'][index], index)])
    # Every reservation must have exactly one known, completed delivery.
    _require(not ledger)
    return receipts


def _checkpoint(t, addition):
    auth, team = t['_team_auth'], t['team']
    version = t['approval_version']
    _require(type(version) is int and version > 0 and type(team['version']) is int
             and team['version'] == version and type(t['objective_id']) is str and t['objective_id']
             and type(auth['scope']) is str and auth['scope'])
    plan, paths, count = _plan(t)
    receipts = _receipts(t, plan, paths, count)
    baseline = t['baseline']
    if addition is None:
        previous = count
        files = {**baseline, **auth['progress']['changes']}
    else:
        previous, files = addition
        _require(type(previous) is int and previous == count - 1)

    _require(type(files) is dict and files.keys() == baseline.keys())
    changed = {path for path in files if files[path] != baseline[path]}
    _require(changed == set(paths[:count]))
    for index, path in enumerate(paths[:count]):
        text = files[path]
        _require(type(text) is str and '\x00' not in text and len(text.encode()) <= ws.MAX_FILE
                 and team['parts'][index]['patch'] == ws.fingerprint({path: text}))
    _require(sum(len((text or '').encode()) for text in files.values()) <= ws.MAX_TOTAL)

    # Bind immutable instructions separately from the growing receipt prefix.
    # Regression proof and lifecycle state can legitimately change between saves.
    binding = ws.fingerprint([
        t['objective_id'], t.get('session_id'), version, auth['scope'], auth.get('bindings'),
        t['allowed_paths'], t.get('read_paths'), baseline, t['limits'], t['project_plan'],
        team.get('requested'), team.get('services'), team.get('baseline_checks'),
        team.get('batches'), plan])

    def snapshot(length):
        return {'binding': ws.fingerprint([binding, receipts[:length + 1]]),
                'changes': {path: files[path] for path in paths[:length]}}

    if previous:
        _require(auth['progress'] == snapshot(previous))
    else:
        _require('progress' not in auth)
    if addition is not None:
        auth['progress'] = snapshot(count)
    return files, count


def _checked(t, addition=None):
    try:
        return _checkpoint(t, addition)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RecursionError):
        raise ValueError('TEAM_PROGRESS_INVALID') from None


def save_part(t, index, files):
    """Append one verified result inside the caller's received-part transaction."""
    _checked(t, (index, files))


def restore(t):
    """Return a fresh complete snapshot and the first unsent index."""
    return _checked(t)
