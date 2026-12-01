import asyncio
import base64
from dataclasses import asdict, dataclass, fields
from http.cookiejar import CookieJar, DefaultCookiePolicy
import json
import secrets
import time
from typing import Any

from anyio import Path
from httpx import AsyncClient, HTTPError

from ...constants import COMMON_HEADER, COMMON_TIMEOUT
from ...exception import ParseException, TipException
from ...utils.log import logger

MUSICU_URL = "https://u.y.qq.com/cgi-bin/musicu.fcg"
NOT_LOGGED_IN_TIP = "QQ 音乐未登录，请登录后使用"
CODE_NO_LYRIC = 24001
CODE_NO_PERMISSION = 104003
STREAM_HOST = "https://ws.stream.qqmusic.qq.com/"

LOGIN_TYPE_WX = 1
LOGIN_TYPE_QQ = 2

# 距离 musickey 过期不足该秒数时提前刷新
REFRESH_MARGIN = 12 * 60 * 60

PLAIN_QUALITIES: tuple[tuple[str, str, str, str], ...] = (
    ("M800", "mp3", "size_320mp3", "MP3 320K"),
    ("M500", "mp3", "size_128mp3", "MP3 128K"),
    ("C600", "m4a", "size_192aac", "AAC 192K"),
    ("C400", "m4a", "size_96aac", "AAC 96K"),
    ("C200", "m4a", "size_48aac", "AAC 48K"),
)


class QQMusicAPIError(ParseException):
    """QQ 音乐 CGI 返回非 0 业务码"""

    def __init__(self, method: str, code: Any):
        super().__init__(f"QQ 音乐接口返回错误: {method} code={code}")
        self.code = code


def g_tk(musickey: str) -> int:
    value = 5381
    for char in musickey:
        value += (value << 5) + ord(char)
    return value & 0x7FFFFFFF


def _first(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return default


@dataclass(slots=True)
class QQMusicCredential:
    musicid: str
    musickey: str
    login_type: int = LOGIN_TYPE_QQ
    key_expires_in: int = 0
    musickey_create_time: int = 0
    refresh_key: str = ""
    refresh_token: str = ""
    openid: str = ""
    unionid: str = ""
    access_token: str = ""
    expired_at: int = 0

    @classmethod
    def from_login(
        cls, data: dict[str, Any], login_type: int | None = None
    ) -> "QQMusicCredential":
        """从登录/刷新接口响应或本地保存的字典构建凭证"""
        musickey = str(_first(data, "musickey", default=""))
        if login_type is None:
            login_type = int(
                _first(
                    data,
                    "loginType",
                    "login_type",
                    default=LOGIN_TYPE_WX
                    if musickey.startswith("W_X")
                    else LOGIN_TYPE_QQ,
                )
            )
        credential = cls(
            musicid=str(_first(data, "str_musicid", "musicid", default="")),
            musickey=musickey,
            login_type=login_type,
            key_expires_in=int(
                _first(data, "keyExpiresIn", "key_expires_in", default=0)
            ),
            musickey_create_time=int(
                _first(
                    data,
                    "musickeyCreateTime",
                    "musickey_create_time",
                    default=int(time.time()),
                )
            ),
            refresh_key=str(_first(data, "refresh_key", default="")),
            refresh_token=str(_first(data, "refresh_token", default="")),
            openid=str(_first(data, "openid", default="")),
            unionid=str(_first(data, "unionid", default="")),
            access_token=str(_first(data, "access_token", default="")),
            expired_at=int(_first(data, "expired_at", default=0)),
        )
        if not credential.musicid.isdecimal() or credential.musicid == "0":
            raise ValueError("缺少有效的 musicid")
        if not credential.musickey:
            raise ValueError("缺少 musickey")
        return credential

    @property
    def expires_at(self) -> int:
        return self.musickey_create_time + self.key_expires_in

    def needs_refresh(self) -> bool:
        if self.key_expires_in <= 0:
            return False
        return self.expires_at - time.time() <= REFRESH_MARGIN

    @property
    def can_refresh(self) -> bool:
        if not (self.refresh_key and self.refresh_token):
            return False
        return bool(self.openid) if self.login_type == LOGIN_TYPE_WX else True

    def refresh_param(self) -> dict[str, Any]:
        if self.login_type == LOGIN_TYPE_WX:
            return {
                "openid": self.openid,
                "refresh_token": self.refresh_token,
                "str_musicid": self.musicid,
                "musickey": self.musickey,
                "unionid": self.unionid,
                "refresh_key": self.refresh_key,
                "loginMode": 2,
            }
        return {
            "openid": self.openid,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expired_in": self.expired_at,
            "musicid": int(self.musicid),
            "musickey": self.musickey,
            "refresh_key": self.refresh_key,
            "loginMode": 2,
        }

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "QQMusicCredential":
        names = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in names})


