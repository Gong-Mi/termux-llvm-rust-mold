#!/usr/bin/env python3
"""Exercise restored target backends, MLIR/Polly, and the formerly uninstalled tools."""
import argparse
import json
import os
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory

MLIR_TOOLS = (
    "mlir-irdl-to-cpp", "mlir-linalg-ods-yaml-gen", "mlir-lsp-server", "mlir-opt",
    "mlir-pdll", "mlir-pdll-lsp-server", "mlir-query", "mlir-reduce", "mlir-rewrite",
    "mlir-runner", "mlir-src-sharder", "mlir-tblgen", "mlir-translate", "tblgen-lsp-server",
    "tblgen-to-irdl",
)
BACKENDS = (("csky", 252, b"\x03\x6c"), ("m68k", 4, b"\x4e\x71"), ("xtensa", 94, b"\xf0\x20\x00"))


class Gate:
    def __init__(self, root, tmp, source):
        self.root = root
        self.bin = root / "bin"
        self.tmp = tmp
        self.source = source
        banned = {"LD_LIBRARY_PATH", "LD_PRELOAD", "CPATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH", "LIBRARY_PATH"}
        self.env = {k: v for k, v in os.environ.items() if k not in banned}
        self.env.update(PATH=str(self.bin) + os.pathsep + self.env["PATH"], TMPDIR=str(tmp), PYTHONDONTWRITEBYTECODE="1")

    def run(self, name, *args, data=b"", ok=True):
        if isinstance(data, str):
            data = data.encode()
        cmd = [str(self.bin / name), *(str(a) for a in args)]
        r = subprocess.run(cmd, input=data, capture_output=True, cwd=self.tmp, env=self.env, timeout=60)
        if ok and r.returncode:
            raise RuntimeError(f"{cmd!r}: exit {r.returncode}\n{r.stdout[-6000:].decode(errors='replace')}\n{r.stderr[-6000:].decode(errors='replace')}")
        return r

    def stdout(self, name, *args, data=b""):
        return self.run(name, *args, data=data).stdout.decode()

    def file(self, name, data):
        p = self.tmp / name
        p.write_text(data)
        return p


def backends(g, missing=False):
    asm = "nop\n"
    ir = "define i32 @answer() { ret i32 42 }\n"
    for triple, machine, expected in BACKENDS:
        obj = g.tmp / f"{triple}.o"
        args = (f"-triple={triple}", "-filetype=obj", "-o", obj)
        r = g.run("llvm-mc", *args, data=asm, ok=not missing)
        if missing:
            assert r.returncode != 0 and b"unable to get target" in r.stderr and not obj.exists(), (triple, r)
            print(f"RED {triple}: exact assembly rejected as an unregistered target", flush=True)
            continue
        elf = obj.read_bytes()
        assert elf[:4] == b"\x7fELF" and elf[4] == 1 and elf[5] in (1, 2)
        assert struct.unpack_from("<H" if elf[5] == 1 else ">H", elf, 18)[0] == machine
        text = g.tmp / f"{triple}.text"
        g.run("llvm-objcopy", "-O", "binary", "--only-section=.text", obj, text)
        assert text.read_bytes() == expected, (triple, text.read_bytes().hex())
        assert re.search(r"\bnop\s*$", g.stdout("llvm-objdump", "-d", obj), re.M)
        assert "answer:" in g.stdout("llc", f"-mtriple={triple}", "-o", "-", data=ir)
        print(f"PASS {triple}: assemble ELF e_machine={machine}, .text={expected.hex(' ')}, disassemble, lower IR", flush=True)
    r = g.run("llc", "-mtriple=arc", "-o", "-", data=ir, ok=not missing)
    if missing:
        assert r.returncode != 0 and b"unable to get target" in r.stderr, r.stderr
        print("RED arc: codegen rejected as an unregistered target", flush=True)
        return
    assert re.search(rb"\bmov\s+%r0, 42\b", r.stdout) and b"j_s\t[%blink]" in r.stdout, r.stdout
    assert g.stdout("llvm-mc", "-triple=arc", "-disassemble", data="0xe0 0x78\n").strip() == "nop_s"
    r = g.run("llvm-mc", "-triple=arc", "-show-encoding", data=asm, ok=False)
    assert r.returncode and b"does not support assembly parsing" in r.stderr, r.stderr
    print("PASS arc: lower IR and decode nop_s (no assembly parser, as in old package)", flush=True)


