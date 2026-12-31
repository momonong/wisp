"""The sole owner of workflow transitions and review evidence."""
import copy
import hashlib
import json
from pathlib import Path
import time
import uuid

from .store import Store
from .progress_text import check_progress, check_reset_notice, describe_delivery
from . import artifacts, checkpoints, general_goal, goal_alignment, manual_reviews, model_ledger
from . import collaboration as collab
from . import workspace as ws
from . import scope_approval, workspace_context
from . import execution_clock
from .provider import OPENAI_REASONING_EFFORTS, HERMES_PROVIDERS, supports_provider
from .platform_support import assess, require_ready

ACTIVE = {'RUNNING', 'WAITING_APPROVAL'}


def require(condition, code):
    if not condition:
        raise ValueError(code)


def needs_reverification(task):
    return (task['status'] == 'ACCEPTED' and 'baseline_modes' not in task and
            (task.get('integration') or {}).get('status') in (None, 'ROLLED_BACK'))


def _check_progress(task, manual):
    intermediate = task['status'] == 'REVIEW' and checkpoints.intermediate(task)
    return check_progress(task, manual=bool(manual), intermediate=intermediate)


class Service:
    def __init__(self, root, launch=None):
        self.store = Store(root)
        self.root = self.store.root
        self.launch = launch
        self.verify_launch = None
        # A trusted runtime supplies the SDK assessment. In-process test/custom
        # launchers still require the platform and isolation prerequisites.
        self.execution_support = None

    def capabilities(self):
        result = {}
        for purpose, launcher in (('development', self.launch), ('verification', self.verify_launch)):
            value = self.execution_support(purpose) if self.execution_support else assess(require_runtime=False)
            if launcher is None:
                value['ready'] = False
                value['issues'].append({'code': 'EXECUTOR_NOT_CONFIGURED' if purpose == 'development' else 'VERIFIER_NOT_CONFIGURED',
                    'message': '尚未配置開發執行器。' if purpose == 'development' else '尚未配置離線驗證執行器。'})
            result[purpose] = value
        return result

    def preflight(self, purpose):
        require_ready(self.capabilities()[purpose])
        require((self.launch if purpose == 'development' else self.verify_launch) is not None,
            'EXECUTOR_NOT_CONFIGURED' if purpose == 'development' else 'VERIFIER_NOT_CONFIGURED')

    def candidate(self, ident, *, workspace_mode=None):
        require(isinstance(ident, str) and len(ident) == 32 and all(c in '0123456789abcdef' for c in ident), 'INVALID_TASK_ID')
        if workspace_mode == 'general':
            return self.root / 'workspaces' / ident / 'deliverables'
        return self.root / 'tasks' / ident / 'candidate'

    def task_workspace(self, task):
        return self.candidate(task['objective_id'], workspace_mode=task.get('workspace_mode'))

    @staticmethod
    def _repo_required(task):
        require(task.get('workspace_mode') != 'general', general_goal.NO_REPO)

    @staticmethod
    def _revision_scope(task, feedback, scope=None):
        from . import revision_scope
        workspace_context.reject_authority(scope)
        workspace_context.guard_primary(task, task['baseline'])
        if task.get('workspace_mode') == 'general':
            require(scope is None, 'GENERAL_GOAL_DOCUMENTS_ONLY')
            return {'read_paths': [], 'allowed_paths': [], 'allowed_commands': [], 'additional_requests': 0}
        if checkpoints.current(task) is not None:
            return checkpoints.revision_delta(task, feedback, scope)
        return revision_scope.assess(task, feedback, scope)

    def source_modes(self, task):
        if 'baseline_modes' in task:
            return task['baseline_modes']
        return ws.file_modes(task['repo'], task['baseline'])

    def candidate_state(self, task):
        baseline = task['baseline']
        after, modes = ws.candidate_snapshot(self.task_workspace(task), list(baseline))
        changed = [name for name in after if after[name] != baseline[name]]
        require(set(changed) <= set(task['allowed_paths']) and
                all(after[name] is not None for name in changed), 'CANDIDATE_SCOPE_CHANGED')
        original_modes = self.source_modes(task)
        expected_modes = {name: ws.output_mode(original_modes[name]) if value is not None else None
                          for name, value in after.items()}
        require(modes == expected_modes, 'CANDIDATE_MODE_CHANGED')
        self._require_document_scope(task, after)
        return after, changed, ws.fingerprint({'files': after, 'modes': modes})

    @staticmethod
    def _require_document_scope(task, files):
        revision = task.get('document_revision')
        if revision:
            require(all(value == task['round_start_files'][name] for name, value in files.items()
                        if name != revision['path']), 'DOCUMENT_REVISION_SCOPE_CHANGED')

    @staticmethod
    def round_diff_fields(task, after):
        before = task.get('round_start_files')
        if before is None:
            return {}
        return {'round_diff': ws.diff(before, after),
                'round_changes': [name for name, value in after.items() if before[name] != value]}

    def _proposal(self, session_id, cwd, brief, source, selection=None, identities=None, *, automatic=False):
        require(isinstance(session_id, str) and 0 < len(session_id) <= 256, 'SESSION_REQUIRED')
        # Trusted operator callers can attribute an explicit user delegation.
        # This keyword is deliberately absent from the model tool / GUI payload.
        if source is None:
            source = {'kind': 'hermes-conversation', 'session_id': session_id}
        else:
            require(type(source) is dict and set(source) == {'kind', 'session_id', 'authorizing_thread_id', 'authorization_reference'}
                and source['kind'] == 'delegated-operator' and source['session_id'] == session_id
                and all(isinstance(v, str) and 0 < len(v.strip()) <= 2000 for v in source.values()), 'INVALID_SOURCE')
        objective = brief.get('objective', '')
        require(isinstance(objective, str) and 0 < len(objective.strip()) <= 8000, 'INVALID_OBJECTIVE')
        default_workspace_mode = 'general' if selection is not None and selection['primary'] is None else 'repo'
        workspace_mode = brief.get('workspace_mode', default_workspace_mode)
        if selection is not None:
            require(workspace_mode == default_workspace_mode, 'WORKSPACE_MODE_MISMATCH')
        require(workspace_mode in ('repo', 'general'), 'INVALID_WORKSPACE_MODE')
        general = workspace_mode == 'general'
        commands = ws.commands(brief.get('allowed_commands', []))
        scope = {}
        if selection is not None:
            scope.update(workspace_selection=selection, _workspace_identities=identities)
            workspace_context.check_targets(scope, [value for cmd in commands for value in cmd['argv']])
        mode = brief.get('mode', 'focused_goal' if general else collab.QUICK)
        require(isinstance(mode, str) and (mode == collab.QUICK or mode in collab.FIELDS), 'INVALID_MODE')
        is_goal = mode in collab.FIELDS
        if general:
            require(is_goal, 'GENERAL_GOAL_MODE_REQUIRED')
            repo = None
            read_paths = []
            allowed_paths = general_goal.allowed_paths(brief)
            before = dict.fromkeys(sorted(allowed_paths))
            baseline_modes = dict(before)
        else:
            repo = Path(selection['primary'] if selection is not None else cwd).absolute()
            require(repo.is_dir() and repo.resolve() == repo, 'CANONICAL_REPO_REQUIRED')
            read_paths = brief.get('read_paths', [])
            allowed_paths = brief.get('allowed_paths', [])
            require(isinstance(read_paths, list) and isinstance(allowed_paths, list) and (is_goal or allowed_paths), 'SCOPE_REQUIRED')
            paths = list(dict.fromkeys(read_paths + allowed_paths))
            workspace_context.check_targets(scope, paths)
            before, baseline_modes = workspace_context.read_source({**scope, 'repo': str(repo)}, paths)
            require(all(before[name] is not None for name in read_paths), 'READ_FILE_MISSING')
        limits = {'max_requests': 16 if general else 8, 'max_seconds': 600, **brief.get('limits', {})}
        max_seconds = 3600 if automatic and len(allowed_paths) > 4 else 1800
        require(set(limits) == {'max_requests', 'max_seconds'} and type(limits['max_requests']) is int and 1 <= limits['max_requests'] <= 32
                and type(limits['max_seconds']) is int and 30 <= limits['max_seconds'] <= max_seconds, 'INVALID_LIMITS')
        provider = brief.get('provider', '')
        require(supports_provider(provider), 'PROVIDER_NOT_AVAILABLE')
        model = brief.get('model', '')
        require(isinstance(model, str) and model and len(model) <= 128 and all(c.isalnum() or c in '-._' for c in model), 'MODEL_REQUIRED')
        effort = brief.get('reasoning_effort')
        if effort is not None:
            require(effort in OPENAI_REASONING_EFFORTS,
                    'OPENAI_REASONING_EFFORT_INVALID')
        task = {'objective_id': uuid.uuid4().hex, 'approval_version': 1, 'session_id': session_id,
            'objective': objective.strip(), 'repo': str(repo) if repo is not None else None, 'read_paths': list(read_paths), 'allowed_paths': list(allowed_paths),
            'allowed_commands': commands, 'limits': limits, 'provider': provider, 'model': model,
            'source': copy.deepcopy(source),
            'status': 'PROPOSED', 'baseline': before, 'baseline_modes': baseline_modes,
            'created_at': time.time(), 'updated_at': time.time(),
            'requests_used': 0, 'requests': [], 'seconds_used': 0, 'active_since': None, 'deadline': None, 'checks': [], 'permissions': [], 'completion': None,
            'native_session': None, 'feedback': [], 'diff': '', 'changes': [], 'process_status': None,
            'route': {'executor': 'opencode', 'reason': '跨檔案開發：完整目標交接一次，Hermes 保留對話入口。'}, **scope}
        if effort is not None:
            task['reasoning_effort'] = effort
        task.update(mode=mode, round=1, round_history=[], scope_history=[], scope_request=None,
                    checkpoint=None, artifacts=[], manual_reviews=[])
        if mode == 'full_goal':
            task['route']['reason'] = '按定稿階段交辦 OpenCode，每個檢查點回到原對話等候你的決定。'
        if general:
            task.update(workspace_mode='general')
            task['route']['reason'] = '日常事務 Goal 依核准規格製作交付物，由你在原任務卡逐項簽核。'
        if is_goal:
            task.update(status='DRAFT', spec=collab.clean_spec(mode, brief.get('spec', {}),
                        task['allowed_commands'], task['allowed_paths'], general=general))
            stages = task['spec'].get('stages')
            if general and stages:
                require(set(stages[-1]['allowed_paths']) == set(allowed_paths), 'GENERAL_GOAL_FINAL_DELIVERABLES_REQUIRED')
        return task

    def propose(self, session_id, cwd, brief, *, source=None, workspace_selection=None, alignment=False):
        workspace_context.reject_authority(brief)
        self._reject_goal_authority(brief)
        selection, identities = (workspace_context.freeze(workspace_selection, self.root.absolute())
                                 if workspace_selection is not None else (None, None))
        project_plan = None
        if brief.get('auto_develop') is True:
            from . import project_goal
            brief, project_plan = project_goal.prepare(brief, selection, identities)
        task = self._proposal(session_id, cwd, brief, source, selection, identities,
                              automatic=project_plan is not None)
        if project_plan:
            from .team_development import eligible
            require(eligible(task), 'PROJECT_SUBSCRIPTION_REQUIRED')
            require(ws.fingerprint(task['baseline']) == project_plan['snapshot'], 'SOURCE_CHANGED')
            task['project_plan'] = project_plan
            task['route'] = {'executor':'subscriptions', 'reason':'從專案檔案與測試規劃，自動分工與修正。'}
        if alignment:
            task['_goal_alignment_required'] = True
        if alignment and task['status'] == 'DRAFT':
            require(task['provider'] == goal_alignment.CODEX, 'GOAL_CODEX_REQUIRED')
            seed = goal_alignment.private_seed(self.root)
            with self.store.connection() as conn:
                task['goal_alignment'] = goal_alignment.initial(conn, task, seed)
                self.store.insert_task(conn, task)
        else:
            self.store.create(task)
        return self.public(task)

    def propose_general(self, session, mode, objective, deliverables, *, provider, model, reasoning_effort=None,
                        workspace_selection=None, alignment=False, form_pending=False):
        spec = general_goal.draft_spec(mode, deliverables)
        if alignment and form_pending:
            spec['questions'] = [{'text': '在原對話核對想達成的結果、驗收步驟與這次的限制。', 'blocking': True}]
        task = self.propose(session, None, {'workspace_mode': 'general', 'mode': mode, 'objective': objective,
            'provider': provider, 'model': model, 'reasoning_effort': reasoning_effort,
            'spec': spec}, workspace_selection=workspace_selection, alignment=alignment)
        return self.snapshot(session, task['objective_id'])

    @staticmethod
    def _reject_goal_authority(brief):
        require(not {'goal_alignment', 'goal_actions', 'goal_preference', 'locked_goal_alignment',
                    'goal_delivery_confirmation', 'goal_delivery_needs_confirmation',
                    '_goal_alignment_required'} & brief.keys(),
                'GOAL_AUTHORITY_REQUIRES_HUMAN')

    def edit_draft(self, session, cwd, ident, version, brief):
        workspace_context.reject_authority(brief)
        self._reject_goal_authority(brief)
        current = self.store.load(ident, session)
        selection = current.get('workspace_selection')
        workspace_mode = current.get('workspace_mode', 'repo')
        require(brief.get('workspace_mode', workspace_mode) == workspace_mode, 'WORKSPACE_MODE_IMMUTABLE')
        if workspace_mode == 'repo' and selection is None:
            require(current['repo'] == str(Path(cwd).absolute()), 'PROJECT_MISMATCH')
        if current.get('project_plan'):
            require(current['status'] == 'PROPOSED' and current['approval_version'] == version, 'STATE_CONFLICT')
            from . import project_goal
            require(set(brief) <= {'auto_develop','objective','objective_id','version'},
                    'PROJECT_AUTOMATIC_SCOPE')
            spec, plan = project_goal.prepare({'auto_develop':True, 'objective':brief.get('objective')},
                                              selection, current['_workspace_identities'])
            brief = spec
        selected = brief.get('mode', current.get('mode'))
        require(selected in collab.FIELDS or selected == collab.QUICK, 'INVALID_MODE')
        # A model may recommend a larger spec. Only a human changes a Goal into a quick fix.
        require(selected != collab.QUICK or current.get('mode') == collab.QUICK, 'MODE_SWITCH_REQUIRES_HUMAN')
        merged = {**current, **brief, 'mode': selected}
        mode_changed = selected != current.get('mode')
        if mode_changed and 'spec' not in brief:
            merged['spec'] = {}
        aligned = 'goal_alignment' in current
        needs_alignment = aligned or (current.get('_goal_alignment_required') and selected in collab.FIELDS)
        if needs_alignment:
            require(current['provider'] == merged['provider'] == goal_alignment.CODEX, 'GOAL_CODEX_REQUIRED')
            if isinstance(brief.get('limits'), dict):
                merged['limits'] = {**current['limits'], **brief['limits']}
        if aligned:
            if mode_changed and isinstance(merged['spec'], dict) and 'questions' in current['spec']:
                merged['spec'] = {'questions': current['spec']['questions'], **merged['spec']}
            if not mode_changed and isinstance(brief.get('spec'), dict):
                previous, partial = current['spec'], brief['spec']
                merged['spec'] = {**previous, **partial}
                if isinstance(partial.get('fields'), dict):
                    merged['spec']['fields'] = {**previous['fields'], **partial['fields']}
        if workspace_mode == 'general' and 'allowed_paths' not in brief:
            merged.pop('allowed_paths', None)
        proposal = self._proposal(session, cwd, merged, None, selection, current.get('_workspace_identities'),
                                  automatic=bool(current.get('project_plan')))
        seed = goal_alignment.private_seed(self.root) if needs_alignment else {}
        def edit(task, conn=None):
            require(task['status'] in ('DRAFT','PROPOSED') and not task.get('locked_spec'), 'STATE_CONFLICT')
            if task.get('project_plan'):
                require(ws.fingerprint(proposal['baseline']) == plan['snapshot'], 'SOURCE_CHANGED')
                task['project_plan'] = plan
            if task.get('manual_mode'):
                require(selected == task['mode'], 'MODE_SWITCH_REQUIRES_HUMAN')
            if needs_alignment and not aligned:
                require(not self.store.draft_in_transaction(conn, session), 'UPDATE_EXISTING_DRAFT')
            keys = ('objective','read_paths','allowed_paths','allowed_commands','baseline','baseline_modes',
                    'limits','mode','status')
            if aligned and all(task[key] == proposal[key] for key in keys) and task['spec'] == proposal['spec']:
                return False
            if aligned:
                task['goal_alignment']['draft_changes'] = goal_alignment.draft_changes(task, proposal)
            task.update({key: proposal[key] for key in keys})
            if selected in collab.FIELDS:
                task['spec'] = proposal['spec']
            if aligned:
                review = task['goal_alignment']
                goal_alignment.refresh_preferences(conn, task, seed)
                goal_alignment.reset_authorizations(review)
            elif needs_alignment:
                task['goal_alignment'] = goal_alignment.initial(conn, task, seed)
            task['approval_version'] += 1
        if needs_alignment:
            with self.store.connection() as conn:
                task = self.store.update_in_transaction(conn, ident, lambda task: edit(task, conn),
                    session=session, version=version, event='draft-updated')
            return self.public(task)
        return self.public(self.store.update(ident, edit, session=session, version=version, event='draft-updated'))

    @staticmethod
    def _require_editable_alignment(task):
        require(task['status'] == 'DRAFT' and 'goal_alignment' in task, 'GOAL_ALIGNMENT_NOT_EDITABLE')

    def set_goal_preference(self, session, ident, version, choice):
        with self.store.connection() as conn:
            def edit(task):
                self._require_editable_alignment(task)
                if not goal_alignment.edit_preference(conn, task, choice):
                    return False
                goal_alignment.reset_authorizations(task['goal_alignment'])
                task['approval_version'] += 1
            task = self.store.update_in_transaction(conn, ident, edit, session=session, version=version,
                                                   event='goal-preference-edited')
        return self.public(task)

    def set_goal_actions(self, session, ident, version, rows, *, delivery_revision=None):
        def edit(task):
            draft = task['status'] == 'DRAFT' and 'goal_alignment' in task
            require(draft or goal_alignment.review_editable(task), 'GOAL_ALIGNMENT_NOT_EDITABLE')
            revision = task.get('goal_delivery_confirmation', {}).get('revision', 0)
            require((draft and delivery_revision is None) or delivery_revision == revision,
                    'GOAL_DELIVERY_VERSION_CONFLICT')
            previous = goal_alignment.effective_actions(task)
            actions = goal_alignment.updated_actions(task, previous, rows)
            if actions == previous:
                return False
            if draft:
                task['goal_alignment']['actions'] = actions
                task['approval_version'] += 1
            else:
                _, _, fingerprint = self.candidate_state(task)
                require(fingerprint == task['candidate_fingerprint'], 'CANDIDATE_CHANGED')
                task['goal_delivery_confirmation'] = {'version': version, 'revision': revision + 1,
                    'fingerprint': fingerprint, 'actions': actions}
                task['goal_delivery_needs_confirmation'] = True
        return self.public(self.store.update(ident, edit, session=session, version=version,
                                             event='goal-delivery-reviewed'))

    def check_goal_action(self, session, ident, version, kind, target):
        task = self.store.load(ident, session)
        action = goal_alignment.require_action(task, kind, target, version)
        if goal_alignment.review_editable(task):
            _, _, fingerprint = self.candidate_state(task)
            require(fingerprint == task['candidate_fingerprint'], 'CANDIDATE_CHANGED')
        if kind == 'preview':
            entry = next((row for row in task.get('artifacts', []) if row['path'] == target['artifact']
                          and row['version'] == version and row['available'] and row['sha256']), None)
            require(entry is not None, 'ARTIFACT_UNAVAILABLE')
            artifacts.open_preview(task, version, entry['path'], entry['sha256'])
        return action

    @staticmethod
    def can_select_subscription(task):
        return (task['status'] in ('DRAFT', 'PROPOSED') and
                task['provider'] == HERMES_PROVIDERS['openai-api'] and
                not task.get('case_only') and not task.get('locked_spec') and task['requests_used'] == 0)

    def select_subscription(self, session, ident, version, route):
        provider, model, effort = route
        require(provider == HERMES_PROVIDERS['openai-codex'], 'SUBSCRIPTION_SOURCE_REQUIRED')

        def change(task):
            require(self.can_select_subscription(task), 'UNAPPROVED_API_DRAFT_REQUIRED')
            task.update(provider=provider, model=model, approval_version=version+1)
            if effort is None:
                task.pop('reasoning_effort', None)
            else:
                task['reasoning_effort'] = effort

        self.store.update(ident, change, session=session, version=version, event='draft-subscription-selected')
        return self.snapshot(session, ident)

    def discuss(self, session, ident, version):
        def reopen(task):
            require(task['status'] == 'DRAFT', 'STATE_CONFLICT')
            task['approval_version'] += 1
        return self.public(self.store.update(ident, reopen, session=session, version=version, event='draft-discussion'))

    def switch_mode(self, session, ident, version, mode):
        require(isinstance(mode, str) and (mode in collab.FIELDS or mode in (collab.QUICK,'daily')), 'INVALID_MODE')
        def switch(task, conn):
            require(not task.get('project_plan'), 'PROJECT_AUTOMATIC_SCOPE')
            require(task['status'] in ('DRAFT','PROPOSED') and not task.get('locked_spec'), 'STATE_CONFLICT')
            if task.get('workspace_mode') == 'general':
                require(mode in collab.FIELDS or mode == 'daily', 'GENERAL_GOAL_MODE_REQUIRED')
            if mode != task.get('mode'):
                old = task.get('spec') or {}
                task['spec'] = {'fields':{}, 'acceptance': old.get('acceptance', []),
                                **({'artifacts': old['artifacts']} if 'artifacts' in old else {})}
                if mode in collab.FIELDS and (task.get('_goal_alignment_required') or 'goal_alignment' in task):
                    require(task['provider'] == goal_alignment.CODEX, 'GOAL_CODEX_REQUIRED')
                    require(self.store.draft_in_transaction(conn, session) in (None, ident), 'UPDATE_EXISTING_DRAFT')
                    task['mode'] = mode
                    seed = goal_alignment.private_seed(self.root)
                    if 'goal_alignment' in task:
                        task['spec']['questions'] = old.get('questions', [])
                        goal_alignment.refresh_preferences(conn, task, seed)
                        goal_alignment.reset_authorizations(task['goal_alignment'])
                    else:
                        task['goal_alignment'] = goal_alignment.initial(conn, task, seed)
                elif mode not in collab.FIELDS:
                    task.pop('goal_alignment', None)
            task.update(mode=mode, manual_mode=True, approval_version=version+1)
            task['status'] = ('REJECTED' if mode == 'daily' else 'PROPOSED'
                              if mode == collab.QUICK and task['allowed_paths'] and task['allowed_commands'] else 'DRAFT')
        with self.store.connection() as conn:
            task = self.store.update_in_transaction(conn, ident, lambda row: switch(row, conn), session=session,
                                                   version=version, event='mode-changed')
        return self.public(task)

    def review_input(self, session, text):
        require(isinstance(text, str) and 0 < len(text.strip()) <= 8000, 'FEEDBACK_REQUIRED')
        if self.store.open_draft(session):
            return {'recorded':False}
        candidates = [t for t in self.store.list(session) if t['status'] == 'REVIEW'
                      and t.get('mode', collab.QUICK) == collab.QUICK]
        if len(candidates) != 1:
            return {'recorded':False}
        card = candidates[0]
        def record(task):
            require(task['status'] == 'REVIEW', 'STATE_CONFLICT')
            task['review_input'] = {'hash':hashlib.sha256(text.strip().encode()).hexdigest(),
                                    'version':task['approval_version'], 'submitted_at':time.time()}
        self.store.update(card['objective_id'], record, session=session, version=card['approval_version'])
        return {'recorded':True}

    def bind_review_turn(self, session, text, turn_id):
        """Pair a Desktop submission with the actual Hermes turn. Never give the model a bearer token."""
        if not isinstance(turn_id,str) or not turn_id:
            return None
        for card in self.store.list(session):
            pending = card.get('review_input')
            if not pending or card['status'] != 'REVIEW':
                continue
            bound = {}
            def bind(task):
                value = task.get('review_input')
                if value != pending:
                    return
                if (isinstance(text,str) and value['hash'] == hashlib.sha256(text.strip().encode()).hexdigest()
                        and value['version'] == task['approval_version'] and time.time()-value['submitted_at'] < 180
                        and value.get('turn_id',turn_id) == turn_id):
                    value['turn_id'] = turn_id
                    bound.update(objective_id=task['objective_id'],version=task['approval_version'])
                else:
                    task.pop('review_input',None)
            self.store.update(card['objective_id'],bind,session=session,version=card['approval_version'])
            if bound:
                return bound
        return None

    @staticmethod
    def public(task):
        result = {key: copy.deepcopy(value) for key, value in task.items() if not key.startswith('_artifact_')
                  and key not in ('baseline', 'baseline_modes', 'review_input', 'scope_seed', 'round_start_files',
                                  '_workspace_identities', '_goal_alignment_required', '_team_auth')}
        if task.get('team'):
            from .team_summary import brief
            from .team_evidence import verified
            from .team_resume import eligible as can_resume
            result['team_can_resume'] = can_resume(task)
            result['team_verified'] = verified(task)
            result['team_summary'] = brief(task)
        elif task.get('status') in ('PROPOSED', 'DRAFT'):
            from .team_development import eligible
            result['team_available'] = eligible(task)
        # Expose the advice, never the worker's account binding or transport metadata.
        if 'agy_reviews' in result:
            fields = ('slot', 'version', 'fingerprint', 'status', 'response', 'provider', 'work')
            reviews = []
            for row in result['agy_reviews']:
                if not isinstance(row, dict):
                    continue
                item = {k: row[k] for k in fields if k in row}
                item['reconciled'] = bool(row.get('reconciliation_sha256'))
                if row.get('slot') == 'local' and row.get('status') == 'unknown':
                    from .subscriptions import in_flight
                    if in_flight(task['session_id'], task['objective_id'], row.get('job')):
                        item['status'] = 'inflight'
                reviews.append(item)
            result['agy_reviews'] = reviews
        for key, default in (('scope_history', []), ('scope_request', None), ('checkpoint', None),
                             ('artifacts', []), ('manual_reviews', [])):
            result.setdefault(key, default)
        if task.get('round', 1) == 1:
            result.update(round_diff=task['diff'], round_changes=list(task['changes']))
        if delivery := describe_delivery(task):
            result['delivery'] = delivery
        result['execution_state'] = scope_approval.execution_state(task)
        result['execution_seconds'] = execution_clock.used(task)
        result['spec_ready'] = collab.ready(task)
        if review := goal_alignment.public(task):
            result['goal_alignment'] = review
            result.pop('locked_goal_alignment', None)
            result.pop('goal_delivery_confirmation', None)
            result.pop('goal_delivery_needs_confirmation', None)
        if task['status'] == 'DRAFT' and task.get('mode') == 'full_goal' and result['spec_ready']:
            result['spec']['stages'] = checkpoints.stage_plan(task, task['spec'])
        result['acceptance_results'] = collab.results(task)
        if history := artifacts.delivery_history(task):
            result['delivery_history'] = history
        if needs_reverification(task):
            result['verification_upgrade_required'] = True
        if task['status'] == 'REVIEW' and task.get('allowed_commands'):
            _, notice = _check_progress(task, list(manual_reviews.criteria(task)))
            if notice:
                original = result.get('summary')
                result['summary'] = f'主機提醒：{notice}' + (f'\n\n執行器原摘要：\n{original}' if original else '')
        return result

    def snapshot(self, session_id, task_id=None):
        capabilities = self.capabilities()
        if task_id is None:
            return [{**self.public(t), 'capabilities': capabilities, 'notes': self.store.notes(t['objective_id'],session_id), 'candidate_directory': str(self.task_workspace(t)), 'events': self.store.events(t['objective_id'], session_id)[-20:]}
                for t in self.store.list(session_id)]
        task = self.store.load(task_id, session_id)
        return {**self.public(task), 'capabilities': capabilities, 'notes': self.store.notes(task_id,session_id), 'candidate_directory': str(self.task_workspace(task)), 'events': self.store.events(task_id, session_id)}

    @staticmethod
    def _note_source(task, actor):
        Service._actor(task, actor)
        return {'objective_id':task['objective_id'], 'session_id':task['session_id'], 'approval_version':task['approval_version'],
            'channel':'gui' if actor == 'human' else 'delegated-operator'}

    @staticmethod
    def _note_id(value):
        require(isinstance(value,str) and len(value)==32 and all(c in '0123456789abcdef' for c in value),'INVALID_NOTE_ID')

    def record_note(self, session, ident, version, note_id, kind, text, *, actor='human'):
        self._note_id(note_id)
        require(kind in ('decision','todo'),'INVALID_NOTE_KIND')
        require(isinstance(text,str) and 0 < len(text.strip()) <= 1000,'INVALID_NOTE_TEXT')
        text=text.strip()
        def record(task, old):
            source=self._note_source(task,actor)
            if old:
                require(old['kind']==kind and old['text']==text and old['source']==source,'NOTE_ID_CONFLICT')
                return old
            now=time.time()
            return {'id':note_id,'kind':kind,'text':text,'status':'active' if kind=='decision' else 'open','revision':1,
                'source':source,'last_updated_source':source,'created_at':now,'updated_at':now,'execution_authorized':False}
        self.store.change_note(ident,session,version,note_id,record,'note-recorded')
        return self.snapshot(session,ident)

    def update_note(self, session, ident, version, note_id, revision, status, *, actor='human'):
        self._note_id(note_id)
        require(type(revision) is int and revision>=1,'INVALID_NOTE_REVISION')
        def update(task, note):
            source=self._note_source(task,actor)
            require(note is not None,'NOTE_NOT_FOUND')
            require(note['revision']==revision,'NOTE_VERSION_CONFLICT')
            require(status in (('open','done') if note['kind']=='todo' else ('withdrawn',)),'INVALID_NOTE_STATUS')
            require(note['status']!=status,'NOTE_STATE_CONFLICT')
            note.update(status=status,revision=revision+1,updated_at=time.time(),last_updated_source=source)
            return note
        self.store.change_note(ident,session,version,note_id,update,'note-status-changed')
        return self.snapshot(session,ident)

    def usage(self, session):
        require(isinstance(session,str) and 0 < len(session) <= 256,'SESSION_REQUIRED')
        def counters():
            return {'task_count':0,'requests_used':0,'dispatch_committed':0,'unknown_tasks':0,
                'unattributed_requests':0,'request_states':{state:0 for state in
                    ('reserved','inflight','completed','failed','unknown','cancelled','unrecognized')}}
        total=counters();groups={}
        for provider,model,status,used,raw in self.store.usage_rows(session):
            records=json.loads(raw or '[]')
            # Team calls share the card's request ceiling but have distinct providers.
            missing=max(0,used-len(records))
            total['task_count']+=1
            total['requests_used']+=used
            total['unknown_tasks']+=status=='TERMINATION_UNKNOWN'
            total['unattributed_requests']+=missing
            per_model={}
            for record in records:
                route = ('agy',record['model']) if record.get('service') == 'gemini' else (provider,model)
                per_model.setdefault(route,[]).append(record)
            if missing or not records:
                per_model.setdefault((provider,model),[])
            for key,rows in per_model.items():
                group=groups.setdefault(key,counters())
                group['task_count']+=1
                group['requests_used']+=len(rows)+(missing if key==(provider,model) else 0)
                group['unknown_tasks']+=status=='TERMINATION_UNKNOWN'
                if key==(provider,model):
                    group['unattributed_requests']+=missing
                for record in rows:
                    state=record.get('status')
                    for value in (group,total):
                        value['request_states'][state if state in value['request_states'] else 'unrecognized']+=1
                        value['dispatch_committed']+='committed_at' in record
        return {**total,'scope':'current-session','account_quota':None,'tokens':None,'cost':None,'expires_at':None,
            'by_model':[{'provider':provider,'model':model,**value} for (provider,model),value in groups.items()]}

    @staticmethod
    def progress(task):
        """One receipt-backed summary for both the GUI and conversation recall."""
        state = task['status']
        applied = (task.get('integration') or {}).get('status')
        next_step = {'DRAFT': '繼續釐清規格並核對逐條驗收。只有本人按確認定稿並開工才執行。',
                'PROPOSED': '核對範圍後批准開發。', 'RUNNING': '查看目前進度，等待開發完成。',
                'WAITING_SCOPE_APPROVAL': '請確認新增的檔案、測試和用量，再決定要不要繼續。',
                'SCOPE_APPROVED': '擴張已批准，可以接著做。',
                'SCOPE_RECOVERY_REQUIRED': '候選檔案和批准時不同。可繼續討論，核對候選後再接續。',
                'WAITING_CHECKPOINT': '請看這一階段的成果和測試，再決定繼續或調整。',
                'VERIFYING': '正在本機檢查修改，不會使用模型。',
                'WAITING_APPROVAL': '核對並批准或拒絕驗收命令。', 'REVIEW': '打開任務卡看修改和測試結果，決定採用或繼續修改。',
                'ACCEPTED': '先看修改內容，再決定是否套回專案。',
                'FAILED': '核對失敗原因與現存候選，先不要自動開始新任務。',
                'TERMINATION_UNKNOWN': '先查原任務的執行紀錄。結果確認前不可重送。',
                'CANCEL_REQUESTED': '正在確認工作是否已停止。',
                'PROCESS_TERMINATED': '程序已停止，核對保留的候選與結果。',
                'REJECTED': '提案已拒絕，不會執行。'}.get(state, '核對持久任務狀態。')
        if state == 'PROPOSED' and task.get('project_plan'):
            next_step = '在任務卡預覽分工，核對檔案與用量後按「批准整批開發」。'
        if task.get('team_can_resume'):
            next_step = '從原卡接續剩餘工作，沿用原有檔案範圍、時限及請求額度。'
        if task.get('error') == 'REQUEST_LIMIT' and state == 'FAILED':
            next_step = '這次用量已到上限。改動仍保留在任務卡，請先查看成果。'
        delivery = describe_delivery(task)
        if delivery:
            next_step = delivery['next_step']
        manual = [manual_reviews.result(task, item) for item in manual_reviews.criteria(task)]
        tests, notice = _check_progress(task, manual)
        if notice:
            next_step = notice
        signed = sum(row['result'] == 'passed' for row in manual)
        if state == 'REVIEW' and signed < len(manual):
            next_step = '從任務卡打開交付物，確認內容或直接回覆要改的地方。'
        notes = task.get('notes',[])
        pending = [note for note in reversed(notes) if note['status'] in ('active','open')]
        note_summary = [{**{k:copy.deepcopy(v) for k,v in note.items() if k in ('id','kind','status','source','revision')},
            'text':note['text'][:279]+'…' if len(note['text'])>280 else note['text'],
            'text_truncated':len(note['text'])>280} for note in pending[:4]]
        return {'objective_id': task['objective_id'], 'objective': task['objective'][:500],
                'mode': task.get('mode',collab.QUICK), 'workspace_mode': task.get('workspace_mode', 'repo'), 'round':task.get('round',1), 'spec_ready':collab.ready(task),
                'status': state, 'execution_state': scope_approval.execution_state(task), 'execution_seconds': execution_clock.used(task), 'approval_version': task['approval_version'],
                'requests_used': task['requests_used'], 'max_requests': task['limits']['max_requests'],
                'updated_at': task['updated_at'], 'source': copy.deepcopy(task['source']),
                'changed_files': task.get('changes', []),
                'tests': tests,
                **({'manual_acceptance': {'passed': signed, 'required': len(manual)}} if manual else {}),
                'integration_status': applied, 'next_step': next_step,
                **({'delivery': delivery} if delivery else {}),
                'notes':note_summary,
                'notes_truncated':len(pending)>4 or any(note['text_truncated'] for note in note_summary),
                'note_counts':{'open_todos':sum(n['status']=='open' for n in notes),
                    'done_todos':sum(n['status']=='done' for n in notes),'active_decisions':sum(n['status']=='active' for n in notes)}}

    def project_context(self, session, repo):
        from .executor import reconcile
        require(isinstance(session, str) and 0 < len(session) <= 256, 'SESSION_REQUIRED')
        require(repo is not None, general_goal.NO_REPO)
        repo = Path(repo).absolute()
        require(repo.is_dir() and repo.resolve() == repo, 'CANONICAL_REPO_REQUIRED')
        from .history_evidence import recent
        sharing, tasks, truncated = self.store.project(str(repo), session)
        history = recent(self.store, str(repo), for_chat=True) if sharing['enabled'] else []
        # Only inspect tasks already visible through this profile/project gate.
        # Reconciliation records an absent owner; it never launches or retries.
        rows = [self.progress({**reconcile(self, task), 'notes':self.store.notes(task['objective_id'],task['session_id'])}) for task in tasks]
        return {'repo': str(repo), 'sharing': sharing, 'tasks': rows, 'truncated': truncated,
            **({'history_quotes': history} if history else {}),
            'execution_authorized': False, 'scope': 'project' if sharing['enabled'] else 'current-session'}

    def set_project_sharing(self, session, ident, version, enabled, *, actor='human'):
        require(type(enabled) is bool, 'INVALID_DECISION')
        task = self.store.load(ident, session)
        self._repo_required(task)
        self._actor(task, actor)
        repo = self.store.set_project_sharing(ident, session, version, enabled, actor)
        return self.project_context(session, repo)

    def _active(self, ident, version):
        task = self.store.load(ident)
        require(task['approval_version'] == version, 'VERSION_CONFLICT')
        require(task['status'] == 'RUNNING', 'NOT_RUNNING')
        require(time.time() < task['deadline'], 'TASK_DEADLINE')
        return task

    def _start(self, ident, version, *, initial):
        try:
            task = self._active(ident, version)
            if task.get('workspace_mode') == 'general':
                directory = self.task_workspace(task)
                if initial:
                    from .integration import private_directory
                    private_directory(directory.parent.parent)
                    directory.parent.mkdir(mode=0o700)
                    directory.mkdir(mode=0o700)
                self.candidate_state(task)
            elif initial:
                paths = list(task['baseline'])
                contents, current_modes = workspace_context.read_source(task, paths)
                require(contents == task['baseline'], 'SOURCE_CHANGED')
                modes = self.source_modes(task)
                require(current_modes == modes, 'SOURCE_CHANGED')
                ws.materialize(self.candidate(ident), task['baseline'], modes)
            self._active(ident, version)
            require(self.launch is not None, 'EXECUTOR_NOT_CONFIGURED')
            self.launch(self.store.load(ident))
        except Exception as error:
            def failed(t):
                if t['status'] in ACTIVE | {'CANCEL_REQUESTED'}:
                    self._settle_development_time(t)
                if t['status'] == 'CANCEL_REQUESTED':
                    t.update(status='PROCESS_TERMINATED', process_status='PROCESS_TERMINATED')
                elif t['status'] in ACTIVE:
                    uncertain = str(error) == 'EXECUTOR_START_UNCONFIRMED'
                    t.update(status='TERMINATION_UNKNOWN' if uncertain else 'FAILED',
                        process_status='TERMINATION_UNKNOWN' if uncertain else 'PROCESS_TERMINATED', error=str(error)[:300])
            self.store.update(ident, failed, version=version, event='start-stopped')
            raise

    @staticmethod
    def _actor(task, actor):
        require(actor in ('human', 'delegated-operator'), 'INVALID_ACTOR')
        require(actor != 'delegated-operator' or task['source']['kind'] == 'delegated-operator', 'DELEGATION_SOURCE_REQUIRED')
        return actor

    def approve(self, session, ident, version, *, actor='human'):
        return self._approve(session, ident, version, actor, lock=False)

    def lock_goal(self, session, ident, version, *, actor='human'):
        return self._approve(session, ident, version, actor, lock=True)

    def _approve(self, session, ident, version, actor, *, lock, authorize=None):
        def approved(t):
            require(not t.get('case_only'), 'CASE_MAIL_APPROVAL_REQUIRED')
            require(not t.get('project_plan') or authorize is not None, 'PROJECT_TEAM_PREVIEW_REQUIRED')
            if authorize is not None:
                authorize(t)
            if lock:
                require(t['status'] == 'DRAFT', 'STATE_CONFLICT')
                if t.get('_goal_alignment_required'):
                    require('goal_alignment' in t and t['provider'] == goal_alignment.CODEX, 'GOAL_CODEX_REQUIRED')
                require(collab.ready(t), 'GOAL_SPEC_INCOMPLETE')
                spec = collab.clean_spec(t['mode'], t['spec'], t['allowed_commands'], t['allowed_paths'],
                                        general=t.get('workspace_mode') == 'general')
                if t['mode'] == 'full_goal':
                    spec['stages'] = checkpoints.stage_plan(t, spec)
                    t.update(stage_index=0, checkpoint_history=[], stage_diff='', stage_changes=[])
                t.update(locked_spec=spec, locked_version=version, locked_at=time.time())
                if 'goal_alignment' in t:
                    require(t['provider'] == goal_alignment.CODEX, 'GOAL_CODEX_REQUIRED')
                    t['locked_goal_alignment'] = {**copy.deepcopy(t['goal_alignment']), 'version': version}
            else:
                require(t['status'] == 'PROPOSED' and t.get('mode', collab.QUICK) == collab.QUICK, 'STATE_CONFLICT')
            self._actor(t, actor)
            self.preflight('development')
            t['original_scope'] = scope_approval.current(t)
            t.update(approval_actor=self._actor(t, actor), status='RUNNING', process_status='STARTING')
            self._resume_clock(t)
        self.store.update(ident, approved, session=session, version=version, event='goal-locked' if lock else 'approved')
        self._start(ident, version, initial=True)
        return self.snapshot(session, ident)

    def reject(self, session, ident, version):
        def rejected(t):
            require(t['status'] == 'PROPOSED', 'STATE_CONFLICT')
            t['status'] = 'REJECTED'
        return self.public(self.store.update(ident, rejected, session=session, version=version, event='rejected'))

    def reserve_request(self, ident, version, request_id, *, retry_of=None):
        def reserve(t):
            require(t['status'] == 'RUNNING', 'NOT_RUNNING')
            require(time.time() < t['deadline'], 'TASK_DEADLINE')
            require(t['requests_used'] < t['limits']['max_requests'], 'REQUEST_LIMIT')
            require(not any(r['id'] == request_id for r in t['requests']), 'DUPLICATE_REQUEST')
            require(not any(r['status'] in ('reserved', 'inflight', 'unknown') for r in t['requests']), 'REQUEST_UNSETTLED')
            pending = [r for r in t['requests'] if (r.get('retry') or {}).get('status') == 'queued']
            record = {'id': request_id, 'version': version, 'status': 'reserved'}
            if retry_of is not None:
                require(len(pending) == 1 and pending[0]['id'] == retry_of and pending[0]['version'] == version
                        and pending[0]['status'] == 'failed' and pending[0]['retry']['request_id'] == request_id,
                        'INVALID_RETRY_CLAIM')
                pending[0]['retry']['status'] = 'reserved'
                record['retry_of'] = retry_of
            else:
                require(not pending, 'REQUEST_UNSETTLED')
            t['requests'].append(record)
            t['requests_used'] += 1
        return self.store.update(ident, reserve, version=version, event='model-reserved')

    def commit_request(self, ident, version, request_id):
        """Linearization point: after this commit a request may consume quota.

        Cancellation before this point cancels the reservation. After it the
        request is in-flight: the provider may finish even if the worker stops.
        """
        def commit(t):
            until = (t.get('_team_auth') or {}).get('until')
            require(until is None or time.time() < until, 'TASK_DEADLINE')
            require(t['status'] == 'RUNNING' and time.time() < t['deadline'], 'NOT_RUNNING')
            record = next((r for r in t['requests'] if r['id'] == request_id and r['version'] == version), None)
            require(record is not None and record['status'] == 'reserved', 'REQUEST_NOT_RESERVED')
            if record.get('retry_of') is not None:
                previous = next(r for r in t['requests'] if r['id'] == record['retry_of'])
                require(previous['retry']['status'] == 'reserved' and previous['retry']['request_id'] == request_id,
                        'INVALID_RETRY_CLAIM')
                previous['retry']['status'] = 'dispatched'
            record.update(status='inflight', committed_at=time.time(),
                          broker_request_id=None, broker_project_id=None, broker_usage_id=None)
        return self.store.update(ident, commit, version=version, event='model-dispatch-committed')

    def finish_request(self, ident, version, request_id, status, *, usage=None):
        require(status in ('completed', 'failed', 'unknown'), 'INVALID_REQUEST_STATUS')
        reported = model_ledger.token_usage(usage)
        def finish(t):
            record = next((r for r in t['requests'] if r['id'] == request_id and r['version'] == version), None)
            require(record is not None and record['status'] == 'inflight', 'REQUEST_NOT_INFLIGHT')
            record['status'] = status
            if reported is not None:
                record['usage'] = reported
        self.store.update(ident, finish, version=version, event='model-settled')

    def budget(self, ident, version):
        task = self.store.load(ident)
        require(task['approval_version'] == version, 'VERSION_CONFLICT')
        seconds = task['limits']['max_seconds'] - execution_clock.used(task)
        return {'requests_used': task['requests_used'], 'max_requests': task['limits']['max_requests'],
            'requests_remaining': max(0, task['limits']['max_requests'] - task['requests_used']),
            'seconds_remaining': max(0, int(seconds))}

    def tool(self, ident, version, args):
        task = self._active(ident, version)
        require(task['status'] == 'RUNNING', 'NOT_RUNNING')
        require(isinstance(args, dict), 'INVALID_WORKSPACE_TOOL')
        workspace_context.reject_authority(args)
        if 'reference_id' in args:
            return workspace_context.tool(task, args)
        action = args.get('action'); name = args.get('path')
        workspace_context.check_targets(task, [name])
        directory = self.task_workspace(task)
        if action == 'read':
            readable = checkpoints.read_paths(task) if checkpoints.current(task) is not None else task['baseline']
            require(name in readable, 'READ_NOT_ALLOWED')
            return {'path': name, 'content': ws.read(directory, name)}
        if action == 'search':
            query = args.get('query')
            require(isinstance(query, str) and 0 < len(query) <= 200, 'INVALID_QUERY')
            readable = checkpoints.read_paths(task) if checkpoints.current(task) is not None else list(task['baseline'])
            require(name is None or name in readable, 'READ_NOT_ALLOWED')
            rows = []
            files = [name] if name is not None else readable
            for path, content in (ws.snapshot(directory, files) if files else {}).items():
                rows.extend({'path': path, 'line': i + 1, 'text': line[:500]} for i, line in enumerate((content or '').splitlines()) if query.casefold() in line.casefold())
            return {'matches': rows[:80], 'truncated': len(rows) > 80}
        if action == 'publish_image':
            def publish(t):
                require(t['status'] == 'RUNNING' and time.time() < t['deadline'], 'NOT_RUNNING')
                artifacts.publish_image(t, name, args.get('content'))
            self.store.update(ident, publish, version=version, event='image-delivered')
            return {'path': name, 'published': True}
        if action in ('edit', 'replace', 'replace_many'):
            require(name in checkpoints.allowed_paths(task), 'WRITE_NOT_ALLOWED')
            # The SQLite lock also serializes cancellation against writes.
            reply = {'path': name, 'written': True}

            def edit(t):
                require(t['status'] == 'RUNNING' and time.time() < t['deadline'], 'NOT_RUNNING')
                require(name in checkpoints.allowed_paths(t), 'WRITE_NOT_ALLOWED')
                before = ws.snapshot(directory, list(t['baseline']))
                self._require_document_scope(t, before)
                content = args.get('content')
                if action in ('replace', 'replace_many'):
                    edits = args.get('edits') if action == 'replace_many' else [{'old_text': args.get('old_text'), 'new_text': args.get('new_text')}]
                    require(isinstance(edits, list) and 1 <= len(edits) <= 16, 'INVALID_EDITS')
                    content = before[name]
                    for item in edits:
                        require(isinstance(item, dict) and set(item) == {'old_text', 'new_text'}, 'INVALID_EDITS')
                        old, new = item['old_text'], item['new_text']
                        require(isinstance(old, str) and old and isinstance(content, str)
                            and content.count(old) == 1, 'REPLACEMENT_NOT_UNIQUE')
                        require(isinstance(new, str) and len(new.encode()) <= ws.MAX_FILE, 'INVALID_FILE_CONTENT')
                        content = content.replace(old, new, 1)
                        require(len(content.encode()) <= ws.MAX_FILE, 'INVALID_FILE_CONTENT')
                planned = {**before, name: content}
                require(isinstance(content, str) and sum(len((v or '').encode()) for v in planned.values()) <= ws.MAX_TOTAL, 'TOTAL_SIZE_LIMIT')
                if t.get('workspace_mode') == 'general':
                    general_goal.validate_content(name, content)
                    require(sum(len((value or '').encode()) for value in planned.values()) <= artifacts.MAX_CAPTURE_BYTES,
                            'ARTIFACT_CAPTURE_SIZE_LIMIT')
                ws.write(directory, name, content)
                if notice := check_reset_notice(t):
                    reply['warning'] = notice
                t['checks'] = []
            self.store.update(ident, edit, version=version, event='candidate-edited')
            return reply
        raise ValueError('TOOL_ACTION_NOT_ALLOWED')

    def request_check(self, ident, version, command_id):
        request = {'id': uuid.uuid4().hex, 'command_id': command_id, 'version': version, 'decision': 'pending'}
        def pending(t):
            self._repo_required(t)
            require(t['status'] == 'RUNNING' and time.time() < t['deadline'], 'NOT_RUNNING')
            command = next((c for c in checkpoints.allowed_commands(t) if c['id'] == command_id), None)
            require(command is not None, 'COMMAND_NOT_ALLOWED')
            request['argv'] = command['argv']
            request['requested_at'] = time.time()
            self._settle_development_time(t, request['requested_at'])
            t['permissions'].append(request.copy())
            t['status'] = 'WAITING_APPROVAL'
        self.store.update(ident, pending, version=version, event='check-awaiting-approval')
        return request

    def decide_check(self, session, ident, version, request_id, allow, *, actor='human'):
        require(type(allow) is bool, 'INVALID_DECISION')
        def decide(t):
            require(t['status'] == 'WAITING_APPROVAL', 'STATE_CONFLICT')
            request = next((p for p in t['permissions'] if p['id'] == request_id and p['version'] == version), None)
            require(request is not None and request['decision'] == 'pending', 'PERMISSION_NOT_PENDING')
            request['decision_actor'] = self._actor(t, actor)
            request['decision'] = 'allowed' if allow else 'denied'
            self._resume_clock(t)
            t['status'] = 'RUNNING'
        return self.public(self.store.update(ident, decide, session=session, version=version, event='check-decision'))

    def check_decision(self, ident, request_id):
        return next(p['decision'] for p in self.store.load(ident)['permissions'] if p['id'] == request_id)

    def record_check(self, ident, version, command_id, result, *, tested_fingerprint=None):
        def record(t):
            require(t['status'] in ('RUNNING', 'REVIEW'), 'NOT_RUNNING')
            require(any(c['id'] == command_id for c in checkpoints.allowed_commands(t)), 'COMMAND_NOT_ALLOWED')
            _, _, fingerprint = self.candidate_state(t)
            require(tested_fingerprint is None or tested_fingerprint == fingerprint, 'CHECK_CHANGED_CANDIDATE')
            t['checks'] = [c for c in t['checks'] if c['id'] != command_id]
            t['checks'].append({'id': command_id, 'version': version, 'fingerprint': fingerprint,
                'exit_code': result.get('exit_code'), 'stdout': result.get('stdout', '')[:16000],
                'stderr': result.get('stderr', '')[:16000], 'code': result.get('code', '')})
        self.store.update(ident, record, version=version, event='check-result')

    _settle_development_time = staticmethod(execution_clock.freeze)
    _resume_clock = staticmethod(execution_clock.resume)

    def settle(self, ident, version, *, native_session, text, success, code=None):
        def settled(t):
            require(t['status'] in ACTIVE | {'CANCEL_REQUESTED'}, 'STATE_CONFLICT')
            self._settle_development_time(t)
            after, changes, fingerprint = self.candidate_state(t)
            if success and t.get('_team_auth'):
                require(t['team'].get('fingerprint') == fingerprint
                        and t['team'].get('state') == 'verified', 'TEAM_CANDIDATE_CHANGED')
            t.update(self.round_diff_fields(t, after))
            unknown = any(r['status'] in ('inflight', 'unknown') for r in t['requests'])
            if t['status'] == 'CANCEL_REQUESTED':
                t['status'] = 'TERMINATION_UNKNOWN' if unknown else 'PROCESS_TERMINATED'
            else:
                t['status'] = 'TERMINATION_UNKNOWN' if unknown else 'REVIEW' if success else 'FAILED'
            t.update(native_session=native_session or t['native_session'], summary=str(text)[:8000],
                diff=ws.diff(t['baseline'], after), changes=changes,
                candidate_fingerprint=fingerprint, process_status='PROCESS_TERMINATED')
            if checkpoints.current(t) is not None:
                t.update(checkpoints.stage_delta(t, after))
                if t['status'] == 'REVIEW' and t['stage_index'] + 1 < len(t['locked_spec']['stages']):
                    t.update(status=checkpoints.WAITING, checkpoint=checkpoints.receipt(t, version, fingerprint), deadline=None)
            if t['status'] in ('REVIEW', 'FAILED') and not checkpoints.intermediate(t):
                artifacts.capture(t, after)
            if code and not success:
                t['error'] = str(code)[:200]
        return self.store.update(ident, settled, version=version,
            event=lambda t: 'checkpoint-ready' if t['status'] == checkpoints.WAITING else 'executor-settled')

    def decide_checkpoint(self, session, ident, version, checkpoint_id, decision, feedback='', *, actor='human'):
        require(actor == 'human', 'CHECKPOINT_REQUIRES_HUMAN')
        require(isinstance(checkpoint_id, str) and checkpoint_id and
                decision in ('next', 'adjust', 'hold'), 'INVALID_DECISION')
        require(isinstance(feedback, str) and len(feedback) <= 8000 and
                bool(feedback.strip()) == (decision == 'adjust'), 'CHECKPOINT_FEEDBACK_REQUIRED')
        feedback = feedback.strip()
        def decide(t):
            require(t['status'] == checkpoints.WAITING and checkpoints.current(t) is not None, 'STATE_CONFLICT')
            receipt = t['checkpoint']
            require(receipt['id'] == checkpoint_id, 'CHECKPOINT_MISMATCH')
            if decision == 'hold':
                if receipt['held']:
                    return False
                t['checkpoint'] = {**receipt, 'held': True, 'held_at': time.time()}
                t['approval_version'] += 1
                return
            if decision == 'next':
                require(receipt['checks_ready'], 'CHECKPOINT_CHECKS_REQUIRED')
            after, _, fingerprint = self.candidate_state(t)
            require(fingerprint == receipt['candidate_fingerprint'], 'CANDIDATE_CHANGED')
            require(t['native_session'] and t['native_session'] == receipt['native_session']
                    and t['process_status'] == 'PROCESS_TERMINATED', 'CHECKPOINT_SESSION_UNSETTLED')
            if decision == 'adjust':
                delta = self._revision_scope(t, feedback)
                self._revision_budget(t, delta['additional_requests'])
                if any(delta[key] for key in ('read_paths', 'allowed_paths', 'allowed_commands', 'additional_requests')):
                    scope_approval.propose(t, delta, feedback, 'checkpoint', after, fingerprint)
                    t['scope_request']['stage_index'] = t['stage_index']
                    return
            self._revision_budget(t)
            self.preflight('development')
            checkpoints.archive(t, decision, feedback, actor)
            if decision == 'next':
                t['stage_index'] += 1
            self._begin_revision(t, feedback, 'checkpoint', actor, after)
        task = self.store.update(ident, decide, session=session, version=version,
            event=lambda t: 'scope-requested' if t['status'] == 'WAITING_SCOPE_APPROVAL' else 'checkpoint-' + decision)
        if task['status'] == 'RUNNING':
            self._start(ident, task['approval_version'], initial=False)
        return self.snapshot(session, ident)

    @staticmethod
    def _revision_budget(t, additional=0):
        require(not any(r['status'] in ('reserved', 'inflight', 'unknown') for r in t['requests']), 'REQUEST_UNSETTLED')
        require(t['requests_used'] < t['limits']['max_requests'] + additional and
                t['seconds_used'] < t['limits']['max_seconds'], 'BUDGET_EXHAUSTED')

    def _begin_revision(self, t, feedback, channel, actor, start_files, manual_source=None):
        if t.pop('_team_auth', None):
            history = t.pop('team')
            if plan := t.pop('project_plan', None):
                history['project_plan'] = plan
            t.setdefault('team_history', []).append(history)
            t['route'] = {'executor': 'opencode', 'reason': '本次修改沿用原卡的開發模型。'}
        document = t.get('document_revision')
        if t.get('workspace_mode') == 'general' and manual_source:
            paths = manual_source['artifact_paths']
            require(len(paths) == 1 and paths[0] in checkpoints.stage_allowed_paths(t),
                    'GENERAL_GOAL_SINGLE_DOCUMENT_REQUIRED')
            document = {'path': paths[0], 'review_id': manual_source['review_id'],
                        'decision_id': manual_source['decision_id'], 'from_version': t['approval_version']}
        if document:
            carried_metadata, carried_snapshot = artifacts.carry(t, document['path'])
            carried_reviews = manual_reviews.carry(t, document['path'])
        collab.archive_round(t)
        t['approval_actor'] = self._actor(t, actor)
        t['approval_version'] += 1
        if feedback and 'locked_goal_alignment' in t:
            t['goal_delivery_needs_confirmation'] = True
        now = time.time()
        t['feedback'].append({'version': t['approval_version'], 'text': feedback,
                              'source': t['source'], 'channel': channel, 'at': now,
                              **({'manual_review': manual_source} if manual_source else {})})
        if t.get('verification'):
            t.setdefault('verification_history', []).append(t.pop('verification'))
        t.update(status='RUNNING', checks=[], permissions=[], completion=None, diff='', changes=[], artifacts=[],
                 round_start_files=start_files, round_diff='', round_changes=[], process_status='STARTING', worker=None, error=None)
        if document:
            t.update(document_revision=document, artifacts=carried_metadata, _artifact_snapshot=carried_snapshot,
                     _artifact_revision_reviews=carried_reviews)
        self._resume_clock(t, now)

    def open_artifact(self, session, ident, version, path, digest):
        task = self.store.load(ident, session)
        return artifacts.open_preview(task, version, path, digest)

    def decide_manual(self, session, ident, version, review_id, review_token, verdict, comment='', *, actor='human'):
        require(actor == 'human', 'MANUAL_REVIEW_REQUIRES_HUMAN')
        def decide(t):
            require(t['status'] == 'REVIEW' and not checkpoints.intermediate(t), 'STATE_CONFLICT')
            _, _, fingerprint = self.candidate_state(t)
            require(fingerprint == t.get('candidate_fingerprint'), 'CANDIDATE_CHANGED')
            return manual_reviews.record(t, review_id, review_token, verdict, comment)
        return self.public(self.store.update(ident, decide, session=session, version=version, event='manual-review'))

    def revise_manual(self, session, ident, version, review_id, review_token, *, actor='human'):
        require(actor == 'human', 'MANUAL_REVIEW_REQUIRES_HUMAN')
        return self._revise(session, ident, version, '', actor, False, None, (review_id, review_token))

    def revise_saved_document(self, session, ident, version, review_id, review_token, comment, *, actor='human'):
        require(actor == 'human', 'MANUAL_REVIEW_REQUIRES_HUMAN')
        require(isinstance(comment, str) and comment.strip() and len(comment) <= 2000, 'FEEDBACK_REQUIRED')

        def revision(t):
            delivery = t.get('integration') or {}
            require(t.get('workspace_mode') == 'general' and t['status'] == 'ACCEPTED' and
                    delivery.get('kind') == 'profile_delivery' and delivery.get('status') == 'APPLIED' and
                    delivery.get('approval_version') == version and not checkpoints.intermediate(t), 'STATE_CONFLICT')
            require(t['native_session'] and t['process_status'] == 'PROCESS_TERMINATED',
                    'DOCUMENT_REVISION_SESSION_UNSETTLED')
            after, _, fingerprint = self.candidate_state(t)
            require(fingerprint == t.get('candidate_fingerprint'), 'CANDIDATE_CHANGED')
            row = manual_reviews.item_result(t, review_id)
            require(row['review_token'] == review_token, 'MANUAL_REVIEW_STALE')
            require(row['result'] == 'passed' and
                    row['evidence'] in (t.get('completion') or {}).get('manual_reviews', []), 'MANUAL_REVIEWS_REQUIRED')
            self._revision_budget(t)
            self.preflight('development')
            artifacts.archive_delivery(t)
            manual_reviews.record(t, review_id, review_token, 'changes_requested', comment)
            returned = manual_reviews.item_result(t, review_id)
            message, source = manual_reviews.revision(t, review_id, returned['review_token'])
            t['integration'] = None
            self._begin_revision(t, message, 'manual_review', actor, after, source)

        task = self.store.update(ident, revision, session=session, version=version,
                                 event='saved-document-revision-approved')
        self._start(ident, task['approval_version'], initial=False)
        return self.snapshot(session, ident)

    def revise(self, session, ident, version, feedback, *, actor='human', conversation_input=False, scope=None):
        require(isinstance(feedback, str) and 0 < len(feedback.strip()) <= 8000, 'FEEDBACK_REQUIRED')
        return self._revise(session, ident, version, feedback.strip(), actor, conversation_input, scope, None)

    def _revise(self, session, ident, version, feedback, actor, conversation_input, scope, manual_request):
        channel = 'manual_review' if manual_request else 'conversation' if conversation_input else 'card'
        def revision(t):
            require(t['status'] in ('REVIEW', 'FAILED'), 'STATE_CONFLICT')
            if conversation_input:
                observed = t.get('review_input') or {}
                require(t['status'] == 'REVIEW' and t.get('mode', collab.QUICK) == collab.QUICK
                        and observed.get('turn_id') and observed.get('version') == version
                        and observed.get('hash') == hashlib.sha256(feedback.encode()).hexdigest(),
                        'REVIEW_INPUT_MISMATCH')
            self._actor(t, actor)
            general = t.get('workspace_mode') == 'general'
            if general:
                require(manual_request or t['status'] == 'FAILED', 'GENERAL_GOAL_MANUAL_REVISION_REQUIRED')
                if manual_request or t.get('document_revision'):
                    require(actor == 'human', 'MANUAL_REVIEW_REQUIRES_HUMAN')
                    require(t['native_session'] and t['process_status'] == 'PROCESS_TERMINATED',
                            'DOCUMENT_REVISION_SESSION_UNSETTLED')
            after, _, fingerprint = self.candidate_state(t)
            message, source = feedback, None
            if manual_request:
                require(t['status'] == 'REVIEW' and not checkpoints.intermediate(t), 'STATE_CONFLICT')
                require(fingerprint == t.get('candidate_fingerprint'), 'CANDIDATE_CHANGED')
                message, source = manual_reviews.revision(t, *manual_request)
            staged = checkpoints.current(t) is not None
            delta = self._revision_scope(t, message, scope)
            self._revision_budget(t, delta['additional_requests'])
            t.pop('review_input', None)
            if any(delta[k] for k in ('read_paths', 'allowed_paths', 'allowed_commands', 'additional_requests')):
                if t.get('candidate_fingerprint'):
                    require(fingerprint == t['candidate_fingerprint'], 'CANDIDATE_CHANGED')
                scope_approval.propose(t, delta, message, channel, after, fingerprint)
                if source:
                    t['scope_request']['manual_review'] = source
                if staged:
                    t['scope_request']['stage_index'] = t['stage_index']
                return
            self.preflight('development')
            self._begin_revision(t, message, channel, actor, after, source)
        task = self.store.update(ident, revision, session=session, version=version,
            event=lambda t: 'scope-requested' if t['status'] == 'WAITING_SCOPE_APPROVAL' else 'revision-approved')
        if task['status'] == 'RUNNING':
            self._start(ident, task['approval_version'], initial=False)
        return self.snapshot(session, ident)

    def decide_scope(self, session, ident, version, request_id, allow, *, actor='human'):
        require(type(allow) is bool and isinstance(request_id, str) and request_id, 'INVALID_DECISION')
        require(actor == 'human', 'SCOPE_REQUIRES_HUMAN')
        def decide(t):
            require(t['status'] in ('WAITING_SCOPE_APPROVAL', 'SCOPE_APPROVED', 'SCOPE_RECOVERY_REQUIRED'), 'STATE_CONFLICT')
            request = t['scope_request']
            require(request['id'] == request_id and request['version'] == version, 'SCOPE_REQUEST_MISMATCH')
            self._actor(t, actor)
            if t['status'] in ('SCOPE_APPROVED', 'SCOPE_RECOVERY_REQUIRED'):
                require(allow and request['status'] == 'approved', 'SCOPE_ALREADY_APPROVED')
                return False
            if allow:
                self._revision_budget(t, request['added']['additional_requests'])
                self.preflight('development')
                _, _, fingerprint = self.candidate_state(t)
                require(fingerprint == request['candidate_fingerprint'], 'CANDIDATE_CHANGED')
                seed = scope_approval.source_seed(t, request['added'])
                require(ws.fingerprint(seed) == request['source_fingerprint'], 'SOURCE_CHANGED')
                scope_approval.grant(t, seed)
            else:
                t.update(status=request['return_status'], scope_request=None)
            request.update(status='approved' if allow else 'rejected', actor=actor, decided_at=time.time())
            t.setdefault('scope_history', []).append(copy.deepcopy(request))
        self.store.update(ident, decide, session=session, version=version,
                          event='scope-approved' if allow else 'scope-rejected')
        if allow:
            def resume(t):
                request = t['scope_request']
                require(t['status'] in ('SCOPE_APPROVED', 'SCOPE_RECOVERY_REQUIRED') and request['id'] == request_id, 'STATE_CONFLICT')
                if 'stage_index' in request:
                    require(request['stage_index'] == t['stage_index'], 'CHECKPOINT_MISMATCH')
                self.preflight('development')
                try:
                    after = scope_approval.hydrate(t, self.candidate(ident))
                except ValueError as error:
                    t.update(status='SCOPE_RECOVERY_REQUIRED', scope_resume_error=str(error))
                    return
                t.pop('scope_resume_error', None)
                if 'stage_index' in request:
                    checkpoints.grant(t, request['added'])
                    if request['channel'] == 'checkpoint':
                        checkpoints.archive(t, 'adjust', request['feedback'], request['actor'])
                self._begin_revision(t, request['feedback'], request['channel'], request['actor'], after,
                                     request.get('manual_review'))
                t['scope_request'] = None
            task = self.store.update(ident, resume, session=session, version=version,
                event=lambda t: 'scope-recovery-required' if t['status'] == 'SCOPE_RECOVERY_REQUIRED' else 'approved-scope-resumed')
            if task['status'] == 'RUNNING':
                self._start(ident, task['approval_version'], initial=False)
        return self.snapshot(session, ident)

    def accept(self, session, ident, version, *, actor='human'):
        def accept(t):
            require(t['status'] == 'REVIEW', 'STATE_CONFLICT')
            require(not checkpoints.intermediate(t), 'CHECKPOINT_DECISION_REQUIRED')
            _, _, fingerprint = self.candidate_state(t)
            require(fingerprint == t.get('candidate_fingerprint'), 'CANDIDATE_CHANGED')
            signatures = collab.require_acceptance(t)
            require(not any(r['status'] in ('inflight', 'unknown') for r in t['requests']), 'REQUEST_UNSETTLED')
            verification = t.get('verification') or {}
            verified = (verification.get('status') == 'PASSED' and
                verification.get('approval_version') == version and verification.get('fingerprint') == fingerprint)
            if t.get('team') and (t.get('project_plan') or not verified):
                from .team_evidence import verified as team_verified
                require(team_verified(t), 'TEAM_EVIDENCE_REQUIRED')
            delivery = bool(t.get('artifacts'))
            source_apply_required = bool(t['changes']) and t.get('workspace_mode') != 'general'
            open_items = [] if delivery and not source_apply_required else ['原始專案尚未套用；其他待決事項請核對執行器摘要。']
            t['status'] = 'ACCEPTED'
            t['completion'] = {'changed_files': t['changes'], 'tests': copy.deepcopy(t['checks']),
                **({'manual_reviews': signatures} if signatures else {}),
                **({'artifacts': copy.deepcopy(t['artifacts']), 'source_apply_required': source_apply_required} if delivery else {}),
                'verification': copy.deepcopy(verification) if verified else None,
                'execution_outcome': 'operator-verified-candidate' if verified else 'executor-completed',
                'open_items': open_items,
                'source': {**t['source'], 'objective_id': ident, 'approval_version': version},
                'decision': self._actor(t, actor) + '-accepted-candidate', 'accepted_at': time.time(), 'source_repo_modified': False}
            if t.get('workspace_mode') == 'general':
                # The signed version and its immutable previews are committed in the same transaction.
                published = {}
                for item in t['artifacts']:
                    artifacts.open_preview(t, version, item['path'], item['sha256'])
                    published[item['path']] = item['sha256']
                t['integration'] = {'kind': 'profile_delivery', 'status': 'APPLIED', 'approval_version': version,
                                    'artifact_sha256': published, 'applied_at': t['completion']['accepted_at']}
        return self.public(self.store.update(ident, accept, session=session, version=version, event='accepted'))

    @staticmethod
    def _request_stop(t):
        if t.get('_team_auth'):
            t['cancel_requested'] = True
        t['status'] = 'CANCEL_REQUESTED'
        for record in t['requests']:
            if (record.get('retry') or {}).get('status') in ('queued', 'reserved'):
                record['retry']['status'] = 'cancelled'
            if record['status'] == 'reserved':
                record['status'] = 'cancelled'

    def expire_if_running(self, ident, version):
        # A pending permission may have frozen the clock since the monitor's observation.
        def expire(t):
            if t['approval_version'] != version or t['status'] != 'RUNNING' or time.time() < t['deadline']:
                return False
            self._request_stop(t)
        return self.store.update(ident, expire, event='development-deadline')

    def cancel(self, session, ident, version):
        def cancel(t):
            require(t['status'] in ACTIVE | {'VERIFYING', 'CANCEL_REQUESTED'}, 'STATE_CONFLICT')
            self._request_stop(t)
        return self.public(self.store.update(ident, cancel, session=session, version=version, event='cancel-requested'))

    def preview_apply(self, session, ident, version):
        self._repo_required(self.store.load(ident, session))
        from .integration import preview
        return preview(self, session, ident, version)

    def preview_verify(self, session, ident, version):
        self._repo_required(self.store.load(ident, session))
        from .verification import preview
        return preview(self, session, ident, version)

    def verify(self, session, ident, version, token, *, actor='human'):
        self._repo_required(self.store.load(ident, session))
        from .verification import begin
        return begin(self, session, ident, version, token, actor)

    def apply(self, session, ident, version, token, *, actor='human'):
        self._repo_required(self.store.load(ident, session))
        from .integration import apply
        return apply(self, session, ident, version, token, actor)

    def rollback(self, session, ident, version, apply_id, *, actor='human'):
        self._repo_required(self.store.load(ident, session))
        from .integration import rollback
        return rollback(self, session, ident, version, apply_id, actor)

    def terminated(self, ident, version, *, confirmed, guard=None, last_observation=None):
        def terminal(t):
            # Reconciliation rechecks the owner while holding the task lock.
            # A stale read cannot terminate a newly started verifier or worker.
            require(guard is None or guard(t), 'TERMINATION_OBSERVATION_STALE')
            require(t['status'] in ACTIVE | {'VERIFYING', 'CANCEL_REQUESTED', 'TERMINATION_UNKNOWN'}, 'STATE_CONFLICT')
            verifying = (t.get('verification') or {}).get('status') == 'RUNNING'
            # A development stop leaves these states exactly once per version.
            # Later reconciliation and the separate verifier cannot charge it again.
            if t['status'] in ACTIVE | {'CANCEL_REQUESTED'} and not verifying:
                self._settle_development_time(t, last_observation)
                if last_observation is not None:
                    t['clock_observation'] = {'kind': 'last-confirmed-active', 'at': last_observation}
            for record in t['requests']:
                if (record.get('retry') or {}).get('status') in ('queued', 'reserved'):
                    record['retry']['status'] = 'cancelled'
                if record.get('retry_of') and record['status'] == 'reserved':
                    record['status'] = 'cancelled'
            unknown = any(r['status'] in ('inflight', 'unknown') for r in t['requests'])
            # Never turn an explicit stop, verifier exit or uncertain dispatch into a resume action.
            if (confirmed and not unknown and t['status'] == 'RUNNING' and t.get('project_plan')
                    and (t.get('_team_auth') or {}).get('progress') and t.get('team', {}).get('state') == 'running'):
                t['team']['interrupted'] = True
            t['process_status'] = 'PROCESS_TERMINATED' if confirmed else 'TERMINATION_UNKNOWN'
            t['status'] = 'PROCESS_TERMINATED' if confirmed and not unknown else 'TERMINATION_UNKNOWN'
            if verifying:
                t['verification'].update(status='CANCELLED' if confirmed and not unknown else 'TERMINATION_UNKNOWN', finished_at=time.time())
        return self.store.update(ident, terminal, version=version, event='termination-recorded')
