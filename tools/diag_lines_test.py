"""DIAG lines (mod/.../mp/diag.lua): the parseable desync diagnostics that are
compared offline between the two players' logs.

Loads the real diag.lua, io.lua and inject.lua on Lua 5.2 with the engine
mocked, and checks:
  - value formatting (no spaces, nil, integers, floats, booleans);
  - each line goes to the log AND to <data>/mp_diag_<letter>.log;
  - diag_desync=0 turns every line off;
  - the HDR line reads tpf2mp_version.txt from the game folder (the CWD), hashes the
    installed Lua files as tools/mod_build_id.py does, and comes from the sim only;
  - P / W: people split by state, order-free hashes, the entity-id markers;
  - COST: the action named for every input combination matches what the
    callers then do (cmTransferCost runs only for "moved");
  - INJ: one line per read with offsets, line count, the partial tail and
    the VBUY carry;
  - VT: drift split by carrier;
  - TRAIN / TS: halts outside stations logged as halt/go with the step, station
    dwells and depots only counted, road vehicles ignored, the sample cadence,
    and the per-stamp summary;
  - the hooks are in place at every call site, and the module boots after
    io.lua and before companies.lua.

    python tools/diag_lines_test.py
"""
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import lupa.lua52 as lupa

import mod_build_id

ROOT = Path(__file__).resolve().parents[1]
MP = ROOT / "mod/mp_lockstep_1/res/scripts/mp"
LOCKSTEP = ROOT / "mod/mp_lockstep_1/res/config/game_script/lockstep.lua"
DIAG_SRC = (MP / "diag.lua").read_text(encoding="utf-8")
IO_SRC = (MP / "io.lua").read_text(encoding="utf-8")
INJ_SRC = (MP / "inject.lua").read_text(encoding="utf-8")
HASH_LUA = (MP / "hash.lua").read_text(encoding="utf-8")

fails = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (("  (" + str(extra) + ")") if extra and not cond else ""))
    if not cond:
        fails.append(name)


def runtime(base, inject):
    L = lupa.LuaRuntime(unpack_returned_tuples=True)
    g = L.globals()
    g.DIAG_SRC, g.IO_SRC, g.INJ_SRC = DIAG_SRC, IO_SRC, INJ_SRC
    # hash.lua's own hash functions, without the module around them
    g.HASH_SRC = re.search(r"^local M1, A1.*?^end\nCM\.hashStr", HASH_LUA, re.S | re.M).group(0)[:-len("CM.hashStr")]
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
CM.hashList = load(HASH_SRC .. "\nreturn hashList")()
local H = { CM = CM, K = K }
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


