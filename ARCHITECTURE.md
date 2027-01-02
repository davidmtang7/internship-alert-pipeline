# intern-alerts: Architecture

A personal internship alert pipeline. Once a day it collects new internship listings from public feeds, removes duplicates, checks each one against a resume and eligibility, and emails a digest of only the listings worth applying to.

Single user. Batch job. No web UI.

---

## 1. Requirements and scope

### Functional requirements
1. **Pull** listings from:
   - Simplify `listings.json` (v1)
   - USAJOBS Search API (v2)
   - Greenhouse, Lever and Ashby public job board feeds for companies in `companies.yaml` (v2)
2. **Normalize** every listing into one schema (`Listing`).
3. **Deduplicate** within and across sources.
4. **Never alert twice** on the same listing; state persists between runs.
5. **Filter (rules, free)** by title keywords, excluded terms, upcoming terms, company blocklist and region, all from `profile.yaml`.
6. **Score (AI)** each rule-passing listing that has a readable description: eligibility, fit 1–10, matched skills, red flags, one-line reason.
7. **Route** by region and score (see section 5).
8. **Email** one daily digest, only when there is something new.

### Locked decisions
| Decision | Value |
|---|---|
| Home regions | **Arizona + remote**: include every eligible match |
| Everywhere else (including California) | Include only if eligible **and** fit ≥ 8 |
| Schedule | Once daily on a Mac: at login, or from 9 AM |
| Terms | All upcoming terms (Summer 2027, Fall 2027, Spring 2028, ...); terms already underway are skipped |
| AI scoring | Included from v1 (Anthropic API, Claude Haiku) |
| Output | Email only: company, role, location, term, fit, eligibility note, red flags, link to posting/application |
| Resume | `resume/resume.md` in the repo; edit + push, next run uses it |

### Candidate facts (used by rules and AI)
Sample values; the real ones live in `config/profile.yaml`.
- Graduation: **May 2029**
- Credits completed: **56** (junior standing now)
- Credits by Summer 2027: **60** (still junior standing)
- **US citizen**, no sponsorship needed

### Non-functional requirements
- **Scale:** ~19k Simplify entries per pull; roughly 20–80 new rule-passing listings per day; a few dozen company feeds.
- **Latency:** within one day of a listing appearing in a source.
- **Cost:** $0 infrastructure; AI capped per run plus a monthly limit in the Anthropic console.
- **Reliability:** one source failing must not stop the others. A duplicate alert is preferable to a missed one.
- **Security:** secrets only in the gitignored `.env` and GitHub Secrets; private repo.

### Out of scope
- LinkedIn, Handshake, Indeed (terms forbid scraping; use their built-in alerts alongside this)
- Web UI, multiple users, auto-applying
- JavaScript-only posting pages (Workday, Paycom): no headless browser

---

## 2. Architecture and tech stack

### Shape
One Python package, run as a daily batch job on a Mac by launchd. Each step is its own module behind a small function interface, so any step can later move to its own job or service without rewriting the others.

**Why not services/queues/servers:** one user and ~100 candidate listings a day. Extra deployables add failure points with no benefit.

### Diagram
```
       launchd on a Mac (at login; hourly from 9 AM until one succeeds)
                              |
                              v
+------------------------- pipeline.py --------------------------+
|                                                                |
|  1. PULL (each source isolated; one failure != total failure)  |
|     |- simplify.py  -- listings.json (GitHub raw)              |
|     |- usajobs.py   -- USAJOBS Search API (key)                |
|     '- ats.py       -- Greenhouse / Lever / Ashby JSON         |
|                         (companies.yaml)                       |
|                              |                                 |
|  2. NORMALIZE  --> Listing (pydantic)                          |
|  3. DEDUPE     --> vs. listings table + 60-day fingerprint     |
|  4. FILTER     --> profile.yaml rules; tag region AZ|REMOTE|OTHER
|  5. ENRICH     --> description from feed, or fetch page        |
|  6. SCORE      --> Claude Haiku + resume.md                    |
|                    {eligible, fit, matched_skills, red_flags}  |
|  7. ROUTE      --> include | unverified | drop                 |
|  8. EMAIL      --> Gmail SMTP digest                           |
|  9. SAVE       --> mark emailed in SQLite                      |
+----------------------------------------------------------------+
                              |
                 commit state/seen.db back to the repo
```

