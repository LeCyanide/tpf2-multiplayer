"""Offline check (Lua 5.2): station usage fees between companies (mp/station_fees.lua).

  - CMFEE: a company's model and rate, members only, clamped to the 5% grid and
    each model's range, the same on every machine, kept through a save
  - CM.feeSettle: the month's sums -- profit share split by the owner's share of a
    line's stops (pickup stations count), maintenance share split by use, losses
    and closed stations pay nothing, an unknown number charges nothing and says so
  - CMFEEPAY: the leader's amounts booked on every machine alike, once per month
    (a second settlement of the same month is ignored), both wallets moved
  - CM.feeTick: only the leader, only when the month turns, nothing while every
    company is free
  - CM.feeCollect: lines and station groups read from the engine into the shape
    feeSettle takes

The engine readings for profit and maintenance are NOT tested here: they are not
wired yet (docs/SHARED_INFRA.md, "Station usage fees").

    python tools/station_fee_test.py
"""
import sys

from company_harness import check, fails, Machine, Session, to_lua, from_lua, TOWN

ROSTER = {"a": "Ada", "b": "Bob"}


def session():
    A = Machine("a", "7656100000000001", "Ada", ROSTER, chip=1)
    B = Machine("b", "7656100000000002", "Bob", ROSTER, chip=2)
    for m in (A, B):
        m.world({100: {"balance": 100000}}, TOWN, 100)
        m.boot()
        m.join()
    s = Session([A, B])
    s.pump()
    return A, B, s


def fee(m, cid):
    model, rate = m.cm().feeOf(cid)
    return (model, int(rate))


# ---------------- the setting ----------------
A, B, s = session()
check("two companies, one each", A.cm().cmMyCompany == 1 and B.cm().cmMyCompany == 2,
      f"{A.cm().cmMyCompany} {B.cm().cmMyCompany}")
check("every company starts free", fee(A, 1) == ("free", 0) and fee(A, 2) == ("free", 0))
s.request(A, "CMFEE profit 10")
s.pump()
check("CMFEE sets the model and rate on every machine", fee(A, 1) == ("profit", 10) and fee(B, 1) == ("profit", 10),
      f"{fee(A, 1)} {fee(B, 1)}")
s.request(B, "CMFEE maint 27")
s.pump()
check("a rate snaps to the 5% grid", fee(A, 2) == ("maint", 25), str(fee(A, 2)))
s.request(B, "CMFEE maint 99")
s.pump()
check("a rate above the range is clamped (maint: 30)", fee(A, 2) == ("maint", 30) and fee(B, 2) == ("maint", 30), str(fee(A, 2)))
s.request(A, "CMFEE profit 1")
s.pump()
check("a rate below the range is clamped (profit: 5)", fee(B, 1) == ("profit", 5), str(fee(B, 1)))
s.request(A, "CMFEE profit")
s.pump()
check("no rate given: the model's default (profit: 10)", fee(B, 1) == ("profit", 10), str(fee(B, 1)))
s.request(A, "CMFEE robbery 50")
s.pump()
check("an unknown model is refused before it ships", fee(B, 1) == ("profit", 10) and "no model" in str(A.cm().cmLastNote),
      str(A.cm().cmLastNote))
# a forged command for someone else's company (the menu never sends one)
A.T.sent[len(A.T.sent) + 1] = to_lua(A.L, {"op": "CMFEE", "cid": 2, "model": "free", "rate": 0})
s.pump()
check("only someone playing a company changes its fee", fee(A, 2) == ("maint", 30) and fee(B, 2) == ("maint", 30), str(fee(A, 2)))

# dash line for the menu
dash = A.T.dash()
check("the dash carries every company's fee", "cofee=1:profit:10,2:maint:30" in dash, dash.split("\n")[-2:])

