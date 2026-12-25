"""将 Theme API 数据渲染为编码后的图片"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import closing

# from datetime import datetime
from io import BytesIO
import re
from typing import TYPE_CHECKING, Any, Literal

from anyio import Path

from ..config import gconfig, pconfig
from ..utils.ffmpeg import FFmpeg
from ..utils.log import logger
from .context import ThemeData
from .fonts import ensure_emoji_font, warmup_emoji_font
from .lyric import lyric_lines
from .theme import ThemeDefinition, ThemeManager, ThemeTemplate

if TYPE_CHECKING:
    from jinja2 import Environment
    from PIL import Image

TEMPLATES_DIR = Path(__file__).parent / "templates"

# 模板根目录在启动后固定，按根目录缓存 Jinja 环境，避免每次渲染重建
_ENVIRONMENTS: dict[str, Environment] = {}
_ICON_CSS: str | None = None
IS_DEBUG = gconfig.log_level in ["DEBUG", "TRACE", 10, 5]


def _environment_for(root: Path) -> Environment:
    key = str(root)
    env = _ENVIRONMENTS.get(key)
    if env is None:
        from jinja2 import Environment, FileSystemLoader

        env = Environment(
            loader=FileSystemLoader(key),
            enable_async=True,
            autoescape=False,
        )
        env.filters["lyric_lines"] = lyric_lines
        _ENVIRONMENTS[key] = env
    return env


async def _get_icon_css() -> str:
    global _ICON_CSS
    if _ICON_CSS is None:
        _ICON_CSS = await (TEMPLATES_DIR / "icon.css").read_text(encoding="utf-8")
    return _ICON_CSS


async def warmup_themes() -> None:
    """预热主题发现并准备字体"""
    warmup_emoji_font(pconfig.emoji_style)
    await ThemeManager(TEMPLATES_DIR, pconfig.theme_dirs).list_themes()


async def render_theme_data(
    data: ThemeData,
    *,
    image_format: Literal["jpeg", "webp"] | None = None,
    theme_definition: ThemeDefinition | None = None,
) -> tuple[Literal["jpeg", "webp"], bytes]:
    """按主题绘制数据，返回实际图片格式和图片内容"""
    if image_format is None:
        image_format = pconfig.render_format
    theme = theme_definition or await ThemeManager(
        TEMPLATES_DIR, pconfig.theme_dirs
    ).resolve(data["theme_id"])
    selected = await theme.resolve_template(data["post"]["platform"]["id"])
    return await render_template(
        selected, data, color_scheme=data["theme"], image_format=image_format
    )


async def render_template(
    template: ThemeTemplate,
    data: Mapping[str, Any],
    *,
    color_scheme: str,
    image_format: Literal["jpeg", "webp"],
) -> tuple[Literal["jpeg", "webp"], bytes]:
    """渲染主题模板为图片；模板上下文只有 ``data``，并自动注入内置图标样式"""
    from .engine import render_html

    env = _environment_for(template.root)
    html = await env.get_template(template.name).render_async(data=data)
    icon_css = await _get_icon_css()
    style = f'<style data-parser-fallback="icon-css">\n{icon_css}\n</style>'
    head = re.search(r"<head\b[^>]*>", html, flags=re.IGNORECASE)
    html = (
        f"{html[: head.end()]}\n{style}{html[head.end() :]}" if head else style + html
    )
    # if IS_DEBUG:
    #     path = TEMPLATES_DIR / f"{datetime.now().strftime('%Y-%m-%d-%H%M%S')}.html"
    #     await path.write_text(html, encoding="utf-8")
    #     logger.info(f"已生成调试 HTML: {path}")

    emoji_font = await ensure_emoji_font(pconfig.emoji_style)
    canvas = await asyncio.to_thread(
        render_html,
        html,
        base_url=template.base_url,
        color_scheme=color_scheme,
        emoji_font=emoji_font,
        emoji_style=pconfig.emoji_style,
    )
    return await encode_canvas(canvas, image_format)


async def encode_canvas(
    canvas: Image.Image, image_format: Literal["jpeg", "webp"]
) -> tuple[Literal["jpeg", "webp"], bytes]:
    """编码并关闭画布，返回实际图片格式和图片内容"""
    if image_format == "webp" and max(canvas.size) > 16383:
        logger.warning("渲染结果尺寸超过 WebP 编码上限，已改用 JPEG 输出")
        image_format = "jpeg"

    if image_format == "webp":
        width, height = canvas.size

        def raw_pixels() -> bytes:
            with closing(canvas):
                return canvas.tobytes()

        rgba = await asyncio.to_thread(raw_pixels)
        return image_format, await FFmpeg.rgba_to_webp(rgba, width, height)

    def encode_jpeg() -> bytes:
        with (
            closing(canvas),
            closing(canvas.convert("RGB")) as rgb,
            BytesIO() as output,
        ):
            rgb.save(output, format="JPEG", quality=85, subsampling=0)
            return output.getvalue()

    return image_format, await asyncio.to_thread(encode_jpeg)
