#!/usr/bin/env python3
"""A joiner started with --local-port 0 must advertise the port the socket bound.

The panel always passes --local-port 0. The OS then picks an ephemeral port.
observe() used to be told 0, so the LAN candidate was "ip:0" and another player
on the same network had nothing real to dial.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "netpunch"))

import lobby                                          # noqa: E402
import observe                                        # noqa: E402
from connect import encode_profile                    # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra else ""))
    if not cond:
        fails.append(name)


seen = {}


def fake_observe(local_port, sock=None, do_upnp=True, keep_upnp=False):
    seen["asked"] = local_port
    seen["bound"] = sock.getsockname()[1] if sock is not None else None
    return {
        "candidates": {
            "lan_v4": f"192.168.1.20:{local_port}", "public_v4": None, "v6": None,
            "vpn_v4": None, "vpn2_v4": None,
        },
        "flags": {"open": False, "symmetric": False, "cgnat": False, "v6": False},
        "stun": {"answers": [], "log": [], "elapsed_ms": 0, "timed_out": True},
        "upnp": {}, "local_port": local_port,
    }


class _Tunnel:
    available = False
    id = None

    def hello(self, *_a):
        pass

    def close(self):
        pass


observe.observe = fake_observe
lobby._steam_tunnel = lambda _args: _Tunnel()
lobby.race = lambda *a, **k: seen.update(race_port=a[3]) or None

code = encode_profile(
    {"candidates": {"lan_v4": "127.0.0.1:9", "public_v4": "127.0.0.1:9", "v6": None,
                    "vpn_v4": None, "vpn2_v4": None},
     "flags": {"open": True, "symmetric": False, "cgnat": False, "v6": False}})


class Args:
    code = code
    password = ""
    name = "joiner"
    local_port = 0
    timeout = 1
    io_dir = tempfile.mkdtemp(prefix="lanport_")
    no_mesh = False
    forward_log = None
    rendezvous = "off"
    publish = ""


lobby.cmd_join(Args())
check("observe is told the socket's bound port, not --local-port 0",
      seen.get("asked") == seen.get("bound") and seen.get("bound") not in (None, 0), str(seen))
check("the dial uses that same port", seen.get("race_port") == seen.get("bound"), str(seen))

print("PASS" if not fails else f"FAIL: {fails}")
sys.exit(1 if fails else 0)
