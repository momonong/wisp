"""Validate joint-development evidence against the approved candidate."""

import re


def _unique_names(values) -> set[str] | None:
    if not isinstance(values, list) or not values:
        return None
    if not all(isinstance(value, str) and value.strip() for value in values):
        return None
    names = set(values)
    return names if len(names) == len(values) else None


def _paths_match(parts: list, allowed: set[str]) -> bool:
    remaining = allowed.copy()
    for part in parts:
        if not isinstance(part, dict) or part.get('state') != 'received':
            return False
        if part.get('service') not in ('codex', 'gemini'):
            return False
        paths = _unique_names(part.get('paths'))
        if not paths or not paths.issubset(remaining):
            return False
        remaining.difference_update(paths)
    return not remaining


def _results_match(results, command_ids: set[str], fingerprint: str,
                   version: int | None = None) -> bool:
    if not isinstance(results, list) or len(results) != len(command_ids):
        return False
    remaining = command_ids.copy()
    for result in results:
        if not isinstance(result, dict):
            return False
        command_id = result.get('id')
        if not isinstance(command_id, str) or command_id not in remaining:
            return False
        exit_code = result.get('exit_code')
        if type(exit_code) is not int or exit_code != 0:
            return False
        if result.get('fingerprint') != fingerprint:
            return False
        if version is not None:
            check_version = result.get('version')
            if type(check_version) is not int or check_version != version:
                return False
        remaining.remove(command_id)
    return not remaining


def _valid_fingerprint(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def _repairs_match(repairs, fingerprint: str) -> bool:
    if not isinstance(repairs, list):
        return False
    seen = set()
    previous = None
    for repair in repairs:
        if not isinstance(repair, dict) or repair.get('state') != 'received':
            return False
        before = repair.get('before')
        after = repair.get('after')
        if not _valid_fingerprint(before) or not _valid_fingerprint(after):
            return False
        if previous is not None and before != previous:
            return False
        seen.add(before)
        if after in seen:
            return False
        previous = after
    return not repairs or previous == fingerprint


def verified(task) -> bool:
    """Return whether the task has complete, matching team and check evidence."""
    if not isinstance(task, dict) or task.get('status') not in ('REVIEW', 'ACCEPTED'):
        return False
    team = task.get('team')
    if not isinstance(team, dict) or team.get('state') != 'verified':
        return False

    version = task.get('approval_version')
    if type(version) is not int or version <= 0:
        return False
    if type(team.get('version')) is not int or team['version'] != version:
        return False
    fingerprint = task.get('candidate_fingerprint')
    if not _valid_fingerprint(fingerprint):
        return False
    if team.get('fingerprint') != fingerprint:
        return False
    if not _repairs_match(team.get('repairs', []), fingerprint):
        return False

    parts = team.get('parts')
    allowed_paths = _unique_names(task.get('allowed_paths'))
    if not isinstance(parts, list) or not parts or not allowed_paths:
        return False
    if task.get('project_plan'):
        changed = _unique_names(task.get('changes'))
        planner = team.get('planner')
        if (not changed or not changed.issubset(allowed_paths)
                or not isinstance(planner, dict) or planner.get('state') != 'received'):
            return False
        test = task['project_plan'].get('regression')
        if test:
            baseline = team.get('baseline_checks')
            if not isinstance(baseline, list) or not baseline or not all(
                    isinstance(r, dict) and type(r.get('exit_code')) is int for r in baseline):
                return False
            if all(r['exit_code'] == 0 for r in baseline):
                proof = team.get('regression')
                first = parts[0]
                if (not isinstance(proof, dict) or not isinstance(first, dict)
                        or first.get('work') != 'test' or first.get('paths') != [test]
                        or not _valid_fingerprint(proof.get('test')) or first.get('patch') != proof['test']
                        or proof.get('exit_code') != 1 or proof.get('id') != baseline[0].get('id')
                        or type(proof.get('count')) is not int or type(proof.get('original_count')) is not int
                        or proof['original_count'] != baseline[0].get('count')
                        or not 0 < proof['original_count'] < proof['count']):
                    return False
            elif test in changed:
                return False
        allowed_paths = changed
    if not _paths_match(parts, allowed_paths):
        return False

    commands = task.get('allowed_commands')
    if not isinstance(commands, list) or not all(isinstance(c, dict) for c in commands):
        return False
    command_ids = _unique_names([command.get('id') for command in commands])
    if not command_ids:
        return False

    return (
        _results_match(parts[-1].get('results'), command_ids, fingerprint)
        and _results_match(task.get('checks'), command_ids, fingerprint, version)
    )
