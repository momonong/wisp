"""Bounds and identity for images explicitly selected on a case draft."""

import base64
import binascii
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath
from struct import unpack_from
import unicodedata
from zlib import crc32


MAX_IMAGES = 4
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_IMAGES_BYTES = 5 * 1024 * 1024
MAX_IMAGE_BASE64 = 4 * ((MAX_IMAGE_BYTES + 2) // 3)
# A 5 MiB collection expands once in MIME and again in Gmail's JSON `raw`.
# Keep the encoded request and subsequent readback within the transport limit.
MAX_IMAGE_MAIL_RAW = 10 * 1024 * 1024
IMAGE_EXTENSIONS = {'image/jpeg': {'.jpg', '.jpeg'}, 'image/png': {'.png'}}
MAX_IMAGE_PIXELS = 50_000_000
JPEG_FRAME_MARKERS = {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf}


def image_descriptor(filename, mime_type, data):
    return {'filename': filename, 'mime_type': mime_type, 'size': len(data),
            'sha256': sha256(data).hexdigest()}


@dataclass(frozen=True)
class CaseImage:
    filename: str
    mime_type: str
    data: bytes

    def descriptor(self):
        return image_descriptor(self.filename, self.mime_type, self.data)


def decode_selection(selection):
    if not isinstance(selection, list):
        raise ValueError('CASE_ATTACHMENT_INVALID')
    if len(selection) > MAX_IMAGES:
        raise ValueError('CASE_ATTACHMENT_COUNT_LIMIT')
    entries = []
    size = 0
    for entry in selection:
        if not isinstance(entry, dict):
            raise ValueError('CASE_ATTACHMENT_INVALID')
        if entry.keys() == {'retain'} and type(entry['retain']) is int and 0 <= entry['retain'] < MAX_IMAGES:
            entries.append(entry['retain'])
            continue
        image = _decode_upload(entry)
        size += len(image.data)
        if size > MAX_IMAGES_BYTES:
            raise ValueError('CASE_ATTACHMENT_TOTAL_LIMIT')
        entries.append(image)
    return entries


def _decode_upload(entry):
    if entry.keys() != {'filename', 'mime_type', 'data'}:
        raise ValueError('CASE_ATTACHMENT_INVALID')
    filename, mime_type, encoded = entry['filename'], entry['mime_type'], entry['data']
    if not isinstance(filename, str) or not 1 <= len(filename) <= 180:
        raise ValueError('CASE_ATTACHMENT_FILENAME_INVALID')
    filename = unicodedata.normalize('NFC', filename)
    if (filename != filename.strip() or filename.startswith('.') or '/' in filename or '\\' in filename
            or any(unicodedata.category(character).startswith('C') for character in filename)):
        raise ValueError('CASE_ATTACHMENT_FILENAME_INVALID')
    if (not isinstance(mime_type, str)
            or PurePosixPath(filename).suffix.lower() not in IMAGE_EXTENSIONS.get(mime_type, ())):
        raise ValueError('CASE_ATTACHMENT_TYPE_INVALID')
    if not isinstance(encoded, str) or not encoded:
        raise ValueError('CASE_ATTACHMENT_BASE64_INVALID')
    if len(encoded) > MAX_IMAGE_BASE64:
        raise ValueError('CASE_ATTACHMENT_FILE_LIMIT')
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('CASE_ATTACHMENT_BASE64_INVALID') from None
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError('CASE_ATTACHMENT_FILE_LIMIT')
    matches = _jpeg_header(data) if mime_type == 'image/jpeg' else _png_chunks(data)
    if not matches:
        raise ValueError('CASE_ATTACHMENT_IMAGE_INVALID')
    return CaseImage(filename, mime_type, data)


def _png_chunks(data):
    if len(data) < 45 or not data.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'):
        return False
    width, height = unpack_from('>II', data, 16)
    if not 0 < width * height <= MAX_IMAGE_PIXELS:
        return False
    offset, pixels = 8, False
    view = memoryview(data)
    while offset + 12 <= len(data):
        size, kind = unpack_from('>I4s', data, offset)
        end = offset + 8 + size
        if end + 4 > len(data) or crc32(view[offset + 4:end]) != unpack_from('>I', data, end)[0]:
            return False
        if kind == b'IEND':
            return size == 0 and pixels and end + 4 == len(data)
        if kind == b'IDAT' and size:
            pixels = True
        offset = end + 4
    return False


def _jpeg_header(data):
    if not data.startswith(b'\xff\xd8\xff') or not data.endswith(b'\xff\xd9'):
        return False
    offset, frame_found = 2, False
    while offset + 4 < len(data) and data[offset] == 0xff:
        # The format permits padding with additional 0xff bytes before a marker.
        while offset < len(data) and data[offset] == 0xff:
            offset += 1
        if offset + 2 >= len(data):
            return False
        marker, size = unpack_from('>BH', data, offset)
        start, end = offset + 3, offset + 1 + size
        if size < 2 or end > len(data) - 2:
            return False
        if marker in JPEG_FRAME_MARKERS:
            if size < 8:
                return False
            height, width = unpack_from('>HH', data, start + 1)
            frame_found = 0 < width * height <= MAX_IMAGE_PIXELS
        if marker == 0xda:
            return frame_found and size >= 6 and end < len(data) - 2
        offset = end
    return False


def select_images(selection, existing):
    images = []
    for item in selection:
        if isinstance(item, CaseImage):
            images.append(item)
        elif item < len(existing):
            images.append(existing[item])
        else:
            raise ValueError('CASE_ATTACHMENT_NOT_FOUND')
    if len({image.filename.casefold() for image in images}) != len(images):
        raise ValueError('CASE_ATTACHMENT_DUPLICATE_FILENAME')
    if sum(len(image.data) for image in images) > MAX_IMAGES_BYTES:
        raise ValueError('CASE_ATTACHMENT_TOTAL_LIMIT')
    return images
