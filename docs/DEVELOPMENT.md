# Development

## Folders

| Folder | What is in it |
| --- | --- |
| `app/` | The program: a small Python server and one page, `app/pob/app.html` |
| `feed/` | Makes the price file that the app reads |
| `tests/` | Tests of the server, builds, downloads, the feed reader and the texts |
| `.github/` | Forms and checks |

What the larger modules do and how to call them is in [MODULES.md](MODULES.md).

## What you need

Windows 10 or 11, 64 bit, Python 3.12 and Git.

## Windows quickstart

1. Open a terminal in the clone. To keep dev data separate, set `LOCALAPPDATA` in that terminal to an empty folder you own, outside the clone. Use a throwaway Windows user to try build imports without seeing your usual Documents folder.
2. Run `py -3.12 -B app/pob/app.py --no-window`. The server writes its `port` and `key` to `%LOCALAPPDATA%\PoE2 Gear\state\app\app.json`.
3. To view the first-start page, open `http://127.0.0.1:PORT/?k=KEY` locally using those values. Don't share the URL. With no engine, the download button is shown. Leave it alone for an offline smoke test; calculations need the separate Path of Building download. Close the page when done, or press Ctrl+C in the launch terminal.

For a quick offline text check, run `py -3.12 -B -m unittest discover -s tests -p test_texts.py` from the clone.

## From page to engine

`app/pob/app.html` maps page requests in `ASK` and `DO`. `app/pob/app.py` routes them through `ACTIONS` to the topic handlers. For example, choosing a build goes through `live.py`, which keeps a local snapshot. `stage.py` prepares and measures builds for advice. Engine calls go through `pob_engine.py` into `host.lua`, which runs Path of Building without a window. The engine itself is not committed.

## Checks

Run these in the main folder. GitHub runs them too, without `--all`, and a secret scan.

```
py -3.12 .github/scripts/check_repository.py --all
py -3.12 -m unittest discover -s tests -v
py -3.12 -m unittest discover -s feed -v
```

Tests are files named `test*.py` for Python's own `unittest`. They must not use the network, real builds or the real `%LOCALAPPDATA%` and Documents folders. They run without Path of Building, so the calculated advice is not tested on GitHub.

## Release

`app/tools/build_release.py` makes the zip and its SHA-256 file in `dist/`. Keep the zip of every version, so that players can go back.

`--all` also looks at new files that are not in Git yet. Files in `.gitignore` are left out.

## Packaged browser check (manual, before a Windows release)

Build the ZIP with `py -3.12 app/tools/build_release.py`, then use the archive path it prints:

```text
py -3.12 -B tests/browser/check.py dist/PoE2-Gear-VERSION-windows.zip D:/PoB-portable
```

Use the unpacked **official PoE2** Path of Building folder containing `manifest.xml`. Close the game first; the check copies the engine and may take a few minutes. It launches the ZIP's Python and app entry point headlessly, blocks external connections and uses disposable browser and Windows folders. It runs Chrome, Edge and Firefox only when found, reporting absent browsers as **NOT TESTED**, and exits 1 on a failed check (or if none run). No driver download, Node or pip packages. The ordinary unit suite does not run this check.

The check pastes a synthetic fixture, exercises controls revealed on its 13 routes, reads but never opens official trade links, verifies visible feedback for bad input and flask/charm details, and checks reload/restart. Controls are activated through the DOM; this is not a test of the launcher's default-browser handoff, live trade/prices, every quiz answer and possible build, pointer hit testing, touch/zoom layouts or in-game advice. `--browser` and `--gear-only` are for focused local debugging, not a substitute for the release run.

### Forbidden files

The first command refuses pictures, sound, video, fonts, programs, archives, databases, logs, new Path of Building files, builds outside `tests/`, user folders, email addresses and some words. The words are stored only as checksums, so they are not published here. It is a helper, not a proof: look at your changes yourself, too.

You can check for your own words, such as your name or your characters. Put one on each line of a text file **outside** this folder:

```
py -3.12 .github/scripts/check_repository.py --all --words C:/private/words.txt
```

If a picture was checked and may be published, add its exact path to `ALLOWED` in the script, in the same pull request.

The script looks at the files as they are now, not at older commits. If a forbidden file was ever pushed, deleting it is not enough. Tell a maintainer.

### Secret scan

GitHub runs [Gitleaks](https://github.com/gitleaks/gitleaks) over all commits. The workflow downloads one fixed version and compares it with a fixed SHA-256. Dependabot does not update this version. To change it, take the version and the checksum of `gitleaks_VERSION_windows_x64.zip` from the Gitleaks release page and change both in `.github/workflows/checks.yml`.

## Workflow rules

- Actions are pinned to a full commit SHA, with the version behind it.
- Workflows get `contents: read` and no secrets.
- No `pull_request_target`.

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
