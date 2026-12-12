#!/data/data/com.termux/files/usr/bin/bash
# 在 Termux 上原生（Bionic）编译 kmod 34.2 并打成 .deb，不安装到 $PREFIX。
# 提供 depmod / modinfo / modprobe / insmod / rmmod / lsmod，供 Kleaf 宿主构建使用。
# 用法: ./build-deb-kmod.sh [输出目录]
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "$0")" && pwd)
P=${PREFIX:-/data/data/com.termux/files/usr}
OUT=${1:-"$HOME/toolchain-deb-out/kmod-34.2"}
VER=34.2
PKGVER=34.2-1
TARBALL="kmod-$VER.tar.xz"
URL="https://www.kernel.org/pub/linux/utils/kernel/kmod/$TARBALL"
SHA256=5a5d5073070cc7e0c7a7a3c6ec2a0e1780850c8b47b3e3892226b93ffcb9cb54
PATCH="$ROOT/packaging/patches/kmod-34.2-bionic.patch"

for cmd in curl sha256sum patch autoreconf make pkg-config clang ld.lld llvm-ar llvm-ranlib llvm-strip dpkg-deb; do
  command -v "$cmd" >/dev/null 2>&1 || { printf '缺少命令: %s\n' "$cmd" >&2; exit 1; }
done
pkg-config --exists libzstd liblzma zlib libcrypto || {
  printf '缺少原生开发库: libzstd liblzma zlib libcrypto（pkg install zstd liblzma zlib openssl）\n' >&2
  exit 1
}
[ -f "$PATCH" ] || { printf '缺少补丁: %s\n' "$PATCH" >&2; exit 1; }

mkdir -p "$OUT/src"
cd "$OUT/src"
if [ -f "$TARBALL" ] && printf '%s  %s\n' "$SHA256" "$TARBALL" | sha256sum -c - >/dev/null 2>&1; then
  echo "=== 源码已缓存且校验通过: $OUT/src/$TARBALL ==="
else
  echo "=== 下载 $URL ==="
  curl -fL --retry 2 -o "$TARBALL" "$URL"
  printf '%s  %s\n' "$SHA256" "$TARBALL" | sha256sum -c -
fi

rm -rf "$OUT/build" "$OUT/pkg"
mkdir -p "$OUT/build"
tar -xf "$TARBALL" -C "$OUT/build"
cd "$OUT/build/kmod-$VER"
patch -p1 < "$PATCH"
autoreconf -fi
./configure \
  --prefix="$P" \
  --sysconfdir="$P/etc" \
  --disable-manpages \
  --disable-logging \
  --with-zlib \
  --with-xz \
  --with-zstd \
  --with-openssl \
  CC=clang \
  LD=ld.lld \
  AR=llvm-ar \
  RANLIB=llvm-ranlib \
  NM=llvm-nm \
  STRIP=llvm-strip \
  OBJDUMP=llvm-objdump
make -j"$(nproc)"
make DESTDIR="$OUT/stage" install

PKGDIR="$OUT/pkg"
mkdir -p "$PKGDIR/DEBIAN" "$PKGDIR$P/bin" "$PKGDIR$P/share/doc/kmod"
cp -a "$OUT/stage$P/bin/." "$PKGDIR$P/bin/"
for tool in insmod lsmod rmmod depmod modprobe modinfo; do
  ln -sfn kmod "$PKGDIR$P/bin/$tool"
done
if [ -d "$OUT/stage$P/share/bash-completion" ]; then
  mkdir -p "$PKGDIR$P/share"
  cp -a "$OUT/stage$P/share/bash-completion" "$PKGDIR$P/share/"
fi
llvm-strip "$PKGDIR$P/bin/kmod"
cp COPYING "$PKGDIR$P/share/doc/kmod/copyright"

INSTALLED_KIB=$(du -sk "$PKGDIR$P" | awk '{print $1}')
cat > "$PKGDIR/DEBIAN/control" <<EOF
Package: kmod
Version: $PKGVER
Architecture: aarch64
Maintainer: Gong-Mi
Installed-Size: $INSTALLED_KIB
Depends: liblzma, zlib, zstd, openssl
Homepage: https://www.kernel.org/pub/linux/utils/kernel/kmod/
Description: Linux kernel module utilities (native Termux Bionic build)
 Provides depmod, modinfo, modprobe, insmod, rmmod and lsmod built natively
 against Bionic for on-device kernel builds (e.g. AOSP Kleaf).
EOF

chmod -R u=rwX,go=rX "$PKGDIR"
DEB="$OUT/kmod_${PKGVER}_aarch64.deb"
rm -f "$DEB" "$DEB.sha256"
dpkg-deb --root-owner-group --build "$PKGDIR" "$DEB"
(cd "$OUT" && sha256sum "$(basename "$DEB")" > "$(basename "$DEB").sha256")

echo "=== 完成 ==="
dpkg-deb -f "$DEB" Package Version Architecture Depends Installed-Size
cat "$DEB.sha256"
printf '大小: %s bytes\n' "$(stat -c '%s' "$DEB")"
printf '安装: apt install -y "%s"\n' "$DEB"
