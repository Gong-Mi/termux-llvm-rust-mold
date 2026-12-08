#!/usr/bin/env python3
"""Run real compiler, debugger, runtime and tooling checks against an isolated LLVM prefix."""
import argparse
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import NamedTuple

TRIPLE = "aarch64-unknown-linux-android36"


class Case(NamedTuple):
    name: str
    code: str
    flags: tuple[str, ...]
    run_args: tuple[str, ...] = ()
    expected: str = ""
    fail_args: tuple[str, ...] = ()
    diagnostic: str = ""


CASES = (
    Case("native-c", '#include <stdio.h>\nint main(void) { return puts("native-c-ok") < 0; }\n', (),
         expected="native-c-ok"),
    Case("asan", '''#include <stdlib.h>
int main(int n, char **v) {
    volatile char *p = malloc(8);
    if (!p) return 2;
    p[n > 1 ? atoi(v[1]) : 0] = 42;
    free((void *)p);
    return 0;
}''', ("-O1", "-g", "-fsanitize=address"), fail_args=("8",), diagnostic="AddressSanitizer: heap-buffer-overflow"),
    Case("ubsan", '''#include <limits.h>
int main(int n, char **v) {
    volatile int x = n > 1 ? INT_MAX : 0;
    volatile int y = x + 1;
    return y == 0;
}''', ("-O1", "-fsanitize=undefined", "-fno-sanitize-recover=undefined"),
         fail_args=("overflow",), diagnostic="runtime error: signed integer overflow"),
    Case("fuzzer", '''#include <stddef.h>
#include <stdint.h>
int LLVMFuzzerTestOneInput(const uint8_t *d, size_t n) { (void)d; (void)n; return 0; }
''', ("-fsanitize=fuzzer",), run_args=("-seed=1", "-runs=1"), expected="Done"),
    Case("builtins", '''#include <stdio.h>
int main(void) {
    volatile __int128 x = ((__int128)1 << 100) + 21;
    volatile __int128 y = ((__int128)1 << 99);
    puts(x / y == 2 ? "builtins-ok" : "wrong");
    return 0;
}''', ("-O0",), expected="builtins-ok"),
    Case("openmp", '''#define _GNU_SOURCE
#include <omp.h>
#include <dlfcn.h>
#include <stdio.h>
int main(void) {
    int team_sum = 0;
    omp_set_dynamic(0);
    #pragma omp parallel num_threads(2) reduction(+:team_sum)
    team_sum += omp_get_num_threads();
    Dl_info p;
    if (!dladdr((void *)omp_get_num_threads, &p)) return 3;
    printf("sum=%d provider=%s\\n", team_sum, p.dli_fname);
    return team_sum == 4 ? 0 : 2;
}''', ("-fopenmp",), expected="sum=4 provider="),
)


def proc(cmd, tmp, env, check=True, line=None):
    p = subprocess.run([str(x) for x in cmd], cwd=tmp, env=env, text=True, input=line,
                       capture_output=True, timeout=60)
    if check and p.returncode != 0:
        raise RuntimeError(f"{shlex.join(map(str, cmd))}: rc={p.returncode}\n{p.stdout}\n{p.stderr[-5000:]}")
    return p


