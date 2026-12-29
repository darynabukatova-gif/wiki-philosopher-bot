# Wiki Scraper Telegram Bot

This project discovers and evaluates philosopher pages using Wikipedia and
Wikidata, stores canonical state locally, and posts summary-first philosopher
profiles to Telegram with optional structured Wikiquote quotations and reading
links.

## Features

- Wikipedia page discovery and summary retrieval
- Wikidata-backed candidate evaluation
- Structured Wikiquote quotation extraction with parser versioning
- A local canonical JSONL database
- Summary-first Telegram philosopher posting with optional quotation enrichment
- Recent-death monitoring and maintenance commands
- Verified pre-apply database backups for dangerous maintenance operations
- A pytest test suite

## Requirements

Use Python 3 and the dependencies in [requirements.txt](requirements.txt).
Development and test dependencies are listed in
[requirements-dev.txt](requirements-dev.txt).

## Installation

Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install the project:

```bash
pip install -e .
```

For development and tests, install the development dependencies as well:

```bash
pip install -e ".[dev]"
```

## Configuration

Create a local environment file:

```bash
cp .env.example .env
```

`TELEGRAM_TOKEN` and `TELEGRAM_CHAT_ID` configure normal posting.
`RECENT_DEATH_TELEGRAM_CHAT_ID` is optional for a separate notification
destination. `WIKIMEDIA_USER_AGENT_CONTACT` is optional public contact
information included in the Wikimedia User-Agent.

Do not commit `.env`.

## Running

### Publish a reviewed private preview to the channel

The manual **Publish private preview to channel** Actions workflow publishes an
already-sent private statistical report or recent-death preview. Choose the
source type and optionally provide its exact source UUID; leaving it blank
selects the latest eligible unpublished preview. Explicit confirmation is
required. The pending channel-publication bundle is pushed to the private data
repository before Telegram is contacted, and the terminal state is pushed
afterward. If delivery is unknown or a post-send checkpoint fails, do not
blindly rerun the workflow; inspect and reconcile it with
`wiki-philosopher-reconcile-channel-publication`.

The package entry point does not post by default. The legacy one-process flow
is intentionally explicit because it has no external persistence checkpoint:

```bash
python3 -m wiki_philosopher_bot --unsafe-direct-post
```

For future unattended posting, prepare and dispatch are separate commands:

```bash
wiki-philosopher-prepare-post
# Or prepare one exact currently eligible canonical philosopher:
wiki-philosopher-prepare-post --title "René Descartes"
# Persist the changed database.jsonl to the authoritative store.
wiki-philosopher-dispatch-post --attempt-id <attempt-id>
# Persist the resulting database.jsonl again.
```

The application does not perform that external checkpoint itself. GitHub
Actions runs one random post on the workflow's existing daily Dublin schedule.
For a manual run, open **Actions → Manual philosopher post → Run workflow**:
leave **Exact philosopher title** blank for normal random selection, or enter
an exact canonical title such as `René Descartes` to prepare that philosopher
only. An invalid, already-posted, ineligible, or summary-less title fails at
prepare time; missing or stale quotes are simply omitted. It never falls back
to a random post.

For real manual posting, GitHub Actions is preferred over local dispatch: it
uses and checkpoints the authoritative private database automatically. The
local prepare/dispatch commands remain useful for development, testing, and
exceptional recovery, but a real local dispatch changes only the local
database until an operator explicitly persists it to the private data
repository.

Historical death-report JSON includes additive `data_completeness`,
`yearly_statistics`, and `age_extremes` sections. Exact-age statistics use only
exact Gregorian birth and death dates; year-only potential matches are excluded
from exact death and age statistics.
The renderer accepts older reports for compatibility, deriving only the
yearly chart inputs; completeness values unavailable in those reports are shown
as unavailable rather than inferred.

To prepare a specific philosopher through Actions, first find the exact
canonical title locally (this is read-only):

```bash
wiki-philosopher-find-title zizek
```

