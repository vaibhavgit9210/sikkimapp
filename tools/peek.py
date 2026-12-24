"""Look at what the cloud job has kept in the store. Needs the key, so it only works on the Mac
while setup's copy is still here (before `tools/setup.py forget`).

    .venv/bin/python -m tools.peek            status, which days are made, and any problems noted
    .venv/bin/python -m tools.peek clear      empty the list of problems
"""
import json
import re
import sys

from pipeline import vault

# What the job itself writes as its status. Anything else under that name was put there by someone else.
STATUS = re.compile(r"\d\d:\d\d (idle|[A-Za-z0-9 ()]{1,30}: (fetching small copies|planning the edit|making the (vlog|cinematic) cut))")


def shown(text: str) -> str:
    """Fit for a terminal: an error's words can quote a file name or an answer, and those could carry control codes."""
    return "".join(c if c == "\n" or c.isprintable() else "?" for c in text)


if not vault.have_key():
    sys.exit("This Mac no longer holds the key, so the sealed notes cannot be opened here.")
if "clear" in sys.argv:
    vault.store_delete("problems")
    sys.exit("Problems list emptied.")
status = (vault.store_get("status", sealed=False) or b"").decode(errors="replace")
print("status:", status if STATUS.fullmatch(status) else "(none yet)" if not status else "(not a note the job wrote: ignored)")
state = json.loads(vault.store_get("state") or b'{"days": {}, "music": []}')
for day, made in sorted(state["days"].items()):
    print(f"  {day}: version {made['made']}, {len(made['ids'])} items, titled {made['title']!r}")
problems = json.loads(vault.store_get("problems") or b"[]")
print(f"problems noted: {len(problems)}")
for note in problems:
    print(f"\n--- {shown(str(note['at']))}\n{shown(str(note['what']))}")
