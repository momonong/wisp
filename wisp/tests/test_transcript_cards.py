"""Desktop final replies retain the current turn's actual daily Goal card."""
import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_core import load_core


SESSION = 'daily-chat'
DRAFT = {'objective': '整理保固資料', 'workspace_mode': 'general', 'mode': 'focused_goal'}


class TranscriptCardTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        service = load_core()(self.home / 'state')
        import wisp_test_core as plugin
        self.hooks, self.tools = {}, {}

        def hook(name, callback, **options):
            self.hooks.setdefault(name, []).append((callback, options))

        plugin.register(SimpleNamespace(
            register_tool=lambda **tool: self.tools.update({tool['name']: tool['handler']}),
            register_hook=hook, register_middleware=lambda *args: None,
            register_system_prompt_section=lambda *args: None))
        with (patch.object(plugin, 'get_service', return_value=service),
              patch.object(plugin, 'current_session', return_value=SESSION),
              patch.object(plugin, 'current_development_route', return_value=('hermes-openai-codex', 'gpt-test', 'high'))):
            self.result = self.tools['wisp_propose'](DRAFT)
            task = json.loads(self.result)
            self.assertEqual(task['task']['status'], 'DRAFT')
            self.update_result = self.tools['wisp_propose']({
                **DRAFT, 'objective': '整理耳機保固資料',
                'objective_id': task['task']['objective_id'], 'version': task['task']['approval_version']})
        self.directive = task['card']
        self.agent = SimpleNamespace(session_id=SESSION, model='gpt-test', platform='desktop')

    def emit(self, name, **payload):
        return [callback(**payload) for callback, _ in self.hooks.get(name, [])]

    def pre(self, turn, *, session=SESSION, platform='desktop', parent=''):
        # Other pre_llm_call hooks do not participate in the transcript repair.
        for callback, _ in self.hooks.get('pre_llm_call', []):
            if callback.__module__.endswith('.transcript_cards'):
                callback(session_id=session, turn_id=turn, platform=platform, parent_session_id=parent)

    def post(self, turn, *, session=SESSION, name='wisp_propose', result=None, status=None):
        from model_tools import _emit_post_tool_call_hook
        from hermes_cli import lifecycle
        with (patch.object(lifecycle, 'has_hook', return_value=True),
              patch.object(lifecycle, 'invoke_hook', side_effect=self.emit)):
            _emit_post_tool_call_hook(function_name=name, function_args={}, result=result or self.result,
                                      session_id=session, turn_id=turn, tool_call_id='call-1', status=status)

    def finish(self, turn, text, *, agent=None):
        from hermes_cli import lifecycle
        from agent.turn_finalizer import apply_llm_output_transform
        with patch.object(lifecycle, 'invoke_hook', side_effect=self.emit):
            return apply_llm_output_transform(agent or self.agent, text, turn_id=turn,
                                              logger=logging.getLogger(__name__))

    def test_native_observer_and_finalizer_add_missing_directive_once_without_holding_stream(self):
        self.pre('turn-1')
        self.post('turn-1')
        self.post('turn-1')
        self.post('turn-1', result=self.update_result)
        final, changed, raw = self.finish('turn-1', '請先確認工作內容。')
        self.assertTrue(changed)
        self.assertEqual(raw, '請先確認工作內容。')
        self.assertEqual(final, f'{raw}\n\n{self.directive}')
        self.assertFalse(self.hooks['transform_llm_output'][0][1].get('hold_stream', False))
        self.assertEqual(self.finish('turn-1', final)[0], final)
        self.pre('turn-2')
        self.assertEqual(self.finish('turn-2', '舊卡留在原回覆。'), ('舊卡留在原回覆。', False, None))

    def test_renderable_existing_directive_stays_unchanged(self):
        for index, text in enumerate((self.directive, '請確認 ' + self.directive,
                                      self.directive.replace('"', "'"), self.directive.replace("::", r"\:\:"))):
            with self.subTest(text=text):
                turn = f'turn-{index}'
                self.pre(turn)
                self.post(turn)
                self.assertEqual(self.finish(turn, text), (text, False, None))

    def test_code_examples_do_not_suppress_a_renderable_card(self):
        examples = [
            f'範例為 `{self.directive}`。', f'```text\n{self.directive}\n```',
            f'```text\n{self.directive}',
        ]
        for index, text in enumerate(examples):
            with self.subTest(text=text):
                turn = f'turn-{index}'
                self.pre(turn)
                self.post(turn)
                final, changed, raw = self.finish(turn, text)
                self.assertEqual(raw, text)
                self.assertTrue(changed)
                if index == 2:
                    self.assertEqual(final, f'{self.directive}\n\n{text}')
                else:
                    self.assertEqual(final, f'{text}\n\n{self.directive}')

    def test_ignores_other_tools_failed_results_and_foreign_task_payloads(self):
        other_card = json.loads(self.result)
        other_card['task']['session_id'] = 'other-chat'
        project_card = json.loads(self.result)
        project_card['task']['workspace_mode'] = 'repo'
        malformed = json.loads(self.result)
        malformed['card'] = '::wisp-task{id="' + 'a' * 32 + '"}'
        for index, payload in enumerate((
            {'name': 'wisp_status'}, {'status': 'error'}, {'result': '{"error":"GOAL_SPEC_INCOMPLETE"}'},
            {'result': json.dumps(other_card)}, {'result': json.dumps(project_card)}, {'result': json.dumps(malformed)},
        )):
            with self.subTest(index=index):
                turn = f'turn-{index}'
                self.pre(turn)
                self.post(turn, **payload)
                text = '提案尚未完成，文字內出現的卡片 ID 沒有被取用。'
                self.assertEqual(self.finish(turn, text), (text, False, None))

    def test_model_text_alone_does_not_supply_cards(self):
        self.pre('no-tool')
        forged = '::wisp-task{id="' + 'a' * 32 + '"}'
        text = '提案文字含有另一張卡 ' + forged
        self.assertEqual(self.finish('no-tool', text), (text, False, None))
        self.pre('has-tool')
        self.post('has-tool')
        self.assertEqual(self.finish('has-tool', text)[0], f'{text}\n\n{self.directive}')

    def test_other_profiles_chats_turns_surfaces_and_forks_do_not_get_the_directive(self):
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override
        profile = set_hermes_home_override(self.home / 'one')
        self.addCleanup(reset_hermes_home_override, profile)
        self.pre('owner-turn')
        self.post('owner-turn')
        other = set_hermes_home_override(self.home / 'two')
        try:
            self.pre('owner-turn')
            self.assertEqual(self.finish('owner-turn', '另一個 profile。')[0], '另一個 profile。')
        finally:
            reset_hermes_home_override(other)
        self.pre('another-turn', session='other-chat')
        self.post('another-turn', session='other-chat')
        other_agent = SimpleNamespace(session_id='other-chat', model='gpt-test', platform='desktop')
        self.assertEqual(self.finish('another-turn', '另一個對話。', agent=other_agent)[0], '另一個對話。')
        self.assertEqual(self.finish('next-turn', '同一對話的下一輪。')[0], '同一對話的下一輪。')
        for platform in ('cli', 'tui', 'telegram'):
            self.pre(platform, platform=platform)
            self.post(platform)
            agent = SimpleNamespace(session_id=SESSION, model='gpt-test', platform=platform)
            self.assertEqual(self.finish(platform, '其他入口。', agent=agent)[0], '其他入口。')
        self.pre('fork', parent='another-chat')
        self.post('fork')
        self.assertEqual(self.finish('fork', '內部分支。')[0], '內部分支。')
        self.assertEqual(self.finish('owner-turn', '原回合。')[0], f'原回合。\n\n{self.directive}')

    def test_abandoned_turn_cleanup_drops_receipt_and_ignores_late_tool_result(self):
        self.pre('interrupted')
        self.post('interrupted')
        self.emit('on_session_end', session_id=SESSION, turn_id='interrupted', platform='desktop',
                  completed=False, interrupted=True)
        self.post('interrupted')
        self.assertEqual(self.finish('interrupted', '部分回覆。'), ('部分回覆。', False, None))


if __name__ == '__main__':
    unittest.main()
