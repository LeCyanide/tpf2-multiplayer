"""Exercise real VBUY replay with offset depot geometry and stale construction keys.

Lua 5.2, mocked engine boundary; no installation or game commands.
"""
from pathlib import Path
import os
import re
import lupa.lua52 as lupa

ROOT = Path(__file__).resolve().parents[1]
source = Path(os.environ.get("TPF2_VEHICLES_LUA", ROOT / "mod/mp_lockstep_1/res/scripts/mp/vehicles.lua")).read_text(encoding="utf-8")


BAL_AFTER = re.search(r"^function CM\.cmBalAfter\(.*?^end$", (ROOT / "mod/mp_lockstep_1/res/scripts/mp/companies.lua")
                      .read_text(encoding="utf-8"), re.S | re.M).group(0)


def runtime():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.globals().SOURCE = source
    # the REAL CM.cmBalAfter
    lua.execute("function BAL_AFTER(CM) " + BAL_AFTER + " return CM.cmBalAfter end")
    return lua.execute(r'''
local world, nearby, all, sent, logs = {}, {}, {}, {}, {}
local scans = 0
local buySuccess = true
local CM = {consByKey={}, ticks=10, cmMode="coop"}
local K = {INSTANCE="a", STRICT_OPS={VBUY=true, VLINE=true}}
function CM.conKey(x,y) return string.format("%.1f/%.1f",x,y) end
function CM.gameTime() return 100 end
function CM.stepOf(t) return math.floor(t*5+0.5) end
api = {
  type = {ComponentType={CONSTRUCTION=1}},
  engine = {
    entityExists=function(id) assert(type(id)=="number" and id>=0); return world[id]~=nil end,
    getComponent=function(id,t) assert(type(id)=="number" and id>=0); return world[id] end,
    util={getPlayer=function() return 1 end},
  },
  cmd = {
    make={buyVehicle=function(who,depot,config) return {who=who,depot=depot} end,
          setLine=function(v,l,s) return {vehicle=v,line=l,stop=s} end},
    sendCommand=function(cmd,cb) sent[#sent+1]=cmd; cb({resultEntity=700},not cmd.line and buySuccess) end,
  },
}
game={interface={getEntities=function(area)
  if area.radius==6 then return nearby end
  scans=scans+1; return all
end}}
assert(load(SOURCE,"@vehicles.lua"))()(CM,K,function(s) logs[#logs+1]=s end)
-- Configuration decoding is covered elsewhere; exercise actual depot resolution,
-- strict-origin replay, command submission and callback here.
CM.buildVehConfig=function() return {},1 end
local H={CM=CM}
function H.add(id,file,x,y,child,near)
  world[id]={fileName=file,transf={[13]=x,[14]=y},depots=child and {child} or {}}
  all[#all+1]=id
  if near then nearby[#nearby+1]=id end
end
function H.cache(id) CM.consByKey[CM.conKey(10,20)]={id=id} end
function H.remove(id) world[id]=nil end
function H.buy(origin,armed,file,x,y)
  CM.execVBuy({op="VBUY",origin=origin or "a",armed=armed or 1,seq=#sent+1,at=100,x=x or 10,y=y or 20,file=file or "depot/train.con"})
end
function H.buySuccess(yes) buySuccess=yes end
function H.count() return #sent end
function H.target() return sent[#sent] and sent[#sent].depot end
function H.scans() return scans end
function H.logs() return table.concat(logs,"\n") end
function H.assign(stop)
  CM.primedVeh[700]=true
  world[800]={stops={{},{}}}
  K.VLINE_RETRY_STEPS=5
  CM.lineIdFor=function(key) return key=="b:32" and 800 or nil end
  CM.execVehCmd({op="VLINE",origin="a",armed=1,seq=4,at=100,key="s:700",line="b:32",stop=stop})
end
-- a buy for company 1 on a game that plays company 2 (player 1); returns what was moved
function H.companyBuy(refused, drift)
  local bal, moved, log2 = { [1]=100000, [2]=0 }, 0, {}
  CM.cmMode, CM.cmMyCompany, CM.cmCompanyPid = "companies", 2, { [1]=2, [2]=1 }
  CM.cmEnsure=function() end
  CM.cmBalance=function(pid) return bal[pid] end
  CM.cmBalAfter=BAL_AFTER(CM)
  CM.cmReassignEntity=function() end
  CM.cmTransferCost=function(cid, cost) log2[#log2+1]=cost; if cost > 0 then moved=moved+cost end end
  H.companyBuyLog=function() return table.concat(log2, ",") end
  api.type.ComponentType.TRANSPORT_VEHICLE=2
  api.type.enum={TransportVehicleState={IN_DEPOT=1}}
  api.engine.system={transportVehicleSystem={getVehiclesWithState=function() return {700} end}}
  world[700]={depot=101}
  api.cmd.sendCommand=function(cmd,cb)
    local ok = not (refused and cmd.who == 2)
    if ok then bal[cmd.who]=bal[cmd.who]-5000 end
    cb({resultEntity=700}, ok)
  end
  CM.execVBuy({op="VBUY",origin="b",armed=1,seq=9,at=100,x=10,y=20,file="depot/train.con",company=1})
  bal[1]=bal[1]+drift
  CM.pollVehKeys()
  assert(CM.vehKeyOf[700] == "b:9", "the vehicle was never keyed")
  return moved
end
function H.stop() return sent[#sent] and sent[#sent].stop end
return H
''')


