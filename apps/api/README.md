# Email Summary Agent API

FastAPI service and worker. See [Docs/architecture.md](../../Docs/architecture.md) for the design.

## Development

Requires Python 3.12+. Run these commands from `apps/api`:

```bash
uv venv --python 3.12
uv pip install -e ".[dev]"

ruff check .
ruff format --check .
pytest
```

Without uv, use `python -m venv .venv` and `pip install -e ".[dev]"` instead.

Start Postgres (with pgvector) from the repository root. Data is kept in the `postgres-data` volume; `docker compose down -v` deletes it.

```bash
docker compose up -d --wait postgres
```

Apply migrations (from `apps/api`; the URL comes from `DATABASE_URL`):

```bash
alembic upgrade head
alembic revision --autogenerate -m "describe the change"   # after changing models
alembic check                                               # models and migrations agree
```

Migrations live in `app/models/migrations/`. Every model module must be imported in `app/models/__init__.py` so autogenerate sees it.

Tests never call the real model service. To check prompt and output against it (DeepSeek or another OpenAI-compatible service), set `LLM_API_KEY` in `.env` and run the live smoke tests on demand; they classify the synthetic threads and print the agreement with the manifest, which is a reference only:

```powershell
$env:LLM_LIVE_TESTS = "1"; pytest -m live -s; Remove-Item Env:LLM_LIVE_TESTS
```

Tests that need Postgres use a separate `<database>_test` database (override with `TEST_DATABASE_URL`), created on first run. Without a reachable Postgres they are skipped locally; when `CI` is set they fail instead.

Import mail from files (from `apps/api`; `email-digest` is installed with the package, `python -m app.cli` works too). Register all initial groups before the first run, worker startup or `/api/configs` read.
The first processing snapshot captures this initial setup. Later group edits are candidates;
re-importing the same files changes nothing.

```bash
email-digest groups add sales@example.com --list-id sales.example.com --name Sales
email-digest groups list
email-digest import ../../evals/samples/synthetic       # files, .mbox files or directories
```

With `MAIL_SOURCE=gmail` the worker reads the collector mailbox instead. The service account impersonates `GMAIL_COLLECTOR_USER` and requests only `https://www.googleapis.com/auth/gmail.readonly`. The first sync lists the last `GMAIL_INITIAL_LOOKBACK_DAYS` (7); after that, sync uses `history.list`. An expired history id is listed again from the last success minus `GMAIL_HISTORY_OVERLAP_MINUTES` (15). A run that reaches `GMAIL_SYNC_MAX_PAGES` or `GMAIL_SYNC_MAX_SECONDS` stops, the job is `gmail_backfill_paused`, and the next sync continues. Dates below are business days in `TIMEZONE`, and `--before` is included.

```bash
email-digest gmail status
email-digest gmail backfill --after 2026-11-01 --before 2026-11-07
email-digest gmail check
```

With `EMAIL_SENDER=gmail` the same service account impersonates `GMAIL_SENDER_USER` and requests only `https://www.googleapis.com/auth/gmail.send`. Set `GMAIL_AUTH=oauth` to use an encrypted refresh token instead of domain-wide delegation; a failed refresh is a connection fault and does not switch to a wider scope. The delivery stores the Gmail message id when the API accepts the message. A later bounce that quotes that message, or the `X-Email-Digest-Agent` reference, is marked as a system notification and the matching delivery becomes `bounced`.

`AUTH_MODE=google` sends the console to Google. The returning account must use a domain in `COMPANY_DOMAINS` and already be an enabled user. The sign-in `state` is an HttpOnly cookie, so a callback from another site is refused. Sessions still expire after `SESSION_TTL_HOURS`.

The import prints how many messages were stored, deduplicated, dropped as digest loops and left in the unknown group, then one line per failed item. It exits with 1 when some items failed (the rest is still committed) and 2 when the database is unreachable.

`import` only stores mail. `run` imports the given paths, if any, and then threads, filters, cleans, classifies and prioritizes everything still pending, including mail an earlier `import` stored and threads a previous run could not classify. Set `COMPANY_DOMAINS` and the filter lists first; the model comes from `LLM_PROVIDER`.

```bash
email-digest run ../../evals/samples/synthetic
email-digest run                                        # only what is still pending
```

