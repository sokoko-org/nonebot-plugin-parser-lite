import asyncio
from contextlib import nullcontext
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, ClassVar, cast

from nonebot import get_driver, logger
from nonebot.permission import SUPERUSER
from nonebot.rule import Rule, to_me
from nonebot_plugin_alconna import (
    Alconna,
    Args,
    Extension,
    Match,
    UniMessage,
    on_alconna,
)
from nonebot_plugin_alconna.extension import cache_msg
from nonebot_plugin_alconna.uniseg import Receipt, get_message_id, reply_fetch
from nonebot_plugin_uninfo import Uninfo
from tarina import LRU

from ..config import pconfig
from ..constants import PlatformEnum
from ..delivery import send_with_media_fallback
from ..download import DOWNLOADER
from ..exception import ParseException
from ..helper import UniHelper
from ..parsers.base import BaseParser, ParseResult
from ..parsers.registry import REGISTRY
from ..path import cache_dir, config_dir, data_dir
from ..render import RENDERER
from ..render.fonts import shutdown_emoji_fonts
from ..render.image import warmup_themes
from ..stats import STATS, close_stats
from ..utils.cache import CacheManager
from ..utils.common import LimitedSizeDict
from .filter import _make_target_key, init_disabled_targets
from .limit import ParseCooldown, ParseState
from .rule import Searched, SearchResult, _extract_text, on_keyword_regex
from .stats import handle_global_stats as handle_global_stats
from .stats import handle_stats as handle_stats

if TYPE_CHECKING:
    from ..parsers.bilibili import BilibiliParser
    from ..parsers.qqmusic import QQMusicParser

# 缓存结果
_RESULT_CACHE = LimitedSizeDict[str, ParseResult](max_size=50)
_PARSE_TASKS: dict[str, asyncio.Task[ParseResult]] = {}
_BV_PATTERN = re.compile(r"BV1[1-9A-HJ-NP-Za-km-z]{9}")
_URL_PATTERN = re.compile(r"https?://[^\s]+", re.IGNORECASE)


def get_parser(keyword: str) -> BaseParser:
    """根据注册的关键字获取解析器实例（惰性加载）"""
    return REGISTRY.get_parser(keyword)


def clear_result_cache():
    _RESULT_CACHE.clear()


driver = get_driver()


@driver.on_startup
async def _on_startup() -> None:
    """插件统一启动入口"""
    await data_dir.mkdir(parents=True, exist_ok=True)
    await config_dir.mkdir(parents=True, exist_ok=True)
    await cache_dir.mkdir(parents=True, exist_ok=True)

    await init_disabled_targets()

    try:
        await CacheManager.warmup_all()
    except Exception as e:
        logger.exception(f"预热缓存索引失败: {e!r}")
    try:
        await warmup_themes()
    except Exception as e:
        logger.exception(f"预热主题/字体失败: {e!r}")

    REGISTRY.load()
    logger.info(f"启用平台: {', '.join(sorted(REGISTRY.enabled_platforms))}")

    patterns = [
        pattern for cls_ in REGISTRY.enabled_classes for pattern in cls_._key_patterns
    ]
    matcher = on_keyword_regex(*patterns)
    matcher.append_handler(parser_handler)

    register_extra_matchers()

    await REGISTRY.run_startup()


@driver.on_shutdown
async def _on_shutdown() -> None:
    """插件统一关闭入口"""
    await shutdown_emoji_fonts()
    await REGISTRY.aclose_all()
    await DOWNLOADER.aclose()
    await close_stats()


async def get_or_parse_result(sr: SearchResult) -> ParseResult:
    cache_key = sr.cache_key
    if result := _RESULT_CACHE.get(cache_key):
        logger.debug(f"命中缓存: {cache_key}, 结果: {result!r}")
        return result

    task = _PARSE_TASKS.get(cache_key)
    if task is None:

        async def parse_and_cache() -> ParseResult:
            parser = get_parser(sr.keyword)
            parsed = await parser.parse(sr.keyword, sr.searched)
            logger.debug(f"解析结果: {parsed!r}")
            _RESULT_CACHE[cache_key] = parsed
            return parsed

        task = asyncio.create_task(parse_and_cache())
        _PARSE_TASKS[cache_key] = task

        def discard_finished(finished: asyncio.Task[ParseResult]) -> None:
            if _PARSE_TASKS.get(cache_key) is finished:
                _PARSE_TASKS.pop(cache_key, None)

        task.add_done_callback(discard_finished)

    return await asyncio.shield(task)