def native_cases(root, tmp, env):
    bins = root / "bin"
    runtime = root / "lib/clang/24/lib" / TRIPLE
    for case in CASES:
        c = tmp / f"{case.name}.c"
        c.write_text(case.code + "\n")
        out = tmp / case.name
        hit = proc([bins / "clang", *case.flags, c, "-Wl,-t", "-o", out], tmp, env).stdout
        expected_link = {"openmp": "libomp.so", "asan": "libclang_rt.asan.so", "ubsan": "libclang_rt.ubsan_standalone.so",
                         "fuzzer": "libclang_rt.fuzzer.a", "builtins": "libclang_rt.builtins.a"}.get(case.name)
        consumed = [Path(re.sub(r"(?<=\.a)\([^()]+\)$", "", line)).resolve()
                    for line in hit.splitlines() if line.startswith("/")]
        if expected_link and (runtime / expected_link).resolve(strict=True) not in consumed:
            raise RuntimeError(f"{case.name} did not link its own {expected_link}:\n{hit}")
        p = proc([out, *case.run_args], tmp, env)
        assert case.expected in p.stdout + p.stderr, (case.name, p.stdout, p.stderr)
        if case.name == "openmp":
            provider = p.stdout.split("provider=", 1)[1].strip()
            assert Path(provider).resolve(strict=True) == (runtime / "libomp.so").resolve(strict=True), p.stdout
        if case.fail_args:
            p = proc([out, *case.fail_args], tmp, env, check=False)
            assert p.returncode != 0 and case.diagnostic in p.stderr, (case.name, p.returncode, p.stderr)
            print(f"PASS {case.name}: clean invocation passes; {case.diagnostic} detected (rc={p.returncode})", flush=True)
        else:
            print(f"PASS {case.name}: compiled, linked, ran", flush=True)

    src = tmp / "bootstrap.cpp"
    src.write_text('#include <string>\n#include <cstdio>\nint main(int n,char **v){std::string s(v[n-1]);std::puts(s.c_str());}\n')
    out = tmp / "cpp"
    proc([bins / "clang++", "-flto=thin", src, "-o", out], tmp, env)
    assert proc([out, "thin-ok"], tmp, env).stdout.strip() == "thin-ok"
    print("PASS native-c++ + lld ThinLTO", flush=True)

    c = tmp / "native-c.c"
    ins = tmp / "instrumented"
    profile = proc([bins / "clang", "-fprofile-instr-generate", c, "-Wl,-t", "-o", ins], tmp, env).stdout
    assert str(runtime / "libclang_rt.profile.a") in profile, profile
    proc([ins], tmp, env | {"LLVM_PROFILE_FILE": str(tmp / "profile.profraw")})
    proc([bins / "llvm-profdata", "merge", tmp / "profile.profraw", "-o", tmp / "profile.profdata"], tmp, env)
    result = proc([bins / "llvm-profdata", "show", "--counts", tmp / "profile.profdata"], tmp, env)
    assert re.search(r"Maximum function count: [1-9]\d*", result.stdout), result.stdout
    print("PASS compiler-rt profile: archive linked, fresh profile emitted and merged", flush=True)


