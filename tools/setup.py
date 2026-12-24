#!/usr/bin/env python3
"""One-time setup. Run it yourself in a terminal:

    cd ~/Documents/personal/me/sikkimapp && .venv/bin/python tools/setup.py

It asks for four things and checks each one as you give it. Nothing you type is
shown or printed back. Everything is saved sealed in this folder (never committed).
Run it again any time: finished steps are skipped. To redo one, name it:

    .venv/bin/python tools/setup.py apple        (or telegram, gemini, github)
"""
import base64
import getpass
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import requests  # noqa: E402

from pipeline import config, icloud, vault  # noqa: E402

SESSION = config.ROOT / ".session"
redo = set(sys.argv[1:])


def heading(text: str) -> None:
    print(f"\n\033[1m{text}\033[0m")


def ask_secret(label: str) -> str:
    while True:
        value = getpass.getpass(f"{label} (hidden as you paste, then Enter): ").strip()
        if value:
            return value


def step_apple(secrets: dict) -> None:
    heading("1 of 4  iCloud sign-in")
    print("Your iPhone will show a sign-in request. Tap Allow, then type the 6-digit code here.")
    apple_id = input("Apple ID (email): ").strip()
    for _ in range(3):
        password = ask_secret("Apple ID password")
        try:
            api = icloud.sign_in(apple_id, password, SESSION,
                                 get_code=lambda attempt: input("6-digit code from your iPhone: "))
            break
        except icloud.ix.PyiCloudAccountLockedException as error:
            raise SystemExit(f"Apple says this account is locked: {error}")
        except icloud.ix.PyiCloudFailedLoginException:
            print("Apple did not accept that password. Try again.")
        except icloud.NeedsCode:
            raise SystemExit("The code was not accepted three times. Run this step again.")
    else:
        raise SystemExit("Sign-in failed three times. Check the password at appleid.apple.com and run again.")
    try:
        newest = next(iter(icloud.library(api).recently_added()), None)
    except Exception as error:
        print(f"\nSigned in, but Photos could not be read: {type(error).__name__}: {error}")
        raise SystemExit(
            "On the iPhone open Settings > your name > iCloud and check two things:\n"
            "  Advanced Data Protection is OFF\n"
            "  Access iCloud Data on the Web is ON\n"
            "then run this step again.")
    when = newest.added_date.astimezone(config.TZ).strftime("%d %b %Y, %H:%M") if newest else "never"
    print(f"Signed in. Photos library is readable (newest item added {when}).")
    secrets["apple_id"], secrets["apple_password"] = apple_id, password


def step_telegram(secrets: dict) -> None:
    heading("2 of 4  Telegram bot")
    print("In Telegram open @BotFather, send /newbot, pick any name, then a username ending in 'bot'.")
    print("BotFather replies with a token that looks like 1234567890:AAH...")
    while True:
        token = ask_secret("Bot token")
        me = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=30).json()
        if me.get("ok"):
            break
        print("Telegram did not accept that token. Copy it again from BotFather.")
    username = me["result"]["username"]
    api = f"https://api.telegram.org/bot{token}"
    requests.post(f"{api}/deleteWebhook", timeout=30)
    print(f"Now open @{username} in Telegram and press Start (or send it any message). Waiting up to 5 minutes...")
    offset, deadline, chat = None, time.time() + 300, None
    while time.time() < deadline and chat is None:
        updates = requests.get(f"{api}/getUpdates", params={"timeout": 25, "offset": offset}, timeout=40).json()
        for update in updates.get("result", []):
            offset = update["update_id"] + 1
            message = update.get("message")
            if message and message["chat"]["type"] == "private":
                chat = message["chat"]
    if chat is None:
        raise SystemExit("No message arrived. Run this step again when you have Telegram open.")
    requests.get(f"{api}/getUpdates", params={"offset": offset, "timeout": 0}, timeout=30)   # mark as read
    requests.post(f"{api}/sendMessage", timeout=30, json={
        "chat_id": chat["id"], "text": "Connected. This chat now controls your Sikkim videos."})
    print(f"Connected to {chat.get('first_name', 'your')} chat. The bot will only obey this chat.")
    secrets["tg_token"], secrets["tg_chat"], secrets["tg_bot"] = token, chat["id"], username


def step_gemini(secrets: dict) -> None:
    heading("3 of 4  Gemini key")
    print("In Brave open https://aistudio.google.com/apikey and create (or copy) an API key.")
    while True:
        key = ask_secret("Gemini API key")
        reply = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                             headers={"x-goog-api-key": key}, params={"pageSize": 200}, timeout=30)
        if reply.ok:
            break
        print(f"Google did not accept that key ({reply.status_code}). Copy it again.")
    print(f"Key works ({len(reply.json().get('models', []))} models available).")
    secrets["gemini_key"] = key


def step_github(secrets: dict) -> None:
    heading("4 of 4  GitHub token")
    print("In Brave, signed in as vaibhavgit9210, open https://github.com/settings/personal-access-tokens/new")
    print("  Token name: sikkimapp        Expiration: 30 days")
    print("  Repository access: Only select repositories > sikkimapp")
    print("  Permissions > Repository: Actions = Read and write, Secrets = Read and write")
    print("  Generate token, copy it (starts with github_pat_).")
    api = f"https://api.github.com/repos/{config.REPO}"
    while True:
        token = ask_secret("GitHub token")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        repo = requests.get(api, headers=headers, timeout=30)
        pub = requests.get(f"{api}/actions/secrets/public-key", headers=headers, timeout=30)
        runs = requests.get(f"{api}/actions/runs", headers=headers, params={"per_page": 1}, timeout=30)
        if repo.ok and pub.ok and runs.ok:
            break
        missing = [name for name, r in (("the sikkimapp repository", repo), ("Secrets", pub), ("Actions", runs)) if not r.ok]
        print(f"That token cannot reach: {', '.join(missing)}. Fix its permissions (or make a new one) and paste again.")
    from nacl import encoding, public
    box = public.SealedBox(public.PublicKey(pub.json()["key"].encode(), encoding.Base64Encoder()))
    sealed = base64.b64encode(box.encrypt(vault.KEY_FILE.read_text().strip().encode())).decode()
    put = requests.put(f"{api}/actions/secrets/SIKKIM_KEY", headers=headers, timeout=30,
                       json={"encrypted_value": sealed, "key_id": pub.json()["key_id"]})
    put.raise_for_status()
    print("Token works. The repository's cloud jobs can now open the sealed secrets.")
    if not repo.json().get("private"):
        print("Note: the repository is public. Nothing personal is in it, but making it private is safer:")
        print(f"  https://github.com/{config.REPO}/settings > Danger Zone > Change visibility")
    secrets["gh_token"] = token


STEPS = {"apple": (step_apple, "apple_password"), "telegram": (step_telegram, "tg_chat"),
         "gemini": (step_gemini, "gemini_key"), "github": (step_github, "gh_token")}


def main() -> None:
    unknown = redo - set(STEPS)
    if unknown:
        raise SystemExit(f"Unknown step: {', '.join(unknown)}. Steps are: {', '.join(STEPS)}")
    vault.ensure_key()
    secrets = vault.load() if vault.VAULT_FILE.exists() else {}
    for name, (step, done_when) in STEPS.items():
        if name in redo or done_when not in secrets:
            step(secrets)
            vault.save(secrets)
        else:
            print(f"\n{name}: already done")
    heading("All four are in. You can close this tab; the rest is automatic.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Run it again to carry on from the unfinished step.")
