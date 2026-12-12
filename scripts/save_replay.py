"""Keep a copy of the last game's replay and build its review page. AoE4 overwrites playback/temp.rec every game.

Run by the aoe4-replay-saver systemd user units whenever temp.rec is written; safe to run by hand.
Usage: save_replay.py [source.rec] [destination folder]
"""
import hashlib, os, subprocess, sys, time
from datetime import datetime
from pathlib import Path

SRC = Path.home() / (".local/share/Steam/steamapps/compatdata/1466860/pfx/drive_c/users/steamuser/"
                     "Documents/My Games/Age of Empires IV/playback/temp.rec")
DEST = Path.home() / "aoe4-replays"
SETTLE = 5          # seconds the file must stay unchanged before it is copied
MAX_WAIT = 120


def digest(b):
    return hashlib.sha256(b).hexdigest()


def settled(src):
    """Wait until the game has stopped writing; False if it never stops."""
    end, last = time.time() + MAX_WAIT, None
    while time.time() < end:
        st = src.stat()
        cur = (st.st_size, st.st_mtime_ns)
        if cur == last:
            return True
        last = cur
        time.sleep(SETTLE)
    return False


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else SRC
    dest = Path(sys.argv[2]) if len(sys.argv) > 2 else DEST
    if not src.exists():
        sys.exit(f"no replay at {src}")
    if not settled(src):
        sys.exit("replay is still being written; not saved")
    mtime = src.stat().st_mtime
    data = src.read_bytes()
    if data[4:12] != b"AOE4_REP" and data[4:11] != b"AOE4_RE":
        sys.exit("not an AoE4 replay; not saved")
    dest.mkdir(parents=True, exist_ok=True)
    for f in dest.glob("*.rec"):
        if f.stat().st_size == len(data) and digest(f.read_bytes()) == digest(data):
            print(f"already saved as {f.name}")
            return
    out = dest / f"{datetime.fromtimestamp(mtime):%Y-%m-%d_%H%M%S}.rec"      # when the game ended
    tmp = out.with_suffix(".part")
    tmp.write_bytes(data)
    os.utime(tmp, (mtime, mtime))
    tmp.replace(out)
    print(f"saved {out}", flush=True)
    # the replay is safe at this point, so a failed report is only reported
    subprocess.run([sys.executable, str(Path(__file__).with_name("replay_report.py")), str(out)])


main()
