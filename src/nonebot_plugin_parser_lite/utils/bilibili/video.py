from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import Any, Literal
from urllib.parse import urlsplit

from google.protobuf.json_format import ParseDict

from .a2v import av2bv, bv2av
from .bilibili.app.playurl.v1 import playurl_pb2
from .bilibili.app.view.v1 import view_pb2
from .cdn import (
    get_szbdyd_source,
    is_pcdn_url,
    normalize_cdn_domain,
    pick_cdn_domain,
)
from .client import get_grpc_client, get_http_client
from .credential import Credential
from .exceptions import BiliHelperException
from .sign import enc_app_sign, encWbi, getWbiKeys


class BiliVideoQuality(IntEnum):
    """
    视频的视频流分辨率枚举

    :cvar _144P: 流畅 144P
    :cvar _240P: 流畅 240P
    :cvar _360P: 流畅 360P
    :cvar _480P: 清晰 480P
    :cvar _720P: 高清 720P
    :cvar _720P_PLUS: 高清 720P 高码率
    :cvar _1080P: 高清 1080P
    :cvar AI_REPAIR: 智能修复（人工智能修复画质）
    :cvar _1080P_PLUS: 高清 1080P 高码率
    :cvar _1080P_60: 高清 1080P 60 帧码率
    :cvar _4K: 超清 4K
    :cvar SDR: SDR 增强
    :cvar HDR: 真彩 HDR
    :cvar DOLBY: 杜比视界
    :cvar _8K: 超高清 8K
    """

    _144P = 5
    _240P = 6
    _360P = 16
    _480P = 32
    _720P = 64
    _720P_PLUS = 74
    _1080P = 80
    AI_REPAIR = 100
    _1080P_PLUS = 112
    _1080P_60 = 116
    _4K = 120
    SDR = 122
    HDR = 125
    DOLBY = 126
    _8K = 127

    @property
    def selection_rank(self) -> int:
        """视频清晰度的选择权重"""
        return self.value


class BiliVideoCodecs(StrEnum):
    """
    视频的视频流编码枚举

    :cvar HEV: HEVC(H.265)
    :cvar AVC: AVC(H.264)
    :cvar AV1: AV1
    :cvar UNKNOWN: 未知
    """

    HEV = "hev"
    AVC = "avc"
    AV1 = "av01"
    UNKNOWN = "unknown"

    @classmethod
    def from_codecid(cls, codecid: int) -> "BiliVideoCodecs":
        """根据返回的 codec_id 推断枚举值"""
        return {
            7: cls.AVC,
            12: cls.HEV,
            13: cls.AV1,
        }.get(codecid, cls.UNKNOWN)


class BiliAudioQuality(IntEnum):
    """
    视频的音频流清晰度枚举

    :cvar _64K: 64K
    :cvar _132K: 132K
    :cvar _192K: 192K
    :cvar HI_RES: Hi-Res 无损
    :cvar DOLBY: 杜比全景声
    """

    _64K = 30216
    _132K = 30232
    _192K = 30280
    HI_RES = 30251
    DOLBY = 30250

    @property
    def selection_rank(self) -> int:
        """音频档位的选择权重，声明顺序即优先级"""
        return tuple(type(self)).index(self)


def _parse_legacy_stat(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "view": data.get("vv") or data.get("view", 0),
        "fav": data.get("favorite", data.get("fav", 0)),
    }


