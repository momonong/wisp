"""Isolated pinned Hermes renderer, gateway socket and Wisp workbench browser fixture."""

import asyncio
from contextlib import closing
from hashlib import sha256
import importlib
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import sys
from tempfile import gettempdir

from case_browser_fixture import (
    INITIAL_DRAFT, INITIAL_REQUEST, SESSION, SUBJECT, VENDOR, FixtureMailbox, make_app, provider,
)
import case_browser_fixture as mailbox_fixture
from gmail_browser_fixture import provision


TASK = 'b1' * 16
ACTIVE = 'b2' * 16
ARCHIVED = 'b3' * 16
OTHER_SESSION = 'wisp-fixture-v16-active'
ARCHIVED_SESSION = 'wisp-fixture-v16-archived'
FIXTURE_REPLY = '訂單 SC-740 可退款，但須先同意扣除 NT$450 的整新費。請提供原訂單編號。'
NEW_REASON = '也想請您保留線材的現行保固。'


def isolated_profile(profile):
    expected = Path(gettempdir()).resolve()
    if not profile.is_absolute() or not profile.is_relative_to(expected) or profile == expected:
        raise ValueError('Fixture requires an isolated temporary profile')
    return profile


def install_fixture(source, profile):
    backend = profile / 'plugins/wisp-core'
    desktop = profile / 'desktop-plugins/wisp-core'
    shutil.copytree(source / 'wisp/extensions/core', backend)
    desktop.mkdir(parents=True)
    shutil.copyfile(backend / 'desktop/plugin.js', desktop / 'plugin.js')
    return backend


