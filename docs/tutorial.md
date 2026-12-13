# Tutorial draft — Best Codelab/Tutorial entry

**Title:** Write a QNX 8.0 system image buildfile, and lint it before mkifs runs

**What the reader ends with:** a small but complete `mkifs` buildfile for a QEMU x86_64 image, a linter run that reports the four mistakes they were about to ship, and a CI job that stops the next one.

**Time:** about 15 minutes.
**Needs:** Python 3.8 or newer. A QNX 8.0 SDP is optional; the linter runs without one, and only the "build it for real" step needs `mkifs`.

---

## Why lint a buildfile

`mkifs` reads a buildfile and produces a bootable image. When the buildfile is wrong it usually still produces an image. An attribute it does not recognise is dropped. A script section that starts a driver you forgot to install is copied verbatim. A `[type=link]` entry is created even when its target is not in the image.

The image builds, the board boots, and the failure shows up much later: no network, or `unable to open /usr/lib/ldqnx-64.so.2` from every program you try to run. `qnxbuild-lens` reads the same file first and reports those problems with a line number.

## Step 1: Install

```sh
git clone https://github.com/abdelkree5/qnxbuild-lens
cd qnxbuild-lens
pip install -e .
qnxbuild-lens --version
```

No dependencies beyond the standard library. On a locked-down build host this is the whole install.

## Step 2: A minimal buildfile

Create `images/qemu-x86_64.build`. A QNX image needs a `.bootstrap` section (what the IPL hands control to), usually a `.script` section (what runs once the kernel is up), and the files that go into `/proc/boot`.

```
[virtual=x86_64,raw] .bootstrap = {
    startup-x86_64 -v
    PATH=:/proc/boot:/bin:/sbin:/usr/bin:/usr/sbin \
    LD_LIBRARY_PATH=:/proc/boot:/lib:/usr/lib procnto-smp-instr -v
}

[+script] .script = {
    #!/bin/sh
    devc-ser8250 -e -F -c14745600 -b115200 0x3f8,4 &
    waitfor /dev/ser1 4
    reopen
    [+session] ksh /proc/boot/.console.sh &
}

[type=link] /bin/sh=/proc/boot/ksh
[type=link] /dev/console=/dev/ser1
[type=link] /tmp=/dev/shmem

libc.so
libm.so
libgcc_s.so.1

/proc/boot/startup-x86_64
/proc/boot/procnto-smp-instr
/proc/boot/devc-ser8250
/proc/boot/ksh
/usr/lib/ldqnx-64.so.2=ldqnx-64.so.2
```

Read it as four kinds of line: attribute blocks in square brackets, sections declared with `name = { ... }`, `source=destination` entries, and bare file names that go to the same path inside the image.

## Step 3: Run the linter

```sh
qnxbuild-lens check images/qemu-x86_64.build --arch ntox86_64
```

Expected output:

```
images/qemu-x86_64.build
  13 entries, 2 inline blocks, 1 script section(s)

  no findings - the buildfile passes every check

  0 error(s), 0 warning(s), 0 note(s)
```

`--arch` is the target you are actually building for. It is what lets the linter catch a `.bootstrap` section that declares a different CPU.

## Step 4: Break it on purpose

Now make the four mistakes that `mkifs` accepts without complaint. Append these lines:

```
[perms=0649] /usr/bin/app=app
[uid=root] /usr/bin/app2=app2
[moffset=0x100] /usr/bin/data=data
[ditto=yes] /usr/share=/usr/share
[perm=0644] /etc/conf=conf
```

Run the linter again:

```
images/qemu-x86_64.build
  18 entries, 2 inline blocks, 1 script section(s)

  ERROR   QBL013  line 28: perms=0649 is not an octal mode such as 0644 or 0755
          | [perms=0649] /usr/bin/app=app
  ERROR   QBL014  line 29: uid=root must be numeric
          | [uid=root] /usr/bin/app2=app2
  WARNING QBL015  line 30: [moffset=] only applies to [raw] entries
          | [moffset=0x100] /usr/bin/data=data
  WARNING QBL002  line 31: attribute 'ditto' is a flag and takes no value
          | [ditto=yes] /usr/share=/usr/share
  ERROR   QBL001  line 32: unknown attribute 'perm'
          | [perm=0644] /etc/conf=conf

  3 error(s), 2 warning(s), 0 note(s)
```

Each line is a real failure mode:

