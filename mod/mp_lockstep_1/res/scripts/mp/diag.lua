-- mp/diag.lua -- DIAG lines: parseable desync diagnostics, compared OFFLINE
--
-- Every line is "DIAG <KIND> key=value key=value ...", one per event, written to
-- stdout (through log, so it sits in context with the prose) AND appended to
-- <data>/mp_diag_<letter>.log. The side file matters: stdout is buffered until
-- the game exits and is lost on a crash, while a *.log in the data folder is
-- flushed per line and moved into the next start's "-previous" archive
-- (native/src/logarchive.h), so each archive holds exactly one session's file.
--
-- Nothing here goes over the wire and nothing changes the simulation: each side
-- logs its own values and the two logs are lined up afterwards. Values never hold
-- spaces ("_" replaces them), nil prints as "nil", lists use ";" between items.
--
-- Kinds (docs/TESTING.md, "DIAG lines"):
--   HDR   once per script load: mod version, side, peer, mode, switches
--   COST  every replayed build another company paid for: the inputs to the cost
--         move and what was done (moved / skip_*)
--   LOC   an action applied at a different time on one side, or only locally:
--         LUPDATE_EARLY, LOAN_LOCAL, SWITCH
--   INJ   every inject-file read that returned data: offsets, bytes, lines,
--         a partial tail left, a held VBUY
--   VT    per hash stamp and peer: vehicle drift split by carrier (road/rail/tram/...)
--
-- Switch: diag_desync=0 in tpf2_slice.cfg turns all of it off (default on). Both
-- players should use the same setting; the HDR line repeats it.
--
-- Loaded from the game script as require("mp.diag")(CM, K, log). Body kept at
-- column 0 on purpose: tools/luacheck.py's use-before-define checks look at
-- column-0 declarations.
return function(CM, K, log)
K.DIAG_VERSION = 1

-- cfgFlag lives in stops.lua, which loads later; until then (and if the cfg
-- read ever fails) the default applies: on.
function CM.diagOn()
	if CM.diagForce ~= nil then return CM.diagForce end
	if not CM.cfgFlag then return true end
	local ok, on = pcall(CM.cfgFlag, "diag_desync", true)
	if not ok then return true end
	return on ~= false
end

function CM.diagVal(v)
	if v == nil then return "nil" end
	local t = type(v)
	if t == "number" then
		if v ~= v then return "nan" end
		if v == math.floor(v) and math.abs(v) < 1e15 then return string.format("%d", v) end
		return string.format("%.1f", v)
	end
	if t == "boolean" then return v and "1" or "0" end
	local s = tostring(v):gsub("%s+", "_")
	if s == "" then return "-" end
	return s
end

-- the game time now, to 0.1 (CM.gameTime is set by the game script; "?" before)
function CM.diagNow()
	local ok, t = pcall(function() return CM.gameTime and CM.gameTime() end)
	if ok and type(t) == "number" then return string.format("%.1f", t) end
	return "?"
end

