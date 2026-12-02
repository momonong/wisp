"""Bounded model dispatch. A retry may consume quota and gets its own durable receipt."""
import random
import socket
import ssl
import time
from uuid import uuid4

from .model_ledger import response_terminal
from .provider import retry_after_seconds, temporary_refusal


MAX_ATTEMPTS = 3


def retry_delay(attempt, retry_after=None, *, now=None):
    """Seconds to wait after a known transient failure, including server back pressure."""
    delay = (2 ** (attempt - 1)) * (1 + random.random() / 4)
    minimum = retry_after_seconds(retry_after, now=now)
    return max(delay, minimum) if minimum is not None else delay


class ModelDispatchError(ValueError):
    def __init__(self, code, *, settled=False):
        super().__init__(code)
        self.settled = settled


def _before_connect(error):
    # A read/write timeout can occur after delivery. Only setup failures prove
    # that the model request was not written to the connection.
    if isinstance(error, (ConnectionRefusedError, socket.gaierror)):
        return True
    try:
        import httpx
    except ImportError:
        return False
    if isinstance(error, httpx.ConnectError):
        cause = error.__cause__
        while cause is not None:
            if isinstance(cause, ssl.SSLCertVerificationError):
                return False
            cause = cause.__cause__
        return True
    return isinstance(error, (httpx.ConnectTimeout, httpx.PoolTimeout))


def _mark_queue(service, ident, version, request_id, detail):
    def change(task):
        record = next(row for row in task['requests'] if row['id'] == request_id and row['version'] == version)
        if detail['status'] == 'queued' and (task['status'] != 'RUNNING' or detail['due_at'] >= task['deadline']):
            raise ModelDispatchError('NOT_RUNNING')
        if record['status'] != 'failed':
            raise ModelDispatchError('REQUEST_UNSETTLED')
        record['retry'] = detail
    service.store.update(ident, change, version=version, event='model-retry-' + detail['status'])


def dispatch_model(service, ident, version, request_id, wire, transport, protocol, wait):
    previous_id = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        # Each potentially billable send reserves a slot; a restart never
        # replays a persisted request just because the response was missing.
        if previous_id is None:
            service.reserve_request(ident, version, request_id)
        else:
            service.reserve_request(ident, version, request_id, retry_of=previous_id)
        current = service.commit_request(ident, version, request_id)
        retry_after = None
        try:
            result = transport(wire, current['deadline'] - time.time())
        except Exception as error:
            if not _before_connect(error):
                service.finish_request(ident, version, request_id, 'unknown')
                raise ModelDispatchError('PROVIDER_RESULT_UNKNOWN') from None
            failure = 'PROVIDER_CONNECTION_UNAVAILABLE'
            retryable = True
            service.finish_request(ident, version, request_id, 'failed')
        else:
            status = result.get('status') if isinstance(result, dict) else None
            if type(status) is not int or not 100 <= status < 600:
                service.finish_request(ident, version, request_id, 'unknown')
                raise ModelDispatchError('PROVIDER_RESULT_UNKNOWN')
            if status == 200:
                outcome, usage = response_terminal(result) if protocol == 'responses' else ('completed', None)
                service.finish_request(ident, version, request_id, outcome, usage=usage)
                if outcome == 'completed':
                    return result
                if outcome == 'unknown':
                    raise ModelDispatchError('PROVIDER_RESULT_UNKNOWN')
                raise ModelDispatchError('PROVIDER_STREAM_FAILED', settled=True)
            headers = result.get('headers')
            retry_after = headers.get('retry-after') if isinstance(headers, dict) else None
            retryable = result.get('retryable')
            if type(retryable) is not bool:
                retryable = temporary_refusal(status, result.get('body', ''), retry_after)
            retryable = status in (429, 503) and retryable
            if (status >= 500 or status in (408, 499)) and not retryable:
                service.finish_request(ident, version, request_id, 'unknown')
                raise ModelDispatchError('PROVIDER_RESULT_UNKNOWN')
            service.finish_request(ident, version, request_id, 'failed')
            failure = f'PROVIDER_REFUSED_{status}'

        if not retryable or attempt == MAX_ATTEMPTS:
            raise ModelDispatchError(failure, settled=True)
        if not service.budget(ident, version)['requests_remaining']:
            raise ModelDispatchError('REQUEST_LIMIT', settled=True)
        delay = retry_delay(attempt, retry_after)
        due = time.time() + delay
        if due >= current['deadline']:
            raise ModelDispatchError(failure, settled=True)
        next_id = uuid4().hex
        queued = {'status':'queued', 'request_id':next_id, 'attempt':attempt + 1,
                  'due_at':due, 'reason':failure}
        _mark_queue(service, ident, version, request_id, queued)
        if wait(delay):
            _mark_queue(service, ident, version, request_id, {**queued, 'status':'cancelled'})
            raise ModelDispatchError('CANCELLED')
        service._active(ident, version)
        # Claim plus child reservation is one transaction. If this owner dies
        # beforehand, its queued entry never grants a new process dispatch rights.
        previous_id = request_id
        request_id = next_id
    raise AssertionError('unreachable')
