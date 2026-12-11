"""小黑盒 App 匿名请求签名，仅使用标准库。"""

import hmac
import secrets
import time
from urllib.parse import urlencode

POST_PATH = "/bbs/app/link/web/view"
COMMENTS_PATH = "/bbs/app/link/tree/v2"
VIDEO_PATH = "/bbs/app/api/video/info"
HMAC_KEY = b"LFEJGJJOKCEHODNMNFIKKONFBKIHJFKB"
NONCE_CHARS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
HEYBOX_ID = "-1"


def get_hkey(path: str, timestamp: int, debug_info: str) -> str:
    """对 path + 时间戳 + DebugInfo 做 HMAC-SHA512，再计算自定义 CRC32。"""
    message = f"{path.rstrip('/')}/{timestamp}{debug_info}".encode()
    crc = 0xFFFFFFFF
    for byte in hmac.digest(HMAC_KEY, message, "sha512"):
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x88A4B5A0 if crc & 1 else 0)
    return f"{crc ^ 0xFFFFFFFF:08X}"


def build_url(link_id: str, *, comments: bool = False, video: bool = False) -> str:
    path = VIDEO_PATH if video else COMMENTS_PATH if comments else POST_PATH
    timestamp = int(time.time())
    device_id = secrets.token_hex(8)
    params = {
        "link_id": link_id,
        "version": "1.3.396",
        "imei": device_id,
        "nonce": "".join(secrets.choice(NONCE_CHARS) for _ in range(32)),
        "hkey": get_hkey(path, timestamp, device_id + HEYBOX_ID),
        "os_type": "Android",
        "x_os_type": "Android",
        "_time": timestamp,
        "x_app": "heybox",
    }
    if video:
        params["x_client_type"] = "mobile"
        return f"https://api.xiaoheihe.cn{path}?{urlencode(params)}"
    params.update(
        {
            "page": 1,
            "limit": 30,
            "is_first": 1,
            "owner_only": 0,
            "hide_cy": 0,
            "x_client_type": "mobile",
            "channel": "heybox",
            "time_zone": "Asia/Shanghai",
        }
        if comments
        else {"return_json": 1}
    )
    return f"https://api.xiaoheihe.cn{path}?{urlencode(params)}"
