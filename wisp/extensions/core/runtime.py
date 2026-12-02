"""Resolve this profile only; no changes to global config or credential files."""
import json
import logging
import re
from pathlib import Path

from . import model_selection
from .service import Service
from .executor import launch_worker, launch_verifier, reconcile
from .provider import HERMES_PROVIDERS, available_sources, direct_api_base_allowed
from .platform_support import assess

RUNTIME_FILE = Path(__file__).with_name('runtime.json')


def seed_chat_layout(plugin_dir):
    """Seed Hermes' native Simple mode once when an enabled Wisp dashboard starts."""
    if plugin_dir.name != 'wisp-core' or plugin_dir.parent.name != 'plugins':
        return
    try:
        import hermes_cli.ui_preferences as preferences
    except ModuleNotFoundError as error:
        if error.name in ('hermes_cli', 'hermes_cli.ui_preferences'):
            return
        raise
    home = plugin_dir.parent.parent.resolve()
    store = preferences.store_path()
    if store.parent != home or home == (Path.home() / '.hermes').resolve():
        return
    # Hermes represents an explicit switch back to Advanced by removing the mode key.
    # Keep a separate marker so reopening this dashboard respects that choice.
    marker = 'hermes.desktop.wispChatDefault.v1'
    try:
        if marker not in preferences.read_preferences(store)['values']:
            preferences.write_preferences({marker: '1', 'hermes.desktop.interfaceMode.v1': 'simple'},
                                          seed=True, path=store)
    except (preferences.PreferencesBusy, preferences.PreferencesError, OSError):
        logging.getLogger(__name__).warning('Wisp could not seed the initial Hermes chat layout.')


def read_runtime():
    try:
        return json.loads(RUNTIME_FILE.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        # An invalid configured runtime is distinct from a missing one. Read-only
        # task history remains available; execution reports a pinned-runtime error.
        return {}


def get_service():
    from hermes_constants import get_hermes_home
    profile_home = get_hermes_home()
    root = profile_home / 'plugin-data' / 'wisp-core'
    service = Service(root)
    service.verify_launch = lambda task: launch_verifier(service, task, hermes_home=profile_home)
    service.execution_support = lambda purpose: assess(read_runtime(), require_runtime=purpose == 'development')
    if read_runtime() is not None:
        service.launch = lambda task: launch_worker(service, task, read_runtime(), hermes_home=profile_home)
    return service


def get_gmail_service():
    from hermes_constants import get_hermes_home
    from .gmail import GmailService
    return GmailService(get_hermes_home())


def get_case_store(service):
    from .case_lifecycle import CaseStore
    return CaseStore(service.store)


def get_case_mail_service(service):
    from .case_mail import CaseMailService
    mail = get_gmail_service()
    return CaseMailService(mail.profile_home, get_case_store(service), gmail=mail)


def snapshots(service, session, ident=None):
    values = [service.store.load(ident, session)] if ident else service.store.list(session)
    for value in values:
        reconcile(service, value)
    snapshot = service.snapshot(session, ident)
    rows = [snapshot] if ident else snapshot
    drafts = [row for row in rows if service.can_select_subscription(row)]
    if drafts:
        try:
            provider, model, effort = current_development_route()
        except (ImportError, ValueError, OSError):
            return snapshot
        if provider == HERMES_PROVIDERS['openai-codex']:
            for draft in drafts:
                draft['subscription_choice'] = {'model':model, 'reasoning_effort':effort}
    return snapshot


def current_session():
    from gateway.session_context import get_session_env
    session = get_session_env('HERMES_SESSION_ID')
    if not session:
        raise ValueError('請先在 Hermes 開啟並儲存這個對話，再交辦 Wisp 任務。')
    return session


def current_development_route(requested_model=None):
    from hermes_cli.config import load_config_readonly
    config = load_config_readonly() or {}
    provider, model = model_selection.source(config)
    route = HERMES_PROVIDERS[provider]
    if provider == 'openai-api' and not direct_api_base_allowed(model.get('base_url') or ''):
        raise ValueError('OPENAI_API_BASE_URL_REFUSED')
    model_selection.require_selection_route(config)
    configured = model.get('default') or model.get('name') or ''
    selected = requested_model or configured
    if not isinstance(selected, str):
        raise ValueError('MODEL_REQUIRED')
    if configured in model_selection.MODELS and selected not in model_selection.MODELS:
        raise ValueError('MODEL_SELECTION_INVALID')
    effort = model_selection.resolve_effort(config, provider, selected) if (
        provider == 'openai-api' or selected in model_selection.MODELS) else None
    return route, selected, effort


save_model_selection = model_selection.save


def current_workspace(session=None, *, service=None):
    from .workspace_picker import WorkspacePicker
    selected_service = service if service is not None else get_service()
    return WorkspacePicker(selected_service.store).selection(session or current_session())


def current_project(session=None):
    primary = current_workspace(session)['primary']
    if primary is None:
        raise ValueError('WORKSPACE_PRIMARY_REQUIRED')
    return primary


def source_status():
    """Configuration is not an authentication or account-quota probe."""
    provider=model=None;config_status='read';selection=None
    try:
        from hermes_cli.config import load_config_readonly
        config=load_config_readonly()
        value=config.get('model',{}) if isinstance(config,dict) else None
        if isinstance(value,dict):
            provider=value.get('provider');model=value.get('default') or value.get('name')
            selection=model_selection.selection(config)
        else:config_status='unavailable'
    except (ImportError,ValueError,OSError):
        config_status='unavailable'
    def identifier(value):
        return value if isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9._/-]{1,128}',value) else None
    return {'hermes_default':{'provider':identifier(provider),'model':identifier(model)},
        'config_status':config_status,'development_sources':available_sources(),'model_selection':selection,
        'authentication_checked':False,'automatic_fallback':False}


def overview(service, session):
    return {'sources':{**source_status(),'executor':'OpenCode','capabilities':service.capabilities()},
        'usage':service.usage(session)}
