#!/usr/bin/env python3
"""
seal.py -- encrypt + authenticate every NP1 DATA frame, and admit joiners.

Standard algorithms from the `cryptography` library, nothing home-made:
ChaCha20-Poly1305 (RFC 8439), HKDF-SHA256 (RFC 5869), scrypt (RFC 7914).

The lobby CODE carries a random 12-byte session secret (connect.py). With the
OPTIONAL lobby password it makes the BASE key (derive_key). The base key seals
only the join handshake and the rendezvous knock. Each host run also draws a
random 16-byte epoch; game traffic uses session_key(base, epoch), so frames
captured from an earlier run of the same code (a dedicated server keeps its
secret) open nowhere.

    handshake  joiner -> host   NP1 'P'  seal_base("TPH1" || nonce16)
               host -> joiner   NP1 'E'  seal_base("TPE1" || nonce16 || epoch16)

The handshake is the only place a password guess can be tested, so Gate limits
how often it answers.

    E-frame payload = sender salt(16, random per process) || counter(4) || ciphertext+tag
    sender key      = HKDF(key, salt=sender salt); 96-bit nonce = 0(8) || counter

A key per sender salt means two members can never share a key+nonce. Per-sender
replay window. Still true: every member holds the same session key, so a member
can impersonate another, and there is no forward secrecy.
"""

from __future__ import annotations

import os
import struct
import threading
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

SECRET_LEN = 12
SALT_LEN = 16
NONCE_LEN = SALT_LEN + 4        # sender salt || counter, as it travels
TAG_LEN = 16
EPOCH_LEN = 16
WINDOW = 1024   # frames per sender salt (64 until 2026-09-22: see Sealer.sign)
SCRYPT_N = 2 ** 17              # OWASP's scrypt minimum: N=2^17, r=8, p=1 (128 MB)

# sign()/unsign() authenticate the body as AEAD associated data under this prefix
SIGN_DOMAIN = b"sign"

HELLO_MAGIC = b"TPH1"
EPOCH_MAGIC = b"TPE1"


def hkdf(key: bytes, info: bytes, salt: bytes | None = None) -> bytes:
    return HKDF(algorithm=SHA256(), length=32, salt=salt, info=info).derive(key)


def scrypt(password: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=SCRYPT_N, r=8, p=1).derive(password.encode("utf-8"))


def derive_key(secret: bytes, password: str = "") -> bytes:
    """The BASE key of a code (and password)."""
    ikm = bytes(secret)
    if password:
        ikm += scrypt(password, b"tpf2mp-pw-v2|" + bytes(secret))
    return hkdf(ikm, b"tpf2mp-seal-v2")


def session_key(base: bytes, epoch: bytes) -> bytes:
    """The key game traffic is sealed with during one run of the host."""
    return hkdf(base, b"tpf2mp-session-v2", salt=bytes(epoch))