- `perms=0649` is not a valid octal mode. `mkifs` will not give you an error; you get a file with the wrong permissions.
- `uid=root` has to be a number. The name is not resolved.
- `[ditto=yes]` treats a flag as if it took a value. `[ditto]` alone means "copy the whole directory".
- `[moffset=]` belongs to `[raw]` entries only. On a normal entry it does nothing at all.
- `[perm=0644]` is a typo for `[perms=0644]`. `mkifs` ignores an attribute it does not know, so the mode is silently not applied.

## Step 5: The failures you cannot see in the text

Delete those five lines again, so the file is clean, then remove the dynamic linker from the file list:

```sh
grep -v 'ldqnx-64.so.2' images/qemu-x86_64.build > images/nolinker.build
qnxbuild-lens check images/nolinker.build --arch ntox86_64
```

```
images/nolinker.build
  12 entries, 2 inline blocks, 1 script section(s)

  WARNING QBL009  file: image installs executables but no dynamic linker (ldqnx-64.so.2 for x86_64/aarch64, ldqnx.so for armle-v7)
          programs fail to load without it in /usr/lib

  0 error(s), 1 warning(s), 0 note(s)
```

Now put back a startup script that runs a driver the image never installs, replacing the three `devc-ser8250` lines with one `io-pkt-v6-hc` line:

```
[+script] .script = {
    #!/bin/sh
    io-pkt-v6-hc -d e1000 &
    [+session] ksh /proc/boot/.console.sh &
}
```

```
  WARNING QBL008  line 9: script runs 'io-pkt-v6-hc', which this image does not install
          mkifs does not warn about this; the image boots and then fails
          | io-pkt-v6-hc -d e1000 &
  WARNING QBL005  line 14: symlink /dev/console points at /dev/ser1, which nothing else in this image provides
          the link will resolve to a missing file at runtime
          | [type=link] /dev/console=/dev/ser1
```

Both of those produce a bootable image. The board comes up. Then nothing works, and you are reading a serial console instead of a build log.

## Step 6: Fix, then wire it into CI

Fix the findings, then add one step to your pipeline. GitHub Actions:

```yaml
      - name: Lint the QNX buildfile
        run: |
          pip install -e .
          qnxbuild-lens check images/qemu-x86_64.build --arch ntox86_64 --max-warnings 0
```

With `--format github` the findings become annotations on the pull request diff, so the reviewer sees the bad line instead of a failing job name:

```sh
qnxbuild-lens check images/qemu-x86_64.build --format github
# ::error file=images/qemu-x86_64.build,line=28,title=QBL013::perms=0649 is not an octal mode such as 0644 or 0755
```

## Step 7: Build it for real (optional)

With a QNX 8.0 SDP installed:

```sh
source ~/qnx800/qnxsdp-env.sh
mkifs -v images/qemu-x86_64.build image.ifs
qemu-system-x86_64 -kernel image.ifs -serial stdio -display none
```

The linter is not a substitute for this. It is what you run in the ten minutes before it, so that the ten minutes are not spent on a typo in an attribute name.

## Rule reference

| Rule | Severity | What it catches |
| --- | --- | --- |
| QBL001 | error | unknown attribute name |
| QBL002 | warning | flag attribute given a value, such as `[ditto=yes]` |
| QBL003 | warning | path installed more than once, later entry wins |
| QBL004 | error | `[type=link]` entry with no target |
| QBL005 | warning | symlink pointing at something not in the image |
| QBL006 | error | unbalanced braces in an inline block |
| QBL007 | warning | script section with no shebang |
| QBL008 | warning | script runs a program the image does not install |
| QBL009 | warning | executables but no dynamic linker |
| QBL010 | warning | executables but no `libc.so` |
| QBL011 | error | `[virtual=...]` does not match `--arch` |
| QBL012 | error | `[image=...]` is not a hex address |
| QBL013 | error | `perms=` is not an octal mode |
| QBL014 | error | `uid=` or `gid=` is not numeric |
| QBL015 | warning | `[moffset=]` outside a `[raw]` entry |
| QBL016 | error | source file missing under `--target-root` |
| QBL017 | info | `[optional]` on a source that exists anyway |
| QBL017B | warning | no `.bootstrap` section |
| QBL017C | info | bootstrap has no `startup-*` line |
| QBL018 | warning | `[search=]` is not a directory under `--target-root` |
| QBL019 | warning | bootstrap never starts `procnto` |
| QBL020 | warning | empty inline file |
| QBL021 | info | destination is not an absolute path |
| QBL022 | info | `[ditto]` and `[data=copy]` both set |
| QBL024 | info | script block name used more than once |

## Where to go next

The repository is at https://github.com/abdelkree5/qnxbuild-lens, MIT licensed. The `fixtures/` directory has one clean buildfile and six broken ones, each carrying one class of mistake, if you want to see every rule fire.
