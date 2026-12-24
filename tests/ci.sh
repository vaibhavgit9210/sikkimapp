#!/bin/bash
# What the test workflow runs on GitHub's Linux machines, the same kind the nightly job uses:
#   bash tests/ci.sh logic | clips | render | day
# The outcome of each stage is also written as an annotation, which can be read without signing in.
set -uo pipefail
cd "$(dirname "$0")/.."
tmp="${RUNNER_TEMP:-/tmp}/sikkim-test"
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
    { python tests/test_main.py && python tests/test_setup.py; } 2>&1 | grep -E "^(ok|BAD|PROBLEMS)" > "$log"
    status=${PIPESTATUS[0]} ;;
  render|day)
    python "tests/test_$1.py" "$tmp/clips" "$tmp/$1" > "$log" 2>&1
    status=$? ;;
  *) echo "unknown stage $1"; exit 2 ;;
esac
echo "took $((SECONDS - start)) s" >> "$log"
cat "$log"
if [ "$status" = 0 ]; then note notice "$1 passed"; else note error "$1 FAILED"; fi
exit "$status"
