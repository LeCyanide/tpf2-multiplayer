"""Loan interest in companies mode: the engine charges the human player's company
only, so each game books it for the others (companies.lua CM.cmInterestTick).

    python tools/company_interest_test.py
"""
import sys

from company_harness import TOWN, Machine, Session, check, fails, same_company_state

TURN = 60.875
ROSTER = {"a": "Ada", "b": "Bob"}
A = Machine("a", "7656100000000001", "Ada", ROSTER, chip=1)
B = Machine("b", "7656100000000002", "Bob", ROSTER, chip=2)
s = Session([A, B])
clock = 10.0


def advance(to):
    """the engine charges the human at each turn, then the game script ticks"""
    global clock
    for m in (A, B):
        m.L.execute("""local T, n, now = ...
          local p = T.W.players[T.W.human]
          p.balance = p.balance - n * math.floor(p.loan / 1200)
          T.CM.gameTime = function() return now end
          T.CM.cmInterestTick()""", m.T, int(to // TURN) - int(clock // TURN), to)
    clock = to


def wallet(m, cid):
    return m.holdings(cid)[1]


for m in (A, B):
    m.world({100: {"balance": 10_000_000}}, TOWN, 100)
    m.boot()
    m.join()
s.pump()
for m in (A, B):   # each company takes its loan
    for cid, loan in ((1, 20_000_000), (2, 5_000_000)):
        m.cm().cmBookJournal(m.holdings(cid)[3], loan, 0)
check("the two games play different companies", A.cm().cmMyCompany == 1 and B.cm().cmMyCompany == 2)
advance(11.0)
w1, w2 = wallet(A, 1), wallet(A, 2)

advance(60.8)
check("nothing is booked before the turn", (wallet(A, 1), wallet(A, 2)) == (w1, w2))
advance(60.875)
check("one turn costs loan * 1% / 12, rounded down", (w1 - wallet(A, 1), w2 - wallet(A, 2)) == (16666, 4166),
      str((w1 - wallet(A, 1), w2 - wallet(A, 2))))
same_company_state(s, "after one turn", (1, 2))
advance(61.0)
check("the same turn is not booked twice", w2 - wallet(A, 2) == 4166)
advance(60.875 * 4 + 0.1)
check("turns missed while held are all charged", w2 - wallet(A, 2) == 4 * 4166, str(w2 - wallet(A, 2)))
same_company_state(s, "after a hold", (1, 2))

s.request(B, "CMSWITCH 1")
s.pump()
check("Bob now plays company 1 too", B.cm().cmMyCompany == 1)
advance(60.875 * 5 + 0.1)
same_company_state(s, "after a company switch", (1, 2))

w2 = wallet(A, 2)
for m in (A, B):
    m.cm().cmBooted = False
advance(60.875 * 6 + 0.1)
check("a turn before the companies are known waits", wallet(A, 2) == w2)
for m in (A, B):
    m.cm().cmBooted = True
advance(60.875 * 6 + 0.3)
check("... and is charged once they are", w2 - wallet(A, 2) == 4166, str(w2 - wallet(A, 2)))
same_company_state(s, "after a late start", (1, 2))

for m in (A, B):
    m.cm().cmMode = "coop"
w2 = wallet(A, 2)
advance(60.875 * 7 + 0.1)
check("co-op books nothing", wallet(A, 2) == w2)

if fails:
    print(f"\n{len(fails)} FAILED")
    sys.exit(1)
print("ALL PASS: every company pays the same loan interest on every machine")