# save / load
rec = from_lua(A.cm().cmSaveState())
check("the save keeps the fee", rec["list"]["1"].get("fee") == "profit:10" and rec["list"]["2"].get("fee") == "maint:30", str(rec["list"]))
C = Machine("a", "7656100000000001", "Ada", ROSTER, chip=1)
C.world({100: {"balance": 100000}}, TOWN, 100)
C.load(rec)
C.boot()
check("a loaded save has the fees back", fee(C, 1) == ("profit", 10) and fee(C, 2) == ("maint", 30), f"{fee(C, 1)} {fee(C, 2)}")
bad = dict(rec)
bad["list"] = {k: dict(v) for k, v in rec["list"].items()}
bad["list"]["1"]["fee"] = "profit:90"
bad["list"]["2"]["fee"] = "nonsense"
D = Machine("a", "7656100000000001", "Ada", ROSTER, chip=1)
D.world({100: {"balance": 100000}}, TOWN, 100)
D.load(bad)
D.boot()
check("a save with a bad fee falls back safely (bad rate -> default, bad model -> free)",
      fee(D, 1) == ("profit", 10) and fee(D, 2) == ("free", 0), f"{fee(D, 1)} {fee(D, 2)}")


# ---------------- the sums (pure) ----------------
L = A.L
run = L.execute(r'''
local CM = ...
return function(lines, stations, fees, closed)
  local function feeOf(cid) local f = fees[cid]; if not f then return "free", 0 end; return f[1], f[2] end
  local function open(owner, user) return not (closed and closed[owner] and closed[owner][user]) end
  local t, skipped = CM.feeSettle(lines, stations, feeOf, open)
  local out = {}
  for _, x in ipairs(t) do out[#out + 1] = string.format("%d>%d=%d", x[1], x[2], x[3]) end
  return table.concat(out, ";"), table.concat(skipped, "|")
end''', A.cm())


def S(lines, stations, fees, closed=None):
    return run(to_lua(L, lines), to_lua(L, stations), to_lua(L, {k: list(v) for k, v in fees.items()}), to_lua(L, closed or {}))


# B's line: 4 stops, 1 at A's station; profit 10000; A charges 10%
t, sk = S([{"cid": 2, "profit": 10000, "stops": [1, 2, 2, 2]}], [], {1: ("profit", 10)})
check("profit share: 10% x 10000 x 1/4 stops = 250", t == "2>1=250", t)
t, sk = S([{"cid": 2, "profit": 10000, "stops": [1, 2]}], [], {1: ("profit", 10)})
check("a pickup station counts like any other stop (1 of 2 -> half)", t == "2>1=500", t)
t, sk = S([{"cid": 2, "profit": -5000, "stops": [1, 2]}], [], {1: ("profit", 10)})
check("a line that lost money pays no profit share", t == "", t)
t, sk = S([{"cid": 2, "profit": 10000, "stops": [1, 2]}], [], {1: ("profit", 10)}, {1: {2: True}})
check("a station not open to the line's company charges nothing", t == "", t)
t, sk = S([{"cid": 1, "profit": 10000, "stops": [1, 1]}], [], {1: ("profit", 10)})
check("a company never pays itself", t == "", t)
t, sk = S([{"cid": 2, "stops": [1, 2]}], [], {1: ("profit", 10)})
check("unknown profit: nothing charged, and the log says why", t == "" and "profit unknown" in sk, sk)
t, sk = S([{"cid": 2, "profit": 9000, "stops": [1, 3, 2]}], [], {1: ("profit", 10), 3: ("profit", 15)})
check("two owners on one line each get their share (300 and 450)", t == "2>1=300;2>3=450", t)
t, sk = S([{"cid": 2, "profit": 10000, "stops": [1, False, 2, 2]}], [], {1: ("profit", 10)})
check("an unowned stop still counts toward the line's stops", t == "2>1=250", t)
# maintenance: A's station, maint 1200/month, used by A's line (2 stops) and B's (1 stop); A charges 25%
t, sk = S([], [{"cid": 1, "maint": 1200, "users": {1: 2, 2: 1}}], {1: ("maint", 25)})
check("maintenance share: 25% x 1200 x 1/3 of the stops = 100", t == "2>1=100", t)
t, sk = S([], [{"cid": 1, "maint": 1200, "users": {2: 1, 3: 3}}], {1: ("maint", 30)})
check("maintenance split between two users by their stops (90 and 270)", t == "2>1=90;3>1=270", t)
t, sk = S([], [{"cid": 1, "maint": 1200, "users": {1: 3}}], {1: ("maint", 25)})
check("a station only its owner uses charges nothing", t == "", t)
t, sk = S([], [{"cid": 1, "users": {1: 1, 2: 1}}], {1: ("maint", 25)})
check("unknown maintenance: nothing charged, and the log says why", t == "" and "maintenance unknown" in sk, sk)
t, sk = S([{"cid": 2, "profit": 10000, "stops": [1, 2]}], [{"cid": 1, "maint": 1200, "users": {2: 1}}], {1: ("maint", 25)})
check("an owner on the maintenance model takes no profit share", t == "2>1=300", t)
t, sk = S([{"cid": 2, "profit": 10, "stops": [1, 2, 2]}], [], {1: ("profit", 5)})
check("amounts round to whole money, a zero one is dropped (0.17 -> nothing)", t == "", t)
t, sk = S([{"cid": 2, "profit": 3333, "stops": [1, 2, 2]}, {"cid": 2, "profit": 3333, "stops": [1, 2, 2]}], [], {1: ("profit", 15)})
check("one transfer per company pair, summed before rounding (2 x 166.65 -> 333)", t == "2>1=333", t)


