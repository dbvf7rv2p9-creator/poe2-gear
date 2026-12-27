# Price feed format, version 1

Static JSON, UTF-8, made by `build_feed.py` from poe.ninja's documented Path of Exile 2 economy lists.
The app is given one **feed address**: the folder that holds `index.json`, for example `https://OWNER.github.io/REPO/`.
All times are whole Unix seconds (UTC), like `checked` in the app's `cache` table.

## index.json

```json
{
  "format": 1,
  "made": 1798160400,
  "source": "poe.ninja economy data",
  "source_url": "https://poe.ninja/docs/api",
  "notice": "This product isn't affiliated with or endorsed by Grinding Gear Games in any way.",
  "leagues_checked": 1798160400,
  "leagues": [
    {
      "id": "Example League",
      "name": "Example League",
      "files": {
        "Currency": {
          "path": "example-league/Currency-0123456789abcdef.json",
          "checked": 1798160402,
          "size": 41234,
          "sha256": "0123456789abcdef... (64 lower case hex digits)"
        }
      }
    },
    {"id": "Other League", "name": "Other League", "files": {}}
  ]
}
```

- `leagues` is in poe.ninja's order, the current challenge league first. `id` and `name` are what `economy.named()` and `rates.chosen()` expect.
- `files` has **either all 23 types or none**. `{}` means: this league exists, but the feed has no prices for it.
- `checked` is when poe.ninja last confirmed this list (a new answer or "not changed"). Lists differ: one that could not be renewed keeps its old file and its **old** time. Use this for the age shown to the player, never `made` and never the download time.
- `size` and `sha256` are of the exact bytes of the file, without any transfer compression.
- `path` is relative to the feed address and always matches `^[a-z0-9-]+/[A-Za-z]+-[0-9a-f]{16}\.json$`. Refuse anything else. Take the path from the index, never build it: the hex part is the start of the SHA-256.

The 23 types are the keys of `CATEGORIES` in `app/pob/rates.py`:
`Currency Runes Essences SoulCores Abyss Ritual Expedition Delirium Breach Verisium Forgemarks Fragments Idols UncutGems LineageSupportGems`
and `UniqueWeapons UniqueArmours UniqueAccessories UniqueFlasks UniqueCharms UniqueJewels UniqueSanctumRelics UniqueTablets`.

## One file per league and type

The same shape as poe.ninja's overview answer, with only the fields the app reads. The bytes can go straight into `cache.payload`;
`saved()`, `rows_of()`, `quotes()` and `priced()` work on them unchanged.

```json
{
  "core": {
    "primary": "divine",
    "rates": {"exalted": 412.5, "chaos": 31.2},
    "items": [{"id": "divine", "name": "Divine Orb"}, {"id": "exalted", "name": "Exalted Orb"}]
  },
  "items": [{"id": "alch", "name": "Orb of Alchemy"}],
  "lines": [
    {"id": "alch", "primaryValue": 0.0005, "volumePrimaryValue": 12.5,
     "sparkline": {"totalChange": -3.1, "data": [0, 1.2, null, -1, -2, -3, -3.1]}}
  ]
}
```

Lines of the `Unique…` types look like this:

```json
{"id": 17, "name": "Example Helm", "baseType": "Example Base", "variant": "Two sockets", "corrupted": false,
 "primaryValue": 1.5, "listingCount": 42, "sparkLine": {"totalChange": 4, "data": [0, 1, 2, 3, 3, 4, 4]}}
```

- `primaryValue` and `volumePrimaryValue` are in the unit `core.primary`; `rates[x]` is how many x one primary unit is worth.
- Always there: `core.primary`, `core.rates`, `core.items`, `items`, `lines` (lists may be empty). In a line every field is optional; a field that poe.ninja leaves out or sends as null is left out.
- The trend keeps poe.ninja's spelling: `sparkline` in exchange lists, `sparkLine` in unique lists.
- Not passed on: icons, modifiers, flavour text, trade details.

## How to read it

1. Get `index.json`, at most once an hour (without any stored list, a player's "Try again" may ask after one minute), with `If-None-Match`. Refuse a `format` you do not know and keep the saved prices.
2. For the player's league (`id` or `name`), get only the files whose `sha256` differs from the saved one. For the others only `checked` changes.
3. Check size and SHA-256 before saving. On a mismatch, a 404 or a broken download keep the old list and its old time, and try again at the next round.

A file never changes under its name. The files of the previous index stay for one more round, so a cached index still finds its files.
New optional fields may come without a new version; ignore keys you do not know. A changed or removed field raises `format`.
