"""Operator-only controls on the existing authenticated Wisp dashboard."""
import sqlite3

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from typing import Literal

from . import subscriptions, team_development, team_resume


class TeamScope(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    session_id: str
    task_id: str
    version: int


class TeamPreview(TeamScope):
    requested: Literal['codex', 'gemini'] | None = None


class TeamApproval(TeamScope):
    confirmation: dict


class Confirmation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    spec: dict
    selection: dict


class Receipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    session_id: str
    task_id: str
    job: str


def _attempt(operation, *args):
    try:
        return operation(*args, actor='human')
    except subscriptions.Unavailable as error:
        # Only return a fixed local classification. Never reflect the request or upstream error.
        return {'blocked': str(error)}
    except (OSError, ValueError, sqlite3.Error):
        raise HTTPException(status_code=409, detail='CARD_UNAVAILABLE') from None


def mount(router, get_service):
    def get_store():
        return get_service().store

    @router.post('/subscriptions/team/preview')
    def team_preview(data: TeamPreview):
        try:
            return team_development.preview(get_service(), data.session_id, data.task_id,
                                            data.version, requested=data.requested)
        except (ValueError, OSError, sqlite3.Error) as error:
            code = str(error)
            known = ('TEAM_PRIVATE_CONTENT', 'TEAM_CARD_REQUIRED', 'TEAM_SOURCE_TYPE',
                     'TEAM_CONTEXT_LIMIT', 'TEAM_REQUEST_LIMIT')
            return {'blocked': code if code in known else 'TEAM_SCOPE_CHANGED'}

    @router.post('/subscriptions/team/approve')
    def team_approve(data: TeamApproval):
        try:
            result = team_development.approve(get_service(), data.session_id, data.task_id,
                                              data.version, data.confirmation)
            return {'status': result['status']}
        except (ValueError, OSError, sqlite3.Error):
            raise HTTPException(status_code=409, detail='TEAM_CHECK_CARD') from None

    @router.post('/subscriptions/team/resume')
    def resume_team(data: TeamScope):
        try:
            result = team_resume.resume(get_service(), data.session_id, data.task_id,
                                        data.version)
            return {'status': result['status']}
        except (ValueError, OSError, sqlite3.Error):
            raise HTTPException(status_code=409, detail='TEAM_RESUME_UNAVAILABLE') from None

    @router.post('/subscriptions/limits')
    def limits():
        return subscriptions.limits()

    @router.post('/subscriptions/preview')
    def preview(spec: dict):
        return _attempt(subscriptions.preview, get_store(), spec)

    @router.post('/subscriptions/receipt')
    def receipt(data: Receipt):
        try:
            return subscriptions.receipt(get_store(), **data.model_dump())
        except (OSError, ValueError, sqlite3.Error):
            raise HTTPException(status_code=409, detail='CARD_UNAVAILABLE') from None

    @router.post('/subscriptions/send')
    def send(data: Confirmation):
        return _attempt(subscriptions.send, get_store(), data.spec, data.selection)
