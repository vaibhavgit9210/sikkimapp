#!/bin/bash
# What the test workflow runs on GitHub's Linux machines, the same kind the nightly job uses.
# The outcome is also written as annotations, which can be read without signing in.
set -uo pipefail
cd "$(dirname "$0")/.."
tmp="${RUNNER_TEMP:-/tmp}/sikkim-test"
rm -rf "$tmp" && mkdir -p "$tmp"
note() {    # note <notice|error> <title> <file>: the end of the file as one annotation
  echo "::$1 title=$2::$(tail -c 3000 "$3" | sed -e 's/%/%25/g' | awk '{printf "%s%%0A", $0}')"
}

{
  ffmpeg -version | head -1
  python --version
  python -c "
import os
from pipeline import media
need = 'tonemap sidechaincompress gblur vignette colorbalance drawbox dynaudnorm alimiter silencedetect eq overlay'.split()
print('filters missing:', [f for f in need if not media.has_filter(f)] or 'none')
print('zscale (HDR clips):', media.has_filter('zscale'), '| processors:', os.cpu_count())"
} > "$tmp/environment.log" 2>&1
note notice environment "$tmp/environment.log"

if ! bash tests/make_clips.sh "$tmp/clips" > "$tmp/clips.log" 2>&1; then
  note error "make_clips FAILED" "$tmp/clips.log"; cat "$tmp/clips.log"; exit 1
fi
status=0
for name in render day; do
  start=$SECONDS
  if python "tests/test_$name.py" "$tmp/clips" "$tmp/$name" > "$tmp/$name.log" 2>&1; then
    echo "took $((SECONDS - start)) s" >> "$tmp/$name.log"
    note notice "test_$name passed" "$tmp/$name.log"
  else
    note error "test_$name FAILED" "$tmp/$name.log"; status=1
  fi
  cat "$tmp/$name.log"
done
exit $status
