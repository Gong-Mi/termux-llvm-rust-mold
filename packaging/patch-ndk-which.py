#!/data/data/com.termux/files/usr/bin/python
"""Patch staged NDK ndk-which to use a writable, cleaned-up Termux temp dir."""

from pathlib import Path
import sys


OLD_SKELETON = '''# create a temporary skeleton project so that we can leverage build-local.mk
TMPDIR=/tmp/ndk-which-$$
mkdir -p $TMPDIR/jni
cat >$TMPDIR/jni/Android.mk << "END_OF_FILE"
include $(CLEAR_VARS)
END_OF_FILE'''
NEW_SKELETON = '''# create a temporary skeleton project so that we can leverage build-local.mk
TMPBASE="${TMPDIR:-/data/data/com.termux/files/usr/tmp}"
TMPDIR=$(mktemp -d "$TMPBASE/ndk-which.XXXXXXXX") || {
  echo "ndk-which: failed to create temporary directory under $TMPBASE" >&2
  exit 1
}
cleanup_tmpdir() {
  local status=$?
  trap - EXIT
  if ! rm -rf -- "$TMPDIR"; then
    echo "ndk-which: failed to clean temporary directory $TMPDIR" >&2
    if [ "$status" -eq 0 ]; then status=1; fi
  fi
  exit "$status"
}
trap cleanup_tmpdir EXIT
if ! mkdir -p "$TMPDIR/jni"; then
  echo "ndk-which: failed to create temporary project in $TMPDIR" >&2
  exit 1
fi
cat >"$TMPDIR/jni/Android.mk" << "END_OF_FILE"
include $(CLEAR_VARS)
END_OF_FILE'''
OLD_CLEANUP = "rm -Rf $TMPDIR\n"


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} STAGED_NDK_WHICH", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"expected a staged regular script, not a link: {path}")
    text = path.read_text()
    if text.count(OLD_SKELETON) != 1:
        raise SystemExit(f"expected one original ndk-which temp block in {path}")
    if text.count(OLD_CLEANUP) != 1:
        raise SystemExit(f"expected one original ndk-which cleanup line in {path}")
    text = text.replace(OLD_SKELETON, NEW_SKELETON, 1)
    text = text.replace(OLD_CLEANUP, "", 1)
    path.write_text(text)
    print(f"patched staged ndk-which: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