def _parse_legacy_info(data: dict[str, Any]) -> view_pb2.ViewReply:
    """将旧版详情映射为 ViewReply"""
    owner_ext = data.get("owner_ext") or {}
    vip = owner_ext.get("vip") or {}
    return ParseDict(
        {
            "bvid": data.get("bvid", ""),
            "short_link": data.get("short_link", ""),
            "season": data.get("season"),
            "req_user": data.get("req_user"),
            "arc": {
                "aid": data["aid"],
                "videos": data.get("videos", 0),
                "type_id": data.get("tid", 0),
                "type_name": data.get("tname", ""),
                "copyright": data.get("copyright", 0),
                "pic": data.get("pic", ""),
                "title": data.get("title", ""),
                "pubdate": data.get("pubdate", 0),
                "ctime": data.get("ctime", 0),
                "desc": data.get("desc", ""),
                "state": data.get("state", 0),
                "access": data.get("access", 0),
                "attribute": data.get("attribute", 0),
                "tags": data.get("tags", []),
                "duration": data.get("duration", 0),
                "mission_id": data.get("mission_id", 0),
                "order_id": data.get("order_id", 0),
                "redirect_url": data.get("redirect_url", ""),
                "forward": data.get("forward", 0),
                "rights": data.get("rights"),
                "author": data.get("owner"),
                "stat": _parse_legacy_stat(data["stat"]),
                "report_result": data.get("report_result", ""),
                "dynamic": data.get("dynamic", ""),
                "first_cid": data.get("cid", 0),
                "dimension": data.get("dimension"),
                "staff_info": data.get("staff_info", data.get("staff", [])),
                "season_id": data.get("season_id", 0),
                "attribute_v2": data.get("attribute_v2", 0),
                "season_theme": data.get("season_theme"),
                "short_link_v2": data.get("short_link_v2", ""),
                "up_from_v2": data.get("up_from_v2", 0),
                "first_frame": data.get("first_frame", ""),
            },
            "pages": [
                {
                    "page": {
                        "cid": page["cid"],
                        "page": page["page"],
                        "from": page.get("from", ""),
                        "part": page.get("part", ""),
                        "duration": page.get("duration", 0),
                        "vid": page.get("vid", ""),
                        "desc": page.get("desc", ""),
                        "webLink": page.get("weblink", ""),
                        "dimension": page.get("dimension"),
                        "first_frame": page.get("first_frame", ""),
                    },
                    "audio": page.get("audio"),
                    "download_title": page.get("download_title", ""),
                    "download_subtitle": page.get("download_subtitle", ""),
                }
                for page in data.get("pages") or []
            ],
            "owner_ext": {
                **owner_ext,
                "vip": {
                    **vip,
                    "type": vip.get("vipType", vip.get("type", 0)),
                    "due_date": vip.get("vipDueDate", vip.get("due_date", 0)),
                },
            },
            "tag": [
                {
                    **tag,
                    "id": tag.get("tag_id", tag.get("id", 0)),
                    "name": tag.get("tag_name", tag.get("name", "")),
                }
                for tag in data.get("tag") or []
            ],
        },
        view_pb2.ViewReply(),
        ignore_unknown_fields=True,
    )


