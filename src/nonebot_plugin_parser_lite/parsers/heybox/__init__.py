from typing import Any, ClassVar

from httpx import HTTPError

from ...utils.format import format_num
from ...utils.log import logger
from ..base import (
    BaseParser,
    Comment,
    MatchWithParams,
    ParseException,
    Platform,
    PlatformEnum,
    handle,
    pconfig,
)
from .encrypt import build_url
from .model import BaseResult


class HeyBoxParser(BaseParser):
    platform: ClassVar[Platform] = Platform(
        name=PlatformEnum.HEYBOX, display_name="小黑盒"
    )

    def __init__(self):
        super().__init__()
        self.headers.update(
            {
                "Referer": "https://api.maxjia.com/",
                "User-Agent": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko) Chrome/41.0.2272.118 Safari/537.36 ApiMaxJia/1.0",
            }
        )

    async def _request(
        self, link_id: str, *, comments: bool = False, video: bool = False
    ) -> dict[str, Any]:
        response = await self.httpx.get(
            build_url(link_id, comments=comments, video=video), headers=self.headers
        )
        response.raise_for_status()
        res = response.json()
        if res.get("status") == "show_captcha":
            raise ParseException("验证码挑战，暂时无法获取该帖子")
        if res.get("status") != "ok":
            raise ParseException(f"小黑盒解析失败: {res}")
        return res if video else res["result"]

    @handle("api.xiaoheihe.cn/v3/bbs/app/api/web/share", params={"link_id": {}})
    @handle("xiaoheihe.cn/bbs/post_share", params={"link_id": {}})
    @handle("xiaoheihe.cn/app/bbs", r"link\/(?P<link_id>[A-Za-z0-9]+)")
    async def _parse(self, searched: MatchWithParams):
        link_id = searched["link_id"]
        data = BaseResult.from_web_view(await self._request(link_id))
        if pconfig.max_comments:
            try:
                detail = BaseResult.from_app(
                    await self._request(link_id, comments=True)
                )
            except (ParseException, HTTPError, ValueError, KeyError) as exc:
                logger.warning(f"评论请求失败: {exc}")
            else:
                detail.link.linkid = data.link.linkid or detail.link.linkid
                detail.link.text = data.link.text
                detail.link.description = data.link.description
                detail.link.has_video = data.link.has_video or detail.link.has_video
                detail.link.video_url = data.link.video_url or detail.link.video_url
                detail.link.video_thumb = (
                    data.link.video_thumb or detail.link.video_thumb
                )
                detail.link.duration = data.link.duration or detail.link.duration
                data = detail

        if data.link.has_video and not data.link.video_url:
            video = await self._request(str(data.link.linkid or link_id), video=True)
            data.link.video_url = video["video_url"]
            data.link.video_thumb = video.get("video_thumb")
            data.link.duration = video.get("duration", 0)

        comments = self._build_comments(data)

        return self.result(
            title=data.link.title,
            content=data.link.build_content(cache_key=f"heybox:{link_id}"),
            timestamp=data.link.create_at,
            url=f"https://www.xiaoheihe.cn/app/bbs/link/{link_id}",
            author=self.create_author(
                name=data.link.user.username,
                avatar_url=data.link.user.avatar_url,
                avatar_cache_key=f"heybox:{data.link.user.userid}",
            ),
            comments=comments,
            stats=self.create_stats(
                view_count=format_num(data.link.click),
                like_count=format_num(data.link.link_award_num),
                comment_count=format_num(data.link.comment_num),
                share_count=format_num(data.link.forward_num),
                collect_count=format_num(data.link.favour_count),
                extra={"battery": ("电池", format_num(data.link.battery.count))},
            ),
        )

    def _build_comments(self, data: BaseResult) -> list[Comment]:
        """
        根据小黑盒返回的数据构建评论和子回复列表。该方法会处理根评论和其下的所有子评论

        :param data: 已转换好的帖子结果数据
        :return: Comment 列表
        """
        comments: list[Comment] = []
        if not pconfig.max_comments:
            return comments

        for wrapper in data.comments:
            comment_list = wrapper.comment
            if not comment_list:
                continue

            root = comment_list[0]
            root_comment = self.create_comment(
                author=self.create_author(
                    name=root.user.username,
                    avatar_url=root.user.avatar_url,
                    avatar_cache_key=f"heybox:{root.user.userid}",
                    location=root.ip_location,
                ),
                content=root.content,
                timestamp=root.create_at,
                stats=self.create_stats(
                    like_count=format_num(root.up),
                    comment_count=format_num(root.child_num),
                ),
            )

            for child in comment_list[1:]:
                root_comment.replies.append(
                    self.create_comment(
                        author=self.create_author(
                            name=child.user.username,
                            avatar_url=child.user.avatar_url,
                            avatar_cache_key=f"heybox:{child.user.userid}",
                            location=child.ip_location,
                        ),
                        content=child.content,
                        timestamp=child.create_at,
                        stats=self.create_stats(
                            like_count=format_num(child.up),
                            comment_count=format_num(child.child_num),
                        ),
                    )
                )

            comments.append(root_comment)

        return comments
