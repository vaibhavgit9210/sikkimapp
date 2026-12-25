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
| `pipeline/main.py` | one pass: `--mode nightly` (every finished trip day with footage not yet in a video) or `--mode make --day today\|yesterday\|N\|YYYY-MM-DD\|latest`; `--dry` plans and prints the scripts only |
| `pipeline/icloud.py` | sign-in (pyicloud, his Apple ID), listing, downloads, saving back to Photos (falls back to iCloud Drive) |
| `pipeline/reel.py` | joins small copies into one numbered review reel (C01.., P01..) |
| `pipeline/director.py` | Gemini plan (Interactions API, free-tier models tried in order) or the rule-based stand-in; `resolve()` checks every shot against the real footage |
| `pipeline/render.py`, `overlay.py`, `media.py` | ffmpeg cut, fit, grade, text plates, music mix, the under-49 MB Telegram copy |
| `pipeline/places.py` + `places.json` | offline place names (50 stops, from OpenStreetMap via `tools/build_places.py`); coordinates never leave the job, the name and height go to Gemini and on screen |
| `pipeline/vault.py` | the sealed secrets, the worker store, `clean()` for log-safe errors |
| `worker/worker.js` | Telegram webhook, web button page, the 00:00 and 06:30 IST clock, sealed store (KV `SIKKIM_STORE`) |
| `.github/workflows/make.yml` | the job itself (`workflow_dispatch` from the worker; a 02:47 IST `schedule` as backup, off the hour on purpose: the first night's, at 02:30, never ran) |
| `.github/workflows/test.yml` | renders stand-in footage on the same runner image; results also land as annotations |
| `music/` | 22 CC0 / CC BY instrumentals + `catalog.json` (loudness and beats added by `tools/analyze_music.py`) |

## Secrets

- `tools/setup.py` (he runs it by hand; with no keyboard it opens itself in a Terminal window) collects
  Apple ID + password + one 2FA code, Telegram bot token, Gemini key, GitHub fine-grained token.
  **Nothing secret lives in this folder** (it used to; the workspace gets snapshotted to a public repo and
  read by other sessions). The key is in the macOS Keychain (`sikkimapp` / `master-key`), the sealed bundle in
  `~/Library/Application Support/sikkimapp/vault.enc`. The iCloud session is sealed into `session.enc` there the
  moment sign-in ends and is deleted once uploaded. The readable folder is removed also when the step fails or
  its window is closed (setup turns SIGHUP/SIGTERM into a normal exit so the `finally` runs). One left by a
  process that died is removed, never sealed or sent, by the next setup run or deploy.
  **Never print any of them.** No command prints a secret: the worker gets its secrets through wrangler's
  standard input (`tools.worker_secrets --push`). `tools/setup.py forget` removes the Mac's copy; after that
  `deploy.sh` still deploys code but leaves the worker's secrets alone, and `tools.peek` stops working.
- The Telegram step binds the bot to the chat that sends the 6-digit pairing number setup shows, not to the
  first chat that writes. Every hidden answer (and the Apple ID) is registered with `vault.hide()` so no error
  can show it, and setup prints only the kind of an error, never its words.
- **A wrong paste goes nowhere.** Every hidden prompt checks the shape of what was pasted (`SHAPES` in
  `setup.py`) before sending it anywhere, and refuses the Apple password typed in that run. Keep the Gemini
  shape loose: key formats change, and a shape that locks out a real key stops setup. Because it is loose,
  that prompt also refuses anything shaped like the other two tokens. The one paste no shape can catch: an
  Apple password of 20+ characters with no space in it, at the Gemini prompt, in a later run of that step alone.
- The GitHub step needs a token with Actions + Secrets for one upload. Straight after, setup asks him to set
  Secrets to No access (or paste a second, Actions-only token) and checks it before going on; `skip` is allowed.
  Whether a token can start the job is proven with a harmless write (`PUT .../workflows/make.yml/enable`):
  reading the run list proves nothing, on a public repository any token can. What is pasted at the second
  prompt takes the working token's place only after it has passed.
- Setup calls it live only after the worker has given the sealed bundle back (`vault.store_get("vault")`).
- `forget`, then setup again, means a new key: all four steps, and the cloud's `state` no longer opens, so
  every trip day is made again. Setup and the README say so; do not tell him to run `forget` mid-trip.
- **The Apple password is not kept by default** (25 Dec 2026, after he asked for a full security check).
  Setup signs in once and sends only the session up; `icloud.sign_in(..., None, ...)` then never attempts a
  password sign-in (the library refuses before anything is sent), and a dead session raises `NeedsPassword`:
  one bot message a day, videos wait for the next setup run. Answering yes at setup's question keeps the
  password sealed in the bundle, and only then does the 6-digit code relay through the bot apply.
- When the four are in, setup runs `tools/deploy.sh` and starts a first cloud video (`make latest`);
  `tools/setup.py live` does that part again.
- In the cloud the key is the Actions secret **`SIKKIM_VAULT_KEY`** (`config.SECRET_NAME`; `make.yml` hands it
  to the job as `SIKKIM_KEY`). It got that name on 25 Dec 2026 on purpose: a re-run of any run from before the
  lock-down asks for the old name and gets nothing. The sealed vault, the iCloud session and the state (which
  days are made, music already used, how many videos were asked for today) live in the worker's KV under
  `vault`, `session`, `state`. Also sealed: `problems` (the wording of the last 20 errors, read with
  `tools.peek`). Plain notes: `code` (a 2FA code he sent, 10 min), `shape`, `status`, `asked` (the worker's own
  count of requests today), and `told-signin` / `told-box` / `told-winddown` / `told-start` (the date a notice
  was last sent).
- **The store takes one write a second for a name** (Cloudflare KV; a second one is refused). `vault._store`
  tries three times, the worker answers a refused write 503, and the job writes `state` only when a day
  changed it. Before this, two days with next to nothing in them ended every nightly run early.
- **Sealed things are tied to their name**: `vault.seal(data, name)` / `vault.unseal(blob, name)`, the name being
  the store name (`"vault"` and `"session"` also for the Mac's own files). A blob moved to another name, cut
  short or sealed with an old key reads as "not there". The bundle goes through `vault.pack()` (filled out to
  2048 bytes, so its size does not say whether a password is kept).
- `bash tools/deploy.sh` deploys the worker, sets its secrets from the vault, re-uploads vault + session,
  sets the Telegram webhook and sends him the web button link. **A git push does not update the worker.**
  Use `npx wrangler@4.156.0` (newer wrangler crashes on this Mac's Node).
- After changing anything in the vault (a new token, a new password), run `bash tools/deploy.sh` again.

## Traps

- **Job logs are public.** In Actions `main.log_error()` prints only the kind of an error and the lines of
  this code it passed through; the wording (cleaned by `vault.clean()`) goes into the sealed `problems` note,
  read with `python -m tools.peek`. Library logging is off in Actions and every secret is also registered with
  `::add-mask::`. iCloud download links work for anyone who has them and a `requests` error message contains
  the link, so never `print` an exception or call `traceback.print_exc()`: always `log_error(error, "what")`.
- **Supply chain.** The job installs `requirements.lock` only (`--require-hashes --no-deps --only-binary :all:`,
  no cache) and the two actions are pinned to commits. `requirements.txt` is just the wish list; after changing
  it rebuild the lock with the command in its header (it keeps out anything published in the last week), then
  `uv pip sync` the local `.venv` from the lock so this Mac runs what the cloud runs.
- **Worker rules** (tried by `tests/test_worker.mjs`): https only, every https reply carries the security headers,
  a secret the worker was not given matches nothing (`same()` is false on empty), only `message` updates from
  the one chat are obeyed, `/tg` answers Telegram "ok" whatever goes wrong (an error makes Telegram deliver the
  message again, and a `/make` with it). The page's policy names its script and style by hash, so edit `STYLE` /
  `SCRIPT`, never inline something new. The page takes a key only in its exact form (`#k=` + 40 hex) and
  swaps a saved key for a new one only if the worker accepts the new one. A nightly start that GitHub refuses
  is told to the owner once a day (`nightly()`), since a dead token would otherwise fail in silence.
- **`preview_urls = false` in `wrangler.toml` must stay.** Every upload of a worker gets an address of its own
  (`<8 hex>-sikkimapp...workers.dev`) that keeps answering with that upload's code and settings. The first
  upload (24 Dec) had no secrets and the old key check, and its store opened with `Bearer undefined` until
  this was switched off on 25 Dec (checked: that address now answers Cloudflare's error 1042).
- **The status note** is the one plain thing the bot repeats, so it is repeated only in the forms the job
  writes: the pattern lives in `worker.js` (`NOTE`) and `tools/peek.py` (`STATUS`) and must match what
  `main.note()` is given. Change one, change all three.
- **On request only trip days.** `main.parse_day` takes a day of the trip that has begun and refuses the rest in
  fixed words before iCloud is touched (`latest` is separate: newest footage of the last 30 days, which is what
  setup's first video uses). `config.MAKES_A_DAY` (6) caps requests (two videos each), counted twice: at the
  worker's door (`asked`, by India's date, so past six nothing is even started) and in the job before iCloud
  is touched. Nightly runs are not counted. No message to the chat ever carries an error's own words, only its kind.
- **Words from Gemini are untrusted** (it has watched footage anyone could have staged): `director.resolve`
  checks every field's type, `director._plain` keeps its words to one line with nothing tappable (links, bare
  and number addresses, @names, /commands after anything but a letter, #tags, runs of 7+ digits, unseen
  characters), and a plan that still trips `resolve` falls back to the plain edit.
- **One bad file does not cost a day.** `reel.build` leaves an unreadable item off the reel, and
  `render.render` makes the cut again without a shot it could not read (the errors come back under
  `"skipped"`). Outputs are written with `-map_metadata -1`: no location tag in the reel or a finished video.
- Downloads are named by a hash of the iCloud id (`main.own_name`): ids can hold `/`, and camera names repeat.
- **ffmpeg is boxed in on the cloud machine** (`media.run`, `media.BOX`): sudo, then a private network (none),
  process list and `/run`, then user `nobody` for good, a clean environment, its own time limit. Library files
  are not trusted (anything saved from a chat lands there too). Consequences to keep in mind:
  every ffmpeg call must go through `media.ffmpeg()` / `media.run()`, and **the last argument of `media.ffmpeg()`
  is the file it writes** (it is written in a throwaway `.box-*` room and taken back only if it is a plain file);
  inputs must be readable by anyone (work root is 0711, the session folder inside 0700); a path under the repo
  (music) is copied into the room. `tests/test_box.py` proves the box on GitHub's machine; on this Mac there is
  no box. **If the cloud machine refuses the box, the job makes nothing** (no iCloud sign-in either), says so
  once a day, notes why (`tools.peek`) and ends as failed; the days wait in iCloud and are made when it works again.
  Because of that rule the probe must not say no without cause, so it takes either of two proofs that nothing
  can leave: `media.ONLY_LO` (no device but loopback, which is what GitHub's machine shows) or `media.NO_ROUTE`
  (not one route out, which would still hold if a kernel added an unused tunnel device to every new network).
  **A change to the probe is proven only by the `test` run on GitHub.** On 25 Dec a route-only check written on
  this Mac failed there (in a new network `/proc/net/route` is empty, it has no header line), and with it the job
  would have made nothing. `tests/test_box.py` prints what the machine shows and tries both proofs.
- **The commit scanner reads names.** A variable in `setup.py` whose name ended in the word password, with a
  type hint after it, was taken for a real one. The commit was blocked and an alert went to the security team's
  Slack. Before committing, look through the staged lines for a name that ends in password, secret, token or
  key and is followed by a colon or an equals sign and a plain word. (This note does not write one out, for
  the same reason.)
  The key is also popped out of the environment at first read, and photos are opened as JPEG only.
- The job never overwrites the saved iCloud session with one from a sign-in that did not work, and asks twice
  before believing a refusal (`main.open_icloud`). `tests/test_signin.py` runs the real library against a
  pretend Apple and checks that nothing like a password attempt is ever sent. `icloud.py` sets the keyring
  library's default store to "none": given no password, pyicloud would otherwise look one up there (on the
  cloud machine that lookup is an error). The app's own key is read from the macOS Keychain by name, apart
  from that.
- In Actions `main.quiet_machine()` also silences warnings and Python's own report of an uncaught error.
  `make.yml` must run the job with nothing between it and the log (no pipe): its first lines are the
  `::add-mask::` commands, and they work only when GitHub reads them.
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
  A video made while its day was still going (`early` in the state: on request, or setup's first one) is not
  the night's video: anything shot after it brings the day back. A day with no clips and under 4 photos is
  never recorded as made; the nightly runs say so once per count (`thin` in the state), not on every try.
- Free-tier Gemini: one request per day's reel, kept near 200k tokens by lowering the frame rate. The
  reel is uploaded under a name of our own and deleted from Google right after, also when the upload call
  itself ended badly. The request asks Google not to keep the exchange (`store: False`) and is retried in
  plainer forms (`WAYS` in `director.py`, the last two without that ask) because the Interactions API details
  could not be tried before he supplied a key; the job log says which way answered. The last two are reached
  only when all four before them were refused as badly formed (400). All the asking together gets
  `ASK_FOR` (30 min), then the plain edit is made. Once a real run shows way 1 works, the others are only a
  safety net.
- A finished video carries its own day as its date (23:58 and 23:59), so Photos files it with that day's clips.
  It goes to the library first and the album second; if Photos does not confirm it, iCloud Drive gets it.
- Music credits must stay: CC BY tracks get a line burned into the last shot and sent with the caption.
- The clock stops on 7 Jan 2027 (`CLOCK_ENDS` in the worker) and the first nightly run after that disables
  the workflow. To reuse this for another trip: change the dates in `pipeline/config.py` and `CLOCK_ENDS`,
  rebuild `places.json`, turn the workflow back on.

## Checking a change

```bash
S=/tmp/sikkim-test; bash tests/make_clips.sh $S/clips
.venv/bin/python tests/test_main.py                       # which days get made, odd plans, unreadable files (1 s)
.venv/bin/python tests/test_signin.py                     # sign-in with no password kept, pretend Apple (1 s)
.venv/bin/python tests/test_setup.py                      # the setup script with stand-in services (1 s)
.venv/bin/python tests/test_box.py                        # ffmpeg's box (real only on GitHub's machine)
node tests/test_worker.mjs                                # the worker's doors (1 s)
.venv/bin/python tests/test_render.py $S/clips $S/out     # both styles, both shapes
.venv/bin/python tests/test_day.py $S/clips $S/day        # a whole day with fake iCloud/Telegram
.venv/bin/python -m pipeline.main --mode make --day latest --dry    # real iCloud + Gemini, nothing rendered
```

Before pushing a workflow change, check that the files load at all (on 25 Dec a plain `run:` line holding
`--only-binary :all: -r ...` made GitHub refuse both files, and a refused file runs nothing and says so only
as a failed run named after the file's path):

```bash
ruby -ryaml -e 'ARGV.each { |f| YAML.load_file(f); puts "#{f} loads" }' .github/workflows/*.yml
```

Pushing to `main` runs the same tests on Linux. Read the result without signing in:
`https://api.github.com/repos/vaibhavgit9210/sikkimapp/actions/runs` then
`.../check-runs/<job id>/annotations`.