class Sealer:
    """One per process; shared by every socket owner (thread-safe counter)."""

    def __init__(self, key: bytes):
        self._key = bytes(key)
        self.salt = os.urandom(SALT_LEN)
        self.ctr = 0
        self.bulk_salt = os.urandom(SALT_LEN)   # sign()'s own nonce space: its own replay window at the receiver
        self.bulk_ctr = 0
        self._lock = threading.Lock()
        self._aeads = {}            # sender salt -> cipher; a stranger's salt is kept only once it verified
        self._windows = {}          # sender salt -> [highest, bitmap]
        self.rejected = 0
        self.too_old = 0            # of those: outside the replay window (logged by the lobby)

    def _aead(self, salt: bytes):
        return self._aeads.get(salt) or ChaCha20Poly1305(hkdf(self._key, b"tpf2mp-sender-v2", salt=salt))

    @staticmethod
    def _iv(nonce: bytes) -> bytes:
        return bytes(8) + nonce[SALT_LEN:]

    def seal(self, plain: bytes) -> bytes:
        with self._lock:
            self.ctr += 1
            if self.ctr > 0xFFFFFFFF:
                # never wrap the counter under one salt: that repeats a nonce. A new
                # salt is a new key, and a new replay window at the receiver.
                self.salt = os.urandom(SALT_LEN)
                self.ctr = 1
            nonce = self.salt + struct.pack("!I", self.ctr)
        salt = nonce[:SALT_LEN]
        aead = self._aeads[salt] = self._aead(salt)
        return nonce + aead.encrypt(self._iv(nonce), plain, None)

    # -- authenticate-only (no encryption) ---------------------------------- #
    # For BULK SAVE CHUNKS only. Same nonce, same replay window, same tag --
    # the only thing dropped is the keystream XOR.
    #
    # WHY: the keystream is one SHA-256 per 32 bytes of payload, which measures
    # 60 MB/s, against 614 MB/s for the HMAC that protects it. Sealing a 642 MB
    # save for two peers is ~25 s of pure CPU; signing it is ~2 s. On a save
    # transfer that is the difference between minutes and seconds.
    #
    # WHAT THIS COSTS: confidentiality of the save file, and nothing else.
    # Authenticity and integrity are unchanged (same HMAC over nonce||payload),
    # replay is still rejected by the same window, and every file additionally
    # carries a SHA-256 that the receiver verifies before writing. An observer
    # on the wire could read the map you are playing. Control messages (join,
    # chat, roster, start) keep full encryption.
    #
    # Enabled per-frame by the caller, never globally: see TYPE_ADATA in
    # punch.py and _pack_data(bulk=True) in lobby.py.
    #
    # ITS OWN NONCE SPACE (2026-09-22). Bulk chunks used the control frames'
    # counter, so both shared one replay window at the receiver. Over Steam a
    # 32 KB chunk goes reliable and waits in Steam's queue behind megabytes of
    # others, while later pings, rosters and game frames (small, unreliable)
    # overtake it: once 64 newer frames were accepted, the chunk arrived "too
    # old" and was dropped without a word, and so was every re-send of it (each
    # queued the same way) -- chunk 0 never landed (0.6.1.22, base 0/4199).
    # A separate salt gives chunks a separate window (the receiver keys windows
    # on the salt), and WINDOW is wider for the reorder the rest may see.
    def sign(self, plain: bytes) -> bytes:
        with self._lock:
            self.bulk_ctr += 1
            if self.bulk_ctr > 0xFFFFFFFF:
                self.bulk_salt = os.urandom(SALT_LEN)
                self.bulk_ctr = 1
            nonce = self.bulk_salt + struct.pack("!I", self.bulk_ctr)
        salt = nonce[:SALT_LEN]
        aead = self._aeads[salt] = self._aead(salt)
        return nonce + plain + aead.encrypt(self._iv(nonce), b"", SIGN_DOMAIN + plain)

    def unsign(self, data: bytes):
        """-> plaintext, or None (bad tag / replay / malformed)."""
        if len(data) < NONCE_LEN + TAG_LEN:
            self.rejected += 1
            return None
        nonce, body, tag = data[:NONCE_LEN], data[NONCE_LEN:-TAG_LEN], data[-TAG_LEN:]
        if self._verify(nonce, tag, SIGN_DOMAIN + body) is None or not self._accept_nonce(nonce):
            return None
        return body

    def _verify(self, nonce: bytes, ct: bytes, aad):
        salt = nonce[:SALT_LEN]
        aead = self._aead(salt)
        try:
            plain = aead.decrypt(self._iv(nonce), ct, aad)
        except InvalidTag:
            self.rejected += 1
            return None
        self._aeads[salt] = aead
        return plain

    # Replay window, shared by open() and unsign() so a frame of either kind
    # can only be accepted once per (sender salt, counter).
    def _accept_nonce(self, nonce: bytes) -> bool:
        salt, ctr = nonce[:SALT_LEN], struct.unpack("!I", nonce[SALT_LEN:])[0]
        with self._lock:
            w = self._windows.get(salt)
            if w is None:
                self._windows[salt] = [ctr, 1]
                return True
            high, bits = w
            if ctr > high:
                shift = ctr - high
                # a jump past the window keeps no old bits; shifting first built
                # an integer of up to 2^32 bits (~512 MB) before the mask
                w[0], w[1] = ctr, 1 if shift >= WINDOW else ((bits << shift) | 1) & ((1 << WINDOW) - 1)
                return True
            back = high - ctr
            if back >= WINDOW or (bits >> back) & 1:
                self.rejected += 1
                if back >= WINDOW:
                    self.too_old += 1
                return False                     # replayed or too old
            w[1] = bits | (1 << back)
            return True

    def open(self, data: bytes):
        """-> plaintext, or None (bad tag / replay / malformed)."""
        if len(data) < NONCE_LEN + TAG_LEN:
            self.rejected += 1
            return None
        nonce = data[:NONCE_LEN]
        plain = self._verify(nonce, data[NONCE_LEN:], None)
        if plain is None or not self._accept_nonce(nonce):
            return None
        return plain


