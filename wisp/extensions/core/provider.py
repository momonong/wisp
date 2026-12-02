"""Host-owned model transports, separate from the OpenCode worker."""
from email.utils import parsedate_to_datetime
import json
import math
import time
from pathlib import Path

MAX_WIRE = 8 * 1024 * 1024
MAX_ERROR_BODY = 16 * 1024
TEMPORARY_REFUSALS = {
    429: {'rate_limit_exceeded', 'rate_limit_error'},
    503: {'server_is_overloaded', 'server_overloaded', 'overloaded', 'service_unavailable'},
}
WORKER_RESPONSES_URL = 'https://wisp.invalid/v1/responses'
OPENAI_API_BASE_URL = 'https://api.openai.com/v1'
CODEX_BASE_URL = 'https://chatgpt.com/backend-api/codex'
OPENAI_REASONING_EFFORTS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')


def responses_body(data, model, *, reasoning_effort=None):
    if data.get('url') != WORKER_RESPONSES_URL:
        raise ValueError('PROVIDER_ENDPOINT_MISMATCH')
    body = data.get('body')
    if not isinstance(body, dict) or body.get('model') != model or len(json.dumps(body)) > MAX_WIRE:
        raise ValueError('PROVIDER_REQUEST_INVALID')
    body = dict(body, store=False, stream=True)
    body.setdefault('instructions', 'Complete the approved Wisp development goal using the provided scoped tools.')
    if reasoning_effort is not None:
        reasoning = body.get('reasoning') or {}
        if not isinstance(reasoning, dict):
            raise ValueError('PROVIDER_REQUEST_INVALID')
        body['reasoning'] = dict(reasoning, effort=reasoning_effort)
        if reasoning_effort != 'none':
            body.pop('temperature', None)
            body.pop('top_p', None)
    return body


def retry_after_seconds(value, *, now=None):
    if not isinstance(value, str) or not value.isascii() or len(value) > 100:
        return None
    value = value.strip()
    if value.isdigit():
        return int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            return max(0, math.ceil(date.timestamp() - (time.time() if now is None else now)))
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return None


def temporary_refusal(status, raw, retry_after):
    if status not in TEMPORARY_REFUSALS or not isinstance(raw, (bytes, bytearray, str)) or len(raw) > MAX_ERROR_BODY:
        return False
    if raw:
        try:
            error = json.loads(raw).get('error')
        except (ValueError, TypeError, AttributeError, RecursionError):
            return False
        if isinstance(error, dict):
            code = error.get('code') or error.get('type')
            if isinstance(code, str):
                return code in TEMPORARY_REFUSALS[status]
    # Retry-After on a generic proxy 503 cannot establish the fate of the POST.
    return status == 429 and retry_after_seconds(retry_after) is not None


def responses_result(status, headers, raw):
    safe_headers = {'content-type':headers.get('content-type', 'text/event-stream')}
    retry_after = next((value for key, value in headers.items() if key.lower() == 'retry-after'), None)
    minimum = retry_after_seconds(retry_after)
    if status in (429, 503) and minimum is not None:
        safe_headers['retry-after'] = str(minimum)
    result = {'status': status, 'headers': safe_headers, 'body': raw.decode('utf-8', 'replace') if status == 200 else ''}
    if status in TEMPORARY_REFUSALS:
        result['retryable'] = temporary_refusal(status, raw, retry_after)
    return result


class CodexTransport:
    provider_id = 'hermes-openai-codex'
    label = 'ChatGPT／Codex 訂閱'
    protocol = 'responses'

    def __init__(self, model, request=None, *, reasoning_effort=None):
        self.model = model
        self.request = request
        self.reasoning_effort = reasoning_effort

    def __call__(self, data, timeout):
        body = responses_body(data, self.model, reasoning_effort=self.reasoning_effort)
        for key in ('max_output_tokens', 'max_tokens', 'temperature', 'top_p'):
            body.pop(key, None)
        # No URLs, credentials, headers or retries are selected by the model.
        request = self.request
        if request is None:
            from hermes_cli.plugin_provider_requests import credentialed_provider_request
            request = credentialed_provider_request
        response = request('openai-codex', 'POST', f'{CODEX_BASE_URL}/responses',
            json=body, headers={'User-Agent':'Wisp/0.1.4 HermesPlugin', 'originator':'hermes-agent'}, timeout=max(1, min(timeout, 120)))
        if len(response.body) > MAX_WIRE:
            raise ValueError('PROVIDER_RESPONSE_LIMIT')
        return responses_result(response.status, response.headers, response.body)


