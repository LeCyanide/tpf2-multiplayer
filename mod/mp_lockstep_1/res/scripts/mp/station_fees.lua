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
-- NOT WIRED YET: where the engine keeps a line's monthly profit and a station's
-- monthly maintenance has not been measured (tools/probe/station_fee_probe.lua is
-- the probe to run in a live game). CM.feeLineProfit / CM.feeStationMaint return
-- nil until then, and a model without its number charges nothing that month
-- (logged). Everything else -- the setting, the maths, the booking, the save,
-- the menu -- is built and tested offline (tools/station_fee_test.py).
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
-- PENDING the live probe (tools/probe/station_fee_probe.lua). Each returns a
-- number, or nil while the source is unknown; a model without its number
-- charges nothing and says so in the log. Tests replace these two.
function CM.feeLineProfit(lineId)      -- the line's profit over the month that just ended
	return nil
end
function CM.feeStationMaint(stationGroup)  -- the station's maintenance over the month that just ended
	return nil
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
-- leader only, about once a second: when the month turns, settle the one that ended
function CM.feeTick()
	CM.cmEnsure()
	if CM.cmMode ~= "companies" or not CM.cmBooted or not CM.isLeader or not CM.isLeader() then return end
	local now = CM.feeMonthNow()
	if not now then return end
	if CM.feeSeenMonth == nil then CM.feeSeenMonth = now; return end   -- first look: no boundary yet
	if now ~= CM.feeSeenMonth then CM.feeSeenMonth = now; CM.feeDue = now - 1 end
	local due = CM.feeDue
	if not due then return end
	if (CM.co.feeLast or -1) >= due then CM.feeDue = nil; return end   -- settled (by us, or an earlier leader)
	-- shipped and not landed yet: wait, then ask again (the stamp dedupes a double)
	if CM.feePending == due and (CM.ticks or 0) - (CM.feePendingAt or 0) < CM.FEE_PENDING_TICKS then return end
	if not CM.feeAnyCharges() then CM.feeDue = nil; return end
	local ended = due
	local lines, stations = CM.feeCollect()
	local t, skipped, items = CM.feeSettle(lines, stations, CM.feeOf, CM.cmStationOpen)
	for _, s in ipairs(skipped) do CM.cmLog("FEE: " .. s .. " -- charges nothing this month (source not wired: docs/SHARED_INFRA.md)") end
	CM.cmLog(string.format("FEE: month %d settled from %d line(s), %d station(s): %s", ended, #lines, #stations,
		#t > 0 and CM.feeEncode(t) or "nothing to pay"))
	CM.feePending, CM.feePendingAt = ended, CM.ticks or 0
	-- an empty settlement still ships: it marks the month done on every machine
	CM.scheduleLocal("CMFEEPAY", { month = ended, det = CM.feeEncodeItems(items), params = #t > 0 and CM.feeEncode(t) or "-" })
end

-- ---------- at the stamp, on every machine ----------
function CM.feeExecPay(c)
	local co = CM.co
	local month = tonumber(c.month)
	if not month then return CM.cmLog("FEE: CMFEEPAY without a month -- ignored") end
	if (co.feeLast or -1) >= month then
		return CM.cmLog(string.format("FEE: month %d already settled (last %s) -- ignored (from %s)", month, tostring(co.feeLast), tostring(c.origin)))
	end
	co.feeLast = month
	if CM.feePending and CM.feePending <= month then CM.feePending = nil end
	local t = CM.feeDecode(c.params)
	local book = {}
	local booked, lost = 0, 0
	for _, x in ipairs(t) do
		local payer, payee, amt = x[1], x[2], x[3]
		if co.list[payer] and co.list[payee] and payer ~= payee and amt > 0 then
			local pp, pr = CM.cmCompanyPid[payer], CM.cmCompanyPid[payee]
			if pp and pr then
				CM.cmBookJournal(pp, -amt, K.JOURNAL_TRANSFER or 6)
				CM.cmBookJournal(pr, amt, K.JOURNAL_TRANSFER or 6)
				booked = booked + 1
				book[payer] = book[payer] or { i = 0, o = 0 }; book[payer].o = book[payer].o + amt
				book[payee] = book[payee] or { i = 0, o = 0 }; book[payee].i = book[payee].i + amt
				CM.cmLog(string.format("FEE: month %d co%d -> co%d %d (pid %s -> %s)", month, payer, payee, amt, tostring(pp), tostring(pr)))
			else
				lost = lost + 1
				CM.cmLog(string.format("FEE: month %d co%d -> co%d %d NOT booked: no player entity here (%s, %s)", month, payer, payee, amt, tostring(pp), tostring(pr)))
			end
		else
			lost = lost + 1
		end
	end
	-- the breakdown, as the leader saw it: kept for the menu (display only, not saved)
	local items = CM.feeDecodeItems(c.det)
	co.feeBook = { month = month, by = book, items = items }
	local mine = CM.cmMyCompany and book[CM.cmMyCompany]
	if mine then
		local top = CM.feeMyItems(3)
		CM.cmNote(string.format("station fees: %s received %d, paid %d%s", CM.cmNameOf(CM.cmMyCompany), mine.i, mine.o,
			#top > 0 and (" -- " .. table.concat(top, "; ")) or ""))
	end
	CM.cmLog(string.format("FEE: month %d booked %d transfer(s)%s", month, booked, lost > 0 and string.format(", %d skipped", lost) or ""))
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