def recovered_tools(g):
    a = g.file("before.c", "int f(void) { return 1; }\n")
    b = g.file("after.c", "int f(void) { return 42; }\n")
    diff = g.stdout("clang-diff", a, b, "--", "-x", "c")
    assert "Update" in diff and "IntegerLiteral" in diff and "42" in diff, diff
    g.file("answer.h", "inline int expansion_smoke_answer() { return 42; }\n")
    tu = g.file("index.cpp", '#include "answer.h"\nint main() { return expansion_smoke_answer() != 42; }\n')
    ccdb = g.file("compile_commands.json", json.dumps([{
        "file": str(tu), "directory": str(g.tmp), "arguments": [str(g.bin / "clang++"), "-c", str(tu)],
    }]))
    index = g.stdout("clangd-indexer", "--executor=all-TUs", "--format=yaml", ccdb)
    assert re.search(r"Name:\s+expansion_smoke_answer\b", index), index[:4000]
    code = g.file("debug.c", "int f(int x) { volatile int n = x + 3; return n; }\n")
    obj = g.tmp / "debug.o"
    g.run("clang", "-g", "-O0", "-c", code, "-o", obj)
    report = g.stdout("llvm-locstats", obj)
    assert "Debug Location Statistics" in report and re.search(r"PC ranges covered:\s+100%", report), report
    print("PASS clang-diff AST change, clangd-indexer named header symbol, llvm-locstats DWARF coverage", flush=True)


def lsp(g, name):
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"processId": None, "rootUri": g.tmp.as_uri(), "capabilities": {}}},
        {"jsonrpc": "2.0", "method": "initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "shutdown"},
        {"jsonrpc": "2.0", "method": "exit"},
    ]
    def framed(request):
        body = json.dumps(request).encode()
        return b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
    output = g.run(name, data=b"".join(framed(m) for m in messages)).stdout
    responses = {}
    while output:
        header, output = output.split(b"\r\n\r\n", 1)
        size = int(re.search(rb"Content-Length:\s*(\d+)", header, re.I)[1])
        reply = json.loads(output[:size])
        output = output[size:]
        if "id" in reply:
            responses[reply["id"]] = reply
    assert "capabilities" in responses[1]["result"] and "result" in responses[2], responses


