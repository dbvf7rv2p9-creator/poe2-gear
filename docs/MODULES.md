# Modules

What each larger file is for and how to call it. The files themselves carry only one line about this.

## .github/scripts/check_repository.py

Refuses files that must not be published: art, pictures, programs, databases, Path of Building, builds and personal data.

```text
  check_repository.py [--all] [--words FILE]

--all    also new files that are not in Git yet
--words  a private list, one word or name on each line, kept outside this folder

It prints where something was found, but never the text itself, because the logs on GitHub are public.
```

## app/pob/advisor.py

What Home shows, where each resistance comes from, and why something goes wrong.

```text
first(build)                                          what to fix first, resistances and needs, within seconds
upgrades(build, sort="plan", boss=None, wait=True)    the same and the one list of gearplan.steps(), never a list of its own
resists(build, quick=False)                           every resistance by source; quick leaves out what the list changes
why(topic, build, answers=None, wait=True)            dying, low_damage, bosses_slow, mana, currency, next_step
build is the path of a Path of Building XML, {"path", "level", "area_level"} or a gearplan.Snapshot. boss is {"name", "level"}.

The build is read once (gearplan.Snapshot) and every part of an answer comes from that copy. wait=False answers at once and says in `waiting` what is still measured.
The sort buttons only move steps that do not depend on each other. Monster numbers and defence formulas come from enemies.py and defcheck.py (class Outside). Nothing here asks the network or changes a build.
```

## app/pob/defcheck.py

What one monster hit does to one character, step by step, and which of the offered changes helps most.

```text
check(character, hit, changes=None) -> dict       one hit in full, and a comparison of real offers
max_hits(character, penetration=None) -> dict     largest hit survived of each damage type; cheap enough to call for every item
shown(amount) -> int                              the number for the page. Never show the exact amount
No game or engine needed. Formulas and their sources: notes: math_defence.
All percentages are whole numbers (75 means 75%); fractions of a percent are refused. Damage types: physical, fire, cold, lightning, chaos.

character: life is required. Optional: level, energy_shield, mana, ward, evasion, armour, deflection (rating),
  resist {type: value shown in brackets on the character sheet, above the cap is fine}, max_resist {type: 75},
  deflect_prevents (40), physical_reduction (Crushed is -15), armour_applies {type: percent}, mana_before_life (percent),
  taken_as {from: {to: percent}}, taken_increased (sum, shock is 20), taken_more (list, 10% less is -10).
  Life, mana and energy shield are what you had when the hit landed.
hit: amount (before your defences and before the critical bonus) is required. Optional: mix {type: share}, level, accuracy, crit,
  crit_bonus (30), penetration {type: percent}, red_flash (cannot be evaded), deflected (this hit was deflected).
changes: real offers, each a partial character that is added on top, with an optional name and price:
  [{"name": "Ruby Ring", "price": "3 exalted", "life": 40, "resist": {"fire": 30}}, {"taken_more": [-10]}]. level is not an offer.

Three separate answers: "this_hit" (deflected or not, as given), "not_deflected" (the worst case) and "average_per_swing".
Every change is compared with the baseline under the same condition. A survival limit is the largest whole "amount" that is survived:
{"amount": 7287, "status": "exact"}, or amount None with status "immune", "beyond search range" or "not known" (several damage types against
mana protection and Runic Ward, where the order of the types would decide). The last two carry "at_least".
"amount" and "at_least" can be a few points too high: Path of Building rounds each part of a hit, this module does not. Use shown() for them.
```

## app/pob/enemies.py

How tough enemies are at any area level, and reference damage for that level. Sources and doubts: notes: enemies.

```text
area(80) | area("T15") | area("Riverside", tier=15, irradiated=True)   a number is always an area level, a tier is written "T15"; tier= is only for a named map
monster("Zekoa, the Headcrusher", 79) | monster("Quadrilla", 79, "rare", mods=["Increased Life"], waystone={"life": 22, "resist": 32})
  Only None as the name is a plain monster of that level. waystone: life, resist, effectiveness, damage, crit_less (percent).
  "choices" is not empty when several versions fit: ask which one, or show them all, and pass variant=choice["id"] or where="area name".
resist_table(80, "lightning")                                           raw and capped resistance of every map, citadel and pinnacle boss at that level
needs(80)                                                               reference damage with its assumptions; it never judges the player

Resistance depends on rarity, and on unique monsters also on the monster's level. "resist" is raw, "resist_capped" is what counts before Exposure.
Percentages are whole numbers. Results are plain dicts, ready for JSON. No network and no engine needed at run time.
After an engine update: python enemies.py build ENGINE_FOLDER   (rereads its Data; the "site" part of enemies_data.json, read from web pages, is kept)
```

## app/pob/gearplan.py

What to do next with this character, what to aim for later, and how the guide differs.

```text
steps(build)                       the one list for now, at most five steps in order, and what to keep. Home and the planner both show it
plan(build, stage="now")           now, next or endgame: the list, every gear slot, gems, supports, jewels and Spirit
guide_diff(build)                  only what differs from the guide version that fits, most important first
tree_next(build, points=6)         the next passives from here, checked in Path of Building
where(name, kind=None)             where an item or gem comes from (sources.json), for gems.py and the pages
build is the path of a Path of Building XML, {"path", "level", "area_level"} or a Snapshot. When it cannot be measured the answer is {"ok": false, "why_unknown"}.

The build is read once and copied (Snapshot). An answer belongs to that copy and to one set of prices; another build or another price set gives a new answer.
wait=False answers at once with what needs no measuring and "measured": false, and measures in the background. Ask again every few seconds.
Every step of the list is applied to a complete copy of the build, and that copy is loaded and measured from the start. A step that he could not do at that moment is left out.
The guide counts only for a Lightning Arrow Deadeye. Its files are targets with known gaps (weak_points), which are named and never passed on as advice. Nothing here asks the network or changes a build.
```