class Video:
    """
    视频类，各种对视频的操作均在里面
    """

    bvid: str
    aid: int

    def __init__(
        self,
        bvid: str | None = None,
        aid: int | None = None,
        credential: Credential | None = None,
    ):
        """
        :param bvid: BV 号. bvid 和 aid 必须提供其中之一, defaults to None
        :param aid: AV 号. bvid 和 aid 必须提供其中之一, defaults to None
        :param credential: Credential 类, defaults to None
        """
        if bvid:
            self.bvid = bvid
            self.aid = bv2av(bvid)
        elif aid:
            self.aid = aid
            self.bvid = av2bv(aid)
        else:
            raise BiliHelperException("请至少提供 bvid 和 aid 中的其中一个参数")
        self.credential = credential
        self.info: view_pb2.ViewReply | None = None

    async def get_info(self) -> view_pb2.ViewReply:
        """
        获取视频信息

        :return: 调用 API 返回的结果
        """
        if not self.info:
            req = view_pb2.ViewReq(bvid=self.bvid)
            self.info = await get_grpc_client().request(
                "/bilibili.app.view.v1.View/View",
                req,
                view_pb2.ViewReply,
                access_token=self.credential.access_token if self.credential else "",
                dedeuserid=self.credential.dedeuserid if self.credential else "",
            )
        if not self.info.pages and self.info.HasField("activity_season"):
            activity = self.info.activity_season
            self.info.arc.CopyFrom(activity.arc)
            self.info.pages.extend(activity.pages)
            self.info.owner_ext.CopyFrom(activity.owner_ext)
            self.info.req_user.CopyFrom(activity.req_user)
            self.info.elec_rank.CopyFrom(activity.elec_rank)
            self.info.history.CopyFrom(activity.history)
            self.info.bvid = activity.bvid
            self.info.honor.CopyFrom(activity.honor)
            self.info.ClearField("staff")
            self.info.staff.extend(activity.staff)
            self.info.ugc_season.CopyFrom(activity.ugc_season)
            self.info.tab.CopyFrom(activity.tab)
            self.info.rank.CopyFrom(activity.rank)
            self.info.short_link = activity.short_link
            self.info.label.CopyFrom(activity.label)
            self.info.dislike.CopyFrom(activity.dislike)
            self.info.player_icon.CopyFrom(activity.player_icon)
            self.info.share_subtitle = activity.share_subtitle
            self.info.cm_config.CopyFrom(activity.cm_config)
            self.info.tf_panel_customized.CopyFrom(activity.tf_panel_customized)
            self.info.argue_msg = activity.argue_msg
            self.info.ecode = activity.ecode
            self.info.custom_config.CopyFrom(activity.custom_config)
            self.info.badge_url = activity.badge_url
            self.info.ClearField("desc_v2")
            self.info.desc_v2.extend(activity.desc_v2)
            self.info.config.CopyFrom(activity.config)
            self.info.online.CopyFrom(activity.online)
            self.info.arc_extra.CopyFrom(activity.arc_extra)
            self.info.reply_preface.CopyFrom(activity.reply_preface)

        if not self.info.arc.stat.view and self.credential:
            legacy = await self.get_info_legacy()
            self.info.arc.stat.CopyFrom(legacy.arc.stat)

        return self.info

    async def get_info_legacy(self) -> view_pb2.ViewReply:
        """获取旧版视频详情"""
        response = await get_http_client().get(
            url="https://app.bilibili.com/x/v2/view",
            params=enc_app_sign(
                {
                    "aid": self.aid,
                    "access_key": self.credential.access_token
                    if self.credential
                    else "",
                }
            ),
        )
        response.raise_for_status()
        result = response.json()
        if result["code"] == -403:
            raise BiliHelperException("该视频需要登录查看")
        if result["code"] != 0:
            raise BiliHelperException(result)
        return _parse_legacy_info(result["data"])

    async def get_up_mid(self) -> int:
        """
        获取视频 up 主的 mid

        :return: up_mid
        """
        info = await self.get_info()
        return info.arc.author.mid

    async def is_episode(self) -> bool:
        """
        判断视频是否是番剧

        :return: 是否是番剧
        """
        info = await self.get_info()
        return info.HasField("season")

    async def get_cid(self, page_index: int) -> int:
        """
        根据分 p 号获取稿件 cid

        :param page_index: 分 p 号
        :raises BiliHelperError: 参数不正确
        :raises BiliHelperError: 分 p 不存在
        :return: _description_
        """
        if page_index < 0:
            raise BiliHelperException("分 p 号必须大于或等于 0")

        info = await self.get_info()
        pages = info.pages

        if len(pages) <= page_index:
            raise BiliHelperException("不存在该分 p")

        page = pages[page_index].page
        return page.cid

    async def get_download_url(
        self,
        page_index: int | None = None,
        cid: int | None = None,
        prefer_codecs: list[BiliVideoCodecs] | None = None,
        video_quality: BiliVideoQuality = BiliVideoQuality._8K,
    ) -> playurl_pb2.PlayViewReply:
        """
        获取视频下载信息

        返回结果可以传入 `VideoDownloadURLDataDetecter` 进行解析

        page_index 和 cid 至少提供其中一个，其中 cid 优先级最高

        :param page_index: 分 P 号，从 0 开始, defaults to None
        :param cid: 分 P 的 ID, defaults to None
        :param prefer_codecs: 偏好编码, defaults to None
        :param video_quality: 请求最大视频质量, defaults to 4K
        :raises BiliHelperException: 传参有误
        :return: 调用 API 返回的结果
        """
        if cid is None:
            if page_index is None:
                raise BiliHelperException("page_index 和 cid 至少提供一个")

            cid = await self.get_cid(page_index)

        match prefer_codecs[0] if prefer_codecs else None:
            case "hev":
                prefer_codec_type = playurl_pb2.CODE265
            case "avc":
                prefer_codec_type = playurl_pb2.CODE264
            case "av01":
                prefer_codec_type = playurl_pb2.CODEAV1
            case _:
                prefer_codec_type = playurl_pb2.NOCODE
        req = playurl_pb2.PlayViewReq(
            aid=self.aid,
            cid=cid,
            qn=video_quality.value,
            fnval=4048,
            fourk=video_quality.value >= BiliVideoQuality._4K.value,
            spmid="main.ugc-video-detail.0.0",
            from_spmid="main.my-history.0.0",
            prefer_codec_type=prefer_codec_type,
            download=0,
            force_host=2,
        )
        return await get_grpc_client().request(
            "/bilibili.app.playurl.v1.PlayURL/PlayView",
            req,
            playurl_pb2.PlayViewReply,
            access_token=self.credential.access_token if self.credential else "",
            dedeuserid=self.credential.dedeuserid if self.credential else "",
        )

    async def get_ai_conclusion(
        self,
        cid: int | None = None,
        page_index: int | None = None,
        up_mid: int | None = None,
    ) -> dict[str, Any]:
        """
        获取稿件 AI 总结结果

        cid 和 page_index 至少提供其中一个，其中 cid 优先级最高

        :param cid: 分 P 的 cid, defaults to None
        :param page_index: 分 P 号，从 0 开始, defaults to None
        :param up_mid: up 主的 mid, defaults to None
        :raises BiliHelperError: 参数不正确
        :return: 调用 API 返回的结果
        """
        if cid is None:
            if page_index is None:
                raise BiliHelperException("page_index 和 cid 至少提供一个")

            cid = await self.get_cid(page_index)

        params = {
            "aid": self.aid,
            "cid": cid,
            "up_mid": up_mid or await self.get_up_mid(),
            "web_location": "333.788",
        }

        result = (
            await get_http_client().get(
                url="https://api.bilibili.com/x/web-interface/view/conclusion/get",
                params=encWbi(params, *(await getWbiKeys())),
                cookies=self.credential.get_cookies() if self.credential else None,
            )
        ).json()
        if result["code"] != 0:
            raise BiliHelperException(result)
        return result["data"]


