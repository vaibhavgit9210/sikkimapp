"""tools/setup.py from start to finish with every outside service replaced by a stand-in:
the four sign-ins, the sealed vault, the Actions secret, then going live. Touches nothing real.

    .venv/bin/python tests/test_setup.py
"""
import base64
import builtins
import os
import datetime as dt
import getpass
import importlib.util
import json
import pathlib
import signal
import sys
import tempfile
import types

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from nacl import encoding, public  # noqa: E402

from pipeline import config, icloud, vault  # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp())


class Keychain:                         # stands in for the macOS Keychain
    items = {}
    def get_password(self, service, account): return self.items.get((service, account))
    def set_password(self, service, account, value): self.items[(service, account)] = value
    def delete_password(self, service, account): del self.items[(service, account)]


os.environ.pop("SIKKIM_KEY", None)
vault._keychain = Keychain
vault.PRIVATE, vault.VAULT_FILE, vault.SESSION = tmp, tmp / "private" / "vault.enc", tmp / "session"
vault.SESSION_FILE, vault.SETUP_LOG = tmp / "private" / "session.enc", tmp / "private" / "setup.log"
github_key = public.PrivateKey.generate()
seen = {"requests": [], "sent": [], "ran": [], "secret": None, "dispatch": None, "asked": 0}
# Stand-ins shaped like the real things: the shape is all setup can check before it sends one anywhere.
BOT, GEMINI = "1234567890:AAH" + "x" * 32, "AIza" + "g" * 35
GH, GH_NEW = "github_pat_" + "a" * 40, "github_pat_" + "c" * 40
GH_READ, GH_ACTIONS = "github_pat_" + "r" * 30 + "_readonly", "github_pat_" + "b" * 30 + "_actions_only"      # cannot start the job; can do nothing else
GH_STRAY = "github_pat_" + "s" * 40                     # a GitHub token still on the clipboard at the wrong prompt
real_store_get, real_store = vault.store_get, vault._store
vault.store_get = lambda name, sealed=True: b"{}"       # the worker gives back what it was sent


class Reply:
    def __init__(self, body=None, status=200): self.body, self.status_code, self.ok = body or {}, status, status < 300
    def json(self): return self.body
    def raise_for_status(self): assert self.ok


def fake_request(method):
    def call(url, **kw):
        seen["requests"].append((method, url.split("?")[0].replace("bot" + BOT, "bot<t>")))
        seen["sent"].append(json.dumps([url, kw], default=str))          # everything that left for an outside service
        if "getMe" in url: return Reply({"ok": True, "result": {"username": "trip_bot"}})
        if "getUpdates" in url: return Reply({"ok": True, "result": [       # a stranger finds the bot first; the owner sends the number
            {"update_id": 6, "message": {"text": "/start", "chat": {"id": 666, "type": "private", "first_name": "Stranger"}}},
            {"update_id": 7, "message": {"text": "000 000", "chat": {"id": 666, "type": "private", "first_name": "Stranger"}}},
            {"update_id": 8, "message": {"text": "123 456", "chat": {"id": 4242, "type": "private", "first_name": "Owner"}}}]})
        if "api.telegram.org" in url: return Reply({"ok": True})
        if "generativelanguage" in url: return Reply({"models": [{}, {}]})
        if url.endswith("/actions/secrets/public-key"):
            if seen["secret"] is not None:          # the key is uploaded: the owner is now taking the Secrets permission away
                seen["asked"] += 1                  # GitHub is slow to apply the edit the first time; a second token never had it
                if seen["asked"] > 1 or kw["headers"]["Authorization"].endswith("actions_only"):
                    return Reply(status=403)
            return Reply({"key": github_key.public_key.encode(encoding.Base64Encoder()).decode(), "key_id": "k1"})
        if url.endswith("/actions/secrets/" + config.SECRET_NAME):
            seen["secret"] = kw["json"]; return Reply(status=201)
        if url.endswith("/dispatches"):
            seen["dispatch"] = kw["json"]; return Reply(status=204)
        if url.endswith("/enable"):                 # a harmless write: only a token with Actions read and write may
            return Reply(status=403 if kw["headers"]["Authorization"].endswith("readonly") else 204)
        if "api.github.com" in url: return Reply({"private": False})
        raise AssertionError(f"unexpected request {url}")
    return call


