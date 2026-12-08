# Unified LLVM/Rust/NDK package assembly

`assemble-unified.py` replaces the tree-out r17 → r18 → r19 → r20 repack chain with one receipt-bound entry point. It combines the pinned LLVM/Rust main package and NDK package, recovers the ARM64 `libc++_shared.so` file from the older NDK archive, then applies the Vulkan additions, llama-cli configure correction, Lua/tree-sitter dependencies, copyright, and provenance updates. It has separate `stage` and `archive` phases; the archive phase verifies a fresh extraction. It never installs a package.

The payload inputs are pinned in the script by SHA-256 and package identity. CLI options override environment variables of the same uppercase name. `VERSION` is required; the recorded target is the -20 package version below.

## Recorded inputs and local paths

These files currently exist on the source Termux host:

| Variable | Package/version | Current path | SHA-256 |
|---|---|---|---|
| `BASE_MAIN_DEB` | `llvm-rust-system` `24.0.0git+rust1.102.0+mold3.0.0-16` | `/data/data/com.termux/files/home/toolchain-deb-out/r16-runtime.jdNI6emT/llvm-rust-system_24.0.0git+rust1.102.0+mold3.0.0-16_aarch64.deb` | `6426ccd3fefc8771be57e49f82276f5d71e0dea26dd490e3b211e54d24245e1a` |
| `BASE_NDK_DEB` | `llvm-rust-system-ndk` `30.0.15729638-beta2+llvm24.0.0-4` | `/data/data/com.termux/files/home/toolchain-deb-out/llvm-rust-system-ndk_30.0.15729638-beta2+llvm24.0.0-4_aarch64.deb` | `84016a48b961cf40427f98010f25bc2eaec2be4c2e3bc131e610b4be9b4ccd91` |
| `OLD_NDK_DEB` | `llvm-rust-system-ndk` `30.0.15729638-beta2+llvm24.0.0-3` | `/data/data/com.termux/files/home/toolchain-deb-out/llvm-rust-system-ndk_30.0.15729638-beta2+llvm24.0.0-3_aarch64.deb` | `8509c63d8ff6822ceb2975504b660a891a67ebe6b771c4328a1009c92daae8e6` |

The recovered member is `opt/android-ndk/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so`; its required SHA-256 is `d61556e59b9c7296e4c673bae900ccc6b5784391bef0e8acfea59e8f14458489`. The script checks the archive identity, the member's regular-file type, its bytes, and the broken NDK symlink it replaces.

`VERSION=24.0.0git+rust1.102.0+mold3.0.0-20` is the recorded target. The earlier sequential artifacts are useful comparison points, not output promises for this direct assembly (the generated provenance now names the direct -16/-4 inputs and this assembler):

| Sequential artifact | SHA-256 |
|---|---|
| -17: `r17-unified.0RxoKlmG/llvm-rust-system_24.0.0git+rust1.102.0+mold3.0.0-17_aarch64.deb` | `26351a2e138dc036e1474fc70ec244b407de21366c7f80262b435edd54581966` |
| -18: `r18-unified.bh0abN0H/llvm-rust-system_24.0.0git+rust1.102.0+mold3.0.0-18_aarch64.deb` | `d1f9bf1f833fc35b624d0be49520ca2a669223cd19ddcf63955608dde20a7a76` |
| -19: `r19-luadep.Zq3mN0pA/llvm-rust-system_24.0.0git+rust1.102.0+mold3.0.0-19_aarch64.deb` | `ac39561e765c63bb035bc37876077e5f10d579a7cd851b9b976f15d28c34da20` |
| -20: `r20-packready.T7vQ2xLm/llvm-rust-system_24.0.0git+rust1.102.0+mold3.0.0-20_aarch64.deb` | `a8e70181c3a735f72407bb87cd16bfdd20aca759734bd521b05b53f171efe087` |

## External package dependencies

The unified control file carries forward the base LLVM and NDK dependency closure and includes these providers:

- `lua54`, `tree-sitter`
- `shaderc (>= 2026.4-1)`, `vulkan-headers (>= 1.4.369)`, `vulkan-loader-android`
- `cmake`, `ninja`
- `yasm`, `make`, `libprotobuf`, `libevent` (carried from the NDK split package)

The NDK split package's unversioned `python` dependency is omitted because the main package already declares the Python version range. The dependency list is assembled from the input controls plus the above additions, not replaced with this abbreviated list.

## Dry-run and build

From the repository root, set the three recorded input paths and output version. The dry-run verifies the archive SHA-256s, package identities, and all checked-in fixture hashes; it does not create a work directory, stage tree, or archive.

```bash
cd /data/data/com.termux/files/home/termux-llvm-rust-mold
export BASE_MAIN_DEB=/data/data/com.termux/files/home/toolchain-deb-out/r16-runtime.jdNI6emT/llvm-rust-system_24.0.0git+rust1.102.0+mold3.0.0-16_aarch64.deb
export BASE_NDK_DEB=/data/data/com.termux/files/home/toolchain-deb-out/llvm-rust-system-ndk_30.0.15729638-beta2+llvm24.0.0-4_aarch64.deb
export OLD_NDK_DEB=/data/data/com.termux/files/home/toolchain-deb-out/llvm-rust-system-ndk_30.0.15729638-beta2+llvm24.0.0-3_aarch64.deb
export VERSION='24.0.0git+rust1.102.0+mold3.0.0-20'

python3 packaging/unified/assemble-unified.py --help
python3 packaging/unified/assemble-unified.py --dry-run
```

Default work/output root is `~/toolchain-deb-out/unified-${VERSION}`, outside the checkout. To choose a new isolated root explicitly:

