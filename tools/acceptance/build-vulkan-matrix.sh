#!/data/data/com.termux/files/usr/bin/bash
# Build-only Vulkan matrix smoke artifacts. This script never launches the GPU test.
set -euo pipefail

usage() {
    printf 'Usage: %s PREFIX_EXTRACT QA_DIR [GLSLC]\n' "${0##*/}" >&2
    printf 'Optional overrides: VULKAN_INCLUDE, VULKAN_LIBRARY, TERMUX_PREFIX\n' >&2
}

if [[ $# -lt 2 || $# -gt 3 ]]; then
    usage
    exit 2
fi

HERE=$(CDPATH= cd -- "${BASH_SOURCE[0]%/*}" && pwd -P)
INPUT=$1
QA_DIR=$2
if [[ -x "$INPUT/bin/clang" ]]; then
    M=$(realpath -e -- "$INPUT")
elif [[ -x "$INPUT/data/data/com.termux/files/usr/bin/clang" ]]; then
    M=$(realpath -e -- "$INPUT/data/data/com.termux/files/usr")
else
    printf 'No extracted clang found under: %s\n' "$INPUT" >&2
    exit 2
fi
mkdir -p -- "$QA_DIR"
QA_DIR=$(CDPATH= cd -- "$QA_DIR" && pwd -P)
case "$QA_DIR" in
    "$HERE"|"$HERE"/*)
        printf 'QA_DIR must be outside tools/acceptance: %s\n' "$QA_DIR" >&2
        exit 64
        ;;
esac
OUT="$QA_DIR/vulkan-matrix-build"
mkdir -p -- "$OUT"

TERMUX_PREFIX=${TERMUX_PREFIX:-/data/data/com.termux/files/usr}
GLSLC_PATH=${3:-${GLSLC:-$TERMUX_PREFIX/bin/glslc}}
VULKAN_INCLUDE=${VULKAN_INCLUDE:-$M/include}
VULKAN_LIBRARY=${VULKAN_LIBRARY:-$M/lib/libvulkan.so}
FIX="$HERE/fixtures"

[[ -x "$M/bin/clang" ]] || { printf 'Compiler is not executable: %s\n' "$M/bin/clang" >&2; exit 3; }
[[ -x "$GLSLC_PATH" ]] || { printf 'glslc is not executable: %s\n' "$GLSLC_PATH" >&2; exit 3; }
for f in "$FIX/vk-matrix-smoke.c" "$FIX/vk-matrix.comp"; do
    [[ -r "$f" ]] || { printf 'Missing fixture: %s\n' "$f" >&2; exit 3; }
done
[[ -r "$VULKAN_INCLUDE/vulkan/vulkan.h" ]] || { printf 'Missing Vulkan header: %s/vulkan/vulkan.h\n' "$VULKAN_INCLUDE" >&2; exit 3; }
[[ -e "$VULKAN_LIBRARY" ]] || { printf 'Missing Vulkan loader link input: %s\n' "$VULKAN_LIBRARY" >&2; exit 3; }

"$M/bin/clang" -std=c11 -O2 -I"$VULKAN_INCLUDE" \
    "$FIX/vk-matrix-smoke.c" "$VULKAN_LIBRARY" -ldl -o "$OUT/vk-matrix-smoke"

compile_spv() {
    local name=$1
    shift
    "$GLSLC_PATH" --target-env=vulkan1.3 -fshader-stage=compute "$@" \
        -o "$OUT/$name.spv" "$FIX/vk-matrix.comp"
    [[ -s "$OUT/$name.spv" ]]
}

compile_spv f16-f32 -DHALF_INPUT=1
compile_spv f16-f16 -DHALF_INPUT=1 -DHALF_ACC=1
compile_spv i8-i32
compile_spv u8-u32 -DUNSIGNED_INPUT=1

[[ -x "$OUT/vk-matrix-smoke" ]]
printf 'PASS build-only: clang executable and four SPIR-V modules at %s (not executed)\n' "$OUT"