Copy the returned canonical title, then open **Actions → Manual philosopher
post → Run workflow** and paste it into **Exact philosopher title**. The
finder accepts convenient case-insensitive and diacritic-insensitive input,
but the Actions title field and `prepare-post --title` remain exact-only. Add
`--all` to inspect non-eligible or already-posted canonical titles.

Both workflow paths check out `database.jsonl` from a separate private
authoritative data repository, run prepare, push the pending checkpoint,
dispatch the exact stored attempt once, then push the terminal checkpoint.

The workflow expects a repository variable named `DATA_REPOSITORY` with the
value `owner/private-data-repository`, plus the `DATA_REPO_TOKEN`,
`TELEGRAM_TOKEN`, and `TELEGRAM_CHAT_ID` repository secrets. The private data
repository contains only `database.jsonl`.

If a workflow fails after the pending checkpoint, do **not** simply rerun the
dispatch step or a new post run: the authoritative database may still contain
`pending`, `unknown`, or `failed` state. Inspect and reconcile the exact
attempt first.

Before a manual local prepare, synchronize the source checkout's local
database from the separate private authoritative checkout:

```bash
wiki-philosopher-sync-local-data --update-private-repo --dry-run
wiki-philosopher-sync-local-data --update-private-repo
```

The command is one-way: private data repository to local `data/database.jsonl`.
It refuses dirty, ahead, behind, or diverged private checkouts unless the
explicit fast-forward update succeeds. It also refuses to discard local-only
canonical state by default; inspect the JSON output and reconcile it, or use
`--force-replace-local` deliberately. Set `PRIVATE_DATA_REPOSITORY_FOLDER` or
pass `--private-data-repo PATH` when the private checkout is not the default
sibling directory.

### Manual recent-death monitoring

Recent-death notification deployment is currently **manual-only**. It uses the
same private authoritative data repository as philosopher posting, but it is a
separate workflow: **Actions → Manual recent-death monitor → Run workflow**.
Leave both inputs blank for the normal scan. The configured default is an
inclusive seven-calendar-year window; the workflow's optional `recent_days`
input deliberately selects the legacy fixed-day override. An exact canonical
title may also be provided for supervised investigation.

The workflow first discovers death facts and stores any new notification as a
pending exact payload, pushes that database checkpoint, then dispatches only
notification IDs created by that same workflow run. Historical or imprecise
fact updates are checkpointed without a Telegram notification. `pending`,
`failed`, and `unknown` events require explicit reconciliation; never blindly
rerun a workflow after an ambiguous failure. Daily scheduling is intentionally
not enabled until supervised production validation is complete.

### Manual historical death-report posting

Historical statistical posts are also **manual-only**: open **Actions → Manual
philosopher death report → Run workflow**. The default interval is the
`preset` mode's `1_year` choice. Other calendar-year presets are `3_years`,
`5_years`, `7_years`, `10_years`, and `calendar_year` (a complete January
through December interval). Presentation presets cover complete calendar
months, not fixed day counts: a blank `end_month` means the most recently
completed month in Europe/Dublin. For custom ranges choose `custom` and provide
both inclusive `from_month` and `to_month`; the workflow expands those months
to their first/last dates. The general death-report CLI still supports
arbitrary exact-date intervals for research and debugging. Choose
`rows_per_page` and explicitly enable `confirm_send`; without that confirmation
the workflow fails before it creates a report-post attempt. The renderer
refuses intervals that would require more than ten Telegram media items, so
longer ranges may need a narrower month interval.

Report images and the Telegram preview use readable month names for complete
month intervals (and a year alone for a complete calendar year), while the
report JSON keeps exact ISO dates. Direct arbitrary-date reports retain exact
date labels. Short reports use compact, content-sized summary and table images.

The workflow reads `database.jsonl` from the private authoritative repository,
generates a read-only report and PNG assets in runner-temporary storage, then
freezes the exact report, manifest, caption, and media in
`report-posts/<attempt-id>/` in the private repository. It pushes that pending
bundle before the single Telegram media-group dispatch. It then pushes the
terminal `sent`, `failed`, or `unknown` state. It requires `DATA_REPOSITORY`,
`DATA_REPO_TOKEN`, `TELEGRAM_TOKEN`, and the dedicated
`REPORT_TELEGRAM_CHAT_ID`; it does not use the normal-post or recent-death chat
identifier.

