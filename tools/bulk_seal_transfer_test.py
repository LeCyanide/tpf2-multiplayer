"""End-to-end save transfer with a separate Sealer per peer.

BULK_PLAIN stays on in the shipped lobby: save and mod chunks go out as
plaintext TYPE_DATA, and the TCP side channel streams raw file bytes. This
does not change either default. It runs the real host and client loops three
times over loopback UDP (TCP bulk off, so every chunk passes _pack_data):

  plain   BULK_PLAIN, the default
  sign    BULK_SIGN (TYPE_ADATA): authenticated, not encrypted
  seal    neither flag: ChaCha20-Poly1305 on every chunk

Each process-side participant gets its own Sealer for one shared session key.
One shared Sealer makes every in-process member share a salt and a replay
window, which drops the join before a chunk is sent.

    python tools/bulk_seal_transfer_test.py
"""
import hashlib
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "netpunch"))
import lobby
from seal import Sealer

# 4 MiB: several hundred local chunks, enough for a rate, small enough to
# repeat three times inside the suite's timeout.
SIZE = 4 * 1024 * 1024
MODES = ("plain", "sign", "seal")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _apply_mode(mode):
    lobby.BULK_TCP[0] = False
    lobby.BULK_PLAIN = mode == "plain"
    lobby.BULK_SIGN = mode == "sign"


def _restore():
    lobby.BULK_TCP[0] = True
    lobby.BULK_PLAIN = True
    lobby.BULK_SIGN = False
    lobby.SEAL[0] = None
    lobby.GATE[0] = None


def _pack_rate(key, mode, payload, repeats):
    """Bytes of payload per second through _pack_data(bulk=True), no sockets."""
    _apply_mode(mode)
    lobby.SEAL[0] = Sealer(key)
    start = time.perf_counter()
    for _ in range(repeats):
        lobby._pack_data(payload, bulk=True)
    return (len(payload) * repeats) / (time.perf_counter() - start)


def _transfer(mode, key, blob_path):
    """One host and one joiner, each with its own Sealer. Returns (ok, seconds, mebibytes/s)."""
    _apply_mode(mode)
    host_seal, client_seal = Sealer(key), Sealer(key)
    lobby.SEAL[0] = host_seal
    root = Path(tempfile.mkdtemp(prefix="bulkseal_"))
    ios = {name: lobby.LobbyIO(str(root / name)) for name in ("host", "joiner")}
    stop = threading.Event()
    sock = lobby.open_socket(0, socket.AF_INET)
    host = threading.Thread(target=lobby.run_host, args=(sock, "host", ios["host"]),
                            kwargs=dict(stop=stop, log=lambda _m: None), daemon=True)
    host.start()
    conn = lobby._dial_loopback(0, sock.getsockname()[1], 5)
    if conn is None:
        stop.set()
        host.join(5)
        sock.close()
        return False, 0.0, 0.0
    # The client's punch socket seals and opens with ITS sealer. The host's
    # loop keeps using SEAL[0]. Same key, different salt, different window.
    conn.cipher = client_seal
    client = threading.Thread(target=lobby.run_client, args=(conn, "joiner", ios["joiner"]),
                              kwargs=dict(stop=stop, log=lambda _m: None), daemon=True)
    client.start()

    def joined():
        roster = lobby._latest_roster(ios["host"].out_path) or {}
        return len(roster.get("players", [])) == 2

    ok = lobby._wait_until(joined, timeout=15)
    start = time.perf_counter()
    if ok:
        with open(ios["host"].in_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"cmd": "start", "save": blob_path}) + "\n")
        ok = lobby._wait_until(
            lambda: any(e.get("type") == "save_ready" for e in lobby._read_events(ios["joiner"].out_path)),
            timeout=60)
    seconds = time.perf_counter() - start
    received = ios["joiner"].dir + os.sep + "incoming_save.sav"
    if ok and (not os.path.isfile(received) or _sha(received) != _sha(blob_path)):
        ok = False
    stop.set()
    client.join(10)
    host.join(10)
    try:
        conn.close()
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass
    rate = (SIZE / (1024 * 1024)) / seconds if ok and seconds else 0.0
    return ok, seconds, rate


def main():
    key = os.urandom(32)
    payload = b"N" * lobby.CHUNK_LOCAL
    pack = {}
    try:
        for mode in MODES:
            pack[mode] = _pack_rate(key, mode, payload, 400)
        with tempfile.TemporaryDirectory() as temporary:
            save = os.path.join(temporary, "world.sav")
            blob = os.urandom(SIZE)
            with open(save, "wb") as fh:
                fh.write(blob)
            with open(save + ".lua", "w", encoding="utf-8") as fh:
                fh.write('{["lockstep.lua"] = {}}\n')
            results = {}
            for mode in MODES:
                ok, seconds, rate = _transfer(mode, key, save)
                results[mode] = (ok, seconds, rate)
                print(f"{mode:5}  transfer {'OK' if ok else 'FAIL'}  {seconds:.2f}s  {rate:.1f} MiB/s")
            for mode in MODES:
                print(f"{mode:5}  _pack_data bulk  {pack[mode] / (1024 * 1024):.1f} MiB/s")
    finally:
        _restore()

    plain_pack, seal_pack = pack["plain"], pack["seal"]
    print(f"pack: sealed chunks are {plain_pack / seal_pack:.2f}x the plain pack cost" if seal_pack else "pack: seal rate was 0")
    if not all(results[m][0] for m in MODES):
        print("FAILED: a transfer did not deliver the save unchanged")
        return 1
    # The defaults this process hands back, and the ones the module ships with.
    if lobby.BULK_PLAIN is not True or lobby.BULK_SIGN is not False or lobby.BULK_TCP[0] is not True:
        print("FAILED: defaults were not restored")
        return 1
    print("PASS: plain, signed and sealed chunk transfers match the file; defaults unchanged")
    print("To encrypt save and mod chunks by default, without a wire-format change:")
    print("  * set BULK_PLAIN False. BULK_SIGN True keeps TYPE_ADATA (tag, no keystream);")
    print("    both False sends TYPE_EDATA. Receivers already open and unsign those.")
    print("  * each OS process already has its own Sealer. An in-process pair must not share one.")
    print("  * bulk_tcp.stream_send still writes the raw file after the hello. A sealed")
    print("    session that leaves BULK_TCP on never puts those bytes through _pack_data,")
    print("    so the TCP path would stay plaintext unless it grew its own records or")
    print("    TCP were left off for sealed sessions.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
