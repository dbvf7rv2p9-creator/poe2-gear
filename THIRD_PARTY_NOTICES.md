# Third-party notices

The code of PoE2 Gear is under the MIT licence in `LICENSE`. That licence does not cover the material of others that this page names.

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.

## Path of Exile 2

Path of Exile 2, its names, texts, numbers, item and monster data, icons and art belong to Grinding Gear Games.
Grinding Gear Games gave this project no licence for them, and this page gives none.

These files hold names, short texts and numbers of the game, so that the app can give advice:
`app/pob/craft_rules.json`, `app/pob/enemies_data.json`, `app/pob/farming.json`, `app/pob/lookout.json`, `app/pob/sources.json`,
and the tables inside `app/pob/gems.py`, `app/pob/gearplan.py` and `app/pob/recipes.py`.
They are not under the MIT licence. Do not use them to earn money.

This repository and the download hold no game art.

## Path of Building for Path of Exile 2

https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2

- `app/pob/simplegraphic_def.lua` is an unchanged copy of `src/_SimpleGraphic.def.lua` of version 0.27.0.
- The part `engine` of `app/pob/enemies_data.json` was made from the data files of version 0.27.0.
- `app/pob/host.lua` is our own code. It starts Path of Building the way its `src/HeadlessWrapper.lua` does.

Path of Building itself is not in this repository and not in the download.
The app asks you once, then downloads the official release from the page above to your PC.
That download brings its own `LICENSE.md`, which also names the libraries inside it.

    Copyright (c) 2016 David Gowor

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.

## PoE2DB

https://poe2db.tw/

- Much of `app/pob/sources.json`, the part `site` of `app/pob/enemies_data.json` and many entries of `app/pob/craft_rules.json`
  and `app/pob/farming.json` were put together from PoE2DB pages read on 21 December 2026. The files name the pages, some of them once for a whole group.
- The app can ask PoE2DB for crafting odds, one page per item type, normally once a week, from your PC. It asks sooner after a failure or a new league.
  This is switched off (`"poe2db": false` in `app/config.json`), because we have not asked PoE2DB yet. No PoE2DB page is in this repository.

PoE2DB says: "Wikis Content is available under CC BY-NC-SA 3.0 unless otherwise noted."
Where that licence covers something in the files above, it covers it here too:
name PoE2DB, do not use it commercially, and share changes under the same licence.
https://creativecommons.org/licenses/by-nc-sa/3.0/

## Path of Exile 2 Wiki

https://www.poe2wiki.net/

Some entries of `app/pob/sources.json`, `app/pob/lookout.json` and `app/pob/farming.json` use facts from the wiki. Each names its page.
The wiki's text is under the Creative Commons Attribution-NonCommercial-ShareAlike 3.0 Unported licence, as far as the wiki can license it.
https://creativecommons.org/licenses/by-nc-sa/3.0/

## poe.ninja

https://poe.ninja/

Prices come from poe.ninja's economy data. The app never asks poe.ninja itself.
`feed/` collects the lists in one place, as poe.ninja asks apps to do (https://poe.ninja/docs/api), and the app reads them from there.
No price lists are in this repository. A few sentences of advice name a price with its date.

## Guides and their authors

The advice follows guides and videos by other people, retold in our own words. No guide text, build file or video picture is included.
The files name the source of the advice with a link and a date.
The build advice for a Lightning Arrow Deadeye follows Fubgun's written guide and his videos. He did not take part in this project:
https://mobalytics.gg/poe-2/builds/lightning-arrow-farmer-fubgun
The farming advice names what single players said they earned. Those are their own statements, not promises.

## Python (only in the download, not in the repository)

The folder `runtime` of the download is the unchanged "embeddable" Python for Windows from https://www.python.org/.
Its licence is in `runtime/LICENSE.txt`. The licences of the libraries inside it are there and in `PYTHON_NOTICES.txt`.
