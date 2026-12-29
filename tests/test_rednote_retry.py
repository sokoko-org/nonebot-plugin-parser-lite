from unittest.mock import AsyncMock

import httpx
import pytest
import render_test_support as support  # noqa: F401

from nonebot_plugin_parser_lite.parsers import base
from nonebot_plugin_parser_lite.parsers.base import ParseException
from nonebot_plugin_parser_lite.parsers.rednote import RedNoteParser

SEARCHED = {"note_id": "6a33df40000000001101fce5", "xsec_token": "SECRET_TOKEN"}


@pytest.fixture
def parser():
    return RedNoteParser()


@pytest.mark.asyncio
async def test_rednote_parse_common_retries_on_502(parser, monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(base.asyncio, "sleep", sleep)
    get = AsyncMock(side_effect=httpx.ProxyError("502 Bad Gateway"))
    monkeypatch.setattr(parser.httpx, "get", get)

    try:
        with pytest.raises(httpx.ProxyError):
            await parser._parse_common(SEARCHED)
    finally:
        await parser.aclose()

    # @retry(max_retries=3)：首次 + 3 次重试
    assert get.await_count == 4
    assert sleep.await_count == 3


@pytest.mark.asyncio
async def test_rednote_parse_common_retries_handler_failure(parser, monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(base.asyncio, "sleep", sleep)
    get = AsyncMock(
        return_value=httpx.Response(
            200,
            text="<html>no state</html>",
            request=httpx.Request("GET", "https://www.xiaohongshu.com/"),
        )
    )
    monkeypatch.setattr(parser.httpx, "get", get)

    try:
        with pytest.raises(ParseException):
            await parser._parse_common(SEARCHED)
    finally:
        await parser.aclose()

    assert get.await_count == 4
