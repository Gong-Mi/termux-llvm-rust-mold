#!/data/data/com.termux/files/usr/bin/bash
# Audit the Rust <-> LLVM 24 candidate relationship on an extracted prefix.
# Prefix, output, and fixture roots are caller-selectable; no historical workdir is fixed here.
set -euo pipefail
SCRIPT_DIR=$(CDPATH= cd -- "${BASH_SOURCE[0]%/*}" && pwd -P)
P=${PREFIX:-/data/data/com.termux/files/usr}
M=${1:?usage: rust-llvm-relation.sh EXTRACTED_PREFIX QA_DIR [FIXTURE_DIR]}
Q=${2:?usage: rust-llvm-relation.sh EXTRACTED_PREFIX QA_DIR [FIXTURE_DIR]}
FIX=${3:-${UNIFIED_FIXTURES_DIR:-$SCRIPT_DIR/../fixtures}}
M=$(CDPATH= cd -- "$M" && pwd -P)
FIX=$(CDPATH= cd -- "$FIX" && pwd -P)
case "$Q" in /*) ;; *) Q="$PWD/$Q";; esac
case "$Q/" in "$M/"*) printf 'QA output must not be inside candidate prefix: %s\n' "$Q" >&2; exit 64;; esac
[[ -f "$FIX/rust-smoke.rs" && -f "$FIX/driver-probe.rs" && -f "$FIX/doc.rs" ]]
test -x "$M/bin/rustc"
[[ ! -e "$Q" ]] || { printf 'refusing existing QA directory: %s\n' "$Q" >&2; exit 73; }
mkdir -p "$Q" "$Q/tmp" "$Q/home" "$Q/cargo"
export TMPDIR="$Q/tmp" HOME="$Q/home" PATH="$M/bin:$P/bin:/system/bin" LC_ALL=C PYTHONDONTWRITEBYTECODE=1
unset LD_LIBRARY_PATH LD_PRELOAD LD_RUN_PATH RUSTFLAGS CARGO_ENCODED_RUSTFLAGS RUSTC_WRAPPER
RF=$P/bin/llvm-readelf

echo "== versions =="
"$M/bin/rustc" -vV | sed -n '1p;4p;6p'
"$M/bin/cargo" --version | head -1
"$M/bin/rustdoc" --version | head -1
echo "== loader mapping =="
/system/bin/linker64 --list "$M/bin/rustc" > "$Q/rustc.map"
rg -F "=> $M/lib/libLLVM.so.24.0git " "$Q/rustc.map"
if rg -F 'libLLVM.so.23.1' "$Q/rustc.map"; then echo 'OLD LLVM MAPPED' >&2; exit 1; fi
test ! -e "$M/lib/libLLVM.so.23.1-rc1"
echo "== rustlib inventory =="
for t in aarch64-linux-android armv7-linux-androideabi i686-linux-android x86_64-linux-android; do
  d="$M/lib/rustlib/$t/lib"
  test -f "$d"/libstd-*.rlib && test -f "$d"/libtest-*.rlib && test -f "$d"/libproc_macro-*.rlib
  printf '%s std=%s test=%s pm=%s\n' "$t" "$(ls "$d"/libstd-*.rlib | wc -l)" "$(ls "$d"/libtest-*.rlib | wc -l)" "$(ls "$d"/libproc_macro-*.rlib | wc -l)"
done
test ! -e "$M/lib/rustlib/src" && test ! -e "$M/lib/rustlib/rustc-src" && echo 'rust-src absent (intended)'
n=$(find "$M/lib" -maxdepth 1 -name 'librustc_driver-*.so' | wc -l); test "$n" = 1; echo "librustc_driver count=$n $(basename "$(find "$M/lib" -maxdepth 1 -name 'librustc_driver-*.so')")"
for v in "$M"/lib/rustlib/*/lib/libstd-*.so; do :; done
echo "== rustc_private driver link =="
RUSTC_BOOTSTRAP=1 "$M/bin/rustc" --edition=2024 -C "linker=$M/bin/clang" -C "link-arg=-Wl,-rpath,$M/lib" "$FIX/driver-probe.rs" -o "$Q/rustc-private"
"$Q/rustc-private" | rg -x RUSTC_DRIVER_LINK_RUN_OK
echo "== std dynamic + cargo offline =="
"$M/bin/rustc" --edition=2024 -C "linker=$M/bin/clang" -C prefer-dynamic -C "link-arg=-Wl,-rpath,$M/lib/rustlib/aarch64-linux-android/lib" "$FIX/rust-smoke.rs" -o "$Q/dyn"
"$Q/dyn" | rg -x RUST_LINK_AND_RUN_OK=42
printf '[package]\nname="rel"\nversion="0.1.0"\nedition="2024"\n' > "$Q/cargo/Cargo.toml"; mkdir "$Q/cargo/src"; cp "$FIX/rust-smoke.rs" "$Q/cargo/src/main.rs"
env CARGO_HOME="$Q/cargo-home" CARGO_TARGET_DIR="$Q/target" CARGO_NET_OFFLINE=true RUSTC="$M/bin/rustc" \
  CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$M/bin/clang" "$M/bin/cargo" run --offline --target aarch64-linux-android \
  --manifest-path "$Q/cargo/Cargo.toml" > "$Q/cargo.log" 2>&1
rg -x RUST_LINK_AND_RUN_OK=42 "$Q/cargo.log"
echo "== mold relationship =="
"$M/bin/rustc" -C "linker=$M/bin/clang" -C link-arg=-fuse-ld=mold "$FIX/rust-smoke.rs" -o "$Q/moldlink"
"$Q/moldlink" | rg -x RUST_LINK_AND_RUN_OK=42
"$RF" -p .comment "$Q/moldlink" | rg -i 'mold'
echo "== rust tooling =="
"$M/bin/rustfmt" --version | head -1
"$M/bin/rustdoc" --edition=2024 "$FIX/doc.rs" -o "$Q/doc" >/dev/null 2>&1 || { echo 'rustdoc failed' >&2; exit 1; }
test -n "$(find "$Q/doc" -name index.html -print -quit)"
"$M/bin/clippy-driver" --version | head -1
"$M/bin/miri" --version | head -1
"$M/bin/rust-analyzer" --version | head -1
test -x "$M/lib/rustlib/aarch64-linux-android/bin/wasm-component-ld"
"$M/bin/rust-lldb" --help >/dev/null 2>&1 || true
echo "== residual old-rust files =="
find "$M/lib" -maxdepth 1 \( -name 'libstd-*.so' -o -name 'librustc_driver-*.so' -o -name 'libtest-*.so' \) -printf '%f\n' | sort
find "$M/lib" -maxdepth 1 -name 'libLLVM*' -printf '%f\n' | sort
printf 'RUST_LLVM_RELATION_OK\n'