# intern-alerts

A private, daily internship alert pipeline. It pulls open listings, drops duplicates and anything
that fails the rules, scores the rest against a resume with Claude, and emails only the matches.
The design is in [ARCHITECTURE.md](ARCHITECTURE.md). Build steps 0–5 are done; USAJOBS, company
feeds, `stats` and `rescore` (steps 6–8) are not built yet.

## Local setup

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
cp .env.example .env   # then fill it in; .env is gitignored
```

| Setting | Needed for |
|---|---|
| `ANTHROPIC_API_KEY` | AI scoring. Without it, a dry run lists what would be scored |
| `GMAIL_USER`, `GMAIL_APP_PASSWORD` | Sending: a separate Gmail account with an app password |
| `DIGEST_TO` | The address that receives the digest |
| `USAJOBS_KEY`, `USAJOBS_EMAIL` | Nothing yet (step 6) |

## Run

```sh
python -m internalert run --dry-run   # print the digest; no email, no saved state
python -m internalert run             # score, email, and record what was sent
python -m pytest -q
```

With an API key set, a dry run still makes paid AI calls, up to `max_llm_calls_per_run`.

Two tests check eligibility against the real API and are skipped by default. To run them:
`INTERNALERT_LIVE_TESTS=1 python -m pytest -q -k live`.

## Daily schedule

`.github/workflows/daily.yml` runs at 6:13 AM Phoenix time and commits `state/seen.db`, which
remembers what was already sent. Add the first four settings above as repository secrets:

```sh
gh secret set ANTHROPIC_API_KEY   # prompts for the value; repeat for each
```

Then test it from the Actions tab. "Run workflow" does a dry run unless you untick the box. Until
the secrets exist, the scheduled run fails without sending anything.

- After a real local run, commit `state/seen.db`, or the scheduled run will repeat those alerts.
- GitHub disables schedules after 60 days without repository activity. The daily state commit
  counts as activity.

## Tuning

- `config/profile.yaml`: regions, title keywords, blocklist, score threshold and AI call cap
- `resume/resume.md`: what the AI compares each posting against

Never commit `.env` or secrets.
