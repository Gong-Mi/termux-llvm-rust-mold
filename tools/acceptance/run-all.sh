#!/data/data/com.termux/files/usr/bin/bash
# Run the acceptance gates in a fixed order; each gate gets an isolated QA directory.
set -euo pipefail

usage() {
    printf 'Usage: %s PREFIX_EXTRACT QA_DIR\n' "${0##*/}" >&2
    printf 'GATES selects a subset: native,tooling,expanded,extras,ndk,rust-llvm-relation\n' >&2
}

if [[ $# != 2 ]]; then
    usage
    exit 2
fi

HERE=$(CDPATH= cd -- "${BASH_SOURCE[0]%/*}" && pwd -P)
INPUT=$1
QA_DIR=$2
if [[ -x "$INPUT/bin/clang" ]]; then
    PREFIX=$(realpath -e -- "$INPUT")
elif [[ -x "$INPUT/data/data/com.termux/files/usr/bin/clang" ]]; then
    PREFIX=$(realpath -e -- "$INPUT/data/data/com.termux/files/usr")
else
    printf 'No extracted LLVM prefix found under: %s\n' "$INPUT" >&2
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
PYTHON=${PYTHON:-python3}
LLVM_SOURCE=${LLVM_SOURCE:-}
HOST_PREFIX=${HOST_PREFIX:-${TERMUX_PREFIX:-/data/data/com.termux/files/usr}}
NDK_TOOLCHAIN=${NDK_TOOLCHAIN:-$PREFIX/opt/android-ndk/toolchains/llvm/prebuilt/linux-x86_64}

raw_gates=${GATES:-native,tooling,expanded,extras,rust-llvm-relation}
normalized_gates=${raw_gates//,/ }
read -r -a requested <<< "$normalized_gates"
if ((${#requested[@]} == 0)); then
    printf 'GATES selected no gates\n' >&2
    exit 2
fi
declare -A selected=()
for gate in "${requested[@]}"; do
    case "$gate" in
        native|tooling|expanded|extras|ndk|rust-llvm-relation)
            selected["$gate"]=1
            ;;
        rust)
            selected[rust-llvm-relation]=1
            ;;
        inventory|lldb-scripting)
            printf '%s is deliberately not a run-all gate; see README.md and run its dedicated verifier when needed.\n' "$gate" >&2
            exit 2
            ;;
        *)
            printf 'Unknown GATES entry: %s\n' "$gate" >&2
            usage
            exit 2
            ;;
    esac
done

need_llvm_source() {
    if [[ -z "$LLVM_SOURCE" || ! -d "$LLVM_SOURCE" ]]; then
        printf 'This gate needs LLVM_SOURCE to name a complete LLVM source tree.\n' >&2
        exit 2
    fi
}

run_native() {
    mkdir -p -- "$QA_DIR/native"
    "$PYTHON" "$HERE/verify_native.py" "$PREFIX" --tmp "$QA_DIR/native" --layer runtime
}

run_tooling() {
    mkdir -p -- "$QA_DIR/tooling"
    local source=${LLVM_SOURCE:-$PREFIX}
    "$PYTHON" "$HERE/verify_tooling.py" "$PREFIX" --tmp "$QA_DIR/tooling" --source "$source" \
        --case multicall \
        --case clang-frontends \
        --case interpreter-ffi \
        --case debuginfod \
        --case fortran \
        --case bolt \
        --case spirv-tools
}

run_expanded() {
    need_llvm_source
    mkdir -p -- "$QA_DIR/expanded"
    "$PYTHON" "$HERE/verify_expanded.py" "$PREFIX" --tmp "$QA_DIR/expanded" --source "$LLVM_SOURCE"
}

run_extras() {
    need_llvm_source
    [[ -d "$HOST_PREFIX" ]] || { printf 'HOST_PREFIX is not a directory: %s\n' "$HOST_PREFIX" >&2; exit 2; }
    mkdir -p -- "$QA_DIR/extras"
    "$PYTHON" "$HERE/verify_extras.py" "$PREFIX" --tmp "$QA_DIR/extras" \
        --host-prefix "$HOST_PREFIX" --source "$LLVM_SOURCE"
}

run_ndk() {
    [[ -d "$NDK_TOOLCHAIN" ]] || { printf 'NDK toolchain is not a directory: %s\n' "$NDK_TOOLCHAIN" >&2; exit 2; }
    mkdir -p -- "$QA_DIR/ndk-wrappers"
    "$PYTHON" "$HERE/verify_ndk.py" "$PREFIX" "$NDK_TOOLCHAIN" \
        --tmp "$QA_DIR/ndk-wrappers" --host-prefix "$PREFIX"
    # This independent CPU + five-ABI dynamic-C++ gate owns its PRoot setup.
    bash "$HERE/verify-cpu-ndk.sh" "$PREFIX" "$QA_DIR/ndk-cpu"
}

run_rust_relation() {
    bash "$HERE/rust-llvm-relation.sh" "$PREFIX" "$QA_DIR/rust-llvm-relation" "$HERE/fixtures"
}

for gate in native tooling expanded extras ndk rust-llvm-relation; do
    [[ -n ${selected[$gate]+yes} ]] || continue
    printf '\n== acceptance gate: %s ==\n' "$gate"
    case "$gate" in
        native) run_native ;;
        tooling) run_tooling ;;
        expanded) run_expanded ;;
        extras) run_extras ;;
        ndk) run_ndk ;;
        rust-llvm-relation) run_rust_relation ;;
    esac
done
printf '\nACCEPTANCE_GATES_OK\n'
