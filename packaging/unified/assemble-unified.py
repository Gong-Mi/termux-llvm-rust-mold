#!/usr/bin/env python3
"""Rebuild the unified LLVM/Rust/NDK package from pinned main and NDK inputs.

The stage phase performs the r17 merge and incorporates the r18/r19/r20
control-field and documentation changes.  The archive phase builds a .deb,
extracts it again, and verifies the exact staged payload before publishing it
inside the caller-selected output directory.  No host package is installed.
"""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import tarfile

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
PREFIX = Path("/data/data/com.termux/files/usr")
REL = str(PREFIX).lstrip("/")
PACKAGE = "llvm-rust-system"
NDK_PACKAGE = "llvm-rust-system-ndk"
NDK_VERSION = "30.0.15729638-beta2+llvm24.0.0-4"
OLD_NDK_VERSION = "30.0.15729638-beta2+llvm24.0.0-3"
MAIN_VERSION = "24.0.0git+rust1.102.0+mold3.0.0-16"
NDK_BASE_VERSION = NDK_VERSION
CXX = "opt/android-ndk/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so"
CXX_SHA256 = "d61556e59b9c7296e4c673bae900ccc6b5784391bef0e8acfea59e8f14458489"
INPUT_SHA256 = {
    "base_main": "6426ccd3fefc8771be57e49f82276f5d71e0dea26dd490e3b211e54d24245e1a",
    "base_ndk": "84016a48b961cf40427f98010f25bc2eaec2be4c2e3bc131e610b4be9b4ccd91",
    "old_ndk": "8509c63d8ff6822ceb2975504b660a891a67ebe6b771c4328a1009c92daae8e6",
}
FIXTURE_SHA256 = {
    "VULKAN.txt": "4a9a3a03eec134eac072d9d2aa6ca89c766829f7df01d3d2623ad674c137fa28",
    "mold-wrapper.so": "8e71655d8f65d60664688931a71e369828113f2e22554075a2b20c7a9398eeaa",
    "doc.rs": "fff006fbb54460ba596fc614eefae42772fd599a495e4b5a369c65dcc63b02d4",
    "driver-probe.rs": "e20f780aed5c2bb2bc65a8c452a4feb1b43e2767abe3dc1e59f9adfe8d400030",
    "legacy/llvm-llama-vulkan-configure-r17": "ae4cb7c65abdd1c1fd66799a5bce5f5a05852e8f5c64314a5bf3deac7517733b",
    "llvm-llama-vulkan-configure": "9d41968dd4815b064e9f1570dab1afd9cd76a6f4d7a341359f348f33a3e0ebe1",
    "llvm-vulkan-matrix-check": "d104046891c60b4666c08beaeaabca7963d0142e13c8b876279b3d365e409840",
    "ndk-dynamic-cxx.cc": "eb73f21a8116b5ace950f17560beb79bd87215b77c0d444669e71d8db7832c5b",
    "rust-smoke.rs": "292d9001615ddccb3ca046dc52d0a3781655590c908487da82ba71db971963e0",
    "shaders/f16-f16.spv": "dccbcd060e7ba8f43a00722d0e602bfa047e7d1d872fb65462626c997994141d",
    "shaders/f16-f16.spvasm": "1319b0a82934e897c14a8888b379aed0fcb3ad9382f8ab063220b5e0cca40cc1",
    "shaders/f16-f32.spv": "b0c923f56085851c99754b9bfb3be17331fe372ce3f8c462d43d1e1dde51147e",
    "shaders/f16-f32.spvasm": "bb3c5d9ac494e9ca16fe9d3900290201592ed71742f83ab3d593c01bb69eef2b",
    "shaders/i8-i32.spv": "f101fc217b056106d259777f6bfcd7487338be2b5ab24ac9b5c4d57f25f7e519",
    "shaders/i8-i32.spvasm": "702f83f3b82daefa21ac493a163bea34e6ae7acafa4b382eee82c6b29fb522de",
    "shaders/u8-u32.spv": "7d154b715942f0aa9a8923515e492d43c5ccf3c8acc966e30d82df09ce27c579",
    "shaders/u8-u32.spvasm": "12157ab2a9f64d9b1cd5f471dd20088ea5116e4216cff56a030ba38cd0e43c3f",
    "vk-matrix-smoke.c": "b590e4204072a8ef77d49da89df27c2a0465b6f9802d91258d5dbc6b392ff864",
    "vk-matrix.comp": "58ade6dce1c3323e460e996534e7e08a77e6eac7c868fcbdadcdfee2e155b123",
    "vulkan-matrix-check": "be27140667f036f37c8a4ffd3a6516cae58c56e113d6508d3946fe121d36974a",
}
ALLOWED_DEPS = {
    "bin/yasm": "yasm",
    "bin/make": "make",
    "bin/python3": "python",
    "include/c++/v1": "libc++",
}
EXTERNAL_DEPENDS = (
    "shaderc (>= 2026.4-1)",
    "vulkan-headers (>= 1.4.369)",
    "vulkan-loader-android",
    "cmake",
    "ninja",
    "lua54",
    "tree-sitter",
)


