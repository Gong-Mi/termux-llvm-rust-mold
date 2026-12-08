#!/data/data/com.termux/files/usr/bin/python3
"""Weaken NDK r30 libc.a's embedded Rust personality in a private package stage."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import stat
import subprocess
import time
from pathlib import Path
from typing import Iterable

ABIS = (
    'aarch64-linux-android',
    'arm-linux-androideabi',
    'i686-linux-android',
    'x86_64-linux-android',
    'riscv64-linux-android',
)
SYMBOL = 'rust_eh_personality'
WEAK_TYPES = {'W', 'V'}


def classify_nm_lines(lines: Iterable[str]) -> dict[str, int]:
    result = {'strong': 0, 'weak': 0, 'local': 0, 'undefined': 0, 'unknown': 0}
    for line in lines:
        fields = line.split()
        if not fields or fields[-1] != SYMBOL:
            continue
        if len(fields) < 2:
            result['unknown'] += 1
            continue
        kind = fields[-2]
        if kind in WEAK_TYPES:
            result['weak'] += 1
        elif kind == 'U':
            result['undefined'] += 1
        elif len(kind) == 1 and kind.isupper():
            result['strong'] += 1
        elif len(kind) == 1 and kind.islower():
            result['local'] += 1
        else:
            result['unknown'] += 1
    return result


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def scan(nm: Path, archive: Path, prefix_lib: Path, log: Path) -> dict[str, int]:
    env = os.environ.copy()
    env.pop('LD_PRELOAD', None)
    env.pop('LD_RUN_PATH', None)
    env['LD_LIBRARY_PATH'] = str(prefix_lib)
    with log.open('wb') as err:
        proc = subprocess.Popen(
            [str(nm), '-A', '--defined-only', str(archive)],
            stdout=subprocess.PIPE, stderr=err, env=env,
        )
        assert proc.stdout is not None
        counts = classify_nm_lines(raw.decode('utf-8', errors='replace') for raw in proc.stdout)
        rc = proc.wait()
    if rc != 0:
        detail = log.read_text(errors='replace')[-2000:]
        raise RuntimeError(f'llvm-nm failed for {archive} rc={rc}: {detail}')
    if counts['unknown']:
        raise RuntimeError(f'unrecognized nm type for {SYMBOL} in {archive}: {counts}')
    return counts


def write_report(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        raise FileExistsError(f'refusing to overwrite report: {path}')
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n')
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', choices=('weaken', 'verify-only'), required=True)
    ap.add_argument('--sysroot-lib', type=Path, required=True)
    ap.add_argument('--prefix-lib', type=Path, required=True)
    ap.add_argument('--nm', type=Path, required=True)
    ap.add_argument('--objcopy', type=Path)
    ap.add_argument('--work-dir', type=Path)
    ap.add_argument('--report', type=Path, required=True)
    args = ap.parse_args()

    root = args.sysroot_lib.resolve(strict=True)
    prefix_lib = args.prefix_lib.resolve(strict=True)
    nm = args.nm.resolve(strict=True)
    objcopy = args.objcopy.resolve(strict=True) if args.objcopy else None
    if args.mode == 'weaken' and (objcopy is None or args.work_dir is None):
        ap.error('--mode weaken requires --objcopy and --work-dir')
    work = args.work_dir.resolve() if args.work_dir else None
    if work is not None:
        work.mkdir(parents=True, exist_ok=False)

    result = {
        'schema': 1,
        'status': 'RUNNING',
        'mode': args.mode,
        'sysroot_lib': str(root),
        'abis': {},
    }
    try:
        inputs = {}
        for abi in ABIS:
            libc = root / abi / 'libc.a'
            if not libc.is_file():
                raise FileNotFoundError(f'required ABI libc.a missing: {libc}')
            before = sha256(libc)
            counts = scan(nm, libc, prefix_lib, (work or Path(args.report).parent) / f'{abi}.nm-before.stderr')
            inputs[abi] = {'path': str(libc), 'sha256_before': before, 'mode': stat.S_IMODE(libc.stat().st_mode), 'symbols_before': counts}

        if args.mode == 'verify-only':
            bad = {abi: row['symbols_before'] for abi, row in inputs.items() if row['symbols_before']['strong']}
            if bad:
                raise RuntimeError(f'strong {SYMBOL} definitions remain: {bad}')
            for abi, row in inputs.items():
                result['abis'][abi] = {**row, 'sha256_after': row['sha256_before'], 'action': 'verified'}
        else:
            assert objcopy is not None and work is not None
            for abi, row in inputs.items():
                libc = Path(row['path'])
                counts = row['symbols_before']
                if not counts['strong']:
                    action = 'already-weak' if counts['weak'] else 'no-definition'
                    result['abis'][abi] = {**row, 'sha256_after': row['sha256_before'], 'action': action}
                    continue
                tmp = work / f'{abi}.libc.a'
                env = os.environ.copy()
                env.pop('LD_PRELOAD', None)
                env.pop('LD_RUN_PATH', None)
                env['LD_LIBRARY_PATH'] = str(prefix_lib)
                proc = subprocess.run(
                    [str(objcopy), '--weaken-symbol=' + SYMBOL, str(libc), str(tmp)],
                    capture_output=True, text=True, env=env,
                )
                if proc.returncode != 0 or not tmp.is_file():
                    raise RuntimeError(f'llvm-objcopy failed for {abi}: rc={proc.returncode} {proc.stderr[-2000:]}')
                os.chmod(tmp, row['mode'])
                os.replace(tmp, libc)
                after = scan(nm, libc, prefix_lib, work / f'{abi}.nm-after.stderr')
                new_sha = sha256(libc)
                if after['strong'] or after['weak'] < counts['weak'] + counts['strong'] or new_sha == row['sha256_before']:
                    raise RuntimeError(f'{abi} weakening verification failed: before={counts}, after={after}, sha_unchanged={new_sha == row["sha256_before"]}')
                result['abis'][abi] = {**row, 'symbols_after': after, 'sha256_after': new_sha, 'action': 'weakened'}
        result['status'] = 'PASS'
    except Exception as exc:
        result['status'] = 'FAIL'
        result['error'] = f'{type(exc).__name__}: {exc}'
        try:
            write_report(args.report, result)
        except FileExistsError:
            pass
        raise
    write_report(args.report, result)
    print(f'NDK_LIBC_PERSONALITY_{result["status"]} report={args.report}')
    for abi, row in result['abis'].items():
        print(f'{abi}: {row["action"]} T={row["symbols_before"]["strong"]} W={row["symbols_before"]["weak"]} sha={row["sha256_after"]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
