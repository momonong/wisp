#!/usr/bin/env python3
"""Package an immutable Wisp overlay of a built Hermes Webapp renderer."""
import argparse
import hashlib
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import stat
import sys
import tempfile


ASSETS = Path(__file__).with_name('pwa')
RECEIPT = '.wisp-pwa.json'
MANIFEST = 'wisp-manifest.webmanifest'
WORKER = 'wisp-service-worker.js'
WORKBENCH_ASSETS = tuple(Path(__file__).with_name(name) for name in ('wisp-home.css', 'wisp-home.js'))
ASSET_NAMES = (MANIFEST, 'wisp-icon-180.png', 'wisp-icon-192.png', 'wisp-icon-512.png')
APP_META = {'application-name', 'mobile-web-app-capable', 'apple-mobile-web-app-capable',
            'apple-mobile-web-app-title', 'apple-mobile-web-app-status-bar-style', 'wisp-push-worker', 'wisp-workbench'}
APP_LINKS = {'manifest', 'icon', 'apple-touch-icon', 'apple-touch-icon-precomposed'}
HEAD_CONTENT = '''    <meta name="application-name" content="Wisp" />
    <meta name="mobile-web-app-capable" content="yes" />
    <meta name="apple-mobile-web-app-capable" content="yes" />
    <meta name="apple-mobile-web-app-title" content="Wisp" />
    <meta name="apple-mobile-web-app-status-bar-style" content="default" />
    <link rel="icon" type="image/png" sizes="192x192" href="./assets/wisp-icon-192.png" />
    <link rel="apple-touch-icon" sizes="180x180" href="./assets/wisp-icon-180.png" />
    <meta name="wisp-workbench" content="1" />
    <link rel="stylesheet" href="./assets/wisp-home.css" />
    <meta name="wisp-push-worker" content="./wisp-service-worker.js" />
    <script src="./assets/wisp-home.js"></script>
    <link rel="manifest" href="./assets/wisp-manifest.webmanifest" crossorigin="use-credentials" />\n'''


class AppHead(HTMLParser):
    """Locate only branding and viewport tags. Keep the renderer's other HTML bytes."""

    def __init__(self, html):
        super().__init__(convert_charrefs=False)
        self.html = html
        self.offsets = [0] + [i + 1 for i, char in enumerate(html) if char == '\n']
        self.in_head = False
        self.insert = None
        self.title = None
        self.viewport = False
        self.replacements = []
        self.feed(html)
        self.close()

    def position(self):
        line, column = self.getpos()
        return self.offsets[line - 1] + column

    def remove_tag(self, start, stop):
        line_start = self.html.rfind('\n', 0, start) + 1
        line_end = self.html.find('\n', stop)
        if line_end >= 0 and not self.html[line_start:start].strip() and not self.html[stop:line_end].strip():
            start, stop = line_start, line_end + 1
        self.replacements.append((start, stop, ''))

    def handle_starttag(self, tag, attrs):
        if tag == 'head' and self.insert is None:
            self.in_head = True
        if not self.in_head:
            return
        attributes = dict(attrs)
        name = (attributes.get('name') or '').lower()
        relations = (attributes.get('rel') or '').lower().split()
        start = self.position()
        stop = start + len(self.get_starttag_text())
        if tag == 'meta' and name == 'viewport':
            value = ''
            if not self.viewport:
                content = attributes.get('content') or 'width=device-width, initial-scale=1.0'
                settings = [item.strip() for item in content.split(',')
                            if item.strip() and item.split('=', 1)[0].strip().lower() != 'viewport-fit']
                settings.append('viewport-fit=cover')
                value = f'<meta name="viewport" content="{escape(", ".join(settings), quote=True)}" />'
                self.viewport = True
            if value:
                self.replacements.append((start, stop, value))
            else:
                self.remove_tag(start, stop)
        elif (tag == 'meta' and name in APP_META) or (tag == 'link' and APP_LINKS.intersection(relations)):
            self.remove_tag(start, stop)
        elif tag == 'title':
            self.title = stop

    def handle_endtag(self, tag):
        if self.in_head and tag == 'title' and self.title is not None:
            self.replacements.append((self.title, self.position(), 'Wisp'))
        if self.in_head and tag == 'head':
            position = self.position()
            line_start = self.html.rfind('\n', 0, position) + 1
            self.insert = position if self.html[line_start:position].strip() else line_start
            self.in_head = False


