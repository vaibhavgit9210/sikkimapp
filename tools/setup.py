#!/usr/bin/env python3
"""One-time setup. Run it yourself:

    cd ~/Documents/personal/me/sikkimapp && .venv/bin/python tools/setup.py

It asks for four things and checks each one as you give it. Nothing you type is
shown or printed back. The sign-ins are sealed; the key that opens them goes into
your macOS Keychain and the sealed copy into ~/Library/Application Support/sikkimapp,
so nothing secret is ever inside this project folder.
Run from somewhere with no keyboard (typed after "!" inside Claude Code), it opens
itself in a Terminal window, and what that window prints is copied to setup.log there.
Run it again any time: finished steps are skipped. To redo one, name it:

    .venv/bin/python tools/setup.py apple        (or telegram, gemini, github)

When the four are in, it puts everything live and starts a first video in the cloud.
Once that video has arrived this Mac no longer needs its copy:

    .venv/bin/python tools/setup.py forget       removes the key and the sealed sign-ins from this Mac
"""
import base64
import datetime as dt
import getpass
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from secrets import randbelow

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import requests  # noqa: E402

from pipeline import config, icloud, vault  # noqa: E402

SESSION = vault.SESSION
LOG = vault.SETUP_LOG
redo = set(sys.argv[1:])


def heading(text: str) -> None:
    print(f"\n\033[1m{text}\033[0m")


def ask_secret(label: str) -> str:
    while True:
        value = getpass.getpass(f"{label} (hidden as you paste, then Enter): ").strip()
        if value:
            vault.hide(value)           # from here on no error message can show it
            return value


def sign_in_apple(apple_id: str):
    for _ in range(3):
        password = ask_secret("Apple ID password")
        try:
            return password, icloud.sign_in(apple_id, password, SESSION,
                                            get_code=lambda attempt: input("6-digit code from your iPhone: "))
        except icloud.ix.PyiCloudAccountLockedException:
            raise SystemExit("Apple says this account is locked. Unlock it at iforgot.apple.com, then run this step again.")
        except icloud.ix.PyiCloudFailedLoginException:
            print("Apple did not accept that password. Try again.")
        except icloud.NeedsCode:
            raise SystemExit("The code was not accepted three times. Run this step again.")
    raise SystemExit("Sign-in failed three times. Check the password at account.apple.com and run again.")


