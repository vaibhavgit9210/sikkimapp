# sikkimapp

Nightly trip videos with nobody touching anything. Each night at 00:00 IST a cloud job reads the
day's clips and photos from his iCloud Photos, has Gemini write two edits (a vlog cut and a
cinematic cut), renders them with ffmpeg, and sends small copies to Telegram and full-quality
copies back into his Photos library (album "Sikkim Vlogs"). Built 24 Dec 2026 for the Sikkim trip,
25 Dec 2026 to 3 Jan 2027, shot on an iPhone SE2.

- Repo `vaibhavgit9210/sikkimapp` (push `main` only, no Pages). **The repo is public, so job logs are too.**
- Worker `sikkimapp` on the vaibhavpro9210 Cloudflare account, https://sikkimapp.vaibhavpro9210.workers.dev
- README.md has the user-facing description and the command list.

## The pieces

| Where | What |
| --- | --- |
| `pipeline/main.py` | one pass: `--mode nightly` (every finished trip day with footage not yet in a video) or `--mode make --day today\|yesterday\|N\|YYYY-MM-DD`; `--dry` plans and prints the scripts only |
| `pipeline/icloud.py` | sign-in (pyicloud, his Apple ID), listing, downloads, saving back to Photos (falls back to iCloud Drive) |
| `pipeline/reel.py` | joins small copies into one numbered review reel (C01.., P01..) |
| `pipeline/director.py` | Gemini plan (Interactions API, free-tier models tried in order) or the rule-based stand-in; `resolve()` checks every shot against the real footage |
| `pipeline/render.py`, `overlay.py`, `media.py` | ffmpeg cut, fit, grade, text plates, music mix, the under-49 MB Telegram copy |
| `pipeline/places.py` + `places.json` | offline place names (50 stops, from OpenStreetMap via `tools/build_places.py`) |
| `pipeline/vault.py` | the sealed secrets, the worker store, `clean()` for log-safe errors |
| `worker/worker.js` | Telegram webhook, web button page, the 00:00 and 06:30 IST clock, sealed store (KV `SIKKIM_STORE`) |
| `.github/workflows/make.yml` | the job itself (`workflow_dispatch` from the worker; a 02:30 IST `schedule` as backup) |
| `.github/workflows/test.yml` | renders stand-in footage on the same runner image; results also land as annotations |
| `music/` | 22 CC0 / CC BY instrumentals + `catalog.json` (loudness and beats added by `tools/analyze_music.py`) |

## Secrets

- `tools/setup.py` (he runs it by hand) collects Apple ID + password + one 2FA code, Telegram bot token,
  Gemini key, GitHub fine-grained token, and seals them into `.vault.enc` with the key in `.sikkim-key`.
  Both files and `.session/` are gitignored. **Never print or commit them.** When the four are in it runs
  `tools/deploy.sh` and starts a first cloud video (`make latest`); `tools/setup.py live` does that part again.
- In the cloud the key is the Actions secret `SIKKIM_KEY`; the sealed vault, the iCloud session and the
  state (which days are made, music already used) live in the worker's KV under `vault`, `session`, `state`.
  The worker also keeps three plain notes: `code` (a 2FA code he sent, 10 min), `shape`, `status`.
- `bash tools/deploy.sh` deploys the worker, sets its secrets from the vault, re-uploads vault + session,
  sets the Telegram webhook and sends him the web button link. **A git push does not update the worker.**
  Use `npx wrangler@4.156.0` (newer wrangler crashes on this Mac's Node).
- After changing anything in the vault (a new token, a new password), run `bash tools/deploy.sh` again.

## Traps

- **Job logs are public.** Every error goes through `vault.clean()` (strips links and secret values) and
  library logging is switched off in Actions. iCloud download links work for anyone who has them, and a
  `requests` error message contains the link, so never print a raw exception or call `traceback.print_exc()`.
- This Mac's ffmpeg (8.1) has **no `drawtext` and no `zscale`**; the runner's (6.1) has both. All text is drawn
  with Pillow as plates cut down to the text itself (a full-frame plate over every frame was the slowest step).
  The HDR tonemap path only runs where `zscale` exists, so it is tested in Actions, not here.
- **What works here can hang there.** A looped still with `scale=...:eval=frame` ran fine on this Mac and sat for
  30 minutes on the runner (and did not zoom anyway); photos use `zoompan` on a still twice the frame's size.
  Every ffmpeg call now has a time limit (`FFMPEG_TIMEOUT`, 900 s). Push and read the `test` run before trusting
  a render change.
- Shot pieces are `.mov` with `-video_track_timescale 30000`; `.mkv` gave 33/34 ms frame gaps.
- Apple's small copy of a slo-mo clip can run on a stretched clock, so `Day.originals` maps times onto the
  original's length. Photos come as Apple's JPEG copy (Pillow cannot read HEIC).
- Only files the Camera app names (`IMG_1234.MOV/HEIC/JPG`) are used; screenshots and chat-app media are not.
- A day is remade (v2) when 3+ new clips, or a quarter more items, reach iCloud after its video was made.
- Free-tier Gemini: one request per day's reel, kept near 200k tokens by lowering the frame rate. The
  uploaded reel is deleted from Google right after. The request is retried in plainer forms (`WAYS` in
  `director.py`) because the Interactions API details could not be tried before he supplied a key; the job
  log says which way answered. Once a real run shows way 1 works, the others are only a safety net.
- A finished video carries its own day as its date (23:58 and 23:59), so Photos files it with that day's clips.
  It goes to the library first and the album second; if Photos does not confirm it, iCloud Drive gets it.
- Music credits must stay: CC BY tracks get a line burned into the last shot and sent with the caption.
- The clock stops on 7 Jan 2027 (`CLOCK_ENDS` in the worker) and the first nightly run after that disables
  the workflow. To reuse this for another trip: change the dates in `pipeline/config.py` and `CLOCK_ENDS`,
  rebuild `places.json`, turn the workflow back on.

## Checking a change

```bash
S=/tmp/sikkim-test; bash tests/make_clips.sh $S/clips
.venv/bin/python tests/test_main.py                       # which days get made (1 s)
.venv/bin/python tests/test_setup.py                      # the setup script with stand-in services (1 s)
.venv/bin/python tests/test_render.py $S/clips $S/out     # both styles, both shapes
.venv/bin/python tests/test_day.py $S/clips $S/day        # a whole day with fake iCloud/Telegram
.venv/bin/python -m pipeline.main --mode make --day latest --dry    # real iCloud + Gemini, nothing rendered
```

Pushing to `main` runs the same tests on Linux. Read the result without signing in:
`https://api.github.com/repos/vaibhavgit9210/sikkimapp/actions/runs` then
`.../check-runs/<job id>/annotations`.