def train_runtime(base):
    """diag.lua alone, with a mocked engine of trains and one bus."""
    L = lupa.LuaRuntime(unpack_returned_tuples=True)
    g = L.globals()
    g.DIAG_SRC = DIAG_SRC
    g.BASE = base.replace("\\", "/") + "/"
    return L.execute(r'''
local CT = { TRANSPORT_VEHICLE = 1, MOVE_PATH = 2 }
local ST = { IN_DEPOT = 0, EN_ROUTE = 1, AT_TERMINAL = 2, GOING_TO_DEPOT = 3 }
local CAR = { ROAD = 0, RAIL = 1 }
-- vid -> { carrier, state, speed, edge }
local V = {}
local reads = 0
api = { type = { ComponentType = CT, enum = { TransportVehicleState = ST, Carrier = CAR } },
  engine = { getComponent = function(vid, t)
    reads = reads + 1
    local v = V[vid]; if not v then return nil end
    if t == CT.TRANSPORT_VEHICLE then return { carrier = v.carrier, state = v.state } end
    if t == CT.MOVE_PATH then
      return { dyn = { speed = v.speed, pathPos = { edgeIndex = 1 } },
               path = { edges = { { edgeId = { entity = 900 } }, { edgeId = { entity = v.edge or 901 } } } } }
    end
  end } }
game = { interface = { getEntity = function(vid) return { position = { 100.04, -50.06, 0 } } end } }
local logs = {}
local K = { BASE = BASE, INSTANCE = "a", PEER = "b", SIM_STEP = 0.2 }
local cfg = {}
local now = 1000
local CM = { ticks = 0, vehKeyOf = { [11] = "a:11", [12] = "b:12", [13] = "a:13", [20] = "a:20" } }
function CM.cfgFlag(k, d) local v = cfg[k]; if v == nil then return d end; return v == "1" end
function CM.cfgNum(k, d) return tonumber(cfg[k]) or d end
function CM.gameTime() return now end
function CM.stepOf(t) return math.floor(t / K.SIM_STEP + 0.5) end
assert(load(DIAG_SRC, "@diag.lua"))()(CM, K, function(s) logs[#logs + 1] = s end)
local H = { CM = CM }
function H.set(vid, carrier, state, speed) V[vid] = { carrier = CAR[carrier], state = ST[state], speed = speed } end
function H.ids(csv) local t = {} for v in csv:gmatch("%d+") do t[#t + 1] = tonumber(v) end CM.diagRailIds = t end
function H.cfg(k, v) cfg[k] = v end
function H.advance(dt, ticks) now = now + dt; CM.ticks = CM.ticks + ticks; CM.diagTrainTick() end
function H.stamp(t) CM.diagTrainStamp(t, now) end
function H.logs() return table.concat(logs, "\n") end
function H.clear() logs = {} end
function H.reads() return reads end
return H
''')