def step_apple(secrets: dict) -> None:
    heading("1 of 4  iCloud sign-in")
    print("Your iPhone will show a sign-in request. Tap Allow, then type the 6-digit code here.")
    apple_id = input("Apple ID (email): ").strip()
    vault.hide(apple_id)
    shutil.rmtree(SESSION, ignore_errors=True)          # always a fresh sign-in, so the password typed is the one Apple checks
    vault.SESSION_FILE.unlink(missing_ok=True)
    try:
        password, api = sign_in_apple(apple_id)
        try:
            newest = next(iter(icloud.library(api).recently_added()), None)
        except Exception as error:          # the kind of error only: Apple's own words can carry account numbers
            print(f"\nSigned in, but Photos could not be read ({type(error).__name__}).")
            raise SystemExit(
                "On the iPhone open Settings > your name > iCloud and check two things:\n"
                "  Advanced Data Protection is OFF\n"
                "  Access iCloud Data on the Web is ON\n"
                "then run this step again.")
        vault.seal_session()            # the working sign-in is sealed at once
    finally:
        shutil.rmtree(SESSION, ignore_errors=True)      # and whatever happened, none of it stays on disk in the clear
    when = newest.added_date.astimezone(config.TZ).strftime("%d %b %Y, %H:%M") if newest else "never"
    print(f"Signed in. Photos library is readable (newest item added {when}).")
    print("\nYour password was used once, just now, and is not saved anywhere.")
    print("The cloud job gets only this signed-in session, like a browser that stays signed in.")
    print("If Apple ends that session during the trip, videos wait until you sign in here again,")
    print("then the missed days are made. Nothing is lost, but nothing arrives in the meantime.")
    print("\nThe other way: seal the password and keep it for the cloud job, so it can sign in again")
    print("by itself. Steadier, but then your Apple password is stored (sealed) outside this Mac.")
    keep = input("Keep the password for the cloud job? Type yes, or press Enter for no: ").strip().lower() in ("y", "yes")
    secrets["apple_id"] = apple_id
    if keep:
        secrets["apple_password"] = password
        print("Kept, sealed. The cloud job can sign in again by itself.")
    else:
        secrets.pop("apple_password", None)
        print("Not kept. Only the signed-in session goes to the cloud.")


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
    number = f"{randbelow(10 ** 6):06d}"       # only the chat that sends this number gets the bot, whoever else may find it
    print(f"Now open @{username} in Telegram, press Start, and send it this number:  {number}")
    print("Waiting up to 5 minutes...")
    offset, deadline, chat = None, time.time() + 300, None
    while time.time() < deadline and chat is None:
        updates = requests.get(f"{api}/getUpdates", params={"timeout": 25, "offset": offset}, timeout=40).json()
        for update in updates.get("result", []):
            offset = update["update_id"] + 1
            message = update.get("message")
            if message and message["chat"]["type"] == "private" and "".join(str(message.get("text", "")).split()) == number:
                chat = message["chat"]
    if chat is None:
        raise SystemExit("That number did not arrive. Run this step again when you have Telegram open.")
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
    sealed = base64.b64encode(box.encrypt(vault.key_text().encode())).decode()
    put = requests.put(f"{api}/actions/secrets/{config.SECRET_NAME}", headers=headers, timeout=30,
                       json={"encrypted_value": sealed, "key_id": pub.json()["key_id"]})
    put.raise_for_status()
    print("Token works. The repository's cloud jobs can now open the sealed secrets.")
    if not repo.json().get("private"):
        print("Note: the repository is public. Nothing personal is in it, but making it private is safer:")
        print(f"  https://github.com/{config.REPO}/settings > Danger Zone > Change visibility")
    # The token stays with the worker to start the nightly job. Left as it is, whoever stole it there could
    # also overwrite the key above and stop the videos, so the one permission that was only for now comes off.
    print("\nThat was the only use of the Secrets permission, so take it away again now:")
    print("  on the token's page press Edit, set Secrets to No access, press Update. Then press Enter here.")
    print("  (Or make a second token with only Actions = Read and write and paste that one. Or type skip.)")
    while True:
        answer = getpass.getpass("Press Enter when done (what you type or paste here is not shown): ").strip()
        if answer.lower() == "skip":
            print("Left as it is. You can still do it later; nothing else depends on it.")
            break
        if answer:
            vault.hide(answer)
            token, headers = answer, {"Authorization": f"Bearer {answer}", "Accept": "application/vnd.github+json"}
        can_start = requests.get(f"{api}/actions/runs", headers=headers, params={"per_page": 1}, timeout=30).ok
        can_change_key = requests.get(f"{api}/actions/secrets/public-key", headers=headers, timeout=30).ok
        if can_start and not can_change_key:
            print("Good: this token can start and stop the job, and nothing more.")
            break
        print("That token cannot reach Actions on the sikkimapp repository." if not can_start else
              "This token can still change the repository's secrets (GitHub can take a few seconds to apply an edit).")
    secrets["gh_token"] = token


STEPS = {"apple": (step_apple, "apple_id"), "telegram": (step_telegram, "tg_chat"),
         "gemini": (step_gemini, "gemini_key"), "github": (step_github, "gh_token")}