def mlir(g):
    roster = set(MLIR_TOOLS)
    found = {p.name for p in g.bin.iterdir() if p.name.startswith("mlir-") or p.name in ("tblgen-lsp-server", "tblgen-to-irdl")}
    assert roster <= found, sorted(roster - found)
    for rel in ("lib/libMLIR.so", "lib/cmake/mlir/MLIRConfig.cmake", "include/mlir/IR/MLIRContext.h"):
        assert (g.root / rel).is_file(), rel
    loader = subprocess.run(["/system/bin/linker64", "--list", g.bin / "mlir-opt"],
                            env=g.env, text=True, capture_output=True, timeout=15, check=True)
    for soname in ("libMLIR.so", "libLLVM.so"):
        paths = re.findall(rf"{re.escape(soname)}\S*\s+=>\s+(\S+)", loader.stdout)
        assert len(paths) == 1 and Path(paths[0]).resolve(strict=True).is_relative_to(g.root / "lib"), loader.stdout
    main = g.file("main.mlir", "module { func.func @main() -> i32 {\n"
                  "  %a = arith.constant 6 : i32\n  %b = arith.constant 7 : i32\n"
                  "  %c = arith.muli %a, %b : i32\n  return %c : i32\n} }\n")
    lower = g.tmp / "lowered.mlir"
    g.run("mlir-opt", main, "--canonicalize", "--convert-arith-to-llvm", "--convert-func-to-llvm", "-o", lower)
    assert "llvm.func @main" in lower.read_text() and "llvm.mlir.constant(42" in lower.read_text()
    ir = g.stdout("mlir-translate", "--mlir-to-llvmir", lower)
    assert re.search(r"define i32 @main\(\).*?ret i32 42", ir, re.S), ir
    assert g.stdout("mlir-runner", lower, "-e", "main", "--entry-point-result=i32").strip() == "42"
    # Drive the packaged C runner DSO through JIT symbol resolution, not just dlopen.
    align = g.file("align.mlir", """llvm.func @mlirAlignedAlloc(i64, i64) -> !llvm.ptr
llvm.func @mlirAlignedFree(!llvm.ptr)
llvm.func @aligned() -> i32 {
  %alignment = llvm.mlir.constant(64 : i64) : i64
  %size = llvm.mlir.constant(128 : i64) : i64
  %zero = llvm.mlir.constant(0 : i64) : i64
  %mask = llvm.mlir.constant(63 : i64) : i64
  %ptr = llvm.call @mlirAlignedAlloc(%alignment, %size) : (i64, i64) -> !llvm.ptr
  %addr = llvm.ptrtoint %ptr : !llvm.ptr to i64
  %nonzero = llvm.icmp "ne" %addr, %zero : i64
  %remainder = llvm.and %addr, %mask : i64
  %is_aligned = llvm.icmp "eq" %remainder, %zero : i64
  %ok = llvm.and %nonzero, %is_aligned : i1
  llvm.call @mlirAlignedFree(%ptr) : (!llvm.ptr) -> ()
  %result = llvm.zext %ok : i1 to i32
  llvm.return %result : i32
}
""")
    runner_utils = g.root / "lib/libmlir_c_runner_utils.so"
    assert runner_utils.is_file(), runner_utils
    actual = g.stdout("mlir-runner", align, "-e", "aligned", "--entry-point-result=i32", f"--shared-libs={runner_utils}")
    assert actual.strip() == "1", actual
    pdl_source = (g.source / "mlir/test/Dialect/Transform/test-pdl-extension.mlir").read_text()
    pdl_fixture = g.file("pattern.mlir", pdl_source.split("// -----", 1)[0])
    g.run("mlir-opt", pdl_fixture, "--transform-interpreter", "--allow-unregistered-dialect", "--verify-diagnostics")
    print("PASS MLIR optimize/lower, LLVM IR translation, native JIT (42) and PDL pattern matching", flush=True)

    query = g.stdout("mlir-query", main, "-c", "m isConstantOp()")
    assert query.count('"root" binds here') == 2, query
    rewrite_input = '%v = "test.concat"() {axis = 0 : i64} : () -> i32\n'
    rewritten = g.stdout("mlir-rewrite", "--simple-rename", "--simple-rename-op-name=test.concat",
                         "--simple-rename-match=axis", "--simple-rename-replace=bxis", data=rewrite_input)
    assert 'bxis = 0 : i64' in rewritten and ' axis = ' not in rewritten, rewritten
    tester = g.file("interesting", '#!/system/bin/sh\nif /system/bin/grep -q "func.func @kept" "$1"; then exit 1; fi\nexit 0\n')
    tester.chmod(0o700)
    ta = g.file("reduction.mlir", "module { func.func @kept(%x : i32, %y : i32) -> i32 {\n"
                "  %a = arith.addi %x, %y : i32\n  %b = arith.addi %x, %y : i32\n"
                "  %c = arith.addi %a, %b : i32\n  return %c : i32\n} }\n")
    reduced = g.stdout("mlir-reduce", ta, f"--opt-reduction-pass=opt-pass=cse test={tester}")
    assert "func.func @kept" in reduced and reduced.count("arith.addi") == 2, reduced
    print("PASS MLIR query, textual rewrite and interestingness-preserving reduction", flush=True)

    td = g.file("Smoke.td", 'include "mlir/IR/OpBase.td"\n'
                'def Smoke_Dialect : Dialect { let name = "smoke"; let cppNamespace = "::smoke"; }\n'
                'def Smoke_PingOp : Op<Smoke_Dialect, "ping">;\n')
    include = f"-I{g.root}/include"
    assert re.search(r"class PingOp\b", g.stdout("mlir-tblgen", "-gen-op-decls", include, td))
    irdl = g.stdout("tblgen-to-irdl", "--gen-dialect-irdl-defs", "--dialect=smoke", include, td)
    assert "irdl.dialect @smoke" in irdl and "irdl.operation @ping" in irdl, irdl
    cpp = g.stdout("mlir-irdl-to-cpp", data=irdl)
    assert "class PingOp" in cpp and "namespace smoke" in cpp, cpp[:2000]
    pdll = g.stdout("mlir-pdll", "-x", "cpp", include, data="Pattern => erase op<test.op>;\n")
    assert "PDLPatternModule" in pdll and '"test.op"' in pdll, pdll[:2000]
    shard = g.stdout("mlir-src-sharder", "-op-shard-index=2", data="int smoke = 42;\n")
    assert shard == "#define GET_OP_DEFS_2\nint smoke = 42;\n", shard
    yaml = g.source / "mlir/include/mlir/Dialect/Linalg/IR/LinalgNamedStructuredOps.yaml"
    ods = g.tmp / "generated.td"
    impl = g.tmp / "generated.cpp.inc"
    g.run("mlir-linalg-ods-yaml-gen", yaml, f"-o-ods-decl={ods}", f"-o-impl={impl}")
    assert re.search(r"\bdef FillOp\b", ods.read_text()) and "FillOp::" in impl.read_text()
    print("PASS MLIR TableGen, IRDL both directions, PDLL, source sharder and Linalg ODS generator", flush=True)
    for name in ("mlir-lsp-server", "mlir-pdll-lsp-server", "tblgen-lsp-server"):
        lsp(g, name)
    print(f"PASS all {len(MLIR_TOOLS)} old-package MLIR tools, including three LSP handshakes", flush=True)


