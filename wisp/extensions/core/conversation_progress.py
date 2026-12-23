"""Short, display-only hints from the latest task in a conversation."""

import json

from .progress_text import check_counts, describe_delivery


_STATUS_HINTS = {
    'DRAFT': '任務草稿',
    'PROPOSED': '等你批准任務',
    'WAITING_APPROVAL': '等你批准驗收命令',
    'WAITING_SCOPE_APPROVAL': '等你批准範圍',
    'WAITING_CHECKPOINT': '等你確認階段成果',
    'SCOPE_APPROVED': '已批准範圍，可繼續',
    'SCOPE_RECOVERY_REQUIRED': '範圍待核對',
    'RUNNING': '正在執行',
    'VERIFYING': '正在驗證',
    'REVIEW': '等你確認修改',
    'ACCEPTED': '已接受，尚未套回本機',
    'CANCEL_REQUESTED': '正在停止',
    'PROCESS_TERMINATED': '已停止',
    'TERMINATION_UNKNOWN': '執行結果待確認',
    'FAILED': '未完成',
    'REJECTED': '已拒絕',
}

_TEAM_HINTS = {
    'TERMINATION_UNKNOWN': '執行結果待確認，勿重送',
    'FAILED': '訂閱額度不足，請查看原卡',
    'PROCESS_TERMINATED': '分工已中斷，請查看原卡',
}

_PENDING_HINTS = {
    'APPLYING': '套回結果待確認',
    'ROLLING_BACK': '撤回結果待確認',
}

_CONFLICT_HINTS = {
    'RECOVERY_REQUIRED': '待核對衝突',
    'CONFLICT': '待處理衝突',
}


def task_rows(conn, sessions):
    """Keep repository fallback order; project checks or a team marker only for the latest row."""
    keys = ','.join('?' for _ in sessions)
    return conn.execute(f"""
        WITH ranked AS (
            SELECT rowid AS seq, row_number() OVER (
                PARTITION BY session
                ORDER BY coalesce(json_extract(body,'$.updated_at'),0) DESC, rowid DESC
            ) AS recency
            FROM tasks WHERE session IN ({keys})
        )
        SELECT session, json_extract(body,'$.repo'), coalesce(json_extract(body,'$.updated_at'),0),
               seq, json_extract(body,'$.status'), json_extract(body,'$.integration.status'),
               json_extract(body,'$.integration.kind'),
               json_type(body,'$.completion.source_apply_required')='false',
               CASE WHEN recency=1 AND json_extract(body,'$.status')='REVIEW'
                    AND json_extract(body,'$.integration.status') IS NULL
                    AND json_extract(body,'$.workspace_mode') IS NOT 'general'
                    AND json_extract(body,'$.integration.kind') IS NOT 'profile_delivery'
                    AND json_type(body,'$.completion.source_apply_required') IS NOT 'false'
                    AND json_array_length(body,'$.allowed_commands') > 0
                    -- A legacy goal without a stage index is already on its final scope.
                    AND (json_extract(body,'$.stage_index') IS NULL OR (
                        json_type(body,'$.stage_index')='integer' AND
                        json_extract(body,'$.stage_index') + 1 = json_array_length(body,'$.locked_spec.stages')
                    ))
                    AND NOT EXISTS (
                        SELECT 1 FROM json_each(body,'$.locked_spec.acceptance') AS criterion
                        WHERE criterion.type='object' AND json_extract(criterion.value,'$.type')='manual_review'
                    )
               THEN json_object(
                   'approval_version', CASE WHEN json_type(body,'$.approval_version') IN ('integer','text')
                       THEN json_extract(body,'$.approval_version') END,
                   'candidate_fingerprint', CASE WHEN json_type(body,'$.candidate_fingerprint')='text'
                       THEN json_extract(body,'$.candidate_fingerprint') END,
                   'allowed_commands', (
                       SELECT json_group_array(json_object('id',json_extract(cmd.value,'$.id')))
                       FROM json_each(body,'$.allowed_commands') AS cmd
                       WHERE cmd.type='object' AND json_type(cmd.value,'$.id')='text'
                           AND json_extract(cmd.value,'$.id') <> ''
                   ),
                   'checks', (
                       SELECT json_group_array(json_object(
                           'id',json_extract(result.value,'$.id'),
                           'version',json_extract(result.value,'$.version'),
                           'fingerprint',json_extract(result.value,'$.fingerprint'),
                           -- json_extract alone would turn JSON false into a successful 0.
                           'exit_code',CASE WHEN json_type(result.value,'$.exit_code')='integer'
                               THEN json_extract(result.value,'$.exit_code') END
                       ))
                       FROM json_each(body,'$.checks') AS result
                       WHERE result.type='object' AND json_type(result.value,'$.id')='text'
                           AND json_type(result.value,'$.version') IN ('integer','text')
                           AND json_type(result.value,'$.fingerprint')='text'
                   )
               )
               WHEN recency=1 AND json_extract(body,'$.integration.status') IS NULL
                    AND json_type(body,'$.team')='object'
                    AND (
                        json_extract(body,'$.status')='TERMINATION_UNKNOWN'
                        OR (json_extract(body,'$.status')='FAILED'
                            AND json_extract(body,'$.team.state')='stopped'
                            AND json_extract(body,'$.error')='TEAM_NO_QUOTA')
                        OR (json_extract(body,'$.status')='PROCESS_TERMINATED'
                            AND json_type(body,'$.team.interrupted')='true')
                    )
               THEN 'team_hint' END
        FROM ranked JOIN tasks ON tasks.rowid=ranked.seq
        ORDER BY 3 DESC, id DESC
    """, sessions)


