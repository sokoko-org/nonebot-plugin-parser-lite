import base64
import hashlib
import hmac
import json
import secrets
from typing import Any

SIGN_KEY = b"9FF169D646A3"


def serialize_request(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _tea_encrypt(block: bytes, key: bytes) -> bytes:
    left = int.from_bytes(block[:4], "big")
    right = int.from_bytes(block[4:], "big")
    k0, k1, k2, k3 = (int.from_bytes(key[i : i + 4], "big") for i in range(0, 16, 4))
    total = 0
    for _ in range(16):
        total = (total + 0x9E3779B9) & 0xFFFFFFFF
        left = (
            left + (((right << 4) + k0) ^ (right + total) ^ ((right >> 5) + k1))
        ) & 0xFFFFFFFF
        right = (
            right + (((left << 4) + k2) ^ (left + total) ^ ((left >> 5) + k3))
        ) & 0xFFFFFFFF
    return left.to_bytes(4, "big") + right.to_bytes(4, "big")


def encrypt_tencent_tea(data: bytes, key: bytes, random: bytes | None = None) -> bytes:
    pad = (8 - ((len(data) + 10) & 7)) & 7
    random = secrets.token_bytes(pad + 2) if random is None else random
    if len(random) != pad + 2:
        raise ValueError("random must contain pad + 2 bytes")
    plain = bytes([pad | 0xF8]) + random + data + bytes(7)
    previous_cipher = previous_xored = bytes(8)
    out = bytearray()
    for offset in range(0, len(plain), 8):
        xored = bytes(
            a ^ b for a, b in zip(plain[offset : offset + 8], previous_cipher)
        )
        cipher = bytes(a ^ b for a, b in zip(_tea_encrypt(xored, key), previous_xored))
        out.extend(cipher)
        previous_xored, previous_cipher = xored, cipher
    return bytes(out)


def build_sign_headers(
    body: bytes,
    *,
    user: str,
    guid: str,
    timestamp: int,
    ct: str = "19",
    cv: str = "2121",
) -> dict[str, str]:
    encoded = base64.b64encode(body)[::-1]
    digest = hmac.new(SIGN_KEY, encoded, hashlib.sha1).digest()
    prefix = bytes(65 + b % 26 for b in secrets.token_bytes(12))
    sign = base64.b64encode(prefix + digest).decode("ascii")
    key = (sign[:8] + sign[-8:]).encode("ascii")
    context = f"{ct}&{cv}&&{user}&{timestamp}&{guid}&".encode()
    mask = base64.b64encode(encrypt_tencent_tea(context, key)).decode("ascii")
    return {"Sign": sign, "Mask": mask}