If the workflow ends after Telegram may have been contacted but before its
terminal checkpoint reaches the private repository, **do not rerun it**.
Inspect and reconcile the exact report-post attempt first. No schedule is
configured for this workflow.

The preview caption summarizes the interval, confirmed exact deaths, exact-age
coverage, mean and median age, and youngest/oldest exact-age records. Detailed
rows and charts remain in the attached images. Public channel publication
reuses this same frozen caption.

Report visuals adapt to the interval: short reports use monthly death counts
and an individual-age plot, while sufficiently populated multi-year reports
use yearly counts, yearly median-age trends, and an age histogram. The routine
summary and caption are interval-specific; whole-dataset completeness remains
available in the JSON report rather than the normal Telegram presentation. The
renderer still enforces the ten-media Telegram limit.

### Posting-attempt reconciliation

Posting attempts are deliberately never resent automatically after an
ambiguous outcome. Inspect an attempt before taking any action:

```bash
wiki-philosopher-reconcile-post show --attempt-id <attempt-id>
```

`pending` requires investigation; `failed` records a definite Telegram
rejection and may be deliberately closed with `authorize-retry`; `unknown`
must not be retried automatically; `sent` is terminal; and `cancelled` closes
the prior attempt so a later prepare may select a fresh one. Only use
`mark-sent` or `resolve-unknown-sent` with external delivery evidence and a
Telegram message ID. `force-cancel-unknown --confirm-unsafe` is intentionally
hazardous because it can make a duplicate possible if Telegram actually
received the original message. These commands do not send Telegram messages.

## Tests

```bash
.venv/bin/python -m pytest
```

## Maintenance commands

### Wikidata life-date provenance

Canonical `wikidata.birth_year` / `death_year` remain legacy-compatible integer
fields. Newly fetched records may additionally retain `birth_time` / `death_time`
evidence: selected raw Wikidata time, precision category, calendar model, rank,
signed year, and relevant earliest/latest/circa qualifiers. Exact ISO dates remain a
strict Gregorian day-precision field. The evidence is for safe future display
and review; absent evidence is `null`, while malformed current-rank source
claims are marked separately. It does not yet change Telegram life-date
presentation or backfill existing records.

Structured evidence can be reviewed before a narrow canonical backfill:

```bash
wiki-philosopher-refresh-wikidata-life-evidence \
  --missing-structured-evidence --dry-run
wiki-philosopher-refresh-wikidata-life-evidence \
  --missing-structured-evidence --apply
```

Apply mode changes only `wikidata.birth_time` and `wikidata.death_time`, after
one verified backup. Legacy year/date fields and presentation remain unchanged.

The installed console commands are:

- `wiki-philosopher-backup`
- `wiki-philosopher-refresh-quotes`
- `wiki-philosopher-refresh-wikidata-dates`
- `wiki-philosopher-enrich-external-links` defaults to a read-only, networked
  audit of positively evidenced Wikiquote and English Wikisource links. Apply
  only an explicitly reviewed report, for example:

  ```bash
  wiki-philosopher-enrich-external-links \
    --apply-report reports/external-links/REVIEWED.json
  ```

  Apply performs no network lookup, validates every proposal against current
  state, takes one verified pre-operation backup, and atomically writes only
  the reviewed Wikiquote/Wikisource fields.

  Project Gutenberg author-link discovery uses only the canonical Wikidata
  QID's P1938 author identifier—never a name search. Review its read-only
  audit first, then apply only that exact reviewed report. The apply performs
  no network lookup, validates the complete proposal set before taking one
  verified backup, and atomically changes only
  `external_links.project_gutenberg`:

  ```bash
  wiki-philosopher-enrich-external-links --project-gutenberg

  wiki-philosopher-enrich-external-links \
    --apply-project-gutenberg-report reports/external-links/REVIEWED.json
  ```
