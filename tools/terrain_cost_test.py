"""Who pays for a terrain edit or an asset stroke in companies mode, on Lua 5.2, no game.

terrain.lua and assets.lua sent the replay with ctx.player = the local human player, and
the engine charges ctx.player: every edit cost company 1 on Ada's machine and company 2
on Bob's, whoever made it (Dec 12 and Dec 23 wallets). Runs the real modules on two
machines whose fake engine charges ctx.player, as it does for roads.

    python tools/terrain_cost_test.py
"""
import os
import sys

from company_harness import MP, TOWN, Machine, Session, check, fails, same_company_state

ROSTER = {"a": "Ada", "b": "Bob"}
A = Machine("a", "7656100000000001", "Ada", ROSTER, chip=1)
B = Machine("b", "7656100000000002", "Bob", ROSTER, chip=2)
s = Session([A, B])


def src(name):
    with open(os.path.join(MP, name), encoding="utf-8") as f:
        return f.read()


for m in (A, B):
    m.world({100: {"balance": 10_000_000}}, TOWN, 100)
    m.boot()
    m.join()
s.pump()
for m in (A, B):
    for cid in (1, 2):
        m.cm().cmBookJournal(m.holdings(cid)[3], 5_000_000, 0)
    m.L.execute("""local T, diag, terrain, assets = ...
      local log = function(s) T.logs[#T.logs + 1] = s end
      for _, code in ipairs({ diag, terrain, assets }) do assert(load(code))()(T.CM, T.K, log) end
      api.type.Context.new = function() return {} end
      api.cmd.make.buildProposal = function(sp, ctx) return { op = "carrier", player = ctx.player } end
      -- the first proposal of a replay carries the grids and costs money; the marker is empty
      local send = api.cmd.sendCommand
      api.cmd.sendCommand = function(cmd, cb)
        if cmd.op ~= "carrier" then return send(cmd, cb) end
        if T.cost > 0 then
          local p = T.W.players[cmd.player]
          p.balance = p.balance - T.cost
          T.cost = 0
        end
        cb({}, true)
      end""", m.T, src("diag.lua"), src("terrain.lua"), src("assets.lua"))


def edit(origin, cost, skip=False, op="TERRAIN", company=None):
    for m in (A, B):
        run = m.L.eval("""function(T, op, origin, company, cost, skip)
          T.cost = cost
          -- skipOrigin: the edit already ran natively there, and the engine charged the human
          if skip and origin == T.K.INSTANCE then
            local p = T.W.players[T.W.human]; p.balance = p.balance - cost end
          local c = { op = op, seq = 7, origin = origin, company = company, n = 3, d = "AAAA", skipOrigin = skip and 1 or nil }
          if op == "TERRAIN" then T.CM.execTerrain(c) else T.CM.execAssets(c) end
        end""")
        run(m.T, op, origin, company or (1 if origin == "a" else 2), cost, skip)


def wallets():
    return [[m.holdings(c)[1] for c in (1, 2)] for m in (A, B)]


check("the two games play different companies", A.cm().cmMyCompany == 1 and B.cm().cmMyCompany == 2)
for op in ("TERRAIN", "ASSETS"):
    for skip in (False, True):
        for origin, payer in (("a", 0), ("b", 1)):
            before = wallets()
            edit(origin, 574_055, skip, op)
            after = wallets()
            what = f"{op} from {origin}" + (", native on its own game" if skip else "")
            paid = [[b - a for b, a in zip(x, y)] for x, y in zip(before, after)]
            want = [574_055 if i == payer else 0 for i in (0, 1)]
            check(f"{what}: company {payer + 1} pays on both machines", paid == [want, want], str(paid))
            same_company_state(s, what, (1, 2))

logs = "\n".join(B.T.logs.values())
check("a COST line names the payer: nothing left our wallet on the other machine",
      "DIAG COST op=TERRAIN key=7 id=nil origin_co=1 me_co=2" in logs and "delta=574055 me_delta=0 action=charged" in logs, logs[-400:])

edit("a", 0, company=9)
check("a company with no player here: the edit is still applied, and the log says who paid",
      "TERRAIN seq=7: charged to our own company" in "\n".join(B.T.logs.values())
      and list(B.T.logs.values())[-1].endswith("carrier sent=true (the grid file is still unread after sendCommand)"),
      list(B.T.logs.values())[-1])
for m in (A, B):
    m.cm().cmMode = "coop"
before = [m.L.eval("function(T) return T.W.players[T.W.human].balance end")(m.T) for m in (A, B)]
edit("b", 1000)
after = [m.L.eval("function(T) return T.W.players[T.W.human].balance end")(m.T) for m in (A, B)]
check("co-op: the shared player pays", [x - y for x, y in zip(before, after)] == [1000, 1000])

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
