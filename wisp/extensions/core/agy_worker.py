"""One approved text job on a host with an existing agy login (Python 3.10+).

The supervisor supplies the independent digest and a private, persistent state
folder. Never remove a reservation to retry: <job>.json is also the receipt.
"""
import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid


_ID = re.compile(r'[0-9a-fA-F]{32}')
_EMAIL = re.compile(r'[\w.%+-]+@[\w-]+(?:\.[\w-]+)+')
_MODELS = {'gemini-4-neon-high', 'gemini-4-carbon-high'}
_FIELDS = {'job', 'slot', 'salt', 'account', 'model', 'prompt'}
_TOKENS = {'input_tokens', 'output_tokens', 'total_tokens', 'prompt_tokens',
           'completion_tokens', 'reasoning_tokens', 'thinking_tokens', 'cached_tokens',
           'cached_input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens',
           'cache_read_tokens', 'cache_write_tokens'}
# agy 1.6.2 ignores --mode when slash expansion is disabled. Pin the mode
# in per-invocation settings instead. Never silence unknown CLI warnings.
_SETTINGS = json.dumps({'agentMode': 'plan', 'permissions': {'deny': [
    'command(*)', 'read_file(*)', 'write_file(*)', 'mcp(*)', 'read_url(*)',
    'execute_url(*)', 'download_url(*)',
]}})
_PREFIX = 'Reply with text only. Do not use tools or perform any actions.\n\n'


class WorkerError(RuntimeError):
    """Only a fixed error code may cross the worker boundary."""

    def __init__(self, code, *, phase=None):
        super().__init__(code)
        self.phase = phase


class _Diagnostic(ValueError):
    pass


