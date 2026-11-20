"""Contract checks that use real files, the durable store, and fresh processes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_core import load_core


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repo = root / 'repo'
        self.repo.mkdir()
        (self.repo / 'button.py').write_text('enabled = True\n')
        self.state = root / 'state'
        self.service = load_core()(self.state)
        self.brief = dict(objective='Make saving reliable', mode='focused_goal',
                          read_paths=['button.py'], allowed_paths=['button.py'],
                          allowed_commands=[{'id':'save','argv':['python3','-B','button.py']}],
                          provider='hermes-openai-api', model='gpt-6.2-sol',
                          spec={'fields':{'boundary':'Saving','scope':'button.py','approach':'Guard submission'},
                                'acceptance':[{'steps':'Click twice','expected':'One save','command_id':'save'}]})

    def test_draft_is_inert_after_process_restart_and_cannot_use_quick_approval(self):
        task = self.service.propose('chat', self.repo, self.brief)
        self.assertEqual(task['status'], 'DRAFT')
        self.assertTrue(task['spec_ready'])
        ident = task['objective_id']
        with self.assertRaisesRegex(ValueError, 'STATE_CONFLICT|GOAL_LOCK_REQUIRED'):
            self.service.approve('chat', ident, 1)
        with self.assertRaisesRegex(ValueError, 'NOT_RUNNING'):
            self.service.reserve_request(ident, 1, 'unapproved')
        code = ('from test_core import load_core;import json,sys;'
                's=load_core()(sys.argv[1]);t=s.snapshot("chat",sys.argv[2]);'
                'print(json.dumps([t["status"],t["spec"],t["requests"],t["native_session"],'
                's.candidate(sys.argv[2]).exists(),[e["kind"] for e in t["events"]]]))')
        child = subprocess.check_output([sys.executable, '-B', '-c', code, str(self.state), ident],
                                       cwd=Path(__file__).parent, text=True)
        self.assertEqual(json.loads(child), ['DRAFT', self.brief['spec'], [], None, False, ['draft-created']])
        self.assertEqual((self.repo/'button.py').read_text(), 'enabled = True\n')

    def test_incomplete_goal_and_stale_draft_cannot_start(self):
        task = self.service.propose('chat', self.repo, {**self.brief,'spec':{},'allowed_paths':[]})
        self.assertFalse(task['spec_ready'])
        ident = task['objective_id']
        with self.assertRaisesRegex(ValueError, 'INCOMPLETE'):
            self.service.lock_goal('chat', ident, 1)
        updated = self.service.edit_draft('chat', self.repo, ident, 1, self.brief)
        self.assertEqual(updated['objective_id'], ident)
        self.assertTrue(updated['spec_ready'])
        with self.assertRaisesRegex(ValueError, 'VERSION_CONFLICT'):
            self.service.lock_goal('chat', ident, 1)
        with self.assertRaisesRegex(ValueError, 'SESSION_MISMATCH'):
            self.service.lock_goal('other', ident, updated['approval_version'])
        self.assertFalse(self.service.candidate(ident).exists())

    def test_manual_full_goal_cannot_be_downgraded_by_the_model(self):
        task = self.service.propose('chat', self.repo, self.brief)
        ident = task['objective_id']
        full = self.service.switch_mode('chat',ident,1,'full_goal')
        self.assertFalse(full['spec_ready'])
        with self.assertRaisesRegex(ValueError, 'MODE_SWITCH_REQUIRES_HUMAN'):
            self.service.edit_draft('chat',self.repo,ident,2,self.brief)
        fields = {'audience':'Operators','deliverable':'Save form','architecture':'One module',
                  'interface':'Save button','milestones':'Candidate then test','stop_conditions':'After passing'}
        completed = self.service.edit_draft('chat',self.repo,ident,2,{**self.brief,'mode':'full_goal',
            'spec':{'fields':fields,'acceptance':self.brief['spec']['acceptance']}})
        self.assertTrue(completed['spec_ready'])
        discussed = self.service.discuss('chat',ident,3)
        self.assertEqual((discussed['status'],discussed['approval_version']),('DRAFT',4))
        closed = self.service.switch_mode('chat',ident,4,'daily')
        self.assertEqual(closed['status'],'REJECTED')
        self.assertFalse(self.service.candidate(ident).exists())

    def test_status_in_the_wsl_desktop_route_reports_only_the_verified_endpoint(self):
        script = Path(__file__).resolve().parents[1] / 'examples/windows-wsl/git-bash.bash'
        shell = ('source "$1"\n'
                 'function wsl.exe { [[ "$*" == "-d Ubuntu --cd ~ --exec .local/bin/wisp status" ]] || return 9; '
                 'printf "%s\\n" "$RESULT"; return "$RC"; }\n'
                 'function cygpath { return 77; }\n'
                 'wisp status')
        for result, rc, active in [('Serving at http://127.0.0.1:18769',0,True),
                                   ('Serving at http://127.0.0.1:18767',0,False),('offline',1,False)]:
            with self.subTest(result=result):
                run = subprocess.run(['bash','-c',shell,'wisp-test',str(script)],
                                     env={**os.environ,'RESULT':result,'RC':str(rc)},
                                     capture_output=True,text=True)
                self.assertEqual(run.returncode == 0, active)
                self.assertIn('WSL2', run.stdout + run.stderr)
                self.assertIn('127.0.0.1:18769', run.stdout + run.stderr)
                if active:
                    self.assertIn('active', run.stdout)