-- CM.diag("COST", "op", "CONX", "key", key, ...): key/value pairs, in order;
-- now=<game time> is added at the end unless a "now" pair is given.
function CM.diag(kind, ...)
	if not CM.diagOn() then return end
	local parts = { "DIAG", tostring(kind) }
	local args = { ... }
	local n = select("#", ...)
	local hasNow = false
	for i = 1, n - 1, 2 do
		if args[i] == "now" then hasNow = true end
		parts[#parts + 1] = tostring(args[i]) .. "=" .. CM.diagVal(args[i + 1])
	end
	-- every line carries the game time, so callers need nothing but pcall(CM.diag, ...)
	if not hasNow then parts[#parts + 1] = "now=" .. CM.diagNow() end
	local line = table.concat(parts, " ")
	log(line)
	pcall(function()
		if not K.BASE then return end
		local f = io.open(K.BASE .. "mp_diag_" .. tostring(K.INSTANCE or "x") .. ".log", "a")
		if f then f:write(os.date("%H:%M:%S"), " ", line, "\n"); f:close() end
	end)
	return line
end

-- The installed release, from tpf2mp_version.txt in the game folder (the game
-- script's working directory, where tpf2_slice.cfg is read from too). The archive's
-- about.txt shows the version at the NEXT start, not the one that played.
function CM.diagModVersion()
	local v = "?"
	pcall(function()
		local f = io.open("tpf2mp_version.txt", "r")
		if not f then return end
		local s = f:read("*l")
		f:close()
		s = s and s:match("^%s*(%S+)")
		if s and #s > 0 and #s < 40 then v = s end
	end)
	return v
end

function CM.diagHeader()
	CM.diag("HDR", "v", K.DIAG_VERSION, "mod", CM.diagModVersion(), "side", K.INSTANCE or "?",
		"peer", K.PEER or "?", "mode", CM.cmMode or "?", "now", CM.diagNow(),
		"wall", os.date("%Y-%m-%dT%H:%M:%S"), "diag", CM.diagOn(),
		"watch_trains", CM.cfgFlag and CM.cfgFlag("watch_trains", false) or false)
end

-- A replayed build another company paid for. what: CON/VBUY/ROAD/...; ocid: the
-- company it belongs to; bal0/nowBal: our wallet at apply and now (nil when a read
-- failed or no snapshot was taken). Returns what cmTransferCost should be given.
-- action: moved | skip_no_snapshot | skip_nil_bal | skip_nonpositive | skip_same_co |
--         skip_not_companies
function CM.diagCostDecision(op, key, eid, ocid, bal0, nowBal, extra)
	local delta = (bal0 and nowBal) and (bal0 - nowBal) or nil
	local action
	if CM.cmMode ~= "companies" then action = "skip_not_companies"
	elseif not ocid then action = "skip_no_expected_co"
	elseif ocid == CM.cmMyCompany then action = "skip_same_co"
	elseif bal0 == nil and nowBal ~= nil then action = "skip_no_snapshot"
	elseif bal0 == nil or nowBal == nil then action = "skip_nil_bal"
	elseif delta <= 0 then action = "skip_nonpositive"
	else action = "moved" end
	CM.diag("COST", "op", op, "key", key, "id", eid, "origin_co", ocid, "me_co", CM.cmMyCompany,
		"me_pid", CM.cmCompanyPid and CM.cmCompanyPid[CM.cmMyCompany], "bal0", bal0, "bal_now", nowBal,
		"delta", delta, "action", action, "now", CM.diagNow(), "extra", extra)
	return action, delta
end

-- carrier names, upper case, as the vehicle records hand them back
function CM.diagCarrierName(c)
	if c == nil then return "unknown" end
	local s = tostring(c):upper()
	local names = { ["0"] = "ROAD", ["1"] = "RAIL", ["2"] = "TRAM", ["3"] = "AIR", ["4"] = "WATER" }
	return names[s] or s
end

-- Per-carrier drift for one VPOS comparison. rows: { {carrier=, d=}, ... }
function CM.diagVposTypes(stamp, o, rows)
	if not CM.diagOn() then return end
	local by, order = {}, {}
	for _, r in ipairs(rows) do
		local c = CM.diagCarrierName(r.carrier)
		local b = by[c]
		if not b then b = { n = 0, o1 = 0, o10 = 0, mx = 0, sum = 0 }; by[c] = b; order[#order + 1] = c end
		b.n = b.n + 1
		b.sum = b.sum + r.d
		if r.d > 1 then b.o1 = b.o1 + 1 end
		if r.d > 10 then b.o10 = b.o10 + 1 end
		if r.d > b.mx then b.mx = r.d end
	end
	table.sort(order)
	local parts = {}
	for _, c in ipairs(order) do
		local b = by[c]
		parts[#parts + 1] = string.format("%s:%d:%d:%d:%.1f:%.2f", c:lower(), b.n, b.o1, b.o10, b.mx, b.sum / b.n)
	end
	-- types = carrier:n:over1m:over10m:max:mean, ";" between carriers
	CM.diag("VT", "t", stamp, "vs", o, "types", table.concat(parts, ";"))
end
end