def people_runtime(base):
    """diag.lua alone with an engine of people: id -> state, home, target"""
    L = lupa.LuaRuntime(unpack_returned_tuples=True)
    L.globals().DIAG_SRC = DIAG_SRC
    L.globals().BASE = base.replace("\\", "/") + "/"
    return L.execute(r"""
local P, order = {}, {}
api = { type = { ComponentType = { SIM_PERSON = "P", SIM_ENTITY_AT_BUILDING = "bld", SIM_ENTITY_MOVING = "mov",
    SIM_ENTITY_IDLE = "idle", SIM_ENTITY_AT_TERMINAL = "term", SIM_ENTITY_AT_VEHICLE = "veh" } },
  engine = {
    forEachEntityWithComponent = function(fn) for _, id in ipairs(order) do fn(id) end end,
    getComponent = function(id, t)
      local p = P[id]
      if t == "P" then return { destinations = { p.home, 1 }, targetOrAtEntity = p.tgt } end
      return p.state == t and {} or nil
    end } }
local logs = {}
local CM = { gameTime = function() return 96 end, diagWorldIds = { town = 7, con = 500, edge = 600 } }
assert(load(DIAG_SRC, "@diag.lua"))()(CM, { BASE = BASE, INSTANCE = "a" }, function(s) logs[#logs + 1] = s end)
return { put = function(id, state, home, tgt) if not P[id] then order[#order + 1] = id end; P[id] = { state = state, home = home, tgt = tgt } end,
  reset = function() P, order = {}, {} end,
  stamp = function() logs = {}; CM.diagWorldStamp(96, 96); return table.concat(logs, "\n") end }
""")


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
    shutil.copytree(ROOT / "mod/mp_lockstep_1", os.path.join(game, "mods/mp_lockstep_1"))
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
        check("HDR: build id of the installed Lua, as mod_build_id.py gives it",
              f.get("build") == mod_build_id.of_tree(), f)
        check("HDR: side and peer", f.get("side") == "a" and f.get("peer") == "b", f)
        check("HDR: mode", f.get("mode") == "companies", f)
        check("HDR: switches", f.get("diag") == "1" and f.get("watch_trains") == "auto", f)
        check("HDR: game time", f.get("now") == "17748.0", f)

    check("HDR: every mp/*.lua is in the build id",
          list(h.K.DIAG_FILES.values()) == sorted(p.stem for p in MP.glob("*.lua")))
    lua = Path(game, "mods/mp_lockstep_1/res/scripts/mp/terrain.lua")
    same, text = h.CM.diagBuildId(), lua.read_bytes()
    lua.write_bytes(text.replace(b"\r\n", b"\n"))
    check("build id: line ends do not matter", h.CM.diagBuildId() == same)
    lua.write_bytes(text + b"-- edited")
    check("build id: an edited file changes it", h.CM.diagBuildId() not in (same, "?"))
    lua.unlink()
    check("build id: a missing file reads ?", h.CM.diagBuildId() == "?")

    # --- P / W
    p = people_runtime(base)
    crowd = [(30, "mov", 5, 9), (10, "bld", 4, 4), (20, "bld", 5, 5), (40, None, 6, 6)]
    for row in crowd:
        p.put(*row)
    out = p.stamp()
    f = fields(diag_lines(out, "P")[0])
    check("P: people by state", [f[k] for k in ("n", "bld", "mov", "idle", "term", "veh", "none")]
          == ["4", "2", "1", "0", "0", "0", "1"], f)
    w = fields(diag_lines(out, "W")[0])
    check("W: town buildings and highest ids", [w[k] for k in ("t", "town", "maxcon", "maxedge", "maxperson")]
          == ["96", "7", "500", "600", "40"], w)
    def hashes(rows):
        p.reset()
        for row in rows:
            p.put(*row)
        g = fields(diag_lines(p.stamp(), "P")[0])
        return g["ids"], g["home"], g["tgt"]
    ref = hashes(crowd)
    check("P: the engine's order does not matter", hashes(crowd[::-1]) == ref)
    got = hashes([(30, "mov", 8, 9)] + crowd[1:])
    check("P: another home changes home only", got[0] == ref[0] and got[1] != ref[1] and got[2] == ref[2])
    got = hashes([(30, "mov", 5, 8)] + crowd[1:])
    check("P: another target changes tgt only", got[:2] == ref[:2] and got[2] != ref[2])
    check("P: another person changes ids", hashes([(31, "mov", 5, 9)] + crowd[1:])[0] != ref[0])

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

    # --- TRAIN / TS
    t = train_runtime(base)
    t.set(11, "RAIL", "EN_ROUTE", 20.0)
    t.set(12, "RAIL", "AT_TERMINAL", 0.0)
    t.set(13, "RAIL", "IN_DEPOT", 0.0)
    t.set(20, "ROAD", "EN_ROUTE", 0.0)      # a bus the hash's fallback list may carry
    t.ids("11,12,13,20")
    t.advance(0.2, 10)                       # first sample: state only, no events
    check("TRAIN: the first sample logs nothing", not diag_lines(t.logs(), "TRAIN"), t.logs())
    t.set(11, "RAIL", "EN_ROUTE", 0.0)       # held at a signal
    t.advance(0.2, 5)
    check("TRAIN: nothing between samples (cadence 10)", not diag_lines(t.logs(), "TRAIN"), t.logs())
    t.advance(0.2, 5)
    halts = diag_lines(t.logs(), "TRAIN")
    check("TRAIN: a halt en route logs ev=halt", len(halts) == 1, t.logs())
    if halts:
        f = fields(halts[0])
        check("TRAIN halt: key, step, state, edge, position",
              f.get("ev") == "halt" and f.get("key") == "a:11" and f.get("step") == "5003"
              and f.get("state") == "EN_ROUTE" and f.get("edge") == "901" and f.get("idx") == "1"
              and f.get("x") == "100" and f.get("y") == "-50.1", f)
    t.clear()
    t.stamp(1008)
    ts = diag_lines(t.logs(), "TS")
    check("TS: one line per stamp", len(ts) == 1, t.logs())
    if ts:
        f = fields(ts[0])
        check("TS: counts, the bus not counted",
              f.get("n") == "3" and f.get("moving") == "0" and f.get("route") == "1"
              and f.get("station") == "1" and f.get("depot") == "1", f)
        check("TS: halted trains key:kind:steps, sorted", f.get("halted") == "a:11:route:0;b:12:station:2", f)
        check("TS: stamp and sim time", f.get("t") == "1008" and f.get("at") == "1000.6" and f.get("step") == "5003", f)
    t.clear()
    t.set(11, "RAIL", "EN_ROUTE", 12.0)
    t.set(12, "RAIL", "EN_ROUTE", 5.0)       # leaves the station: no event, it never halted en route
    t.advance(1.0, 10)
    ev = [fields(x) for x in diag_lines(t.logs(), "TRAIN")]
    check("TRAIN: moving again logs ev=go with the halt length",
          len(ev) == 1 and ev[0].get("ev") == "go" and ev[0].get("key") == "a:11"
          and ev[0].get("halted_steps") == "5" and ev[0].get("now_kind") == "moving", ev)
    # diag_train_every=0: no sampling, no events, TS stays
    t.clear()
    t.cfg("diag_train_every", "0")
    t.set(11, "RAIL", "EN_ROUTE", 0.0)
    r0 = t.reads()
    t.advance(1.0, 50)
    check("diag_train_every=0: no reads between stamps", t.reads() == r0, t.reads() - r0)
    t.stamp(1016)
    check("diag_train_every=0: TS still written, no TRAIN event",
          len(diag_lines(t.logs(), "TS")) == 1 and not diag_lines(t.logs(), "TRAIN"), t.logs())
    t.cfg("diag_train_every", "10")
    # diag_desync=0: nothing
    t.clear()
    t.cfg("diag_desync", "0")
    t.advance(1.0, 10)
    t.stamp(1024)
    check("diag_desync=0: no TRAIN or TS", "DIAG" not in t.logs(), t.logs())
    t.cfg("diag_desync", "1")
    # over the cap: off once, said once
    t.clear()
    t.ids(",".join(str(i) for i in range(1000, 1201)))
    t.advance(1.0, 10)
    t.advance(1.0, 10)
    off = [fields(x) for x in diag_lines(t.logs(), "TRAIN")]
    check("TRAIN: over 200 trains switches off, said once",
          len(off) == 1 and off[0].get("ev") == "off" and off[0].get("trains") == "201", off)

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
        "cons.lua: CONU COST at the call": ('pcall(costLog, uok and "called" or "rejected")', "cons.lua"),
        "cons.lua: CONU COST at the landing": ('pcall(CM.expectedEditCost[key], "landed", id)', "cons.lua"),
        "hash.lua: id markers": ("CM.diagWorldIds = {", "hash.lua"),
        "hash.lua: train list": ("CM.diagRailIds = ids", "hash.lua"),
    }
    for name, (needle, f) in sites.items():
        check("hook: " + name, needle in src(f))
    # the COST line comes BEFORE the transfer at both balance-delta sites
    cons = src("cons.lua")
    check("cons.lua: COST before the transfer",
          cons.index("diagCostDecision") < cons.index('CM.cmTransferCost(ocid, bal0 - nowBal'))
    ls = LOCKSTEP.read_text(encoding="utf-8")
    check("HDR: written by the sim's update, never by detectInstance (the GUI state runs that)",
          "diagHeader" not in src("io.lua")
          and ls.index("\t\tupdate = function()") < ls.index("pcall(CM.diagHeader)") < ls.index("guiUpdate = function()"))
    check("hook: lockstep.lua P and W at the hash stamp", "pcall(CM.diagWorldStamp, stamp, now)" in ls)
    check("hook: lockstep.lua TRAIN tick", "pcall(CM.diagTrainTick)" in ls)
    check("hook: lockstep.lua TS at the hash stamp",
          ls.index("local h, detail = worldHash(now)") < ls.index("pcall(CM.diagTrainStamp, stamp, now)"))
    check("boot order: io < diag < companies",
          ls.index('CM.boot("mp.io")') < ls.index('CM.boot("mp.diag")') < ls.index('CM.boot("mp.companies")'))

    print()
    if fails:
        print(f"{len(fails)} FAILED")
        sys.exit(1)
    print("all passed")


if __name__ == "__main__":
    main()
