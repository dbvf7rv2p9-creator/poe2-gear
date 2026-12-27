"""Crafting recipes, checked against their sources and the rule table on 2026-12-21. Prices are looked up when shown, never stored here.

An act is one currency with its omens and the item it is meant for: "RARE nc/n" is a rare item with a normal and a crafted prefix and one normal suffix.
Letters: n normal, c crafted, d desecrated, f fractured. "RARE #4" is a rare item with four modifiers on any side.
The tests walk through every recipe with these and craft_rules.json. The app uses them, with `has` and `lacks`, to find where an item stands."""
GUIDE = {"label": "Fubgun's endgame guide", "url": "https://mobalytics.gg/poe-2/builds/lightning-arrow-farmer-fubgun", "date": "2026-12-20"}
VIDEO = {"label": "Fubgun's budget bow video", "url": "https://www.youtube.com/watch?v=21Sd4V1YLns", "date": "2026-12-19"}
STREAM = {"label": "Fubgun's high-end crafting video", "url": "https://www.youtube.com/watch?v=6QoaeNprIXw", "date": "2026-12-21"}
BASIC = {"Orb of Transmutation", "Orb of Augmentation", "Regal Orb", "Exalted Orb", "Essence of the Body", "Greater Essence of the Body", "Greater Essence of Grounding", "Greater Essence of Abrasion",
         "Greater Essence of Enhancement", "Armourer's Scrap", "Blacksmith's Whetstone", "Artificer's Orb", "Greater Iron Rune"}


def act(on, *uses, extra=False):
    """`extra`: only for a retry or a branch, so it isn't part of the cost of one try."""
    return {"on": [on] if isinstance(on, str) else list(on), "uses": list(uses), "extra": extra}


def step(do, why, stop, *acts, has=None, lacks=(), tip=None):
    return {"do": do, "why": why, "stop": stop, "tip": tip, "acts": list(acts), "has": has, "lacks": list(lacks),
            "uses": [u for a in acts if not a["extra"] for u in a["uses"]], "extra": [u for a in acts if a["extra"] for u in a["uses"]]}


def book(id, title, kind, item_level, origin, luck, risk, bases, steps, note=None, sub=None, finished=None):
    return {"id": id, "title": title, "kind": kind, "sub": sub, "item_level": item_level, "from": origin, "luck": luck, "risk": risk, "premium": any(set(s["uses"] + s["extra"]) - BASIC for s in steps),
            "bases": bases, "note": note, "steps": steps, "finished": finished}


# ---------------------------------------------------------------- the same checks, worded once
def bone(side):
    return (f"Stop if the item is corrupted, already has a desecrated line, or has no free {side} spot. The bone can then remove a good line. "
            "It also always replaces a Mark of the Abyssal Lord.")


AGAIN = "Bad result? Activate Omen of Light first, then use the Orb of Annulment. Check for the free spot again and use a new side omen for the next bone."
WHITE = "Stop if the item isn't white. An Orb of Transmutation doesn't work on a blue one."
LAST = "Stop before the infuser if quality is below 20%, or if you still want to change anything. It can corrupt the item, and that ends normal crafting for good."
TWO = "Stop if fewer than two spots are free."
PT, PA, PE = "Perfect Orb of Transmutation", "Perfect Orb of Augmentation", "Perfect Exalted Orb"
SIN_EX, DEX_EX, TWICE = "Omen of Sinistral Exaltation", "Omen of Dextral Exaltation", "Omen of Greater Exaltation"
SIN_NEC, DEX_NEC, ECHO = "Omen of Sinistral Necromancy", "Omen of Dextral Necromancy", "Omen of Abyssal Echoes"
LIGHT, ANNUL = "Omen of Light", "Orb of Annulment"
PHYS, FLAT, LEVELS, SKILLS, SPEED = "% increased physical damage", "adds # to # physical damage", "projectile skills", "attack skills", "attack speed"
ONE_BLUE = ("MAGIC n/", "MAGIC /n")


def roll(*, extra=()):
    return [act("NORMAL /", PT), act(ONE_BLUE, PA), *extra]


