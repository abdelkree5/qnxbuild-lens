# qnxbuild-lens

Static analysis for QNX 8.0 system-image buildfiles.

`mkifs` builds an image from a buildfile and says very little when the
buildfile is wrong. A typo in an attribute name is ignored. A script that
starts a driver you forgot to install is accepted. A symlink pointing at a
library that is not in the image is created happily. You find out when the
board boots to a shell with no network, or when the program you shipped
fails to load because the runtime linker is missing.

`qnxbuild-lens` reads the buildfile before `mkifs` does and reports those
problems with the line number, a rule id, and enough context to fix them. It
runs on the host - Linux, macOS or Windows - needs no QNX installation, and
exits non-zero so a pipeline stops before a bad image is flashed.

```
$ qnxbuild-lens check images/board.build --arch ntox86_64
images/board.build
  14 entries, 3 inline blocks, 1 script section(s)

  WARNING QBL008  line 11: script runs 'io-pkt-v6-hc', which this image does not install
          mkifs does not warn about this; the image boots and then fails
          | io-pkt-v6-hc -d e1000 &
  ERROR   QBL011  line 2: [virtual=armle-v7] does not match the requested architecture ntox86_64

  1 error(s), 1 warning(s), 0 note(s)
```

## Why it exists

A buildfile is a small language with large consequences:

- **Attribute prefixes** (`[virtual=...]`, `[perms=...]`, `[type=link]`, `[+script]`)
  decide how an entry lands in the image.
- **Inline blocks** (`name={ ... }`) contain shell text, so the braces that
  delimit them are easy to get wrong and hard to see.
- **Links** are resolved inside the image, not on the host, so a link can be
  valid on the build machine and broken on the target.
- **Script sections** run after the kernel starts, and any program they name
  must already be in the image.

Every rule in this tool comes from one of those four facts about how QNX
images are assembled.

## Install

Python 3.8 or newer, no dependencies.

```
pip install .
qnxbuild-lens --version
```

Or run it straight from a checkout:

```
python3 -m qnxbuildlens.cli check fixtures/good.build
```

## Usage

```
qnxbuild-lens check BUILDFILE [--arch ARCH] [--target-root DIR]
                              [--format text|json|github]
                              [--max-warnings N] [--ignore RULE] [--no-colour]

qnxbuild-lens deps BUILDFILE
```

- `--arch` is the target architecture token, for example `ntox86_64`,
  `ntoarmv8` or `armle-v7`. It is checked against every `[virtual=...]`
  section.
- `--target-root` is the root of the QNX target tree, usually `$QNX_TARGET`.
  With it, missing sources and missing `[search=]` directories become
  findings instead of guesses.
- `--format json` prints a machine-readable report.
- `--format github` prints GitHub Actions annotations.
- `--max-warnings` turns a warning budget into a failure, which is how you
  adopt the tool on a buildfile that already has warnings.
- `deps` prints a manifest of sources, links and script commands, so another
  tool can work out what an image actually contains.

Exit codes: `0` clean, `1` warning budget exceeded, `2` errors found or the
buildfile could not be read.

## Rules

| Rule | Severity | What it catches |
| --- | --- | --- |
| QBL001 | error | Attribute name `mkifs` does not know, almost always a typo (`[perm=]` for `[perms=]`) |
| QBL002 | warning | Flag attribute given a value (`[ditto=yes]`), or value attribute left empty |
| QBL003 | warning | The same destination installed twice; the later entry silently wins |
| QBL004 | error | `[type=link]` with no target |
| QBL005 | warning | Symlink target that nothing in the image provides |
| QBL006 | error | Inline block that is never closed |
| QBL007 | warning | Script section with no shell shebang |
| QBL008 | warning | Script runs a program the image does not install |
| QBL009 | warning | Executables installed with no dynamic linker (`ldqnx-64.so.2`, `ldqnx.so`) |
| QBL010 | warning | Executables installed with no `libc.so` |
| QBL011 | error | `[virtual=...]` architecture does not match `--arch` |
| QBL012 | error | `[image=...]` that is not a hexadecimal address |
| QBL013 | error | `[perms=...]` that is not an octal mode |
| QBL014 | error | `[uid=]` or `[gid=]` that is not numeric |
| QBL015 | warning | `[moffset=]` without `[raw]` |
| QBL016 | error | Source file missing under `--target-root` |
| QBL017 | info | `[optional]` on a source that exists, so the guard is stale |
| QBL018 | warning | `[search=...]` that is not a directory under `--target-root` |
| QBL019 | warning | Bootstrap section that never starts `procnto` |
| QBL020 | warning | Empty inline file |
| QBL021 | info | Path with a slash that is not absolute |
| QBL022 | info | `[ditto]` and `[data=copy]` on the same entry |
| QBL024 | info | The same script block name used more than once |

Suppress a rule with `--ignore QBL021`, or in CI for a legacy buildfile.

## In a pipeline

```yaml
- name: Check the system image buildfile
  run: |
    pip install .
    qnxbuild-lens check images/board.build --arch ntox86_64 --max-warnings 0
```

Because the tool needs no QNX installation, this step runs on any runner,
including one that only checks out the repository.

## How it is tested

`tests/` holds 23 unit tests over the parser and every rule. `fixtures/`
holds a complete reference buildfile that must pass with no findings, plus one
fixture per failure mode, each built around a mistake `mkifs` accepts
silently.

```
python3 -m unittest discover -s tests -v
```

## Limitations, stated plainly

- It is a static checker. It does not run `mkifs` and cannot prove an image
  boots; it removes the class of mistake that only shows up at boot.
- Rule QBL008 is a heuristic: it matches script commands against installed
  paths and the internal commands `mkifs` handles itself (`display_msg`,
  `procmgr_symlink`, `reopen`, `waitfor`). A command installed at runtime by
  something else in the image can be reported as missing.
- Attribute coverage follows the QNX 8.0 `mkifs` documentation. If a future
  release adds an attribute, add it to `KNOWN_ATTRIBUTES` in
  `qnxbuildlens/parser.py`.

## Licence

MIT. See `LICENSE`.

## Tutorial

A step-by-step walkthrough, from a minimal buildfile to a CI job that fails the pull request: [docs/tutorial.md](docs/tutorial.md).
