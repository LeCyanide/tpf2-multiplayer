-- mp/station_fees.lua -- station usage fees between companies (PROTOTYPE, 2026-11-30)
--
-- In companies mode another company's line may stop at your stations (Allow /
-- Deny, CMOPEN; docs/SHARED_INFRA.md). Until now that was free: the owner paid
-- the station's maintenance, the line's company kept all the income. Each
-- company now picks ONE fee model for all its stations:
--
--   free    nothing (the default; every older save)
--   profit  rate% of the using line's monthly PROFIT (losses pay nothing), times
--           the owner's share of that line's stops      rate 10%, 5..15 in 5s
--   maint   rate% of the station's monthly MAINTENANCE, times the user's share
--           of the line stops at that station            rate 25%, 20..30 in 5s
--
-- Splitting by stops, not by where the fare is paid, is on purpose: a pickup
-- station (a mine, a farm) earns nothing itself but is half of the route.
--
-- How it stays in sync:
--   * CMFEE cid model rate      a company's setting; members only, clamped at the
--                               stamp, kept in the registry and the save.
--   * CMFEEPAY month params     the leader (CM.isLeader) works out the month's fees
--                               ONCE, from its own world, and ships the amounts.
--                               Every machine books exactly those amounts at the
--                               stamp (balance-only journal entries). Whatever the
--                               engine reports for profit / maintenance on the
--                               other machines never matters, so a number that
--                               differs per machine cannot split the worlds.
--                               co.feeLast makes a month settle once, even across
--                               a leader change.
--
-- The engine numbers (a line's monthly profit, a station's monthly maintenance)
-- come from the ACCOUNT journals and MAINTENANCE_COST, found with
-- tools/probe/station_fee_probe.lua. Tested offline (tools/station_fee_test.py);
-- the two-player test is docs/TESTING.md M9.
return function(CM, K)

CM.FEE_MODELS = {
	free   = { def = 0,  min = 0,  max = 0 },
	profit = { def = 10, min = 5,  max = 15 },
	maint  = { def = 25, min = 20, max = 30 },
}
CM.FEE_ORDER = { "free", "profit", "maint" }   -- the menu's cycle
CM.FEE_STEP = 5
CM.FEE_PENDING_TICKS = 1800                     -- a CMFEEPAY that never landed is asked again after this

-- ---------- the setting ----------
-- wire / save / dash form: "free", "profit:10", "maint:25"
function CM.feeParse(code)
	code = tostring(code or "free")
	local model, rate = code:match("^(%a+):?(%d*)$")
	if not model or not CM.FEE_MODELS[model] then return "free", 0 end
	local m = CM.FEE_MODELS[model]
	rate = tonumber(rate) or m.def
	if rate < m.min or rate > m.max then rate = m.def end
	return model, rate
end
function CM.feeCode(model, rate)
	if model == nil or model == "free" then return "free" end
	return model .. ":" .. tostring(rate)
end
-- a requested setting -> the one stored, or nil and why. Rates snap to the 5% grid.
function CM.feeClamp(model, rate)
	model = tostring(model or "")
	local m = CM.FEE_MODELS[model]
	if not m then return nil, nil, "no fee model '" .. model .. "'" end
	if model == "free" then return "free", 0 end
	rate = tonumber(rate) or m.def
	rate = math.floor(rate / CM.FEE_STEP + 0.5) * CM.FEE_STEP
	if rate < m.min then rate = m.min end
	if rate > m.max then rate = m.max end
	return model, rate
end
function CM.feeOf(cid)
	local it = CM.cmCo(cid)
	if not it or not it.fee then return "free", 0 end
	return CM.feeParse(it.fee)
end
function CM.feeText(model, rate)
	if model == "profit" then return string.format("%d%% of the profit of lines that use them", rate) end
	if model == "maint" then return string.format("%d%% of their maintenance, by how much others use them", rate) end
	return "free"
end

