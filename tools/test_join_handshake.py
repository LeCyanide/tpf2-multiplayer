"""A real host loop and the joiner's handshake over loopback (netpunch/seal.py).

1. the right code and password get the run's epoch, and a sealed join is welcomed;
2. a wrong password is told so, and after a few tries is not answered at all;
3. a frame sealed with the base key alone is not a session frame.
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "netpunch"))
import lobby                                                     # noqa: E402
from punch import TYPE_EDATA, Connection, _pack, _unpack, open_socket   # noqa: E402
from seal import Gate, Sealer, derive_key, session_key           # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra else ""))
    if not cond:
        fails.append(name)


secret, epoch = os.urandom(12), os.urandom(16)
base = derive_key(secret, "right")
lobby.SEAL[0], lobby.GATE[0] = Sealer(session_key(base, epoch)), Gate(base, epoch)
stop = threading.Event()
hsock = open_socket(0, socket.AF_INET)
host = ("127.0.0.1", hsock.getsockname()[1])
io = lobby.LobbyIO(tempfile.mkdtemp(prefix="handshake_"))
threading.Thread(target=lobby.run_host, args=(hsock, "alice", io), kwargs={"code": "C", "stop": stop},
                 daemon=True).start()


def joiner():
    conn = Connection(open_socket(0, socket.AF_INET), [], name="joiner", log=lambda m: None)
    conn.peer = host
    conn.connected.set()
    return conn


good = joiner()
got, why = lobby._join_handshake(good, base, 5.0)
check("the right password gets this run's epoch", got == epoch, why)

session = Sealer(session_key(base, epoch))
good.cipher = session
good.send(json.dumps({"t": "join", "name": "bob", "version": lobby.LOBBY_VERSION,
                      "release": lobby.RELEASE_VERSION}).encode())
welcomed, end = False, time.time() + 5
while not welcomed and time.time() < end:
    plain = good.recv(timeout=0.5)
    welcomed = bool(plain) and plain.startswith(b'{"t": "welcome"')
check("a join sealed with the session key is welcomed", welcomed)

# a fresh source per test would need a second loopback address; one joiner, many tries
bad = joiner()
wrong = derive_key(secret, "wrong")
got, why = lobby._join_handshake(bad, wrong, 3.0)
check("a wrong password is refused and told why", got is None and why == "wrong password", why)
for _ in range(4):                       # each attempt is one guess: these empty the bucket of 5
    lobby._join_handshake(joiner(), wrong, 0.3)
got, why = lobby._join_handshake(joiner(), base, 1.5)
check("after the failures this source is not answered, even with the right password", got is None and "too many" in why, why)

raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
raw.bind(("127.0.0.1", 0))
raw.settimeout(2.0)
raw.sendto(_pack(TYPE_EDATA, Sealer(base).seal(b'{"t": "join", "name": "eve"}')), host)
try:
    ptype, payload = _unpack(raw.recvfrom(65535)[0])
except socket.timeout:
    ptype, payload = None, b""
check("a join sealed with the base key alone is not a session frame", b"welcome" not in payload and session.open(payload) is None, str(ptype))

stop.set()
print("PASS" if not fails else f"FAIL: {fails}")
sys.exit(1 if fails else 0)
