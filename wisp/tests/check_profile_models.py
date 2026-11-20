"""Exercise the installed Wisp model resolver. --probe-astra sends one synthetic request."""
import argparse
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile


def routes(runtime):
    previous = os.environ.get('HERMES_HOME')
    try:
        with tempfile.TemporaryDirectory(prefix='wisp-model-check-') as temp:
            for name in ('gpt-6.2-sol', 'gpt-6.2-astra'):
                home = Path(temp) / name
                home.mkdir(mode=0o700)
                (home / 'config.yaml').write_text(json.dumps({
                    'model': {'provider': 'openai-api', 'default': name},
                    'agent': {'reasoning_effort': 'high'},
                }), encoding='utf-8')
                os.environ['HERMES_HOME'] = str(home)
                route = runtime.current_development_route()
                if route != ('hermes-openai-api', name, 'high'):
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
    reply = transport({'url': provider.WORKER_RESPONSES_URL, 'body': {
        'model': model, 'instructions': 'Use the supplied diagnostic function exactly once.',
        'input': 'Report the value ok.', 'tools': [tool], 'tool_choice': {'type': 'function', 'name': 'wisp_check'},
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
    parser.add_argument('--probe-astra', action='store_true', help='Send one bounded OpenAI Responses request.')
    args = parser.parse_args()
    home = args.hermes_home.expanduser().resolve(strict=True)
    if not (home / 'plugins/wisp-core/provider.py').is_file():
        parser.error('Select a Wisp Hermes home containing the installed wisp-core plugin.')
    sys.path.insert(0, str(home / 'plugins'))
    runtime = importlib.import_module('wisp-core.runtime')
    _, astra = list(routes(runtime))
    if args.probe_astra:
        exercise_astra(importlib.import_module('wisp-core.provider'), home, astra)


if __name__ == '__main__':
    main()
