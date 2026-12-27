# Development

## Folders

| Folder | What is in it |
| --- | --- |
| `app/` | The program: a small Python server and one page, `app/pob/app.html` |
| `feed/` | Makes the price file that the app reads |
| `tests/` | Tests of the server, builds, downloads, the feed reader and the texts |
| `.github/` | Forms and checks |

`app/pob/app.py` takes requests from the page and passes each one to the module for that topic. `app/pob/host.lua` runs Path of Building without a window. Path of Building itself is never committed.

## What you need

Windows 10 or 11, 64 bit, Python 3.12 and Git.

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
