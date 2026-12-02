from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_core import load_core

load_core()
from wisp_test_core import case_codex, case_schedule
from wisp_test_core.case_lifecycle import CaseStore
from wisp_test_core.store import Store


class PollClockTests(unittest.TestCase):
    def test_next_two_taipei_slots_including_exact_boundaries_and_rollover(self):
        for start, expected in [
            ('2026-12-02 01:59:59','2026-12-02 02:00:00'),
            ('2026-12-02 02:00:00','2026-12-02 08:00:00'),
            ('2026-12-02 07:59:59','2026-12-02 08:00:00'),
            ('2026-12-31 08:00:00','2027-01-01 02:00:00')]:
            def utc(text):
                return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()
            self.assertEqual(case_schedule.next_check(utc(start)), utc(expected))

    def test_v10_future_intervals_migrate_once_overdue_checks_still_run(self):
        with tempfile.TemporaryDirectory() as temp:
            tasks = Store(Path(temp))
            now = 1_800_000_000
            cases = CaseStore(tasks, clock=lambda: now)
            for key in ('future', 'due'):
                tasks.create({'objective_id': key, 'session_id': key, 'status': 'DRAFT'})
                cases.bind_sent(key, key, account='person@example.test', thread_id=key, message_id='sent-'+key,
                                recipient='support@example.test', subject='Case')
            with tasks.connection() as conn:
                conn.execute('DELETE FROM case_migrations')
                for key, slot in [('future', now+1800), ('due', now-1800)]:
                    conn.execute("UPDATE case_lifecycles SET next_check_at=?, body=json_set(body,'$.next_check_at',?) "
                                 "WHERE task_id=?", (slot, slot, key))
            reopened = CaseStore(tasks, clock=lambda: now)
            self.assertEqual(reopened.get('future', 'future')['next_check_at'], case_schedule.next_check(now))
            self.assertEqual(reopened.get('due', 'due')['next_check_at'], now-1800)
            self.assertEqual(reopened.due(references_only=True), [{'task_id':'due', 'session_id':'due'}])
            self.assertEqual(reopened.get('future','future')['version'], 1)


ACCOUNT, VENDOR = 'person@example.test', 'support@example.test'
CASE = {'account': ACCOUNT, 'recipient': VENDOR, 'thread_id':'t1'}
RECORD = {'direction':'outbound', 'id':'s1', 'subject':'Case'}


def message(mid='s1', sender=ACCOUNT, recipient=VENDOR, tid='t1', labels=None):
    fields = [('From', sender), ('To', recipient), ('Subject','Case')]
    return {'thread_id':tid, 'id':mid, 'internal_date':'1000', 'label_ids': ['SENT'] if labels is None else labels,
            'payload':{'headers':[{'name':k,'value':v} for k,v in fields],
                       'mime_type':'text/plain', 'body':{'content':'sample body','size':11}}}


class CaseConnectorTests(unittest.TestCase):
    def normalize(self, *messages):
        return case_codex._normalize(CASE, {'s1':'Case'}, {'id':'t1', 'messages':list(messages)})

    def test_requires_persisted_sent_anchor_account_recipient_subject_and_thread(self):
        for row in (message(sender=VENDOR), message(recipient=ACCOUNT), message(tid='other'), message(labels=[]),
                    message(mid='s2')):
            with self.subTest(row=row['id']), self.assertRaises(ValueError):
                self.normalize(row)
        other = message()
        other['payload']['headers'][-1]['value'] = 'Different case'
        with self.assertRaisesRegex(ValueError,'ANCHOR_MISMATCH'):
            self.normalize(other)

    def test_different_mailbox_skipped_duplicate_and_incomplete_message_rejected(self):
        for other in (message(mid='in',sender=VENDOR,recipient='other@example.test',labels=[]),
                      message(mid='in',sender='other@example.test',recipient=ACCOUNT,labels=[])):
            del other['payload']['body']['content']
            self.assertEqual(len(self.normalize(message(), other)['messages']), 1)
        with self.assertRaisesRegex(ValueError,'THREAD_MISMATCH'):
            self.normalize(message(),message())
        short = message(mid='in',sender=VENDOR,recipient=ACCOUNT,labels=[])
        del short['payload']['body']['content']
        with self.assertRaisesRegex(ValueError,'INCOMPLETE'):
            self.normalize(message(),short)

    def test_local_protocol_is_ephemeral_and_only_reads_the_bound_mailbox_thread(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            program, calls = root/'codex', root/'calls'
            program.write_text("""#!/usr/bin/python3
import json, os, sys
from pathlib import Path
fixture=Path(__file__).with_suffix('.json')
for line in sys.stdin:
    req=json.loads(line)
    if 'id' not in req: continue
    p=req['params']
    if req['method']=='thread/start':
        assert p['ephemeral'] and p['sandbox']=='read-only'
        if 'UNRELATED_PROVIDER_CREDENTIAL' in os.environ: sys.exit(4)
        if os.environ.get('HOME')==str(fixture.parent):
            assert p['config']['mcp_servers.unrelated.enabled'] is False
            assert 'mcp_servers.unrelated.enabled=false' in sys.argv
        result={'thread':{'id':'local'}}
    elif req['method']=='mcpServer/tool/call':
        with (fixture.parent/'calls').open('a') as log: log.write(p['tool']+'\\n')
        assert p['server']=='codex_apps'
        assert 'UNRELATED_PROVIDER_CREDENTIAL' not in os.environ
        if p['tool']=='gmail.get_profile':
            result={'structuredContent':{'email':fixture.read_text().splitlines()[0]}}
        elif p['tool']=='gmail.read_email_thread':
            assert p['arguments']['thread_id']=='t1'
            result={'structuredContent':json.loads(fixture.read_text().splitlines()[1])}
        else: sys.exit(3)
    else:
        assert req['method']=='initialize'
        result={}
    print(json.dumps({'id':req['id'],'result':result}),flush=True)
""")
            program.chmod(0o700)
            fixture = json.dumps({'id':'t1', 'messages':[message(),message('in',VENDOR,ACCOUNT,labels=[])]})
            program.with_suffix('.json').write_text(ACCOUNT+'\n'+fixture)
            (root/'.codex').mkdir()
            (root/'.codex/config.toml').write_text('[mcp_servers.unrelated]\ncommand="other"\n')
            with patch.dict('os.environ', {'UNRELATED_PROVIDER_CREDENTIAL':'fixture','HOME':str(root)}):
                view = case_codex.read_bound_thread(str(program), CASE, [RECORD])
            self.assertEqual([msg['id'] for msg in view['messages']], ['s1','in'])
            program.with_suffix('.json').write_text('other@example.test\n'+fixture)
            with self.assertRaisesRegex(ValueError,'ACCOUNT_CHANGED'):
                case_codex.read_bound_thread(str(program), CASE, [RECORD])
            self.assertEqual(calls.read_text().splitlines(), ['gmail.get_profile','gmail.read_email_thread',
                                                              'gmail.get_profile'])
