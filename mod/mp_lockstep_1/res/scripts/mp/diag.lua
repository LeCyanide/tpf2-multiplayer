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
--   HDR   once per world load, from the sim: mod version, build id of the Lua
--         files, side, peer, mode, switches
--   COST  every replayed build another company paid for: the inputs to the cost
--         move and what was done (moved / skip_*); and every terrain edit, asset
--         stroke and station upgrade: what both companies' wallets did around it
--   LOC   an action applied at a different time on one side, or only locally:
--         LUPDATE_EARLY, LOAN_LOCAL, SWITCH
--   INJ   every inject-file read that returned data: offsets, bytes, lines,
--         a partial tail left, a held VBUY
--   VT    per hash stamp and peer: vehicle drift split by carrier (road/rail/tram/...)
--   TRAIN a train halted outside a station or depot (waiting at a signal, blocked)
--         and when it moved again, with the sim step
--   TS    per hash stamp: every train's halt state at that stamp's sim time
--   P     per hash stamp: people by state, and hashes of who they are and where to
--   W     per hash stamp: town buildings and the highest entity ids
--   (NTG  the town-growth seed and clock, printed by deterministic_script.lua)
--
-- Switch: diag_desync=0 in tpf2_slice.cfg turns all of it off (default on). Both
-- players should use the same setting; the HDR line repeats it. The train sampler
-- has its own cadence, diag_train_every=<updates> (default 10; 0 turns TRAIN off,
-- TS stays).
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

