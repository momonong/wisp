"""The document-only scope for ordinary tasks."""
from html.parser import HTMLParser
from pathlib import PurePosixPath

from . import workspace as ws


MEDIA_EXTENSIONS = {'.md', '.markdown', '.html', '.htm'}
NO_REPO = 'GENERAL_GOAL_HAS_NO_SOURCE_REPO'


def allowed_paths(brief):
    """Derive all worker writes from the declared deliveries."""
    if brief.get('read_paths', []) != [] or brief.get('allowed_commands', []) != []:
        raise ValueError('GENERAL_GOAL_DOCUMENTS_ONLY')
    spec = brief.get('spec', {})
    rows = spec.get('artifacts', []) if isinstance(spec, dict) else None
    if not isinstance(rows, list):
        raise ValueError('INVALID_ARTIFACT_MANIFEST')
    paths = []
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError('INVALID_ARTIFACT_MANIFEST')
        name = ws.relative(item.get('path'))
        if PurePosixPath(name).suffix.lower() not in MEDIA_EXTENSIONS:
            raise ValueError('GENERAL_GOAL_DOCUMENTS_ONLY')
        paths.append(name)
    folded = set()
    for path in sorted(name.casefold() for name in paths):
        if path in folded or any(str(parent) in folded for parent in PurePosixPath(path).parents):
            raise ValueError('GENERAL_GOAL_PATH_CONFLICT')
        folded.add(path)
    explicit = brief.get('allowed_paths', [])
    if not isinstance(explicit, list) or any(name not in paths for name in explicit):
        raise ValueError('GENERAL_GOAL_DOCUMENTS_ONLY')
    return paths


def ready(spec):
    paths = {item['path'] for item in spec.get('artifacts', [])}
    criteria = spec.get('acceptance', [])
    individual = {item['artifact_paths'][0] for item in criteria
                  if item.get('type') == 'manual_review' and len(item['artifact_paths']) == 1}
    return bool(paths) and paths == individual and len(criteria) == len(paths)


def fill_delivery_scope(mode, spec):
    """A declared document manifest already defines the scope of a daily Goal."""
    key = {'focused_goal': 'scope', 'full_goal': 'deliverable'}.get(mode)
    deliveries = spec.get('artifacts', [])
    if key and deliveries and key not in spec['fields']:
        spec['fields'][key] = '、'.join(item['label'] for item in deliveries)


def draft_spec(mode, deliverables):
    """Create the editable Goal spec from the no-repo form."""
    if not isinstance(deliverables, list) or not 1 <= len(deliverables) <= 16:
        raise ValueError('INVALID_GENERAL_GOAL_DELIVERABLES')
    manifest, acceptance = [], []
    for index, item in enumerate(deliverables, 1):
        extensions = {'markdown': '.md', 'html': '.html'}
        suffix = extensions.get(item['format'])
        if suffix is None:
            raise ValueError('GENERAL_GOAL_DOCUMENTS_ONLY')
        path = f'deliverable-{index}{suffix}'
        title = item['title']
        manifest.append({'path': path, 'label': title})
        acceptance.append({'type': 'manual_review', 'id': f'delivery-{index}', 'artifact_paths': [path],
                           'steps': f'開啟並閱讀「{title.strip()}」', 'expected': item['expected']})
    if mode == 'focused_goal':
        fields = {'boundary': '依本卡目標和所列交付物辦理。',
                  'approach': '整理可直接查看的文件。缺少的個人或案件資料以待填欄位標明。'}
    elif mode == 'full_goal':
        fields = {'audience': '使用者及本卡目標所描述的讀者。',
                  'architecture': '依序核對工作計畫、製作文件並交付。',
                  'interface': '在原任務卡開啟各份文件，核對對應條件並簽核。',
                  'milestones': '先在階段檢查點確認準備計畫，再製作交付文件。',
                  'stop_conditions': '遇到缺少資料要標明待確認事項，交付由使用者簽核。'}
    else:
        raise ValueError('INVALID_MODE')
    return {'fields': fields, 'acceptance': acceptance, 'artifacts': manifest}


_HTML_ELEMENTS = frozenset("""
    html head body title main article section header footer div span p h1 h2 h3 h4 h5 h6
    strong em b i u s small mark code pre blockquote br hr ul ol li dl dt dd
    table caption thead tbody tfoot tr th td figure figcaption abbr time
""".split())
_HTML_ATTRIBUTES = {'html': {'lang', 'dir'}, 'main': {'lang', 'dir'}, 'th': {'colspan', 'rowspan', 'scope'},
                    'td': {'colspan', 'rowspan'}, 'ol': {'start', 'reversed'}, 'abbr': {'title'}, 'time': {'datetime'}}


class _StaticHTML(HTMLParser):
    def handle_starttag(self, tag, attrs):
        if tag == 'meta' and len(attrs) == 1 and attrs[0][0] == 'charset' and (attrs[0][1] or '').lower() == 'utf-8':
            return
        if tag not in _HTML_ELEMENTS or any(name not in _HTML_ATTRIBUTES.get(tag, ()) for name, _ in attrs):
            raise ValueError('GENERAL_GOAL_UNSAFE_HTML')

    def handle_endtag(self, tag):
        if tag not in _HTML_ELEMENTS:
            raise ValueError('GENERAL_GOAL_UNSAFE_HTML')

    def handle_decl(self, declaration):
        if declaration.lower() != 'doctype html':
            raise ValueError('GENERAL_GOAL_UNSAFE_HTML')

    def unknown_decl(self, data):
        raise ValueError('GENERAL_GOAL_UNSAFE_HTML')

    handle_pi = unknown_decl


def validate_content(path, content):
    if PurePosixPath(path).suffix.lower() in ('.html', '.htm'):
        parser = _StaticHTML()
        parser.feed(content)
        parser.close()
