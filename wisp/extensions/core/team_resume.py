"""Resume an approved team card without granting a new execution budget."""
import math


_UNAVAILABLE = 'TEAM_RESUME_UNAVAILABLE'


def eligible(t):
    """Read-only UI guard; dispatch also requires private checkpoint validation."""
    if not isinstance(t, dict):
        return False
    team = t.get('team')
    auth = t.get('_team_auth')
    limits = t.get('limits')
    plan = t.get('project_plan')
    if not all(isinstance(item, dict) and item for item in (team, auth, limits, plan)):
        return False
    # Checkpoints cover individual parts before the combined candidate is edited.
    if team.get('repairs') or t.get('changes'):
        return False
    progress = auth.get('progress')
    if not isinstance(progress, dict) or not progress:
        return False

    version = t.get('approval_version')
    if (type(version) is not int or version <= 0 or type(team.get('version')) is not int
            or team['version'] != version):
        return False
    if t.get('process_status') != 'PROCESS_TERMINATED' or t.get('cancel_requested'):
        return False
    interrupted = (t.get('status') == 'PROCESS_TERMINATED'
                   and team.get('state') == 'running' and team.get('interrupted') is True)
    paused = (t.get('status') == 'FAILED' and t.get('error') == 'TEAM_NO_QUOTA'
              and team.get('state') == 'stopped')
    if not (interrupted or paused):
        return False

    seconds = t.get('seconds_used')
    max_seconds = limits.get('max_seconds')
    for value in (seconds, max_seconds):
        if type(value) is not int and not (type(value) is float and math.isfinite(value)):
            return False
    if not 0 <= seconds < max_seconds:
        return False

    requests = t.get('requests')
    used = t.get('requests_used')
    maximum = limits.get('max_requests')
    return (isinstance(requests, list) and type(used) is int and type(maximum) is int
            and 0 < used == len(requests) < maximum
            and all(isinstance(item, dict) and item.get('status') == 'completed'
                    for item in requests))


def _check_remaining(t, next_index):
    # Count approved work, never a total supplied by the checkpoint itself.
    total = len(t['team']['parts'])
    if (type(total) is not int or total <= 0 or type(next_index) is not int
            or not 0 <= next_index <= total
            or total - next_index > t['limits']['max_requests'] - t['requests_used']):
        raise ValueError(_UNAVAILABLE)


def resume(service, session, ident, version, *, actor='human'):
    """Claim a validated checkpoint atomically before launching its continuation."""
    try:
        service.preflight('development')
        from . import team_development, team_progress, workspace_context

        def claim(t):
            if not eligible(t):
                raise ValueError(_UNAVAILABLE)
            service._actor(t, actor)
            source = t['source']
            if (not session or t['session_id'] != session or source['session_id'] != session
                    or source['kind'] not in ('hermes-conversation', 'delegated-operator')
                    or type(version) is not int or t['approval_version'] != version):
                raise ValueError(_UNAVAILABLE)
            auth = t['_team_auth']
            if not auth.get('scope') or team_development._scope(t) != auth['scope']:
                raise ValueError(_UNAVAILABLE)

            # Restore verifies the private receipts; only the engine consumes their files.
            _, next_index = team_progress.restore(t)
            _check_remaining(t, next_index)
            baseline = t['baseline']
            contents, modes = workspace_context.read_source(t, list(baseline))
            if contents != baseline or modes != t['baseline_modes']:
                raise ValueError(_UNAVAILABLE)
            files, changes, _ = service.candidate_state(t)
            if files != baseline or changes:
                raise ValueError(_UNAVAILABLE)

            team = t['team']
            resumes = team.get('resumes', 0)
            if type(resumes) is not int or resumes < 0:
                raise ValueError(_UNAVAILABLE)
            t.update(status='RUNNING', process_status='STARTING')
            for key in ('worker', 'error', 'summary'):
                t.pop(key, None)
            team.pop('interrupted', None)
            team.update(state='resuming', resumes=resumes + 1)
            service._resume_clock(t)

        service.store.update(ident, claim, session=session, version=version, event='team-resuming')
        service._start(ident, version, initial=False)
        return service.snapshot(session, ident)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError):
        # The API returns one public refusal for stale checkpoints or scope changes.
        raise ValueError(_UNAVAILABLE) from None