def polly(g, plugin_host):
    for n in ("LLVMPolly.so", "libPolly.a", "libPollyISL.a"):
        assert (g.root / "lib" / n).is_file(), n
    fixture = g.source / "polly/test/ScopDetect/detect-full-functions.ll"
    args = ("-passes=polly-custom<detect>", "-plugin-arg=Polly,-polly-print-detect",
            "-plugin-arg=Polly,-polly-process-unprofitable=false", "-plugin-arg=Polly,-polly-detect-full-functions",
            "-disable-output", fixture)
    r = g.run("opt", *args)
    assert b"Detected Scops in Function foo" in r.stdout + r.stderr, r
    codegen = g.source / "polly/test/CodeGen/whole-scop-non-affine-subregion.ll"
    transformed = g.stdout("opt", "-passes=polly<no-default-opts>",
                           "-plugin-arg=Polly,-polly-process-unprofitable", "-S", codegen)
    assert re.search(r"^polly\.start:", transformed, re.M), transformed
    g.run("opt", "-passes=verify", "-disable-output", data=transformed)
    print("PASS built-in Polly: detected SCoP and generated verifier-clean optimized IR", flush=True)
    if plugin_host is not None:
        # A same-source opt that lacks built-in Polly checks the module path
        # independently; the new opt already registers Polly under its name.
        h = Gate(plugin_host.resolve(strict=True), g.tmp, g.source)
        rev = "f119696045a45cd91fe68b0b659928f1879e21e0"
        assert rev in g.stdout("clang", "--version") and rev in h.stdout("clang", "--version")
        r = h.run("opt", "-passes=polly", "-disable-output", fixture, ok=False)
        assert r.returncode != 0 and b"unknown pass name" in r.stderr, r
        r = h.run("opt", f"-load-pass-plugin={g.root}/lib/LLVMPolly.so", *args)
        assert b"Detected Scops in Function foo" in r.stdout + r.stderr, r
        print("PASS LLVMPolly.so loaded by a same-revision opt without built-in Polly", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("prefix", type=Path)
    p.add_argument("--tmp", type=Path, required=True)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--plugin-host", type=Path, help="same-revision opt prefix without built-in Polly")
    p.add_argument("--layer", choices=("all", "backends", "missing-backends", "tools", "mlir", "polly"), default="all")
    a = p.parse_args()
    with TemporaryDirectory(prefix="full-gate-", dir=a.tmp) as tmp:
        g = Gate(a.prefix.resolve(strict=True), Path(tmp), a.source.resolve(strict=True))
        if a.layer in {"all", "backends", "missing-backends"}:
            backends(g, a.layer == "missing-backends")
        if a.layer in {"all", "tools"}:
            recovered_tools(g)
        if a.layer in {"all", "mlir"}:
            mlir(g)
        if a.layer in {"all", "polly"}:
            polly(g, a.plugin_host)


if __name__ == "__main__":
    main()
