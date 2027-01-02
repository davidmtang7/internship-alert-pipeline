# Internship Alert Pipeline

A daily batch pipeline that finds internships worth applying to. It pulls thousands of open
listings, removes duplicates and poor matches with free rules, scores the rest against a resume
with Claude, and emails a short digest of the ones that fit.

This is the public version of a pipeline that runs from a private repo. The resume, profile and
blocklist here are sample data.

## How it works

```
pull -> normalize -> dedupe + rules -> skip tracked jobs -> read page -> AI score -> route -> email -> save
```

On its first full dry run (December 28, 2026) it went from **5,728 open listings** to **1,042** that
passed the rules, then scored the first **80**, the per-run limit. The rest stay queued.

It runs once a day on a Mac with launchd. It started on GitHub Actions, but Workday refused GitHub's servers
far more often: in a January 2027
test, all 5 companies GitHub tried refused, while the Mac read over 100 postings that day.

## Design choices

- **Send first, then mark as sent.** A crash in between repeats an alert instead of losing one.
- **Rejected listings can't hide good ones.** A listing the rules reject doesn't block a same-titled
  one in another city.
- **Polite fetching.** One request at a time per site, and a site that answers 429 is left alone for
  the rest of the run. Workday hosts thousands of companies on one domain, so a refusal there only skips
  that company, until 10 in a row refuse.
- **One bad site can't block the queue.** The order is shuffled each run. In a fixed order, companies that
  kept refusing collected at the front and stopped every run before it reached the others.
- **Important listings get a second look.** A home-region listing whose page is refused is emailed right
  away as unverified, rechecked daily, and followed up once with the result.
- **Being offline isn't an answer.** If no connection is made, listings stay queued and the run is retried.
- **Metadata before scraping.** Pages are read through `JobPosting` metadata first, which works on
  many JavaScript sites without a browser.
- **AI output is untrusted.** Replies must match a strict schema, get one retry, and have a per-run
  cap. Posting text is marked as data so it can't give the model instructions.
- **Skips jobs already applied to.** It reads a Google Sheet and matches hand-written shorthand to real
  titles ("Jr. SDE" is "Junior Software Engineer"). Only an exact role match is skipped. A different role
  at the same company still gets through, with a note.
- **Dry runs can't change anything.** They work on a throwaway copy of the database.

The full design, including failure modes and trade-offs, is in [ARCHITECTURE.md](ARCHITECTURE.md).
USAJOBS, company job boards, `stats` and `rescore` (steps 6-8) are not built yet.

**Stack:** Python 3.12, SQLite, httpx, pydantic, trafilatura, Anthropic API, launchd, GitHub Actions, pytest

## Try it

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest -q
python -m internalert run --dry-run
```

The dry run needs no keys: it uses the live feed, sends nothing, and lists what would go to the AI.
It takes a minute or two. With `ANTHROPIC_API_KEY` set, it makes paid AI calls.

## Run it for yourself

1. Use a **private** copy, because the job commits its history of matches to `state/seen.db`. Remove
   `state/` from `.gitignore` there.
2. Edit `config/profile.yaml` and `resume/resume.md`.
3. Put `ANTHROPIC_API_KEY`, `GMAIL_USER`, `GMAIL_APP_PASSWORD` and `DIGEST_TO` in a local `.env` (see
   `.env.example`).
4. Optional: set `TRACKER_SHEET_URL` to a Google Sheet with `Company` and `Role` columns (and `Status` and
   `Link` if you have them), shared as "anyone with the link can view".
5. Push your copy, then run `scripts/install_mac.sh` on a Mac. It starts a run at login, then hourly from
   9 AM until one succeeds, using its own copy of `main`. `scripts/install_mac.sh --uninstall` stops it.

`.github/workflows/daily.yml` is a manual backup. It needs the same settings as repository secrets.
