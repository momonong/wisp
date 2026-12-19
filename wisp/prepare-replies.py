#!/usr/bin/env python3
"""Prepare reviewed synthetic status replies as local UTF-8 JSONL files."""

import argparse
import json
from pathlib import Path
import re


LIMITS = {
    'id': 128, 'group': 128, 'split': 5,
    'question': 1000, 'evidence': 4000, 'answer': 2000,
}
FIELDS = set(LIMITS) | {'synthetic', 'approved'}
UNSAFE = re.compile(
    r'[\w.+%-]@[\w-]+(?:\.[\w-]+)+'
    r'|::\s*wisp'
    r'|(?<![a-z])bearer\s+\S'
    r'|(?:api[_ -]?key|password|passwd|secret|token|authorization)["\']?\s*[:=]'
    r'|(?<![a-z0-9])(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA)[\w-]{8,}'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----',
    re.IGNORECASE,
)


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate JSON key')
    return obj


def _parse(line):
    try:
        row = json.loads(line, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        raise ValueError('expected valid JSON with unique keys') from None
    if not isinstance(row, dict) or row.keys() != FIELDS:
        raise ValueError('expected exactly these fields: ' + ', '.join(sorted(FIELDS)))
    if row['synthetic'] is not True or row['approved'] is not True:
        raise ValueError('synthetic and approved must both be true')
    for field, limit in LIMITS.items():
        if not isinstance(row[field], str):
            raise ValueError(f'{field} must be a string')
        value = row[field].strip()
        if not 1 <= len(value) <= limit:
            raise ValueError(f'{field} must be a string of 1–{limit} characters')
        if UNSAFE.search(value):
            raise ValueError(f'{field} contains an email, possible secret or Wisp directive')
        try:
            value.encode('utf-8')
        except UnicodeEncodeError:
            raise ValueError(f'{field} contains invalid Unicode') from None
        row[field] = value
    return row


def prepare(lines):
    """Validate JSONL text lines and return train and eval message examples."""
    examples = {'train': [], 'eval': []}
    ids, pairs, groups = set(), set(), {}
    for number, line in enumerate(lines, 1):
        try:
            row = _parse(line)
            split = row['split']
            question, evidence = row['question'], row['evidence']
            if split not in examples:
                raise ValueError('split must be train or eval')
            if row['id'] in ids:
                raise ValueError('duplicate id')
            if (question, evidence) in pairs:
                raise ValueError('duplicate question and evidence pair')
            if groups.setdefault(row['group'], split) != split:
                raise ValueError('group occurs in both splits')
        except ValueError as error:
            raise ValueError(f'line {number}: {error}') from None

        ids.add(row['id'])
        pairs.add((question, evidence))
        examples[split].append({'messages': [
            {'role': 'user', 'content': f'問題：{question}\n依據：{evidence}'},
            {'role': 'assistant', 'content': row['answer']},
        ]})
    return examples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output_dir', type=Path)
    args = parser.parse_args()
    try:
        with args.input.open(encoding='utf-8') as source:
            examples = prepare(source)
        args.output_dir.mkdir()
        for split, rows in examples.items():
            path = args.output_dir / f'{split}.jsonl'
            with path.open('x', encoding='utf-8') as output:
                for row in rows:
                    output.write(json.dumps(row, ensure_ascii=False) + '\n')
    except FileExistsError:
        parser.error('output already exists; choose a new output directory')
    except UnicodeDecodeError:
        parser.error('input must be UTF-8')
    except ValueError as error:
        parser.error(str(error))
    except OSError as error:
        parser.error(f'file operation failed: {error.strerror}')


if __name__ == '__main__':
    main()
