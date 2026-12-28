"""Which skill and support gems to get or raise first, for now, for the next stage and for endgame.

order(build, stage) collects what could change, lets Path of Building test each change alone with the whole gem swapped in, prices it
through rates.py and ranks it by help for the price. 'do now' has one rule: the complete change was written into a copy of the build, the
engine read that copy, and nothing new is unmet (attributes, Spirit, skill places, gem levels) and the main skill can still be paid with the
mana there is. Everything else is 'later' with what is missing. The engine cannot judge clear speed, uptime or comfort; there the guide
decides, and `by` says so. Gains are measured one at a time and are never added up. Two 'do now' entries of which only one helps are a choice (`either_or`).

Started as a program, this file is the engine worker: a job as JSON on stdin, the measurements as JSON on stdout. No network.
"""
from collections import Counter
from functools import lru_cache
import importlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import live
import rates
import stage as truth

GUIDES = HERE.parent / "guides"      # empty in this version
STAGES = (("Early.xml", 75, "Early"), ("midgame.xml", 85, "midgame"), ("Hybrid Endgame.xml", 90, "Hybrid"))
ORBS = {3: "Lesser Jeweller's Orb", 4: "Greater Jeweller's Orb", 5: "Perfect Jeweller's Orb"}  # they set this many support sockets; a new gem has 2
SLOTS = 5
FULL_LEVEL = 65                                              # from here on a real character has quest rewards
ELEMENTS, RESIST, ENEMY_LEVEL = ("Fire", "Cold", "Lightning"), (0, 50), 82       # every gem is tested on both enemies; 82 is the level of the engine's pinnacle preset
SHOWN = 8                                                    # entries on the page; the rest is behind "more"
PRICELESS = "price not known"                                # it helps and nothing else is missing, but nobody can say whether it is cheap
SHARE = (("do now", 5), (PRICELESS, 0), ("save up for", 2), ("not worth it", 1))     # in this order, so that what he can use today stands before what waits; how many each group gets while the others need their room; the last one never gets more
HELPS = 3                                                    # percent damage, life, evasion or energy shield; less is not a measured benefit
EASY = 60                                                    # Exalted; anything dearer is something to save up for, at any stage
LOW_MANA = 3                                                 # seconds of steady fire from a full pool
PRISM = 5                                                    # quality per Gemcutter's Prism
BUDGET = {"now": 10, "next": 60, "endgame": 600}             # Exalted that count as easy to spend at this stage; dearer things sink in the order
CAP = {"now": 1, "next": 5, "endgame": None}                 # the dearest lineage gem worth naming, in Divine
GUIDE_MAIN = ("Lightning Arrow", "Lightning Rod")             # the saved guides are for these two together, on a Deadeye
SOCKET_ORDER = ("Lightning Rod", "Lightning Arrow", "Herald of Thunder")
QUALITY_ORDER = ("Lightning Rod", "Herald of Thunder", "Voltaic Mark", "Lightning Arrow")
SPIRIT_ORDER = ("Herald of Thunder", "Wind Dancer", "Projected Mirage", "Ghost Dance")
WEIGHT = {"Lightning Arrow": 1, "Lightning Rod": 1, "Herald of Thunder": .6, "Projected Mirage": .4, "Mirage Deadeye": .4}     # how much of the build a skill is; others .3
HELP = {"support": 8, "socket": 8, "new skill": 10, "quality": 3, "level": 4}      # what the guide's word alone counts for, on the scale of percent damage
DEFENCE = ("Wind Dancer", "Ghost Dance")                     # what little they hit for is not why they are used
NOTE = "notes: deadeye, "
# Fubgun's page of 20 December. It differs a little from his exported builds, so it only fills sockets the export leaves open.
PAGE = {"Lightning Arrow": ("Elemental Armament II", "Rapid Attacks II", "Innervate", "Heavy Projectiles II"),
        "Lightning Rod": ("Concentrated Area", "Elemental Armament II", "Deliberation", "Lightning Attunement", "Heavy Projectiles II")}
EXTRA_SKILLS = {"Voltaic Mark": ("Prolonged Duration II", "Eternal Mark", "Charged Mark")}
NEEDS = {"Voltaic Mark": ("Electrocuting Arrow",)}            # its bonus starts only when the marked enemy is electrocuted
SUPPORT_AREA = {1: 4, 2: 16, 3: 33, 4: 45, 5: 55}            # lowest area level that drops an uncut support gem (note: item_sources.md)
NO_AILMENT = ("Elemental Focus", "Elemental Confluence")
# What a support needs its skill to start, by the element that can start it.
STARTS = (("Fire", r"ignit|burning|fire exposure"), ("Cold", r"freez|frozen|chill|cold exposure"), ("Lightning", r"shock|electrocut|lightning exposure"), ("Physical", r"bleed|incision"), ("Chaos", r"poison"),
          ("any", r"exposure on targets|increasing the effect of that exposure"))
NEVER = {"Lightning Arrow": ("Elemental Focus", "Elemental Confluence")}           # they stop it from shocking, and Innervate and the Herald need shocks
SACRIFICE = ("Extraction", "Guatelitzi's Ablation", "Sacrificial Offering")          # they take Life with each use. What that does to the Life of 1 from Chaos Inoculation is not known, so they are not advised there
CLEAR = ("Fork", "Innervate", "Blinding Potency", "Durability I", "Durability II", "Overabundance I", "Overabundance II", "Cooldown Recovery II", "Knockback", "Chain I", "Chain II")
WHY = {
    "Elemental Armament I": "More elemental attack damage.", "Elemental Armament II": "25% more elemental attack damage, for 20% more mana.",
    "Rapid Attacks I": "Increased attack speed.", "Rapid Attacks II": "20% increased attack speed. That adds to your other increases, so the real gain is smaller. Mana drains faster too.",
    "Innervate": "25% of damage as extra lightning for 5 seconds after this very skill shocks or electrocutes. The skill has 50% less chance to shock.", "Charged Shots II": "Every third shot gets 60% extra lightning damage, for 20% more mana.",
    "Heavy Projectiles II": "15% more projectile damage without costing more mana. Arrows fly slower.", "Fork": "Arrows split at the first enemy, so packs die faster. It does little on a lone boss.",
    "Concentrated Area": "30% more area damage in a circle half as big. Good when the target stands still.", "Deliberation": "20% more damage, but you move slower while using the skill. That suits rods and mirages.",
    "Lightning Attunement": "25% of damage as extra lightning, but half as much cold and fire damage.", "Elemental Focus": "25% more elemental damage, but the skill can no longer shock.",
    "Close Combat II": "Up to 30% more damage, only when you stand almost on the target. Risky for a careful player.", "Longshot II": "More damage the farther away the target is.",
    "Cooldown Recovery II": "The skill is ready again sooner.", "Rapid Casting II": "The skill is used faster.", "Overabundance I": "One more tornado at once.",
    "Overabundance II": "Two tornados at once, but each lasts 40% shorter.", "Durability I": "The tornado takes more hits before it ends.", "Blinding Potency": "Makes blind stronger. It does not blind on its own.",
    "Knockback": "Pushes enemies away from you.",
    "Lightning Arrow": "Your main attack for packs.", "Lightning Rod": "Your boss damage: rods in the ground burst again when Lightning Arrow's beams reach them.",
    "Herald of Thunder": "Lightning bolts after you kill a shocked enemy. It helps with packs, not with a lone boss.", "Wind Dancer": "More evasion while you are not being hit.",
    "Projected Mirage": "A copy of you shoots along after a dodge roll. It takes 60 Spirit.", "Mirage Deadeye": "A copy of you shoots along at half damage.",
    "Ghost Dance": "Gives energy shield back when you are hit. It does nothing useful without energy shield.", "Tornado Shot": "A tornado that copies the arrows you fire into it.",
    "Barrage": "Your next bow attack repeats twice. Use it on bosses.", "Electrocuting Arrow": "Sticks to a boss, adds lightning damage and builds up a stun-like Electrocution.",
    "Voltaic Mark": "30% extra lightning damage for 10 seconds once a marked boss is electrocuted. Save it for bosses.",
}
HEAVY = "Heavy Projectiles II"
CAREFUL = {"Close Combat II": "The tested damage counts only right next to the target.", "Voltaic Mark": "The tested damage counts only while the bonus is running.",
           "Electrocuting Arrow": "The tested damage counts only while its rod sticks to the boss."}    # ranked by the guide's word, not by that number
# Supports whose bonus Path of Building leaves out, with the setting that switches it on. In 1.0 Innervate needs a shock; the engine still asks for a kill.
UNCOUNTED = {"Innervate": ("conditionKilledShockedLast3Seconds", "25% of damage as extra lightning for 5 seconds after this skill shocks or electrocutes")}
# When the measured damage is really there. By gem, or by the skill it belongs to.
CONDITIONS = {"Voltaic Mark": "while its bonus is active", "Electrocuting Arrow": "while its rod sticks to the boss", "Close Combat II": "right next to the target", "Longshot II": "when the target is far away",
              "Innervate": "for 5 seconds after this skill shocks", "Execute I": "against enemies on low life", "Execute II": "against enemies on low life", "Execute III": "against enemies on low life",
              "Herald of Thunder": "after you kill a shocked enemy", "Projected Mirage": "while the copy is out after a dodge roll", "Mirage Deadeye": "while the copy is out"}
# The engine counts the bonus of such a gem but not what you must do for it, so its number alone is no reason to use the gem.
SPIRITS = "Raging Spirits"
UNSEEN = ("Rakiata's Flow", "Uhtred's Augury", "Uhtred's Exodus", "Uhtred's Omen")          # they fit, and the engine shows no change
CONDITION = re.compile(r"can only be used|cannot be used|Glory|Combo|consum|different Command|how close|Usage Condition\. Supported|Weapon Set|accumulat|takes effect if you have a Minion", re.I)

