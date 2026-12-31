"""Format a concise Traditional Chinese summary for joint-development tasks."""

from .team_evidence import verified

_SERVICE_LABELS = (
    ('codex', 'Codex'),
    ('gemini', 'Gemini'),
)
_INTEGRATION_OUTCOMES = {
    'APPLIED': '已套回專案',
    'ROLLED_BACK': '已撤回修改',
    'APPLYING': '正在套回',
    'ROLLING_BACK': '正在撤回',
    'RECOVERY_REQUIRED': '需核對套回狀態',
}
_PLAN_REASONS = {
    'empty': '沒有列出可執行的步驟',
    'size': '回覆為空或超出長度限制',
    'schema': '步驟欄位格式不符',
    'invalid_json': '回覆格式無法解析',
    'goal_length': '步驟說明須在同一行且不超過 300 字',
    'duplicate': '同一個檔案被重複列入',
    'outside_scope': '包含未授權修改的檔案',
    'reserved_test': '把獨立驗收用的測試列為實作步驟',
    'unsafe': '步驟說明未通過內容檢查',
    'dependency': '無法排出相依順序',
}
_STOPPED_REASONS = {
    'TEAM_REGRESSION_REQUIRED': '協作已停止，新增測試無法證明原版缺少這項行為。請檢閱測試。',
    'TEAM_PLAN_INVALID': '規劃已停止，無法在這些檔案內排出可執行步驟。請核對目標。',
    'TEAM_BASELINE_FAILED': '協作已停止，原始版本的檢查無法執行。請核對測試環境。',
    'TEAM_NO_PROGRESS': '協作已停止，修改回到舊版本。請核對測試結果。',
    'TEAM_NO_QUOTA': '協作已停止，沒有可用的訂閱額度。請查看餘額與重置時間。',
    'TEAM_TEST_FAILED': '協作已停止，測試失敗。請在原卡查看失敗項目。',
    'TEAM_INVALID_TOOLS': '協作已停止，收到的修改不符合原卡規格。請核對分工與檔案範圍。',
    'TEAM_CANDIDATE_CHANGED': '協作已停止，候選版本已變動。請重新核對差異。',
    'TEAM_PRIVATE_CONTENT': '協作已停止，內容可能含敏感資料。請先核對分享範圍。',
    'TEAM_CONTEXT_LIMIT': '協作已停止，內容超過上限。請縮小檔案範圍。',
    'TEAM_SCOPE_CHANGED': '協作已停止，工作範圍已變動。請核對原卡的批准版本。',
}
_UNKNOWN_STATUSES = frozenset({'TERMINATION_UNKNOWN', 'UNKNOWN'})
_UNKNOWN_STATES = frozenset({'unknown', 'termination_unknown'})
_STOPPED_STATUSES = frozenset({'FAILED', 'STOPPED', 'CANCELLED', 'CANCELED', 'ABORTED', 'PROCESS_TERMINATED'})
_STOPPED_STATES = frozenset({'stopped', 'failed', 'cancelled', 'canceled', 'aborted'})
_RUNNING_STATUSES = frozenset({'RUNNING', 'PENDING', 'QUEUED'})
_RUNNING_STATES = frozenset({'running', 'in_progress', 'pending', 'queued'})


def _service_label(parts) -> str:
    if not isinstance(parts, list):
        return ''
    seen = {
        service
        for part in parts
        if isinstance(part, dict)
        and isinstance((service := part.get('service')), str)
    }
    names = [label for key, label in _SERVICE_LABELS if key in seen]
    return ' 與 '.join(names)


def _integration_outcome(task: dict) -> str:
    if task['status'] == 'REVIEW':
        return '候選版本可檢閱'
    receipt = task.get('integration')
    if receipt is None:
        return '已接受，尚未套回'
    if not isinstance(receipt, dict):
        return '需核對套回狀態'
    applied = receipt.get('status')
    if applied is None:
        return '已接受，尚未套回'
    if isinstance(applied, str):
        return _INTEGRATION_OUTCOMES.get(applied, '需核對套回狀態')
    return '需核對套回狀態'


def _stopped_summary(task: dict, team) -> str:
    error = task.get('error')
    if error is None and isinstance(team, dict):
        error = team.get('error')
    if error == 'TEAM_PLAN_INVALID' and isinstance(team, dict):
        reason = team.get('plan_error')
        if isinstance(reason, str) and reason in _PLAN_REASONS:
            return '規劃已停止，' + _PLAN_REASONS[reason] + '。請核對原卡。'
    if isinstance(error, str) and error in _STOPPED_REASONS:
        return _STOPPED_REASONS[error]
    return '協作已停止，請核對原卡紀錄'