- `wiki-philosopher-death-report`

  Build a read-only historical report from exact dates already stored in the
  canonical database. Explicit intervals and calendar-year intervals are
  inclusive:

  ```bash
  wiki-philosopher-death-report --from 2019-09-26 --to 2026-09-26
  wiki-philosopher-death-report --last-years 7 --to 2026-09-26
  ```

  The command writes JSON under `reports/deaths/` by default; use `--json PATH`
  for an exact output path. Exact `death_date` values form the confirmed rows.
  Year-only values are reported separately as potential overlaps and are never
  converted into invented dates or ages. The command performs no network,
  backup, canonical mutation, notification, or posting operation.

- `wiki-philosopher-check-recent-deaths`

  Recent-death discovery is a durable prepare step: `--apply` can query
  Wikidata and atomically store a discovered death fact plus one exact pending
  private-notification event, but it never contacts Telegram. By default it
  uses an inclusive seven-calendar-year exact-date window (`--recent-years N`
  overrides it); `--recent-days N` remains an explicit fixed-day compatibility
  override. Known exact deaths newly covered by a widened policy are reported
  for review and never become automatic notification backlog. After the
  pending database has reached its authoritative checkpoint, dispatch one
  explicitly identified event:

  ```bash
  wiki-philosopher-dispatch-recent-death --notification-id ID \
    --confirm-pending-dispatch
  ```

  A pending state is not evidence that Telegram was never contacted; do not
  blindly retry it. Inspect or explicitly resolve it without sending Telegram:

  ```bash
  wiki-philosopher-reconcile-recent-death show --notification-id ID
  wiki-philosopher-reconcile-recent-death mark-sent --notification-id ID \
    --telegram-message-id ID --note "verified privately"
  wiki-philosopher-reconcile-recent-death cancel --notification-id ID \
    --note "dispatch did not occur"
  ```

- `wiki-philosopher-reevaluate`
- `wiki-philosopher-purge-rejected-quotes`
- `wiki-philosopher-prepare-post`
- `wiki-philosopher-dispatch-post`
- `wiki-philosopher-reconcile-post`
- `wiki-philosopher-data-quality-report` (read-only whole-dataset completeness,
  life-date, quote, link, posting, and outbox audit; writes JSON under
  `reports/data-quality/` or to `--json PATH` and never contacts the network)

The fixed six-record reviewed application is available with
`python -m wiki_philosopher_bot.cli.apply_reviewed_life_dates --data-folder PATH --expected-sha SHA --json REPORT`.
It defaults to dry-run. An eventual apply additionally requires `--apply --backup-folder PATH`.
Review the verified-now provenance first: historical review timestamps and evidence
remain explicitly unknown; current retained observations are not fresh source fetches.
Stop competing workflow/local writers before apply. The lock is process-local and
SHA checks detect changes but cannot eliminate a race between the final check and
atomic replacement. Never use a Git synchronization step as a replacement for
reviewing the actual target database hash.
- `wiki-philosopher-preview-reviewed-life-dates --data-folder PATH --reviewed-at ISO_TIMESTAMP --json PATH`
  uses the fetched private `origin/main` snapshot without updating the checkout.
  It replays synthetic rejected claims only in disposable databases and has no apply mode.
  Optional `wikidata.reviewed_life_dates` metadata pins individual canonical
  year/date fields, including explicitly reviewed nulls, with independent
  review provenance and retained Wikidata observations.
- `wiki-philosopher-triage-data-quality` (read-only, record-level triage of the
  concrete quality findings; defaults to
  `reports/data-quality/exception-triage.json`)
- `wiki-philosopher-propose-reviewed-birth-years --data-folder ../wiki-philosopher-bot-data
  --json /tmp/phase10a3-reviewed-correction-proposal.json` previews only the three
  operator-reviewed birth years, with before/after headings, summary checks and
  readiness. The report must be outside the data folder; there is no apply mode.