def _review_hint(review):
    passed, required, failed, unknown = check_counts(json.loads(review))
    if unknown:
        return '檢查結果待核對'
    if failed:
        return '檢查未通過'
    if passed < required:
        return '最新修改待驗證'
    return _STATUS_HINTS['REVIEW']


def _hint(status, integration, kind, document, summary, review):
    # Only a complete progress statement is redundant, not a mention in a goal.
    brief = summary.strip().rstrip('。.').rstrip()
    if integration in _CONFLICT_HINTS:
        # The generic pending receipt omits the need to check for conflicts.
        label = _CONFLICT_HINTS[integration]
    else:
        delivery = describe_delivery({
            # Document acceptance is a fallback only when there is no receipt.
            'status': status if integration is None else None,
            'integration': {'status': integration, 'kind': kind},
            'completion': {'source_apply_required': not document},
        })
        if delivery:
            # Provisional briefs may already consist of this exact receipt.
            if brief == delivery['result'].rstrip('。'):
                return None
            label = _PENDING_HINTS.get(integration, delivery['label'])
        elif integration is not None:
            return None
        elif status == 'REVIEW' and review:
            label = _review_hint(review)
        elif review == 'team_hint' and status in _TEAM_HINTS:
            label = _TEAM_HINTS[status]
        else:
            label = _STATUS_HINTS.get(status)
            if status == 'RUNNING' and brief in ('正在執行任務', '正在執行測試'):
                return None
    return label if label != brief else None


class LatestTasks:
    """Index the same batched task rows used by conversation_briefs."""

    def __init__(self):
        self.receipts = {}
        self._progress = {}

    def add(self, session, updated_at, rowid, status, integration, kind, document, review=None):
        # Use the same tie-breaker within a segment and across compactions.
        previous = self.receipts.get(session)
        if previous and previous[:2] >= (updated_at, rowid):
            return
        self.receipts[session] = (updated_at, rowid, integration, kind, document)
        self._progress[session] = (status, review)

    def hint(self, segments, summary):
        session = max((sid for sid in segments if sid in self.receipts),
                      key=lambda sid: self.receipts[sid][:2], default=None)
        if session is None:
            return None
        _, _, integration, kind, document = self.receipts[session]
        status, review = self._progress[session]
        return _hint(status, integration, kind, document, summary, review)
