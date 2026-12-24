"""Hand the worker its secrets, and point Telegram at it. Used by tools/deploy.sh.
Nothing here prints a secret, whatever it is run with.

    python -m tools.worker_secrets --push     gives the worker its secrets, through wrangler's standard input
    python -m tools.worker_secrets --connect  sets the Telegram webhook and command menu,
                                              uploads the sealed vault and session, sends the web link
    python -m tools.worker_secrets --have-key says (by exit code) whether this Mac still holds the key
"""
import json
import subprocess
import sys

import requests

from pipeline import config, vault

def worker_secrets() -> dict:
    out = {"STORE_KEY": vault.derived("store"), "TG_SECRET": vault.derived("tg-webhook"),
           "WEB_KEY": vault.derived("web")[:40]}
    if vault.VAULT_FILE.exists():
        secrets = vault.load()
        for name, field in (("TG_TOKEN", "tg_token"), ("TG_CHAT", "tg_chat"), ("GH_TOKEN", "gh_token")):
            if field in secrets:
                out[name] = str(secrets[field])
    return out


def push() -> None:
    """Straight from memory into wrangler: never an argument, a file, or a line on the screen."""
    done = subprocess.run(["npx", "--yes", "wrangler@4.156.0", "secret", "bulk"], cwd=config.ROOT / "worker",
                          input=json.dumps(worker_secrets()).encode())
    if done.returncode:
        sys.exit("wrangler could not set the worker's secrets (see above)")


def connect() -> None:
    if not vault.VAULT_FILE.exists():
        print("No sign-ins on this Mac yet: the worker has its keys, nothing more to connect.")
        return
    secrets = vault.load()
    vault.store_put("vault", vault.pack(secrets))
    vault.seal_session()            # setup already does this; here for a folder left by an older version
    if vault.SESSION_FILE.exists():
        vault.store_put("session", vault.SESSION_FILE.read_bytes(), sealed=False)       # it is sealed already
        vault.SESSION_FILE.unlink()         # the cloud has it now; this Mac keeps no copy of the sign-in
    if "tg_chat" not in secrets:
        print("vault and session uploaded; Telegram is not set up yet")
        return
    api = f"https://api.telegram.org/bot{secrets['tg_token']}"
    hook = requests.post(f"{api}/setWebhook", timeout=30, json={
        "url": f"{config.WORKER_URL}/tg", "secret_token": vault.derived("tg-webhook"),
        "allowed_updates": ["message"], "drop_pending_updates": True}).json()
    requests.post(f"{api}/setMyCommands", timeout=30, json={"commands": [
        {"command": "make", "description": "Make a video now (today, yesterday, or a day number)"},
        {"command": "status", "description": "What the cloud job is doing"},
        {"command": "shape", "description": "auto, vertical or wide"},
        {"command": "help", "description": "What I understand"}]})
    link = f"{config.WORKER_URL}/#k={vault.derived('web')[:40]}"
    sent = requests.post(f"{api}/sendMessage", timeout=30, json={
        "chat_id": secrets["tg_chat"], "disable_web_page_preview": True,
        "text": "Your web button page (keep this link private, it carries the key):\n" + link}).json()
    print("webhook:", hook.get("description"), "| web link sent to Telegram:", sent.get("ok"))


if __name__ == "__main__":
    if "--have-key" in sys.argv:
        sys.exit(0 if vault.have_key() else 1)
    try:
        if "--push" in sys.argv:
            push()
        elif "--connect" in sys.argv:
            connect()
        else:
            sys.exit(__doc__)
    except Exception as error:          # never the raw error: a failed request's message holds the token it carried
        sys.exit(f"Could not finish: {type(error).__name__}: {vault.clean(error)}")
