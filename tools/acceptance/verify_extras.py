#!/usr/bin/env python3
"""Verify the newly enabled SDK, Python and MLIR execution paths."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory

from verify_expanded import Gate
from extras_payload import CLC_TARGETS


def checked(cmd, g, *, data=b"", env=None, timeout=60):
    r = subprocess.run(list(map(str, cmd)), input=data, capture_output=True, cwd=g.tmp,
                       env=g.env if env is None else env, timeout=timeout)
    if r.returncode:
        msg = (r.stdout + r.stderr).decode(errors="replace")
        raise RuntimeError(f"{cmd[0]} failed ({r.returncode}): {msg[-4300:]}")
    return r.stdout


def z3(g):
    assert "Z3 version 5.5.0" in g.stdout("z3", "--version")
    formula = "(declare-const x Int)\n(assert (= (+ x 1) 43))\n(check-sat)\n(push)\n(assert (< x 0))\n(check-sat)\n"
    assert g.stdout("z3", "-in", data=formula).splitlines() == ["sat", "unsat"]
    provider = checked(["/system/bin/linker64", "--list", g.bin / "clang"], g).decode()
    [p] = re.findall(r"(?m)^\s*libz3\.so\s+=>\s+(\S+)", provider)
    assert Path(p).resolve(strict=True) == (g.root / "lib/libz3.so").resolve(strict=True), provider
    opts = ("-cc1", "-analyze", "-analyzer-checker=core,debug.ExprInspection", "-verify")
    tests = g.source / "clang/test/Analysis/z3"
    g.run("clang", *opts, "-analyzer-constraints=unsupported-z3", tests / "z3-logicalexpr-eval.c")
    g.run("clang", *opts, "-analyzer-constraints=unsupported-z3", tests / "z3-unarysymexpr.c")
    g.run("clang", *opts, "-analyzer-config", "crosscheck-with-z3=true", tests / "z3-unarysymexpr.c")

    system = shlex.split(g.stdout("llvm-config", "--link-static", "--system-libs", "support"))
    libs = shlex.split(g.stdout("llvm-config", "--link-static", "--libfiles", "support"))
    assert str(g.root / "lib/libz3.so") in system, system
    assert libs and all(Path(x).resolve(strict=True).is_relative_to(g.root / "lib") for x in libs), libs
    exports = (g.root / "lib/cmake/llvm/LLVMExports.cmake").read_text()
    assert "${_IMPORT_PREFIX}/lib/libz3.so" in exports
    cxx = g.file("smt.cpp", '''#include "llvm/Config/llvm-config.h"
#include "llvm/Support/SMTAPI.h"
#include <cstdio>
#if !LLVM_WITH_Z3
#error LLVM_WITH_Z3 is not enabled in the SDK headers
#endif
int main() {
  auto solver = llvm::CreateZ3Solver();
  solver->addConstraint(solver->mkBoolean(true));
  if (solver->check() != true) return 1;
  solver->addConstraint(solver->mkBoolean(false));
  if (solver->check() != false) return 2;
  std::puts("SDK_Z3_SAT_UNSAT_OK");
}
''')
    exe = g.tmp / "smt-sdk"
    g.run("clang++", "-std=c++17", "-I" + str(g.root / "include"), cxx, *libs, *system,
          "-Wl,-rpath," + str(g.root / "lib"), "-o", exe)
    assert checked([exe], g).strip() == b"SDK_Z3_SAT_UNSAT_OK"
    print("PASS Z3 CLI, analyzer direct solver + refutation, and relocated static SDK", flush=True)


def python_bindings(g):
    script = g.file("check_bindings.py", '''import ctypes
from pathlib import Path
import sys, sysconfig
from mlir import ir, passmanager, execution_engine
from mlir._mlir_libs import _mlir
root = Path(sys.argv[1]).resolve()
assert Path(_mlir.__file__).resolve().is_relative_to(root)
assert Path(_mlir.__file__).name == "_mlir.abi3.so"
assert (Path(_mlir.__file__).parent / "_mlir" / "ir.pyi").is_file()
with ir.Context():
    m = ir.Module.parse("""module {
      func.func @multiply(%a: i32, %b: i32) -> i32 attributes {llvm.emit_c_interface} {
        %c = arith.muli %a, %b : i32
        return %c : i32
      }
    }""")
    passmanager.PassManager.parse("builtin.module(convert-func-to-llvm,convert-arith-to-llvm,reconcile-unrealized-casts)").run(m.operation)
    assert "llvm.func @multiply" in str(m)
    e = execution_engine.ExecutionEngine(m)
    a, b, result = (ctypes.c_int32(n) for n in (6, 7, 0))
    e.invoke("multiply", ctypes.byref(a), ctypes.byref(b), ctypes.byref(result))
    assert result.value == 42, result.value
print("MLIR_PYTHON_ABI3_JIT_42")

# NumPy is supplied by the host. Its C++ SONAME can be needed even when that
# particular NumPy build omitted RUNPATH. Load the exact Termux provider only
# in this NumPy fixture, never in the core MLIR import or user environment.
ctypes.CDLL(str(Path(sysconfig.get_config_var("LIBDIR")) / "libc++_shared.so"), mode=ctypes.RTLD_GLOBAL)
import numpy as np, ml_dtypes
from mlir.runtime import get_ranked_memref_descriptor
assert Path(ml_dtypes.__file__).resolve().is_relative_to(root)
x = np.array([1.25, 2.5], dtype=ml_dtypes.bfloat16)
desc = get_ranked_memref_descriptor(x)
assert x.tolist() == [1.25, 2.5] and list(desc.shape) == [2]
print("MLIR_NUMPY_BFLOAT16", np.__version__, ml_dtypes.__version__)
''')
    env = g.env | {"PYTHONPATH": str(g.root / "lib/python3.14/site-packages"), "PYTHONNOUSERSITE": "1"}
    env.pop("PYTHONHOME", None)
    result = checked([g.host / "bin/python3", "-B", script, g.root], g, env=env)
    assert b"MLIR_PYTHON_ABI3_JIT_42" in result and b"MLIR_NUMPY_BFLOAT16" in result, result
    print(result.decode().strip(), flush=True)


def runners(g, cpu_dso=None, only_vulkan=False):
    tests = g.source / "mlir/test/Integration/GPU"
    for name, fixture, option, runtime, args in [
        ("Vulkan", tests / "Vulkan/addf.mlir", "-test-vulkan-runner-pipeline", g.root / "lib/libmlir_vulkan_runtime.so", ()),
        ("SPIR-V CPU", tests / "SPIRV/simple_add.mlir", "-test-spirv-cpu-runner-pipeline",
         cpu_dso or g.root / "lib/libmlir_spirv_cpu_runtime.so", ("--link-nested-modules",)),
    ]:
        if only_vulkan and name != "Vulkan":
            continue
        assert runtime.is_file(), runtime
        data = g.run("mlir-opt", fixture, option).stdout
        out = g.run("mlir-runner", "-", "-e", "main", "--entry-point-result=void",
                    f"--shared-libs={runtime},{g.root}/lib/libmlir_runner_utils.so", *args, data=data).stdout
        g.run("FileCheck", fixture, data=out)
        print(f"PASS {name}: executed upstream numerical fixture and matched its output", flush=True)


def device_builtins(g, base):
    for triple in CLC_TARGETS:
        d = base / triple
        archive = d / "libclc.a"
        names = g.stdout("llvm-ar", "t", archive).splitlines()
        assert names and any("sqrt" in n for n in names), (triple, names[:10])
        if triple.endswith("-unknown-unknown"):
            f = d / "libclc.spv"
            checked([g.host / "bin/spirv-val", "--target-env", "spv1.4", f], g)
        else:
            f = d / "libclc.bc"
            g.run("opt", "-passes=verify", "-disable-output", f)
            out = g.stdout("llvm-dis", f, "-o", "-")
            expected = "amdgpu-amd-amdhsa-llvm" if triple == "amdgcn-amd-amdhsa-llvm" else triple
            assert re.search(r'(?m)^target triple = "' + re.escape(expected) + r'"$', out), out[:550]
            assert re.search(r"(?m)^define\b[^\n]*sqrt", out), f
        print(f"PASS libclc {triple}: {f.name} format validated, archive has OpenCL builtins", flush=True)
    t = "nvptx64-nvidia-cuda"
    libclc = base / t / "libclc.bc"
    src = "__kernel void run(__global float *x) { *x = sin(*x); }\n"
    opts = ("-cc1", "-triple", t, "-cl-std=CL3.0", "-x", "cl", "-finclude-default-header", "-emit-llvm", "-o", "-")
    before = g.stdout("clang", *opts, "-", data=src)
    after = g.stdout("clang", *opts, "-mlink-builtin-bitcode", libclc, "-", data=src)
    assert "declare float @_Z3sinf(" in before and "declare float @_Z3sinf(" not in after
    assert "_Z3sinf.exit" in after, after[:3000]
    print("PASS OpenCL device link: libclc resolved sin from a real NVPTX kernel", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefix", type=Path)
    parser.add_argument("--tmp", required=True, type=Path)
    parser.add_argument("--host-prefix", required=True, type=Path)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--case", choices=("all", "z3", "python", "runners", "libclc"), default="all")
    parser.add_argument("--cpu-dso", type=Path)
    parser.add_argument("--only-vulkan", action="store_true")
    parser.add_argument("--libclc-dir", type=Path)
    a = parser.parse_args()
    root = a.prefix.resolve(strict=True)
    with TemporaryDirectory(dir=a.tmp, prefix="tooling-extras-check-") as raw:
        g = Gate(root, Path(raw), a.source.resolve(strict=True))
        g.host = a.host_prefix.resolve(strict=True)
        if a.case in ("all", "z3"):
            z3(g)
        if a.case in ("all", "python"):
            python_bindings(g)
        if a.case in ("all", "runners"):
            runners(g, a.cpu_dso, a.only_vulkan)
        if a.case in ("all", "libclc"):
            if a.libclc_dir is None:
                inventory = json.loads((root / "share/llvm/tool-inventory.json").read_text())
                assert len(inventory["extras"]["device_builtins"]) == 2 * len(CLC_TARGETS)
            device_builtins(g, a.libclc_dir or root / "lib/clang/24/lib")


if __name__ == "__main__":
    main()