-- ---------- the month's sums (pure: no engine, same input -> same output) ----------
-- lines:    { { cid = the line's company, profit = number or nil, stops = { owner cid or false, ... }, name = optional }, ... }
-- stations: { { cid = owner, maint = number or nil, users = { [cid] = line stops there }, name = optional }, ... }
-- feeOf(cid) -> model, rate;  openFn(owner, user) -> bool (nil: everyone is allowed)
-- Returns the transfers { { payer, payee, amount }, ... } sorted by payer, payee
-- (whole money units, rounded half up per pair, zero amounts dropped), a list of
-- what was skipped and why, for the log, and the breakdown for the players:
-- { { payer, payee, "L" (a line's profit share) or "S" (a station's maintenance
-- share), name, amount }, ... }, biggest first (each rounded on its own, so the
-- items of a pair can differ from its total by rounding: display only).
function CM.feeSettle(lines, stations, feeOf, openFn)
	local owe, skipped, parts = {}, {}, {}
	local function add(payer, payee, x, kind, name)
		if x <= 0 then return end
		owe[payer] = owe[payer] or {}
		owe[payer][payee] = (owe[payer][payee] or 0) + x
		local k = payer .. ">" .. payee .. ":" .. kind .. ":" .. tostring(name)
		local it = parts[k]
		if not it then it = { payer, payee, kind, tostring(name), 0 }; parts[k] = it end
		it[5] = it[5] + x
	end
	local function allowed(owner, user) return openFn == nil or openFn(owner, user) end
	for i, ln in ipairs(lines or {}) do
		local stops = ln.stops or {}
		local n = #stops
		if ln.cid and n > 0 then
			-- the owners on this line that charge a profit share, and their stop counts
			local share = {}
			for _, owner in ipairs(stops) do
				if owner and owner ~= ln.cid and allowed(owner, ln.cid) then
					local model = feeOf(owner)
					if model == "profit" then share[owner] = (share[owner] or 0) + 1 end
				end
			end
			if next(share) ~= nil then
				if ln.profit == nil then
					skipped[#skipped + 1] = string.format("line %d (co%d): profit unknown", i, ln.cid)
				elseif ln.profit > 0 then
					for owner, k in pairs(share) do
						local _, rate = feeOf(owner)
						add(ln.cid, owner, ln.profit * rate / 100 * k / n, "L", ln.name or ("line " .. i))
					end
				end
			end
		end
	end
	for i, st in ipairs(stations or {}) do
		local model, rate = feeOf(st.cid)
		if st.cid and model == "maint" then
			local total = 0
			for _, k in pairs(st.users or {}) do total = total + k end
			local others = false
			for user in pairs(st.users or {}) do if user ~= st.cid then others = true end end
			if total > 0 and others then
				if st.maint == nil then
					skipped[#skipped + 1] = string.format("station %d (co%d): maintenance unknown", i, st.cid)
				elseif st.maint > 0 then
					for user, k in pairs(st.users) do
						if user ~= st.cid and allowed(st.cid, user) then add(user, st.cid, st.maint * rate / 100 * k / total, "S", st.name or ("station " .. i)) end
					end
				end
			end
		end
	end
	local out = {}
	for payer, row in pairs(owe) do
		for payee, x in pairs(row) do
			local amt = math.floor(x + 0.5)
			if amt > 0 then out[#out + 1] = { payer, payee, amt } end
		end
	end
	table.sort(out, function(p, q) if p[1] ~= q[1] then return p[1] < q[1] end return p[2] < q[2] end)
	local items = {}
	for _, it in pairs(parts) do
		local amt = math.floor(it[5] + 0.5)
		if amt > 0 then items[#items + 1] = { it[1], it[2], it[3], it[4], amt } end
	end
	table.sort(items, function(p, q)
		if p[5] ~= q[5] then return p[5] > q[5] end
		if p[1] ~= q[1] then return p[1] < q[1] end
		if p[2] ~= q[2] then return p[2] < q[2] end
		if p[3] ~= q[3] then return p[3] < q[3] end
		return p[4] < q[4]
	end)
	return out, skipped, items
end
-- wire form of the breakdown: "2>1:L:Coal%20line=250,..." (names escaped), at most
-- CM.FEE_DETAIL_MAX items, biggest first; what does not fit is left out (the totals
-- in params are complete either way)
CM.FEE_DETAIL_MAX = 24
function CM.feeEncodeItems(items)
	local parts = {}
	for i, x in ipairs(items or {}) do
		if i > CM.FEE_DETAIL_MAX then break end
		parts[#parts + 1] = string.format("%d>%d:%s:%s=%d", x[1], x[2], x[3], CM.escName(x[4]), x[5])
	end
	return #parts > 0 and table.concat(parts, ",") or "-"
end
function CM.feeDecodeItems(s)
	local out = {}
	for payer, payee, kind, name, amt in tostring(s or ""):gmatch("(%d+)>(%d+):([LS]):([^=,]*)=(%d+)") do
		out[#out + 1] = { tonumber(payer), tonumber(payee), kind, CM.unescName(name), tonumber(amt) }
	end
	return out
end
-- wire form of the transfers: "2>1=1500;3>1=20"
function CM.feeEncode(t)
	local parts = {}
	for _, x in ipairs(t) do parts[#parts + 1] = string.format("%d>%d=%d", x[1], x[2], x[3]) end
	return table.concat(parts, ";")
end
function CM.feeDecode(s)
	local out = {}
	for payer, payee, amt in tostring(s or ""):gmatch("(%d+)>(%d+)=(%d+)") do
		out[#out + 1] = { tonumber(payer), tonumber(payee), tonumber(amt) }
	end
	return out
end

-- ---------- engine readings (leader only; never shipped as state) ----------
-- Found by the live probe (tools/probe/station_fee_probe.lua, 2026-11-30): every
-- company, line and vehicle has an ACCOUNT whose journal is a list of
-- { amount, time (game ms, ascending), category.type }. Type 4 is maintenance and
-- type 1 loan interest, both booked at every month turn; a vehicle's income is
-- type 5. A construction's MAINTENANCE_COST.maintenanceCost is its cost per month.
-- Each reader returns a number, or nil when the engine could not be read; a model
-- without its number charges nothing and says so in the log.
CM.FEE_TURN_TYPES = { [1] = true, [4] = true }
local function feeValid(id) return type(id) == "number" and id >= 0 end
-- the month that just ended as game times { prev, last }: (prev, last] lies between
-- the last two month turns, read from the companies' own journals
function CM.feeMonthWindow()
	local pids = {}
	pcall(function() pids[#pids + 1] = api.engine.util.getPlayer() end)
	for _, pid in pairs(CM.cmCompanyPid or {}) do pids[#pids + 1] = pid end
	local times, list = {}, {}
	for _, pid in ipairs(pids) do
		if feeValid(pid) then
			pcall(function()
				local acc = api.engine.getComponent(pid, api.type.ComponentType.ACCOUNT)
				local j = acc and acc.journal
				local found = 0
				for i = (j and #j or 0), 1, -1 do
					local e = j[i]
					local t = tonumber(e.time)
					if t and CM.FEE_TURN_TYPES[e.category and e.category.type] and not times[t] then
						times[t] = true
						list[#list + 1] = t
						found = found + 1
						if found >= 2 then break end
					end
				end
			end)
		end
	end
	if #list == 0 then return nil end
	table.sort(list, function(a, b) return a > b end)
	return { prev = list[2] or -1, last = list[1] }
end
-- shortcut: a vehicle counts for the line it serves now, with its whole month; one
-- sold or moved during the month takes its month with it. Upgrade if M9 shows it
-- matters: the line's own ACCOUNT (empty on the probe's lines without vehicles).
function CM.feeLineProfit(lineId)      -- the line's profit over the month that just ended
	local win = CM.feeWin or CM.feeMonthWindow()
	if not win or not feeValid(lineId) then return nil end
	local sum = 0
	local ok = pcall(function()
		local vs = api.engine.system.transportVehicleSystem.getLineVehicles(lineId)
		for i = 1, #vs do
			local v = vs[i]
			if feeValid(v) then
				local j = api.engine.getComponent(v, api.type.ComponentType.ACCOUNT).journal
				for k = #j, 1, -1 do
					local e = j[k]
					if e.time <= win.prev then break end
					if e.time <= win.last then sum = sum + e.amount end
				end
			end
		end
	end)
	return ok and sum or nil
end
-- shortcut: the monthly rate at settlement, not the month's bookings; a station
-- rebuilt during the month charges its new rate for all of it
function CM.feeStationMaint(stationGroup)  -- the station's maintenance over the month that just ended
	if not feeValid(stationGroup) then return nil end
	local total, seen = 0, {}
	local ok = pcall(function()
		local gc = api.engine.getComponent(stationGroup, api.type.ComponentType.STATION_GROUP)
		for i = 1, #gc.stations do
			local st = gc.stations[i]
			local con = feeValid(st) and api.engine.system.streetConnectorSystem.getConstructionEntityForStation(st) or -1
			if feeValid(con) and not seen[con] then
				seen[con] = true
				local mc = api.engine.getComponent(con, api.type.ComponentType.MAINTENANCE_COST)
				total = total + (mc and tonumber(mc.maintenanceCost) or 0)
			end
		end
	end)
	return ok and total or nil
end
-- the company owning a station group (or its first station), as companies.lua's line gate reads it
function CM.feeGroupOwner(sg)
	local owner = CM.cmOwnerOf(sg)
	if owner == nil then
		pcall(function()
			local gc = api.engine.getComponent(sg, api.type.ComponentType.STATION_GROUP)
			if gc and gc.stations and gc.stations[1] then owner = CM.cmOwnerOf(gc.stations[1]) end
		end)
	end
	return CM.cmCompanyOfPid(owner)
end
-- an entity's display name (a line, a station group), or nil
function CM.feeNameOf(eid)
	local name
	pcall(function()
		local nc = api.engine.getComponent(eid, api.type.ComponentType.NAME)
		if nc and type(nc.name) == "string" and nc.name ~= "" then name = nc.name end
	end)
	return name
end
-- this world's lines and the stations they use, in the shape CM.feeSettle takes
function CM.feeCollect()
	local lines, byGroup, groups = {}, {}, {}
	CM.feeWin = CM.feeMonthWindow()   -- one window for every line of this settlement
	local ids = {}
	pcall(function() ids = api.engine.system.lineSystem.getLines() or {} end)
	local sorted = {}
	for i = 1, #ids do sorted[#sorted + 1] = ids[i] end
	table.sort(sorted)
	for _, lid in ipairs(sorted) do
		local lc
		pcall(function() lc = api.engine.getComponent(lid, api.type.ComponentType.LINE) end)
		local cid = CM.cmCompanyOfPid(CM.cmOwnerOf(lid))
		if lc and lc.stops and cid then
			local stops = {}
			local n = #lc.stops
			for i = 1, n do
				local sg = lc.stops[i].stationGroup
				local owner = sg and CM.feeGroupOwner(sg) or nil
				stops[#stops + 1] = owner or false
				if sg and owner then
					if not byGroup[sg] then byGroup[sg] = { cid = owner, sg = sg, users = {} }; groups[#groups + 1] = sg end
					byGroup[sg].users[cid] = (byGroup[sg].users[cid] or 0) + 1
				end
			end
			local profit
			pcall(function() profit = CM.feeLineProfit(lid) end)
			lines[#lines + 1] = { cid = cid, lid = lid, profit = profit, stops = stops, name = CM.feeNameOf(lid) }
		end
	end
	table.sort(groups)
	local stations = {}
	for _, sg in ipairs(groups) do
		local st = byGroup[sg]
		if CM.feeOf(st.cid) == "maint" then pcall(function() st.maint = CM.feeStationMaint(sg) end) end
		st.name = CM.feeNameOf(sg)
		stations[#stations + 1] = st
	end
	CM.feeWin = nil
	return lines, stations
end

-- ---------- the month ----------
-- today's date as a month number (year * 12 + month - 1), from the same reading
-- SETDATE uses (pacing.lua): the year is the entry above 31
function CM.feeMonthNow()
	local cur
	pcall(function() cur = game.interface.getDateFromNowPlusOffsetDays(0) end)
	if type(cur) ~= "table" then return nil end
	local a, m, c = tonumber(cur[1]), tonumber(cur[2]), tonumber(cur[3])
	if not a or not m or not c then return nil end
	local y = (a > 31) and a or ((c > 31) and c or nil)
	if not y then return nil end
	return y * 12 + (m - 1)
end
function CM.feeAnyCharges()
	for _, cid in ipairs(CM.cmIds()) do if CM.feeOf(cid) ~= "free" then return true end end
	return false
end
-- the leader's own sharedstations kill switch (tpf2_menu_flags.txt next to the
-- dlls, then the data dir): off means foreign stops are not meant to exist, so
-- nothing is charged for the ones left over. Read every ~5 minutes of ticks.
function CM.feeSharedOff()
	if CM.feeFlagAt and (CM.ticks or 0) - CM.feeFlagAt < 300 then return CM.feeFlagOff == true end
	CM.feeFlagAt = CM.ticks or 0
	CM.feeFlagOff = false
	pcall(function()
		local f = io.open("tpf2_menu_flags.txt", "r") or io.open(K.BASE .. "tpf2_menu_flags.txt", "r")
		if not f then return end
		for line in f:lines() do
			if tostring(line):match("^%s*sharedstations%s*=%s*0") then CM.feeFlagOff = true end
		end
		f:close()
	end)
	return CM.feeFlagOff
end
-- A payer pays at most the cash it has (balances are the same on every machine,
-- so the leader's cap is everyone's): over that, its transfers shrink in
-- proportion, rounded down, so no transfer can make money the engine refuses to
-- take. balanceOf(cid) -> number or nil (nil: unknown, left as it is).
-- Returns the capped transfers and a list of what was cut, for the log.
function CM.feeCapToCash(t, balanceOf)
	local owed, cut = {}, {}
	for _, x in ipairs(t) do owed[x[1]] = (owed[x[1]] or 0) + x[3] end
	local scale = {}
	for payer, total in pairs(owed) do
		local cash = balanceOf(payer)
		if cash ~= nil and total > cash then
			scale[payer] = math.max(0, cash) / total
			cut[#cut + 1] = string.format("co%d owes %d but has %d", payer, total, math.max(0, math.floor(cash)))
		end
	end
	table.sort(cut)
	local out = {}
	for _, x in ipairs(t) do
		local amt = scale[x[1]] and math.floor(x[3] * scale[x[1]]) or x[3]
		if amt > 0 then out[#out + 1] = { x[1], x[2], amt } end
	end
	return out, cut
end
-- leader only, about once a second: settle the month that ended, unless the save
-- says it is settled (co.feeLast). Read from the saved marker, not from watching
-- the date turn, so a month that ended across a reload, a join or a leader change
-- is still settled once. Only the latest ended month can be read (the journals
-- give one window); older ones still open are logged and skipped.
function CM.feeTick()
	CM.cmEnsure()
	if CM.feeRetry and #CM.feeRetry > 0 then CM.feeRetryTick() end
	if CM.cmMode ~= "companies" or not CM.cmBooted or not CM.isLeader or not CM.isLeader() then return end
	local now = CM.feeMonthNow()
	if not now then return end
	local due = now - 1
	local last = CM.co.feeLast
	-- a session that never settled starts counting at the first turn this game sees
	if last == nil then
		CM.feeBase = CM.feeBase or due
		if due <= CM.feeBase then return end
	elseif last >= due then return end
	-- shipped and not landed yet: wait, then ask again (the stamp dedupes a double)
	if CM.feePending == due and (CM.ticks or 0) - (CM.feePendingAt or 0) < CM.FEE_PENDING_TICKS then return end
	local ended = due
	if last and last < due - 1 then
		CM.cmLog(string.format("FEE: months %d..%d were never settled -- skipped, only month %d can still be read", last + 1, due - 1, due))
	end
	local t, items = {}, {}
	if not CM.feeAnyCharges() then
		CM.cmLog(string.format("FEE: month %d -- every company is free", ended))
	elseif CM.feeSharedOff() then
		CM.cmLog(string.format("FEE: month %d -- sharedstations=0 here, nothing charged", ended))
	else
		local lines, stations = CM.feeCollect()
		local win = CM.feeMonthWindow()
		if win then CM.cmLog(string.format("FEE: month %d read from game time %s to %s", ended, tostring(win.prev), tostring(win.last))) end
		local skipped
		t, skipped, items = CM.feeSettle(lines, stations, CM.feeOf, CM.cmStationOpen)
		for _, sk in ipairs(skipped) do CM.cmLog("FEE: " .. sk .. " -- charges nothing this month") end
		local cut
		t, cut = CM.feeCapToCash(t, function(cid) return CM.cmBalance(CM.cmCompanyPid[cid]) end)
		for _, c in ipairs(cut) do CM.cmLog("FEE: " .. c .. " -- paid in proportion") end
		CM.cmLog(string.format("FEE: month %d settled from %d line(s), %d station(s): %s", ended, #lines, #stations,
			#t > 0 and CM.feeEncode(t) or "nothing to pay"))
	end
	CM.feePending, CM.feePendingAt = ended, CM.ticks or 0
	-- an empty settlement still ships: it marks the month done on every machine, so a
	-- fee set later is never charged for a month that ended free
	CM.scheduleLocal("CMFEEPAY", { month = ended, det = CM.feeEncodeItems(items), params = #t > 0 and CM.feeEncode(t) or "-" })
end

-- ---------- at the stamp, on every machine ----------
-- One leg of a transfer (a company's side) that could not be booked here: no
-- player entity for the company yet (a join still mapping) or the booking failed.
-- Local to this machine, retried every tick until it books; dropped only when the
-- company is gone. The other machines booked it already, so this is the heal.
CM.feeRetry = {}
local function feeLeg(cid, amount, month)
	local pid = CM.cmCompanyPid[cid]
	if pid and CM.cmBookJournal(pid, amount, K.JOURNAL_TRANSFER or 6) then return true end
	CM.feeRetry[#CM.feeRetry + 1] = { cid = cid, amount = amount, month = month }
	CM.cmLog(string.format("FEE: month %d co%d %d NOT booked yet (%s) -- retrying", month, cid, amount,
		pid and "booking failed" or "no player entity here"))
	return false
end
function CM.feeRetryTick()
	local keep = {}
	for _, leg in ipairs(CM.feeRetry) do
		if not CM.co.list[leg.cid] then
			CM.cmLog(string.format("FEE: month %d co%d %d dropped: the company is gone", leg.month, leg.cid, leg.amount))
		else
			local pid = CM.cmCompanyPid[leg.cid]
			if pid and CM.cmBookJournal(pid, leg.amount, K.JOURNAL_TRANSFER or 6) then
				CM.cmLog(string.format("FEE: month %d co%d %d booked on retry", leg.month, leg.cid, leg.amount))
			else
				keep[#keep + 1] = leg
			end
		end
	end
	CM.feeRetry = keep
end
-- the breakdown's own-company sums as text, for the save: "1:400:0,2:0:400"
function CM.feeEncodeBy(by)
	local ids = {}
	for cid in pairs(by or {}) do ids[#ids + 1] = cid end
	table.sort(ids)
	local parts = {}
	for _, cid in ipairs(ids) do parts[#parts + 1] = string.format("%d:%d:%d", cid, by[cid].i, by[cid].o) end
	return table.concat(parts, ",")
end
function CM.feeDecodeBy(s)
	local by = {}
	for cid, i, o in tostring(s or ""):gmatch("(%d+):(%d+):(%d+)") do by[tonumber(cid)] = { i = tonumber(i), o = tonumber(o) } end
	return by
end
function CM.feeExecPay(c)
	local co = CM.co
	local month = tonumber(c.month)
	if not month then return CM.cmLog("FEE: CMFEEPAY without a month -- ignored") end
	-- the mode is in the registry, the same on every machine; who leads is not (each
	-- machine hears of a new leader at its own moment), so the leader is checked
	-- where the settlement is made (feeTick), never here
	if co.mode ~= "companies" then
		return CM.cmLog(string.format("FEE: month %d CMFEEPAY outside companies mode -- ignored (from %s)", month, tostring(c.origin)))
	end
	if (co.feeLast or -1) >= month then
		return CM.cmLog(string.format("FEE: month %d already settled (last %s) -- ignored (from %s)", month, tostring(co.feeLast), tostring(c.origin)))
	end
	if CM.feePending and CM.feePending <= month then CM.feePending = nil end
	local t = CM.feeDecode(c.params)
	local book = {}
	local booked, skipped, later = 0, 0, 0
	for _, x in ipairs(t) do
		local payer, payee, amt = x[1], x[2], x[3]
		if co.list[payer] and co.list[payee] and payer ~= payee and amt > 0 then
			local okOut = feeLeg(payer, -amt, month)
			local okIn = feeLeg(payee, amt, month)
			if okOut and okIn then booked = booked + 1 else later = later + 1 end
			book[payer] = book[payer] or { i = 0, o = 0 }; book[payer].o = book[payer].o + amt
			book[payee] = book[payee] or { i = 0, o = 0 }; book[payee].i = book[payee].i + amt
			CM.cmLog(string.format("FEE: month %d co%d -> co%d %d", month, payer, payee, amt))
		else
			skipped = skipped + 1
		end
	end
	-- settled only once every leg is booked or queued: a month is never marked done
	-- with its money lost
	co.feeLast = month
	-- the breakdown, as the leader saw it: for the menu, and kept in the save
	co.feeBook = { month = month, by = book, items = CM.feeDecodeItems(c.det), det = c.det }
	local mine = CM.cmMyCompany and book[CM.cmMyCompany]
	if mine then
		local top = CM.feeMyItems(3)
		CM.cmNote(string.format("station fees: %s received %d, paid %d%s", CM.cmNameOf(CM.cmMyCompany), mine.i, mine.o,
			#top > 0 and (" -- " .. table.concat(top, "; ")) or ""))
	end
	CM.cmLog(string.format("FEE: month %d booked %d transfer(s)%s%s", month, booked,
		later > 0 and string.format(", %d waiting to book here", later) or "",
		skipped > 0 and string.format(", %d skipped", skipped) or ""))
end
-- CMFEE, from execCompanyCmd's members-only branch
function CM.feeExecSet(c, cid, it, who)
	local model, rate, why = CM.feeClamp(c.model, c.rate)
	if not model then return CM.cmNote("station fee: " .. tostring(why)) end
	it.fee = (model ~= "free") and CM.feeCode(model, rate) or nil
	CM.cmNote(string.format("%s set %s's station fee: %s", who, CM.cmNameOf(cid), CM.feeText(model, rate)))
end
-- this machine's company's share of last month's breakdown, as text, biggest first
--   "paid Ada's company 250 (line Coal 1)"  /  "received 90 from Bob's company (station Mill)"
function CM.feeMyItems(n)
	local b, me = CM.co.feeBook, CM.cmMyCompany
	local out = {}
	if not b or not b.items or not me then return out end
	for _, x in ipairs(b.items) do
		local what = (x[3] == "L" and "line " or "station ") .. x[4]
		if x[1] == me then out[#out + 1] = string.format("paid %s %d (%s)", CM.cmNameOf(x[2]), x[5], what)
		elseif x[2] == me then out[#out + 1] = string.format("received %d from %s (%s)", x[5], CM.cmNameOf(x[1]), what) end
		if #out >= (n or 5) then break end
	end
	return out
end
-- What a line about to use other companies' stations will be charged: a note on
-- the ORIGINATOR when its own line create / edit applies (lines.lua), once per
-- line until the set of charging owners on it changes. Display only.
CM.feeNoticed = {}
function CM.feeLineNotice(userCid, groups, lineKey)
	CM.cmEnsure()
	userCid = tonumber(userCid)
	if CM.cmMode ~= "companies" or not userCid then return nil end
	local owners, seen = {}, {}
	for _, sg in ipairs(groups or {}) do
		local owner = CM.feeGroupOwner(sg)
		if owner and owner ~= userCid and not seen[owner] and CM.feeOf(owner) ~= "free" then
			seen[owner] = true
			owners[#owners + 1] = owner
		end
	end
	table.sort(owners)
	local parts = {}
	for _, owner in ipairs(owners) do parts[#parts + 1] = CM.cmNameOf(owner) .. " charges " .. CM.feeText(CM.feeOf(owner)) end
	local text = table.concat(parts, "; ")
	local key = tostring(lineKey or "?")
	if CM.feeNoticed[key] == text then return nil end
	CM.feeNoticed[key] = text
	if text == "" then return nil end
	CM.cmNote("station fee on this line: " .. text)
	return text
end
-- the menu's dash line: cofee=<cid>:<code>,...  and cofeelast=<month>:<received>:<paid> for this machine's company
function CM.feeDashLines()
	local parts = {}
	for _, cid in ipairs(CM.cmIds()) do parts[#parts + 1] = cid .. ":" .. CM.feeCode(CM.feeOf(cid)) end
	local out = { "cofee=" .. table.concat(parts, ",") }
	local b = CM.co.feeBook
	local mine = b and CM.cmMyCompany and (b.by[CM.cmMyCompany] or { i = 0, o = 0 })
	out[#out + 1] = "cofeelast=" .. (mine and string.format("%d:%d:%d", b.month, mine.i, mine.o) or "")
	local my = CM.feeMyItems(5)
	for i, v in ipairs(my) do my[i] = CM.escName(v) end
	out[#out + 1] = "cofeeitems=" .. table.concat(my, ",")
	return out
end

end