def _running_repair_round(team) -> int | None:
    repairs = team.get('repairs') if isinstance(team, dict) else None
    if not isinstance(repairs, list) or not repairs or not all(isinstance(repair, dict) for repair in repairs):
        return None
    for index in range(len(repairs), 0, -1):
        if repairs[index - 1].get('state') == 'running':
            return index
    return None


def _batch_label(parts: list, batches) -> str:
    """Show the first unfinished batch only after validating the entire sequence."""
    if not isinstance(batches, list):
        return ''
    expected = 0
    current = None
    for number, batch in enumerate(batches, 1):
        if not isinstance(batch, list) or not batch:
            return ''
        for index in batch:
            if type(index) is not int or index != expected or index >= len(parts):
                return ''
            if current is None and parts[index].get('state') != 'received':
                current = number
            expected += 1
    if expected != len(parts) or current is None:
        return ''
    return f'第 {current}/{len(batches)} 批'


def _worker_labels(parts: list) -> list[str]:
    labels = []
    for key, name in _SERVICE_LABELS:
        work = [part.get('work') for part in parts
                if part.get('state') == 'running' and part.get('service') == key]
        actions = []
        if 'implementation' in work:
            actions.append('實作')
        if 'test' in work:
            actions.append('寫測試')
        if actions:
            labels.append(f'{name} 正在' + '、'.join(actions))
    return labels


def _running_summary(team) -> str:
    planner = team.get('planner') if isinstance(team, dict) else None
    if isinstance(planner, dict) and planner.get('state') == 'running':
        service = _service_label([planner])
        return f'協作進行中，{service} 正在規劃' if service else '協作進行中，正在規劃'

    repair_round = _running_repair_round(team)
    if repair_round is not None:
        service = _service_label([team['repairs'][repair_round - 1]])
        worker = f'{service} ' if service else ''
        return f'協作進行中，{worker}正在進行第 {repair_round} 次修正'

    parts = team.get('parts') if isinstance(team, dict) else None
    if not isinstance(parts, list) or not parts or not all(isinstance(part, dict) for part in parts):
        return '協作進行中，尚無候選結果'
    received = sum(1 for part in parts if part.get('state') == 'received')
    if received == len(parts):
        return '協作進行中，已收回全部修改，正在合併與檢查'

    details = ['協作進行中']
    batch = _batch_label(parts, team.get('batches'))
    if batch:
        details.append(batch)
    progress = f'已收回 {received}/{len(parts)} 份修改'
    line = '，'.join([*details, *_worker_labels(parts), progress])
    return line if len(line) <= 100 else '，'.join([*details, progress])


def brief(task) -> str:
    """Return a short one-line Traditional Chinese summary for a team task."""
    if not isinstance(task, dict) or task.get('team') is None:
        return ''

    team = task.get('team')
    if verified(task):
        services = _service_label(team.get('parts'))
        file_count = len(task.get('changes') or task['allowed_paths'])
        check_count = len(task['allowed_commands'])
        repairs = team.get('repairs')
        repair_note = f'修正 {len(repairs)} 次，' if isinstance(repairs, list) and repairs else ''
        outcome = _integration_outcome(task)
        return f'{services} 協作完成，共 {file_count} 個檔案、{check_count} 項檢查通過，{repair_note}{outcome}'

    status = task.get('status')
    status = status if isinstance(status, str) else ''
    team_state = team.get('state') if isinstance(team, dict) else None
    team_state = team_state if isinstance(team_state, str) else ''

    if status in _UNKNOWN_STATUSES or team_state in _UNKNOWN_STATES:
        return '協作結果不明，請先人工查核，勿重送'
    if status == 'CANCEL_REQUESTED':
        return '正在確認協作是否已停止，勿重送'
    if status == 'VERIFYING':
        return '正在離線重驗協作版本'
    if status in _STOPPED_STATUSES or team_state in _STOPPED_STATES:
        return _stopped_summary(task, team)
    if team_state == 'resuming':
        summary = '協作進行中，正在接續原任務'
        parts = team.get('parts')
        if isinstance(parts, list) and parts and all(isinstance(part, dict) for part in parts):
            received = sum(1 for part in parts if part.get('state') == 'received')
            return f'{summary}，已收回 {received}/{len(parts)} 份修改'
        return summary
    if status in _RUNNING_STATUSES or team_state in _RUNNING_STATES:
        return _running_summary(team)
    return '協作證據無效，未完成驗證'
