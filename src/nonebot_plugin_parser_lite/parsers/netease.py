from typing import ClassVar

from ..exception import ParseException
from .base import (
    BaseParser,
    ContentItem,
    MatchWithParams,
    Platform,
    PlatformEnum,
    handle,
)


class NCMParser(BaseParser):
    platform: ClassVar[Platform] = Platform(
        name=PlatformEnum.NETEASE, display_name="网易云音乐"
    )

    @handle("163cn.tv", r"https?://[^\s]*?163cn\.tv/[a-zA-Z0-9]+")
    async def _parse_163cn(self, searched: MatchWithParams):
        return await self.parse_with_redirect(searched[0])

    @handle("music.163.com", params={"id": {"as_int": True}})
    @handle("music.163.com", r"song/(?P<id>\d+)")
    async def _parse_netease(self, searched: MatchWithParams):
        ncm_id = searched["id"]
        resp = await self.httpx.get(
            "https://parse-api.sokoko.org/api/netease/song",
            params={"music_id": ncm_id, "quality": "standard"},
        )
        data = resp.json()
        if data["code"] != 200:
            raise ParseException(f"接口返回错误: {data}")
        music_data = data["data"]
        mid = music_data["id"]
        audio_url = music_data["download_url"]
        if not audio_url.startswith("http"):
            raise ParseException("无效音乐URL")
        duration = music_data["duration_seconds"]
        audio_content = self.create_audio(
            url_or_task=audio_url, duration=duration, cache_key=f"netease:{mid}"
        )

        contents: list[ContentItem] = []
        if cover_url := music_data["cover"]:
            contents.append(self.create_image(cover_url, need_send=False))

        contents.append(audio_content)
        if lyric := music_data["lyric"]:
            contents.append(lyric)

        extra = {
            "album": music_data["album"],
        }

        return self.result(
            title=music_data["title"],
            author=self.create_author(
                name=music_data["artist"], avatar_url=music_data["artist_pic"]
            ),
            url=f"https://music.163.com/song/{mid}",
            content=contents,
            extra=extra,
        )
