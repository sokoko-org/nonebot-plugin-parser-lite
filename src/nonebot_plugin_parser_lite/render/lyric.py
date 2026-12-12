from html import escape, unescape
import json
import re

_TIME_TAGS = re.compile(r"^(?:\s*\[\d+:\d+(?:[.:]\d+)?\])+")
_META_TAG = re.compile(r"^\[[A-Za-z#]+:[^\]]*\]$")
_CREDIT_KEY = re.compile(r"[\s:：·・/|\-—]+")


def _json_line(line: str) -> str | None:
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("c"), list):
        return None
    return "".join(
        str(part.get("tx", "")) for part in data["c"] if isinstance(part, dict)
    )


def lyric_lines(text: str) -> list[str]:
    """已转义的 LRC 文本 -> 可直接输出的歌词行"""
    lines: list[str] = []
    credits: set[str] = set()
    for raw in unescape(text or "").splitlines():
        line = raw.strip()
        if line.startswith("{") and (credit := _json_line(line)) is not None:
            line = credit.strip()
            key = _CREDIT_KEY.sub("", line)
            if not line or key in credits:
                continue
            credits.add(key)
        elif _META_TAG.match(line):
            continue
        else:
            line = _TIME_TAGS.sub("", line).strip()
            if not line or _CREDIT_KEY.sub("", line) in credits:
                continue
        lines.append(escape(line, quote=True))
    return lines
