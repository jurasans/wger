# -*- coding: utf-8 -*-

# wger-companion S-141 - Web Push without a new dependency: VAPID (RFC 8292) signing and aes128gcm payload encryption
# (RFC 8291) on top of `cryptography` and `requests`, which the wger image already ships.
import base64
import os
import struct
import time
from urllib.parse import urlsplit

import jwt
import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

RECORD_SIZE = 4096
VAPID_TTL_SECONDS = 12 * 3600
SEND_TIMEOUT_SECONDS = 10


def b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def generate_vapid_keys() -> dict:
    private = ec.generate_private_key(ec.SECP256R1())
    return {
        'private': b64u_encode(private.private_numbers().private_value.to_bytes(32, 'big')),
        'public': b64u_encode(private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)),
    }


def _private_key(raw_b64u: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(b64u_decode(raw_b64u), 'big'), ec.SECP256R1())


def public_key_for(private_b64u: str) -> str:
    return b64u_encode(_private_key(private_b64u).public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))


def vapid_authorization(endpoint: str, private_b64u: str, subject: str, now: float | None = None) -> str:
    parts = urlsplit(endpoint)
    claims = {'aud': f'{parts.scheme}://{parts.netloc}', 'exp': int((now or time.time()) + VAPID_TTL_SECONDS), 'sub': subject}
    token = jwt.encode(claims, _private_key(private_b64u), algorithm='ES256')
    return f'vapid t={token}, k={public_key_for(private_b64u)}'


def encrypt(payload: bytes, p256dh_b64u: str, auth_b64u: str, *, ephemeral=None, salt: bytes | None = None) -> bytes:
    """RFC 8291 aes128gcm body for one subscription: header (salt, record size, key id = our public key) + ciphertext."""
    ua_public_bytes = b64u_decode(p256dh_b64u)
    auth_secret = b64u_decode(auth_b64u)
    ua_public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public_bytes)

    server_private = ephemeral or ec.generate_private_key(ec.SECP256R1())
    server_public_bytes = server_private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    shared = server_private.exchange(ec.ECDH(), ua_public)

    key_info = b'WebPush: info\x00' + ua_public_bytes + server_public_bytes
    ikm = HKDF(algorithm=hashes.SHA256(), length=32, salt=auth_secret, info=key_info).derive(shared)

    salt = salt or os.urandom(16)
    cek = HKDF(algorithm=hashes.SHA256(), length=16, salt=salt, info=b'Content-Encoding: aes128gcm\x00').derive(ikm)
    nonce = HKDF(algorithm=hashes.SHA256(), length=12, salt=salt, info=b'Content-Encoding: nonce\x00').derive(ikm)

    ciphertext = AESGCM(cek).encrypt(nonce, payload + b'\x02', None)
    header = salt + struct.pack('>I', RECORD_SIZE) + bytes([len(server_public_bytes)]) + server_public_bytes
    return header + ciphertext


def send(endpoint: str, p256dh: str, auth: str, payload: bytes, *, private_b64u: str, subject: str, ttl: int = 86400) -> requests.Response:
    return requests.post(
        endpoint,
        data=encrypt(payload, p256dh, auth),
        headers={
            'Content-Encoding': 'aes128gcm',
            'Content-Type': 'application/octet-stream',
            'TTL': str(ttl),
            'Authorization': vapid_authorization(endpoint, private_b64u, subject),
        },
        timeout=SEND_TIMEOUT_SECONDS,
    )
