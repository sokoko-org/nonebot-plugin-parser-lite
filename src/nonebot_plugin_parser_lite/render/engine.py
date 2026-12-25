"""Blitz 原生 CSS 绘制与长图分段"""

from contextlib import closing
from math import ceil
from typing import Any, Final, cast

import blitz_py
from bs4 import BeautifulSoup, Tag
from PIL import Image

from .blur import MAX_BLUR_RADIUS, BlurStyles
from .fonts import EmojiFont, EmojiStyle, apply_emoji_font

MAX_IMAGE_EDGE: Final = 16_000  # MAX 16384
MAX_IMAGE_PIXELS: Final = 60_000_000  # MAX 64M


def render_html(
    html: str,
    *,
    base_url: str,
    color_scheme: str = "light",
    width: int = 620,
    scale: float = 2,
    emoji_font: EmojiFont | None = None,
    emoji_style: EmojiStyle = "system",
) -> Image.Image:
    """绘制 HTML，返回 RGBA 图片"""
    page = BeautifulSoup(
        html,
        "html.parser",
        preserve_whitespace_tags={"span", "p", "div", "pre", "textarea", "code"},
    )
    apply_emoji_font(page, emoji_font, emoji_style)
    physical_width = int(width * scale)
    if not 0 < physical_width <= MAX_IMAGE_EDGE:
        raise ValueError(f"截图物理宽度须在 1 到 {MAX_IMAGE_EDGE} 像素之间")
    max_frame_height = int(
        min(MAX_IMAGE_EDGE, MAX_IMAGE_PIXELS // physical_width) / scale
    )
    if max_frame_height < 1:
        raise ValueError("缩放比例过大，无法在 Blitz 限制内绘制一行")
    blur_scale = max(1, scale)
    frame_height = int(max_frame_height * scale)
    blur_limit = min(MAX_BLUR_RADIUS, int((frame_height - 1) // 3 / (3 * blur_scale)))
    resources = dict(emoji_font.resources) if emoji_font else {}
    styles = BlurStyles(blur_limit, resources)
    styles.apply(page, base_url)
    html = str(page)
    options: dict[str, Any] = {
        "base_url": base_url,
        "allow_file_urls": True,
        "background": None,
        "color_scheme": color_scheme,
        "resources": resources,
    }
    try:
        w, h, rgba = blitz_py.render_rgba(
            html,
            width=width,
            height=None,
            scale=scale,
            css="body{margin:0!important}",
            **options,
        )
    except ValueError as error:
        # 仅当 Blitz 明确拒绝超长单帧时，才构造 Template 进行分段测高
        message = str(error)
        if not (
            message.startswith("auto height ")
            and message.endswith(" exceeds output limits")
        ):
            raise
        if not isinstance(root := page.find("main"), Tag):
            raise ValueError("超长页面需要 <main> 容器以分段渲染") from error
    else:
        return Image.frombuffer("RGBA", (w, h), rgba, "raw", "RGBA", 0, 1)

    if not root.has_attr("id"):
        root["id"] = "parser-render-root"
        html = str(page)
    layout = blitz_py.Template(
        html, width=width, height=1, css="body{margin:0!important}", **options
    )
    height = ceil(layout.get_box(str(root["id"]))[3])
    del layout
    physical_height = int(height * scale)
    if physical_height < 1:
        raise ValueError("长图截图高度不足一像素")

    # 原生滤镜会裁掉视口外的光晕，分段时保留三倍模糊半径
    padding = ceil(3 * styles.radius * blur_scale)
    tile_height = (
        physical_height
        if physical_height <= frame_height
        else frame_height - 2 * padding
    )
    canvas = (
        Image.new("RGBA", (physical_width, physical_height))
        if physical_height > frame_height
        else None
    )
    for offset in range(0, physical_height, tile_height):
        end = min(offset + tile_height, physical_height)
        start = max(0, offset - padding)
        stop = min(physical_height, end + padding)
        viewport_height = ceil((stop - start) / scale)
        viewport_css = (
            f"body{{height:{viewport_height}px!important;overflow:visible!important;margin:0!important}}"
            f"main{{height:{height}px!important;transform:translateY({-start / scale}px)!important}}"
        )
        w, h, rgba = blitz_py.render_rgba(
            html,
            width=width,
            height=viewport_height,
            scale=scale,
            css=viewport_css,
            **options,
        )
        frame = Image.frombuffer("RGBA", (w, h), rgba, "raw", "RGBA", 0, 1)
        del rgba
        if canvas is None:
            if frame.size == (physical_width, physical_height):
                return frame
            with closing(frame):
                return frame.crop((0, 0, physical_width, physical_height))
        with (
            closing(frame),
            closing(frame.crop((0, offset - start, frame.width, end - start))) as part,
        ):
            canvas.paste(part, (0, offset))
    return cast(Image.Image, canvas)
