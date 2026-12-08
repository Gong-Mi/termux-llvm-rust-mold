#!/usr/bin/env python3
"""Assemble the new LLVM, runtime and launcher layers into this private prefix."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess

TRIPLE = "aarch64-unknown-linux-android36"
LLVM_ARCH = "aarch64-android"
REVISION = "f119696045a45cd91fe68b0b659928f1879e21e0"


def checked(cmd, env):
    return subprocess.run([str(x) for x in cmd], env=env, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=True).stdout


def runpath(files, new, host, env):
    for f in files:
        if f.is_symlink() or not f.is_file():
            continue
        with f.open("rb") as p:
            if p.read(4) != b"\x7fELF":
                continue
        # Object files and static archives have no dynamic section to patch.
        dyn = checked([host / "bin/llvm-readelf", "-d", f], env)
        if "(NEEDED)" not in dyn:
            continue
        old = checked([host / "bin/patchelf", "--print-rpath", f], env).strip()
        if old != new:
            checked([host / "bin/patchelf", "--set-rpath", new, f], env)


def fix_shebang(path, host):
    if path.is_symlink() or not path.is_file() or not os.access(path, os.X_OK):
        return
    with path.open("rb") as f:
        if f.read(2) != b"#!":
            return
    text = path.read_bytes()
    head, _, rest = text.partition(b"\n")
    matched = re.fullmatch(rb"#!\s*(?:/usr/bin/env\s+|/usr/bin/)(python3?|perl)(\s.*)?", head)
    if matched:
        interp = host / "bin" / ("perl" if matched[1] == b"perl" else "python3")
        if not interp.is_file():
            raise RuntimeError(f"missing host script interpreter: {interp}")
        path.write_bytes(b"#!" + os.fsencode(interp) + (matched[2] or b"") + b"\n" + rest)


def install_scan_defaults(dest):
    # Termux has no gcc/g++ payload. Bind the fallback to the staged clang, while
    # preserving an explicit --use-cc/--use-c++ or existing compiler selection.
    helper = dest / "libexec/ccc-analyzer"
    src = helper.read_text()
    before = "    $DefaultCCompiler = 'gcc';\n    $DefaultCXXCompiler = 'g++';"
    after = ('    $DefaultCCompiler = "$FindBin::RealBin/../bin/clang";\n'
             '    $DefaultCXXCompiler = "$FindBin::RealBin/../bin/clang++";')
    if before in src and src.count(before) == 1:
        helper.write_text(src.replace(before, after))
    elif src.count(after) != 1:
        raise RuntimeError(f"unrecognized scan-build compiler fallback in {helper}")

    parser = dest / "lib/libscanbuild/arguments.py"
    src = parser.read_text()
    for var, old, driver in (("CC", "cc", "clang"), ("CXX", "c++", "clang++")):
        before = f'default=os.getenv("{var}", "{old}"),'
        after = (f'default=os.getenv("{var}", os.path.abspath(os.path.join(os.path.dirname(__file__), '
                 f'"../../bin/{driver}"))),')
        if src.count(before) == 1:
            src = src.replace(before, after)
        elif src.count(after) != 1:
            raise RuntimeError(f"unrecognized {var} fallback in {parser}")
    before = 'default="clang",'
    after = ('default=os.path.abspath(os.path.join(os.path.dirname(__file__), "../../bin/clang")),')
    if src.count(before) == 1:
        src = src.replace(before, after)
    elif src.count(after) != 1:
        raise RuntimeError(f"unrecognized analyzer fallback in {parser}")
    parser.write_text(src)

    # A native cfg can contribute link flags even to bare clang -v. --version
    # is the version-only request and does not try linking an empty program.
    query = dest / "lib/libscanbuild/clang.py"
    src = query.read_text()
    before = '    output = run_command([clang, "-v"])'
    after = '    output = run_command([clang, "--version"])'
    if src.count(before) == 1:
        query.write_text(src.replace(before, after).replace("version string printed to stderr", "version string"))
    elif src.count(after) != 1:
        raise RuntimeError(f"unrecognized version probe in {query}")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--host-prefix", type=Path, required=True)
    a = args.parse_args()
    w = Path(__file__).resolve().parent
    dest = w / "llvm"
    host = a.host_prefix.resolve(strict=True)
    core = w / "core-stage" / host.relative_to("/") / "opt/llvm-main-24"
    b = Path.home() / "llvm-build-main"
    s = Path.home() / "llvm-src-main"
    rt = w / "lib/clang/24"
    omp = w / "omp-stage/lib/clang/24"
    if dest.resolve(strict=True).parent != w or dest.is_symlink() or dest.is_relative_to(host):
        args.error("installation is restricted to this private candidate")
    for f in (core / "bin/clang-check", core / "lib/LLVMgold.so",
              rt / "lib" / TRIPLE / "libclang_rt.asan.so", rt / "lib" / TRIPLE / "libclang_rt.profile.a",
              omp / "include/omp.h", omp / "lib" / TRIPLE / "libomp.so"):
        if not f.is_file():
            args.error(f"required staged input is not available: {f}")
    env = os.environ.copy()
    for k in ("LD_LIBRARY_PATH", "LD_PRELOAD"):
        env.pop(k, None)
    checked(["rsync", "-a", str(core) + "/", str(dest) + "/"], env)
    res = dest / "lib/clang/24"
    for stage in (rt, omp):
        checked(["rsync", "-a", str(stage) + "/", str(res) + "/"], env)
    reslib = res / "lib" / TRIPLE
    # ASan intercepts allocator calls and uses native TLS. libFuzzer is statically
    # linked into the executable, so it uses Termux's emulated TLS configuration
    # rather than imposing an underaligned PT_TLS segment on the executable.
    fuzzer = w / "fuzzer-stage/lib/clang/24/lib" / TRIPLE
    for stem in ("fuzzer", "fuzzer_no_main", "fuzzer_interceptors"):
        name = f"libclang_rt.{stem}.a"
        if not (fuzzer / name).is_file():
            raise RuntimeError(f"missing isolated libFuzzer archive: {fuzzer / name}")
        shutil.copy2(fuzzer / name, reslib / name)
    for stem in ("builtins", "profile"):
        f = reslib / f"libclang_rt.{stem}.a"
        if not f.is_file() or f.is_symlink():
            raise RuntimeError(f"runtime archive did not replace borrowed link: {f}")
        alias = reslib / f"libclang_rt.{stem}-{LLVM_ARCH}.a"
        if alias.is_symlink():
            alias.unlink()
        alias.symlink_to(f.name)

    # CFGDIR keeps native runtime discovery co-located with the compiler after a move.
    # The package's own lib/ must precede the host $PREFIX/lib: it carries libz3.so
    # (only here) and the same-SONAME libLLVM/libMLIR/libclang-cpp, which must not
    # resolve to the host's older copies. Mirrors install_flang_config's ordering.
    cfg = dest / "bin" / f"{TRIPLE}.cfg"
    link_dir = f"<CFGDIR>/../lib/clang/24/lib/{TRIPLE}"
    pkg_lib = "<CFGDIR>/../lib"
    need = [f"-L{link_dir}", f"-Wl,-rpath,{link_dir}", f"-L{pkg_lib}", f"-Wl,-rpath,{pkg_lib}"]
    cfg.write_text("\n".join(need + [l for l in cfg.read_text().splitlines() if l not in need]) + "\n")

    for name in ("clang-diff", "clangd-indexer", "llvm-locstats"):
        shutil.copy2(b / "bin" / name, dest / "bin" / name)
    lit = s / "llvm/utils/lit"
    lit_dest = dest / "share/llvm/lit"
    lit_dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(lit / "lit", lit_dest / "lit", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(lit / "lit.py", lit_dest / "lit.py")
    shutil.copy2(s / "llvm/LICENSE.TXT", lit_dest / "LICENSE.TXT")
    run_lit = dest / "bin/llvm-lit"
    run_lit.write_text('#!/system/bin/sh\n'
                       'here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P) || exit 1\n'
                       f'exec "{host}/bin/python3" -B "$here/../share/llvm/lit/lit.py" "$@"\n')
    run_lit.chmod(0o755)

    install_scan_defaults(dest)
    for area in (dest / "bin", dest / "libexec", dest / "share/scan-build", dest / "lib/libear", dest / "lib/libscanbuild"):
        for f in area.rglob("*"):
            fix_shebang(f, host)
    runpath((dest / "bin").iterdir(), f"$ORIGIN/../lib:{host}/lib", host, env)
    runpath((dest / "lib").glob("*.so*"), f"$ORIGIN:{host}/lib", host, env)
    runpath(reslib.glob("*.so*"), f"$ORIGIN:{host}/lib", host, env)
    version = checked([dest / "bin/clang", "--version"], env)
    if REVISION not in version or f"Target: {TRIPLE}" not in version:
        raise RuntimeError("candidate clang does not match the pinned build")
    print(version, end="")
    print(f"assembled {dest}")


if __name__ == "__main__":
    main()
