#!/usr/bin/env bash
# Package the clang-built runc (linux/arm64 glibc, seccomp enabled) as a Debian guest .deb.
# NOT installable into Termux $PREFIX (glibc target). Install inside the AVF Debian guest.
set -euo pipefail
cd "$(dirname "$0")/.."   # repo root
VER=1.5.3
REV=1
PKG=runc-seccomp
OUT=out/${PKG}_${VER}-${REV}_arm64.deb
SHA=$(sha256sum out/runc-linux-arm64-seccomp-llvm | cut -d' ' -f1)
STAGE=$(mktemp -d "$HOME/.hermes/cache/scratch/runc-deb.XXXXXX")
trap 'rm -rf "$STAGE"' EXIT
D="$STAGE"
mkdir -p "$D/usr/local/bin" "$D/usr/share/doc/$PKG" "$D/DEBIAN"
install -m 755 out/runc-linux-arm64-seccomp-llvm "$D/usr/local/bin/runc"
cp out/runc-linux-arm64-seccomp-llvm.sha256 "$D/usr/share/doc/$PKG/binary.sha256" 2>/dev/null || echo "$SHA  runc" > "$D/usr/share/doc/$PKG/binary.sha256"
cat > "$D/DEBIAN/control" <<EOF
Package: $PKG
Version: $VER-$REV
Section: utils
Priority: optional
Architecture: arm64
Maintainer: Gong-Mi
Installed-Size: $(du -sk "$D/usr" | cut -f1)
Depends: libc6 (>= 2.34), libseccomp2 (>= 2.5)
Homepage: https://github.com/opencontainers/runc
Description: OpenContainers runc $VER with libseccomp (seccomp filter support)
 Built with clang against a Debian trixie arm64 sysroot; links libseccomp.so.2 so
 Docker's default seccomp profile works. For the AVF Debian guest, not Termux.
 .
 Binary sha256: $SHA
EOF
# copyright (Apache-2.0, runc)
cat > "$D/usr/share/doc/$PKG/copyright" <<'EOF'
runc
Copyright (C) 2014-2026 The OCI runc Authors
License: Apache-2.0
 Full text: https://www.apache.org/licenses/LICENSE-2.0
 See https://github.com/opencontainers/runc/blob/v1.5.3/LICENSE
On Debian systems, the complete text of the Apache-2.0 license can be
found in /usr/share/common-licenses/Apache-2.0.
EOF
# provenance
cat > "$D/usr/share/doc/$PKG/provenance.json" <<EOF
{
  "package": "$PKG",
  "version": "$VER-$REV",
  "binary_sha256": "$SHA",
  "source": {
    "module": "github.com/opencontainers/runc",
    "version": "v$VER",
    "libseccomp-golang": "v0.12.0"
  },
  "build_tags": ["seccomp", "urfave_cli_no_docs"],
  "toolchain": {
    "go": "$(cd runc && go version | awk '{print $3}')",
    "cc": "clang --target=aarch64-linux-gnu (Termux LLVM 24)",
    "sysroot": "Debian trixie arm64: libc6, libc6-dev, linux-libc-dev, libgcc-14-dev, libseccomp-dev 2.6.0"
  },
  "build_script": "scripts/build-runc-llvm.sh",
  "links": ["libseccomp.so.2", "libc.so.6", "libresolv.so.2"],
  "note": "Plain `go build` without -tags seccomp silently compiles seccomp_unsupported.go; this build has seccomp."
}
EOF
chmod 644 "$D/DEBIAN/control" "$D"/usr/share/doc/$PKG/*
chmod 755 "$D/DEBIAN"
dpkg-deb --root-owner-group --build "$D" "$OUT" >/dev/null
(cd out && sha256sum "$(basename "$OUT")" > "$(basename "$OUT").sha256")
ls -la "$OUT" "$OUT.sha256"
cat "$OUT.sha256"
dpkg-deb -f "$OUT" Package Version Architecture Depends