# ---------------- booking (CMFEEPAY) ----------------
def wallet(m, cid):
    return m.holdings(cid)[1]


A, B, s = session()
s.request(A, "CMFEE profit 10")
s.pump()
a1, a2 = wallet(A, 1), wallet(A, 2)
b1, b2 = wallet(B, 1), wallet(B, 2)
A.T.sent[len(A.T.sent) + 1] = to_lua(A.L, {"op": "CMFEEPAY", "month": 24300, "params": "2>1=1500"})
s.pump()
check("CMFEEPAY moves the money on every machine",
      (wallet(A, 1) - a1, wallet(A, 2) - a2, wallet(B, 1) - b1, wallet(B, 2) - b2) == (1500, -1500, 1500, -1500),
      str((wallet(A, 1) - a1, wallet(A, 2) - a2, wallet(B, 1) - b1, wallet(B, 2) - b2)))
check("as balance-only journal entries (type 6, never the loan)",
      all(c.op != "journal" or c.type == 6 for c in A.T.W.cmds.values()))
check("the month is marked settled", A.cm().co.feeLast == 24300 and B.cm().co.feeLast == 24300, f"{A.cm().co.feeLast}")
B.T.sent[len(B.T.sent) + 1] = to_lua(B.L, {"op": "CMFEEPAY", "month": 24300, "params": "2>1=1500"})
s.pump()
check("a second settlement of the same month is ignored (a leader change)", wallet(A, 1) - a1 == 1500 and wallet(B, 2) - b2 == -1500,
      str((wallet(A, 1) - a1, wallet(B, 2) - b2)))
A.T.sent[len(A.T.sent) + 1] = to_lua(A.L, {"op": "CMFEEPAY", "month": 24301, "params": "-"})
s.pump()
check("an empty settlement only marks the month", A.cm().co.feeLast == 24301 and wallet(A, 1) - a1 == 1500)
A.T.sent[len(A.T.sent) + 1] = to_lua(A.L, {"op": "CMFEEPAY", "month": 24302, "params": "2>9=50;2>2=50"})
s.pump()
check("transfers to a missing company or to oneself are skipped", wallet(A, 2) - a2 == -1500, str(wallet(A, 2) - a2))
check("the menu sees this month's sum for its own company", "cofeelast=" in B.T.dash())
gui = B.T.parseDash()
check("the menu parses each company's fee and its own last month (24302: nothing moved)",
      gui.fee[1] == "profit:10" and gui.feeLast is not None and gui.feeLast.month == 24302 and gui.feeLast.o == 0 and gui.feeLast.i == 0,
      f"{dict(gui.fee)} {gui.feeLast and dict(gui.feeLast)}")
rec = from_lua(A.cm().cmSaveState())
check("the save keeps the last settled month", rec.get("feeLast") == 24302, str(rec.get("feeLast")))