def add_metadata(html):
    head = AppHead(html)
    if head.insert is None:
        raise ValueError('Hermes index.html 缺少完整的 head 區塊。')
    extra = HEAD_CONTENT
    if not head.viewport:
        extra += '    <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />\n'
    if head.title is None:
        extra += '    <title>Wisp</title>\n'
    if head.insert and html[head.insert - 1] != '\n':
        extra = '\n' + extra
    head.replacements.append((head.insert, head.insert, extra))
    for start, stop, value in sorted(head.replacements, reverse=True):
        html = html[:start] + value + html[stop:]
    return html


def file_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def linked(path):
    return path.is_symlink() or getattr(path, 'is_junction', lambda: False)()


def inventory(root):
    """Include directories so verification also catches unknown empty directories."""
    files = {}
    for path in root.rglob('*'):
        relative = path.relative_to(root).as_posix()
        mode = path.lstat().st_mode
        if linked(path) or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ValueError(f'發行目錄包含非一般檔案或目錄：{relative}')
        files[relative] = None if stat.S_ISDIR(mode) else file_hash(path)
    return files


def build(source, output):
    if linked(source) or linked(output):
        raise ValueError('來源與目的發行目錄不得為連結。')
    source, output = source.resolve(strict=True), output.resolve()
    if source.is_relative_to(output) or output.is_relative_to(source):
        raise ValueError('請指定互不重疊的來源與目的發行目錄。')
    if not source.is_dir() or not output.parent.is_dir():
        raise ValueError('請指定已存在的 Hermes renderer 及發行目錄的父目錄。')
    files = inventory(source)
    if not files.get('index.html') or '.hermes-stale' in files:
        raise ValueError('請指定已建好且未標記過期的 Hermes Webapp renderer。')
    asset_sources = {name: ASSETS / name for name in ASSET_NAMES} | {path.name: path for path in WORKBENCH_ASSETS}
    reserved = {RECEIPT.casefold(), WORKER.casefold(), *('assets/' + name.casefold() for name in asset_sources)}
    if reserved.intersection(name.casefold() for name in files):
        raise ValueError('來源包含 Wisp 發行檔名。請使用原始 Hermes renderer。')

    index = add_metadata((source / 'index.html').read_bytes().decode('utf-8')).encode('utf-8')
    expected = {**files, 'assets': None, 'index.html': hashlib.sha256(index).hexdigest(),
                WORKER: file_hash(ASSETS / WORKER),
                **{'assets/' + name: file_hash(path) for name, path in asset_sources.items()}}
    receipt = {'schema': 1, 'source_index_sha256': files['index.html'], 'files': expected}
    if output.exists():
        if output.is_dir():
            existing = inventory(output)
            if existing.pop(RECEIPT, None) and existing == expected:
                try:
                    if json.loads((output / RECEIPT).read_bytes()) == receipt:
                        return output
                except ValueError:
                    pass
        raise ValueError('目的已存在且發行內容或收據不相符。請指定新的發行目錄。')

    with tempfile.TemporaryDirectory(prefix='.wisp-pwa-', dir=output.parent) as staging:
        stage = Path(staging) / 'dist'
        shutil.copytree(source, stage, symlinks=True)
        if inventory(stage) != files:
            raise ValueError('Hermes renderer 在封裝期間改變。請重新執行。')
        (stage / 'index.html').write_bytes(index)
        (stage / 'assets').mkdir(exist_ok=True)
        for name, path in asset_sources.items():
            shutil.copyfile(path, stage / 'assets' / name)
        shutil.copyfile(ASSETS / WORKER, stage / WORKER)
        if inventory(stage) != expected:
            raise ValueError('發行資產在封裝期間改變。請重新執行。')
        (stage / RECEIPT).write_text(json.dumps(receipt, sort_keys=True, indent=2) + '\n', encoding='utf-8')
        # mkdir is exclusive on Windows and Linux. Publish the entry point last,
        # so Hermes cannot pick up an index before the assets are all in place.
        output.mkdir()
        try:
            for entry in stage.iterdir():
                if entry.name != 'index.html':
                    entry.rename(output / entry.name)
            (stage / 'index.html').rename(output / 'index.html')
        except OSError:
            shutil.rmtree(output)
            raise
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path, help='built Hermes dist-webapp')
    parser.add_argument('--output', required=True, type=Path, help='Wisp-owned release directory')
    args = parser.parse_args(argv)
    try:
        print(build(args.source.expanduser(), args.output.expanduser()))
    except (OSError, ValueError) as error:
        print(f'Wisp PWA：{error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
