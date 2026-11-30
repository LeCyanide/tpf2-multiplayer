-- station_fee_probe.lua -- find where the engine keeps a line's profit and a
-- station's maintenance (station usage fees, docs/SHARED_INFRA.md).
--
-- Run it with tools/station_fee_probe.py, which turns this file into one EVAL
-- line in your inject file. Needs eval_debug=1 in tpf2_slice.cfg. Writes
-- station_fee_probe.txt next to the other mod files (the data folder,
-- %LOCALAPPDATA%\tpf2mp\data) and logs "[ls-a] EVAL -> station fee probe: ..."
-- in the game's stdout.txt (docs/DEVELOPMENT.md, Logs).
--
-- It only READS: no command, no booking, nothing shipped to other players.
-- Comments must stay on lines of their own: the file is joined into one line.
--
-- sol2 usertypes refuse pairs() (docs/re/SCRIPT_API.md), so a userdata is
-- read by candidate member names; containers (vectors, maps) still iterate.
-- The candidates include the field names read out of the game binary:
-- ComponentType ACCOUNT, LOG_BOOK (name2log, times), MAINTENANCE_COST,
-- BUILD_COST, TRANSPORT_HISTORY (samples), Account (minimumLoan, maximumLoan,
-- journal), the journal categories (income, maintenance, acquisition,
-- construction, interest, loan, _sum).
-- Every entity id is checked before use: a nil or negative id is a native
-- assert that pcall cannot stop.
local out = {}
local function w(s) out[#out + 1] = tostring(s) end
local NAMES = { "income", "profit", "revenue", "cost", "costs", "maintenance", "maintenanceCost", "buildCost", "bulldozeCost", "acquisition", "construction", "interest", "other", "_sum", "sum", "total", "value", "values", "amount", "balance", "loan", "money", "journal", "minimumLoan", "maximumLoan", "name2log", "times", "samples", "data", "log", "logs", "entries", "lastYear", "thisYear", "year", "month", "time", "type", "category", "carrier", "entity", "entity0", "entity1", "player", "line", "stopIndex", "state", "purchaseTime", "price", "defaultPrice", "vehicleInfo", "waitingTime", "stations", "stationGroup", "fileName", "frequency", "itemsTransported", "itemsLoaded", "itemsUnloaded", "count", "first", "second" }
local CAP = 80
local MAXD = 5
local function valid(id) return type(id) == "number" and id >= 0 end
local function dump(label, v, depth, seen)
  depth = depth or 0
  seen = seen or {}
  local ind = string.rep("  ", depth)
  local tv = type(v)
  if tv ~= "table" and tv ~= "userdata" then w(ind .. label .. " = " .. tostring(v) .. " (" .. tv .. ")"); return end
  if seen[v] then w(ind .. label .. " = <seen>"); return end
  seen[v] = true
  w(ind .. label .. " : " .. tv .. " " .. tostring(v))
  if depth >= MAXD then w(ind .. "  (depth cap)"); return end
  local list = {}
  local okP, errP = pcall(function()
    for k, x in pairs(v) do
      list[#list + 1] = { k, x }
      if #list >= CAP then break end
    end
  end)
  if okP then
    if #list == 0 then w(ind .. "  (empty)") end
    for _, kx in ipairs(list) do dump(tostring(kx[1]), kx[2], depth + 1, seen) end
    if #list >= CAP then w(ind .. "  ... capped at " .. CAP) end
    return
  end
  local n = nil
  pcall(function() n = #v end)
  if n then
    w(ind .. "  #=" .. tostring(n))
    for i = 1, math.min(n, 3) do
      local okI, x = pcall(function() return v[i] end)
      if okI then dump("[" .. i .. "]", x, depth + 1, seen) end
    end
    if n > 3 then
      local okL, x = pcall(function() return v[n] end)
      if okL then dump("[" .. n .. "] (last)", x, depth + 1, seen) end
    end
  end
  local found = 0
  for _, name in ipairs(NAMES) do
    local okN, x = pcall(function() return v[name] end)
    if okN and x ~= nil then
      found = found + 1
      dump("." .. name, x, depth + 1, seen)
    end
  end
  if found == 0 and not n then w(ind .. "  (pairs refused: " .. tostring(errP) .. "; no candidate name matched)") end
end
local function try(label, f)
  local ok, res = pcall(f)
  if ok then dump(label, res) else w(label .. " FAILED: " .. tostring(res)) end
  return ok and res or nil
end
local CTS = { "ACCOUNT", "LOG_BOOK", "MAINTENANCE_COST", "BUILD_COST", "TRANSPORT_HISTORY", "PLAYER_OWNED", "PLAYER", "LINE", "TRANSPORT_VEHICLE", "CONSTRUCTION", "STATION", "STATION_GROUP" }
local function comps(label, e)
  if not valid(e) then w(label .. ": no valid id (" .. tostring(e) .. ")"); return end
  w("-- components of " .. label .. " " .. tostring(e))
  local has = {}
  for _, ct in ipairs(CTS) do
    local okT, id = pcall(function() return api.type.ComponentType[ct] end)
    if not okT or id == nil then
      w(label .. " " .. ct .. ": no such ComponentType")
    else
      local ok, c = pcall(function() return api.engine.getComponent(e, id) end)
      if not ok then w(label .. " " .. ct .. " FAILED: " .. tostring(c))
      elseif c ~= nil then has[#has + 1] = ct; dump(label .. " " .. ct, c) end
    end
  end
  w(label .. " has: " .. table.concat(has, ", "))
  try("getEntity(" .. label .. ")", function() return game.interface.getEntity(e) end)
end

w("== game.interface functions")
pcall(function()
  local names = {}
  for k in pairs(game.interface) do names[#names + 1] = tostring(k) end
  table.sort(names)
  w(table.concat(names, ", "))
end)

local player = nil
pcall(function() player = api.engine.util.getPlayer() end)
w("== player " .. tostring(player))
local t = nil
pcall(function() t = game.interface.getGameTime() end)
dump("getGameTime", t)
try("getDateFromNowPlusOffsetDays(0)", function() return game.interface.getDateFromNowPlusOffsetDays(0) end)
comps("player", player)

w("== journal (the company's money by category)")
local now = 0
pcall(function() now = t.time end)
local nowMs = math.floor((tonumber(now) or 0) * 1000)
local earlier = math.max(0, nowMs - 2190000)
try("getPlayerJournal(0, nowMs)", function() return game.interface.getPlayerJournal(0, nowMs) end)
try("getPlayerJournal(0, nowMs, true)", function() return game.interface.getPlayerJournal(0, nowMs, true) end)
try("getPlayerJournal(earlier, nowMs, false)", function() return game.interface.getPlayerJournal(earlier, nowMs, false) end)
try("getPlayerJournal(0, now)", function() return game.interface.getPlayerJournal(0, now) end)
if valid(player) then try("getPlayerJournal(0, nowMs, player)", function() return game.interface.getPlayerJournal(0, nowMs, player) end) end

local lines = {}
pcall(function() lines = api.engine.system.lineSystem.getLines() or {} end)
local nLines = 0
pcall(function() nLines = #lines end)
w("== lines: " .. tostring(nLines))
local withBuilding = nil
local vehDone = 0
for i = 1, math.min(nLines, 30) do
  local line = lines[i]
  if valid(line) then
    local nm = "?"
    pcall(function() nm = api.engine.getComponent(line, api.type.ComponentType.NAME).name end)
    local vehicles = {}
    pcall(function() vehicles = api.engine.system.transportVehicleSystem.getLineVehicles(line) or {} end)
    local nv = 0
    pcall(function() nv = #vehicles end)
    w("line " .. tostring(line) .. " '" .. tostring(nm) .. "' vehicles=" .. tostring(nv))
    if i <= 3 then comps("line " .. tostring(line), line) end
    if vehDone < 2 and nv > 0 then
      vehDone = vehDone + 1
      comps("vehicle " .. tostring(vehicles[1]) .. " of line " .. tostring(line), vehicles[1])
    end
    if not withBuilding then
      pcall(function()
        local lc = api.engine.getComponent(line, api.type.ComponentType.LINE)
        for s = 1, #lc.stops do
          local sg = lc.stops[s].stationGroup
          local gc = valid(sg) and api.engine.getComponent(sg, api.type.ComponentType.STATION_GROUP) or nil
          local st = gc and gc.stations and gc.stations[1] or nil
          local con = valid(st) and api.engine.system.streetConnectorSystem.getConstructionEntityForStation(st) or nil
          if valid(con) then withBuilding = { line = line, sg = sg, st = st, con = con }; break end
        end
      end)
    end
  end
end

w("== a station building used by a line")
if withBuilding then
  w("line " .. tostring(withBuilding.line) .. " -> stationGroup " .. tostring(withBuilding.sg) .. " -> station " .. tostring(withBuilding.st) .. " -> construction " .. tostring(withBuilding.con))
  comps("stationGroup", withBuilding.sg)
  comps("station", withBuilding.st)
  comps("construction", withBuilding.con)
else
  w("none of the first 30 lines stops at a station building (only roadside stops?)")
end

local text = table.concat(out, "\n")
local base = os.getenv("TPF2MP_DATADIR") or ((os.getenv("LOCALAPPDATA") or ".") .. "/tpf2mp/data")
local f = io.open(base .. "/station_fee_probe.txt", "w")
if f then f:write(text, "\n"); f:close() end
return "station fee probe: " .. #out .. " lines -> " .. base .. "/station_fee_probe.txt" .. (f and "" or " (COULD NOT WRITE)")
