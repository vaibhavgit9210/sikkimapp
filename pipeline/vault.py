"""The app's secrets: one JSON bundle sealed with AES-256-GCM.

The key is SIKKIM_KEY: an Actions secret in the cloud, an item in the macOS Keychain on the Mac
(never a file). The sealed bundle and the iCloud sign-in session live in the worker's store.
What the Mac keeps for itself sits outside the project folder, because project folders get
copied around (snapshots, backups, other tools reading the workspace), and `forget()` removes it.
"""
import base64
import hashlib
import hmac
import io
import json
import os
import pathlib
import re
import shutil
import tarfile
import time

import requests
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import config

PRIVATE = pathlib.Path.home() / "Library" / "Application Support" / "sikkimapp"
VAULT_FILE = PRIVATE / "vault.enc"          # sealed; useless without the key
SESSION = PRIVATE / "session"               # the iCloud sign-in in the clear: exists only while setup is signing in
SESSION_FILE = PRIVATE / "session.enc"      # the same sign-in sealed, waiting to be sent up
SETUP_LOG = PRIVATE / "setup.log"           # what setup printed in its Terminal window (never what was typed)
KEYCHAIN = ("sikkimapp", "master-key")


def _keychain():
    """The macOS Keychain and nothing else (left to choose, the keyring library can fall back to a plain file)."""
    from keyring.backends import macOS
    return macOS.Keyring()


_from_cloud = None


def key_text() -> str | None:
    global _from_cloud
    if os.environ.get("SIKKIM_KEY"):        # taken out of the environment at first sight, so no program this one starts is handed it
        _from_cloud = os.environ.pop("SIKKIM_KEY").strip()
    if _from_cloud:
        return _from_cloud
    try:
        raw = _keychain().get_password(*KEYCHAIN)
    except Exception:
        raw = None
    return raw.strip() if raw else None


def have_key() -> bool:
    return key_text() is not None


def key() -> bytes:
    raw = key_text()
    if raw is None:
        raise SystemExit("The key is not on this machine. Run tools/setup.py on the Mac.")
    return base64.urlsafe_b64decode(raw)


def ensure_key() -> None:
    """Make a key if this Mac has none. A Keychain that will not answer is an error here, never a reason
    to make a new key: a new key would orphan everything sealed with the old one."""
    if key_text() is None and _keychain().get_password(*KEYCHAIN) is None:
        _keychain().set_password(*KEYCHAIN, base64.urlsafe_b64encode(os.urandom(32)).decode())


def forget() -> list[str]:
    """Remove this Mac's copies of everything secret. The cloud keeps working from its own.
    The files go first, so that a Keychain that will not answer (that is raised) still leaves the disk clean."""
    gone = []
    if VAULT_FILE.exists():
        VAULT_FILE.unlink()
        gone.append("the sealed sign-ins")
    if SESSION.exists() or SESSION_FILE.exists():
        shutil.rmtree(SESSION, ignore_errors=True)
        SESSION_FILE.unlink(missing_ok=True)
        gone.append("the iCloud sign-in session")
    SETUP_LOG.unlink(missing_ok=True)
    if _keychain().get_password(*KEYCHAIN) is not None:
        _keychain().delete_password(*KEYCHAIN)
        gone.insert(0, "the key (Keychain)")
    return gone


def seal(data: bytes, name: str) -> bytes:
    """Sealed for one place: the name is sealed in with it, so a blob put where another belongs does not open."""
    nonce = os.urandom(12)
    return nonce + AESGCM(key()).encrypt(nonce, data, name.encode())


def unseal(blob: bytes, name: str) -> bytes:
    return AESGCM(key()).decrypt(blob[:12], blob[12:], name.encode())


def derived(label: str) -> str:
    """A separate password for each use, all worked out from the one key."""
    return hmac.new(key(), label.encode(), hashlib.sha256).hexdigest()


# --- the worker's store (sealed blobs only) ---

STORE_PAUSE = 2.0       # seconds between tries at the store


