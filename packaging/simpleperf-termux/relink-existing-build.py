#!/usr/bin/env python3
"""Compile a patched simpleperf main.cpp and relink against an existing CMake build.

The source/build trees are read-only. All object, depfile, link-depfile and ELF
outputs are redirected into output_dir. Uses the compiler/linker argv generated
by `ninja -t commands simpleperf`; it never invokes a Ninja build.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shlex
import shutil
import subprocess


def snapshot(root: Path) -> dict[str, tuple[int, int, int, int, int]]:
    result = {}
    for base, dirs, files in os.walk(root):
        dirs.sort()
        files.sort()
        for name in files:
            path = Path(base) / name
            st = path.stat(follow_symlinks=False)
            result[str(path.relative_to(root))] = (
                st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode
            )
    return result


def generated_commands(build_dir: Path) -> list[str]:
    result = subprocess.run(
        ["ninja", "-C", str(build_dir), "-t", "commands", "simpleperf"],
        check=True, text=True, stdout=subprocess.PIPE,
    )
    return result.stdout.splitlines()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--patched-main", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    source_root = args.source_root.resolve(strict=True)
    build_dir = args.build_dir.resolve(strict=True)
    patched_main = args.patched_main.resolve(strict=True)
    output_dir = args.output_dir.resolve()
    if output_dir.is_relative_to(source_root) or output_dir.is_relative_to(build_dir):
        parser.error("output-dir must be outside the source and original build trees")
    output_dir.mkdir(parents=True, exist_ok=False)
    obj_dir = output_dir / "obj"
    obj_dir.mkdir(parents=True, exist_ok=True)
    main_obj = obj_dir / "main.cpp.o"
    main_dep = obj_dir / "main.cpp.o.d"
    link_dep = obj_dir / "simpleperf.link.d"
    binary = output_dir / "simpleperf"
    original_main = source_root / "simpleperf/main.cpp"

    commands = generated_commands(build_dir)
    compile_line = next(
        line for line in commands
        if " -c " in line and str(original_main) in line and "main.cpp.o" in line
    )
    link_line = next(
        line for line in commands
        if "-o simpleperf" in line and "liblibsimpleperf.a" in line
    )

    compile_argv = shlex.split(compile_line)
    compile_result = []
    i = 0
    replacements = {"-o": str(main_obj), "-MF": str(main_dep), "-MT": str(main_obj)}
    while i < len(compile_argv):
        token = compile_argv[i]
        if token in replacements:
            compile_result.extend((token, replacements[token]))
            i += 2
            continue
        compile_result.append(str(patched_main) if token == str(original_main) else token)
        i += 1
    if str(main_obj) not in compile_result or str(patched_main) not in compile_result:
        raise RuntimeError("failed to redirect generated main.cpp compile argv")

    link_tokens = shlex.split(link_line)
    compiler_index = next(
        i for i, token in enumerate(link_tokens)
        if token.endswith("/clang++") or token == "clang++"
    )
    link_argv = link_tokens[compiler_index:]
    if "&&" in link_argv:
        link_argv = link_argv[:link_argv.index("&&")]
    link_result = []
    i = 0
    original_obj = "CMakeFiles/simpleperf.dir/simpleperf/main.cpp.o"
    while i < len(link_argv):
        token = link_argv[i]
        if token == "-o" and i + 1 < len(link_argv) and link_argv[i + 1] == "simpleperf":
            link_result.extend(("-o", str(binary)))
            i += 2
            continue
        if token == "-Xlinker" and i + 1 < len(link_argv) and link_argv[i + 1].startswith("--dependency-file="):
            link_result.extend(("-Xlinker", "--dependency-file=" + str(link_dep)))
            i += 2
            continue
        link_result.append(str(main_obj) if token == original_obj else token)
        i += 1
    if str(main_obj) not in link_result or str(binary) not in link_result:
        raise RuntimeError("failed to redirect generated simpleperf link argv")
    if not any(token == "--dependency-file=" + str(link_dep) for token in link_result):
        raise RuntimeError("failed to redirect generated linker depfile")

    (output_dir / "compile-main.argv.txt").write_text(shlex.join(compile_result) + "\n")
    (output_dir / "link-simpleperf.argv.txt").write_text(shlex.join(link_result) + "\n")

    before = snapshot(build_dir)
    print("COMPILE:", shlex.join(compile_result), flush=True)
    subprocess.run(compile_result, cwd=build_dir, check=True)
    print("LINK:", shlex.join(link_result), flush=True)
    subprocess.run(link_result, cwd=build_dir, check=True)
    after = snapshot(build_dir)
    if before != after:
        changed = sorted(set(before) | set(after))
        changed = [name for name in changed if before.get(name) != after.get(name)]
        raise RuntimeError("source build tree changed: " + ", ".join(changed[:20]))
    if not binary.is_file() or not main_obj.is_file():
        raise RuntimeError("candidate object/binary missing")
    shutil.copy2(build_dir / "libsimpleperf_report.so", output_dir / "libsimpleperf_report.so")
    print(f"BUILD_TREE_UNCHANGED={len(before)} files")
    print(f"MAIN_OBJECT={main_obj} ({main_obj.stat().st_size} bytes)")
    print(f"CANDIDATE={binary} ({binary.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
