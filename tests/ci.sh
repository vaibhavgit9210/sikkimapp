#!/bin/bash
# What the test workflow runs on GitHub's Linux machines, the same kind the nightly job uses:
#   bash tests/ci.sh logic | clips | render | day
# The outcome of each stage is also written as an annotation, which can be read without signing in.
set -uo pipefail
cd "$(dirname "$0")/.."
tmp="/tmp/sikkim-test"      # under /tmp, as the real job's work folder is, so the boxed ffmpeg is tried on the same footing
mkdir -p "$tmp"
log="$tmp/$1.log"
note() {    # note <notice|error> <title>: the end of the stage's log as one annotation
  echo "::$1 title=$2::$(tail -c 3000 "$log" | sed -e 's/%/%25/g' | awk '{printf "%s%%0A", $0}')"
}
start=$SECONDS
case "$1" in
  clips)
    {
      ffmpeg -version | head -1
      python --version
      python -c "
import os
from pipeline import media
need = 'tonemap sidechaincompress gblur vignette colorbalance drawbox dynaudnorm alimiter silencedetect eq overlay zoompan'.split()
print('filters missing:', [f for f in need if not media.has_filter(f)] or 'none')
print('zscale (HDR clips):', media.has_filter('zscale'), '| processors:', os.cpu_count())"
    } > "$log" 2>&1
    bash tests/make_clips.sh "$tmp/clips" >> "$log" 2>&1
    status=$? ;;
  logic)
    # Every test runs even if an earlier one fails, and the log is kept short enough to fit the annotation whole:
    # each test's count, anything BAD, and for the box (the one thing only this machine can prove) every line.
    status=0
    : > "$log"
    for run in "python tests/test_box.py" "python tests/test_main.py" "python tests/test_signin.py" "python tests/test_setup.py" "node tests/test_worker.mjs"; do
      failed=0
      out=$($run 2>&1) || failed=1
      echo "== ${run#* }: $(grep -c '^ok' <<< "$out") ok$([ $failed = 1 ] && echo ', FAILED')" >> "$log"
      case "$run" in *test_box*) grep -E "^ok" <<< "$out" >> "$log" ;; esac
      grep -E "^(BAD|PROBLEMS: \[)" <<< "$out" >> "$log"
      if [ $failed = 1 ] && ! grep -qE "^BAD" <<< "$out"; then tail -n 4 <<< "$out" >> "$log"; fi
      [ $failed = 1 ] && status=1
    done ;;
  render|day)
    python "tests/test_$1.py" "$tmp/clips" "$tmp/$1" > "$log" 2>&1
    status=$? ;;
  *) echo "unknown stage $1"; exit 2 ;;
esac
echo "took $((SECONDS - start)) s" >> "$log"
cat "$log"
if [ "$status" = 0 ]; then note notice "$1 passed"; else note error "$1 FAILED"; fi
exit "$status"
