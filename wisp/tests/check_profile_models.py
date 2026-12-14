"""Check installed Wisp routes offline. An explicit probe sends one synthetic request."""
import argparse
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile


CODEX_ASTRA = 'gpt-6.3-astra'


def routes(runtime):
    previous = os.environ.get('HERMES_HOME')
    try:
        with tempfile.TemporaryDirectory(prefix='wisp-model-check-') as temp:
            for provider, name in (('openai-api', 'gpt-6.2-sol'), ('openai-api', 'gpt-6.2-astra'),
                                   ('openai-codex', CODEX_ASTRA)):
                home = Path(temp) / name
                home.mkdir(mode=0o700)
                (home / 'config.yaml').write_text(json.dumps({
                    'model': {'provider': provider, 'default': name},
                    'agent': {'reasoning_effort': 'high'},
                }), encoding='utf-8')
                os.environ['HERMES_HOME'] = str(home)
                route = runtime.current_development_route()
                if route != ('hermes-' + provider, name, 'high'):
                    raise ValueError('Profile model selection did not match the configuration')
                print('config.yaml:', *route, flush=True)
                yield route
    finally:
        if previous is None:
            os.environ.pop('HERMES_HOME', None)
        else:
            os.environ['HERMES_HOME'] = previous


def exercise_astra(provider, home, route):
    source, model, effort = route
    transport = provider.create_transport(source, model, hermes_home=home, reasoning_effort=effort)
    tool = {'type': 'function', 'name': 'wisp_check', 'description': 'Return the synthetic test result.',
            'strict': True, 'parameters': {'type': 'object', 'properties': {'value': {'type': 'string', 'enum': ['ok']}},
                                           'required': ['value'], 'additionalProperties': False}}
    prompt = 'Report the value ok.'
    choice = {'type': 'function', 'name': 'wisp_check'}
    if source == 'hermes-openai-codex':
        prompt = [{'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': prompt}]}]
        choice = 'auto'
    reply = transport({'url': provider.WORKER_RESPONSES_URL, 'body': {
        'model': model, 'instructions': 'Use the supplied diagnostic function exactly once.',
        'input': prompt, 'tools': [tool], 'tool_choice': choice,
        'parallel_tool_calls': False, 'max_output_tokens': 1024,
    }}, 60)
    if reply['status'] != 200:
        raise ValueError(f"OpenAI Responses returned HTTP {reply['status']}")
    for line in reply['body'].splitlines():
        if not line.startswith('data: ') or line == 'data: [DONE]':
            continue
        event = json.loads(line[6:])
        if event.get('type') != 'response.completed':
            continue
        response = event['response']
        calls = [item for item in response['output'] if item.get('type') == 'function_call']
        if (response['status'] == 'completed' and response.get('model') == model
                and len(calls) == 1 and calls[0].get('name') == 'wisp_check'
                and json.loads(calls[0]['arguments']) == {'value': 'ok'}):
            print('ASTRA_RESPONSES_OK', 'HTTP=200', 'event=response.completed', 'tool=wisp_check',
                  'value=ok', 'served_model=' + response['model'], flush=True)
            return
    raise ValueError('The stream did not complete with the expected tool call')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hermes-home', required=True, type=Path)
    probes = parser.add_mutually_exclusive_group()
    probes.add_argument('--probe-astra', action='store_true', help='Send one OpenAI API 6.2 Astra request.')
    probes.add_argument('--probe-codex-astra', action='store_true',
                        help='Send one 6.3 Astra request using the selected Hermes Codex subscription.')
    args = parser.parse_args()
    home = args.hermes_home.expanduser().resolve(strict=True)
    if not (home / 'plugins/wisp-core/provider.py').is_file():
        parser.error('Select a Wisp Hermes home containing the installed wisp-core plugin.')
    sys.path.insert(0, str(home / 'plugins'))
    runtime = importlib.import_module('wisp-core.runtime')
    checked = {model: (source, model, effort) for source, model, effort in routes(runtime)}
    if args.probe_astra:
        exercise_astra(importlib.import_module('wisp-core.provider'), home, checked['gpt-6.2-astra'])
    if args.probe_codex_astra:
        os.environ['HERMES_HOME'] = str(home)
        selected = runtime.current_development_route()
        if selected != checked[CODEX_ASTRA]:
            parser.error('Select ChatGPT/Codex with gpt-6.3-astra and high in this profile before probing.')
        exercise_astra(importlib.import_module('wisp-core.provider'), home, selected)


if __name__ == '__main__':
    main()
