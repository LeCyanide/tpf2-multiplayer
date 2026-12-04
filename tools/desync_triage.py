#!/usr/bin/env python3
"""desync_triage.py -- first-pass triage of one player's TpF2 Multiplayer logs.

Usage:
    python tools/desync_triage.py <logs folder or .zip> [more folders/zips ...]

Takes a folder that `%LOCALAPPDATA%\\tpf2mp\\logs\\` produces
(`<date>-<time>-previous` or `-now`), or a zip of one or several of them, and
prints the lines that decide what kind of desync it was:

  * which run actually holds a session (a folder named after a start often
    holds the PREVIOUS run, and a run that never loaded a world has nothing),
  * how each joiner came in (frozen join / live join / start together),
  * network health (LATE, NACK GAVE UP, HOLD),
  * the first company-wallet gap, the first vehicle-position drift, the first
    hash mismatch with its lanes, and the first DESYNC of every kind,
  * the native order patch status and any inject line the mod could not parse.

Output is redacted (IPv4/IPv6 addresses, Windows user folder, Steam ids) so it
can be pasted into an issue. Written for docs/investigations/
2026-11-30-live-join-desync/README.md; see that file for how to read it.
"""
import os
import re
import sys
import tempfile
import zipfile

REDACT = [
    (re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.(\d{1,3}|x)\b"), "<ip>"),
    (re.compile(r"\b[0-9a-f]{1,4}(:[0-9a-f]{0,4}){2,7}(::?x+)?\b", re.I), "<ip6>"),
    (re.compile(r"(?i)([A-Z]:[/\\]Users[/\\])[^/\\]+"), r"\1<user>"),
    (re.compile(r"(?i)(userdata[/\\])\d+"), r"\1<steamid>"),
    (re.compile(r"7656119\w{10}"), "<steamid64>"),
    (re.compile(r"CODE=\S+"), "CODE=<code>"),
]


def redact(s):
    for rx, rep in REDACT:
        s = rx.sub(rep, s)
    return s


def read_lines(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return []


def first(lines, rx, n=1):
    out = []
    for i, ln in enumerate(lines):
        if rx.search(ln):
            out.append((i + 1, ln))
            if len(out) >= n:
                break
    return out


def show(title, hits, width=320):
    print(f"  {title}:")
    if not hits:
        print("    (none)")
    for no, ln in hits:
        print(f"    {no:>7}: {redact(ln)[:width]}")


def triage_folder(d):
    stdout = read_lines(os.path.join(d, "game_stdout.txt"))
    lobby = read_lines(os.path.join(d, "game_netpunch_lobby_proc.log"))
    slice_log = read_lines(os.path.join(d, "tpf2_slice.log"))
    about = read_lines(os.path.join(d, "about.txt"))
    version = read_lines(os.path.join(d, "game_tpf2mp_version.txt"))

    print("=" * 100)
    name = os.path.basename(d.rstrip("/\\"))
    print(name)
    for ln in about[:1]:
        print(f"  {ln}")
    print(f"  mod version: {version[0] if version else '?'}")
    ls = [ln for ln in stdout if ln.startswith("[ls-") and not ln.startswith("[ls-boot]")]
    if not ls:
        print(f"  game_stdout.txt: {len(stdout)} lines, no lockstep lines -- this run never had a session world. Skip it.")
        return
    letters = [m.group(1) for m in (re.match(r"\[ls-([a-z]{1,2})\]", ln) for ln in ls) if m]
    me = max(set(letters), key=letters.count) if letters else "?"
    boot = first(stdout, re.compile(r"BOOT: game script live at"))
    print(f"  this game is player '{me}', {len(ls)} lockstep lines; "
          f"world loaded at {boot[0][1].split('at ')[-1].split(' ')[0] if boot else '?'} (local time)")

    def cnt(pattern):
        rx = re.compile(pattern)
        return sum(1 for ln in stdout if rx.search(ln))
    counts = {
        "SYNC": cnt(r" SYNC t="), "DESYNC": cnt(r"!! DESYNC"),
        "vehicle drift": cnt(r"DESYNC \(vehicle drift"), "town": cnt(r"DESYNC \(town"),
        "hash": cnt(r"!! DESYNC t="), "LAG": cnt(r"~~ LAG"), "LATE": cnt(r"!! LATE"),
        "GAVE UP": cnt(r"GAVE UP"), "HOLD": cnt(r"HOLD: .*holding"),
    }
    print("  counts: " + ", ".join(f"{k}={v}" for k, v in counts.items()))

    show("how players joined (lobby; only the host's lobby log has this)",
         first(lobby, re.compile(r"^\[host\] (JOIN|live join|frozen join|start)"), 20))
    show("save loaded by joiners (host's game log)", first(stdout, re.compile(r"HIST: \w+ loaded a save"), 10))
    show("first company-wallet gap", first(stdout, re.compile(r"\$\$ COMPANY WALLETS .*: co\d"), 2))
    show("first money/people gap (co-op lanes)", first(stdout, re.compile(r"\$\$ (MONEY|LOAN|PEOPLE)"), 2))
    show("first vehicle-position drift", first(stdout, re.compile(r"VPOS t=\d+ vs \w+ @.*(mean=0\.(0[1-9]|[1-9])|mean=[1-9])"), 2))
    show("first drifting vehicles (names the line)", first(stdout, re.compile(r"VPOS t=\d+ vs \w+: drift #1"), 3))
    show("first DESYNC of each kind", (
        first(stdout, re.compile(r"!! DESYNC \(vehicle drift")) +
        first(stdout, re.compile(r"!! DESYNC \(town")) +
        first(stdout, re.compile(r"!! DESYNC t="))))
    lag = first(stdout, re.compile(r"~~ LAG t=|!! DESYNC t="))
    if lag:
        i = lag[0][0] - 1
        block = [(j + 1, stdout[j]) for j in range(max(0, i - 3), min(len(stdout), i + 12))
                 if re.search(r"\$\$|LAG|DESYNC|^\[ls-\w+\]\s+(mine|peer|->)", stdout[j])]
        show("first hash mismatch with lanes", block)
        last_sync = [(no, ln) for no, ln in first(stdout, re.compile(r" SYNC t="), 10 ** 9) if no < lag[0][0]]
        show("last SYNC before it (inspect EXEC lines between the two)", last_sync[-1:])
    show("network: LATE / GAVE UP (first 5)", first(stdout, re.compile(r"!! LATE|GAVE UP"), 5))
    show("inject lines the mod could not parse", first(stdout, re.compile(r"inject: unparsed line"), 10))
    show("native order patch (slice log)", first(slice_log, re.compile(r"\[hotjoinorder\] installed|hotjoinorder.*(off|refused=[1-9]|faults=[1-9])"), 5))


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    for arg in argv[1:]:
        if arg.lower().endswith(".zip"):
            tmp = tempfile.mkdtemp(prefix="desync_triage_")
            with zipfile.ZipFile(arg) as z:
                for m in z.namelist():
                    target = os.path.realpath(os.path.join(tmp, m))
                    if not target.startswith(os.path.realpath(tmp) + os.sep):
                        raise SystemExit(f"refusing zip entry outside the folder: {m}")
                z.extractall(tmp)
            roots = sorted({os.path.dirname(os.path.join(dp, f)) for dp, _, fs in os.walk(tmp)
                            for f in fs if f == "game_stdout.txt"})
        else:
            roots = [arg]
        for r in roots:
            triage_folder(r)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
