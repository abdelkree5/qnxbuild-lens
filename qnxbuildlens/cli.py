"""Command line entry point for qnxbuild-lens."""

from __future__ import annotations

import argparse
import sys
from typing import List, Optional

from . import __version__
from .parser import parse_file, summarize
from .report import counts, render_github, render_json, render_text
from .rules import Options, check, dependencies


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qnxbuild-lens",
        description=(
            "Static analysis for QNX 8.0 mkifs buildfiles. "
            "Checks a system image build script before mkifs runs, and fails CI "
            "on the mistakes that mkifs accepts silently."
        ),
    )
    parser.add_argument("--version", action="version", version=f"qnxbuild-lens {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    check_cmd = sub.add_parser("check", help="lint a buildfile")
    check_cmd.add_argument("buildfile", help="path to the .build file")
    check_cmd.add_argument(
        "--arch",
        help="expected target architecture token, for example ntoarmv8 or ntox86_64",
    )
    check_cmd.add_argument(
        "--target-root",
        help="root of the QNX target tree (usually $QNX_TARGET) used to resolve sources",
    )
    check_cmd.add_argument(
        "--format",
        choices=["text", "json", "github"],
        default="text",
        help="output format (default: text)",
    )
    check_cmd.add_argument(
        "--no-colour", action="store_true", help="disable ANSI colour in text output"
    )
    check_cmd.add_argument(
        "--max-warnings",
        type=int,
        default=None,
        help="fail if more than this many warnings are reported",
    )
    check_cmd.add_argument(
        "--ignore",
        action="append",
        default=[],
        metavar="RULE",
        help="ignore a rule id, repeatable (for example --ignore QBL021)",
    )

    deps_cmd = sub.add_parser("deps", help="print the image dependency manifest as JSON")
    deps_cmd.add_argument("buildfile", help="path to the .build file")

    return parser


def _context(path: str, diags) -> dict:
    wanted = {d.line for d in diags if d.line}
    out = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for number, line in enumerate(handle, start=1):
                if number in wanted:
                    out[number] = line
    except OSError:
        pass
    return out


def run(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        build = parse_file(args.buildfile)
    except OSError as exc:
        print(f"qnxbuild-lens: cannot read {args.buildfile}: {exc}", file=sys.stderr)
        return 2

    if args.command == "deps":
        from .report import render_json as _unused  # noqa: F401
        import json

        print(json.dumps(dependencies(build), indent=2))
        return 0

    options = Options(arch=args.arch, target_root=args.target_root)
    diags = check(build, options)
    if args.ignore:
        ignored = set(args.ignore)
        diags = [d for d in diags if d.rule not in ignored]

    summary = summarize(build)
    totals = counts(diags)

    if args.format == "json":
        print(render_json(args.buildfile, diags, summary))
    elif args.format == "github":
        print(render_github(diags, args.buildfile))
    else:
        print(
            render_text(
                args.buildfile,
                diags,
                summary,
                colour=(not args.no_colour and sys.stdout.isatty()),
                context_lines=_context(args.buildfile, diags),
            )
        )

    if totals.get("error", 0):
        return 2
    if args.max_warnings is not None and totals.get("warning", 0) > args.max_warnings:
        return 1
    return 0


def main() -> None:
    sys.exit(run())


if __name__ == "__main__":
    main()
