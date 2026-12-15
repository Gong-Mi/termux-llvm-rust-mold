#!/usr/bin/env bash
# Cross-build runc (linux/arm64, glibc) on Termux with clang only — no zig, no aarch64-linux-gnu-gcc.
# Produces out/runc-linux-arm64-seccomp-llvm. Needs: go, clang/lld (Termux), ~15 MB of Debian .debs.
#
# Sysroot layout (all from Debian trixie arm64 .debs, dpkg-deb -x):
#   root/usr/include            libc6-dev + linux-libc-dev + libseccomp-dev headers
#   root/usr/lib/aarch64-linux-gnu/  libc.so.6, crt1/crti/crtn.o, libseccomp.{a,so}, libgcc stubs
#   root/usr/lib/gcc/aarch64-linux-gnu/14/  crtbegin.o crtend.o libgcc.a (libgcc-14-dev)
#   root/lib -> usr/lib         (glibc's libc.so ld-script hardcodes /lib/aarch64-linux-gnu/...)
# Also: $PREFIX/lib/clang/<v>/lib/aarch64-unknown-linux-gnu/libclang_rt.builtins.a -> android24 copy
#   (pure instruction helpers, libc-agnostic; clang looks for the gnu-target name and Termux lacks it)
set -euo pipefail
cd "$(dirname "$0")/../../../src/docker-avf"   # runc source tree lives in docker-avf
S="${RUNC_SYSROOT:-$HOME/.hermes/cache/scratch/libseccomp-arm64}"
R="$S/root"; L="$R/usr/lib/aarch64-linux-gnu"; G="$R/usr/lib/gcc/aarch64-linux-gnu/14"
[ -f "$G/crtbegin.o" ] && [ -f "$L/libseccomp.a" ] || { echo "sysroot incomplete: $S (see header comment)"; exit 2; }
cat > "$S/libseccomp.pc" <<EOF
prefix=$R/usr
libdir=\${prefix}/lib/aarch64-linux-gnu
includedir=\${prefix}/include
Name: libseccomp
Version: 2.6.0
Libs: -L\${libdir} -lseccomp
Cflags: -I\${includedir}
EOF
export GOPATH="$HOME/go" GOMODCACHE="$HOME/go/pkg/mod"
export PKG_CONFIG_PATH="$S" PKG_CONFIG_LIBDIR="$S"
export CGO_ENABLED=1 GOOS=linux GOARCH=arm64
# libpathrs tag is omitted: it needs a pathrs pkg-config which a bare cross sysroot lacks.
export CC="clang --target=aarch64-linux-gnu --sysroot=$R --gcc-toolchain=$R/usr -I$R/usr/include/aarch64-linux-gnu -B$G -B$L -Qunused-arguments"
export CGO_LDFLAGS="-fuse-ld=lld -L$L $G/libgcc.a"
cd runc
go build -trimpath -tags 'seccomp urfave_cli_no_docs' -o ../out/runc-linux-arm64-seccomp-llvm .
cd ..
llvm-readelf -d out/runc-linux-arm64-seccomp-llvm | grep NEEDED
echo "seccomp stub strings: $(llvm-strings out/runc-linux-arm64-seccomp-llvm | grep -c 'config provided but seccomp not supported') (must be 0)"
sha256sum out/runc-linux-arm64-seccomp-llvm