- Phase 10A.4 is a separate, fixed-scope operation:
  `wiki-philosopher-apply-reviewed-birth-years --apply --data-folder ../wiki-philosopher-bot-data
  --expected-sha REVIEWED_SHA --json /tmp/phase10a4-correction.json`.
  First fetch `origin` in the private repository. The command refuses a behind or
  dirty worktree (untracked `reports/` is allowed), rechecks both targets'
  readiness and posting state, creates one preserved verified backup under
  `backups/database/`, and atomically changes only Alan Montefiore's and Michael
  Tye's approved birth years. André Malet remains excluded. It neither commits nor
  pushes; review the private diff manually. Rerunning after success fails old-value
  checks without another backup.

Where supported, run `--dry-run` first and use `--apply` only after reviewing
the result. Dangerous maintenance applies create one verified pre-apply
database backup automatically.

Compatibility wrappers remain available under `scripts/`, for example:

```bash
python3 scripts/refresh_quotes.py --dry-run
```

## Data and generated files

Runtime state and generated artifacts are deliberately local and ignored by
Git:

```text
data/
backups/
reports/
analysis/
```

The canonical database is not distributed with this repository. See
[wiki-scraper-tg-bot.txt](wiki-scraper-tg-bot.txt) for detailed technical and
design documentation.

## Project structure

```text
*.py                 application and maintenance commands
tests/               pytest suite
requirements*.txt    dependency declarations
README.md            public project guide
wiki-scraper-tg-bot.txt  detailed technical documentation

data/                local canonical and legacy data (ignored)
backups/             local snapshots (ignored)
reports/             generated maintenance reports (ignored)
analysis/            generated analysis artifacts (ignored)
```

## Data sources and attribution

The program uses Wikipedia, Wikidata, and Wikiquote. Anyone redistributing
content obtained through those services should review the applicable Wikimedia
content licenses and attribution requirements.

## License

This project is licensed under the GNU General Public License v3.0.
See [LICENSE](LICENSE) for details.

### Portrait metadata preview (Phase 11B)

Run `wiki-philosopher-preview-portraits --data-folder /path/to/private-data --qid Q859 --json /tmp/portraits.json`
for at most five canonical QIDs. This reads records and queries Wikimedia metadata;
output must be outside the data folder. It does not publish or enrich records.

The shared `PortraitResolver` accepts a verified canonical QID. A sole P18 file
and sole matching Commons P180 subject, usable creator attribution and a supported
license are required for automatic selection. Missing or ambiguous evidence remains
absent or review-only. The initial license allowlist is CC BY 4.0, CC BY-SA 4.0 and
CC0 1.0; other licenses and public-domain assertions require later policy review.
Source attribution HTML is retained as provenance and converted to plain text for
safe rendering. Callers must escape that text when using HTML captions.

`download_portrait` optionally retrieves verified JPEG/PNG bytes into an explicit
content-addressed cache. Downloads reject HTTP redirects, enforce a byte cap and
validate image contents and dimensions. Metadata uses the existing HTTP retries
and a short run-local TTL cache; download failures are surfaced to callers for
bounded preparation retries, never publication retries. Availability describes
metadata eligibility; successful download and asset integrity must also be checked
before any future media publication. Current production posts remain text only.

### Experimental portrait post preview (Phase 11C.1)

```bash
wiki-philosopher-preview-portrait-post --data-folder /path/to/private-data \
  --title 'Hannah Arendt' > /tmp/arendt-preview.json
```

The command reads one accepted record by exact title, uses a deterministic cached
quote for the preview, and reports current normal posting eligibility separately.
It prints the exact proposed payload as JSON and lists any validated asset in
its temporary directory under `/tmp`. The destination is a logical preview label.
The JSON is a preview manifest and carries no posting-attempt ID or delivery state.