def load_setup(argv):
    sys.argv = ["setup.py", *argv]
    spec = importlib.util.spec_from_file_location("trip_setup", ROOT / "tools" / "setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SESSION, module.LOG = vault.SESSION, tmp / "private" / "setup.log"
    module.randbelow = lambda below: 123456
    module.requests = types.SimpleNamespace(get=fake_request("GET"), post=fake_request("POST"), put=fake_request("PUT"))
    module.subprocess = types.SimpleNamespace(run=lambda args, **kw: (seen["ran"].append([pathlib.Path(a).name for a in args]), seen.update(args=args), types.SimpleNamespace(returncode=0))[2])
    return module


typed, hidden = [], []                  # what the owner types at the prompts, and at the hidden prompts
def answers(plain, secret): typed[:], hidden[:] = plain, secret
builtins.input = lambda prompt="": typed.pop(0)
getpass.getpass = lambda prompt="": hidden.pop(0)
# The owner pastes the Apple password into every later prompt by mistake before pasting the right thing, types a word
# where Enter was wanted, and first makes a token that can read the job but not start it. Enter: do not keep the password.
answers(["me@example.com", "123456", ""], ["apple-pass", "apple-pass", "hunter2", GEMINI, BOT, "apple-pass", BOT, GH_STRAY, GEMINI,
                                          "apple-pass", BOT, GEMINI, GH_READ, GH, "done", "apple-pass", "", ""])
asked = []
def fake_sign_in(apple_id, password, session, get_code, say=print):
    session.mkdir(parents=True, exist_ok=True)
    (session / "cookies").write_text("a live sign-in")
    asked.append(get_code(0))
    return "api"
icloud.sign_in = fake_sign_in
icloud.library = lambda api: types.SimpleNamespace(recently_added=lambda: iter([types.SimpleNamespace(added_date=dt.datetime.now(dt.timezone.utc))]))

problems = []
def check(label, ok):
    print(("ok  " if ok else "BAD ") + label)
    if not ok: problems.append(label)

load_setup([]).main()
secrets = json.loads(vault.unseal(vault.VAULT_FILE.read_bytes(), "vault"))
check("the sign-ins are in the sealed vault, and the Apple password is not", secrets == {
    "apple_id": "me@example.com", "tg_token": BOT, "tg_chat": 4242, "tg_bot": "trip_bot", "gemini_key": GEMINI, "gh_token": GH})
check("a wrong paste at a token prompt is turned away by its shape: nothing of it was sent anywhere or saved",
      not any(word in sent for sent in seen["sent"] for word in ("apple-pass", "hunter2", "done")) and len(seen["sent"]) > 10)
check("  one token pasted at another's prompt is turned away the same way: each reached only its own service",
      GH_STRAY not in "".join(seen["sent"])
      and all("api.telegram.org" in sent for sent in seen["sent"] if BOT in sent)
      and all("generativelanguage" in sent for sent in seen["sent"] if GEMINI in sent)
      and all("api.github.com" in sent for sent in seen["sent"] if "github_pat_" in sent))
check("a token that can read the job but not start it is not accepted", any(GH_READ in sent and "/enable" in sent for sent in seen["sent"]) and secrets["gh_token"] == GH)
check("the code typed at the prompt reached the sign-in", asked == ["123456"])
check("only the chat that sent the pairing number got the bot", secrets["tg_chat"] == 4242)
unpacked = tmp / "unpacked"
vault.unpack_dir(vault.unseal(vault.SESSION_FILE.read_bytes(), "session"), unpacked)
check("the iCloud sign-in rests on disk sealed only, never in the clear", not vault.SESSION.exists() and oct(vault.SESSION_FILE.stat().st_mode)[-3:] == "600"
      and (unpacked / "cookies").read_text() == "a live sign-in" and not any(b"a live sign-in" in p.read_bytes() for p in (tmp / "private").rglob("*") if p.is_file()))
check("the key is in the Keychain and nowhere on disk", list(Keychain.items) == [vault.KEYCHAIN] and len(base64.urlsafe_b64decode(vault.key_text())) == 32
      and not any(vault.key_text().encode() in p.read_bytes() for p in tmp.rglob("*") if p.is_file()))
check("the sealed sign-ins are a private file in a private folder", oct(vault.VAULT_FILE.stat().st_mode)[-3:] == "600" and oct(vault.VAULT_FILE.parent.stat().st_mode)[-3:] == "700"
      and b"apple-pass" not in vault.VAULT_FILE.read_bytes() and not list(vault.VAULT_FILE.parent.glob("*.new")))
check("nothing secret was written into the project folder", not any((ROOT / name).exists() for name in (".vault.enc", ".session")))
opened = public.SealedBox(github_key).decrypt(base64.b64decode(seen["secret"]["encrypted_value"])).decode()
check("GitHub received the vault key, sealed for it alone", opened == vault.key_text() and seen["secret"]["key_id"] == "k1")
check("setup did not move on until the token could no longer change the repository's secrets", seen["asked"] == 2 and not typed and not hidden)
check("then it deployed", seen["ran"] == [["bash", "deploy.sh"]])
check("and started a first cloud video from the latest footage", seen["dispatch"] == {"ref": "main", "inputs": {"mode": "make", "day": "latest"}})
check("no secret appears in what was printed about requests", not any("AAH" in url or "pass" in url for _, url in seen["requests"]))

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
      and launcher[3].startswith("/venv/python -u ") and "tools/setup.py apple 2>&1 | tee " in launcher[3] and launcher[3].endswith("setup.log")
      and str(ROOT) not in launcher[3].split("| tee ")[1])