### Stack and trade-offs
| Part | Choice | Why / alternatives |
|---|---|---|
| Language | Python 3.12 | Known language; best libraries for HTTP, parsing, Anthropic SDK |
| Scheduler | launchd on a Mac | Workday refuses GitHub's servers far more often: in a January 2027 test, GitHub read none of its pages. Cost: nothing runs while the Mac is off. GitHub Actions stays as a manual backup |
| HTTP | httpx with retries/timeouts | Cleaner timeout and retry handling than requests |
| Model | pydantic `Listing` | Bad source data fails loudly at the boundary |
| State | SQLite committed back to repo | Durable, free, queryable. JSON file has no queries/indexes; Supabase/DynamoDB adds a service for one table; Actions cache can be evicted. Upgrade: swap connection string to Postgres |
| Descriptions | Feed text first, else trafilatura on the page | Greenhouse/Lever/Ashby/USAJOBS include descriptions; Simplify only has URLs. JS-only pages fail and are routed accordingly |
| AI | Claude Haiku (`claude-haiku-5-5`), strict JSON | Cheap, fast, enough for eligibility classification. Scored once per listing, cached |
| Email | Gmail SMTP + app password, HTML digest | Free. Resend/SendGrid only if Gmail spam-filters it |
| Config | `profile.yaml`, `companies.yaml`, `resume.md` | Change behavior without touching code |
| Tests | pytest + saved feed fixtures | Normalizers, rules, routing, AI parser tested offline |

### Keys and accounts
- **Anthropic API key**: only paid part; per-run cap + monthly console limit.
- **USAJOBS API key**: free registration.
- **Gmail app password**: separate sender Gmail with 2-step verification.
- Simplify, Greenhouse, Lever, Ashby: public, no keys.

---

## 3. Data model and interfaces

### Listing
```python
class Listing(BaseModel):
    id: str                 # "{source}:{source_id}"
    source: Literal["simplify", "usajobs", "greenhouse", "lever", "ashby"]
    source_id: str
    company: str
    title: str
    locations: list[str]
    region: Literal["AZ", "REMOTE", "OTHER"] | None = None
    terms: list[str]        # [] if source doesn't say
    url: str                # https only
    date_posted: datetime | None
    description: str | None = None
    fingerprint: str        # sha1(norm(company) + "|" + norm(title))
```

**Fingerprint excludes location** because sources format locations differently ("Phoenix, AZ" vs "Phoenix, Arizona, United States"). Trade-off: one company's two same-titled roles in different cities merge into one alert. Normalization: lowercase, strip punctuation, strip term phrases ("Summer 2027") and "Intern –" prefixes, collapse whitespace.

### SQLite schema (`state/seen.db`)
```sql
CREATE TABLE listings (
  id            TEXT PRIMARY KEY,
  source        TEXT NOT NULL,
  company       TEXT NOT NULL,
  title         TEXT NOT NULL,
  locations     TEXT NOT NULL,     -- JSON array
  region        TEXT,
  terms         TEXT,              -- JSON array
  url           TEXT NOT NULL,
  date_posted   TEXT,
  fingerprint   TEXT NOT NULL,
  first_seen    TEXT NOT NULL,     -- UTC ISO, set once
  stage         TEXT NOT NULL      -- filtered_out | pending_score | no_description | scored | emailed | recheck | rescored
);
CREATE INDEX idx_listings_fp    ON listings(fingerprint);
CREATE INDEX idx_listings_stage ON listings(stage);

CREATE TABLE scores (
  listing_id     TEXT PRIMARY KEY REFERENCES listings(id),
  eligible       INTEGER NOT NULL,
  eligibility_note TEXT NOT NULL,
  fit            INTEGER NOT NULL,  -- 1–10
  matched_skills TEXT NOT NULL,     -- JSON array
  red_flags      TEXT NOT NULL,     -- JSON array
  reason         TEXT NOT NULL,
  model          TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  resume_hash    TEXT NOT NULL,     -- sha256 of resume.md at scoring time
  scored_at      TEXT NOT NULL
);

CREATE TABLE runs (
  run_id        TEXT PRIMARY KEY,
  started_at    TEXT NOT NULL,
  finished_at   TEXT,
  source_counts TEXT,               -- JSON {"simplify": 18851, ...}
  new_count     INTEGER,
  scored_count  INTEGER,
  emailed_count INTEGER,
  errors        TEXT                -- JSON array of {source, message}
);
```

