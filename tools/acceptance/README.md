# LLVM/Rust/Vulkan acceptance tools

This directory is a reusable copy of the LLVM 24, Rust 1.102, NDK, and Vulkan acceptance material used for the unified package. The copied Python gates and fixtures retain their original assertions. The only copied-script path adaptation is `verify-llama.sh`, which now accepts `PREFIX_EXTRACT LLAMA_SOURCE QA_DIR` instead of assuming an `extracted-final` tree beside itself; its test assertions are unchanged.

Three support modules are included because the copied gates import them (`verify_extras.py` → `extras_payload.py` → `assemble_candidate.py`, and the NDK wrapper gates → `ndk_wrappers.py`). `fixtures/doc.rs` is also included because `rust-llvm-relation.sh` invokes it for the rustdoc check. On this machine the r18 `fixtures/` directory did not contain the Vulkan matrix sources; `vk-matrix.comp`, `vk-matrix-smoke.c`, `VULKAN.txt`, and `llvm-vulkan-matrix-check` were copied from the corresponding r17 fixture directory. The r18 copies of `llvm-llama-vulkan-configure`, `ndk-dynamic-cxx.cc`, and `rust-smoke.rs` were used where present.

## Gates and evidence

| Gate | What it checks |
|---|---|
| `verify_native.py --layer runtime` | Candidate native C/C++ compiler/linker, sanitizers, fuzzer, builtins, OpenMP, ThinLTO, and profile runtime. `run-all.sh` selects `runtime` so it does not repeat the separate tooling layer. |
| `verify_tooling.py` | The selected command-line and API behaviors. `run-all.sh` selects `multicall`, `clang-frontends`, `interpreter-ffi`, `debuginfod`, `fortran`, `bolt`, and `spirv-tools`. |
| `verify_expanded.py` | Restored backend assembly/codegen, recovered tools, MLIR, and Polly against a complete LLVM source tree. |
| `verify_extras.py` | Z3 CLI/SDK, MLIR Python, device libraries, and MLIR runner paths. Its `runners` case includes a Vulkan runner and is not a no-GPU check. |
| `verify_ndk.py` | Candidate NDK wrappers, target/API selection, include/link input provenance, and absence of cross-binary RPATH/RUNPATH. |
| `verify-cpu-ndk.sh` | An independent CPU/native plus five-ABI dynamic-C++ consumer check; this script constructs its own PRoot invocations. |
| `rust-llvm-relation.sh` | Rustc-to-package-LLVM loader mapping, Rust private-driver link, dynamic std, offline Cargo, mold, rustdoc, and Rust tooling. |
| `verify_inventory_merged.py` | Combined-package inventory semantics and linker ownership of the LLVM/MLIR/Clang/LLDB DSOs. Run separately from the old standalone inventory case. |
| `build-vulkan-matrix.sh` | Build-only: candidate `clang` compiles `vk-matrix-smoke.c`; `glslc` compiles the four matrix SPIR-V variants. It does **not** execute the binary or touch a GPU. |
| `verify-llama.sh` | Native llama.cpp Vulkan configure and shader-generator build, with outputs redirected to `QA_DIR`; it does not run a GPU workload. |

### Deliberate tooling exclusions

`run-all.sh` does not select `verify_tooling.py --case inventory`: that case requires the bin directory to equal `included_bin_entries`, which is the base LLVM package inventory and is therefore the wrong equality for the merged LLVM+Rust+NDK package. `verify_inventory_merged.py` instead requires every base entry to exist and checks the exact declared merged extras.

It also excludes `--case lldb-scripting`. That case is a separate Lua/Python scripting-interpreter integration (including the candidate LLDB Python bindings), not a general command-line tooling check; run it explicitly when its Lua and Python host environment is prepared:

```bash
python3 tools/acceptance/verify_tooling.py "$PREFIX" \
  --tmp "$QA_DIR/lldb-scripting" --source "$LLVM_SOURCE" --case lldb-scripting
```

