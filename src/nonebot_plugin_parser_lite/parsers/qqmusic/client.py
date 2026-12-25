import asyncio
from dataclasses import asdict, dataclass, fields
import hashlib
from http.cookiejar import CookieJar, DefaultCookiePolicy
import json
import secrets
import time
from typing import Any
import zlib

from anyio import Path
from httpx import AsyncClient, HTTPError

from ...constants import COMMON_TIMEOUT
from ...exception import ParseException, TipException
from ...utils.http import ssl_context
from ...utils.log import logger
from .qrc import decode_lyric_field
from .sign import build_sign_headers, serialize_request

U6_URL = "https://u6.y.qq.com/cgi-bin/musicu.fcg"
MUSICS_URL = "https://u.y.qq.com/cgi-bin/musics.fcg"
LOGIN_SERVICE = "music.login.LoginServer.Login"
NOT_LOGGED_IN_TIP = "QQ 音乐未登录，请登录后使用"
CODE_NO_LYRIC = 24001
CODE_NO_PERMISSION = 104003
STREAM_HOST = "https://ws.stream.qqmusic.qq.com/"
TRANSIENT_CODES = frozenset({-500003})
TRANSIENT_RETRIES = 2

QQ_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/89.0.4389.90 Safari/537.36 Edg/89.0.774.54"
    ),
    "Content-Type": "application/json; charset=utf-8",
    "Accept": "*/*",
    "DNT": "1",
    "Sec-GPC": "1",
}
SIGNED_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Content-Type": "application/json; charset=utf-8",
}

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