# --------------------------------------------------------------------------- #
# The join handshake
# --------------------------------------------------------------------------- #
class GuessLimit:
    """Token buckets for FAILED handshakes: one per source, one for everybody."""
    PER_SOURCE = (5.0, 1 / 10.0)    # burst, refill per second
    EVERYONE = (20.0, 1.0)          # so new ports or addresses buy nothing

    def __init__(self):
        self._buckets = {}          # source -> [tokens, last]; None = everyone

    def _bucket(self, key, now):
        burst, rate = self.EVERYONE if key is None else self.PER_SOURCE
        b = self._buckets.setdefault(key, [burst, now])
        b[0] = min(burst, b[0] + (now - b[1]) * rate)
        b[1] = now
        return b

    def allow(self, source, now):
        return self._bucket(None, now)[0] >= 1 and self._bucket(source, now)[0] >= 1

    def failed(self, source, now):
        self._bucket(None, now)[0] -= 1
        self._bucket(source, now)[0] -= 1


class Gate:
    """HOST: answers join handshakes for one run."""

    def __init__(self, base: bytes, epoch: bytes):
        self.sealer = Sealer(base)
        self.epoch = epoch
        self.limit = GuessLimit()
        self._answered = {}             # (source, payload) -> (reply, verdict)

    def answer(self, payload: bytes, source, now=None):
        """-> (reply or None, "ok" | "wrong" | "limited")."""
        now = time.monotonic() if now is None else now
        # A resent frame tests nothing new: same answer, no charge, no replay refusal.
        seen = self._answered.get((source, payload))
        if seen:
            return seen
        if not self.limit.allow(source, now):
            return None, "limited"          # not even checked: no answer to learn from
        plain = self.sealer.open(payload)
        if plain is None or len(plain) != 4 + 16 or not plain.startswith(HELLO_MAGIC):
            self.limit.failed(source, now)
            result = None, "wrong"
        else:
            result = self.sealer.seal(EPOCH_MAGIC + plain[4:] + self.epoch), "ok"
        if len(self._answered) >= 256:
            del self._answered[next(iter(self._answered))]      # oldest
        self._answered[(source, payload)] = result
        return result


def hello(nonce: bytes) -> bytes:
    """JOINER: the plaintext to seal with the base key."""
    return HELLO_MAGIC + nonce


def epoch_from(plain: bytes, nonce: bytes):
    """JOINER: the epoch from an opened reply to OUR nonce, or None."""
    if len(plain) == 4 + 16 + EPOCH_LEN and plain[:20] == EPOCH_MAGIC + nonce:
        return plain[20:]
    return None