try:
    raise ConnectionError(f"Max retries exceeded with url: /bot{BOT}/getMe (Caused by X)")    # what requests says when the network drops
except ConnectionError as error:
    check("an error is reported without the token it carried", "AAH" not in vault.clean(error) and setup.where(error).startswith("test_setup.py:"))

answers(["me@example.com", "654321", "yes"], ["apple-pass"])
load_setup(["apple"]).main()
kept = json.loads(vault.unseal(vault.VAULT_FILE.read_bytes(), "vault"))
check("asked to keep the password, setup seals it with the rest", kept.get("apple_password") == "apple-pass" and kept["apple_id"] == "me@example.com" and not typed and not hidden)
answers(["me@example.com", "654321", "no"], ["apple-pass"])
load_setup(["apple"]).main()
check("signing in again without keeping it takes the kept password back out", "apple_password" not in json.loads(vault.unseal(vault.VAULT_FILE.read_bytes(), "vault")))

def failing_sign_in(apple_id, password, session, get_code, say=print):
    session.mkdir(parents=True, exist_ok=True)
    (session / "cookies").write_text("half a sign-in")
    raise icloud.NeedsCode()
icloud.sign_in = failing_sign_in
answers(["me@example.com"], ["apple-pass"])
try:
    load_setup(["apple"]).main()
    stopped = False
except SystemExit:
    stopped = True
check("a sign-in that does not finish leaves no session behind, sealed or not", stopped and not vault.SESSION.exists() and not vault.SESSION_FILE.exists())

def window_closed(apple_id, password, session, get_code, say=print):
    session.mkdir(parents=True, exist_ok=True)
    (session / "cookies").write_text("a sign-in past the password")
    os.kill(os.getpid(), signal.SIGHUP)         # what closing the Terminal window sends
    raise AssertionError("setup carried on after its window was closed")
icloud.sign_in = window_closed
answers(["me@example.com"], ["apple-pass"])
try:
    load_setup(["apple"]).main()
    stopped = False
except SystemExit:
    stopped = True
signal.signal(signal.SIGHUP, signal.SIG_DFL), signal.signal(signal.SIGTERM, signal.SIG_DFL)
check("closing the window in the middle of a sign-in still removes it from disk", stopped and not vault.SESSION.exists() and not vault.SESSION_FILE.exists())
icloud.sign_in = fake_sign_in

# What deploy.sh runs: the worker's secrets go in through wrangler's standard input, the sealed session goes up as it is.
from tools import worker_secrets  # noqa: E402
answers(["me@example.com", "111111", ""], ["apple-pass"])
load_setup(["apple"]).main()
pushed, stored, printed = {}, {}, []
real_store_put = vault.store_put
worker_secrets.subprocess = types.SimpleNamespace(run=lambda args, **kw: (pushed.update(args=args, given=json.loads(kw["input"])), types.SimpleNamespace(returncode=0))[1])
worker_secrets.requests = types.SimpleNamespace(post=fake_request("POST"))
vault.store_put = lambda name, data, sealed=True: stored.__setitem__(name, (data, sealed))
worker_secrets.WAIT, looks = 0, []      # each look connect() takes at whether the worker knows its keys yet
def knows_after(refusals):
    looks.clear()
    return lambda method, name, **kw: (looks.append(method), types.SimpleNamespace(status_code=403 if len(looks) <= refusals else 404))[1]
vault._store = knows_after(0)
worker_secrets.push()
check("the worker's secrets reach wrangler by standard input, never as an argument",
      pushed["given"].keys() == {"STORE_KEY", "TG_SECRET", "WEB_KEY", "TG_TOKEN", "TG_CHAT", "GH_TOKEN"} and pushed["given"]["STORE_KEY"] == vault.derived("store")
      and not any(str(value) in " ".join(map(str, pushed["args"])) for value in pushed["given"].values()))
