#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

NDK_OVERLAY="${NDK_OVERLAY:-/data/data/com.termux/files/home/ndk-termux-llvm24}"
NDK_REF="${NDK_REF:-/data/data/com.termux/files/home/android-sdk/ndk/30.0.15729638}"
# Do not silently reuse the older Android CLI that rejects offline reporting.
SP_BUILD="${SP_BUILD:?Set SP_BUILD to the patched host bundle; see packaging/simpleperf-termux/README.md}"
OUT_DIR="${OUT_DIR:-$HOME/toolchain-deb-out}"
PKG_NAME="llvm-rust-system-ndk"
PKG_VER="30.0.15729638-beta2+llvm24.0.0-4"
ARCH="aarch64"
PREFIX="/data/data/com.termux/files/usr"
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
DEB_PATH="$OUT_DIR/${PKG_NAME}_${PKG_VER}_${ARCH}.deb"
ATTEMPT_ID=$(date +%Y%m%d-%H%M%S)
WEAKEN_REPORT="$OUT_DIR/${PKG_NAME}_${PKG_VER}_${ARCH}.libc-personality.${ATTEMPT_ID}.json"

mkdir -p "$OUT_DIR"
if [ -e "$DEB_PATH" ] || [ -L "$DEB_PATH" ] || [ -e "$DEB_PATH.sha256" ] || [ -L "$DEB_PATH.sha256" ] || [ -e "$WEAKEN_REPORT" ] || [ -L "$WEAKEN_REPORT" ]; then
  printf 'Refusing to overwrite existing NDK extension artifact, checksum, or report: %s\n' "$DEB_PATH" >&2
  exit 1
fi

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

STAGE="$WORK/pkg"
DEST="$STAGE$PREFIX/opt/android-ndk"
mkdir -p "$DEST" "$STAGE$PREFIX/bin" "$STAGE$PREFIX/etc/profile.d" "$STAGE/DEBIAN"
chmod 0755 "$STAGE" "$STAGE/DEBIAN"

echo "=== 1. Copy NDK overlay core (build, prebuilt, meta, sources, wrap.sh, scripts) ==="
for f in CHANGELOG.md NOTICE NOTICE.toolchain README.md ndk-build ndk-gdb ndk-lldb ndk-stack ndk-which package.xml source.properties; do
  cp -a "$NDK_OVERLAY/$f" "$DEST/$f"
done
for d in build prebuilt; do
  cp -a "$NDK_OVERLAY/$d" "$DEST/$d"
done
for d in meta sources wrap.sh; do
  cp -aL "$NDK_OVERLAY/$d" "$DEST/$d"
done
python "$SCRIPT_DIR/patch-ndk-which.py" "$DEST/prebuilt/linux-x86_64/bin/ndk-which"

echo "=== 2. Build toolchains/llvm/prebuilt/linux-x86_64 (five target ABIs, Termux LLVM 24 host) ==="
SRC_LLVM="$NDK_REF/toolchains/llvm/prebuilt/linux-x86_64"
DST_LLVM="$DEST/toolchains/llvm/prebuilt/linux-x86_64"
mkdir -p "$DST_LLVM/bin" "$DST_LLVM/python3/bin" "$DST_LLVM/lib/clang/24/lib/linux" "$DST_LLVM/sysroot/usr/include/c++" "$DST_LLVM/sysroot/usr/lib"

cp -a "$NDK_OVERLAY/toolchains/llvm/prebuilt/linux-x86_64/AndroidVersion.txt" "$DST_LLVM/"
for f in NOTICE MODULE_LICENSE_APACHE2 MODULE_LICENSE_BSD_LIKE MODULE_LICENSE_MIT manifest_15422139.xml clang_source_info.md BUILD_INFO; do
  [ -e "$SRC_LLVM/$f" ] && cp -a "$SRC_LLVM/$f" "$DST_LLVM/$f"
done

ln -s "$PREFIX/bin/python3" "$DST_LLVM/python3/bin/python3"

# Copy bin wrappers & symlinks to $PREFIX/bin
cp -a "$NDK_OVERLAY/toolchains/llvm/prebuilt/linux-x86_64/bin/." "$DST_LLVM/bin/"
python3 "$SCRIPT_DIR/patch-ndk-clang.py" "$DST_LLVM/bin/clang"
# Keep this change local to NDK targets; do not alter $PREFIX/bin/ld.lld.
[ -L "$DST_LLVM/bin/ld.lld" ] && [ "$(readlink "$DST_LLVM/bin/ld.lld")" = "$PREFIX/bin/ld.lld" ] || {
  echo 'Unexpected NDK ld.lld layout' >&2
  exit 1
}
rm -- "$DST_LLVM/bin/ld.lld"
install -m 0755 "$SCRIPT_DIR/ndk-ld.lld" "$DST_LLVM/bin/ld.lld"

# ndk-build's x86 and x86_64 ASM rules call yasm beside the LLVM tools.
# Drop the unusable glibc host copies and resolve to Termux's declared yasm dependency.
for tool in yasm ytasm vsyasm; do
  rm -f "$DEST/prebuilt/linux-x86_64/bin/$tool" "$DST_LLVM/bin/$tool"
done
ln -s "$PREFIX/bin/yasm" "$DST_LLVM/bin/yasm"

# lib/clang/24: link Termux compiler-rt + copy NDK all-arch runtimes (arm, aarch64, i386, x86_64, riscv64)
ln -s "$PREFIX/lib/clang/24/include" "$DST_LLVM/lib/clang/24/include"
[ -e "$PREFIX/lib/clang/24/share" ] && ln -s "$PREFIX/lib/clang/24/share" "$DST_LLVM/lib/clang/24/share"
for entry in "$PREFIX/lib/clang/24/lib/linux/"*; do
  ln -s "$entry" "$DST_LLVM/lib/clang/24/lib/linux/$(basename "$entry")"
