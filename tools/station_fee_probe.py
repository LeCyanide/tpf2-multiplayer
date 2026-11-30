"""Queue the station-fee probe (tools/probe/station_fee_probe.lua) in a running game.

The probe finds where the engine keeps a line's profit and a station's
maintenance, the two numbers station usage fees need (docs/SHARED_INFRA.md,
"Station usage fees"). It only reads; nothing is shipped to other players.

Before: eval_debug=1 in tpf2_slice.cfg (no # in front), and a save loaded with
the multiplayer mod active (mods are per save) and at least one line that stops
at a station building (not only roadside stops). Run this AFTER the save has
loaded: lines already in the inject file at load are skipped.

    python tools/station_fee_probe.py                 # instance a, the default data folder
    python tools/station_fee_probe.py --letter b      # the second game on this PC
    python tools/station_fee_probe.py --print         # only print the EVAL line

Then send back %LOCALAPPDATA%\\tpf2mp\\data\\station_fee_probe.txt and the
"EVAL ->" line of the game's stdout.txt
(<Steam>\\userdata\\<steamid>\\1066780\\local\\crash_dump\\stdout.txt).
"""
import argparse
import os
import sys
from pathlib import Path

PROBE = Path(__file__).resolve().parent / "probe" / "station_fee_probe.lua"


def eval_line():
    keep = []
    for ln in PROBE.read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if not s or s.startswith("--"):
            continue
        if " --" in s:
            sys.exit(f"inline comment in the probe (it is joined into one line): {s}")
        keep.append(s)
    return "EVAL " + " ".join(keep)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--letter", default="a", help="the game's instance letter (a = the first game on this PC)")
    ap.add_argument("--datadir", default=os.environ.get("TPF2MP_DATADIR") or
                    os.path.join(os.environ.get("LOCALAPPDATA", "."), "tpf2mp", "data"))
    ap.add_argument("--print", action="store_true", help="print the line instead of queuing it")
    a = ap.parse_args()
    line = eval_line()
    if a.print:
        print(line)
        return
    inject = Path(a.datadir) / f"lockstep_inject_{a.letter}.txt"
    if not inject.parent.is_dir():
        sys.exit(f"no data folder at {inject.parent} -- is the multiplayer mod installed? (--datadir)")
    with inject.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(f"queued {len(line)} bytes -> {inject}")
    print(f"result: {Path(a.datadir) / 'station_fee_probe.txt'} (a few seconds after the game reads it)")


if __name__ == "__main__":
    main()