It prints one line per step with the count and duration. A thread whose classification fails is rolled back alone and tried again on the next run; the run then exits with 1, as it does when the daily token limit stops it early.

`preview` renders the daily or weekly digest of everything into `digest-preview/` (or `--out DIR`) as `.html` and `.txt`, for checking content and layout by hand. Without `--date` it covers the previous day, or the previous Monday-to-Sunday week, in `TIMEZONE`. Links in the digest point to `CONSOLE_BASE_URL`.

```bash
email-digest preview daily --date 2026-11-02 --language zh-CN
email-digest preview weekly --date 2026-11-02            # a week starts on a Monday
```

`send` issues the period's digest for every enabled recipient rule and delivers it with `EMAIL_SENDER`. `file` writes one `.eml` and one `.html` per recipient into `OUTBOX_DIR` (default `outbox/`). Running it again is safe: a finalized digest never changes, and only deliveries that have not gone out are retried, after 2, 4 and 8 minutes, at most four attempts in total. Mail synced after its period was finalized appears in the next digest under late additions. Sending a period again needs a new revision.

```bash
email-digest send daily --date 2026-11-02
email-digest send weekly                                # the previous week
```

It prints one line per rule with the digest status and how many recipients it was delivered to, then the failed deliveries; it exits with 1 while a digest is not fully sent.

Scheduled jobs run only in the worker, a separate process (from `apps/api`):

```bash
email-digest-worker                                     # or: python -m app.worker
```

It runs these jobs, with times in `TIMEZONE`:

| Job | When | What it does |
| --- | --- | --- |
| `mine_suggestions` | daily at `SUGGESTION_HOUR:SUGGESTION_MINUTE` (03:00) | mine confirmed corrections into pending proposals; never changes processing configuration |
| `sync` | at start, then every `SYNC_INTERVAL_MINUTES` (5) | fetch new mail, then thread, filter and clean it. With `MAIL_SOURCE=file` it imports `MAIL_IMPORT_DIR` each time, skipping mail already stored; without it, only mail `import` stored is processed |
| `classify` | at start, then every `CLASSIFY_INTERVAL_MINUTES` (1) | classify threads with new customer mail and set priorities; fails while the daily token limit is reached or threads fail |
| `send` | at start, then every `SEND_INTERVAL_MINUTES` (1) | deliver finalized digests that have not gone out, such as a revision resent from the console; fails without retry when a digest's deliveries run out of attempts |
| `daily_digest` | daily at the send time (`DIGEST_SEND_TIME`, 08:00) | sync, run classification until nothing is pending, finalize the previous day's digests while no sync runs, then send them |
| `weekly_digest` | Mondays at the send time | the same for the previous Monday-to-Sunday week |

The worker checks every minute for a send time saved in the console and moves both digest jobs to it without a restart. Moving the time later on a day whose digests already went out runs the job again, which only sends what is still undelivered.

A digest job gives sync and classification `DIGEST_WAIT_MINUTES` (30) in total; past that it sends nothing and fails without retry, so an admin can run it again. When a delivery fails, the digest job is retried after 2, 4 and 8 minutes, the delays of the delivery retries; a digest whose deliveries ran out of attempts needs a new revision. Retries are kept in memory, so a worker restart drops them.

Each job takes a Postgres advisory lock named after it, so starting several workers never runs the same job twice at once; a run that finds the lock taken is skipped. Every run is recorded in `job_run` with start and end time, attempt, processed count, per-step details and an error code. A run left `running` by a worker that died is marked failed with `interrupted` by the next run of that job.

After `JOB_ALERT_AFTER_FAILURES` (3) consecutive failed runs of a job, and at once for a failure a retry cannot fix, the worker emails `ALERT_RECIPIENTS` through `EMAIL_SENDER`; a job that stays broken alerts once until it succeeds again. Without recipients the alert is only logged.

The worker stops on Ctrl+C or SIGTERM after its running jobs finish, and exits with 2 when the database is unreachable or the configuration cannot be used at start (for example `MAIL_SOURCE=gmail` without `GOOGLE_SERVICE_ACCOUNT_FILE` and `GMAIL_COLLECTOR_USER`).

Start the API and check it:

```bash
uvicorn app.main:app --reload
curl http://127.0.0.1:8000/health
```

Set `LOG_FORMAT=console` for human-readable logs during local development.

### Admin console sign-in

