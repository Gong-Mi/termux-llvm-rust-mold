#!/data/data/com.termux/files/usr/bin/python3
"""Adapt the staged NDK driver to avoid embedding the build sysroot in target ELFs."""
from pathlib import Path
import sys


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(f"usage: {sys.argv[0]} STAGED_NDK_CLANG_WRAPPER")
    script = Path(sys.argv[1])
    if script.is_symlink() or not script.is_file():
        raise SystemExit(f"expected a staged regular script, not a link: {script}")
    lines = script.read_text().splitlines(keepends=True)
    anchor = 'exec /data/data/com.termux/files/usr/bin/clang-24 '
    driver_lines = [i for i, line in enumerate(lines)
                    if anchor in line and ' -resource-dir="$bin_dir/../lib/clang/24" ' in line]
    # Mark driver invocations only, so direct uses of ld.lld keep their argv.
    if len(driver_lines) != 3:
        raise SystemExit(f"expected three NDK clang driver invocations in {script}")
    for i in driver_lines:
        lines[i] = lines[i].replace(anchor, 'NDK_TERMUX_CLANG_LINK=1 ' + anchor, 1)
    script.write_text(''.join(lines))


if __name__ == "__main__":
    main()
