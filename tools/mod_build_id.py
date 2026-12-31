#!/usr/bin/env python3
"""The build= of a DIAG HDR line, for the working tree or a git commit: which code
was a player's game running? (mp/diag.lua, CM.diagBuildId)

    python tools/mod_build_id.py            the working tree
    python tools/mod_build_id.py REV ...    those commits, tags or branches
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RES = "mod/mp_lockstep_1/res"
MAIN, MP = f"{RES}/config/game_script/lockstep.lua", f"{RES}/scripts/mp/"


def build_id(texts):
    """hash.lua hashList(texts, "|"), line ends as LF"""
    h1, h2 = 2166136261 % 2147483647, 2166136261 % 2147483629
    for b in b"|".join(t.replace(b"\r", b"") for t in texts):
        h1 = (h1 * 48271 + b) % 2147483647
        h2 = (h2 * 40692 + b) % 2147483629
    return "%010d-%010d" % (h1, h2)


def of_tree(root=REPO):
    return build_id([(root / MAIN).read_bytes()] + [p.read_bytes() for p in sorted((root / MP).glob("*.lua"))])


def of_rev(rev):
    def git(*a):
        return subprocess.run(["git", "-C", str(REPO), *a], check=True, capture_output=True).stdout
    names = sorted(n for n in git("ls-tree", "--name-only", rev, MP).decode().split() if n.endswith(".lua"))
    return build_id([git("show", f"{rev}:{n}") for n in [MAIN] + names])


if __name__ == "__main__":
    for r in sys.argv[1:]:
        print(of_rev(r), r)
    if not sys.argv[1:]:
        print(of_tree(), "working tree")
