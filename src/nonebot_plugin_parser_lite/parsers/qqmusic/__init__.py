import asyncio
from collections.abc import AsyncGenerator
from typing import ClassVar

from ...config import pconfig
from ..base import (
    BaseParser,
    ContentItem,
    MatchWithParams,
    ParseException,
    Platform,
    PlatformEnum,
    handle,
)
from .client import LOGIN_TYPE_WX, QQMusicClient, QQMusicCredential
from .login import QQMusicQRLogin, QRState

_STATE_TEXT = {
    QRState.SCANNED: "二维码已扫描，请在设备上确认登录",
    QRState.EXPIRED: "二维码已过期",
    QRState.REFUSED: "用户取消登录",
}


class QQMusicParser(BaseParser):
    platform: ClassVar[Platform] = Platform(
        name=PlatformEnum.QQMUSIC, display_name="QQ音乐"
    )

    def __init__(self):
        super().__init__()
        self.client = QQMusicClient(pconfig.config_dir / "qqmusic_credential.json")
        self._qr_login: QQMusicQRLogin | None = None

    # https://c6.y.qq.com/base/fcgi-bin/u?__=R8HMYy74qYwf
    @handle("c6.y.qq.com/base/fcgi-bin/u", params={"__": {}})
    async def _parse_short(self, searched: MatchWithParams):
        return await self.parse_with_redirect(
            f"https://c6.y.qq.com/base/fcgi-bin/u?__={searched['__']}"
        )

    # https://y.qq.com/n/ryqq_v2/songDetail/0039MnYb0qxYhV
    # https://y.qq.com/n/yqq/song/000Vk1cS3DV3FI.html
    # https://i2.y.qq.com/n3/other/pages/playsong/index.html?ADTAG=ryqq.songDetail&songmid=0039MnYb0qxYhV&songid=0&songtype=0
    # https://i.y.qq.com/v8/playsong.html?songmid=0039MnYb0qxYhV
    @handle("y.qq.com", r"songDetail/(?P<songmid>[A-Za-z0-9]{14})")
    @handle("y.qq.com", r"n/yqq/song/(?P<songmid>[A-Za-z0-9]{14})(?:\.html)?")
    @handle("i.y.qq.com/v8/playsong.html", params={"songmid": {}})
    @handle(
        "i2.y.qq.com/n3/other/pages/playsong/index.html",
        params={"songmid": {}, "ADTAG": {"equals": "ryqq.songDetail"}},
    )
    async def _parse_qqmusic_mid(self, searched: MatchWithParams):
        return await self._parse_qqmusic(searched["songmid"])

    # https://y.qq.com/n/ryqq_v2/songDetail/584161671
    # https://y.qq.com/n/yqq/song/584161671.html
    # https://i2.y.qq.com/n3/other/pages/playsong/index.html?ADTAG=ryqq.songDetail&songmid=&songid=584161671&songtype=0
    # https://i.y.qq.com/v8/playsong.html?songid=496932669
    @handle("y.qq.com", r"songDetail/(?P<songid>[1-9][0-9]*)")
    @handle("y.qq.com", r"n/yqq/song/(?P<songid>[1-9][0-9]*)(?:\.html)?")
    @handle("i.y.qq.com/v8/playsong.html", params={"songid": {}})
    @handle(
        "i2.y.qq.com/n3/other/pages/playsong/index.html",
        params={"songid": {}, "ADTAG": {"equals": "ryqq.songDetail"}},
    )
    async def _parse_qqmusic_songid(self, searched: MatchWithParams):
        return await self._parse_qqmusic(searched["songid"])

    async def _parse_qqmusic(self, music_id: str):
        track = await self.client.track(music_id)
        (audio_url, quality), lyric = await asyncio.gather(
            self.client.song_url(track), self.client.lyric(track)
        )
        mid = track["mid"]
        duration = int(track.get("interval") or 0)
        audio_content = self.create_audio(
            url_or_task=audio_url, duration=duration, cache_key=f"qqmusic:{mid}"
        )
        dis_dura = audio_content.display_duration

        album = track.get("album") or {}
        singers = track.get("singer") or []
        contents: list[ContentItem] = []
        if album_mid := album.get("pmid") or album.get("mid"):
            cover_url = (
                f"https://y.qq.com/music/photo_new/T002R800x800M000{album_mid}.jpg"
            )
            contents.append(self.create_image(cover_url, need_send=False))

        contents.append(audio_content)
        if lyric:
            contents.append(lyric)

        extra = {
            "album": album.get("title") or album.get("name") or "",
            "info": f"时长: {dis_dura} | {quality}",
            "type": "audio",
            "type_tag": "音乐",
        }

        singer_mid = singers[0].get("pmid") or singers[0].get("mid") if singers else ""
        return self.result(
            title=track.get("title") or track.get("name") or "",
            author=self.create_author(
                name="、".join(singer.get("name", "") for singer in singers),
                avatar_url=(
                    f"https://y.qq.com/music/photo_new/T001R800x800M000{singer_mid}.jpg"
                    if singer_mid
                    else None
                ),
            ),
            url=f"https://y.qq.com/n/ryqq_v2/songDetail/{mid}",
            content=contents,
            extra=extra,
        )

    async def login_with_qrcode(self, login_type: int) -> bytes:
        """生成扫码登录二维码；login_type 1=微信 2=QQ"""
        if self._qr_login is not None:
            await self._qr_login.aclose()
        self._qr_login = QQMusicQRLogin(self.client, login_type)
        return await self._qr_login.qrcode()

    async def check_qr_state(self) -> AsyncGenerator[str]:
        """轮询扫码状态"""
        login = self._qr_login
        if login is None:
            yield "请先生成二维码"
            return
        try:
            async for state in login.wait():
                if isinstance(state, QQMusicCredential):
                    await self.client.save_credential(state)
                    kind = "微信" if state.login_type == LOGIN_TYPE_WX else "QQ"
                    yield f"QQ 音乐{kind}登录成功"
                    return
                if message := _STATE_TEXT.get(state):
                    yield message
        except ParseException as exc:
            yield f"登录失败: {exc.message}"
        finally:
            await login.aclose()
            if self._qr_login is login:
                self._qr_login = None

    async def aclose(self) -> None:
        if self._qr_login is not None:
            await self._qr_login.aclose()
        await self.client.aclose()
        await super().aclose()
