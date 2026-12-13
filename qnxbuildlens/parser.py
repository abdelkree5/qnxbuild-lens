"""Parser for QNX 8.0 mkifs buildfiles (system image build scripts).

The buildfile language is small but has a few traps:

* attribute prefixes in square brackets at the start of a line
  (``[virtual=armle-v7,raw]``, ``[+script]``, ``[perms=0744]``, ``[type=link]``)
* entries that map an image path to a host path (``/usr/lib/ldqnx-64.so.2=ldqnx-64.so.2``)
* inline files and scripts written as ``name={ ... }`` blocks, which may contain
  arbitrary shell text, comments and unbalanced-looking brackets
* continuation lines ending in a backslash

This module turns a buildfile into a list of :class:`Entry` objects plus the
inline blocks, keeping source line numbers so every later diagnostic can point
at the exact line in the original file.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# Attributes that mkifs understands. The list is deliberately explicit: an
# unknown attribute is almost always a typo, and mkifs silently ignores some of
# them, which is how buildfiles end up doing nothing.
KNOWN_ATTRIBUTES = {
    # image / bootstrap section
    "image", "virtual", "physical", "boot", "startup", "offset",
    # entry attributes
    "type", "link", "perms", "uid", "gid", "data", "ditto", "optional",
    "search", "raw", "moffset", "align", "compress", "filter", "attr",
    "prefix", "suffix", "noerror", "fail", "keep", "recursive", "basedir",
    # script modifiers
    "session", "cpu", "priority", "env", "nice", "hang", "noerror",
}

# Attributes written with a leading plus, which mkifs treats as modifiers.
PLUS_ATTRIBUTES = {"+script", "+session", "+raw", "+optional"}

# Attributes that are flags (no value expected).
FLAG_ATTRIBUTES = {
    "ditto", "optional", "raw", "noerror", "fail", "keep", "recursive",
    "session", "hang", "compress",
}

# Attributes that must carry a value.
VALUE_ATTRIBUTES = {
    "image", "virtual", "physical", "boot", "startup", "offset", "type",
    "link", "perms", "uid", "gid", "data", "search", "moffset", "align",
    "filter", "attr", "prefix", "suffix", "basedir", "cpu", "priority",
    "env", "nice",
}

TYPE_VALUES = {"link", "dir", "file"}


@dataclass
class Attribute:
    """One ``key=value`` (or bare flag) inside a bracket prefix."""

    key: str
    value: Optional[str]
    line: int
    raw: str


@dataclass
class InlineBlock:
    """A ``name={ ... }`` inline file or script."""

    name: str
    body: List[str]
    start_line: int
    end_line: int
    attributes: List[Attribute] = field(default_factory=list)
    is_script: bool = False

    @property
    def text(self) -> str:
        return "\n".join(self.body)


@dataclass
class Entry:
    """A single buildfile line that installs something into the image."""

    line: int
    attributes: List[Attribute]
    destination: Optional[str] = None
    source: Optional[str] = None
    raw_text: str = ""
    inline: Optional[InlineBlock] = None
    is_script: bool = False

    def attr(self, key: str) -> Optional[str]:
        for a in self.attributes:
            if a.key == key:
                return a.value
        return None

    def has(self, key: str) -> bool:
        return any(a.key == key for a in self.attributes)


@dataclass
class Buildfile:
    path: str
    entries: List[Entry] = field(default_factory=list)
    blocks: List[InlineBlock] = field(default_factory=list)
    scripts: List[InlineBlock] = field(default_factory=list)
    comments: List[Tuple[int, str]] = field(default_factory=list)
    parse_errors: List[str] = field(default_factory=list)

    @property
    def script_text(self) -> str:
        return "\n".join(s.text for s in self.scripts)


class ParseError(Exception):
    def __init__(self, line: int, message: str):
        super().__init__(f"line {line}: {message}")
        self.line = line
        self.message = message


_ATTR_RE = re.compile(r"^\[(?P<body>[^\]]*)\](?P<rest>.*)$")
_KEY_RE = re.compile(r"^(?P<key>[A-Za-z][A-Za-z0-9_]*)(?:=(?P<value>.*))?$")
_BLOCK_OPEN_RE = re.compile(r"^(?P<name>[^=\s]+)\s*=\s*\{\s*$")
_MAP_RE = re.compile(r"^(?P<dest>[^=\s]+)\s*=\s*(?P<src>\S+)\s*$")


def _parse_attributes(body: str, line: int) -> List[Attribute]:
    attrs: List[Attribute] = []
    for token in body.split():
        # ``+script`` and ``+session`` are written with a leading plus.
        cleaned = token[1:] if token.startswith("+") else token
        m = _KEY_RE.match(cleaned)
        if not m:
            raise ParseError(line, f"cannot parse attribute token {token!r}")
        attrs.append(
            Attribute(
                key=m.group("key"),
                value=m.group("value"),
                line=line,
                raw=token,
            )
        )
    return attrs


def _join_continuations(lines: List[str]) -> List[Tuple[int, str]]:
    """Merge backslash-continued lines, keeping the first line number."""
    out: List[Tuple[int, str]] = []
    buffer: List[str] = []
    start_line = 0
    for number, raw in enumerate(lines, start=1):
        text = raw.rstrip("\n")
        if not buffer:
            start_line = number
        if text.rstrip().endswith("\\"):
            buffer.append(text.rstrip()[:-1])
            continue
        buffer.append(text)
        out.append((start_line, " ".join(part.strip() for part in buffer)))
        buffer = []
    if buffer:
        out.append((start_line, " ".join(part.strip() for part in buffer)))
    return out


def parse_text(text: str, path: str = "<memory>") -> Buildfile:
    """Parse a buildfile from a string."""
    build = Buildfile(path=path)
    lines = text.splitlines()
    joined = _join_continuations(lines)

    index = 0
    while index < len(joined):
        line_no, line = joined[index]
        index += 1
        stripped = line.strip()

        if not stripped:
            continue
        if stripped.startswith("#"):
            build.comments.append((line_no, stripped))
            continue

        attributes: List[Attribute] = []
        rest = stripped
        m = _ATTR_RE.match(rest)
        if m:
            body = m.group("body")
            if not body.strip():
                build.parse_errors.append(
                    f"line {line_no}: empty attribute brackets []"
                )
            try:
                attributes = _parse_attributes(body, line_no)
            except ParseError as exc:
                build.parse_errors.append(str(exc))
                attributes = []
            rest = m.group("rest").strip()
            if not rest:
                # Attribute-only line: applies to the next entry.
                # mkifs allows this; we keep it attached to a pending list.
                if index < len(joined):
                    nxt_line, nxt = joined[index]
                    index += 1
                    rest = nxt.strip()
                else:
                    build.parse_errors.append(
                        f"line {line_no}: attribute line with no entry after it"
                    )
                    continue

        is_script = any(a.raw.startswith("+script") for a in attributes)

        block = _BLOCK_OPEN_RE.match(rest)
        if block:
            name = block.group("name")
            body_lines: List[str] = []
            start = line_no
            depth = 1
            while index < len(joined):
                body_line_no, body_line = joined[index]
                index += 1
                if body_line.strip() == "}":
                    depth -= 1
                    if depth == 0:
                        inline = InlineBlock(
                            name=name,
                            body=body_lines,
                            start_line=start,
                            end_line=body_line_no,
                            attributes=attributes,
                            is_script=is_script,
                        )
                        build.blocks.append(inline)
                        if is_script:
                            build.scripts.append(inline)
                        build.entries.append(
                            Entry(
                                line=line_no,
                                attributes=attributes,
                                destination=name,
                                source=None,
                                raw_text=stripped,
                                inline=inline,
                                is_script=is_script,
                            )
                        )
                        break
                body_lines.append(body_line)
            else:
                build.parse_errors.append(
                    f"line {start}: inline block {name!r} is never closed with }}"
                )
            continue

        mapping = _MAP_RE.match(rest)
        if mapping:
            build.entries.append(
                Entry(
                    line=line_no,
                    attributes=attributes,
                    destination=mapping.group("dest"),
                    source=mapping.group("src"),
                    raw_text=stripped,
                    is_script=is_script,
                )
            )
            continue

        # Plain path: installed at the same relative location.
        build.entries.append(
            Entry(
                line=line_no,
                attributes=attributes,
                destination=rest,
                source=rest,
                raw_text=stripped,
                is_script=is_script,
            )
        )

    return build


def parse_file(path: str) -> Buildfile:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return parse_text(handle.read(), path=path)


def attribute_problems(attributes: List[Attribute]) -> List[Tuple[int, str, str]]:
    """Validate attribute names and value shapes.

    Returns ``(line, code, message)`` triples.
    """
    problems: List[Tuple[int, str, str]] = []
    for attr in attributes:
        if attr.raw in PLUS_ATTRIBUTES:
            continue
        if attr.key not in KNOWN_ATTRIBUTES:
            problems.append(
                (attr.line, "unknown-attribute", f"unknown attribute {attr.key!r}")
            )
            continue
        if attr.key in FLAG_ATTRIBUTES and attr.value not in (None, ""):
            problems.append(
                (
                    attr.line,
                    "flag-with-value",
                    f"attribute {attr.key!r} is a flag and takes no value",
                )
            )
        if attr.key in VALUE_ATTRIBUTES and attr.value in (None, ""):
            problems.append(
                (
                    attr.line,
                    "missing-value",
                    f"attribute {attr.key!r} needs a value",
                )
            )
    return problems


def summarize(build: Buildfile) -> Dict[str, int]:
    """Small summary used by the CLI and the JSON report."""
    return {
        "entries": len(build.entries),
        "inline_blocks": len(build.blocks),
        "scripts": len(build.scripts),
        "comments": len(build.comments),
        "parse_errors": len(build.parse_errors),
    }