sealed_session = vault.SESSION_FILE.read_bytes()
worker_secrets.connect()
check("the sealed session goes to the store as it is, and the Mac's copy is removed", stored["session"] == (sealed_session, False) and not vault.SESSION_FILE.exists() and not vault.SESSION.exists())
check("the vault goes up for the store to seal, without the Apple password", stored["vault"][1] is True and "apple_password" not in json.loads(stored["vault"][0]))
stored.clear()
vault._store = knows_after(2)
worker_secrets.connect()
check("a worker that has not learnt new keys yet is waited for before the sealed sign-ins are sent", looks == ["GET"] * 3 and "vault" in stored)
vault._store = knows_after(0)

# A run that was cut off dead (power, a killed process) can leave the sign-in folder readable. It is never sent, only removed.
stored.clear()
vault.SESSION.mkdir(parents=True)
(vault.SESSION / "cookies").write_text("left behind, maybe half done")
worker_secrets.connect()
check("a sign-in folder left behind is removed by the next deploy, and not sent in place of the good one", not vault.SESSION.exists() and "session" not in stored and "vault" in stored)
vault.SESSION.mkdir(parents=True)
(vault.SESSION / "cookies").write_text("left behind again")
seen.update(ran=[], dispatch=None)
load_setup([]).main()
check("  and by the next setup run, before it does anything else", not vault.SESSION.exists() and seen["ran"] == [])
signal.signal(signal.SIGHUP, signal.SIG_DFL), signal.signal(signal.SIGTERM, signal.SIG_DFL)

# What is sealed is tied to its place: the store cannot be made to hand the job one blob in another's stead.
from cryptography.exceptions import InvalidTag  # noqa: E402
def opens(blob, name):
    try:
        vault.unseal(blob, name)
        return True
    except InvalidTag:
        return False
check("the sealed session opens as the session and as nothing else", opens(sealed_session, "session") and not opens(sealed_session, "vault") and not opens(sealed_session, "state"))
shelf = {}
def shelf_store(method, name, **kw):
    if method == "PUT":
        shelf[name] = kw["data"]
    return types.SimpleNamespace(status_code=200 if method == "PUT" or name in shelf else 404, content=shelf.get(name, b""), raise_for_status=lambda: None)
vault._store, vault.store_put, vault.store_get = shelf_store, real_store_put, real_store_get
vault.store_put("state", b'{"days": {}}')
vault.store_put("vault", vault.pack({"apple_id": "me@example.com"}))
shelf["session"] = sealed_session
check("what the job saves comes back as it was, and the session sealed on the Mac opens in the cloud", vault.store_get("state") == b'{"days": {}}' and vault.store_get("session") is not None)
shelf["vault"], shelf["state"] = shelf["state"], shelf["vault"]
check("two blobs swapped in the store: neither opens in the other's place", vault.store_get("vault") is None and vault.store_get("state") is None)
for junk in (b"", b"x", b"1234567", b"x" * 12, b"x" * 40):
    shelf["state"] = junk
    check(f"a blob cut down to {len(junk)} bytes reads as nothing there, not as an error", vault.store_get("state") is None)
with_password = vault.pack({"apple_id": "me@example.com", "tg_token": "1" * 46, "gh_token": "g" * 93, "gemini_key": "k" * 39, "tg_chat": 4242, "apple_password": "p" * 40})
without = vault.pack({"apple_id": "me@example.com", "tg_token": "1" * 46, "gh_token": "g" * 93, "gemini_key": "k" * 39, "tg_chat": 4242})
check("the sealed bundle is the same size with a password kept or not, and reads back the same", len(with_password) == len(without) and "apple_password" in json.loads(with_password) and json.loads(without)["tg_chat"] == 4242)

# Going live is believed only when the worker gives the sealed sign-ins back.
gh_token = lambda: json.loads(vault.unseal(vault.VAULT_FILE.read_bytes(), "vault"))["gh_token"]      # noqa: E731
shelf.pop("vault")
seen.update(ran=[], dispatch=None)
try:
    load_setup(["live"]).main()
    stopped = False
except SystemExit:
    stopped = True
check("setup does not call it live, or start a video, while the worker cannot give the sealed sign-ins back", stopped and seen["ran"] == [["bash", "deploy.sh"]] and seen["dispatch"] is None)
vault.store_put("vault", vault.pack({"apple_id": "me@example.com"}))

# The second look at the GitHub token: what is pasted there takes the working token's place only once it has passed.
seen.update(secret=None, asked=0)
answers([], [GH_NEW, GH_READ, "not-a-token", GH_ACTIONS])
load_setup(["github"]).main()
check("a second token that cannot start the job, and a word that is no token, leave the first in use; one with Actions only then takes its place",
      gh_token() == GH_ACTIONS and not hidden and not any("not-a-token" in sent for sent in seen["sent"]))
