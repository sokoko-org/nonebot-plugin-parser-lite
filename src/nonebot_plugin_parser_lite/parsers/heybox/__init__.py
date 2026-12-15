from typing import Any, ClassVar, Literal

from httpx import HTTPError

from ...exception import TipException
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
from .model import BaseResult
from .sign import build_url


class CaptchaException(TipException):
    """触发 IP 风控（show_captcha）"""


# NOTE: 如果不要评论和完整统计信息，只需要正文/视频，可以使用无风控的 web/view
class HeyBoxParser(BaseParser):
    platform: ClassVar[Platform] = Platform(
        name=PlatformEnum.HEYBOX, display_name="小黑盒"
    )

    def __init__(self):
        super().__init__()
        self.headers.update(
            {
                "Referer": "https://api.maxjia.com/",
                "Accept": "application/json",
                "User-Agent": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko) Chrome/41.0.2272.118 Safari/537.36 ApiMaxJia/1.0",
            }
        )

    async def _request(
        self, link_id: str, kind: Literal["tree", "web", "video"] = "tree"
    ) -> dict[str, Any]:
        response = await self.httpx.get(build_url(link_id, kind), headers=self.headers)
        response.raise_for_status()
        res = response.json()
        status = res.get("status")
        if status == "show_captcha":
            # ip 风控，登陆后缓解
            raise CaptchaException("请求过于频繁，请稍后再试")
        if status == "failed":
            # 如 "该内容已被删除"、"作者已设置为私密内容，不可查看"
            result = res.get("result") or {}
            reason = res.get("msg") or result.get("failed_msg")
            raise TipException(reason or "该帖子无法查看")
        if status != "ok":
            raise ParseException(f"小黑盒解析失败: {res.get('msg') or res}")
        return res if kind == "video" else res["result"]

    @handle("api.xiaoheihe.cn/v3/bbs/app/api/web/share", params={"link_id": {}})
    @handle("xiaoheihe.cn/bbs/post_share", params={"link_id": {}})
    @handle("xiaoheihe.cn/app/bbs", r"link\/(?P<link_id>[A-Za-z0-9]+)")
    async def _parse(self, searched: MatchWithParams):
        link_id = searched["link_id"]
        try:
            data = BaseResult.from_app(await self._request(link_id))
        except CaptchaException:
            # tree/v2 被风控时退回 web/view，至少保证正文
            logger.warning("小黑盒 tree/v2 触发风控，回退到 web/view")
            data = BaseResult.from_web_view(await self._request(link_id, "web"))

        if not data.link.text:
            # 文章在 tree/v2 接口中没有正文，需从 web/view 补全
            try:
                web = BaseResult.from_web_view(await self._request(link_id, "web"))
            except (ParseException, HTTPError, ValueError, KeyError) as exc:
                logger.warning(f"小黑盒文章正文获取失败: {exc}")
            else:
                data.link.text = web.link.text

        if data.link.has_video and not data.link.video_url:
            video = await self._request(str(data.link.linkid or link_id), "video")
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
