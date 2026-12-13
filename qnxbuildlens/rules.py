"""QNX-specific checks for mkifs buildfiles.

Every check encodes something that is true of QNX 8.0 system images rather than
of build scripts in general: how ``[type=link]`` resolves inside the image, what
a bootstrap section must contain, which runtime pieces a bootable image needs,
and which commands the script interpreter handles internally instead of loading
from the host.

Rule ids are stable so a CI job can silence or promote them individually.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Set

from .parser import (
    Buildfile,
    Entry,
    attribute_problems,
)

# Commands mkifs resolves itself; they never need to exist in the image.
INTERNAL_SCRIPT_COMMANDS = {
    "display_msg",
    "procmgr_symlink",
    "reopen",
    "waitfor",
    "SOCK",
    "sloginfo",
}

# Shell builtins and common utilities that come from the shell in the image.
SHELL_BUILTINS = {
    "if", "then", "else", "fi", "for", "do", "done", "while", "case", "esac",
    "export", "set", "echo", "cd", "exit", "shift", "test", "[", "true",
    "false", "read", "umask", "eval", "exec", ":", "local", "return",
}

# Runtime pieces a bootable QNX image normally needs next to real executables.
RUNTIME_LINKERS = ("ldqnx-64.so.2", "ldqnx.so.2", "ldqnx.so")
CORE_LIBS = ("libc.so",)

# Paths the QNX process manager or a driver provides at runtime, so a link to
# one of them is not dangling even though no entry installs it.
SYSTEM_PATHS = {
    "/dev/shmem", "/dev/null", "/dev/zero", "/dev/random", "/dev/urandom",
    "/dev/console", "/proc/boot", "/proc", "/dev",
}

ARCH_TOKENS = (
    "ntoarmv8", "ntoarmv7", "ntoaarch64", "ntox86_64", "ntox86",
    "armle-v7", "aarch64le", "x86_64", "x86",
)

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


@dataclass
class Diagnostic:
    rule: str
    severity: str
    line: int
    message: str
    hint: str = ""

    def as_dict(self) -> Dict[str, object]:
        data = {
            "rule": self.rule,
            "severity": self.severity,
            "line": self.line,
            "message": self.message,
        }
        if self.hint:
            data["hint"] = self.hint
        return data


@dataclass
class Options:
    arch: Optional[str] = None
    target_root: Optional[str] = None
    strict_optional: bool = True


def _image_paths(build: Buildfile) -> Set[str]:
    """Every path the image will contain."""
    paths: Set[str] = set()
    for entry in build.entries:
        if not entry.destination:
            continue
        dest = entry.destination.rstrip("/")
        paths.add(dest)
        # Installing a directory brings its children implicitly.
        if entry.has("ditto") or entry.has("recursive") or entry.attr("data") in ("ditto", "copy"):
            paths.add(dest + "/*")
    for block in build.blocks:
        paths.add(block.name)
    return paths


def _path_present(target: str, paths: Set[str]) -> bool:
    if target in paths:
        return True
    # A path is present if an ancestor directory was installed recursively.
    for candidate in paths:
        if candidate.endswith("/*"):
            prefix = candidate[:-2]
            if target == prefix or target.startswith(prefix + "/"):
                return True
    return False


def _script_commands(text: str) -> Iterable[tuple]:
    for offset, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            continue  # modifier line such as [cpu=0]
        if line.startswith("[") and "]" in line:
            line = line.split("]", 1)[1].strip()
        if not line:
            continue
        # Environment assignment prefix: PATH=... command args
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", line):
            parts = line.split()
            rest = [p for p in parts if "=" not in p or p.startswith("-")]
            if not rest:
                continue
            line = rest[0]
        token = line.split()[0]
        if token in ("&", "|", "&&", "||"):
            continue
        if token.startswith("./"):
            token = token[2:]
        yield offset, token.rstrip("&")


def check(build: Buildfile, options: Optional[Options] = None) -> List[Diagnostic]:
    """Run every rule over a parsed buildfile."""
    opts = options or Options()
    diags: List[Diagnostic] = []
    paths = _image_paths(build)

    # --- parse level -----------------------------------------------------
    for message in build.parse_errors:
        diags.append(Diagnostic("QBL006", "error", 0, message))

    seen_dest: Dict[str, int] = {}
    for entry in build.entries:
        for line, code, message in attribute_problems(entry.attributes):
            rule = "QBL001" if code == "unknown-attribute" else "QBL002"
            severity = "error" if code == "unknown-attribute" else "warning"
            diags.append(Diagnostic(rule, severity, line, message))

        # --- duplicates --------------------------------------------------
        if entry.destination and not entry.has("optional"):
            dest = entry.destination.rstrip("/")
            if dest in seen_dest:
                diags.append(
                    Diagnostic(
                        "QBL003",
                        "warning",
                        entry.line,
                        f"{dest} is installed more than once (first at line {seen_dest[dest]}); "
                        "the later entry wins",
                    )
                )
            else:
                seen_dest[dest] = entry.line

        # --- links -------------------------------------------------------
        if entry.attr("type") == "link":
            if not entry.source:
                diags.append(
                    Diagnostic(
                        "QBL004",
                        "error",
                        entry.line,
                        f"[type=link] {entry.destination} has no target; write dest=target",
                        "mkifs needs dest=target for a symlink entry",
                    )
                )
            elif (
                not _path_present(entry.source, paths)
                and entry.source not in SYSTEM_PATHS
                and entry.source not in build.script_text
            ):
                diags.append(
                    Diagnostic(
                        "QBL005",
                        "warning",
                        entry.line,
                        f"symlink {entry.destination} points at {entry.source}, "
                        "which nothing else in this image provides",
                        "the link will resolve to a missing file at runtime",
                    )
                )

        # --- attribute value shapes --------------------------------------
        perms = entry.attr("perms")
        if perms and not re.fullmatch(r"0?[0-7]{3,4}", perms):
            diags.append(
                Diagnostic(
                    "QBL013",
                    "error",
                    entry.line,
                    f"perms={perms} is not an octal mode such as 0644 or 0755",
                )
            )
        for key in ("uid", "gid"):
            value = entry.attr(key)
            if value is not None and not value.isdigit():
                diags.append(
                    Diagnostic(
                        "QBL014", "error", entry.line, f"{key}={value} must be numeric"
                    )
                )
        if entry.attr("moffset") and not entry.has("raw"):
            diags.append(
                Diagnostic(
                    "QBL015",
                    "warning",
                    entry.line,
                    "[moffset=] only applies to [raw] entries",
                )
            )
        if entry.attr("data") in ("copy", "ditto") and entry.has("ditto") and entry.attr("data") != "ditto":
            diags.append(
                Diagnostic(
                    "QBL022",
                    "info",
                    entry.line,
                    "[ditto] and [data=copy] ask for the same thing twice",
                )
            )

        # --- destination shape -------------------------------------------
        if entry.destination and not entry.destination.startswith("/"):
            if "/" in entry.destination and not entry.destination.startswith("."):
                diags.append(
                    Diagnostic(
                        "QBL021",
                        "info",
                        entry.line,
                        f"{entry.destination} is not an absolute path; mkifs installs it "
                        "relative to the image root",
                    )
                )

        # --- host sources -------------------------------------------------
        if opts.target_root and entry.source and entry.attr("type") != "link":
            candidate = entry.source
            if not os.path.isabs(candidate):
                candidate = os.path.join(opts.target_root, candidate)
            exists = os.path.exists(candidate)
            if not exists and not entry.has("optional"):
                diags.append(
                    Diagnostic(
                        "QBL016",
                        "error",
                        entry.line,
                        f"source {entry.source} does not exist under {opts.target_root}",
                        "add [optional] if it is allowed to be missing",
                    )
                )
            if exists and entry.has("optional") and opts.strict_optional:
                diags.append(
                    Diagnostic(
                        "QBL017",
                        "info",
                        entry.line,
                        f"[optional] on {entry.source}, which exists; the guard is stale",
                    )
                )

        search = entry.attr("search")
        if search and opts.target_root:
            candidate = os.path.join(opts.target_root, search.lstrip("/"))
            if not os.path.isdir(candidate):
                diags.append(
                    Diagnostic(
                        "QBL018",
                        "warning",
                        entry.line,
                        f"[search={search}] is not a directory under {opts.target_root}",
                    )
                )

        # --- inline blocks ------------------------------------------------
        if entry.inline is not None:
            if not entry.inline.body:
                diags.append(
                    Diagnostic(
                        "QBL020",
                        "warning",
                        entry.line,
                        f"inline file {entry.inline.name} is empty",
                    )
                )

    # --- section level ----------------------------------------------------
    diags.extend(_check_sections(build, paths, opts))
    diags.extend(image_address_checks(build))
    return sorted(diags, key=lambda d: (d.line, SEVERITY_ORDER.get(d.severity, 3), d.rule))


def _check_sections(build: Buildfile, paths: Set[str], opts: Options) -> List[Diagnostic]:
    diags: List[Diagnostic] = []

    # Multiple script blocks are legal: mkifs concatenates them in order.
    names = [s.name for s in build.scripts]
    for name in sorted({n for n in names if names.count(n) > 1}):
        diags.append(
            Diagnostic(
                "QBL024",
                "info",
                build.scripts[0].start_line,
                f"script block {name} appears {names.count(name)} times; "
                "mkifs concatenates them",
            )
        )

    script_text = build.script_text
    if build.scripts:
        if "#!/bin/sh" not in script_text and "#!/bin/ksh" not in script_text:
            diags.append(
                Diagnostic(
                    "QBL007",
                    "warning",
                    build.scripts[0].start_line,
                    "no shell shebang in the script section",
                    "start the script with #!/bin/sh so the reader knows what runs it",
                )
            )
        for offset, command in _script_commands(script_text):
            if command in INTERNAL_SCRIPT_COMMANDS or command in SHELL_BUILTINS:
                continue
            if command.startswith("/proc/boot/"):
                command = command.rsplit("/", 1)[-1]
            if not _path_present(command, paths) and not _path_present("/proc/boot/" + command, paths):
                diags.append(
                    Diagnostic(
                        "QBL008",
                        "warning",
                        build.scripts[0].start_line + offset,
                        f"script runs {command!r}, which this image does not install",
                        "mkifs does not warn about this; the image boots and then fails",
                    )
                )

    executables = [
        e for e in build.entries
        if e.source and e.attr("type") != "link" and e.inline is None
    ]
    has_linker = any(
        any(marker in (e.destination or "") for marker in RUNTIME_LINKERS)
        for e in build.entries
    )
    has_libc = any("libc.so" in (e.destination or "") for e in build.entries)
    if executables and not has_linker:
        diags.append(
            Diagnostic(
                "QBL009",
                "warning",
                0,
                "image installs executables but no dynamic linker "
                "(ldqnx-64.so.2 for x86_64/aarch64, ldqnx.so for armle-v7)",
                "programs fail to load without it in /usr/lib",
            )
        )
    if executables and not has_libc:
        diags.append(
            Diagnostic(
                "QBL010",
                "warning",
                0,
                "image installs executables but no libc.so",
            )
        )

    # --- bootstrap --------------------------------------------------------
    boot = next((b for b in build.blocks if b.name.endswith(".bootstrap")), None)
    if boot is None:
        diags.append(
            Diagnostic(
                "QBL017B",
                "warning",
                0,
                "no .bootstrap section; mkifs needs one to produce a bootable image",
            )
        )
    else:
        text = boot.text
        if "procnto" not in text:
            diags.append(
                Diagnostic(
                    "QBL019",
                    "warning",
                    boot.start_line,
                    "bootstrap section never starts procnto",
                )
            )
        if not re.search(r"startup-", text):
            diags.append(
                Diagnostic(
                    "QBL017C",
                    "info",
                    boot.start_line,
                    "bootstrap section has no startup-* line; only correct if the "
                    "image is not meant to boot directly",
                )
            )

    # --- architecture -----------------------------------------------------
    if opts.arch:
        for block in build.blocks:
            virtual = next((a.value for a in block.attributes if a.key == "virtual"), None)
            if not virtual:
                continue
            token = virtual.split(",")[0].strip()
            if token and token not in opts.arch and opts.arch not in token:
                diags.append(
                    Diagnostic(
                        "QBL011",
                        "error",
                        block.start_line,
                        f"[virtual={token}] does not match the requested architecture {opts.arch}",
                    )
                )
    return diags


def image_address_checks(build: Buildfile) -> List[Diagnostic]:
    diags: List[Diagnostic] = []
    for block in build.blocks:
        image = next((a.value for a in block.attributes if a.key == "image"), None)
        if image is None:
            continue
        if not re.fullmatch(r"0[xX][0-9a-fA-F]+", image):
            diags.append(
                Diagnostic(
                    "QBL012",
                    "error",
                    block.start_line,
                    f"[image={image}] should be a hexadecimal address such as 0x10800000",
                )
            )
    return diags


def dependencies(build: Buildfile) -> Dict[str, object]:
    """Machine-readable view of what the image pulls in."""
    sources: List[str] = []
    links: List[Dict[str, str]] = []
    blocks: List[Dict[str, object]] = []
    for entry in build.entries:
        if entry.attr("type") == "link" and entry.source:
            links.append({"path": entry.destination or "", "target": entry.source})
        elif entry.source and entry.inline is None:
            sources.append(entry.source)
    for block in build.blocks:
        blocks.append(
            {
                "name": block.name,
                "kind": "script" if block.is_script else "file",
                "lines": len(block.body),
            }
        )
    return {
        "buildfile": build.path,
        "sources": sorted(set(sources)),
        "links": links,
        "blocks": blocks,
        "script_commands": sorted(
            {c for _, c in _script_commands(build.script_text)}
        ),
    }


def host_tools_available(commands: Iterable[str]) -> Dict[str, Optional[str]]:
    """Which script commands exist on this host, for a quick sanity pass."""
    return {name: shutil.which(name) for name in commands}