def _call(exe, *args, timeout=20):
    with tempfile.TemporaryDirectory() as cwd:
        proc = subprocess.run([exe, *args], cwd=cwd, shell=False, timeout=timeout,
                              stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8')
    models_notice = args == ('models',) and proc.stderr == 'Fetching available models...\n'
    if proc.returncode == 2 and args == ('login', '--status'):
        raise WorkerError('status_unsupported')
    if proc.returncode != 0:
        raise ValueError
    if proc.stderr.strip() and not models_notice:
        raise _Diagnostic
    return proc.stdout


def _login(exe, salt):
    status = _call(exe, 'login', '--status')
    if re.search(r'not (?:logged in|signed in|authenticated)|(?:logged|signed) out|'
                 r'unauthenticated|login failed', status, re.I):
        raise ValueError
    email, = {s.strip().casefold() for s in _EMAIL.findall(status)}
    account = hashlib.sha256((salt + '|' + email).encode('utf-8')).hexdigest()[:24]
    return account, email


def _inspect(salt):
    if type(salt) is not str or not _ID.fullmatch(salt):
        raise WorkerError('invalid_salt')
    try:
        names = ('agy.exe',) if os.name == 'nt' else ('agy', 'agy.exe')
        exe = next(filter(None, map(shutil.which, names)), None)
        if not exe or Path(exe).name.lower() not in names:  # Never launch a batch wrapper.
            raise ValueError
        exe = os.path.abspath(exe)
        version = re.search(r'\bv?\d+(?:\.\d+)+\b', _call(exe, '--version'))
        if not version:
            raise ValueError
        account, _ = _login(exe, salt)
        models = []
        for line in _call(exe, 'models').splitlines():
            fields = line.split()
            if fields and re.fullmatch(r'gemini-[a-z0-9]+(?:[.-][a-z0-9]+)*', fields[0]):
                if fields[0] not in models:
                    models.append(fields[0])
        if not models:
            raise ValueError
        return exe, {'account': account, 'version': version.group(), 'models': models}
    except WorkerError:
        raise
    except Exception:
        raise WorkerError('probe_failed') from None


def probe(salt) -> dict:
    return _inspect(salt)[1]


def _text(value, limit):
    return (type(value) is str and 1 <= len(value) <= limit and value.strip()
            and '\0' not in value and not re.search(r'[\ud800-\udfff]', value))


def public_prompt(prompt):
    """Reject obvious private data before handing a human-reviewed brief to a service."""
    if not _text(prompt, 12000):
        return False
    return not re.search(r'[\x00-\x08\x0b-\x1f\x7f]|::wisp-|[\w.+-]+@[\w.-]+\.\w+'
                         r'|-----BEGIN .*PRIVATE KEY|bearer\s+\S|(?:password|token|api[_-]?key)\s*[:=]'
                         r'|(?:github_pat_|ghp_|sk-)[\w-]{10,}', prompt, re.I)


def _validate(packet, slot, digest):
    if (type(packet) is not dict or packet.keys() != _FIELDS
            or not all(type(v) is str for v in packet.values())
            or not _ID.fullmatch(packet['job']) or not _ID.fullmatch(packet['salt'])
            or not re.fullmatch(r'[0-9a-f]{24}', packet['account'])
            or packet['model'] not in _MODELS or not _text(
                packet['prompt'], 68000 if slot == 'development' else 12000)):
        raise WorkerError('invalid_packet')
    if type(slot) is not str or slot not in ('4090', '5090', 'local', 'development') or slot != packet['slot']:
        raise WorkerError('slot_mismatch')
    canonical = json.dumps(packet, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    if type(digest) is not str or hashlib.sha256(canonical.encode('utf-8')).hexdigest() != digest:
        raise WorkerError('digest_mismatch')


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _invalid_constant(value):
    # Python's decoder otherwise accepts NaN and infinities as JSON.
    raise ValueError


def _result_object(pairs):
    obj = _unique(pairs)
    for key, value in obj.items():
        if value and re.search(r'error|denied|denial|deny|tool_?calls', key, re.I):
            raise ValueError
        if 'permission' in key.lower() and str(value).lower() in ('denied', 'deny'):
            raise ValueError
    return obj


def _result(raw):
    data = json.loads(raw, object_pairs_hook=_result_object, parse_constant=_invalid_constant)
    turns = data['num_turns']
    cid = data['conversation_id']
    if (data['status'] != 'SUCCESS' or type(turns) is not int or turns < 1
            or type(cid) is not str or str(uuid.UUID(cid)) != cid.lower()
            or not _text(data['response'], 16000)):
        raise ValueError
    usage = {k: n for k, n in data.get('usage', {}).items()
             if k in _TOKENS and type(n) is int and n >= 0}
    return {'conversation_id': cid, 'response': data['response'], 'usage': usage}


def _save(file, record):
    json.dump(record, file, ensure_ascii=False)
    file.flush()
    os.fsync(file.fileno())


def _reserve(path, record):
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with path.open('x', encoding='utf-8') as file:
            _save(file, record)
    except FileExistsError:
        raise WorkerError('duplicate_job') from None
    except Exception:
        raise WorkerError('state_error') from None


def _commit(path, record):
    # Close before replace on Windows. A failed write leaves the reservation intact.
    file = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False)
    try:
        with file:
            _save(file, record)
        os.replace(file.name, path)
    except Exception:
        Path(file.name).unlink(missing_ok=True)
        raise


def _proof(record, salt, resume_job):
    data = json.dumps([record, resume_job], ensure_ascii=False, sort_keys=True,
                      separators=(',', ':')).encode()
    return hmac.new(salt.encode(), data, hashlib.sha256).hexdigest()


def _read_record(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 128000:
        raise ValueError
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_unique,
                      parse_constant=_invalid_constant)


def _publish(path, record):
    _commit(path, record)
    if record['slot'] == 'development':
        path.with_suffix('.ready').unlink(missing_ok=True)


def recover_job(packet, *, slot, digest, state_dir, resume_job=None):
    """Reconcile only the original, locally verified delivery. Never invoke --print."""
    _validate(packet, slot, digest)
    if slot != 'development':
        raise WorkerError('slot_mismatch')
    try:
        path = Path(state_dir) / (packet['job'].lower() + '.json')
        existing = _read_record(path)
        expected = {k: packet[k] for k in ('job', 'slot', 'account', 'model')}
        expected.update(digest=digest, status='unknown')
        pending = existing == expected
        record = _read_record(path.with_suffix('.ready')) if pending else existing.copy()
        proof = record.pop('proof')
        if (not hmac.compare_digest(proof, _proof(record, packet['salt'], resume_job))
                or record['status'] != 'completed'
                or any(record[k] != v for k, v in expected.items() if k != 'status')):
            raise ValueError
        _, local = _inspect(packet['salt'])
        if local['account'] != record['account'] or record['model'] not in local['models']:
            raise ValueError
        record['proof'] = proof
        if pending:
            if _read_record(path) != existing:
                raise ValueError
            _publish(path, record)
        return record
    except Exception:
        raise WorkerError('unknown', phase='reconciliation') from None


def run_job(packet, *, slot, digest, state_dir, resume_job=None, deadline=None) -> dict:
    if type(packet) is dict:
        packet = packet.copy()
    _validate(packet, slot, digest)
    try:
        path = Path(state_dir) / (packet['job'].lower() + '.json')
        exists = path.exists()
    except Exception:
        raise WorkerError('state_error') from None
    if exists:
        raise WorkerError('duplicate_job')
    resume = []
    if resume_job is not None:
        try:
            if slot != 'development' or not _ID.fullmatch(resume_job):
                raise ValueError
            previous = Path(state_dir) / (resume_job + '.json')
            if previous.is_symlink() or not previous.is_file():
                raise ValueError
            data = json.loads(previous.read_text(), object_pairs_hook=_unique)
            if (data['job'] != resume_job or data['status'] != 'completed'
                    or any(data[k] != packet[k] for k in ('slot','model','account'))
                    or str(uuid.UUID(data['conversation_id'])) != data['conversation_id']):
                raise ValueError
            resume = ['--conversation', data['conversation_id']]
        except (KeyError, TypeError, OSError, ValueError, AttributeError):
            raise WorkerError('invalid_prior_receipt') from None
    exe, local = _inspect(packet['salt'])
    if packet['account'] != local['account']:
        raise WorkerError('account_mismatch')
    if packet['model'] not in local['models']:
        raise WorkerError('model_unavailable')

    record = {key: packet[key] for key in ('job', 'slot', 'account', 'model')}
    record.update(digest=digest, status='unknown')
    # Leave time for the CLI to exit and record the receipt within the original deadline.
    seconds = 180
    if slot == 'development' and deadline is not None:
        seconds = min(480, int(deadline - time.time()) - 30)
        if seconds < 1:
            raise WorkerError('deadline')
    _reserve(path, record)  # Exclusive create, even if another worker raced the probe.
    phase = 'invocation'
    try:
        raw = _call(exe, '--no-server', '--sandbox', *resume,
                    '--disable-slash-commands', '--model', packet['model'], '--effort', 'high',
                    '--print-timeout', f'{seconds}s', '--output-format', 'json', '--settings',
                    _SETTINGS, '--print', _PREFIX + packet['prompt'], timeout=seconds+30)
        phase = 'result'
        result = _result(raw)
        if resume and result['conversation_id'] != resume[1]:
            raise ValueError
        phase = 'identity'
        account, email = _login(exe, packet['salt'])
        if account != record['account'] or email in result['response'].casefold():
            raise ValueError
        record.update(result, status='completed')
        phase = 'saving'
        if slot == 'development':
            # Sign only after validating the CLI response, conversation and current identity.
            record['proof'] = _proof(record, packet['salt'], resume_job)
            _reserve(path.with_suffix('.ready'), record)
        _publish(path, record)
        return record
    except _Diagnostic:
        raise WorkerError('unknown', phase='cli_diagnostic') from None
    except Exception:
        # TimeoutExpired, decode errors, etc. can contain the full argv or output.
        raise WorkerError('unknown', phase=phase) from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'invalid_arguments\n')


def main(argv=None):
    parser = _Parser()
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('probe', allow_abbrev=False).add_argument('--salt', required=True)
    run = commands.add_parser('run', allow_abbrev=False)
    for flag in ('--slot', '--packet', '--digest', '--state-dir'):
        run.add_argument(flag, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'probe':
            result = probe(args.salt)
        else:
            try:
                text = Path(args.packet).read_text(encoding='utf-8')
                packet = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_constant)
            except Exception:
                raise WorkerError('invalid_packet') from None
            result = run_job(packet, slot=args.slot, digest=args.digest, state_dir=args.state_dir)
    except WorkerError as error:
        print(error, error.phase or '', sep=' ' if error.phase else '', file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
