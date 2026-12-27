# PoE2 Gear

PoE2 Gear is a companion app for Path of Exile 2 that runs on your own Windows PC.
It reads a build from Path of Building and shows what to fix first, what to look for and what you can craft.
You choose a saved build or paste a code, and you never sign in anywhere.

**Status: early test version.** Expect mistakes. Please [report them](../../issues/new/choose).

**Written by AI.** AI models wrote this app, its tests and its texts, and AI models reviewed them. As far as we know, no human programmer has read the code yet. If you can program, a look at it is very welcome: start with [CONTRIBUTING.md](CONTRIBUTING.md).

*This product isn't affiliated with or endorsed by Grinding Gear Games in any way.*

> **Pictures will go here.** They are missing on purpose. We are still checking which game art may be shown in them.
<!-- PICTURES: add only files that are listed in ALLOWED in .github/scripts/check_repository.py -->

## Get the app

You need Windows 10 or 11, 64 bit.

1. Open the [releases page](../../releases) and download the zip file listed under "Assets" of the newest version. "Source code" is not the app. If the page is empty, there is no download yet.
2. Right-click the zip, choose "Extract All" and pick a folder. Do not start the app from inside the zip.
3. Open the new folder and double-click **Start PoE2 Gear.cmd**.
4. On the first start, the app asks once if it may download Path of Building from its official GitHub page. The app needs it for all calculations. The download was about 500 MB in December 2026. Keep about 3 GB free for it.

Windows may warn you about a file from the internet. Continue only if you downloaded it from the releases page of this project. `Read me.txt` in the zip says how to check the file. If Windows or your virus scanner blocks the app, do not switch them off. Tell us instead.

## Bring in your build

The copy that the app downloads only calculates in the background. To import your character you need the normal [Path of Building for Path of Exile 2](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/releases). It is free, and many players already have it.

**A saved build**

1. In Path of Building for Path of Exile 2, open **Import/Export** and import your character.
2. Press **Save** and give the build a name.
3. In PoE2 Gear, pick the build from the list, then choose your league.

When your gear changes, import the character again in Path of Building and save. The app takes the new version by itself.

**A pasted code**

1. In Path of Building, open **Import/Export**, then **Generate** and **Copy**.
2. Paste the code into PoE2 Gear and press **Use this code**.
3. Choose your league.

A pasted code does not update by itself. Paste a new one when your gear changes.

## What is in it

- **Home:** the next steps for your character, in order, and your resistances.
- **Gear, Skills, Passive tree:** what you have now and what could be better.
- **Craft:** five cheap recipes, step by step, and what each currency does. Crafting odds, and advice on what to add to your own item, are not in this version.
- **Market:** searches for the official trade site, which open in your browser. You can switch lines off and add your own. It also takes a look at an item you paste: its lines and their tiers.
- **Prices:** not set up in this version yet. The app says so, and the rest still works.
- **Planner:** what to aim for now and later.
- **Farming, Look for:** where to go, and what to pick up.
- **Help:** questions such as "Why am I dying?", and the words of the game explained.

## Limits

- The numbers are estimates by Path of Building. They are not measured in the game.
- Some advice comes from fixed rules and guides, not from a calculation. It can be wrong, or out of date after a patch.
- The app was first made for a bow Deadeye with Lightning Arrow. Other builds get their own numbers, gear slots and searches. **Look for** has its full list only for a Deadeye or Ranger with a bow. All others see only what helps every character, and the page says so.
- Prices are what others ask or paid. They do not promise what your item will sell for.
- If Path of Building cannot read an item, the app cannot judge it.
- The app checks that the Path of Building download is the file that GitHub lists. It cannot check who made that file.
- Not tested yet: Windows 10, a PC without Chrome, and the searches on the live trade site. Check the item type there before you buy, above all for shields.
- With Path of Building 0.28.0 the app cannot suggest lines for shields and quarterstaves. The search then asks for the item type only, and under Market you can add the lines you want.
- Known mistakes are on the [issue list](../../issues).

## What it reads

- Builds in Path of Building's "Builds" folder or another folder you choose, codes and items you paste, and what you type.
- The names of running programs, to see whether the game is running. The app's own checks and downloads in the background wait until you stop playing. A download that you start with a button begins at once, and a check that already runs is finished.

It does not read Path of Building's settings file, which can hold a sign-in.

Your data stays on your PC, in `%LOCALAPPDATA%\PoE2 Gear`. While it calculates, the app keeps short-lived copies of your build there, too.

## What it sends

The app has no account and no usage tracking. It does not send your build, your items or your character's name. It asks these places for data:

| Place | What for |
| --- | --- |
| GitHub | Path of Building and its updates |
| The price source, if one is set up | Prices. The request can show your league |

Like every website, they see your internet address.

The official trade site opens only when you click a search. It then gets your league and what you search for, which can include your character's level.

## What it never does

- It never signs in and never asks for a password.
- It never sends keys or clicks to the game.
- It never changes the game's files, and it does not read your loot filter or the game's log.

## Remove it

1. Close the app and wait half a minute, until it has ended.
2. Delete the folder you unpacked.
3. Press the Windows key and R, type `%LOCALAPPDATA%`, press Enter and delete the folder `PoE2 Gear`. This deletes your saved searches and settings, too.

The app opens its window with Chrome, otherwise in your default browser. The browser keeps its own history, which may still show the app's old address. It leads nowhere once the app is closed.

Your own Path of Building and your saved builds are not touched.

## Problems and ideas

- [Report a mistake or share an idea](../../issues/new/choose). **Issues are public.** Do not post account data. A Path of Building code shows your character, so use a made-up build.
- Found a security problem? Do not open an issue. Read [SECURITY.md](SECURITY.md).

## For developers

Read [CONTRIBUTING.md](CONTRIBUTING.md) first, then [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Credits and licence

- [Path of Building for Path of Exile 2](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2), by the Path of Building Community, does the calculations. It is a separate project with its own licence. The app downloads it; only one small file of it is in this repository.
- [PoE2DB](https://poe2db.tw/) and the [Path of Exile 2 Wiki](https://www.poe2wiki.net/): many facts about items and monsters.
- [poe.ninja](https://poe.ninja/) provides the prices that `feed/` collects.
- The people who wrote the guides that the advice names as its sources.

Our own code is under the [MIT licence](LICENSE). Path of Exile 2, its names, texts, numbers and art belong to Grinding Gear Games. The MIT licence does not cover them. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) lists everything that comes from others.

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