def direct_api_base_allowed(base_url):
    return isinstance(base_url, str) and base_url.strip().rstrip('/') in ('', OPENAI_API_BASE_URL)


def read_openai_api_key(hermes_home):
    from agent.secret_scope import load_env_file

    # Read only the chosen profile's file. A gateway may be hosting another
    # profile whose exported key must never be used on this task.
    settings = load_env_file(Path(hermes_home) / '.env')
    if not direct_api_base_allowed(settings.get('OPENAI_BASE_URL', '')):
        raise ValueError('OPENAI_API_BASE_URL_REFUSED')
    key = settings.get('OPENAI_API_KEY', '').strip()
    if not key or key.startswith(('sk-or-', 'op://')) or any(c.isspace() for c in key):
        raise ValueError('OPENAI_API_KEY_REQUIRED')
    return key


class OpenAIAPITransport:
    provider_id = 'hermes-openai-api'
    label = 'OpenAI API'
    protocol = 'responses'

    def __init__(self, model, key, *, reasoning_effort=None):
        self.model = model
        self._key = key
        self.reasoning_effort = reasoning_effort

    def __call__(self, data, timeout):
        import httpx

        body = responses_body(data, self.model, reasoning_effort=self.reasoning_effort)
        include = body.get('include') or []
        if not isinstance(include, list):
            raise ValueError('PROVIDER_REQUEST_INVALID')
        if 'reasoning.encrypted_content' not in include:
            # Preserve reasoning across tool turns while responses are stored locally only.
            body['include'] = [*include, 'reasoning.encrypted_content']
        body.pop('max_tokens', None)
        with httpx.Client(timeout=max(1, min(timeout, 120)), trust_env=False) as client:
            with client.stream('POST', f'{OPENAI_API_BASE_URL}/responses', json=body, follow_redirects=False,
                               headers={'Authorization': f'Bearer {self._key}', 'Accept': 'text/event-stream'}) as response:
                raw = bytearray()
                if response.status_code != 200 and response.status_code not in TEMPORARY_REFUSALS:
                    return responses_result(response.status_code, response.headers, raw)
                size_limit = MAX_WIRE if response.status_code == 200 else MAX_ERROR_BODY
                for chunk in response.iter_bytes(chunk_size=min(size_limit, 65536)):
                    raw.extend(chunk)
                    if len(raw) > size_limit:
                        if response.status_code == 200:
                            raise ValueError('PROVIDER_RESPONSE_LIMIT')
                        break
                return responses_result(response.status_code, response.headers, raw)


# Only implemented transports belong here. A configuration or installed CLI
# alone never makes another provider executable, and there is no fallback.
TRANSPORTS = {transport.provider_id: transport for transport in (CodexTransport, OpenAIAPITransport)}
HERMES_PROVIDERS = {'openai-codex': CodexTransport.provider_id, 'openai-api': OpenAIAPITransport.provider_id}


def available_sources():
    return [{'id':key,'label':transport.label,'protocol':transport.protocol}
        for key,transport in TRANSPORTS.items()]


def supports_provider(provider):
    return isinstance(provider,str) and provider in TRANSPORTS


def create_transport(provider, model, *, hermes_home=None, reasoning_effort=None):
    if not supports_provider(provider):
        raise ValueError('PROVIDER_NOT_AVAILABLE')
    if provider == OpenAIAPITransport.provider_id:
        if hermes_home is None:
            from hermes_constants import get_hermes_home
            hermes_home = get_hermes_home()
        return OpenAIAPITransport(model, read_openai_api_key(hermes_home), reasoning_effort=reasoning_effort)
    return TRANSPORTS[provider](model, reasoning_effort=reasoning_effort)