The merged extra set is fixed in `verify_inventory_merged.py`: `cargo`, `cargo-clippy`, `cargo-fmt`, `cargo-miri`, `clippy-driver`, `miri`, `rust-analyzer`, `rust-gdb`, `rust-gdbgui`, `rust-lldb`, `rustc`, `rustdoc`, `rustfmt`; `ndk-build`, `ndk-gdb`, `ndk-stack`, `ndk-which`; `llvm-llama-vulkan-configure`; and `llvm-vulkan-matrix-check`. The task note calls this “Rust 12 + NDK 4 + 2 = 19”; the arithmetic is inconsistent, and the observed -20 package has **13 Rust names** (including `cargo-miri`), four NDK names, and two helpers: 19 total. The verifier keeps all 19 observed names rather than silently dropping one.

The NDK package contains RISC-V compiler wrappers, but the Rust package does **not** contain `riscv64` Rust `std`. The Rust relation check covers the four present Rust std targets only; it makes no RISC-V Rust-std claim.

## Running

`PREFIX_EXTRACT` may be either the extracted root (for example, `.../extracted-final`) or the direct prefix `.../extracted-final/data/data/com.termux/files/usr`. `QA_DIR` must be outside this repository and preferably short:

```bash
EXTRACT=/path/to/extracted-final
QA_DIR="$HOME/.hermes/cache/scratch/llvm-acceptance-run"
LLVM_SOURCE=/path/to/pinned/llvm-project
HOST_PREFIX=/data/data/com.termux/files/usr

# Default sequence; NDK is optional and is not included by default.
GATES=native,tooling,expanded,extras,rust-llvm-relation \
  bash tools/acceptance/run-all.sh "$EXTRACT" "$QA_DIR"

# Add the optional NDK wrapper + CPU/five-ABI gate.
GATES=native,tooling,ndk,rust-llvm-relation \
  bash tools/acceptance/run-all.sh "$EXTRACT" "$QA_DIR-ndk"

# The merged inventory is a separate gate.
python3 tools/acceptance/verify_inventory_merged.py "$EXTRACT"

# Cheap focused multicall invocation; --source is required by the copied CLI,
# although this case itself does not read source files.
python3 tools/acceptance/verify_tooling.py "$EXTRACT/data/data/com.termux/files/usr" \
  --tmp "$QA_DIR/multicall" --source "$LLVM_SOURCE" --case multicall

# Build artifacts only; glslc is an external Termux dependency and can be passed explicitly.
bash tools/acceptance/build-vulkan-matrix.sh "$EXTRACT" "$QA_DIR" "$HOST_PREFIX/bin/glslc"
```

`LLVM_SOURCE` must be a complete source checkout for `expanded` and `extras`; a prefix or build/install tree is not a substitute. `HOST_PREFIX` must provide the host Python used by the extras Python-binding case. `GATES` accepts comma- or space-separated subsets of `native`, `tooling`, `expanded`, `extras`, `ndk`, and `rust-llvm-relation` (`rust` is an alias). The execution order is fixed regardless of the order in `GATES`. The `extras` gate includes Vulkan-runner work; omit it when GPU/Vulkan runtime tests are prohibited. The build-only Vulkan script above is safe for a compile-only check.

### PRoot and temporary-path boundary

Some candidate executables have absolute Termux-prefix RPATH/RUNPATH entries. Passing an extracted path as a command-line argument does not relocate those paths: without isolation, `/data/data/com.termux/files/usr/lib` can resolve to the currently installed package instead of the candidate. For full acceptance, run in a prepared PRoot where the candidate prefix (or a merged overlay containing the candidate files and declared external dependencies) is visible at `/data/data/com.termux/files/usr`; keep host-only tools such as Python available through a separate host-prefix mount and set `HOST_PREFIX` accordingly. A bare bind of a package-only extraction can hide external Depends libraries, so make those providers available as well. Do not claim candidate-layout coverage from a run whose `linker64 --list` output points at an unrelated installed LLVM.