# ---------------- the leader's tick ----------------
A, B, s = session()
for m, lead in ((A, True), (B, False)):
    m.L.execute('''local CM, lead = ...
      CM.isLeader = function() return lead end
      CM.feeTestMonth = 24300
      CM.feeMonthNow = function() return CM.feeTestMonth end
      CM.feeCollect = function()
        return { { cid = 2, lid = 50, profit = 8000, stops = { 1, 2 }, name = "Coal 1" } }, {}
      end''', m.cm(), lead)
A.cm().feeTick(); B.cm().feeTick()
check("first look only remembers the month", len(A.T.sent) == 0 and len(B.T.sent) == 0)
A.cm().feeTestMonth = 24301; B.cm().feeTestMonth = 24301
A.cm().feeTick(); B.cm().feeTick()
check("while every company is free nothing ships", len(A.T.sent) == 0)
s.request(A, "CMFEE profit 10")
s.pump()
A.cm().feeTestMonth = 24302; B.cm().feeTestMonth = 24302
a1 = wallet(B, 1)
A.cm().feeTick(); B.cm().feeTick()
sent_a = [dict(c) for c in A.T.sent.values()]
sent_b = len(B.T.sent)
check("the leader settles the month that ended; others never do",
      len(sent_a) == 1 and sent_a[0]["op"] == "CMFEEPAY" and sent_a[0]["month"] == 24301 and sent_b == 0, str(sent_a))
s.pump()
check("... 10% x 8000 x 1/2 = 400 reaches the owner on every machine", wallet(B, 1) - a1 == 400 and wallet(A, 1) - a1 == 400,
      str((wallet(A, 1) - a1, wallet(B, 1) - a1)))
A.cm().feeTick()
check("no second settlement in the same month", len(A.T.sent) == 0)
check("the settlement carries the breakdown by line, name escaped", sent_a[0].get("det") == "2>1:L:Coal%201=400", str(sent_a[0].get("det")))
check("the paying player's note names the line and the amount",
      "paid Ada's company 400 (line Coal 1)" in str(B.cm().cmLastNote), str(B.cm().cmLastNote))
check("the owner's note says what it received and from whom",
      "received 400 from Bob's company (line Coal 1)" in str(A.cm().cmLastNote), str(A.cm().cmLastNote))
gb = B.T.parseDash()
check("the menu gets the breakdown for its own company", list(gb.feeItems.values()) == ["paid Ada's company 400 (line Coal 1)"],
      str(list(gb.feeItems.values())))


# ---------------- the breakdown (pure) ----------------
run_items = A.L.execute(r'''
local CM = ...
return function(lines, stations, fees)
  local function feeOf(cid) local f = fees[cid]; if not f then return "free", 0 end; return f[1], f[2] end
  local _, _, items = CM.feeSettle(lines, stations, feeOf, nil)
  local enc = CM.feeEncodeItems(items)
  local back = CM.feeDecodeItems(enc)
  local out = {}
  for _, x in ipairs(back) do out[#out + 1] = string.format("%d>%d %s [%s] %d", x[1], x[2], x[3], x[4], x[5]) end
  return table.concat(out, " | "), enc
end''', A.cm())
items, enc = run_items(to_lua(A.L, [{"cid": 2, "profit": 4000, "stops": [1, 2], "name": "Ore, east: run=2"},
                                    {"cid": 2, "profit": 10000, "stops": [1, 2], "name": "Main"}]),
                       to_lua(A.L, [{"cid": 3, "maint": 1000, "users": {2: 1, 3: 1}, "name": "Mill"}]),
                       to_lua(A.L, {1: ["profit", 10], 3: ["maint", 20]}))
check("the breakdown lists each line and station, biggest first, and survives odd names (commas, colons, =)",
      items == "2>1 L [Main] 500 | 2>1 L [Ore, east: run=2] 200 | 2>3 S [Mill] 100",
      items)
many = [{"cid": 2, "profit": 1000 + i, "stops": [1, 2], "name": f"L{i}"} for i in range(40)]
_, enc = run_items(to_lua(A.L, many), to_lua(A.L, []), to_lua(A.L, {1: ["profit", 10]}))
check("at most 24 items ship", enc.count(",") == 23, str(enc.count(",") + 1))