Only users on the allow list can sign in. An `admin` manages configuration and the allow list; a `viewer` can change only their own language. New users are viewers, and a viewer still needs a department scope before any mail is visible. An address can be added only when its domain is a configured company domain: the active configuration's company domains, otherwise the domains saved in the console, otherwise `COMPANY_DOMAINS`. Free-mail domains such as `gmail.com` are refused even if they were listed by mistake. Disabling a user ends their sessions immediately. The row is kept; there is no delete. You cannot disable your own account, and you cannot demote or disable the last enabled administrator.

`POST /api/users` does the same thing as `users add`: it creates the user, or updates the name and role and re-enables them. `PATCH /api/users/{id}` changes only the fields in the body, so editing a disabled user does not turn them back on. Send `{"enabled": false}` to disable. A viewer who calls these routes gets `403`.

```bash
email-digest users add ada@example.com --role admin --name Ada   # add, or update and re-enable
email-digest users list
email-digest users disable ada@example.com                       # also ends their sessions
```

With `AUTH_MODE=dev`, signing in takes only a registered email address, without a password; use it for local development only. Google sign-in is `AUTH_MODE=google` (see above). A session lasts `SESSION_TTL_HOURS` (12) and is kept in an HttpOnly cookie; set `SESSION_COOKIE_SECURE=true` when the console is served over HTTPS. Only a hash of the session token is stored.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/auth/config` | the sign-in mode, `dev` or `google` |
| `POST /api/auth/login` `{"email": ...}` | dev sign-in; `401 login_failed` for an unknown or disabled user |
| `POST /api/auth/logout` | end the current session |
| `GET /api/me` | the signed-in user: id, email, name, role, language |
| `PATCH /api/me` `{"language": "en" \| "zh-CN"}` | save the user's language |
| `GET /api/users` | administrator: the allow list, including disabled users |
| `POST /api/users/validate-email` | administrator: check an email against the current company-domain rules before saving (`204` if valid) |
| `POST /api/users` | administrator: add, or update and re-enable, by email (`201` new, `200` existing). With `?create_only=true`, an existing address returns `409` with `user_email_taken` |
| `PATCH /api/users/{id}` | administrator: change `name`, `role`, or `enabled` |

Validation failures use `422` and a detail code: `user_free_mail`, `user_outside_company`, `last_admin`, or `cannot_disable_self`. The field is `body.email`, `body.role`, or `body.enabled`.

Other `/api` endpoints answer `401 unauthorized` without a session and `403 forbidden` when a viewer tries to change something.

### Console read endpoints

Both roles can read these. They count the way the daily digest does: a thread belongs to every local business day (in `TIMEZONE`) on which it received kept customer mail, and to every group any of its mail reached. A thread not classified yet counts as `unclassified` with priority `medium`.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/overview?date=&group_id=` | threads per category and priority, excluded mail, and per-day totals of the 14 days up to `date` (default today); the day's numbers equal the daily digest of that day and group |
| `GET /api/threads` | threads with kept customer mail, latest customer mail first, paged by `page` and `page_size` (20, at most 100) |
| `GET /api/threads/{id}` | one thread: every message with original and cleaned text, groups and exclusion reason, and the stored model output |

| `GET /api/digests/daily?date=&group_id=&category=&priority=` | the daily digest content of `date` (default the previous business day), built from current data; `priority` narrows only the sections |
| `GET /api/digests/weekly?week=&group_id=&category=` | the weekly digest content of the week starting on Monday `week` (default the previous week); another weekday answers `422 not_monday` |
| `GET /api/digests` | issued digests with their deliveries, newest period first, paged |
| `GET /api/digests/{id}` | one issued digest with its rule snapshot, content and rendered HTML and text |
| `GET /api/jobs` | worker job runs, newest first, paged |
| `GET /api/exclusions` | excluded mail with the reason, newest mail first, paged |

`/api/threads` filters by `group_id`, `category`, `priority`, `status`, `needs_review` and the local dates `date_from` / `date_to` (both included, each optional). Repeat `category`, `priority` or `status` to match any of the values, e.g. `?priority=high&priority=medium`. Threads with only ads or notifications are left out; the excluded list will show them.

