"""B 站画质和编码配置"""

from enum import IntEnum, StrEnum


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