done
for entry in "$SRC_LLVM/lib/clang/21/lib/linux/"*; do
  base=$(basename "$entry")
  [ -e "$DST_LLVM/lib/clang/24/lib/linux/$base" ] && continue
  cp -a "$entry" "$DST_LLVM/lib/clang/24/lib/linux/$base"
done

# sysroot: copy C/Android headers (excluding c++/v1, symlinked to Termux) + all 5 target ABI libs
mkdir -p "$DST_LLVM/sysroot/usr/include"
for entry in "$SRC_LLVM/sysroot/usr/include/"*; do
  base=$(basename "$entry")
  [ "$base" = "c++" ] && continue
  cp -a "$entry" "$DST_LLVM/sysroot/usr/include/$base"
done
ln -s "$PREFIX/include/c++/v1" "$DST_LLVM/sysroot/usr/include/c++/v1"
cp -a "$SRC_LLVM/sysroot/usr/lib/." "$DST_LLVM/sysroot/usr/lib/"

echo "=== 2b. Test and weaken rust_eh_personality in all five NDK target ABI libc.a files ==="
"$PREFIX/bin/python3" -B "$SCRIPT_DIR/test_ndk_libc_personality.py" \
  > "$WORK/ndk-libc-personality-tests.log" 2>&1
cat "$WORK/ndk-libc-personality-tests.log"
"$PREFIX/bin/python3" -B "$SCRIPT_DIR/ndk_libc_personality.py" \
  --mode weaken \
  --sysroot-lib "$DST_LLVM/sysroot/usr/lib" \
  --prefix-lib "$PREFIX/lib" \
  --nm "$PREFIX/bin/llvm-nm" \
  --objcopy "$PREFIX/bin/llvm-objcopy" \
  --work-dir "$WORK/weakener" \
  --report "$WEAKEN_REPORT"

echo "=== 3. Add simpleperf (NDK Android arm64 + remaining Android ABIs + Termux host) ==="
mkdir -p "$DEST/simpleperf/bin/android/arm64" "$DEST/simpleperf/bin/linux/arm64"
for entry in "$NDK_OVERLAY/simpleperf/"*; do
  base=$(basename "$entry")
  [ "$base" = "bin" ] && continue
  cp -aL "$entry" "$DEST/simpleperf/$base"
done
for arch in arm riscv64 x86 x86_64; do
  cp -aL "$NDK_OVERLAY/simpleperf/bin/android/$arch" "$DEST/simpleperf/bin/android/$arch"
done
cp -a "$NDK_REF/simpleperf/bin/android/arm64/simpleperf" "$DEST/simpleperf/bin/android/arm64/simpleperf"
cp -a "$SP_BUILD/simpleperf" "$DEST/simpleperf/bin/linux/arm64/simpleperf"
cp -a "$SP_BUILD/libsimpleperf_report.so" "$DEST/simpleperf/bin/linux/arm64/libsimpleperf_report.so"

echo "=== 4. Top-level bin wrappers & profile.d ==="
for cmd in ndk-build ndk-gdb ndk-stack ndk-which; do
  cat > "$STAGE$PREFIX/bin/$cmd" <<WRAP
#!/data/data/com.termux/files/usr/bin/sh
exec "$PREFIX/opt/android-ndk/$cmd" "\$@"
WRAP
  chmod 755 "$STAGE$PREFIX/bin/$cmd"
done
cat > "$STAGE$PREFIX/etc/profile.d/android-ndk.sh" <<'PROF'
export ANDROID_NDK_HOME="/data/data/com.termux/files/usr/opt/android-ndk"
export ANDROID_NDK_ROOT="/data/data/com.termux/files/usr/opt/android-ndk"
PROF
chmod 644 "$STAGE$PREFIX/etc/profile.d/android-ndk.sh"

INSTALLED_KB=$(du -sk "$STAGE" | awk '{print $1}')
cat > "$STAGE/DEBIAN/control" <<CTRL
Package: $PKG_NAME
Version: $PKG_VER
Architecture: $ARCH
Maintainer: Gong-Mi
Installed-Size: $INSTALLED_KB
Depends: llvm-rust-system (>= 24.0.0git+rust1.101.0+mold3.0.0-14), llvm-rust-system (<< 25), ndk-sysroot, yasm, make, python, libprotobuf, libevent, zstd, zlib
Section: devel
Priority: optional
Description: Android NDK r30-beta2 (all 5 target ABIs) extension for llvm-rust-system
 Reuses Termux Clang 24, lld and LLVM tools from llvm-rust-system, and libc++
 headers from ndk-sysroot, with Termux aarch64 ndk-build/CMake/ndkgdb.pyz fixes.
 Supports arm64-v8a, armeabi-v7a, x86, x86_64, and riscv64 target builds;
 includes separate Android target and Termux host simpleperf binaries.
CTRL

(cd "$STAGE" && find . -type f ! -path './DEBIAN/*' -exec md5sum {} +) \
  | sed 's#  \./#  #' > "$STAGE/DEBIAN/md5sums"
dpkg-deb --build --root-owner-group "$STAGE" "$DEB_PATH"
(cd "$OUT_DIR" && sha256sum "$(basename "$DEB_PATH")" > "$(basename "$DEB_PATH").sha256")
ls -lh "$DEB_PATH" "$DEB_PATH.sha256"
cat "$DEB_PATH.sha256"
