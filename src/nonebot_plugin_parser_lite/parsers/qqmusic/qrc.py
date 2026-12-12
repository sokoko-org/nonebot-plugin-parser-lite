import base64
from functools import lru_cache
import html
import re
from typing import Any, NamedTuple
import zlib

QRC_KEY = b"!@#)(*$%123ZXC!@!@#)(NHL"


# fmt: off
_SBOX = (
    (14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7,
     0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8,
     4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0,
     15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13),
    (15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10,
     3, 13, 4, 7, 15, 2, 8, 15, 12, 0, 1, 10, 6, 9, 11, 5,
     0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15,
     13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9),
    (10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8,
     13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1,
     13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7,
     1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12),
    (7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15,
     13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9,
     10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4,
     3, 15, 0, 6, 10, 10, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14),
    (2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9,
     14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6,
     4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14,
     11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3),
    (12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11,
     10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8,
     9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6,
     4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13),
    (4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1,
     13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6,
     1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2,
     6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12),
    (13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7,
     1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2,
     7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8,
     2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11),
)

_IP0 = (57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
        61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7)
_IP1 = tuple(b - 1 for b in _IP0)

_P = (15, 6, 19, 20, 28, 11, 27, 16, 0, 14, 22, 25, 4, 17, 30, 9,
      1, 7, 23, 13, 31, 26, 2, 8, 18, 12, 29, 5, 21, 10, 3, 24)

_ROUND_SHIFT = (1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1)
_PERM_C = (56, 48, 40, 32, 24, 16, 8, 0, 57, 49, 41, 33, 25, 17, 9, 1,
           58, 50, 42, 34, 26, 18, 10, 2, 59, 51, 43, 35)
_PERM_D = (62, 54, 46, 38, 30, 22, 14, 6, 61, 53, 45, 37, 29, 21, 13, 5,
           60, 52, 44, 36, 28, 20, 12, 4, 27, 19, 11, 3)
_COMPRESSION = (13, 16, 10, 23, 0, 4, 2, 27, 14, 5, 20, 9, 22, 18, 11, 3,
                25, 7, 15, 6, 26, 19, 12, 1, 40, 51, 30, 36, 46, 54, 29, 39,
                50, 44, 32, 47, 43, 48, 38, 55, 33, 52, 45, 41, 49, 35, 28, 31)
_ENCRYPT, _DECRYPT = 1, 0
# fmt: on


