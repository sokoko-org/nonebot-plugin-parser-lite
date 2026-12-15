from datetime import UTC, datetime
import hmac
import secrets
import struct
import time
from typing import Literal
from urllib.parse import urlencode

_PATHS = {
    "tree": "/bbs/app/link/tree/v2",
    "web": "/bbs/app/link/web/view",
    "video": "/bbs/app/api/video/info",
}
HMAC_KEY = b"LFEJGJJOKCEHODNMNFIKKONFBKIHJFKB"
NONCE_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
HEYBOX_ID = "-1"
DEVICE_ID = secrets.token_hex(8)
APP_VERSION = "1.3.396"
OS_VERSION = "12"
SHADER_VERSION = "14"
POLY_HKEY = 0x88A4B5A0
POLY_RND = 0xAD350290
MASK64 = 0xFFFFFFFFFFFFFFFF

# fmt: off
_K = (
    0x428A2F98D728AE22, 0x7137449123EF65CD, 0xB5C0FBCFEC4D3B2F,
    0xE9B5DBA58189DBBC, 0x3956C25BF348B538, 0x59F111F1B605D019,
    0x923F82A4AF194F9B, 0xAB1C5ED5DA6D8118, 0xD807AA98A3030242,
    0x12835B0145706FBE, 0x243185BE4EE4B28C, 0x550C7DC3D5FFB4E2,
    0x72BE5D74F27B896F, 0x80DEB1FE3B1696B1, 0x9BDC06A725C71235,
    0xC19BF174CF692694, 0xE49B69C19EF14AD2, 0xEFBE4786384F25E3,
    0x0FC19DC68B8CD5B5, 0x240CA1CC77AC9C65, 0x2DE92C6F592B0275,
    0x4A7484AA6EA6E483, 0x5CB0A9DCBD41FBD4, 0x76F988DA831153B5,
    0x983E5152EE66DFAB, 0xA831C66D2DB43210, 0xB00327C898FB213F,
    0xBF597FC7BEEF0EE4, 0xC6E00BF33DA88FC2, 0xD5A79147930AA725,
    0x06CA6351E003826F, 0x142929670A0E6E70, 0x27B70A8546D22FFC,
    0x2E1B21385C26C926, 0x4D2C6DFC5AC42AED, 0x53380D139D95B3DF,
    0x650A73548BAF63DE, 0x766A0ABB3C77B2A8, 0x81C2C92E47EDAEE6,
    0x92722C851482353B, 0xA2BFE8A14CF10364, 0xA81A664BBC423001,
    0xC24B8B70D0F89791, 0xC76C51A30654BE30, 0xD192E819D6EF5218,
    0xD69906245565A910, 0xF40E35855771202A, 0x106AA07032BBD1B8,
    0x19A4C116B8D2D0C8, 0x1E376C085141AB53, 0x2748774CDF8EEB99,
    0x34B0BCB5E19B48A8, 0x391C0CB3C5C95A63, 0x4ED8AA4AE3418ACB,
    0x5B9CCA4F7763E373, 0x682E6FF3D6B2B8A3, 0x748F82EE5DEFB2FC,
    0x78A5636F43172F60, 0x84C87814A1F0AB72, 0x8CC702081A6439EC,
    0x7BA0EA2D98160007, 0x7EABF2D0C21F964A, 0x8DBE8D038B409545,
    0x90BB1721582E8285, 0x99A2AD45936D4E61, 0x9F86E289FE03E73A,
    0xA84C4472FAA9A82F, 0xB3DF34FCE89E0532, 0xB99BB8D7B173534F,
    0xBC76CBAB1AEA1F9C, 0xC226A69A780F3CC3, 0xD304F19AA233957D,
    0xDE1BE20A212129DD, 0xE39BB43755141950, 0xEE84927CEA48DDD2,
    0xF3EDD2773C523B67, 0xFBFDFE53A8D32F2A, 0x0BEE2C7AB77E9E25,
    0x0E90181CF1B09E56, 0x25F57204C725BED8,
)
_IV = (
    0x6A09E667F3BCC908, 0xBB67AE8584CAA73B, 0x3C6EF372FE94F82B,
    0xA54FF53A5F1D36F1, 0x510E527FADE682D1, 0x9B05688C2B3E6C1F,
    0x1F83D9ABFB41BD6B, 0x5BE0CD19137E2179,
)
# fmt: on


def _make_crc_table(poly: int) -> tuple[int, ...]:
    table = []
    for n in range(256):
        for _ in range(8):
            n = (n >> 1) ^ (poly if n & 1 else 0)
        table.append(n)
    return tuple(table)


_CRC_TABLES = {poly: _make_crc_table(poly) for poly in (POLY_HKEY, POLY_RND)}


def _crc32(data: bytes, poly: int) -> int:
    """反射 CRC32"""
    table = _CRC_TABLES[poly]
    crc = 0xFFFFFFFF
    for byte in data:
        crc = (crc >> 8) ^ table[(crc ^ byte) & 0xFF]
    return crc ^ 0xFFFFFFFF


_BLOCK = struct.Struct(">16Q")
_DIGEST = struct.Struct(">8Q")


