import asyncio
import json

from nonebot.adapters import Bot, Event
from nonebot.permission import SUPERUSER
from nonebot.rule import to_me
from nonebot_plugin_alconna import Alconna, Args, Match, UniMessage, on_alconna
from nonebot_plugin_uninfo import ADMIN, Uninfo

from ..config import pconfig
from ..constants import PlatformEnum
from .filter import _make_target_key

_DISABLED_PLATFORMS_PATH = pconfig.data_dir / "disabled_platforms.json"
# target_key -> 该平台被关闭的 PlatformEnum 集合
_DISABLED_PLATFORMS_MAP: dict[str, set[PlatformEnum]] = {}
_DISABLED_PLATFORMS_LOCK = asyncio.Lock()


async def _write_disabled_platforms() -> None:
    payload = {
        target: sorted(p.value for p in platforms)
        for target, platforms in _DISABLED_PLATFORMS_MAP.items()
        if platforms
    }
    await _DISABLED_PLATFORMS_PATH.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )


async def init_disabled_platforms() -> None:
    """启动时从 JSON 载入按会话的平台关闭名单"""
    async with _DISABLED_PLATFORMS_LOCK:
        if not await _DISABLED_PLATFORMS_PATH.exists():
            await _write_disabled_platforms()
            return
        raw = json.loads(await _DISABLED_PLATFORMS_PATH.read_text(encoding="utf-8"))
        _DISABLED_PLATFORMS_MAP.clear()
        for target, platforms in raw.items():
            known: set[PlatformEnum] = set()
            for p in platforms:
                try:
                    known.add(PlatformEnum(p))
                except ValueError:
                    continue
            _DISABLED_PLATFORMS_MAP[target] = known


def platform_enabled_for(session: Uninfo, platform: PlatformEnum) -> bool:
    """当前会话是否允许解析指定平台（含全局禁用）"""
    if platform in pconfig.disabled_platforms:
        return False
    key = _make_target_key(session)
    return platform not in _DISABLED_PLATFORMS_MAP.get(key, set())


def keyword_enabled_for(session: Uninfo, keyword: str) -> bool:
    """按 keyword 反查平台，判断当前会话是否允许解析"""
    from ..parsers.registry import REGISTRY

    parser_cls = REGISTRY.class_for_keyword(keyword)
    if parser_cls is None:
        return True
    return platform_enabled_for(session, parser_cls.platform.name)


async def _set_platform_enabled(
    target_key: str, platform: PlatformEnum, enabled: bool
) -> bool:
    """更新某会话某平台开关，返回状态是否变化"""
    async with _DISABLED_PLATFORMS_LOCK:
        disabled_set = _DISABLED_PLATFORMS_MAP.get(target_key, set())
        if enabled == (platform not in disabled_set):
            return False
        if enabled:
            disabled_set.discard(platform)
        else:
            disabled_set.add(platform)
        if disabled_set:
            _DISABLED_PLATFORMS_MAP[target_key] = disabled_set
        else:
            _DISABLED_PLATFORMS_MAP.pop(target_key, None)
        await _write_disabled_platforms()
        return True


def _parse_platform(raw: str) -> PlatformEnum | None:
    """解析用户输入的平台名，接受枚举值或枚举名"""
    text = raw.strip().lower()
    return next(
        (
            plat
            for plat in PlatformEnum
            if plat.value == text or plat.name.lower() == text
        ),
        None,
    )


async def _toggle_platform(
    bot: Bot,
    event: Event,
    session: Uninfo,
    platform: Match[str],
    target: Match[str],
    enabled: bool,
) -> None:
    if not platform.available:
        await UniMessage(
            "请指定平台，例如：关闭平台解析 douyin\n"
            f"可选平台: {', '.join(p.value for p in PlatformEnum)}"
        ).send(reply_to=True)
        return

    plat = _parse_platform(platform.result)
    if plat is None:
        await UniMessage(f"未知平台 {platform.result!r}").send(reply_to=True)
        return

    if enabled and plat in pconfig.disabled_platforms:
        await UniMessage(f"平台 {plat.value} 已被全局禁用，无法在局部开启").send(
            reply_to=True
        )
        return

    target_id = (
        target.result if target.available and await SUPERUSER(bot, event) else None
    )
    target_key = _make_target_key(session, target_id)
    changed = await _set_platform_enabled(target_key, plat, enabled=enabled)
    action = "开启" if enabled else "关闭"
    message = UniMessage(f"{target_key} 的 {plat.value} 解析已{action}")
    if not changed:
        message += f"，无需重复{action}"
    await message.send(reply_to=True)


@on_alconna(
    Alconna("开启平台解析", Args["platform?", str]["target?", str]),
    rule=to_me(),
    permission=SUPERUSER | ADMIN(),
    block=True,
).handle()
async def handle_enable_platform(
    bot: Bot,
    event: Event,
    session: Uninfo,
    platform: Match[str],
    target: Match[str],
):
    """开启当前群/用户对某平台的解析；超管可指定其他群/用户"""
    await _toggle_platform(bot, event, session, platform, target, True)


@on_alconna(
    Alconna("关闭平台解析", Args["platform?", str]["target?", str]),
    rule=to_me(),
    permission=SUPERUSER | ADMIN(),
    block=True,
).handle()
async def handle_disable_platform(
    bot: Bot,
    event: Event,
    session: Uninfo,
    platform: Match[str],
    target: Match[str],
):
    """关闭当前群/用户对某平台的解析；超管可指定其他群/用户"""
    await _toggle_platform(bot, event, session, platform, target, False)
