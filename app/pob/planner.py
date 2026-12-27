"""The crafting search box. Typed text only finds names: ask("...") returns suggestions, and a card opens when he clicks one of them.

Every action carries the item it is about, so a click never answers for another item. A currency card says what that currency does, takes and costs, all
from rules.py and craft.py. A modifier card shows the single steps that only add. When anything about the item is doubtful, everything on it counts as at risk."""
from collections import Counter
from contextvars import ContextVar
from functools import lru_cache
import hashlib
import json
import re

import craft
import rules
from craft import Unknown, shape
from rules import ACTIONS, BOOK, MARK, ODDS, OMENS, SIDES, UNSURE, capacity, clash, removable, rule_for, spare
try:
    import rates
except ImportError:                 # without the price module every price is unknown
    rates = None

SHIELDS = {"Evasion": "Bucklers", "Armour": "Tower_Shields", "Armour/Evasion": "Targes", "Armour/Energy Shield": "Crest_Shields"}
JEWELS = ("Ruby", "Emerald", "Sapphire")
ONLY_NAMES = 'I only look for names. Limits, numbers and "keep" are not read.'
ESTIMATE = "Odds use PoE2DB's modifier weights. GGG doesn't publish the real ones, so treat them as estimates."
NOT_YET = "Not recommended by this app yet."
UNKNOWN = "I don't know this one well enough. Don't use it on an item you want to keep."
AGAIN = "Copy the item again: hover over it in the game and press Ctrl+Alt+C."
OTHER_ITEM = "This belongs to another item. Search again for the item that is in the box now."
UNSTABLE = "This can destroy the jewel, and the risk grows with each use."
CHECK = "Check a finished item first."
MOST = 8            # suggestions
WORDS = 60          # the length of a card, unless what can be lost needs more


class NoOdds(Exception):
    """The step is legal but its chance rests on something nobody has confirmed."""


# ---------------------------------------------------------------- the item
def base(kind, sub=None, item_level=82, rarity="NORMAL", name=None):
    """An empty base to plan on."""
    return {"slot": "", "name": name or kind, "base": name or kind, "kind": kind, "sub": sub, "rarity": rarity, "item_level": item_level, "quality": 0, "sockets": 0, "runes": [], "lines": []}


def page_for(item):
    if item["kind"] == "Shield" and item.get("sub") in SHIELDS:
        return SHIELDS[item["sub"]]
    if item["kind"] == "Jewel":
        found = next((j for j in JEWELS if j in f"{item.get('base')} {item.get('name')}"), None)
        if found and "Time-Lost" not in f"{item.get('base')} {item.get('name')}":
            return found
        raise Unknown("Jewel advice covers Ruby, Emerald and Sapphire. Other jewels have no list yet.")
    return craft.page_for(item["kind"], item.get("sub"))


def checksum(item, tagged=()):
    """What makes it this item. An action holds it and only opens for the same one."""
    if item is None:
        return None
    facts = {k: v for k, v in item.items() if k not in ("slot", "has", "character_level")}
    return hashlib.sha256(json.dumps([facts, list(tagged or ())], sort_keys=True, default=str).encode()).hexdigest()[:16]


# From the list of all augments in the crafting rulebook. The rule table itself has only the runes.
BOUND = re.compile(r"^Legacy of |^Atziri's Soul Core of |^Raven-Touched Shard$", re.I)
REPLACEABLE = re.compile(r"(?:[A-Z][\w'-]* )*(?:Rune|Soul Core|Idol)(?: of(?: the)?(?: [A-Z][\w'-]*)+)?|(?:[A-Z][\w'-]* )*[A-Z][\w-]*'s (?:Gaze|Thesis)")      # the whole name, or it is not known


def bound(augment):
    """True when it never comes out again, False when a new one replaces it, None for an augment nobody here knows."""
    augment = " ".join(augment.replace("\u2019", "'").split())
    rule = rule_for(augment)
    return True if BOUND.search(augment) else bool(rule["does"].get("bound")) if rule else False if REPLACEABLE.fullmatch(augment) else None


class Desk:
    """One item, every way to read it, and what may roll on it. `doubt` says why nothing may be planned on what was read."""

    def __init__(self, item, tagged=(), mods=None, new=None):
        self.item, self.kind, self.rarity, self.new, self.runes = item, item["kind"], item["rarity"], new, rules.runes_in(item)
        self.mods = craft.corrected(craft.pool(page_for(item))["mods"] if mods is None else mods, self.kind)
        self.groups = list(groups_of(self.mods).values())
        self.where = {"base": new} if new else {"item": checksum(item, tagged)}
        self.ilvl = item.get("item_level") or 82
        if not isinstance(self.ilvl, int) or not 1 <= self.ilvl <= 100:
            raise Unknown("This copy has an item level that can't be right. Copy the item again with Ctrl+Alt+C.")
        self.wear = craft.unwearable(item, item.get("character_level"))      # what he is missing to wear it, if the app says who asks
        texts = [t["text"] for t in item["lines"]]
        try:                                        # a corrupted item still has lines that can be lost, so it is read like any other
            readings, self.doubt = craft.read_item(item | dict.fromkeys(("corrupted", "mirrored", "sanctified")), self.mods, tagged)
        except Unknown as why:
            readings, self.doubt = [[]], str(why).replace(" In the game, copy it with Ctrl+Alt+C instead and paste that.", "")
        if len(readings) > 1 and len({tuple(sorted((m["side"], *m["families"]) for m in found)) for found in readings}) == 1:
            self.doubt = None                       # they only differ in what is crafted or in how a total is shared out, and each of them is checked
        if tagged and Counter(map(str, map(shape, texts))) != Counter(str(shape(t)) for tag in tagged for t in tag["texts"]):
            self.doubt = "The headers of this copy don't fit its lines."
        if strange := [r for r in self.runes if bound(r) is None]:
            self.doubt = f"I don't know {strange[0]}."
        self.unstable = self.kind == "Jewel" and "unstable desecration" in json.dumps([texts, list(tagged or ()), item.get("text")]).lower()
        if self.unstable:
            self.doubt = "Unstable Desecration follows its own rules."
        self.mark = next((t for t in texts if "Mark of the Abyssal Lord" in t), None)
        self.readings = [sorted(found, key=lambda m: min((texts.index(t) for t in m["now"] if t in texts), default=99)) for found in readings]      # as printed
        self.found = self.readings[0]

    def room(self, rarity=None):
        """Free spots a side."""
        return spare(self.found, capacity(rarity or self.rarity, self.kind))

    def __str__(self):
        sub, plural = self.item.get("sub"), self.kind in ("Boots", "Gloves")
        if self.new:
            name = f"empty {RARITIES[self.rarity]} {sub.lower() + ' ' if sub else ''}{self.new.get('name') or self.kind}".lower()
            return name if plural else f"an {name}"
        return ("these " if plural else "this ") + self.kind.lower()


def label(mod):
    return " and ".join(mod.get("now") or mod["lines"])


def names_of(mods):
    return ", ".join(f'"{label(m)}"' for m in mods) or "nothing"


# ---------------------------------------------------------------- one step
def siblings(desk, gift):
    """Everything this essence can give, on either side."""
    return list({(m["side"], *m["families"], *m["lines"]): m for m in desk.mods if gift and m["group"] == gift["group"] and m["name"] == gift["name"]}.values())


def picks(desk, gift):
    """Whether this essence gives one of several modifiers. How it picks is not stated."""
    return len({(m["side"], *m["families"]) for m in siblings(desk, gift)}) > 1


def because(why):
    """A reason from the rule book as the end of 'not possible because ...'."""
    why = why.removeprefix(UNSURE).rstrip(".")
    return why if why.startswith("PoE2DB") else why[0].lower() + why[1:]


def chance_of(desk, uses, want, gift=None):
    """(lowest, highest) chance that one use gives the wanted modifier, over what is unknown about minimum levels. Raises NoOdds when that can't be known."""
    does, omens, gives, limit, both = rule_for(uses[0])["does"], uses[1:], siblings(desk, gift), capacity(desk.rarity, desk.kind), []
    for best in (False, True):
        out = craft.outcomes(does["op"], does, omens, desk.found, desk.mods, desk.ilvl, limit, gives, best)
        if why := craft.no_odds(does["op"], does, omens, desk.item, desk.found, desk.mods, desk.ilvl, limit, gives, out):
            raise NoOdds(why)
        both.append(min(1, sum(p for p, _, new in out if any(meets(m, want) for m in new))))
    return min(both), max(both)


# ---------------------------------------------------------------- what is wanted
def shapes_of(mod):
    return tuple(shape(t)[0] for t in mod["lines"])


KINDS_OF_MOD = ("normal", "desecrated", "perfect_essence", "essence")


def groups_of(mods):
    """Each different modifier once, ordinary ones first."""
    out = {}
    for m in sorted((m for m in mods if m["group"] in KINDS_OF_MOD), key=lambda m: KINDS_OF_MOD.index(m["group"])):
        key = (m["side"], tuple(m["families"]), shapes_of(m))
        if key not in out and MARK not in m["families"] and not (m["group"] == "essence" and any(k[:2] == key[:2] for k in out)) and not (m["group"] != "normal" and any(k[::2] == key[::2] for k in out)):
            out[key] = m
    return out


