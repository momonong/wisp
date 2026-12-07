"""Private stdio adapter for the fixed, encrypted Quota ProjectClient.

Run under the separately installed SDK's Python. The only accepted network
transport is ProjectClient with an independently supplied trust profile.
"""

import json
import os
from pathlib import Path
import ssl
import stat
import sys


MAX_STDIN = 2 * 1024 * 1024
MAX_STDOUT = 384 * 1024


def _credential(file):
    file = Path(file)
    mode = file.lstat()
    parent = file.parent.lstat()
    if (not stat.S_ISREG(mode.st_mode) or not stat.S_ISDIR(parent.st_mode)
            or mode.st_mode & 0o077 or parent.st_mode & 0o077 or mode.st_size > 2048
            or (hasattr(os,'getuid') and any(item.st_uid != os.getuid() for item in (mode,parent)))):
        raise ValueError('BROKER_PRIVATE_CREDENTIAL_REQUIRED')
    return file.read_text(encoding='ascii').strip()


def _trust_directory(file):
    path = Path(file)
    parent = path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_mode & 0o077
            or (hasattr(os,'getuid') and parent.st_uid != os.getuid())):
        raise ValueError('BROKER_PRIVATE_TRUST_REQUIRED')
    if os.path.lexists(path):
        existing = path.lstat()
        if (not stat.S_ISREG(existing.st_mode) or existing.st_mode & 0o077
                or (hasattr(os,'getuid') and existing.st_uid != os.getuid())):
            raise ValueError('BROKER_PRIVATE_TRUST_REQUIRED')


def _outcome(status, *, attempted=True, code=None, receipt=None, result=None):
    receipt = receipt if isinstance(receipt,dict) else {}
    result = result if isinstance(result,dict) else {}
    return {'status':status,'attempted':attempted,'code':code,'target':receipt.get('target_id',result.get('target_id')),
            'model':receipt.get('model',result.get('model')),'usage':result.get('usage'),
            **({'result':result.get('result')} if status == 'completed' else {})}


def _policy(status, key):
    return (isinstance(status,dict) and status.get('request_key') == key
            and status.get('execution_policy') == 'local_only' and status.get('execution_location') == 'local')


def run_operation(client, operation, task, wait_timeout, client_error):
    attempted = operation == 'read'
    key = task['request_key']
    try:
        if operation == 'run':
            if task.get('execution_policy') != 'local_only' or task.get('provider') != 'selfhost':
                return _outcome('not_dispatched',attempted=False,code='broker_policy_refused')
            plan = client.explain(task)
            if (plan.get('execution_policy') != 'local_only' or plan.get('execution_location') != 'local'
                    or not plan.get('selected_target_id')):
                return _outcome('not_dispatched',attempted=False,code='broker_no_local_route')
            attempted = True
            result = client.run(task,wait_timeout=wait_timeout)
            status = client.status(key)
        else:
            status = client.status(key)
            if not _policy(status,key):
                return _outcome('unknown',code='broker_scope_unverified')
            if status.get('result_available') is not True:
                state = status.get('state')
                return _outcome('failed' if state in ('failed','expired','cancelled') else 'unknown',
                                code=status.get('error_code') or 'broker_result_pending',receipt=status)
            result = client.result(key)
        if not _policy(status,key):
            return _outcome('unknown',code='broker_scope_unverified')
        if result.get('state') not in ('completed','completed_usage_unknown'):
            state = result.get('state')
            return _outcome('failed' if state in ('failed','expired','cancelled') else 'unknown',
                            code=result.get('error_code') or 'broker_result_pending',receipt=status,result=result)
        if not isinstance(result.get('result'),dict):
            return _outcome('unknown',code='broker_result_invalid',receipt=status)
        return _outcome('completed',receipt=status,result=result)
    except client_error as error:
        detail = error.detail if isinstance(error.detail,dict) else {}
        code = detail.get('error_code') or detail.get('error') or 'broker_unavailable'
        state = detail.get('state')
        settled = detail.get('error') == 'job_failed' and state in ('failed','expired','cancelled')
        return _outcome('failed' if settled else 'unknown' if attempted else 'not_dispatched',
                        attempted=attempted,code=code)


def main():
    try:
        from quota_broker.client import ClientError, ProjectClient

        raw = sys.stdin.buffer.read(MAX_STDIN + 1)
        if len(raw) > MAX_STDIN:
            raise ValueError('payload too large')
        request = json.loads(raw)
        operation, task, settings = (request[key] for key in ('operation','task','settings'))
        if operation not in ('read','run'):
            raise ValueError('invalid operation')
        if not str(settings['base_url']).startswith('https://'):
            raise ValueError('HTTPS required')
        _trust_directory(settings['trust_state'])
        context = ssl.create_default_context(cafile=settings.get('ca_file'))
        client = ProjectClient(settings['base_url'],_credential(settings['token_file']),
                               trust_profile=settings['trust_profile'],trust_state=settings['trust_state'],
                               ssl_context=context,timeout=10)
    except Exception:
        response = _outcome('not_dispatched',attempted=False, code='broker_sdk_setup_failed')
    else:
        try:
            response = run_operation(client,operation,task,request['wait_timeout'],ClientError)
        except Exception:
            response = _outcome('unknown',code='broker_bridge_outcome_unknown')
    output = json.dumps(response,ensure_ascii=False,separators=(',',':')).encode()
    if len(output) > MAX_STDOUT:
        output = b'{"status":"unknown","attempted":true,"code":"broker_result_limit"}'
    sys.stdout.buffer.write(output)


if __name__ == '__main__':
    main()
