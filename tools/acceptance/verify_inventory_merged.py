#!/usr/bin/env python3
"""Verify the merged LLVM/Rust/NDK bin inventory and LLVM-library ownership."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys

TERMUX_PREFIX = Path("/data/data/com.termux/files/usr")
TARGET_LIBRARY = re.compile(r"^lib(?:LLVM|MLIR|clang-cpp|lldb)\S*$")
LOADER_MAPPING = re.compile(r"^\s*(\S+)\s+=>\s+(\S+)(?:\s|$)")

# The -20 merged prefix contains 19 entries. Its actual Rust contribution is
# 13 names (including cargo-miri); keep the observed set intact rather than
# silently dropping one to fit the inconsistent 12 + 4 + 2 count in the task note.
RUST_BIN_ENTRIES = frozenset({
    "cargo", "cargo-clippy", "cargo-fmt", "cargo-miri", "clippy-driver",
    "miri", "rust-analyzer", "rust-gdb", "rust-gdbgui", "rust-lldb",
    "rustc", "rustdoc", "rustfmt",
})
NDK_BIN_ENTRIES = frozenset({"ndk-build", "ndk-gdb", "ndk-stack", "ndk-which"})
LLVM_HELPER_ENTRIES = frozenset({"llvm-llama-vulkan-configure", "llvm-vulkan-matrix-check"})
EXPECTED_EXTRA_BIN_ENTRIES = RUST_BIN_ENTRIES | NDK_BIN_ENTRIES | LLVM_HELPER_ENTRIES
assert len(EXPECTED_EXTRA_BIN_ENTRIES) == 19

IGNORED_EXTRAS: set[str] = set()

PT_LOAD = 1
PT_DYNAMIC = 2
DT_NULL = 0
DT_NEEDED = 1
DT_STRTAB = 5
DT_STRSZ = 10
ET_EXEC = 2
ET_DYN = 3


class AcceptanceError(RuntimeError):
    pass


def prefix_from_argument(value: Path) -> Path:
    """Accept either the extracted root or the extracted Termux prefix itself."""
    candidates = (value, value / "data/data/com.termux/files/usr")
    for candidate in candidates:
        if (candidate / "bin").is_dir() and (candidate / "share/llvm/tool-inventory.json").is_file():
            return candidate.resolve(strict=True)
    raise AcceptanceError(
        f"expected an extracted root or prefix containing bin/ and share/llvm/tool-inventory.json: {value}"
    )


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def bin_entry_path(bin_dir: Path, name: str) -> Path:
    path = bin_dir / name
    if not (path.is_file() or path.is_symlink()):
        raise AcceptanceError(f"bin entry is not a regular file or symlink: {path}")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise AcceptanceError(f"bin entry does not resolve: {path}: {exc}") from exc
    if not resolved.is_file():
        raise AcceptanceError(f"bin entry does not resolve to a file: {path} -> {resolved}")
    return resolved


def verify_inventory(prefix: Path) -> list[Path]:
    bin_dir = prefix / "bin"
    inventory_file = prefix / "share/llvm/tool-inventory.json"
    try:
        report = json.loads(inventory_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AcceptanceError(f"cannot read {inventory_file}: {exc}") from exc
    included_value = report.get("included_bin_entries")
    if not isinstance(included_value, list) or any(not isinstance(x, str) for x in included_value):
        raise AcceptanceError("tool-inventory.json included_bin_entries must be a list of names")
    if len(included_value) != len(set(included_value)):
        raise AcceptanceError("tool-inventory.json included_bin_entries contains duplicate names")

    actual = {entry.name for entry in bin_dir.iterdir()}
    included = set(included_value)
    missing = sorted(included - actual)
    if missing:
        raise AcceptanceError(f"included_bin_entries missing from bin/: {missing}")
    bad_included = []
    for name in sorted(included):
        try:
            bin_entry_path(bin_dir, name)
        except AcceptanceError as exc:
            bad_included.append(str(exc))
    if bad_included:
        raise AcceptanceError("invalid included_bin_entries:\n  " + "\n  ".join(bad_included))

    extras = actual - included - IGNORED_EXTRAS
    if extras != EXPECTED_EXTRA_BIN_ENTRIES:
        unexpected = sorted(extras - EXPECTED_EXTRA_BIN_ENTRIES)
        absent = sorted(EXPECTED_EXTRA_BIN_ENTRIES - extras)
        raise AcceptanceError(
            "merged bin extras differ from the declared set; "
            f"unexpected={unexpected}, missing={absent}, observed_count={len(extras)}"
        )
    for name in sorted(extras):
        bin_entry_path(bin_dir, name)

    print(f"PASS included-bin inventory: all {len(included)} declared entries exist")
    print(
        "PASS merged-bin extras: exactly 19 entries "
        f"(Rust {len(RUST_BIN_ENTRIES)}, NDK {len(NDK_BIN_ENTRIES)}, helpers {len(LLVM_HELPER_ENTRIES)})"
    )
    return [bin_dir / name for name in sorted(actual)]


def _dynamic_needed(path: Path) -> list[str] | None:
    """Return DT_NEEDED for a 64-bit little-endian executable; None for other files."""
    try:
        mode = path.stat().st_mode
        if not stat.S_ISREG(mode) or not (mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)):
            return None
        with path.open("rb") as stream:
            header = stream.read(64)
            if len(header) < 64 or header[:4] != b"\x7fELF":
                return None
            if header[4] != 2 or header[5] != 1:
                return None
            elf_type = struct.unpack_from("<H", header, 16)[0]
            if elf_type not in (ET_EXEC, ET_DYN):
                return None
            phoff = struct.unpack_from("<Q", header, 32)[0]
            phentsize, phnum = struct.unpack_from("<HH", header, 54)
            if phentsize < 56 or phnum > 4096:
                raise AcceptanceError(f"invalid ELF program-header table: {path}")
            stream.seek(phoff)
            loads: list[tuple[int, int, int]] = []
            dynamic_segments: list[tuple[int, int]] = []
            for _ in range(phnum):
                ph = stream.read(phentsize)
                if len(ph) != phentsize:
                    raise AcceptanceError(f"truncated ELF program-header table: {path}")
                kind = struct.unpack_from("<I", ph, 0)[0]
                p_offset, p_vaddr = struct.unpack_from("<QQ", ph, 8)
                p_filesz = struct.unpack_from("<Q", ph, 32)[0]
                if kind == PT_LOAD:
                    loads.append((p_offset, p_vaddr, p_filesz))
                elif kind == PT_DYNAMIC:
                    dynamic_segments.append((p_offset, p_filesz))
            if not dynamic_segments:
                return []
            tags: list[tuple[int, int]] = []
            for dyn_offset, dyn_size in dynamic_segments:
                if dyn_size % 16:
                    raise AcceptanceError(f"mis-sized ELF dynamic segment: {path}")
                stream.seek(dyn_offset)
                for _ in range(dyn_size // 16):
                    item = stream.read(16)
                    if len(item) != 16:
                        raise AcceptanceError(f"truncated ELF dynamic segment: {path}")
                    tag, value = struct.unpack("<qQ", item)
                    if tag == DT_NULL:
                        break
                    tags.append((tag, value))
    except OSError as exc:
        raise AcceptanceError(f"cannot inspect executable {path}: {exc}") from exc
    except struct.error as exc:
        raise AcceptanceError(f"malformed ELF header in {path}: {exc}") from exc

    needed_offsets = [value for tag, value in tags if tag == DT_NEEDED]
    if not needed_offsets:
        return []
    strtab_values = [value for tag, value in tags if tag == DT_STRTAB]
    strsz_values = [value for tag, value in tags if tag == DT_STRSZ]
    if len(strtab_values) != 1 or len(strsz_values) != 1:
        raise AcceptanceError(f"DT_NEEDED present without one DT_STRTAB/DT_STRSZ pair: {path}")
    strtab_addr, strtab_size = strtab_values[0], strsz_values[0]
    if strtab_size > 64 * 1024 * 1024:
        raise AcceptanceError(f"unreasonable ELF dynamic string table size: {path}: {strtab_size}")
    strtab_offset = None
    for file_offset, virtual_addr, file_size in loads:
        if virtual_addr <= strtab_addr and strtab_addr + strtab_size <= virtual_addr + file_size:
            strtab_offset = file_offset + (strtab_addr - virtual_addr)
            break
    if strtab_offset is None:
        raise AcceptanceError(f"DT_STRTAB is outside PT_LOAD file data: {path}")
    with path.open("rb") as stream:
        stream.seek(strtab_offset)
        strings = stream.read(strtab_size)
    if len(strings) != strtab_size:
        raise AcceptanceError(f"truncated ELF dynamic string table: {path}")
    names = []
    for offset in needed_offsets:
        if offset >= len(strings):
            raise AcceptanceError(f"DT_NEEDED offset outside string table: {path}")
        end = strings.find(b"\0", offset)
        if end < 0:
            raise AcceptanceError(f"unterminated DT_NEEDED name: {path}")
        names.append(strings[offset:end].decode("utf-8", errors="replace"))
    return names


def dependent_executables(entries: list[Path]) -> list[tuple[Path, tuple[str, ...]]]:
    programs: dict[Path, tuple[str, ...]] = {}
    for entry in entries:
        program = entry.resolve(strict=True)
        if program in programs:
            continue
        needed = _dynamic_needed(program)
        if needed is None:
            continue
        target_needed = tuple(sorted(name for name in needed if TARGET_LIBRARY.match(name)))
        if target_needed:
            programs[program] = target_needed
    return sorted(programs.items(), key=lambda item: str(item[0]))


def verify_loader_ownership(prefix: Path, entries: list[Path], linker: Path) -> tuple[int, int]:
    programs = dependent_executables(entries)
    if not programs:
        raise AcceptanceError("no executable DT_NEEDED libLLVM/libMLIR/libclang-cpp/liblldb found in bin/")
    if not linker.is_file() or not os.access(linker, os.X_OK):
        raise AcceptanceError(f"linker64 is not executable: {linker}")

    env = os.environ.copy()
    env.pop("LD_PRELOAD", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    runtime_prefix = Path(os.environ.get("TERMUX_PREFIX", str(TERMUX_PREFIX)))
    candidate_lib = (prefix / "lib").resolve(strict=True)
    runtime_lib = runtime_prefix / "lib"
    checked_libraries = 0
    for program, needed in programs:
        result = subprocess.run(
            [str(linker), "--list", str(program)],
            env=env,
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
        if result.returncode:
            raise AcceptanceError(
                f"linker64 --list failed for {program} (rc={result.returncode}):\n"
                f"{result.stdout[-3000:]}\n{result.stderr[-3000:]}"
            )
        mappings: dict[str, str] = {}
        for line in result.stdout.splitlines():
            match = LOADER_MAPPING.match(line)
            if match:
                mappings[match.group(1)] = match.group(2)
        for soname in needed:
            mapped = mappings.get(soname)
            if not mapped or mapped == "not" or mapped.startswith("not found"):
                raise AcceptanceError(f"{program}: linker did not resolve required {soname}: {result.stdout}")
            mapped_path = Path(mapped)
            try:
                resolved_mapping = mapped_path.resolve(strict=True)
                packaged_path = (prefix / "lib" / soname).resolve(strict=True)
            except OSError as exc:
                raise AcceptanceError(f"{program}: unresolved {soname} mapping {mapped}: {exc}") from exc
            same_candidate_path = resolved_mapping == packaged_path or resolved_mapping.is_relative_to(candidate_lib)
            if not same_candidate_path:
                in_fixed_prefix = False
                try:
                    in_fixed_prefix = resolved_mapping.is_relative_to(runtime_lib.resolve(strict=True))
                except OSError:
                    pass
                if not in_fixed_prefix or file_sha256(resolved_mapping) != file_sha256(packaged_path):
                    raise AcceptanceError(
                        f"{program}: {soname} resolved outside the candidate package: {resolved_mapping}; "
                        f"candidate={packaged_path}"
                    )
            checked_libraries += 1
    return len(programs), checked_libraries


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefix_extract", type=Path, help="extracted root or direct Termux prefix")
    parser.add_argument("--linker", type=Path, default=Path("/system/bin/linker64"))
    parser.add_argument("--ignore-extra", action="append", default=[],
                        help="bin entry provided by the test harness (repeatable), e.g. python3 under a proot prefix bind")
    args = parser.parse_args()
    try:
        global IGNORED_EXTRAS
        IGNORED_EXTRAS = set(args.ignore_extra)
        prefix = prefix_from_argument(args.prefix_extract)
        entries = verify_inventory(prefix)
        programs, libraries = verify_loader_ownership(prefix, entries, args.linker)
    except (AcceptanceError, OSError, subprocess.SubprocessError) as exc:
        print(f"FAIL merged inventory: {exc}", file=sys.stderr)
        return 1
    print(
        f"PASS linker ownership: {programs} distinct ELF executables checked; "
        f"{libraries} LLVM/MLIR/clang-cpp/lldb dependency mappings resolve to candidate bytes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