def size(lines):
    """The highest numbers of a modifier added up, to compare its tiers."""
    return sum(v[1] for t in lines for v in shape(t)[1])


def want_of(desk, group):
    """One wanted modifier. The tier to aim for is the lowest that still reaches 70% of the best this item level allows."""
    side, families, shapes = group["side"], list(group["families"]), shapes_of(group)
    rows = [m for m in desk.mods if m["group"] == "normal" and m["side"] == side and m["families"] == families and shapes_of(m) == shapes]
    rows.sort(key=lambda m: -m["level"])
    reach = [m for m in rows if m["level"] <= desk.ilvl]
    goal = [m for m in reach if size(m["lines"]) >= .7 * size(reach[0]["lines"])][-1] if reach else rows[-1] if rows else group
    return {"side": side, "families": families, "shapes": list(shapes), "group": group["group"], "name": name_of(group), "tiers": [{"tier": i + 1, "item_level": m["level"], "text": label(m)} for i, m in enumerate(rows)], "best": label(reach[0]) if reach else None,
            "level": goal["level"], "goal_lines": list(goal["lines"]), "least": sum(v[0] for t in goal["lines"] for v in shape(t)[1]) if rows else 0, "goal": label(goal) + (" or better" if rows and goal is not rows[0] else "")}


def meets(mod, want):
    """Is this modifier, as an orb or essence adds it, good enough?"""
    if mod["side"] != want["side"] or not set(mod["families"]) & set(want["families"]):
        return False
    same = shapes_of(mod) == tuple(want["shapes"])
    if mod["group"] == "normal":
        return same and mod["level"] >= want["level"]
    # An essence for all defences gives this armour its own defence.
    return (same or mod["families"] == ["DefencesPercent"] == want["families"]) and sum(v[0] for t in mod["lines"] for v in shape(t)[1]) >= want["least"]


# ---------------------------------------------------------------- the player's words
ALIASES = [(r"\b(?:hit|hits|shoot|shoots|attack|attacks|swing) (?:faster|quicker)\b", "attack speed"), (r"\b(?:faster|quicker)\b(?! start)|\bfeels? (?:too |so |very )?slow\b", "speed"), (r"\benergy shield\b|\bes\b", "energy shield"), (r"\b(?:ms|mspd|move ?sp(?:ee)?d|movement(?: speed)?|(?:run(?:ning)?|walk(?:ing)?) speed)\b", "movement speed"), (r"\blight(?= (?:res\w*|rez|dmg|damage)\b)", "lightning"),
           (r"\b(?:res(?:ist|i|is|ists|es)?|rez|ress|resistances?)\b", "resistance"), (r"\bphys\b", "physical"), (r"\b(?:dmg|damages)\b", "damage"), (r"\b(?:ele|elem|elementals?)\b", "elemental"), (r"\bmax\b", "maximum"),
           (r"\bcrit(?:s|ical)?(?: strike| hit)? (?:multi(?:plier)?|dmg|damage|bonus)(?: bonus)?\b", "critical damage bonus"), (r"\bcrit(?:s|ical)? (?:strike|hit)?\s?chance\b", "critical hit chance"), (r"\bcrits?\b|\bcritical strikes?\b", "critical"),
           (r"\b(?:proj|projectiles)\b", "projectile"), (r"\b(?:lvls?|levels|gem levels?)\b", "level"), (r"\bhp\b|\bhealth\b", "life"), (r"\bregen(?:erate|erating)?\b", "regeneration"), (r"\b(?:eva|ev)\b", "evasion"), (r"\baccuracy rating\b|\bacc\b", "accuracy"),
           (r"\b(?:(?:extra|additional|plus|more)\s+)*arrows?\b|\b(?:(?:extra|additional|plus|more)\s+)+projectile\b(?! level)", "additional projectile"), (r"\b(?:frost|ice)(?= (?:res\w*|rez|dmg|damage)\b)", "cold"), (r"\bstr\b", "strength"), (r"\bdex\b", "dexterity"), (r"\bint\b", "intelligence"), (r"\bstats\b", "attributes"),
           (r"\barmor\b", "armour"), (r"\b(?:aspd|atk (?:speed|spd))\b", "attack speed"), (r"\bspell levels?\b", "level spell skills"), (r"\b(?:iir|item rarity|magic find|mf)\b", "rarity"), (r"\bpen\b", "penetrates"), (r"\breqs?\b", "requirements"),
           (r"\b(?:on|per) kill\b", "per enemy killed"), (r"\b(?:on|per) hit\b", "per enemy hit"), (r"\bleech(?:es|ing|ed)?\b", "leech"), (r"\b(?:reduce|reducing|lower|less|shorter)\b", "reduced"), (r"\bpercent\b", "%")]
KINDS = {"bow": "Bow", "quiver": "Quiver", "ring": "Ring", "amulet": "Amulet", "ammy": "Amulet", "necklace": "Amulet", "belt": "Belt", "boots": "Boots", "boot": "Boots", "gloves": "Gloves", "glove": "Gloves", "helmet": "Helmet", "helm": "Helmet", "body armour": "Body Armour", "chest": "Body Armour", "chestplate": "Body Armour",
         "shield": "Shield", "buckler": "Shield", "jewel": "Jewel", "ruby": "Jewel", "emerald": "Jewel", "sapphire": "Jewel"}
FILLER = set("""a about actually add adding again after before unique gear equipment piece pair take takes taking back old leave short almost also am an and another any anyone anyhow anyway are as at attempt away bad be been being best bit bro but by can can't cannot chances cheapest could couldn't craft crafting currently decent did do does doing done down easiest easy either else even ever fairly find first flat for from gain
get gets getting give gives giving gimme go goes going gonna good got gotta great guys had half hard has have having he hello help here hey hi high how i i'd i'll i'm id idea if ill im impossible in into is it it's item items its just kind kinda know last least let let's lets like likely line lines literally little ll lol look looking lots low lowest number numbers value magic make makes making man many
may maybe me might mod modifier modifiers mods most much my myself need needed needs new nice normal now odd odds of ok okay on one ones only onto or other our out over own perhaps pls please plz plus possible possibly prefix prefixes pretty probably put putting question quick quickest quickly rare rather really rid right roll rolled rolling rolls said same say second see seem should show slot so some somehow something sort
squeeze start stat still stuff suffix suffixes sure tell than thank thanks that that's the their them then there these they thing things think third this those though tier to today together too top total totally trick try trying two up us use useful using usually very want wanna wanted wants was way ways we well were what what's whats when where whether which while white who will wish with won't wondering would
ya yeah yellow yes yet yo you your blue both bottom middle affix affixes somehow instead shoot slap stick throw land hitting chasing chase aim aiming risky risk dangerous safe safely asap soon""".split()) | {w for k in KINDS for w in k.split() if w != "armour"} | {k + "s" for k in KINDS if k != "body armour"}
BAD = set("bad crap crappy trash useless shit shitty garbage terrible awful ugly junk worthless lousy stupid dumb worst weakest weak annoying pointless dead rubbish wasted wrong sucks suck horrible dogshit unwanted".split())
SOFT = {"chance", "rating", "increased", "rate"}      # named by the game, but also plain English
OUTSIDE = set("slam slams slamming slammed regal regals aug augs annuls annulment transmute transmutes alch alchemy fracture fracturing artificer artificers whetstone whetstones catalyst catalysts scraps happens fractured mirrored uncorrupt golden guaranteed price prices cost costs orb orbs exalt exalts exalted divine divines vaal corrupt corrupted corrupting socket sockets rune runes quality essence essences omen omens trade sell selling buy buying worth cheap expensive why explain mean means work works dps power better higher bigger stronger more".split())
VERBS = set("bin binning remove delete annul drop ditch dump lose scrap strip wipe clear erase hate improve upgrade reroll raise boost bump increase enhance replace swap change changing turn trade switch exchange exchanging convert converting keep keeping save saving protect protecting without losing lose touch touching risk risking hurt hurting ruin ruining brick bricking wreck wrecking mess messing not don't dont never except no".split())
COMMAND = VERBS | FILLER | BAD | OUTSIDE
ELEMENTS = ("fire", "cold", "lightning")
CONCEPTS = {k: re.compile(p) for k, p in {"leech": r"leech", "recoup": r"recoup", "kill": r"\bkill", "hit": r"enemy hit|when hit|melee hit", "regeneration": r"regeneration", "recharge": r"recharge", "thorns": r"thorns", "minion": r"minion", "companion": r"companion", "totem": r"totem", "trap": r"\btraps?\b", "curse": r"curse",
            "cost": r"\bcosts?\b", "penetrate": r"penetrat", "threshold": r"threshold", "light": r"light radius", "flask": r"flask", "charm": r"charm", "deflect": r"deflect", "penalty": r"penalty", "maximum": r"maximum (?:\w+ )*resistance", "requirement": r"requirement", "applies": r"\bapply|\bapplies|from equipped|before life",
            "when": r"\b(?:if|while|when|recently|against)\b", "break": r"\bbreak|broken", "reduction": r"reduction", "block": r"\bblock", "duration": r"duration", "magnitude": r"magnitude", "ward": r"\bward\b", "all defences": r"armour, evasion", "choice": r"strength, dexterity or", "pair": r"(?:fire|cold|lightning) and chaos|(?:strength|dexterity) and",
            "quality": r"quality", "area": r"area of effect|presence", "parry": r"parr", "banner": r"banner", "offering": r"offering", "shade": r"shade", "trigger": r"triggered", "gold": r"\bgold\b"}.items()}


