"""Origin letters are a..z then aa..zz, and that pool is finite.

702 = 26 + 26*26. ``_origin_letter`` matches the menu's originName(), whose
``% 26`` makes the 703rd index repeat "aa". The old allocator walked that
sequence until it saw a letter nobody had, so a dedicated relay that had
remembered 702 names never returned from the join and stopped serving.

A letter whose player is still connected is never taken. A letter whose
player has left is reused once nothing unused remains. When every letter is
held by someone in the lobby, the join is rejected with a reason instead of
blocking.

    python tools/origin_letter_test.py
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "netpunch"))

import lobby  # noqa: E402
from punch import TYPE_DATA, _pack, _unpack, open_socket  # noqa: E402


def _names(n, start=0):
    return {f"p{i}": lobby._origin_letter(i) for i in range(start, start + n)}


class Allocator(unittest.TestCase):
    def test_sequence_is_702_distinct_names_then_wraps(self):
        self.assertEqual(lobby.ORIGIN_LETTER_COUNT, 26 + 26 * 26)
        letters = [lobby._origin_letter(i) for i in range(lobby.ORIGIN_LETTER_COUNT)]
        self.assertEqual(letters[0], "a")
        self.assertEqual(letters[25], "z")
        self.assertEqual(letters[26], "aa")
        self.assertEqual(letters[27], "ab")
        self.assertEqual(letters[51], "az")
        self.assertEqual(letters[52], "ba")
        self.assertEqual(letters[-1], "zz")
        self.assertEqual(len(set(letters)), lobby.ORIGIN_LETTER_COUNT)
        for letter in letters:
            self.assertRegex(letter, r"^[a-z]{1,2}$")
        # The menu formula repeats here. An unbounded search never finishes.
        self.assertEqual(lobby._origin_letter(lobby.ORIGIN_LETTER_COUNT), "aa")
        self.assertEqual(lobby._origin_letter(lobby.ORIGIN_LETTER_COUNT), letters[26])

    def test_returning_name_keeps_its_letter(self):
        letters = _names(lobby.ORIGIN_LETTER_COUNT)
        letter, released = lobby._take_origin_letter("p5", letters, live=())
        self.assertEqual(letter, lobby._origin_letter(5))
        self.assertEqual(released, [])
        self.assertEqual(letters["p0"], "a")

    def test_past_the_pool_reuses_the_lowest_letter_of_someone_who_left(self):
        letters = _names(lobby.ORIGIN_LETTER_COUNT)
        started = time.perf_counter()
        letter, released = lobby._take_origin_letter("newbie", letters, live={"p0"})
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 0.5, "allocating past 702 names hung")
        self.assertEqual(letter, "b")
        self.assertEqual(released, ["p1"])
        self.assertEqual(letters["p0"], "a")
        self.assertEqual(letters["newbie"], "b")
        self.assertNotIn("p1", letters)
        self.assertEqual(len(set(letters.values())), len(letters))

    def test_every_connected_player_fails_fast_and_changes_nothing(self):
        letters = _names(lobby.ORIGIN_LETTER_COUNT)
        snapshot = dict(letters)
        box = []

        def run():
            try:
                lobby._take_origin_letter("newbie", letters, live=set(letters))
            except lobby.OriginLettersExhausted as e:
                box.append(e)

        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(2.0)
        self.assertFalse(t.is_alive(), "allocation hung once every letter was in use")
        self.assertEqual(len(box), 1)
        self.assertEqual(box[0].name, "newbie")
        self.assertEqual(letters, snapshot)

    def test_host_letter_a_is_never_given_out(self):
        # Game host holds 'a' without a map entry. One slot is free (index 0
        # is reserved); the other 701 are remembered and their players are gone.
        letters = _names(lobby.ORIGIN_LETTER_COUNT - 1, start=1)
        letter, released = lobby._take_origin_letter(
            "newbie", letters, live=(), reserved=("a",))
        self.assertEqual(letter, "b")
        self.assertNotEqual(letter, "a")
        self.assertEqual(released, ["p1"])
        full = _names(lobby.ORIGIN_LETTER_COUNT - 1, start=1)
        with self.assertRaises(lobby.OriginLettersExhausted):
            lobby._take_origin_letter("another", full, live=set(full), reserved=("a",))
        self.assertNotIn("another", full)
        self.assertNotIn("a", full.values())


class _Host:
    def __init__(self, relay_only, name="alice", remembered=None):
        self.dir = tempfile.mkdtemp()
        if remembered is not None:
            with open(os.path.join(self.dir, "relay_letters.json"), "w", encoding="utf-8") as f:
                json.dump(remembered, f)
        self.logs = []
        self.sock = open_socket(0, socket.AF_INET)
        self.port = self.sock.getsockname()[1]
        self.stop = threading.Event()
        self.io = lobby.LobbyIO(self.dir)
        self.thread = threading.Thread(
            target=lobby.run_host,
            kwargs=dict(sock=self.sock, my_name=name, io=self.io, code="X",
                        stop=self.stop, log=self.logs.append, relay_only=relay_only),
            daemon=True)
        self.thread.start()
        self.clients = []

    def ready(self, timeout=3):
        end = time.time() + timeout
        while time.time() < end:
            if any("serving" in s for s in self.logs):
                return
            time.sleep(0.01)
        raise AssertionError("host did not start:\n" + "\n".join(self.logs[-30:]))

    def client(self):
        c = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        c.bind(("127.0.0.1", 0))
        c.settimeout(0.2)
        self.clients.append(c)
        return c

    def join(self, name):
        c = self.client()
        c.sendto(_pack(TYPE_DATA, json.dumps(
            {"t": "join", "name": name, "version": lobby.LOBBY_VERSION}).encode()),
            ("127.0.0.1", self.port))
        return c

    def await_type(self, c, kind, timeout):
        end = time.time() + timeout
        seen = []
        while time.time() < end:
            try:
                data, _ = c.recvfrom(65535)
            except socket.timeout:
                continue
            ptype, payload = _unpack(data)
            if ptype != TYPE_DATA:
                continue
            try:
                msg = json.loads(payload.decode())
            except ValueError:
                continue
            seen.append(msg)
            if msg.get("t") == kind:
                return msg
        raise AssertionError(f"no {kind} within {timeout}s; saw {[m.get('t') for m in seen]}; "
                             f"log={self.logs[-15:]}")

    def roster(self):
        last = None
        with open(self.io.out_path, encoding="utf-8") as f:
            for line in f:
                ev = json.loads(line)
                if ev.get("type") == "roster":
                    last = ev
        return last

    def wait_roster(self, predicate, timeout=2):
        end = time.time() + timeout
        last = None
        while time.time() < end:
            last = self.roster()
            if last and predicate(last):
                return last
            time.sleep(0.02)
        raise AssertionError(last)

    def remembered(self):
        with open(os.path.join(self.dir, "relay_letters.json"), encoding="utf-8") as f:
            return json.load(f)

    def close(self):
        self.stop.set()
        self.thread.join(5)
        for c in self.clients:
            c.close()
        try:
            self.sock.close()
        except OSError:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)


class RelayJoin(unittest.TestCase):
    def setUp(self):
        self._bulk = lobby.BULK_TCP[0]
        self._count = lobby.ORIGIN_LETTER_COUNT
        lobby.BULK_TCP[0] = False

    def tearDown(self):
        lobby.BULK_TCP[0] = self._bulk
        lobby.ORIGIN_LETTER_COUNT = self._count

    def test_relay_reuses_a_freed_letter_past_702_and_keeps_serving(self):
        remembered = _names(lobby.ORIGIN_LETTER_COUNT)
        host = _Host(relay_only=True, name="Relay", remembered=remembered)
        try:
            host.ready()
            started = time.perf_counter()
            newbie = host.join("newbie")
            welcome = host.await_type(newbie, "welcome", 3)
            self.assertLess(time.perf_counter() - started, 2.0, "join past 702 names hung the relay")
            self.assertEqual(welcome.get("you"), "newbie")
            self.assertTrue(host.thread.is_alive())
            roster = host.wait_roster(lambda r: (r.get("letters") or {}).get("newbie") == "a")
            self.assertEqual(roster["letters"]["newbie"], "a")
            on_disk = host.remembered()
            self.assertEqual(on_disk["newbie"], "a")
            self.assertNotIn("p0", on_disk)
            self.assertEqual(on_disk["p1"], "b")

            # A name the relay still remembers keeps that letter.
            back = host.join("p1")
            host.await_type(back, "welcome", 3)
            roster = host.wait_roster(lambda r: (r.get("letters") or {}).get("p1") == "b")
            self.assertEqual(roster["letters"]["p1"], "b")
            self.assertEqual(roster["letters"]["newbie"], "a")

            # The next new name takes the lowest letter whose owner has left,
            # not a letter someone in the lobby still holds.
            extra = host.join("extra")
            host.await_type(extra, "welcome", 3)
            roster = host.wait_roster(lambda r: (r.get("letters") or {}).get("extra") == "c")
            self.assertEqual(roster["letters"], {"newbie": "a", "p1": "b", "extra": "c"})
            on_disk = host.remembered()
            self.assertNotIn("p2", on_disk)
            self.assertEqual(on_disk["extra"], "c")
            self.assertTrue(host.thread.is_alive())
            self.assertTrue(any("reused" in s for s in host.logs))
        finally:
            host.close()
        self.assertFalse(host.thread.is_alive(), "relay thread did not stop")

    def test_full_lobby_rejects_the_joiner_and_stays_up(self):
        lobby.ORIGIN_LETTER_COUNT = 2
        host = _Host(relay_only=True, name="Relay")
        try:
            host.ready()
            a = host.join("ann")
            host.await_type(a, "welcome", 3)
            b = host.join("bob")
            host.await_type(b, "welcome", 3)
            host.wait_roster(lambda r: set((r.get("letters") or {})) == {"ann", "bob"})

            started = time.perf_counter()
            c = host.join("cam")
            reject = host.await_type(c, "reject", 3)
            self.assertLess(time.perf_counter() - started, 2.0, "reject path hung")
            self.assertEqual(reject.get("reason"), lobby.origin_letters_full_reason())
            self.assertNotIn("cam", host.remembered())
            roster = host.roster()
            self.assertEqual(set(roster["players"]), {"ann", "bob"})
            self.assertEqual(roster["letters"], {"ann": "a", "bob": "b"})

            # A second newcomer is still answered. The loop did not stick.
            d = host.join("dee")
            reject = host.await_type(d, "reject", 3)
            self.assertEqual(reject.get("reason"), lobby.origin_letters_full_reason())
            self.assertTrue(host.thread.is_alive())
            roster = host.roster()
            self.assertEqual(roster["letters"], {"ann": "a", "bob": "b"})
        finally:
            host.close()

    def test_game_host_does_not_hand_out_its_own_letter(self):
        lobby.ORIGIN_LETTER_COUNT = 2
        host = _Host(relay_only=False, name="alice")
        try:
            host.ready()
            bob = host.join("bob")
            welcome = host.await_type(bob, "welcome", 3)
            self.assertEqual(welcome.get("you"), "bob")
            host.wait_roster(lambda r: (r.get("letters") or {}).get("bob") == "b"
                             and r["letters"].get("alice") == "a")
            carol = host.join("carol")
            reject = host.await_type(carol, "reject", 3)
            self.assertEqual(reject.get("reason"), lobby.origin_letters_full_reason())
            roster = host.roster()
            self.assertEqual(roster["letters"], {"alice": "a", "bob": "b"})
            self.assertNotIn("carol", roster["players"])
            self.assertTrue(host.thread.is_alive())
        finally:
            host.close()


if __name__ == "__main__":
    unittest.main()
