import asyncio
from collections.abc import AsyncGenerator
from enum import Enum
import random
import re
import time
from typing import Any
from urllib.parse import parse_qs, urlparse
import uuid

from httpx import AsyncClient, HTTPError, Response, TimeoutException

from ...constants import COMMON_HEADER, COMMON_TIMEOUT
from ...exception import ParseException
from .client import (
    LOGIN_TYPE_QQ,
    LOGIN_TYPE_WX,
    QQMusicClient,
    QQMusicCredential,
)

WX_APPID = "wx48db31d50e334801"
QQ_APPID = "716027609"
QQ_CONNECT_APPID = "100497308"
LOGIN_DEADLINE = 180.0


class QRState(Enum):
    WAITING = "waiting"
    SCANNED = "scanned"
    DONE = "done"
    EXPIRED = "expired"
    REFUSED = "refused"


_QQ_STATES = {
    0: QRState.DONE,
    66: QRState.WAITING,
    67: QRState.SCANNED,
    65: QRState.EXPIRED,
    68: QRState.REFUSED,
}
_WX_STATES = {
    405: QRState.DONE,
    408: QRState.WAITING,
    404: QRState.SCANNED,
    402: QRState.EXPIRED,
    403: QRState.REFUSED,
}


def _ptqr_token(qrsig: str) -> int:
    value = 0
    for char in qrsig:
        value += (value << 5) + ord(char)
    return value & 0x7FFFFFFF


