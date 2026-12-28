# Contributing

Thank you for helping. You do not need to write code.

## Report a mistake or share an idea

Look through the open issues first, then use one of the two forms. Issues are public. Never post account data, and use a made-up build where you can. A Path of Building code shows your character.

Security problems go through [SECURITY.md](SECURITY.md), not through issues.

## Change something

1. For anything bigger than a small fix, open an idea first. This saves you work if it does not fit.
2. Read [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).
3. Keep one topic per pull request. Add a test when behaviour changes.
4. Run the checks and fill in the pull request form.
5. Add a line to [CHANGELOG.md](CHANGELOG.md) if players will notice the change.

## Rules of the project

- The app never signs in, never sends input to the game and never changes the files of the installed game.
- It never reads Path of Building's `Settings.xml`.
- It never asks poe.ninja for prices from a player's PC. Prices come from the feed.
- Its server listens on `127.0.0.1` only and checks its key, `Host` and `Origin`.
- No game art, game files, new Path of Building files (one small, credited one is there), stored web pages or builds of other people go into this repository.
- No personal data in code, tests, logs or pictures. Tests use made-up builds and folders.
- Text for players is short and plain. If a number is not known, say so. Do not guess.
- If you change advice, name your source and its date.
- Comments say why, not what. No divider lines, and one or two lines at the top of a file. How a module is used belongs in [docs/MODULES.md](docs/MODULES.md).

Send only work that you may share. By sending a pull request you agree that your work is published under the [MIT licence](LICENSE).

Please follow the [code of conduct](CODE_OF_CONDUCT.md).

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
