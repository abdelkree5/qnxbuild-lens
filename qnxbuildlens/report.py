"""Human and machine readable output for qnxbuild-lens."""

from __future__ import annotations

import json
from typing import Dict, Iterable, List

from .rules import Diagnostic

COLOURS = {
    "error": "\033[31m",
    "warning": "\033[33m",
    "info": "\033[36m",
}
RESET = "\033[0m"


def counts(diags: Iterable[Diagnostic]) -> Dict[str, int]:
    result = {"error": 0, "warning": 0, "info": 0}
    for diag in diags:
        result[diag.severity] = result.get(diag.severity, 0) + 1
    return result


def render_text(
    path: str,
    diags: List[Diagnostic],
    summary: Dict[str, int],
    colour: bool = False,
    context_lines: Dict[int, str] | None = None,
) -> str:
    lines: List[str] = []
    totals = counts(diags)
    lines.append(f"{path}")
    lines.append(
        f"  {summary['entries']} entries, {summary['inline_blocks']} inline blocks, "
        f"{summary['scripts']} script section(s)"
    )
    lines.append("")
    if not diags:
        lines.append("  no findings - the buildfile passes every check")
    for diag in diags:
        label = diag.severity.upper()
        if colour:
            label = COLOURS.get(diag.severity, "") + label + RESET
        where = f"line {diag.line}" if diag.line else "file"
        lines.append(f"  {label:7} {diag.rule}  {where}: {diag.message}")
        if diag.hint:
            lines.append(f"          {diag.hint}")
        if context_lines and diag.line in context_lines:
            lines.append(f"          | {context_lines[diag.line].strip()}")
    lines.append("")
    lines.append(
        f"  {totals.get('error', 0)} error(s), {totals.get('warning', 0)} warning(s), "
        f"{totals.get('info', 0)} note(s)"
    )
    return "\n".join(lines)


def render_json(
    path: str,
    diags: List[Diagnostic],
    summary: Dict[str, int],
    extra: Dict[str, object] | None = None,
) -> str:
    payload: Dict[str, object] = {
        "buildfile": path,
        "summary": summary,
        "counts": counts(diags),
        "diagnostics": [d.as_dict() for d in diags],
    }
    if extra:
        payload.update(extra)
    return json.dumps(payload, indent=2, sort_keys=False)


def render_github(diags: List[Diagnostic], path: str = "buildfile") -> str:
    """GitHub Actions annotations, so findings show up on the diff."""
    out: List[str] = []
    for diag in diags:
        level = "error" if diag.severity == "error" else "warning"
        if diag.severity == "info":
            level = "notice"
        line = diag.line if diag.line else 1
        out.append(
            f"::{level} file={path},line={line},title={diag.rule}::{diag.message}"
        )
    return "\n".join(out)
