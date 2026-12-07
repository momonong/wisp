import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urljoin, urlsplit


BUILDER = Path(__file__).resolve().parents[1] / 'build-pwa.py'
BOOTSTRAP = '''<script>
const boot = "preserve whitespace and </head> inside scripts";
</script>'''
ENTRY = '''<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta content="width=device-width, initial-scale=1.0, interactive-widget=resizes-content" name="viewport" />
  <meta name="theme-color" content="#0a0a0a" />
  <link rel="apple-touch-icon" href="./apple-touch-icon.png" />
  <title>Hermes</title>
  %s
  <script type="module" src="./assets/index-fixed.js"></script>
  <link rel="modulepreload" crossorigin href="./assets/vendor-fixed.js">
</head>
<body><div id="root"></div></body>
</html>''' % BOOTSTRAP


class PwaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'hermes-dist'
        self.destination = self.root / 'wisp-dist'
        (self.source / 'assets').mkdir(parents=True)
        self.files = {
            'index.html': ENTRY.encode(),
            '.hermes-product': b'webapp',
            'hermes-build.json': b'{}',
            'apple-touch-icon.png': b'original icon asset',
            'assets/index-fixed.js': b'export const app = "Hermes";',
            'assets/vendor-fixed.js': bytes(range(256)),
        }
        for name, payload in self.files.items():
            (self.source / name).write_bytes(payload)

    def build(self, destination=None):
        return subprocess.run([sys.executable, '-X', 'utf8', '-B', str(BUILDER), '--source', str(self.source),
            '--output', str(destination or self.destination)], capture_output=True, text=True, encoding='utf-8')

    def test_build_preserves_hermes_assets_and_adds_install_metadata(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, payload in self.files.items():
            self.assertEqual((self.source / name).read_bytes(), payload, name)
            if name != 'index.html':
                self.assertEqual((self.destination / name).read_bytes(), payload, name)

        html = (self.destination / 'index.html').read_text(encoding='utf-8')
        for preserved in (BOOTSTRAP, '<script type="module" src="./assets/index-fixed.js"></script>',
                          '<link rel="modulepreload" crossorigin href="./assets/vendor-fixed.js">',
                          '<meta name="theme-color" content="#0a0a0a" />', '<body><div id="root"></div></body>'):
            self.assertIn(preserved, html)
        self.assertIn('interactive-widget=resizes-content, viewport-fit=cover', html)
        self.assertIn('<title>Wisp</title>', html)
        self.assertIn('name="apple-mobile-web-app-capable" content="yes"', html)
        self.assertIn('name="apple-mobile-web-app-title" content="Wisp"', html)
        self.assertEqual(html.count('rel="apple-touch-icon"'), 1)
        self.assertIn('href="./assets/wisp-icon-180.png"', html)
        self.assertIn('rel="manifest" href="./assets/wisp-manifest.webmanifest"', html)
        self.assertIn('name="wisp-push-worker" content="./wisp-service-worker.js"', html)
        self.assertTrue((self.destination / 'wisp-service-worker.js').is_file())
        for name in ('wisp-home.css', 'wisp-home.js'):
            self.assertIn('./assets/' + name, html)
            self.assertEqual((self.destination / 'assets' / name).read_bytes(),
                             (BUILDER.parent / name).read_bytes())
        manifest = json.loads((self.destination / 'assets/wisp-manifest.webmanifest').read_text(encoding='utf-8'))
        self.assertEqual(manifest['name'], 'Wisp')
        self.assertEqual(manifest['display'], 'standalone')
        url = 'https://private.example.test/tools/wisp/assets/wisp-manifest.webmanifest'
        for member in ('scope', 'start_url'):
            start = urlsplit(urljoin(url, manifest[member]))
            self.assertEqual((start.path, start.query, start.fragment), ('/tools/wisp/', '', ''))
        for size in (180, 192, 512):
            if size != 180:
                self.assertIn({'src': f'./wisp-icon-{size}.png', 'sizes': f'{size}x{size}',
                               'type': 'image/png', 'purpose':'any'}, manifest['icons'])
            data = (self.destination / 'assets' / f'wisp-icon-{size}.png').read_bytes()
            self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
            self.assertEqual(struct.unpack('>II', data[16:24]), (size, size))

    def test_identical_build_reuses_destination_and_modified_output_is_refused(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        asset = self.destination / 'assets/index-fixed.js'
        asset.write_bytes(b'keep this existing asset')
        result = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(asset.read_bytes(), b'keep this existing asset')

    def test_changed_source_requires_new_destination(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.source / 'assets/index-fixed.js').write_bytes(b'updated asset')
        result = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.destination / 'assets/index-fixed.js').read_bytes(), self.files['assets/index-fixed.js'])
        result = self.build(self.root / 'wisp-dist-next')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unknown_and_overlapping_destinations_are_refused(self):
        self.destination.mkdir()
        (self.destination / 'other.html').write_bytes(b'preserve')
        self.assertNotEqual(self.build().returncode, 0)
        self.assertEqual((self.destination / 'other.html').read_bytes(), b'preserve')
        for target in (self.root, self.source, self.source / 'nested'):
            self.assertNotEqual(self.build(target).returncode, 0)
        self.assertEqual((self.source / 'index.html').read_bytes(), self.files['index.html'])
        self.assertFalse((self.source / 'nested').exists())


if __name__ == '__main__':
    unittest.main()
