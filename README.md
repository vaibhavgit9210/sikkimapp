# sikkimapp

Turns each day of a trip into two finished videos, with nobody touching anything.

Every night at 12 (India time) a cloud job signs in to iCloud Photos, takes what the
iPhone shot that day, has an AI watch it and write two edits, renders them, and sends
them back:

- a **vlog cut**: the day in order, the talking kept whole, place names on screen, music that steps back under the voice
- a **cinematic cut**: the strongest images only, graded, cut to the beat, no talking

Small copies arrive in Telegram. Full-quality copies land in the Photos library, in the
album *Sikkim Vlogs*, to download whenever there is signal. The written script, a caption
to post, and the music credit come as text.

## Asking for a video yourself

Message the Telegram bot, or use the web button page (the bot sent you its link).

| Say | What happens |
| --- | --- |
| `/make` | a video from today's clips so far |
| `/make yesterday`, `/make 3`, `/make 2026-12-27` | that day of the trip (a number is the trip day) |
| `/make latest` | the most recent day that has any footage, whatever day it is |
| `/status` | what the cloud job is doing |
| `/shape auto` / `vertical` / `wide` | the shape of the videos (auto follows how the phone was held) |
| six digits | passed to Apple, if it asks for a fresh sign-in code (only when the password is kept for the job) |

A heart on a clip in the Photos app means "use this one". On request the job makes a day of the trip that has
begun, or the latest footage, at most six requests a day (each makes the two cuts). The night's own run is not
counted, and a day already made on request while it was still going is made again that night if anything was
shot after.

## How it fits together

```
iPhone ──▶ iCloud Photos ──▶ GitHub Actions job (pipeline/) ──▶ Telegram + Photos album
                                  ▲            │
        Telegram bot / web button │            ▼
        midnight clock ─▶ Cloudflare Worker (worker/)   Gemini (watches a small review reel)
```

- `pipeline/main.py` runs one pass. `nightly` makes every finished trip day that has footage
  not yet in a video (so clips that upload late are picked up the next night); `make` does one day now.
