"""Daily goals use the same versioned approval and review flow without a source repo."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_core import CORE, load_core


SESSION = 'daily-admin'
DRAFT = {
    'session_id': SESSION,
    'mode': 'full_goal',
    'objective': '整理台灣藍牙耳機送修準備事項，草擬客服信。',
    'deliverables': [
        {'title': '送修行動清單', 'format': 'markdown', 'expected': '有可勾選的送修步驟。'},
        {'title': '客服信草稿', 'format': 'html', 'expected': '寫明主旨、故障症狀與希望的處理方式。'},
    ],
}
ROUTE = {'provider': 'hermes-openai-api', 'model': 'gpt-6.2-sol'}
CHECKLIST = '# 送修行動清單\n\n- [ ] 查找購買證明\n'
LETTER = '<main lang="zh-TW"><h1>耳機保固詢問</h1><p>客服您好，請提供送修方式。</p></main>'
COMMENT = '請補上送修前拍照錄影防爭議的步驟。'
UPDATE = '- [ ] 送修前拍照錄影，記錄外觀與故障現象\n'


class GeneralGoalTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='wisp-general-goal-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'profile' / 'plugin-data' / 'wisp-core'
        self.launches = []
        self.service = load_core()(self.root, launch=self.launches.append)
        spec = importlib.util.spec_from_file_location('wisp_daily_test_api', CORE / 'dashboard/plugin_api.py')
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        api.get_service = lambda: self.service
        route = patch.object(api.runtime, 'current_development_route', return_value=('hermes-openai-api', 'gpt-6.2-sol', 'high'))
        self.addCleanup(route.stop)
        route.start()
        app = FastAPI()
        app.include_router(api.router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def action(self, card, action, status=200, **extra):
        response = self.client.post('/action', json={
            'session_id': SESSION, 'task_id': card['objective_id'],
            'version': card['approval_version'], 'action': action, **extra,
        })
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def create(self, mode='full_goal'):
        response = self.client.post('/general-goals', json={**DRAFT, 'mode': mode})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def preview(self, card, artifact, *, session=SESSION, status=200):
        response = self.client.get('/artifacts', params={
            'session_id': session, 'task_id': card['objective_id'], 'version': card['approval_version'],
            'path': artifact['path'], 'sha256': artifact['sha256'],
        })
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def finish(self, card):
        task = self.service.settle(card['objective_id'], card['approval_version'],
            native_session='session-native', text='已整理交付物', success=True)
        return self.service.public(task)

    def write(self, card, path, content):
        return self.service.tool(card['objective_id'], card['approval_version'],
                                 {'action': 'edit', 'path': path, 'content': content})

    def sign(self, card, row, verdict, comment='', status=200):
        return self.action(card, 'manual_review', status, review_id=row['id'], review_token=row['review_token'],
                           verdict=verdict, comment=comment)

    def test_new_daily_draft_shows_current_preferences_without_copying_them_into_its_spec(self):
        content = '清單採用繁體中文檢核方塊'
        saved = self.client.post('/memories', json={
            'session_id': 'earlier-chat', 'scope': 'personal', 'category': 'format', 'content': content,
        })
        self.assertEqual(saved.status_code, 201)
        self.assertEqual(self.launches, [])
        card = self.create('focused_goal')
        self.assertEqual([row['content'] for row in card['user_preferences']], [content])
        self.assertNotIn(content, json.dumps(card['spec'], ensure_ascii=False))
        entry = saved.json()
        deleted = self.client.request('DELETE', '/memories', json={'id': entry['id'], 'version': entry['version']})
        self.assertEqual(deleted.status_code, 200)
        reopened = self.client.get('/tasks/' + card['objective_id'], params={'session_id': SESSION})
        self.assertEqual(reopened.json()['user_preferences'], [])
        self.assertEqual(self.launches, [])

    def test_daily_goal_pauses_revises_and_reopens_with_individual_manual_signoffs(self):
        draft = self.create()
        ident = draft['objective_id']
        workspace = self.root / 'workspaces' / ident / 'deliverables'
        self.assertEqual(draft['status'], 'DRAFT')
        self.assertEqual(draft['workspace_mode'], 'general')
        self.assertIsNone(draft['repo'])
        self.assertTrue(draft['spec_ready'])
        self.assertEqual(draft['allowed_commands'], [])
        self.assertEqual(len(draft['spec']['stages']), 2)
        checklist, letter = [item['path'] for item in draft['spec']['artifacts']]
        self.assertEqual([row['artifact_paths'] for row in draft['spec']['acceptance']], [[checklist], [letter]])
        self.assertEqual(self.launches, [])
        self.assertFalse(workspace.exists())

        started = self.action(draft, 'lock_goal')
        self.assertEqual(Path(started['candidate_directory']), workspace)
        self.assertEqual(stat.S_IMODE(workspace.stat().st_mode), 0o700)
        with self.assertRaisesRegex(ValueError, 'WRITE_NOT_ALLOWED'):
            self.write(started, checklist, CHECKLIST)
        waiting = self.finish(started)
        self.assertEqual(waiting['status'], 'WAITING_CHECKPOINT')
        checkpoint = waiting['checkpoint']['id']
        held = self.action(waiting, 'checkpoint', request_id=checkpoint, decision='hold')
        self.assertTrue(held['checkpoint']['held'])
        with patch('wisp_test_core.execution_clock.time.time', return_value=held['updated_at'] + 900):
            reloaded = type(self.service)(self.root).snapshot(SESSION, ident)
        self.assertEqual(reloaded['execution_seconds'], waiting['execution_seconds'])
        self.assertIsNone(reloaded['deadline'])
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(list(workspace.iterdir()), [])

        started = self.action(held, 'checkpoint', request_id=checkpoint, decision='next')
        self.assertEqual(started['native_session'], 'session-native')
        self.write(started, checklist, CHECKLIST)
        self.write(started, letter, LETTER)
        review = self.finish(started)
        self.assertEqual([row['result'] for row in review['acceptance_results']], ['pending', 'pending'])
        self.assertEqual(self.action(review, 'accept', 409)['detail'], 'MANUAL_REVIEWS_REQUIRED')
        self.assertEqual(self.preview(review, review['artifacts'][0])['content'], CHECKLIST)
        self.assertEqual(self.preview(review, review['artifacts'][1])['content'], LETTER)
        self.assertEqual(self.preview(review, review['artifacts'][0], session='other', status=409)['detail'],
                         'SESSION_MISMATCH')
        first, second = review['acceptance_results']
        review = self.sign(review, second, 'passed')
        original_signature = review['acceptance_results'][1]['evidence']
        review = self.sign(review, first, 'changes_requested', COMMENT)
        requested = review['acceptance_results'][0]
        started = self.action(review, 'revise_manual', review_id=requested['id'], review_token=requested['review_token'])
        self.assertEqual(started['objective_id'], ident)
        self.assertEqual(started['native_session'], 'session-native')
        self.assertEqual(started['document_revision'], {
            'path': checklist, 'review_id': requested['id'], 'decision_id': requested['evidence']['id'],
            'from_version': review['approval_version'],
        })
        with self.assertRaisesRegex(ValueError, 'WRITE_NOT_ALLOWED'):
            self.write(started, letter, '<p>Attempted overwrite</p>')
        locked_preview = self.preview(started, started['artifacts'][0])
        self.assertEqual(locked_preview['content'], LETTER)
        self.assertEqual(started['acceptance_results'][1]['evidence'], original_signature)
        self.write(started, checklist, CHECKLIST + UPDATE)
        revised = self.finish(started)
        self.assertEqual(revised['feedback'][-1]['text'], COMMENT)
        self.assertEqual(revised['round_changes'], [checklist])
        self.assertIn('+' + UPDATE, revised['round_diff'])
        self.assertIn('+' + CHECKLIST.splitlines()[-1], revised['round_history'][-1]['round_diff'])
        self.assertEqual([row['result'] for row in revised['acceptance_results']], ['pending', 'passed'])
        carried = revised['acceptance_results'][1]
        self.assertEqual(carried['evidence'], original_signature)
        self.assertEqual(carried['carried_from_version'], review['approval_version'])
        self.assertEqual(revised['artifacts'][1]['carried_from_version'], review['approval_version'])
        updated_preview = self.preview(revised, revised['artifacts'][0])
        self.assertEqual(updated_preview['round_diff'], revised['round_diff'])
        unchanged_preview = self.preview(revised, revised['artifacts'][1])
        self.assertNotIn('round_diff', unchanged_preview)
        self.assertEqual(unchanged_preview['carried_from_version'], review['approval_version'])
        self.assertEqual(unchanged_preview['content'], LETTER)
        self.assertEqual(self.preview(review, review['artifacts'][0], status=409)['detail'], 'ARTIFACT_PREVIEW_CHANGED')
        self.assertEqual(self.sign(revised, first, 'passed', status=409)['detail'], 'MANUAL_REVIEW_STALE')
        self.assertEqual(self.sign(revised, second, 'passed', status=409)['detail'], 'MANUAL_REVIEW_STALE')
        self.assertEqual(self.action(revised, 'accept', 409)['detail'], 'MANUAL_REVIEWS_REQUIRED')
        revised = self.sign(revised, revised['acceptance_results'][0], 'passed')
        accepted = self.action(revised, 'accept')
        self.assertEqual(accepted['completion']['manual_reviews'][1], original_signature)
        self.assertEqual(len(accepted['manual_reviews']), 3)
        self.assertEqual(accepted['status'], 'ACCEPTED')
        self.assertFalse(accepted['completion']['source_apply_required'])
        self.assertEqual(accepted['completion']['open_items'], [])
        for action in ('preview_apply', 'preview_verify', 'project_context'):
            self.assertEqual(self.action(accepted, action, 409)['detail'], 'GENERAL_GOAL_HAS_NO_SOURCE_REPO')

        script = """import json, sys
