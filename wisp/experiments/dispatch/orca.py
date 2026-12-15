"""Orca's chat result objects, after decoding. There is no executable adapter."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Target:
    host: str
    session: str
    agent: str


class Uncertain(Exception):
    """Do not submit again."""


class Refused(Exception):
    """Not admitted."""


def _expect(condition, reason):
    if not condition:
        raise Uncertain(reason)


def _identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and value.strip() == value


def admit(result, target):
    _expect(isinstance(result, dict), 'missing-receipt')
    if result.get('status') == 'refused':
        raise Refused('not-admitted')
    receipt = result.get('receipt')
    _expect(result.get('status') == 'accepted' and isinstance(receipt, dict)
            and type(receipt.get('v')) is int and receipt['v'] == 1 and receipt.get('kind') == 'chat'
            and receipt.get('delivery') in ('admitted_queued', 'admitted_submitted')
            and receipt.get('orcaSessionId') == target.session
            and _identifier(receipt.get('requestId')), 'wrong-receipt')
    chat = receipt.get('chat')
    _expect(isinstance(chat, dict) and type(chat.get('fence')) is int
            and all(_identifier(chat.get(k)) for k in ('sessionId', 'epoch', 'fingerprint', 'operationId')),
            'missing-chat-identity')
    return receipt


def verdict(result, target, request_id):
    _expect(isinstance(result, dict) and result.get('requestId') == request_id
            and result.get('orcaSessionId') == target.session, 'wrong-turn')
    status = result.get('status')
    if status == 'timed_out':
        return 'decision' if result.get('blockedOn') else 'pending'
    if status == 'refused':
        return 'failed'
    _expect(status == 'done' and result.get('turn') == 'own', 'unproven-turn')
    if result.get('outcome') in ('failure', 'cancellation'):
        return 'failed'
    _expect(result.get('outcome') == 'success', 'unknown-outcome')
    return 'read'


def answer(result, target, prompt):
    # AgentReadResult has no per-message request ID. Use a dedicated chat and
    # require an exact round-specific user prompt followed by one complete reply.
    _expect(isinstance(result, dict) and result.get('orcaSessionId') == target.session
            and result.get('kind') == result.get('source') == 'chat'
            and result.get('agent') == target.agent and result.get('limited') is False
            and result.get('state') == 'done', 'unproven-history')
    entries = result.get('entries')
    _expect(isinstance(entries, list) and len(entries) >= 2
            and all(isinstance(e, dict) and e.get('kind') == 'message'
                    and not e.get('shortened') for e in entries), 'incomplete-history')
    sent, received = entries[-2:]
    _expect(sent.get('role') == 'user' and sent.get('text') == prompt
            and received.get('role') == 'assistant' and isinstance(received.get('text'), str)
            and 0 < len(received['text']) <= 16_384, 'unmatched-reply')
    return received['text']
