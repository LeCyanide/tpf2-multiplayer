"""DIAG lines (mod/.../mp/diag.lua): the parseable desync diagnostics that are
compared offline between the two players' logs.

Loads the real diag.lua, io.lua and inject.lua on Lua 5.2 with the engine
mocked, and checks:
  - value formatting (no spaces, nil, integers, floats, booleans);
  - each line goes to the log AND to <data>/mp_diag_<letter>.log;
  - diag_desync=0 turns every line off;
  - the HDR line reads tpf2mp_version.txt from the game folder (the CWD);
  - COST: the action named for every input combination matches what the
    callers then do (cmTransferCost runs only for "moved");
  - INJ: one line per read with offsets, line count, the partial tail and
    the VBUY carry;
  - VT: drift split by carrier;
  - the hooks are in place at every call site, and the module boots after
    io.lua and before companies.lua.

    python tools/diag_lines_test.py
"""
import os
import re
import sys
import tempfile
from pathlib import Path

import lupa.lua52 as lupa

ROOT = Path(__file__).resolve().parents[1]
MP = ROOT / "mod/mp_lockstep_1/res/scripts/mp"
LOCKSTEP = ROOT / "mod/mp_lockstep_1/res/config/game_script/lockstep.lua"
DIAG_SRC = (MP / "diag.lua").read_text(encoding="utf-8")
IO_SRC = (MP / "io.lua").read_text(encoding="utf-8")
INJ_SRC = (MP / "inject.lua").read_text(encoding="utf-8")

fails = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (("  (" + str(extra) + ")") if extra and not cond else ""))
    if not cond:
        fails.append(name)


def runtime(base, inject):
    L = lupa.LuaRuntime(unpack_returned_tuples=True)
    g = L.globals()
    g.DIAG_SRC, g.IO_SRC, g.INJ_SRC = DIAG_SRC, IO_SRC, INJ_SRC
    g.BASE = base.replace("\\", "/") + "/"
    g.INJECT = inject.replace("\\", "/")
    return L.execute(r'''
local function sink()
  return setmetatable({}, { __index = function() return sink() end, __call = function() return nil end })
end
api = sink()
game = sink()
local logs, seen = {}, {}
local K = { BASE = BASE, INSTANCE = "a", PEER = "b", INJECT_FILE = INJECT }
local CM = { injectOffset = 0, ticks = 7, actionsHeld = {}, actionsOff = false, peerSeen = true,
             cmMode = "companies", cmMyCompany = 3, cmCompanyPid = { [1] = 501, [3] = 503 } }
local cfg = {}
function CM.cfgFlag(key, default)
  local v = cfg[key]
  if v == nil then return default end
  return v == "1"
end
function CM.gameTime() return 17748.04 end
function CM.scheduleLocal(op, args) seen[#seen + 1] = op end
function CM.deferVehCap() end
local log = function(s) logs[#logs + 1] = s end
assert(load(DIAG_SRC, "@diag.lua"))()(CM, K, log)
assert(load(IO_SRC, "@io.lua"))()(CM, K, log)
assert(load(INJ_SRC, "@inject.lua"))()(CM, K, log)
local H = { CM = CM }
function H.cfg(k, v) cfg[k] = v end
function H.logs() return table.concat(logs, "\n") end
function H.clear() logs = {} end
function H.val(v) return CM.diagVal(v) end
function H.diag(...) return CM.diag(...) end
function H.cost(...) return CM.diagCostDecision(...) end
function H.poll() CM.pollInject() end
function H.carry() return CM.injectCarry end
function H.vt(stamp, o, spec)
  -- spec: "RAIL:5.5,ROAD:0.2,nil:12" -> rows
  local rows = {}
  for c, d in spec:gmatch("([%w]+):([%d%.]+)") do
    rows[#rows + 1] = { carrier = (c ~= "nil") and c or nil, d = tonumber(d) }
  end
  CM.diagVposTypes(stamp, o, rows)
end
return H
''')


def diag_lines(text, kind):
    return [ln for ln in text.splitlines() if ln.startswith("DIAG " + kind + " ")]


def fields(line):
    return dict(tok.split("=", 1) for tok in line.split()[2:])