LUA = r'''
local json, build, before = require("dkjson"), main.modes.BUILD, dispatch
local KEEP = { "TotalDPS", "AverageDamage", "ManaCost", "Speed", "Life", "Evasion", "EnergyShield", "ManaUnreserved", "ManaRegenRecovery", "SpiritUnreserved", "Str", "Dex", "Int", "ReqStr", "ReqDex", "ReqInt",
	"PhysicalHitAverage", "FireHitAverage", "ColdHitAverage", "LightningHitAverage", "ChaosHitAverage" }
local function gems_test(a)
	local file = assert(io.open(a.xml, "rb")); local text = file:read("*a"); file:close()
	main:SetMode("BUILD", false, "Gem test", text); launch:OnFrame()
	assert(not launch.promptMsg, "PoB could not read this build")
	local tab, cfg = build.skillsTab, build.configTab
	local list, home = tab.socketGroupList, a.home
	local calc = build.calcsTab:GetMiscCalculator()
	-- The same build against each enemy: only the enemy's resistances differ, and of the second enemy only the damage is kept.
	local input, cases = cfg.configSets[cfg.activeConfigSetId].input, {}
	local function meet(want) for element, value in pairs(want) do input["enemy" .. element .. "Resist"] = value end end
	local function prepare()
		for i, want in ipairs(a.cases) do
			meet(want); cfg:BuildModList()
			cases[i] = { want, cfg.modList, cfg.enemyModList }
		end
	end
	prepare()
	local function run(group)
		build.mainSocketGroup = group
		local r = {}
		for i, case in ipairs(cases) do
			meet(case[1]); cfg.modList, cfg.enemyModList = case[2], case[3]
			local out, into = calc({}, false, nil, true), r
			if i > 1 then into = {}; r.other = into end
			for _, k in ipairs(i > 1 and { "TotalDPS", "AverageDamage" } or KEEP) do local v = k == "TotalDPS" and PoEGearSkillDamage(out) or out[k]; if type(v) == "number" and v == v and math.abs(v) < 1e300 then into[k] = v end end
		end
		return r
	end
	local function effect(gem) return gem.gemData and gem.gemData.grantedEffect end
	local function same(x, y)
		if x.id == y.id then return true end
		for _, p in ipairs(x.gemFamily or {}) do for _, q in ipairs(y.gemFamily or {}) do if p == q then return true end end end
		return false
	end
	local function fits(e, g)
		if not g.displaySkillList or not g.displaySkillList[1] then return true end
		for _, skill in ipairs(g.displaySkillList) do if calcLib.canGrantedEffectSupportActiveSkill(e, skill) then return true end end
		return false
	end
	-- Which part of a skill shows its damage: the first one with damage per second, else the first with damage per hit.
	local function part(i, skill, set)
		local g = list[i]
		g.mainActiveSkill = skill
		for _, gem in ipairs(g.gemList) do local e = effect(gem); if e and not e.support then gem.statSet = { index = set, [e.id] = set } end end
	end
	local base, view = {}, {}
	for _, i in ipairs(a.groups) do
		local g, hit = assert(list[i], "skill not socketed"), nil
		local quiet, chosen = a.quiet[tostring(i)], a.chosen == i and g.mainActiveSkill or nil      -- two skills in one gem: the one he chose, not the first
		for n = chosen and not quiet and 0 or 1, quiet and 0 or math.max(1, #(g.displaySkillList or {})) do
			local skill = n == 0 and chosen or n
			for set = 1, 2 do
				if not view[i] then
					part(i, skill, set)
					local r = run(i)
					if (r.TotalDPS or 0) > 0 then view[i] = "TotalDPS"; base[tostring(i)] = r
					elseif (r.AverageDamage or 0) > 0 and not hit then hit = { skill, set } end
				end
			end
		end
		if not view[i] then
			part(i, hit and hit[1] or 1, hit and hit[2] or 1)
			view[i] = hit and "AverageDamage" or "none"
			base[tostring(i)] = run(hit and i or home)
		end
		base[tostring(i)].shows = view[i]
		local shown = list[view[i] ~= "none" and i or home]           -- the skill that was measured, which can be another than the main skill
		local skills = shown.displaySkillList or {}
		local types = (skills[math.min(shown.mainActiveSkill or 1, #skills)] or {}).skillTypes or {}
		local src = view[i] ~= "none" and (skills[math.min(shown.mainActiveSkill or 1, #skills)] or {}).activeEffect
		base[tostring(i)].of = src and src.srcInstance and src.srcInstance.nameSpec or nil      -- the gem whose damage this is
		base[tostring(i)].kind = types[SkillType.Attack] and "attack" or types[SkillType.Spell] and "spell" or "other"
	end
	local function measure(i) return run(view[i] ~= "none" and i or home) end
	local function fresh(name) return { nameSpec = name, level = 1, quality = 0, enabled = true, enableGlobal1 = true, enableGlobal2 = true, count = 1, statSet = {}, statSetCalcs = {} } end
	local function with(i, gems, f)
		local g = list[i]; local old = g.gemList
		g.gemList = gems; tab:ProcessSocketGroup(g)
		local ok, r = pcall(f or measure, i)
		g.gemList = old; tab:ProcessSocketGroup(g)
		assert(ok, r)
		return r
	end
	local function supports(i)
		local active, sup = {}, {}
		for _, gem in ipairs(list[i].gemList) do local e = effect(gem); if gem.enabled then table.insert(e and e.support and sup or active, gem) end end
		return active, sup
	end
	local function join(x, y) local r = {}; for _, v in ipairs(x) do r[#r + 1] = v end; for _, v in ipairs(y) do r[#r + 1] = v end; return r end
	tab:UpdateGlobalGemCountAssignments()
	local used, places = GlobalGemAssignments["GemGroupCount"], build.calcsTab.mainEnv.modDB:Sum("BASE", nil, "SkillSlots")
	local function trial(t)
		if t.flag then                                       -- the same trial with a bonus switched on that the engine leaves out
			local was, plain = input[t.flag], {}
			for k, v in pairs(t) do if k ~= "flag" then plain[k] = v end end
			input[t.flag] = true; prepare()
			local ok, r = pcall(trial, plain)
			input[t.flag] = was; prepare()
			assert(ok, r)
			return r
		end
		if t.off then
			local g = list[t.off]; g.enabled = false
			local ok, r = pcall(run, home); g.enabled = true; assert(ok, r)
			return r
		end
		if t.new then
			local gem = fresh(t.new); gem.level = t.level
			local gems, chosen, gone = { gem }, { gem }, nil
			for _, x in ipairs(t.inside or {}) do local g = fresh(x.name); g.level = x.level; gems[#gems + 1] = g; chosen[#chosen + 1] = g end
			if used >= places then gone = (t.remove or {})[1]; if gone then list[gone].enabled = false end end
			for _, name in ipairs(t.supports or {}) do gems[#gems + 1] = fresh(name) end
			list[#list + 1] = { gemList = gems, enabled = true, label = "", mainActiveSkill = 1, set1 = true, set2 = true, set3 = true }
			tab:ProcessSocketGroup(list[#list])
			local ok, r = pcall(run, home); list[#list] = nil
			if gone then list[gone].enabled = true end
			assert(ok, r)
			for _, g in ipairs(gems) do if g.errMsg or not g.gemData then return { refused = "unknown gem" } end end
			r.need, r.removed, r.full = { Str = 0, Dex = 0, Int = 0 }, gone, used >= places
			for _, g in ipairs(chosen) do for _, k in ipairs({ "Str", "Dex", "Int" }) do r.need[k] = math.max(r.need[k], g["req" .. k] or 0) end end
			return r
		end
		local i, gems = t.group, {}
		if t.supports then
			local active, sup = supports(i)
			gems = join(active, {})
			for _, name in ipairs(t.supports) do
				local gem
				for _, s in ipairs(sup) do if s.nameSpec == name then gem = s end end
				if not gem then
					local wrong, data = tab:FindSkillGem(name)
					local e = data and data.grantedEffect
					if not e or not e.support then return { refused = "unknown gem" } end
					if not fits(e, list[i]) then return { refused = "does not fit" } end
					gem = fresh(name)
				end
				gems[#gems + 1] = gem
			end
			for x = #active + 1, #gems do for y = x + 1, #gems do
				local p, q = effect(gems[x]) or select(2, tab:FindSkillGem(gems[x].nameSpec)).grantedEffect, effect(gems[y]) or select(2, tab:FindSkillGem(gems[y].nameSpec)).grantedEffect
				if same(p, q) then return { refused = "same kind twice" } end
			end end
			return with(i, gems)
		end
		local changed
		for _, gem in ipairs(list[i].gemList) do
			if gem.nameSpec == t.gem then
				changed = {}; for k, v in pairs(gem) do changed[k] = v end
				changed.level, changed.quality = t.level or gem.level, t.quality or gem.quality
				gem = changed
			end
			gems[#gems + 1] = gem
		end
		assert(changed, "skill not socketed")
		return with(i, gems, function(g)
			local r = measure(g)
			r.need = { Str = changed.reqStr, Dex = changed.reqDex, Int = changed.reqInt }
			return r
		end)
	end
	-- Every support that legally fits, in place of the one that does least.
	local function scan(s)
		local i, rows = s.group, {}
		local active, sup = supports(i)
		local never, keep, only = {}, {}, nil
		for _, n in ipairs(s.never or {}) do never[n] = true end
		for _, n in ipairs(s.keep or {}) do keep[n] = true end
		if s.only then only = {}; for _, n in ipairs(s.only) do only[n] = true end end
		local function value(r) return r[view[i]] or 0 end
		local function without(x) local r = {}; for _, g in ipairs(sup) do if g ~= x then r[#r + 1] = g end end; return r end
		local goes, idle = {}, {}
		local full = value(with(i, join(active, sup)))
		for _, gem in ipairs(sup) do idle[gem] = math.abs(value(with(i, join(active, without(gem)))) - full) < full * 0.0005 end
		if s.costly then
			for _, gem in ipairs(sup) do if not keep[gem.nameSpec] and (effect(gem).levels[1].manaMultiplier or 0) > 0 then goes[#goes + 1] = gem end end
		elseif #sup >= (s.slots or 2) then
			local least, best
			for _, gem in ipairs(sup) do
				local v = not keep[gem.nameSpec] and value(with(i, join(active, without(gem))))
				if v and (not best or v > best) then least, best = gem, v end
			end
			goes[1] = least
		else goes[1] = false end
		for _, data in pairs(data.gems) do
			local e = data.grantedEffect
			if e and e.support and not e.hidden and data.name and not never[data.name] and (e.isLineage or false) == (s.lineage or false) and (not only or only[data.name])
				and not (s.costly and (e.levels[1].manaMultiplier or 0) > 0) and fits(e, list[i]) then
				for _, gone in ipairs(goes) do
					local rest, clash = {}, nil
					for _, gem in ipairs(sup) do if same(effect(gem), e) then clash = gem end end
					if clash and not s.costly then gone = clash end
					if not clash or gone == clash and effect(clash).id ~= e.id then
						local r = with(i, join(active, join(gone and without(gone) or sup, { fresh(data.name) })))
						if value(r) > 0 then
							r.name, r.replaces, r.says, r.tier, r.idle = data.name, gone and gone.nameSpec or nil, e.description, data.Tier, gone and idle[gone] or false
							rows[#rows + 1] = r
						end
					end
				end
			end
		end
		table.sort(rows, function(x, y) if value(x) ~= value(y) then return value(x) > value(y) end; return x.name .. (x.replaces or "") < y.name .. (y.replaces or "") end)
		local limit, left = s.limit or 90, {}
		while #rows > limit do left[#left + 1] = table.remove(rows) end
		local function against(r) return r.other and r.other[view[i]] or 0 end
		table.sort(left, function(x, y) if against(x) ~= against(y) then return against(x) > against(y) end; return x.name .. (x.replaces or "") < y.name .. (y.replaces or "") end)
		for n = 1, math.min(5, #left) do rows[#rows + 1] = left[n] end      -- what is good only against the other enemy must not get lost
		return rows
	end
	local r = { base = base, trials = {}, scans = {}, quests = 0, home = home, used = used, places = places }
	for k, t in pairs(a.trials or {}) do
		local ok, got = pcall(trial, t)
		r.trials[k] = ok and got or { refused = "failed" }
	end
	for k, s in pairs(a.scans or {}) do r.scans[k] = scan(s) end
	for _, node in pairs(build.spec.allocNodes) do if node.isQuestReward then r.quests = r.quests + 1 end end
	return r
end
-- After "summary" has loaded a build: the supports that fit no skill of their group.
local function gems_unfit()
	local r = {}
	for _, g in ipairs(build.skillsTab.socketGroupList) do
		if g.enabled then for _, gem in ipairs(g.gemList) do
			local e, fit = gem.enabled and gem.gemData and gem.gemData.grantedEffect, false
			if e and e.support then
				for _, skill in ipairs(g.displaySkillList or {}) do fit = fit or calcLib.canGrantedEffectSupportActiveSkill(e, skill) end
				if not fit then r[#r + 1] = gem.nameSpec end
			end
		end end
	end
	return { names = r }
end
function dispatch(name, args)
	if name ~= "gems_test" and name ~= "gems_unfit" then return before(name, args) end
	local ok, r = xpcall(function() return name == "gems_unfit" and gems_unfit() or gems_test(json.decode(args)) end, function(e) return debug.traceback(tostring(e), 2) end)
	return json.encode(ok and { ok = true, result = r } or { ok = false, error = r })
end
'''
_turn = threading.Lock()


def engine(job, timeout=120):
    """One worker at a time, at idle priority and without a window."""
    with _turn, truth.Turn():
        done = live.patient("gems", json.dumps(job).encode("utf-8"), timeout, ("-B", str(Path(__file__).resolve())))
    try:
        reply = json.loads(done.stdout)
    except ValueError:
        raise RuntimeError(f"PoB engine stopped (exit {done.returncode})") from None
    if not reply["ok"]:
        raise RuntimeError(live.clean(reply["error"]))
    return reply["result"]


def read_back(lua, path):
    """The engine's summary of one build file, with the supports that fit nothing. None when it cannot read the file."""
    try:
        return lua.call("summary", xml=path) | {"unfit": list(lua.call("gems_unfit")["names"] or [])}
    except RuntimeError:
        return None


def teach(lua):
    """Adds gems_test and gems_unfit to an open engine."""
    import ctypes
    load = lua.dll.luaL_loadstring
    load.restype, load.argtypes = ctypes.c_int, [ctypes.c_void_p, ctypes.c_char_p]
    lua._check(load(lua.L, LUA.encode()))
    lua._check(lua.dll.lua_pcall(lua.L, 0, 0, 0))


def worker():
    import pob_engine
    job = json.loads(sys.stdin.buffer.read())
    try:
        lua = pob_engine.Lua()
        teach(lua)
        if "chain" in job:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                file = Path(folder) / "build.xml"

                def measure(text, at):
                    file.write_text(text, encoding="utf-8")
                    ask = question(file, job["main"], at, job["cases"])
                    return lua.call("gems_test", xml=str(file), **ask)["base"][str(ask["groups"][0])]
                out = {"ok": True, "result": {"clash": clashes(Path(job["xml"]).read_text(encoding="utf-8"), job["chain"], measure)}}
        elif "checks" in job:
            out = {"ok": True, "result": {"checks": [read_back(lua, path) for path in job["checks"]]}}
        else:
            out = {"ok": True, "result": lua.call("gems_test", **job)}
    except (RuntimeError, OSError) as exc:
        out = {"ok": False, "error": str(exc)}
    sys.stdout.buffer.write(json.dumps(out).encode())
    sys.stdout.flush()
    os._exit(0)                                              # LuaJIT does not shut down cleanly inside Python


# ---------------------------------------------------------------- the build, the guides and the gem data
@lru_cache(maxsize=1)
def gem_data():
    """{name: tier, family, persistent, support, lineage} from the engine's own list. Tier 0: the list does not say which uncut gem makes it."""
    out = {}
    text = (live.ENGINE / "Data/Gems.lua").read_text(encoding="utf-8")
    for block in re.findall(r"\n\t\[\"[^\"]+\"\] = \{\n(.*?)\n\t\},", text, flags=re.S):
        words, tags = dict(re.findall(r"^\t\t(\w+) = \"((?:[^\"\\]|\\.)*)\"", block, flags=re.M)), set(re.findall(r"^\t\t\t(\w+) = true", block, flags=re.M))
        tier = re.search(r"^\t\tTier = (\d+)", block, flags=re.M)
        gem = {"tier": int(tier[1]) if tier else 0, "family": words.get("gemFamily"), "persistent": "persistent" in tags, "support": "support" in tags, "lineage": "lineage" in tags, "curse": "curse" in tags, "mark": "mark" in tags}
        if words.get("name") and gem["tier"] >= out.get(words["name"], {"tier": -1})["tier"]:
            out[words["name"]] = gem
    return out


def about(name):
    return gem_data().get(name) or {"tier": 0, "family": name, "persistent": False, "support": False, "lineage": False}


def skill_page(root):
    """The skill set in use. Its groups stand in the order of the engine's own list."""
    skills = root.find("Skills")
    if skills is None:
        raise ValueError("not a Path of Building file")
    sets = skills.findall("SkillSet")
    return next((s for s in sets if s.get("id") == skills.get("activeSkillSet")), sets[0] if sets else skills)


def read_build(path, level=None):
    """The skills of a Path of Building file. `at` is the place in the engine's own list, `spare` the gems that are there but switched off."""
    root = ET.parse(path).getroot()
    head = root.find("Build")
    if head is None:
        raise ValueError("not a Path of Building file")
    groups, spare = [], []
    for at, skill in enumerate(skill_page(root).findall("Skill"), 1):
        gems = [{"name": g.get("nameSpec"), "level": int(g.get("level") or 1), "quality": int(g.get("quality") or 0), "corrupted": g.get("corrupted") == "true",
                 "on": skill.get("enabled") != "false" and g.get("enabled") != "false"} for g in skill.findall("Gem") if g.get("nameSpec")]
        active = [g for g in gems if g["on"] and not about(g["name"])["support"]]
        supports = [g["name"] for g in gems if g["on"] and about(g["name"])["support"]]
        place = next((g["name"] for g in gems if not about(g["name"])["support"]), "an empty group")
        if not skill.get("source"):
            spare += [g | {"at": at, "place": place} for g in gems if not g["on"] or not active]
        if not active or skill.get("source") and not supports and len(active) < 2:
            continue                                         # switched off, or granted by the tree or the weapon without gems in it
        groups.append({"at": at, "skill": active[0]["name"], "active": active, "supports": supports, "granted": bool(skill.get("source")), "corrupted": active[0]["corrupted"], "idle": [g["name"] for g in gems if not g["on"]]})
    return {"path": str(path), "level": int(level or head.get("level") or 1), "groups": groups, "spare": spare}


