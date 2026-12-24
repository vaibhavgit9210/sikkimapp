"""Hand the worker its secrets, and point Telegram at it. Used by tools/deploy.sh.

    python -m tools.worker_secrets            prints the secrets as JSON for `wrangler secret bulk`
    python -m tools.worker_secrets --connect  sets the Telegram webhook and command menu,
                                              uploads the sealed vault and session, sends the web link
"""
import json
import sys

import requests

from pipeline import config, vault

SESSION = config.ROOT / ".session"


def worker_secrets() -> dict:
    out = {"STORE_KEY": vault.derived("store"), "TG_SECRET": vault.derived("tg-webhook"),
           "WEB_KEY": vault.derived("web")[:40]}
    if vault.VAULT_FILE.exists():
        secrets = vault.load()
        for name, field in (("TG_TOKEN", "tg_token"), ("TG_CHAT", "tg_chat"), ("GH_TOKEN", "gh_token")):
            if field in secrets:
                out[name] = str(secrets[field])
    return out


def connect() -> None:
    secrets = vault.load()
    vault.store_put("vault", json.dumps(secrets).encode())
    if SESSION.exists():
        vault.store_put("session", vault.pack_dir(SESSION))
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
    if "--connect" in sys.argv:
        connect()
    else:
        json.dump(worker_secrets(), sys.stdout)
