-- station_fee_probe.lua -- find where the engine keeps a line's profit and a
-- station's maintenance (station usage fees, docs/SHARED_INFRA.md).
--
-- Run it with tools/station_fee_probe.py, which turns this file into one EVAL
-- line in your inject file. Needs eval_debug=1 in tpf2_slice.cfg. Writes
-- station_fee_probe.txt next to the other mod files (the data folder,
-- %LOCALAPPDATA%\tpf2mp\data) and logs "EVAL -> station fee probe: ..." in
-- lockstep_<letter>.log.
--
-- It only READS: no command, no booking, nothing shipped to other players.
-- Comments must stay on lines of their own: the file is joined into one line.
local out = {}
local function w(s) out[#out + 1] = tostring(s) end
local function dump(label, v, depth, seen)
  depth = depth or 0
  seen = seen or {}
  local ind = string.rep("  ", depth)
  local tv = type(v)
  if tv ~= "table" and tv ~= "userdata" then w(ind .. label .. " = " .. tostring(v) .. " (" .. tv .. ")"); return end
  if seen[v] then w(ind .. label .. " = <seen>"); return end
  seen[v] = true
  w(ind .. label .. " : " .. tv .. " " .. tostring(v))
  if depth >= 3 then return end
  local n = 0
  local ok, err = pcall(function()
    for k, x in pairs(v) do
      n = n + 1
      if n > 60 then w(ind .. "  ... more"); break end
      dump(tostring(k), x, depth + 1, seen)
    end
  end)
  if not ok then w(ind .. "  (pairs failed: " .. tostring(err) .. ")") end
end
local function try(label, f)
  local ok, res = pcall(f)
  if ok then dump(label, res) else w(label .. " FAILED: " .. tostring(res)) end
  return ok and res or nil
end

w("== component types whose name hints at money")
pcall(function()
  local names = {}
  for k, x in pairs(api.type.ComponentType) do
    local up = tostring(k):upper()
    if up:find("COST") or up:find("MAINT") or up:find("INCOME") or up:find("PROFIT") or up:find("ACCOUNT") or up:find("JOURNAL") or up:find("MONEY") or up:find("STAT") or up:find("LINE") then names[#names + 1] = tostring(k) .. "=" .. tostring(x) end
  end
  table.sort(names)
  w(table.concat(names, ", "))
end)

w("== game.interface functions")
pcall(function()
  local names = {}
  for k in pairs(game.interface) do names[#names + 1] = tostring(k) end
  table.sort(names)
  w(table.concat(names, ", "))
end)

w("== api.engine.system members")
pcall(function()
  local names = {}
  for k in pairs(api.engine.system) do names[#names + 1] = tostring(k) end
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
try("getEntity(player)", function() return game.interface.getEntity(player) end)

w("== journal (the company's money by category)")
try("getPlayerJournal(0, now, player)", function() return game.interface.getPlayerJournal(0, (t and t.time or 0) * 1000, player) end)
try("getPlayerJournal(player)", function() return game.interface.getPlayerJournal(player) end)
try("getPlayerJournal()", function() return game.interface.getPlayerJournal() end)

local lines = {}
pcall(function() lines = api.engine.system.lineSystem.getLines() end)
local nLines = 0
pcall(function() nLines = #lines end)
w("== lines: " .. tostring(nLines))
local line = nLines > 0 and lines[1] or nil
if line then
  try("getEntity(line " .. tostring(line) .. ")", function() return game.interface.getEntity(line) end)
  try("LINE component", function() return api.engine.getComponent(line, api.type.ComponentType.LINE) end)
  try("lineSystem.getLineStops", function() return api.engine.system.lineSystem.getLineStops(line) end)
  local vehicles = nil
  vehicles = try("transportVehicleSystem.getLineVehicles", function() return api.engine.system.transportVehicleSystem.getLineVehicles(line) end)
  local veh = nil
  pcall(function() if vehicles and #vehicles > 0 then veh = vehicles[1] end end)
  if veh then
    try("getEntity(vehicle " .. tostring(veh) .. ")", function() return game.interface.getEntity(veh) end)
    try("TRANSPORT_VEHICLE component", function() return api.engine.getComponent(veh, api.type.ComponentType.TRANSPORT_VEHICLE) end)
  end
  local sg = nil
  pcall(function() sg = api.engine.getComponent(line, api.type.ComponentType.LINE).stops[1].stationGroup end)
  if sg then
    try("getEntity(stationGroup " .. tostring(sg) .. ")", function() return game.interface.getEntity(sg) end)
    local gc = try("STATION_GROUP component", function() return api.engine.getComponent(sg, api.type.ComponentType.STATION_GROUP) end)
    local st = nil
    pcall(function() st = gc.stations[1] end)
    if st then
      try("getEntity(station " .. tostring(st) .. ")", function() return game.interface.getEntity(st) end)
      local con = nil
      pcall(function() con = api.engine.system.streetConnectorSystem.getConstructionEntityForStation(st) end)
      w("construction of the station: " .. tostring(con))
      if con and con >= 0 then
        try("getEntity(construction " .. tostring(con) .. ")", function() return game.interface.getEntity(con) end)
        try("CONSTRUCTION component", function() return api.engine.getComponent(con, api.type.ComponentType.CONSTRUCTION) end)
        try("MAINTENANCE_COST component", function() return api.engine.getComponent(con, api.type.ComponentType.MAINTENANCE_COST) end)
      end
    end
  end
end

local text = table.concat(out, "\n")
local base = os.getenv("TPF2MP_DATADIR") or ((os.getenv("LOCALAPPDATA") or ".") .. "/tpf2mp/data")
local f = io.open(base .. "/station_fee_probe.txt", "w")
if f then f:write(text, "\n"); f:close() end
return "station fee probe: " .. #out .. " lines -> " .. base .. "/station_fee_probe.txt" .. (f and "" or " (COULD NOT WRITE)")