- **All listings are stored, including rejects**, so they are never re-scored (saves AI cost) and you can query why something never reached you.
- **New** = ID not in `listings` and fingerprint not seen in the last 60 days.
- **resume_hash** records which resume version scored a listing; `rescore --since 7d` re-scores recent listings after a big resume change. Old listings are not re-scored automatically.

### `config/profile.yaml`
```yaml
candidate:
  grad_date: 2029-05
  current_credits: 56
  current_class_standing: junior
  credits_by_summer_2027: 60
  class_standing_summer_2027: junior
  us_citizen: true
  sponsorship_needed: false
regions:
  home: [AZ, REMOTE]
  az_keywords: [", AZ", "Arizona", "Phoenix", "Tempe", "Chandler", "Scottsdale", "Mesa",
                "Gilbert", "Glendale", "Goodyear", "Peoria", "Tucson", "Flagstaff"]
  remote_keywords: ["Remote"]
terms:
  exclude_started: true
titles:
  include: ["data", "software", "developer", "analytics", "analyst", "machine learning",
            "ml", "ai", "python", "sql", "it intern", "technology"]
  exclude: ["hardware", "electrical", "mechanical", "phd", "master", "mba", "quant",
            "marketing", "sales", "accounting"]
  other_region_include: ["data engineer", "data engineering", "software engineer",
                         "software developer", "data science", "data scientist", "machine learning",
                         "analytics engineer"]
companies:
  blocklist: ["Example Staffing", "Sample Defense"]
scoring:
  other_region_min_fit: 8
  max_llm_calls_per_run: 80
  description_max_chars: 6000
```

### `config/companies.yaml`
```yaml
- name: Example Co
  ats: greenhouse      # greenhouse | lever | ashby
  board: exampleco     # board token / slug from the careers URL
```

### `resume/resume.md`
Plain-text resume sent with each AI prompt. No phone number or address.

### Internal interfaces
```python
class Source(Protocol):
    name: str
    def fetch(self) -> list[dict]: ...
    def normalize(self, raw: dict) -> Listing: ...

def dedupe(listings: list[Listing], db) -> list[Listing]
def apply_rules(listing: Listing, profile) -> tuple[bool, str]
def enrich(listing: Listing) -> Listing
def score(listing: Listing, resume: str, profile) -> Score
def route(listing: Listing, score: Score | None, profile) -> Literal["include", "unverified", "drop"]
def send_digest(items) -> None
```

### CLI
```
python -m internalert run                  # full daily run
python -m internalert run --dry-run        # print digest; no email, no state writes
python -m internalert run --source simplify
python -m internalert rescore --since 7d
python -m internalert stats
```

### AI contract
**Input:** system prompt with rules + `resume.md` + candidate facts + listing (title, company, location, terms, description truncated to 6,000 chars). Posting text is wrapped and labeled as untrusted data.

**Output (strict JSON, validated by pydantic):**
```json
{
  "eligible": true,
  "eligibility_note": "No grad window or class standing stated.",
  "fit": 8,
  "matched_skills": ["Python", "SQL", "data pipelines"],
  "red_flags": ["Onsite only"],
  "reason": "Data quality and ingestion work matches lab and hackathon experience."
}
```

