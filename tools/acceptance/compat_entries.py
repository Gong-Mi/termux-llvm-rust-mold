#!/usr/bin/env python3
"""Restore legacy launcher names without copying the old compiler or its host flags."""
import argparse
from pathlib import Path
import shlex
import sys
from tempfile import TemporaryDirectory

from ndk_wrappers import DRIVERS
from verify_ndk import check_wrapper, run, SOURCES

EXACT = (
    "aarch64-linux-android24", "aarch64-linux-android30", "aarch64-linux-android34",
    "armv7a-linux-androideabi30", "i686-linux-android30", "x86_64-linux-android30",
)
CROSS_ALIASES = {
    "armv7-linux-androideabi": "armv7a-linux-androideabi30",
    "i686-linux-android": "i686-linux-android30",
    "x86_64-linux-android": "x86_64-linux-android30",
}
NATIVE_ALIASES = {
    "cc": "clang", "c++": "clang++", "clang-24": "clang", "clang++-24": "clang++",
    "aarch64-linux-android-clang": "clang", "aarch64-linux-android-clang++": "clang++",
}


def configure(root, ndk):
    b = root / "bin"
    sysroot, resources = ndk / "sysroot", ndk / "lib/clang/24"
    assert sysroot.is_dir() and resources.is_dir()
    for target in EXACT:
        for driver in DRIVERS:
            launcher = b / f"{target}-{driver}"
            args = shlex.join(("--no-default-config", f"--target={target}", f"--sysroot={sysroot}", f"-resource-dir={resources}"))
            script = ('#!/system/bin/sh\n'
                      'here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P) || exit 1\n'
                      f'exec "$here/{driver}" {args} "$@"\n')
            with launcher.open("x") as f:
                f.write(script)
            launcher.chmod(0o755)
    aliases = NATIVE_ALIASES | {f"{alias}-{d}": f"{target}-{d}" for alias, target in CROSS_ALIASES.items() for d in DRIVERS}
    for name, target in aliases.items():
        dst = b / name
        if name in NATIVE_ALIASES:
            expected = (b / target).resolve(strict=True)
            # Standalone builds already have the canonical clang-24 ELF.
            if name == "clang-24" and dst.is_file() and dst.resolve() == expected and not dst.is_symlink():
                continue
            # Preserve invocation mode across the standalone and multicall
            # drivers. An unversioned target in argv[0] is not a host alias.
            if dst.is_symlink() and dst.resolve(strict=True) == expected:
                dst.unlink()
            if dst.exists() or dst.is_symlink() or not (b / target).is_file():
                raise RuntimeError(f"unexpected native launcher path: {dst}")
            with dst.open("x") as f:
                f.write('#!/system/bin/sh\n'
                        'here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P) || exit 1\n'
                        f'exec "$here/{target}" "$@"\n')
            dst.chmod(0o755)
            continue
        if dst.is_symlink() and dst.resolve(strict=True) == (b / target).resolve(strict=True):
            continue
        if not (b / target).is_file() or dst.exists() or dst.is_symlink():
            raise RuntimeError(f"invalid launcher input or conflict: {dst} -> {target}")
        dst.symlink_to(target)


def verify(root, ndk, host, tmp):
    import os
    b = root / "bin"
    rejected = {"LD_LIBRARY_PATH", "LD_PRELOAD", "CPATH", "LIBRARY_PATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH"}
    env = {k: v for k, v in os.environ.items() if k not in rejected}
    cases = {x: x for x in EXACT} | CROSS_ALIASES
    count = 0
    with TemporaryDirectory(prefix="legacy-ndk-", dir=tmp) as d:
        cwd = Path(d)
        env["TMPDIR"] = d
        for name, target in cases.items():
            for driver in DRIVERS:
                wrapper = b / f"{name}-{driver}"
                check_wrapper(wrapper, target, driver, ndk, host, b / "llvm-readelf", cwd, env)
                count += 1
                print(f"PASS {wrapper.name}: NDK inputs and Android API from {target}")
        for alias, driver in NATIVE_ALIASES.items():
            src = cwd / ("host.c" if driver == "clang" else "host.cpp")
            src.write_text(SOURCES[driver]); out = cwd / "host-exe"
            run([b / alias, src, "-o", out], cwd, env)
            run([out], cwd, env)
            count += 1
            print(f"PASS {alias}: host compiled and ran")
    print(f"{count} legacy compiler entry points verified")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("configure", "verify"))
    p.add_argument("prefix", type=Path)
    p.add_argument("ndk", type=Path)
    p.add_argument("--host-prefix", required=True, type=Path)
    p.add_argument("--tmp", type=Path)
    a = p.parse_args()
    root, ndk, host = (x.resolve(strict=True) for x in (a.prefix, a.ndk, a.host_prefix))
    if root.is_relative_to(host):
        p.error("legacy entries are for the independent staged toolchain")
    if a.action == "configure":
        configure(root, ndk)
    elif a.tmp is None:
        p.error("verify needs --tmp")
    else:
        verify(root, ndk, host, a.tmp)


if __name__ == "__main__":
    main()
