from ...constants import STICKER_CDN
from ...creator import Creator
from ...data import Comment, ContentItem, PollOption
from ...download import DOWNLOADER
from .PbPageReqIdl_pb2 import PbPageReqIdl
from .PbPageResIdl_pb2 import PbPageResIdl
from .types import (
    Contents,
    FragAt,
    FragEmoji,
    FragImage,
    FragLink,
    FragText,
    FragVideo,
    FragVoice,
    Post,
    Posts,
)


def make_req(tid: int) -> bytes:
    req_proto = PbPageReqIdl()
    req_proto.data.common._client_type = 2
    req_proto.data.common._client_version = "12.64.1.1"
    req_proto.data.kz = tid
    req_proto.data.pn = 1
    req_proto.data.rn = 30
    req_proto.data.r = 0
    req_proto.data.lz = 0
    req_proto.data.with_floor = 1
    req_proto.data.floor_sort_type = 1
    req_proto.data.floor_rn = 5
    return req_proto.SerializeToString()


async def pack_req(data: bytes) -> bytes:
    """
    打包移动端protobuf请求

    :param data: protobuf序列化后的二进制数据
    :return: bytes
    """
    boundary = "-*_r1999"

    body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="data"; filename="file"\r\n'
            f"\r\n"
        ).encode()
        + data
        + f"\r\n--{boundary}--\r\n".encode()
    )

    response = await DOWNLOADER.client.post(
        "http://tiebac.baidu.com/c/f/pb/page",
        headers={
            "x_bd_data_type": "protobuf",
            "Connection": "keep-alive",
            "Accept-Encoding": "gzip",
            "User-Agent": "miku/39",
            "Host": "tiebac.baidu.com",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        params={"cmd": 302001},
        content=body,
    )
    return response.content


def parse_res(data: bytes) -> Posts:
    res = PbPageResIdl()
    res.ParseFromString(data)
    if res.error.errorno:
        raise ValueError(res.error.errmsg)

    data_proto = res.data
    return Posts.from_proto(data_proto)


async def get_post(tid: int) -> Posts:
    req = make_req(tid)
    data = await pack_req(req)
    return parse_res(data)


def build_content(posts: Posts) -> list[ContentItem]:
    """
    构建帖子内容

    :param posts: Posts数据

    :return: 富文本内容列表
    """
    content: list[ContentItem] = [posts.thread.title]

    for part in posts.objs[0].contents.objs:
        if isinstance(part, FragText):
            content.append(part.text)
        elif isinstance(part, FragEmoji):
            content.append(
                Creator.sticker(
                    url=STICKER_CDN.format(platform="tieba", name=part.id),
                    size="small",
                    desc=part.desc,
                )
            )
        elif isinstance(part, FragImage):
            content.append(Creator.graphic(url=part.origin_src))
        elif isinstance(part, FragAt):
            content.append(f"@{part.text} ")
        elif isinstance(part, FragLink):
            content.append(Creator.link(url=str(part.url), title=part.title))
        elif isinstance(part, FragVideo):
            content.append(
                Creator.video(
                    url_or_task=part.src,
                    cover_url=part.cover_src,
                    duration=part.duration,
                )
            )
        elif isinstance(part, FragVoice):
            content.append(
                Creator.audio(
                    url_or_task=f"https://tiebac.baidu.com/c/p/voice?voice_md5={part.md5}&play_from=pb_voice_play",  # amr
                    duration=part.duration,
                )
            )

    if vote := posts.thread.vote_info:
        content.append(
            Creator.poll(
                options=[
                    PollOption(text=option.text, votes=option.vote_num)
                    for option in vote.options
                ],
                title=vote.title,
                total_votes=vote.total_vote,
                total_voters=vote.total_user,
                multiple=vote.is_multi,
            )
        )

    return content


def build_comment(contents: Contents) -> list[ContentItem]:
    """
    构建帖子评论内容

    :param contents: 内容碎片列表
    """
    content: list[ContentItem] = []
    for part in contents.objs:
        if isinstance(part, FragText):
            content.append(part.text)
        elif isinstance(part, FragEmoji):
            content.append(
                Creator.sticker(
                    url=STICKER_CDN.format(platform="tieba", name=part.id),
                    size="small",
                    desc=part.desc,
                )
            )
        elif isinstance(part, FragImage):
            content.append(Creator.graphic(part.origin_src))
        elif isinstance(part, FragAt):
            content.append(f"@{part.text} ")
        elif isinstance(part, FragLink):
            content.append(Creator.link(url=str(part.url), title=part.title))
        elif isinstance(part, FragVoice):
            content.append(
                Creator.audio(
                    url_or_task=f"https://tiebac.baidu.com/c/p/voice?voice_md5={part.md5}&play_from=pb_voice_play",  # amr
                    duration=part.duration,
                )
            )
    return content


def build_comments(posts: list[Post]) -> list[Comment]:
    """
    构建帖子评论

    :param posts: 评论列表
    """
    comments = []

    for post in posts:
        comment_author = Creator.author(
            name=post.user.show_name,
            avatar_url=f"http://tb.himg.baidu.com/sys/portraith/item/{post.user.portrait}",
            id=post.user.portrait,
            location=post.user.ip,
        )
        child_posts = []
        if post.comments:
            child_posts.extend(
                Creator.comment(
                    author=Creator.author(
                        name=comment.user.show_name,
                        avatar_url=f"http://tb.himg.baidu.com/sys/portraith/item/{comment.user.portrait}",
                        id=comment.user.portrait,
                        location=comment.user.ip,
                    ),
                    content=build_comment(comment.contents),
                    timestamp=comment.create_time,
                    stats=Creator.stats(
                        like_count=str(comment.agree) if comment.agree else None
                    ),
                    parent_author=comment_author,
                )
                for comment in post.comments[:3]
            )
        comments.append(
            Creator.comment(
                author=comment_author,
                content=build_comment(post.contents),
                timestamp=post.create_time,
                stats=Creator.stats(
                    like_count=str(post.agree), comment_count=str(post.reply_num)
                ),
                replies=child_posts,
            )
        )
    return comments