The `llvm-lit` smoke in `verify_native.py` creates an AF_UNIX forkserver socket below `TMPDIR`. Keep `QA_DIR`/`TMPDIR` shorter than the platform's `sockaddr_un.sun_path` limit; do not nest it under a long extraction or repository path. `verify_native.py` uses its `--tmp` root directly for that lit scratch path.

## File SHA-256 manifest

SHA-256 values below are for the delivered copies in this directory. `verify-llama.sh` is the sole path-adapted copy; its digest is for the adapted file. The other entries listed here are byte-for-byte source copies.

| Delivered file | SHA-256 |
|---|---|
| `assemble_candidate.py` | `64e31541ace9545fa195c9820c4f11169a64e33534c8ef851ce92a26c057cd27` |
| `compat_entries.py` | `67a88dd91cfaead398d65e81c9eeed879f430484d2a9cbef28733c3ea0fbc7e2` |
| `extras_payload.py` | `1bf044918be4565b8227e8ec101174818d92bd63d011640d31119587a6332879` |
| `ndk_wrappers.py` | `82f07e035c600effff8b0dad2edba4736ec5bbc242d64725ed09a68b44d13638` |
| `verify_expanded.py` | `fbaf8051d2c259aa41a98362aaa426a1e15788bedd87fa76e8e100fd5591e452` |
| `verify_extras.py` | `4ab482155aedb0292af39c81b97c06d2dc1bf034e4f7a9f5f78c4d59217bd651` |
| `verify_native.py` | `be14bbc188b61e7a4c80cd270190f4a65e617b8d47475146bc1db8130c7d40f1` |
| `verify_ndk.py` | `777cc4638a4ea34e2fc3a7db640013b434da4cd3ffe875fc20d0f38c1f656df0` |
| `verify_tooling.py` | `bf1feb0a667a29c79be56ce0540e5de6e9bf01e4b55ad8ef19ff1fdf7915c2ad` |
| `rust-llvm-relation.sh` | `dad9bf21845c58200c52ef4079408ccd082b6fc5683edcbb74f71d38edc8bcd3` |
| `verify-cpu-ndk.sh` | `3d53d4738b854495ebc288724de4d67a04b30bf54f49173b5fde18811a5d8d4d` |
| `verify-llama.sh` | `6ee76ecf0863db9e602fdbdfee31bac55ec2dabeb2657193dd67b56942e6c789` |
| `fixtures/VULKAN.txt` | `4a9a3a03eec134eac072d9d2aa6ca89c766829f7df01d3d2623ad674c137fa28` |
| `fixtures/doc.rs` | `fff006fbb54460ba596fc614eefae42772fd599a495e4b5a369c65dcc63b02d4` |
| `fixtures/driver-probe.rs` | `e20f780aed5c2bb2bc65a8c452a4feb1b43e2767abe3dc1e59f9adfe8d400030` |
| `fixtures/llvm-llama-vulkan-configure` | `9d41968dd4815b064e9f1570dab1afd9cd76a6f4d7a341359f348f33a3e0ebe1` |
| `fixtures/llvm-vulkan-matrix-check` | `d104046891c60b4666c08beaeaabca7963d0142e13c8b876279b3d365e409840` |
| `fixtures/ndk-dynamic-cxx.cc` | `eb73f21a8116b5ace950f17560beb79bd87215b77c0d444669e71d8db7832c5b` |
| `fixtures/rust-smoke.rs` | `292d9001615ddccb3ca046dc52d0a3781655590c908487da82ba71db971963e0` |
| `fixtures/vk-matrix-smoke.c` | `b590e4204072a8ef77d49da89df27c2a0465b6f9802d91258d5dbc6b392ff864` |
| `fixtures/vk-matrix.comp` | `58ade6dce1c3323e460e996534e7e08a77e6eac7c868fcbdadcdfee2e155b123` |