def check(label, fn):
    fn()
    print("ok  " + label)


def offset():
    h = runtime()
    h.add(100, "depot/train.con", 10, 20, 101, False)
    h.buy()
    assert h.count() == 1 and h.target() == 101, h.logs()
    scans = h.scans()
    h.buy("b")
    assert h.count() == 2 and h.scans() == scans, h.logs()


def stale():
    for file, x, y, child in [("depot/road.con", 10, 20, 201), ("depot/train.con", 15, 20, 201), ("depot/train.con", 10, 20, None)]:
        h = runtime()
        h.add(200, file, x, y, child, True)
        h.cache(200)
        h.add(100, "depot/train.con", 10, 20, 101, False)
        h.buy()
        assert h.count() == 1 and h.target() == 101, h.logs()


def nearby_order():
    h = runtime()
    h.add(200, "depot/road.con", 10, 20, 201, True)
    h.add(300, "depot/train.con", 11, 20, 301, True)
    h.add(100, "depot/train.con", 10, 20, 101, True)
    h.buy()
    assert h.target() == 101 and h.scans() == 0, h.logs()


def invalid():
    for cache in [None, -1, 999]:
        h = runtime()
        if cache is not None:
            h.cache(cache)
        h.add(100, "depot/train.con", 11, 20, 101, False)
        h.buy()
        assert h.count() == 0, h.logs()
    h = runtime()
    h.add(100, "depot/train.con", 10, 20, 101, False)
    h.add(200, "depot/train.con", 10, 20, 201, False)
    h.buy()
    assert h.count() == 0, "ambiguous depot must not depend on local enumeration order"


def replacement():
    h = runtime()
    h.add(100, "depot/train.con", 10, 20, 101, False)
    h.buy()
    h.remove(100)
    h.add(200, "depot/train.con", 10, 20, 201, False)
    h.buy()
    assert h.count() == 2 and h.target() == 201, h.logs()


def uncancelled():
    h = runtime()
    h.add(100, "depot/train.con", 10, 20, 101, True)
    h.buy("a", 0)
    assert h.count() == 0 and h.scans() == 0, h.logs()


def wire_rounding():
    # A float32 depot position just past a .x5 boundary: "%.1f" of the engine's value is
    # -1779.6, of the "%.4f" wire value -1779.5. A player's road depot sat exactly there
    # (2026-11-22) and every buy at it failed on the other machine.
    import struct
    fx = struct.unpack("f", struct.pack("f", -1779.55))[0]
    fy = struct.unpack("f", struct.pack("f", 2682.4485))[0]
    wx, wy = float("%.4f" % fx), float("%.4f" % fy)
    assert "%.1f" % fx != "%.1f" % wx, "the case must actually flip the key"
    h = runtime()
    h.add(100, "depot/road.con", fx, fy, 101, True)
    h.buy("b", 1, "depot/road.con", wx, wy)
    assert h.count() == 1 and h.target() == 101, h.logs()
    # still the same position only: a same-file depot 0.5 m away is not it
    h = runtime()
    h.add(100, "depot/road.con", fx + 0.5, fy, 101, True)
    h.buy("b", 1, "depot/road.con", wx, wy)
    assert h.count() == 0, h.logs()


def assignment_diagnostic():
    for requested, actual in [(-1, 0), (1, 1)]:
        h = runtime()
        h.assign(requested)
        assert h.count() == 1 and h.stop() == actual, h.logs()
        assert f"line=b:32 stop={actual} requestedStop={requested} success=false" in h.logs(), h.logs()
        if requested < 0:
            assert len(h.CM.retryQueue) == 1 and h.CM.retryQueue[1].autoStop == 1
        else:
            assert h.CM.retryQueue is None, "explicit stop must not fall back"


def company_buy_cost():
    # company 1 buys on company 2's game. Our wallet moves by 900 between the buy and the
    # step the vehicle gets its key: neither that income nor that cost is the price.
    for refused, drift, want in [(False, -900, 0), (False, 900, 0), (True, 900, 5000), (True, -900, 5000)]:
        h = runtime()
        h.add(100, "depot/train.con", 10, 20, 101, True)
        assert h.companyBuy(refused, drift) == want, (refused, drift, h.companyBuyLog(), h.logs())


if __name__ == "__main__":
    for name, test in [("offset geometry, origin and peer, cached batch", offset),
                       ("stale/reused registry entry", stale), ("nearby order and position/type filtering", nearby_order),
                       ("missing, invalid and ambiguous depot", invalid), ("replacement invalidates cache", replacement),
                       ("uncancelled origin never buys twice", uncancelled),
                       ("a position the wire rounds across a 0.1 m key still finds its depot", wire_rounding),
                       ("a company's buy moves its price and nothing else", company_buy_cost),
                       ("line failure records destination and preserves explicit stop", assignment_diagnostic)]:
        check(name, test)
