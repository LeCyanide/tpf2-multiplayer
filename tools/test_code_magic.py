#!/usr/bin/env python3
"""An unlocked code never starts with a lock marker byte (0xFE / 0xFF).

A host with every candidate, CGNAT and a 6to4 address made flag byte 0xFE
(0xFF when also open), and the code then read as locked.

    python tools/test_code_magic.py
"""
import itertools, os, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "netpunch"))
import connect

cand = {"lan_v4": "192.168.1.2:1000", "public_v4": "93.184.216.34:2000",
        "v6": "[2002:5db8:d822::1]:3000"}
for is_open, sym, cgnat, secret in itertools.product((False, True), (False, True), (False, True),
                                                     (None, os.urandom(12))):
    flags = {"open": is_open, "symmetric": sym, "cgnat": cgnat, "v6": True}
    got = connect.decode_code(connect.encode_profile({"flags": flags, "candidates": cand}, secret=secret))
    assert got["candidates"]["v6"] == cand["v6"], (flags, got["candidates"]["v6"])
    assert all(got["flags"][k] == flags[k] for k in ("open", "symmetric", "cgnat")), (flags, got["flags"])
print("PASS")
