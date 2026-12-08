#!/usr/bin/env python3
"""Generate these LLVM tools' target wrappers in a privately staged prefix."""
import argparse
import os
from pathlib import Path
import shlex

CURRENT_TARGETS = (
    "aarch64-linux-android36",
    "armv7a-linux-androideabi36",
    "i686-linux-android36",
    "x86_64-linux-android36",
    "riscv64-linux-android36",
)
LEGACY_TARGETS = ("armv7a-linux-androideabi24",)
DRIVERS = ("clang", "clang++")


def configured_targets(bindir):
    return CURRENT_TARGETS + tuple(
        t for t in LEGACY_TARGETS if any((bindir / f"{t}-{d}").exists() for d in DRIVERS)
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("staging_prefix", type=Path)
    p.add_argument("ndk_toolchain", type=Path)
    p.add_argument("--host-prefix", type=Path, required=True)
    a = p.parse_args()
    stage = a.staging_prefix.resolve(strict=True)
    host = a.host_prefix.resolve(strict=True)
    ndk = a.ndk_toolchain.resolve(strict=True)
    if stage.is_relative_to(host):
        p.error("only a private staging prefix is allowed")
    binpath = stage / "bin"
    sysroot, resources = ndk / "sysroot", ndk / "lib/clang/24"
    for d in (sysroot / "usr/include", resources / "include"):
        if not d.is_dir():
            p.error(f"NDK payload missing: {d}")
    for d in DRIVERS:
        if not (binpath / d).resolve(strict=True).is_relative_to(stage):
            p.error(f"{d} must resolve inside the staging prefix")
    changed = []
    for target in configured_targets(binpath):
        for driver in DRIVERS:
            dst = binpath / f"{target}-{driver}"
            if not dst.is_file() or dst.is_symlink():
                p.error(f"expected an existing standalone wrapper at {dst}")
            args = shlex.join(("--no-default-config", f"--target={target}",
                               f"--sysroot={sysroot}", f"-resource-dir={resources}"))
            # Android's declared linker/runtime inputs must not inherit the native Termux cfg,
            # even when the target triple is also the compiler's host default.
            wrapper = ('#!/system/bin/sh\n'
                       'here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P) || exit 1\n'
                       f'exec "$here/{driver}" {args} "$@"\n')
            changed.append((dst, wrapper))
    for dst, text in changed:
        tmp = dst.with_name(f".{dst.name}.new-{os.getpid()}")
        with tmp.open("x", encoding="utf-8") as f:
            f.write(text)
        tmp.chmod(dst.stat().st_mode & 0o777)
        tmp.replace(dst)
        print(dst.name)


if __name__ == "__main__":
    main()
