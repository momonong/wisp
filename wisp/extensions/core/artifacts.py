"""Approved Goal deliverables are immutable versioned previews, never filesystem URLs."""
import base64
import copy
import hashlib
from pathlib import PurePosixPath
import re
import struct
import zlib

from . import checkpoints
from . import workspace as ws


MAX_ARTIFACTS = 16
MAX_CAPTURE_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 256 * 1024
MAX_IMAGE_PIXELS = 4 * 1024 * 1024
_MEDIA = {'.md': 'text/markdown', '.markdown': 'text/markdown', '.txt': 'text/plain',
          '.html': 'text/html', '.htm': 'text/html', '.png': 'image/png'}
_IMAGE = 'image/png'
_SIGNATURE = b'\x89PNG\r\n\x1a\n'
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
_ANCILLARY = {b'cHRM', b'gAMA', b'sBIT', b'sRGB', b'bKGD', b'pHYs', b'tIME', b'tEXt'}


def _media_type(path):
    ws.relative(path)
    media = _MEDIA.get(PurePosixPath(path).suffix.lower())
    if media is None:
        raise ValueError('ARTIFACT_MEDIA_NOT_SUPPORTED')
    return media


def clean_manifest(rows, allowed_paths):
    if not isinstance(rows, list) or len(rows) > MAX_ARTIFACTS:
        raise ValueError('INVALID_ARTIFACT_MANIFEST')
    paths, result = set(), []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'path', 'label'}:
            raise ValueError('INVALID_ARTIFACT_MANIFEST')
        path, label = row['path'], row['label']
        media = _media_type(path)
        if (path in paths or not isinstance(label, str) or not 0 < len(label.strip()) <= 120
                or re.search(r'[\x00-\x1f\x7f]', label)):
            raise ValueError('INVALID_ARTIFACT_MANIFEST')
        if media == _IMAGE and path in allowed_paths:
            raise ValueError('ARTIFACT_IMAGE_MUST_BE_DETACHED')
        if media != _IMAGE and path not in allowed_paths:
            raise ValueError('ARTIFACT_PATH_NOT_IN_SCOPE')
        paths.add(path)
        result.append({'path': path, 'label': label.strip()})
    return result


def _manifest(task):
    return (task.get('locked_spec') or {}).get('artifacts', [])


