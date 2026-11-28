#!/usr/bin/env python3
"""Preflight a Wisp profile and replace this process with its foreground gateway."""
from importlib.util import find_spec
import logging
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

# systemd invokes this with the pinned Hermes interpreter in isolated mode.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launcher import engine_env, load_config
from private_access import origin_url
from profile_migration import launch_guard


def main(config_path, expected_origin, expected_port):
    try:
        path = Path(config_path)
        if not path.is_absolute():
            raise ValueError('Wisp config path must be absolute')
        with launch_guard(path, load_config, inherit_home_lock=True) as config:
            start_gateway(config, expected_origin, expected_port)
    except (ImportError, OSError, ValueError):
        print('Wisp gateway preflight failed. Check the pinned interpreter, Wisp config, '
              'loopback listener, port and HTTPS origin locally.', file=sys.stderr)
        return 78


def start_gateway(config, expected_origin, expected_port):
    home = Path(config['hermes_home']).resolve()
    origin = origin_url(expected_origin)
    port = int(expected_port)
    if home == (Path.home() / '.hermes').resolve() or urlsplit(origin).port or not 1 <= port <= 65535:
        raise ValueError('A dedicated Wisp profile and a canonical HTTPS origin are required')

    env = engine_env(config)
    env.update(HERMES_HOME=str(home), HERMES_GATEWAY_EXTERNAL_SUPERVISOR='1')
    os.environ.update(env)
    for name in os.environ.keys() - env.keys():
        del os.environ[name]

    # Use the same effective Webapp settings reader as Hermes, including managed overlays.
    # Do not copy raw launcher/config errors to the journal.
    logging.disable(logging.CRITICAL)
    reader = find_spec('gateway.webapp_listener')
    if reader is None or reader.origin is None:
        raise ImportError('Hermes Webapp reader is unavailable')
    # Editable Hermes installs map packages but can omit sibling modules such as hermes_yaml.
    sys.path.insert(0, str(Path(reader.origin).resolve().parents[1]))
    from gateway.webapp_listener import webapp_settings

    settings = webapp_settings(home)
    if (settings.enabled is not True or settings.host != '127.0.0.1'
            or settings.port != port or settings.public_url != origin):
        raise ValueError('The effective Webapp listener does not match this unit')
    engine = config['hermes']
    os.execve(engine, [engine, 'gateway', 'run', '--no-supervise', '--external-supervisor'], env)


if __name__ == '__main__':
    if len(sys.argv) != 4:
        sys.exit('Usage: native_gateway.py WISP_CONFIG HTTPS_ORIGIN WEBAPP_PORT')
    sys.exit(main(*sys.argv[1:]))
