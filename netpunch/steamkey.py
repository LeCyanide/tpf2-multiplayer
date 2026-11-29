#!/usr/bin/env python3
"""
steamkey.py -- hand a joiner the session secret when the join code is only a Steam ID.

The classic join code CARRIES the 12-byte session secret (connect.py): whoever has
the code derives the frame key, nobody else can read or inject a frame. A Steam ID
is public -- it is on the host's profile page -- so a code that is just the Steam ID
carries no secret, and the secret has to reach the joiner over the connection.

It does, by X25519 (RFC 7748) over the Steam tunnel, before any sealed frame:

  joiner -> host   NP1 'X'  "TPK3" || A(32)
  host   -> joiner NP1 'X'  "TPK4" || B(32) || box

  k   = HKDF-SHA256(X25519 shared, info="tpf2mp-steamkey-v2" || A || B)
  box = ChaCha20-Poly1305(k, nonce=0, secret)     k is used for this one box only

What this protects and what it does not. The Steam tunnel only admits traffic from
a Steam user who opened a session with the host, and Steam authenticates that user,
so the exchange is not open to a man in the middle short of Valve itself. It does
NOT make the lobby private: anyone who knows the host's Steam ID can join, exactly
as anyone who saw a classic code could. A lobby password still layers on top: the
base key is derive_key(secret, password), so a joiner with the secret but the
wrong password fails the join handshake, which limits guesses (seal.Gate).

The host answers only from a Steam tunnel endpoint (steamtunnel.is_tunnel_addr), at
most every ANSWER_EVERY seconds per endpoint, and repeats the same answer for the
same offer so a lost reply costs nothing but a resend.
"""
from __future__ import annotations

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

from seal import SECRET_LEN, TAG_LEN, hkdf

PUB_LEN = 32
OFFER_MAGIC = b"TPK3"
ANSWER_MAGIC = b"TPK4"
ANSWER_EVERY = 0.25          # host: seconds between answers to one endpoint
DOMAIN = b"tpf2mp-steamkey-v2"


def _box_cipher(private, peer_pub, a_pub, b_pub):
    """The cipher both ends get from one exchange; ValueError on a degenerate public value."""
    shared = private.exchange(X25519PublicKey.from_public_bytes(peer_pub))
    return ChaCha20Poly1305(hkdf(shared, DOMAIN + a_pub + b_pub))


class Offer:
    """The joiner's half: make an offer, then read the host's answer for the secret."""

    def __init__(self):
        self._a = X25519PrivateKey.generate()
        self.pub = self._a.public_key().public_bytes_raw()

    def payload(self):
        return OFFER_MAGIC + self.pub

    def secret_from(self, answer):
        """The session secret from the host's answer, or None if it is not a valid
        answer to THIS offer (a stray, a replay of another joiner's, or tampered)."""
        if len(answer) != len(ANSWER_MAGIC) + PUB_LEN + SECRET_LEN + TAG_LEN or not answer.startswith(ANSWER_MAGIC):
            return None
        o = len(ANSWER_MAGIC)
        b_pub, box = answer[o:o + PUB_LEN], answer[o + PUB_LEN:]
        try:
            return _box_cipher(self._a, b_pub, self.pub, b_pub).decrypt(bytes(12), box, None)
        except (ValueError, InvalidTag):
            return None


def answer(offer_payload, secret):
    """The host's half: the answer to one offer, or None if the offer is malformed."""
    if len(secret) != SECRET_LEN:
        raise ValueError("secret must be 12 bytes")
    if len(offer_payload) != len(OFFER_MAGIC) + PUB_LEN or not offer_payload.startswith(OFFER_MAGIC):
        return None
    a_pub = offer_payload[len(OFFER_MAGIC):]
    b = X25519PrivateKey.generate()
    b_pub = b.public_key().public_bytes_raw()
    try:
        cipher = _box_cipher(b, a_pub, a_pub, b_pub)
    except ValueError:
        return None
    return ANSWER_MAGIC + b_pub + cipher.encrypt(bytes(12), secret, None)


def selftest():
    import time
    secret = os.urandom(SECRET_LEN)
    t0 = time.perf_counter()
    o = Offer()
    ans = answer(o.payload(), secret)
    got = o.secret_from(ans)
    ms = (time.perf_counter() - t0) * 1000
    assert got == secret, "round trip"
    assert Offer().secret_from(ans) is None, "an answer is only good for its own offer"
    bad = bytearray(ans); bad[-1] ^= 1
    assert o.secret_from(bytes(bad)) is None, "a tampered answer is refused"
    bad = bytearray(ans); bad[len(ANSWER_MAGIC) + PUB_LEN] ^= 1
    assert o.secret_from(bytes(bad)) is None, "a tampered box is refused"
    assert answer(OFFER_MAGIC + bytes(PUB_LEN), secret) is None, "an all-zero public value is refused"
    assert answer(b"TPK3short", secret) is None, "a short offer is refused"
    assert o.secret_from(b"junk") is None
    print(f"steamkey selftest OK ({ms:.1f} ms for one exchange)")
    return True


if __name__ == "__main__":
    selftest()
