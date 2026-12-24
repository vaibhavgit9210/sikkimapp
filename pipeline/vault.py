"""The app's secrets: one JSON bundle sealed with AES-256-GCM.

The key is SIKKIM_KEY (an Actions secret in the cloud, the .sikkim-key file on this Mac).
The sealed bundle and the iCloud sign-in session live in the worker's store, so the
repository itself never holds anything secret, sealed or not.
"""
import base64
import hashlib
import hmac
import io
import json
import os
import pathlib
import re
import tarfile

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import config

KEY_FILE = config.ROOT / ".sikkim-key"
VAULT_FILE = config.ROOT / ".vault.enc"


def key() -> bytes:
    raw = os.environ.get("SIKKIM_KEY") or KEY_FILE.read_text().strip()
    return base64.urlsafe_b64decode(raw)


def ensure_key() -> None:
    if not os.environ.get("SIKKIM_KEY") and not KEY_FILE.exists():
        KEY_FILE.write_text(base64.urlsafe_b64encode(os.urandom(32)).decode())
        KEY_FILE.chmod(0o600)


def seal(data: bytes) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(key()).encrypt(nonce, data, None)


def unseal(blob: bytes) -> bytes:
    return AESGCM(key()).decrypt(blob[:12], blob[12:], None)


def derived(label: str) -> str:
    """A separate password for each use, all worked out from the one key."""
    return hmac.new(key(), label.encode(), hashlib.sha256).hexdigest()


# --- the worker's store (sealed blobs only) ---

def _store(method: str, name: str, **kw) -> requests.Response:
    return requests.request(
        method, f"{config.WORKER_URL}/store/{name}",
        headers={"Authorization": f"Bearer {derived('store')}"}, timeout=60, **kw)


def store_get(name: str, sealed: bool = True) -> bytes | None:
    """Read a blob. Notes the worker writes itself (a sign-in code, the shape setting) are not sealed."""
    r = _store("GET", name)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return unseal(r.content) if sealed else r.content


def store_put(name: str, data: bytes, sealed: bool = True) -> None:
    _store("PUT", name, data=seal(data) if sealed else data).raise_for_status()


def store_delete(name: str) -> None:
    _store("DELETE", name).raise_for_status()


# --- secrets ---

_hide: list[str] = []


def load() -> dict:
    if VAULT_FILE.exists():
        secrets = json.loads(unseal(VAULT_FILE.read_bytes()))
    else:
        data = store_get("vault")
        if data is None:
            raise SystemExit("No secrets found. Run tools/setup.py on the Mac first.")
        secrets = json.loads(data)
    _hide[:] = [str(value) for value in secrets.values() if len(str(value)) >= 6]
    return secrets


def clean(text) -> str:
    """Make an error safe to print. The job's log can be public, so no links (an iCloud
    download link works for anyone who has it) and none of the secrets."""
    text = re.sub(r"https?://\S+|url: \S+", "<link>", str(text))
    for value in _hide:
        text = text.replace(value, "<hidden>")
    return text


def save(secrets: dict) -> None:
    VAULT_FILE.write_bytes(seal(json.dumps(secrets).encode()))
    VAULT_FILE.chmod(0o600)


# --- the iCloud sign-in session (a small folder of cookies) ---

def pack_dir(folder: pathlib.Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in sorted(folder.iterdir()):
            if path.is_file():
                tar.add(path, arcname=path.name)
    return buf.getvalue()


def unpack_dir(data: bytes, folder: pathlib.Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        tar.extractall(folder, filter="data")
