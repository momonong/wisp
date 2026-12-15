"""Selection for a synthetic Wisp task. Never reads accounts or provider settings."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Resource:
    name: str
    state: str


@dataclass(frozen=True)
class Choice:
    route: str | None
    reason: str
    excluded: tuple


GOOGLE = ('google-pro', 'google-plus')
PREFERENCES = {
    'organize': ('hermes-local', *GOOGLE, 'codex-pro'),
    'implement': ('codex-pro', *GOOGLE, 'hermes-local'),
    'review': (*GOOGLE, 'codex-pro', 'hermes-local'),
}


def choose(kind, resources, permit, *, requested=None, local_only=False):
    """Order only pre-approved simulations. A manual choice is never substituted."""
    if kind not in PREFERENCES:
        return Choice(None, 'outside-scope', ())
    states = {r.name: r.state for r in resources}
    if len(states) != len(resources):
        return Choice(None, 'ambiguous-resource', ())
    # Two subscriptions do not imply two addressable agy logins on this host.
    if all(states.get(name) == 'ready' for name in GOOGLE):
        states.update(dict.fromkeys(GOOGLE, 'ambiguous-login'))
    order = PREFERENCES[kind]
    excluded = []
    manual = requested is not None
    for name in ((requested,) if manual else order):
        if name not in order:
            reason = 'unsupported'
        elif name not in permit:
            reason = 'not-approved'
        elif local_only and name != 'hermes-local':
            reason = 'local-only'
        else:
            reason = states.get(name, 'unavailable')
        if reason == 'ready':
            return Choice(name, 'manual' if manual else 'automatic', tuple(excluded))
        excluded.append((name, reason))
    return Choice(None, excluded[0][1] if manual else 'no-route', tuple(excluded))
