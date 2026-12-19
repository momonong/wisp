"""Human-facing facts derived from a receipt. These never drive task transitions."""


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