def applied(text, change):
    """The build file with one complete change in it."""
    root = truth.parse(text)
    page = skill_page(root)
    groups = page.findall("Skill")
    on = {"enabled": "true", "count": "1", "enableGlobal1": "true", "enableGlobal2": "true"}

    def put(group, name, level=1):
        ET.SubElement(group, "Gem", {"nameSpec": name, "level": str(level), "quality": "0", **on})

    def links(group, names):
        have = {g.get("nameSpec"): g for g in group.findall("Gem")}
        for name, gem in have.items():
            if about(name)["support"] and name not in names and gem.get("enabled") != "false":       # one that is switched off keeps its socket
                group.remove(gem)
        for name in names:
            if name in have:
                have[name].set("enabled", "true")
            else:
                put(group, name)
    for at in change.get("off", ()):
        groups[at - 1].set("enabled", "false")
    for at, names in change.get("supports", {}).items():
        links(groups[at - 1], names)
    if "gem" in change:
        gem = next(g for g in groups[change["at"] - 1].findall("Gem") if g.get("nameSpec") == change["gem"])
        for key in ("level", "quality"):
            if change.get(key):
                gem.set(key, str(change[key]))
    if "new" in change:
        if change.get("on"):                                 # he has it, switched off
            group = groups[change["on"] - 1]
            group.set("enabled", "true")
            next(g for g in group.findall("Gem") if g.get("nameSpec") == change["new"]).set("enabled", "true")
        else:
            group = ET.SubElement(page, "Skill", {"enabled": "true", "set1": "true", "set2": "true", "set3": "true", "mainActiveSkill": "1"})
            put(group, change["new"], change["level"])
        for name, level in change.get("inside", ()):
            if not any(g.get("nameSpec") == name for g in group.findall("Gem")):
                put(group, name, level)
        links(group, change["links"])
    return truth.write(root)


def inside(group):
    """How many sockets the skills inside another gem take, and the gems that are switched off but still there. Supports share the rest."""
    return max(0, len(group.get("active") or ()) - 1) + len(group.get("idle") or ())


def adapted(change, start, now):
    """A change made for the build `start` as it has to be on the build `now`, which may hold other changes already. None when it does not go there any more. Both from read_build()."""
    was, have = ({g["at"]: g for g in me["groups"]} for me in (start, now))
    if any(at not in have for at in change.get("off", ())) or "gem" in change and change["at"] not in have:
        return None
    supports = {}
    for at, names in change.get("supports", {}).items():
        at = int(at)
        if at not in was or at not in have:
            return None
        old, there = was[at]["supports"], have[at]["supports"]
        gone, fresh = [n for n in old if n not in names], [n for n in names if n not in old]
        after = [n for n in there if n not in gone] + fresh
        families = [about(n)["family"] or n for n in after]
        if set(gone) - set(there) or len(set(families)) < len(families) or len(after) > max(0 if have[at].get("granted") else (2 if have[at]["corrupted"] else SLOTS) - inside(have[at]) + len([n for n in fresh if n in (have[at].get("idle") or ())]), len(there)):
            return None
        supports[at] = after
    return change | ({"supports": supports} if supports else {})


def step(item, start, now):
    """An entry of order() as a purchase on the build `now`: {change, title, how, buy, art}, or None when it does not go there. An orb for a further socket is in it only when the support needs that socket there.
    buy: {name: count}, {} when he has it, None when the amount is unknown."""
    change = adapted(item["change"], start, now) if item["change"] else None
    if not change:
        return None
    cost, orb, name = item["price"], None, item["id"].split("/")[1]
    buy = {} if cost is None else {p["name"]: p["count"] for p in cost.get("items") or ()}
    out = {"change": change, "title": f"{item['name']} for {item['for']}", "how": item["where"], "art": item["art"]}
    if "supports" in change:
        size, more = {g["at"]: len(g["supports"]) for g in now["groups"]}, {g["at"]: inside(g) for g in now["groups"]}
        idle = {g["at"]: g.get("idle") or () for g in now["groups"]}
        need = [len(names) + more[at] for at, names in change["supports"].items() if len([n for n in names if n not in idle[at]]) > size[at] and len(names) + more[at] > 2]
        orb = ORBS[need[0]] if need else None
        buy = ({orb: 1} if orb else {}) | {n: c for n, c in buy.items() if n not in ORBS.values()}
        how = re.sub(r"^Use a \w+ Jeweller's Orb on [^.]+\. ", "", item["where"])
        there = {g["at"]: g["supports"] for g in now["groups"]}
        gone = [n for at, names in change["supports"].items() for n in there.get(at, ()) if n not in names and n != name]      # from the very change that is measured
        out |= {"title": f"{orb + ', then ' if orb else ''}{name} for {item['for']}" + (f", in place of {' and '.join(gone)}" if gone else ""),
                "how": (f"Take out {' and '.join(gone)}. " if gone else "") + (f"Use a {orb} on {item['for']}. If that socket is already open, you only need the gem. " if orb else "") + how,
                "art": {"kind": "currency", "name": orb} if orb else {"kind": "gem", "name": name}}
    return out | {"buy": buy if buy or cost is None or cost.get("exalted") == 0 else None}


def question(path, main, at=None, enemies=None):
    """What gems_test needs to know to measure one skill of this file, by default on both usual enemies. at: its place, None for the main skill."""
    groups = read_build(path)["groups"]
    home = next(g["at"] for g in groups if g["skill"] == main)
    return {"cases": enemies or [{e: value for e in ELEMENTS} for value in RESIST], "home": home, "groups": [at if at in {g["at"] for g in groups} else home], "quiet": {str(g["at"]): True for g in groups if g["skill"] in DEFENCE} or {"0": True}}


def cases(boss):
    """(the enemy to rank by, the other one to show, that in words). Resistances in percent; a chosen boss is looked up in the monster table of enemies.py."""
    low, high = ({e: value for e in ELEMENTS} for value in RESIST)
    usual = (f"Ranked for a boss with {RESIST[0]}% resistance, as 8 of 10 pinnacle bosses have against lightning. "
             f"The other number is for {RESIST[1]}%, as nine map bosses have up to tier 11.")
    if boss is None:
        return low, high, usual
    try:
        tables = {e: importlib.import_module("enemies").resist_table(ENEMY_LEVEL, e.lower())["rows"] for e in ELEMENTS}
    except (ImportError, AttributeError, OSError, ValueError, KeyError):
        return low, high, f"{boss} could not be looked up, because the monster table is missing. {usual}"
    asked, names = rates.plain(boss), sorted({r["name"] for r in tables["Lightning"]})
    fits = [n for n in names if rates.plain(n) == asked] or [n for n in names if asked and asked in rates.plain(n)]
    if len(fits) != 1:
        return low, high, (f"{boss} could be {' or '.join(fits)}. " if fits else f"{boss} is not in the monster table. ") + usual
    his = {e: max(r["capped"] for r in rows if r["name"] == fits[0]) for e, rows in tables.items()}
    other = high if his["Lightning"] <= sum(RESIST) / 2 else low
    return his, other, (f"Ranked for {fits[0]} at monster level {ENEMY_LEVEL}: {his['Fire']}% fire, {his['Cold']}% cold and {his['Lightning']}% lightning resistance. "
                        f"The other number is for an enemy with {other['Lightning']}%.")


def his_own(path, level):
    """True when the file is his downloaded character. A planner file says nothing about the Spirit he really has."""
    his = live.read(live.CHARACTER)
    his = (his.get("character") if isinstance(his, dict) else None) or {}
    return his.get("level") == level and Path(path).resolve() == live.CHARACTER.with_name("Current build.xml").resolve()


def sockets(path):
    """{skill: support sockets} from the last character download, when the build is his own."""
    if Path(path).resolve() != live.CHARACTER.with_name("Current build.xml").resolve():
        return {}
    skills = (live.read(live.CHARACTER).get("character") or {}).get("skills")
    return {s.get("typeLine") or s.get("baseType"): len(s["gemSockets"]) for s in skills or [] if isinstance(s, dict) and isinstance(s.get("gemSockets"), list)}


@lru_cache(maxsize=8)
def guide(file, _stamp):
    """{skill: {"links": supports, "inside": attacks that sit in it, as a mirage needs one}}"""
    return {g["skill"]: {"links": tuple(g["supports"]), "inside": tuple(a["name"] for a in g["active"][1:])} for g in read_build(GUIDES / file)["groups"]}


def guide_setup(file):
    """The guide's file, with the sockets it leaves open filled from his page."""
    out = {}
    for skill, setup in guide(file, (GUIDES / file).stat().st_mtime_ns).items():
        links = setup["links"]
        extra = [n for n in PAGE.get(skill, ()) if about(n)["family"] not in {about(x)["family"] for x in links}]
        out[skill] = setup | {"links": links + tuple(extra[:max(0, SLOTS - len(links))])}
    return out | {name: {"links": links, "inside": ()} for name, links in EXTRA_SKILLS.items() if name not in out}


def guide_list(wanted, title):
    """The guide's setup as it stands: no order, no numbers, nothing to buy."""
    return {"title": f"Lightning Arrow Deadeye, {title} setup, after Fubgun's guide", "ranked": False, "source": NOTE + "Gem links by stage, and the guide's exported build",
            "text": "This is only the guide's list. Nothing here was tested on your character.",
            "skills": [{"name": skill, "inside": list(setup["inside"]), "supports": [n for n in setup["links"] if n not in NEVER.get(skill, ())]} for skill, setup in wanted.items()]}


def stage_of(level, stage):
    """The guide version that suits, by the levels it was saved at: halfway to the next one it changes."""
    now = 0 if level < 80 else 1 if level < 88 else 2
    return {"now": now, "next": min(now + 1, 2), "endgame": 2}[stage]


# ---------------------------------------------------------------- prices
def bill(parts):
    """The price of the whole change. One unknown part makes the whole unknown; the known rest is named beside it."""
    got = rates.bill([(name, count) for name, count in Counter(name for name, n in parts for _ in range(n)).items()])
    odd = [n for n in got["unknown"] if about(n)["support"] and not about(n)["lineage"]]
    return got | ({"why_unknown": f"The saved data does not say which uncut gem makes {odd[0]}."} if odd else {})


@lru_cache(maxsize=1)
def cut_kinds():
    """{gem: the uncut gem it is cut from} of the sources table."""
    rows = json.loads(Path(__file__).with_name("sources.json").read_text(encoding="utf-8"))["rows"]
    return {r["name"]: r["uncut"] for r in rows if r["kind"] == "skill gem" and r.get("uncut")}


def uncut_kind(name):
    """The uncut gem that makes this skill, for every page. Holding Spirit does not decide it: the skeletons of a summoner do, and come from an Uncut Skill Gem.
    The table does not know Skeletal Sniper, but all other skeletons."""
    return cut_kinds().get(name) or ("Uncut Spirit Gem" if about(name)["persistent"] and not name.startswith("Skeletal ") else "Uncut Skill Gem")


def uncut(name, level):
    return f"{uncut_kind(name)} (Level {level})"


def uncut_support(name):
    """The cheapest uncut gem that can be cut into this support: its own tier or a higher one."""
    tier = about(name)["tier"]
    known = [(p["divine"], n) for n in (f"Uncut Support Gem (Level {t})" for t in range(tier, 6)) if (p := rates.price(n))["divine"] is not None]
    return min(known)[1] if known else f"Uncut Support Gem (Level {tier})"


def source_gem(name):
    """What to buy for a support. A lineage gem is bought itself; so is one without a known tier, and that has no price."""
    return name if about(name)["lineage"] or about(name)["tier"] < 1 else uncut_support(name)


def cut_from(name):
    if about(name)["lineage"]:
        return "Buy it on the Currency Exchange. It cannot be cut from an uncut gem, and this app does not know who drops it."
    source = source_gem(name)
    if source == name:
        return f"This app does not know where {name} comes from yet."
    return f"Engrave it from an {source}. That one can drop from area level {SUPPORT_AREA[int(source[-2])]} on, and it is on the Currency Exchange."


