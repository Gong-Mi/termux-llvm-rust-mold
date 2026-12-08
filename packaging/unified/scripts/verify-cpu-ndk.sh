#!/data/data/com.termux/files/usr/bin/bash
# Native + five-ABI dynamic-C++ consumers using exactly the candidate's private prefix.
# Paths are caller-supplied; fixtures default to this package's ../fixtures directory.
set -euo pipefail
SCRIPT_DIR=$(CDPATH= cd -- "${BASH_SOURCE[0]%/*}" && pwd -P)
P=${PREFIX:-/data/data/com.termux/files/usr}
M=${1:?Usage: $0 extracted-prefix fresh-output-directory [fixtures-directory]}
Q=${2:?Usage: $0 extracted-prefix fresh-output-directory [fixtures-directory]}
FIX=${3:-${UNIFIED_FIXTURES_DIR:-$SCRIPT_DIR/../fixtures}}
M=$(CDPATH= cd -- "$M" && pwd -P)
FIX=$(CDPATH= cd -- "$FIX" && pwd -P)
case "$Q" in /*) ;; *) Q="$PWD/$Q";; esac
case "$Q/" in "$M/"*) printf 'output must not be inside candidate prefix: %s\n' "$Q" >&2; exit 64;; esac
[[ -d "$FIX" && -f "$FIX/rust-smoke.rs" && -f "$FIX/ndk-dynamic-cxx.cc" ]]
[[ ! -e "$Q" ]] || { printf 'refusing existing output directory: %s\n' "$Q" >&2; exit 73; }
test -f "$M/lib/libLLVM.so.24.0git"
umask 077
mkdir -p "$Q" "$Q/home" "$Q/tmp" "$Q/bin"
export TMPDIR="$Q/tmp" PROOT_TMP_DIR="$Q/tmp" HOME="$Q/home" LC_ALL=C PYTHONDONTWRITEBYTECODE=1
export PATH="$P/bin:/system/bin" PREFIX="$P"
unset LD_LIBRARY_PATH LD_PRELOAD LD_RUN_PATH RUSTFLAGS CARGO_ENCODED_RUSTFLAGS CPPFLAGS CFLAGS CXXFLAGS LDFLAGS
R="$P/bin/llvm-readelf"

# Identity, Rust's package-local LLVM, and mold's real LTO plug-in link.
/system/bin/linker64 --list "$M/bin/rustc" > "$Q/rustc.loader"
rg -Fq "=> $M/lib/libLLVM.so.24.0git " "$Q/rustc.loader"
"$M/bin/rustc" -vV > "$Q/rustc.version"
rg '^release: 1\.102\.0-nightly$|^LLVM version: 24\.' "$Q/rustc.version"
rg -q '^LLVM version: 24\.' "$Q/rustc.version"
"$M/bin/rustc" --edition=2024 -C "linker=$M/bin/clang" -C link-arg=-fuse-ld=mold "$FIX/rust-smoke.rs" -o "$Q/rust-mold"
"$Q/rust-mold" | rg -x RUST_LINK_AND_RUN_OK=42
"$R" -p .comment "$Q/rust-mold" > "$Q/rust-mold.comment"
rg -iq 'mold' "$Q/rust-mold.comment"
printf 'int f(void); int main(void){return f()!=42;}\n' > "$Q/lto-a.c"
printf 'int f(void){return 42;}\n' > "$Q/lto-b.c"
for x in a b; do "$M/bin/clang" -O2 -flto=thin -c "$Q/lto-$x.c" -o "$Q/lto-$x.o"; done
"$M/bin/clang" -fuse-ld=mold -Wl,--plugin,"$M/lib/LLVMgold.so" -Wl,--plugin-opt,thinlto "$Q/lto-a.o" "$Q/lto-b.o" -o "$Q/thin-mold"
"$Q/thin-mold"
"$R" -p .comment "$Q/thin-mold" > "$Q/thin-mold.comment"
rg -iq 'mold' "$Q/thin-mold.comment"
printf 'MOLD_THINLTO_RUST_OK\n'

# NDK keeps the standard fixed Termux paths. Bind only per-process in PRoot.
N="$M/opt/android-ndk"
D="$P/opt/android-ndk/toolchains/llvm/prebuilt/linux-x86_64"
X="$N/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so"
[[ -f "$X" && ! -L "$X" ]]
expect=d61556e59b9c7296e4c673bae900ccc6b5784391bef0e8acfea59e8f14458489
[[ $(sha256sum "$X") == "$expect  $X" ]]
for f in clang clang-24 clang++ llvm ld.lld aarch64-unknown-linux-android36.cfg; do cp -a "$M/bin/$f" "$Q/bin/$f"; done
cp -p "$P/bin/bash" "$Q/bin/bash"
ln -s /system/bin/sh "$Q/bin/sh"
ln -s /system/bin/dirname "$Q/bin/dirname"
b=("$P/bin/proot" -r / -w "$Q" -b "$Q/bin:$P/bin!" -b "$N:$P/opt/android-ndk!" -b "$M/lib/clang/24:$P/lib/clang/24!")
for f in lib/libLLVM.so.24.0git lib/libclang-cpp.so.24.0git lib/libz3.so; do
    src=$(realpath "$M/$f"); [[ -f "$src" && "$src" == "$M/"* ]]; b+=(-b "$src:$P/$f!")
done
bound=$(sha256sum "$(realpath "$M/bin/clang-24")"); bound=${bound%% *}
"${b[@]}" /system/bin/sha256sum "$P/bin/clang-24" > "$Q/bound-clang.log"
rg -Fq "$bound " "$Q/bound-clang.log"
"${b[@]}" /system/bin/sha256sum "$D/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so" > "$Q/bound-cxx.log"
rg -Fq "$expect " "$Q/bound-cxx.log"
"${b[@]}" "$D/bin/clang" --version > "$Q/ndk-clang.version"
rg -q 'f119696045a45cd91fe68b0b659928f1879e21e0' "$Q/ndk-clang.version"

for arch in aarch64-linux-android armv7a-linux-androideabi i686-linux-android x86_64-linux-android riscv64-linux-android; do
    "${b[@]}" "$D/bin/${arch}36-clang++" -std=c++17 -O1 -Wl,-t "$FIX/ndk-dynamic-cxx.cc" -o "$Q/cxx-$arch" > "$Q/cxx-$arch.link" 2>&1 || { printf 'NDK C++ link failed: %s\n' "$arch" >&2; "$P/bin/rg" -n 'error|not found|undefined' "$Q/cxx-$arch.link" >&2 || true; exit 1; }
    "$R" -h -dW "$Q/cxx-$arch" > "$Q/cxx-$arch.elf"
    case "$arch" in
        aarch64-*) expected='AArch64';;
        armv7a-*) expected='ARM';;
        i686-*) expected='Intel 80386';;
        x86_64-*) expected='Advanced Micro Devices X86-64';;
        riscv64-*) expected='RISC-V';;
    esac
    rg -q "Machine: +${expected}$" "$Q/cxx-$arch.elf"
    rg -q 'NEEDED.*\[libc\+\+_shared\.so\]' "$Q/cxx-$arch.elf"
    if rg -q 'Library (runpath|rpath):' "$Q/cxx-$arch.elf"; then printf 'NDK cross binary leaked RUNPATH: %s\n' "$arch" >&2; exit 76; fi
    rg -q '/sysroot/usr/lib/[^/]*/(36/)?libc\+\+_shared\.so' "$Q/cxx-$arch.link"
    printf 'NDK_CPP_DYNAMIC_LINK_OK %s\n' "$arch"
done
NDK_LIB="${X%/*}"
LD_LIBRARY_PATH="$NDK_LIB" /system/bin/linker64 --list "$Q/cxx-aarch64-linux-android" > "$Q/ndk-arm64.loader"
rg -Fq "=> $X " "$Q/ndk-arm64.loader"
LD_LIBRARY_PATH="$NDK_LIB" "$Q/cxx-aarch64-linux-android" | rg -x NDK_DYNAMIC_CPP_OK
printf 'UNIFIED_CPU_AND_NDK_OK\n'