def selftest():
    k = derive_key(os.urandom(SECRET_LEN), "pw")
    a, b = Sealer(k), Sealer(k)
    ok = True
    for size in (0, 1, 31, 32, 33, 1200, 4000):
        m = os.urandom(size)
        s = a.seal(m)
        if b.open(s) != m:
            ok = False; print(f"[seal] FAIL roundtrip size={size}")
    # tamper, replay, wrong key
    s = a.seal(b"hello")
    if b.open(s) != b"hello": ok = False
    if b.open(s) is not None: ok = False; print("[seal] FAIL replay accepted")
    t = bytearray(s); t[NONCE_LEN] ^= 1
    if b.open(bytes(t)) is not None: ok = False; print("[seal] FAIL tamper accepted")
    c = Sealer(derive_key(os.urandom(SECRET_LEN), "pw"))
    if c.open(a.seal(b"x")) is not None: ok = False; print("[seal] FAIL wrong key accepted")
    # reorder within the window is fine
    frames = [a.seal(bytes([i])) for i in range(10)]
    for f in reversed(frames):
        if b.open(f) is None: ok = False; print("[seal] FAIL reorder rejected")
    # sign/unsign: same guarantees minus confidentiality
    s2 = Sealer(k); v2 = Sealer(k)
    m = os.urandom(1200)
    sg = s2.sign(m)
    if m not in sg: ok = False; print("[seal] FAIL sign is supposed to be plaintext")
    if v2.unsign(sg) != m: ok = False; print("[seal] FAIL sign roundtrip")
    if v2.unsign(sg) is not None: ok = False; print("[seal] FAIL sign replay accepted")
    t2 = bytearray(s2.sign(m)); t2[NONCE_LEN] ^= 1
    if v2.unsign(bytes(t2)) is not None: ok = False; print("[seal] FAIL sign tamper accepted")
    if Sealer(derive_key(os.urandom(SECRET_LEN), "")).unsign(s2.sign(m)) is not None:
        ok = False; print("[seal] FAIL sign wrong key accepted")
    # a signed frame must NOT open as sealed, and vice versa
    if v2.open(s2.sign(m)) is not None: ok = False; print("[seal] FAIL signed frame verified as sealed")
    if Sealer(k).unsign(Sealer(k).seal(m)) is not None:
        ok = False; print("[seal] FAIL sealed frame verified as signed")
    # the 2^32 counter wrap must roll the salt: same salt + repeated counter is
    # a repeated keystream, which is the one way this construction breaks
    w = Sealer(k)
    w.ctr = 0xFFFFFFFF
    salt0 = w.salt
    wrapped = w.seal(b"wrap")
    if w.salt == salt0 or w.ctr != 1:
        ok = False; print("[seal] FAIL counter wrap did not re-salt")
    if Sealer(k).open(wrapped) != b"wrap":
        ok = False; print("[seal] FAIL frame after wrap does not open")
    # A CHUNK OVERTAKEN BY CONTROL FRAMES (0.6.1.22 over Steam): signed first,
    # delivered after 2,000 frames sealed later -- it must still be taken, once
    snd, rcv = Sealer(k), Sealer(k)
    late = snd.sign(b"chunk 0")
    for i in range(2000):
        if rcv.open(snd.seal(b"ping %d" % i)) is None:
            ok = False; print("[seal] FAIL control frame rejected"); break
    if rcv.unsign(late) != b"chunk 0":
        ok = False; print("[seal] FAIL a chunk overtaken by later control frames was rejected")
    if rcv.unsign(late) is not None:
        ok = False; print("[seal] FAIL the overtaken chunk was accepted twice")
    # chunks reordered among themselves within WINDOW: all taken; far older: refused
    chunks = [snd.sign(bytes([i % 256])) for i in range(WINDOW + 5)]
    if any(rcv.unsign(f) is None for f in chunks[5:][::-1]):
        ok = False; print("[seal] FAIL chunk reorder within the window rejected")
    if rcv.unsign(chunks[0]) is not None:
        ok = False; print("[seal] FAIL a chunk older than the window was accepted")
    # the handshake: only the right base key gets the epoch, and only for its nonce
    base, epoch, nonce = derive_key(b"s" * SECRET_LEN, "pw"), os.urandom(EPOCH_LEN), os.urandom(16)
    gate, joiner = Gate(base, epoch), Sealer(base)
    reply, verdict = gate.answer(joiner.seal(hello(nonce)), "a", now=0.0)
    if verdict != "ok" or epoch_from(joiner.open(reply), nonce) != epoch:
        ok = False; print("[seal] FAIL handshake")
    if epoch_from(Sealer(base).open(reply), os.urandom(16)) is not None:
        ok = False; print("[seal] FAIL an old reply answered a new nonce")
    wrong = Sealer(derive_key(b"s" * SECRET_LEN, "no"))
    resent = joiner.seal(hello(nonce))
    if gate.answer(resent, "r", now=1.0) != gate.answer(resent, "r", now=1.5):
        ok = False; print("[seal] FAIL a resent hello lost its reply")
    typo = wrong.seal(hello(nonce))
    if [gate.answer(typo, "t", now=1.0)[1] for _ in range(8)] != ["wrong"] * 8:
        ok = False; print("[seal] FAIL one resent guess was charged more than once")
    verdicts = [gate.answer(wrong.seal(hello(nonce)), "a", now=1.0)[1] for _ in range(8)]
    if verdicts != ["wrong"] * 5 + ["limited"] * 3:
        ok = False; print(f"[seal] FAIL per-source guess limit: {verdicts}")
    if gate.answer(joiner.seal(hello(nonce)), "a", now=1.0)[1] != "limited":
        ok = False; print("[seal] FAIL a limited source was still checked")
    many = [gate.answer(wrong.seal(hello(nonce)), i, now=1.0)[1] for i in range(40)]
    if many.count("wrong") > 20:
        ok = False; print("[seal] FAIL changing source escapes the limit")
    if gate.answer(joiner.seal(hello(nonce)), "b", now=60.0)[1] != "ok":
        ok = False; print("[seal] FAIL the limit never refills")
    # frames from one run of the host do not open in the next
    old = Sealer(session_key(base, epoch)).seal(b"start")
    if Sealer(session_key(base, os.urandom(EPOCH_LEN))).open(old) is not None:
        ok = False; print("[seal] FAIL a frame from another run was accepted")
    t0 = time.time(); n = 0
    while time.time() - t0 < 0.5:
        b.open(a.seal(b"x" * 1200)); n += 1
    print(f"[seal] {'PASS' if ok else 'FAIL'}: roundtrip/tamper/replay/reorder; "
          f"~{n * 1200 * 2 / 0.5 / 1e6:.0f} MB/s seal+open")
    return ok


if __name__ == "__main__":
    import sys
    sys.exit(0 if selftest() else 1)