from test_core import load_core
service = load_core()(sys.argv[1])
card = service.snapshot(sys.argv[2], sys.argv[3])
previews = [service.open_artifact(sys.argv[2], sys.argv[3], card['approval_version'], a['path'], a['sha256'])
            for a in card['artifacts']]
print(json.dumps([card, previews]))
"""
        saved, previews = json.loads(subprocess.check_output(
            [sys.executable, '-B', '-c', script, str(self.root), SESSION, ident],
            cwd=Path(__file__).resolve().parent, text=True, timeout=10))
        for key in ('approval_version', 'status', 'completion', 'manual_reviews', 'acceptance_results',
                    'round_history', 'round_diff', 'checkpoint_history', 'artifacts', 'document_revision'):
            self.assertEqual(saved[key], accepted[key], key)
        receipt = saved.get('integration') or {}
        self.assertEqual(receipt.get('status'), 'APPLIED')
        self.assertEqual(receipt['kind'], 'profile_delivery')
        self.assertEqual(receipt['approval_version'], saved['approval_version'])
        self.assertEqual(receipt['artifact_sha256'], {a['path']: a['sha256'] for a in saved['artifacts']})
        self.assertFalse(saved['completion']['source_repo_modified'])
        self.assertIn('交付物', self.service.progress(saved)['next_step'])
        self.assertEqual([item['content'] for item in previews], [CHECKLIST + UPDATE, LETTER])
        self.assertEqual(previews, [updated_preview, unchanged_preview])
        self.assertEqual((workspace / checklist).read_text(encoding='utf-8'), CHECKLIST + UPDATE)
        self.assertEqual((workspace / letter).read_text(encoding='utf-8'), LETTER)

    def test_signed_delivery_can_revise_one_document_and_keep_both_saved_versions(self):
        started = self.action(self.create('focused_goal'), 'lock_goal')
        ident = started['objective_id']
        checklist, letter = [row['path'] for row in started['locked_spec']['artifacts']]
        self.write(started, checklist, CHECKLIST)
        self.write(started, letter, LETTER)
        review = self.finish(started)
        for row in review['acceptance_results']:
            review = self.sign(review, row, 'passed')
        saved = self.action(review, 'accept')
        first, second = saved['acceptance_results']
        options = {'review_id': first['id'], 'review_token': first['review_token'],
                   'comment': '保固案件號 TW-4821。' + COMMENT}
        self.assertEqual(saved['integration']['status'], 'APPLIED')
        self.assertNotIn('delivery_history', saved)
        self.assertEqual(self.sign(saved, first, 'changes_requested', COMMENT, status=409)['detail'],
                         'STATE_CONFLICT')
        self.assertEqual(self.action(saved, 'revise_saved_document', 409, **dict(options, comment=' '))['detail'],
                         'FEEDBACK_REQUIRED')
        self.assertEqual(self.action(saved, 'revise_saved_document', 409, **dict(options, review_token='0' * 64))['detail'],
                         'MANUAL_REVIEW_STALE')
        self.action(saved, 'revise_saved_document', 422, **options, scope={'additional_requests': 1})
        with self.assertRaisesRegex(ValueError, 'MANUAL_REVIEW_REQUIRES_HUMAN'):
            self.service.revise_saved_document(SESSION, ident, saved['approval_version'], **options,
                                               actor='delegated-operator')
        response = self.client.post('/action', json={'session_id': 'other', 'task_id': ident,
            'version': saved['approval_version'], 'action': 'revise_saved_document', **options})
        self.assertEqual(response.json()['detail'], 'SESSION_MISMATCH')
        self.assertEqual(len(self.launches), 1)
        workspace = self.service.task_workspace(started)
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in workspace.iterdir()}

        def send():
            response = self.client.post('/action', json={'session_id': SESSION, 'task_id': ident,
                'version': saved['approval_version'], 'action': 'revise_saved_document', **options})
            return response.status_code, response.json()

        with ThreadPoolExecutor(2) as pool:
            attempts = list(pool.map(lambda _: send(), range(2)))
        self.assertEqual(sorted(code for code, _ in attempts), [200, 409])
        running = next(body for code, body in attempts if code == 200)
        self.assertEqual(next(body for code, body in attempts if code == 409)['detail'], 'VERSION_CONFLICT')
        self.assertEqual(send(), (409, {'detail': 'VERSION_CONFLICT'}))
        self.assertEqual(len(self.launches), 2)
        self.assertEqual(running['objective_id'], ident)
        self.assertEqual(running['session_id'], SESSION)
        self.assertEqual(running['native_session'], 'session-native')
        self.assertEqual(running['status'], 'RUNNING')
        self.assertEqual(running['approval_version'], saved['approval_version'] + 1)
        self.assertIsNone(running['completion'])
        self.assertNotEqual((running.get('integration') or {}).get('status'), 'APPLIED')
        self.assertEqual(running['feedback'][-1]['text'], options['comment'])
        self.assertEqual(running['document_revision']['path'], checklist)
        self.assertEqual(running['acceptance_results'][1]['evidence'], second['evidence'])
        archived = running['delivery_history'][0]
        self.assertEqual(archived['completion'], saved['completion'])
        self.assertEqual(archived['integration'], saved['integration'])
        self.assertEqual(self.preview(saved, saved['artifacts'][0])['content'], CHECKLIST)
        self.assertEqual(self.preview(saved, saved['artifacts'][0], session='other', status=409)['detail'],
                         'SESSION_MISMATCH')
        self.assertEqual(self.preview(saved, dict(saved['artifacts'][0], sha256='0' * 64), status=409)['detail'],
                         'ARTIFACT_PREVIEW_CHANGED')
        with self.assertRaisesRegex(ValueError, 'WRITE_NOT_ALLOWED'):
            self.write(running, letter, '<p>Attempted overwrite</p>')
        self.assertEqual({p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in workspace.iterdir()}, before)
        updated = CHECKLIST + UPDATE + '- [ ] 核對保固案件號 TW-4821\n'
        self.write(running, checklist, updated)
        revised = self.finish(running)
        self.assertEqual(revised['round_changes'], [checklist])
        self.assertEqual([r['result'] for r in revised['acceptance_results']], ['pending', 'passed'])
        self.assertEqual(revised['acceptance_results'][1]['evidence'], second['evidence'])
        self.assertEqual(self.action(revised, 'accept', 409)['detail'], 'MANUAL_REVIEWS_REQUIRED')
        signed = self.sign(revised, revised['acceptance_results'][0], 'passed')
        saved_again = self.action(signed, 'accept')
        self.assertEqual(saved_again['integration']['status'], 'APPLIED')
        self.assertEqual(saved_again['integration']['approval_version'], revised['approval_version'])
        self.assertEqual(saved_again['integration']['artifact_sha256'][letter], saved['integration']['artifact_sha256'][letter])
        self.assertEqual((workspace / letter).stat().st_mtime_ns, before[letter][1])

        script = """import json, sys
