"""RFC 8291 encryption and RFC 8292 VAPID over HTTPS Web Push."""
import base64
import http.client
import json
import os
import re
import struct
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


ENCODING = re.compile(r'[A-Za-z0-9_-]+')
ENDPOINT = re.compile(r'https://[A-Za-z0-9.-]+/[\x21-\x7e]+')
APPLE_HOST = re.compile(r'(?:[a-z0-9-]+\.)+push\.apple\.com')
PUSH_HOSTS = {'fcm.googleapis.com', 'updates.push.services.mozilla.com'}


def encode(value):
    return base64.urlsafe_b64encode(value).decode('ascii').rstrip('=')


def decode(value, size):
    if not isinstance(value, str) or len(value) != (size * 8 + 5) // 6 or not ENCODING.fullmatch(value):
        raise ValueError('PUSH_KEYS_INVALID')
    result = base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))
    if len(result) != size or encode(result) != value:
        raise ValueError('PUSH_KEYS_INVALID')
    return result


def endpoint_url(endpoint):
    # A subscription is an outbound destination. Only built-in browser push
    # services are accepted and the HTTPS client never follows a redirect.
    if (not isinstance(endpoint, str) or len(endpoint) > 2048 or not ENDPOINT.fullmatch(endpoint)
            or '\\' in endpoint or '#' in endpoint):
        raise ValueError('PUSH_ENDPOINT_INVALID')
    url = urlsplit(endpoint)
    if url.netloc != url.hostname or not (url.hostname in PUSH_HOSTS or APPLE_HOST.fullmatch(url.hostname)):
        raise ValueError('PUSH_ENDPOINT_INVALID')
    return url


def coordinates(public_key):
    return public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def public_point(point):
    if len(point) != 65 or point[0] != 4:
        raise ValueError('PUSH_KEYS_INVALID')
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
    except ValueError:
        raise ValueError('PUSH_KEYS_INVALID') from None


def encrypt(payload, receiver, auth, *, salt=None, sender=None):
    if len(payload) > 3993:
        raise ValueError('PUSH_PAYLOAD_TOO_LARGE')
    salt = os.urandom(16) if salt is None else salt
    sender = ec.generate_private_key(ec.SECP256R1()) if sender is None else sender
    sender_key = coordinates(sender.public_key())
    shared = sender.exchange(ec.ECDH(), public_point(receiver))
    ikm = HKDF(hashes.SHA256(), 32, auth, b'WebPush: info\0' + receiver + sender_key).derive(shared)
    key = HKDF(hashes.SHA256(), 16, salt, b'Content-Encoding: aes128gcm\0').derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b'Content-Encoding: nonce\0').derive(ikm)
    header = salt + struct.pack('!IB', 4096, len(sender_key)) + sender_key
    return header + AESGCM(key).encrypt(nonce, payload + b'\x02', None)


def authorization(key, endpoint, now, subject=None):
    url = endpoint_url(endpoint)
    claims = {'aud': f'https://{url.netloc}', 'exp': int(now) + 43200}
    if subject:
        claims['sub'] = subject
    header = encode(b'{"typ":"JWT","alg":"ES256"}')
    body = encode(json.dumps(claims, separators=(',', ':')).encode('ascii'))
    unsigned = f'{header}.{body}'
    r, s = utils.decode_dss_signature(key.sign(unsigned.encode('ascii'), ec.ECDSA(hashes.SHA256())))
    signature = encode(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))
    public = encode(coordinates(key.public_key()))
    return f'vapid t={unsigned}.{signature}, k={public}'


def send(endpoint, headers, wire):
    url = endpoint_url(endpoint)
    destination = url.path + (f'?{url.query}' if url.query else '')
    connection = http.client.HTTPSConnection(url.hostname, timeout=8)
    try:
        connection.request('POST', destination, body=wire, headers=headers)
        with connection.getresponse() as response:
            return response.status, response.getheader('Retry-After')
    finally:
        connection.close()