seen.update(secret=None, asked=0)
answers([], [GH_NEW, "skip"])
load_setup(["github"]).main()
check("'skip' keeps the first token as it is, after checking that it still starts the job", gh_token() == GH_NEW and not hidden and seen["sent"][-2].count("/enable") == 1)
# A second token made with the Secrets permission still on: it works, so it is the one in use, and Enter checks it, not the first.
seen.update(secret=None, asked=-9)      # GitHub goes on saying this one may change secrets, however often it is asked
answers([], [GH, GH_NEW, "", "skip"])
load_setup(["github"]).main()
enabled = [sent for sent in seen["sent"] if "/enable" in sent]
check("a second token that can do too much is still the one in use from then on, and the one checked again",
      gh_token() == GH_NEW and not hidden and all(GH_NEW in sent and GH + '"' not in sent for sent in enabled[-3:]))
signal.signal(signal.SIGHUP, signal.SIG_DFL), signal.signal(signal.SIGTERM, signal.SIG_DFL)

# The store itself: Cloudflare takes one write a second for a name, and anything can blink.
vault._store, vault.STORE_PAUSE = real_store, 0
def store_answers(*codes):
    left = list(codes)
    def request(method, url, **kw):
        step = left.pop(0)
        if step is None:
            raise vault.requests.ConnectionError("no answer")
        if step == "a minute passes":
            raise vault.requests.ReadTimeout("no answer in a minute")
        return types.SimpleNamespace(status_code=step, content=b"", raise_for_status=lambda: (_ for _ in ()).throw(RuntimeError(step)) if step >= 400 else None)
    return left, request
real_request = vault.requests.request
def put_with(*codes):
    left, vault.requests.request = store_answers(*codes)
    try:
        vault.store_put("state", b"x")
        return "ok", len(left)
    except (RuntimeError, vault.requests.ConnectionError, vault.requests.Timeout) as error:
        return type(error).__name__, len(left)
    finally:
        vault.requests.request = real_request
check("a store that says 'too soon' or blinks is asked again, and the write goes through", put_with(429, 200) == ("ok", 0) and put_with(503, None, 200) == ("ok", 0))
check("  three times at most: after that the failure counts", put_with(500, 500, 500, 200) == ("RuntimeError", 1) and put_with(None, None, None, 200) == ("ConnectionError", 1))
check("  a refusal (wrong key) is not asked again", put_with(403, 200) == ("RuntimeError", 1))
check("  nor a call that got no answer in a whole minute", put_with("a minute passes", 200) == ("ReadTimeout", 1))
vault._store = shelf_store

vault.hide("Me@Example.com")
dirty = ('for me@example.com at https:\\/\\/cvws.icloud-content.com\\/B\\/abc and cvws.icloud-content.com/B/def and http://x.test/y '
         f'token {GH_ACTIONS} pass "apple-pass"')
cleaned = vault.clean(dirty)
check("clean() takes out links in every form, and secrets whatever their capitals",
      not any(word in cleaned for word in ("example.com", "icloud-content", "x.test", "actions_only", "apple-pass", "abc", "def")))

class Refusing(Keychain):               # macOS says no (a cancelled prompt): that is not the same as "no key yet"
    made = []
    def get_password(self, service, account): raise PermissionError("denied")
    def set_password(self, service, account, value): self.made.append(value)
before = dict(Keychain.items)
vault._keychain = Refusing
try:
    vault.ensure_key()
    minted = True
except PermissionError:
    minted = False
vault._keychain = Keychain
check("a Keychain that will not answer never gets a new key written over the old one", not minted and not Refusing.made and Keychain.items == before)

vault.SESSION.mkdir(exist_ok=True)
(vault.SESSION / "cookies").write_text("x")
vault.write_private(vault.SESSION_FILE, b"sealed")
vault.SETUP_LOG.write_text("what the window printed")
load_setup(["forget"]).main()
check("'forget' leaves no key, no sealed sign-ins, no session and no log on this Mac", not Keychain.items and not vault.VAULT_FILE.exists() and not vault.SESSION.exists()
      and not vault.SESSION_FILE.exists() and not vault.SETUP_LOG.exists() and not vault.have_key())
seen.update(ran=[], dispatch=None)
load_setup(["forget"]).main()
check("'forget' twice is harmless and starts nothing", seen["ran"] == [] and seen["dispatch"] is None and not Keychain.items)

print("PROBLEMS:", problems or "none")
sys.exit(1 if problems else 0)
