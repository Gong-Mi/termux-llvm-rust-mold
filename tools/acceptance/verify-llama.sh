#!/data/data/com.termux/files/usr/bin/bash
# Exact-package native configure and one real llama.cpp shader-generation witness.
set -euo pipefail
P=${TERMUX_PREFIX:-/data/data/com.termux/files/usr}
M_IN=${1:?usage: verify-llama.sh PREFIX_EXTRACT LLAMA_SOURCE QA_DIR}
S_IN=${2:?usage: verify-llama.sh PREFIX_EXTRACT LLAMA_SOURCE QA_DIR}
Q_IN=${3:?usage: verify-llama.sh PREFIX_EXTRACT LLAMA_SOURCE QA_DIR}
if [[ -x "$M_IN/bin/clang" ]]; then
    M=$(realpath -e -- "$M_IN")
elif [[ -x "$M_IN/data/data/com.termux/files/usr/bin/clang" ]]; then
    M=$(realpath -e -- "$M_IN/data/data/com.termux/files/usr")
else
    printf 'No extracted clang found under: %s\n' "$M_IN" >&2
    exit 2
fi
S=$(realpath -e -- "$S_IN")
mkdir -p -- "$Q_IN"
Q=$(CDPATH= cd -- "$Q_IN" && pwd -P)
C="$Q/llama-cmake"
G="$Q/llama-add"
mkdir -p -- "$G" "$Q/llama-home" "$Q/tmp" "$Q/logs"
env0=(env -i PATH="$M/bin:$P/bin:/system/bin" HOME="$Q/llama-home" TMPDIR="$Q/tmp" ANDROID_ROOT=/system PREFIX="$P")
"${env0[@]}" "$M/bin/llvm-llama-vulkan-configure" "$S" "$C" > "$Q/logs/llama-configure-final.log" 2>&1
rg 'Found Vulkan|GL_KHR_cooperative_matrix supported by glslc|Including Vulkan backend' "$Q/logs/llama-configure-final.log"
rg -Fq "CMAKE_CXX_COMPILER:STRING=$M/bin/clang++" "$C/CMakeCache.txt"
"$P/bin/ninja" -C "$C" -t targets all > "$Q/logs/llama-targets-final.log"
for t in llama-cli llama-bench ggml-vulkan; do rg -x "$t: phony" "$Q/logs/llama-targets-final.log"; done
"${env0[@]}" CC="$M/bin/clang" CXX="$M/bin/clang++" "$P/bin/cmake" --build "$C" --target vulkan-shaders-gen --parallel 2 > "$Q/logs/llama-shaders-final.log" 2>&1
B="$C/Release/vulkan-shaders-gen"
[[ -x "$B" ]]
rg -Fq "Check for working CXX compiler: $M/bin/clang++" "$Q/logs/llama-shaders-final.log"
# Upstream intentionally does header generation and per-source generation as two commands.
"${env0[@]}" "$B" --output-dir "$G" --target-hpp "$G/ggml-vulkan-shaders.hpp" > "$Q/logs/llama-header-final.log" 2>&1
"${env0[@]}" "$B" --glslc "$P/bin/glslc" --source "$S/ggml/src/ggml-vulkan/vulkan-shaders/add.comp" --output-dir "$G" --target-hpp "$G/ggml-vulkan-shaders.hpp" --target-cpp "$G/add.cpp" > "$Q/logs/llama-add-shader-final.log" 2>&1
[[ -s "$G/ggml-vulkan-shaders.hpp" && -s "$G/add.cpp" ]]
shopt -s nullglob
f=("$G/"*.spv)
[[ ${#f[@]} -eq 32 ]]
for p in "${f[@]}"; do "$P/bin/spirv-val" --target-env vulkan1.3 "$p"; done
"${env0[@]}" "$M/bin/clang++" -std=c++17 -O1 -c "$G/add.cpp" -o "$G/add.o"
"$P/bin/llvm-nm" --defined-only "$G/add.o" > "$Q/logs/llama-add-symbols-final.log"
rg -q ' add_f16_f16_f16_data$' "$Q/logs/llama-add-symbols-final.log"
printf 'EXACT_LLAMA_CONFIG_CLI_BENCH_GENERATOR_OK spv=%s\n' "${#f[@]}"