# 枚举默认集合：用于 detect_best_streams 的默认允许清晰度列表
DEFAULT_VIDEO_QUALITIES = list(BiliVideoQuality)
DEFAULT_AUDIO_QUALITIES = list(BiliAudioQuality)


@dataclass
class VideoStreamDownloadURL:
    """
    视频流 URL 信息

    :param url: 视频流 URL
    :param video_quality: 视频流清晰度
    :param video_codecs: 视频流编码
    :param backup_url: 备用视频流 URL 列表
    """

    url: str
    video_quality: BiliVideoQuality
    video_codecs: BiliVideoCodecs
    backup_url: list[str]


@dataclass
class AudioStreamDownloadURL:
    """
    音频流 URL 信息

    :param url: 音频流 URL
    :param audio_quality: 音频流清晰度
    :param backup_url: 备用音频流 URL 列表
    """

    url: str
    audio_quality: BiliAudioQuality
    backup_url: list[str]


@dataclass
class FLVStreamDownloadURL:
    """
    FLV 视频流

    :param url: FLV 流 URL
    :param backup_url: 备用视频流 URL 列表
    """

    url: str
    backup_url: list[str]


@dataclass
class MP4StreamDownloadURL:
    """
    MP4 视频流

    :param url: HTML5 MP4 视频流 URL
    :param backup_url: 备用视频流 URL 列表
    """

    url: str
    backup_url: list[str]


def sanitize_stream_urls(
    video: VideoStreamDownloadURL | FLVStreamDownloadURL | MP4StreamDownloadURL | None,
    audio: AudioStreamDownloadURL | None,
    *,
    cdn_region: Literal["zh", "en", "ja", "proxy", "default"] = "default",
    cdn_domain: str | None = None,
) -> tuple[
    VideoStreamDownloadURL | FLVStreamDownloadURL | MP4StreamDownloadURL | None,
    AudioStreamDownloadURL | None,
]:
    """
    基于 PCDN 规则清洗视频/音频流 URL，尽量避免使用 PCDN 节点

    逻辑：

    1. 过滤 PCDN 链接，优先使用 B 站返回的非 PCDN 地址；
    2. 配置了地区或自定义 CDN 时，将对应地址放在首位；
    3. 保留 B 站返回的非 PCDN 原始地址作为故障切换线路

    :param video: 视频流 URL 信息
    :param audio: 音频流 URL 信息
    :param cdn_region: CDN 地区；支持固定线路 zh、en、ja、proxy，default 即不修改
    :param cdn_domain: 自定义 CDN 域名，设置后优先于地区配置
    :return: (清洗后的 video, audio)
    """
    replacement_domain = None
    if cdn_domain and cdn_domain.strip():
        replacement_domain = normalize_cdn_domain(cdn_domain)
    elif cdn_region != "default":
        replacement_domain = pick_cdn_domain(cdn_region)

    for stream in (video, audio):
        if stream is None:
            continue

        source_urls = [stream.url, *stream.backup_url]
        clean_urls = [url for url in source_urls if not is_pcdn_url(url)] or [
            stream.url
        ]
        source_domain = get_szbdyd_source(stream.url) or replacement_domain
        download_urls = clean_urls
        if source_domain:
            replaced_url = (
                urlsplit(clean_urls[0])._replace(netloc=source_domain).geturl()
            )
            download_urls = [replaced_url, *clean_urls]
        download_urls = list(dict.fromkeys(download_urls))
        stream.url = download_urls[0]
        stream.backup_url = download_urls[1:]
    return video, audio