**Rules in the prompt:**
- Ineligible if the posting requires a graduation window that excludes May 2029, a class standing above junior (as of Summer 2027), more than 60 credits, or graduate enrollment.
- Junior standing (now or as of Summer 2027) and 60+ credit requirements are **eligible**.
- Class standing is never used to guess a graduation window: "juniors" with no stated graduation date is eligible, while "juniors graduating in 2028" is not.
- US citizenship requirements are **not** a red flag.
- Security clearance requirements **are** red flags.
- Judge fit on required skills more than preferred ones.

---

## 4. Routing

| Region | Description readable? | AI result | Outcome |
|---|---|---|---|
| AZ / REMOTE | yes | eligible | **include** |
| AZ / REMOTE | yes | ineligible | drop |
| AZ / REMOTE | no (or AI failed twice) | — | **unverified** (title match only) |
| OTHER (incl. CA) | yes | eligible and fit ≥ 8 | **include** (strong fits elsewhere) |
| OTHER (incl. CA) | yes | otherwise | drop |
| OTHER (incl. CA) | no | — | drop |

Non-home listings must also match `titles.other_region_include` at the rules step, before any AI call.

### Digest format
Subject: `Internship matches: N new (A AZ/remote, B strong elsewhere, C unverified)`

1. **Arizona and remote**: company, role, location, term, fit, eligibility note, red flags, link
2. **Strong fits elsewhere (fit ≥ 8)**
3. **Unverified, AZ/remote**: page couldn't be read; title match only
4. **Footer**: per-source counts, errors, warnings; weekly line of high-fit rejections to spot-check

---

## 5. Failure modes, security and validation

### Failure modes
| Failure | Handling |
|---|---|
| Source down / timeout | Isolated try/except per source; error recorded in `runs.errors` and shown in digest footer. Listings persist for weeks, so tomorrow catches up |
| Source format change | Pydantic validation; >20% bad rows → skip source and report; single bad rows skipped |
| Source count drops >50% vs last run | Warning in digest |
| Flood of new listings | `max_llm_calls_per_run`; rest stay `pending_score`, scored in later runs, best title matches first |
| AI invalid JSON / API error | One retry; then unverified (home regions) or `pending_score` (others) |
| Home page refused or AI failed | Link emailed once as unverified, then `recheck` each run. Once scored, the result is emailed, even if ineligible |
| AI misjudges eligibility | Eligibility note shown on every item; weekly high-fit-rejection line for spot-checks |
| JS-only page | No description → routing table above |
| Daily run fails | Logged, then retried hourly until 9 PM. Listings are marked emailed only after a successful send |
| Mac offline | The script waits for a network. Listings that can't be reached stay `pending_score`, and a run with no source read doesn't count as today's |
| Workday rate limit | 3-second pause between its pages. A 429 skips that company until the next run; 10 in a row skip all of Workday. The queue order is shuffled each run so the same companies can't block it |
| Email sent, state save fails | Order is send → mark emailed → commit. Worst case is a duplicate, never a miss |
| Overlapping runs | `lockf` in `run_daily.sh`; `concurrency: daily` group in the workflow |

### Dedupe edge cases
- Repost with new ID: caught by 60-day fingerprint.
- Two same-titled roles at one company: merged (accepted).
- Closed then reopened, same ID: no new alert (optional later: alert on reactivation).

### Security
| Risk | Control |
|---|---|
| Secret leaks | `.env` (gitignored, readable only by the owner) and GitHub Secrets; never log config |
| Personal data | Private repo; no phone/address in `resume.md` |
| Gmail compromise | Separate sender account, 2-step verification, revocable app password |
| Prompt injection in postings | Posting text labeled as data; strict JSON output validated (fit 1–10, eligible bool); AI has no tools, so worst case is one bad score |
| Malicious content in digest | All fields HTML-escaped |
| Workflow permissions | `permissions: contents: write` only; dependencies pinned |
| Runaway AI cost | Per-run cap + monthly limit in Anthropic console |

