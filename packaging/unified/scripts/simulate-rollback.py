#!/usr/bin/env python3
"""Simulate rollback from a unified package using a private dpkg status copy.

This is an APT resolver simulation only. It never changes the live status file
or installs either package.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

PACKAGE = "llvm-rust-system"
NDK_PACKAGE = "llvm-rust-system-ndk"
DEFAULT_PREFIX = Path("/data/data/com.termux/files/usr")


def parse_control(text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    key: str | None = None
    for line in text.strip().splitlines():
        if not line:
            continue
        if line.startswith((" ", "\t")):
            if key is None:
                raise ValueError("control continuation before field")
            fields[key] += "\n" + line[1:]
        else:
            if ": " not in line:
                raise ValueError(f"malformed control field: {line}")
            key, value = line.split(": ", 1)
            if key in fields:
                raise ValueError(f"duplicate control field: {key}")
            fields[key] = value
    return fields


def render_control(fields: dict[str, str]) -> str:
    output: list[str] = []
    for key, value in fields.items():
        lines = value.splitlines() or [""]
        output.append(f"{key}: {lines[0]}\n")
        output.extend(f" {line}\n" for line in lines[1:])
    return "".join(output)


def deb_fields(dpkg_deb: Path, archive: Path) -> dict[str, str]:
    result = subprocess.run([str(dpkg_deb), "-f", str(archive)], check=True, capture_output=True, text=True)
    return parse_control(result.stdout)


def require_file(value: str | None, label: str) -> Path:
    if not value:
        raise ValueError(f"{label} is required (CLI option or environment variable)")
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"{label} is not a regular file: {path}")
    return path


def installed_stanzas(status_bytes: bytes) -> tuple[list[str], dict[str, str]]:
    output: list[str] = []
    kept: dict[str, str] = {}
    for entry in status_bytes.decode("utf-8").strip().split("\n\n"):
        match = re.search(r"(?m)^Package: (\S+)$", entry)
        if match and match.group(1) in (PACKAGE, NDK_PACKAGE):
            name = match.group(1)
            if name in kept:
                raise ValueError(f"duplicate installed status stanza: {name}")
            kept[name] = entry
        else:
            output.append(entry)
    if set(kept) != {PACKAGE, NDK_PACKAGE}:
        raise ValueError(f"expected installed main+NDK package stanzas, found {sorted(kept)}")
    for name, stanza in kept.items():
        if not re.search(r"(?m)^Status: install ok installed$", stanza):
            raise ValueError(f"{name} is not in install ok installed state")
    return output, kept


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-deb", default=os.environ.get("CANDIDATE_DEB"), help="unified candidate package (or CANDIDATE_DEB)")
    parser.add_argument("--rollback-main-deb", default=os.environ.get("ROLLBACK_MAIN_DEB", os.environ.get("BASE_MAIN_DEB")), help="older split main package (or ROLLBACK_MAIN_DEB/BASE_MAIN_DEB)")
    parser.add_argument("--rollback-ndk-deb", default=os.environ.get("ROLLBACK_NDK_DEB", os.environ.get("BASE_NDK_DEB")), help="older split NDK package (or ROLLBACK_NDK_DEB/BASE_NDK_DEB)")
    parser.add_argument("--status-file", default=os.environ.get("DPKG_STATUS"), help="read-only source status file; default: PREFIX/var/lib/dpkg/status")
    parser.add_argument("--prefix", default=os.environ.get("PREFIX", str(DEFAULT_PREFIX)), help="Termux prefix (default: current Termux prefix)")
    parser.add_argument("--work-dir", default=os.environ.get("ROLLBACK_WORK_DIR"), help="new private directory for the copied status and logs")
    args = parser.parse_args(argv)

    try:
        prefix = Path(args.prefix).expanduser().resolve()
        status_path = Path(args.status_file).expanduser().resolve(strict=True) if args.status_file else prefix / "var/lib/dpkg/status"
        candidate = require_file(args.candidate_deb, "--candidate-deb")
        rollback_main = require_file(args.rollback_main_deb, "--rollback-main-deb")
        rollback_ndk = require_file(args.rollback_ndk_deb, "--rollback-ndk-deb")
        if not status_path.is_file():
            raise ValueError(f"dpkg status file missing: {status_path}")
        if not args.work_dir:
            raise ValueError("--work-dir or ROLLBACK_WORK_DIR is required")
        work = Path(args.work_dir).expanduser().absolute()
        if os.path.lexists(work):
            raise ValueError(f"refusing existing output directory: {work}")

        dpkg_deb = prefix / "bin/dpkg-deb"
        apt_get = prefix / "bin/apt-get"
        if not dpkg_deb.is_file() or not apt_get.is_file():
            raise ValueError("dpkg-deb/apt-get not found under --prefix")
        candidate_fields = deb_fields(dpkg_deb, candidate)
        main_fields = deb_fields(dpkg_deb, rollback_main)
        ndk_fields = deb_fields(dpkg_deb, rollback_ndk)
        if (candidate_fields.get("Package"), candidate_fields.get("Architecture")) != (PACKAGE, "aarch64"):
            raise ValueError(f"candidate identity mismatch: {candidate_fields}")
        if (main_fields.get("Package"), main_fields.get("Architecture")) != (PACKAGE, "aarch64"):
            raise ValueError(f"rollback main identity mismatch: {main_fields}")
        if (ndk_fields.get("Package"), ndk_fields.get("Architecture")) != (NDK_PACKAGE, "aarch64"):
            raise ValueError(f"rollback NDK identity mismatch: {ndk_fields}")
        candidate_version = candidate_fields["Version"]
        rollback_main_version = main_fields["Version"]
        rollback_ndk_version = ndk_fields["Version"]
        if candidate_version == rollback_main_version:
            raise ValueError("candidate and rollback main versions are identical")

        status_before = status_path.read_bytes()
        status_sha = hashlib.sha256(status_before).hexdigest()
        preserved, installed = installed_stanzas(status_before)
        candidate_fields["Status"] = "install ok installed"
        candidate_stanza = render_control(candidate_fields).strip()
        private_status_text = "\n\n".join(preserved + [candidate_stanza]) + "\n\n"

        work.mkdir(parents=True, mode=0o700)
        private_status = work / "status"
        private_status.write_text(private_status_text)
        command = [
            str(apt_get), "-s",
            "-o", f"Dir::State::status={private_status}",
            "-o", "Dir::Cache::pkgcache=",
            "-o", "Dir::Cache::srcpkgcache=",
            "--allow-downgrades", "--no-install-recommends", "install",
            str(rollback_main), str(rollback_ndk),
        ]
        result = subprocess.run(command, cwd=work, env={**os.environ, "LC_ALL": "C"}, capture_output=True, text=True)
        log = work / "apt-rollback-sim.log"
        log.write_text(result.stdout + result.stderr)
        if hashlib.sha256(status_path.read_bytes()).hexdigest() != status_sha:
            raise RuntimeError(f"live dpkg status changed during simulation: {status_path}")
        if result.returncode:
            raise RuntimeError(f"apt-get simulation failed (rc={result.returncode}); see {log}")
        operations = [line for line in result.stdout.splitlines() if line.startswith(("Inst ", "Conf ", "Remv "))]
        for line in operations:
            print(line)
        if any(line.startswith("Remv ") for line in operations):
            raise RuntimeError("rollback plan removes a package")
        installs = {line.split()[1] for line in operations if line.startswith("Inst ")}
        if installs != {PACKAGE, NDK_PACKAGE}:
            raise RuntimeError(f"unexpected package install set: {sorted(installs)}")
        if not any(line.startswith(f"Inst {PACKAGE} [{candidate_version}] ({rollback_main_version}") for line in operations):
            raise RuntimeError("APT plan did not downgrade the unified candidate to the selected main package")
        if not any(line.startswith(f"Inst {NDK_PACKAGE} ({rollback_ndk_version}") for line in operations):
            raise RuntimeError("APT plan did not restore the selected NDK split package")
        print(f"APT_ROLLBACK_SIM_ONLY_OK candidate={candidate_version} -> main={rollback_main_version} + ndk={rollback_ndk_version}")
        return 0
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, RuntimeError) as error:
        print(f"APT_ROLLBACK_SIM_FAILED: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
