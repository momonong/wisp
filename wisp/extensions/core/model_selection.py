"""Profile default shared by new Hermes chats and new Wisp task cards."""
from .provider import CODEX_BASE_URL, HERMES_PROVIDERS, OPENAI_API_BASE_URL, TRANSPORTS, direct_api_base_allowed

MODELS = ('gpt-6.3-astra', 'gpt-6.2-sol', 'gpt-6.2-astra')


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
        return {'current': None}
    provider = HERMES_PROVIDERS[slug]
    model = configured.get('default') or configured.get('name') or ''
    # Reflect the models Wisp can describe in its task overview.
    model = model if model in MODELS else None
    return {
        'current': {'provider': provider, 'label': TRANSPORTS[provider].label,
                    'model': model, 'reasoning_effort': resolve_effort(config, slug, model) if model else None},
    }
