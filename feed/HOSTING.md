# Hosting the price feed

poe.ninja asks apps to fetch prices through one place of their own instead of from every user's computer (https://poe.ninja/docs/api).
The example runs `build_feed.py` once an hour to write static files that GitHub Pages can serve. **Nothing of this is switched on.**
`publish-feed.yml.example` is only an example: GitHub runs nothing outside `.github/workflows/`.

## By hand

```
python feed/build_feed.py --contact https://github.com/OWNER/REPO --out FOLDER
```

- `--contact` (or the variable `FEED_CONTACT`) goes into the User-Agent, so poe.ninja can reach the project. There is no default.
- `--out` is the folder to publish. Beside it stands `FOLDER.state.json` (or `--state FILE`) with ETags and the waiting time. Keep it between runs, do not publish it. Run one round at a time per folder. Reruns make no requests during the saved cooldown, normally five minutes, even if the first connection failed.
- `--leagues N` takes the first N leagues of poe.ninja's list, 0 takes all. One league costs 23 requests, plus one for the league list.
- `--max-requests N` ends a round early (default 100). Lists that were not reached keep their old file and time.
- Exit code 0: the folder holds a whole set. 1: nothing new came, the folder is as before. 2: wrong use.

## With GitHub Pages, once an hour

How the example works: get the last set and the ETags from the Actions cache, run `build_feed.py`, save the cache, hand the folder to Pages.
Nothing is committed. A failed round ends before the hand-over, so the site keeps its last set. A pause poe.ninja asked for is saved too and holds for the next runs.

To switch it on, the owner:

1. opens **Settings, Pages** and sets the source to **GitHub Actions**. A repository has one Pages site; if it already shows something else, use a separate repository for the feed;
2. copies `feed/publish-feed.yml.example` to `.github/workflows/publish-feed.yml` on the default branch;
3. starts it once under **Actions** and opens `https://OWNER.github.io/REPO/index.json`;
4. sets the app's feed address to `https://OWNER.github.io/REPO/`.

To switch it off: **Actions, Publish price feed, Disable workflow**. The site then keeps its last files, and the app shows their real age.
To remove the files as well, unpublish the site under **Settings, Pages**.

All actions are pinned to full commit SHAs, looked up on 2026-12-24. The comment behind each one names its version.

## Limits

- **Runs are late or left out.** GitHub may delay scheduled runs under load, most of all at the start of an hour, and may drop some. The example runs at minute 23. The app must live with a gap of some hours; it shows the age of each list. [1]
- **Scheduled runs stop after 60 days without activity** in a public repository. Someone must enable the workflow again under **Actions**. The feed then only gets older, without an error on the site. In forks, scheduled runs start disabled. [1] [2]
- **Up to 10 minutes later for users.** GitHub Pages sends `max-age=600` (seen on 2026-12-24). The files of the last index stay for one more round, so a cached index still works.
- **Pages:** 1 GB per site, 100 GB traffic a month (soft limit), 10 minutes per deployment. Pages may answer 429 when asked too often. It is not for running an online business or commercial software as a service. [3]
- **Terms of GitHub Actions:** not as a content delivery network or part of a serverless application, and GitHub-hosted runners only for work that belongs to the repository's project. Here Pages serves the files and Actions only builds them, but whether an hourly data job is fine is for the owner to judge. [4]
- **The cache is not a backup.** Entries unused for 7 days are deleted. Then the next round fetches everything again. [5]
- **poe.ninja promises nothing:** the lists may change or end without notice. A changed shape is refused, the old prices stay, and the log of the run says why. If a type ends for good, take it out of `TYPES` and raise the format version, because the app expects all types.

## Size and cost

Measured on 2026-12-24 with one league: 24 requests, 1.7 MB received, a set of 23 files with 331,431 bytes plus 4,998 bytes for the index; about 78 kB in total with gzip.

- **Public repository: 0.** Standard GitHub-hosted runners are free there [6], and Pages is included in GitHub Free [3]. Do not use larger runners, they cost money there too.
- **Private repository:** the runs use up the plan's included compute amount (about 730 runs a month with two jobs each) [6], and Pages needs a paid plan. Not recommended.
- **Cache:** 10 GB per repository are included. A week of hourly entries is far below that. [5]
- **Traffic:** 100 GB a month is about 297,000 full downloads without compression or 1.28 million with gzip, if every list changed. An app that runs day and night makes about 730 rounds a month, so that is roughly 400 such users without gzip and 1,750 with it. The app should ask for gzip and only get files whose SHA-256 changed.

## Sources, read on 2026-12-24

1. https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule
2. https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows
3. https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits
4. https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features#actions
5. https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#usage-limits-and-eviction-policy
6. https://docs.github.com/en/billing/concepts/product-billing/github-actions

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