def go_live(secrets: dict) -> None:
    """Hand the worker its secrets, point Telegram at it, and make a first video in the cloud as proof."""
    heading("Going live")
    if subprocess.run(["bash", str(config.ROOT / "tools" / "deploy.sh")]).returncode:
        raise SystemExit("\nThat step failed (see above). When it is fixed, run:  .venv/bin/python tools/setup.py live")
    started = requests.post(
        f"https://api.github.com/repos/{config.REPO}/actions/workflows/{config.WORKFLOW}/dispatches", timeout=30,
        headers={"Authorization": f"Bearer {secrets['gh_token']}", "Accept": "application/vnd.github+json"},
        json={"ref": "main", "inputs": {"mode": "make", "day": "latest"}}).status_code == 204
    heading("Done. It is live.")
    print("  Telegram: the bot has sent you the link to your web button page.")
    if started:
        print("  A first video is being made in the cloud right now, from your most recent photos and clips.")
        print("  It takes 10 to 30 minutes and the bot will message you as it goes. It proves the cloud")
        print("  can use your iCloud sign-in." + (" If Apple asks for a code, the bot will ask you for it." if "apple_password" in secrets
                                                  else " If Apple refuses the saved session there, the bot will say so."))
    else:
        print("  The first cloud run did not start. In Telegram send the bot:  /make latest")
    print(f"  From {config.TRIP_START + dt.timedelta(days=1):%-d %b}, each night at 12 the day's video is made on its own.")
    print("\n  This Mac still holds the key (in your Keychain) and a sealed copy of the sign-ins.")
    print("  The cloud has its own, so once the first video has arrived you can remove them here:")
    print("    .venv/bin/python tools/setup.py forget")


def main() -> None:
    unknown = redo - set(STEPS) - {"live", "forget"}
    if unknown:
        raise SystemExit(f"Unknown step: {', '.join(unknown)}. Steps are: {', '.join(STEPS)}, live, forget")
    if "forget" in redo:
        try:
            gone = vault.forget()
        except Exception:
            raise SystemExit("The files are removed, but macOS would not hand over the key kept in the Keychain.\n"
                             "Open Keychain Access, search for sikkimapp, delete that item, and run this again.")
        print(f"Removed from this Mac: {', '.join(gone)}." if gone else "This Mac holds nothing to remove.")
        print("The cloud keeps its own sealed copy, so the nightly videos carry on.")
        print("To change a sign-in later, run setup again from the start.")
        return
    vault.ensure_key()
    secrets = vault.load() if vault.VAULT_FILE.exists() else {}
    changed = False
    for name, (step, done_when) in STEPS.items():
        if name in redo or done_when not in secrets:
            step(secrets)
            vault.save(secrets)
            changed = True
        else:
            print(f"\n{name}: already done")
    if changed or "live" in redo:
        go_live(secrets)
    else:
        print("\nNothing to do. To send everything to the cloud again:  .venv/bin/python tools/setup.py live")


def open_window() -> int:
    """There is no keyboard here to answer with, so start the same thing in a Terminal window."""
    command = shlex.join([sys.executable, "-u", str(config.ROOT / "tools" / "setup.py"), *sys.argv[1:]])
    launcher = pathlib.Path(tempfile.mkdtemp(prefix="sikkim-")) / "setup.command"
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.parent.chmod(0o700)
    log = shlex.quote(str(LOG))
    launcher.write_text("#!/bin/bash\n"
                        f"cd {shlex.quote(str(config.ROOT))} || exit 1\n"
                        "clear\n"
                        f"{command} 2>&1 | tee {log}\n"               # typed answers are never part of this
                        f'echo "[ended ${{PIPESTATUS[0]}}]" >> {log}\n')
    launcher.chmod(0o700)
    print("Setup has to ask you a few things, and there is no keyboard where you ran it.")
    if sys.platform == "darwin" and subprocess.run(["open", str(launcher)]).returncode == 0:
        print("A Terminal window has opened with it: answer the questions there.")
        return 0
    print(f"Open a Terminal window and run:\n  {command}")
    return 1


def where(error: BaseException) -> str:
    """The lines of this app the error passed through, then the line it came from."""
    frames = traceback.extract_tb(error.__traceback__)
    ours = [f for f in frames if str(config.ROOT) in f.filename and ".venv" not in f.filename]
    return " > ".join(f"{pathlib.Path(f.filename).name}:{f.lineno}" for f in [*ours, *frames[-1:]])


if __name__ == "__main__":
    if not sys.stdin.isatty():
        sys.exit(open_window())
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Run it again to carry on from the unfinished step.")
    except Exception as error:          # the kind and the place only: an error's own words can hold a token or what Apple replied
        code = getattr(error, "code", None)
        print(f"\nStopped on an error ({where(error)}): {type(error).__name__}" + (f" {code}" if isinstance(code, int) else ""))
        print("Finished steps are saved. Run it again to carry on from the unfinished one.")
        sys.exit(1)
