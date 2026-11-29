# Termux NDK simpleperf host tool

The Android target binary in the package is from the NDK. Do not deploy the
Termux host binary to another Android device: it links against Termux libraries.

The host patch is based on AOSP `platform/system/extras` commit
`fc2494a2abd7ab21774d03deb09c1362bbb0bba8`. Only the literal offline `report`
path and a few exact help invocations avoid a recording permission check.
Other commands still enter the original Android check. Neither installing the
extension nor reading a saved recording requires changing `security.perf_harden`.

## Build against an existing Termux simpleperf CMake/Ninja build

`SIMPLEPERF_SRC` must be the source root of a finished native Termux CMake
build at the stated commit, including the Termux CMake inputs and generated
objects in `SIMPLEPERF_SRC/build`. This recipe does not download or reconstruct
those external inputs from this packaging repo. It compiles the patched
entrypoint, relinks against the existing build without editing it, and copies
the unchanged Python report library to the same outputs directory.

```sh
set -e -o pipefail
PACKAGING=$(realpath packaging)    # run from this repo
BASE=fc2494a2abd7ab21774d03deb09c1362bbb0bba8
: "${SIMPLEPERF_SRC:?point to the original AOSP source and Termux build}"
W=$(mktemp -d)
mkdir "$W/src"
git -C "$SIMPLEPERF_SRC" archive "$BASE" simpleperf/main.cpp | tar -xf - -C "$W/src"
patch -d "$W/src" -p1 -i "$PACKAGING/simpleperf-termux/simpleperf-termux-offline-report.patch"
python3 "$PACKAGING/simpleperf-termux/test-offline-policy.py" \
  --main-cpp "$W/src/simpleperf/main.cpp" --output-dir "$W/tests"
python3 "$PACKAGING/simpleperf-termux/relink-existing-build.py" \
  --source-root "$SIMPLEPERF_SRC" --build-dir "$SIMPLEPERF_SRC/build" \
  --patched-main "$W/src/simpleperf/main.cpp" --output-dir "$W/host"
"$W/host/simpleperf" --help
"$W/host/simpleperf" report -i "$SIMPLEPERF_SRC/simpleperf/scripts/test/script_testdata/perf_with_long_callchain.data"
SP_BUILD="$W/host" bash "$PACKAGING/build-deb-ndk.sh"
```

The report should show one sample. The predicate test exercises selection
without running live recording or touching device properties. `build-deb-ndk.sh`
also expects the r30-beta2 reference SDK and the Termux NDK overlay; set `NDK_REF`
and `NDK_OVERLAY` if these aren't at the defaults in the build script.
