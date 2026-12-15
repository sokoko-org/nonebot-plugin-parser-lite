import json
import re
from typing import Any, Literal, Self
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag
from msgspec import Struct, convert, field

from ...constants import STICKER_CDN
from ...creator import Creator
from ...data import ContentItem
from ...download import DOWNLOADER
from ...utils.format import (
    HTML_NEWLINE_TAGS,
    append_html_text,
    replace_anchor_hrefs,
    replace_placeholder_to_sticker,
)

HEYBOX_PATTERN = re.compile(r"\[(?P<name>[^]]+)\]")


def size_resolver(name: str) -> Literal["small", "medium"]:
    return "medium" if "bigemoji" in name else "small"


class Battery(Struct):
    count: int | None = None


class User(Struct):
    avatar: str
    username: str
    userid: str | int

    @property
    def avatar_url(self) -> str:
        return (
            self.avatar + "\\"
            if "?" in self.avatar
            and not self.avatar.endswith(">")
            and not self.avatar.endswith("%3E")
            else self.avatar
        )


class Img(Struct):
    url: str


class CommentItem(Struct):
    is_cy: int
    """是否插眼"""
    create_at: int
    text: str
    ip_location: str
    child_num: int
    """评论数"""
    up: int
    """点赞数"""
    user: User
    imgs: list[Img] = field(default_factory=list)

    @property
    def content(self) -> list[ContentItem]:
        content = replace_placeholder_to_sticker(
            self.text, HEYBOX_PATTERN, "heybox", size_resolver
        )
        for img in self.imgs:
            content.append(Creator.image(url=img.url + "\\"))
        if self.is_cy:
            content.append(
                Creator.sticker(
                    url=STICKER_CDN.format(platform="heybox", name="cy"),
                    size="small",
                    desc="插眼",
                )
            )
        return content


class CommentData(Struct):
    comment: list[CommentItem]
    """第一个是主评论，后面都是回复"""


class Link(Struct):
    title: str
    create_at: int
    user: User
    text: str = ""
    """富文本 JSON；文章在 tree/v2 接口中为空，需要从 web/view 补全"""
    linkid: int | None = None
    link_style: int = 100
    has_video: int = 0
    description: str = ""
    ip_location: str = ""
    click: int | None = None
    comment_num: int | None = None
    favour_count: int | None = None
    link_award_num: int | None = None
    forward_num: int | None = None
    battery: Battery = field(default_factory=Battery)
    video_url: str | None = None
    video_thumb: str | None = None
    duration: int = 0

    def build_content(self, cache_key: str | None = None) -> list[ContentItem]:
        """格式化的富文本内容"""
        content: list[ContentItem] = []
        inline_image_paths: set[str] = set()
        try:
            parts = json.loads(self.text)
            for part in parts:
                if part["type"] == "html":
                    content.extend(
                        extract_from_html(part["text"], image_paths=inline_image_paths)
                    )
                elif part["type"] == "text":
                    content.extend(
                        replace_placeholder_to_sticker(
                            part["text"], HEYBOX_PATTERN, "heybox", size_resolver
                        )
                    )
                elif part["type"] == "img":
                    # 文章会将 HTML 内图片以不同 CDN 域名和查询参数再次列出。
                    if urlsplit(part["url"]).path in inline_image_paths:
                        continue
                    if live_url := part.get("live_url"):
                        content.append(
                            Creator.live_photo(
                                video_url=live_url, image_url=part["url"] + "\\"
                            )
                        )
                    else:
                        content.append(Creator.image(url=part["url"] + "\\"))
        except (json.JSONDecodeError, TypeError):
            content.append(self.text)
        if self.has_video and self.video_url:
            content.append(
                Creator.video(
                    url_or_task=(
                        DOWNLOADER.download_m3u8_video(
                            url=self.video_url,
                            cache_key=cache_key,
                            ext_headers={
                                "User-Agent": "2.32.0.00445",
                                "Accept-Encoding": "identity",
                            },
                        )
                        if urlsplit(self.video_url).path.endswith(".m3u8")
                        else self.video_url
                    ),
                    cover_url=self.video_thumb,
                    duration=self.duration,
                    cache_key=cache_key,
                )
            )
        return content


class BaseResult(Struct):
    comments: list[CommentData]
    link: Link

    @classmethod
    def from_web_view(cls, result: dict[str, Any]) -> Self:
        link = result["link"]
        return convert(
            {
                "link": {
                    **link,
                    "text": json.dumps(link["content"], ensure_ascii=False),
                    "user": link["poster"],
                    "link_award_num": link.get("up"),
                },
                "comments": [],
            },
            cls,
        )

    @classmethod
    def from_app(cls, result: dict[str, Any]) -> Self:
        """转换 tree/v2 接口结果（帖子主体分散在 body / bbs_link_content / stats 中）"""
        sections = result["link"]
        body = sections["body"]
        link = {
            **sections.get("bbs_link_content", {}),
            **body,
            **sections["stats"],
            "linkid": body.get("link_id"),
            "create_at": body["create_time"],
        }
        return convert(
            {"link": link, "comments": result.get("comment", {}).get("comments", [])},
            cls,
        )


def extract_from_html(
    html: str, *, image_paths: set[str] | None = None
) -> list[ContentItem]:
    """
    从 HTML 内容中按顺序提取纯文本和图片

    :param html: 包含知乎内容的 HTML 字符串
    :return: 由纯文本字符串和 ContentItem 对象组成的列表
    """

    soup = BeautifulSoup(html, "html.parser")
    replace_anchor_hrefs(soup, "https://www.xiaoheihe.cn/")

    # 忽略 <noscript> 中的内容，避免重复或无效的占位文本干扰顺序
    for noscript in soup.find_all("noscript"):
        noscript.decompose()

    for description in soup.select(".img-desc"):
        previous = description.previous_sibling
        while isinstance(previous, NavigableString) and not str(previous).strip():
            previous = previous.previous_sibling
        if not isinstance(previous, Tag):
            continue
        if not (image := previous if previous.name == "img" else previous.find("img")):
            continue
        if caption := description.get_text(" ", strip=True):
            image["alt"] = image.get("alt") or caption
            description.decompose()

    result: list[ContentItem] = []
    text_buffer: list[str] = []

    def flush_text() -> None:
        append_html_text(result, text_buffer)
        text_buffer.clear()

    for element in soup.descendants:
        # 处理图片标签
        if isinstance(element, Tag) and element.name == "img":
            if src := (
                element.get("data-original")
                or element.get("data-actualsrc")
                or element.get("data-default-watermark-src")
                or element.get("src")
            ):
                flush_text()
                if image_paths is not None:
                    image_paths.add(urlsplit(str(src)).path)
                alt = element.get("alt")
                result.append(
                    Creator.graphic(
                        url=str(src),
                        alt=str(alt) if alt else None,
                    )
                )
        elif isinstance(element, Tag) and element.name in HTML_NEWLINE_TAGS:
            text_buffer.append("\n")
        # 处理纯文本节点
        elif isinstance(element, NavigableString):
            text_buffer.append(str(element))

    flush_text()

    return result