def ensure(condition: bool, message: object) -> None:
    if not condition:
        raise RuntimeError(str(message))


def sha(path: Path, algorithm: str = "sha256") -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def write_json(path: Path, value: object) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(json_bytes(value))
    temporary.replace(path)


def parse_control(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    key: str | None = None
    for line in text.strip().splitlines():
        if not line:
            continue
        if line.startswith((" ", "\t")):
            ensure(key is not None, "control continuation before field")
            result[key] += "\n" + line[1:]
        else:
            ensure(": " in line, ("malformed control field", line))
            name, value = line.split(": ", 1)
            ensure(name not in result, ("duplicate control field", name))
            result[name] = value
            key = name
    return result


def render_control(fields: dict[str, str]) -> str:
    lines: list[str] = []
    for key, value in fields.items():
        parts = value.splitlines() or [""]
        lines.append(f"{key}: {parts[0]}\n")
        lines.extend(f" {part}\n" for part in parts[1:])
    return "".join(lines)


def read_control(root: Path) -> dict[str, str]:
    control_dir = root / "DEBIAN"
    ensure({entry.name for entry in control_dir.iterdir()} == {"control", "md5sums"}, f"unexpected control entries in {control_dir}")
    return parse_control((control_dir / "control").read_text())


def parse_manifest(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in (root / "DEBIAN/md5sums").read_text().splitlines():
        digest, relative = line.split("  ", 1)
        ensure(
            re.fullmatch(r"[0-9a-f]{32}", digest)
            and relative.startswith(REL + "/")
            and ".." not in Path(relative).parts
            and relative not in result,
            ("invalid md5sums row", line),
        )
        result[relative] = digest
    return result


def path_roster(root: Path) -> dict[str, str]:
    roster: dict[str, str] = {}
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        ensure(stat.S_ISREG(mode) or stat.S_ISLNK(mode), f"unsupported payload type: {path}")
        roster[str(path.relative_to(root))] = "symlink" if stat.S_ISLNK(mode) else "file"
    return roster


def symlink_roster(root: Path, roster: dict[str, str]) -> dict[str, str]:
    return {name: os.readlink(root / name) for name, kind in roster.items() if kind == "symlink"}


def verify_manifest_coverage(root: Path, manifest: dict[str, str], roster: dict[str, str]) -> None:
    regular = {REL + "/" + name for name, kind in roster.items() if kind == "file"}
    ensure(set(manifest) == regular, "md5sums does not exactly cover regular payload files")


def command(*arguments: object, cwd: Path, env: dict[str, str], capture: bool = False) -> str:
    result = subprocess.run(
        list(map(str, arguments)),
        cwd=cwd,
        env=env,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        check=True,
    )
    return result.stdout.strip() if capture and result.stdout is not None else ""


def archive_fields(archive: Path, dpkg_deb: Path, env: dict[str, str]) -> dict[str, str]:
    text = command(dpkg_deb, "-f", archive, cwd=SCRIPT_DIR, env=env, capture=True)
    return parse_control(text)


def validate_version(version: str) -> None:
    ensure(bool(version) and re.fullmatch(r"[A-Za-z0-9.+:~_-]+", version), f"invalid Debian version token: {version!r}")


def fixture_paths() -> dict[str, Path]:
    root = SCRIPT_DIR / "fixtures"
    return {name: root / name for name in FIXTURE_SHA256}


def validate_fixtures() -> dict[str, str]:
    hashes: dict[str, str] = {}
    for name, expected in FIXTURE_SHA256.items():
        path = fixture_paths()[name]
        ensure(path.is_file() and not path.is_symlink(), f"required fixture missing or symlinked: {path}")
        actual = sha(path)
        ensure(actual == expected, f"fixture checksum mismatch: {path} ({actual})")
        hashes[name] = actual
    return hashes


def check_archive_identity(
    label: str,
    path: Path,
    expected_sha: str,
    package: str,
    version: str,
    dpkg_deb: Path,
    env: dict[str, str],
) -> dict[str, str]:
    ensure(path.is_file() and not path.is_symlink(), f"{label} archive is missing or not a regular file: {path}")
    actual_sha = sha(path)
    ensure(actual_sha == expected_sha, f"{label} SHA-256 mismatch: expected {expected_sha}, got {actual_sha}")
    fields = archive_fields(path, dpkg_deb, env)
    observed = (fields.get("Package"), fields.get("Version"), fields.get("Architecture"))
    expected = (package, version, "aarch64")
    ensure(observed == expected, f"{label} package identity mismatch: {observed!r} != {expected!r}")
    return {"path": str(path), "package": package, "version": version, "architecture": "aarch64", "sha256": actual_sha}


def validate_inputs(args: argparse.Namespace, dpkg_deb: Path, env: dict[str, str]) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    inputs = {
        "base_main": check_archive_identity("BASE_MAIN_DEB", args.base_main_deb, INPUT_SHA256["base_main"], PACKAGE, MAIN_VERSION, dpkg_deb, env),
        "base_ndk": check_archive_identity("BASE_NDK_DEB", args.base_ndk_deb, INPUT_SHA256["base_ndk"], NDK_PACKAGE, NDK_BASE_VERSION, dpkg_deb, env),
        "old_ndk": check_archive_identity("OLD_NDK_DEB", args.old_ndk_deb, INPUT_SHA256["old_ndk"], NDK_PACKAGE, OLD_NDK_VERSION, dpkg_deb, env),
    }
    return inputs, validate_fixtures()


def get_cxx_from_old_archive(old_ndk: Path, dpkg_deb: Path, env: dict[str, str]) -> tuple[bytes, int]:
    command_line = [str(dpkg_deb), "--fsys-tarfile", str(old_ndk)]
    process = subprocess.Popen(command_line, cwd=SCRIPT_DIR, env=env, stdout=subprocess.PIPE)
    ensure(process.stdout is not None, "dpkg-deb did not provide an archive stream")
    wanted = {f"{REL}/{CXX}", f"./{REL}/{CXX}"}
    found: tuple[bytes, int] | None = None
    try:
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            for member in archive:
                if member.name not in wanted:
                    continue
                ensure(found is None and member.isfile() and 0 < member.size < 32 * 1024 * 1024, "old libc++ member type/size invalid")
                stream = archive.extractfile(member)
                ensure(stream is not None, "could not read old libc++ member")
                data = stream.read()
                ensure(len(data) == member.size, "short libc++ member")
                ensure(hashlib.sha256(data).hexdigest() == CXX_SHA256, "old libc++ bytes differ from the expected NDK Bionic DSO")
                found = (data, member.mode & 0o777)
        while process.stdout.read(65536):
            pass
        ensure(process.wait() == 0 and found is not None, "old NDK regular-file recovery failed")
    except BaseException:
        if process.poll() is None:
            process.kill()
        process.wait()
        raise
    return found


def copy_payload_file(source: Path, destination: Path, mode: int) -> None:
    ensure(source.is_file() and not source.is_symlink(), f"invalid source file: {source}")
    ensure(not os.path.lexists(destination), f"refusing payload path collision: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    shutil.copyfile(source, destination)
    destination.chmod(mode)


def add_r17_files(stage: Path) -> dict[str, str]:
    root = stage / REL
    fixtures = SCRIPT_DIR / "fixtures"
    source_map: dict[str, tuple[Path, int]] = {
        "bin/llvm-llama-vulkan-configure": (fixtures / "legacy/llvm-llama-vulkan-configure-r17", 0o755),
        "bin/llvm-vulkan-matrix-check": (fixtures / "llvm-vulkan-matrix-check", 0o755),
        "libexec/llvm-rust-system/vulkan-matrix-check": (fixtures / "vulkan-matrix-check", 0o755),
        "lib/mold-wrapper.so": (fixtures / "mold-wrapper.so", 0o755),
        "share/doc/llvm-rust-system/VULKAN-LLAMA.txt": (fixtures / "VULKAN.txt", 0o644),
        "share/llvm-rust-system/vulkan/vk-matrix.comp": (fixtures / "vk-matrix.comp", 0o644),
        "share/llvm-rust-system/vulkan/vk-matrix-smoke.c": (fixtures / "vk-matrix-smoke.c", 0o644),
    }
    for shader in ("f16-f32", "f16-f16", "i8-i32", "u8-u32"):
        source_map[f"share/llvm-rust-system/vulkan/{shader}.spv"] = (fixtures / f"shaders/{shader}.spv", 0o644)
    additions: dict[str, str] = {}
    for relative, (source, mode) in source_map.items():
        destination = root / relative
        copy_payload_file(source, destination, mode)
        additions[REL + "/" + relative] = sha(destination, "md5")
    return additions


def audit_links(root: Path, roster: dict[str, str]) -> tuple[dict[str, int], set[str]]:
    counts: Counter[str] = Counter()
    dependencies: set[str] = set()
    for name, kind in roster.items():
        if kind != "symlink":
            continue
        target = os.readlink(root / name)
        ensure("/.l2s/" not in target and "/proot-distro/" not in target and not target.startswith(("/data/data/com.termux/files/home/", "/tmp/")), ("escaping build link", name, target))
        if target.startswith("/"):
            ensure(target.startswith(str(PREFIX) + "/"), ("unexpected absolute symlink", name, target))
            reference = posixpath.normpath(target[len(str(PREFIX)) + 1 :])
        else:
            reference = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
        ensure(not reference.startswith(("../", "/")) and reference != "..", ("symlink escapes prefix", name, target))
        if os.path.lexists(root / reference):
            counts["payload"] += 1
        else:
            ensure(reference in ALLOWED_DEPS, ("unaccounted symlink provider", name, target, reference))
            dependencies.add(ALLOWED_DEPS[reference])
            counts["declared_dependency"] += 1
    return dict(counts), dependencies


def write_provenance(version: str, inputs: dict[str, dict[str, str]]) -> bytes:
    provenance = {
        "package": PACKAGE,
        "version": version,
        "sources": {
            "llvm-project": {"commit": "f119696045a45cd91fe68b0b659928f1879e21e0", "url": "https://github.com/llvm/llvm-project"},
            "rust": {"commit": "1a70eb840fb8121ed6a80998b2c2d229a4db001a", "release": "1.102.0-nightly (2026-12-07)", "url": "https://github.com/rust-lang/rust"},
            "mold": {"commit": "84882dcf3a014be860bdbb0bacf01c02477f4825", "version": "3.0.0", "url": "https://github.com/rui314/mold"},
            "android-ndk": {"version": "30.0.15729638-beta2"},
        },
        "base_packages": {
            "llvm-rust-system": {"version": inputs["base_main"]["version"], "sha256": inputs["base_main"]["sha256"]},
            "llvm-rust-system-ndk": {"version": inputs["base_ndk"]["version"], "sha256": inputs["base_ndk"]["sha256"]},
        },
        "ndk_libcxx_recovery": {
            "source_package": inputs["old_ndk"]["version"],
            "source_archive_sha256": inputs["old_ndk"]["sha256"],
            "member": CXX,
            "sha256": CXX_SHA256,
        },
        "assembly": {"script": "packaging/unified/assemble-unified.py", "sha256": sha(Path(__file__))},
        "notes": "NDK merged into the main package; aarch64 NDK libc++_shared.so is the packaged Bionic DSO, not a build-host symlink.",
    }
    return json_bytes(provenance)


def stage_package(args: argparse.Namespace, inputs: dict[str, dict[str, str]], fixture_hashes: dict[str, str], env: dict[str, str], dpkg_deb: Path, md5sum: Path, du: Path) -> Path:
    work = args.work_dir
    stage = work / "stage-unified"
    ndk_stage = work / "ndk-exact"
    package = args.output_dir / f"{PACKAGE}_{args.version}_aarch64.deb"
    ensure(not any(os.path.lexists(path) for path in (stage, ndk_stage, package, work / "stage-receipt.json", work / "archive-receipt.json")), "stage output already exists; refusing to overwrite")
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    (work / "home").mkdir(exist_ok=True, mode=0o700)
    (work / "tmp").mkdir(exist_ok=True, mode=0o700)
    command(dpkg_deb, "-R", args.base_main_deb, stage, cwd=work, env=env)
    command(dpkg_deb, "-R", args.base_ndk_deb, ndk_stage, cwd=work, env=env)

    main_fields = read_control(stage)
    ndk_fields = read_control(ndk_stage)
    ensure((main_fields.get("Package"), main_fields.get("Version"), main_fields.get("Architecture")) == (PACKAGE, MAIN_VERSION, "aarch64"), main_fields)
    ensure((ndk_fields.get("Package"), ndk_fields.get("Version"), ndk_fields.get("Architecture")) == (NDK_PACKAGE, NDK_VERSION, "aarch64"), ndk_fields)
    for extraction in (stage, ndk_stage):
        command(md5sum, "-c", "--quiet", "DEBIAN/md5sums", cwd=extraction, env=env)
    main_manifest, ndk_manifest = parse_manifest(stage), parse_manifest(ndk_stage)
    main_root, ndk_root = stage / REL, ndk_stage / REL
    main_roster, ndk_roster = path_roster(main_root), path_roster(ndk_root)
    verify_manifest_coverage(main_root, main_manifest, main_roster)
    verify_manifest_coverage(ndk_root, ndk_manifest, ndk_roster)
    ensure(not (set(main_roster) & set(ndk_roster)), "main and NDK payload paths overlap")
    ndk_cxx_source = ndk_root / CXX
    ensure(ndk_roster.get(CXX) == "symlink" and "/.l2s/" in os.readlink(ndk_cxx_source) and REL + "/" + CXX not in ndk_manifest, "expected NDK libc++_shared.so symlink defect not present")
    prior_cxx_target = os.readlink(ndk_cxx_source)
    cxx_data, cxx_mode = get_cxx_from_old_archive(args.old_ndk_deb, dpkg_deb, env)

    shutil.copytree(ndk_root, main_root, symlinks=True, dirs_exist_ok=True)
    ndk_cxx = main_root / CXX
    ndk_cxx.unlink()
    with ndk_cxx.open("xb") as stream:
        stream.write(cxx_data)
    ndk_cxx.chmod(cxx_mode)
    ensure(ndk_cxx.is_file() and not ndk_cxx.is_symlink() and sha(ndk_cxx) == CXX_SHA256, "recovered libc++ is not the expected regular file")

    # r17 Vulkan/NDK additions, with the original r17 llama helper retained as
    # an intermediate so the r18 configure correction is asserted separately.
    additions = add_r17_files(stage)
    old_helper = main_root / "bin/llvm-llama-vulkan-configure"
    old_md5 = sha(old_helper, "md5")
    ensure(old_md5 == additions[REL + "/bin/llvm-llama-vulkan-configure"], "r17 helper was not staged as recorded")
    old_text = old_helper.read_text()
    new_helper_source = SCRIPT_DIR / "fixtures/llvm-llama-vulkan-configure"
    new_text = new_helper_source.read_text()
    ensure("-DLLAMA_BUILD_SERVER=OFF" in old_text, "r17 helper no longer has the expected disabled-server configure")
    ensure("-DLLAMA_BUILD_SERVER=ON" in new_text and "-DLLAMA_BUILD_SERVER=OFF" not in new_text, "r18 helper does not enable llama-cli/server configure")
    shutil.copyfile(new_helper_source, old_helper)
    old_helper.chmod(0o755)
    new_helper_md5 = sha(old_helper, "md5")
    ensure(new_helper_md5 != old_md5, "r18 configure correction did not change the helper")
    additions[REL + "/bin/llvm-llama-vulkan-configure"] = new_helper_md5

    r17_roster = path_roster(main_root)
    link_counts, dependencies = audit_links(main_root, r17_roster)
    fields = dict(main_fields)
    ndk_depends = [item.strip() for item in ndk_fields.get("Depends", "").split(",") if item.strip()]
    ndk_self = [item for item in ndk_depends if item.startswith(PACKAGE + " (")]
    expected_self = [
        f"{PACKAGE} (>= 24.0.0git+rust1.101.0+mold3.0.0-14)",
        f"{PACKAGE} (<< 25)",
    ]
    ensure(ndk_self == expected_self, ("unreviewed NDK main dependency change", ndk_self))
    depends = [item.strip() for item in fields.get("Depends", "").split(",") if item.strip()]
    depends.extend(item for item in ndk_depends if item not in ndk_self and item != "python")
    depends.extend(EXTERNAL_DEPENDS)
    depends = list(dict.fromkeys(depends))
    ensure(dependencies <= {item.split(" ", 1)[0] for item in depends}, ("undeclared symlink provider", dependencies, depends))
    ensure({"yasm", "make", "libprotobuf", "libevent"} <= {item.split(" ", 1)[0] for item in depends}, "NDK dependency closure lost an existing provider")
    fields["Version"] = args.version
    fields["Depends"] = ", ".join(depends)
    fields["Provides"] = fields.get("Provides", "") + f", {NDK_PACKAGE} (= {NDK_VERSION})"
    for key in ("Conflicts", "Replaces"):
        ensure(key in fields, f"base control lacks {key}")
        fields[key] += f", {NDK_PACKAGE}"
    ensure(fields["Version"] == args.version, "version control field synthesis failed")
    ensure(f"{NDK_PACKAGE} (= {NDK_VERSION})" in fields["Provides"], "unified package does not provide the merged NDK package")
    ensure(all(NDK_PACKAGE in [part.strip().split(" ", 1)[0] for part in fields[key].split(",")] for key in ("Conflicts", "Replaces")), "merged NDK package is not covered by Conflicts/Replaces")
    ensure(set(EXTERNAL_DEPENDS) <= set(depends), "one or more required r17-r20 dependencies are missing")
    fields["Description"] = (
        "Unified LLVM 24, Rust 1.102, mold 3 and Android NDK for native Termux\n"
        "Includes the Android NDK, plus Vulkan FP16/INT8 and cooperative matrix smoke\n"
        "and a native llama.cpp Vulkan configure helper. GPU drivers are not included."
    )
    fields["Installed-Size"] = command(du, "-sk", main_root, cwd=work, env=env, capture=True).split()[0]

    # r20 release documents and provenance are first-class payload members.
    doc_root = main_root / "share/doc/llvm-rust-system"
    copyright_source = SCRIPT_DIR.parent / "copyright"
    ensure(copyright_source.is_file(), f"missing copyright source: {copyright_source}")
    provenance_bytes = write_provenance(args.version, inputs)
    for relative in ("share/doc/llvm-rust-system/copyright", "share/doc/llvm-rust-system/provenance.json"):
        ensure(not os.path.lexists(main_root / relative), f"release document already exists: {relative}")
    copy_payload_file(copyright_source, doc_root / "copyright", 0o644)
    (doc_root / "provenance.json").write_bytes(provenance_bytes)
    (doc_root / "provenance.json").chmod(0o644)
    additions[REL + "/share/doc/llvm-rust-system/copyright"] = sha(doc_root / "copyright", "md5")
    additions[REL + "/share/doc/llvm-rust-system/provenance.json"] = sha(doc_root / "provenance.json", "md5")

    manifest = dict(main_manifest)
    manifest.update(ndk_manifest)
    manifest[REL + "/" + CXX] = sha(ndk_cxx, "md5")
    manifest.update(additions)
    (stage / "DEBIAN/control").write_text(render_control(fields))
    (stage / "DEBIAN/md5sums").write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(manifest.items())))
    (stage / "DEBIAN").chmod(0o755)

    final_roster = path_roster(main_root)
    verify_manifest_coverage(main_root, manifest, final_roster)
    link_counts, link_dependencies = audit_links(main_root, final_roster)
    ensure(link_dependencies <= {item.split(" ", 1)[0] for item in depends}, "final symlink provider is missing from Depends")
    command(md5sum, "-c", "--quiet", "DEBIAN/md5sums", cwd=stage, env=env)
    ensure(additions[REL + "/bin/llvm-llama-vulkan-configure"] == sha(main_root / "bin/llvm-llama-vulkan-configure", "md5"), "final r18 helper md5 mismatch")
    ensure("lua54" in depends and "tree-sitter" in depends, "r19/r20 dependencies not present")
    ensure((doc_root / "copyright").is_file() and (doc_root / "provenance.json").is_file(), "r20 release documents are missing")

    symlinks = symlink_roster(main_root, final_roster)
    receipt = {
        "schema_version": 1,
        "stage_status": "PASS",
        "version": args.version,
        "inputs": inputs,
        "fixture_sha256": fixture_hashes,
        "cxx_repair": {
            "ndk_path": CXX,
            "prior_ndk_symlink": prior_cxx_target,
            "source_package": inputs["old_ndk"]["version"],
            "sha256": sha(ndk_cxx),
            "mode": oct(cxx_mode),
        },
        "llama_configure": {"r17_md5": old_md5, "r18_md5": new_helper_md5},
        "payload": {
            "regular_files": len(manifest),
            "symlinks": len(symlinks),
            "symlink_providers": link_counts,
            "md5sums_sha256": sha(stage / "DEBIAN/md5sums"),
            "control_sha256": sha(stage / "DEBIAN/control"),
            "symlinks_sha256": hashlib.sha256(json_bytes(symlinks)).hexdigest(),
            "added_files_sha256": {name[len(REL) + 1 :]: sha(main_root / name[len(REL) + 1 :]) for name in additions},
        },
        "control": fields,
        "assertions": [
            "pinned main/NDK/old-NDK archive checksums and package identities",
            "base main and NDK md5sums cover each regular payload member exactly",
            "main and NDK payload paths are disjoint",
            "old NDK C++ DSO is a regular file with the pinned SHA-256",
            "r17 NDK/Vulkan payload additions are present and manifest-covered",
            "r18 llama configure helper enables LLAMA_BUILD_SERVER",
            "r19 lua54 and r20 tree-sitter dependencies are present",
            "r20 copyright and provenance documents are manifest-covered",
            "symlink providers, control dependencies, and payload roster are closed",
        ],
    }
    write_json(work / "stage-receipt.json", receipt)
    print(f"STAGE_UNIFIED_OK {len(manifest)} regular files {len(symlinks)} symlinks; receipt={work / 'stage-receipt.json'}", flush=True)
    return stage


def verify_stage_receipt(stage: Path, work: Path, md5sum: Path, env: dict[str, str]) -> tuple[dict[str, object], dict[str, str]]:
    receipt_path = work / "stage-receipt.json"
    ensure(receipt_path.is_file(), f"stage receipt missing: {receipt_path}")
    receipt = json.loads(receipt_path.read_text())
    ensure(receipt.get("stage_status") == "PASS", "stage receipt is not PASS")
    ensure(receipt.get("version") == read_control(stage).get("Version"), "stage version differs from receipt")
    ensure(receipt["payload"]["control_sha256"] == sha(stage / "DEBIAN/control"), "stage control changed after receipt")
    ensure(receipt["payload"]["md5sums_sha256"] == sha(stage / "DEBIAN/md5sums"), "stage md5sums changed after receipt")
    command(md5sum, "-c", "--quiet", "DEBIAN/md5sums", cwd=stage, env=env)
    root = stage / REL
    roster = path_roster(root)
    verify_manifest_coverage(root, parse_manifest(stage), roster)
    links = symlink_roster(root, roster)
    ensure(receipt["payload"]["symlinks_sha256"] == hashlib.sha256(json_bytes(links)).hexdigest(), "stage symlink roster changed after receipt")
    ensure(receipt["payload"]["regular_files"] == len(parse_manifest(stage)) and receipt["payload"]["symlinks"] == len(links), "stage roster counts changed after receipt")
    return receipt, roster


def archive_package(args: argparse.Namespace, env: dict[str, str], dpkg_deb: Path, md5sum: Path) -> Path:
    work, output = args.work_dir, args.output_dir
    stage = work / "stage-unified"
    final = output / f"{PACKAGE}_{args.version}_aarch64.deb"
    pending = final.with_name(final.name + ".partial")
    extracted = work / "extracted-final"
    ensure(stage.is_dir(), f"stage missing: {stage}")
    receipt, _ = verify_stage_receipt(stage, work, md5sum, env)
    ensure(receipt["version"] == args.version, "requested archive version differs from stage receipt")
    ensure(not any(os.path.lexists(path) for path in (final, pending, extracted, Path(str(final) + ".sha256"), work / "archive-receipt.json")), "archive output exists; refusing to overwrite")
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    command(dpkg_deb, "--root-owner-group", "-Zzstd", "-z3", "--threads-max=3", "--build", stage, pending, cwd=work, env=env)
    command(dpkg_deb, "-R", pending, extracted, cwd=work, env=env)
    ensure(read_control(extracted) == read_control(stage), "archive control differs from staged control")
    ensure(parse_manifest(extracted) == parse_manifest(stage), "archive md5 manifest differs from staged manifest")
    command(md5sum, "-c", "--quiet", "DEBIAN/md5sums", cwd=extracted, env=env)
    staged_root, extracted_root = stage / REL, extracted / REL
    staged_roster, extracted_roster = path_roster(staged_root), path_roster(extracted_root)
    ensure(staged_roster == extracted_roster, "archive payload path/type roster differs from stage")
    ensure(symlink_roster(staged_root, staged_roster) == symlink_roster(extracted_root, extracted_roster), "archive symlink targets differ from stage")
    audit_links(extracted_root, extracted_roster)
    extracted_cxx = extracted_root / CXX
    ensure(not extracted_cxx.is_symlink() and sha(extracted_cxx) == CXX_SHA256, "archived libc++ DSO failed its identity check")
    helper = extracted_root / "bin/llvm-llama-vulkan-configure"
    ensure(sha(helper) == FIXTURE_SHA256["llvm-llama-vulkan-configure"] and helper.stat().st_mode & 0o111, "archive contains the wrong llama configure helper")
    ensure((extracted_root / "share/doc/llvm-rust-system/copyright").is_file(), "archive lacks copyright")
    ensure((extracted_root / "share/doc/llvm-rust-system/provenance.json").is_file(), "archive lacks provenance")

    archive_sha = sha(pending)
    archive_bytes = pending.stat().st_size
    pending.replace(final)
    Path(str(final) + ".sha256").write_text(f"{archive_sha}  {final.name}\n")
    archive_receipt = {
        "schema_version": 1,
        "archive_status": "PASS",
        "version": args.version,
        "archive": str(final),
        "sha256": archive_sha,
        "bytes": archive_bytes,
        "stage_receipt_sha256": sha(work / "stage-receipt.json"),
        "payload_files": len(staged_roster),
        "regular_files": len(parse_manifest(stage)),
        "symlinks": sum(kind == "symlink" for kind in staged_roster.values()),
        "host_installation_attempted": False,
        "checks": [
            "archive control equals staged control",
            "archive md5sums equals staged md5sums and verifies",
            "archive payload path/type roster and symlink targets equal stage",
            "recovered libc++ DSO and llama helper match pinned files",
            "copyright and provenance are present",
        ],
    }
    write_json(work / "archive-receipt.json", archive_receipt)
    print(f"ARCHIVE_UNIFIED_OK {final} {archive_sha} {archive_bytes} bytes; receipt={work / 'archive-receipt.json'}", flush=True)
    return final


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-main-deb", default=os.environ.get("BASE_MAIN_DEB"), help="base llvm-rust-system .deb (or BASE_MAIN_DEB)")
    parser.add_argument("--base-ndk-deb", default=os.environ.get("BASE_NDK_DEB"), help="base llvm-rust-system-ndk .deb (or BASE_NDK_DEB)")
    parser.add_argument("--old-ndk-deb", default=os.environ.get("OLD_NDK_DEB"), help="older NDK .deb supplying regular libc++_shared.so (or OLD_NDK_DEB)")
    parser.add_argument("--version", default=os.environ.get("VERSION"), help="output Debian package version (or VERSION)")
    parser.add_argument("--work-dir", help="private stage/receipt directory; default: ~/toolchain-deb-out/unified-<VERSION>")
    parser.add_argument("--output-dir", help="archive output directory; default: --work-dir")
    parser.add_argument("--phase", choices=("stage", "archive", "all"), default="all", help="run a receipt-bound phase (default: all)")
    parser.add_argument("--dry-run", action="store_true", help="verify pinned inputs and print the plan without creating files or archives")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    required = {
        "--base-main-deb": args.base_main_deb,
        "--base-ndk-deb": args.base_ndk_deb,
        "--old-ndk-deb": args.old_ndk_deb,
        "--version": args.version,
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        parser.error("provide " + ", ".join(missing) + " or their matching environment variables")
    validate_version(args.version)
    try:
        args.base_main_deb = Path(args.base_main_deb).expanduser().resolve(strict=True)
        args.base_ndk_deb = Path(args.base_ndk_deb).expanduser().resolve(strict=True)
        args.old_ndk_deb = Path(args.old_ndk_deb).expanduser().resolve(strict=True)
    except FileNotFoundError as error:
        parser.error(str(error))
    default_work = Path(os.environ.get("UNIFIED_WORK_DIR", Path.home() / "toolchain-deb-out" / f"unified-{args.version}"))
    args.work_dir = Path(args.work_dir or default_work).expanduser().absolute()
    args.output_dir = Path(args.output_dir or os.environ.get("UNIFIED_OUTPUT_DIR", args.work_dir)).expanduser().absolute()
    package_path = args.output_dir / f"{PACKAGE}_{args.version}_aarch64.deb"
    if args.dry_run:
        try:
            env = {**os.environ, "PATH": f"{PREFIX}/bin:/system/bin", "LANG": "C"}
            dpkg_deb = PREFIX / "bin/dpkg-deb"
            ensure(dpkg_deb.is_file(), f"dpkg-deb unavailable: {dpkg_deb}")
            inputs, fixtures = validate_inputs(args, dpkg_deb, env)
            ensure(not os.path.lexists(package_path), f"output archive already exists: {package_path}")
            print("DRY_RUN_OK pinned inputs and fixtures verified; no files written")
            for name, item in inputs.items():
                print(f"  {name}: {item['package']} {item['version']} sha256={item['sha256']}")
            print(f"  target: {PACKAGE} {args.version} -> {package_path}")
            print(f"  phase: {args.phase}; work-dir: {args.work_dir}")
            print(f"  fixtures: {len(fixtures)} pinned files; C++ DSO recovery SHA-256={CXX_SHA256}")
            print("  plan: merge main+NDK; repair libc++; apply r18-r22 revisions (tree-sitter/lua54, docs, mold-wrapper); stage receipt; archive/extract verification")
            return 0
        except (OSError, RuntimeError, subprocess.CalledProcessError, tarfile.TarError) as error:
            print(f"DRY_RUN_FAILED: {error}", file=os.sys.stderr)
            return 1

    try:
        env = {
            **os.environ,
            "PATH": f"{PREFIX}/bin:/system/bin",
            "HOME": str(args.work_dir / "home"),
            "TMPDIR": str(args.work_dir / "tmp"),
            "PREFIX": str(PREFIX),
            "LANG": "C",
            "ANDROID_ROOT": "/system",
        }
        dpkg_deb, md5sum, du = (PREFIX / "bin/dpkg-deb", PREFIX / "bin/md5sum", PREFIX / "bin/du")
        for tool in (dpkg_deb, md5sum, du):
            ensure(tool.is_file(), f"required Termux tool missing: {tool}")
        # dpkg-deb needs HOME and TMPDIR to exist before it can read control fields.
        args.work_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        (args.work_dir / "home").mkdir(exist_ok=True, mode=0o700)
        (args.work_dir / "tmp").mkdir(exist_ok=True, mode=0o700)
        inputs, fixtures = validate_inputs(args, dpkg_deb, env)
        if args.phase in ("stage", "all"):
            stage_package(args, inputs, fixtures, env, dpkg_deb, md5sum, du)
        if args.phase in ("archive", "all"):
            archive_package(args, env, dpkg_deb, md5sum)
        return 0
    except (OSError, RuntimeError, subprocess.CalledProcessError, tarfile.TarError, KeyError, ValueError) as error:
        print(f"ASSEMBLY_FAILED: {error}", file=os.sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
