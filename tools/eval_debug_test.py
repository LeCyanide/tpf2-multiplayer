"""EVAL in the shipped inject reader runs only as a local debug switch.

Peer lines land in tpf2_events_<letter>.txt and onLine never loads a chunk.
pollInject reads lockstep_inject_<letter>.txt, which the local slice and this
machine's own GUI write. The EVAL arm used to run whatever was appended there.
It now runs only when eval_debug=1 (CM.cfgFlag, off by default).

    python tools/eval_debug_test.py
"""
from pathlib import Path

import lupa.lua52 as lupa

REPO = Path(__file__).resolve().parents[1]
INJECT = (REPO / "mod/mp_lockstep_1/res/scripts/mp/inject.lua").read_text(encoding="utf-8")
NET = (REPO / "mod/mp_lockstep_1/res/scripts/mp/net.lua").read_text(encoding="utf-8")

# The events reader has no arm that compiles a line. The only arbitrary chunk
# in the shipped mod's inject path is the EVAL branch, and it is gated.
assert 'elseif o == "EVAL"' in INJECT
assert 'CM.cfgFlag("eval_debug", false)' in INJECT
assert "loadstring" not in NET
on_line = NET.split("local function onLine(line)", 1)[1].split("\nfunction CM.pollEvents()", 1)[0]
assert "EVAL" not in on_line
assert "K.EVENTS_FILE" in NET and "K.INJECT_FILE" not in NET.split("function CM.pollEvents()", 1)[1].split("\nfunction ", 1)[0]

fails = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (("  (%s)" % extra) if extra else ""))
    if not cond:
        fails.append(name)


def world(flag):
    L = lupa.LuaRuntime(unpack_returned_tuples=True)
    g = L.globals()
    g.INJECT_SRC = INJECT
    g.FLAG = flag
    L.execute(r'''
LOGS, DATA, RAN = {}, nil, nil
CM = { ticks = 10, peerSeen = true, injectOffset = 0, pendingLineCreates = {}, actionsHeld = {} }
K = { INSTANCE = "b", INJECT_FILE = "mem://inject" }
CM.readFrom = function(_, off) local d = DATA; DATA = nil; return d, (off or 0) + (d and #d or 0) end
CM.cfgFlag = function(key, default)
  if key == "eval_debug" then return FLAG and true or false end
  return default
end
assert(load(INJECT_SRC, "@inject.lua"))()(CM, K, function(msg) LOGS[#LOGS + 1] = tostring(msg) end)
function feed(text) DATA = text; CM.pollInject() end
function logged(t)
  for _, l in ipairs(LOGS) do if l:find(t, 1, true) then return true end end
  return false
end
function reset() LOGS = {}; RAN = nil end
''')
    return g


print("== off by default: an appended chunk does not run")
off = world(False)
off.feed("EVAL RAN = 42; return RAN\n")
check("the chunk did not run", off.RAN is None, str(off.RAN))
check("the ignore is logged", off.logged("EVAL ignored"))
check("no result was logged", not off.logged("EVAL ->"))

print("== eval_debug=1: the same local line runs and is logged")
on = world(True)
on.feed("EVAL RAN = 42; return RAN\n")
check("the chunk ran", on.RAN == 42, str(on.RAN))
check("the result is logged", on.logged("EVAL -> 42"))

print("== a peer-shaped events line is not this reader")
# pollInject only understands the inject file. Feeding an events opcode does
# not compile it, flag or no flag.
on.reset()
on.feed("LSCMD op=EVAL at=1.0000 origin=a seq=1 chunk=RAN\n")
check("an events line is not executed as EVAL", on.RAN is None and not on.logged("EVAL ->"), str(on.RAN))

if fails:
    print("FAILED: " + ", ".join(fails))
    raise SystemExit(1)
print("PASS: EVAL runs only from the local inject file, and only with eval_debug on")