async def parser_handler(
    session: Uninfo,
    sr: SearchResult = Searched(),
):
    """统一的解析处理器"""
    dedup_platforms = pconfig.parse_dedup_platforms
    parser_cls = REGISTRY.class_for_keyword(sr.keyword)
    dedup_enabled = dedup_platforms is None or (
        parser_cls is not None and parser_cls.platform.name in dedup_platforms
    )
    target = _make_target_key(session)
    platform = str(parser_cls.platform.name) if parser_cls else sr.keyword
    key = target, sr.cache_key
    context = ParseCooldown.acquire(key) if dedup_enabled else nullcontext(ParseState())
    async with context as state:
        if state is None:
            return
        if not state.succeeded:
            # 只统计解析本身；解析成功后渲染或发送失败不计为解析失败
            state.parsed = False
            try:
                await _parse_and_send(session, sr, state)
            except Exception:
                await STATS.record(platform, target, success=state.parsed)
                raise
            # TipException 由 with_reaction 吞掉，此时 parsed 仍为 False
            await STATS.record(platform, target, success=state.parsed)
        if state.result is None:
            return
        if pconfig.lazy_download:
            await LazyManager.add(LazyManager.session_key(session), state.result)
        else:
            state.result = None
        state.succeeded = True


@UniHelper.with_reaction
async def _parse_and_send(
    session: Uninfo,
    sr: SearchResult,
    state: ParseState | None = None,
):
    result = await get_or_parse_result(sr)
    if state:
        state.parsed = True
    summary_msg = await RENDERER.render_messages(result)
    summary_in_forward = pconfig.card_delivery == "forward"
    if summary_msg and not summary_in_forward:
        if state:
            state.output_started = True
        await send_with_media_fallback(summary_msg, result)

    if pconfig.lazy_download:
        if pconfig.lazy_download_tip:
            download_cmd = ", ".join(pconfig.download_command)
            if state:
                state.output_started = True
            await UniMessage(
                f"请在{LazyManager.TIMEOUT_SECONDS}秒内发送以下命令之一来获取媒体资源: "
                f"\n{download_cmd}"
            ).send()
    else:
        async for content_msg in RENDERER.send_content(
            result,
            summary_node=summary_msg if summary_in_forward else None,
        ):
            if state:
                state.output_started = True
            await send_with_media_fallback(content_msg, result)
    if state:
        state.result = result


def register_extra_matchers() -> None:
    """注册平台专属的附加匹配器"""
    _register_bilibili_matchers()
    _register_qqmusic_matchers()


def _register_qqmusic_matchers() -> None:
    qqp = cast(
        "QQMusicParser | None",
        REGISTRY.get_parser_by_platform(PlatformEnum.QQMUSIC),
    )
    if qqp is None:
        return

    @on_alconna(
        Alconna("qqlogin", Args["way?", str]),
        block=True,
        permission=SUPERUSER,
        rule=to_me(),
    ).handle()
    async def _(way: Match[str]):
        choice = way.result.lower() if way.available else "qq"
        if choice not in {"wx", "微信", "qq"}:
            await UniMessage("用法: qqlogin [wx|qq]，默认QQ扫码").finish()
        login_type = 2 if choice == "qq" else 1
        try:
            qrcode = await qqp.login_with_qrcode(login_type)
        except ParseException as exc:
            await UniMessage(f"生成二维码失败: {exc.message}").finish()
        tip = "请使用微信扫码" if login_type == 1 else "请使用手机 QQ 扫码"
        last_receipt: Receipt | None = await (
            UniMessage(tip) + await UniHelper.img_seg(qrcode)
        ).send()
        async for msg in qqp.check_qr_state():
            if last_receipt is not None:
                try:
                    await last_receipt.recall()
                except Exception:
                    logger.exception("尝试撤回上一条消息失败")
            last_receipt = await UniMessage(msg).send()