`/api/digests` filters by `period`, `rule_id`, `status` and the local dates `date_from` / `date_to` on the period start; `/api/jobs` by `job_name` and `status`; `/api/exclusions` by `kind`, `group_id` and the local dates of the mail. Paged lists take `page` and `page_size` (20, at most 100) and return `items`, `total`, `page` and `page_size`.

### Console actions

Only admins can do these; each is logged with the admin's id.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/digests/{id}/resend` | issue a new revision of the digest's period for its rule; the worker's `send` job delivers it. Only the latest revision, once sent or failed, can be resent: otherwise `409` with `not_latest_revision` or `digest_in_progress`, and `rule_inactive` when the rule is disabled or now has another period |
| `POST /api/exclusions/{id}/restore` | bring one excluded message back: it is cleaned, and its thread is classified on the next run when the message is newer than the mail the thread was last classified on |
| `POST /api/exclusions/{id}/allow` `{"target": "sender" \| "domain"}` | create a candidate allow entry for the ad's sender/domain and restore only the selected message; `409 not_marketing` for other reasons, `no_sender` without a sender address |

Allowed senders and domains are stored in the editable working copy. Other messages and
future syncs keep using the active snapshot until a gated activation.

### Field annotations

Both roles can read the paged history at `GET /api/threads/{id}/annotations`. Only admins
can create an annotation with `POST /api/threads/{id}/annotations` or withdraw an active
annotation with `POST /api/annotations/{id}/revoke`.

```json
{"stage": "classification", "field": "category", "action": "accept", "value": "quote_extend", "expected_updated_at": "2026-11-12T02:31:00Z"}
```

For category reviews, send the displayed category code with `action: "accept"` to
confirm it or a different code with `action: "correct"`. Copy `classification.updated_at`
from the thread detail into `expected_updated_at`. A version mismatch, a conflicting
decision or a repeated acceptance returns `409 category_review_stale`. Clients that
omit the action retain the existing correction behavior.

Accepting a category locks it and resolves its review flags while preserving confidence,
model scores, priority and independent License decisions. Other review reasons stay open.
History and JSONL exports include the action. Acceptances do not increase the weekly
correction rate. Both actions require separate confirmation for example or evaluation use.

| Stage | Fields |
| --- | --- |
| `parsing` | `group_ids`, `sender_kind`, `cleaned_body`, `customer` |
| `filtering` | `exclusion` (`marketing`, `system_notification`, or null to keep), `is_marketing` |
| `classification` | `category`, `needs_reply` (the `awaiting_reply` signal only) |
| `summary` | `summary_en`, `summary_zh`, `ask` |
| `priority` | `priority` |

`group_ids`, `sender_kind`, `cleaned_body` and `exclusion` require `message_id` from that
thread; all other fields apply to the thread and reject `message_id`. An empty group list
means unknown group. `customer` and `ask` accept null; cleaned text and summaries accept
strings, including empty strings. The model's `is_marketing` flag is separate from a
message's actual exclusion, as in the classification pipeline: use `exclusion` to change
what is kept and counted.

Corrections update current data immediately, lock only that field, and mark its result
source `annotation_override`. Correcting the category clears its model confidence and
related review reasons and recalculates priority unless priority is manually locked.
Correcting cleaned text, sender kind or exclusion invalidates the thread's model cache;
the next worker run recomputes unlocked fields. Already finalized digests stay unchanged.

The audit record includes original/new values, reason, author, time and the original
classification's `effective_config_id` (null until available; full snapshots come in M2).
Reasons have a 1,000-character limit, strip control/format characters, and are never
logged or sent to the model. Creating a second correction of the same field supersedes
the first and preserves its baseline. Withdrawal restores the field's value before the
first correction and releases its lock, preserving corrections to other fields; priority
is then recalculated using current defaults. Superseded or withdrawn records answer
`409 annotation_not_active`; the regular exclusion restore action answers
`409 annotation_locked` for an active manual exclusion. History is retained.

Late mail can merge local threads. Their annotation history follows the surviving thread;
when both corrected the same field, the newest annotation wins and the older one becomes
superseded. New annotations remain `pending`, without a purpose assignment until an
administrator explicitly confirms them.

### Annotation confirmation and purpose isolation