def finish(on):
    return step("Finish: quality, socket, then maybe one infuser", "Use scraps until quality is 20%, then add the socket. The infuser can add 1 to 2% more quality and is optional.", LAST,
                act(on, "Armourer's Scrap"), act(on, "Artificer's Orb"), act(on, "Vaal Armourer's Infuser", extra=True))


# Not returned to the app. The second review found steps in them that can cost a good line when a retry or its omen is misread.
HELD_WHY = "Held back: it needs expensive currency and has steps that can remove or lock a good line. Its retries and shortcuts must name every omen before it can come back."
HELD_BACK = [
    book("bow", "Physical bow", "Bow", 75, GUIDE, "High for a great bow", "small", "Obliterator Bow or Warmonger Bow", [
        step("Get a magic bow with high % increased Physical Damage", "Buy a blue one, or use the orb on a white bow.", WHITE, act("NORMAL /", "Orb of Transmutation", extra=True)),
        step("Fill the second spot", "A blue bow holds one prefix and one suffix.", "Stop if it already has two modifiers, or if its % Physical Damage is low.", act("MAGIC n/", "Orb of Augmentation"), has={PHYS: 100}),
        step("Use a Greater Essence of Abrasion", "Makes the bow rare and always adds flat Physical Damage.", "Stop if it already has flat Physical Damage. The essence uses the bow's one crafted spot.",
             act("MAGIC n/n", "Greater Essence of Abrasion"), has={PHYS: 100}, lacks=[FLAT]),
        step("Choose a prefix with a jawbone", "Reveal it at the Well of Souls. Take high flat cold, lightning or fire damage if it is offered.", bone("prefix"),
             act(("RARE nc/", "RARE nc/n"), SIN_NEC, "Preserved Jawbone"), has={PHYS: 100, FLAT: 0}),
        step("Fill two spots together", "This part is luck. Attack speed or projectile levels are the best results.", TWO, act(("RARE ncd/n", "RARE ncn/", "RARE ncn/n", "RARE ncd/"), TWICE, "Greater Exalted Orb"), has={PHYS: 100, FLAT: 0},
             tip="A bad line stays. Use a Perfect Exalted Orb only if the bow is already very good.")],
         note="Item level 75 allows up to 169% Physical Damage. The best tier needs 82."),
    book("bow-budget", "Budget bow", "Bow", 81, VIDEO, "Medium, with lucky steps", "small", "Guardian Bow or Obliterator Bow. Warmonger is best but expensive, Warbow is the last choice", [
        step("Buy a blue item level 81 bow with 155% or more Physical Damage", "He paid 5 divines. One with 135% cost 1 to 2 divines when he filmed it.", "Stop if it is rare already, or has flat Physical Damage."),
        step("Use a Greater Essence of Abrasion", "Makes the bow rare and always adds flat Physical Damage.", "Stop if the bow already has flat Physical Damage or a crafted line.",
             act(("MAGIC n/", "MAGIC n/n"), "Greater Essence of Abrasion"), has={PHYS: 155}, lacks=[FLAT]),
        step("Add two suffixes together", "Attack speed or projectile levels are the lucky results. Junk is normal.", "Stop if fewer than two suffix spots are free.",
             act(("RARE nc/", "RARE nc/n"), TWICE, DEX_EX, "Greater Exalted Orb"), has={PHYS: 155, FLAT: 0}),
        step("Add the last prefix", "He counts accuracy as the only bad result, about 1 in 9.", "Stop if all three prefix spots are full. Without the omen the orb can fill a suffix instead.",
             act(("RARE nc/nn", "RARE nc/nnn"), SIN_EX, PE), act(("RARE nc/nn", "RARE nc/nnn"), SIN_NEC, "Preserved Jawbone", extra=True), has={PHYS: 155, FLAT: 0},
             tip="Already have attack speed? Use the jawbone here instead of the orb, only with a free prefix and no desecrated line. Then skip step 7."),
        step("Add sockets until it has two, then put in Astrid's Creativity", "It allows a second crafted line, which step 6 needs. It never comes out again.",
             "Stop if the bow has projectile levels: skip to step 7. Stop if it has attack speed you want to keep, because step 6 can take it. Also stop if you wear another Astrid's, because only one works.",
             act(("RARE #5", "RARE #6"), "Artificer's Orb"), act(("RARE #5", "RARE #6"), "Artificer's Orb"), act(("RARE #5", "RARE #6"), "Astrid's Creativity"),
             has={PHYS: 135, FLAT: 0}, lacks=[LEVELS, SKILLS, SPEED, "rune:Astrid's Creativity"]),
        step("Swap a junk suffix for +2 to Level of all Attack Skills", "The omen limits the loss to suffixes. It doesn't pick the bad one.",
             "Stop if any suffix is worth keeping. Each one can be the one that goes. Also stop without Astrid's Creativity.",
             act(("RARE ncn/nn", "RARE ncn/nnn"), "Omen of Dextral Crystallisation", "Perfect Essence of Battle"), has={PHYS: 135, FLAT: 0, "rune:Astrid's Creativity": 0}, lacks=[LEVELS, SKILLS, SPEED]),
        step("Use a jawbone on a free suffix spot", "The first omen makes one of the three choices a random Amanamu modifier. Attack speed is only one of those, so it isn't promised.",
             bone("suffix") + " Never use it on a full bow to fix a suffix.", act(("RARE ncn/nc", "RARE ncn/nn"), "Omen of the Liege", DEX_NEC, "Preserved Jawbone"),
             has={PHYS: 135, FLAT: 0, f"{SKILLS}|{LEVELS}": 0}, lacks=[SPEED]),
        step("Put an iron rune in the free socket", "The Masterwork Rune upgrades it. Divine Orbs are only for low rolls.", "Stop before a Divine Orb if your rolls are good. Every unlocked number is rolled again and can go down.",
             act(("RARE #5", "RARE #6"), "Greater Iron Rune"), act(("RARE #5", "RARE #6"), "Masterwork Rune", extra=True), act(("RARE #5", "RARE #6"), "Divine Orb", extra=True),
             has={PHYS: 135, FLAT: 0, f"{SKILLS}|{LEVELS}": 0, SPEED: 0}, tip="Stop after 2 or 3 Divine Orbs.")],
         note="Not cheap: he spent about 10 to 12 divines on the whole bow."),
    book("quiver", "Quiver, shorter method", "Quiver", 75, GUIDE, "High. He says most end up mediocre", "big", "He names no base, so use the best quiver you can wear", [
        step("Roll a magic quiver until both modifiers are good", "Prefix: flat damage or bow damage. Suffix: projectile levels, critical hits or attack speed.", WHITE + " Bad result? Start with another white one.", *roll(),
             tip="Greater versions are cheaper and also work."),
        step("Make it rare", "A third good modifier is luck. A suffix is ideal.", "Stop if either modifier is poor.", act("MAGIC n/n", "Perfect Regal Orb"),
             has={"to attacks|damage with bow skills": 0, f"{LEVELS}|critical hit chance|{SPEED}": 0}),
        step("Bad third modifier? One Greater Chaos Orb", "Optional. It removes one of the three at random.", "Stop if you can't accept losing a good line: 2 times out of 3 it takes one.",
             act(("RARE nn/n", "RARE n/nn"), "Greater Chaos Orb", extra=True)),
        step("Choose a suffix with a jawbone", "Reveal it at the Well of Souls.", bone("suffix"), act(("RARE nn/n", "RARE n/nn"), DEX_NEC, "Preserved Jawbone"), act(("RARE nn/n", "RARE n/nn"), ECHO, DEX_NEC, "Preserved Jawbone", extra=True),
             tip="Omen of Abyssal Echoes gives one reroll of the choices. Only for a quiver with three excellent lines."),
        step("Fill the last two spots together", "Only worth it if the suffix came out good.", TWO, act(("RARE nn/nd", "RARE n/nnd"), TWICE, PE))]),
    book("quiver-fracture", "Quiver, locked damage method", "Quiver", 75, GUIDE, "High", "big", "He names no base, so use the best quiver you can wear", [
        step("Start with top flat damage plus +1 projectile levels or critical hits", "Same first step as the shorter method.", WHITE, *roll()),
        step("Make it rare and get four normal modifiers", "A Fracturing Orb needs four it can lock. Lines from a bone don't count, so don't use a bone yet.", "Stop if either modifier is poor.",
             act("MAGIC n/n", "Perfect Regal Orb"), act("RARE #3", "Exalted Orb"), has={"damage to attacks": 0, f"{LEVELS}|critical hit chance": 0}),
        step("Fracture it", "Locks one random line forever. You want the flat damage: 1 chance in 4 with four lines, 1 in 5 with five.", "Stop if a line is locked already, or if locking the worst line would ruin it for you.",
             act("RARE #4", "Fracturing Orb"), has={"damage to attacks": 0, f"{LEVELS}|critical hit chance": 0}, tip="Missed? Carry on with the shorter method."),
        step("Swap a spare prefix for bow damage", "If the locked line is the only prefix, add one with the first omen. The second omen limits the loss to unlocked prefixes.",
             "Stop if the flat damage isn't the locked line, if another prefix is worth keeping, or if it has a crafted line or bow damage.",
             act("RARE f/nnn", SIN_EX, "Exalted Orb", extra=True), act(("RARE fn/nn", "RARE fn/nnn"), "Omen of Sinistral Crystallisation", "Essence of Hysteria"),
             has={"locked:damage to attacks": 0}, lacks=["damage with bow skills"]),
        step("Add the last prefix", "Accuracy is the bad result.", "Stop if no prefix spot is free.", act(("RARE fc/nn", "RARE fc/nnn"), SIN_EX, PE), has={"locked:damage to attacks": 0, "damage with bow skills": 0}),
        step("Choose the last suffix with a jawbone", "You want critical hits or attack speed. Very expensive if you retry.", bone("suffix"), act("RARE fcn/nn", DEX_NEC, "Preserved Jawbone"),
             act("RARE fcn/nn", ECHO, DEX_NEC, "Preserved Jawbone", extra=True), act("RARE fcn/nnd", LIGHT, ANNUL, extra=True), has={"locked:damage to attacks": 0, "damage with bow skills": 0}, tip=AGAIN)]),
    book("amulet", "+3 projectile amulet", "Amulet", 80, GUIDE, "High for Spirit, very expensive", "big", "Item level 82 can roll the best resistances", [
        step("Buy an amulet with +3 projectile levels already fractured", "Fractured means locked. Making your own is a gamble.", "Stop if the +3 line isn't shown as fractured."),
        step("Remove modifiers until one is left beside the locked one", "Each orb removes one at random.", "Stop if any unlocked line is worth keeping.",
             act(("RARE n/fn", "RARE n/fnn", "RARE nn/f", "RARE nn/fn", "RARE nn/fnn", "RARE nnn/f", "RARE nnn/fn", "RARE nnn/fnn"), ANNUL), has={f"locked:{LEVELS}": 3}, lacks=["to spirit"]),
        step("Use Chaos Orbs until you get 43 or more Spirit", "This can take many orbs.", "Stop as soon as it has 43 Spirit. Also stop if more than one line isn't locked, because the orb takes a random one.",
             act(("RARE n/f", "RARE /fn"), "Chaos Orb"), has={f"locked:{LEVELS}": 3}, lacks=["to spirit"]),
        step("Add one suffix", "It is there to be removed in the next step.", "Stop if a suffix beside the locked one is there already.", act("RARE n/f", DEX_EX, "Exalted Orb"), has={f"locked:{LEVELS}": 3, "to spirit": 43}),
        step("Swap that suffix for global defences", "The omen limits the loss to unlocked suffixes. The new line is a prefix.", "Stop if a second unlocked suffix is worth keeping, if no prefix spot is free, or if it has a crafted line.",
             act("RARE n/fn", "Omen of Dextral Crystallisation", "Perfect Essence of Enhancement"), has={f"locked:{LEVELS}": 3, "to spirit": 43}, lacks=["global armour"]),
        step("Raise quality to 20% with a resistance catalyst", "Tul is cold, Xoph is fire, Esh is lightning. It takes several.", "Stop if it has quality of another type you want to keep. This replaces it.", act(("RARE nc/f", "RARE nc/fn"), "Esh's Catalyst")),
        step("Add a suffix, using up the catalyst quality", "The matching resistance becomes more likely, not certain. Repeat step 6 before each further suffix.", "Stop if quality is 0 or no suffix spot is free.",
             act(("RARE nc/f", "RARE nc/fn"), "Omen of Catalysing Exaltation", DEX_EX, PE), tip="A plain Orb of Annulment can take your Spirit or defences, so don't use one to undo a miss."),
        step("Choose the last prefix with a collarbone", "Reveal it at the Well of Souls.", bone("prefix"), act(("RARE nc/fnn", "RARE nc/fn"), SIN_NEC, "Preserved Collarbone"), act(("RARE nc/fnn", "RARE nc/fn"), ECHO, SIN_NEC, "Preserved Collarbone", extra=True),
             act(("RARE ncd/fnn", "RARE ncd/fn"), LIGHT, ANNUL, extra=True), tip=AGAIN)]),
    book("helmet", "Energy Shield helmet, shorter method", "Helmet", 78, GUIDE, "Medium", "small", "A pure Energy Shield helmet, for his later Hybrid setup", [
        step("Get a magic helmet with top flat Energy Shield and any suffix", "Buy one, or roll a white one.", WHITE, *roll()),
        step("Use a Greater Essence of Enhancement", "Makes it rare and adds % Energy Shield.", "Stop if it already has % Energy Shield, or no good flat Energy Shield.", act("MAGIC n/n", "Greater Essence of Enhancement"),
             has={"to maximum energy shield": 50}, lacks=["increased energy shield"]),
        step("Choose a prefix with a rib", "Take a line that includes % Energy Shield if it is offered.", bone("prefix"), act("RARE nc/n", SIN_NEC, "Preserved Rib"), has={"to maximum energy shield": 50, "increased energy shield": 0}),
        step("Fill two suffixes together", "Resistances are good results.", TWO, act("RARE ncd/n", TWICE, "Greater Exalted Orb"), has={"to maximum energy shield": 50, "increased energy shield": 0},
             tip="Use a Perfect Exalted Orb only if the last prefix was top tier."),
        finish("RARE #6")], sub="Energy Shield"),
    book("helmet-gamble", "Energy Shield helmet, gamble method", "Helmet", 78, GUIDE, "High", "small", "A pure Energy Shield helmet", [
        step("Get a magic helmet with top flat or % Energy Shield and a good suffix", "Good suffixes are resistance, critical hits or rarity.", WHITE, *roll()),
        step("Use a Greater resistance or rarity essence", "Grounding is lightning, Insulation fire, Thawing cold, Opulence rarity.", "Stop if it already has that type. Pick a different essence then.", act("MAGIC n/n", "Greater Essence of Grounding")),
        step("Add a hidden prefix with a rib", "Leave it hidden until the next step is done. It already counts as a line.", bone("prefix"), act("RARE n/nc", SIN_NEC, "Preserved Rib"), act("RARE n/nc", ECHO, SIN_NEC, "Preserved Rib", extra=True),
             tip="Omen of Abyssal Echoes gives one reroll when you reveal. Only if the other prefixes are very good."),
        step("Fill the last two spots together, then reveal the hidden prefix", "Three top prefixes are possible, but rare.", TWO, act("RARE nd/nc", TWICE, "Greater Exalted Orb")),
        finish("RARE #6")], sub="Energy Shield"),
    book("gloves-rarity", "+2 projectile gloves with rarity", "Gloves", 80, STREAM, "Very high, very expensive", "big", "Secured Wraps. Made for his Gas Arrow build, not Lightning Arrow", [
        step("Socket Kolr's Hunt into white gloves", "It allows Marksman modifiers. It never comes out again.", "Stop if there is no empty socket.", act("NORMAL /", "Artificer's Orb", extra=True), act("NORMAL /", "Kolr's Hunt")),
        step("Roll blue gloves until +2 projectile levels and a good prefix", "This can take dozens of tries. Nobody confirmed how often +2 appears.", WHITE + " The Orb of Annulment removes either line at random.",
             *roll(extra=[act("MAGIC n/n", ANNUL, extra=True)])),
        step("Use a Greater Essence of Opulence", "Makes them rare and adds rarity as a suffix.", "Stop if they already have rarity or a crafted line.", act("MAGIC n/n", "Greater Essence of Opulence")),
        step("Add a prefix", "Flat damage is the best result. If you hit it, skip steps 5 and 7.", "Stop if no prefix spot is free.", act("RARE n/nc", SIN_EX, PE)),
        step("Fracture them", "Optional. Locks one of the four at random, 1 chance in 4 each.", "Stop unless you accept any of the four being locked for good.", act("RARE nn/nc", "Fracturing Orb", extra=True),
             tip="If it locks mana, he counts the gloves as ruined."),
        step("Add a hidden suffix with a rib", "Leave it hidden for now.", bone("suffix"), act(("RARE nn/nc", "RARE fn/nc", "RARE nn/fc", "RARE nn/fn"), DEX_NEC, "Ancient Rib"),
             act(("RARE nn/nc", "RARE fn/nc", "RARE nn/fc", "RARE nn/fn"), ECHO, DEX_NEC, "Ancient Rib", extra=True), tip="Activate Omen of Abyssal Echoes only when you reveal it in step 8."),
        step("Swap prefixes until flat damage is good", "Optional. Any unlocked prefix can go, not just the bad one. The omens alone cost him 29 divines for 8.", "Stop if an unlocked prefix is worth keeping.",
             act(("RARE nn/ncd", "RARE fn/ncd", "RARE nn/fcd", "RARE nn/fnd"), "Omen of Sinistral Erasure", "Chaos Orb", extra=True), tip="He stopped at the second-best tier."),
        step("Fill the last prefix, then reveal the suffix", "The last prefix is luck.", "Stop if no spot is free.", act(("RARE nn/ncd", "RARE fn/ncd", "RARE nn/fcd", "RARE nn/fnd"), "Exalted Orb"))]),
    book("boots-es", "Energy Shield boots with speed and rarity", "Boots", 82, STREAM, "Very high, very expensive", "big", "Sekhema Sandals. For an Energy Shield build, not early evasion gear", [
        step("Roll blue boots until top Energy Shield and a top resistance", "Buying this start is an option.", WHITE, *roll()),
        step("Use a Greater Essence of Opulence", "Adds rarity as a suffix. The video doesn't show the grade clearly; Greater is our reading.", "Stop if they already have rarity or a crafted line.", act("MAGIC n/n", "Greater Essence of Opulence")),
        step("Add a prefix", "You want movement speed or flat Energy Shield.", "Stop if no prefix spot is free.", act("RARE n/nc", SIN_EX, PE)),
        step("Fracture them", "Optional. It locks one of the four at random, 1 chance in 4 each.", "Stop unless you accept any of the four being locked for good.", act("RARE nn/nc", "Fracturing Orb", extra=True), tip="He gave up on his first pair here."),
        step("Add a prefix, then a hidden suffix with a rib", "The second omen is what makes the rib give a suffix. Full prefixes alone don't.", bone("suffix") + " Also stop before the orb if no prefix spot is free.",
             act(("RARE nn/nc", "RARE fn/nc", "RARE nn/fc", "RARE nn/fn"), SIN_EX, "Exalted Orb"), act(("RARE nnn/nc", "RARE fnn/nc", "RARE nnn/fc", "RARE nnn/fn"), DEX_NEC, "Preserved Rib")),
        step("Swap a bad prefix", "Optional. Any unlocked prefix can go, not just the bad one. About 8 divines a try in the video.", "Stop if an unlocked prefix is worth keeping.",
             act(("RARE nnn/ncd", "RARE fnn/ncd", "RARE nnn/fcd", "RARE nnn/fnd"), "Omen of Sinistral Erasure", "Chaos Orb", extra=True), tip="He also used Omen of Whittling. How the two work together isn't confirmed, so we leave it out."),
        step("Reveal the suffix, and reroll it if it is bad", "Omen of Light makes the orb remove only the line from the rib. No retry promises a resistance.", "Stop if the line you want gone isn't the desecrated one. " + bone("suffix"),
             act(("RARE nnn/ncd", "RARE fnn/ncd", "RARE nnn/fcd", "RARE nnn/fnd"), LIGHT, ANNUL, extra=True), act(("RARE nnn/nc", "RARE fnn/nc", "RARE nnn/fc", "RARE nnn/fn"), ECHO, DEX_NEC, "Preserved Rib", extra=True), tip=AGAIN)],
         sub="Energy Shield"),
    book("helmet-rarity", "Energy Shield helmet with rarity", "Helmet", 81, STREAM, "Very high, very expensive", "big", "Ancestral Tiara. For an Energy Shield build", [
        step("Roll a blue helmet until top % Energy Shield and a good resistance", "He started from a 12 divine base.", WHITE, *roll()),
        step("Use a Greater Essence of Opulence", "Adds rarity as a suffix. The video doesn't show the grade clearly; Greater is our reading.", "Stop if it already has rarity or a crafted line.", act("MAGIC n/n", "Greater Essence of Opulence")),
        step("Add a prefix, then fracture", "Locks one of the four at random, 1 chance in 4 each. You want Energy Shield.", "Stop before the Fracturing Orb unless you accept any of the four being locked.",
             act("RARE n/nc", SIN_EX, "Exalted Orb"), act("RARE nn/nc", "Fracturing Orb")),
        step("Add a suffix", "He accepted a middling one.", "Stop if Energy Shield isn't the locked line.", act("RARE fn/nc", DEX_EX, "Exalted Orb"), tip="If the suffix is bad, stop here."),
        step("Remove the bad prefix and add another", "Optional. The omen makes the orb remove only an unlocked prefix.", "Stop if Energy Shield isn't locked. The orb could take it.",
             act("RARE fn/ncn", "Omen of Sinistral Annulment", ANNUL, extra=True), act("RARE f/ncn", "Exalted Orb", extra=True)),
        step("Choose the last prefix with a rib", "You want flat Energy Shield. He needed two attempts.", bone("prefix"), act("RARE fn/ncn", SIN_NEC, "Ancient Rib"), act("RARE fn/ncn", ECHO, SIN_NEC, "Ancient Rib", extra=True),
             act("RARE fnd/ncn", LIGHT, ANNUL, extra=True), tip=AGAIN),
        finish("RARE #6")], sub="Energy Shield"),
]
NOTES = ["Risk: none means no step removes a line. It doesn't promise that the result is worth the money, so check what a finished item costs first.",
         "The rules behind each step come from one table, checked on December 21.",
         "Recipes that need expensive currency or can cost you a good line are held back for now.",
         "All five are built around maximum Life. With Chaos Inoculation, Life does nothing for you, so they are not for you."]