class VideoDownloadURLDataDetecter:
    """
    用于解析 `Video.get_download_url` 返回结果的解析器

    该解析器会自动清洗 PCDN 链接
    """

    def __init__(self, data: playurl_pb2.PlayViewReply):
        """
        用于解析 `Video.get_download_url` 返回结果的解析器

        该解析器会自动清洗 PCDN 链接

        :param data: `Video.get_download_url` 返回的 protobuf 响应
        """
        self.__data = data.video_info

    @staticmethod
    def _append_audio_stream(
        streams: list[AudioStreamDownloadURL],
        url: str,
        backup_url: list[str],
        quality_id: int,
        min_quality: BiliAudioQuality,
        max_quality: BiliAudioQuality,
        accepted_qualities: list[BiliAudioQuality],
    ) -> None:
        if not url:
            return
        try:
            quality = BiliAudioQuality(quality_id)
        except ValueError:
            return
        if not (
            min_quality.selection_rank
            <= quality.selection_rank
            <= max_quality.selection_rank
        ):
            return
        if quality not in accepted_qualities:
            return
        streams.append(
            AudioStreamDownloadURL(
                url=url,
                audio_quality=quality,
                backup_url=backup_url,
            )
        )

    def detect_best_streams(
        self,
        video_max_quality: BiliVideoQuality = BiliVideoQuality._8K,
        audio_max_quality: BiliAudioQuality = BiliAudioQuality.DOLBY,
        video_min_quality: BiliVideoQuality = BiliVideoQuality._360P,
        audio_min_quality: BiliAudioQuality = BiliAudioQuality._64K,
        video_accepted_qualities: list[BiliVideoQuality] | None = None,
        audio_accepted_qualities: list[BiliAudioQuality] | None = None,
        codecs: list[BiliVideoCodecs] | None = None,
        no_dolby_video: bool = False,
        no_dolby_audio: bool = False,
        no_hdr: bool = False,
        no_hires: bool = False,
        cdn_region: Literal["zh", "en", "ja", "proxy", "default"] = "default",
        cdn_domain: str | None = None,
    ) -> tuple[
        VideoStreamDownloadURL | FLVStreamDownloadURL | MP4StreamDownloadURL | None,
        AudioStreamDownloadURL | None,
    ]:
        """
        解析数据并返回“最优视频流 + 最优音频流”

        - 对于 FLV/MP4/试看流：只返回一个 FLV/MP4 流作为视频，音频为 `None`
        - 对于 DASH 流：在所有可用流中选出一条“质量最高”的视频流和音频流

        :param video_max_quality: 可接受的视频最高清晰度
        :param audio_max_quality: 可接受的音频最高清晰度
        :param video_min_quality: 可接受的视频最低清晰度
        :param audio_min_quality: 可接受的音频最低清晰度
        :param video_accepted_qualities: 允许的视频清晰度列表，默认为所有值
        :param audio_accepted_qualities: 允许的音频清晰度列表，默认为所有值
        :param codecs: 允许的视频编码优先级列表（越靠前优先级越高），默认为 AV1 > AVC > HEV
        :param no_dolby_video: 是否禁用杜比视频流
        :param no_dolby_audio: 是否禁用杜比音频流
        :param no_hdr: 是否禁用 HDR 视频流
        :param no_hires: 是否禁用 Hi-Res 音频流
        :param cdn_region: CDN 地区
        :param cdn_domain: 自定义 CDN 域名，设置后优先于地区配置

        :return: (最佳视频流, 最佳音频流)，若不存在则对应位置为 `None`
        """
        if video_accepted_qualities is None:
            video_accepted_qualities = DEFAULT_VIDEO_QUALITIES
        if audio_accepted_qualities is None:
            audio_accepted_qualities = DEFAULT_AUDIO_QUALITIES
        if codecs is None:
            codecs = [
                BiliVideoCodecs.AV1,
                BiliVideoCodecs.AVC,
                BiliVideoCodecs.HEV,
            ]
        # 收集所有候选视频流
        video_streams: list[VideoStreamDownloadURL] = []
        for stream in self.__data.stream_list:
            content_kind = stream.WhichOneof("content")
            if content_kind == "dash_video":
                video_data = stream.dash_video
                url = video_data.base_url
                backup_url = list(video_data.backup_url)
                codecid = video_data.codecid
            elif content_kind == "segment_video" and stream.segment_video.segment:
                segment = stream.segment_video.segment[0]
                url = segment.url
                backup_url = list(segment.backup_url)
                if stream.stream_info.format.startswith("flv"):
                    return sanitize_stream_urls(
                        FLVStreamDownloadURL(url=url, backup_url=backup_url),
                        None,
                        cdn_region=cdn_region,
                        cdn_domain=cdn_domain,
                    )
                if stream.stream_info.format.startswith("mp4"):
                    return sanitize_stream_urls(
                        MP4StreamDownloadURL(url=url, backup_url=backup_url),
                        None,
                        cdn_region=cdn_region,
                        cdn_domain=cdn_domain,
                    )
                codecid = self.__data.video_codecid
            else:
                continue

            try:
                vq = BiliVideoQuality(stream.stream_info.quality)
            except ValueError:
                continue

            # HDR / 杜比过滤
            if (vq == BiliVideoQuality.HDR and no_hdr) or (
                vq == BiliVideoQuality.DOLBY and no_dolby_video
            ):
                continue

            # 非 HDR / 杜比的视频质量范围过滤
            if vq not in (BiliVideoQuality.DOLBY, BiliVideoQuality.HDR):
                if not (
                    video_min_quality.selection_rank
                    <= vq.selection_rank
                    <= video_max_quality.selection_rank
                ):
                    continue
                if vq not in video_accepted_qualities:
                    continue

            # 编码过滤
            video_stream_codecs = BiliVideoCodecs.from_codecid(codecid)
            if video_stream_codecs not in codecs:
                continue
            video_streams.append(
                VideoStreamDownloadURL(
                    url=url,
                    video_quality=vq,
                    video_codecs=video_stream_codecs,
                    backup_url=backup_url,
                )
            )

        # 收集所有候选音频流
        audio_streams: list[AudioStreamDownloadURL] = []
        for audio in self.__data.dash_audio:
            self._append_audio_stream(
                audio_streams,
                audio.baseUrl,
                list(audio.backup_url),
                audio.id,
                audio_min_quality,
                audio_max_quality,
                audio_accepted_qualities,
            )

        if not no_hires and self.__data.HasField("loss_less_item"):
            audio = self.__data.loss_less_item.audio
            self._append_audio_stream(
                audio_streams,
                audio.baseUrl,
                list(audio.backup_url),
                audio.id,
                audio_min_quality,
                audio_max_quality,
                audio_accepted_qualities,
            )

        if not no_dolby_audio and self.__data.HasField("dolby"):
            audio = self.__data.dolby.audio
            self._append_audio_stream(
                audio_streams,
                audio.baseUrl,
                list(audio.backup_url),
                audio.id,
                audio_min_quality,
                audio_max_quality,
                audio_accepted_qualities,
            )

        # 选择最优视频流：基于评分的 key 函数
        def video_score(s: VideoStreamDownloadURL) -> tuple[int, int, int]:
            """
            :return: (杜比/HDR 优先级, 清晰度权重, 编码优先级)
            """
            # 杜比/HDR 优先级（越大越优先）
            dolby_hdr_priority = 0
            if not no_dolby_video and s.video_quality == BiliVideoQuality.DOLBY:
                dolby_hdr_priority = 2
            elif not no_hdr and s.video_quality == BiliVideoQuality.HDR:
                dolby_hdr_priority = 1

            # 清晰度（越高越好）
            quality_weight = s.video_quality.selection_rank

            # 编码优先级（codecs 列表越靠前越优先）
            try:
                codec_priority = len(codecs) - codecs.index(s.video_codecs)
            except ValueError:
                codec_priority = 0

            return dolby_hdr_priority, quality_weight, codec_priority

        # 选择最优音频流：基于评分的 key 函数
        def audio_score(s: AudioStreamDownloadURL) -> int:
            """按音频档位的选择优先级排序"""
            return s.audio_quality.selection_rank

        # 取最优（线性扫描）
        best_video: (
            VideoStreamDownloadURL | FLVStreamDownloadURL | MP4StreamDownloadURL | None
        )
        best_audio: AudioStreamDownloadURL | None

        best_video = max(video_streams, key=video_score) if video_streams else None
        best_audio = max(audio_streams, key=audio_score) if audio_streams else None

        return sanitize_stream_urls(
            best_video,
            best_audio,
            cdn_region=cdn_region,
            cdn_domain=cdn_domain,
        )
