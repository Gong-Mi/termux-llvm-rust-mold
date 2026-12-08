#!/usr/bin/env python3
"""Check the linker's consumed inputs, not just the success of linking a sample."""
import argparse
import os
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory

from ndk_wrappers import DRIVERS, configured_targets

MACHINE = {
    "aarch64": "AArch64",
    "armv7a": "ARM",
    "i686": "Intel 80386",
    "x86_64": "Advanced Micro Devices X86-64",
    "riscv64": "RISC-V",
}
SOURCES = {
    "clang": '#include <stdio.h>\nint main(void) { return puts("llvm-ndk") < 0; }\n',
    "clang++": '#include <string>\nint main(int n, char **v) { std::string s(v[n - 1]); return s.empty(); }\n',
}


def run(cmd, cwd, env):
    result = subprocess.run([str(x) for x in cmd], cwd=cwd, env=env, check=False,
                            text=True, capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError(f"{cmd[0]} returned {result.returncode}: {result.stderr.strip()}")
    return result


def ndk_input(path, ndk, host, kind):
    if not path.is_relative_to(ndk):
        return False
    real = path.resolve(strict=True)
    if real.is_relative_to(ndk):
        return True
    # The Termux NDK extension deliberately aliases these payloads into its paired
    # main package. CRT, API stubs, and libc++_shared.so must still come from NDK.
    aliases = {
        "header": ("lib/clang/24/include", "sysroot/usr/include/c++/v1"),
        "builtins": ("lib/clang/24/lib/linux",),
    }
    for prefix in aliases.get(kind, ()):
        base = ndk / prefix
        if path.is_relative_to(base):
            dst = host / prefix.removeprefix("sysroot/usr/") / path.relative_to(base)
            return real == dst.resolve(strict=True)
    return False


def check_wrapper(w, target, driver, ndk, host, readelf, work, env):
    exe = work / "elf"
    src = work / ("sample.c" if driver == "clang" else "sample.cpp")
    src.write_text(SOURCES[driver], encoding="utf-8")
    trace = run([w, src, "-Wl,-t", "-o", exe], work, env).stdout
    elf = run([readelf, "-h", "-d", exe], work, env).stdout
    triple_arch = target.split("-", 1)[0]
    machine = re.search(r"(?m)^\s*Machine:\s*(.+)$", elf)
    if not machine or machine[1].strip() != MACHINE[triple_arch]:
        raise RuntimeError(f"bad target Machine: {machine[1] if machine else None}")
    macros = run([w, "-dM", "-E", "-x", "c", "/dev/null"], work, env).stdout
    api = int(re.search(r"\d+$", target)[0])
    if not re.search(rf"(?m)^#define __ANDROID_(?:MIN_SDK_VERSION|API)__ {api}$", macros):
        raise RuntimeError(f"no expected Android API {api}")
    used = [Path(re.sub(r"(?<=\.a)\([^()]+\)$", "", line.strip()))
            for line in trace.splitlines() if line.startswith("/")]
    expected = {"crtbegin_dynamic.o", "libc.so", "libdl.so"}
    if driver == "clang++":
        expected.update(("libc++_shared.so", "libm.so"))
    missing = expected - {p.name for p in used}
    if missing:
        raise RuntimeError(f"incomplete linker trace: missing {sorted(missing)}")
    commands = run([w, "-###", src, "-o", exe], work, env).stderr
    builtins = [Path(word) for line in commands.splitlines() if line.lstrip().startswith('"')
                for word in shlex.split(line) if "/libclang_rt.builtins" in word]
    if not builtins or any(not ndk_input(x, ndk, host, "builtins") for x in builtins):
        raise RuntimeError(f"expected NDK compiler-rt input: {builtins}")
    include = run([w, "-E", "-H", src, "-o", "/dev/null"], work, env).stderr
    headers = [Path(m[1]) for m in re.finditer(r"(?m)^\.+ (/.+)$", include)]
    wanted_header = "stdio.h" if driver == "clang" else "string"
    unexpected = [str(x) for x in headers if not ndk_input(x, ndk, host, "header")]
    if not any(x.name == wanted_header for x in headers) or unexpected:
        raise RuntimeError(f"unexpected include origin for {wanted_header}: {unexpected[:5]}")
    foreign = [str(x) for x in used if not x.is_relative_to(work)
               and not ndk_input(x, ndk, host, "builtins" if x.name.startswith("libclang_rt.builtins") else "link")]
    path_tags = [line.strip() for line in elf.splitlines() if "(RUNPATH)" in line or "(RPATH)" in line]
    if foreign or path_tags:
        raise RuntimeError(f"host-link leakage: outside NDK {foreign}; dynamic path tags {path_tags}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("prefix", type=Path)
    p.add_argument("ndk_toolchain", type=Path)
    p.add_argument("--tmp", type=Path, required=True)
    p.add_argument("--host-prefix", type=Path, required=True)
    a = p.parse_args()
    binpath = a.prefix.resolve(strict=True) / "bin"
    ndk = a.ndk_toolchain.resolve(strict=True)
    host = a.host_prefix.resolve(strict=True)
    env = os.environ.copy()
    for name in ("LD_LIBRARY_PATH", "LD_PRELOAD", "LIBRARY_PATH", "CPATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH"):
        env.pop(name, None)
    failures, completed = [], 0
    with TemporaryDirectory(prefix="llvm-ndk-gate-", dir=a.tmp) as tmp:
        work = Path(tmp)
        env["TMPDIR"] = tmp
        for target in configured_targets(binpath):
            for driver in DRIVERS:
                wrapper = binpath / f"{target}-{driver}"
                try:
                    check_wrapper(wrapper, target, driver, ndk, host, binpath / "llvm-readelf", work, env)
                    print(f"PASS {wrapper.name}: target/API + NDK-only inputs + no RUNPATH")
                    completed += 1
                except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                    entry = f"{wrapper.name}: {exc}"
                    print("FAIL", entry)
                    failures.append(entry)
    print(f"{completed} passed, {len(failures)} failed")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