- `pipeline/icloud.py` signs in with [pyicloud](https://github.com/timlaing/pyicloud), lists what the
  camera shot, downloads Apple's small copies for review and originals only for the clips used.
- `pipeline/reel.py` joins the day's small copies into one numbered review reel.
- `pipeline/director.py` gives the reel to Gemini (free tier) and gets back both edits as a shot list.
  If Gemini is unavailable a rule-based edit (steadiest moments, in order) stands in, so a video is always made,
  and the bot says which kind it was.
- `pipeline/render.py` cuts, fits, grades, titles and mixes with ffmpeg.
- `pipeline/places.py` names where a clip was shot from `places.json`, offline. The coordinates never leave the
  job; the place's name and the height are told to the AI editor and shown on screen.
- `worker/` is a Cloudflare Worker: the Telegram webhook, the web button, the midnight and 06:30 clock,
  and a small store of sealed blobs. It never sees a video.
- `music/` is 22 instrumental tracks, all CC0 or CC BY (see `music/CREDITS.md`).

## Security

No app that holds a way into a photo library is perfectly safe. This is what this one does about it,
and what is left over.

**What the cloud holds.** A signed-in iCloud session (like a browser that stays signed in), the
Telegram bot token, a Gemini key and a GitHub token, as one bundle sealed with AES-256-GCM. The
sealed bundle sits in the worker's store at Cloudflare. The key that opens it (`SIKKIM_VAULT_KEY`)
is a GitHub Actions secret. Cloudflare alone cannot open the bundle. The key alone can: the store's
own password is worked out from it, so whoever gets that secret out of GitHub can fetch the bundle
and open it. Nothing secret is in this repository. Each sealed thing is tied to its own name, so
the store cannot hand the job one in another's place, and the bundle is filled out to a round size,
so its length says nothing about what is inside.

**The Apple password.** By default it is stored nowhere. `tools/setup.py` uses it once, on the Mac,
to sign in, and only the session goes to the cloud. If Apple ends that session the job says so and
waits for a new sign-in on the Mac (then makes the missed days); it never tries a password itself.
Answering yes at setup seals the password into the bundle instead, so the job can sign in again by
itself and pass on Apple's 6-digit code through the bot. Steadier, at the price of the password
existing outside the Mac.

**On the Mac.** Nothing secret is kept in this folder. The key is in the macOS Keychain, the sealed
bundle in `~/Library/Application Support/sikkimapp/`. While setup is signing in, the iCloud session
is a small readable folder there. It is sealed the moment the sign-in ends, and the folder is
removed whatever happens next (an error, Ctrl-C, a closed window). Only a Mac that dies in the
middle can leave it, and the next setup or deploy removes it without sending it. The sealed session
leaves the Mac when it is sent up, and `tools/setup.py forget` removes what is left. Setup checks
the shape of each pasted token before sending it anywhere, and at every other prompt refuses the
Apple password typed in that run, so a paste into the wrong prompt is turned away on the Mac
whenever its shape gives it away. The bot obeys only the chat that sent setup's pairing number,
and no command in this repository prints a secret.

**Files from the library are not trusted.** A photo library also holds whatever was sent to the
phone and saved, and ffmpeg, which has to read those files, is a very large program. On the cloud
machine every ffmpeg command runs boxed in: as a user that owns nothing, with no network, no view of
other programs, no way to become anyone else, and one folder to write its result into. A file made
to take ffmpeg over could spoil that day's video; it could not read the key or the iCloud session,
and it would have nowhere to send anything. `tests/test_box.py` tries the box for real on GitHub's
machine whenever the code changes. Two things stay outside it: photos are opened by the job itself
(Apple's JPEG copy, read as JPEG and nothing else), and what the boxed ffmpeg writes is what goes on
to Telegram, Photos and Gemini.
If the cloud machine ever refuses to set the box up, the job makes nothing that run and says so; the
days wait in iCloud and are made once it works again. A file ffmpeg cannot read at all is passed over
and the day is made from the rest.

**Words from the AI are not trusted either.** It has just watched footage that anyone could have put
in front of the camera. Its plan is checked shot by shot against the real clips, and its words reach
the chat on one line, at a set length, with nothing in them to tap: no link, no web or number
address, no @name, no /command, no #tag, no phone number, and no character that cannot be seen.

**Who could do what**

- *Whoever can change this repository* (the GitHub account, or the SSH key on the Mac): a changed
  workflow can read the key, and with it the iCloud session, which opens the photo library for as
  long as Apple lets that session live. This is the one way to the library. Keep two-step sign-in
  on at GitHub and a passphrase on the SSH key.
- *A tampered package or action inside the job.* Guarded: actions are pinned to exact commits, and
  every Python package, including the ones other packages pull in, is installed by checksum from
  `requirements.lock`, with nothing built from source. Not covered by that: ffmpeg, which comes
  from Ubuntu's own package archive, and Python and pip, which come with GitHub's machine.
- *The Cloudflare account alone* cannot open the sealed bundle or the session. It does hold the bot
  token and the GitHub token, because the worker needs them. So it can copy out what the bot has
  sent (the finished videos and their scripts), start a video of a trip day or of the latest
  footage, and stop the nightly job. It cannot reach the rest of the library, the Apple ID or the key.
- *A stolen bot token alone*: the same as the line above, since what the bot and you exchanged,
  the web button link included, can be copied out of the chat. It can also write to you as the
  bot, and by pointing the bot elsewhere read what you send it from then on.
- *A stolen web button link alone* can ask for videos, six requests a day at most (counted at the
  worker's door and again in the job), and ask for the status. It sees nothing: every result goes
  to your chat.
- *The GitHub token alone* can start and stop the job. It cannot read a secret or change the code,
  and once setup has had its Secrets permission taken away again it cannot replace the key.

**What leaves iCloud.** A small low-resolution reel of the day goes to Gemini with a list of its
items: for each, the time of day, the length, the name of the place when it is one of the trip's 50
listed stops, and the height. Coordinates never leave the job, and neither the reel nor a finished
video carries a location tag. On the free tier Google may use what it is sent to improve its
products. The upload is deleted right after the answer. The request asks Google not to keep the
exchange; only if Google turns a request down for carrying that ask is it sent once more without.
The small finished copies and the scripts go to one Telegram chat, where Telegram keeps
them like any message. The full-quality copies go back into the same iCloud library.

**The job's log** is public while this repository is. It carries how many days are being made and
the kind of an error, never its wording: that goes into a sealed note (`python -m tools.peek`). A
private repository hides the log and this code, which also says when the trip is. The price: GitHub
then gives the job a machine half the size (2 processors and 8 GB instead of 4 and 16) and, on the
free plan, about 2,000 minutes a month, and the job has only been timed on the larger one.

**The worker** answers over https only, keeps every door shut without its key (a key it was never
given matches nothing), obeys a single Telegram chat, repeats a status note only if it is one the
job writes, and its page can run only its own script and talk only to the worker. Only the current
upload can be reached: the separate address every upload of a worker gets is switched off
(`preview_urls = false`), because the very first upload had no keys yet. `node tests/test_worker.mjs`
tries all of that.

**What none of this covers.** GitHub, Cloudflare, Google, Telegram and Apple themselves. The Mac
setup is run on, while it holds the key. `forget` ends that, at a price: a later setup then starts
from nothing, and the days already made are made again. And availability: someone who knows the
worker's address can use up Cloudflare's free daily allowance and stop that night's run, which is
then made on the next one. When GitHub or Cloudflare themselves fail, the bot may have nothing to
say: no video by morning is the sign (GitHub also mails its own notice of a failed run). The
session works only while Advanced Data Protection is off and "Access iCloud Data on the Web" is on
for the Apple ID.

## Running it

```bash
uv venv --python 3.12 .venv && uv pip sync --python .venv/bin/python --require-hashes --no-build requirements.lock
.venv/bin/python tools/setup.py          # once: the four sign-ins, then it goes live and makes a first video
.venv/bin/python tools/setup.py forget   # after the trip: remove this Mac's copy of the key and the sealed sign-ins
bash tools/deploy.sh                     # again after changing worker/ (a git push does not update the worker)
.venv/bin/python -m pipeline.main --mode make --day latest --dry    # plan only, prints the scripts
.venv/bin/python -m tools.peek           # status, days made, and the sealed notes about any problem
```

Tests need only ffmpeg and node, and touch nothing real:

```bash
.venv/bin/python tests/test_main.py      # which days a run makes; a plan from the AI in any shape; an unreadable file
.venv/bin/python tests/test_signin.py    # the sign-in with no password kept, against a pretend Apple
.venv/bin/python tests/test_setup.py     # the setup script, start to finish
.venv/bin/python tests/test_box.py       # the box ffmpeg runs in (the box itself only exists on GitHub's machines)
node tests/test_worker.mjs               # every door of the worker, with and without keys
bash tests/make_clips.sh /tmp/clips      # stand-in footage shaped like an iPhone's
.venv/bin/python tests/test_render.py /tmp/clips /tmp/out    # both styles, both shapes
.venv/bin/python tests/test_day.py /tmp/clips /tmp/day       # a whole day, fetch to delivery
```

A push to `main` that changes the code, the tests or the workflows runs them on the same Linux machines the
nightly job uses.

## After the trip

The clock stops by itself on 7 Jan 2027 and the job switches itself off. To remove every bit of access:

1. Apple: on icloud.com open Account Settings and choose Sign Out Of All Browsers. That ends the
   session the cloud holds. If the password was kept for the job, change it as well.
2. GitHub: under Actions, open `make` and choose Disable workflow if the job has not already done
   it. Delete the `SIKKIM_VAULT_KEY` secret and the fine-grained token.
3. Cloudflare: `cd worker && npx wrangler@4.156.0 delete`, then delete the `SIKKIM_STORE` KV namespace.
4. Telegram: `/deletebot` in BotFather. Google AI Studio: delete the key.
5. The Mac: `.venv/bin/python tools/setup.py forget`.