def _register_bilibili_matchers() -> None:
    bilip = cast(
        "BilibiliParser | None",
        REGISTRY.get_parser_by_platform(PlatformEnum.BILIBILI),
    )

    if bilip is not None:

        @on_alconna(
            Alconna(
                "bm",
                Args["bv", r"re:BV1[1-9A-HJ-NP-Za-km-z]{9}"]["page?", int, 1],
            ),
            priority=3,
            block=True,
            extensions=[BvReplyMergeExtension()],
        ).handle()
        @UniHelper.with_reaction
        async def _(bv: Match[str], page: Match[int]):
            bvid = bv.result

            page_idx = page.result - 1 if page.result > 0 else 0
            _, audio_stream = await bilip.get_download_streams(
                bvid=bvid, page_index=page_idx
            )
            if audio_stream is None:
                await UniMessage("未找到可下载的音频").finish()

            audio_path = await DOWNLOADER.download_audio(
                url=audio_stream.url,
                fallback_urls=audio_stream.backup_url,
                retry_http_statuses=bilip.BILI_RETRYABLE_HTTP_STATUSES,
                cache_key=(
                    f"bilibili:{bvid}:{page_idx + 1}:"
                    f"audio:{audio_stream.audio_quality.value}"
                ),
                cache_variant="source",
                ext_headers=bilip.headers,
                convert_to_mp3=True,
            )
            if pconfig.need_upload_audio:
                await send_with_media_fallback(
                    UniMessage(await UniHelper.file_seg(audio_path))
                )
            else:
                await UniMessage(await UniHelper.record_seg(audio_path)).send()

        @on_alconna(
            Alconna("blogin"), block=True, permission=SUPERUSER, rule=to_me()
        ).handle()
        async def _():
            last_receipt: Receipt | None = None
            qrcode = await bilip.login_with_qrcode()
            last_receipt = await UniMessage(await UniHelper.img_seg(qrcode)).send()
            async for msg in bilip.check_qr_state():
                if last_receipt is not None:
                    try:
                        await last_receipt.recall()
                    except Exception:
                        logger.exception("尝试撤回上一条消息失败")
                last_receipt = await UniMessage(msg).send()


if pconfig.lazy_download:

    async def has_lazy(session: Uninfo) -> bool:
        return await LazyManager.has(LazyManager.session_key(session))

    lazy_matcher = on_alconna(
        Alconna(pconfig.download_command[0]),
        block=True,
        aliases=set(pconfig.download_command[1:]),
        rule=Rule(has_lazy),
    )

    @lazy_matcher.handle()
    @UniHelper.with_reaction
    async def _(session: Uninfo):
        """懒下载命令：发送上次解析结果中的媒体内容"""
        session_key = LazyManager.session_key(session)
        result = await LazyManager.claim(session_key)
        if result is None:
            await UniMessage("资源正在下载或发送中，请勿重复请求").send()
            return

        try:
            async for message in RENDERER.send_content(result):
                await send_with_media_fallback(message, result)
        finally:
            await LazyManager.release(session_key)


