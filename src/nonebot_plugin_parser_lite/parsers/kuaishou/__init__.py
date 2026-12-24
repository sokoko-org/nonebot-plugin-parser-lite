from secrets import choice
from string import ascii_letters, digits
from typing import ClassVar, TypeVar
from urllib.parse import urljoin

from msgspec.json import Decoder

from ..base import (
    BaseParser,
    MatchWithParams,
    Platform,
    PlatformEnum,
    handle,
    pconfig,
)
from .comment import decoder as commentDecoder
from .photo import decoder as photoDecoder

T = TypeVar("T")


class KuaiShouParser(BaseParser):
    """快手解析器"""

    platform: ClassVar[Platform] = Platform(
        name=PlatformEnum.KUAISHOU, display_name="快手"
    )

    # https://v.kuaishou.com/2yAnzeZ
    @handle("v.kuaishou.com", r"v\.kuaishou\.com/[A-Za-z\d._?%&+\-=/#]+")
    async def parse_short(self, searched: MatchWithParams):
        return await self.parse_with_redirect(f"https://{searched[0]}")

    @handle("kuaishou.com", r"short-video/(?P<photo_id>[A-Za-z\d]+)")
    @handle("chenzhongtech.com", r"fw/photo/(?P<photo_id>[A-Za-z\d]+)")
    @handle("gifshow.com", r"fw/photo/(?P<photo_id>[A-Za-z\d]+)")
    async def _parse(self, searched: MatchWithParams):
        photo = (
            await self.fetch(
                "ugH5App/photo/simple/info", searched["photo_id"], photoDecoder
            )
        ).photo
        if pconfig.max_comments:
            comments = (
                await self.fetch("photo/comment/list", photo.photoId, commentDecoder)
            ).comment_list
        else:
            comments = []

        return self.result(
            author=photo.author,
            content=photo.content,
            stats=photo.stats,
            comments=comments,
            timestamp=photo.timestamp // 1000,
            url=f"https://m.gifshow.com/fw/photo/{photo.photoId}",
        )

    async def fetch(self, path: str, photo_id: str, decoder: Decoder[T]):
        res = await self.httpx.post(
            urljoin("https://www.kuaishou.com/rest/wd/", path),
            json={"photoId": photo_id, "count": pconfig.max_comments},
            cookies={
                "did": "web_"
                + "".join(choice(ascii_letters + digits) for _ in range(32))
            },
        )
        return decoder.decode(res.content)