A photo uses the entire normal post plus escaped creator, supplied credit, license
and file-page links. The caption check uses a narrow Telegram HTML subset and a
conservative limit of 1,024 UTF-16 units after parsing markup. Retrieval failure,
invalid media and caption overflow produce the exact normal text payload.
See the [Telegram Bot API](https://core.telegram.org/bots/api#sendphoto) and its
[formatting options](https://core.telegram.org/bots/api#formatting-options).

The versioned preview manifest binds mode, destination label, quote fingerprint,
exact HTML, portrait provenance and media identity in its fingerprint. Photo
verification checks the JPEG or PNG bytes, hash, byte count and dimensions.
Future dispatch must use the exact verified bytes and a durable destination
binding. A delivery with an uncertain outcome requires reconciliation before
any replacement attempt. The preparation fallback is only for failures before
dispatch. Existing production entry points and frozen attempts keep their
current contracts.

### Normal philosopher photo attempts (Phase 11C.2)

New photo preparation is disabled unless `ENABLE_NORMAL_PHOTO_POSTS=true` is set.
The scheduled/manual normal-post workflow reads that repository variable and
uses `TELEGRAM_CHAT_ID` to bind a new photo attempt to its intended channel.
Existing text attempts keep their historical fields and message fingerprints.
The normal-post CLI still uses the existing text path when the setting is absent
or false. Turning the setting off later does not convert an already frozen photo
attempt. The dispatcher verifies that attempt's destination and image regardless
of the current preparation setting.

When enabled, preparation selects one eligible philosopher and one cached quote
through the normal policy. A usable portrait creates a complete caption using
that same normal text plus the creator, credit, license and Commons page.
Missing, ambiguous, invalid, unavailable or oversized portraits produce the
normal text attempt before any Telegram request. The pending photo attempt
contains the exact caption, HTML mode, quote fingerprint, portrait provenance,
destination SHA-256, media SHA-256, MIME, dimensions and a versioned publication
fingerprint. The chat ID digest binds the destination without storing the chat ID
or token. This digest is an identifier, not a secret. The photo sender uses one
`sendPhoto` request with the exact frozen bytes and caption.

Photo bytes live at `normal-post-media/<attempt UUID>/<SHA-256>.jpg` (or `.png`)
under the data folder. The workflow copies the bundle into the private data
checkout, verifies its bytes and destination there, then commits the bundle and
pending database attempt in one Git checkpoint before dispatch. A fresh runner
can copy that directory back and dispatch the frozen attempt after verification.
The terminal database state is pushed after the Telegram call. A failed terminal
write or push requires manual reconciliation. The workflow must never be
rerun to resend a pending attempt whose delivery may be uncertain.

The existing `wiki-philosopher-reconcile-post` command records externally
verified delivery, cancels a definitely unsent attempt, or authorizes a retry
after definite rejection. `wiki-philosopher-prepare-photo-retry` copies the
original caption, attribution, destination and bytes into a new pending attempt
only after the failed photo attempt was explicitly authorized for retry. The
operator must checkpoint that new attempt and its media directory before
sending it. Unknown delivery cannot be retried automatically.

Retain all media referenced by pending, failed or unknown attempts and by any
attempt awaiting reconciliation. Do not remove media during routine retention
jobs. A future cleanup command may remove an unreferenced orphan only after
scanning the authoritative database and a separate durable checkpoint. Terminal
sent and cancelled bundles may be archived under an explicit retention policy
while preserving their manifest and provenance. The existing workflow performs
no media deletion.

For controlled Phase 11C.3 testing, first run a disposable database and mocked
Telegram transport through preparation, private Git checkpoint, fresh checkout,
dispatch and reconciliation. Then preview one selected title and verify license,
credit, caption and destination. Use a private test channel and explicit manual
workflow opt-in for one photo, inspect its Telegram message ID and both Git
checkpoints, and exercise an ambiguous mock response before enabling scheduling.
Keep the feature variable false until those checks and a rollback drill pass.

### Experimental memorial policy preview (Phase 11D.1)

`wiki-philosopher-preview-memorial --data-folder /path/to/private-data --title 'Exact title'`
reads one stored record and prints an eligibility decision and exact proposed
text/photo preview. It never writes a publication event or sends a Telegram
request. Photo bytes, when selected, are kept in a temporary `/tmp` preview
folder. Use `--no-portrait` for a deterministic text-only preview.

The initial memorial freshness window is 30 UTC civil days, inclusive from the
death date through today. This is separate from the recent-death monitor's
seven-year discovery window: monitor discovery or a private alert does not
authorize a public memorial. Preview eligibility requires an accepted
philosopher, verified QID, retained, internally consistent Gregorian P570
evidence with day precision, and a reviewed exact death-date decision with
source URLs. Future, stale, coarse, malformed, unreviewed, or conflicting dates
are held. One QID-bound event identity is proposed per person, independent
of the date, so corrections require review and cannot silently create a second
memorial. This formatter is experimental and has no persistent memorial outbox
or dispatch path.

### Manual durable memorial outbox (Phase 11D.2)

Use one dedicated SQLite file as the current memorial store. The database passed
as `--data-folder` is read only. Use a fresh, stable snapshot for dispatch and
coordinate the review and dispatch with any canonical writer. Normal posts,
private recent-death alerts and reports have their own publication state.

Set `MEMORIAL_TELEGRAM_CHAT_ID` in the local environment to the reviewed numeric
destination. For a controlled test, use a verified private chat, a disposable
database with a clearly labelled hypothetical recent death, and a disposable
store. The CLI can also be run with
`python -m wiki_philosopher_bot.cli.memorial_publication`.

| Action | Arguments and result |
| --- | --- |
| `review` | `--qid Q… --data-folder SNAPSHOT`. Prints the eligibility decision, evidence, destination digest, review timestamp and authorization digest. Review the evidence and destination before approving. |
| `prepare` | Add `--store STORE --reviewed-at TIMESTAMP --confirm REVIEW_DIGEST`. Freezes a pending text or photo and prints its manifest and dispatch confirmation. |
| `inspect` | `--qid Q… --store STORE`. Verifies the stored payload and media and prints state and history. |
| `dispatch` | `--qid Q… --store STORE --data-folder SNAPSHOT --confirm MANIFEST_DIGEST`. Requires `TELEGRAM_TOKEN` and an explicit `ENABLE_MANUAL_MEMORIAL_DISPATCH=true` in the command environment. |
| `mark-sent`, `cancel`, `retry` | `--qid Q… --store STORE --confirm MANIFEST_DIGEST --note NOTE`. Marking sent also requires `--message-id ID` verified in the destination. |

Authorization lasts 24 hours from the review timestamp. Dispatch rechecks the
current eligibility, evidence and destination and requires confirmation of the
exact frozen manifest. Corrected evidence blocks the frozen attempt. The stable
event ID and numeric destination digest form the permanent unique key, including
after cancellation. A correction that requires changing the frozen payload needs
operator review and an amendment mechanism in a later phase.

The pending transaction contains the manifest and optional image bytes. Dispatch
verifies both and commits `unknown` before it calls Telegram. A confirmed
response moves to `sent` or `failed`. An interrupted call, ambiguous reply, or
failed terminal checkpoint leaves `unknown` for manual reconciliation. Inspect
the destination before reconciling. Retry is explicit, available only from
definite failure, and still subject to the original authorization and freshness
window. Text fallback happens during preparation.

Retain the entire store, including media and terminal rows. For a runner
handoff, close all connections, verify the SQLite file is quiescent, move the
latest store to the new runner, and retire the old writable copy. Never dispatch
from a backup or from two copies. SQLite and the local advisory lock serialize
writers sharing a store on one host. The existing Actions concurrency group
serializes production writers in that repository. A later workflow needs both
that group and a durable handoff for the latest memorial store, including the
pre-send uncertainty checkpoint. This phase installs no workflow or production
opt-in.

### Production memorial checkpointing (Phase 11D.5a)

The **Manual public memorial** workflow is manual only and gated by the
repository variable `ENABLE_PUBLIC_MEMORIAL_WORKFLOW=true`. Leave it unset
until activation is approved. It uses `DATA_REPOSITORY` (a separate private
repository on `main`), `DATA_REPO_TOKEN` (access to repository metadata and
permission to push checkpoints), `CHANNEL_TELEGRAM_CHAT_ID`, and
`TELEGRAM_TOKEN`. When configured, `RECENT_DEATH_TELEGRAM_CHAT_ID` is checked
separately. The workflow verifies repository privacy, and dispatch verifies
that Telegram returns the configured numeric destination with type `channel`.
Restrict workflow execution to authorized operators. Keep the private branch
protected against force pushes and deletion while allowing the workflow
credential to fast-forward it. Take part in the same Actions concurrency group
as normal publication and recent-death reporting.

The production store is `memorial-publication.sqlite` on private `origin/main`.
It holds the existing memorial manifest, history, and verified photo bytes in
one SQLite snapshot. A runner reads both the canonical record and the store
from the same verified Git revision. It uses a temporary SQLite working copy
and writes a standalone, integrity-checked backup in rollback journal mode.
The Git checkpoint changes only the store path. It does not import disposable
private tests or rewrite the canonical database. Retain the latest store and
its Git history. Do not copy an old store over the current file. Store removal,
known obsolete blobs, and updates outside the checkpoint path are refused.

1. Run `review` for one exact QID and review the evidence and destination.
   Pass its timestamp and digest to `prepare` with explicit authorization.
   Preparation freezes the content and verifies the remote pending checkpoint.
2. Run `inspect` on a new runner and approve the exact manifest. Pass that
   digest to `dispatch` with explicit authorization. The current reviewed
   evidence, 30-day freshness and 24-hour authorization must still match.
3. Before any Telegram call in dispatch, checkpoint `unknown` remotely. Each
   checkpoint must be a fast-forward from the expected tip and be confirmed
   at the remote after push. A losing runner stops. After checking the
   channel, dispatch checks expiry and the remote tip again, then issues one
   publication request.
4. Confirmed delivery records `sent` and the message ID. Definite rejection
   records `failed`. An interrupted or inconclusive operation can leave
   `unknown`, including when Telegram accepted a post but the final Git push
   failed. Inspect the latest private checkpoint and the channel after the
   prior runner stops. Record verified delivery with `mark-sent`, or close the
   attempt with `cancel` and a note. `retry` requires definite failure and
   explicit authorization. It keeps the original manifest and remains subject
   to eligibility and expiry. There is no automatic resend or backfill.

Telegram delivery and Git persistence cannot be made atomic. The persisted
`unknown` state deliberately blocks repeat dispatch even if the request never
left the runner. These protections assume an intact private branch and that
writers use the guarded path. A privileged rewrite of the remote history, or
an out-of-band Telegram send, is outside that guarantee. Treat an unexpected
checkpoint or restore as a reconciliation incident. Full database snapshots
also add binary history to the private repository, so monitor growth as
memorial media accumulates.

#### Read-only runner preflight (Phase 11D.5c.1)

Once this workflow revision is available on GitHub, open the source repository
and choose **Actions → Manual public memorial → Run workflow**. Select
**Branch: main**, **action: preflight**, and **qid: Q355201**. Leave
**authorize** unchecked and the confirmation, review timestamp, note, and
message ID blank. Keep `ENABLE_PUBLIC_MEMORIAL_WORKFLOW` unset or false.
Then select **Run workflow** when the operator approves this read-only run.

Open the run and its **Run read-only runner preflight** step for the JSON
diagnostics. The job uses the normal memorial checkout and secrets. It checks
the committed private `main` snapshot, its database hash, Plantinga's reviewed
record, the existing production outbox, and the bot via Telegram's read-only
`getMe`, `getChat`, and `getChatMember`. A setup or checkout failure appears
in its own failed step. The production operation step must be skipped.

A preflight pass does not establish that a private checkpoint push will be
accepted. Review the token grant and main branch rules separately. Any write
probe requires separate approval. Use the same credential against a disposable
private ref or repository with equivalent controls, verify a fast-forward
checkpoint and rejection of a stale competing push, and treat actual production
`main` write acceptance as unverified if those controls differ.
