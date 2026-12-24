"""The sign-in with no password kept, tried with the real iCloud library against a pretend Apple.
What must hold: nothing that could count as a password attempt ever leaves, a refused session is
reported as such, an outage is not mistaken for one, and a refusal is asked about twice.

    .venv/bin/python tests/test_signin.py
"""
import json
import pathlib
import sys
import tempfile

import requests
from requests.adapters import HTTPAdapter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pipeline import icloud, main, vault  # noqa: E402

seen, replies = [], {}
TRUSTED = {"dsInfo": {"hsaVersion": 2, "dsid": "1"}, "hsaTrustedBrowser": True, "hsaChallengeRequired": False,
           "webservices": {"ckdatabasews": {"url": "https://example.invalid", "status": "active"}},
           "apps": {"photos": {"canLaunchWithOneFactor": True}}}


def pretend_apple(self, request, **kw):
    body = request.body.decode() if isinstance(request.body, bytes) else (request.body or "")
    seen.append((request.url.split("/")[2], request.url.split("?")[0].rsplit("/", 1)[-1], body))
    status, payload = replies.get(seen[-1][1], (500, {}))
    reply = requests.Response()
    reply.status_code, reply.url, reply.request, reply.reason = status, request.url, request, "pretend"
    reply.headers["Content-Type"] = "application/json"
    reply._content = json.dumps(payload).encode()
    return reply


HTTPAdapter.send = pretend_apple


def saved_session() -> pathlib.Path:
    folder = pathlib.Path(tempfile.mkdtemp()) / "session"
    folder.mkdir()
    (folder / "nobodyexamplecom.session").write_text(json.dumps(
        {"session_token": "SESSION-TOKEN", "trust_token": "TRUST-TOKEN", "account_country": "IND", "client_id": "auth-1"}))
    return folder


def sign_in(login, folder=None, password=None) -> str:
    seen.clear()
    replies["validate"] = replies["accountLogin"] = login
    try:
        icloud.sign_in("nobody@example.com", password, folder or saved_session(), get_code=lambda attempt: None)
        return "signed in"
    except Exception as error:
        return type(error).__name__


problems = []
def check(label, ok):
    print(("ok  " if ok else "BAD ") + label)
    if not ok: problems.append(label)

only_the_token = lambda: (all(host == "setup.icloud.com" for host, _, _ in seen)                 # noqa: E731
                          and not any("password" in body.lower() for _, _, body in seen))

empty = pathlib.Path(tempfile.mkdtemp()) / "session"
check("no saved session and no password: stops before anything is sent", sign_in((200, TRUSTED), empty) == "NeedsPassword" and not seen)
check("a saved session Apple accepts signs in, with the token only", sign_in((200, TRUSTED)) == "signed in" and seen and only_the_token())
check("a session Apple refuses is reported as ended", sign_in((401, {})) == "NeedsPassword")
check("  and nothing like a password attempt was sent", len(seen) == 1 and only_the_token() and "SESSION-TOKEN" in seen[0][2])
check("a session Apple no longer trusts is reported as ended", sign_in((200, dict(TRUSTED, hsaTrustedBrowser=False))) == "NeedsPassword" and only_the_token())
check("an outage at Apple is not mistaken for an ended session", sign_in((503, {})) not in ("NeedsPassword", "signed in") and only_the_token())

# The job's own wrapper: one refusal is asked about again from the saved copy before it is believed.
store, tries, waits = {"session": vault.pack_dir(saved_session())}, [], []
vault.store_get = lambda name, sealed=True: store.get(name)
main.time.sleep = waits.append
real_sign_in = icloud.sign_in


def refused_once(apple_id, password, session_dir, get_code):
    tries.append(sorted(p.name for p in session_dir.iterdir()))
    (session_dir / "left-behind").write_text("x")
    if len(tries) == 1:
        raise icloud.NeedsPassword()
    return "api"


icloud.sign_in = refused_once
work = pathlib.Path(tempfile.mkdtemp()) / "session"
check("a first refusal is tried once more, from a clean copy of the saved session",
      main.open_icloud({"apple_id": "nobody@example.com"}, None, work) == "api" and tries == [["nobodyexamplecom.session"]] * 2 and waits == [60])


def refused(apple_id, password, session_dir, get_code):
    tries.append(1)
    raise icloud.NeedsPassword()


icloud.sign_in, tries[:] = refused, []
try:
    main.open_icloud({"apple_id": "nobody@example.com"}, None, pathlib.Path(tempfile.mkdtemp()) / "session")
    outcome = "signed in"
except icloud.NeedsPassword:
    outcome = "ended"
check("a second refusal is believed, and it stops there", outcome == "ended" and len(tries) == 2)
icloud.sign_in = real_sign_in

print("PROBLEMS:", problems or "none")
sys.exit(1 if problems else 0)
