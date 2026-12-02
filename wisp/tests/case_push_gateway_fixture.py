"""Bridge the browser fixture to an isolated Wisp store, intercepting provider delivery."""
import base64
import json
from pathlib import Path
import sys
import tempfile

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_core import load_core

load_core()
from wisp_test_core import case_push_api
from wisp_test_core.case_lifecycle import CaseStore
from wisp_test_core.case_push import CasePush
from wisp_test_core.store import Store


def main(directory, operation, payload):
    root = Path(directory).resolve(strict=True)
    if root.parent != Path(tempfile.gettempdir()).resolve() or not root.name.startswith('wisp-case-push-'):
        raise ValueError('Expected an isolated browser fixture')
    store = Store(root / 'private-case-store')
    cases = CaseStore(store)
    if operation == 'notices':
        return cases.notifications()
    if operation == 'publish':
        task = 'synthetic-push-case'
        session = 'synthetic-chat'
        store.create({'objective_id': task, 'session_id': session, 'status': 'TERMINATION_UNKNOWN'})
        case = cases.start(task, session, 'support@example.test', 'Fixture subject', 'Private fixture draft')
        captured = []

        def capture(endpoint, headers, wire):
            assert endpoint == 'https://web.push.apple.com/synthetic-token'
            assert headers['Content-Encoding'] == 'aes128gcm'
            captured.append({'wire': base64.b64encode(wire).decode('ascii'), 'topic': headers['Topic']})
            return 201, None

        assert CasePush(store, send=capture).poll() == 1
        envelope, = captured
        return {**envelope, 'state': case['lifecycle_state']}
    if operation == 'poll-after-reopen':
        def unexpected(*_):
            raise AssertionError('A settled push was dispatched again')
        return {'attempted': CasePush(store, send=unexpected).poll()}

    app = FastAPI()
    case_push_api.mount(app, lambda: store)
    with TestClient(app) as client:
        if operation == 'public-key':
            reply = client.get('/case-push')
        elif operation in {'POST', 'PUT', 'DELETE'}:
            reply = client.request(operation, '/case-push/subscription', json=payload,
                                   headers={'sec-fetch-site': 'same-origin'})
        else:
            raise ValueError('Unrecognized fixture operation')
        reply.raise_for_status()
        return reply.json()


if __name__ == '__main__':
    print(json.dumps(main(sys.argv[1], sys.argv[2], json.load(sys.stdin))))
