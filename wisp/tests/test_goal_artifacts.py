"""Versioned goal deliverables never reopen mutable paths or trust image labels."""
import base64
import hashlib
import struct
import unittest
import zlib

from test_core import load_core


def chunk(kind, value):
    return struct.pack('!I', len(value)) + kind + value + struct.pack('!I', zlib.crc32(kind + value))


def png(*, width=1, height=1, raw=b'\x00\xff\x00\x00\xff'):
    header = struct.pack('!IIBBBBB', width, height, 8, 6, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')


class GoalArtifactTests(unittest.TestCase):
    def setUp(self):
        load_core()
        from wisp_test_core import artifacts
        self.artifacts = artifacts
        self.manifest = [{'path':'release/notes.md','label':'Release notes'},
                         {'path':'release/interface.html','label':'UI report'},
                         {'path':'release/screenshot.png','label':'Screenshot'}]
        self.task = {'approval_version': 7, 'status': 'RUNNING', 'mode':'full_goal', 'stage_index': 1,
                     'candidate_fingerprint': 'candidate-1',
                     'locked_spec': {'artifacts': self.manifest, 'stages': [{}, {}]}}

    def test_manifest_is_exact_safe_and_text_must_be_an_approved_write(self):
        valid = self.artifacts.clean_manifest(self.manifest, ['release/notes.md', 'release/interface.html'])
        self.assertEqual(valid, self.manifest)
        for path in ('.hidden/report.md', '../report.md', 'release//report.md', '/report.md',
                     'release\\report.md', 'release/secrets/report.md', 'release/report.svg', 'release/unapproved.md'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.artifacts.clean_manifest([{'path': path, 'label': 'Report'}], [])
        with self.assertRaises(ValueError):
            self.artifacts.clean_manifest(self.manifest, ['release/notes.md', 'release/interface.html', 'release/screenshot.png'])
        with self.assertRaises(ValueError):
            self.artifacts.clean_manifest(self.manifest + self.manifest, ['release/notes.md', 'release/interface.html'])

    def test_preview_binds_digest_and_version_to_captured_utf8_bytes(self):
        text = '# Ready\n完成\n'
        captured = {'release/notes.md': text, 'release/interface.html': None}
        self.artifacts.capture(self.task, captured)
        captured['release/notes.md'] = 'changed in candidate after capture'
        notes, missing, image = self.task['artifacts']
        self.assertEqual({'path':'release/notes.md','label':'Release notes','media_type':'text/markdown','version':7,
                          'available':True,'sha256':hashlib.sha256(text.encode()).hexdigest(),'size':len(text.encode())}, notes)
        self.assertFalse(missing['available'])
        self.assertFalse(image['available'])
        reply = self.artifacts.open_preview(self.task, 7, notes['path'], notes['sha256'])
        self.assertEqual(reply['encoding'], 'utf-8')
        self.assertEqual(reply['content'], text)
        for version, path, digest in ((6, notes['path'], notes['sha256']), (True,notes['path'],notes['sha256']),
                                     (7, '../notes.md',notes['sha256']), (7,notes['path'],'0'*64),
                                     (7,missing['path'],notes['sha256'])):
            with self.subTest(version=version,path=path), self.assertRaises(ValueError):
                self.artifacts.open_preview(self.task, version, path, digest)
        self.task['candidate_fingerprint'] = 'new-candidate'
        with self.assertRaises(ValueError):
            self.artifacts.open_preview(self.task, 7, notes['path'], notes['sha256'])

    def test_png_becomes_readable_only_from_final_approved_capture(self):
        raw = png()
        encoded = base64.b64encode(raw).decode('ascii')
        path = 'release/screenshot.png'
        for status, stage in (('RUNNING', 0), ('REVIEW', 1), ('RUNNING', None)):
            with self.subTest(status=status,stage=stage), self.assertRaises(ValueError):
                self.artifacts.publish_image({**self.task,'status':status,'stage_index':stage}, path, encoded)
        with self.assertRaises(ValueError):
            self.artifacts.publish_image(self.task, 'release/outside.png', encoded)
        result = self.artifacts.publish_image(self.task, path, encoded)
        self.assertEqual(result['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(result['size'], len(raw))
        self.artifacts.capture(self.task, {})
        meta = self.task['artifacts'][2]
        self.assertEqual(meta['media_type'], 'image/png')
        self.assertTrue(meta['available'])
        self.assertEqual(self.artifacts.open_preview(self.task, 7, path, meta['sha256'])['content'], encoded)
        self.task['approval_version'] = 8
        self.artifacts.capture(self.task, {})
        carried = self.task['artifacts'][2]
        self.assertTrue(carried['available'])
        self.assertEqual((carried['version'],carried['carried_from_version'],carried['sha256']), (8,7,meta['sha256']))
        self.assertEqual(self.artifacts.open_preview(self.task,8,path,meta['sha256'])['content'], encoded)
        with self.assertRaisesRegex(ValueError, 'ARTIFACT_PREVIEW_CHANGED'):
            self.artifacts.open_preview(self.task,7,path,meta['sha256'])

    def test_focused_goal_can_publish_only_after_manifest_is_locked(self):
        encoded = base64.b64encode(png()).decode('ascii')
        path = 'release/screenshot.png'
        focused = {**self.task, 'mode':'focused_goal', 'stage_index':None,
                   'locked_spec':{'artifacts':self.manifest}}
        self.assertTrue(self.artifacts.publish_image(focused, path, encoded)['published'])
        with self.assertRaises(ValueError):
            self.artifacts.publish_image({**focused, 'locked_spec':None, 'spec':focused['locked_spec']}, path, encoded)

    def test_png_rejects_malformed_bytes_and_bounded_decompression(self):
        good = png()
        for raw in (b'<svg xmlns="http://www.w3.org/2000/svg"/>', good[:8], good[:-1], good + b'injected',
                    good[:45] + bytes([good[45] ^ 1]) + good[46:], png(width=65536), png(raw=b'\x00' * 200000),
                    png(raw=b'\x05\xff\x00\x00\xff')):
            with self.subTest(length=len(raw)), self.assertRaises(ValueError):
                self.artifacts.publish_image(self.task, 'release/screenshot.png', base64.b64encode(raw).decode('ascii'))
        for encoded in ('!!!', 'data:image/png;base64,' + base64.b64encode(good).decode('ascii'), 'A' * 1_000_000):
            with self.subTest(length=len(encoded)), self.assertRaises(ValueError):
                self.artifacts.publish_image(self.task, 'release/screenshot.png', encoded)

    def test_capture_bounds_total_and_never_reads_unlisted_payloads(self):
        paths = [f'release/{index}.txt' for index in range(8)]
        self.task['locked_spec']['artifacts'] = [{'path': name,'label':name} for name in paths]
        content = 'x' * (256 * 1024)
        self.artifacts.capture(self.task, {**dict.fromkeys(paths, content), 'release/unknown.txt': 'unknown'})
        result = self.task['artifacts']
        self.assertEqual([item['path'] for item in result], paths)
        self.assertLess(sum(item['available'] for item in result), len(result))
        self.assertTrue(result[0]['available'])
        self.assertTrue(all(item['sha256'] is None for item in result if not item['available']))
