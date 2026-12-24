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
| `/make yesterday`, `/make 3`, `/make 2026-12-27` | that day (a number is the trip day) |
| `/make latest` | the most recent day that has any footage |
| `/status` | what the cloud job is doing |
| `/shape auto` / `vertical` / `wide` | the shape of the videos (auto follows how the phone was held) |
| six digits | passed to Apple, if it asks for a fresh sign-in code |

A heart on a clip in the Photos app means "use this one".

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
- `pipeline/places.py` names where a clip was shot from `places.json`, offline. A location is never sent anywhere.
- `worker/` is a Cloudflare Worker: the Telegram webhook, the web button, the midnight and 06:30 clock,
  and a small store of sealed blobs. It never sees a video.
- `music/` is 22 instrumental tracks, all CC0 or CC BY (see `music/CREDITS.md`).

## Secrets

Nothing secret is in this repository, sealed or not. `tools/setup.py` collects the Apple ID
sign-in, the Telegram bot token, a Gemini key and a GitHub token, and seals them with
AES-256-GCM. The key (`SIKKIM_KEY`) lives in the repository's Actions secrets and in a local
file; the sealed bundle and the iCloud session live in the worker's store.

## Running it

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python tools/setup.py          # once: the four sign-ins, then it goes live and makes a first video
bash tools/deploy.sh                     # again after changing worker/ (a git push does not update the worker)
.venv/bin/python -m pipeline.main --mode make --day latest --dry    # plan only, prints the scripts
```

Tests need only ffmpeg and touch nothing real:

```bash
.venv/bin/python tests/test_main.py      # which days a run decides to make
.venv/bin/python tests/test_setup.py     # the setup script, start to finish
bash tests/make_clips.sh /tmp/clips      # stand-in footage shaped like an iPhone's
.venv/bin/python tests/test_render.py /tmp/clips /tmp/out    # both styles, both shapes
.venv/bin/python tests/test_day.py /tmp/clips /tmp/day       # a whole day, fetch to delivery
```

Every push to `main` runs them on the same Linux machines the nightly job uses.

## After the trip

The clock stops by itself on 7 Jan 2027 and the job switches itself off. To remove access:
delete the `SIKKIM_KEY` secret and the GitHub token, `wrangler delete` the worker, delete the
Telegram bot in BotFather, and in Apple ID settings sign out of all browsers.
