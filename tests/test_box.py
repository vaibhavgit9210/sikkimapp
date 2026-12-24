"""The box ffmpeg runs in on the cloud machine, tried for real. On GitHub's Linux machines the box
must be there and must hold; anywhere else (this Mac) there is no box and only the parts that do
not need one are tried.

    .venv/bin/python tests/test_box.py
"""
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pipeline import config, media, vault  # noqa: E402

problems = []
def check(label, ok):
    print(("ok  " if ok else "BAD ") + label)
    if not ok: problems.append(label)

def fails(*command) -> bool:
    try:
        media.run(list(command))
        return False
    except media.FFmpegError:
        return True

os.environ["SIKKIM_KEY"] = "bm90LWEtcmVhbC1rZXktanVzdC1hLXRlc3QtdmFsdWUhIQ=="
check("the key leaves the environment the first time it is read, and still works",
      vault.key_text() == "bm90LWEtcmVhbC1rZXktanVzdC1hLXRlc3QtdmFsdWUhIQ==" and "SIKKIM_KEY" not in os.environ and vault.have_key())
os.environ["PROBE_SECRET"] = "should-not-be-passed-on"
check("a program started for media work is told nothing but where programs are", b"PROBE_SECRET" not in media.run(["env"]).stdout)

work = pathlib.Path(tempfile.mkdtemp(prefix="sikkim-boxtest-", dir="/tmp"))
work.chmod(0o711)
(work / "elsewhere").write_text("a file outside the box")
(work / "link.mp4").symlink_to(work / "elsewhere")
try:
    media.take(work / "link.mp4", work / "taken.mp4")
    refused = False
except media.FFmpegError:
    refused = True
check("a result that is a link to somewhere is refused", refused and not (work / "taken.mp4").exists())

on_cloud = sys.platform == "linux" and bool(os.environ.get("GITHUB_ACTIONS"))
if not on_cloud:
    check("no box on this machine (it exists only on the cloud machine), and nothing pretends otherwise", not media.boxed())
else:
    check("the box is set up on this machine" + (f" [{media.box_note}]" if media.box_note else ""), media.boxed())
if on_cloud and media.boxed():      # without the box the rest would only try this machine itself
    private = work / "session"
    private.mkdir(mode=0o700)
    (private / "cookies").write_text("stands for the iCloud sign-in")
    check("inside the box: it is the user that owns nothing", media.run(["id", "-u"]).stdout.strip() == b"65534")
    check("inside the box: the private folder cannot be read", fails("cat", private / "cookies") and fails("ls", private))
    check("inside the box: no network", fails("curl", "-s", "-m", "5", "https://example.com") and fails("getent", "hosts", "example.com"))
    seen = media.run(["sh", "-c", 'echo "$(grep -c : /proc/net/dev) device(s), $(wc -l < /proc/net/route) line(s) of routes, '
                                  '$(grep -vc " lo$" /proc/net/ipv6_route) IPv6 route(s) not through its own loopback"; true']).stdout.decode().strip()
    check(f"inside the box: the first proof of that holds, no device but its own loopback [{seen}]", not fails("sh", "-c", media.ONLY_LO))
    check("inside the box: and the second, not one route out, which alone would be enough", not fails("sh", "-c", media.NO_ROUTE))
    check("inside the box: no way to become anyone else", fails("sudo", "-n", "true"))
    check("inside the box: nothing can be written into the work folders", fails("sh", "-c", f"echo x > {work}/planted") and not (work / "planted").exists())
    check("inside the box: other programs are out of sight", int(media.run(["sh", "-c", "ls -d /proc/[0-9]* | wc -l"]).stdout) <= 4)
    media.run(["sh", "-c", "sleep 300 & echo started"])
    left = subprocess.run(["pgrep", "-u", "65534", "-x", "sleep"], capture_output=True).stdout.split()
    check("nothing started in the box outlives it", not left)
    out = work / "made.mp4"
    media.ffmpeg("-f", "lavfi", "-i", "testsrc=d=1:s=64x64:r=10", "-c:v", "libx264", "-pix_fmt", "yuv420p", out)
    check("ffmpeg's result comes back as a plain file of ours, and its room is gone",
          out.stat().st_uid == os.getuid() and out.stat().st_size > 500 and not out.is_symlink() and not list(work.glob(".box-*")))
    track = sorted((config.ROOT / "music" / "tracks").iterdir())[0]
    media.ffmpeg("-i", track, "-t", "1", "-c:a", "aac", work / "music.m4a")
    check("a music file of the app's own is handed in and read", (work / "music.m4a").stat().st_size > 500)
    check("the made file can be read back through the box", media.probe(out)["width"] == 64)

print("PROBLEMS:", problems or "none")
sys.exit(1 if problems else 0)
