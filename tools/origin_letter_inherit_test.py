"""A reused origin letter does not hand the new player the departed one's saved state.

Once all 702 letters are in use, ``_take_origin_letter`` gives a new name the
lowest letter whose holder has left, and drops that name from the map. Company
chips are keyed by name, not letter, and that function does not touch them.

In the game script the letter is not the player. A v2 save restores
``origin[letter]`` only when the roster still names the same person
(companies.lua CM.cmApplySaved). Membership is the Steam id or the lobby name.
A v1 save that recorded ``who`` already has that player in ``members``, so the
letter's company is not free for the newcomer. A v1 save with no names still
claims by letter: that is the migration, and the two people cannot be told
apart.

    python tools/origin_letter_inherit_test.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "netpunch"))
import lobby

from company_harness import Machine, Session, check, fails

TOWN = {1: {"kind": "CONSTRUCTION"}}


def test_python_release_drops_the_name_only():
    letters = {f"p{i}": lobby._origin_letter(i) for i in range(lobby.ORIGIN_LETTER_COUNT)}
    chips = {"p0": 1, "p1": 4}
    letter, released = lobby._take_origin_letter("newbie", letters, live={"p0"}, reserved=())
    check("the new player gets the lowest letter whose owner has left", letter == "b" and released == ["p1"])
    check("the departed name is dropped from the letter map", "p1" not in letters and letters["newbie"] == "b")
    check("a connected player's letter stays", letters["p0"] == "a")
    check("company chips are not part of the letter map and are not rewritten", chips == {"p0": 1, "p1": 4})


def _play(record, roster, steam, name, chip=3):
    mach = Machine("b", steam, name, roster, chip=chip)
    mach.world({100: {"balance": 1000}, 901: {"balance": 0}}, TOWN, 100)
    mach.load(record)
    mach.boot()
    mach.join()
    Session([mach]).pump()
    return mach


def test_v2_different_person_does_not_take_the_company():
    # Old played letter b as Steam 111, company 2. Newbie now has letter b.
    record = {
        "v": 2, "mode": "companies", "mine": 1, "nextId": 3,
        "list": {"1": {"name": "Host", "color": 1, "paint": 1},
                 "2": {"name": "Old Co", "color": 2, "paint": 1}},
        "members": {"s:111": 2},
        "names": {"s:111": "Old"},
        "origin": {"b": "s:111"},
        "originName": {"b": "Old"},
        "pid": {"1": 100},
        "founded": {},
    }
    mach = _play(record, {"a": "Host", "b": "Newbie"}, "222", "Newbie", chip=3)
    co = mach.cm().co
    check("v2: the new person is not in the departed player's company",
          mach.T.companyOf("b") != 2, str(mach.T.companyOf("b")))
    check("v2: the departed player's membership stays on their Steam id",
          co.members["s:111"] == 2)


def test_v1_with_names_does_not_hand_over_the_company():
    record = {
        "v": 1, "mode": "companies", "mine": 1, "roster": [1, 2],
        "origin": {"a": 1, "b": 2}, "who": {"a": "Host", "b": "Old"},
        "pid": {"1": 100, "2": 901}, "pw": {}, "names": {}, "open": {},
        "founded": {}, "foundedCount": {},
    }
    mach = _play(record, {"a": "Host", "b": "Newbie"}, "222", "Newbie", chip=3)
    check("v1 with names: the new person does not claim the letter's company",
          mach.T.companyOf("b") != 2, str(mach.T.companyOf("b")))
    check("v1 with names: the recorded player still holds that company",
          mach.cm().co.members["n:Old"] == 2)


def test_v1_without_names_still_claims_by_letter():
    # No stored name: the migration cannot tell a new person from the old one,
    # and still hands out the letter's company. Locked here so that path stays
    # visible rather than being mistaken for the v2 rule.
    record = {
        "v": 1, "mode": "companies", "mine": 1, "roster": [1, 2],
        "origin": {"a": 1, "b": 2},
        "pid": {"1": 100, "2": 901}, "pw": {}, "names": {}, "open": {},
        "founded": {}, "foundedCount": {},
    }
    mach = _play(record, {"a": "Host", "b": "Newbie"}, "222", "Newbie", chip=2)
    check("v1 without names: the letter's company is still claimed",
          mach.T.companyOf("b") == 2, str(mach.T.companyOf("b")))


if __name__ == "__main__":
    test_python_release_drops_the_name_only()
    test_v2_different_person_does_not_take_the_company()
    test_v1_with_names_does_not_hand_over_the_company()
    test_v1_without_names_still_claims_by_letter()
    if fails:
        print("FAILED: " + ", ".join(fails))
        raise SystemExit(1)
    print("PASS: a reused letter does not carry the departed player's company; "
          "a nameless v1 save still claims by letter")