def tool_cases(root, tmp, env, scratch_base):
    bins = root / "bin"
    c = tmp / "divzero.c"
    c.write_text("int f(void) { int n=1; return n/(n-1); }\n")
    result = proc([bins / "clang", "--analyze", c, "-o", "/dev/null"], tmp, env)
    assert "[core.DivideZero]" in result.stderr, result.stderr
    result = proc([bins / "clang-check", "--analyze", c, "--", "-x", "c"], tmp, env)
    assert "[core.DivideZero]" in result.stderr, result.stderr
    (tmp / "Makefile").write_text("all:\n\t$(CC) -c divzero.c -o scan.o\n")
    scan_env = env | {"PATH": str(bins) + os.pathsep + env["PATH"]}
    for name, flags in (("scan-build", ()), ("scan-build-py", ("--override-compiler",))):
        for key in ("CC", "CXX", "CCC_CC", "CCC_CXX", "CLANG", "CLANG_CXX"):
            scan_env.pop(key, None)
        reports = tmp / name
        report = proc([bins / name, *flags, "-o", reports, "make", "-B"], tmp, scan_env)
        assert any("Division by zero" in f.read_text(errors="replace") for f in reports.rglob("*.html")), (name, report.stdout, report.stderr)
    print("PASS clang --analyze, clang-check, scan-build and scan-build-py HTML: core.DivideZero", flush=True)

    d = tmp / "lit-cases"
    d.mkdir()
    (d / "lit.cfg.py").write_text('import lit.formats\nconfig.name="installed-lit"\nconfig.suffixes=[".test"]\n'
                                  'config.test_format=lit.formats.ShTest()\n'
                                  'config.substitutions.append(("%check", ' + repr(shlex.quote(str(bins / "FileCheck"))) + '))\n')
    (d / "echo.test").write_text("# RUN: echo llvm-ok | %check %s\n# CHECK: llvm-ok\n")
    # Python 3.14's forkserver creates an AF_UNIX path below lit's TMPDIR.
    # Use the configured scratch base rather than nesting it inside this fixture.
    p = proc([bins / "llvm-lit", "-j1", "-v", d], tmp, scan_env | {"TMPDIR": str(scratch_base.resolve(strict=True))})
    assert "Passed: 1" in p.stdout, p.stdout
    print("PASS packaged llvm-lit with FileCheck", flush=True)

    for tool in ("clang-diff", "clangd-indexer", "llvm-locstats", "lldb-dap", "lldb-mcp"):
        p = proc([bins / tool, "--help"], tmp, scan_env, check=False)
        assert p.returncode == 0 and ("Usage" in p.stdout or "USAGE" in p.stdout or "usage" in p.stdout), (tool, p.returncode, p.stdout, p.stderr)
    dbg_c = tmp / "dbg.c"
    dbg_c.write_text('int work(int x){return x+1;} int main(void){return work(6)!=7;}\n')
    exe = tmp / "debuggee"
    proc([bins / "clang", "-g", "-O0", dbg_c, "-o", exe], tmp, env)
    p = proc([bins / "lldb", "-x", "-b", "-o", "b work", "-o", "run", "-o", "frame variable x", "-o", "continue", exe], tmp, env)
    assert "stop reason = breakpoint" in p.stdout and "(int) x = 6" in p.stdout and "exited with status = 0" in p.stdout, (p.stdout, p.stderr)
    print("PASS LLDB launch/breakpoint/variable/continue and CLI discovery", flush=True)
    py_lib = root / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
    py = proc([sys.executable, "-B", "-c",
               "import lldb; lldb.SBDebugger.Initialize(); d=lldb.SBDebugger.Create(); "
               "assert d.IsValid(); print(lldb.__file__); lldb.SBDebugger.Destroy(d); lldb.SBDebugger.Terminate()"],
              tmp, env | {"PYTHONPATH": str(py_lib)})
    assert Path(py.stdout.strip()).resolve(strict=True).is_relative_to(py_lib), py.stdout
    print("PASS LLDB Python uses the candidate bindings", flush=True)

    gold = tmp / "gold"
    proc([bins / "clang", "-fuse-ld=mold", "-flto=thin", f"-Wl,--plugin,{root}/lib/LLVMgold.so",
          dbg_c, "-o", gold], tmp, env)
    proc([gold], tmp, env)
    print("PASS LLVMgold with mold ThinLTO and an executed result", flush=True)

    config = bins / "llvm-config"
    mode = proc([config, "--shared-mode"], tmp, env)
    assert mode.stdout.strip() == "shared", mode.stdout
    targets = proc([config, "--targets-built"], tmp, env).stdout.split()
    expected = "AArch64 AMDGPU ARM AVR BPF DirectX Hexagon Lanai LoongArch Mips MSP430 NVPTX PowerPC RISCV Sparc SPIRV SystemZ VE WebAssembly X86 XCore ARC CSKY M68k PISA Xtensa".split()
    assert sorted(targets) == sorted(expected), targets
    cxx = tmp / "llvm-support.cpp"
    cxx.write_text('#include <llvm/Support/raw_ostream.h>\nint main(){llvm::outs()<<"static-llvm-ok\\n";}\n')
    libfiles = shlex.split(proc([config, "--link-static", "--libfiles", "support"], tmp, env).stdout)
    assert libfiles and all(Path(x).resolve(strict=True).is_relative_to(root / "lib") for x in libfiles), libfiles
    libs = shlex.split(proc([config, "--link-static", "--system-libs", "support"], tmp, env).stdout)
    out = tmp / "static-llvm"
    proc([bins / "clang++", f"-I{root}/include", cxx, *libfiles, *libs, "-o", out], tmp, env)
    assert proc([out], tmp, env).stdout.strip() == "static-llvm-ok"
    print(f"PASS LLVM: {len(targets)} backends, shared by default, static Support API linked and ran", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("prefix", type=Path)
    p.add_argument("--tmp", type=Path, required=True)
    p.add_argument("--layer", choices=("runtime", "tools", "all"), default="all")
    a = p.parse_args()
    root = a.prefix.resolve(strict=True)
    env = os.environ.copy()
    for k in ("LD_LIBRARY_PATH", "LD_PRELOAD", "LIBRARY_PATH", "CPATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH",
              "ASAN_OPTIONS", "UBSAN_OPTIONS", "LLVM_PROFILE_FILE"):
        env.pop(k, None)
    env["ASAN_OPTIONS"] = "detect_leaks=0:abort_on_error=0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with TemporaryDirectory(prefix="llvm-native-gate-", dir=a.tmp) as name:
        env["TMPDIR"] = name
        tmp = Path(name)
        if a.layer in ("runtime", "all"):
            native_cases(root, tmp, env)
        if a.layer in ("tools", "all"):
            tool_cases(root, tmp, env, a.tmp)


if __name__ == "__main__":
    main()