def source(label, url, date):
    return {"label": label, "url": url, "date": date}


RESISTANCES = [f"#% to {element} Resistance" for element in ("Fire", "Cold", "Lightning")]
TO_ATTACKS = [f"Adds # to # {kind} to Attacks" for kind in ("Physical Damage", "Fire damage", "Cold damage", "Lightning damage")]


def budget(id, title, kind, item_level, bases, luck, start, has, clash, essence, gives, added, origin, note, must, nice):
    """One essence, then up to three Exalted Orbs. Nothing is ever removed. `must` and `nice`: what a finished one has, for the search on the trade site."""
    fill = "It adds one random line and removes nothing. A bad line takes a spot you may want."
    enough = "Stop if the item already does what you need, or has no free spot."
    keep = has | added
    return book(id, title, kind, item_level, origin, luck, "none", bases, [
        step(start, "Set the trade site's rarity filter to Magic.", f"Stop if it has {clash}, isn't blue, or is corrupted. The essence would not work. Also stop if it needs a higher level or more attributes than you have."),
        step(f"Use {'an' if essence[0] in 'AEIOU' else 'a'} {essence}", gives, f"Stop if it has {clash}. The essence uses the item's one crafted spot.", act("MAGIC n/n", essence), has=has, lacks=list(added)),
        step("Use one Exalted Orb, then look", fill, enough, act("RARE #3", "Exalted Orb"), has=keep, tip="Don't use Chaos Orbs to fix it. They remove a random line."),
        step("Use a second Exalted Orb only if you still need something", fill, enough, act("RARE #4", "Exalted Orb", extra=True), has=keep),
        step("Use one more Exalted Orb for the last spot only if it is worth it", fill, enough, act("RARE #5", "Exalted Orb", extra=True), has=keep)], note=note,
                finished={"kind": kind, "base": bases.split(" or ")[0].split(",")[0], "item_level": item_level, "must": [{"text": text, "min": least, "sure": least is not None} for text, least in must], "nice": nice})


