#!/usr/bin/env python3
"""Functional acceptance for opt-in LLVM tools previously missing from the release."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import selectors
import struct
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic

from verify_expanded import Gate


def execute(g, file):
    r = subprocess.run([str(file)], cwd=g.tmp, env=g.env, text=True, capture_output=True, timeout=40)
    if r.returncode:
        raise RuntimeError(f"{file.name} exit {r.returncode}: {r.stderr[-2000:]}")
    return r.stdout


def validate_loader(g, names):
    binaries = sorted({(g.bin / n).resolve(strict=True) for n in names})
    count = 0
    for file in binaries:
        with file.open("rb") as f:
            header = f.read(64)
            if header[:4] != b"\x7fELF":
                continue
            assert header[4:6] == b"\x02\x01", file
            off = struct.unpack_from("<Q", header, 32)[0]
            size, num = struct.unpack_from("<HH", header, 54)
            f.seek(off)
            entries = f.read(size * num)
            if not any(struct.unpack_from("<I", entries, size * i)[0] == 3 for i in range(num)):
                continue
        loader = subprocess.run(["/system/bin/linker64", "--list", file], env=g.env,
                                text=True, capture_output=True, timeout=15)
        assert loader.returncode == 0, (file.name, loader.stdout, loader.stderr)
        for lib in re.findall(r"(?m)^\s*lib(?:LLVM|MLIR|clang-cpp|lldb|LTO)\S*\s+=>\s+(\S+)", loader.stdout):
            assert Path(lib).resolve(strict=True).is_relative_to(g.root / "lib"), (file, lib)
        count += 1
    return count


def inventory(g):
    report = json.loads((g.root / "share/llvm/tool-inventory.json").read_text())
    found = sorted(p.name for p in g.bin.iterdir() if p.is_file() or p.is_symlink())
    assert found == report["included_bin_entries"], (found, report["included_bin_entries"])
    for name, state in report["build_bin_entries"].items():
        if state.startswith(("installed", "built;", "relocatable")):
            assert (g.bin / name).is_file() and os.access(g.bin / name, os.X_OK), (state, name)
    assert len(report["targets"]) == len(set(report["targets"])) == 26
    # This is the upstream PISA target-registration contract, not a claim of
    # implementing codegen for a target that only ships as a scaffold at this SHA.
    assert re.search(r"(?m)^\s+pisa\s+-\s+PISA 64-bit", g.stdout("llc", "--version"))
    assert (g.root / "lib/libmlir_vulkan_runtime.so").is_file()
    print(f"  {len(found)} bin entries, 26 LLVM targets, MLIR Vulkan runtime DSO present")
    print(f"  {validate_loader(g, found)} distinct ELF programs resolve their host libraries in the packaged layout")


def multicall(g):
    member = g.file("member.txt", "real-ar-member\n")
    archive = g.tmp / "test.a"
    help = g.stdout("llvm", "--help")
    assert "SUBCOMMANDS:" in help and re.search(r"(?m)^\s+ar\s*$", help), help[:2500]
    g.run("llvm", "ar", "rcs", archive, member)
    assert g.stdout("llvm", "ar", "t", archive).strip() == member.name
    assert g.stdout("llvm-ar", "p", archive, member.name) == "real-ar-member\n"


def clang_frontends(g):
    c = g.file("cir.c", "int answer(int x) { return x + 42; }\n")
    cir = g.stdout("clang", "-fclangir", "-S", "-emit-cir", c, "-o", "-")
    assert "cir.func" in cir and "@answer" in cir, cir[:3000]
    ir = g.stdout("clang", "-fclangir", "-S", "-emit-llvm", c, "-o", "-")
    assert re.search(r"define\b.*@answer\(", ir), ir[:3000]
    objc = g.file("objc.m", "@interface Smoke\n- (int)answer;\n@end\n")
    rewritten = g.stdout("clang", "-rewrite-objc", "-x", "objective-c", objc, "-o", "-")
    assert "struct objc_object" in rewritten or "__rw_objc_super" in rewritten, rewritten[:3000]


def scripting(g):
    out = g.stdout("lldb", "-x", "-b", "-l", "lua", "-o", 'script print(6 * 7)')
    assert re.search(r"(?m)^42\s*$", out), out[:3000]
    out = g.stdout("lldb-python", "-B", "-c", "import lldb; print(lldb.__file__)").strip()
    assert Path(out).resolve(strict=True).is_relative_to(g.root / "lib"), out
    loader = subprocess.run(["/system/bin/linker64", "--list", g.bin / "lldb"], env=g.env,
                            text=True, capture_output=True, timeout=15, check=True)
    assert "libedit.so" in loader.stdout and "liblua5.4.so" in loader.stdout, loader.stdout


def interpreter_ffi(g):
    impl = g.file("ffi.c", "int ffi_smoke6(int a, int b, int c, int d, int e, int f) { return a+b+c+d+e+f; }\n")
    lib = g.tmp / "ffi.so"
    g.run("clang", "-shared", "-fPIC", impl, "-o", lib)
    code = g.file("ffi.ll", """declare i32 @ffi_smoke6(i32,i32,i32,i32,i32,i32)
    define i32 @main() {
      %r = call i32 @ffi_smoke6(i32 2,i32 4,i32 6,i32 8,i32 10,i32 12)
      %bad = icmp ne i32 %r, 42
      %status = zext i1 %bad to i32
      ret i32 %status
    }
    """)
    g.run("lli", "--force-interpreter", f"--dlopen={lib}", code)


def debuginfod(g):
    src = g.file("debug.c", "int main(void) { return 0; }\n")
    elf = g.tmp / "debug-payload"
    g.run("clang", "-g", "-Wl,--build-id=sha1", src, "-o", elf)
    notes = g.stdout("llvm-readelf", "-n", elf)
    buildid = re.search(r"Build ID: ([a-fA-F0-9]+)", notes)[1].lower()
    expected_url = f"/buildid/{buildid}/executable"
    payload, observed = elf.read_bytes(), []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            observed.append(self.path)
            if self.path != expected_url:
                self.send_error(404); return
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        t = Thread(target=server.serve_forever, daemon=True)
        t.start()
        env = {k: v for k, v in g.env.items() if not k.lower().endswith("_proxy")}
        env.update(DEBUGINFOD_URLS=f"http://127.0.0.1:{server.server_port}",
                   DEBUGINFOD_TIMEOUT="5", DEBUGINFOD_CACHE_PATH=str(g.tmp / "cache"))
        try:
            r = subprocess.run([g.bin / "llvm-debuginfod-find", "--executable", "--dump", buildid],
                               cwd=g.tmp, env=env, capture_output=True, timeout=20)
            assert r.returncode == 0 and r.stdout == payload and observed == [expected_url], (r.returncode, r.stderr, observed)
        finally:
            server.shutdown(); t.join(timeout=5)
    # Now use the packaged LLVM server instead of the independent fixture.
    # Both the bind interface and the indexed directory are constrained.
    scan = g.tmp / "scan"
    scan.mkdir()
    (scan / "payload").write_bytes(payload)
    env["DEBUGINFOD_CACHE_PATH"] = str(g.tmp / "cache-native-server")
    p = subprocess.Popen([g.bin / "llvm-debuginfod", "-v", "-c", "3", "-i", "127.0.0.1", "-p", "0", scan],
                         cwd=g.tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    buf, deadline = b"", monotonic() + 25
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ)
            while b"Updated collection\n" not in buf:
                assert sel.select(max(0, deadline - monotonic())), buf[-2500:]
                chunk = os.read(p.stdout.fileno(), 4096)
                assert chunk and monotonic() <= deadline, buf[-2500:]
                buf += chunk
        port = int(re.search(rb"Listening on port (\d+)", buf)[1])
        env["DEBUGINFOD_URLS"] = f"http://127.0.0.1:{port}"
        r = subprocess.run([g.bin / "llvm-debuginfod-find", "--executable", "--dump", buildid],
                           cwd=g.tmp, env=env, capture_output=True, timeout=20)
        assert r.returncode == 0 and r.stdout == payload, (r.returncode, r.stderr, buf[-2400:])
    finally:
        if p.poll() is None:
            p.terminate()
        p.wait(timeout=5)


def fortran(g):
    src = g.file("smoke.f90", """program smoke
  use, intrinsic :: iso_fortran_env, only: int32
  integer(int32) :: n
  n = 6 * 7
  write(*,'(i0)') n
