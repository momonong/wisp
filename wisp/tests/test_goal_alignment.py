"""Goal discussion, private sourced defaults and scoped delivery consent."""
import hashlib
import importlib.util
import os
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_core import CORE, load_core


PARTS = [{'title': '操作手冊', 'format': 'markdown', 'expected': '有明確的更新步驟。'}]
CODEX = 'hermes-openai-codex'
API = 'hermes-openai-api'
PREVIEW = {'artifact': 'deliverable-1.md', 'endpoint': 'https://preview.example.test/private'}


class GoalAlignmentTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name) / 'profile'
        self.launches = []
        self.service = load_core()(self.root, launch=self.launches.append)

    def create(self, session='chat-a', *, objective='製作 Android APK 的更新手冊', provider=CODEX, alignment=True):
        return self.service.propose_general(session, 'focused_goal', objective, PARTS, provider=provider,
                                            model='gpt-6.2-sol', alignment=alignment)

    def args(self, card):
        return (card['session_id'], card['objective_id'], card['approval_version'])

    def edit_preference(self, card, mode, text, scope='personal'):
        return self.service.set_goal_preference(*self.args(card), {
            'id': 'android-update', 'scope': scope, 'mode': mode, 'text': text,
        })

    def lock(self, card):
        with patch.object(self.service, 'preflight'), patch.object(self.service, '_start') as start:
            result = self.service.lock_goal(*self.args(card))
        start.assert_called_once()
        return result

    def start(self, card):
        with patch.object(self.service, 'preflight'):
            return self.service.lock_goal(*self.args(card))

    def finish_document(self, running):
        task = self.service.store.load(running['objective_id'])
        path = self.service.task_workspace(task) / PREVIEW['artifact']
        path.write_text('# App 內更新\n\n1. 從測試 App v1.2 開始。\n', encoding='utf-8')
        path.chmod(0o644)
        self.service.settle(task['objective_id'], task['approval_version'], native_session='offline-worker',
                            text='完成合成交付物。', success=True)
        return self.service.snapshot(*self.args(running)[:2])

    def playbook(self):
        home = self.root.parent / 'codex'
        env = patch.dict(os.environ, {'CODEX_HOME': str(home)})
        env.start()
        self.addCleanup(env.stop)
        commit = 'a' * 40
        snapshot = home / 'agent-playbook/versions' / commit
        (snapshot / 'guides').mkdir(parents=True)
        (snapshot / 'SOURCE_COMMIT').write_text(commit + '\n')
        (home / 'AGENTS.md').write_text(f'<!-- agent-playbook guides-commit: {commit} -->\n')
        doc = snapshot / 'guides/engineering.md'
        doc.write_text('Do not send this unrelated paragraph.\n- Verify the existing workspace before editing.\n')
        config = {'verify-worktree': {'playbook': {
            'commit': commit, 'document': 'guides/engineering.md', 'line': 2,
            'sha256': hashlib.sha256(doc.read_bytes()).hexdigest(), 'date': '2026-12-07'}}}
        seed = self.root / 'goal-preferences.json'
        seed.write_text(json.dumps(config))
        seed.chmod(0o600)
        return home, doc, seed

    def repo_goal(self, session, project='project'):
        repo = self.root.parent / project
        repo.mkdir(exist_ok=True)
        (repo / 'app.py').write_text('pass\n')
        return self.service.propose(session, repo, {
            'mode':'focused_goal', 'objective':'驗收 Android APK 更新介面，給我看',
            'provider':CODEX, 'model':'gpt-6.2-sol', 'read_paths':['app.py'], 'allowed_paths':['app.py'],
            'allowed_commands':[{'id':'check','argv':['python3','-B','app.py']}],
            'spec':{'fields':{'boundary':'既有專案','scope':'更新入口','approach':'沿用現有安裝器'},
                    'acceptance':[{'steps':'測試','expected':'成功','command_id':'check'}]}}, alignment=True)

    def test_playbook_excerpt_reaches_planning_and_locked_worker_without_grants(self):
        from wisp_test_core import memory_context
        _, doc, _ = self.playbook()
        card = self.repo_goal('plan')
        review = card['goal_alignment']
        row = next(r for r in review['preferences'] if r['id'] == 'verify-worktree')
        self.assertEqual(row['text'], 'Verify the existing workspace before editing.')
        self.assertIn('guides/engineering.md:2', row['source']['reference'])
        self.assertIn('a' * 40, row['source']['reference'])
        self.assertFalse(any(item['authorized'] for item in review['actions']))
        request = {'input':[{'role':'user','content':'please check'}], 'tools':[]}
        turn = dict(session_id='plan', turn_id='t1', platform='desktop')
        with patch.object(memory_context, '_turn_key', return_value=('local','plan','t1')), \
             patch.object(memory_context.runtime, 'get_service', return_value=self.service), \
             patch.object(memory_context.runtime, 'current_workspace', return_value={'primary':card['repo']}):
            memory_context.start_turn(**turn)
            planning = memory_context.planning_request(request, **turn)['request']
        self.assertIn(row['text'], planning['input'][0]['content'])
        self.assertNotIn('unrelated', str(planning))
        self.assertEqual(request['input'][0]['content'], 'please check')
        locked = self.lock(card)
        doc.write_text('changed after approval\n')
        reopened = load_core()(self.root)
        task = reopened.store.load(locked['objective_id'])
        body = memory_context.worker_request(reopened.store, task, {'body': request})['body']
        self.assertEqual(body, planning)
        self.assertEqual(self.launches, [])

    def test_playbook_rejects_drift_links_and_unapproved_documents_before_creating_a_card(self):
        home, doc, seed = self.playbook()
        marker = doc.parent.parent / 'SOURCE_COMMIT'
        for file in [marker, doc, home / 'AGENTS.md']:
            original = file.read_bytes()
            file.write_bytes(b'changed\n')
            with self.subTest(file=file.name), self.assertRaisesRegex(ValueError, 'GOAL_PLAYBOOK'):
                self.repo_goal('bad')
            file.write_bytes(original)
        target = doc.with_suffix('.moved')
        doc.rename(target)
        doc.symlink_to(target)
        with self.assertRaisesRegex(ValueError, 'GOAL_PLAYBOOK'):
            self.repo_goal('bad')
        config = json.loads(seed.read_text())
        config['verify-worktree']['playbook']['document'] = '../unrelated'
        seed.write_text(json.dumps(config))
        with self.assertRaisesRegex(ValueError, 'GOAL_PLAYBOOK'):
            self.repo_goal('bad')
        self.assertEqual(self.service.snapshot('bad'), [])
        self.assertEqual(self.launches, [])

    def test_project_default_beats_personal_only_in_that_repo_after_reopen(self):
        self.edit_preference(self.repo_goal('first'), 'future', 'Personal Android setting')
        self.edit_preference(self.repo_goal('second'), 'future', 'This app only', 'project')
        self.service = load_core()(self.root)
        for session, project, expected in [('three','project','This app only'), ('four','other','Personal Android setting')]:
            pref = self.repo_goal(session, project)['goal_alignment']['preferences'][0]
            self.assertEqual(pref['text'], expected)
            self.assertIn('Wisp Goal', pref['source']['reference'])

    def test_conversation_identifies_unavailable_playbook_instead_of_blame_on_model(self):
        core = sys.modules[self.service.__module__.rsplit('.', 1)[0]]
        with patch.object(core, 'get_service', return_value=self.service), \
             patch.object(core, 'mail_context', return_value=None), \
             patch.object(core, 'current_development_route', return_value=(CODEX, 'gpt-6.2-sol', 'high')), \
             patch.object(core, 'new_card', side_effect=ValueError('GOAL_PLAYBOOK_CHANGED')):
            response = core.recall(session_id='draft', user_message=core.DRAFT_PREFIX + '\n驗收 App')
        self.assertEqual(response['action'], 'block')
        self.assertIn('Agent Playbook', response['message'])
        self.assertEqual(self.launches, [])

    def test_oversized_seed_requires_a_correction_before_lock(self):
        seed = self.root / 'goal-preferences.json'
        source = {'title': '範例', 'date': '2026-12-07', 'reference': '本機測試'}
        seed.write_text(json.dumps({k: {'text': '驗' * 800, 'source': source}
                                    for k in ('android-update', 'reuse-interface')}))
        seed.chmod(0o600)
        card = self.repo_goal('too-large')
        self.assertFalse(card['spec_ready'])
        self.assertTrue(card['goal_alignment']['preferences_too_long'])
        with self.assertRaisesRegex(ValueError, 'GOAL_SPEC_INCOMPLETE'):
            self.service.lock_goal(*self.args(card))
        self.assertEqual(self.launches, [])
        smaller = self.edit_preference(card, 'once', '驗收保留資料')
        self.assertTrue(smaller['spec_ready'])
        self.assertFalse(smaller['goal_alignment']['preferences_too_long'])

    def test_overlong_combined_preferences_cannot_silently_drop_a_reviewed_item(self):
        card = self.edit_preference(self.repo_goal('long'), 'once', '例' * 960)
        with self.assertRaisesRegex(ValueError, 'GOAL_PREFERENCES_TOO_LONG'):
            self.service.set_goal_preference(*self.args(card), {
                'id':'reuse-interface','scope':'personal','mode':'future','text':'驗' * 800})
        other = self.repo_goal('fresh')
        self.assertNotIn('驗' * 800, str(other))

    def test_missing_question_keeps_same_draft_and_blocks_launch(self):
        card = self.create()
        with_question = self.service.edit_draft('chat-a', None, card['objective_id'], card['approval_version'], {
            'spec': {'questions': [{'text': '舊版本要從哪裡取得？', 'blocking': True}]},
        })
        self.assertFalse(with_question['spec_ready'])
        self.assertEqual(with_question['goal_alignment']['questions'][0]['text'], '舊版本要從哪裡取得？')
        self.assertEqual(with_question['goal_alignment']['draft_changes']['sections'], ['questions'])
        self.assertEqual(with_question['spec']['artifacts'], card['spec']['artifacts'])
        with self.assertRaisesRegex(ValueError, 'GOAL_SPEC_INCOMPLETE'):
            self.service.lock_goal(*self.args(with_question))
        self.assertEqual(self.launches, [])
        updated = self.service.edit_draft('chat-a', None, card['objective_id'], with_question['approval_version'],
                                          {'spec': {'questions': []}})
        self.assertEqual(updated['objective_id'], card['objective_id'])
        self.assertTrue(updated['spec_ready'])
        self.assertEqual(self.lock(updated)['locked_version'], updated['approval_version'])

    def test_source_once_future_and_locked_snapshot_are_independent(self):
        seed = self.root / 'goal-preferences.json'
        seed.write_text(json.dumps({'android-update': {
            'text': '從已安裝的舊版 App 驗證更新入口。',
            'source': {'title': 'Knowledge Hub Android', 'date': '2026-11-26', 'reference': 'App 內更新入口'},
        }}, ensure_ascii=False))
        seed.chmod(0o600)
        card = self.create()
        value, = [item for item in card['goal_alignment']['preferences'] if item['id']=='android-update']
        self.assertEqual(value['source']['title'], 'Knowledge Hub Android')
        once = self.edit_preference(card, 'once', '只驗證此次的更新引導。')
        self.assertEqual(once['goal_alignment']['preferences'][0]['choice'], 'once')
        locked = self.lock(once)
        separate = self.create('chat-b')
        self.assertEqual(separate['goal_alignment']['preferences'][0]['text'], value['text'])
        future = self.edit_preference(separate, 'future', '以後都驗證更新後的本機資料。')
        self.assertEqual(future['goal_alignment']['preferences'][0]['choice'], 'default')
        with self.assertRaisesRegex(ValueError, 'VERSION_CONFLICT'):
            self.edit_preference(separate, 'future', '舊頁面不應蓋掉預設。')
        self.service = load_core()(self.root)
        future_card = self.create('chat-c')
        chosen = future_card['goal_alignment']['preferences'][0]
        self.assertIn('本機資料', chosen['text'])
        self.assertTrue(chosen['source']['reference'])
        prior = self.service.snapshot('chat-a', locked['objective_id'])
        self.assertEqual(prior['goal_alignment']['preferences'][0]['text'], '只驗證此次的更新引導。')

    def test_existing_draft_keeps_its_preference_and_stale_write_conflicts(self):
        original = '從已裝的測試版驗證。'
        self.edit_preference(self.create(), 'future', original)
        other, old = self.create('other'), self.create('old')
        self.edit_preference(other, 'future', '更新後保留資料也要驗。')
        with self.assertRaisesRegex(ValueError, 'GOAL_PREFERENCE_VERSION_CONFLICT'):
            self.edit_preference(old, 'future', original)
        edited = self.service.edit_draft('old', None, old['objective_id'], old['approval_version'], {
            'objective': '補足 Android APK 更新操作手冊',
        })
        self.assertEqual(edited['goal_alignment']['preferences'][0]['text'], original)
        self.assertIn('保留資料', self.create('next')['goal_alignment']['preferences'][0]['text'])

    def test_expanding_a_conversational_draft_preserves_unanswered_questions(self):
        card = self.create()
        question = {'text': '使用哪支測試手機？', 'blocking': True}
        blocked = self.service.edit_draft('chat-a', None, card['objective_id'], card['approval_version'],
                                          {'spec': {'questions': [question]}})
        large = self.service.propose_general('comparison', 'full_goal', '測試新版本', PARTS,
                                             provider=CODEX, model='gpt-6.2-sol', alignment=True)
        expanded = self.service.edit_draft('chat-a', None, card['objective_id'], blocked['approval_version'],
                                           {'mode': 'full_goal', 'spec': large['spec']})
        self.assertEqual(expanded['spec']['questions'], [question])
        self.assertFalse(expanded['spec_ready'])
        with self.assertRaisesRegex(ValueError, 'GOAL_SPEC_INCOMPLETE'):
            self.service.lock_goal(*self.args(expanded))

    def test_new_alignment_requires_codex_and_legacy_route_is_unchanged(self):
        with self.assertRaisesRegex(ValueError, 'GOAL_CODEX_REQUIRED'):
            self.create(provider=API)
        legacy = self.create(provider=API, alignment=False)
        self.assertEqual(legacy['provider'], API)
        self.assertNotIn('goal_alignment', legacy)

    def test_upgrading_new_quick_fix_applies_alignment_and_codex_gate(self):
        repo = self.root.parent / 'repo'
        repo.mkdir()
        (repo / 'app.py').write_text('value = 2\n')
        brief = {'mode':'quick_fix', 'objective':'修正更新按鈕', 'provider':API, 'model':'gpt-6.2-sol',
                 'allowed_paths':['app.py'], 'allowed_commands':[{'id':'verify','argv':['python3','app.py']}]}
        quick = self.service.propose('chat-a', repo, brief, alignment=True)
        with self.assertRaisesRegex(ValueError, 'GOAL_CODEX_REQUIRED'):
            self.service.switch_mode(*self.args(quick),'focused_goal')
        with self.assertRaisesRegex(ValueError, 'GOAL_CODEX_REQUIRED'):
            self.service.edit_draft('chat-a',repo,quick['objective_id'],quick['approval_version'],{'mode':'focused_goal'})
        selected = self.service.select_subscription(*self.args(quick), (CODEX,'gpt-6.2-sol','high'))
        self.assertIn('goal_alignment', self.service.switch_mode(*self.args(selected),'full_goal'))
        ordinary = self.service.propose('chat-b', repo, {**brief,'provider':CODEX}, alignment=True)
        promoted = self.service.edit_draft('chat-b',repo,ordinary['objective_id'],ordinary['approval_version'],
                                           {'mode':'focused_goal'})
        self.assertIn('goal_alignment', promoted)

    def test_chat_tool_requires_codex_and_returns_to_existing_aligned_draft(self):
        core = sys.modules[self.service.__module__.rsplit('.', 1)[0]]
        brief = {'mode': 'focused_goal', 'objective': '整理 APK 安裝文件'}
        with (patch.object(core, 'get_service', return_value=self.service),
              patch.object(core, 'current_session', return_value='chat-a'),
              patch.object(core, 'current_development_route', return_value=(API, 'gpt-6.2-sol', 'high')) as route):
            blocked = json.loads(core.propose(brief))
            self.assertEqual(blocked, {'error': 'GOAL_CODEX_REQUIRED'})
            route.return_value = (CODEX, 'gpt-6.2-sol', 'high')
            created = json.loads(core.propose(brief))['task']
            repeated = json.loads(core.propose(brief))
        self.assertEqual(repeated, {'error': 'CURRENT_CARD_VERSION_REQUIRED',
            'objective_id': created['objective_id'], 'version': created['approval_version']})
        self.assertEqual(len(self.service.snapshot('chat-a')), 1)
        self.assertEqual(self.launches, [])

    def test_delivery_authority_is_explicit_and_bound_to_exact_version_and_target(self):
        card = self.create(objective='做一份 HTML 成果給我看一下')
        preview = {'artifact': 'deliverable-1.md', 'endpoint': 'https://preview.example.test/private'}
        updated = self.service.set_goal_actions(*self.args(card), [
            {'kind': 'preview', 'target': preview, 'authorized': True},
        ])
        self.assertEqual(updated['approval_version'], card['approval_version'] + 1)
        started = self.start(updated)
        with self.assertRaisesRegex(ValueError, 'GOAL_ACTION_NOT_AUTHORIZED'):
            self.service.check_goal_action(*self.args(started), 'preview', preview)
        snapshot = self.finish_document(started)
        permitted = self.service.check_goal_action(*self.args(snapshot), 'preview', preview)
        self.assertEqual(permitted['target'], preview)
        for kind, target, version in (
            ('deploy', {'host':'preview.example.test','service':'app','release':'v2'}, snapshot['approval_version']),
            ('preview', {**preview, 'artifact':'another.html'}, snapshot['approval_version']),
            ('preview', preview, card['approval_version']),
        ):
            with self.subTest(kind=kind, version=version), self.assertRaisesRegex(ValueError, 'GOAL_ACTION_NOT_AUTHORIZED'):
                self.service.check_goal_action('chat-a', snapshot['objective_id'], version, kind, target)

    def test_material_edit_never_inherits_pending_grants(self):
        card = self.create(objective='整理文件並放到私人預覽')
        target = {'artifact':'deliverable-1.md','endpoint':'https://preview.example.test/private'}
        before = self.service.set_goal_actions(*self.args(card), [{'kind':'preview','target':target,'authorized':True}])
        changed = self.service.edit_draft('chat-a', None, before['objective_id'], before['approval_version'],
                                          {'objective':'改成新的說明稿'})
        self.assertFalse(any(action['authorized'] for action in changed['goal_alignment']['actions']))
        self.assertEqual(next(a for a in changed['goal_alignment']['actions'] if a['kind']=='preview')['target'], target)

    def test_preview_requires_an_available_current_approved_artifact(self):
        card = self.create()
        confirmed = self.service.set_goal_actions(*self.args(card),
            [{'kind':'preview','target':PREVIEW,'authorized':True}])
        running = self.start(confirmed)
        self.service.settle(running['objective_id'], running['approval_version'], native_session='offline-worker',
                            text='未交付文件。', success=True)
        with self.assertRaisesRegex(ValueError, 'ARTIFACT_UNAVAILABLE'):
            self.service.check_goal_action(*self.args(running), 'preview', PREVIEW)

    def test_checkpoint_progress_preserves_consent_and_revision_can_be_confirmed_again(self):
        card = self.service.propose_general('chat-a', 'full_goal', '準備 Android 更新指南', PARTS,
                                           provider=CODEX, model='gpt-6.2-sol', alignment=True)
        confirmed = self.service.set_goal_actions(*self.args(card),
            [{'kind': 'preview', 'target': PREVIEW, 'authorized': True}])
        running = self.start(confirmed)
        ident, version = self.args(running)[1:]
        result = self.service.settle(ident, version, native_session='offline-worker', text='計畫已備妥。', success=True)
        checkpoint = result['checkpoint']['id']
        held = self.service.decide_checkpoint('chat-a', ident, version, checkpoint, 'hold')
        with patch.object(self.service, 'preflight'):
            followup = self.service.decide_checkpoint(*self.args(held), checkpoint, 'next')
        review = self.finish_document(followup)
        self.assertEqual(self.service.check_goal_action(*self.args(review), 'preview', PREVIEW)['target'], PREVIEW)
        criterion, = review['acceptance_results']
        changed = self.service.decide_manual(*self.args(review), criterion['id'], criterion['review_token'],
                                             'changes_requested', '加入更新前的備份步驟。')
        with patch.object(self.service, 'preflight'):
            followup = self.service.revise_manual(*self.args(changed), criterion['id'],
                                                   changed['acceptance_results'][0]['review_token'])
        new = self.finish_document(followup)
        with self.assertRaisesRegex(ValueError, 'GOAL_ACTION_NOT_AUTHORIZED'):
            self.service.check_goal_action(*self.args(new), 'preview', PREVIEW)
        reviewed = self.service.set_goal_actions(*self.args(new),
            [{'kind': 'preview', 'target': PREVIEW, 'authorized': True}], delivery_revision=0)
        self.assertEqual(reviewed['approval_version'], new['approval_version'])
        self.assertEqual(reviewed['goal_alignment']['delivery_revision'], 1)
        with self.assertRaisesRegex(ValueError, 'GOAL_DELIVERY_VERSION_CONFLICT'):
            self.service.set_goal_actions(*self.args(new), [], delivery_revision=0)
        self.assertTrue(self.service.check_goal_action(*self.args(reviewed), 'preview', PREVIEW)['authorized'])

    def test_repeated_confirmed_targets_prefill_this_project_without_authority(self):
        repo = self.root.parent / 'repo'
        repo.mkdir()
        source = repo / 'README.md'
        source.write_text('# 測試專案\n')
        brief = {'mode': 'focused_goal', 'objective': '整理文件', 'provider': CODEX, 'model': 'gpt-6.2-sol',
                 'read_paths': ['README.md'], 'allowed_paths': ['README.md'],
                 'allowed_commands': [{'id': 'check', 'argv': ['python3', '-B', 'README.md']}],
                 'spec': {'fields': {'boundary': '限定 README', 'scope': '文件', 'approach': '沿用原檔'},
                          'acceptance': [{'steps': '離線檢查', 'expected': '通過', 'command_id': 'check'}]}}
        target = {'repository':str(repo), 'remote':'origin', 'destination':'main'}
        for i in range(2):
            card = self.service.propose(f'prior-{i}', repo, brief, alignment=True)
            reviewed = self.service.set_goal_actions(*self.args(card), [{'kind':'push','target':target,'authorized':True}])
            running = self.start(reviewed)
            ident, version = self.args(running)[1:]
            self.service.record_check(ident, version, 'check', {'exit_code':0})
            self.service.settle(ident, version, native_session=f'offline-{i}', text='完成。', success=True)
            previous = self.service.accept(*self.args(running))

        private = self.service.propose('private', repo, brief, alignment=True)
        invisible = next(row for row in private['goal_alignment']['actions'] if row['kind']=='push')
        self.assertEqual(invisible['target']['remote'],'')
        self.assertNotIn('source',invisible)
        self.service.set_project_sharing(*self.args(previous), True)
        new = self.service.propose('new', repo, brief, alignment=True)
        suggested = next(row for row in new['goal_alignment']['actions'] if row['kind']=='push')
        self.assertEqual(suggested['target'],target)
        self.assertIn('曾核准',suggested['source']['title'])
        self.assertFalse(suggested['authorized'])
        with self.assertRaisesRegex(ValueError, 'GOAL_ACTION_NOT_AUTHORIZED'):
            self.service.check_goal_action(*self.args(new), 'push', target)
        elsewhere = self.root.parent / 'another-repo'
        elsewhere.mkdir()
        (elsewhere / 'README.md').write_text('# 第二個專案\n')
        separate = self.service.propose('another-project', elsewhere, brief, alignment=True)
        other = next(row for row in separate['goal_alignment']['actions'] if row['kind']=='push')
        self.assertEqual(other['target']['remote'],'')
        self.assertNotIn('source',other)
        self.assertEqual(source.read_text(),'# 測試專案\n')

    def test_model_supplied_grants_and_malformed_targets_are_rejected(self):
        brief = {'workspace_mode':'general','mode':'focused_goal','objective':'做一份日常文件',
                 'provider':CODEX,'model':'gpt-6.2-sol','goal_alignment':{'actions':[]}}
        with self.assertRaisesRegex(ValueError, 'GOAL_AUTHORITY_REQUIRES_HUMAN'):
            self.service.propose('other', None, brief, alignment=True)
        card = self.create()
        with self.assertRaisesRegex(ValueError, 'GOAL_ACTION_TARGET_INVALID'):
            self.service.set_goal_actions(*self.args(card), [{'kind':'preview',
                'target':{'artifact':'a','endpoint':'file:///home/ubuntu/secrets'},'authorized':True}])
        self.assertEqual(self.service.snapshot('chat-a', card['objective_id'])['approval_version'], card['approval_version'])

    def test_existing_normal_api_serves_alignment_and_checks_account_and_version(self):
        spec = importlib.util.spec_from_file_location('wisp_goal_alignment_api', CORE / 'dashboard/plugin_api.py')
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        api.get_service = lambda: self.service
        app = FastAPI()
        app.include_router(api.router)
        with TestClient(app) as client, patch.object(api.runtime, 'current_development_route',
                                                     return_value=(CODEX,'gpt-6.2-sol','high')):
            data = client.post('/general-goals', json={'session_id':'chat-a','mode':'focused_goal',
                'objective':'撰寫 Android APK 操作指南','deliverables':PARTS,'alignment':True})
            self.assertEqual(data.status_code, 200, data.text)
            card = data.json()
            self.assertFalse(card['spec_ready'])
            with self.assertRaisesRegex(ValueError, 'GOAL_SPEC_INCOMPLETE'):
                self.service.lock_goal(*self.args(card))
            common = {'task_id':card['objective_id'],'version':card['approval_version'],'action':'set_goal_preference',
                      'goal_preference':{'id':'android-update','text':'本輪改用 APK 測試版','mode':'once','scope':'personal'}}
            forbidden = client.post('/action', json={**common,'session_id':'not-the-same-session'})
            self.assertEqual(forbidden.status_code,409,forbidden.text)
            accepted = client.post('/action', json={**common,'session_id':'chat-a'})
            self.assertEqual(accepted.status_code,200,accepted.text)
            self.assertEqual(accepted.json()['goal_alignment']['preferences'][0]['choice'],'once')
            replay = client.post('/action', json={**common,'session_id':'chat-a'})
            self.assertEqual(replay.status_code,409,replay.text)
            draft = self.service.edit_draft('chat-a', None, card['objective_id'], accepted.json()['approval_version'],
                                            {'spec': {'questions': []}})
            target = {'artifact':'deliverable-1.md','endpoint':'https://preview.example.test/private'}
            approval = client.post('/action', json={'task_id':draft['objective_id'],'session_id':'chat-a',
                'version':draft['approval_version'], 'action':'set_goal_actions',
                'goal_actions':[{'kind':'preview','target':target,'authorized':True}]})
            self.assertEqual(approval.status_code,200,approval.text)
            approved = approval.json()
            check = {'task_id':approved['objective_id'],'session_id':'chat-a','version':approved['approval_version'],
                     'kind':'preview','target':target}
            self.assertEqual(client.post('/goal-delivery/check',json=check).status_code,409)
            self.finish_document(self.start(approved))
            self.assertEqual(client.post('/goal-delivery/check',json=check).json()['target'],target)
            self.assertEqual(client.post('/goal-delivery/check',json={**check,'target':{**target,'artifact':'wrong.md'}}).status_code,409)


if __name__ == '__main__':
    unittest.main()