LIFE = {"+# to maximum life": 0}
RECIPES = [
    budget("boots-budget", "Speed boots, cheap", "Boots", 65, "Cinched Boots, or Cavalry Boots from level 70", "Low", "Buy blue boots with 30% movement speed and one resistance", {"movement speed": 30, "resistance": 0}, "maximum Life",
           "Greater Essence of the Body", "Makes them rare and always adds 100 to 119 maximum Life.", LIFE, source("ConquestCapped's crafting guide", "https://conquestcapped.com/guides/path-of-exile-2/crafting/", "2026-12-13"),
           "Item level 65 allows 30% movement speed. 35% needs 82.", [("#% increased Movement Speed", 30), ("# to maximum Life", 100)], RESISTANCES),
    budget("chest-budget", "Evasion chest, cheap", "Body Armour", 65, "Slipstrike Vest, or Swiftstalker Coat below level 70", "Medium", "Buy a blue chest with evasion and one resistance", {"evasion": 0, "resistance": 0}, "maximum Life",
           "Greater Essence of the Body", "Makes it rare and always adds 120 to 139 maximum Life. That isn't the best tier.", LIFE,
           source("PoE2 Crafting Guide", "https://brandon-van-zyl.github.io/poe2-crafting-guide/recipes/armour/", None), "Compare with finished chests on the trade site first.",
           [("# to maximum Life", 120), ("#% increased Evasion Rating", None)], RESISTANCES),
    budget("gloves-budget", "Attack gloves, cheap", "Gloves", 65, "Stalking Bracers, Grand Bracers from level 70 or Barbed Bracers from level 75", "Medium", "Buy blue gloves with flat attack damage and attack speed", {"damage to attacks": 0, SPEED: 0}, "maximum Life",
           "Greater Essence of the Body", "Makes them rare and always adds 100 to 119 maximum Life.", LIFE,
           source("Neon Vanguard's beginner guide", "https://neon-vanguard.com/2026/12/09/path-of-exile-2-1-0-ultimate-beginners-guide-everything-you-need-to-know-2026/", "2026-12-09"),
           "Check finished gloves on the trade site first. Starting with both modifiers is our own suggestion, based on two guides. Flat attack damage and attack speed do nothing for spells.",
           [("# to maximum Life", 100), ("#% increased Attack Speed", None)], TO_ATTACKS),
    budget("ring-budget", "Damage ring, cheap", "Ring", 65, "Prismatic Ring, or Ruby, Sapphire or Topaz for the resistance you need", "Medium", "Buy a blue ring with flat attack damage and one resistance", {"damage to attacks": 0, "resistance": 0}, "maximum Life",
           "Essence of the Body", "Makes it rare and always adds 80 to 99 maximum Life. The Greater version doesn't work on rings.", LIFE, source("P4wnyhof's video", "https://www.youtube.com/watch?v=IXo5RA6_miM", "2026-12-18"),
           "Buying a finished ring is usually better. Flat attack damage does nothing for spells.",
           [("# to maximum Life", 80)], [{"text": text, "of": of} for of, some in (("damage", TO_ATTACKS), ("resistance", RESISTANCES)) for text in some]),      # one of each
    budget("belt-budget", "Life and Strength belt, cheap", "Belt", 66, "Heavy Belt or Utility Belt", "Medium", "Buy a blue belt with maximum Life and Strength", {"+# to maximum life": 0, "to strength": 0}, "lightning resistance",
           "Greater Essence of Grounding", "Makes it rare and always adds 31 to 35% lightning resistance. For fire use Insulation, for cold Thawing. Their price differs.", {"lightning resistance": 0},
           source("Exiles Base", "https://exilesbase.com/blog/poe2-crafting-for-profit-1-0", "2026-12-20"), "Buying is usually better unless you need Strength too.",
           [("#% to Lightning Resistance", 31), ("# to maximum Life", None)], ["# to Strength"]),
]
