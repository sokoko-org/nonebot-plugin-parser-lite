import asyncio
from collections.abc import AsyncGenerator
import csv
from enum import Enum
import io
import random
import re
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from httpx import AsyncClient, HTTPError, Response

from ...constants import COMMON_TIMEOUT
from ...exception import ParseException
from ...utils.http import ssl_context
from .client import QQ_HEADERS, QQMusicClient, QQMusicCredential

QQ_APP_ID = "716027609"
QQ_THIRD_APP_ID = "100497308"
QQ_DAID = "383"
LOGIN_JUMP = "https://graph.qq.com/oauth2.0/login_jump"
QR_SHOW_URL = "https://xui.ptlogin2.qq.com/ssl/ptqrshow"
QR_POLL_URL = "https://xui.ptlogin2.qq.com/ssl/ptqrlogin"
AUTHORIZE_URL = "https://graph.qq.com/oauth2.0/authorize"
CALLBACK_URL = "https://y.qq.com/wk_v17/common_login.html?type=QQ&&redirect=1"
LOGIN_DEADLINE = 180.0


class QRState(Enum):
    WAITING = "waiting"
    SCANNED = "scanned"
    EXPIRED = "expired"


def _hash33(value: str, seed: int) -> int:
    result = seed
    for char in value:
        result += (result << 5) + ord(char)
    return result & 0x7FFFFFFF


def _parse_ptui_callback(text: str) -> list[str]:
    match = re.fullmatch(r"\s*ptuiCB\((.*)\)\s*;?\s*", text, re.DOTALL)
    if match is None:
        raise ParseException("解析 QQ 扫码状态失败")
    return next(
        csv.reader(io.StringIO(match[1]), quotechar="'", skipinitialspace=True)
    )


class QQMusicQRLogin:
    """QQ 扫码登录会话"""

    def __init__(self, client: QQMusicClient) -> None:
        self._client = client
        self._qrsig = ""
        self._http = AsyncClient(
            verify=ssl_context(),
            headers={"User-Agent": QQ_HEADERS["User-Agent"]}, timeout=COMMON_TIMEOUT
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def _cookie(self, name: str) -> str:
        return next(
            (
                cookie.value
                for cookie in self._http.cookies.jar
                if cookie.name == name and cookie.value
            ),
            "",
        )

    async def _request(self, method: str, url: str, **kwargs: Any) -> Response:
        try:
            resp = await self._http.request(method, url, **kwargs)
        except HTTPError as exc:
            raise ParseException(f"QQ 登录请求失败: {exc!r}") from exc
        if resp.status_code >= 400:
            raise ParseException(f"QQ 登录请求失败: HTTP {resp.status_code}")
        return resp

    async def qrcode(self) -> bytes:
        """生成登录二维码图片"""
        resp = await self._request(
            "GET",
            QR_SHOW_URL,
            params={
                "l": "M",
                "e": "2",
                "v": "4",
                "s": "3",
                "appid": QQ_APP_ID,
                "t": str(random.random()),
                "daid": QQ_DAID,
                "u1": LOGIN_JUMP,
                "d": "72",
                "pt_3rd_aid": QQ_THIRD_APP_ID,
            },
        )
        self._qrsig = self._cookie("qrsig")
        if not self._qrsig:
            raise ParseException("获取 QQ 登录二维码失败")
        return resp.content

    async def wait(self) -> AsyncGenerator[QRState | QQMusicCredential]:
        """轮询扫码状态"""
        deadline = time.monotonic() + LOGIN_DEADLINE
        last: QRState | None = None
        while time.monotonic() < deadline:
            fields = await self._poll()
            status = fields[0] if fields else ""
            if status == "0":
                yield await self._finish(fields[2] if len(fields) > 2 else "")
                return
            if status == "65":
                yield QRState.EXPIRED
                return
            if status not in {"66", "67"}:
                message = fields[4] if len(fields) > 4 else status
                raise ParseException(f"QQ 扫码登录失败: {message}")
            state = QRState.SCANNED if status == "67" else QRState.WAITING
            if state is not last:
                yield state
                last = state
            await asyncio.sleep(1)
        yield QRState.EXPIRED

    async def _poll(self) -> list[str]:
        resp = await self._request(
            "GET",
            QR_POLL_URL,
            params={
                "ptlang": "2052",
                "pt_js_version": "0daa4751",
                "g": "1",
                "ptredirect": "0",
                "pt_uistyle": "40",
                "action": f"0-0-{int(time.time() * 1000)}",
                "login_sig": "",
                "h": "1",
                "pt_3rd_aid": QQ_THIRD_APP_ID,
                "js_ver": "25072815",
                "aid": QQ_APP_ID,
                "u1": LOGIN_JUMP,
                "from_ui": "1",
                "js_type": "1",
                "t": "1",
                "ptqrtoken": str(_hash33(self._qrsig, 0)),
                "daid": QQ_DAID,
            },
        )
        return _parse_ptui_callback(resp.text)

    async def _finish(self, redirect: str) -> QQMusicCredential:
        if not redirect:
            raise ParseException("QQ 登录响应缺少跳转地址")
        await self._request("GET", redirect, follow_redirects=True)
        code, uin = await self._authorize()
        return await self._client.login(code, uin)

    async def _authorize(self) -> tuple[str, str]:
        p_uin = self._cookie("pt2gguin")
        p_skey = self._cookie("p_skey")
        if not p_uin or not self._cookie("pt_oauth_token") or not p_skey:
            raise ParseException("QQ 登录未获得授权 Cookie")
        state = secrets.token_urlsafe(18)
        resp = await self._request(
            "POST",
            AUTHORIZE_URL,
            data={
                "response_type": "code",
                "client_id": QQ_THIRD_APP_ID,
                "redirect_uri": CALLBACK_URL,
                "scope": "get_user_info",
                "state": state,
                "switch": "",
                "from_ptlogin": "1",
                "src": "1",
                "update_auth": "1",
                "openapi": "1010",
                "g_tk": str(_hash33(p_skey, 5381)),
                "auth_time": str(int(time.time())),
            },
            follow_redirects=False,
        )
        query = parse_qs(urlparse(resp.headers.get("Location", "")).query)
        if query.get("state", [""])[0] != state:
            raise ParseException("QQ 授权响应 state 不匹配")
        code = query.get("code", [""])[0]
        if not code:
            raise ParseException("QQ 授权未返回 code")
        if uin := "".join(char for char in p_uin if char.isdigit()).lstrip("0"):
            return code, uin
        else:
            raise ParseException("QQ 登录未获得有效 QQ 号")