end program
""")
    modules = list((g.root / "lib").rglob("iso_fortran_env.mod"))
    assert modules, "Flang runtime modules missing"
    static = next((g.root / "lib").rglob("libflang_rt.runtime.a"))
    shared = next((g.root / "lib").rglob("libflang_rt.runtime.so"))
    assert static.is_file() and shared.is_file()
    fir = g.tmp / "smoke.fir"
    g.run("flang", "-fc1", "-emit-fir", f"-fintrinsic-modules-path={modules[0].parent}", src, "-o", fir)
    assert "_QQmain" in g.stdout("fir-opt", "--canonicalize", fir)
    out = g.tmp / "flang-smoke"
    shared_trace = g.stdout("flang", src, "-Wl,-t", "-o", out)
    assert any(Path(line).resolve() == shared.resolve() for line in shared_trace.splitlines()), shared_trace
    assert shared.name in g.stdout("llvm-readelf", "-d", out)
    assert execute(g, out).strip() == "42"
    static_out = g.tmp / "flang-static-rt"
    static_trace = g.stdout("flang", "-static-libflangrt", src, "-Wl,-t", "-o", static_out)
    assert any(Path(line.split("(", 1)[0]).resolve() == static.resolve()
               for line in static_trace.splitlines()), static_trace
    assert shared.name not in g.stdout("llvm-readelf", "-d", static_out)
    assert execute(g, static_out).strip() == "42"


def bolt(g):
    p = g.file("profile.c", """#include <stdio.h>