-- WHICH LUA IS INSTALLED: one hash over the mod's own files as they are on disk. The
-- release number cannot say: two sessions both read 0.7.1.101 with different code
-- (Dec 3 and Dec 12). tools/mod_build_id.py gives the same id for a git commit. Line
-- ends are ignored (a Windows checkout ships CRLF). "?" when a file cannot be read.
K.DIAG_FILES = {
	"action_sounds", "assets", "autosig_compat", "companies", "companies_gui", "cons", "conx",
	"cursors", "deterministic_script", "diag", "fences_compat", "geom", "hash", "inject", "io",
	"lines", "net", "pacing", "people", "preview_constructions", "previews", "resync", "roads",
	"sandbox", "shared_infra", "station_fees", "stats", "stops", "terrain", "vehicles", "waypoints",
}
function CM.diagBuildId()
	local id = "?"
	pcall(function()
		local root = "mods/mp_lockstep_1/res/"
		local paths = { root .. "config/game_script/lockstep.lua" }
		for _, name in ipairs(K.DIAG_FILES) do paths[#paths + 1] = root .. "scripts/mp/" .. name .. ".lua" end
		local texts = {}
		for i, p in ipairs(paths) do
			local f = assert(io.open(p, "rb"))
			texts[i] = f:read("*a"):gsub("\r", "")
			f:close()
		end
		id = CM.hashList(texts, "|")
	end)
	return id
end

function CM.diagHeader()
	if not CM.diagOn() then return end   -- before the file reads
	CM.diag("HDR", "v", K.DIAG_VERSION, "mod", CM.diagModVersion(), "build", CM.diagBuildId(), "side", K.INSTANCE or "?",
		"peer", K.PEER or "?", "mode", CM.cmMode or "?", "now", CM.diagNow(),
		"wall", os.date("%Y-%m-%dT%H:%M:%S"), "diag", CM.diagOn(),
		"watch_trains", CM.cfgFlag and CM.cfgFlag("watch_trains", false) or false,
		"train_every", CM.diagTrainEvery())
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

-- A build the engine charges straight to a company (no cost move by us): the wallets
-- of that company and of ours, from now until the returned writer is called with what
-- happened. delta = what co paid, me_delta = what we paid; when co is another company,
-- me_delta > 0 is a cost on the wrong wallet. A company's income in between is in there
-- too, so a small negative number is not a cost.
function CM.diagCostWatch(op, key, cid)
	if CM.cmMode ~= "companies" then return function() end end
	local function bal(co) return CM.cmBalance(CM.cmCompanyPid[co]) end
	local me = CM.cmMyCompany
	local co0, me0 = bal(cid), bal(me)
	return function(action, id)
		local co1, me1 = bal(cid), bal(me)
		CM.diag("COST", "op", op, "key", key, "id", id, "origin_co", cid, "me_co", me,
			"bal0", co0, "bal_now", co1, "delta", co0 and co1 and co0 - co1,
			"me_delta", me0 and me1 and me0 - me1, "action", action)
	end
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

-- ---------- train halts (TRAIN, TS) ----------
-- The Nov 30 / Dec 3 playtests: each player saw trains of both companies block
-- each other in their own game, while the logs had no train state at all
-- (watch_trains, the step-exact watcher in vehicles.lua, is off by default: it
-- reads every train's path on EVERY update). This is the always-on, cheaper cut:
--   * the train list comes from the world hash (CM.diagRailIds, hash.lua), so
--     there is no extra scan of every vehicle on the map;
--   * every diag_train_every updates (default 10, about 2 s at speed 1) each train
--     is read once: TRANSPORT_VEHICLE (state) and MOVE_PATH (speed, edge);
--   * a halt outside a station or depot (kind=route: a signal, a blocked block)
--     logs DIAG TRAIN ev=halt, and ev=go when it moves again, with the sim step
--     and how long it stood. Station dwells and depots are only counted (TS);
--   * at every hash stamp a fresh sample at that stamp's sim time logs DIAG TS:
--     counts, and every halted train as key:kind:steps. Both games sample the
--     same sim time there, so the two TS lines compare directly.
-- The sampler runs on update frames, not on sim steps, so a halt's step is the
-- first SAMPLE that saw it: up to diag_train_every updates late, differently on
-- each side. A halt shorter than that is missed. TS is the exact comparison.
-- Over 200 trains it switches itself off and says so.
K.DIAG_TRAIN_MAX = 200
CM.diagTrain = { last = {}, tick = -1e9, off = false }

function CM.diagTrainEvery()
	if not CM.cfgNum then return 10 end
	local ok, v = pcall(CM.cfgNum, "diag_train_every", 10)
	if not ok or type(v) ~= "number" then return 10 end
	return math.max(0, math.floor(v))
end

local TV_STATES = { "IN_DEPOT", "EN_ROUTE", "AT_TERMINAL", "GOING_TO_DEPOT" }
local function stateName(st)
	local name = nil
	pcall(function()
		local enum = api.type.enum.TransportVehicleState
		for _, nm in ipairs(TV_STATES) do
			local v = enum[nm]
			if v ~= nil and st == v then name = nm; return end
		end
	end)
	return name or tostring(st)
end

local function trainKey(vid)
	return (CM.vehKeyOf and CM.vehKeyOf[vid])
		or (CM.primedVeh and CM.primedVeh[vid] and ("s:" .. tostring(vid)))
		or ("id" .. tostring(vid))
end

-- one train, now: nil if it is not a rail vehicle (or gone)
local function readTrain(vid)
	local r = nil
	pcall(function()
		local tv = api.engine.getComponent(vid, api.type.ComponentType.TRANSPORT_VEHICLE)
		if not tv then return end
		local rail = api.type.enum.Carrier.RAIL
		if rail ~= nil and tv.carrier ~= nil and tv.carrier ~= rail then return end
		local state = stateName(tv.state)
		local speed, edge, idx, n = nil, nil, -1, 0
		pcall(function()
			local mp = api.engine.getComponent(vid, api.type.ComponentType.MOVE_PATH)
			if not mp then return end
			speed = mp.dyn and mp.dyn.speed or nil
			idx = mp.dyn and mp.dyn.pathPos and mp.dyn.pathPos.edgeIndex or -1
			local edges = mp.path and mp.path.edges
			n = edges and #edges or 0
			if edges and idx >= 0 and idx < n then edge = edges[idx + 1].edgeId.entity end
		end)
		local halted = speed ~= nil and speed <= 0.01
		local kind = "moving"
		if state == "IN_DEPOT" then kind = "depot"
		elseif speed == nil then kind = "unknown"
		elseif halted then kind = (state == "AT_TERMINAL") and "station" or "route" end
		r = { state = state, speed = speed, edge = edge, idx = idx, n = n, kind = kind }
	end)
	return r
end

local function posOf(vid)
	local x, y = nil, nil
	pcall(function()
		local e = game.interface.getEntity(vid)
		local p = e and e.position
		if p then x = math.floor((p[1] or p.x or 0) * 10 + 0.5) / 10; y = math.floor((p[2] or p.y or 0) * 10 + 0.5) / 10 end
	end)
	return x, y
end

-- read every train once; log route halts and their end. Returns the rows.
function CM.diagTrainSample(step, quiet)
	local T = CM.diagTrain
	local ids = CM.diagRailIds
	if T.off or not ids then return nil end
	if #ids > K.DIAG_TRAIN_MAX then
		T.off = true
		CM.diag("TRAIN", "ev", "off", "trains", #ids, "max", K.DIAG_TRAIN_MAX)
		return nil
	end
	local rows, seen = {}, {}
	for _, vid in ipairs(ids) do
		local r = readTrain(vid)
		if r then
			seen[vid] = true
			r.vid, r.key = vid, trainKey(vid)
			local L = T.last[vid]
			if not L then
				L = { kind = r.kind, since = step }
				T.last[vid] = L
			elseif L.kind ~= r.kind then
				if not quiet then
					if L.kind == "route" then
						CM.diag("TRAIN", "ev", "go", "key", r.key, "step", step, "halted_steps", step - (L.since or step),
							"now_kind", r.kind, "state", r.state)
					end
					if r.kind == "route" then
						local x, y = posOf(vid)
						CM.diag("TRAIN", "ev", "halt", "key", r.key, "step", step, "state", r.state,
							"edge", r.edge, "idx", r.idx, "n", r.n, "x", x, "y", y)
					end
				end
				L.kind, L.since = r.kind, step
			end
			r.steps = step - (L.since or step)
			rows[#rows + 1] = r
		end
	end
	for vid in pairs(T.last) do if not seen[vid] then T.last[vid] = nil end end
	return rows
end

-- every update: sample on the diag_train_every grid
function CM.diagTrainTick()
	if not CM.diagOn() then return end
	local every = CM.diagTrainEvery()
	if every <= 0 then return end
	local T = CM.diagTrain
	local tick = CM.ticks or 0
	if tick - T.tick < every then return end
	T.tick = tick
	local ok, t = pcall(function() return CM.gameTime() end)
	if not ok or type(t) ~= "number" then return end
	CM.diagTrainSample(CM.stepOf and CM.stepOf(t) or math.floor(t * 5 + 0.5))
end

-- at a hash stamp: a fresh sample at the stamp's sim time, as one TS line
function CM.diagTrainStamp(stamp, now)
	if not CM.diagOn() then return end
	local step = CM.stepOf and CM.stepOf(now or 0) or 0
	-- the halt/go events still fire here, so a halt that opens at a stamp is not lost
	local rows = CM.diagTrainSample(step, CM.diagTrainEvery() <= 0)
	if not rows then return end
	local c = { moving = 0, route = 0, station = 0, depot = 0 }
	local halted = {}
	for _, r in ipairs(rows) do
		c[r.kind] = (c[r.kind] or 0) + 1
		if r.kind == "route" or r.kind == "station" then
			halted[#halted + 1] = string.format("%s:%s:%d", tostring(r.key), r.kind, r.steps or 0)
		end
	end
	table.sort(halted)
	-- halted = key:kind:steps, ";" between, sorted by key
	CM.diag("TS", "t", stamp, "at", now, "step", step, "n", #rows, "moving", c.moving, "route", c.route,
		"station", c.station, "depot", c.depot, "halted", #halted > 0 and table.concat(halted, ";") or "-")
end

-- ---------- people and entity ids (P, W) ----------
-- Both sessions of December started to differ in ways the hash could not name: the
-- people COUNT went apart (Dec 23) or a train drifted while it still agreed (Dec 12).
-- P splits the count by the state each person is in and hashes who they are (ids), where
-- they live (home) and where they are or go (tgt), each in id order, so the first stamp
-- that differs says which of those did. W carries the highest entity id of each kind: a
-- jump on one side only is an entity only that side made. Ids are reused, so it is a
-- high-water mark. Read-only, never part of the world hash. ms is what the walk cost.
local PM, PA = 2147483647, 48271
function CM.diagWorldStamp(stamp, now)
	if not CM.diagOn() then return end
	local t0 = os.clock()
	local CT = api.type.ComponentType
	local get = api.engine.getComponent
	local states = { { "bld", CT.SIM_ENTITY_AT_BUILDING }, { "mov", CT.SIM_ENTITY_MOVING }, { "idle", CT.SIM_ENTITY_IDLE },
	                 { "term", CT.SIM_ENTITY_AT_TERMINAL }, { "veh", CT.SIM_ENTITY_AT_VEHICLE } }
	local ids, n = {}, { none = 0 }
	for _, s in ipairs(states) do n[s[1]] = 0 end
	api.engine.forEachEntityWithComponent(function(id) ids[#ids + 1] = id end, CT.SIM_PERSON)
	table.sort(ids)
	local hId, hHome, hTgt = 1, 1, 1
	for _, id in ipairs(ids) do
		local state = "none"
		for _, s in ipairs(states) do
			if get(id, s[2]) ~= nil then state = s[1]; break end
		end
		n[state] = n[state] + 1
		local sp = get(id, CT.SIM_PERSON)
		local home = sp and sp.destinations and tonumber(sp.destinations[1]) or -1
		local tgt = sp and tonumber(sp.targetOrAtEntity) or -1
		hId = (hId * PA + id) % PM
		hHome = ((hHome * PA + id) % PM * PA + home) % PM
		hTgt = ((hTgt * PA + id) % PM * PA + tgt) % PM
	end
	local function hex(h) return string.format("%08x", h) end
	CM.diag("P", "t", stamp, "at", now, "n", #ids, "bld", n.bld, "mov", n.mov, "idle", n.idle, "term", n.term,
		"veh", n.veh, "none", n.none, "ids", hex(hId), "home", hex(hHome), "tgt", hex(hTgt),
		"ms", math.floor((os.clock() - t0) * 1000 + 0.5))
	local w = CM.diagWorldIds or {}
	CM.diag("W", "t", stamp, "at", now, "town", w.town, "maxcon", w.con, "maxedge", w.edge, "maxperson", ids[#ids] or 0)
end
end
