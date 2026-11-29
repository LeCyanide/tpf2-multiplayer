#!/usr/bin/env python3
"""A relay lobby's leader can toggle the public listing.

The leader's game is a joiner. Its panel writes {"cmd":"publish"} to the local
lobby, which used to ignore every command that was not the host's own. The
joiner now forwards it, and the relay applies it from the leader only.
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "netpunch"))

import lobby                                          # noqa: E402
from punch import Connection, open_socket             # noqa: E402
from seal import Gate, Sealer, derive_key, session_key  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra else ""))
    if not cond:
        fails.append(name)


class Pub:
    def __init__(self):
        self.on = False
        self.sets = []

    def set(self, on):
        self.on = bool(on)
        self.sets.append(self.on)

    def update(self, *_a, **_k):
        pass

    def close(self):
        pass


def wait_until(pred, timeout=8):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


def state(io):
    try:
        with open(io.state_path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


secret, epoch = os.urandom(12), os.urandom(16)
base = derive_key(secret, "")
lobby.SEAL[0] = Sealer(session_key(base, epoch))
lobby.GATE[0] = Gate(base, epoch)
pub = Pub()
stop = threading.Event()
hsock = open_socket(0, socket.AF_INET)
host = ("127.0.0.1", hsock.getsockname()[1])
io_h = lobby.LobbyIO(tempfile.mkdtemp(prefix="relaypub_h_"))
threading.Thread(target=lobby.run_host, args=(hsock, "relay", io_h),
                 kwargs={"code": "C", "stop": stop, "relay_only": True, "publisher": pub,
                         "lobby_name": "L"},
                 daemon=True).start()


def joined_client(name, directory):
    io = lobby.LobbyIO(directory)
    conn = Connection(open_socket(0, socket.AF_INET), [host], name=name, log=lambda _m: None)
    if not conn.wait(5):
        return None, io
    got, why = lobby._join_handshake(conn, base, 5)
    if got != epoch:
        check(f"{name} handshake", False, why)
        return None, io
    conn.cipher = Sealer(session_key(base, got))
    threading.Thread(target=lobby.run_client, args=(conn, name, io),
                     kwargs={"stop": stop}, daemon=True).start()
    return conn, io


_leader, io_l = joined_client("leader", tempfile.mkdtemp(prefix="relaypub_l_"))
check("the leader joined", wait_until(lambda: state(io_l).get("state") == "connected" and state(io_l).get("host") == "leader"),
      str(state(io_l)))

with open(io_l.in_path, "a", encoding="utf-8") as f:
    f.write(json.dumps({"cmd": "publish", "on": True}) + "\n")
check("the leader's PUBLIC command lists the relay", wait_until(lambda: pub.on is True), str(pub.sets))

with open(io_l.in_path, "a", encoding="utf-8") as f:
    f.write(json.dumps({"cmd": "publish", "on": False}) + "\n")
check("the leader can turn the listing back off", wait_until(lambda: pub.on is False and pub.sets[-2:] == [True, False]),
      str(pub.sets))

_other, io_o = joined_client("other", tempfile.mkdtemp(prefix="relaypub_o_"))
check("a second joiner joined", wait_until(lambda: state(io_o).get("you") == "other"), str(state(io_o)))
with open(io_o.in_path, "a", encoding="utf-8") as f:
    f.write(json.dumps({"cmd": "publish", "on": True}) + "\n")
time.sleep(0.6)
check("a joiner who is not the leader does not toggle the listing", pub.on is False, str(pub.sets))
if _other is not None:
    _other.send(json.dumps({"t": "publish", "on": True}).encode())
    time.sleep(0.6)
    check("the relay ignores a publish message from anyone but the leader", pub.on is False, str(pub.sets))

stop.set()
print("PASS" if not fails else f"FAIL: {fails}")
sys.exit(1 if fails else 0)