from test_core import load_core
service = load_core()(sys.argv[1])
card = service.snapshot(sys.argv[2], sys.argv[3])
old = card['delivery_history'][0]
versions = [(row['approval_version'], row['completion']['artifacts']) for row in (old, card)]
previews = [[service.open_artifact(sys.argv[2], sys.argv[3], version, a['path'], a['sha256'])['content']
             for a in artifacts] for version, artifacts in versions]
print(json.dumps([old, card['integration'], previews]))
"""
        self.assertEqual(json.loads(subprocess.check_output(
            [sys.executable, '-B', '-c', script, str(self.root), SESSION, ident],
            cwd=Path(__file__).resolve().parent, text=True, timeout=10)),
            [archived, saved_again['integration'], [[CHECKLIST, LETTER], [updated, LETTER]]])

    def test_targeted_attempt_requires_a_current_return_and_cannot_launch_twice(self):
        started = self.action(self.create('focused_goal'), 'lock_goal')
        checklist, letter = [row['path'] for row in started['locked_spec']['artifacts']]
        self.write(started, letter, LETTER)
        reviewed = self.finish(started)
        target = reviewed['acceptance_results'][0]
        self.assertFalse(reviewed['artifacts'][0]['available'])
        self.assertEqual(self.action(reviewed, 'revise', 409, feedback=COMMENT)['detail'],
                         'GENERAL_GOAL_MANUAL_REVISION_REQUIRED')
        options = {'review_id': target['id'], 'review_token': target['review_token']}
        self.assertEqual(self.action(reviewed, 'revise_manual', 409, **options)['detail'],
                         'MANUAL_REVISION_NOT_REQUESTED')
        self.assertEqual(self.sign(reviewed, target, 'changes_requested', status=409)['detail'],
                         'FEEDBACK_REQUIRED')
        requested = self.sign(reviewed, target, 'changes_requested', COMMENT)
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.action(requested, 'revise_manual', 409, **options)['detail'], 'MANUAL_REVIEW_STALE')
        target = requested['acceptance_results'][0]

        def attempt(session):
            try:
                return self.service.revise_manual(session, requested['objective_id'], requested['approval_version'],
                                                  target['id'], target['review_token'])
            except ValueError as error:
                return str(error)

        self.assertEqual(attempt('other-session'), 'SESSION_MISMATCH')
        with ThreadPoolExecutor(2) as pool:
            attempts = list(pool.map(attempt, [SESSION, SESSION]))
        self.assertIn('VERSION_CONFLICT', attempts)
        retried = next(row for row in attempts if isinstance(row, dict))
        self.assertEqual(len(self.launches), 2)
        self.assertEqual(self.service.tool(retried['objective_id'], retried['approval_version'],
                                           {'action': 'read', 'path': letter})['content'], LETTER)
        self.write(retried, checklist, CHECKLIST)
        revised = self.finish(retried)
        self.assertEqual(self.preview(revised, revised['artifacts'][0])['round_diff'], revised['round_diff'])
        self.assertEqual([row['result'] for row in revised['acceptance_results']], ['pending', 'pending'])

    def test_locked_sibling_bytes_cannot_be_promoted_by_settlement(self):
        started = self.action(self.create('focused_goal'), 'lock_goal')
        checklist, letter = [row['path'] for row in started['locked_spec']['artifacts']]
        self.write(started, checklist, CHECKLIST)
        self.write(started, letter, LETTER)
        reviewed = self.finish(started)
        signed = self.sign(reviewed, reviewed['acceptance_results'][1], 'passed')
        returned = self.sign(signed, signed['acceptance_results'][0], 'changes_requested', COMMENT)
        target = returned['acceptance_results'][0]
        running = self.action(returned, 'revise_manual', review_id=target['id'], review_token=target['review_token'])
        (Path(running['candidate_directory']) / letter).write_text('<p>altered outside tool</p>', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'DOCUMENT_REVISION_SCOPE_CHANGED'):
            self.finish(running)
        self.assertEqual(self.action(running, 'accept', 409)['detail'], 'STATE_CONFLICT')

    def test_legacy_sibling_receipt_survives_two_rounds_until_its_criterion_changes(self):
        started = self.action(self.create('focused_goal'), 'lock_goal')
        checklist, letter = [row['path'] for row in started['locked_spec']['artifacts']]
        self.write(started, checklist, CHECKLIST)
        self.write(started, letter, LETTER)
        reviewed = self.finish(started)
        signed = self.sign(reviewed, reviewed['acceptance_results'][1], 'passed')
        def legacy(task):
            del task['manual_reviews'][0]['criterion_fingerprint']
        signed = self.service.public(self.service.store.update(signed['objective_id'], legacy))
        initial = signed['acceptance_results'][1]['evidence']
        for content in (CHECKLIST + UPDATE, CHECKLIST + UPDATE + '- [ ] 保存客服回覆\n'):
            returned = self.sign(signed, signed['acceptance_results'][0], 'changes_requested', COMMENT)
            target = returned['acceptance_results'][0]
            running = self.action(returned, 'revise_manual', review_id=target['id'], review_token=target['review_token'])
            self.write(running, checklist, content)
            signed = self.finish(running)
            self.assertEqual(signed['acceptance_results'][1]['evidence'], initial)
            self.assertEqual(signed['acceptance_results'][1]['carried_from_version'], started['approval_version'])
            self.assertEqual(signed['artifacts'][1]['carried_from_version'], started['approval_version'])
        # Emulate a migrated spec with a revised criterion to verify the binding
        # itself fails closed even while the saved preview hash matches.
        updated = self.service.store.update(signed['objective_id'], lambda task:
            task['locked_spec']['acceptance'][1].update(expected='亦列出各寄件選項的費用。'))
        card = self.service.public(updated)
        self.assertEqual(card['artifacts'][1]['sha256'], initial['artifact_sha256'][letter])
        self.assertEqual(card['acceptance_results'][1]['result'], 'pending')
        self.assertIsNone(card['acceptance_results'][1]['evidence'])
        self.assertEqual(self.sign(card, signed['acceptance_results'][1], 'passed', status=409)['detail'],
                         'MANUAL_REVIEW_STALE')

    def test_failed_targeted_revision_can_only_resume_the_same_document(self):
        started = self.action(self.create('focused_goal'), 'lock_goal')
        checklist, letter = [row['path'] for row in started['locked_spec']['artifacts']]
        self.write(started, checklist, CHECKLIST)
        self.write(started, letter, LETTER)
        reviewed = self.finish(started)
        signed = self.sign(reviewed, reviewed['acceptance_results'][1], 'passed')
        returned = self.sign(signed, signed['acceptance_results'][0], 'changes_requested', COMMENT)
        target = returned['acceptance_results'][0]
        running = self.action(returned, 'revise_manual', review_id=target['id'], review_token=target['review_token'])
        failed = self.service.public(self.service.settle(running['objective_id'], running['approval_version'],
            native_session='session-native', text='Provider rejected', success=False, code='PROVIDER_REFUSED_429'))
        self.assertEqual(failed['status'], 'FAILED')
        self.assertEqual(len(self.launches), 2)
        retry = self.action(failed, 'revise', feedback=COMMENT)
        self.assertEqual(retry['document_revision'], running['document_revision'])
        self.assertEqual(retry['native_session'], reviewed['native_session'])
        with self.assertRaisesRegex(ValueError, 'WRITE_NOT_ALLOWED'):
            self.write(retry, letter, '<p>Retry attempted to regenerate another document</p>')
        self.assertEqual(self.preview(retry, retry['artifacts'][0])['content'], LETTER)
        self.assertEqual(retry['acceptance_results'][1]['evidence'], signed['acceptance_results'][1]['evidence'])

    def test_cancelled_targeted_revision_cannot_launch_from_old_decision(self):
        started = self.action(self.create('focused_goal'), 'lock_goal')
        checklist = started['locked_spec']['artifacts'][0]['path']
        self.write(started, checklist, CHECKLIST)
        reviewed = self.finish(started)
        returned = self.sign(reviewed, reviewed['acceptance_results'][0], 'changes_requested', COMMENT)
        target = returned['acceptance_results'][0]
        options = {'review_id': target['id'], 'review_token': target['review_token']}
        running = self.action(returned, 'revise_manual', **options)
        self.action(running, 'cancel')
        self.service.terminated(running['objective_id'], running['approval_version'], confirmed=True)
        self.assertEqual(self.action(running, 'revise_manual', 409, **options)['detail'], 'STATE_CONFLICT')
        self.assertEqual(self.action(running, 'revise', 409, feedback=COMMENT)['detail'], 'STATE_CONFLICT')
        self.assertEqual(len(self.launches), 2)

    def test_general_workspace_blocks_traversal_links_executable_content_and_commands(self):
        draft = self.create('focused_goal')
        for path in ('../outside.md', '/tmp/outside.md', 'draft.py', 'outside.txt', 'photos.png'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.service.propose('unrelated', None, {
                    **ROUTE, 'workspace_mode': 'general', 'mode': 'focused_goal', 'objective': '測試',
                    'spec': {'artifacts': [{'path': path, 'label': '交付物'}]},
                })
        with self.assertRaisesRegex(ValueError, 'INVALID_TASK_ID'):
            self.service.candidate('../other', workspace_mode='general')

        running = self.action(draft, 'lock_goal')
        first, second = [row['path'] for row in draft['spec']['artifacts']]
        with self.assertRaisesRegex(ValueError, 'WRITE_NOT_ALLOWED'):
            self.write(running, '../escape.md', 'forbidden')
        with self.assertRaisesRegex(ValueError, 'GENERAL_GOAL_HAS_NO_SOURCE_REPO'):
            self.service.request_check(running['objective_id'], running['approval_version'], 'test')
        for content in ('<script>bad()</script>', '<p onclick="bad()">內容</p>', '<img src="https://invalid.test/x">',
                        '<svg><title>bad</title></svg>', '<a href="https://invalid.test">連結</a>',
                        '<style>p{background:url(https://invalid.test/x)}</style>', '<meta http-equiv="refresh">'):
            with self.subTest(content=content), self.assertRaisesRegex(ValueError, 'GENERAL_GOAL_UNSAFE_HTML'):
                self.write(running, second, content)
        self.write(running, second, LETTER)
        folder = Path(running['candidate_directory'])
        outside = self.root / 'outside.md'
        outside.write_text('unchanged', encoding='utf-8')
        (folder / first).symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'SYMLINK_REJECTED'):
            self.write(running, first, 'forbidden')
        self.assertEqual(outside.read_text(encoding='utf-8'), 'unchanged')
        (folder / first).unlink()
        os.link(outside, folder / first)
        with self.assertRaisesRegex(ValueError, 'REGULAR_SINGLE_LINK_FILE_REQUIRED'):
            self.write(running, first, 'forbidden')
        self.assertEqual(outside.read_text(encoding='utf-8'), 'unchanged')
        self.assertEqual((folder / second).read_text(encoding='utf-8'), LETTER)

    def test_general_scope_rejects_project_commands_and_preexisting_workspace_symlinks(self):
        for scope in ({'allowed_paths': ['project.md']}, {'read_paths': ['private.md']},
                      {'allowed_commands': [{'id': 'check', 'argv': ['python3', 'check.py']}]}):
            with self.subTest(scope=scope), self.assertRaisesRegex(ValueError, 'GENERAL_GOAL_DOCUMENTS_ONLY'):
                self.service.propose(SESSION, None, {
                    **ROUTE, 'workspace_mode': 'general', 'mode': 'focused_goal', 'objective': '測試', **scope,
                    'spec': {'artifacts': [{'path': 'checklist.md', 'label': '交付物'}]},
                })
        draft = self.create('focused_goal')
        outside = self.root / 'outside'
        outside.mkdir()
        (self.root / 'workspaces').symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.action(draft, 'lock_goal', 409)['detail'], 'SYMLINK_REJECTED')
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(self.launches, [])
        self.assertEqual(self.service.snapshot(SESSION, draft['objective_id'])['status'], 'FAILED')

    @unittest.skipUnless(os.getenv('WISP_OFFLINE_INTEGRATION') == '1', 'explicit offline SDK integration opt-in')
    def test_real_sdk_produces_documents_and_reuses_session_for_manual_revision(self):
        from test_integration import RUNTIME
        from wisp.smoke import response
        from wisp_test_core.executor import run_task

        calls = []
        draft = self.create('focused_goal')
        ident = draft['objective_id']
        checklist, letter = [row['path'] for row in draft['spec']['artifacts']]

        def work(card, planned, prompt):
            steps = iter(planned)

            def transport(data, _timeout):
                self.assertEqual(data['url'], 'https://wisp.invalid/v1/responses')
                wire = json.dumps(data['body'], ensure_ascii=False)
                if not calls or len(calls) == 3:
                    self.assertIn(draft['objective'], wire)
                    self.assertIn(prompt, wire)
                    schema = next(tool['parameters'] for tool in data['body']['tools'] if tool['name'] == 'wisp_workspace')
                    self.assertNotIn('check', schema['properties']['action']['enum'])
                if len(calls) == 3:
                    self.assertIn('Revise only the returned document', wire)
                    self.assertIn('locked and read-only', wire)
                    prompt_text = next(block['text'] for entry in reversed(data['body']['input'])
                                       if entry.get('role') == 'user' for block in entry['content']
                                       if 'Revise only the returned document' in block.get('text', ''))
                    brief = json.loads(prompt_text.splitlines()[-1])
                    self.assertEqual(brief['allowed_paths'], [checklist])
                    self.assertEqual([item['path'] for item in brief['artifacts']], [checklist])
                calls.append(wire)
                return response(len(calls), next(steps))

            run_task(self.service, ident, card['approval_version'], RUNTIME, transport)
            reviewed = self.service.snapshot(SESSION, ident)
            self.assertEqual(reviewed['status'], 'REVIEW', reviewed['events'])
            return reviewed

        started = self.action(draft, 'lock_goal')
        initial = work(started, [{'action': 'edit', 'path': checklist, 'content': CHECKLIST},
                                {'action': 'edit', 'path': letter, 'content': LETTER}, None],
                       'Each deliverable is reviewed by the user.')
        self.assertEqual(self.preview(initial, initial['artifacts'][0])['content'], CHECKLIST)
        self.assertEqual(self.preview(initial, initial['artifacts'][1])['content'], LETTER)
        self.assertTrue(initial['native_session'])
        signed = self.sign(initial, initial['acceptance_results'][1], 'passed')
        original = signed['acceptance_results'][1]['evidence']
        requested = self.sign(signed, signed['acceptance_results'][0], 'changes_requested', COMMENT)
        first = requested['acceptance_results'][0]
        started = self.action(requested, 'revise_manual', review_id=first['id'], review_token=first['review_token'])
        revised = work(started, [{'action': 'replace', 'path': checklist, 'old_text': CHECKLIST,
                                 'new_text': CHECKLIST + UPDATE}, None], COMMENT)
        self.assertEqual(revised['native_session'], initial['native_session'])
        self.assertEqual(revised['round_changes'], [checklist])
        self.assertEqual([row['result'] for row in revised['acceptance_results']], ['pending', 'passed'])
        self.assertEqual(revised['acceptance_results'][1]['evidence'], original)
        self.assertEqual(self.preview(revised, revised['artifacts'][0])['content'], CHECKLIST + UPDATE)
        self.assertEqual(self.preview(revised, revised['artifacts'][1])['content'], LETTER)
        self.assertEqual(revised['requests_used'], len(calls))
        self.assertEqual(len(calls), 5)

    def test_chat_tool_proposes_and_edits_general_goal_without_requesting_a_repo(self):
        import wisp_test_core as core
        path = '清單.md'
        arguments = {
            'workspace_mode': 'general', 'mode': 'focused_goal', 'objective': '測試',
            'spec': {'fields': {'boundary': '做清單', 'scope': '保固', 'approach': '可勾選'},
                     'artifacts': [{'path': path, 'label': '清單'}],
                     'acceptance': [{'type': 'manual_review', 'id': 'list', 'steps': '讀清單',
                                     'expected': '有步驟', 'artifact_paths': [path]}]},
        }
        with (patch.object(core, 'get_service', return_value=self.service),
              patch.object(core, 'current_session', return_value=SESSION),
              patch.object(core, 'current_project', side_effect=AssertionError('no repo should be requested')),
              patch.object(core, 'current_development_route', return_value=('hermes-openai-codex', 'gpt-6.2-sol', 'high'))):
            proposed = json.loads(core.propose(arguments))
            self.assertIn('task', proposed, proposed)
            draft = proposed['task']
            self.assertIn(draft['objective_id'], proposed['card'])
            self.assertTrue(draft['spec_ready'])
            edited = json.loads(core.propose({'objective': '調整目標', 'objective_id': draft['objective_id'],
                                            'version': draft['approval_version']}))
            self.assertIn('task', edited, edited)
        self.assertEqual(edited['task']['objective'], '調整目標')
        self.assertEqual(edited['task']['workspace_mode'], 'general')
        self.assertEqual(edited['task']['allowed_paths'], [path])
        self.assertEqual(edited['task']['spec']['fields']['scope'], '保固')
        self.assertEqual(self.launches, [])

    def test_chat_delivery_manifest_supplies_the_same_scope_as_the_form_and_can_start(self):
        import wisp_test_core as core
        form = self.service.propose_general('comparison', 'focused_goal', DRAFT['objective'],
                                            DRAFT['deliverables'], **ROUTE)
        spec = {**form['spec'], 'fields': {'boundary': '只準備文件', 'approach': '金額先留待填'}}
        with (patch.object(core, 'get_service', return_value=self.service),
              patch.object(core, 'current_session', return_value=SESSION),
              patch.object(core, 'current_project', side_effect=AssertionError('daily is repo-free')),
              patch.object(core, 'current_development_route', return_value=('hermes-openai-codex', 'gpt-6.2-sol', 'high'))):
            result = json.loads(core.propose({'mode': 'focused_goal', 'objective': DRAFT['objective'], 'spec': spec}))
        self.assertIn('task', result, result)
        draft = result['task']
        self.assertTrue(draft['spec_ready'])
        self.assertEqual(draft['spec']['fields']['scope'], form['spec']['fields']['scope'])
        self.assertIsNone(draft['repo'])
        self.assertEqual(self.launches, [])
        started = self.action(draft, 'lock_goal')
        self.assertEqual(started['status'], 'RUNNING')
        self.assertEqual(started['locked_spec']['fields']['scope'], draft['spec']['fields']['scope'])
        self.assertEqual(len(self.launches), 1)

    def test_existing_chat_draft_can_reopen_and_lock_without_reentering_scope(self):
        draft = self.create('focused_goal')
        ident, version = draft['objective_id'], draft['approval_version']
        self.service.store.update(ident, lambda row: row['spec']['fields'].pop('scope'))
        reopened = load_core()(self.root, launch=self.launches.append)
        card = reopened.snapshot(SESSION)[0]
        self.assertTrue(card['spec_ready'])
        self.assertEqual((card['objective_id'], card['approval_version']), (ident, version))
        self.assertEqual(card['spec']['fields']['scope'], draft['spec']['fields']['scope'])
        self.assertEqual(reopened.lock_goal(SESSION, ident, version)['locked_spec'], card['spec'])

    def test_pending_information_is_a_proposal_and_does_not_replace_manual_acceptance(self):
        draft = self.create('focused_goal')
        ident = draft['objective_id']
        spec = {**draft['spec'], 'pending_inputs': ['金額待補，先提供可填寫的比較表。']}
        updated = self.service.edit_draft(SESSION, None, ident, 1, {'spec': spec})
        self.assertEqual(updated['spec']['pending_inputs'], spec['pending_inputs'])
        incomplete = self.service.edit_draft(SESSION, None, ident, 2,
                            {'spec': {**spec, 'acceptance': spec['acceptance'][:1]}})
        self.assertFalse(incomplete['spec_ready'])
        self.action(incomplete, 'lock_goal', status=409)
        self.assertEqual(self.launches, [])

    def test_daily_draft_needs_one_independent_decision_for_each_document(self):
        draft = self.create('focused_goal')
        spec = draft['spec']
        reviews = spec['acceptance']
        for paths in ([reviews[0]['artifact_paths'][0]], [row['artifact_paths'][0] for row in reviews]):
            with self.subTest(paths=paths):
                extra = {**reviews[0], 'id': 'extra', 'artifact_paths': paths}
                draft = self.service.edit_draft(SESSION, None, draft['objective_id'], draft['approval_version'],
                                                {'spec': {**spec, 'acceptance': [*reviews, extra]}})
                self.assertFalse(draft['spec_ready'])
                self.action(draft, 'lock_goal', status=409)
        self.assertEqual(self.launches, [])


if __name__ == '__main__':
    unittest.main()