@lru_cache(maxsize=None)
def library():
    """The modifier lists already on disk, for every item type. It never goes online."""
    pages = [*JEWELS, *SHIELDS.values(), *craft.PLAIN.values(), *(f"{a}_{s}" for a in craft.ARMOUR.values() for s in craft.SUB.values())]
    return {p: data["mods"] for p in pages if (data := craft.live.read(craft.live.STATE / "craft" / f"{p}.json"))}


def letters(text):
    return re.findall(r"[a-z']+", text)


@lru_cache(maxsize=None)
def vocabulary():
    """(words of modifiers on ordinary gear, words of every modifier)."""
    common, every = set(), set()
    for page, mods in library().items():
        for m in mods:
            found = {w for t in m["lines"] for w in letters(shape(t)[0])}
            every |= found
            common |= found if m["group"] == "normal" and page not in JEWELS else set()
    return common, every


def apart(a, b):
    """How many typing slips (missing, extra, wrong or swapped letters) lie between two words."""
    rows = [list(range(len(b) + 1))]
    for i, x in enumerate(a, 1):
        rows.append([i])
        for j, y in enumerate(b, 1):
            best = min(rows[i - 1][j] + 1, rows[i][j - 1] + 1, rows[i - 1][j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                best = min(best, rows[i - 2][j - 2] + 1)
            rows[i].append(best)
    return rows[-1][-1]


@lru_cache(maxsize=4096)
def spelled(word):
    """The word he meant to type, if exactly one is close. Short words are left alone unless letters are only swapped, missing or doubled."""
    common, every = vocabulary()
    names = {w for k in KINDS for w in k.split()} | name_words()
    if len(word) < 4 or word in every or word in COMMAND or word in names or word.rstrip("s") in every | names:
        return word
    near = {}
    for other in every | names | {w for w in COMMAND if len(w) > 5}:
        if abs(len(other) - len(word)) > 2 or len(other) < 4 or other[0] != word[0] and sorted(other) != sorted(word):
            continue
        slips = apart(word, other)
        if slips <= (1 if len(word) < 7 else 2) and not (len(word) == len(other) < 5 and sorted(word) != sorted(other)):
            near.setdefault(slips, set()).add(other)
    if not near:
        return word
    best = near[min(near)]
    best = best & (common | names) or best
    return min(best, key=len) if len({w.rstrip("s") for w in best}) == 1 else word


def tidy(words):
    """Lower case, typing slips repaired, one spelling of each quote. The player's own short words stay."""
    low = words.lower().replace("\u2019", "'").replace("`", "'")
    known = lambda w: any(re.fullmatch(p, w) for p, _ in ALIASES)
    return re.sub(r"[a-z']+", lambda m: m[0] if known(m[0]) else spelled(m[0]), low)


def plain(words):
    words = " " + re.sub(r"[+\"]", " ", words.lower()) + " "
    for pattern, right in ALIASES:
        words = re.sub(pattern, right, words)
    return re.sub(r"\s+", " ", words).strip()


def content(words):
    """The words that name a modifier, without filler."""
    return [t for t in letters(plain(words)) if t not in COMMAND]


def stranger(token):
    """A word that no modifier of any item uses."""
    every = vocabulary()[1]
    forms = {token, token.rstrip("s"), token + "s"}
    return not forms & every


def concepts(low):
    return {k for k, p in CONCEPTS.items() if p.search(low)}


def stems(low):
    found = set(letters(low))
    return found | {w.rstrip("s") for w in found} | {w[:-2] for w in found if w.endswith("es")}


def pick(words, options, loose=False):
    """Which of these (text, thing) pairs the words mean. `loose` also takes modifiers that only mention the words."""
    said_, tokens, found = plain(words), content(words), []
    about = concepts(said_)
    for want in (tokens, [t for t in tokens if t not in SOFT]):
        for text, thing in options if want and not found else ():
            low = " ".join(shape(t)[0] for t in text.split("\n"))
            have = stems(low)
            if all(t in have or t.rstrip("s") in have for t in want) and (loose or concepts(low) <= about):
                found.append((text, thing, low))
    core = [t for t in tokens if t != "maximum"]
    if not loose:
        found = [f for f in found if "\n" not in f[0]] or found
        if core in (["life"], ["mana"], ["spirit"]):
            found = [f for f in found if re.fullmatch(r"# to (maximum )?" + core[0], f[2])] or found
    return [(text, thing) for text, thing, _ in found]


def find(words, groups, loose=False):
    """The modifiers these words can mean, among the different ones of an item type."""
    tokens = content(words)
    # Three elements share these words, so the plain word stands for each of them. "All res" names one modifier of its own.
    each = [re.sub(r"\belemental\b", e, plain(words)) for e in ELEMENTS] if "elemental" in tokens and "all" not in tokens and {"resistance", "damage"} & set(tokens) else []
    for ordinary in (True, False):
        rows = [("\n".join(m["lines"]), m) for m in groups if (m["group"] == "normal") == ordinary]
        found = pick(words, rows, loose)
        if each and (not found or "resistance" in tokens):
            found += [f for e in each for f in pick(e, rows, loose)]
        if found:
            return [m for _, m in found]
    return []


# ---------------------------------------------------------------- names and actions
def name_of(mod):
    """The modifier's plain name, without numbers."""
    def short(text):
        low = re.sub(r"\s+", " ", craft.NUMBER.sub("#", text)).replace("+#", "#").strip()
        low = re.sub(r"^Adds # to # ", "Flat ", low)
        low = re.sub(r"^#%? (?:to |increased |of )?(?=\w)", "", low)
        low = re.sub(r"^Bow Attacks have #% Surpassing chance to fire an additional Projectile$", "Additional Projectiles (extra arrows)", low)
        low = re.sub(r"\s+", " ", re.sub(r"#%? ?(?:of )?", "", low)).strip()
        return low[:1].upper() + low[1:]
    return " + ".join(short(t) for t in mod["lines"])


def ident(mod):
    return "|".join((mod["side"], "+".join(mod["families"]), " / ".join(shapes_of(mod))))


def orb_action(text, uses, where):
    return {"action": "currency", "text": text, "uses": list(uses)} | where


def market_action(where, item):
    return {"action": "market", "text": market_link(item)["text"]} | where


def options_action(where):
    return {"action": "options", "text": "What can I do with this item"} | where


def ways_of(found, where):
    """Actions for modifiers, with names that differ, so he can tell them apart."""
    rows = [{"action": "add", "id": ident(m), "text": name_of(m), "side": m["side"]} | where for m in found]
    same = Counter(r["text"] for r in rows)
    for r, m in zip(rows, found):
        if same[r["text"]] > 1:
            alike = [o for o in found if name_of(o) == r["text"]]
            r["text"] += f" ({m['side']})" if len({o["side"] for o in alike}) == len(alike) else " (%)" if "%" in m["lines"][0] else " (flat)"
    return rows


def shelf(pages):
    """Item types in plain words: 'boots' when every kind of boots has it, else 'evasion boots'."""
    left, out = [p for p in library() if p in pages], []
    for kind, stem in craft.ARMOUR.items():
        mine = [s for s, short in craft.SUB.items() if f"{stem}_{short}" in left]
        if mine:
            name = kind.lower() + ("" if kind in ("Boots", "Gloves") else "s")
            out.append((name if len(mine) == len(craft.SUB) else f"{'/'.join(mine).lower()} {name}" if len(mine) == 1 else f"some {name}"))
    out = [p.lower() for p in left if p in craft.PLAIN.values()] + out
    out += ["shields"] if all(p in left for p in SHIELDS.values()) else ["some shields"] if any(p in left for p in SHIELDS.values()) else []
    return out + [f"{p} jewels" for p in left if p in JEWELS]


def here(desk):
    sub = desk.item.get("sub")
    return f"{sub.lower() + ' ' if sub else ''}{desk.kind.lower()}{'' if desk.kind in ('Boots', 'Gloves') else 's'}"


# ---------------------------------------------------------------- prices, all of them through here
_market = ContextVar("market")


def prices(market=None):
    """The market to count with. None asks rates.py. A dict holds Exalted Orbs per name, and entries without a real price are unknown."""
    head = rates.head() if market is None and rates else {}
    live = head.get("checked") is not None
    amounts = {"Exalted Orb": 1.0, "Divine Orb": head.get("divine_in_exalted")} if live else {n: float(p) for n, p in (market or {}).items() if isinstance(p, (int, float)) and 0 < p < 1e9}
    rate = amounts.get("Divine Orb") or 0
    _market.set({"amounts": amounts, "rate": rate if rate > 1 else None, "thin": {}, "stamp": {k: head.get(k) for k in ("source", "league", "checked", "age_minutes", "stale")} if live else None})


def price_of(name):
    """Exalted Orbs, or None when the price is unknown."""
    now = _market.get()
    if now["stamp"] and name not in now["amounts"]:
        found = rates.price(name)
        now["amounts"][name] = found.get("exalted")
        now["thin"] |= {name: found["why_thin"]} if found.get("why_thin") else {}
    return now["amounts"].get(name)


def short(x):
    return f"{x:,.0f}" if x >= 100 else f"{x:.3g}" if x >= 1 else f"{x:.2g}" if x >= .001 else "under 0.001"


def money(x):
    """Both units when the rate is known, the larger one first from one Divine on."""
    rate = _market.get()["rate"]
    if not rate:
        return f"{short(x)} Exalted"
    both = [f"{short(x / rate)} div", f"{short(x)} ex"]
    first, second = both if x >= rate else both[::-1]
    return f"{first} ({second})"


def cost(uses):
    """One of each, whole orbs only. An unpriced one makes the total unknown, never cheaper."""
    missing, rate = [n for n in uses if price_of(n) is None or craft.several(n)], _market.get()["rate"]
    x = None if missing else sum(map(price_of, uses))
    return {"exalted": x, "divine": x / rate if rate and x is not None else None, "text": "price unknown" if x is None else money(x), "unpriced": missing}


def percent(p):
    return f"{p * 100:.1f}%".replace(".0%", "%") if p >= .0995 else f"{p * 100:.2g}%"


# ---------------------------------------------------------------- the shape of every reply
def reply(kind, card, choices=(), links=()):
    """kind is suggestions, currency, add, market, options or message. `card` is {"title", "lines": [text], ...}, `choices` are actions that go back into ask() unchanged, `links` open a page."""
    return {"kind": kind, "card": card, "choices": list(choices), "links": list(links)}


def message(text):
    return reply("message", {"title": text, "lines": []})


def compose(*parts):
    """The sentences of a card. Text is always said. (text,) is left out when the card gets longer than WORDS."""
    left, out = WORDS - sum(len(p.split()) for p in parts if isinstance(p, str)), []
    for p in parts:
        text = p if isinstance(p, str) else p[0]
        if text and (isinstance(p, str) or len(text.split()) <= left) and text not in out:
            left -= 0 if isinstance(p, str) else len(text.split())
            out.append(text)
    return out


def market_link(item, must=()):
    return craft.to_market(item, must) if item else {"text": "Search the market for a better item", "page": "market", "id": None}


TAKING = {"text": "What can remove a line", "page": "craft", "id": "information"}


def spots(desk):
    say = lambda room: " and ".join(f"{n} {side}{'es' * (n > 1)}" for side, n in room.items() if n) or "none"
    return f"Open spots now: {say(desk.room())}." + (f" After it becomes rare: {say(desk.room('RARE'))}." if desk.rarity != "RARE" else "")


def listed(names):
    return ", ".join(f'"{n}"' for n in names)


# ---------------------------------------------------------------- the card of one currency
LOSSY = ("alchemy", "swap", "remove", "perfect_essence", "desecrate", "fracture", "flux", "forgemark", "bloodmark", "reroll", "corrupt", "destroy")
WHOLE = ("alchemy", "corrupt", "destroy")           # these can take locked lines too
ESSENCE, PERFECT = "Lesser, normal or Greater Essence", "Perfect or corrupted Essence, or Alloy"


def said(text):
    """A text of the rule table without the raw level tags."""
    text = re.sub(r"^(?:Minimum Modifier|Maximum Item) Level : \d+ ", "", text).rstrip(".") + "."
    return text[:1].upper() + text[1:]


def ending(uses):
    """What destroys, corrupts or changes the item for good. It stands before everything else."""
    rule, omens = rule_for(uses[0]), uses[1:]
    if wiped := rules.chosen(omens, "destroys"):
        return wiped
    if rule["does"]["op"] == "corrupt":
        return said(rule["text"])
    lasting = rule["does"]["op"] in ("destroy", "infuse") or rules.chosen(omens, "sanctify") or rules.chosen(omens, "unknown") or uses[0] in rule.get("special", {})
    return rules.warnings(uses)[0] if lasting else ""


def can_fall(desk, mod):
    """Whether this line has a number with a range. One at the bottom counts too, because a patch may have changed the range since."""
    return not mod["fractured"] and any(low < high for m in desk.mods if m["side"] == mod["side"] and m["families"] == mod["families"] and shapes_of(m) == shapes_of(mod) for t in m["lines"] for low, high in shape(t)[1])


def lost(desk, uses, found, why):
    """(sentence, names) for the lines, for one reading of the item: what craft.advise shows, and also for the steps that it leaves out."""
    op, omens = rule_for(uses[0])["does"]["op"], uses[1:]
    out = rules.loss(uses, found)
    if not craft.ranked(op, omens):
        out = craft.told(op, uses, out, found)
    if rules.chosen(omens, "destroys") or op == "destroy":
        return "At risk", [label(m) for m in found]
    if rules.chosen(omens, "sanctify"):
        return "At risk", [label(m) for m in found if re.search(r"\d", label(m))]
    if rules.chosen(omens, "implicit"):
        return "The numbers of its implicit lines can go down. Look in the game which ones it has", []
    if op == "reroll":
        return out["text"], [label(m) for m in found if can_fall(desk, m)]
    if op == "desecrate" and any("cost you" in w for w in why):
        return "Any one of these may go, and which one is not known", [label(m) for m in removable(found) if MARK not in m["families"]]
    if op == "desecrate" and desk.mark:
        return "", []                               # the Mark has its own sentence
    if op == "bloodmark":
        return out["text"], [label(m) for m in removable(found) if m["side"] == "suffix"]
    return out["text"], [r["text"] for r in out["lines"]]


def losses(desk, uses, whys):
    """[(sentence, names)]: everything this step can take from the item, its runes and quality included."""
    item, op, name, omens = desk.item, rule_for(uses[0])["does"]["op"], uses[0], uses[1:]
    quality, out = [f"{item['quality']}% quality"] if item.get("quality") else [], []
    if op == "desecrate" and desk.mark and not rules.chosen(omens, "destroys"):
        out.append(("The bone always replaces", [desk.mark]))
    if desk.doubt:
        unread = "" if desk.rarity == "UNIQUE" else "I can't read this item for certain. "
        return [*out, (f"{unread}{desk.doubt} Count everything on it as at risk", [t["text"] for t in item["lines"]] + desk.runes + quality)]
    every = [lost(desk, uses, found, why) for found, why in zip(desk.readings, whys)]
    out.append((max(every, key=lambda x: len(x[1]))[0], list(dict.fromkeys(n for _, row in every for n in row))))
    if op == "destroy":
        out[-1][1].extend([r for r in desk.runes if bound(r)] + quality)
        out.append(("These come back", [r for r in desk.runes if not bound(r)]))
    elif name == "Cadigan's Epiphany":
        out = [("At risk", list(desk.runes))]
    elif op == "rune":
        over = [r for r in desk.runes if not bound(r)] if (item.get("sockets") or 0) <= len(desk.runes) or rules.maybe_full(item) else []
        others = [e for e in ("fire", "cold", "lightning", "elemental") if e not in ending(uses)] if name.endswith(" of Aldur") and desk.kind == "Bow" else []
        turned = [t["text"] for t in item["lines"] if any(f"{e} damage" in t["text"].lower() for e in others)]
        out = [("It changes the type of", turned), ("The one you overwrite is destroyed. It can be" if len(over) > 1 else "It destroys the one that is in the socket", over)]
    elif quality and (op == "catalyst" or rules.chosen(omens, "unknown")):
        out = [(out[-1][0] or rules.warnings(uses)[0], quality)]
    return out


def reasons(desk, uses):
    """[why it can't be used] for every reading of the item."""
    gives = siblings(desk, next((m for m in desk.mods if m["name"] == uses[0]), None))
    out = [rules.faults(uses, desk.item, found, gives) for found in desk.readings]
    if uses[0] in (ESSENCE, PERFECT):
        out = [[w for w in why if "has a modifier for this item type" not in w] for why in out]
    if rule_for(uses[0])["does"]["op"] == "rune" and not all(map(bound, desk.runes)):       # it can go over an old one, and the loss says so
        out = [[w for w in why if w != "It has no empty socket."] for why in out]
    if desk.doubt:                                  # only what doesn't depend on its lines is known
        out = [[w for w in why if not re.search("spot|modifier|removed|resistance|bone|PoE2DB|lines", w)] for why in out]
    return out


def misfit(desk, orb, omens):
    """Why these omens can't go with this currency, or "" when they can. An omen that isn't used can never narrow what may be lost."""
    rule = rule_for(orb)
    for o in omens:
        if o not in rule["omens"] or OMENS[o]["status"] != "confirmed":
            return OMENS[o].get("why") or said(OMENS[o]["text"])
    if any("contradict" in w for w in rules.faults([orb, *omens], desk.item if desk else base("Boots", "Evasion", rarity="RARE"), [])):
        return "These omens contradict each other, or nobody has shown that they work together."
    if not omens or not desk or desk.doubt:
        return ""
    fine = [w for o in omens for w in OMENS[o].get("warn", ())]
    alone, both = ([[w for w in why if not w.startswith(UNSURE)] for why in reasons(desk, uses)] for uses in ([orb], [orb, *omens]))
    own = [[w for w in b if w not in a and w not in fine and "cost you" not in w] for a, b in zip(alone, both)]
    if not all(own) or all(alone) and rule["does"]["op"] not in LOSSY:
        return ""
    return f"{own[0][0].replace('Nothing on it can be removed', 'The omen finds nothing on this item')} {said(OMENS[omens[0]]['text'])}"


def currency_card(desk, orb, omens):
    """The card of exactly this step on this item. What it says about losses, reasons and warnings comes from the rule table."""
    apart = misfit(desk, orb, omens)
    uses, rejected = ([orb], list(omens)) if apart else ([orb, *omens], [])
    rule, warn, paid, one = rule_for(orb), rules.warnings(uses), cost(uses), price_of(orb)
    op, first = rule["does"]["op"], ending(uses)
    price = "Its price depends on which one it is." if orb in (ESSENCE, PERFECT) else f"One costs {money(one)}, and how many it takes isn't known." if craft.several(orb) and one else "Price unknown." if paid["exalted"] is None else f"One use costs {paid['text']}."
    does = " ".join([said(rule["text"]), *(said(OMENS[o]["text"]) for o in uses[1:])])
    apart = apart and f"These two do not work together: {orb} and {' and '.join(omens)}. {apart} This is the {orb} alone:"
    safe = op in ("socket", "quality", "rune") and not rule["does"].get("bound") or craft.ranked(op, uses[1:])
    card = {"title": " with ".join(uses) + (f" on {desk}" if desk else ""), "uses": uses, "rejected": rejected, "possible": False if apart else None, "advised": False, "why_not": [], "loss": {"text": "", "lines": []}, "cost": paid, "warn": warn, "never": rule["never"], "source": "game data"}
    if not desk:
        return card | {"lines": compose(first, apart, does, price, "" if safe else NOT_YET, *((x,) for x in warn), ("Paste an item to see what it would do to it.",))}
    if desk.unstable and op == "desecrate":
        first = f"{UNSTABLE} {first}".strip()
    whys, gift = reasons(desk, uses), next((m for m in desk.mods if m["name"] == orb), None)
    why, parts = list(dict.fromkeys(x for row in whys for x in row)), losses(desk, uses, whys)
    gone = [n for text, names in parts for n in names if text != "These come back"]
    bare = ("alchemy", "swap", "remove", "perfect_essence", "fracture", "flux", "forgemark", "bloodmark")       # they say what goes, and without a line nothing does
    lose = [f"{text.rstrip('.')}: {listed(names)}." if names else f"{text.rstrip('.')}." for text, names in parts if names or text and op not in (*bare, "destroy", "rune") and text != "At risk"]
    shown = next((w for w in why if w not in warn and not (rules.chosen(uses[1:], "destroys") and "cost you" in w)), "")
    stays = [r for r in desk.runes if op == "rune" and bound(r) and orb != "Cadigan's Epiphany"]
    fixed = [label(m) for m in desk.found if m["fractured"]] if op in LOSSY and op not in WHOLE and not rules.chosen(uses[1:], "destroys") else []
    possible = False if apart or all(any(not x.startswith(UNSURE) for x in row) for row in whys) else None if why or desk.doubt else True
    more = [] if rules.chosen(uses[1:], "implicit") else [w for w in warn if w != first and not (op == "rune" and gone)]
    card |= {"possible": possible, "advised": bool(safe and possible and not gone), "why_not": why, "loss": {"text": lose[0] if lose else "", "lines": [{"text": n, "chance": None} for n in gone]}, "room": None if desk.doubt else desk.room()}
    return card | {"lines": compose(first, apart, "You can't wear it yet. " + desk.wear if desk.wear else "", shown if shown.startswith(UNSURE) else f"Not for this item: {because(shown)}." if shown else "", *lose, AGAIN if desk.doubt and desk.rarity != "UNIQUE" else "",
                                    f"{stays[0]} is Socket-bound: it never comes out again and can never be replaced." if stays else "", f"It gives {' or '.join(dict.fromkeys(names_of([m]) for m in siblings(desk, gift)))}." if gift else "", does, price,
                                    "" if safe else NOT_YET, rule["never"][0] if rule["does"].get("bound") else "", (f'Locked, so it stays: "{fixed[0]}".' if fixed and not desk.doubt else "",), *((x,) for x in more), (spots(desk) if op in ("add", "upgrade_add", "essence") and not desk.doubt else "",))}


def orb_for(omen, item):
    """The currency an omen belongs to, the plain one that fits this item best."""
    able = [n for n, a in ACTIONS.items() if omen in a["omens"]]
    return min(able, key=lambda n: (len(rules.faults([n], item, [], ())) if item else 0, n.startswith(("Greater ", "Perfect ", "Gnawed ", "Ancient "))), default=None)


def currency(uses, desk):
    """The card for one currency with its omens. An omen by itself brings its own currency."""
    orbs, omens, on = [n for n in uses if n not in OMENS], [n for n in uses if n in OMENS], f" on {desk}" if desk else ""
    if len(orbs) > 1:
        return message("One currency at a time.")
    orb = orbs[0] if orbs else orb_for(omens[0], desk and desk.item)
    rule, name = orb and rule_for(orb), orb or omens[0]
    known = rule and (rule["does"]["op"] not in ("essence", "perfect_essence") or orb in (*exact_names(), ESSENCE, PERFECT))
    gone = OMENS[name]["why"] if not orb else rule["never"][0] if known and rule["status"] != "confirmed" else None
    if gone or not known:
        return reply("currency", {"title": name + on, "uses": [name], "rejected": [], "possible": False if gone else None, "advised": False, "why_not": [gone] if gone else [], "loss": {"text": "", "lines": []}, "cost": cost([name]), "warn": [], "lines": [gone or UNKNOWN]})
    return reply("currency", currency_card(desk, orb, omens), links=[*([TAKING] if rule["does"]["op"] in ("remove", "swap") else []), market_link(desk.item)] if desk else [])


# ---------------------------------------------------------------- the card for adding a line
def steps_to(desk, want):
    """(single steps that can bring this line without removing one, why an essence that gives it can't be used here)."""
    out, blocked, side, found = [], [], want["side"], desk.found
    plain_ = [n for n, a in ACTIONS.items() if a["does"]["op"] in ("add", "upgrade_add")] if any(m["group"] == "normal" and m["weight"] > 0 and m["level"] <= desk.ilvl and meets(m, want) for m in desk.mods) else []      # else no orb can ever bring it
    omens = [[n, o] for n in plain_ for o in ACTIONS[n]["omens"] if craft.ranked(ACTIONS[n]["does"]["op"], [o])]
    gifts = {m["name"]: m for m in desk.mods if m["group"] == "essence" and meets(m, want)}
    for uses, gift in [([n], None) for n in plain_] + [(u, None) for u in omens] + [([n], m) for n, m in gifts.items()]:
        why, does = rules.faults(uses, desk.item, found, siblings(desk, gift)), rule_for(uses[0])["does"]
        if gift and picks(desk, gift):
            why = why or ["It can give one of several modifiers, and how it picks is not stated."]
        if why:
            blocked += [f"{uses[0]}: not possible because {because(why[0])}."] if gift else []
            continue
        if not spare(found, capacity(does.get("becomes", desk.rarity), desk.kind))[side] or rules.chosen(uses[1:], "add") not in (None, side):
            continue
        low = high = no_odds = None
        try:
            low, high = chance_of(desk, uses, want, gift)
        except NoOdds as reason:
            no_odds = {ODDS["placeholder"]: "PoE2DB has no weight for something that can roll here."}.get(str(reason), str(reason))
        if high != 0:
            out.append({"title": f"Use {' with '.join(('an ' if n[0] in 'AEIOU' else 'a ') + n for n in uses)}", "uses": uses, "chance": low, "chance_high": high if low is not None and high > low + 1e-9 else None, "sure": low is not None and low > 1 - 1e-9, "no_odds": no_odds,
                        "each": cost(uses), "gives": label(gift) if gift else None, "fills": rules.chosen(uses[1:], "count") or 1, "warn": rules.warnings(uses)})
    return out, blocked


def choose(steps):
    """The one to show: cheapest for its chance. A certain one counts half, because a miss also costs a spot. Without prices the plainest."""
    priced = [r for r in steps if r["chance"] and r["each"]["exalted"] is not None]
    if priced:
        return min(priced, key=lambda r: (r["each"]["exalted"] * (1 if r["sure"] else 2 / r["chance"]), len(r["uses"])))
    return min(steps, key=lambda r: (not r["sure"], not r["chance"], r["each"]["exalted"] is None, len(r["uses"]), r["uses"][0].startswith(("Greater ", "Perfect ")), -(r["chance"] or 0)))


def never(desk, want):
    """(reason, sentence) when no step that only adds can bring it, else None."""
    side, tiers, old = want["side"], want["tiers"], next((m for m in desk.found if clash(want, [m])), None)
    if stuck := rules.stuck(desk.item):
        return "blocked", stuck
    if desk.doubt:
        return "doubt", f"{desk.doubt} {'' if desk.rarity == 'UNIQUE' else AGAIN}".strip()
    if old:
        return ("locked", f'The locked line "{label(old)}" is of the same type, and an item holds only one of a type.') if old["fractured"] else ("group", f'It can\'t sit together with "{label(old)}". Both belong to one modifier family, and an item holds only one of a family.')
    if not desk.item.get("item_level"):
        return "doubt", f"The copy doesn't show the item level, and that decides what can roll. {AGAIN}"
    if tiers and not want["best"] and not any(meets(m, want) and m["level"] <= desk.ilvl for m in desk.mods if m["group"] in ("essence", "perfect_essence")):
        return "item_level", f"It needs item level {tiers[-1]['item_level']}, and this item is {desk.ilvl}. No orb changes that."
    if not desk.room("RARE")[side]:
        return "full", f"Not by adding: all {side} spots are full."
    return None


def adding(desk, mod):
    """The single steps that can add this line: what, chance and price of one try. Nothing here can take a line."""
    want = want_of(desk, mod)
    links = [market_link(desk.item, want["goal_lines"])]                  # what a finished item with this line costs
    card = {"title": f"{want['name']} on {desk}", "wants": [want], "possible": True, "decision": "add", "reason": None, "best": None, "routes": [], "chance": None, "cost": None, "loss": {"text": rules.KEEPS["add"], "lines": []}, "not_possible": [],
            "room": None if desk.doubt else desk.room(), "room_rare": None if desk.doubt else desk.room("RARE"), "notes": [ESTIMATE], "source": "estimate"}
    wear, have = "You can't wear it yet. " + desk.wear if desk.wear else "", next((m for m in desk.found if clash(want, [m]) and shapes_of(m) == tuple(want["shapes"])), None)
    if have and not desk.doubt:
        at = next((r["tier"] for r in want["tiers"] if r["item_level"] == have["level"]), None)
        return reply("add", card | {"decision": "done", "lines": compose(wear, f'It has "{label(have)}"{f", tier {at} of " + str(len(want["tiers"])) if at else ""}. Adding can\'t raise a line that is there.', (spots(desk),))}, [orb_action("What a Divine Orb does", ["Divine Orb"], desk.where)], links)
    if back := never(desk, want):
        return reply("add", card | {"possible": None if back[0] == "doubt" else False, "decision": "look" if back[0] == "doubt" else "not possible", "reason": back[0], "lines": compose(wear, back[1], "" if back[0] == "doubt" else CHECK)}, links=links)
    steps, blocked = steps_to(desk, want)
    card |= {"routes": steps, "not_possible": blocked}
    if not steps:
        source = {"desecrated": "Only the Well of Souls gives it.", "perfect_essence": "Only an Essence or Alloy that removes a line gives it."}.get(want["group"], "There is no single step that only adds and can give it now.")
        return reply("add", card | {"possible": False, "decision": "not possible", "reason": "no way", "lines": compose(wear, source, *blocked[:1], CHECK)}, links=links)
    best = choose(steps)
    sure = next((r for r in steps if r["sure"]), None) if not best["sure"] else None
    chance = f"It always gives {best['gives']}." if best["sure"] else f"The odds for {want['goal']} are not known. {best['no_odds']}" if best["chance"] is None else f"The chance is {percent(best['chance'])}{' to ' + percent(best['chance_high']) if best['chance_high'] else ''} per try for {want['goal']}."
    miss = "" if best["sure"] else f" A miss fills {'two free spots' if best['fills'] == 2 else 'a free spot'}."
    if len(best["uses"]) > 1 and best["uses"][0].startswith(("Greater", "Perfect")):
        card["notes"].append(next(r["text"] for r in BOOK["rules"] if r["id"] == "omens_on_better_orbs"))
    return reply("add", card | {"decision": "add" if best["chance"] else "odds unknown", "best": best, "chance": best["chance"], "cost": best["each"],
                                "lines": compose(f"Counted for {desk} of item level {desk.ilvl}, not for an item of yours." if desk.new else "", wear, best["title"] + ".", chance, f"One try: {best['each']['text']}.", "Nothing is removed." + miss, CHECK,
                                                 (f"{sure['uses'][0]} always gives {sure['gives']}, {sure['each']['text']}." if sure else "",), *((x,) for x in best["warn"] if "undone" in x))}, links=links)


def elsewhere(desk, wanted):
    """The card for a modifier that this item type can't have, although another one can."""
    pages = {p: m for p, mods in library().items() for m in groups_of(mods).values() if ident(m) == wanted}
    if not pages:
        return message("That line isn't in the list for this item.")
    name = name_of(next(iter(pages.values())))
    return reply("add", {"title": f"{name} on {desk}", "wants": [], "possible": False, "decision": "not possible", "reason": "class", "best": None, "routes": [], "loss": {"text": "", "lines": []}, "elsewhere": shelf(pages),
                         "lines": [f"{name} can't roll on {here(desk)}, at any item level. It can roll on: {', '.join(shelf(pages)[:6])}."]}, links=[market_link(desk.item)])


# ---------------------------------------------------------------- choosing instead of typing
GROUPS = ("offence", "defence", "resistance", "utility")


def group_of(mod):
    low = " ".join(shape(t)[0] for t in mod["lines"])
    if re.search(r"resistance", low) and not re.search(r"penetrat|minion", low):
        return "resistance"
    if re.search(r"movement speed|spirit|rarity|mana|attribute|to (?:strength|dexterity|intelligence)|flask|charm|light radius|requirement|gold|dodge roll", low) and not re.search(r"evasion rating|armour|energy shield|leech", low):
        return "utility"
    if re.search(r"maximum life|life regeneration|recoup|armour|evasion|energy shield|block|thorns|stun threshold|deflect|on you|reduction|\bward\b", low) and not re.search(r"\bbreak|minion|totem|companion|damage with|spell damage|attack damage", low):
        return "defence"
    return "offence"


def options(item, tagged=(), mods=None, market=None):
    """Everything that can be asked about this item without typing. Entries of `add` and the `choices` of each line are actions for ask()."""
    prices(market)
    if problem := "Paste an item first." if item is None else broken(item, tagged):
        return NOTHING | {"note": problem}
    try:
        return everything(Desk(item, tagged, mods))
    except Unknown as problem:
        return NOTHING | {"note": str(problem)}


NOTHING = {"note": "", "lines": [], "add": {g: [] for g in GROUPS}, "not_possible": [], "room": None, "room_rare": None, "wear": None, "look": None}


def everything(desk):
    item, found, stuck = desk.item, desk.found, rules.stuck(desk.item)
    can = lambda locked: [] if locked else [orb_action("Take it off", ["Orb of Annulment"], desk.where), orb_action("Raise its numbers", ["Divine Orb"], desk.where)]
    out = NOTHING | {"add": {g: [] for g in GROUPS}, "not_possible": [], "wear": desk.wear, "look": rules.LOOK if rules.maybe_full(item) else None}
    if desk.doubt or stuck:
        return out | {"note": stuck or f"{desk.doubt} {'' if desk.rarity == 'UNIQUE' else AGAIN}".strip(), "lines": [{"line": t["text"], "locked": bool(t.get("fractured")), "choices": can(t.get("fractured"))} for t in item["lines"]]}
    rare, lines = desk.room("RARE"), []
    for m in found:
        rows = want_of(desk, m)["tiers"]
        lines.append({"line": label(m), "name": name_of(m), "side": m["side"], "tier": next((r["tier"] for r in rows if r["item_level"] == m["level"]), None), "tiers": len(rows), "group": group_of(m), "locked": m["fractured"], "choices": can(m["fractured"])})
    out |= {"room": desk.room(), "room_rare": rare, "lines": lines, "note": "" if item.get("item_level") else f"The copy doesn't show an item level, and that decides what can roll. {AGAIN}"}
    for m, e in zip(desk.groups, ways_of(desk.groups, desk.where)):
        want, old, back = want_of(desk, m), next((f for f in found if clash(m, [f])), None), None
        if old and shapes_of(old) == shapes_of(m) and old["side"] == m["side"]:
            continue                                # it is on the item, so it is under `lines`
        back = never(desk, want)
        e |= {"tiers": len(want["tiers"]), "best": want["best"] or want["goal"], "only": {"normal": None, "desecrated": "Well of Souls"}.get(m["group"], "Essence or Alloy")}
        if back and back[0] in ("group", "locked", "item_level"):
            out["not_possible"].append(e | {"why": back[1]})
            continue
        e["advised"] = not back and bool(steps_to(desk, want)[0])
        out["add"][group_of(m)].append(e | {"note": "" if e["advised"] else back[1] if back else "There is no single step that only adds and can give it now."})
    for rows in out["add"].values():
        rows.sort(key=lambda e: (not e["advised"], next((i for i, p in enumerate(USEFUL) if p in e["text"].lower()), 99), e["text"]))
    return out


# ---------------------------------------------------------------- which names stand in his words
RARITIES = {"NORMAL": "white", "MAGIC": "blue", "RARE": "rare"}
USEFUL = ("maximum life", "movement speed", "fire resistance", "cold resistance", "lightning resistance", "chaos resistance", "spirit", "level of all projectile", "physical damage", "elemental damage with attacks", "attack speed", "critical hit chance", "critical damage bonus", "additional projectile")
# Real names without a rule here. Their card says so.
OTHERS = ["Orb of Chance", "Mirror of Kalandra", "Hinekora's Lock", "Architect's Orb", "Core Destabiliser", "The Runefather's Alloy", *(f"{g}Essence of {x}" for g in ("", "Lesser ", "Greater ", "Perfect ") for x in ("Alacrity", "Command", "Sorcery"))]
SLANG = [(rf"\b(?P<grade>greater |perfect )?(?:{words})(?![\w'])", name) for words, name in (
    (r"annulments?|annul(?:s|ling)?|remov(?:e|ing)|delet(?:e|ing)|get(?:ting)? rid of|tak(?:e|ing) (?:\w+ )?off|bin", "Orb of Annulment"), (r"exalt(?:s|ed|ing)?|ex|slam(?:s|ming|med)?", "Exalted Orb"), (r"regals?|(?:make|turn)\b[\w' ]* (?:yellow|rare)", "Regal Orb"),
    (r"aug(?:s|mentations?)?", "Orb of Augmentation"), (r"transmut(?:es?|ing|ations?)|(?:make|turn)\b[\w' ]* (?:blue|magic)", "Orb of Transmutation"), (r"divin(?:es?|ing)|divs?", "Divine Orb"), (r"alch(?:s|emy|ing)?", "Orb of Alchemy"), (r"vaal(?:s|ing)?|corrupting", "Vaal Orb"),
    (r"fractur(?:es?|ing)", "Fracturing Orb"), (r"artificer'?s?|sockets?(?!-)|holes?", "Artificer's Orb"), (r"whetstones?", "Blacksmith's Whetstone"), (r"scraps?", "Armourer's Scrap"), (r"chance orbs?", "Orb of Chance"), (r"architects?", "Architect's Orb"),
    (r"perfect essences?(?! of)|corrupted essences?(?! of)|alloys?", PERFECT), (r"whittl(?:e|ing)", "Omen of Whittling"), (r"extract(?:s|ing|ion)?", "Orb of Extraction"), (r"socket-bound runes?", "Socket-bound rune"), (r"runes?", "Rune"), (r"bones?|desecrat(?:e|ing)|hidden|unrevealed", "bone"), (r"catalysts?", "Catalyst"), (r"quality", "quality"))]
SLANG = [(p.replace(")(?![\\w'])", r")(?: orbs?)?(?![\w'])"), n) for p, n in SLANG]
SELLING = r"\b(?:buy|buying|sell|selling|trade|market|price|prices)\b"
WORTH = r"\b(?:worth|cost|costs|cheap|cheaper)\b"
HELP = r"\b(?:what|which) (?:\w+ )?(?:can|could|should|do) i\b|\b(?:better|improve|upgrade|add|start|help|lost)\b"
PATTERNS = [a["match"] for a in ACTIONS.values() if "match" in a and a["does"]["op"] not in ("essence", "perfect_essence")]
VAGUE = SOFT | {"level", "maximum", "reduced", "additional", "enemy", "orb", "orbs", "all", "item", "skills", "total", "gain", "damage taken"}


def whole(words, desk):
    """Joins 'armour and evasion' when the item type has one modifier of that name, so it isn't read as two wishes."""
    lines = " ".join(shape(t)[0] for m in desk.mods for t in m["lines"])
    for phrase in ("armour and evasion", "armour and energy shield", "evasion and energy shield", "attack and cast speed"):
        if phrase in lines:
            words = words.replace(phrase, phrase.replace(" and ", " "))
    return words


def wishes(core, desk):
    """The separate wishes in one sentence, each with its own noun: 'fire and cold res' is two resistances."""
    if re.search(r"\b(?:three|3|triple|tri)\s+(?:(?:different|elemental|good|maximum)\s+)?resistance\b", plain(core)):
        return [f"{e} resistance" for e in ELEMENTS]
    parts = [p for p in re.split(r",|&|\band\b|\bplus\b|(?<=\w)\s+\+\s*(?=[a-z])|\bthen\b", whole(plain_plus(core), desk)) if content(p)]
    lone = lambda p: all(t in (*ELEMENTS, "chaos", "physical", "attack", "cast") for t in content(p))
    nouns = lambda p: [t for t in content(p) if t in ("resistance", "damage", "speed")]
    out = []
    for i, p in enumerate(parts):
        if lone(p) and len(parts) > 1:
            other = next((nouns(q) for q in [*parts[i + 1:], *reversed(parts[:i])] if nouns(q)), [])
            p = f"{p} {' '.join(other)}"
        out.append(re.sub(r"\s+", " ", p).strip())
    return out


def plain_plus(words):
    """plain(), but a plus between two words stays visible."""
    return re.sub(r"\s+", " ", plain(re.sub(r"(?<=[a-z])\s*\+\s*(?=[a-z])", " and ", words)))


@lru_cache(maxsize=None)
def exact_names():
    """Every currency by its full name, longest first."""
    return sorted({*(n for n, a in ACTIONS.items() if "match" not in a), *OMENS, *(m["name"] for mods in library().values() for m in mods if m["group"] in ("essence", "perfect_essence"))}, key=len, reverse=True)


@lru_cache(maxsize=None)
def name_words():
    """Words of currency names. They are never taken for a typing slip."""
    return {w for n in (*exact_names(), *OTHERS) for w in letters(n.lower())} | {w for p in PATTERNS for w in letters(p.replace("\\", "").lower())} | {"quality", "socket-bound", "infuser", "health"}


@lru_cache(maxsize=None)
def anywhere():
    """Each different modifier of every item type once."""
    return list(groups_of([m for mods in library().values() for m in mods]).values())


def titled(text):
    text = " ".join(x if x in ("of", "the") else "-".join(p[:1].upper() + p[1:] for p in x.split("-")) for x in text.split())
    return text[:1].upper() + text[1:]


def fitting(name, kind):
    """The tool or bone for this kind of item, when he only says "quality" or "a bone"."""
    if name == "bone":
        return next((n for n, a in ACTIONS.items() if n.startswith("Preserved") and a["does"]["op"] == "desecrate" and kind in a["needs"]["kinds"]), "Preserved Rib")
    if name == "quality":
        return {"Bow": "Blacksmith's Whetstone", "Jewel": "Refined Catalyst"}.get(kind, "Armourer's Scrap" if kind in ACTIONS["Armourer's Scrap"]["needs"]["kinds"] else "Catalyst")
    return name


def names_in(low, kind):
    """([(rank, topic)], his words with a mark in place of each name). A topic is the names of one currency or omen, "market" or "options"."""
    hits = []

    def take(pattern, topic, rank):
        nonlocal low
        while m := re.search(pattern, low):
            graded = (m.groupdict().get("grade") or "").title() + topic if isinstance(topic, str) else topic
            low = f"{low[:m.start()]} zq{chr(97 + len(hits) // 26)}{chr(97 + len(hits) % 26)} {low[m.end():]}"
            hits.append((rank, graded if graded in ACTIONS else topic))
    for name in sorted((*exact_names(), *OTHERS, "Vaal Infuser", "Refined Catalyst"), key=len, reverse=True):
        if name.lower() in low:
            take(rf"\b{re.escape(name.lower())}(?![\w'])", name, 0)
    words = re.findall(r"[a-z'-]+", low)            # runes, catalysts and infusers are named by a pattern in the rule table
    for size_ in (4, 3, 2):
        for text in (" ".join(words[at:at + size_]) for at in range(len(words) - size_ + 1)):
            if any(re.search(p, titled(text)) for p in PATTERNS):
                take(rf"\b{re.escape(text)}(?![\w'])", titled(text), 0)
    if (pair := re.search(r"\b(sinistral|dextral) (\w+)", low)) and "omen" not in low:      # "dextral annulment" can only be an omen
        low += "omen "
    for word in ("omen", "essence"):                # "sinistral exaltation omen", "essence of body"
        if re.search(rf"\b{word}s?\b", low):
            own = {n: set(letters(n.lower())) - {word, "of", "the"} for n in exact_names() if f"{word} of" in n.lower()}
            near = [n for n in own if own[n] <= set(words)] or [n for n in own if own[n] & set(words) - {"greater", "perfect", "lesser"}] or ([n for n in own if OMENS[n]["status"] == "confirmed"] if word == "omen" else [])
            for n in sorted(near, key=lambda n: (-len(own[n] & set(words)), len(n)))[:MOST] or ([PERFECT, ESSENCE] if re.search("perfect|corrupted", low) else [ESSENCE, PERFECT]):
                hits.append((1, n))
            low = re.sub(rf"\b{word}s?\b", " ", low)
    for pattern, name in SLANG:
        take(pattern, fitting(name, kind), 1)
    if re.search(r"\bchaos\b(?! (?:res|rez|dam|dmg))", low):      # it is also a resistance, so the word stays
        hits.append((1, "Chaos Orb"))
    take(SELLING, "market", 1)
    take(WORTH, "market", 3)
    take(HELP, "options", 3)
    return hits, low


def modifiers_in(low, desk, far):
    """What his words name, in their order: (rank, modifier, is it on this item type), or (mark, True) where names_in() took a name out. `far` also looks at other item types."""
    out, raw = [], low
    for part in wishes(low, desk):
        tokens = [t for t in letters(part) if t not in COMMAND]
        while tokens:
            if tokens[0].startswith("zq"):
                out.append((tokens.pop(0), True))
                continue
            for n in range(min(5, len(tokens)), 0, -1):
                said_ = tokens[:n]
                if set(said_) <= VAGUE or any(t.startswith("zq") or stranger(t) for t in said_):
                    continue
                text = " ".join(said_)
                found, here_ = find(text, desk.groups), True
                if not found and far:
                    found = [m for m in find(text, desk.groups, loose=True) if concepts(" ".join(shapes_of(m))) - concepts(text) <= {"pair", "choice"}]      # "strength" may only come in a pair
                    found, here_ = (found, True) if found else (find(text, anywhere()), False)
                if found:
                    out += [((0 if name_of(m).lower() in raw else 1) + (not here_), m, here_) for m in found]
                    del tokens[:n]
                    break
            else:
                tokens.pop(0)
    return out


def bases_in(low, item):
    """The empty bases his words are about, when he names another kind of item than the one in the box."""
    hidden = low.replace("energy shield", "energy_shield").replace("body armour", "chest")
    m = re.search(rf"\b(?P<before>(?:[\w/]+ ){{0,4}})(?P<kind>{'|'.join(sorted(KINDS, key=len, reverse=True))})s?\b(?! skills?| damage| attacks?)", hidden)
    kind = m and KINDS[m["kind"]]
    if not kind and item or kind and item and kind == item["kind"]:
        return None, []
    before = m["before"].replace("_", " ") if m else ""
    rarity = "RARE" if re.search(r"\b(?:rare|yellow)\b", before) else "MAGIC" if re.search(r"\b(?:magic|blue)\b", before) else "NORMAL"
    subs = {"Shield": list(SHIELDS)}.get(kind, list(craft.SUB) if kind in craft.ARMOUR else [None])
    subs = [s for s in subs if s and re.search(rf"(?<![/\w]){s.lower()} $", before)] or (["Evasion"] if m and m["kind"] == "buckler" else subs)
    rows = [(kind, s) for s in subs] if kind else [("Ring", None), ("Amulet", None), ("Belt", None), *((k, "Evasion") for k in ("Boots", "Gloves", "Helmet", "Body Armour")), ("Bow", None)]
    jewel = kind == "Jewel" and (m["kind"].title() if m["kind"].title() in JEWELS else "Ruby")
    return kind, [{"kind": k, "sub": s, "item_level": 82, "rarity": rarity, "name": jewel or None} for k, s in rows]


def suggestions(text, item, tagged, mods):
    """At most eight names that stand in his words, best first: exact names, then slang, then near spellings."""
    raw = " " + re.sub(r"\s+", " ", text[:200].lower().replace("\u2019", "'").replace("`", "'")).strip() + " "
    kind, new = bases_in(raw, item)
    where, on = {"item": checksum(item, tagged)}, ""
    if item and not new:
        try:
            desks = [Desk(item, tagged, mods)]
        except Unknown:                             # a jewel without a list still has currencies
            desks = []
    else:
        desks = [Desk(base(**b), new=b) for b in new]
    if kind and new:
        where, on = desks[0].where, f" on {desks[0]}"
    rows, seen = [], set()

    def put(rank, at, order, action):
        key = json.dumps({k: v for k, v in action.items() if k != "text"}, sort_keys=True)
        if key not in seen:
            seen.add(key)
            rows.append(((rank, at, order), action))
    for slip, low in enumerate(dict.fromkeys((raw, tidy(raw)))):
        hits, marked = names_in(low, kind or item and item["kind"])
        places = {}
        for at, desk in enumerate(desks or [None]):
            found = modifiers_in(marked, desk, far=at == 0 and (bool(item) or bool(kind))) if desk else []
            for order, entry in enumerate(found):
                if len(entry) == 2:
                    places.setdefault(entry[0], order)
                else:
                    rank, mod, fits = entry
                    row = ways_of([m for *_, m, h in (e for e in found if len(e) == 3) if h == fits] if fits else [mod], desk.where)
                    action = next(r for r in row if r["id"] == ident(mod))
                    put(rank + 2 * slip, at, order, action | {"text": action["text"] + (f" on {desk}" if desk.new else "") + ("" if fits else f" (can't roll on {here(desk)})")})
        order_of = lambda i: places.get(f"zq{chr(97 + i // 26)}{chr(97 + i % 26)}", i - 50)
        orbs = [n for _, n in hits if n in ACTIONS]
        for i, (rank, topic) in enumerate(hits):
            if topic == "market":
                put(rank + 2 * slip, 0, order_of(i), market_action(where, desks[0].item if kind and new else item))
            elif topic == "options":
                put(rank + 2 * slip, 0, order_of(i), options_action(where))
            else:
                omens = [n for _, n in hits if n in OMENS and topic in ACTIONS and n in ACTIONS[topic]["omens"]]
                if omens:
                    put(rank + 2 * slip, 0, order_of(i) - .5, orb_action(" with ".join([topic, *dict.fromkeys(omens)]) + on, [topic, *dict.fromkeys(omens)], where))
                put(rank + 2 * slip, 0, order_of(i), orb_action(topic + on, [topic], where))
    rows = [action for _, action in sorted(rows, key=lambda r: r[0])][:MOST]
    lines = ["Only the first 200 characters were read."] if len(text) > 200 else []
    if not rows:
        lines, rows = [*lines, "I found no name in that."] if text.strip() else lines, [options_action(where), market_action(where, item)]
    return reply("suggestions", {"title": ONLY_NAMES, "lines": lines}, rows)


# ---------------------------------------------------------------- the way in
def broken(item, tagged=()):
    """What is wrong with the item the app handed over, or None."""
    number = lambda x, low=0: x is None or isinstance(x, (int, float)) and low <= x < 1e6
    texts = lambda x: isinstance(x, (list, tuple)) and all(isinstance(t, str) for t in x)
    counts = lambda x: x is None or isinstance(x, dict) and all(isinstance(k, str) and number(v) for k, v in x.items())
    if item is None:
        return None
    if not isinstance(item, dict) or not isinstance(item.get("lines"), (list, tuple)) or not isinstance(item.get("kind"), str) or item.get("rarity") not in ("NORMAL", "MAGIC", "RARE", "UNIQUE"):
        return f"There is no item I can read. {AGAIN}"
    fine = number(item.get("item_level"), 1) and all(number(item.get(k)) for k in ("sockets", "quality", "required_level", "character_level", "bloodmarks")) and all(isinstance(item.get(k), (str, type(None))) for k in ("sub", "name", "base", "slot", "text")) and texts(item.get("runes") or ())
    fine = fine and counts(item.get("needs")) and counts(item.get("has")) and all(isinstance(t, dict) and isinstance(t.get("text"), str) and t["text"].strip() for t in item["lines"])
    fine = fine and isinstance(tagged or (), (list, tuple)) and all(isinstance(t, dict) and t.get("side") in SIDES and isinstance(t.get("name"), str) and texts(t.get("texts")) and texts(t.get("marks")) for t in tagged or ())
    return None if fine else f"Part of this item is missing or damaged. {AGAIN}"


def ask(text, item=None, tagged=(), mods=None, market=None):
    """Typed words return suggestions, never a card. An action from `choices` or options(), handed back unchanged, opens its card. Prices are Exalted Orbs."""
    prices(market)
    if problem := broken(item, tagged):
        return message(problem)
    try:
        return opened(text, item, tagged, mods) if isinstance(text, dict) else suggestions(text if isinstance(text, str) else "", item, tagged, mods)
    except Unknown as why:
        return message(str(why))


def opened(click, item, tagged, mods):
    new = click.get("base")
    if new is not None:                             # the question was about an empty base, not about his item
        if not isinstance(new, dict) or set(new) != {"kind", "sub", "item_level", "rarity", "name"} or not new["item_level"] or broken(item := base(**new)):
            return message("I can't open this one. Search again.")
        tagged, mods = (), None
    elif click.get("item", "") != checksum(item, tagged):
        return message(OTHER_ITEM)
    action, uses = click.get("action"), click.get("uses")
    if action == "market":
        return reply("market", {"title": "Look at finished items first", "lines": ["The market search shows what items with the lines you want cost now. I don't guess prices of rare items."]}, links=[market_link(item)])
    if item is None and action in ("add", "options"):
        return message("Paste an item first.")
    desk = Desk(item, tagged, mods, new) if item else None
    if action == "options":
        seen = everything(desk)
        return reply("options", {"title": f"What you can do with {desk}", "lines": compose(seen["note"], "" if desk.doubt or rules.stuck(item) else spots(desk))}, [e for rows in seen["add"].values() for e in rows if e["advised"]], [market_link(item)]) | {"options": seen}
    if action == "add" and isinstance(click.get("id"), str):
        mod = next((m for m in desk.groups if ident(m) == click["id"]), None)
        got = adding(desk, mod) if mod else elsewhere(desk, click["id"])
    elif action == "currency" and isinstance(uses, (list, tuple)) and uses and all(isinstance(n, str) and 0 < len(n) < 80 for n in uses):
        got = currency(list(dict.fromkeys(uses)), desk)
    else:
        return message("I can't open this one. Search again.")
    card, now = got["card"], _market.get()
    names = card.get("uses") or (card.get("best") or {}).get("uses", ())
    return got | {"card": card | {"prices": now["stamp"], "notes": [*card.get("notes", ()), *(f"{n}: {why}" for n, why in now["thin"].items() if n in names)]}}
