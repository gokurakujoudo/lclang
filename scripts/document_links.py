"""Rewrite Markdown destinations while preserving the source of every example."""

from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from markdown_it import MarkdownIt
from markdown_it.helpers import parseLinkDestination, parseLinkLabel
from markdown_it.rules_inline import StateInline, image, link
from markdown_it.token import Token

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/gokurakujoudo/lclang"


def repository_url(path: Path, root: Path, ref: str) -> str:
    """Identify a repository file at an exact revision, escaping each path component."""
    relative = quote(path.relative_to(root).as_posix())
    return f"{REPOSITORY}/blob/{quote(ref, safe='')}/{relative}"


def rewrite_local_links(
    text: str, source: Path, root: Path, destination: Callable[[Path], str | None]
) -> str:
    """Resolve local files and let the publisher choose a URL or keep the original."""
    parser = MarkdownIt("commonmark", {"inline_definitions": True}).enable("table")
    blocks: list[Token] = []
    parser.block.parse(text.replace("\r\n", "\n"), parser, {}, blocks)
    lines = text.splitlines(keepends=True)
    edits: dict[int, tuple[int, str]] = {}

    def record(start: int) -> None:
        while start < len(raw) and raw[start].isspace():
            start += 1
        parsed = parseLinkDestination(raw, start, len(raw))
        if not parsed.ok:
            return
        url = urlsplit(parsed.str)
        if url.scheme or url.netloc or not url.path:
            return
        path = (source.parent / unquote(url.path)).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError(f"{source}: invalid local link {parsed.str}")
        if replacement := destination(path):
            target = urlsplit(replacement)._replace(query=url.query, fragment=url.fragment)
            bracket = int(raw[start] == "<")
            edits[start + bracket] = (parsed.pos - bracket, target.geturl())

    def track_inline(state: StateInline, silent: bool) -> bool:
        # Let MarkdownIt decide whether this is a link. Record only the destination,
        # excluding the optional title, delimiters and any inline code in its label.
        start = state.pos
        if silent or state.src is not raw or raw[start] not in "[!":
            return False
        picture = raw[start] == "!"
        rule = image if picture else link
        if not rule(state, False):
            return False
        opening = parseLinkLabel(state, start + int(picture), not picture) + 1
        if raw[opening : opening + 1] == "(":
            record(opening + 1)
        return True

    parser.inline.ruler.before("link", "track_inline", track_inline)
    # Block maps exclude code and HTML. Work on the original rows so list prefixes,
    # table cells and line endings survive without a Markdown round trip.
    visited: set[int] = set()
    for block in blocks:
        if block.type not in {"inline", "definition"} or not block.map:
            continue
        first, last = block.map
        if first in visited:
            continue
        visited.add(first)
        raw = "".join(lines[first:last])
        edits.clear()
        if block.type == "definition":
            record(raw.index("]:") + 2)
        elif "](" in raw:
            parser.inline.parse(raw, parser, {}, [])
        if edits:
            for begin, (end, replacement) in sorted(edits.items(), reverse=True):
                raw = raw[:begin] + replacement + raw[end:]
            lines[first:last] = raw.splitlines(keepends=True)
    return "".join(lines)
