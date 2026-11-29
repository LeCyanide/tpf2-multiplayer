#!/usr/bin/env python3
"""The frozen Linux lobby has to start on glibc 2.31 (Steam's soldier).

cryptography 50.0.2 publishes a manylinux_2_34 wheel. On a newer build machine
pip selects that wheel, and PyInstaller then bundles the machine's libgcc_s,
which needs glibc 2.35. build_netpunch.sh must install the manylinux2014 wheel
of the same version (glibc 2.17), and the spec must not ship libgcc_s.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sh = (ROOT / "tools/linux/build_netpunch.sh").read_text(encoding="utf-8")
spec = (ROOT / "netpunch/netpunch-linux.spec").read_text(encoding="utf-8")

WHEEL = "cryptography-50.0.2-cp311-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
SHA = "630ebfea3bf689d075f82316324ff7433dc447fe6bc1bfc76524b74b4a9567d2"

fails = []
if WHEEL not in sh or SHA not in sh:
    fails.append("build_netpunch.sh does not pin the manylinux2014 cryptography wheel")
if "libgcc_s" not in spec:
    fails.append("netpunch-linux.spec does not keep the build machine's libgcc_s out of the bundle")

if fails:
    print("FAIL")
    for f in fails:
        print(" ", f)
    sys.exit(1)
print("PASS: frozen lobby pins cryptography's glibc 2.17 wheel and does not bundle libgcc_s")
