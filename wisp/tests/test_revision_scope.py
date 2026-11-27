import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_core import load_core


class RevisionScopeTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.repo = Path(root.name)
        self.write('src/cart.mjs', 'export function cartSubtotal() { return 1; }\n')
        self.write('test/cart.test.mjs', 'import {cartSubtotal} from "../src/cart.mjs";\n')
        self.write('src/tax_service.mjs', 'export function taxRounding() { return 0; }\n')
        self.write('test/tax_service.test.mjs', 'import {taxRounding} from "../src/tax_service.mjs";\n')
        self.task = {'repo': str(self.repo), 'read_paths': ['test/cart.test.mjs'],
            'allowed_paths': ['src/cart.mjs'], 'limits': {'max_requests': 8, 'max_seconds': 600},
            'allowed_commands': [{'id': 'cart', 'argv': ['node', '--test', 'test/cart.test.mjs']}]}
        load_core()

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def test_project_lookup_finds_matching_source_and_test_without_paths(self):
        from wisp_test_core.revision_scope import discover
        result = discover(self.repo, 'The cart subtotal is always one')
        self.assertEqual(result['source_paths'][0], 'src/cart.mjs')
        self.assertEqual(result['test_paths'][0], 'test/cart.test.mjs')
        self.assertIn(['node', '--test', 'test/cart.test.mjs'], [c['argv'] for c in result['allowed_commands']])

    def test_project_lookup_never_reads_links_hidden_vendor_or_sensitive_paths(self):
        from wisp_test_core import revision_scope
        for path in ('.profile/noise.py', 'vendor/noise.py', 'src/auth.json', 'src/noise.pem'):
            self.write(path, 'searchOnlyThisMarker\n')
        self.repo.joinpath('src/alias.py').symlink_to(self.repo / 'vendor/noise.py')
        self.repo.joinpath('symlink-dir').symlink_to(self.repo / 'vendor')
        with patch.object(revision_scope.ws, 'read', wraps=revision_scope.ws.read) as read:
            self.assertEqual(revision_scope.discover(self.repo, 'searchOnlyThisMarker')['source_paths'], [])
            forbidden = ('.profile', 'vendor', 'src/auth.json', '.pem', 'alias.py', 'symlink-dir')
            self.assertFalse(any(any(value in call.args[1] for value in forbidden) for call in read.call_args_list))

    def test_in_scope_prose_produces_no_expansion(self):
        from wisp_test_core.revision_scope import assess
        for text in ('Fix the cart subtotal again', 'Use three instead', 'Keep src/cart.mjs and run `node --test test/cart.test.mjs`.'):
            with self.subTest(text=text):
                self.assertEqual(assess(self.task, text), {'read_paths': [], 'allowed_paths': [],
                    'allowed_commands': [], 'additional_requests': 0, 'reason': ''})

    def test_weak_outside_filename_match_does_not_override_in_scope_source_evidence(self):
        from wisp_test_core.revision_scope import assess
        self.write('src/cart.mjs', '// Keep the save button visible.\nexport const total = 1;\n')
        self.write('scripts/button.mjs', '// Unrelated email button.\n')
        result = assess(self.task, 'Fix the save button visibility in the cart')
        self.assertFalse(result['read_paths'] or result['allowed_paths'])
        result = assess(self.task, 'Fix the save button visibility')
        self.assertFalse(result['read_paths'] or result['allowed_paths'])

    def test_ambiguous_new_named_layer_requires_clarification_when_unresolved(self):
        from wisp_test_core.revision_scope import assess
        self.write('services/eu/fulfillment.mjs', 'export const active = true;\n')
        self.write('services/us/fulfillment.mjs', 'export const active = true;\n')
        for feedback in ('Fix the fulfillment service', 'Update the inventory module'):
            with self.subTest(feedback=feedback), self.assertRaisesRegex(ValueError, 'REVISION_SCOPE_CLARIFICATION_REQUIRED'):
                assess(self.task, feedback)

    def test_explicit_in_scope_path_does_not_hide_an_implicit_cli_expansion(self):
        from wisp_test_core.revision_scope import assess
        self.write('src/add.mjs', 'export function add(a,b) { return a + b; }\n')
        self.write('cli.mjs', 'import {add} from "./src/add.mjs";\nconsole.log(add(1, 2));\n')
        task = {**self.task, 'allowed_paths': ['src/add.mjs']}
        for feedback in ('Fix `src/add.mjs` and update the CLI module.',
                         '修正 `src/add.mjs`，並更新 CLI 模組。'):
            with self.subTest(feedback=feedback):
                self.assertEqual(assess(task, feedback)['allowed_paths'], ['cli.mjs'])

    def test_each_coordinated_module_is_evaluated_even_when_one_is_explicit_or_clear(self):
        from wisp_test_core.revision_scope import assess
        self.write('cli.mjs', 'export const cli = true;\n')
        for feedback in ('Fix `src/cart.mjs` and update the CLI and inventory modules.',
                         'Fix the tax service, then adjust the inventory module.',
                         '修改 `src/cart.mjs` 並更新 CLI 模組，以及庫存模組。',
                         '修改 `src/cart.mjs`，另外也要更新庫存服務層。'):
            with self.subTest(feedback=feedback), self.assertRaisesRegex(ValueError, 'REVISION_SCOPE_CLARIFICATION_REQUIRED'):
                assess(self.task, feedback)

    def test_existing_checks_and_limits_do_not_mask_a_separate_unknown_request(self):
        from wisp_test_core.revision_scope import assess
        for feedback in ('Fix `src/cart.mjs` and run the inventory tests.',
                         'Run the cart and inventory tests.',
                         'Run `node --test test/cart.test.mjs` and run the extra inventory tests.',
                         'Add 5 model requests and then raise the request budget more.',
                         'Please add two more model requests.',
                         '請增加兩次模型請求。',
                         '修正 `src/cart.mjs` 並跑另一支庫存測試。',
                         '增加 4 次模型請求，另外補充一些請求額度。'):
            with self.subTest(feedback=feedback), self.assertRaisesRegex(ValueError, 'REVISION_SCOPE_CLARIFICATION_REQUIRED'):
                assess(self.task, feedback)

    def test_shared_test_noun_applies_to_each_coordinated_test_target(self):
        from wisp_test_core.revision_scope import assess
        self.write('test/inventory.test.mjs', 'console.log("inventory test");\n')
        result = assess(self.task, 'Run the tax and inventory tests.')
        self.assertEqual([cmd['argv'] for cmd in result['allowed_commands']], [
            ['node', '--test', 'test/tax_service.test.mjs'], ['node', '--test', 'test/inventory.test.mjs']])

    def test_ordinary_request_to_rerun_current_tests_stays_within_scope(self):
        from wisp_test_core.revision_scope import assess
        for feedback in ('Fix the cart, then rerun the previous tests.', '修正購物車並重跑原本的測試。'):
            with self.subTest(feedback=feedback):
                self.assertEqual(assess(self.task, feedback)['allowed_commands'], [])

    def test_unscoped_npm_alias_does_not_propose_a_command_that_can_run_zero_tests(self):
        from wisp_test_core.revision_scope import assess
        self.write('package.json', '{"scripts":{"test":"node --test"}}')
        with self.assertRaisesRegex(ValueError, 'REVISION_SCOPE_CLARIFICATION_REQUIRED'):
            assess(self.task, 'Run `npm test` to verify tax rounding.')

    def test_npm_alias_preserves_exact_argv_and_adds_manifest_and_literal_test_input(self):
        from wisp_test_core.revision_scope import assess
        self.write('package.json', json.dumps({'scripts': {
            'test': 'node --test', 'test:tax': 'node --test test/tax_service.test.mjs'}}))
        for argv in (['npm', 'run', 'test:tax'], ['npm', 'test', '--', 'test/tax_service.test.mjs']):
            with self.subTest(argv=argv):
                feedback = 'Run `' + ' '.join(argv) + '` to verify tax rounding.'
                result = assess(self.task, feedback)
                self.assertEqual(result['read_paths'], ['package.json', 'test/tax_service.test.mjs'])
                self.assertEqual([command['argv'] for command in result['allowed_commands']], [argv])

    def test_npm_alias_rejects_compound_shell_unknown_hooks_and_missing_test_inputs(self):
        from wisp_test_core.revision_scope import assess
        for scripts in ({'test:tax': 'node --test test/tax_service.test.mjs && echo done'},
                        {'test:tax': 'node --test $(printf test/tax_service.test.mjs)'},
                        {'test:tax': 'node --test test/*.test.mjs'},
                        {'test:tax': 'node --test test/missing.test.mjs'},
                        {'test:tax': 'node --test test/tax_service.test.mjs', 'pretest:tax': 'node prepare.js'}):
            self.write('package.json', json.dumps({'scripts': scripts}))
            with self.subTest(scripts=scripts), self.assertRaisesRegex(ValueError, 'REVISION_SCOPE_CLARIFICATION_REQUIRED'):
                assess(self.task, 'Run `npm run test:tax`.')

    def test_npm_alias_uses_readonly_manifest_baseline_and_rejects_new_write_permission(self):
        from wisp_test_core.revision_scope import assess
        manifest = json.dumps({'scripts': {'test:tax': 'node --test test/tax_service.test.mjs'}})
        self.write('package.json', json.dumps({'scripts': {'test:tax': 'node --test'}}))
        task = {**self.task, 'read_paths': self.task['read_paths'] + ['package.json'],
                'baseline': {'package.json': manifest}}
        result = assess(task, 'Run `npm run test:tax`.')
        self.assertEqual(result['read_paths'], ['test/tax_service.test.mjs'])
        for feedback, scope in (('Run `npm run test:tax`.', {'allowed_paths': ['package.json']}),
                                ('Edit `package.json` and run `npm run test:tax`.', None)):
            with self.subTest(feedback=feedback, scope=scope), self.assertRaisesRegex(ValueError, 'REVISION_SCOPE_CLARIFICATION_REQUIRED'):
                assess(task, feedback, scope)

    def test_named_related_component_and_tests_propose_a_small_delta(self):
        from wisp_test_core.revision_scope import assess
        result = assess(self.task, 'In the tax service, fix tax rounding. Run the tax tests and allow 5 additional requests.')
        self.assertEqual(result['allowed_paths'], ['src/tax_service.mjs'])
        self.assertEqual(result['read_paths'], ['test/tax_service.test.mjs'])
        self.assertEqual([c['argv'] for c in result['allowed_commands']], [['node', '--test', 'test/tax_service.test.mjs']])
        self.assertEqual(result['additional_requests'], 5)
        self.assertIn('src/tax_service.mjs', result['reason'])
        self.assertIn('test/tax_service.test.mjs', result['reason'])
        self.assertIn('5', result['reason'])

    def test_structured_read_context_does_not_mask_a_clear_semantic_write_target(self):
        from wisp_test_core.revision_scope import assess
        self.write('src/settings.mjs', 'export const enabled = true;\n')
        result = assess(self.task, 'In the tax service, fix tax rounding. Run the tax tests.',
                        {'read_paths': ['src/settings.mjs']})
        self.assertEqual(result['allowed_paths'], ['src/tax_service.mjs'])
        self.assertEqual(result['read_paths'], ['src/settings.mjs', 'test/tax_service.test.mjs'])

    def test_exact_test_invocation_adds_only_the_command_and_its_read_target(self):
        from wisp_test_core.revision_scope import assess
        result = assess(self.task, 'Run `node --test test/tax_service.test.mjs` as well.')
        self.assertEqual(result['allowed_paths'], [])
        self.assertEqual(result['read_paths'], ['test/tax_service.test.mjs'])
        self.assertEqual([c['argv'] for c in result['allowed_commands']], [['node', '--test', 'test/tax_service.test.mjs']])

    def test_quoted_invocation_keeps_all_test_targets_in_one_argv(self):
        from wisp_test_core.revision_scope import assess
        argv = ['node', '--test', 'test/cart.test.mjs', 'test/tax_service.test.mjs']
        result = assess(self.task, 'Run `' + ' '.join(argv) + '` together.')
        self.assertEqual([c['argv'] for c in result['allowed_commands']], [argv])
        self.assertEqual(result['read_paths'], ['test/tax_service.test.mjs'])

    def test_unittest_lookup_proposes_a_runner_that_runs_test_methods(self):
        from wisp_test_core.revision_scope import discover
        self.write('test/test_invoicing.py',
            'import unittest\nclass InvoiceTest(unittest.TestCase):\n    def test_invoicing(self): pass\n')
        result = discover(self.repo, 'The invoicing calculation fails')
        self.assertEqual(result['allowed_commands'][0]['argv'],
            ['python3', '-B', '-m', 'unittest', 'test/test_invoicing.py'])

    def test_in_scope_slash_separated_words_do_not_invent_paths(self):
        from wisp_test_core.revision_scope import assess
        result = assess(self.task, 'Fix the cart input/output mapping')
        self.assertFalse(result['read_paths'] or result['allowed_paths'])

    def test_implicit_read_intent_does_not_propose_write_access(self):
        from wisp_test_core.revision_scope import assess
        result = assess(self.task, 'Inspect the tax service rounding for reference')
        self.assertEqual(result['read_paths'], ['src/tax_service.mjs'])
        self.assertEqual(result['allowed_paths'], [])

    def test_negated_test_and_budget_requests_do_not_expand_scope(self):
        from wisp_test_core.revision_scope import assess
        for delimiter in ('.', ','):
            result = assess(self.task, f'Fix the cart subtotal{delimiter} do not run the tax tests or add 5 model requests.')
            self.assertEqual(result, {'read_paths': [], 'allowed_paths': [], 'allowed_commands': [],
                'additional_requests': 0, 'reason': ''})

    def test_inline_python_cannot_be_proposed_as_a_file_test(self):
        from wisp_test_core.revision_scope import assess
        scope = {'allowed_commands': [{'id': 'inline', 'argv': ['python3', '-c', 'test.py']}]}
        self.write('test.py', 'assert True\n')
        with self.assertRaisesRegex(ValueError, 'REVISION_SCOPE_CLARIFICATION_REQUIRED'):
            assess(self.task, 'Please run this check', scope)

    def test_explicit_context_is_read_only_and_negated_write_does_not_expand(self):
        from wisp_test_core.revision_scope import assess
        result = assess(self.task, 'Only read `src/tax_service.mjs` for context. Do not change `test/tax_service.test.mjs`.')
        self.assertEqual(result['read_paths'], ['src/tax_service.mjs'])
        self.assertEqual(result['allowed_paths'], [])

    def test_structured_scope_supports_write_promotion_and_named_future_test(self):
        from wisp_test_core.revision_scope import assess
        new_test = 'test/tax_rounding.test.mjs'
        result = assess(self.task, 'Please make that revision', {'allowed_paths': ['test/cart.test.mjs', new_test],
            'allowed_commands': [{'id': 'tax_rounding', 'argv': ['node', '--test', new_test]}],
            'additional_requests': 24, 'reason': 'Add the named coverage.'})
        self.assertEqual(result['allowed_paths'], ['test/cart.test.mjs', new_test])
        self.assertEqual(result['read_paths'], [])
        self.assertEqual(result['additional_requests'], 24)
        self.assertFalse(self.repo.joinpath(new_test).exists())

    def test_explicit_prose_can_create_a_named_file_without_creating_it(self):
        from wisp_test_core.revision_scope import assess
        result = assess(self.task, 'Create `src/tax_rules.mjs`. 增加 4 次模型請求。')
        self.assertEqual(result['allowed_paths'], ['src/tax_rules.mjs'])
        self.assertEqual(result['additional_requests'], 4)
        self.assertFalse(self.repo.joinpath('src/tax_rules.mjs').exists())

    def test_unresolved_cross_scope_intent_and_missing_existing_paths_require_clarification(self):
        from wisp_test_core.revision_scope import assess
        for feedback in ('Also update another file', 'Update `src/tax_rules.mjs`', 'Run more tests',
                         'Update src/cart.mjs and another file', 'Run more tests for the cart subtotal'):
            with self.subTest(feedback=feedback), self.assertRaisesRegex(ValueError, 'REVISION_SCOPE_CLARIFICATION_REQUIRED'):
                assess(self.task, feedback, {})

    def test_prose_unsafe_paths_are_never_normalized_into_scope(self):
        from wisp_test_core.revision_scope import assess
        for feedback in ('Update `/outside/cart.mjs`', 'Update ../src/tax_service.mjs', 'Update vendor/tax_service.mjs',
                         'Update `.env`', 'Update `C:\\outside\\cart.mjs`'):
            with self.subTest(feedback=feedback), self.assertRaises(ValueError):
                assess(self.task, feedback)

    def test_cumulative_scope_limits_are_checked_and_existing_command_cannot_be_replaced(self):
        from wisp_test_core.revision_scope import assess
        for scope, error in (({'additional_requests': 25}, 'INVALID_LIMITS'),
                ({'additional_requests': True}, 'INVALID_LIMITS'),
                ({'allowed_commands': [{'id': 'cart', 'argv': ['node', '--test', 'test/tax_service.test.mjs']}]}, 'DUPLICATE_COMMAND')):
            with self.subTest(scope=scope), self.assertRaisesRegex(ValueError, error):
                assess(self.task, 'Make the subtotal clearer', scope)
        full_task = {**self.task, 'allowed_paths': [f'src/{index}.mjs' for index in range(63)]}
        with self.assertRaisesRegex(ValueError, 'PATH_COUNT_LIMIT'):
            assess(full_task, 'Please revise', {'allowed_paths': ['src/new.mjs']})
        full_task = {**self.task, 'allowed_commands': [{'id': f'check_{i}', 'argv': ['node', f'test/test_{i}.mjs']} for i in range(8)]}
        with self.assertRaisesRegex(ValueError, 'INVALID_COMMANDS'):
            assess(full_task, 'Please revise', {'allowed_commands': [{'id': 'new', 'argv': ['node', '--test', 'test/tax_service.test.mjs']}]})

    def test_conversation_tool_discovery_uses_current_project(self):
        import wisp_test_core as core
        with patch.object(core, 'current_project', return_value=str(self.repo)):
            result = json.loads(core.status({'project_query': 'tax rounding'}))
        self.assertEqual(result['source_paths'][0], 'src/tax_service.mjs')

    def test_turn_bound_tool_passes_scope_only_when_provided(self):
        import wisp_test_core as core
        scope = {'allowed_paths': ['src/tax_service.mjs']}
        args = {'objective': 'Update the tax service too', 'objective_id': 'task', 'version': 1, 'revise_current': True}
        with patch.object(core, 'current_session', return_value='chat-a'), patch.object(core, 'get_service') as service:
            service.return_value.revise.return_value = {'objective_id': 'task'}
            service.return_value.progress.return_value = {'next_step': 'Review'}
            self.assertIn('card', json.loads(core.propose({**args, 'scope': scope})))
            service.return_value.revise.assert_called_once_with('chat-a', 'task', 1, args['objective'],
                conversation_input=True, scope=scope)
            service.return_value.revise.reset_mock()
            core.propose(args)
            service.return_value.revise.assert_called_once_with('chat-a', 'task', 1, args['objective'], conversation_input=True)

    def test_waiting_guard_blocks_writes_execution_and_side_proposals_only_in_own_session(self):
        import wisp_test_core as core
        for status in ('WAITING_SCOPE_APPROVAL', 'SCOPE_APPROVED'):
            with self.subTest(status=status), patch.object(core.runtime, 'get_gmail_service') as mail, \
                    patch.object(core, 'get_service') as service, patch.object(core, 'current_session', return_value='chat-a'):
                mail.return_value.is_mail_session.return_value = False
                store = service.return_value.store
                store.open_draft.return_value = None
                store.open_scope_decision.side_effect = lambda session: 'task' if session == 'chat-a' else None
                for tool in ('terminal', 'write_file', 'delegate_task', 'launch_worker', 'wisp_propose'):
                    self.assertEqual(core.protect_draft(tool, session_id='chat-a')['action'], 'block', tool)
                    self.assertIsNone(core.protect_draft(tool, session_id='chat-b'), tool)
                for tool in ('read_file', 'search_files', 'clarify', 'wisp_status'):
                    self.assertIsNone(core.protect_draft(tool, session_id='chat-a'), tool)
                self.assertIn('error', json.loads(core.propose({'objective': 'Make a side card'})))
                service.return_value.propose.assert_not_called()
