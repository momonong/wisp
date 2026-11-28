"""Profile default shared by new Hermes chats and new Wisp task cards."""
from .provider import CODEX_BASE_URL, HERMES_PROVIDERS, OPENAI_API_BASE_URL, TRANSPORTS, direct_api_base_allowed

MODELS = ('gpt-6.2-sol', 'gpt-6.2-astra')
# The pinned Hermes Responses contract for both GPT-6.2 SKUs.
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')


def source(config):
    model = config.get('model', {})
    slug = model.get('provider') if isinstance(model, dict) else None
    if not isinstance(slug, str) or slug not in HERMES_PROVIDERS:
        raise ValueError('請在 Hermes 明確選用 ChatGPT／Codex 訂閱或 OpenAI API。')
    return slug, model


def require_selection_route(config):
    slug, model = source(config)
    base_url = model.get('base_url') or ''
    if slug == 'openai-api':
        allowed = direct_api_base_allowed(base_url)
    else:
        allowed = isinstance(base_url, str) and base_url.strip().rstrip('/') in ('', CODEX_BASE_URL)
    if not allowed:
        raise ValueError('OFFICIAL_MODEL_ENDPOINT_REQUIRED')
    return slug


def resolve_effort(config, slug, model):
    from hermes_constants import resolve_reasoning_config
    reasoning = resolve_reasoning_config(config, model)
    if reasoning is None:
        return None
    # Same model-specific wire vocabulary Hermes uses for the chat turn.
    from agent.transports.codex import _resolve_reasoning
    params = {'reasoning_config': reasoning, 'provider': slug,
              'base_url': OPENAI_API_BASE_URL if slug == 'openai-api' else CODEX_BASE_URL}
    if slug == 'openai-codex':
        params['is_codex_backend'] = True
    effort, _ = _resolve_reasoning(model, params)
    return effort


def selection(config):
    try:
        slug = require_selection_route(config)
        _, configured = source(config)
    except ValueError:
        return {'current': None, 'models': [], 'reasoning_efforts': []}
    provider = HERMES_PROVIDERS[slug]
    model = configured.get('default') or configured.get('name') or ''
    # This endpoint reflects only the two public SKU identifiers it manages.
    model = model if model in MODELS else None
    return {
        'current': {'provider': provider, 'label': TRANSPORTS[provider].label,
                    'model': model, 'reasoning_effort': resolve_effort(config, slug, model) if model else None},
        'models': list(MODELS), 'reasoning_efforts': list(EFFORTS),
    }


def save(provider, model, effort):
    if model not in MODELS or effort not in EFFORTS:
        raise ValueError('MODEL_SELECTION_INVALID')
    from hermes_cli import config as profile
    from hermes_cli.config_backend import CONFIG_MUTATION_LOCK, ConfigWriteError

    try:
        # Hermes uses these locks for dashboard saves. Read the raw document to
        # preserve unrelated settings and unexpanded environment references.
        with CONFIG_MUTATION_LOCK, profile._CONFIG_LOCK:
            config = profile.load_config_readonly() or {}
            if provider != HERMES_PROVIDERS[require_selection_route(config)]:
                raise ValueError('MODEL_SOURCE_CHANGED')
            raw = profile.require_readable_config_before_write()
            raw_model = raw.get('model')
            raw_agent = raw.get('agent')
            overrides = raw_agent.get('reasoning_overrides') if isinstance(raw_agent, dict) else None
            if not isinstance(raw_model, dict) or (raw_agent is not None and not isinstance(raw_agent, dict)):
                raise ValueError('MODEL_CONFIG_INVALID')
            if overrides is not None and not isinstance(overrides, dict):
                raise ValueError('MODEL_CONFIG_INVALID')
            updated = {**raw, 'model': {**raw_model, 'default': model},
                       'agent': {**(raw_agent or {}), 'reasoning_overrides': {**(overrides or {}), model: effort}}}
            profile.save_config(updated)
            result = selection(profile.load_config_readonly() or {})
            current = result['current'] or {}
            if (current.get('provider'), current.get('model'), current.get('reasoning_effort')) != (provider, model, effort):
                raise ValueError('MODEL_SELECTION_NOT_EFFECTIVE')
            return result
    except (ConfigWriteError, OSError):
        raise ValueError('MODEL_CONFIG_WRITE_FAILED') from None