Only admins can confirm or change a purpose. Both roles can read the paged decision
history; it includes the confirmer, time, purpose, category, previous decision id and any
invalidation reason, without returning input identities or body fingerprints.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/annotations/{id}/confirm` | Confirm an active annotation; omit the body or send `{}` for automatic assignment, or `{"purpose": "example"}` / `{"purpose": "eval_case"}` for an explicit admin choice |
| `PUT /api/annotations/{id}/purpose` `{"purpose": ...}` | Move **all currently confirmed fields of the same conversation** together to that purpose; returns `confirmations` |
| `POST /api/annotations/{id}/unconfirm` | Withdraw this field's confirmation, preserving its immediate correction and lock |
| `GET /api/annotations/{id}/confirmations` | Read its decision history, newest first, with normal pagination |

Automatic assignment hashes the category code and a stable input key into separate
category buckets: 80% example candidates and 20% held-out cases in expectation. A small
category need not contain an exact 80/20 count. The key is derived from the original Gmail
thread id or earliest message dedup key, independent of database ids and request order,
and reused on reconfirmation. Other confirmed fields of the conversation inherit its
purpose. Repeating confirmation or a purpose change with unchanged input is idempotent.

Confirmation and purpose changes reject cross-purpose overlap by conversation,
RFC Message-ID, Gmail threadId, message dedup key, normalized customer-body fingerprint,
or near-duplicate customer text. Body normalization uses Unicode NFKC, case folding and
collapsed whitespace; near matching uses character five-gram Jaccard similarity of at
least 0.85 for bodies of at least 48 characters. Short bodies use exact matching only;
blank bodies never match by text. The stored features contain hashes, not another body
copy. Internal reply boilerplate is not compared as customer input.

`409 cross_purpose_duplicate` includes a `match` code, conflicting `annotation_id` and
its `purpose`. A pending duplicate can be explicitly confirmed on that same side; moving
an already confirmed conversation requires the purpose endpoint and the same checks.
Conflicts leave all existing decisions intact. A transaction advisory lock serializes
duplicate checks and writes across separate threads and API instances.

Replacing/revoking an annotation, correcting another field, new mail, merging threads,
filtering/restoring mail or recleaning changed input invalidates the conversation's
previous confirmations and returns its active annotations to `pending`. Old decisions
remain in history; no input is automatically moved to the other partition. Withdrawing
only a confirmation leaves the corrected value and field lock intact. Revoked or
superseded annotations cannot be confirmed. Pending/unconfirmed purpose changes return
`409 annotation_not_confirmed`; stale input returns `409 confirmation_input_changed` and
requires reconfirmation. To move a confirmed decision, use the purpose endpoint rather
than reconfirming it on another side (`409 annotation_already_confirmed`).

This step reserves purposes and fingerprints. Versioned examples and frozen evaluation
cases come later; consumers must link to the confirmation id and stop using records
whose confirmation is inactive. Confirmations alone never change global model behavior.

### Console settings

Both roles read the editable working copy; only admins change it. Processing changes
create immutable candidate configurations and log the actor. Inspect `/api/configs` to
distinguish active and candidate values. Send time, retention and recipient rules are
operational settings outside the processing snapshot and keep their existing behavior.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/settings/general` | company domains, send time and the five retention periods, with `saved` (the fields saved in the console), `defaults` (the environment values) and `timezone` |
| `PATCH /api/settings/general` | save some of them; a field left out stays, `null` goes back to the environment value |
| `GET /api/settings/groups` | every registered group, disabled ones too |
| `POST /api/settings/groups`, `PATCH /api/settings/groups/{id}` | register a group (address, optional `List-Id`, name) or change it; `409 address_taken` / `list_id_taken`. Groups are switched off with `enabled`, never deleted |
| `GET /api/settings/priorities` | the default priority of every category |
| `PUT /api/settings/priorities/{category}` `{"priority": ...}` | change the candidate default; current classifications stay unchanged (`threads_changed: 0`) |
| `GET`, `POST /api/settings/recipient-rules`, `PATCH`, `DELETE /api/settings/recipient-rules/{id}` | recipient rules: name, period, `group_id` and `category` (null means all), recipients, language, skip when empty, enabled. A rule with digests cannot be deleted (`409 rule_has_digests`); disable it instead |
| `GET /api/settings/filters?action=&target=` | allow and block entries, the environment lists first (`source: environment`, read-only), then the stored ones |
| `POST /api/settings/filters`, `PATCH`, `DELETE /api/settings/filters/{id}` | add an entry (`action` allow or block, `target` sender, domain or keyword; keywords only block), change its value or delete it; `409 entry_exists` when the value is already listed, keywords ignoring case |