class QQMusicQRLogin:
    """扫码登录会话"""

    def __init__(self, client: QQMusicClient, login_type: int) -> None:
        self._client = client
        self.login_type = login_type
        self._identifier = ""
        self._http = AsyncClient(
            headers=COMMON_HEADER.copy(), timeout=COMMON_TIMEOUT, follow_redirects=True
        )

    @property
    def name(self) -> str:
        return "微信" if self.login_type == LOGIN_TYPE_WX else "QQ"

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, url: str, **kwargs: Any) -> Response:
        try:
            resp = await self._http.get(url, **kwargs)
        except TimeoutException:
            raise
        except HTTPError as exc:
            raise ParseException(f"{self.name}登录请求失败: {exc!r}") from exc
        if resp.status_code >= 400:
            raise ParseException(f"{self.name}登录请求失败: HTTP {resp.status_code}")
        return resp

    async def qrcode(self) -> bytes:
        """生成登录二维码图片"""
        if self.login_type == LOGIN_TYPE_WX:
            page = await self._get(
                "https://open.weixin.qq.com/connect/qrconnect",
                params={
                    "appid": WX_APPID,
                    "redirect_uri": "https://y.qq.com/portal/wx_redirect.html?login_type=2&surl=https://y.qq.com/",
                    "response_type": "code",
                    "scope": "snsapi_login",
                    "state": "STATE",
                    "href": "https://y.qq.com/mediastyle/music_v17/src/css/popup_wechat.css#wechat_redirect",
                },
            )
            match = re.search(r'/connect/qrcode/([^"\'?]+)', page.text) or re.search(
                r'uuid=([^"&]+)"', page.text
            )
            if not match:
                raise ParseException("获取微信登录二维码失败")
            self._identifier = match.group(1)
            image = await self._get(
                f"https://open.weixin.qq.com/connect/qrcode/{self._identifier}",
                headers={"Referer": "https://open.weixin.qq.com/connect/qrconnect"},
            )
            return image.content

        resp = await self._get(
            "https://ssl.ptlogin2.qq.com/ptqrshow",
            params={
                "appid": QQ_APPID,
                "e": "2",
                "l": "M",
                "s": "3",
                "d": "72",
                "v": "4",
                "t": str(random.random()),
                "daid": "383",
                "pt_3rd_aid": QQ_CONNECT_APPID,
            },
            headers={"Referer": "https://xui.ptlogin2.qq.com/"},
        )
        qrsig = resp.cookies.get("qrsig")
        if not qrsig:
            raise ParseException("获取 QQ 登录二维码失败")
        self._identifier = qrsig
        return resp.content

    async def wait(self) -> AsyncGenerator[QRState | QQMusicCredential]:
        """轮询扫码状态"""
        deadline = time.monotonic() + LOGIN_DEADLINE
        last: QRState | None = None
        while time.monotonic() < deadline:
            if self.login_type == LOGIN_TYPE_WX:
                state, code = await self._poll_wx()
            else:
                state, code = await self._poll_qq()
            if state is QRState.DONE:
                yield await self._finish(code)
                return
            if state is not last:
                yield state
                last = state
            if state in (QRState.EXPIRED, QRState.REFUSED):
                return
            if self.login_type == LOGIN_TYPE_QQ:
                # 微信为长轮询，QQ 需要主动间隔
                await asyncio.sleep(2)
        yield QRState.EXPIRED

    async def _poll_wx(self) -> tuple[QRState, str]:
        try:
            resp = await self._get(
                "https://lp.open.weixin.qq.com/connect/l/qrconnect",
                params={"uuid": self._identifier, "_": str(int(time.time() * 1000))},
                headers={"Referer": "https://open.weixin.qq.com/"},
                timeout=35.0,
            )
        except TimeoutException:
            return QRState.WAITING, ""
        match = re.search(r"wx_errcode=(\d+);window\.wx_code='([^']*)'", resp.text)
        if not match:
            raise ParseException("解析微信扫码状态失败")
        state = _WX_STATES.get(int(match[1]), QRState.WAITING)
        return state, match[2]

    async def _poll_qq(self) -> tuple[QRState, str]:
        resp = await self._get(
            "https://ssl.ptlogin2.qq.com/ptqrlogin",
            params={
                "u1": "https://graph.qq.com/oauth2.0/login_jump",
                "ptqrtoken": str(_ptqr_token(self._identifier)),
                "ptredirect": "0",
                "h": "1",
                "t": "1",
                "g": "1",
                "from_ui": "1",
                "ptlang": "2052",
                "action": f"0-0-{int(time.time() * 1000)}",
                "js_ver": "20102616",
                "js_type": "1",
                "pt_uistyle": "40",
                "aid": QQ_APPID,
                "daid": "383",
                "pt_3rd_aid": QQ_CONNECT_APPID,
                "has_onekey": "1",
            },
            headers={
                "Referer": "https://xui.ptlogin2.qq.com/",
                "Cookie": f"qrsig={self._identifier}",
            },
        )
        args = re.findall(r"'((?:\\.|[^'])*)'", resp.text)
        if not args or not args[0].isdigit():
            raise ParseException("解析 QQ 扫码状态失败")
        state = _QQ_STATES.get(int(args[0]), QRState.WAITING)
        # 登录成功时第 3 个参数为 check_sig 跳转地址
        return state, args[2] if state is QRState.DONE and len(args) > 2 else ""

    async def _finish(self, code_or_url: str) -> QQMusicCredential:
        if self.login_type == LOGIN_TYPE_WX:
            if not code_or_url:
                raise ParseException("微信登录未返回 code")
            module, method = "music.login.LoginServer", "Login"
            param: dict[str, Any] = {"code": code_or_url, "strAppid": WX_APPID}
        else:
            module, method = "QQConnectLogin.LoginServer", "QQLogin"
            param = {"code": await self._qq_connect_code(code_or_url)}
        data = await self._client.request(
            module,
            method,
            param,
            comm={
                "ct": "24",
                "cv": "4747474",
                "tmeAppID": "qqmusic",
                "tmeLoginType": str(self.login_type),
            },
        )
        try:
            return QQMusicCredential.from_login(data, self.login_type)
        except ValueError as exc:
            raise ParseException(f"{self.name}登录响应缺少凭证: {exc}") from exc

    async def _qq_connect_code(self, check_sig_url: str) -> str:
        if not check_sig_url.startswith("https://"):
            raise ParseException("QQ 登录响应缺少跳转地址")
        check = await self._get(
            check_sig_url,
            headers={"Referer": "https://xui.ptlogin2.qq.com/"},
            follow_redirects=False,
        )
        cookies = {name: value for name, value in check.cookies.items() if value}
        p_skey = cookies.get("p_skey")
        if not p_skey:
            raise ParseException("QQ 登录未获得 p_skey")
        g_tk = 5381
        for char in p_skey:
            g_tk += (g_tk << 5) + ord(char)
        try:
            authorize = await self._http.post(
                "https://graph.qq.com/oauth2.0/authorize",
                data={
                    "response_type": "code",
                    "client_id": QQ_CONNECT_APPID,
                    "redirect_uri": "https://y.qq.com/portal/wx_redirect.html?login_type=1&surl=https://y.qq.com/",
                    "scope": "get_user_info,get_app_friends",
                    "state": "state",
                    "switch": "",
                    "from_ptlogin": "1",
                    "src": "1",
                    "update_auth": "1",
                    "openapi": "1010_1030",
                    "g_tk": str(g_tk & 0x7FFFFFFF),
                    "auth_time": str(int(time.time() * 1000)),
                    "ui": str(uuid.uuid4()),
                },
                headers={"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())},
                follow_redirects=False,
            )
        except HTTPError as exc:
            raise ParseException(f"QQ 授权请求失败: {exc!r}") from exc
        location = authorize.headers.get("Location", "")
        if code := parse_qs(urlparse(location).query).get("code", [""])[0]:
            return code
        else:
            raise ParseException("QQ 授权未返回 code")
