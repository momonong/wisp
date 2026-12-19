"""Import a reviewed local ledger, keeping only attributable human quotes."""
import json
import re

SCHEMA = """CREATE TABLE IF NOT EXISTS project_history (
    repo TEXT PRIMARY KEY, digest TEXT NOT NULL, body TEXT NOT NULL,
    include_in_chat INTEGER NOT NULL CHECK (include_in_chat IN (0, 1)))"""


def select_evidence(ledger, threads):
    if not all(isinstance(t, str) and re.fullmatch(r'T[0-9]{2}', t) for t in threads):
        raise ValueError('INVALID_HISTORY_THREAD')
    rows = {}
    for record in ledger['entries']:
        source = record.get('source')
        if (not isinstance(source, str) or not re.fullmatch(r'T[0-9]{2}U[0-9]{3}', source)
                or source[:3] not in threads or record.get('role') != '本人'
                or record.get('kind') not in ('決定', '需求')):
            continue
        key, quote, at = record.get('id'), record.get('quote'), record.get('time')
        if (not isinstance(key, str) or not re.fullmatch(r'H[0-9]{4}', key) or key in rows
                or type(at) is not int or at <= 0 or not isinstance(quote, str) or not quote.strip()):
            raise ValueError('INVALID_HISTORY_EVIDENCE')
        rows[key] = {k:record[k] for k in ('id','source','time','kind','quote')}
        rows[key].update(revises=[], partial=False)

    hidden = set()
    for link in ledger.get('unresolved_revisions', []):
        hidden.update((link['earlier'], link['later']))
    for link in ledger.get('revisions', []):
        old, new = link['earlier'], link['later']
        if old not in rows or new not in rows:
            continue
        if rows[old]['time'] >= rows[new]['time']:
            hidden.update((old, new))
            continue
        hidden.add(old)
        rows[new]['revises'].append(old)
        rows[new]['partial'] |= link.get('full_replacement') is not True
    return sorted((r for k,r in rows.items() if k not in hidden),
                  key=lambda row: (row['time'], row['id']), reverse=True)


def prepare(ledger, threads):
    from .memories import reject_sensitive
    def usable(row):
        text = row['quote']
        if len(text) > 420 or '::wisp-' in text or any(ord(c) < 32 and c not in '\r\n\t' for c in text):
            return False
        try:
            reject_sensitive(text)
        except ValueError:
            return False
        return not re.search(r'[^\s@]+@[^\s@]+\.[^\s@]+', text)

    # A partial change must carry enough of the original decision to preserve
    # the clauses that did not change. Never reinstate an unresolved link.
    uncertain = {r[k] for r in ledger.get('unresolved_revisions', []) for k in ('earlier','later')}
    partial = {(r['earlier'], r['later']) for r in ledger.get('revisions', [])
               if r.get('full_replacement') is not True}
    originals = {r['id']:r for r in select_evidence({'entries':ledger['entries']}, threads)
                 if r['id'] not in uncertain and usable(r)}
    safe = []
    for row in select_evidence(ledger, threads):
        if row['id'] not in originals:
            continue
        if row['partial']:
            earlier = [key for key in row['revises'] if (key,row['id']) in partial]
            if len(earlier) != 1 or earlier[0] not in originals:
                continue
            row['prior'] = {k:originals[earlier[0]][k] for k in ('id','source','quote')}
        safe.append(row)
    return safe


def save(store, repo, rows, digest, *, include_in_chat=False, replace=False):
    if not rows:
        raise ValueError('HISTORY_EMPTY')
    with store.connection() as conn:
        if not replace and conn.execute('SELECT 1 FROM project_history WHERE repo=?', (repo,)).fetchone():
            raise ValueError('HISTORY_ALREADY_IMPORTED')
        conn.execute('INSERT OR REPLACE INTO project_history VALUES(?,?,?,?)',
                     (repo, digest, json.dumps(rows, ensure_ascii=False), int(include_in_chat)))


def recent(store, repo, *, for_chat=False):
    # Recheck project sharing in the same snapshot, including after a revocation.
    with store.connection(immediate=False) as conn:
        row = conn.execute("""SELECT h.body FROM project_history h JOIN project_sharing s USING(repo)
            WHERE h.repo=? AND json_extract(s.body,'$.enabled')=1
            AND (h.include_in_chat=1 OR ?=0)""", (repo, int(for_chat))).fetchone()
    if not row:
        return []
    rows = json.loads(row[0])
    # Keep a changed decision visible even when recent requests would push it out.
    recent_rows = rows[:4 if for_chat else 12]
    revision = next((r for r in rows if r['revises']), None)
    if revision and revision not in recent_rows:
        recent_rows[-1] = revision
    return recent_rows