def configure_secretary(source, profile):
    python = os.environ.get('WISP_WORKBENCH_SECRETARY_PYTHON')
    base = os.environ.get('WISP_WORKBENCH_SECRETARY_BASE')
    if not python and not base:
        return
    assert python and base
    settings = profile / 'plugin-data/wisp-core/local-secretary.json'
    adapter = source / 'models/adapters/secretary-v1'
    with os.fdopen(os.open(settings, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as config:
        json.dump({'python':python,'base':base,'adapter':str(adapter),'device':'cpu'}, config)


def fingerprint(profile):
    tables = ('tasks', 'case_lifecycles', 'case_mail_records', 'case_draft_revisions', 'case_draft_history')
    db = profile / 'plugin-data/wisp-core/tasks.sqlite3'
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as conn:
        conn.execute('BEGIN')
        snapshots = {table: conn.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall() for table in tables}
    mailbox = (profile / 'fixture_mailbox.json').read_bytes()
    return {'cases':sha256(json.dumps(snapshots,ensure_ascii=False).encode()).hexdigest(),
            'mailbox':sha256(mailbox).hexdigest(),'sent_count':len(json.loads(mailbox)['sent'])}


def load_fixture_api(backend):
    path = backend / 'dashboard/plugin_api.py'
    spec = importlib.util.spec_from_file_location('wisp_fixture_workbench_api', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def seed(api, mailbox):
    from hermes_state import SessionDB

    store = api.runtime.get_service().store
    cases = api.runtime.get_case_store(api.runtime.get_service())
    mail = api.runtime.get_case_mail_service(api.runtime.get_service())
    with SessionDB(mailbox.state_path.parent / 'state.db') as db:
        for session,title in ((SESSION,SUBJECT),(OTHER_SESSION,'日用燈具換貨追蹤'),(ARCHIVED_SESSION,'旅行轉接頭換貨')):
            if db.get_session(session) is None:
                db.create_session(session, 'desktop')
            db.set_session_title(session, title)
        db.append_message(SESSION, 'user', INITIAL_REQUEST, timestamp=mailbox.clock())
        db.append_message(SESSION, 'assistant', '我已在原案件保存詢問內容。\n\n::wisp-case{id="'+TASK+'"}',
                          timestamp=mailbox.clock())
        db.append_message(SESSION, 'user', '如果店家要扣費，先請對方提供書面依據。不接受兩年綁約，預算上限 600 元。回覆我看過再寄。',
                          timestamp=mailbox.clock() + 60)
        db.append_message(SESSION, 'assistant', '我會保留原信串，草稿會列出費用與保固需要釐清的地方。',
                          timestamp=mailbox.clock() + 60)
        db.append_message(OTHER_SESSION, 'user', '等賣家確認換貨收件日。', timestamp=mailbox.clock())
        db.append_message(ARCHIVED_SESSION, 'user', '換貨完成，保存紀錄。', timestamp=mailbox.clock())
    for task,session,status,title in ((TASK,SESSION,'DRAFT',SUBJECT),
        (ACTIVE,OTHER_SESSION,'DRAFT','日用燈具換貨追蹤'),(ARCHIVED,ARCHIVED_SESSION,'APPLIED','旅行轉接頭換貨')):
        store.create({'objective_id':task,'session_id':session,'status':status,'objective':title})
    first = cases.start(TASK,SESSION,VENDOR,SUBJECT,INITIAL_DRAFT)
    message = first['draft']
    sent = mail.approve_send(TASK,SESSION,message['id'],message['version'])
    assert sent['lifecycle_state'] == 'WAITING_EXTERNAL'
    cases.bind_sent(ACTIVE,OTHER_SESSION,account='desk@example.invalid',thread_id='synthetic-other-thread',
                    message_id='synthetic-other-sent',recipient=VENDOR,subject='日用燈具換貨追蹤')
    mailbox.deliver()
    # Poll only the linked synthetic mailbox. The other card uses its future check.
    mailbox.advance(600)
    reply = mail.check_now(TASK,SESSION)
    assert reply['lifecycle_state'] == 'ACTION_REQUIRED_USER'
    draft = reply['draft']
    assert draft.get('advocacy', {}).get('decision', {}).get('evidence')
    candidate = draft['body'].replace('我會先審閱資料，再決定是否接受任何條件。', NEW_REASON)
    assert candidate != draft['body']
    candidate = candidate.replace('〔請補充〕', '訂單編號為 SC-740。')
    cases.edit_draft(TASK,SESSION,draft['id'],draft['version'],candidate)


async def serve(source, profile, dist):
    from gateway.control_socket import GatewayControlServer
    from gateway.run import GatewayRunner
    from gateway.run_api import stop_gateway_api
    from gateway.run_runtime import start_gateway_runtime_api
    from gateway.session_authority import initialize_session_authority
    from gateway.webapp_listener import register_control_verbs
    import hermes_cli.webapp

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    (profile / 'config.yaml').write_text(
        f'webapp:\n  enabled: true\n  host: 127.0.0.1\n  port: {port}\n'
        'gateway:\n  multiplex_profiles: false\nplugins:\n  enabled:\n    - wisp-core\n'
        'model:\n  provider: custom\n  default: no-inference\n  base_url: http://127.0.0.1:1/v1\n'
        'auxiliary:\n  title_generation:\n    enabled: false\n', encoding='utf-8')
    hermes_cli.webapp.webapp_dist_dir = lambda _: dist
    backend = install_fixture(source,profile)
    mailbox_fixture.REPLY = FIXTURE_REPLY
    mailbox = FixtureMailbox(profile)
    provision(profile)
    with provider(mailbox) as google:
        api = load_fixture_api(backend)
        make_app(api,profile,google,mailbox)
        seed(api,mailbox)
        configure_secretary(source,profile)
        runner = GatewayRunner()
        runner.session_control_server = GatewayControlServer(profile)
        runner.session_runtime_descriptor = {'runtime_protocol':1,'state':'ready','capabilities':[],'served_profiles':[]}
        await initialize_session_authority(runner, profile_id=str(profile), instance_id='isolated-wisp-workbench')
        await start_gateway_runtime_api(runner)
        try:
            register_control_verbs(runner, profile, links_checked=False)
            raw = json.dumps({'protocol':1,'verb':'webapp-launch','id':1,'params':{}}).encode()
            handoff = json.loads(runner.session_control_server.handle_request_line(raw,'fixture-same-user'))
            assert handoff.get('ok') is True
            with os.fdopen(os.open(profile/'browser-handoff.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as fd:
                json.dump({'origin':runner.session_api.api_origin,'launch':handoff['result']['url']},fd)
            await asyncio.to_thread(sys.stdin.buffer.read)
        finally:
            await stop_gateway_api(runner.session_api)


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    if sys.argv[1] == '--fingerprint':
        print(json.dumps(fingerprint(isolated_profile(Path(sys.argv[2])))))
    elif sys.argv[1] == '--append-constraint':
        from hermes_state import SessionDB

        with SessionDB(isolated_profile(Path(sys.argv[2])) / 'state.db') as db:
            db.append_message(SESSION, 'user', '不得把保固縮成半年。')
    else:
        source, profile, dist = map(Path,sys.argv[1:])
        asyncio.run(serve(source,isolated_profile(profile),dist))
