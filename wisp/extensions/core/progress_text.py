"""Human-facing facts from checks and receipts. These never drive task transitions."""


def check_reset_notice(task):
    """Called on a successful write, immediately before clearing the stored checks."""
    if task.get('checks') and task.get('workspace_mode') != 'general':
        return '這次寫入已清空先前的檢查結果。請在最後一次修改後，用已核准的命令重新驗證最新版本。'
    return None


def check_counts(task):
    """Count only the last matching result per approved command on this candidate."""
    commands = task.get('allowed_commands', [])
    version = task.get('approval_version')
    fingerprint = task.get('candidate_fingerprint')
    current = {row.get('id'): row.get('exit_code') for row in task.get('checks', [])
               if version is not None and row.get('version') == version
               and fingerprint and row.get('fingerprint') == fingerprint}
    passed = failed = 0
    unknown = False
    for command in commands:
        if command['id'] not in current:
            continue
        code = current[command['id']]
        if type(code) is not int:
            unknown = True
        elif code == 0:
            passed += 1
        else:
            failed += 1

    return passed, len(commands), failed, unknown


def check_progress(task, *, manual=False, intermediate=False):
    """Return the existing tests counts and an optional review notice, never executor claims."""
    passed, required, failed, unknown = check_counts(task)
    tests = {'passed': passed, 'required': required}
    if (passed == required or task.get('status') != 'REVIEW' or manual or intermediate
            or task.get('workspace_mode') == 'general' or (task.get('integration') or {}).get('status')):
        return tests, None

    notice = f'最新版本：{passed}/{required} 項檢查通過'
    missing = required - passed - failed
    if missing:
        notice += f'，{missing} 項缺少有效結果'
    if failed:
        notice += f'，{failed} 項失敗'
    if unknown:
        notice += '。請先核對執行紀錄，結果確認前不要重送。'
    elif failed:
        notice += '。請先查看失敗原因，修正後再重驗。'
    else:
        notice += '。請先預覽已核准的命令，再重驗最新版本。'
    return tests, notice


def describe_delivery(task):
    receipt = task.get('integration') or {}
    state = receipt.get('status')
    document = (receipt.get('kind') == 'profile_delivery'
                or (task.get('completion') or {}).get('source_apply_required') is False)
    if state == 'ROLLED_BACK':
        return dict(kind='reverted', label='已撤回', result='已撤回這次修改。',
                    next_step='還能從原任務查看修改和備份。')
    if state in ('APPLYING', 'ROLLING_BACK', 'RECOVERY_REQUIRED'):
        return dict(kind='pending', label='需要核對', result='這次變更的結果還沒確認。',
                    next_step='請先核對原檔和備份，避免覆寫後來的修改。')
    if state == 'APPLIED':
        if document:
            return dict(kind='document', label='文件已保存', result='文件已保存。',
                        next_step='在原任務卡的「交付物」裡點文件名稱就能閱讀。')
        return dict(kind='local', label='已套回本機', result='修改已套回本機專案。',
                    next_step='提交、推送與部署狀態需另行核對。')
    if task.get('status') == 'ACCEPTED' and document:
        return dict(kind='document', label='文件已驗收', result='文件已驗收。',
                    next_step='可以從原任務卡開啟文件。')
    return None