def _custom_sha512(data: bytes) -> bytes:
    """魔改 SHA-512：K 常量与轮函数旋转位数均与标准不同"""
    size = len(data)
    padded = (
        data + b"\x80" + bytes((-(size + 17)) % 128 + 8) + (size * 8).to_bytes(8, "big")
    )

    m = MASK64
    k = _K
    h0, h1, h2, h3, h4, h5, h6, h7 = _IV
    for offset in range(0, len(padded), 128):
        w = list(_BLOCK.unpack_from(padded, offset))
        for i in range(16, 80):
            x = w[i - 15]
            y = w[i - 2]
            s0 = ((x >> 1) | (x << 63)) ^ ((x >> 8) | (x << 56)) ^ (x >> 7)
            s1 = ((y >> 38) | (y << 26)) ^ ((y >> 55) | (y << 9)) ^ (y >> 6)
            w.append((s1 + w[i - 7] + s0 + w[i - 16]) & m)

        a, b, c, d, e, f, g, h = h0, h1, h2, h3, h4, h5, h6, h7
        for i in range(80):
            t1 = (
                h
                + (
                    ((e >> 14) | (e << 50))
                    ^ ((e >> 18) | (e << 46))
                    ^ ((e >> 41) | (e << 23))
                )
                + ((e & (f ^ g)) ^ f)
                + k[i]
                + w[i]
            ) & m
            t2 = (
                ((a >> 21) | (a << 43))
                ^ ((a >> 31) | (a << 33))
                ^ ((a >> 39) | (a << 25))
            ) + ((a & (b | c)) | (b & c))
            h, g, f, e, d, c, b, a = g, f, e, (d + t1) & m, c, b, a, (t1 + t2) & m

        h0 = (h0 + a) & m
        h1 = (h1 + b) & m
        h2 = (h2 + c) & m
        h3 = (h3 + d) & m
        h4 = (h4 + e) & m
        h5 = (h5 + f) & m
        h6 = (h6 + g) & m
        h7 = (h7 + h) & m

    return _DIGEST.pack(h0, h1, h2, h3, h4, h5, h6, h7)


def _custom_hmac_sha512(key: bytes, data: bytes) -> bytes:
    """魔改 HMAC：ipad/opad 为 0x52 / 0x6c"""
    if len(key) > 128:
        key = _custom_sha512(key)
    key = key.ljust(128, b"\x00")
    ipad = bytes(k ^ 0x52 for k in key)
    opad = bytes(k ^ 0x6C for k in key)
    return _custom_sha512(opad + _custom_sha512(ipad + data))


def _e_e2(text: str) -> bytes:
    raw = text.encode()
    nul = raw.find(0)
    raw = raw[: min(127, len(raw) if nul < 0 else nul)]
    out = bytearray()
    for i, c in enumerate(raw):
        x = (c & 0x7F) ^ 0x37
        out.append(((c & 7) << 4) ^ 0x37 if x == 0 or (i + 1) % 3 == 0 else x)
    return bytes(out)


def _e_e3(text: str) -> bytes:
    out = bytearray()
    for i, c in enumerate(_e_e2(text)):
        x = (c & 0x7F) ^ 0x46
        out.append((((c & 31) << 2) ^ 0x46) & 0xFF if x == 0 or (i + 1) % 5 == 0 else x)
    return bytes(out)


def make_nonce(timestamp: int) -> str:
    """按 UTC 日期从 NONCE_CHARS 中选出当日 32 字符词表，再随机生成 32 位 nonce"""
    date = datetime.fromtimestamp(timestamp, UTC)
    day = date.year * 10000 + date.month * 100 + date.day
    alphabet = "".join(NONCE_CHARS[(day + 705 + i * 7) % 62] for i in range(32))
    return "".join(secrets.choice(alphabet) for _ in range(32))


def get_hkey(path: str, timestamp: int, debug_info: str) -> str:
    message = f"{path.rstrip('/')}/{timestamp}{debug_info}".encode()
    return f"{_crc32(hmac.digest(HMAC_KEY, message, 'sha512'), POLY_HKEY):08X}"


def get_rnd(
    path: str,
    timestamp: int,
    debug_info: str,
    os_version: str = OS_VERSION,
    version: str = APP_VERSION,
    shader_version: str = SHADER_VERSION,
) -> str:
    digest = _custom_hmac_sha512(
        _e_e2(f"{path.rstrip('/')}/{timestamp}"),
        _e_e3(debug_info + os_version + version),
    ).hex()
    return f"{shader_version}:{_crc32(digest.encode(), POLY_RND):X}"


def build_url(link_id: str, kind: Literal["tree", "web", "video"] = "tree") -> str:
    """
    构造带签名的小黑盒 App 接口 URL

    :param kind: tree 为 tree/v2 帖子详情+评论，web 为文章正文，video 为视频信息
    """
    path = _PATHS[kind]
    timestamp = int(time.time())
    debug_info = DEVICE_ID + HEYBOX_ID
    params = {
        "link_id": link_id,
        "heybox_id": HEYBOX_ID,
        "version": APP_VERSION,
        "imei": DEVICE_ID,
        "nonce": make_nonce(timestamp),
        "hkey": get_hkey(path, timestamp, debug_info),
        "_rnd": get_rnd(path, timestamp, debug_info),
        "os_version": OS_VERSION,
        "os_type": "Android",
        "x_os_type": "Android",
        "_time": timestamp,
        "x_app": "heybox",
        "device_info": "2201123C",
        "build": 1135,
        "dw": 411,
        "time_zone": "Asia/Shanghai",
        "x_client_type": "mobile",
        "channel": "heybox",
    }
    if kind == "tree":
        params |= {
            "page": 1,
            "limit": 30,
            "is_first": 1,
            "owner_only": 0,
            "hide_cy": 0,
        }
    elif kind == "web":
        params["return_json"] = 1
    return f"https://api.xiaoheihe.cn{path}?{urlencode(params)}"