volatile int seed = 6;
__attribute__((noinline)) int twice(int x) { return x * 2; }
__attribute__((destructor, noinline)) static void finish_fixture(void) { puts("done"); }
int main(void) { printf("%d\\n", twice(seed) + 30); return 0; }
""")
    orig, inst, after = (g.tmp / n for n in ("orig", "inst", "optimized"))
    flags = ("-O1", "-fPIE", "-pie", "-Wl,--emit-relocs")
    # Upstream does not instrument BTI ELF files. Scope the compilation mode
    # to this fixture; neither the driver's defaults nor the guard are changed.
    g.run("clang", *flags, "-mbranch-protection=none", p, "-o", orig)
    expect = "42\ndone"
    assert execute(g, orig).strip() == expect
    assert "(FINI_ARRAY)" in g.stdout("llvm-readelf", "-d", orig)
    assert not re.search(r"aarch64 feature:.*\bBTI\b", g.stdout("llvm-readelf", "-n", orig))
    fdata = g.tmp / "profile.fdata"
    g.run("llvm-bolt", orig, "--instrument", f"--instrumentation-file={fdata}",
          f"--instrumentation-binpath={inst}", "-o", inst)
    assert execute(g, inst).strip() == expect and fdata.is_file() and fdata.stat().st_size > 0
    other = g.tmp / "second.fdata"; other.write_bytes(fdata.read_bytes())
    merged = g.tmp / "merged.fdata"
    g.run("merge-fdata", fdata, other, "-o", merged)
    assert merged.is_file() and merged.stat().st_size > 0
    g.run("llvm-bolt", orig, f"--data={merged}", "--reorder-blocks=ext-tsp", "-o", after)
    assert orig.read_bytes() != after.read_bytes() and execute(g, after).strip() == expect
    print("  instrumentation, profile merge, and rewrite preserve stdout and destructor", flush=True)

    bti, rewritten = g.tmp / "bti", g.tmp / "bti-rewritten"
    g.run("clang", *flags, "-mbranch-protection=standard", p, "-o", bti)
    feature = r"aarch64 feature:.*\bBTI\b"
    assert re.search(feature, g.stdout("llvm-readelf", "-n", bti))
    refused = g.run("llvm-bolt", bti, "--instrument", "-o", rewritten, ok=False)
    assert refused.returncode != 0 and b"instrumenting binaries using BTI is not supported" in refused.stderr
    assert not rewritten.exists()
    g.run("llvm-bolt", bti, "-o", rewritten)
    assert re.search(feature, g.stdout("llvm-readelf", "-n", rewritten))
    assert execute(g, rewritten).strip() == expect
    print("  BTI ELF rewrites and runs with BTI preserved; instrumentation is correctly rejected", flush=True)


def spirv_tools(g):
    """llvm-spirv and spirv-cross round-trip, run from the packaged layout.

    llvm-spirv must resolve libLLVM inside the package (same-SONAME trap), and
    both directions of the IR<->SPIR-V translation plus a spirv-cross GLSL
    compilation are exercised. spirv-cross refuses OpenCL Kernel capability by
    design; the reverse leg therefore drives it with a Vulkan shader instead.
    """
    version = g.stdout("llvm-spirv", "--version")
    assert "LLVM version 24.0.0git" in version, version
    loader = g.run("llvm-readelf", "-d", str(g.bin / "llvm-spirv"))
    # llvm-readelf prints dynamic entries as "(NEEDED) Shared library: [name]".
    need = re.findall(rb"\(NEEDED\)\s+Shared library:\s+\[(\S+)\]", loader.stdout)
    assert b"libLLVM.so.24.0git" in need, need
    # Khronos spirv-as/spirv-val live in the host prefix, not the package.
    def host_run(name, *args):
        r = subprocess.run([name, *args], capture_output=True, cwd=g.tmp, env=g.env, timeout=60)
        if r.returncode:
            raise RuntimeError(f"{name} exit {r.returncode}: {r.stderr[-1500:].decode(errors='replace')}")
    # Forward: IR -> SPIR-V on a spir64 module, then Khronus validator passes.
    module = g.tmp / "add1.ll"
    module.write_text('target triple = "spir64-unknown-unknown"\n\n'
                      'define i32 @add1(i32 %a) {\nentry:\n  %r = add i32 %a, 1\n  ret i32 %r\n}\n')
    g.run("llvm-as", str(module), "-o", str(g.tmp / "add1.bc"))
    g.run("llvm-spirv", str(g.tmp / "add1.bc"), "-o", str(g.tmp / "add1.spv"))
    host_run("spirv-val", str(g.tmp / "add1.spv"))
    # Reverse: SPIR-V -> IR, semantic preservation of the add.
    g.run("llvm-spirv", "-r", str(g.tmp / "add1.spv"), "-o", str(g.tmp / "back.bc"))
    back = g.stdout("llvm-dis", str(g.tmp / "back.bc"), "-o", "-")
    assert re.search(r"define spir_func i32 @add1\(i32 %a\)", back) and "add i32 %a, 1" in back, back[:400]
    # spirv-cross: shader semantics (Vulkan vertex) -> GLSL + reflection JSON.
    asm = g.tmp / "vs.spvasm"
    asm.write_text(
        "               OpCapability Shader\n"
        "               OpMemoryModel Logical GLSL450\n"
        "               OpEntryPoint Vertex %main \"main\" %pos\n"
        "               OpDecorate %pos Location 0\n"
        "       %void = OpTypeVoid\n"
        "       %func = OpTypeFunction %void\n"
        "      %float = OpTypeFloat 32\n"
        "    %v4float = OpTypeVector %float 4\n"
        "%ptr_v4float = OpTypePointer Output %v4float\n"
        "         %pos = OpVariable %ptr_v4float Output\n"
        "       %main = OpFunction %void None %func\n"
        "        %top = OpLabel\n"
        "               OpReturn\n"
        "               OpFunctionEnd\n")
    host_run("spirv-as", "--target-env", "vulkan1.0", str(asm), "-o", str(g.tmp / "vs.spv"))
    g.run("spirv-cross", str(g.tmp / "vs.spv"), "--output", str(g.tmp / "vs.glsl"), "--stage", "vert")
    glsl = (g.tmp / "vs.glsl").read_text()
    assert "#version 450" in glsl and "layout(location = 0) out vec4" in glsl, glsl
    reflect = g.stdout("spirv-cross", str(g.tmp / "vs.spv"), "--reflect")
    assert '"name" : "main"' in reflect and '"location" : 0' in reflect, reflect[:400]
    print("  llvm-spirv IR<->SPIR-V round-trip and spirv-cross GLSL/reflection validated", flush=True)


CASES = {
    "inventory": inventory, "multicall": multicall, "clang-frontends": clang_frontends,
    "lldb-scripting": scripting, "interpreter-ffi": interpreter_ffi, "debuginfod": debuginfod,
    "fortran": fortran, "bolt": bolt, "spirv-tools": spirv_tools,
}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("prefix", type=Path)
    p.add_argument("--tmp", type=Path, required=True)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--case", choices=tuple(CASES), action="append")
    a = p.parse_args()
    root, source = a.prefix.resolve(strict=True), a.source.resolve(strict=True)
    selected = a.case or list(CASES)
    failures = []
    for name in selected:
        with TemporaryDirectory(prefix="llvm-tools-gate-", dir=a.tmp) as d:
            try:
                CASES[name](Gate(root, Path(d), source))
                print(f"PASS {name}", flush=True)
            except (AssertionError, OSError, RuntimeError, StopIteration, subprocess.SubprocessError, TypeError) as e:
                failures.append(name)
                print(f"FAIL {name}: {type(e).__name__}: {e}", flush=True)
    print(f"{len(selected) - len(failures)} passed; {len(failures)} failed: {', '.join(failures)}")
    raise SystemExit(bool(failures))


if __name__ == "__main__":
    main()
