-- Runs Path of Building's own code without a window. Loaded by pob_engine.py.
-- Every calculation below is PoB's own function. Nothing here can sign in or reach the internet.
local HOST, ENGINE, ACCOUNT = ...
package.path = "./lua/?.lua;./lua/?/init.lua;./?.lua;" .. package.path
package.cpath = "./?.dll;" .. package.cpath
arg = {}
io.stdout:setvbuf("no")

-- The engine calculates only. What could reach the network or start a program cannot be loaded, whatever the engine asks for.
-- The two libraries it needs are loaded first. After that no other DLL can be.
pcall(require, "lua-utf8"); pcall(require, "lzip")
package.loaders[4], package.loaders[3] = nil
-- Path of Building loads curl at its start, so it gets an empty one. Using it is an error.
package.preload["lcurl.safe"] = function() return setmetatable({}, { __index = function() error("no network in this app") end }) end
package.preload.ffi, package.loaded.ffi, package.loadlib, io.popen, os.execute = nil
-- With this file there, Path of Building would update itself while it starts.
os.remove("first.run")
local left = io.open("first.run", "r")
if left then left:close(); error("first.run cannot be removed") end

dofile(HOST .. "/simplegraphic_def.lua")
__callbackTable__ = {}
local logLines = {}
function ConPrintf(fmt, ...)
	local ok, s = pcall(string.format, fmt, ...)
	s = ok and s or tostring(fmt)
	logLines[#logLines + 1] = s
end
function print(...) ConPrintf("%s", table.concat({ tostring((...)) }, " ")) end
function GetVirtualScreenSize() return 1920, 1080 end
function GetTime() return os.clock() * 1000 end
function GetScriptPath() return ENGINE end
-- A runtime path that differs from the script path makes PoB keep its settings in GetUserPath(), an empty folder of our own.
function GetRuntimePath() return ENGINE .. "/." end
function GetUserPath() return ACCOUNT end
function GetWorkDir() return ENGINE end
function OpenURL() end

-- PoB downloads, signs in and updates itself only through this.
function LaunchSubScript() end

dofile("Launch.lua")
function launch:DownloadPage() end
launch:OnInit()
-- In place of PoB's sign-in object, so that none is ever made. PoB asks it once for each build whether he is signed in.
main.api = { ValidateAuth = function(_, done) done(false) end }
launch:OnFrame()
if launch.promptMsg then error("PoB start-up: " .. StripEscapes(launch.promptMsg)) end
local json = require("dkjson")
local build = main.modes.BUILD

local function check()
	if launch.promptMsg then
		local m = StripEscapes(launch.promptMsg); launch.promptMsg = nil
		error("PoB: " .. m)
	end
end
local function readFile(path)
	local f = assert(io.open(path, "rb")); local s = f:read("*a"); f:close(); return s
end
local function writeFile(path, s)
	local f = assert(io.open(path, "wb")); assert(f:write(s)); assert(f:close())
end
local function open(path)
	main:SetMode("BUILD", false, "Current build", path and readFile(path) or nil)
	launch:OnFrame(); check()
end
local function recalc()
	build.buildFlag = true; launch:OnFrame(); check()
end
local function setPenalty(value)
	if not value then return end
	build.configTab.input.resistancePenalty = value
	build.configTab:BuildModList(); recalc()
	build.configTab:UpdateControls()
end

local STATS = { "TotalDPS", "CombinedDPS", "FullDPS", "AverageDamage", "Speed", "CritChance", "CritMultiplier", "HitChance",
	"ManaCost", "ManaPerSecondCost", "Life", "LifeUnreserved", "EnergyShield", "Mana", "ManaUnreserved", "ManaRegenRecovery", "Spirit", "SpiritUnreserved",
	"Evasion", "EvadeChance", "DeflectChance", "Armour", "TotalEHP", "PhysicalMaximumHitTaken", "FireMaximumHitTaken", "ColdMaximumHitTaken",
	"LightningMaximumHitTaken", "ChaosMaximumHitTaken", "FireResist", "ColdResist", "LightningResist", "ChaosResist",
	"FireResistOverCap", "ColdResistOverCap", "LightningResistOverCap", "ChaosResistOverCap", "FireResistMax", "ColdResistMax", "LightningResistMax", "ChaosResistMax", "Str", "Dex", "Int", "ReqStr", "ReqDex", "ReqInt",
	"MovementSpeedMod", "EffectiveMovementSpeedMod", "ProjectileCount", "ChainMax" }
local function damagePerSecond(out)
	if (out.TotalDPS or 0) > 0 then return out.TotalDPS end
	if (out.CombinedDPS or 0) > 0 then return out.CombinedDPS end
	-- With PoB's showAverage, damage over time is not added to CombinedDPS.
	return out.TotalDotDPS or out.TotalDPS
end
-- Selected skill only. FullDPS also counts other sockets, and does not identify the main skill.
function PoEGearSkillDamage(out)
	local own = damagePerSecond(out)
	local summons = out.Minion and damagePerSecond(out.Minion)
	if (summons or 0) > 0 then
		local group = build.skillsTab.socketGroupList[build.mainSocketGroup]
		local count = group and group.groupCount
		if group and not count then
			for _, gem in ipairs(group.gemList) do
				if gem.gemData and not gem.gemData.grantedEffect.support then count = gem.count; break end
			end
		end
		return (own or 0) + summons * (count or 1), "minion"
	end
	return own, (out.TotalDPS or 0) == 0 and (own or 0) > 0 and "dot" or nil
end
local function pick(out)
	local r = {}
	local dps, mode = PoEGearSkillDamage(out)
	r.MainDamageMode = mode
	if out.ChaosInoculation then r.ChaosInoculation = true end
	-- How much of each type of damage his mana takes before his life, in percent.
	for _, t in ipairs({ "Physical", "Fire", "Cold", "Lightning", "Chaos" }) do
		local share = math.min(100, (out.sharedMindOverMatter or 0) + (out[t .. "MindOverMatter"] or 0))
		if share > 0 then r["ManaTakes" .. t] = share end
	end
	for _, k in ipairs(STATS) do
		local v = k == "TotalDPS" and dps or out[k]
		if k == "ChaosMaximumHitTaken" and r.ChaosInoculation then v = nil end
		if type(v) == "number" and v == v and math.abs(v) < 1e300 then r[k] = math.floor(v * 100 + 0.5) / 100 end
	end
	return r
end
local function plain(s) return s and StripEscapes(tostring(s)) or nil end
-- What changes the attributes his skill gems ask for. Only written when something does; stage.gem_lacks() reads it.
local function gemRules(r)
	local db, mult = build.calcsTab.mainEnv.player.modDB, build.calcsTab.mainOutput.GlobalGemAttributeRequirements or 1
	if db:Flag(nil, "IgnoreAttributeRequirements") then mult = 0 end
	local spiritScale = (1 + db:Sum("INC", nil, "Spirit") / 100) * db:More(nil, "Spirit")
	if spiritScale ~= 1 then r.SpiritScale = spiritScale end
	if mult ~= 1 then r.GemNeedsTimes = mult end
	if db:Flag(nil, "GemAttributeRequirementsSatisfiedByHighestAttribute") then r.GemNeedsHighest = 1 end
	if db:Flag(nil, "StrengthSatisfiesMeleeWeaponsAndSkills") then r.GemNeedsMelee = 1 end
	return r
end

-- What the engine set aside of the Spirit for each gem, and for a Spectre what its monster asks for. Without a monster it takes a stand-in; stage.open_spirit() reads both.
local function reserved()
	local r, calcs_ = {}, build.calcsTab.calcs
	for _, skill in ipairs(build.calcsTab.mainEnv.player.activeSkillList) do
		local effect = skill.activeEffect
		if effect.srcInstance then
			local one = r[effect.srcInstance] or {}
			r[effect.srcInstance] = one
			local cost = skill.skillData.SpiritReservedBase
			if cost then
				one.booked = (one.booked or 0) + cost
				local count = skill.skillTypes[SkillType.MultipleReservation] and calcs_.getActiveSkillCount(skill) or 1
				one.each = math.max(one.each or 0, cost / math.max(count, 1))                 -- for one minion, with everything that makes it cheaper
			end
			if effect.grantedEffect.id == "SummonSpectrePlayer" and skill.minion then one.monster = skill.minion.minionData.spectreReservation end
		end
	end
	return r
end

local function groups()
	local r, spirit = {}, reserved()
	for i, g in ipairs(build.skillsTab.socketGroupList) do
		local gems = {}
		for _, gem in ipairs(g.gemList) do
			local one = spirit[gem] or {}
			gems[#gems + 1] = { booked = one.booked, booked_each = one.each, monster = one.monster, id = gem.gemData and gem.gemData.gameId, skill = (gem.gemData or gem.grantedEffect) and gem.skillId or nil, spec = gem.nameSpec, name = gem.gemData and gem.gemData.name or gem.nameSpec, level = gem.level, quality = gem.quality,
				support = gem.gemData and gem.gemData.grantedEffect and gem.gemData.grantedEffect.support or false }
		end
		r[#r + 1] = { index = i, main = i == build.mainSocketGroup, enabled = g.enabled, granted = g.source and true or nil, slot = g.slot, gems = gems }
	end
	return r
end
local function gear()
	local r = {}
	for _, slot in ipairs(build.itemsTab.orderedSlots) do
		local item = build.itemsTab.items[slot.selItemId]
		if item then
			local mods, bad = {}, {}
			for _, list in ipairs({ "enchantModLines", "runeModLines", "implicitModLines", "explicitModLines" }) do
				for _, line in ipairs(item[list] or {}) do
					local text = plain(itemLib.formatModLine(line, false, true))
					if text then
						mods[#mods + 1] = text
						if line.extra then bad[#bad + 1] = text end
					end
				end
			end
			local free = 0
			for i = 1, item.itemSocketCount or 0 do if (item.runes[i] or "None") == "None" then free = free + 1 end end
			r[#r + 1] = { slot = slot.slotName, idle = slot.weaponSet and slot.weaponSet ~= (build.calcsTab.mainEnv.weaponSet or 1) or nil, sockets = item.itemSocketCount, free_sockets = free, name = plain(item.name), base = item.baseName, rarity = item.rarity, item_level = item.itemLevel,
				quality = item.quality, base_spirit = item.base and item.base.spirit, mods = mods, not_counted_by_pob = #bad > 0 and bad or nil }
		end
	end
	return r
end
local function summary()
	local out = build.calcsTab.mainOutput
	local skill = build.calcsTab.mainEnv.player.mainSkill
	local source = skill and skill.activeEffect.srcInstance
	local warnings = {}
	for _, w in ipairs(build.controls.warnings and build.controls.warnings.lines or {}) do warnings[#warnings + 1] = plain(w) end
	local used, asc = build.spec:CountAllocNodes()
	local notables, ascendancy = {}, {}
	for _, node in pairs(build.spec.allocNodes) do
		if (node.type == "Notable" or node.type == "Keystone") then
			local list = node.ascendancyName and ascendancy or notables
			list[#list + 1] = node.dn
		end
	end
	table.sort(notables); table.sort(ascendancy)
	return { notables = notables, ascendancy_notables = ascendancy, pob_version = launch.versionNumber, level = build.characterLevel, class = build.spec.curClassName, ascendancy = build.spec.curAscendClassName ~= "None" and build.spec.curAscendClassName or nil,
		main_skill = skill and skill.activeEffect.grantedEffect.name,
		main_gem = source and source.gemData and source.gemData.name,
		main_kind = (function()
			local skill = build.calcsTab.mainEnv.player.mainSkill
			local types = skill and skill.skillTypes or {}
			return types[SkillType.Attack] and "attack" or types[SkillType.Spell] and "spell" or "other"
		end)(),
		passives_used = used, ascendancy_used = asc, stats = gemRules(pick(out)), skills = groups(), gear = gear(), warnings = warnings,
		config = build.configTab.input }
end
local function delta(base, new)
	local a, b, r = pick(base), pick(new), {}
	for _, k in ipairs(STATS) do
		if a[k] and b[k] and math.abs(a[k] - b[k]) > 0.005 then
			r[k] = { from = a[k], to = b[k], pct = a[k] > 0 and not k:find("Resist") and math.floor((b[k] / a[k] - 1) * 1000 + 0.5) / 10 or nil }
		end
	end
	return r
end
local function selectSkill(name)
	if not name then return end
	for i, g in ipairs(build.skillsTab.socketGroupList) do
		for _, gem in ipairs(g.gemList) do
			if gem.nameSpec == name or (gem.gemData and gem.gemData.name == name) then
				build.mainSocketGroup = i; build.modFlag = true; return true
			end
		end
	end
end

local cmd = {}
function cmd.summary(a) open(a.xml); if a.skill then assert(selectSkill(a.skill), "skill not socketed"); recalc() end; return summary() end

local function slotsFor(item)
	local r = {}
	for _, slot in ipairs(build.itemsTab.orderedSlots) do
		if not slot.nodeId and not slot.slotName:find("Set 3") and not (slot.slotName == "Ring 3" and slot.selItemId == 0) and build.itemsTab:IsItemValidForSlot(item, slot.slotName) then r[#r + 1] = slot.slotName end
	end
	return r
end
-- a.item = text copied in game with Ctrl+C
function cmd.whatif(a)
	open(a.xml); if a.skill then assert(selectSkill(a.skill), "skill not socketed"); recalc() end
	local item = new("Item"):Item(a.item)
	assert(item.base, "PoB could not read this item")
	item:BuildModList()
	local bad = {}
	for _, list in ipairs({ "enchantModLines", "runeModLines", "implicitModLines", "explicitModLines" }) do
		for _, line in ipairs(item[list] or {}) do if line.extra then bad[#bad + 1] = plain(line.line) end end
	end
	local calc, base = build.calcsTab:GetMiscCalculator()
	local r = { item = plain(item.name), base = item.baseName, required_level = item.requirements and item.requirements.level, not_counted_by_pob = bad, slots = {} }
	for _, slot in ipairs(a.slot and { a.slot } or slotsFor(item)) do
		local cur = build.itemsTab.items[build.itemsTab.slots[slot].selItemId]
		r.slots[#r.slots + 1] = { slot = slot, replaces = cur and plain(cur.name) or "(empty)", changes = delta(base, calc({ repSlotName = slot, repItem = item }, true)) }
	end
	return r
end
-- What one typical roll of each stat is worth right now
function cmd.weights(a)
	open(a.xml); if a.skill then assert(selectSkill(a.skill), "skill not socketed"); recalc() end
	local cfg = build.configTab
	local list = cfg.configSets[cfg.activeConfigSetId].customModsList
	local base = pick(build.calcsTab.mainOutput)
	local block = { title = "Gear test", enabled = true, text = "" }
	list[#list + 1] = block
	local r = {}
	for _, line in ipairs(a.mods) do
		block.text = line
		cfg:BuildModList(); recalc()
		local o = pick(build.calcsTab.mainOutput)
		local parsed, extra = modLib.parseMod(line)
		r[#r + 1] = { mod = line, counted = parsed ~= nil and not extra, dps_pct = base.TotalDPS and base.TotalDPS > 0 and math.floor((o.TotalDPS / base.TotalDPS - 1) * 10000 + 0.5) / 100 or nil,
			ehp_pct = base.TotalEHP and base.TotalEHP > 0 and math.floor((o.TotalEHP / base.TotalEHP - 1) * 10000 + 0.5) / 100 or nil, life = (o.Life or 0) - (base.Life or 0) }
	end
	table.remove(list)
	return { base = base, weights = r }
end
-- Notables within reach, valued per point spent including the path
function cmd.nodes(a)
	open(a.xml); if a.skill then assert(selectSkill(a.skill), "skill not socketed"); recalc() end
	local calc, base = build.calcsTab:GetMiscCalculator()
	local b, r, pathJewels = pick(base), {}, {}
	for socket, id in pairs(build.spec.jewels or {}) do
		local item = build.itemsTab.items[id]
		local j = item and item.jewelData
		if build.spec.allocNodes[socket] and j and not j.limitDisabled and (j.intuitiveLeapLike or j.fromNothingKeystone or j.alternateClassStart) then
			pathJewels[#pathJewels + 1] = plain(item.title or item.name)
		end
	end
	table.sort(pathJewels)
	for id, node in pairs(build.spec.nodes) do
		if not node.alloc and node.path and not node.ascendancyName and (node.type == "Notable" or node.type == "Keystone") and #node.path <= (a.depth or 6) then
			local add = {}
			for _, n in ipairs(node.path) do add[n] = true end
			local o = pick(calc({ addNodes = add }, true))
			local n = #node.path
			local dps = b.TotalDPS and b.TotalDPS > 0 and (o.TotalDPS / b.TotalDPS - 1) * 100 or 0
			local ehp = b.TotalEHP and b.TotalEHP > 0 and (o.TotalEHP / b.TotalEHP - 1) * 100 or 0
			r[#r + 1] = { name = node.dn, type = node.type, points = n, dps_pct = math.floor(dps * 10 + .5) / 10, ehp_pct = math.floor(ehp * 10 + .5) / 10,
				per_point = math.floor((dps + ehp) / n * 100 + .5) / 100, stats = node.sd }
		end
	end
	table.sort(r, function(x, y) return x.per_point > y.per_point end)
	while #r > (a.limit or 25) do table.remove(r) end
	return { base = b, nodes = r, path_jewels = pathJewels }
end

-- A guide exported for the game's Build Planner: PoB reads the tree and gems, the gear comes from its slot notes.
function cmd.guide(a)
	open(nil)
	local tab = build.importTab
	tab:ImportBuildPlannerTree(a.path); check()
	tab:ImportBuildPlannerSkills(a.path); check()
	build.characterLevel = a.level; build.characterLevelAutoMode = false
	local skipped = {}
	for _, entry in ipairs(a.items) do
		local item
		if entry.unique then
			for raw in pairs(main.uniqueDB.list) do
				local candidate = main.uniqueDB.list[raw]
				if candidate.title == entry.unique then item = new("Item"):Item(candidate.raw or raw); break end
			end
		else
			item = new("Item"):Item("Rarity: RARE\nGuide item\n" .. entry.base .. "\n" .. table.concat(entry.mods, "\n"))
		end
		local slot = build.itemsTab.slots[entry.slot]
		if item and item.base and slot then
			item:BuildModList()
			build.itemsTab:AddItem(item, true)
			slot:SetSelItemId(item.id)
			slot.active = true
		else
			skipped[#skipped + 1] = entry.slot
		end
	end
	build.itemsTab:PopulateSlots()
	recalc(); setPenalty(-60); selectSkill(a.skill); recalc()
	local r = summary(); r.skipped = skipped
	if a.out then writeFile(a.out, assert(build:SaveDB(a.out))) end
	return r
end

-- How much each slot could gain from a decent rare at this level, and which stats would do it.
local WANTED = { "Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt" }
local FALLBACK = { ["Weapon 1"] = "Bow", ["Weapon 2"] = "Quiver", Helmet = "Helmet", ["Body Armour"] = "Body Armour", Gloves = "Gloves", Boots = "Boots",
	Amulet = "Amulet", ["Ring 1"] = "Ring", ["Ring 2"] = "Ring", Belt = "Belt" }
local function bestBase(kind, subType, level)
	local best, score
	for key, base in pairs(data.itemBases) do
		local name = base.name or key
		local need = base.req and base.req.level or 1
		if base.type == kind and not base.hidden and not name:find("Runeforged") and need <= level and (not subType or base.subType == subType) then
			local s = need
			if base.weapon then s = ((base.weapon.PhysicalMin or 0) + (base.weapon.PhysicalMax or 0)) * base.weapon.AttackRateBase end
			if base.armour then s = (base.armour.Evasion or 0) + (base.armour.EnergyShield or 0) * 2 + (base.armour.Armour or 0) end
			if not score or s > score or (s == score and name < best) then best, score = name, s end
		end
	end
	return best
end
function cmd.outlook(a)
	open(a.xml)
	local level = a.level or build.characterLevel
	local calc, base = build.calcsTab:GetMiscCalculator()
	local function value(out, ref)
		local dps = ref.TotalDPS and ref.TotalDPS > 0 and (out.TotalDPS / ref.TotalDPS - 1) * 100 or 0
		local ehp = ref.TotalEHP and ref.TotalEHP > 0 and (out.TotalEHP / ref.TotalEHP - 1) * 100 or 0
		return dps, ehp
	end
	local round = function(x) return math.floor(x * 10 + 0.5) / 10 end
	local result = {}
	for _, slotName in ipairs(WANTED) do
		local slot = build.itemsTab.slots[slotName]
		local cur = build.itemsTab.items[slot.selItemId]
		local kind = cur and cur.base and cur.base.type or FALLBACK[slotName]
		local jewellery = kind == "Ring" or kind == "Amulet" or kind == "Belt"
		local baseName = jewellery and cur and cur.rarity ~= "UNIQUE" and cur.baseName or bestBase(kind, cur and cur.rarity ~= "UNIQUE" and cur.base.subType or (not jewellery and kind ~= "Bow" and kind ~= "Quiver" and "Evasion") or nil, level)
		if baseName then
			local function make(lines)
				local item = new("Item"):Item("Rarity: RARE\nTest\n" .. baseName .. "\nItem Level: " .. level .. "\nQuality: 0\n" .. table.concat(lines, "\n"))
				item:BuildModList()
				return item
			end
			local blank = make({})
			local ref = calc({ repSlotName = slotName, repItem = blank }, true)
			-- One step below the best tier this level can roll, so the target is something people actually list.
			local tiers = {}
			for id, mod in pairs(data.itemMods.Item) do
				if (mod.type == "Prefix" or mod.type == "Suffix") and mod.level <= level and blank:GetModSpawnWeight(mod) > 0 then
					local g = tiers[mod.group] or {}; tiers[mod.group] = g; g[#g + 1] = mod
				end
			end
			local rated = {}
			for group, list in pairs(tiers) do
				table.sort(list, function(x, y) if x.level ~= y.level then return x.level > y.level end return tostring(x[1]) < tostring(y[1]) end)
				local mod = list[2] or list[1]
				local lines = {}
				for i, line in ipairs(mod) do lines[i] = "{range:0.5}" .. line end
				local d, e = value(calc({ repSlotName = slotName, repItem = make(lines) }, true), ref)
				if d + e > 0.3 then rated[#rated + 1] = { kind = mod.type, lines = lines, text = table.concat(mod, ", "), dps = d, ehp = e, score = d + e, group = group } end
			end
			table.sort(rated, function(x, y) if x.score ~= y.score then return x.score > y.score end return x.group < y.group end)
			local count, lines, wants = { Prefix = 0, Suffix = 0 }, {}, {}
			for _, r in ipairs(rated) do
				if #wants < 6 then wants[#wants + 1] = { text = r.text, dps = round(r.dps), ehp = round(r.ehp) } end
				if count[r.kind] < 2 then
					count[r.kind] = count[r.kind] + 1
					for _, l in ipairs(r.lines) do lines[#lines + 1] = l end
				end
			end
			local out = calc({ repSlotName = slotName, repItem = make(lines) }, true)
			local d, e = value(out, base)
			result[#result + 1] = { slot = slotName, base = baseName, wants = wants, dps = round(d), ehp = round(e), current = cur and plain(cur.name) or nil, changes = delta(base, out) }
		end
	end
	return { level = level, slots = result }
end

-- What each of another player's items would do on this character. Same settings, so the numbers are like for like.
function cmd.borrow(a)
	open(a.theirs)
	local theirs = {}
	for _, slotName in ipairs(WANTED) do
		local item = build.itemsTab.items[build.itemsTab.slots[slotName].selItemId]
		if item and item.base then theirs[#theirs + 1] = { slot = slotName, raw = item:BuildRaw(), kind = item.base.type } end
	end
	open(a.xml)
	local calc, base = build.calcsTab:GetMiscCalculator()
	local r = {}
	for _, t in ipairs(theirs) do
		local item = new("Item"):Item(t.raw)
		local cur = build.itemsTab.items[build.itemsTab.slots[t.slot].selItemId]
		if item.base then
			item:BuildModList()
			local usable = not t.slot:find("Weapon") or not cur or not cur.base or cur.base.type == t.kind
			r[#r + 1] = { slot = t.slot, name = plain(item.name), required_level = item.requirements and item.requirements.level, other_weapon = not usable or nil,
				changes = usable and delta(base, calc({ repSlotName = t.slot, repItem = item }, true)) or nil }
		end
	end
	return { slots = r }
end

-- Crafting. An item as plain data: what a craft may change (explicit lines) apart from what it may not.
local function parts(item)
	local lines = {}
	for _, line in ipairs(item.explicitModLines or {}) do
		local text = plain(itemLib.formatModLine(line, false, true))
		if text then lines[#lines + 1] = { text = text, desecrated = line.desecrated or line.unveiled or nil, crafted = line.crafted or nil, fractured = line.fractured or nil } end
	end
	local runes = {}
	for i, rune in ipairs(item.runes or {}) do runes[i] = rune end
	return { name = plain(item.name), base = item.baseName, kind = item.base.type, sub = item.base.subType, rarity = item.rarity, item_level = item.itemLevel, quality = item.quality,
		corrupted = item.corrupted or nil, mirrored = item.mirrored or nil, sanctified = item.sanctified or nil, sockets = item.itemSocketCount or 0, socket_limit = item.base.socketLimit or 0, runes = runes,
		required_level = item.requirements and item.requirements.level, lines = lines,
		text = item:BuildRaw(), rune_lines = (#(item.runeModLines or {}) > 0 or (item.raw or ""):find("(rune)", 1, true)) and true or nil }
end
-- Everything about an item except its explicit lines. It always gets a name, because a rare needs one and white and blue items have none.
local function shell(item)
	local head, keep = { "Rarity: RARE", "Crafting test", item.baseName }, nil
	local n = 0
	for line in (item:BuildRaw() .. "\n"):gmatch("(.-)\n") do
		n = n + 1
		if n > (item.title and 3 or 2) then
			if keep == nil then
				local count = line:match("^Implicits: (%d+)")
				if count then keep = tonumber(count) end
				-- PoB's own affix list would bring back the modifiers that were taken off.
				if line ~= "Crafted: true" and not line:match("^Prefix: ") and not line:match("^Suffix: ") then head[#head + 1] = line end
			elseif keep > 0 then
				keep = keep - 1; head[#head + 1] = line
			end
		end
	end
	assert(keep, "PoB could not read this item")
	return head
end
-- The same item with other explicit lines, quality or runes.
local function remake(head, v)
	local raw, quality = {}, false
	for i, line in ipairs(head) do
		if v.quality and line:match("^Quality:") then line = "Quality: " .. v.quality; quality = true end
		if v.quality and not quality and line:match("^Implicits:") then raw[#raw + 1] = "Quality: " .. v.quality end
		raw[#raw + 1] = line
	end
	for _, line in ipairs(v.lines) do raw[#raw + 1] = line end
	local made = new("Item"):Item(table.concat(raw, "\n"))
	if v.runes then
		made.itemSocketCount = math.max(made.itemSocketCount or 0, #v.runes)
		for i, rune in ipairs(v.runes) do made.runes[i] = rune end
		made:UpdateRunes()
	end
	made:BuildModList()
	return made
end
-- a.items = { { slot, item (text, optional) } }: describe only
function cmd.parts(a)
	open(a.xml)
	local r = {}
	for _, want in ipairs(a.items) do
		local item = want.item and new("Item"):Item(want.item) or build.itemsTab.items[build.itemsTab.slots[want.slot].selItemId]
		if item and item.base then
			local p = parts(item); p.slot = want.slot or slotsFor(item)[1]; r[#r + 1] = p
			if want.item then       -- what it needs, and what he has without the item it would replace
				local need, bare = item.requirements or {}, build.calcsTab:GetMiscCalculator()({ repSlotName = p.slot }, false)
				p.needs = { Strength = need.strMod or 0, Dexterity = need.dexMod or 0, Intelligence = need.intMod or 0 }
				p.has = { Strength = bare.Str, Dexterity = bare.Dex, Intelligence = bare.Int }
			end
		end
	end
	return { level = build.characterLevel, items = r }
end
-- a.items = { { slot, item, variants = { { lines, quality, runes } } } }: damage and toughness of every variant when worn
function cmd.variants(a)
	open(a.xml)
	local calc, base = build.calcsTab:GetMiscCalculator()
	local r = {}
	for _, want in ipairs(a.items) do
		local item = want.item and new("Item"):Item(want.item) or build.itemsTab.items[build.itemsTab.slots[want.slot].selItemId]
		local out, head = {}, shell(item)
		for i, v in ipairs(want.variants) do
			local o = calc({ repSlotName = want.slot, repItem = remake(head, v) }, false)
			out[i] = { dps = o.TotalDPS or 0, ehp = o.TotalEHP or 0 }
		end
		r[#r + 1] = { slot = want.slot, results = out }
	end
	return { worn = { dps = base.TotalDPS or 0, ehp = base.TotalEHP or 0 }, items = r }
end
-- The main skill with other support gems. a.sets = { { "Support name", ... } }
function cmd.supports(a)
	open(a.xml); if a.skill then assert(selectSkill(a.skill), "skill not socketed"); recalc() end
	local tab, group = build.skillsTab, build.skillsTab.socketGroupList[build.mainSocketGroup]
	local active, before = nil, {}
	for i, gem in ipairs(group.gemList) do
		before[i] = gem
		if gem.gemData and not gem.gemData.grantedEffect.support then active = active or gem end
	end
	local function run(list)
		group.gemList = list; tab:ProcessSocketGroup(group); recalc()
		local bad = {}
		for _, gem in ipairs(list) do if gem.errMsg or not gem.gemData then bad[#bad + 1] = gem.nameSpec end end
		local o = pick(build.calcsTab.mainOutput)
		return { dps = o.TotalDPS or 0, mana = o.ManaCost, rejected = #bad > 0 and bad or nil }
	end
	local r = { now = run(before), sets = {} }
	for i, names in ipairs(a.sets) do
		local list = { active }
		for _, name in ipairs(names) do list[#list + 1] = { nameSpec = name, level = 1, quality = 0, enabled = true, enableGlobal1 = true, enableGlobal2 = true, count = 1, statSet = {}, statSetCalcs = {} } end
		r.sets[i] = run(list)
	end
	return r
end

-- A ready-made trade search for one slot, from PoB's own generator. Builds a link; sends nothing.
function cmd.trade(a)
	open(a.xml); if a.skill then assert(selectSkill(a.skill), "skill not socketed"); recalc() end
	local slot = assert(build.itemsTab.slots[a.slot], "unknown slot: " .. tostring(a.slot))
	local gen = new("TradeQueryGenerator"):TradeQueryGenerator(build.itemsTab.tradeQuery)
	local query, err
	gen.requesterContext = {}
	gen.requesterCallback = function(_, q, e) query, err = q, e end
	gen:StartQuery(slot, { includeCorrupted = false, includeMirrored = false, includeRunes = false, jewelType = "Base", maxPrice = a.max_price, maxPriceType = a.currency,
		maxLevel = a.max_level or build.characterLevel, requiredMods = {}, blockedMods = {},
		statWeights = { { stat = "TotalDPS", weightMult = a.dps or 1 }, { stat = "TotalEHP", weightMult = a.ehp or 1 } } })
	assert(gen.calcContext.co, "PoB cannot search this slot")
	local co = gen.calcContext.co
	while coroutine.status(co) ~= "dead" do
		local ok, e = coroutine.resume(co, gen)
		assert(ok, e)
	end
	gen.calcContext.co = nil
	gen:FinishQuery(); check()
	assert(not err, err)
	local top = {}
	for i = 1, math.min(12, #gen.modWeights) do
		local w = gen.modWeights[i]
		top[i] = { id = w.tradeModId, weight = w.weight, value = w.meanStatDiff }
	end
	local cur = build.itemsTab.items[slot.selItemId]
	return { slot = a.slot, replaces = cur and plain(cur.name) or "(empty)", query = query, top = top }
end

function dispatch(name, args)
	local ok, r = xpcall(function() return assert(cmd[name], "unknown command")(json.decode(args)) end, function(e) return debug.traceback(tostring(e), 2) end)
	return json.encode(ok and { ok = true, result = r } or { ok = false, error = r, log = { unpack(logLines, math.max(1, #logLines - 15)) } })
end

-- ==== gearplan.py: begin. Only gearplan.py and advisor.py use these commands. ====
do
local ELEMENTS = { "Fire", "Cold", "Lightning", "Chaos" }
local function look(out)
	local r = pick(out)
	for _, e in ipairs(ELEMENTS) do r[e .. "ResistTotal"] = out[e .. "ResistTotal"]; r[e .. "ResistMax"] = out[e .. "ResistOverCap"] > 0 and out[e .. "Resist"] or out["Missing" .. e .. "Resist"] + out[e .. "Resist"] end
	r.Level, r.ProjectileSpeedMod = build.characterLevel, out.ProjectileSpeedMod
	return r
end
-- What this item asks of one attribute, and which value of his counts for it. The item knows its own lines, such as "30% reduced Attribute Requirements"; the
-- base alone counts only when it did not say. The engine's own "RequirementsOn" is no help: it calls the weapon of the set in use "Weapon 1", whichever set that is.
local function asks(item, name, a, out)
	local db, key, weapon = build.calcsTab.mainEnv.player.modDB, a:lower(), item.base and item.base.weapon
	if db:Flag(nil, "IgnoreAttributeRequirements") or a == "Str" and weapon and name:find("^Weapon 1") and db:Flag(nil, "IgnoreMainHandStrRequirement") then return 0 end
	local own = (item.requirements or {})[key .. "Mod"] or (item.base and item.base.req or {})[key] or 0
	return math.floor(own * (out[weapon and "GlobalWeaponAttributeRequirements" or "GlobalItemAttributeRequirements"] or 1))
end
-- With Jarngreipr his Strength can stand for the other attributes of a melee weapon. It is told beside what he really has, never in place of it.
local function strength_counts(item)
	local kind = item and item.base and item.base.weapon and build.data.weaponTypeInfo[item.base.type]
	return kind and kind.melee and build.calcsTab.mainEnv.player.modDB:Flag(nil, "StrengthSatisfiesMeleeWeaponsAndSkills") or false
end
-- The main skill that works with what he holds, or nil, and whether it is an attack. Without the item that grants it, the engine goes on with another skill.
local function main_works()
	local skill = build.calcsTab.mainEnv.player.mainSkill
	if not skill or skill.activeEffect.statSet.skillFlags.disable then return nil end
	return skill.activeEffect.grantedEffect.id, skill.skillTypes[SkillType.Attack] or false
end
-- What every worn item asks for, and what he has without that item: its own bonus does not count. An item he cannot use gives nothing,
-- so it comes off before the others are looked at. Only the weapons of the set in use count.
-- Every place that can hold an item with attributes (more rings, jewels, the weapons of a second set) is judged the same way.
local function judged()
	local tab, found, names, listed, more = build.itemsTab, {}, {}, {}, nil
	local now, worked, attack = build.calcsTab.mainEnv.weaponSet or 1, main_works()
	for _, name in ipairs(WANTED) do names[#names + 1], listed[name] = name, true end
	local others = {}
	for name, slot in pairs(tab.slots) do
		if not listed[name] and tab.items[slot.selItemId] and not name:find("^Flask") and not name:find("^Charm") then others[#others + 1] = name end
	end
	table.sort(others)
	for _, name in ipairs(others) do names[#names + 1] = name end
	repeat
		local calc, off = build.calcsTab:GetMiscCalculator(), {}
		local out = build.calcsTab.mainOutput
		for _, name in ipairs(names) do
			local slot = tab.slots[name]
			local item = slot and tab.items[slot.selItemId]
			if not (slot and slot.weaponSet and slot.weaponSet ~= now) and not (found[name] and found[name].off) and (item or listed[name]) then
				local req, base, bare = item and item.requirements or {}, item and item.base and item.base.req or {}, item and calc({ repSlotName = name }, false) or out
				local row = { slot = name, name = item and plain(item.name) or nil, level = math.max(req.level or 0, base.level or 0), needs = {}, has = {}, instead = strength_counts(item) and bare.Str or nil, weapon = item and item.base and item.base.weapon and true or nil, grants = item and #(item.grantedSkills or {}) > 0 or nil }
				row.off = row.level > build.characterLevel
				for _, a in ipairs({ "Str", "Dex", "Int" }) do
					local key = a:lower()
					row.needs[key], row.has[key] = item and asks(item, name, a, out) or 0, bare[a] or 0
					row.off = row.off or row.needs[key] > math.max(row.has[key], row.instead or 0)
				end
				found[name] = row
				if row.off then off[#off + 1], more = name, more or not listed[name] or nil end
			end
		end
		for _, name in ipairs(off) do tab.slots[name]:SetSelItemId(0) end
		if #off > 0 then recalc() end
	until #off == 0
	-- What he can't use stops his main skill only if that is an attack and this its weapon, or if the skill is gone without it.
	local stopped = worked and main_works() ~= worked
	for name, row in pairs(found) do
		local held = tab.slots[name] and tab.slots[name].weaponSet
		row.stops = row.off and (held and (row.weapon and attack or stopped) or stopped and row.grants) and true or nil
	end
	return found, more
end
-- What his gems ask for with the set that is loaded now, after everything he cannot use came off.
local function gem_row(more)
	local out, rules = build.calcsTab.mainOutput, gemRules({})
	return { slot = "Gems", level = 0, more = more, rules = next(rules) and rules or nil, spirit = out.Spirit, spirit_free = out.SpiritUnreserved, needs = { str = out.ReqStr or 0, dex = out.ReqDex or 0, int = out.ReqInt or 0 }, has = { str = out.Str or 0, dex = out.Dex or 0, int = out.Int or 0 } }
end
-- The build with another weapon set in his hands. The whole build is calculated again, so gems, passives and Spirit of that set count, too.
local function hold(set)
	build.itemsTab.activeItemSet.weaponSet = set
	build.skillsTab.GetSocketGroupWeaponSet = function() return set end      -- also for a main skill that belongs to one set
	recalc()
end
-- The rows of the ten usual slots and his gems ("Gems"), for the weapon set in use. A weapon of the other set is `idle`: it is judged with its own set.
-- The row "Gems" also tells `more` (something came off in another place), `weapon_off` (what he holds, cannot use and needs for his main skill) and `other`:
-- { { set, worn = the rows of everything he wears and of his gems, judged with that set } }. What he buys has to work with all of them. `also`: the rows of every
-- other place that counts now, such as the weapons when the second set is in use. Leaves the open build changed. path: the build that is open.
local function worn_check(path)
	local now, other, mine = build.calcsTab.mainEnv.weaponSet or 1, {}, {}
	for set = 1, 3 do
		local filled, tab = false, build.itemsTab
		for _, slot in pairs(tab.slots) do filled = filled or slot.weaponSet == set and tab.items[slot.selItemId] ~= nil end
		if filled and set ~= now then
			hold(set)
			local found, more = judged()
			local worn = {}
			for name, row in pairs(found) do
				if row.name then worn[#worn + 1] = row end
				if tab.slots[name].weaponSet == set then mine[name] = row end
			end
			table.sort(worn, function(a, b) return a.slot < b.slot end)
			worn[#worn + 1] = gem_row(more)
			other[#other + 1] = { set = set, worn = worn }
			open(path)                                 -- nothing of the switch stays behind
		end
	end
	local found, more = judged()
	local r, out, weapon_off, also, usual = {}, build.calcsTab.mainOutput, {}, {}, {}
	for _, name in ipairs(WANTED) do usual[name] = true end
	for name, row in pairs(found) do if not usual[name] and row.name then also[#also + 1] = row end end
	table.sort(also, function(a, b) return a.slot < b.slot end)
	for _, name in ipairs(WANTED) do
		local row = found[name]
		if not row then row = mine[name] or { slot = name, level = 0, needs = { str = 0, dex = 0, int = 0 }, has = { str = out.Str or 0, dex = out.Dex or 0, int = out.Int or 0 }, off = false }; row.idle = true end
		r[#r + 1] = row
	end
	for _, row in pairs(found) do if row.stops and row.name then weapon_off[#weapon_off + 1] = row.name end end
	table.sort(weapon_off)
	local last = gem_row(more)
	last.weapon_off, last.other, last.also, last.set = #weapon_off > 0 and weapon_off or nil, #other > 0 and other or nil, #also > 0 and also or nil, now
	r[#r + 1] = last
	return r
end
function cmd.worn_check(a) open(a.xml); return { level = build.characterLevel, worn = worn_check(a.xml) } end
-- The summary of the whole build, and with it each resistance by source, what the items hold and the attribute passives.
function cmd.plan_facts(a)
	open(a.xml)
	local db, out = build.calcsTab.mainEnv.player.modDB, build.calcsTab.mainOutput
	local r = summary()
	r.stats, r.resist, r.attribute_nodes = gemRules(look(out)), {}, {}
	for _, e in ipairs(ELEMENTS) do
		local rows = {}
		for _, m in ipairs(db:Tabulate("BASE", nil, unpack(e == "Chaos" and { "ChaosResist" } or { e .. "Resist", "ElementalResist" }))) do
			local source = m.mod.source or "unknown"
			local node = build.spec.nodes[tonumber(source:match("^Tree:(%d+)"))]
			rows[#rows + 1] = { value = m.value, source = source, name = node and node.dn or nil, quest = node and node.isQuestReward or nil }
		end
		r.resist[e:lower()] = { total = out[e .. "ResistTotal"], now = out[e .. "Resist"], cap = r.stats[e .. "ResistMax"], rows = rows }
	end
	for _, g in ipairs(r.gear) do
		local item = build.itemsTab.items[build.itemsTab.slots[g.slot].selItemId]
		g.id, g.kind, g.required_level = item.id, item.base and item.base.type, item.requirements and item.requirements.level
	end
	for _, node in pairs(build.spec.allocNodes) do
		if node.isAttribute and (node.allocMode or 0) == 0 then r.attribute_nodes[node.dn] = (r.attribute_nodes[node.dn] or 0) + 1 end
		if node.isQuestReward then r.quest_rewards = (r.quest_rewards or 0) + 1 end
	end
	r.worn = worn_check(a.xml)                    -- last, because it takes things off
	return r
end
-- One change at a time on the whole character, to choose what is worth a full check. a.items = { { slot, item = text } or { slot, runes, quality } for the item he wears }
function cmd.plan_try(a)
	open(a.xml)
	local tab, calc, r = build.itemsTab, build.calcsTab:GetMiscCalculator(), {}
	for i, want in ipairs(a.items) do
		local ok, found = pcall(function()
			local item = new("Item"):Item(want.item or tab.items[tab.slots[want.slot].selItemId]:BuildRaw())
			assert(item.base and tab:IsItemValidForSlot(item, want.slot), "this does not fit")
			if want.quality then item.quality = want.quality end
			if want.runes and #want.runes > 0 then
				item.itemSocketCount = math.max(item.itemSocketCount or 0, #want.runes)
				for n, rune in ipairs(want.runes) do item.runes[n] = rune end
				item:UpdateRunes()
			end
			item:BuildModList()
			local need = item.requirements or {}
			local out = calc({ repSlotName = want.slot, repItem = item }, true)
			local stats = pick(out)
			stats.Level = build.characterLevel
			return { stats = stats, required_level = need.level or 0, needs = { str = asks(item, want.slot, "Str", out), dex = asks(item, want.slot, "Dex", out), int = asks(item, want.slot, "Int", out) }, text = not want.item and item:BuildRaw() or nil }
		end)
		r[i] = ok and found or { failed = tostring(found):match("([^:]*)$") }
	end
	return { tried = r }
end
-- Damage against an enemy with these resistances.
function cmd.plan_damage(a)
	open(a.xml)
	for _, e in ipairs(ELEMENTS) do build.configTab.input["enemy" .. e .. "Resist"] = a.resist[e:lower()] or 0 end
	build.configTab:BuildModList(); recalc()
	return { dps = PoEGearSkillDamage(build.calcsTab.mainOutput) or 0 }
end
end
-- ==== gearplan.py: end ====