class LazyManager:
    """管理每个用户的懒下载会话，支持超时自动清理"""

    TIMEOUT_SECONDS: ClassVar[int] = pconfig.lazy_download_timeout

    @dataclass
    class Session:
        result: ParseResult

    SessionKey = tuple[str, str, str, str]
    UserKey = tuple[str, str]
    SESSIONS: ClassVar[dict[SessionKey, "LazyManager.Session"]] = {}
    ACTIVE_USERS: ClassVar[set[UserKey]] = set()
    LOCK: ClassVar[asyncio.Lock] = asyncio.Lock()
    TIMEOUT_TASKS: ClassVar[set[asyncio.Task[None]]] = set()

    @classmethod
    def session_key(cls, session: Uninfo) -> SessionKey:
        return (
            str(session.scope),
            session.self_id,
            session.scene_path,
            session.user.id,
        )

    @staticmethod
    def user_key(key: SessionKey) -> UserKey:
        return key[0], key[-1]

    @classmethod
    async def add(cls, key: SessionKey, parse_result: ParseResult) -> None:
        """为用户创建/刷新懒下载会话"""
        session = cls.Session(result=parse_result)
        async with cls.LOCK:
            cls.SESSIONS[key] = session
            task = asyncio.create_task(cls._timeout_handler(key, session))
            cls.TIMEOUT_TASKS.add(task)
            task.add_done_callback(cls.TIMEOUT_TASKS.discard)

    @classmethod
    async def claim(cls, key: SessionKey) -> ParseResult | None:
        """原子领取待下载结果；同一用户已有任务运行时返回 None"""
        user_key = cls.user_key(key)
        async with cls.LOCK:
            if user_key in cls.ACTIVE_USERS:
                return None

            session = cls.SESSIONS.pop(key, None)
            if session is None:
                return None

            for pending_key in tuple(cls.SESSIONS):
                if cls.user_key(pending_key) == user_key:
                    cls.SESSIONS.pop(pending_key)
            cls.ACTIVE_USERS.add(user_key)
            return session.result

    @classmethod
    async def has(cls, key: SessionKey) -> bool:
        async with cls.LOCK:
            return key in cls.SESSIONS or cls.user_key(key) in cls.ACTIVE_USERS

    @classmethod
    async def release(cls, key: SessionKey) -> None:
        """标记该用户的下载发送流程结束"""
        async with cls.LOCK:
            cls.ACTIVE_USERS.discard(cls.user_key(key))

    @classmethod
    async def _timeout_handler(cls, key: SessionKey, session: Session) -> None:
        """会话超时自动清理"""
        await asyncio.sleep(cls.TIMEOUT_SECONDS)
        async with cls.LOCK:
            if cls.SESSIONS.get(key) is session:
                cls.SESSIONS.pop(key)


class BvReplyMergeExtension(Extension):
    """
    将消息事件中的回复内容合并到当前消息中，并在解析前尝试从文本/短链接中抽取 BV 参数

    行为：
    - message_provider: 把「当前消息 + 回复消息」合成一个 UniMessage
    - before_parse: 若命令参数中未显式提供 BV，则尝试
        1. 从合成文本中直接匹配 BV；
        2. 若无 BV，则从文本中取第一个 URL并展开，随后从最终 URL 中匹配 BV
       解析成功后，将 BV 字符串填入 argv 中对应位置
    """

    cache: "LRU[str, UniMessage]" = LRU(20)

    @property
    def priority(self) -> int:
        return 10

    @property
    def id(self) -> str:
        return "nonebot_plugin_parser_lite:BvReplyMergeExtension"

    async def message_provider(self, event, state, bot, use_origin: bool = False):
        if event.get_type() != "message":
            return None
        try:
            msg = event.get_message()
        except (NotImplementedError, ValueError):
            return None

        msg_id = get_message_id(event, bot)
        if cache_msg and msg_id in self.cache:
            return self.cache[msg_id]
        uni_msg = UniMessage.of(msg, bot=bot)
        src_text = uni_msg.extract_plain_text() or ""
        if _BV_PATTERN.search(src_text):
            self.cache[msg_id] = uni_msg
            return uni_msg
        reply = await reply_fetch(event, bot)
        if reply and reply.msg:
            reply_msg = reply.msg
            if isinstance(reply_msg, str):
                reply_msg = msg.__class__(reply_msg)
            uni_msg_reply = UniMessage.of(reply_msg, bot=bot)
            text = _extract_text(uni_msg_reply) or ""

            if m := _BV_PATTERN.search(text):
                uni_msg.extend(" ")
                uni_msg.extend(m.group(0))
            elif url_match := _URL_PATTERN.search(text):
                url = url_match.group(0)
                try:
                    final_url = await BaseParser.get_final_url(url)
                    if m2 := _BV_PATTERN.search(final_url):
                        uni_msg.extend(" ")
                        uni_msg.extend(m2.group(0))
                except Exception as e:
                    logger.warning(
                        f"BvReplyMergeExtension: 展开短链接失败 url={url!r}: {e}"
                    )

        self.cache[msg_id] = uni_msg
        return uni_msg
