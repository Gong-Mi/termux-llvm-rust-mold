#!/data/data/com.termux/files/usr/bin/bash
# 发布链路回归测试（不需要网络、不需要 gh）
#   1) install.sh 的 check_sha256 能接受「绝对路径」形状的 .sha256（-3 实际发出去的那种）
#   2) 载荷内容不符时必须失败
#   3) publish-release.sh --dry-run 会把绝对路径 .sha256 重建成 basename 形式
#   4) 已经是 basename 形式时保持幂等
#   5) verify-release.sh 在主包、dev、ndk 同发时仍选中唯一主包
#
#   usage: tools/test-publish-chain.sh
set -uo pipefail

HERE=$(cd "$(dirname "$0")/.." && pwd)
BASE_TMP=${TMPDIR:-${PREFIX:-/data/data/com.termux/files/usr}/tmp}
T=$(mktemp -d "$BASE_TMP/publish-chain.XXXXXX") || { echo "mktemp 失败" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT

PASS=0
FAILED=0
pass() { echo "  ✓ $*"; PASS=$((PASS + 1)); }
fail() { echo "  ✗ $*"; FAILED=$((FAILED + 1)); }

echo "=== 1/5 install.sh: 绝对路径 .sha256 仍按哈希校验 ==="
DEB="$T/llvm-rust-system_9.9.9_aarch64.deb"
head -c 65536 /dev/urandom > "$DEB"
SHA=$(sha256sum "$DEB" | awk '{print $1}')
printf '%s  %s\n' "$SHA" "/data/data/com.termux/files/home/toolchain-deb-out/$(basename "$DEB")" > "$T/abs.sha256"
if out=$( ( export LLVMRM_SOURCE_ONLY=1; . "$HERE/install.sh"; check_sha256 "$DEB" "$T/abs.sha256" ) 2>&1 ); then
  pass "校验通过：$out"
else
  fail "绝对路径 .sha256 被拒：$out"
fi

echo "=== 2/5 install.sh: 内容被改动必须失败 ==="
cp "$DEB" "$T/bad.deb"
printf 'X' | dd of="$T/bad.deb" bs=1 seek=100 conv=notrunc 2>/dev/null
if ( export LLVMRM_SOURCE_ONLY=1; . "$HERE/install.sh"; check_sha256 "$T/bad.deb" "$T/abs.sha256" ) >/dev/null 2>&1; then
  fail "被改动过的 .deb 竟然通过了校验"
else
  pass "哈希不符时校验失败"
fi

echo "=== 3/5 publish-release.sh: 重建 basename .sha256 ==="
mkdir -p "$T/pub"
cp "$DEB" "$T/pub/"
printf '%s  %s\n' "$SHA" "/data/data/com.termux/files/home/toolchain-deb-out/llvm-rust-system_9.9.9_aarch64.deb" > "$T/pub/llvm-rust-system_9.9.9_aarch64.deb.sha256"
if bash "$HERE/tools/publish-release.sh" "$T/pub/llvm-rust-system_9.9.9_aarch64.deb" --dry-run > "$T/pub.log" 2>&1; then
  SUM="$T/pub/llvm-rust-system_9.9.9_aarch64.deb.sha256"
  [ "$(awk '{print NF}' "$SUM")" = "2" ] && pass ".sha256 只有两列" || fail ".sha256 列数不对: $(cat "$SUM")"
  [ "$(awk '{print $2}' "$SUM")" = "llvm-rust-system_9.9.9_aarch64.deb" ] \
    && pass ".sha256 第二列是 basename（不再是构建机绝对路径）" \
    || fail ".sha256 仍然是 $(awk '{print $2}' "$SUM")"
  [ "$(awk '{print $1}' "$SUM")" = "$SHA" ] && pass ".sha256 哈希与文件一致" || fail ".sha256 哈希不对"
  grep -q '不是 basename 形式' "$T/pub.log" && pass "日志提示了旧格式重建" || fail "日志没提示旧格式"
else
  fail "publish-release.sh --dry-run 跑失败: $(tail -3 "$T/pub.log")"
fi

echo "=== 4/5 publish-release.sh: 重复跑保持幂等 ==="
BEFORE=$(cat "$T/pub/llvm-rust-system_9.9.9_aarch64.deb.sha256")
if bash "$HERE/tools/publish-release.sh" "$T/pub/llvm-rust-system_9.9.9_aarch64.deb" --dry-run > "$T/pub2.log" 2>&1; then
  [ "$(cat "$T/pub/llvm-rust-system_9.9.9_aarch64.deb.sha256")" = "$BEFORE" ] && pass "第二次运行 .sha256 不变" || fail "第二次运行改了 .sha256"
  grep -q '不是 basename 形式' "$T/pub2.log" && fail "第二次仍报旧格式（不该）" || pass "第二次不再报旧格式"
else
  fail "第二次 dry-run 失败: $(tail -3 "$T/pub2.log")"
fi

echo "=== 5) verify-release.sh: 主包/dev/ndk 同发的资产选择（离线夹具） ==="
if command -v jq >/dev/null; then
  R=Gong-Mi/termux-llvm-rust-mold
  U="https://github.com/$R/releases/download/v9.9.9"
  NAME=llvm-rust-system_9.9.9_aarch64.deb
  mkdir -p "$T/select-bin"
  printf '%s\n' '#!/data/data/com.termux/files/usr/bin/bash' \
    '[[ ${1-} == release && ${2-} == view ]] || exit 97; shift 2' \
    'if [[ -n $EXPECTED_TAG ]]; then [[ ${1-} == "$EXPECTED_TAG" ]] || exit 97; shift; fi' \
    '[[ $# == 6 && $1 == -R && $2 == Gong-Mi/termux-llvm-rust-mold && $3 == --json && $4 == tagName,body,assets && $5 == --jq ]] || exit 97' \
    'exec jq -r "$6" "$RELEASE_FIXTURE"' > "$T/select-bin/gh"
  printf '%s\n' '#!/data/data/com.termux/files/usr/bin/bash' \
    'printf "unexpected download\n" > "$CURL_SENTINEL"; exit 98' > "$T/select-bin/curl"
  chmod 755 "$T/select-bin/gh" "$T/select-bin/curl"
  jq -n --arg u "$U" --arg name "$NAME" --arg sha "sha256:$SHA" '
    {tagName:"v9.9.9",body:"",assets:[
      {name:"llvm-rust-system-dev_9.9.9_aarch64.deb",digest:null},
      {name:"llvm-rust-system-ndk_30.0.1_aarch64.deb",digest:null},
      {name:$name,digest:$sha}
    ] | map(. + {url:($u + "/" + .name)})}
  ' > "$T/release.json" || exit 2
  select_release() {
    local tag=$1 fixture=$2
    shift 2
    PATH="$T/select-bin:$PATH" EXPECTED_TAG="$tag" \
      RELEASE_FIXTURE="$fixture" CURL_SENTINEL="$T/curl-called" TMPDIR="$T" \
      bash "$HERE/tools/verify-release.sh" "$@"
  }
  if out=$(select_release v9.9.9 "$T/release.json" v9.9.9 --check 2>&1) &&
     grep -Fxq "  包  : $NAME" <<< "$out" &&
     grep -Fxq "  URL : $U/$NAME" <<< "$out" &&
     grep -Fxq "  SHA : sha256:$SHA" <<< "$out"; then
    pass "同一个主包 asset 的文件名、URL、digest（body 可空）"
  else
    fail "选错主包或字段错列：$out"
  fi
  jq '.assets |= map(select(.name | startswith("llvm-rust-system_") | not))' "$T/release.json" > "$T/no-main.json" || exit 2
  jq '.assets += [(.assets[2] | .name="llvm-rust-system_9.9.8_aarch64.deb")]' "$T/release.json" > "$T/two-main.json" || exit 2
  for fixture in no-main two-main; do
    rc=0
    out=$(select_release '' "$T/$fixture.json" 2>&1) || rc=$?
    if [ "$rc" = 2 ] && grep -Fq '无法从 latest 选出唯一' <<< "$out"; then
      pass "$fixture：在下载前拒绝"
    else
      fail "$fixture：应明确拒绝，rc=$rc：$out"
    fi
  done
  [ ! -e "$T/curl-called" ] && pass "选择检查和拒绝路径都没有下载" || fail "不应调用 curl"
else
  fail "资产选择回归需要 jq 执行与生产相同的筛选表达式"
fi

echo
echo "=== 汇总: PASS=$PASS FAIL=$FAILED ==="
[ "$FAILED" -eq 0 ]