# ---------------------------------------------------------------- what could change
def level_ideas(me, stage, target_level, main_two):
    ideas = []
    for group in me["groups"]:
        several = len(group["active"]) > 2 and not main_two["guide"]       # the engine shows one skill of a group, so only the chosen one can be judged
        for gem in group["active"][1:] if group.get("granted") else group["active"]:       # a skill from an item has no gem to raise
            if several and gem["name"] != group.get("chosen"):
                continue
            allowed, can = truth.usable_gem_level(gem["name"], me["level"]), truth.gem_level_now(gem["name"], me["level"], me["stats"])
            if allowed is None or about(gem["name"])["tier"] == 0:
                continue                                     # an ascendancy skill grows by itself
            top = {"now": allowed, "next": truth.usable_gem_level(gem["name"], max(target_level, me["level"])), "endgame": truth.usable_gem_level(gem["name"], 100)}[stage]
            now = min(gem["level"], allowed)                   # a guide file can show levels this character cannot use yet
            held = bool(can) and gem["level"] <= can < allowed      # his attributes allow less than his level. A gem above that keeps its warning
            if gem["level"] > now >= top or gem["corrupted"]:
                continue                                     # a corrupted gem cannot be changed
            inside = gem["name"] != group["skill"]
            label = f"{gem['name']} inside {group['skill']}" if inside else gem["name"]
            if group is not me["main"] and gem["name"] == me["main"]["skill"] and not inside and not main_two["guide"]:
                label += " (your other one)"
            weight = WEIGHT.get(group["skill"], .3) if main_two["guide"] else 1 if group is me["main"] else .3
            goals, spare, dear = [top], None, False
            if top > 1 and now < top:
                last, near = rates.price(uncut(gem["name"], top)), rates.price(uncut(gem["name"], top - 1))
                dear = bool(last["divine"] and near["divine"]) and last["divine"] > 10 * near["divine"] and now < top - 1
                if dear:
                    goals = [top - 1] + ([top] if not inside and group["skill"] in main_two["skills"] else [])
                    spare = f"Level {top} costs {last['text']}; for this skill that one level is a waste." if len(goals) == 1 else None
            if now < allowed < goals[0] and not inside:
                goals.insert(0, allowed)
            if held and now < can < goals[0]:
                goals.insert(0, can)                         # the step he can take today
            for goal in goals:
                have = now >= goal
                if me.get("unsure") and not have and goal <= allowed:
                    continue                                 # nobody knows whether he can use it now
                idea = {"kind": "level", "name": f"{label} level {goal}", "gem": gem["name"], "skill": group["skill"], "group": group["at"], "weight": weight, "have": have, "level": goal,
                        "why": f"Raises the gem from level {now} to {goal}." if not have else "Already at this level.", "where": f"Use an {uncut(gem['name'], goal)} on the gem you have. It keeps its sockets.",
                        "source": "game data", "parts": [(uncut(gem["name"], goal), 1)], "guided": main_two["guide"], "breaks": []}
                if not have:
                    idea["alone"] = {"group": group["at"], "gem": gem["name"], "level": goal}
                    idea["change"] = {"at": group["at"], "gem": gem["name"], "level": goal}
                if gem["level"] > now:
                    idea["from"] = {"group": group["at"], "gem": gem["name"], "level": now}
                    idea["why"] += f" Compared with level {now}, the highest for your character level."
                if held and can < goal <= allowed:
                    idea["why"] += f" Your attributes hold you back: today you can use level {can} at most."
                    idea["today"] = f"level/{label} level {can}/{group['skill']}" if now < can and stage == "now" else None
                if held and goal == can > now:
                    idea["why"] += " It is the highest level your attributes allow today."
                if goal > allowed:
                    idea["from_level"] = truth.gem_asks(gem["name"], goal)
                if spare and goal == goals[-1]:
                    idea["why"] += " " + spare
                price = None if have else rates.price(uncut(gem["name"], goal))["divine"]
                later = [(p["divine"], t, p["text"]) for t in range(goal + 1, 21) if price and (p := rates.price(uncut(gem["name"], t)))["divine"] and p["divine"] < price / 2]
                if later:
                    from_, lacks = truth.gem_asks(gem["name"], min(later)[1]), held and truth.in_words(truth.gem_lacks(gem["name"], min(later)[1], me["stats"]))
                    idea["cheaper"] = {"name": uncut(gem["name"], min(later)[1]), "text": f"Level {min(later)[1]} costs only {min(later)[2]}. " + (f"It needs {lacks}." if lacks and from_ <= me["level"] else f"You can use it from character level {from_}" + (f", and it needs {lacks}." if lacks else "."))}
                if goal == top and dear and top - 1 in goals:
                    idea["cheaper_level"] = top - 1
                ideas.append(idea)
    return ideas


def spare_gem(me, name, wanted, at=None):
    """A gem he already has and can use: switched off, or in a skill where the guide does not use it."""
    for gem in me["spare"]:
        if gem["name"] == name:
            return {"key": f"off {gem['at']} {name}", "text": f"You already have {name}, switched off in the {gem['place']} group.", "supports": {}, "gem": gem}
    for group in me["groups"] if wanted else ():
        setup = wanted.get(group["skill"])
        if group["at"] != at and name in group["supports"] and (setup is None or name not in setup["links"]):
            return {"key": f"on {group['at']} {name}", "text": f"You already have {name} on {group['skill']}, where the guide does not use it. Move it over.",
                    "supports": {group["at"]: [n for n in group["supports"] if n != name]}, "gem": None}
    return None


def in_use(me, name, at=None):
    places = [g["skill"] for g in me["groups"] if g["at"] != at and name in g["supports"]]
    return f" You have one on {places[0]}, but it is used there, so this needs its own." if places else ""


def support_ideas(me, wanted, title):
    ideas = []
    for group in me["groups"]:
        setup = wanted.get(group["skill"], {"links": ()})
        want = sorted((n for n in setup["links"] if n not in NEVER.get(group["skill"], ())), key=lambda n: n == "Close Combat II")     # risky, so last
        mine = {about(n)["family"]: n for n in group["supports"]}
        extra = [n for n in group["supports"] if about(n)["family"] not in {about(w)["family"] for w in want}]
        for name in want:
            own = mine.get(about(name)["family"])
            have = own is not None and about(own)["tier"] >= about(name)["tier"]
            idea = {"kind": "support", "name": own if have else name, "gem": name, "skill": group["skill"], "group": group["at"], "weight": WEIGHT.get(group["skill"], .3), "have": have, "guided": True, "breaks": [],
                    "why": WHY.get(own if have else name, f"Part of the {title} setup."), "source": NOTE + "Gem links by stage, and the guide's exported build", "options": [], "wanted": wanted}
            if not have:
                if own:
                    idea["options"] = [("upgrade", own, [name if n == own else n for n in group["supports"]])]
                else:
                    idea["options"] = [("swap", old, [name if n == old else n for n in group["supports"]]) for old in extra] + [("add", None, [*group["supports"], name])]
            ideas.append(idea)
    return ideas


def skill_ideas(me, wanted, title, stage):
    """Each new skill is one package: the gem, the attack that must sit inside it, its supports, the sockets and the place for it."""
    ideas, mine = [], {g["skill"] for g in me["groups"]}
    if me.get("unsure"):
        return ideas                                         # no level can be named for a new gem
    # What goes first when every place is taken: skills the guide does not use, then the least important ones of the guide.
    leave = sorted((g for g in me["groups"] if not g["granted"] and g is not me["main"] and g["skill"] not in GUIDE_MAIN), key=lambda g: (g["skill"] in wanted, g["skill"] in DEFENCE, any(g["skill"] in x for x in NEEDS.values()), WEIGHT.get(g["skill"], .3), -g["at"]))
    # What his attributes allow today, when that is less than his character level allows. An aim for later stays as it is.
    less = lambda name: can if stage == "now" and (can := truth.gem_level_now(name, me["level"], me["stats"])) and can < truth.usable_gem_level(name, me["level"]) else None
    for name, setup in wanted.items():
        level = truth.usable_gem_level(name, me["level"])
        level = level and (less(name) or level)
        if name in mine or about(name)["tier"] == 0 or level is None:
            continue
        links, tier = [n for n in setup["links"] if n not in NEVER.get(name, ())], about(name)["tier"]
        last, near = rates.price(uncut(name, level))["divine"], rates.price(uncut(name, level - 1))["divine"]
        if last and near and last > 10 * near and level > tier:
            level -= 1                                       # the dear last level can wait
        level = max(level, tier)
        own = spare_gem(me, name, None)
        own = own if own and not own["gem"]["at"] in {g["at"] for g in me["groups"]} else None
        parts, words, used = [], [], []
        if own:
            level = own["gem"]["level"]
            words.append(f"{own['text']} Switch it on.")
            used.append(own["key"])
        else:
            parts.append((uncut(name, level), 1))
            words.append(f"Engrave {name} from an {uncut(name, level)}.")
        inner = {n: max(min(level, less(n) or level), about(n)["tier"] if less(n) else 0) for n in setup["inside"]}
        there = {g["name"] for g in me["spare"] if own and g["at"] == own["gem"]["at"]}
        for attack in setup["inside"]:
            if attack not in there:
                parts.append((uncut(attack, inner[attack]), 1))
            words.append(f"Put {attack} inside it: without an attack in it, it does nothing." + ("" if attack in there else f" That needs a second {attack} gem, from an {uncut(attack, inner[attack])}."))
        for link in links:
            spare = None if link in there else spare_gem(me, link, wanted)
            if link in there:
                continue
            if spare and not spare["supports"]:
                used.append(spare["key"])
                words.append(spare["text"])
            else:
                parts.append((source_gem(link), 1))
        if links:
            words.append(f"Supports that belong to it: {', '.join(links)}.")
        if len(links) > 2:
            parts.append((ORBS[len(links)], 1))
            words.append(f"{len(links)} supports need a {ORBS[len(links)]}, because a new gem has 2 sockets.")
        idea = {"kind": "new skill", "name": name, "gem": name, "skill": name, "group": None, "weight": 1, "have": False, "guided": True, "breaks": [], "level": level, "used": used,
                "why": WHY.get(name, f"Part of the {title} setup."), "source": NOTE + ("Hybrid and later" if name == "Ghost Dance" else "Gem links by stage"), "where": " ".join(words), "parts": parts,
                "package": {"gem": name, "level": level, "inside": list(setup["inside"]), "supports": links, "remove": None},
                "alone": {"new": name, "level": level, "inside": [{"name": n, "level": inner[n]} for n in setup["inside"]], "supports": links, "remove": [g["at"] for g in leave if g["skill"] not in NEEDS.get(name, ())]},
                "change": {"new": name, "level": level, "inside": [(n, inner[n]) for n in setup["inside"]], "links": links, "on": own["gem"]["at"] if own else None}}
        if level > truth.usable_gem_level(name, me["level"]):
            idea["from_level"] = truth.gem_asks(name, level)
        ideas.append(idea)
    return ideas