def _decode_png(content):
    if not isinstance(content, str) or not 0 < len(content) <= 4 * ((MAX_IMAGE_BYTES + 2) // 3):
        raise ValueError('ARTIFACT_IMAGE_SIZE_LIMIT')
    try:
        data = base64.b64decode(content, validate=True)
    except ValueError:
        raise ValueError('INVALID_ARTIFACT_PNG') from None
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError('ARTIFACT_IMAGE_SIZE_LIMIT')
    return data


def _invalid(condition):
    if condition:
        raise ValueError('INVALID_ARTIFACT_PNG')


def _validate_png(data):
    """Validate a bounded, noninterlaced PNG including CRCs and complete pixel rows."""
    _invalid(not data.startswith(_SIGNATURE))
    offset = len(_SIGNATURE)
    header = None
    palette = 0
    transparency = False
    compressed = bytearray()
    started_idat = followed_idat = ended = False
    while offset + 12 <= len(data):
        size, kind = struct.unpack_from('!I4s', data, offset)
        end = offset + 12 + size
        _invalid(end > len(data))
        payload = data[offset + 8:end - 4]
        expected_crc, = struct.unpack_from('!I', data, end - 4)
        _invalid(zlib.crc32(kind + payload) != expected_crc or (header is None and kind != b'IHDR'))
        if kind == b'IHDR':
            _invalid(header is not None or size != 13)
            header = struct.unpack('!IIBBBBB', payload)
            width, height, depth, color, compression, filtering, interlace = header
            _invalid(not 0 < width <= 4096 or not 0 < height <= 4096 or width * height > MAX_IMAGE_PIXELS
                     or depth not in _DEPTHS.get(color, ()) or (compression, filtering, interlace) != (0, 0, 0))
        elif kind == b'PLTE':
            _invalid(started_idat or transparency or palette or color not in (2, 3, 6) or not 0 < size <= 768 or size % 3)
            palette = size // 3
            _invalid(color == 3 and palette > 2 ** depth)
        elif kind == b'tRNS':
            valid_size = (color == 0 and size == 2 or color == 2 and size == 6 or color == 3 and 0 < size <= palette)
            _invalid(started_idat or transparency or not valid_size)
            transparency = True
        elif kind == b'IDAT':
            _invalid(followed_idat or (color == 3 and not palette))
            started_idat = True
            compressed.extend(payload)
        elif kind == b'IEND':
            _invalid(size != 0 or end != len(data) or not compressed)
            ended = True
            break
        else:
            # Portable screenshots can contain simple metadata. Reject opaque
            # compressed metadata and alternate image/frame streams.
            _invalid(kind not in _ANCILLARY)
            followed_idat = started_idat
        offset = end
    _invalid(not ended)
    row_size = 1 + (width * _CHANNELS[color] * depth + 7) // 8
    expected = row_size * height
    decoder = zlib.decompressobj()
    try:
        pixels = decoder.decompress(compressed, expected + 1)
    except zlib.error:
        raise ValueError('INVALID_ARTIFACT_PNG') from None
    _invalid(len(pixels) != expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail
             or any(pixels[row] > 4 for row in range(0, expected, row_size)))


def publish_image(task, path, content):
    locked = task.get('locked_spec') or {}
    if (task['status'] != 'RUNNING' or task.get('mode') not in ('focused_goal', 'full_goal') or
            bool(locked.get('stages')) and (task.get('stage_index') is None or checkpoints.intermediate(task))):
        raise ValueError('ARTIFACT_PUBLISH_NOT_ALLOWED')
    if _media_type(path) != _IMAGE or not any(row['path'] == path for row in _manifest(task)):
        raise ValueError('ARTIFACT_PATH_NOT_IN_SCOPE')
    raw = _decode_png(content)
    _validate_png(raw)
    version = task['approval_version']
    existing = task.get('_artifact_images') or {}
    images = {name: {'published_version': existing.get('version'), **entry}
              for name, entry in existing.get('images', {}).items()}
    images[path] = {'content': base64.b64encode(raw).decode('ascii'), 'size': len(raw), 'published_version': version}
    if sum(image['size'] for image in images.values()) > MAX_CAPTURE_BYTES:
        raise ValueError('ARTIFACT_CAPTURE_SIZE_LIMIT')
    task['_artifact_images'] = {'version': version, 'images': images}
    return {'path': path, 'published': True, 'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}


def carry(task, target):
    # Copy immutable sibling previews into the new version. Keep the original
    # content version even when a file remains locked for several rounds.
    version = task['approval_version']
    metadata, previews = [], {}
    for item in task.get('artifacts', []):
        if item['path'] == target:
            continue
        if item['available']:
            preview = open_preview(task, version, item['path'], item['sha256'])
            previews[item['path']] = {key: preview[key] for key in ('encoding', 'content')}
        metadata.append({**item, 'version': version + 1,
                         **({'carried_from_version': item.get('carried_from_version', version)}
                            if item['available'] else {})})
    return metadata, {'version': version + 1, 'fingerprint': task.get('candidate_fingerprint'), 'previews': previews}


def capture(task, after):
    """Capture only approved artifact bytes already in the audited snapshot."""
    if not _manifest(task):
        return
    version = task['approval_version']
    pending = task.get('_artifact_images') or {}
    images = pending.get('images', {})
    inherited = {item['path']: item for item in task.get('artifacts', [])
                 if task.get('document_revision') and 'carried_from_version' in item and item['version'] == version}
    size_used = 0
    metadata, previews = [], {}
    for row in _manifest(task):
        path = row['path']
        media = _media_type(path)
        raw = content = None
        if media == _IMAGE and path in images:
            content = images[path]['content']
            raw = _decode_png(content)
        elif media != _IMAGE and isinstance(after.get(path), str):
            content = after[path]
            raw = content.encode('utf-8')
        available = raw is not None and len(raw) <= ws.MAX_FILE and size_used + len(raw) <= MAX_CAPTURE_BYTES
        item = {**row, 'media_type': media, 'version': version, 'available': available,
                'sha256': hashlib.sha256(raw).hexdigest() if available else None, 'size': len(raw) if available else 0}
        if available:
            original = inherited.get(path)
            if original and original['sha256'] == item['sha256']:
                item['carried_from_version'] = original['carried_from_version']
            if media == _IMAGE:
                published = images[path].get('published_version', pending.get('version'))
                if published != version:
                    item['carried_from_version'] = published
            size_used += len(raw)
            previews[path] = {'encoding': 'base64' if media == _IMAGE else 'utf-8', 'content': content}
        metadata.append(item)
    task['artifacts'] = metadata
    task['_artifact_snapshot'] = {'version': version, 'fingerprint': task.get('candidate_fingerprint'), 'previews': previews}


def open_preview(task, version, path, sha256):
    _media_type(path)
    if type(version) is not int:
        raise ValueError('ARTIFACT_PREVIEW_CHANGED')
    if version != task['approval_version']:
        archived = (task.get('_artifact_delivery_history') or {}).get(str(version))
        if archived is None:
            raise ValueError('ARTIFACT_PREVIEW_CHANGED')
        task = archived
    saved = task.get('_artifact_snapshot') or {}
    if (version != task['approval_version'] or version != saved.get('version') or
            saved.get('fingerprint') != task.get('candidate_fingerprint')):
        raise ValueError('ARTIFACT_PREVIEW_CHANGED')
    item = next((row for row in task.get('artifacts', []) if row['path'] == path), None)
    preview = saved['previews'].get(path)
    if not item or not item['available'] or not preview:
        raise ValueError('ARTIFACT_UNAVAILABLE')
    content = preview['content']
    raw = _decode_png(content) if preview['encoding'] == 'base64' else content.encode('utf-8')
    if (version != item['version'] or sha256 != item['sha256'] or len(raw) != item['size'] or
            hashlib.sha256(raw).hexdigest() != sha256):
        raise ValueError('ARTIFACT_PREVIEW_CHANGED')
    result = {key: item[key] for key in ('path', 'label', 'media_type', 'sha256', 'size', 'version')} | preview
    revision = task.get('document_revision')
    if revision and revision['path'] == path:
        result['round_diff'] = task['round_diff']
    elif revision and 'carried_from_version' in item:
        result['carried_from_version'] = item['carried_from_version']
    return result


def archive_delivery(task):
    version = task['approval_version']
    signed = task['integration']['artifact_sha256']
    if signed != {item['path']: item['sha256'] for item in task['artifacts']}:
        raise ValueError('ARTIFACT_PREVIEW_CHANGED')
    for path, digest in signed.items():
        open_preview(task, version, path, digest)
    task.setdefault('_artifact_delivery_history', {})[str(version)] = {
        key: copy.deepcopy(task[key]) for key in (
            'approval_version', 'candidate_fingerprint', 'artifacts', '_artifact_snapshot',
            'completion', 'integration', 'round_diff', 'document_revision') if key in task
    }


def delivery_history(task):
    return [{key: copy.deepcopy(delivery[key]) for key in ('approval_version', 'completion', 'integration')}
            for delivery in (task.get('_artifact_delivery_history') or {}).values()]