```bash
WORK="$HOME/toolchain-deb-out/unified-${VERSION}"
python3 packaging/unified/assemble-unified.py --phase stage --work-dir "$WORK"
python3 packaging/unified/assemble-unified.py --phase archive --work-dir "$WORK"
# Or run both phases in one invocation:
# python3 packaging/unified/assemble-unified.py --phase all --work-dir "$WORK"
```

The stage phase writes `stage-unified/`, `ndk-exact/`, and `stage-receipt.json`. The archive phase requires that receipt, writes the `.deb` plus `.sha256`, extracts the archive to `extracted-final/`, rechecks control, md5sums, payload types, symlink targets, and the recovered C++ DSO, then writes `archive-receipt.json`. Existing stage, archive, and receipt paths are refused rather than overwritten. Do not run the build phases against a work directory owned by another attempt.

## Acceptance commands

Run these on the package archive produced by `--phase archive`; these are not part of `--dry-run`. Use a new scratch directory for every run. `M` below is the extracted Termux prefix directory, not the `.deb` extraction root.

```bash
WORK="$HOME/toolchain-deb-out/unified-${VERSION}"
DEB="$WORK/llvm-rust-system_${VERSION}_aarch64.deb"
QA="$HOME/.hermes/cache/scratch/unified-${VERSION}-qa"  # must not exist
EXTRACT="$QA/extracted"
mkdir -p "$QA"
dpkg-deb -R "$DEB" "$EXTRACT"
M="$EXTRACT/data/data/com.termux/files/usr"

bash packaging/unified/scripts/verify-cpu-ndk.sh \
  "$M" "$QA/cpu-ndk" packaging/unified/fixtures
bash packaging/unified/scripts/rust-llvm-relation.sh \
  "$M" "$QA/rust-llvm" packaging/unified/fixtures

# Simulation only; the live dpkg status is read, while APT receives a private copy.
# The source status must contain the original split main + NDK package stanzas.
python3 packaging/unified/scripts/simulate-rollback.py \
  --candidate-deb "$DEB" \
  --rollback-main-deb "$BASE_MAIN_DEB" \
  --rollback-ndk-deb "$BASE_NDK_DEB" \
  --work-dir "$QA/rollback"
```

For native Vulkan runtime acceptance, call `llvm-vulkan-matrix-check` on a device whose Vulkan 1.3 driver advertises the required cooperative-matrix and memory-model features. The helper returns nonzero for missing capability or runtime/numerical failures; that is not replaceable with a compiler-only shader check. `llvm-llama-vulkan-configure` configures a local llama.cpp tree with `llama-cli` enabled and does not fetch models or alter GPU drivers.

## Fixture inventory

The requested test sources are in `fixtures/`: `vk-matrix.comp`, `vk-matrix-smoke.c`, `VULKAN.txt`, `llvm-llama-vulkan-configure`, `llvm-vulkan-matrix-check`, `ndk-dynamic-cxx.cc`, `rust-smoke.rs`, and `driver-probe.rs`. `doc.rs`, the original r17 configure helper, four `.spvasm`/`.spv` shader pairs, and the pinned `vulkan-matrix-check` executable are also retained because the Rust/NDK checks and the r17 package payload consume them. The three validation programs are in `scripts/`; their candidate, QA, prefix, and fixture locations are arguments or environment overrides rather than r20 work-directory constants.

## Known boundaries

- The package does not add the `riscv64-linux-android` Rust standard library. Rust relation checks cover the four shipped Rust std targets; this does not negate the NDK's RISC-V C++ cross-link probe.
- Some shipped tools/test binaries have compile-time absolute Termux-prefix RPATHs. Testing a fresh extraction therefore requires PRoot to bind the extracted prefix at `/data/data/com.termux/files/usr`; do not “fix” the host prefix or silently use its libraries as proof of candidate closure.
- The Vulkan matrix runner requires suitable real GPU/driver capabilities. The package does not install or modify GPU drivers, and API/extension advertisement alone is not runtime acceptance.
- This workflow only assembles and verifies local package bytes. It does not build LLVM/Rust/mold sources, install the `.deb`, or publish it.

## Hardlinks cannot be created in the Android app sandbox

Measured in the Termux app domain as a non-root user: `ln` / `link(2)` returns
`EACCES` (Permission denied) in `$HOME`, its subdirectories, `$PREFIX/tmp` and
`$PREFIX/libexec`. Hardlinks are not creatable here and are never silently
turned into symlinks.

When extracting an archive that carries hardlink members, GNU tar fails with
`Cannot hard link to ...: Permission denied`, exits 2 and does not create the
member; Python `tarfile` silently falls back to copying (two independent
inodes). Packaging therefore uses copies or symlinks only: scoped symlinks for
in-payload aliases, `.deb` + `.sha256` + manifests/logs for evidence, never an
extracted tree as the retained artifact.

## LLVM lld TLS rebuild (post-assembly step for -24+)

`assemble-unified.py` starts from the -16 main package. When the LLVM binary itself must be
rebuilt (for example the AArch64 PT_TLS alignment fix in `packaging/patches/0001-lld-tls.patch`):

1. apply the patch to `lld/ELF/Writer.cpp` of the self-boot source tree;
2. rebuild with a clean loader environment (`env -u LD_LIBRARY_PATH -u LD_PRELOAD`), target `bin/llvm`;
3. `patchelf --set-rpath '$ORIGIN/../lib:/data/data/com.termux/files/usr/lib' bin/llvm`;
4. replace `bin/llvm` in the previous package with a control/md5/version-only repack
   (see the `r24` work receipt), then run `tools/verify-release.sh --extract --smoke`.

The driver wrappers under the build tree (`driver/clang`, `driver/clang++`) must point at a
working same-revision clang; they are build plumbing and are not part of the package.