def _store(method: str, name: str, **kw) -> requests.Response:
    """One call to the worker's store. Cloudflare takes one write a second for a name and has its off moments,
    so a busy or broken answer, or a connection that drops, gets two more tries a little later before it counts.
    A call that got no answer in a whole minute is not asked again: that would only cost more of the night."""
    for last in (False, False, True):
        try:
            reply = requests.request(
                method, f"{config.WORKER_URL}/store/{name}",
                headers={"Authorization": f"Bearer {derived('store')}"}, timeout=60, **kw)
            if last or (reply.status_code != 429 and reply.status_code < 500):
                return reply
        except requests.Timeout:
            raise
        except requests.ConnectionError:
            if last:
                raise
        time.sleep(STORE_PAUSE)


def store_get(name: str, sealed: bool = True) -> bytes | None:
    """Read a blob. Notes the worker writes itself (a sign-in code, the shape setting) are not sealed."""
    r = _store("GET", name)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    if not sealed:
        return r.content
    try:
        return unseal(r.content, name)
    except (InvalidTag, ValueError):    # sealed with an older key, altered, cut short, or moved here from another name: as good as not there
        return None


def store_put(name: str, data: bytes, sealed: bool = True) -> None:
    _store("PUT", name, data=seal(data, name) if sealed else data).raise_for_status()


def store_delete(name: str) -> None:
    _store("DELETE", name).raise_for_status()


# --- secrets ---

_hide: list[str] = []


def hide(value) -> None:
    """From now on clean() blanks this value out of anything it is given, also as it looks inside JSON."""
    for form in (str(value), json.dumps(str(value))[1:-1]):
        if len(form) >= 6 and form not in _hide:
            _hide.append(form)


def load() -> dict:
    if VAULT_FILE.exists():
        secrets = json.loads(unseal(VAULT_FILE.read_bytes(), "vault"))
    else:
        data = store_get("vault")
        if data is None:
            raise SystemExit("No secrets found. Run tools/setup.py on the Mac first.")
        secrets = json.loads(data)
    for value in secrets.values():
        hide(value)
    if os.environ.get("GITHUB_ACTIONS"):        # a second net under clean(): GitHub itself blanks these out of the log
        for value in dict.fromkeys([*_hide, *(v.lower() for v in _hide), derived("store")]):
            print("::add-mask::" + value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A"))
    return secrets


def clean(text) -> str:
    """Make an error safe to print. The job's log can be public, so no links (an iCloud
    download link works for anyone who has it) and none of the secrets."""
    text = re.sub(r"https?:\\?/\\?/\S+|url: \S+|\S*icloud-content\.com\S*", "<link>", str(text))
    for value in _hide:             # whatever its capitals: libraries write an Apple ID in lower case
        text = re.sub(re.escape(value), "<hidden>", text, flags=re.I)
    return text


def write_private(path: pathlib.Path, data: bytes) -> None:
    """In a folder only this user can open, and never readable by anyone else even while being written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    fresh = path.with_suffix(".new")
    fresh.unlink(missing_ok=True)
    with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(data)
    os.replace(fresh, path)


def pack(secrets: dict) -> bytes:
    """The bundle as bytes, filled out to a round size: its length then says nothing about what is inside
    (whether a password is kept, or how long one is)."""
    data = json.dumps(secrets).encode()
    return data + b" " * (-len(data) % 2048)


def save(secrets: dict) -> None:
    write_private(VAULT_FILE, seal(pack(secrets), "vault"))


# --- the iCloud sign-in session (a small folder of cookies) ---

def pack_dir(folder: pathlib.Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in sorted(folder.iterdir()):
            if path.is_file():
                tar.add(path, arcname=path.name)
    return buf.getvalue()


def seal_session() -> None:
    """Swap the readable session folder for a sealed file, so a live sign-in never rests on this Mac in the clear."""
    if SESSION.exists():
        if any(SESSION.iterdir()):
            write_private(SESSION_FILE, seal(pack_dir(SESSION), "session"))
        shutil.rmtree(SESSION)


def unpack_dir(data: bytes, folder: pathlib.Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        tar.extractall(folder, filter="data")