def main():
    work = tempfile.mkdtemp()
    base = os.path.join(work, "data")
    os.makedirs(base)
    game = os.path.join(work, "game")
    os.makedirs(game)
    inject = os.path.join(base, "lockstep_inject_a.txt")
    open(inject, "wb").close()
    with open(os.path.join(game, "tpf2mp_version.txt"), "w") as f:
        f.write("0.7.1.101\n")
    os.chdir(game)   # the game script's working directory is the game folder

    h = runtime(base, inject)

    # --- formatting
    check("val: nil", h.val(None) == "nil")
    check("val: integer", h.val(1072604) == "1072604")
    check("val: negative integer", h.val(-25000) == "-25000")
    check("val: float to 0.1", h.val(17748.04) == "17748.0")
    check("val: boolean", h.val(True) == "1" and h.val(False) == "0")
    check("val: spaces become _", h.val("railroad/station a.con") == "railroad/station_a.con")
    check("val: empty string is -", h.val("") == "-")

    # --- output: log and side file
    line = h.diag("X", "a", 1, "b", None, "c", "two words")
    check("line format, game time added", line == "DIAG X a=1 b=nil c=two_words now=17748.0", line)
    check("line goes to the log", line in h.logs())
    side = Path(base, "mp_diag_a.log").read_text()
    check("line goes to mp_diag_a.log, with a wall clock",
          re.search(r"^\d\d:\d\d:\d\d DIAG X a=1 b=nil c=two_words now=17748\.0$", side, re.M) is not None, side)

    line = h.diag("X", "now", "1.0")
    check("an explicit now is not repeated", line == "DIAG X now=1.0", line)
    side = Path(base, "mp_diag_a.log").read_text()

    # --- switch
    h.clear()
    h.cfg("diag_desync", "0")
    h.diag("X", "a", 2)
    check("diag_desync=0: no log line", "DIAG" not in h.logs(), h.logs())
    check("diag_desync=0: nothing appended", Path(base, "mp_diag_a.log").read_text() == side)
    h.cfg("diag_desync", "1")

    # --- HDR
    h.clear()
    h.CM.diagHeader()
    hdr = diag_lines(h.logs(), "HDR")
    check("HDR: one line", len(hdr) == 1, h.logs())
    if hdr:
        f = fields(hdr[0])
        check("HDR: version from tpf2mp_version.txt", f.get("mod") == "0.7.1.101", f)
        check("HDR: side and peer", f.get("side") == "a" and f.get("peer") == "b", f)
        check("HDR: mode", f.get("mode") == "companies", f)
        check("HDR: switches", f.get("diag") == "1" and f.get("watch_trains") == "0", f)
        check("HDR: game time", f.get("now") == "17748.0", f)

    # --- COST decisions. Callers move the cost only when bal0 and nowBal are both
    # read; cmTransferCost then drops cost <= 0 and the own company. "moved" must
    # name exactly the case that reaches a booking.
    cases = [
        # (ocid, bal0, now, expected action, expected delta)
        (1, 89490509, 88417905, "moved", "1072604"),
        (1, 89490509, 89490509, "skip_nonpositive", "0"),
        (1, 89490509, 89500000, "skip_nonpositive", "-9491"),
        (1, None, 88417905, "skip_no_snapshot", "nil"),
        (1, 89490509, None, "skip_nil_bal", "nil"),
        (3, 89490509, 88417905, "skip_same_co", "1072604"),
        (None, 89490509, 88417905, "skip_no_expected_co", "1072604"),
    ]
    for ocid, b0, now, want, delta in cases:
        h.clear()
        action, _ = h.cost("CON", "-14155.4/5884.2", 202919, ocid, b0, now, "station.con")
        ln = diag_lines(h.logs(), "COST")
        f = fields(ln[0]) if ln else {}
        check(f"COST {want} (co{ocid}, bal0={b0}, now={now})",
              action == want and f.get("action") == want and f.get("delta") == delta,
              (action, f))
    f = fields(diag_lines(h.logs(), "COST")[0])
    check("COST carries key, id, companies and pid",
          f.get("key") == "-14155.4/5884.2" and f.get("id") == "202919" and f.get("me_co") == "3"
          and f.get("me_pid") == "503" and f.get("extra") == "station.con", f)
    h.CM.cmMode = "coop"
    h.clear()
    action, _ = h.cost("CON", "k", 1, 1, 10, 5)
    check("COST outside companies mode", action == "skip_not_companies", action)
    h.CM.cmMode = "companies"

    # --- INJ: two complete CRLF lines plus a partial third
    with open(inject, "ab") as fh:
        fh.write(b"SETDATE 1\r\nSETDATE 2\r\nSETDA")
    h.clear()
    h.poll()
    inj = diag_lines(h.logs(), "INJ")
    check("INJ: one line per read", len(inj) == 1, h.logs())
    if inj:
        f = fields(inj[0])
        check("INJ: offsets and bytes", f.get("off0") == "0" and f.get("off1") == "22" and f.get("bytes") == "22", f)
        check("INJ: complete lines", f.get("lines") == "2", f)
        check("INJ: partial tail left", f.get("tail") == "5", f)
        check("INJ: no carry", f.get("carry_in") == "0" and f.get("carry_out") == "0", f)
    # nothing new but the partial: no line
    h.clear()
    h.poll()
    check("INJ: a poll that returns nothing logs nothing", not diag_lines(h.logs(), "INJ"), h.logs())
    # the partial completes and a VBUY ends the read: carried to the next poll
    with open(inject, "ab") as fh:
        fh.write(b"TE 3\r\nVBUY 1 2 3\r\n")
    h.clear()
    h.poll()
    inj = diag_lines(h.logs(), "INJ")
    f = fields(inj[0]) if inj else {}
    check("INJ: completed partial plus VBUY", f.get("off0") == "22" and f.get("lines") == "2"
          and f.get("tail") == "0" and f.get("carry_out") == "1", f)
    check("INJ: the VBUY is really carried", (h.carry() or "").startswith("VBUY"), h.carry())
    with open(inject, "ab") as fh:
        fh.write(b"SETDATE 4\r\n")
    h.clear()
    h.poll()
    f = fields(diag_lines(h.logs(), "INJ")[0]) if diag_lines(h.logs(), "INJ") else {}
    check("INJ: carry_in on the next read", f.get("carry_in") == "1" and f.get("lines") == "1", f)

    # --- VT
    h.clear()
    h.vt(18720, "b", "RAIL:5.5,RAIL:0.2,ROAD:11.04,ROAD:0.0,TRAM:3.0,nil:12")
    vt = diag_lines(h.logs(), "VT")
    check("VT: one line", len(vt) == 1, h.logs())
    if vt:
        f = fields(vt[0])
        check("VT: per carrier n:over1:over10:max:mean",
              f.get("types") == "rail:2:1:0:5.5:2.85;road:2:1:1:11.0:5.52;tram:1:1:0:3.0:3.00;unknown:1:1:1:12.0:12.00",
              f.get("types"))
        check("VT: stamp and peer", f.get("t") == "18720" and f.get("vs") == "b", f)

    # --- call sites (source), so a refactor that drops a hook fails here
    def src(name):
        return (MP / name).read_text(encoding="utf-8")
    sites = {
        "cons.lua: CONX landing COST": ('pcall(CM.diagCostDecision, "CON", key, id, ocid, bal0, nowBal, fn)', "cons.lua"),
        "vehicles.lua: VBUY COST": ('pcall(CM.diagCostDecision, "VBUY", p.key, fresh[1], p.company, p.bal0, nowBal)', "vehicles.lua"),
        "companies.lua: settle COST": ('pcall(CM.diag, "COST", "op", what,', "companies.lua"),
        "companies.lua: SWITCH": ('"LOC", "kind", "SWITCH"', "companies.lua"),
        "lines.lua: LUPDATE_EARLY": ('"LOC", "kind", "LUPDATE_EARLY"', "lines.lua"),
        "stops.lua: LOAN_LOCAL": ('"LOC", "kind", "LOAN_LOCAL"', "stops.lua"),
        "hash.lua: VT": ("pcall(CM.diagVposTypes, stamp, o, typed)", "hash.lua"),
        "io.lua: HDR": ("pcall(CM.diagHeader)", "io.lua"),
    }
    for name, (needle, f) in sites.items():
        check("hook: " + name, needle in src(f))
    # the COST line comes BEFORE the transfer at both balance-delta sites
    cons = src("cons.lua")
    check("cons.lua: COST before the transfer",
          cons.index("diagCostDecision") < cons.index('CM.cmTransferCost(ocid, bal0 - nowBal'))
    ls = LOCKSTEP.read_text(encoding="utf-8")
    check("boot order: io < diag < companies",
          ls.index('CM.boot("mp.io")') < ls.index('CM.boot("mp.diag")') < ls.index('CM.boot("mp.companies")'))

    print()
    if fails:
        print(f"{len(fails)} FAILED")
        sys.exit(1)
    print("all passed")


if __name__ == "__main__":
    main()