# ---------------- the notice when a line uses charging stations ----------------
A, B, s = session()
pid1, pid2 = B.cm().cmCompanyPid[1], B.cm().cmCompanyPid[2]
B.L.execute('''local CM, pid1, pid2 = ...
  local W = { [500] = pid1, [501] = pid2 }
  local real = api.engine.getComponent
  api.engine.getComponent = function(eid, t)
    if t == "PO" and W[eid] then return { player = W[eid] } end
    return real(eid, t)
  end''', B.cm(), pid1, pid2)
notice = lambda groups, key: B.cm().feeLineNotice(2, to_lua(B.L, groups), key)
check("no notice while the other company's stations are free", notice([500, 501], "b:1") is None)
s.request(A, "CMFEE profit 15")
s.pump()
n1 = notice([500, 501], "b:1")
check("a line through a charging station tells its player what it costs", n1 == "Ada's company charges 15% of the profit of lines that use them",
      str(n1))
check("... shown in the COMPANIES tab note", "station fee on this line: Ada's company charges 15%" in str(B.cm().cmLastNote), str(B.cm().cmLastNote))
check("... once per line, not on every edit", notice([500, 501, 500], "b:1") is None)
s.request(A, "CMFEE maint 20")
s.pump()
check("... and again when the fee changes", "20% of their maintenance" in str(notice([500], "b:1")))
check("its own stations never raise a notice", notice([501], "b:2") is None)


# ---------------- reading the world (feeCollect) ----------------
A, B, s = session()
s.request(A, "CMFEE maint 25")
s.pump()
pid1, pid2 = A.cm().cmCompanyPid[1], A.cm().cmCompanyPid[2]
A.L.execute('''local CM, pid1, pid2 = ...
  local W = { [500] = { owner = pid1 }, [501] = { owner = pid2 }, [600] = { owner = pid2 }, [601] = { owner = pid1 } }
  local stops = { [600] = { 500, 501, 500 }, [601] = { 500 } }
  local real = api.engine.getComponent
  api.engine.getComponent = function(eid, t)
    if t == "PO" and W[eid] then return { player = W[eid].owner } end
    if t == "LINE" and stops[eid] then
      local s = {}; for i, sg in ipairs(stops[eid]) do s[i] = { stationGroup = sg } end; return { stops = s }
    end
    return real(eid, t)
  end
  api.engine.system.lineSystem.getLines = function() return { 601, 600 } end
  CM.feeStationMaint = function(sg) return sg == 500 and 1000 or nil end
  CM.feeLineProfit = function(lid) return lid == 600 and 7000 or nil end''', A.cm(), pid1, pid2)
got = A.L.execute('''local CM = ...
  local lines, stations = CM.feeCollect()
  local out = {}
  for _, l in ipairs(lines) do
    local s = {}; for i, o in ipairs(l.stops) do s[i] = tostring(o) end
    out[#out + 1] = string.format("L%d co%d p=%s [%s]", l.lid, l.cid, tostring(l.profit), table.concat(s, ","))
  end
  for _, st in ipairs(stations) do
    local u = {}; for cid, k in pairs(st.users) do u[#u + 1] = cid .. "x" .. k end; table.sort(u)
    out[#out + 1] = string.format("S%d co%d m=%s {%s}", st.sg, st.cid, tostring(st.maint), table.concat(u, ","))
  end
  local t = CM.feeSettle(lines, stations, CM.feeOf, CM.cmStationOpen)
  out[#out + 1] = CM.feeEncode(t)
  return table.concat(out, " | ")''', A.cm())
check("feeCollect reads lines in id order, with each stop's owning company",
      got.startswith("L600 co2 p=7000 [1,2,1] | L601 co1 p=nil [1]"), got)
check("... and each station's users counted by line stops (A 1, B 2)", "S500 co1 m=1000 {1x1,2x2}" in got, got)
check("... B owes A 25% x 1000 x 2/3 = 167", got.endswith("2>1=167"), got)

if fails:
    print(f"\n{len(fails)} FAILED")
    sys.exit(1)
print("ALL PASS: station fees are set, summed and booked alike on every machine")