def _bitnum(a: bytes, b: int, c: int) -> int:
    index = (b // 32) * 4 + 3 - (b % 32) // 8
    return ((a[index] >> (7 - b % 8)) & 1) << c


def _bitnum_intr(a: int, b: int, c: int) -> int:
    return ((a >> (31 - b)) & 1) << c


def _bitnum_intl(a: int, b: int, c: int) -> int:
    return ((a << b) & 0x80000000) >> c


def _sbox_index(a: int) -> int:
    return (a & 32) | ((a & 31) >> 1) | ((a & 1) << 4)


def _initial_permutation(data: bytes) -> tuple[int, int]:
    s0 = s1 = 0
    for i in range(32):
        s0 |= _bitnum(data, _IP0[i], 31 - i)
        s1 |= _bitnum(data, _IP1[i], 31 - i)
    return s0, s1


def _inverse_permutation(s0: int, s1: int) -> bytes:
    out = bytearray(8)
    for k, index in enumerate((3, 2, 1, 0, 7, 6, 5, 4)):
        value = 0
        for j in range(4):
            bit = 7 - k + 8 * j
            value |= _bitnum_intr(s1, bit, 7 - 2 * j) | _bitnum_intr(s0, bit, 6 - 2 * j)
        out[index] = value
    return bytes(out)


def _expand(r: int) -> int:
    t1 = (
        _bitnum_intl(r, 31, 0)
        | ((r & 0xF0000000) >> 1)
        | _bitnum_intl(r, 4, 5)
        | _bitnum_intl(r, 3, 6)
        | ((r & 0x0F000000) >> 3)
        | _bitnum_intl(r, 8, 11)
        | _bitnum_intl(r, 7, 12)
        | ((r & 0x00F00000) >> 5)
        | _bitnum_intl(r, 12, 17)
        | _bitnum_intl(r, 11, 18)
        | ((r & 0x000F0000) >> 7)
        | _bitnum_intl(r, 16, 23)
    )
    t2 = (
        _bitnum_intl(r, 15, 0)
        | ((r & 0x0000F000) << 15)
        | _bitnum_intl(r, 20, 5)
        | _bitnum_intl(r, 19, 6)
        | ((r & 0x00000F00) << 13)
        | _bitnum_intl(r, 24, 11)
        | _bitnum_intl(r, 23, 12)
        | ((r & 0x000000F0) << 11)
        | _bitnum_intl(r, 28, 17)
        | _bitnum_intl(r, 27, 18)
        | ((r & 0x0000000F) << 9)
        | _bitnum_intl(r, 0, 23)
    )
    return (((t1 >> 8) & 0xFFFFFF) << 24) | ((t2 >> 8) & 0xFFFFFF)


def _permute_p(s: int) -> int:
    out = 0
    for i, b in enumerate(_P):
        out |= _bitnum_intl(s, b, i)
    return out & 0xFFFFFFFF


def _f(r: int, key48: int) -> int:
    e = _expand(r) ^ key48
    s = 0
    for i in range(8):
        s |= _SBOX[i][_sbox_index((e >> (42 - 6 * i)) & 63)] << (28 - 4 * i)
    return _permute_p(s)


def _key_schedule(key: bytes, mode: int) -> tuple[int, ...]:
    schedule = [0] * 16
    c = sum(_bitnum(key, _PERM_C[i], 31 - i) for i in range(28))
    d = sum(_bitnum(key, _PERM_D[i], 31 - i) for i in range(28))
    for i in range(16):
        shift = _ROUND_SHIFT[i]
        c = ((c << shift) | (c >> (28 - shift))) & 0xFFFFFFF0
        d = ((d << shift) | (d >> (28 - shift))) & 0xFFFFFFF0
        row = bytearray(6)
        for j in range(24):
            row[j // 8] |= _bitnum_intr(c, _COMPRESSION[j], 7 - j % 8)
        for j in range(24, 48):
            row[j // 8] |= _bitnum_intr(d, _COMPRESSION[j] - 27, 7 - j % 8)
        schedule[15 - i if mode == _DECRYPT else i] = int.from_bytes(row, "big")
    return tuple(schedule)


def _decrypt_schedules() -> tuple[tuple[int, ...], ...]:
    return (
        _key_schedule(QRC_KEY[16:], _DECRYPT),
        _key_schedule(QRC_KEY[8:], _ENCRYPT),
        _key_schedule(QRC_KEY[:], _DECRYPT),
    )


class _Tables(NamedTuple):
    ip: tuple[tuple[int, ...], ...]
    fp: tuple[tuple[int, ...], ...]
    e: tuple[tuple[int, ...], ...]
    sp: tuple[tuple[int, ...], ...]
    keys: tuple[tuple[int, ...], ...]


@lru_cache(maxsize=1)
def _tables() -> _Tables:
    def byte_table(func, width: int, pos: int) -> tuple[int, ...]:
        shift = 8 * (width - 1 - pos)
        return tuple(func(v << shift) for v in range(256))

    def ip(value: int) -> int:
        s0, s1 = _initial_permutation(value.to_bytes(8, "big"))
        return (s0 << 32) | s1

    def fp(value: int) -> int:
        return int.from_bytes(
            _inverse_permutation(value >> 32, value & 0xFFFFFFFF), "big"
        )

    single = [
        tuple(_permute_p(_SBOX[i][_sbox_index(x)] << (28 - 4 * i)) for x in range(64))
        for i in range(8)
    ]
    sp = tuple(
        tuple(single[2 * i][x >> 6] | single[2 * i + 1][x & 63] for x in range(4096))
        for i in range(4)
    )
    return _Tables(
        ip=tuple(byte_table(ip, 8, pos) for pos in range(8)),
        fp=tuple(byte_table(fp, 8, pos) for pos in range(8)),
        e=tuple(byte_table(_expand, 4, pos) for pos in range(4)),
        sp=sp,
        keys=_decrypt_schedules(),
    )


def qrc_des_decrypt(data: bytes) -> bytes:
    t = _tables()
    ip0, ip1, ip2, ip3, ip4, ip5, ip6, ip7 = t.ip
    fp0, fp1, fp2, fp3, fp4, fp5, fp6, fp7 = t.fp
    e0, e1, e2, e3 = t.e
    sp0, sp1, sp2, sp3 = t.sp
    passes = t.keys
    out = bytearray()
    for offset in range(0, len(data) - 7, 8):
        b = int.from_bytes(data[offset : offset + 8], "big")
        v = (
            ip0[b >> 56]
            | ip1[(b >> 48) & 255]
            | ip2[(b >> 40) & 255]
            | ip3[(b >> 32) & 255]
            | ip4[(b >> 24) & 255]
            | ip5[(b >> 16) & 255]
            | ip6[(b >> 8) & 255]
            | ip7[b & 255]
        )
        left, right = v >> 32, v & 0xFFFFFFFF
        for keys in passes:
            for k in keys:
                x = (
                    e0[right >> 24]
                    | e1[(right >> 16) & 255]
                    | e2[(right >> 8) & 255]
                    | e3[right & 255]
                ) ^ k
                left, right = (
                    right,
                    left
                    ^ (
                        sp0[x >> 36]
                        | sp1[(x >> 24) & 4095]
                        | sp2[(x >> 12) & 4095]
                        | sp3[x & 4095]
                    ),
                )

            left, right = right, left
        v = (left << 32) | right
        b = (
            fp0[v >> 56]
            | fp1[(v >> 48) & 255]
            | fp2[(v >> 40) & 255]
            | fp3[(v >> 32) & 255]
            | fp4[(v >> 24) & 255]
            | fp5[(v >> 16) & 255]
            | fp6[(v >> 8) & 255]
            | fp7[v & 255]
        )
        out += b.to_bytes(8, "big")
    return bytes(out)


_CONTENT_RE = {
    name: re.compile(rf'<{name}\s[^>]*?LyricContent="(.*?)"\s*/>', re.S)
    for name in ("Lyric_1", "Lyric_2", "Lyric_3")
}
_LINE_RE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_WORD_TIMING_RE = re.compile(r"\(\d+,\d+\)")


def decrypt_qrc_xml(hex_blob: str) -> str:
    text = hex_blob.strip()
    if not text or text.startswith("<"):
        return text
    plain = qrc_des_decrypt(bytes.fromhex(text))
    return zlib.decompress(plain).decode("utf-8", errors="replace")


def qrc_content(xml_text: str, name: str = "Lyric_1") -> str:
    match = _CONTENT_RE[name].search(xml_text)
    return html.unescape(match[1]).replace("\r\n", "\n") if match else ""


def decode_qrc(hex_blob: str) -> str:
    if not hex_blob or not hex_blob.strip():
        return ""
    return qrc_content(decrypt_qrc_xml(hex_blob)).strip()


def _lrc_time(ms: int) -> str:
    minutes, rest = divmod(ms, 60_000)
    return f"{minutes:02d}:{rest // 1000:02d}.{rest % 1000 // 10:02d}"


def qrc_to_lrc(content: str) -> str:
    lines = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        if match := _LINE_RE.match(line):
            text = _WORD_TIMING_RE.sub("", match.group(3))
            lines.append(f"[{_lrc_time(int(match.group(1)))}]{text}")
        else:
            lines.append(_WORD_TIMING_RE.sub("", line))
    return "\n".join(lines)


_HEX_RE = re.compile(r"[0-9A-Fa-f]+")


def decode_lyric_field(value: Any) -> tuple[str, str]:
    if not value:
        return "", ""
    if not isinstance(value, str):
        raise TypeError("lyric field must be a string")
    text = value.strip()
    if len(text) % 16 == 0 and _HEX_RE.fullmatch(text):
        word = decode_qrc(text)
        return qrc_to_lrc(word), word
    return base64.b64decode(text, validate=True).decode("utf-8"), ""
