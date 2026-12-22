"""Operator entry point for Wisp development reviews. Run with python3 -m wisp.agy.

This is deliberately not a model tool. Each plan is a single approved text
job. A remote worker never sees the originating task or its private context.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys

from . import launcher
from .extensions.core import agy_dispatch, agy_worker
from .extensions.core.store import Store


def _digest(obj):
    return agy_dispatch._digest(obj)


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 128 * 1024:
        raise ValueError('Invalid input')
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=agy_worker._unique,
                      parse_constant=agy_worker._invalid_constant)


def _plan(path):
    row = _read(path)
    if not isinstance(row, dict) or set(row) - {'work', 'primary'} != {
            'session', 'task', 'version', 'hosts', 'requested', 'prompt', 'job'}:
        raise ValueError('Invalid plan')
    if (not isinstance(row['session'], str) or not row['session'].strip()
            or type(row['version']) is not int or row['version'] < 1
            or any(not isinstance(row[k], str) or not re.fullmatch('[0-9a-f]{32}', row[k])
                   for k in ('job', 'task'))):
        raise ValueError('Invalid identifiers')
    if not agy_worker.public_prompt(row['prompt']):
        raise ValueError('Public text required')
    return row


def _store():
    config = launcher.load_config(launcher.config_path())
    root = Path(config['hermes_home']) / 'plugin-data' / 'wisp-core'
    if not (root / 'tasks.sqlite3').is_file():
        raise ValueError('Missing Wisp database')
    return Store(root)


def _check_receipt_plan(plan, slot, receipt):
    if not isinstance(receipt, dict):
        raise ValueError('Wrong receipt')
    host = plan['hosts'][slot]
    expected = {
        'job': plan['job'],
        'slot': slot,
        'salt': host['salt'],
        'account': host['account'],
        'model': host['model'],
        'prompt': plan['prompt'],
    }
    for key in ('job', 'slot', 'account', 'model'):
        if receipt.get(key) != expected[key]:
            raise ValueError('Wrong receipt')
    if receipt.get('digest') != _digest(expected):
        raise ValueError('Wrong receipt')


def operate(args):
    plan = _plan(args.plan)
    work = plan.get('work', 'implementation')
    slot = agy_dispatch.choose(plan['hosts'], requested=plan['requested'],
                               work=work, primary=plan.get('primary', '4090'))
    host = plan['hosts'][slot]
    digest = _digest(plan)
    scope = plan['session'], plan['task'], plan['version']
    facts = dict(job=plan['job'], slot=slot, model=host['model'])
    if args.action == 'plan':
        return dict(facts, plan_sha256=digest, characters=len(plan['prompt']),
                    work=work, manual=plan['requested'] is not None)
    if args.approve != digest:
        raise ValueError('Plan changed')
    store = _store()
    if args.action == 'receive':
        receipt = _read(args.receipt)
        _check_receipt_plan(plan, slot, receipt)
        agy_dispatch.complete(store, *scope, receipt, expected_sha256=args.sha256,
                              reconciliation_sha256=args.reconciliation_sha256)
        return dict(facts, status='completed', reconciled=args.reconciliation_sha256 is not None)
    job = dict(job=plan['job'], hosts=plan['hosts'], prompt=plan['prompt'])
    if args.action == 'local':
        if args.slot != slot:
            raise ValueError('Wrong host')
        machine = agy_worker.probe(host['salt'])
        if machine['account'] != host['account'] or host['model'] not in machine['models']:
            raise ValueError('Host changed')
        agy_dispatch.run_local(store, *scope, **job, slot=slot, state_dir=store.root / 'agy-jobs')
        return dict(facts, status='completed')
    # Refuse to overwrite a packet. Reserve once in the originating card before
    # exposing it for transport. I/O failure after reservation needs reconciliation.
    with open(args.packet, 'x', encoding='utf-8', opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
        packet, checksum = agy_dispatch.reserve(store, *scope, **job, requested=slot)
        json.dump(packet, out, ensure_ascii=False)
        out.flush()
        os.fsync(out.fileno())
    return dict(facts, status='reserved', packet_sha256=checksum)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest='action', required=True)
    for name in ('plan', 'local', 'export', 'receive'):
        action = actions.add_parser(name, allow_abbrev=False)
        action.add_argument('plan', type=Path)
        if name != 'plan':
            action.add_argument('--approve', required=True, help='Reviewed plan SHA-256')
        if name == 'local':
            action.add_argument('--slot', required=True, choices=('4090', '5090'))
        if name == 'export':
            action.add_argument('--packet', type=Path, required=True)
        if name == 'receive':
            action.add_argument('--receipt', type=Path, required=True)
            action.add_argument('--reconciliation-sha256',
                                help='Only for a manually verified transcript. Bind a separate evidence digest.')
            action.add_argument('--sha256', required=True, help='Independently obtained canonical receipt digest')
    args = parser.parse_args(argv)
    try:
        print(json.dumps(operate(args), sort_keys=True))
    except agy_worker.WorkerError as error:
        if str(error) == 'status_unsupported':
            print('此版本的 agy 不支援登入狀態查詢。未確認身分，已停止。', file=sys.stderr)
        else:
            phase = f'（{error.phase}）' if error.phase else ''
            print(f'agy 未完成核對{phase}。請查原卡及本機回條，勿重送。', file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, RecursionError, TypeError, KeyError) as error:
        # Never echo argv, the prompt, CLI output or the login.
        print(f'Wisp 未完成 {args.action}（{type(error).__name__}）。請先核對原卡與本機回條，勿重送。', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(main())