Company domains, Group mappings, filter entries and priority defaults become candidates.
The pipeline keeps using the active snapshot, including after restart; existing classifications
are not recalculated by a settings save. Restore single messages from the excluded list. Retention periods are only stored for now; the cleanup job comes later. Switching a group off is stored but does not change processing or digests yet.


### Effective processing configurations

`pipeline_version` freezes prompt instructions (including marketing guidance), category
names/descriptions, category distinctions and cleaning rules. `effective_config` also
covers Group/company-domain mappings, merged filter lists, priority defaults/boosts,
confidence thresholds/context limits, model provider/endpoint/name/parameters, the digest
loop sender and the example-set revision. The empty initial example set is represented
by `null`. API keys stay in the environment
and never enter snapshots, hashes or configuration responses.

Canonical UTF-8 JSON sorts object keys and unordered collections, preserves ordered
rules and rejects non-finite numbers; SHA-256 identifies and deduplicates equal snapshots.
Database triggers reject snapshot updates/deletes and mismatched result ids/hashes.
Classifications and finalized digests record `effective_config_id` and
`effective_config_hash`; digest items retain their individual classification provenance.
Old results remain `null` because their historical settings cannot be reconstructed.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/configs` | both roles inspect the active snapshot and optional candidate; bootstraps the initial snapshot once |
| `POST /api/configs/candidates/from-settings` | admins capture the working copy plus changed prompt/cleaning files or environment model parameters; never activates it |
| `POST /api/configs/activate` | admins activate the candidate when the release gate passes, or asks for a signature and one is given |
| `POST /api/configs/rollback` `{"effective_config_id": ...}`, `POST /api/configs/discard` | admins activate an earlier snapshot or drop the candidate; both edit the working copy back to the configuration that stays active and return `unresolved` differences |

Settings writes serialize with a transaction lock. They capture the initial baseline
before editing, create a new immutable snapshot and move only the candidate pointer;
unchanged saves reuse existing versions. Reverting all candidate changes clears the
candidate pointer. `email-digest groups add` provisions initial groups before bootstrap;
after bootstrap it also creates a candidate.

Rollback and discard restore company domains, groups, stored filter entries, default
priorities, suggestion decisions (accepted rules the snapshot lacks are revoked, revoked
ones it still has are accepted again) and example enablement. A new group is deleted, or
disabled when mail or recipient rules use it. Environment values and rule files cannot be
written back; those differences, and a group that could only be disabled, are returned as
`unresolved` and come back with the next change.


### Versioned candidate examples

Confirming an annotation for `example` use generates an immutable example revision.
Changing a thread's purpose to `example` does the same for its confirmed fields.
Only kept customer messages with cleaned bodies qualify; raw bodies, internal replies,
headers and attachments are not copied. Automatic generation skips unavailable input
without undoing a valid purpose confirmation. Existing confirmations can be built explicitly.
Examples contain a minimal subject/body, the confirmed category and source identifiers.
Reasons stay audit-only by default; an explicit build can include a structured
`stage`/`field`/`note` reason (at most 200 characters, treated as data).

The `EXAMPLE_REDACT_EMAIL`, `EXAMPLE_REDACT_PHONE`, `EXAMPLE_REDACT_ACCOUNT` and
`EXAMPLE_REDACT_ORDER` switches default to `true`. Masking normalizes Unicode and
removes control characters before matching common email/phone and labelled account/order
formats. It runs before truncation, including for subjects and optional reasons. This is
deterministic pattern masking; arbitrary unlabelled identifiers and personal names need
additional review. `EXAMPLE_MAX_CHARS` limits body length (default 2000, range 100–10000);
`EXAMPLE_MAX_MESSAGES` limits recent customer messages (default 3, range 1–10).
Changing these settings creates a new revision on the next build and leaves old text intact.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/examples/from-confirmation/{id}` | admin build/backfill; optional `{"include_reason": true}`; identical builds reuse the same example |
| `GET /api/examples?example_set_version_id=&page=&page_size=` | both roles page through eligible examples, optionally from exactly one version |
| `GET /api/example-sets/{id}` | both roles inspect the immutable member-id/hash snapshot and currently usable example ids |

