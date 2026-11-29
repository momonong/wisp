"""Names excluded from workspace browsing and model-readable context."""

import re
import unicodedata

from .workspace import relative

_RESERVED = {
    'node_modules', 'vendor', 'vendors', 'third_party', 'third-party', 'venv',
    '__pycache__', 'bower_components', 'coverage', 'dist', 'build',
    'ssh', 'gpg', 'keyrings', 'private',
}
_SENSITIVE = re.compile(r'(?i)(?:^|[_.\- ])(?:auth|passwords?|credentials?|secrets?|tokens?|api[-_ ]?keys?|'
                        r'private[-_ ]?keys?|id_rsa|id_ed25519|cookies?)(?:[_.\- ]|$)|\.(?:pem|key|p12|pfx|kdbx)$')


def sensitive_component(name):
    return (name.startswith('.') or _SENSITIVE.search(name) is not None or
            any(unicodedata.category(char).startswith('C') for char in name))


def safe_entry(path):
    relative(path)
    if any(part.casefold() in _RESERVED or sensitive_component(part) for part in path.split('/')):
        raise ValueError('REFERENCE_PATH_EXCLUDED')
    return path
