"""Preview a local Qwen memory ledger. Saving and use in chat are separate choices."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from smoke import load_core


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ledger', type=Path, required=True)
    parser.add_argument('--thread', action='append', required=True, help='explicit ledger thread such as T07')
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--hermes-home', type=Path)
    parser.add_argument('--save', action='store_true')
    parser.add_argument('--replace', action='store_true')
    parser.add_argument('--include-in-chat', action='store_true', help='permit shared project quotes in model context')
    args = parser.parse_args()
    if (args.include_in_chat or args.replace) and not args.save:
        parser.error('use --save for these options')
    repo = args.project.resolve(strict=True)
    if not repo.is_dir():
        parser.error('project must be a directory')
    load_core(Path(__file__).resolve().parent/'extensions/core')
    from wisp_smoke_core import history_evidence as history
    from wisp_smoke_core.store import Store
    raw = args.ledger.read_bytes()
    threads = set(args.thread)
    try:
        rows = history.prepare(json.loads(raw), threads)
        if args.save:
            if not args.hermes_home or not args.hermes_home.is_dir():
                parser.error('--save requires an explicit profile directory')
            store = Store(args.hermes_home.resolve()/'plugin-data/wisp-core')
            history.save(store, str(repo), rows, sha256(raw).hexdigest(),
                         include_in_chat=args.include_in_chat, replace=args.replace)
    except (KeyError, TypeError, ValueError) as error:
        parser.error(str(error) if isinstance(error, ValueError) and str(error).isidentifier() else 'invalid ledger')
    print(json.dumps(dict(threads=sorted(threads), saved=args.save, include_in_chat=args.include_in_chat,
                          decisions=sum(r['kind']=='決定' for r in rows), requirements=sum(r['kind']=='需求' for r in rows),
                          revisions=sum(bool(r['revises']) for r in rows)), ensure_ascii=False))


if __name__ == '__main__':
    main()