## app/pob/gems.py

Which skill and support gems to get or raise first, for now, for the next stage and for endgame.

```text
order(build, stage) collects what could change, lets Path of Building test each change alone with the whole gem swapped in, prices it
through rates.py and ranks it by help for the price. 'do now' has one rule: the complete change was written into a copy of the build, the
engine read that copy, and nothing new is unmet (attributes, Spirit, skill places, gem levels) and the main skill can still be paid with the
mana there is. Everything else is 'later' with what is missing. The engine cannot judge clear speed, uptime or comfort; there the guide
decides, and `by` says so. Gains are measured one at a time and are never added up. Two 'do now' entries of which only one helps are a choice (`either_or`).

Started as a program, this file is the engine worker: a job as JSON on stdin, the measurements as JSON on stdout. No network.
```

## app/pob/progress.py

Where the character stands, how to earn without needless risk, and what may have killed him.

```text
report(build, players=[], boss=None, part=None)
                             rows: yours, the guide stage, what is asked for, pasted player builds, a status and a sentence
                             part="first" makes one engine run at most and answers with what is known; "pending" says what the full call adds
                             boss is a name from "bosses", or {"name", "level"} for another level of the same fight
farming(build, confirmed=()) what to do now, what he has to confirm first, next, later and not for him. confirmed = ids he ticked off
death(answers)               likely, possible and ruled-out causes from the Death Summary. Nothing is ever called proved

build is a path or {"path", "area_level"}. stage.py prepares it: one penalty, one truth about what is unusable. A cell is {"value", "source", ...};
unknown is None plus "why_unknown". All builds are measured with HIS settings against the same enemy. Monsters and hits survived come through
Reference, prices through Prices: the only places that touch enemies.py, defcheck.py and rates.py.
A row has a status (behind, about right, ahead) when something is really needed, or is compared (below, near, above) with the guide's plan at his
level, never both. An open problem does not blank a row: the rows it changes say "may be lower in the game".
What never happens here: "safe" from numbers alone, a verdict on damage from monster life, a comparison with a guide of another class or skill, or
a goal made from the example hit.
```

## app/pob/rates.py

Going rates for everything the public economy lists of poe.ninja cover, always in Divine and in Exalted.

```text
  rates.py refresh    get what changed in the price feed (the app starts this in the background)
  rates.py head       the rate shown on every page

Looking something up only reads the saved answers. Only refresh() and leagues() ask, and only the feed that config.json names, never poe.ninja:
its index at most once an hour, then the lists of the player's league that changed. Never while the game runs. The format is feed/FORMAT.md.
Rare items have no going rate here.
```

## app/pob/stage.py

One truth about the character. Every module asks here first and measures the prepared copy, never the raw file.

```text
facts(build, area_level=None) -> {"ok", "class", "ascendancy", "level", "area_level", "area_known", "area_why", "stage", "penalty": {"in_file", "used", "why"},
                                  "main_skill"|None, "unusable": [text], "warnings": [text], "xml": path of the prepared copy, "why_unknown"}
    ok false:       the file could not be read or measured. Every number is None and why_unknown says why.
    unusable:       what stops this build from working as written. While it is not empty, grade nothing as fine.
    area_known false: area_level is assumed from the character level. Say so.
measure(text, inputs=None, config=None)   one engine answer, kept in memory and on disk. All engine runs go through one limit shared by every request:
                                          three side by side, one while the game is open.

build is a path, or {"path", "level", "area_level"}. A level that differs from the file's is refused: the engine cannot level a character up.
Path of Building uses -60 when a file names no penalty, and keeps whatever a file names. Neither is trusted. The penalty of the area is written once
into every settings page of the copy, and a custom line that repeats it is taken out, so it is never subtracted twice. Afterwards confirm() compares it
with the penalty the engine says it used; when they differ there are no numbers at all.
Builds are read and changed as XML, so the way a file is spelled does not matter.
```

## app/pob/updates.py

The Path of Building engine: getting it the first time, noticing a new version, and keeping the PoE2DB pages fresh.

```text
  updates.py auto [PAGE ...]   look for a new release (at most every 6 hours) and get modifier pages that are old or were missed
  updates.py probe FOLDER      exit code 0 when the engine in this folder can open a build

Nothing here downloads an engine by itself. fetch_engine() runs only after the player pressed a button. The first engine goes straight
into place. A newer one waits as `engine-new` until the next start, because an engine in use cannot be moved.
Until there is an engine, no request is sent at all. Every request goes through web.py. All text from the network is only data.
```

## app/tools/build_release.py

Makes the zip that players download: python app/tools/build_release.py [--python FILE]

```text
It writes dist/PoE2-Gear-VERSION-windows.zip and the same name with .sha256. The zip holds the start file, app/ and runtime/, which is the unchanged
"embeddable" Python from python.org, signed by the Python Software Foundation. It is checked against the checksum below.
To use a newer Python, change PYTHON and PYTHON_SHA256. Python publishes the checksum in windows-VERSION.json beside the download.
The same input gives the same zip. Path of Building, art, prices and stored pages are never in it.
```

## feed/build_feed.py

Makes the static price feed described in FORMAT.md from poe.ninja's documented Path of Exile 2 economy lists.

```text
  python build_feed.py --contact https://PROJECT-ADDRESS --out FOLDER [--state FILE] [--leagues N] [--max-requests N]

One round: the league list, then every list of the first N leagues, one request at a time. Exit code 0: FOLDER holds a whole set that may be
published. 1: nothing new came, the folder is as before. 2: wrong use. Only what https://poe.ninja/docs/api documents is asked for.
Run one at a time per folder.
```
