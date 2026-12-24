"""tools/setup.py from start to finish with every outside service replaced by a stand-in:
the four sign-ins, the sealed vault, the Actions secret, then going live. Touches nothing real.

    .venv/bin/python tests/test_setup.py
"""
import base64
import builtins
import datetime as dt
import getpass
import importlib.util
import json
import pathlib
import sys
import tempfile
import types

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from nacl import encoding, public  # noqa: E402

from pipeline import icloud, vault  # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp())
vault.KEY_FILE, vault.VAULT_FILE = tmp / "key", tmp / "vault"
github_key = public.PrivateKey.generate()
seen = {"requests": [], "ran": [], "secret": None, "dispatch": None}


class Reply:
    def __init__(self, body=None, status=200): self.body, self.status_code, self.ok = body or {}, status, status < 300
    def json(self): return self.body
    def raise_for_status(self): assert self.ok


def fake_request(method):
    def call(url, **kw):
        seen["requests"].append((method, url.split("?")[0].replace("bot123:ABC", "bot<t>")))
        if "getMe" in url: return Reply({"ok": True, "result": {"username": "trip_bot"}})
        if "getUpdates" in url: return Reply({"ok": True, "result": [{"update_id": 7, "message": {"chat": {"id": 4242, "type": "private", "first_name": "Owner"}}}]})
        if "api.telegram.org" in url: return Reply({"ok": True})
        if "generativelanguage" in url: return Reply({"models": [{}, {}]})
        if url.endswith("/actions/secrets/public-key"):
            return Reply({"key": github_key.public_key.encode(encoding.Base64Encoder()).decode(), "key_id": "k1"})
        if url.endswith("/actions/secrets/SIKKIM_KEY"):
            seen["secret"] = kw["json"]; return Reply(status=201)
        if url.endswith("/dispatches"):
            seen["dispatch"] = kw["json"]; return Reply(status=204)
        if "api.github.com" in url: return Reply({"private": False})
        raise AssertionError(f"unexpected request {url}")
    return call


def load_setup(argv):
    sys.argv = ["setup.py", *argv]
    spec = importlib.util.spec_from_file_location("trip_setup", ROOT / "tools" / "setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SESSION = tmp / "session"
    module.requests = types.SimpleNamespace(get=fake_request("GET"), post=fake_request("POST"), put=fake_request("PUT"))
    module.subprocess = types.SimpleNamespace(run=lambda args, **kw: (seen["ran"].append([pathlib.Path(a).name for a in args]), seen.update(args=args), types.SimpleNamespace(returncode=0))[2])
    return module


typed = iter(["me@example.com", "123456"])
hidden = iter(["apple-pass", "123:ABC", "gemini-key", "github_pat_x"])
builtins.input = lambda prompt="": next(typed)
getpass.getpass = lambda prompt="": next(hidden)
asked = []
icloud.sign_in = lambda apple_id, password, session, get_code, say=print: asked.append(get_code(0)) or "api"
icloud.library = lambda api: types.SimpleNamespace(recently_added=lambda: iter([types.SimpleNamespace(added_date=dt.datetime.now(dt.timezone.utc))]))

problems = []
def check(label, ok):
    print(("ok  " if ok else "BAD ") + label)
    if not ok: problems.append(label)

load_setup([]).main()
secrets = json.loads(vault.unseal(vault.VAULT_FILE.read_bytes()))
check("all four sign-ins are in the sealed vault", secrets == {"apple_id": "me@example.com", "apple_password": "apple-pass", "tg_token": "123:ABC",
                                                               "tg_chat": 4242, "tg_bot": "trip_bot", "gemini_key": "gemini-key", "gh_token": "github_pat_x"})
check("the code typed at the prompt reached the sign-in", asked == ["123456"])
check("key and vault are private files", all(oct(p.stat().st_mode)[-3:] == "600" for p in (vault.KEY_FILE, vault.VAULT_FILE)))
opened = public.SealedBox(github_key).decrypt(base64.b64decode(seen["secret"]["encrypted_value"])).decode()
check("GitHub received the vault key, sealed for it alone", opened == vault.KEY_FILE.read_text().strip() and seen["secret"]["key_id"] == "k1")
check("then it deployed", seen["ran"] == [["bash", "deploy.sh"]])
check("and started a first cloud video from the latest footage", seen["dispatch"] == {"ref": "main", "inputs": {"mode": "make", "day": "latest"}})
check("no secret appears in what was printed about requests", not any("ABC" in url or "pass" in url for _, url in seen["requests"]))

seen.update(ran=[], dispatch=None)
load_setup([]).main()
check("a second run asks nothing and changes nothing", seen["ran"] == [] and seen["dispatch"] is None)
load_setup(["live"]).main()
check("'live' sends everything to the cloud again", seen["ran"] == [["bash", "deploy.sh"]] and seen["dispatch"] is not None)

setup = load_setup([])
setup.sys = types.SimpleNamespace(platform="darwin", executable="/venv/python", argv=["setup.py", "apple"])
opened = setup.open_window()
launcher = pathlib.Path(seen["args"][1]).read_text().splitlines()
check("with no keyboard it opens itself in a Terminal window", opened == 0 and seen["ran"][-1] == ["open", "setup.command"]
      and launcher[3].startswith("/venv/python -u ") and launcher[3].endswith("tools/setup.py apple 2>&1 | tee .setup.log"))
try:
    raise ConnectionError("Max retries exceeded with url: /bot123:ABC/getMe (Caused by X)")    # what requests says when the network drops
except ConnectionError as error:
    check("an error is reported without the token it carried", "ABC" not in vault.clean(error) and setup.where(error).startswith("test_setup.py:"))

print("PROBLEMS:", problems or "none")
sys.exit(1 if problems else 0)