def quality_ideas(me, guided):
    ideas, by_skill = [], {g["skill"]: g for g in me["groups"]}
    for place, name in enumerate(QUALITY_ORDER if guided else (me["main"]["skill"],)):
        group = by_skill.get(name) if guided else me["main"]                    # the same skill can be there twice
        if group and not group["corrupted"] and not group.get("granted"):
            has = group["active"][0]["quality"]
            count = max(1, -(-(20 - has) // PRISM))
            idea = {"kind": "quality", "name": f"20% quality on {name}", "gem": name, "skill": name, "group": group["at"], "weight": 1 - place * .1, "have": has >= 20, "guided": guided, "breaks": [],
                    "why": "Quality gives each skill its own small bonus." + (f" The guide does {name} {('first', 'second', 'third', 'fourth')[place]}." if guided else ""),
                    "source": NOTE + "Upgrade currency" if guided else "game data", "where": f"About {count} Gemcutter's Prisms ({PRISM}% each, an estimate). They are on the Currency Exchange.", "parts": [("Gemcutter's Prism", count)]}
            if has < 20:
                idea |= {"alone": {"group": group["at"], "gem": name, "quality": 20}, "change": {"at": group["at"], "gem": name, "quality": 20}}
            ideas.append(idea)
    return ideas


# ---------------------------------------------------------------- what the engine said
LABELS = (("life", "Life", "Life"), ("energy_shield", "EnergyShield", "Energy shield"), ("evasion", "Evasion", "Evasion"), ("dps", "TotalDPS", "{} damage per second"),
          ("hit", "AverageDamage", "{} damage per hit"), ("mana_cost", "ManaCost", "{mana} of {}"), ("spirit", "SpiritUnreserved", "Free Spirit"))
ATTRIBUTES = (("Str", "Strength"), ("Dex", "Dexterity"), ("Int", "Intelligence"))


def whose(me, group, base):
    """Whose damage a measurement shows: a new skill or a buff is judged by what it does for the main skill."""
    if group is None or base.get("shows") in (None, "none"):
        return me["main"]["skill"]
    if len(group["active"]) < 2 or base.get("of") == group["skill"]:
        return group["skill"]
    return f"{group['skill']}'s {base.get('of') or group.get('chosen') or group['active'][1]['name']}"


def not_judged(idea, group, base):
    """Whether the numbers cannot tell what this gem is worth: a curse works only on enemies up to a level that rises with the gem, which the engine does
    not check; or another gem's damage was measured, and that did not change; or quality, whose bonus can be more projectiles or area. Then nothing may be said about it, least of all that it is a waste."""
    after = idea.get("result")
    if idea["kind"] not in ("level", "quality") or idea["have"] is True or idea["guided"] or not group or not after:
        return False
    kind = about(idea["gem"])
    own = base.get("of") == idea["gem"] if base.get("shows") not in (None, "none") and base.get("of") else base.get("shows") not in (None, "none") and len(group["active"]) < 2
    safer = any((base.get(k) or 0) > 0 and (after.get(k) or 0) >= base[k] * (1 + HELPS / 100) for k in ("Life", "EnergyShield", "Evasion"))
    nothing = gain(base, after) < HELPS and not safer
    if idea["kind"] == "quality":
        return nothing
    return not own and (bool(kind.get("curse") or kind.get("mark")) or nothing)      # Pounce marks and deals damage of its own


def effects(base, after, skill):
    """What changed, in the agreed order. Damage is always shown for a skill that has any."""
    shows, out = "TotalDPS" if base.get("shows") in (None, "none") else base["shows"], []
    for stat, key, label in LABELS:
        if stat in ("dps", "hit") and key != shows:
            continue
        x, y = base.get(key), after.get(key)
        if x is None or y is None or (abs(x - y) < 0.005 and stat not in ("dps", "hit")):
            continue
        out.append({"stat": stat, "name": label.format(skill, mana=truth.words(base.get("kind"))["mana"]), "before": round(x), "after": round(y), "good": None if abs(x - y) < 0.005 else (y < x) if stat == "mana_cost" else y > x, "source": "engine"})
    return out


def gain(base, after, other=False):
    """Percent damage against the enemy that ranks, or against the other one."""
    key = base.get("shows")
    key = "TotalDPS" if key in (None, "none") else key
    if other:
        base, after = base.get("other") or {}, after.get("other") or {}
    return (after.get(key, 0) / base[key] - 1) * 100 if base.get(key) else 0


def adds(benefit, before, after, both=False):
    """Whether a change does what it is advised for, on two answers of gems_test. both: against the other enemy too."""
    if benefit == "mana":
        return (after.get("ManaCost") or 0) < (before.get("ManaCost") or 0) - .5
    if benefit == "spirit":
        return (after.get("SpiritUnreserved") or 0) > (before.get("SpiritUnreserved") or 0) + .5
    if benefit == "survival":
        return any((before.get(k) or 0) > 0 and (after.get(k) or 0) >= before[k] * (1 + HELPS / 100) for k in ("Life", "EnergyShield", "Evasion"))
    return min(gain(before, after), gain(before, after, True) if both else HELPS) >= HELPS


def clashes(text, line, measure):
    """[[an entry that no longer helps, the better one that makes it useless]]. line: the 'do now' entries, best first, each measured on a build that holds the better ones already.
    When only several better ones together do it, all of them are named."""
    start, kept, out, known = read_build(io.StringIO(text)), [], [], {}

    def held(some):
        now = text
        for item in some:
            change = adapted(item["change"], start, read_build(io.StringIO(now)))
            if change is None:
                return None
            now = applied(now, change)
        return now

    def numbers(now, at):
        if (now, at) not in known:
            known[now, at] = measure(now, at)
        return known[now, at]

    def helps(some, item):
        old, now = held(some), held([*some, item])
        return now is not None and adds(item["benefit"], numbers(old, item["at"]), numbers(now, item["at"]))
    for item in line:
        if set(item["not_with"]) & {k["id"] for k in kept}:
            continue
        if not kept or helps(kept, item):
            kept.append(item)
        else:
            out.append([item["id"], *next(([k["id"]] for k in kept if not helps([k], item)), [k["id"] for k in kept])])
    return out


def both(skill, more, against, resist):
    """One damage change against the enemy that ranks and the other one, in the words of every page. The enemies are named by their resistance."""
    named = lambda r, long: ("without enemy resistance" if long else "without") if not r else f"with {r}%" + " enemy resistance" * long
    return f"{more:+.0f}% {f'{skill} damage'.strip()} {named(resist[0], True)}, {against:+.0f}% {named(resist[1], False)}"


def in_place(says, old, more):
    """What a gem does, and why he can still end up with less: the gem before it did more."""
    return f"{says} But it takes the place of {old}, so in all you do less damage." if old and more <= -.5 else says


def one_sided(more, against, resist):
    """(good only against the other, resistant enemy; the two numbers in words). 'Only' is said when the other number is zero or below."""
    if abs(against - more) < 5:
        return False, None
    numbers = both("", more, against, resist) + "."
    if resist[1] > resist[0] and more < .05 and against >= .5:
        return True, "Helps only against a resistant enemy: " + numbers
    if resist[0] > resist[1] and against < .05 and more >= .5:
        return False, "Helps only against a resistant enemy like this one: " + numbers
    return False, numbers


def other_side(base, after, skill, resist):
    """The same change against the other enemy."""
    key = "TotalDPS" if base.get("shows") in (None, "none") else base["shows"]
    if not base.get("other") or not after.get("other") or not base["other"].get(key):
        return None
    stat, x, y = "dps" if key == "TotalDPS" else "hit", base["other"].get(key) or 0, after["other"].get(key) or 0
    return {"resist": resist[1], "gain_percent": round(gain(base, after, True), 1), "effects": [
        {"stat": stat, "name": f"{skill} damage per {'second' if stat == 'dps' else 'hit'}", "before": round(x), "after": round(y), "good": None if abs(x - y) < .005 else y > x, "source": "engine"}]}


def causes(row, base, supports):
    """Whether the skill can start what this support lives from: an ailment or Exposure of one element. Not certain counts as no."""
    words = f"{row['name']}. {row['says']}"
    need = {element for element, pattern in STARTS if re.search(pattern, words, re.I)}
    if not need:
        return True
    hits = {e: base.get(e + "HitAverage") or 0 for e in ("Physical", "Fire", "Cold", "Lightning", "Chaos")}
    strongest = max(hits, key=hits.get)
    return need == {strongest} and hits[strongest] > 0 and not set(supports) & set(NO_AILMENT)


def worth_a_look(row, base, group):
    return not CONDITION.search(row["says"]) and causes(row, base, group["supports"])


def missing(base, after, level=None, open_=()):
    """What a measured change still lacks, from the engine's totals: attributes, Spirit and the mana for one use. open_: truth.open_spirit(), gems that make the free Spirit unknown."""
    first = [f"from level {level}"] if level else []
    need = after.get("need") or {}
    for short, long in ATTRIBUTES:
        have, total, before = after.get(short) or 0, after.get("Req" + short) or 0, base.get("Req" + short) or 0
        want = max(need.get(short) or 0, total if total > before else 0)
        if want > have:
            first.append(f"with {want:.0f} {long} (you have {have:.0f}{truth.WITH_OTHER if short in after.get('OtherSet', ()) else ''})")
    free, was = after.get("SpiritUnreserved") or 0, base.get("SpiritUnreserved") or 0
    if open_ and free < was:
        first.append(f"once you know how much Spirit {' and '.join(open_)} takes")
    elif free < 0 and free < was:
        first.append(f"with {-free:.0f} more Spirit")
    cost, pool = after.get("ManaCost") or 0, after.get("ManaUnreserved") or 0
    if cost > pool:
        first.append(f"with more mana (one use costs {cost:.0f}, you have {pool:.0f})")
    return first


def verdict(before, after, main, skill):
    """The one rule for 'do now', on two answers of the engine: his build, and the copy with the whole change in it.
    [] when nothing new is unmet and the main skill can be paid for; else the exact missing things."""
    s, was, out = after["stats"], before["stats"], []
    out += missing(was, s, None, truth.open_spirit(after))
    old = dict((n, l) for n, l, _ in truth.too_high(before)[0])
    out += [f"from level {truth.gem_asks(name, min(l, 20))} ({name})" for name, l, _ in truth.too_high(after)[0] if l > old.get(name, 0)]
    if after.get("unfit"):
        out.append(f"with a skill that {' and '.join(after['unfit'])} can support")
    found, known = truth.judge(after), truth.judge(before)[1]
    if found[0] is None:
        out.append("with a main skill that still works")
    for text in found[1]:
        if "gem groups" in text:
            if text not in known:
                out.append("with a free skill place")
        elif text.startswith("You do not have enough"):
            names = [n.strip() for n in text.rstrip(".").split(": ", 1)[-1].split(",")]
            earlier = [n.strip() for t in known if t.startswith("You do not have enough") for n in t.rstrip(".").split(": ", 1)[-1].split(",")]
            bad = [n for n in names if n in (main, skill) or n not in earlier]
            if bad and not any("more mana" in t for t in out):
                out.append(f"with more mana for {' and '.join(bad)}")
        elif not re.match(r"Strength:|Dexterity:|Intelligence:|Spirit:|Gem level:|No main attack", text) and text not in known:
            out.append(f"when this is solved: {text.rstrip('.')}")
    return list(dict.fromkeys(out))


@lru_cache(maxsize=1)
def weapon_bases():
    """{item type: {attribute: what it asks for}} for weapons, from the engine's own list."""
    out = {}
    for path in (live.ENGINE / "Data/Bases").glob("*.lua"):
        for body in re.findall(r'^itemBases\["[^"]+"\] = \{\n(.*?)^\}', path.read_text(encoding="utf-8"), re.S | re.M):
            name, need = re.search(r'^\tname = "([^"]+)"', body, re.M), re.search(r"^\treq = \{([^}]*)\}", body, re.M)
            if name and re.search(r"^\tweapon = ", body, re.M):
                out[name[1]] = {k.capitalize(): int(n) for k, n in re.findall(r"\b(str|dex|int) = (\d+)", need[1] if need else "")}
    return out


def weapons_off(worn):
    """The rows of worn_check for what he can't use and needs for his main skill, in the set in use: an attack's weapon, or an item the skill is gone without."""
    return [w for w in truth.places(worn) if w.get("stops") and not w.get("idle")]


def first_fixes(summary, worn=None):
    """([what keeps his weapon or main skill from being used], {other skill: its line}), in the words of stage.py. The rest of its lines stops no purchase.
    worn: the engine's worn_check. It knows what each weapon really asks for; without it the bases have to do."""
    main, lines, _ = truth.judge(summary)
    high, gear = truth.too_high(summary)
    checked = worn
    own = (truth.main_gem(summary) or {}).get("level")                       # another copy of the same gem stops nothing here
    main_high = any(name == main and own in (None, level) for name, level, _ in high)
    high, late, stats = {name for name, _, _ in high if name != main or main_high}, {slot for _, slot, _ in gear}, summary["stats"]
    worn = [i for i in summary.get("gear") or [] if i.get("slot") in ("Weapon 1", "Weapon 2") and i.get("base") in weapon_bases()]       # a quiver or shield is no weapon
    names, whole, other = [str(i.get("name")).removeprefix("Guide item, ") for i in worn], [], {}
    for line in lines:
        word = line.split(":")[0]
        short = next((s for s, long in ATTRIBUTES if long == word), None)
        if short:                                            # the engine names only the item that asks for most, so the weapon's own need is looked up too
            asks = main and main in line and (not own or not truth.gem_needs(main, own) or word in truth.gem_lacks(main, own, stats))
            stops = asks or (any(short.lower() in truth.misses(w) for w in weapons_off(checked)) if checked else any(n in line for n in names if n) or any(weapon_bases()[i["base"]].get(short, 0) > (stats.get(short) or 0) for i in worn))
        else:
            stops = word == "Item level" and (any(w["level"] > summary["level"] for w in weapons_off(checked)) if checked else any(i["slot"] in late for i in worn)) or word == "Gem level" and main_high
        if stops:
            whole.append(line)
        elif word == "Gem level":
            other = dict.fromkeys(high, line)
    if main and (short := truth.cannot_summon(summary, checked)):
        whole.append(short)
    return whole, other


def not_usable(summary, stats, worn, main):
    """What keeps his weapon or main skill from being used once only the items count that he can use. The plain numbers of the build still hold what the others give."""
    off, out = {w["slot"] for w in weapons_off(worn)}, []
    has = ", ".join(f"{stats[s]:.0f} {long}" for s, long in ATTRIBUTES if stats.get(s) is not None)
    for i in summary.get("gear") or []:
        if i.get("slot") in off:
            out.append(f"You can't use your {str(i.get('name')).removeprefix('Guide item, ')} yet" + (f": without the items you can't use, you have {has}." if has else "."))
    named = {str(i.get("name")) for i in summary.get("gear") or [] if i.get("slot") in off}
    out += [f"You can't use your {name.removeprefix('Guide item, ')} yet, and your main skill needs it." for w in worn or () for name in w.get("weapon_off") or () if name not in named]
    level = (truth.main_gem(summary) or {}).get("level")
    if stats and level and (lacks := truth.gem_lacks(main, level, stats, known_only=True)):
        out.append(f"{main} level {level} needs {truth.in_words(lacks)}, without the items you can't use.")
    return out


def defer(items, whole, other):
    """Nothing that costs currency is for now while the weapon, the main skill or the skill to be changed cannot be used. Returns what held back something he could buy today."""
    held = []
    for item in items:
        fix = whole or [line for line in dict.fromkeys(other.get(n) for n in (item["_skill"], item["_gem"])) if line]
        if fix and item["group"] in ("candidate", "save up for", PRICELESS, FOLDED) and item["price"]["exalted"] != 0:
            held += fix if item["group"] == "candidate" else []
            rest = (item["when"] or "now").removeprefix("later, ")
            item["first_fix"] = fix
            item["when"] = f"later, first fix: {' '.join(fix)}" + (f" Then {rest}" if rest != "now" else "")
            item["group"] = "save up for" if item["group"] == "candidate" else item["group"]
    return list(dict.fromkeys(held))


def low_mana(base):
    """Why mana is a problem on this skill, or None. Kills and flasks are not counted."""
    cost, pool = base.get("ManaCost") or 0, base.get("ManaUnreserved") or 0
    if not cost:
        return None
    if cost > pool:
        return f"One use costs {cost:.0f} mana and you have only {pool:.0f}."
    drain = cost * (base.get("Speed") or 0) - (base.get("ManaRegenRecovery") or 0)
    if drain > 0 and pool / drain < LOW_MANA:
        return f"A full pool lasts {pool / drain:.1f} seconds of steady fire, without flasks and kills."
    return None


def told(row, more, other, resist, skill):
    """What an engine pick does, in the game's own words without the small print."""
    says = re.split(r" (?:Cannot Support|Does not Support)", " ".join(row["says"].split()))[0].strip()
    return both(skill, more, other, resist) + (f", in place of {row['replaces']}. " if row.get("replaces") else ". ") + says


def links_after(group, row):
    old = row.get("replaces")
    return [row["name"] if n == old else n for n in group["supports"]] if old else [*group["supports"], row["name"]]


def row_idea(me, group, row, **more):
    """An idea from one scanned support. Without something to replace it needs one more socket."""
    count, old = len(group["supports"]) + 1, row.get("replaces")
    own = spare_gem(me, row["name"], None)
    if row["name"] in (group.get("idle") or ()):
        return None                                          # it sits in this very skill, only switched off: switch_on()
    if not old and (group.get("granted") or inside(group) or count >= 3 and (group["corrupted"] or count > SLOTS)):
        return None                                          # no orb works on a corrupted gem or on a skill that comes with an item, and which sockets are free beside a skill inside is not known
    orb = [(ORBS[count], 1)] if not old and count >= 3 else []
    supports = {group["at"]: links_after(group, row)} | (own["supports"] if own else {})
    return {"kind": "socket" if orb else "support", "name": row["name"], "gem": row["name"], "skill": group["skill"], "group": group["at"], "weight": 1, "have": None if orb else False, "guided": False, "result": row, "source": "engine",
            "breaks": [], "parts": orb + ([] if own else [(source_gem(row["name"]), 1)]), "change": {"supports": supports}, "used": [own["key"]] if own else [],
            "where": (f"Use a {orb[0][0]} on {group['skill']}. " if orb else "") + (own["text"] if own else cut_from(row["name"]))} | more


def switch_on(me, group, name):
    """A support that sits in this skill and is only switched off. It costs nothing and needs no further socket."""
    own, names = spare_gem(me, name, None), [*group["supports"], name]
    return {"kind": "support", "name": name, "gem": name, "skill": group["skill"], "group": group["at"], "weight": 1, "have": False, "guided": False, "source": "engine", "breaks": [], "parts": [], "switch": True,
            "why": f"It sits in {group['skill']} already and is only switched off.", "where": "Switch it on.", "used": [own["key"]] if own else [], "change": {"supports": {group["at"]: names}}, "alone": {"group": group["at"], "supports": names}}


def lineage_items(me, found, cap, never_twice):
    """The best lineage gems for the two main skills, each on the skill where it does most, with something cheaper beside a dear one."""
    best = {}
    for group in me["groups"]:
        base = found["base"].get(str(group["at"]))
        for row in found["scans"].get(f"lineage {group['at']}") or []:
            price, more = rates.price(row["name"]), gain(base, row)
            if more >= 3 and row["name"] not in never_twice and worth_a_look(row, base, group) and (price["divine"] is None or cap is None or price["divine"] <= cap) and more > best.get(row["name"], (0,))[0]:
                best[row["name"]] = (more, row, group, price)
    ranked = sorted(best.values(), key=lambda x: (-x[0] / (1 + (x[3]["divine"] or cap or 2) / 2), x[1]["name"]))[:3]
    strongest = max(best.values(), key=lambda x: (x[0], x[1]["name"]), default=None)
    if strongest and strongest not in ranked:
        ranked.append(strongest)
    ideas, against = [], "without enemy resistance" if not found["resist"][0] else f"with {found['resist'][0]}% enemy resistance"
    for more, row, group, price in ranked:
        idea = row_idea(me, group, row, kind="lineage", have=False, why=told(row, more, gain(found["base"][str(group["at"])], row, True), found["resist"], group["skill"]), breaks=["A lineage gem can be used only once across all your skills."])
        if idea is None:
            continue
        if price["divine"] and price["divine"] >= 1:
            base, others = found["base"][str(group["at"])], []
            for other in [*(found["scans"].get(f"lineage {group['at']}") or []), *(found["scans"].get(f"plain {group['at']}") or [])]:
                cheap = rates.price(source_gem(other["name"]))
                if other["name"] != row["name"] and (other.get("replaces") or not group.get("granted")) and cheap["divine"] is not None and cheap["divine"] <= price["divine"] / 10 and gain(base, other) > 1 and worth_a_look(other, base, group):
                    others.append((gain(base, other), other["name"], cheap["text"], other.get("replaces")))
            if others:
                other = max(others)
                idea["cheaper"] = {"name": other[1], "text": f"{other[1]} gives {other[0]:.0f}% instead of {more:.0f}% damage {against} and costs {other[2]}." + (f" It would replace {other[3]}." if other[3] else "")}
                if other[0] >= more:
                    idea["waste"] = f"A waste for you now: {other[1]} gives more for {other[2]}."
            elif row.get("replaces"):
                idea["cheaper"] = {"name": row["replaces"], "text": f"Keep {row['replaces']}: it is only {more:.0f}% behind and you have it."}
        ideas.append(idea)
    return ideas


def plain_ideas(me, found, group, scan, limit, least, guided):
    """Ordinary supports the engine rates highest on one skill. With a guide only a clear win is worth naming beside it."""
    ideas, base, taken = [], found["base"][str(group["at"])], {about(n)["family"] for n in group["supports"]}
    for row in found["scans"].get(f"{scan} {group['at']}") or []:
        family, old = about(row["name"])["family"], row.get("replaces")
        if len(ideas) == limit or gain(base, row) < least or not worth_a_look(row, base, group) or row["name"] in CAREFUL or family in taken and not (old and about(old)["family"] == family):
            continue
        idea = row_idea(me, group, row, why=told(row, gain(base, row), gain(base, row, True), found["resist"], group["skill"]) + (" The guide does not use it." if guided else ""))
        if idea:
            taken = taken | {family}
            ideas.append(idea)
    return ideas


def resistant_ideas(me, found, group, taken):
    """The support that gains most only because the enemy is resistant. It is named so that nobody buys it for the wrong boss."""
    base = found["base"][str(group["at"])]
    rows = [r for r in found["scans"].get(f"plain {group['at']}") or [] if one_sided(gain(base, r), gain(base, r, True), found["resist"])[0] and gain(base, r, True) >= 15
            and (r["name"], group["skill"]) not in taken and r["name"] not in CAREFUL and worth_a_look(r, base, group)]
    best = sorted(rows, key=lambda r: (-gain(base, r, True), r["name"]))[:1]
    return [i for r in best if (i := row_idea(me, group, r, why=" ".join(r["says"].split()) + (f" Tested in place of {r['replaces']}." if r.get("replaces") else "")))]


def mana_idea(me, found, guided):
    """The support that makes the main skill cheaper, when mana is a problem."""
    group = me["main"]
    base = found["base"][str(group["at"])]
    rows = [r for r in found["scans"].get("mana") or [] if (r.get("ManaCost") or 0) <= base["ManaCost"] * .92]
    if not low_mana(base) or not rows:
        return []
    row = rows[0]
    return [row_idea(me, group, row, need=True, solves="mana", guided=False, source=NOTE + "Mana" if guided else "engine", why=f"{low_mana(base)} Put {row['name']} in place of {row['replaces']} to pay {row['ManaCost']:.0f} mana instead of {base['ManaCost']:.0f}."
                     " Also carry a mana flask, and a jewel that gives mana back on kills.")]


def spirit_idea(me, found, guided):
    """The buff to miss first, when his own character reserves more Spirit than it has."""
    base, rows, open_ = found["base"][str(me["main"]["at"])], [], me.get("open") or {}
    short = -(base.get("SpiritUnreserved") or 0) - sum(booked for _, booked in open_.values())       # the engine's stand-ins are no shortage
    if short <= 0:
        return []
    for group in me["groups"]:
        after = found["trials"].get(f"off {group['at']}") or {"refused": "not a buff"}
        back = 0 if after.get("refused") or group["skill"] in open_ else (after.get("SpiritUnreserved") or 0) - (base.get("SpiritUnreserved") or 0)
        if back > 0:
            rows.append((back < short, -SPIRIT_ORDER.index(group["skill"]) if group["skill"] in SPIRIT_ORDER else 0, back, group, after))
    if not rows:
        return []
    _, _, back, group, after = min(rows, key=lambda r: r[:3])
    return [{"kind": "new skill", "name": f"Switch off {group['skill']}", "gem": group["skill"], "skill": group["skill"], "group": None, "weight": 1, "have": False, "guided": False, "need": True, "solves": "spirit", "result": after, "breaks": [], "parts": [],
             "why": f"You are {short:.0f} Spirit short. {group['skill']} takes {back:.0f} and is the one to miss first." + (f" That still leaves {short - back:.0f} missing." if back < short else "") + " Take it back once an amulet or a quest gives the Spirit.",
             "where": "In the skill panel.", "source": NOTE + "Spirit and buffs" if guided else "engine", "change": {"off": [group["at"]]}}]


# ---------------------------------------------------------------- one entry each
def choose(ideas, me, found, room, notes):
    """Settles for each wanted support whether it is swapped in or gets a new socket, and drops what does not fit."""
    by_at, left, out = {g["at"]: g for g in me["groups"]}, {}, []

    def first(pair):                                         # the gem that does most gets the next socket, which is also the cheapest one
        n, idea = pair
        tests = [found["trials"].get(f"{n} {k}") or {} for k, o in enumerate(idea["options"]) if o[0] == "add"]
        base = found["base"][str(idea["group"])]
        return -max([gain(base, t) for t in tests if not t.get("refused")] + [HELP["support"] if idea["name"] in CLEAR else 0]) if tests and idea["name"] not in CAREFUL else 0
    for n, idea in sorted(enumerate(ideas), key=lambda p: (p[1]["group"] or 0, first(p)) if p[1].get("options") else (99, p[0])):
        if not idea.get("options"):
            if idea.get("alone") and not idea.get("result"):
                idea["result"] = found["trials"].get(f"{n} 0") or {"refused": "failed"}
                idea["start"] = found["trials"].get(f"{n} from") if idea.get("from") else None
                if idea["result"].get("refused") or (idea["start"] or {}).get("refused"):
                    notes.append(f"{idea['name']}: the engine could not test it, so it is left out.")
                    continue
            out.append(idea)
            continue
        group, base = by_at[idea["group"]], found["base"][str(idea["group"])]
        state = left.setdefault(idea["group"], {"used": len(group["supports"]), "gone": set()})
        every = [(how, old, names, found["trials"].get(f"{n} {k}") or {"refused": "failed"}) for k, (how, old, names) in enumerate(idea["options"])]
        tried = [t for t in every if not t[3].get("refused") and t[1] not in state["gone"]]
        known = room.get(idea["skill"])
        locked = group.get("granted") or group["corrupted"] and state["used"] + 1 > max(2, known or 0)
        best = lambda which: max((t for t in tried if t[0] in which), key=lambda t: gain(base, t[3]), default=None)
        pick, add = best(("upgrade", "swap")), best(("add",))
        if add and state["used"] < SLOTS and not locked and (pick is None or pick[0] == "swap" and gain(base, pick[3]) <= 0.5):
            pick = add
        if pick is None or pick is not add and pick[0] == "add":
            refused = {t[3].get("refused") for t in every}
            notes.append(f"{idea['name']} on {idea['skill']}: " + ("it does not fit this skill." if "does not fit" in refused else "the engine could not test it." if not tried else
                         "the skill comes with an item or your tree, so no new socket is advised." if group.get("granted") else "the gem is corrupted, so it gets no new socket." if locked else "all five sockets are already used by the guide's gems."))
            continue
        how, old, names, idea["result"] = pick
        own = spare_gem(me, idea["name"], idea["wanted"], idea["group"])
        idea["change"] = {"supports": {idea["group"]: names} | (own["supports"] if own else {})}
        idea["parts"], idea["used"] = [] if own else [(source_gem(idea["name"]), 1)], [own["key"]] if own else []
        idea["where"] = own["text"] if own else cut_from(idea["name"]) + in_use(me, idea["name"], idea["group"])
        if how == "add":
            state["used"] += 1
            need = state["used"]
            if need >= 3 and not (known and known >= need):
                orb = ORBS[need]
                idea |= {"kind": "socket", "have": False if known else None, "slot": need, "where": f"Use a {orb} on {idea['skill']}. {idea['where']}"}
                idea["parts"].insert(0, (orb, 1))
                idea["why"] = f"Opens support socket {need} on {idea['skill']} for {idea['name']}. {idea['why']}" + ("" if known else " If that socket is already open, you only need the gem.")
                if idea["skill"] in SOCKET_ORDER:
                    idea["why"] += f" The guide spends these orbs on {SOCKET_ORDER[0]} first, then {SOCKET_ORDER[1]}, then {SOCKET_ORDER[2]}."
        else:
            state["gone"].add(old)
            idea["replaces"] = old
            idea["why"] = f"Put it in place of {old}. {idea['why']}"
        out.append(idea)
    return out


FOLDED = "also in the guide"


def one(text):
    first, *rest = text.split(". ")
    if rest and re.match(r"Supports [^,]*$", first):         # which skills it fits says nothing about what it does
        first = rest[0]
    return first.rstrip(".") + "."


def uncounted_trials(me, group):
    """Heavy Projectiles II in place of a support the engine counts nothing for: as the engine sees it, and with the bonus running."""
    out = {}
    for name in set(group["supports"]) & set(UNCOUNTED):
        for new in {HEAVY} - set(group["supports"]):
            swap = [new if n == name else n for n in group["supports"]]
            out |= {f"plain {group['at']} {name}": {"group": group["at"], "supports": swap},
                    f"bonus {group['at']} {name}": {"group": group["at"], "supports": group["supports"], "flag": UNCOUNTED[name][0]},
                    f"bonus swap {group['at']} {name}": {"group": group["at"], "supports": swap, "flag": UNCOUNTED[name][0]}}
    return out


def left_out(idea, group, base, after, found):
    """What the engine does not count in this comparison, in words, or None."""
    old, said = idea.get("replaces") or (after or {}).get("replaces"), []
    if (after or {}).get("idle"):
        said.append(f"Path of Building measures nothing for {old} here, so anything {old} does for you is missing in this comparison.")
    for name, (_, bonus) in UNCOUNTED.items():
        plain, full, swap = (found["trials"].get(f"{key} {idea['group']} {name}") or {"refused": "not asked"} for key in ("plain", "bonus", "bonus swap"))
        if idea["gem"] != HEAVY or old == name or any(x.get("refused") for x in (plain, full, swap)):
            continue
        full = full | {"shows": base.get("shows"), "kind": base.get("kind")}
        looks, really = gain(base, plain), gain(full, swap)
        rise = gain(base, full)
        words = f"{name} stays. Path of Building only counts it after killing a shocked enemy; in the game Electrocuting the enemy also counts. Its bonus: {bonus}. Without a kill, taking {name} out instead of {old} looks like {looks:+.0f}% damage, on the enemy this list is ranked for. With the bonus running that swap is {really:+.0f}%."
        if rise > 0 and 0 < looks < rise:
            words += f" So {name} is the better one only if its bonus runs more than about {100 * looks / rise:.0f}% of the time."
        if idea.get("solves") == "mana" and (plain.get("ManaCost") or 0) > (base.get("ManaCost") or 0) - .5:
            words += f" Taking {name} out would not lower the mana cost."
        said.append(words)
    return " ".join(said) or None


def finish(ideas, me, found, stage, wanted):
    """One entry each: price, measurements, what is still missing. 'do now' is not given here, only 'candidate'."""
    by_at, items = {g["at"]: g for g in me["groups"]}, []
    against = "without enemy resistance" if not found["resist"][0] else f"with {found['resist'][0]}% enemy resistance"
    home = found["base"][str(me["main"]["at"])]
    short = low_mana(home)
    for idea in ideas:
        base, after, kind, have, group = found["base"].get(str(idea["group"])) or home, idea.get("result"), idea["kind"], idea["have"], by_at.get(idea["group"])
        if idea.get("start"):
            base = idea["start"] | {"shows": base.get("shows"), "kind": base.get("kind"), "of": base.get("of")}
        if group is None:
            base = home
        name, skill, lost, wait = idea["name"], whose(me, group, base), list(idea["breaks"]), []
        condition = CONDITIONS.get(idea["gem"]) or CONDITIONS.get(idea["skill"]) if kind != "new skill" or not idea.get("need") else None
        if kind == "new skill" and not idea.get("need"):
            removed = by_at.get(after.get("removed"))
            if removed:
                idea["package"]["remove"] = removed["skill"]
                idea["change"]["off"] = [removed["at"]]
                idea["where"] = f"All {found['places']} skill places are in use, so take out {removed['skill']} first. " + idea["where"]
                if removed["skill"] in wanted:
                    wait.append(f"with a free skill place (it would cost you {removed['skill']}, which the guide also uses)")
            elif after.get("full"):
                wait.append("with a free skill place")
            if name in NEEDS and not any(n in {g["skill"] for g in me["groups"]} for n in NEEDS[name]):
                wait.append(f"with a skill that starts it, such as {NEEDS[name][0]}")
            if name == "Ghost Dance" and (home.get("EnergyShield") or 0) < 300:
                wait.append("with an energy shield helmet")
                lost.append(f"With {home.get('EnergyShield') or 0:.0f} energy shield it does almost nothing.")
        more = gain(base, after) if after else 0
        measured = effects(base, after, skill) if after else []
        if after:
            after = after | {s: (after.get(s) or 0) - n for s, n in (me.get("gone") or {}).items()} | {"OtherSet": (me.get("stats") or {}).get("OtherSet") or ()}      # items he cannot use give nothing
            if kind in ("level", "new skill") and after.get("need"):      # with what his passives say about gem requirements
                short_ = truth.unmet({long: after["need"].get(s) or 0 for s, long in ATTRIBUTES}, me["stats"] | {s: after.get(s) or 0 for s, _ in ATTRIBUTES}, (truth.skill_gem(idea["gem"]) or {}).get("melee"))
                after = after | {"need": {s: short_[long][0] for s, long in ATTRIBUTES if long in short_}}
            if kind == "quality":                            # the same gem at the same level asks for nothing new
                after = after | {"need": None}
            wait += [t for t in missing(base, after, idea.get("from_level"), me.get("open", ())) if t not in wait]
            lost += [f"Costs {base[key] - after[key]:.0f} {word}." for key, word in (("Life", "life"), ("Evasion", "evasion")) if (after.get(key) or 0) < (base.get(key) or 0) - 0.5]
        utility = idea["guided"] and name in CLEAR
        if name in CAREFUL:
            lost.append(CAREFUL[name])
        if after and more < -0.5 and not utility:
            lost.append(f"In the engine this loses {-more:.0f}% {skill} damage {against}." + (" The guide takes it anyway." if idea["guided"] else ""))
        if short and after and not idea.get("need") and (after.get("ManaCost") or 0) > (base.get("ManaCost") or 0) and group is me["main"]:
            lost.append("It costs more mana, and mana is already short.")
        price = None if have is True else bill(idea["parts"])
        guided = HELP.get(kind, 0) if idea["guided"] and not (after and more < -0.5 and not utility) else HELP.get(kind, 0) / 2 if idea["guided"] else 0
        worth = (guided if name in CAREFUL else max(more, guided)) * idea["weight"]
        exalted = price["exalted"] if price else None
        dear = (exalted or 0) / BUDGET[stage]
        waste = idea.get("waste") or (f"A waste for you now: {price['text']} for very little." if have is not True and (dear > .5 and worth < 3 * idea["weight"] or dear > 2 and worth < 10 * idea["weight"]) else None)
        other = other_side(base, after, skill, found["resist"]) if after else None
        wrong_enemy, numbers = one_sided(more, gain(base, after, True), found["resist"]) if other else (False, None)
        priceless = have is not True and bool(price["unknown"])       # that is no thing to save up for
        if have is not True and not priceless:
            if exalted > min(EASY, BUDGET[stage]):
                wait.append(f"with {price['text']}")
        harms = after and more < (-5 if kind == "new skill" else -0.5) and not utility
        safer = [(word, base[key], after[key]) for key, word in (("Life", "Life"), ("EnergyShield", "Energy shield"), ("Evasion", "Evasion")) if after and (base.get(key) or 0) > 0 and (after.get(key) or 0) >= base[key] * (1 + HELPS / 100)]
        benefit = idea.get("solves") or ("damage" if after and more >= HELPS else "survival" if safer else None)
        folded = idea["guided"] and not benefit and not harms and not wrong_enemy                  # only the guide's word speaks for it
        if not benefit and not folded and have is not True and not waste and not wrong_enemy and not harms:
            waste = f"It gives less than {HELPS}%, so it is not worth a purchase."
        waste = None if folded else waste
        useless = waste or wrong_enemy or harms and not idea.get("need")
        damage = f"damage {more:+.0f}%" if abs(more) >= .5 else "damage unchanged"
        if benefit == "mana":
            text = f"Mana cost {base['ManaCost']:.0f} to {after['ManaCost']:.0f}; {damage}"
        elif benefit == "spirit":
            text = f"Frees {(after.get('SpiritUnreserved') or 0) - (base.get('SpiritUnreserved') or 0):.0f} Spirit; {damage}"
        elif benefit == "survival":
            text = "; ".join(f"{word} {x:.0f} to {y:.0f}" for word, x, y in safer) + f"; {damage}"
        else:
            text = f"{skill} {more:+.0f}%" + (f" {condition}" if condition else "") if abs(more) >= .5 else f"No measured change in {skill} damage"
        item = {"id": f"{kind}/{name}/{idea['skill']}", "name": name if kind != "socket" else f"{idea['parts'][0][0]}, then {name}",
                "art": {"kind": "currency" if kind in ("socket", "quality") else "gem", "name": idea["parts"][0][0] if kind in ("socket", "quality") else idea["gem"]},
                "kind": kind, "for": idea["skill"], "at": idea["group"], "change": idea.get("change"), "why": idea["why"], "effects": measured, "damage_of": skill if after else None, "condition": condition if after else None,
                "gain_text": text if after else None, "gain_both": both(skill, more, gain(base, after, True), found["resist"]) + (f", {condition}" if condition else "") if other and benefit in (None, "damage") and abs(more) >= .5 else None, "benefit": benefit, "replaces": idea.get("replaces") or (after or {}).get("replaces"), "not_counted": left_out(idea, group, base, after, found) if group else None,
                "does": one(WHY.get(idea["gem"]) or " ".join((after or {}).get("says", "").split()) or idea["why"]) if kind not in ("quality", "level") else one(idea["why"]), "what": None,
                "where": idea.get("where") or cut_from(name), "source": idea["source"], "price": price, "have": have, "package": idea.get("package"),
                "by": ("engine" if after else None) if not idea["guided"] else "guide" if not after or more < 0.5 else "both", "breaks": lost, "cheaper": idea.get("cheaper"), "waste": waste, "need": bool(idea.get("need")),
                "gain_percent": round(more, 1) if after else None, "other_case": other, "resistance": numbers, "either_or": None, "checked": False, "first_fix": None,
                "links": [{"text": idea["skill"], "page": "skills", "id": idea["skill"]}, {"text": "Price", "page": "market", "id": idea["parts"][0][0] if idea["parts"] else name}] if idea.get("parts") else [{"text": idea["skill"], "page": "skills", "id": idea["skill"]}]}
        item["what"] = in_place(item["does"], item["replaces"], more)
        if idea.get("cheaper_level"):
            less = next((i["gain_percent"] for i in items if i["id"] == f"level/{idea['gem']} level {idea['cheaper_level']}/{idea['skill']}"), None)
            near = uncut(idea["gem"], idea["cheaper_level"])
            item["cheaper"] = {"name": near, "text": f"Level {idea['cheaper_level']} costs {rates.price(near)['text']}" + (f" and gives {less:.0f}% instead of {more:.0f}%." if less and after else ".")}
        item["group"], item["when"] = ("done", None) if have is True else (FOLDED, "later, " + " and ".join(wait) if wait else None) if folded else ("not worth it", None) if useless else ("save up for", "later, " + " and ".join(wait)) if wait else (PRICELESS, None) if priceless else ("candidate", "now")
        item |= {"_score": worth / (1 + (BUDGET[stage] if exalted is None else exalted) / BUDGET[stage]), "_slot": idea.get("slot", 0), "_change": idea.get("change"), "_used": idea.get("used", []), "_skill": idea["skill"],
                 "_gem": idea["gem"], "_replaces": idea.get("replaces") or (after or {}).get("replaces"), "_level": idea.get("level") if kind == "level" else None, "_today": idea.get("today"),
                 "_spirit": (home.get("SpiritUnreserved") or 0) - (after.get("SpiritUnreserved") or 0) if kind == "new skill" and after and not idea.get("need") else 0}
        items.append(item)
    return items


def confirm(items, path, main):
    """Applies every candidate to a copy of the build and reads it back. Only what the engine then accepts becomes 'do now'."""
    text = Path(path).read_text(encoding="utf-8")
    todo = [i for i in items if i["group"] == "candidate" or i["group"] == PRICELESS and not i["when"] and i["_change"]]      # an unknown price excuses no missing attribute
    if not todo:
        return
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        files = []
        for n, item in enumerate(todo):
            files.append(Path(folder) / f"{n}.xml")
            files[-1].write_text(applied(text, item["_change"]), encoding="utf-8")
        answers = engine({"checks": [str(f) for f in files]})["checks"]
        before = truth.measure(text)
        levels = {i["slot"]: i.get("required_level") for i in before.get("gear") or []}       # a gem changes no item
        for item, file, after in zip(todo, files, answers):
            wait = verdict(before, truth.describe(after, truth.parse(file.read_text(encoding="utf-8")), levels), main, item["_skill"]) if after else ["once the engine can read this change"]
            item["checked"] = bool(after)
            item["group"], item["when"] = ("save up for", "later, " + " and ".join(wait)) if wait else (PRICELESS, None) if item["group"] == PRICELESS else ("do now", "now")


def together(items, xml, main, enemies):
    """An entry for now that no longer helps once a better one is in is no second purchase but a choice between the two."""
    byid = {i["id"]: i for i in items if i["group"] == "do now"}
    line = [{"id": i["id"], "change": i["change"], "at": i["at"], "benefit": i["benefit"], "not_with": (i["either_or"] or {}).get("ids", [])} for part in ranked(items)[:2] for i in part if i["id"] in byid]
    for worse, *better in engine({"xml": xml, "main": main, "cases": enemies, "chain": line})["clash"] if len(line) > 1 else ():
        for item, rest in [(byid[worse], better)] + ([(byid[better[0]], [worse])] if len(better) == 1 else []):
            names = " and ".join(byid[i]["name"] for i in rest)
            said = f"Either this or {names}, not both. " + ("With the better one in, the other no longer helps." if len(better) == 1 else f"With {names} in, this no longer helps.")
            old = item["either_or"] or {"ids": [], "text": ""}
            item["either_or"] = {"ids": [*old["ids"], *rest], "text": f"{old['text']} {said}".strip()}


def either_or(items, free, open_=()):
    """Names the entries of which only one makes sense. open_: as in missing()."""
    items = [i for i in items if i["have"] is not True]

    def mark(some, why):
        for item in some:
            rest = [i for i in some if i is not item]
            if rest and not item["either_or"]:
                names = list(dict.fromkeys(i["name"] + ("" if i["for"] == item["for"] or i["kind"] == "new skill" else " on " + i["for"]) for i in rest))
                item["either_or"] = {"ids": [i["id"] for i in rest], "text": f"Choose one: this, {', '.join(names[:-1]) + ' or ' if names[1:] else 'or '}{names[-1]}. {why[0].upper()}{why[1:]}"}

    def groups(key):
        found = {}
        for item in items:
            for value in key(item):
                found.setdefault(value, []).append(item)
        return [g for g in found.values() if len(g) > 1]
    supports = ("support", "socket", "lineage")
    for some in groups(lambda i: [(i["_gem"], i["_skill"])] if i["kind"] in supports else ()):
        for n, item in enumerate(some):                      # the same gem twice for one skill must stay two entries
            item["id"] += f"/{n + 1}"
        mark(some, "both use the same gem.")
    for some in groups(lambda i: i["_used"]):
        mark(some, "you have this gem only once.")
    for some in groups(lambda i: [(i["_replaces"], i["_skill"])] if i["_replaces"] and i["kind"] in supports else ()):
        mark(some, f"both take the place of {some[0]['_replaces']}.")
    for some in groups(lambda i: [(i["_gem"], i["_skill"])] if i["_level"] and "from level" in (i["when"] or "") else ()):
        mark(some, "one gem has one level, so buy only the one you want in the end.")
    buffs = [i for i in items if i["_spirit"] > 0]
    if len(buffs) > 1 and open_:
        mark(buffs, f"together they need {sum(i['_spirit'] for i in buffs):.0f} Spirit, and how much you have free is not known, because of {' and '.join(open_)}.")
    elif len(buffs) > 1 and sum(i["_spirit"] for i in buffs) > max(free, 0):
        mark(buffs, f"together they need {sum(i['_spirit'] for i in buffs):.0f} Spirit, and your data shows {max(free, 0):.0f} free.")


def ranked(items):
    """(shown, more, done, folded). What to do now, then what helps now without a known price, then what to save up for, then what is not worth it; inside a group what the build needs to work comes first, then help for the price.
    The last group has no rank. Socket orbs of one kind keep the guide's written order. What only the guide speaks for stands folded, without a rank."""
    turn, groups = {name: n for n, name in enumerate(SOCKET_ORDER)}, {}
    for name in (*(name for name, _ in SHARE), FOLDED):
        rows = groups[name] = sorted((i for i in items if i["group"] == name), key=lambda i: (not i["need"], "from level" in (i["when"] or ""), -i["_score"], i["name"], i["for"]))
        spots = {}
        for n, i in enumerate(rows):
            if i["kind"] == "socket":                        # the guide's three skills share one order; any other skill only opens its own in turn
                spots.setdefault("guide" if i["for"] in turn else i["for"], []).append(n)
        for places in spots.values():
            for spot, item in zip(places, sorted((rows[n] for n in places), key=lambda i: (i["_slot"], turn.get(i["for"], 0)))):
                rows[spot] = item
    room = {name: min(share, len(groups[name])) for name, share in SHARE}
    for name, _ in SHARE[:-1]:                               # room one group does not need goes to the next; warnings never fill the page
        room[name] += min(len(groups[name]) - room[name], SHOWN - sum(room.values()))
    waiting = groups["save up for"]
    for later in waiting[:room["save up for"]]:              # the step for today is never hidden behind the level that waits for his attributes
        step = next((i for name, _ in SHARE[:-1] for i in groups[name][room[name]:] if i["id"] == later.get("_today")), None)
        if step:
            waiting.remove(later)
            waiting.append(later)
            room["save up for"] -= 1
            groups[step["group"]].remove(step)
            groups[step["group"]].insert(room[step["group"]], step)
            room[step["group"]] += 1
    clean = lambda item: {k: v for k, v in item.items() if k[0] != "_"}
    line = [i for name, _ in SHARE for i in groups[name][:room[name]]] + [i for name, _ in SHARE for i in groups[name][room[name]:]]
    places = iter(range(1, len(line) + 1))
    line = [{"rank": None if i["group"] == SHARE[-1][0] else next(places)} | clean(i) for i in line]
    bare = lambda rows: [{"rank": None} | clean(i) for i in rows]
    done = sorted((i for i in items if i["group"] == "done"), key=lambda i: (i["for"], i["kind"], i["name"]))
    return line[:sum(room.values())], line[sum(room.values()):], bare(done), bare(groups[FOLDED])


def order(build, stage="now", boss=None):
    """At most 8 `items`, the rest under `more`, what is already in place under `done`, what only the guide speaks for under `also_in_guide`. `build` is the path of a Path of Building file, or {"path", "level"}.
    `boss` is a name from the monster table; without one the list is ranked for no resistance. Never raises for a build or engine problem; it says what is missing."""
    if stage not in BUDGET:
        raise ValueError("stage is now, next or endgame")
    with rates.one_set():
        return advise(*((build["path"], build.get("level")) if isinstance(build, dict) else (build, None)), stage, boss)


def advise(path, level, stage, boss):
    out = {"stage": stage, "items": [], "more": [], "done": [], "also_in_guide": {"title": "Also in the guide, effect not measured", "items": []}, "message": None, "guide": None, "guide_list": None, "unranked": None, "needs": [], "notes": [], "enemy": None, "resist": None, "league": rates.head()["league"]}
    facts = truth.facts({"path": str(path), "level": level} if level else str(path))
    if not facts["ok"]:
        return out | {"why_unknown": facts["why_unknown"]}
    try:
        me = read_build(facts["xml"], facts["level"])
    except (OSError, ET.ParseError, ValueError):
        return out | {"why_unknown": "This build file could not be read."}
    seen = {"stats": {}}
    try:
        text = Path(facts["xml"]).read_text(encoding="utf-8")
        seen = truth.measure(text)                           # facts() asked the same, so this is kept
        me["worn"] = truth.worn(text, seen)
        me["stats"], me["unsure"] = truth.usable_stats(seen, me["worn"])
        me["gone"] = {s: n for s, _ in ATTRIBUTES if me["stats"] and (n := (seen["stats"].get(s) or 0) - (me["stats"].get(s) or 0))}
    except truth.FAILED:
        me["worn"], (me["stats"], me["unsure"]) = None, truth.usable_stats({}, None)
    out["needs"] = facts["unusable"] + ([me["unsure"]] if me["unsure"] else [])
    out["notes"] = [t for t in (facts["penalty"]["why"], None if facts["area_known"] else facts["area_why"], *facts["warnings"]) if t]
    main = truth.data_name(facts["main_skill"])
    # The group he selected counts, also when the same skill is there twice. The skill can sit inside another gem, such as Fireball in Cast on Critical.
    is_main, at = lambda name: bool(main) and truth.data_name(name) == main, next((g.get("index") for g in seen.get("skills") or [] if g.get("main")), None)
    fit = [g for g in me["groups"] if any(is_main(a["name"]) for a in g["active"])]
    alone = next((g for g in fit if is_main(g["skill"])), None)
    guided = bool(alone) and facts["ascendancy"] == "Deadeye" and alone["skill"] in GUIDE_MAIN and any(g["skill"] == "Lightning Arrow" for g in me["groups"]) and GUIDES.is_dir()
    me["main"] = alone if guided else next((g for g in fit if g["at"] == at), None) or alone or next(iter(fit), None)
    if me["main"] is None:
        return out | {"why_unknown": truth.FROM_ITEM + " Its supports can't be ranked here." if truth.from_item(seen) else "This build has no usable main skill, so its gems cannot be ranked. Socket an attack or a spell first."}
    nested = not is_main(me["main"]["skill"])
    if nested:
        me["main"]["chosen"] = next(a["name"] for a in me["main"]["active"] if is_main(a["name"]))
        out["unranked"] = f"{me['main']['chosen']} sits inside {me['main']['skill']}. Only its gem level is tested. Its supports, sockets and quality are not."
        out["notes"].append(out["unranked"])
    idle = [] if guided or nested else [n for n in me["main"].get("idle") or () if about(n)["support"] and n not in me["main"]["supports"]]
    if idle:
        out["unranked"] = f"{me['main']['skill']} has supports that are switched off: {', '.join(idle)}. Switch them on or take them out in Path of Building first. Until then no other support is ranked for it."
        out["notes"].append(out["unranked"])
    elif me["main"]["skill"] == SPIRITS:
        out["unranked"] = f"{SPIRITS} are not ranked."
    out["notes"] += [f"{g['skill']} holds more than one skill, so only the level of the one you chose as main skill can be tested there." for g in me["groups"] if len(g["active"]) > 2]
    ideas, title, wanted, target = [], None, {}, max(me["level"], {"now": 0, "next": me["level"] + 10, "endgame": 90}[stage])
    if guided:
        file, target, title = STAGES[stage_of(me["level"], stage)]
        try:
            wanted = guide_setup(file)
        except (OSError, ET.ParseError, ValueError):
            guided = False
            out["notes"].append("The saved guide could not be read, so only the engine's numbers count here.")
    else:
        out["notes"].append(f"No saved guide fits a {facts['ascendancy'] or facts['class'] or 'character'} with {me['main'].get('chosen') or me['main']['skill']}, so only the engine's numbers count here.")
    if guided:
        out["guide"] = f"Lightning Arrow Deadeye, {title} setup, after Fubgun's guide"
        ideas = support_ideas(me, wanted, title) + skill_ideas(me, wanted, title, stage)
    strong = [g for g in me["groups"] if g["skill"] in GUIDE_MAIN] if guided else [] if nested or idle else [me["main"]]
    ideas += level_ideas(me, stage, target, {"skills": {g["skill"] for g in strong}, "guide": guided}) + ([] if nested else quality_ideas(me, guided))
    out["notes"] += [f"{g['skill']} is corrupted. Currency does not work on it, so no sockets, quality or level are advised for this gem." for g in me["groups"] if g["corrupted"] and not g.get("granted")]
    out["notes"] += [f"{g['skill']} comes with an item or your tree. There is no gem of it, so no sockets, quality or level are advised for it." for g in me["groups"] if g.get("granted")]
    ideas += [switch_on(me, me["main"], n) for n in idle]
    enemy, other, enemy_text = cases(boss)
    never = lambda g: (*NEVER.get(g["skill"], ()), *(SACRIFICE if seen["stats"].get("ChaosInoculation") else ()))
    job = {"cases": [enemy, other], "xml": facts["xml"], "home": me["main"]["at"], "chosen": me["main"]["at"] if nested else None, "groups": [g["at"] for g in me["groups"]], "quiet": {str(g["at"]): True for g in me["groups"] if g["skill"] in DEFENCE} or {"0": True},
           "scans": {}, "trials": {f"off {g['at']}": {"off": g["at"]} for g in me["groups"] if about(g["skill"])["persistent"]}}
    for n, idea in enumerate(ideas):
        if idea.get("from"):
            job["trials"][f"{n} from"] = idea["from"]
        for k, trial in enumerate([{"group": idea["group"], "supports": names} for _, _, names in idea.get("options") or ()] or [idea.get("alone")]):
            if trial:
                job["trials"][f"{n} {k}"] = trial
    for g in strong:
        job["trials"] |= uncounted_trials(me, g)
    job["scans"] |= {} if nested or idle else {"mana": {"group": me["main"]["at"], "costly": True, "keep": [n for n in me["main"]["supports"] if n in CLEAR or n in UNCOUNTED], "never": never(me["main"]), "limit": 5} | ({"only": ["Heavy Projectiles II"]} if guided else {})}
    for g in strong:
        keep = [n for n in g["supports"] if guided and n in CLEAR or n in UNCOUNTED]       # never offer to drop what the engine cannot see
        job["scans"] |= {f"lineage {g['at']}": {"group": g["at"], "lineage": True, "keep": keep, "never": never(g)},
                         f"plain {g['at']}": {"group": g["at"], "keep": keep, "never": never(g), "limit": 25}}
    if not guided and not nested and not inside(me["main"]) and 2 <= len(me["main"]["supports"]) < SLOTS and not me["main"]["corrupted"] and not me["main"].get("granted"):
        job["scans"][f"more {me['main']['at']}"] = {"group": me["main"]["at"], "slots": SLOTS, "keep": [n for n in me["main"]["supports"] if n in UNCOUNTED], "never": never(me["main"]), "limit": 25}
    try:
        found = tidy(engine(job))
        found["resist"] = (enemy["Lightning"], other["Lightning"])
        base = found["base"][str(me["main"]["at"])]
        free, own, notes = base.get("SpiritUnreserved") or 0, his_own(path, me["level"]) and bool(found["quests"]), []
        whole_build = truth.measure(Path(facts["xml"]).read_text(encoding="utf-8"))
        me["open"] = truth.open_spirit(whole_build)          # the question itself stands in the notes already, with the other warnings
        needs = list(out["needs"])                           # Spirit stands here only when it is certain: stage.spirit()
        if problem := low_mana(base):
            needs.append(f"Mana: {problem}")
        ideas += lineage_items(me, found, CAP[stage], {n for g in me["groups"] for n in g["supports"]})
        unseen = sorted({r["name"] for g in strong for r in found["scans"].get(f"lineage {g['at']}") or [] if r["name"] in UNSEEN and gain(found["base"][str(g["at"])], r) < 3})
        if unseen:
            notes.append(f"Path of Building does not count what these lineage gems do, so they are not ranked: {', '.join(unseen)}.")
        for group in strong:
            ideas += plain_ideas(me, found, group, "plain", 1 if guided else 2, 15 if guided else 3, guided)
            ideas += resistant_ideas(me, found, group, {(i["name"], i["skill"]) for i in ideas})
        if not guided:
            ideas += plain_ideas(me, found, me["main"], "more", 1, 3, False)
        first = mana_idea(me, found, guided) + (spirit_idea(me, found, guided) if own and free < 0 else [])
        fixes = {(i["gem"], i["skill"]) for i in first}
        if seen["stats"].get("ChaosInoculation"):              # whatever idea it came from
            ideas = [i for i in ideas if i["gem"] not in SACRIFICE]
        chosen = choose(ideas, me, found, sockets(path), notes)
        by_at = {g["at"]: g for g in me["groups"]}
        unsaid = [i for i in chosen if not_judged(i, by_at.get(i["group"]), i.get("start") and found["base"][str(i["group"])] | i["start"] or found["base"].get(str(i["group"])) or base)]
        chosen = [i for i in chosen if not any(i is u for u in unsaid) and not (i.get("switch") and gain(base, i["result"]) < HELPS)]
        if SPIRITS in {g["skill"] for g in me["groups"]}:
            chosen, unsaid = [i for i in chosen if i["skill"] != SPIRITS], [i for i in unsaid if i["skill"] != SPIRITS]
            notes.append(f"Not ranked: {SPIRITS}. Only the Fire spells you use summon them, and this app can't tell how often you use one.")
        if curses := list(dict.fromkeys(i["gem"] for i in unsaid if about(i["gem"]).get("curse"))):
            notes.append(f"Not ranked: {', '.join(curses)}. A curse only works on enemies up to a level that rises with its gem, and Path of Building does not check that. Compare that level on the gem with your area.")
        shown = lambda i: f"{i['name']} ({more:+.1f}% damage shown)" if (more := gain(found["base"].get(str(i["group"])) or base, i["result"])) >= .5 else i["name"]
        if others := list(dict.fromkeys(shown(i) for i in unsaid if not about(i["gem"]).get("curse"))):
            notes.append(f"Not ranked, because the damage and defence numbers of Path of Building do not show what it is worth: {', '.join(others)}.")
        items = finish([*first, *(i for i in chosen if (i["gem"], i["skill"]) not in fixes or i["have"] is True)], me, found, stage, wanted)
        whole, other_skills = first_fixes(whole_build, me["worn"])
        whole = whole or not_usable(whole_build, truth.usable_stats(whole_build, me["worn"], False)[0], me["worn"], me["main"].get("chosen") or me["main"]["skill"])
        held = defer(items, whole, other_skills)
        confirm(items, facts["xml"], me["main"]["skill"])
        either_or(items, free, me["open"])
        together(items, facts["xml"], me["main"]["skill"], [enemy, other])
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError):
        return out | {"guide_list": guide_list(wanted, title) if guided else None, "why_unknown": "Path of Building could not test the gems just now, so there is no order and no advice on what to buy."}
    out |= {"enemy": enemy_text, "resist": {"ranked": enemy, "other": other}, "needs": needs}
    out["notes"] += notes
    if needs:
        out["notes"].append("Solve the points above first. Until then the numbers can be lower in the game than here.")
    if not found["quests"] and me["level"] >= FULL_LEVEL:
        out["notes"].append("This file shows no quest rewards. Spirit counts only as the file shows it.")
    out["notes"].append("Every change was measured alone against the build as it is. The gains do not add up, so read the list again after each change.")
    out["items"], out["more"], out["done"], out["also_in_guide"]["items"] = ranked(items)
    if whole:
        out["message"] = f"Fix this first: {' '.join(whole)}"
    elif not held and any("once the engine can read this change" in (i["when"] or "") for i in items):
        out["message"] = "Some changes could not be checked just now, so this list is not complete. Try again in a moment."
    elif not any(i["group"] == "do now" for i in items):
        out["message"] = f"Fix this first: {' '.join(held)}" if held else "No price is known for what would help, so nothing can be called cheap." if any(i["group"] == PRICELESS for i in items) else "Nothing that helps now was found. " + out["unranked"] if out["unranked"] else "Nothing cheap helps much right now."
    return out


def tidy(found):
    """An empty Lua table arrives as a list."""
    for key in ("trials", "scans"):
        found[key] = dict(found[key] or {})
    return found


if __name__ == "__main__":
    worker()