### Validation
- Source boundary: strict pydantic types, `https://` URLs, non-empty company/title.
- Config: `profile.yaml` and `companies.yaml` validated at startup, before network calls.
- Dates: stored UTC ISO; digest shows Phoenix time.
- AI output: pydantic model; invalid → retry → fallback path.
- CI: pytest on every push.

### Bottleneck
Fetching Simplify posting pages for descriptions (~20–80/day): 8 concurrent requests, 10 s timeout each. Under a minute.

---

## 6. Repository layout

```
intern-alerts/                      (private repo)
├── .github/workflows/
│   ├── daily.yml                   # manual backup run, commits state
│   └── ci.yml                      # pytest + ruff on push
├── config/
│   ├── profile.yaml
│   └── companies.yaml
├── resume/
│   └── resume.md
├── src/internalert/
│   ├── __main__.py                 # CLI
│   ├── config.py                   # pydantic config models
│   ├── models.py                   # Listing, Score, RunReport
│   ├── normalize.py                # text norm, fingerprint, region tagging
│   ├── sources/
│   │   ├── base.py
│   │   ├── simplify.py
│   │   ├── usajobs.py
│   │   └── ats.py                  # greenhouse / lever / ashby
│   ├── db.py
│   ├── dedupe.py
│   ├── rules.py
│   ├── enrich.py
│   ├── scoring.py
│   ├── route.py
│   ├── digest.py
│   ├── mailer.py
│   └── pipeline.py
├── scripts/
│   ├── install_mac.sh              # sets up the launchd job
│   └── run_daily.sh                # one daily run, commits state
├── state/
│   └── seen.db
├── tests/
│   ├── fixtures/
│   ├── test_normalize.py
│   ├── test_rules.py
│   ├── test_route.py
│   ├── test_scoring_parse.py
│   └── test_dedupe.py
├── .env.example                    # ANTHROPIC_API_KEY, USAJOBS_KEY, USAJOBS_EMAIL,
│                                   # GMAIL_USER, GMAIL_APP_PASSWORD, DIGEST_TO
├── .gitignore
├── pyproject.toml                  # Python 3.12, pinned deps
├── ARCHITECTURE.md
└── README.md
```

---

## 7. Build plan

Each step has a Definition of Done (DoD).

| Step | Work | DoD | Time |
|---|---|---|---|
| 0. Setup | Private repo, venv, pinned deps; sender Gmail + app password; USAJOBS key; Anthropic key + monthly limit | `python -m internalert --help` runs | 30 min |
| 1. Models, config, DB | `models.py`, `config.py`, `db.py` | Configs validate; a bad key fails clearly; `seen.db` created | 1 hr |
| 2. Simplify + rules | `sources/simplify.py`, `normalize.py`, `rules.py`, `dedupe.py`, tests on a saved slice | `run --dry-run --source simplify` prints passing listings; second run prints nothing new | 1–1.5 hr |
| 3. Enrich + AI | `enrich.py`, `scoring.py` (versioned prompt, JSON, retry, cap, resume_hash), `route.py`, tests | Dry run shows fit/eligibility/section; a "2028 graduates only" posting comes back ineligible | 1.5 hr |
| 4. Email | `digest.py`, `mailer.py` | Real digest arrives from a local run | 45 min |
| 5. Actions | `daily.yml`, `ci.yml`, repo secrets | Manual run emails and commits state; next run sends no duplicates | 45 min |
| **v1 done** | | | **~6–7 hr** |
| 6. USAJOBS | `sources/usajobs.py` (student/intern paths) | Federal internships appear and dedupe with Simplify | 1 hr |
| 7. Company feeds | `sources/ats.py` + 20–40 companies | An added company appears in next dry run | 1.5 hr |
| 8. Monitoring + extras | Count-drop warnings, weekly high-fit rejections, `stats`, `rescore` | Footer shows warnings; commands work | 1 hr |

**Priority:** build v1 (steps 0–5). Add steps 6–8 only if v1's digests are useful but missing roles.
