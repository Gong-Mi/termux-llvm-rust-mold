#!/data/data/com.termux/files/usr/bin/bash
# 兼容旧 rust-src 获取入口；联合主包装配现由 packaging/unified/assemble-unified.py 取代。
# 默认源码树已存在时只验版本、不移动或覆盖；需要新下载目录请显式设置 RUST_SRC。
# rust 准备 1/2：取与已装 rustc 完全同版本的编译器源码并校验。
set -euo pipefail
DATE=${RUST_SRC_DATE:-2026-12-07}
RUST_SRC=${RUST_SRC:-/data/data/com.termux/files/home/rust-main-out.C3uK9jgX/source}
RUST_STAGE=${RUST_STAGE:-/data/data/com.termux/files/home/rust-main-out.C3uK9jgX/out/aarch64-linux-android/stage2}
RUST_VERSION=${RUST_VERSION:-1.102.0}
SRC=$RUST_SRC
DL=${RUST_SRC_DL:-$HOME/rust-src-dl}
URL=https://static.rust-lang.org/dist/$DATE/rustc-nightly-src.tar.xz
LOG=~/termux-llvm-rust-mold/rust-src-prep.log
mkdir -p "$DL"
exec > >(tee -a "$LOG") 2>&1
echo "### rust 源码准备 $(date '+%F %T')"
if [ -e "$SRC" ]; then
  if [ -f "$SRC/x.py" ] && [ -f "$SRC/src/version" ] && [ "$(cat "$SRC/src/version")" = "$RUST_VERSION" ]; then
    echo "源码树已存在且版本匹配：$SRC ($(cat "$SRC/src/version"))"
    echo "stage2: $RUST_STAGE"
    echo "兼容入口不移动或覆盖现有源码树。"
    exit 0
  fi
  echo "拒绝覆盖已存在但版本/布局不匹配的 RUST_SRC: $SRC" >&2
  exit 1
fi

if [ -f "$DL/rustc-nightly-src.tar.xz" ]; then
  echo "已存在下载，跳过"
else
  echo "=== 1/4 下载 ==="
  curl -fL --progress-bar -o "$DL/rustc-nightly-src.tar.xz" "$URL"
fi
echo "  大小: $(stat -c '%s' "$DL/rustc-nightly-src.tar.xz") bytes"

echo "=== 2/4 校验（官方 .sha256）==="
if curl -fsSL -o "$DL/src.sha256" "$URL.sha256"; then
  cat "$DL/src.sha256"
  (cd "$DL" && sha256sum -c <(sed "s|rustc-nightly-src.tar.xz|$DL/rustc-nightly-src.tar.xz|" src.sha256))
else
  echo "  （无官方 .sha256，记录本地 sha）"; sha256sum "$DL/rustc-nightly-src.tar.xz"
fi

echo "=== 3/4 解包 ==="
tar -xf "$DL/rustc-nightly-src.tar.xz" -C "$DL"
TOP=$(find "$DL" -maxdepth 1 -type d -name 'rustc-nightly-src*' | head -1)
[ -n "$TOP" ] || { echo "找不到解包出的顶层目录"; exit 1; }
[ -f "$TOP/src/version" ] && [ "$(cat "$TOP/src/version")" = "$RUST_VERSION" ] || { echo "源码版本不匹配，期望 $RUST_VERSION"; exit 1; }
mv "$TOP" "$SRC"

echo "=== 4/4 验收 ==="
echo "  源码根: $SRC"
ls "$SRC" | head -12
echo
echo "  x.py            : $([ -f "$SRC/x.py" ] && echo 有 || echo 缺)"
echo "  compiler/       : $(ls "$SRC/compiler" 2>/dev/null | wc -l) 个条目"
echo "  library/std     : $([ -f "$SRC/library/std/src/lib.rs" ] && echo 有 || echo 缺)"
echo "  vendor tarball  : $(ls -d "$SRC"/vendor 2>/dev/null | wc -l)（0 = 需联网取依赖）"
echo "  src/llvm-project: $([ -d "$SRC/src/llvm-project" ] && echo 在 || echo 不在)"
echo "  version 文件    : $(cat "$SRC/src/version" 2>/dev/null)"
echo
echo "  rustc-src 符号链接是否修活: $(readlink -f $PREFIX/lib/rustlib/rustc-src/rust)"
du -sh "$SRC"
echo "=== 完成 $(date '+%F %T') ==="
