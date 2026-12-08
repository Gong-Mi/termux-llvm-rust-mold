#!/usr/bin/env python3
"""Stage verified extras and make Z3's SDK dependency prefix-relative."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory

from assemble_candidate import checked, runpath

SYSTEM_LINE = '      OS << (LinkMode == LinkModeStatic ? LLVM_SYSTEM_LIBS : "") << \'\\n\';'
RELOCATABLE_LINE = r'''      if (LinkMode == LinkModeStatic) {
        SmallVector<StringRef, 16> Libraries;
        StringRef(LLVM_SYSTEM_LIBS).split(Libraries, ' ', -1, false);
        interleave(Libraries, OS, [&](StringRef Library) {
          // Our distribution ships libz3.so with the LLVM SDK.
          if (sys::path::is_absolute(Library) &&
              sys::path::filename(Library) == "libz3.so") {
            SmallString<128> Z3(ActiveLibDir);
            sys::path::append(Z3, "libz3.so");
            MaybePrintQuoted(Z3);
          } else {
            OS << Library;
          }
        }, " ");
      }
      OS << '\n';'''
CLC_TARGETS = (
    "amdgcn-amd-amdhsa-llvm", "nvptx64-nvidia-cuda", "spirv32-unknown-unknown",
    "spirv64-unknown-unknown", "spirv32-unknown-vulkan", "spirv64-unknown-vulkan",
)


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def relocate_llvm_config(dest, build, source, w, env):
    # Reuse the exact replayed recipe and archives. The only source difference
    # is the installed-prefix spelling of the co-packaged system library.
    original = source / "llvm/tools/llvm-config/llvm-config.cpp"
    text = original.read_text()
    if text.count(SYSTEM_LINE) != 1:
        raise RuntimeError("llvm-config change no longer applies to pinned revision")
    text = text.replace(SYSTEM_LINE, RELOCATABLE_LINE)
    commands = checked(["ninja", "-C", build, "-t", "commands", "bin/llvm-config"], env).splitlines()
    [compile_cmd] = [shlex.split(l) for l in commands if l.endswith(" -c " + str(original))]
    [link_cmd] = [shlex.split(l) for l in commands if " -o bin/llvm-config " in l]
    assert link_cmd[:2] == [":", "&&"] and link_cmd[-2:] == ["&&", ":"], link_cmd[:8]
    link_cmd = link_cmd[2:-2]
    oldobj = compile_cmd[compile_cmd.index("-o") + 1]
    assert link_cmd.count(oldobj) == 1 and compile_cmd[-1] == str(original)
    assert link_cmd[link_cmd.index("-o") + 1] == "bin/llvm-config"
    scratch = Path(env["TMPDIR"])
    with TemporaryDirectory(prefix="llvm-config-z3-", dir=scratch) as raw:
        d = Path(raw)
        src, obj, binary = d / "llvm-config.cpp", d / "llvm-config.o", d / "llvm-config"
        src.write_text(text)
        compile_cmd[-1] = str(src)
        for option, target in {"-MT": obj, "-MF": obj.with_suffix(".d"), "-o": obj}.items():
            compile_cmd[compile_cmd.index(option) + 1] = str(target)
        link_cmd[link_cmd.index(oldobj)] = str(obj)
        link_cmd[link_cmd.index("-o") + 1] = str(binary)
        link_cmd = [f"--dependency-file={d}/link.d" if arg.startswith("--dependency-file=") else arg for arg in link_cmd]
        subprocess.run(compile_cmd, cwd=build, env=env, check=True, timeout=150)
        subprocess.run(link_cmd, cwd=build, env=env, check=True, timeout=120)
        shutil.copy2(binary, dest / "bin/llvm-config")
    (w / "llvm-config-relocated.cpp").write_text(text)


def install_device_libs(dst, source):
    base = source / "share/clc"
    if not base.is_dir():
        return []
    installed = []
    for triple in CLC_TARGETS:
        in_dir = base / triple
        paths = sorted(p for p in in_dir.rglob("libclc.*") if p.is_file() and p.suffix in {".a", ".bc", ".spv"})
        for f in paths:
            out = dst / "lib/clang/24/lib" / f.relative_to(base)
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.exists():
                raise RuntimeError(f"collision with existing device library: {out}")
            shutil.copy2(f, out)
            installed.append(str(out.relative_to(dst)))
    return installed


def stage_extras(dst, w, host, build, env):
    dep = w / "deps"
    z = dep / "z3-root" / host.relative_to("/")
    py = dst / "python_packages/mlir_core/mlir"
    py_site = dst / "lib/python3.14/site-packages"
    for rel in ("bin/z3", "lib/libz3.so", "share/doc/z3/copyright"):
        src = z / rel
        if not src.is_file() or (dst / rel).exists():
            raise RuntimeError(f"missing or colliding Z3 payload: {rel}")
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst / rel)
    for src in sorted((z / "include").glob("z3*.h")):
        assert not (dst / "include" / src.name).exists(), src.name
        shutil.copy2(src, dst / "include" / src.name)
    shutil.copytree(z / "lib/cmake/z3", dst / "lib/cmake/z3")
    cmake_refs = []
    for path in (dst / "lib/cmake").rglob("*.cmake"):
        text = path.read_text()
        old = str(z / "lib/libz3.so")
        if old in text:
            assert text.count(old) == 1 and "${_IMPORT_PREFIX}" in text, path
            path.write_text(text.replace(old, "${_IMPORT_PREFIX}/lib/libz3.so"))
            cmake_refs.append(str(path.relative_to(dst)))
    assert cmake_refs == ["lib/cmake/llvm/LLVMExports.cmake"], cmake_refs
    relocate_llvm_config(dst, build, Path.home() / "llvm-src-main", w, env)

    py_site.mkdir(parents=True, exist_ok=True)
    assert (py / "ir.py").is_file() and (py / "_mlir_libs").is_dir()
    (py_site / "mlir").symlink_to(os.path.relpath(py, py_site), target_is_directory=True)
    shutil.copytree(dep / "pytypes/ml_dtypes", py_site / "ml_dtypes")
    libraries = sorted((py / "_mlir_libs").glob("*.so*"))
    assert any(f.name == "_mlir.abi3.so" for f in libraries), [f.name for f in libraries]
    for f in libraries:
        to_lib = os.path.relpath(dst / "lib", f.parent)
        runpath([f], f"$ORIGIN:$ORIGIN/{to_lib}:{host}/lib", host, env)
    runpath((py_site / "ml_dtypes").glob("*.so"), f"$ORIGIN:{host}/lib", host, env)
    third = dst / "share/llvm/third-party"
    for sub, license_file in (
        ("nanobind", dep / "pybuild/nanobind-2.13.0.dist-info/licenses/LICENSE"),
        ("ml_dtypes", dep / "mld-source/LICENSE"),
        ("ml_dtypes", dep / "mld-source/LICENSE.eigen"),
    ):
        d = third / sub
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(license_file, d / license_file.name)
    clc = install_device_libs(dst, w / "device-libs")
    if clc:
        d = third / "libclc"
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path.home() / "llvm-src-main/libclc/LICENSE.TXT", d / "LICENSE.TXT")
    return {
        "z3": {"version": "5.5.0", "deb_sha256": digest(dep / "z3_5.5.0_aarch64.deb"), "relocatable_sdk_exports": cmake_refs},
        "mlir_python": {"api": "abi3", "nanobind_version": "2.13.0", "ml_dtypes_version": "0.5.4", "numpy": "provided by the Termux Python environment"},
        "mlir_spirv_cpu_runner": "lib/libmlir_spirv_cpu_runtime.so",
        "device_builtins": clc,
    }
