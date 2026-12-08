# Release notes — unified package `-20` … `-24`

Package versions:

- `llvm-rust-system` `24.0.0git+rust1.102.0+mold3.0.0-20`
- `llvm-rust-system` `24.0.0git+rust1.102.0+mold3.0.0-21`
- `llvm-rust-system` `24.0.0git+rust1.102.0+mold3.0.0-24`

## `-20` — merge the NDK and Vulkan tooling into the main package

- **One package now contains LLVM 24, Rust 1.102, mold 3.0.0, and Android NDK 30.0.15729638-beta2.** The control metadata provides `llvm-rust-system-ndk` at the merged NDK version and declares `Conflicts`/`Replaces` for the old split package. Installing the unified package with `apt` removes the old `llvm-rust-system-ndk`; do not install a second NDK `.deb` alongside it.
- The NDK sysroot's `libc++_shared.so` libraries are packaged as real files, not links back to a build-host tree. The extracted payload contains the aarch64, arm, i686, riscv64, and x86_64 Android sysroot copies.
- `Depends` now includes `lua54` and `tree-sitter`, plus the Vulkan/build dependencies: `shaderc (>= 2026.4-1)`, `vulkan-headers (>= 1.4.369)`, `vulkan-loader-android`, `cmake`, `ninja`, `yasm`, `make`, `libprotobuf`, and `libevent` (along with the remaining runtime dependencies recorded in `DEBIAN/control`).
- Added the Vulkan matrix smoke payload: `bin/llvm-vulkan-matrix-check`, `libexec/llvm-rust-system/vulkan-matrix-check`, and `share/llvm-rust-system/vulkan/` shaders/fixtures for FP16, INT8, and cooperative-matrix checks. Also added `bin/llvm-llama-vulkan-configure` for native Termux llama.cpp Vulkan configuration. The Mali FP16/INT8/cooperative-matrix checks were CPU/GPU-compared across six tested specifications; this does not imply support on GPUs lacking the required Vulkan features.
- Added package documentation under `share/doc/llvm-rust-system/`, including `VULKAN-LLAMA.txt`, `copyright`, and `provenance.json`. The provenance records the package version, source revisions, and NDK release version.

## `-21` — add mold runtime wrapper

- Added `lib/mold-wrapper.so`, the mold 3 shim used by `mold -run`.
- Keeps the unified NDK/Vulkan layout and dependency contract from `-20`; no separate NDK asset is required.

## Source revisions recorded for `-21`

| Component | Revision |
|---|---|
| LLVM project | `f119696045a45cd91fe68b0b659928f1879e21e0` |
| Rust | `1a70eb840fb8121ed6a80998b2c2d229a4db001a` |
| mold | `84882dcf3a014be860bdbb0bacf01c02477f4825` |
| Android NDK | `30.0.15729638-beta2` (release version) |

## Upgrade and known boundaries

Install the single main package, for example:

```bash
apt install -y ./llvm-rust-system_24.0.0git+rust1.102.0+mold3.0.0-21_aarch64.deb
```

APT resolves the declared conflicts/replacements and removes the old `llvm-rust-system-ndk` split package. `riscv64` Rust `std` is not included. The upstream full `check-llvm` regression suite has not been run; targeted LLVM/Rust/Vulkan gates are not a claim of full upstream-suite coverage.

## `-22` — relocated mold wrapper

- `lib/mold-wrapper.so` 的 RUNPATH 由构建树路径改为 `$ORIGIN:/data/data/com.termux/files/usr/lib`；
  `mold -run` 与 `LD_PRELOAD` 冒烟通过。

## `-23` — repository-reproducible replay + provenance update

- 用 `packaging/unified/assemble-unified.py` 从 -16 主包 + -4 NDK 重放，产出与 -22 除
  `copyright`/`provenance.json` 外逐文件一致的载荷；`copyright` 组件来源更新为
  LLVM 24 f119696、Rust 1.102 1a70eb840、mold 3.0.0 84882dc、NDK r30 beta2。

## `-24` — lld AArch64 PT_TLS alignment fix

- 修复 `bin/llvm`（lld 多调用驱动）在 `-fno-emulated-tls` 下把 PT_TLS 对齐留成 4 的问题；
  重新应用 `packaging/patches/0001-lld-tls.patch`（LLVM 24 上下文）并重建 lld。
- `--extract --smoke`：default 与 mold 两条 TLS 路径均为 align=0x40 且运行通过；
  其他载荷与 -23 一致（仅 `bin/llvm` 与 `provenance.json` 变化）。