def _find_credentials(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        if value.get("musickey"):
            return value
        children = value.values()
    elif isinstance(value, list):
        children = value
    else:
        return None
    for child in children:
        if (found := _find_credentials(child)) is not None:
            return found
    return None


@dataclass(slots=True)
class QQMusicCredential:
    musicid: str
    musickey: str
    key_expires_in: int = 0
    musickey_create_time: int = 0
    refresh_key: str = ""
    refresh_token: str = ""

    @classmethod
    def from_response(
        cls, data: Any, base: "QQMusicCredential | None" = None, musicid: str = ""
    ) -> "QQMusicCredential":
        found = _find_credentials(data)
        if found is None:
            raise ParseException("QQ 音乐响应缺少 musickey")
        old = base.to_dict() if base else {}
        musicid = str(
            found.get("str_musicid")
            or found.get("musicid")
            or old.get("musicid")
            or musicid
        )
        if not musicid.isdecimal() or musicid == "0":
            raise ParseException("QQ 音乐响应缺少有效的 musicid")
        return cls(
            musicid=musicid,
            musickey=str(found["musickey"]),
            key_expires_in=int(
                found.get("keyExpiresIn") or old.get("key_expires_in") or 0
            ),
            musickey_create_time=int(found.get("musickeyCreateTime") or time.time()),
            refresh_key=str(found.get("refresh_key") or old.get("refresh_key", "")),
            refresh_token=str(
                found.get("refresh_token") or old.get("refresh_token", "")
            ),
        )

    @property
    def expires_at(self) -> int:
        return self.musickey_create_time + self.key_expires_in

    @property
    def expired(self) -> bool:
        return self.key_expires_in > 0 and self.expires_at <= time.time()

    @property
    def can_refresh(self) -> bool:
        return bool(self.refresh_key and self.refresh_token)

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
            verify=ssl_context(),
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

    async def credential(self) -> QQMusicCredential | None:
        """获取登录凭证，过期时自动续期；未登录返回 None"""
        async with self._lock:
            if not self._loaded:
                await self._load()
            credential = self._credential
            if credential is None or not credential.expired:
                return credential
            if not credential.can_refresh:
                logger.warning("QQ 音乐凭证已过期且缺少刷新凭据，请重新登录")
                return credential
            try:
                refreshed = await self._refresh(credential)
            except ParseException as exc:
                logger.warning(f"续期 QQ 音乐凭证失败: {exc.message}")
                return credential
            await self._save(refreshed)
            logger.info("QQ 音乐凭证已续期")
            return refreshed

    async def require_credential(self) -> QQMusicCredential:
        credential = await self.credential()
        if credential is None:
            raise TipException(NOT_LOGGED_IN_TIP)
        return credential

    async def _refresh(self, credential: QQMusicCredential) -> QQMusicCredential:
        data = await self._call(
            U6_URL,
            {
                "comm": {"tmeLoginType": 2},
                LOGIN_SERVICE: {
                    "method": "Login",
                    "module": "music.login.LoginServer",
                    "param": {
                        "musicid": int(credential.musicid),
                        "musickey": credential.musickey,
                        "refresh_key": credential.refresh_key,
                        "refresh_token": credential.refresh_token,
                    },
                },
            },
            LOGIN_SERVICE,
        )
        return QQMusicCredential.from_response(data, credential)

    async def login(self, code: str, uin: str) -> QQMusicCredential:
        """用 QQ 互联授权 code 换取凭证"""
        data = await self._call(
            U6_URL,
            {
                "comm": {
                    "_channelid": "20",
                    "_os_version": "6.2.9200-2",
                    "authst": "",
                    "ct": "19",
                    "cv": "2121",
                    "guid": hashlib.md5(uin.encode()).hexdigest(),
                    "patch": "118",
                    "psrf_access_token_expiresAt": 0,
                    "psrf_qqaccess_token": "",
                    "psrf_qqopenid": "",
                    "psrf_qqunionid": "",
                    "tmeAppID": "qqmusic",
                    "tmeLoginType": 2,
                    "uin": int(uin),
                    "wid": int(uin),
                },
                LOGIN_SERVICE: {
                    "method": "Login",
                    "module": "music.login.LoginServer",
                    "param": {
                        "code": code,
                        "deviceName": "nonebot2",
                        "forceRefreshToken": 1,
                        "onlyNeedAccessToken": 0,
                    },
                },
            },
            LOGIN_SERVICE,
        )
        return QQMusicCredential.from_response(data, musicid=uin)

    @staticmethod
    def _signed_comm(credential: QQMusicCredential) -> dict[str, Any]:
        return {
            "_channelid": "208",
            "_os_version": "6.2.9200-2",
            "authst": credential.musickey,
            "ct": "19",
            "cv": "2121",
            "guid": secrets.token_hex(16),
            "patch": "118",
            "psrf_access_token_expiresAt": 0,
            "psrf_qqaccess_token": "",
            "psrf_qqopenid": "",
            "psrf_qqunionid": "",
            "tmeAppID": "qqmusic",
            "tmeLoginType": 2,
            "uin": int(credential.musicid),
            "wid": "",
        }

    async def _call(
        self,
        url: str,
        payload: dict[str, Any],
        key: str,
        *,
        sign_user: str | None = None,
    ) -> dict[str, Any]:
        method = payload[key]["method"]
        body = serialize_request(payload)
        comm = payload.get("comm") or {}
        for attempt in range(TRANSIENT_RETRIES + 1):
            timestamp = int(time.time())
            if sign_user is None:
                headers = dict(QQ_HEADERS)
            else:
                headers = {
                    **SIGNED_HEADERS,
                    **build_sign_headers(
                        body,
                        user=sign_user,
                        guid=str(comm.get("guid") or ""),
                        timestamp=timestamp,
                        ct=str(comm.get("ct", "19")),
                        cv=str(comm.get("cv", "2121")),
                    ),
                }
            try:
                resp = await self.http.post(
                    url,
                    params={"pcachetime": timestamp},
                    headers=headers,
                    content=body,
                )
                resp.raise_for_status()
                result = resp.json()
            except (HTTPError, ValueError) as exc:
                raise ParseException(f"QQ 音乐请求失败: {method} {exc!r}") from exc
            item = result.get(key) if isinstance(result, dict) else None
            if not isinstance(item, dict):
                raise ParseException(f"QQ 音乐响应异常: {method}")
            code = item.get("code")
            if code in TRANSIENT_CODES and attempt < TRANSIENT_RETRIES:
                await asyncio.sleep(0.2)
                continue
            if code != 0:
                raise QQMusicAPIError(method, code)
            data = item.get("data")
            if not isinstance(data, dict):
                raise ParseException(f"QQ 音乐响应缺少数据: {method}")
            return data
        raise AssertionError("unreachable")

    async def signed_request(
        self,
        module: str,
        method: str,
        param: dict[str, Any],
        credential: QQMusicCredential,
        *,
        comm: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self._call(
            MUSICS_URL,
            {
                "comm": comm or self._signed_comm(credential),
                "req_0": {"module": module, "method": method, "param": param},
            },
            "req_0",
            sign_user=credential.musicid,
        )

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
        data = await self.signed_request(
            "music.trackInfo.UniformRuleCtrl",
            "CgiGetTrackInfo",
            param,
            await self.require_credential(),
        )
        tracks = data.get("tracks")
        if not isinstance(tracks, list) or not tracks:
            raise TipException("QQ 音乐没有查到这首歌")
        song = tracks[0]
        if len(tracks) != 1 or not isinstance(song, dict):
            raise ParseException("QQ 音乐歌曲详情格式异常")
        if music_id.isdecimal():
            matched = song.get("id") == int(music_id)
        else:
            matched = song.get("mid") == music_id
        if not matched or not isinstance(song.get("mid"), str) or not song["mid"]:
            raise ParseException("QQ 音乐返回的歌曲与请求不符")
        return song

    async def song_url(self, track: dict[str, Any]) -> tuple[str, str]:
        """按音质从高到低获取非加密文件地址，返回 (url, 音质名)"""
        credential = await self.require_credential()
        file = track.get("file") or {}
        media_mid = file.get("media_mid") or track["mid"]
        results: list[int] = []
        for prefix, ext, size_key, name in PLAIN_QUALITIES:
            if not file.get(size_key):
                continue
            filename = f"{prefix}{media_mid}.{ext}"
            comm = self._signed_comm(credential)
            data = await self.signed_request(
                "music.vkey.GetVkey",
                "UrlGetVkey",
                {
                    "guid": comm["guid"],
                    "filename": [filename],
                    "songmid": [track["mid"]],
                    "songtype": [track.get("type", 0)],
                },
                credential,
                comm=comm,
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
        try:
            data = await self._call(
                U6_URL,
                {
                    "comm": {"ct": "19", "cv": "2121"},
                    "music": {
                        "module": "music.musichallSong.PlayLyricInfo",
                        "method": "GetPlayLyricInfo",
                        "param": {
                            "crypt": 0,
                            "ct": 19,
                            "cv": 1873,
                            "lrc_t": 0,
                            "qrc": 1,
                            "qrc_t": 0,
                            "roma": 1,
                            "roma_t": 0,
                            "trans": 1,
                            "trans_t": 0,
                            "type": track.get("type", 0),
                            "songMID": track["mid"],
                        },
                    },
                },
                "music",
            )
            lyric, _ = await asyncio.to_thread(decode_lyric_field, data.get("lyric"))
            return lyric
        except QQMusicAPIError as exc:
            if exc.code != CODE_NO_LYRIC:
                logger.warning(f"获取歌词失败: {exc.message}")
            return ""
        except (ParseException, ValueError, TypeError, zlib.error) as exc:
            logger.warning(f"获取歌词失败: {exc!r}")
            return ""