class QQMusicClient:
    def __init__(self, credential_file: Path) -> None:
        self._credential_file = credential_file
        self._credential: QQMusicCredential | None = None
        self._loaded = False
        self._lock = asyncio.Lock()
        self.http = AsyncClient(
            headers={**COMMON_HEADER, "Referer": "https://y.qq.com/"},
            timeout=COMMON_TIMEOUT,
            follow_redirects=True,
            cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
        )

    async def aclose(self) -> None:
        await self.http.aclose()

    async def _load(self) -> None:
        self._loaded = True
        if not await self._credential_file.exists():
            return
        try:
            data = json.loads(await self._credential_file.read_text("utf-8"))
            self._credential = QQMusicCredential.from_dict(data)
        except (ValueError, TypeError) as exc:
            logger.warning(f"读取 QQ 音乐凭证失败: {exc!r}")

    async def save_credential(self, credential: QQMusicCredential) -> None:
        async with self._lock:
            await self._save(credential)

    async def _save(self, credential: QQMusicCredential) -> None:
        await self._credential_file.parent.mkdir(parents=True, exist_ok=True)
        await self._credential_file.write_text(
            json.dumps(credential.to_dict(), ensure_ascii=False, indent=2), "utf-8"
        )
        self._credential = credential
        self._loaded = True

    async def credential(
        self, *, force_refresh: bool = False
    ) -> QQMusicCredential | None:
        """获取登录凭证，临近过期时自动刷新；未登录返回 None"""
        async with self._lock:
            if not self._loaded:
                await self._load()
            credential = self._credential
            if credential is None:
                return None
            if not force_refresh and not credential.needs_refresh():
                return credential
            if not credential.can_refresh:
                logger.warning("QQ 音乐凭证即将过期且缺少刷新凭据，请重新登录")
                return credential
            try:
                refreshed = await self._refresh(credential)
            except ParseException as exc:
                logger.warning(f"刷新 QQ 音乐凭证失败: {exc.message}")
                if force_refresh:
                    raise
                return credential
            await self._save(refreshed)
            logger.info("QQ 音乐凭证已刷新")
            return refreshed

    async def require_credential(self) -> QQMusicCredential:
        """获取登录凭证，未登录时提示登录"""
        credential = await self.credential()
        if credential is None:
            raise TipException(NOT_LOGGED_IN_TIP)
        return credential

    async def _refresh(self, credential: QQMusicCredential) -> QQMusicCredential:
        data = await self.request(
            "music.login.LoginServer",
            "Login",
            credential.refresh_param(),
            credential,
        )
        merged = {
            **credential.to_dict(),
            **{k: v for k, v in data.items() if v not in (None, "")},
        }
        # 刷新响应的 musicid 可能为数字，str_musicid 缺失时沿用原值
        merged["str_musicid"] = data.get("str_musicid") or credential.musicid
        try:
            refreshed = QQMusicCredential.from_login(merged, credential.login_type)
        except ValueError as exc:
            raise ParseException(f"QQ 音乐刷新响应缺少有效凭证: {exc}") from exc
        if refreshed.musickey == credential.musickey and refreshed.needs_refresh():
            raise ParseException("QQ 音乐刷新未返回新的 musickey")
        return refreshed

    @staticmethod
    def _comm(credential: QQMusicCredential) -> dict[str, Any]:
        token = str(g_tk(credential.musickey))
        return {
            "ct": "24",
            "cv": "4747474",
            "platform": "yqq.json",
            "chid": "0",
            "format": "json",
            "inCharset": "utf-8",
            "outCharset": "utf-8",
            "notice": "0",
            "need_new_code": "1",
            "uin": credential.musicid,
            "g_tk": token,
            "g_tk_new_20200303": token,
            "authst": credential.musickey,
            "tmeLoginType": str(credential.login_type),
        }

    @staticmethod
    def _cookie(credential: QQMusicCredential) -> str:
        uin, key = credential.musicid, credential.musickey
        return f"uin={uin}; qqmusic_uin={uin}; qm_keyst={key}; qqmusic_key={key}"

    async def request(
        self,
        module: str,
        method: str,
        param: dict[str, Any],
        credential: QQMusicCredential | None = None,
        *,
        comm: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if comm is None:
            if credential is None:
                raise TipException(NOT_LOGGED_IN_TIP)
            comm = self._comm(credential)
        payload = {
            "comm": comm,
            "req_0": {"module": module, "method": method, "param": param},
        }
        headers = {"Cookie": self._cookie(credential)} if credential else {}
        try:
            resp = await self.http.post(MUSICU_URL, json=payload, headers=headers)
            resp.raise_for_status()
            body = resp.json()
        except (HTTPError, ValueError) as exc:
            raise ParseException(f"QQ 音乐请求失败: {method} {exc!r}") from exc
        item = body.get("req_0") if isinstance(body, dict) else None
        if not isinstance(item, dict):
            raise ParseException(f"QQ 音乐响应异常: {method} code={body.get('code')}")
        if item.get("code") != 0:
            raise QQMusicAPIError(method, item.get("code"))
        data = item.get("data")
        if not isinstance(data, dict):
            raise ParseException(f"QQ 音乐响应缺少数据: {method}")
        return data

    async def track(self, music_id: str) -> dict[str, Any]:
        """按 songmid 或数字歌曲 ID 获取歌曲信息"""
        param: dict[str, Any] = {
            "ctx": 0,
            "client": 1,
            "types": [0],
            "modify_stamp": [0],
        }
        if music_id.isdecimal():
            param["ids"] = [int(music_id)]
        else:
            param["mids"] = [music_id]
        data = await self.request(
            "music.trackInfo.UniformRuleCtrl",
            "CgiGetTrackInfo",
            param,
            await self.require_credential(),
        )
        tracks = data.get("tracks") or []
        if not tracks or not tracks[0].get("mid"):
            raise TipException("QQ 音乐没有查到这首歌")
        return tracks[0]

    async def song_url(self, track: dict[str, Any]) -> tuple[str, str]:
        """按音质从高到低获取可直接播放的普通文件地址，返回 (url, 音质名)"""
        credential = await self.require_credential()
        file = track.get("file") or {}
        media_mid = file.get("media_mid") or track["mid"]
        results: list[int] = []
        for prefix, ext, size_key, name in PLAIN_QUALITIES:
            if not file.get(size_key):
                continue
            filename = f"{prefix}{media_mid}.{ext}"
            data = await self.request(
                "music.vkey.GetVkey",
                "UrlGetVkey",
                {
                    "filename": [filename],
                    "guid": secrets.token_hex(16),
                    "songmid": [track["mid"]],
                    "songtype": [track.get("type", 0)],
                    "uin": credential.musicid,
                    "loginflag": 1,
                    "platform": "20",
                },
                credential,
            )
            items = data.get("midurlinfo") or [{}]
            item = items[0]
            purl = item.get("purl") or ""
            if purl and item.get("filename", filename) == filename:
                hosts = [host for host in data.get("sip") or [] if host]
                host = (hosts[0] if hosts else STREAM_HOST).replace(
                    "http://", "https://", 1
                )
                return host + purl, name
            results.append(int(item.get("result") or 0))
        if results and all(code == CODE_NO_PERMISSION for code in results):
            raise TipException("该歌曲需要 VIP 或付费，当前账号无权限")
        raise TipException("无可播放音源")

    async def lyric(self, track: dict[str, Any]) -> str:
        """获取 LRC 歌词，无歌词返回空字符串"""
        credential = await self.require_credential()
        try:
            data = await self.request(
                "music.musichallSong.PlayLyricInfo",
                "GetPlayLyricInfo",
                {
                    "songMID": track["mid"],
                    "songID": track.get("id", 0),
                    "trans": 0,
                    "roma": 0,
                    "qrc": 0,
                    "type": 0,
                },
                credential,
            )
            raw = data.get("lyric") or ""
            return base64.b64decode(raw).decode("utf-8", "replace") if raw else ""
        except QQMusicAPIError as exc:
            if exc.code != CODE_NO_LYRIC:
                logger.warning(f"获取歌词失败: {exc.message}")
            return ""
        except (ParseException, ValueError) as exc:
            logger.warning(f"获取歌词失败: {exc!r}")
            return ""