`example_set_version` snapshots contain ids/hashes only; membership is immutable and
the candidate set selects the newest eligible revision per thread. Builds move only the
candidate configuration pointer, preserving other candidate settings. Settings edits preserve
the candidate dataset. The active configuration and subsequent mail processing stay unchanged
until evaluation and activation are implemented. Retrieval/prompt injection comes later.

Withdrawal, annotation revocation/replacement, purpose changes and input invalidation
immediately exclude affected examples, including when an old version is requested.
Historical metadata remains unchanged. Deleting a source cascades to example text/membership
without copying bodies into version snapshots. Downgrading this migration discards unused
example-bearing candidate configurations; it refuses if one is active or referenced by a
result/annotation, preserving provenance rather than rewriting a used snapshot.

### Mined suggestions

The worker mines suggestions once a day in `TIMEZONE`, under the existing job lock,
retry policy and `job_run` logging. Admins can also trigger mining through the API.
Mining is deterministic and does not call an external model. It examines active,
confirmed **example-purpose** corrections from the last `SUGGESTION_LOOKBACK_DAYS`
(default 30); pending, revoked, superseded, withdrawn and held-out annotations do not
contribute. A thread counts once per grouping. The defaults require 3 distinct threads
(`SUGGESTION_MIN_SUPPORT`, range 2–1000), and filter/category votes must reach 80%
agreement (`SUGGESTION_MIN_AGREEMENT`, greater than 0.5 and at most 1).

The four proposal kinds are:

- `domain_filter`: repeated marketing/non-marketing corrections suggest blocking/allowing
  the customer domain. System-notification exclusions do not become advertising votes.
- `category_hint`: repeated category corrections suggest a weak prior for the sender
  and domain. A matched prior never overrides the actual request by itself.
- `cleaning_rule`: repeated corrections that remove a tail paragraph suggest a literal,
  case-insensitive, whole-line disclaimer-start rule. Only lines of 12–200 characters
  without detected identifiers qualify. Arbitrary edits need manual analysis; mail text
  is escaped and never executed as a regular expression.
- `distinction`: repeated category-pair corrections suggest guidance based on the existing
  category descriptions, with confirmed, redacted examples available for review. Admins
  can edit this guidance on acceptance. Annotation reasons never become prompt instructions.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/suggestions?kind=&status=&page=&page_size=` | both roles inspect proposals, support/evidence and decision metadata |
| `GET /api/suggestions/{id}` | inspect the proposal plus up to five still-eligible redacted examples |
| `POST /api/suggestions/mine` | admins mine now; returns created/refreshed/stale counts |
| `POST /api/suggestions/{id}/accept` | admins accept; optional `{"note": "...", "rule": "..."}` (`rule` only for distinctions) |
| `POST /api/suggestions/{id}/reject` | admins reject; optional audit-only `{"note": "..."}` |

Equivalent proposals reuse their hash/id on repeated runs. Pending proposals whose
support expires or is withdrawn become `stale`; acceptance always rechecks current
evidence, even before another mining run. Accepted/rejected decisions are immutable and
do not reappear as fresh proposals. Decision metadata records the actor, time, original
proposal, accepted payload and resulting configuration id; logs contain ids/counts only.

Acceptance captures the initial active baseline first, then creates only a candidate,
preserving its example-set/embedding version and other working settings. Filter proposals
use the existing filter working copy. Approved prompt/cleaning rules compose into future
working snapshots, so later settings saves and example builds preserve them. Conflicting
opposite-domain filter entries or blocking a configured company domain return
`409 suggestion_filter_conflict`; stale evidence returns `409 suggestion_evidence_stale`.
Repeated identical decisions are safe; switching a completed decision returns
`409 suggestion_already_decided`. Activation and the review UI belong to later features.

## Conventions

- Logs are structured (JSON by default). Each request is logged once with `request_id`, method, path, status, and duration; the id is returned in the `X-Request-ID` header.
- Errors return codes only, never display text: `{"error": {"code": "not_found"}}`, with optional `details` such as `[{"field": "query.limit", "code": "int_parsing"}]`. The admin console translates codes. Codes are defined in `app/core/errors.py`; raise `AppError` from application code.

Configuration is read from environment variables, then from `.env` in the repository root. Copy `.env.example` to `.env` in the repository root and adjust it. Environment variables take precedence over `.env`.
