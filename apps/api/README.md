# Email Summary Agent API

FastAPI and the scheduled worker share PostgreSQL and the same processing snapshots. See the [architecture](../../Docs/architecture.md), [Compose quick start](../../README.md#quick-start) and [configuration template](../../.env.example).

## Development

Use Python 3.12 or later. From the repository root, create `.env` from the template only for a fresh installation. Use the local PostgreSQL service with support for historical migrations. `docker compose down` retains its volume.

```sh
docker compose up -d --wait postgres
cd apps/api
python -m venv .venv
```

Activate the environment with `. .venv/bin/activate` in a POSIX shell or `.\.venv\Scripts\Activate.ps1` in PowerShell. To use uv, create the environment with `uv venv --python 3.12` and install with `uv pip install -e ".[dev]"`. With standard Python, run the following in `apps/api`.

```sh
python -m pip install -e ".[dev]"
alembic upgrade head
alembic check
ruff check .
ruff format --check .
python -m pytest
```

`DATABASE_URL` selects the application database. Inspect the [migration notes](../../Docs/architecture.md#configuration-and-rollback) before upgrading an existing installation. Model changes can be drafted with `alembic revision --autogenerate -m "describe the change"`. Register modules in `app/models/__init__.py` and review the migration under `app/models/migrations/`.

Tests that need Postgres use a separate `<database>_test` database (override with `TEST_DATABASE_URL`), created on first run. Without a reachable Postgres they are skipped locally. When `CI` is set, they fail. Use a disposable test database. [Synthetic checks](../../evals/README.md#check-the-pipeline-and-the-scoring-formulas) and [offline classifier training](../../evals/classification/README.md) have separate dependencies.

Live smoke tests are opt-in. Only in an approved environment with `LLM_API_KEY` configured, the following PowerShell commands send synthetic cases to the configured external model.

```powershell
$env:LLM_LIVE_TESTS = "1"
try { python -m pytest -m live -s } finally { Remove-Item Env:LLM_LIVE_TESTS }
```

### File ingestion and classification

In `apps/api`, use `email-digest` or `python -m app.cli`. For the demo counts, first use the filter settings in the [quick start](../../README.md#quick-start). Register all groups before the first processing run, worker startup or configuration read. Subsequent group edits go into a candidate.

```sh
email-digest groups add sales@example.com --list-id sales.example.com --name Sales
email-digest groups add support@example.com --list-id support.example.com --name Support
email-digest groups add billing@example.com --list-id billing.example.com --name Billing
email-digest groups list
email-digest import ../../evals/samples/synthetic
email-digest run
```

`import` stores new messages and reports duplicates, digest loops, unknown groups and failures. It returns 1 for partial failure and 2 for an unreachable database. `run` can also take paths directly. It handles threading, filtering, cleaning, classification and priority for pending mail. Repeating an unchanged import reuses stored messages.

| Setting | Effect |
| --- | --- |
| `MAIL_SOURCE=file`, `LLM_PROVIDER=fake`, no `CLASSIFICATION_URL` | Fresh local defaults exercise keyword categorization, an unclassified License result and simulated summaries. |
| `CLASSIFICATION_URL` | Local inference for the configured workflows. Compose clients use `http://classifiers:8090`. A host process needs a reachable service address. Follow the [model setup](../../evals/classification/README.md#平台在线推理). |
| `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL` | With a key, new configurations default to an OpenAI-compatible service and `deepseek-flash`. Without a key, the local file demo uses simulated summaries. Explicit `fake` keeps local processing offline. |
| `LLM_REQUIRE_REAL` | Set to `true` on the server. Enabled by default with Gmail ingestion or delivery. The API and worker reject missing credentials, a simulated provider and mismatched endpoints. |
| `COMPANY_DOMAINS`, group and filter settings | Distinguish customer mail, internal replies and excluded messages. A captured snapshot controls subsequent processing. |
| `CLASSIFICATION_MAX_MESSAGES` | Limit recent messages for summaries. The two classifiers apply their own input windows. |

The [platform workflow](../../Docs/architecture.md#classification-and-priority) combines E5 and Laya features, support vector machines, ridge regression and a business-fit check. The original top three probabilities can differ from the final category after follow-ups and coordination. The **License workflow** uses E5 and two groups of logistic regressions with pairwise and specialist checks. Its raw decision scores are unbounded. A clear activation, reset, trial or renewal request can create a task. Unclassified mail cannot authorize one.

Successful raw predictions are recorded separately from the coordinated category and manual edits. Check job details for missing inputs, model failures and exhausted budgets. A License failure is retryable and must remain distinguishable from an unclassified prediction. A pending task alone cannot reach an external system. Only the [isolated lab](../../integrations/license-lab/README.md) enables Agent delivery and receipt polling.

### Server summary verification

After migrations, run `email-digest check-summary`. It inspects the current snapshot or the deployment defaults before initial setup. It makes no external call, reads no conversation and creates no configuration. Use `email-digest check-summary --live` to verify a real bilingual response for a synthetic quote request. Normal usage is charged and recorded. Invalid output and provider errors return a nonzero exit code.

When moving an offline database with two fitted classifiers, follow the [server procedure](../../Docs/architecture.md#real-summaries-on-a-server). The one-time `enable-real-summaries --from-config ID` command preserves earlier snapshots and cannot change the classifiers or publish pending edits.

### Gmail ingestion and delivery

Read the [Workspace prerequisites](../../Docs/architecture.md#gmail-connection-configuration-and-acceptance) before enabling real mail. `MAIL_SOURCE=gmail` reads as `GMAIL_COLLECTOR_USER` with `gmail.readonly`. `EMAIL_SENDER=gmail` sends as `GMAIL_SENDER_USER` with `gmail.send`. Authorize each separately via domain-wide delegation or encrypted OAuth refresh tokens. Console sign-in uses a separate grant.

The first sync lists the last `GMAIL_INITIAL_LOOKBACK_DAYS` (7). Subsequent runs use `history.list`. An expired history ID triggers a new listing from the last success minus `GMAIL_HISTORY_OVERLAP_MINUTES` (15). The page and elapsed-time limits pause a backfill until the next sync. Dates include both endpoints in `TIMEZONE`.

```sh
email-digest gmail status
email-digest gmail backfill --after 2026-11-01 --before 2026-11-07
```

`email-digest gmail check` requires both Gmail modes, touches the database and **attempts to send real test mail**. Review [the checks and recipients](app/connectors/gmail_check.py) before running it. A delivery records the Gmail message ID on acceptance. A correlated bounce can later mark it `bounced`.

### Digest preview and delivery

`preview` renders the daily or weekly digest of everything into `digest-preview/` (or `--out DIR`) as `.html` and `.txt`, for checking content and layout by hand. Without `--date` it covers the previous day, or the previous Monday-to-Sunday week, in `TIMEZONE`. Links in the digest point to `CONSOLE_BASE_URL`.

```bash
email-digest preview daily --date 2026-11-05 --language zh-CN
email-digest preview weekly --date 2026-11-02            # a week starts on a Monday
```

`send` issues the period's digest for every enabled recipient rule and delivers it with `EMAIL_SENDER`. `file` writes one `.eml` and one `.html` per recipient into `OUTBOX_DIR` (default `outbox/`). Finalized content stays fixed. Pending deliveries can retry after 2, 4 and 8 minutes, with four attempts in total. Mail synced after its period was finalized appears in the next digest under late additions. Sending a period again needs a new revision.

With local file delivery and an enabled recipient rule, test the outbox as follows. Confirm the sender first because Gmail mode sends real email.

```bash
email-digest send daily --date 2026-11-05
email-digest send weekly                                # the previous week
```

It prints one line per rule with the digest status and how many recipients it was delivered to, then any failed deliveries. It exits with 1 while a digest is not fully sent.

### Scheduled worker

Run `email-digest-worker` separately from the web API. Jobs use `TIMEZONE`.

| Job | Default schedule | Work |
| --- | --- | --- |
| `sync` | Startup and every 5 minutes | Fetch, thread, filter and clean. In file mode `MAIL_IMPORT_DIR` selects a directory to import recursively. Leave it empty for explicit imports. |
| `classify` | Startup and every minute | Process pending customer mail and priorities, including eligible retries. |
| `send` | Startup and every minute | Deliver outstanding finalized digests, including requested revisions. |
| `daily_digest` | 08:00 daily | Sync, drain classification and finalize the preceding day before delivery. |
| `weekly_digest` | Monday at the send time | Report the previous Monday through Sunday. |
| `mine_suggestions` | 03:00 daily | Propose changes from eligible training corrections. |
| `retain` | 04:15 daily | Enforce retention for bodies, evaluation data, logs and audit records, honoring legal holds. |
| `license_dispatch` | Startup and every 15 seconds when enabled | Submit eligible lab tasks and refresh due receipts. |

`SYNC_INTERVAL_MINUTES`, `CLASSIFY_INTERVAL_MINUTES` and `SEND_INTERVAL_MINUTES` set the periodic intervals. A send time saved in the console overrides `DIGEST_SEND_TIME`. The worker checks for changes every minute. Digest jobs stop without sending after `DIGEST_WAIT_MINUTES` (30) of waiting for sync and classification. Review failures and rerun the job. Retry schedules are in memory. A worker restart drops scheduled retries while stored delivery records remain.

A PostgreSQL advisory lock prevents overlapping runs of the same job. Check `job_run` for attempts, counts, durations, failures and interrupted runs. Alerting uses `ALERT_RECIPIENTS` through the configured sender after `JOB_ALERT_AFTER_FAILURES` (3) consecutive failures or immediately for a non-retryable failure. Without recipients it logs the alert. The worker finishes running jobs on Ctrl+C or SIGTERM.

### Admin console sign-in

Run `uvicorn app.main:app --reload` and check [health](http://127.0.0.1:8000/health) from another terminal. Use `LOG_FORMAT=console` for readable development logs. The [local API reference](http://127.0.0.1:8000/docs) shows the request schemas.

```sh
email-digest users add ada@example.com --role admin --name Ada
email-digest users add sam@example.com --role annotator --name Sam
email-digest users list
```

Use a company domain and an enabled user. Personal mail providers such as `gmail.com` are refused. `AUTH_MODE=dev` accepts a registered address locally. `AUTH_MODE=google` uses `GET /api/auth/google/start` and a registered `GET /api/auth/google/callback` with a matching sign-in state. Sessions use an HttpOnly cookie with `SESSION_TTL_HOURS` (12). Enable `SESSION_COOKIE_SECURE` over HTTPS.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/auth/config`, `POST /api/auth/login`, `POST /api/auth/logout` | Read sign-in mode, use `{"email":"ada@example.com"}` for local sign-in, or end the session. |
| `GET /api/me`, `PATCH /api/me` | Read the profile or change `language` to `en` or `zh-CN`. |
| `GET /api/users`, `POST /api/users/validate-email` | Admins list accounts or check company domain eligibility. |
| `POST /api/users`, `PATCH /api/users/{user_id}` | Admins add or re-enable an account, or update selected fields. Use `?create_only=true` to reject duplicates. |

The CLI equivalent of disabling a user is `email-digest users disable ada@example.com`. Disabling immediately ends sessions. An administrator cannot disable their own account or leave the system without an enabled administrator. Protected routes require a session. Viewers need department scopes to see mail. Annotators can read their profile, change their language and work on their current assignments. Department membership gives an annotator no additional access.

### Console read endpoints

Administrators and viewers can read authorized mail and reports. Each scope intersects its group, category and customer restrictions. Multiple scopes combine by union. A thread counts on each business date with kept customer mail. Unclassified threads default to medium priority when no result is available.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/overview` | Counts by category and priority, exclusions and a 14-day trend ending on `date`. |
| `GET /api/threads` | Paged list, filterable by date range, group, category, customer, priority, status, review, License intent and License status. |
| `GET /api/threads/{thread_id}` | Visible messages, retained original and cleaned content, group and exclusion information, category, raw scores and License decision when available. |
| `GET /api/digests/daily`, `GET /api/digests/weekly` | Build current views for `date` or the Monday specified by `week`. |

Forwarding starts from `GET /api/threads/{thread_id}/forwards/recipients` and `POST /api/threads/{thread_id}/forwards/preview`. Review the selection and resolved addresses before submitting with `POST /api/threads/{thread_id}/forwards`. Only visible originals with available attachments can be forwarded. Some requests require administrator approval.

### Console actions

The following operations require an administrator. Paged lists accept `page` and `page_size`.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/review`, `GET /api/jobs` | Review queued items and inspect worker jobs. |
| `GET /api/digests`, `GET /api/digests/{digest_id}` | Inspect issued digests, frozen rule and content, delivery status and recipients. |
| `POST /api/digests/{digest_id}/resend` | Create a new revision of the latest sent or failed digest under an eligible rule. The worker handles delivery. |
| `GET /api/exclusions`, `POST /api/exclusions/{exclusion_id}/restore` | Inspect exclusions or restore a message subject to annotation locks. |
| `POST /api/exclusions/{exclusion_id}/allow` | Restore the selected marketing message and propose allowing its sender or domain. Other mail still uses active filters. |
| `PUT /api/threads/{thread_id}/license` | Resolve a pending License review with the latest `message_id` and an `intent` of `activation`, `reset`, `trial`, `renew` or `unclassified`. |

The License review checks the current input, content restrictions and active policy. Refresh stale data before deciding. It leaves the platform category intact. Selecting an actionable intent can create a pending task. The Agent separately checks the customer, requested operation and approval.

### Labeling assignments

Run `alembic upgrade head` before assigning the `annotator` role. Administrators select eligible conversations from `GET /api/annotations/threads` and enabled annotators from `GET /api/users`. Each selected person receives a separate task for each conversation. An identical active assignment is skipped.

| Request | Behavior |
| --- | --- |
| `POST /api/annotations/assignments` | Admins send up to 100 thread IDs and up to 20 assignee IDs. Omit both batch fields for automatic naming, set `batch` for a custom name or set `batch_id` to append. Returns the new task IDs and the batch ID and name. |
| `PATCH /api/annotations/assignments/batches/{id}` | Admins send `{"name":"March review"}` to rename the batch. Task IDs and progress stay the same. |
| `GET /api/annotations/assignments` | Lists active tasks and available batches. Filter by `business_line`, `status`, `batch_id` or `batch` (name). Admins can also filter by `assignee_id`. Annotators see only their own tasks. |
| `GET /api/annotations/threads/{id}` | Admins receive the subject, retained messages with cleaned text and sender names, and model suggestions for the latest retained customer message. |
| `GET /api/annotations/assignments/{id}` | The assigned annotator receives the subject, retained messages with cleaned text and sender roles, model suggestions, label options and their own current choice. |
| `POST /api/annotations/assignments/{id}/label` | The assigned annotator submits a business label using the format below. A batch can contain both Platform and License results. |
| `POST /api/annotations/assignments/reassign` | Admins send `assignment_ids` and a new `assignee_id`. The previous grants end and prior votes retain their authors. The new tasks start unfinished. A duplicate or stale transfer rejects the whole request. |

For example, an administrator can assign two conversations to two annotators with this request body.

```json
{"thread_ids":[7,9],"assignee_ids":[2,3]}
```

The server suggests a name using the business date and the next daily sequence number. It checks availability again on submission. A duplicate custom name returns `409 annotation_batch_exists`. To add to batch 4, send `{"batch_id":4,"thread_ids":[9,11],"assignee_ids":[2]}`. An existing active task for the same person, batch and thread is skipped.

Both list endpoints accept `business_line=platform` or `business_line=license` as a filter on the current human decision. Each returns `result_counts` for the entire filtered set, grouped into `unlabeled`, `platform`, `license` and `disputed`. The conversation picker counts threads. The assignment list counts tasks, which stay unlabeled until their assignee submits a label. Unlabeled and disputed entries have a null `business_line`.

The list reports `total`, `labeled`, `reviewed`, `next_assignment_id` and `next_thread_id` across the filtered set, independent of pagination. Both next IDs are null when no unfinished tasks remain. A previous vote on the same thread can prefill a new task. Each task needs an explicit submission to count toward progress. Repeating the same choice and reason reuses the active vote. Review status follows the shared decision after submission. One reviewed conversation with two submitted assignments counts as two reviewed tasks for the administrator and one for each annotator.

The default task order puts unfinished work first. Use `order=assigned` for a stable sequence across submissions. In that order, `anchor=next` opens the page containing the first unfinished task. A numeric `anchor` opens the page containing that assignment ID. If the ID is outside the current user's filtered assignments, the server falls back to the next unfinished task or page one. Use the returned `page` for navigation.

Both detail endpoints return `predictions.platform` and `predictions.license`. Each is null or contains the model's `code`, per-category `scores` and `unit` (`probability` or `decision`). Decision scores can be negative or greater than one. An absent score stays absent. The lookup uses live predictions for the latest retained customer message and supports stored per-workflow outputs on older conversations. It excludes evaluation runs, previews, coordinated labels and manual corrections. Only a human business label affects the labeling queue.

### Field annotations

`GET /api/threads/{thread_id}/annotations` returns a visible thread's history. Choose `view=labels` for active business labels or `view=corrections` for other fields. Admins can use `GET /api/annotations/threads` for the labeling queue and `POST /api/threads/{thread_id}/annotations` to record a decision.

**Business label.** Use `is_license` to select the branch. A false value accepts an initial platform category code. A true value accepts one of the five License intents, including an explicit `unclassified`. Omit `action`. The sheet has its own conclusion and preserves non-License subtypes for negative training cases. Recording this label leaves the displayed classification and dispatch status unchanged.

```json
{"stage":"classification","field":"business_label","is_license":false,"value":"demo"}
```

**Category review.** Supply the displayed code with `action="accept"` or a different code with `action="correct"`. Copy `classification.updated_at` from the current thread detail. A conflicting or stale review returns `409 category_review_stale`. This example uses a placeholder timestamp.

```json
{"stage":"classification","field":"category","action":"accept","value":"quote_extend","expected_updated_at":"2026-11-12T02:31:00Z"}
```

| Stage | Fields |
| --- | --- |
| `parsing` | `group_ids`, `sender_kind`, `cleaned_body`, `customer` |
| `filtering` | `exclusion` (marketing, system notification or null to keep), `is_marketing` |
| `classification` | `business_label`, `category`, `needs_reply` |
| `summary` | `summary_en`, `summary_zh`, `ask` |
| `priority` | `priority` |

Only `group_ids`, `sender_kind`, `cleaned_body` and `exclusion` require a `message_id` on that thread. Other fields reject it. A marketing flag is separate from excluding a message. Reasons accept up to 1,000 characters and are cleaned of control and formatting characters. Treat reasons as sensitive even when they are omitted from model requests.

Each author holds one active revision per target field. New revisions supersede only that author's vote. A single vote or agreement across all votes yields `labeled`. Disagreement yields `disputed`. Admins can select an active revision with `POST /api/annotations/{annotation_id}/adjudicate` or withdraw an active annotation with `POST /api/annotations/{annotation_id}/revoke`. Inspect `review_status` and `is_final` before confirming.

A resolved field correction locks that field and records `annotation_override`. Accepting an unmodified category preserves the model confidence. Correcting it clears confidence and recalculates unlocked priority. Other review reasons and the raw model records survive. If a field loses its selected decision, its earlier baseline can be restored. Cleaning, sender and exclusion corrections may invalidate cached processing. Finalized digests do not change.

### Annotation confirmation and purpose isolation

A selected annotation needs a separate confirmation before training or evaluation. Admins can inspect pending decisions and confirm one or a batch. A refused batch leaves all requested assignments unchanged.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/annotations/pending` | Page through eligible decisions awaiting confirmation. |
| `POST /api/annotations/{annotation_id}/confirm` | Omit the body or use `{}` for automatic assignment. Request `{"purpose":"train"}` or `{"purpose":"eval"}` explicitly where allowed. |
| `POST /api/annotations/confirm-batch` | Supply `annotation_ids` (1–100 IDs) and optionally `purpose`. |
| `POST /api/annotations/{annotation_id}/unconfirm` | Withdraw the confirmation. The correction and permanent group assignment remain. |
| `GET /api/annotations/{annotation_id}/confirmations` | Read confirmation and invalidation history for a visible thread. |
| `GET /api/annotations/history-import` | Read frozen import counts, digests, model versions and historical baselines, or null before import. |
| `GET /api/annotations/export` | Download active, selected, confirmed **training** annotations as JSONL. |
| `POST /api/annotations/{annotation_id}/parsing-case` | Export a selected `cleaned_body` correction to a configured `PARSING_CASES_DIR`. Protect the generated message and expected result. |

[Similarity groups](app/learning/grouping_v1.py) match identifiers, exact fingerprints, masked templates and near-duplicate customer content. [Assignment](app/learning/partitions.py) works on independent groups across both lines. It targets about 20% held out per label, subject to training reserves, License coverage, fixed groups and protected historical cases. Unlabeled corrections have a deterministic fallback. A fixed assignment survives withdrawal, relabeling, new mail and expiry. A held-out group cannot be moved into training. Changed inputs may require reconfirmation.

The [training export](app/learning/operations.py) includes group, fold, old and new values, reason, subject and joined customer text. Restrict access and redact approved copies. Before offline training, join labels back to permitted time-ordered customer turns and transform them into the [required JSONL records](../../evals/classification/README.md#jsonl-输入). A joined text field does not preserve all message boundaries. Exclude protected platform cases from training. Keep eligible non-License negatives in the License population.

`model_prediction` captures a successful raw output and its version before coordination or manual changes. Inspect origin, input, workflow, scores and review reasons when comparing a prediction to a label. A training export alone cannot identify the rows used by a particular trained bundle.

### Training and evaluation conversations

All three read endpoints require `business_line=platform` or `business_line=license`. Administrators see all eligible conversations. Annotators see a conversation only while assigned to it and after submitting every active pass of their own. This rule applies before counting, searching and paging. Annotators receive no author names, review names, reasons or archive filenames.

| Request | Result |
| --- | --- |
| `GET /api/datasets/summary` | Current counts by category, usable text counts, distinct usable training groups or folds and remaining coverage gaps. |
| `GET /api/datasets/threads` | One row per conversation in `dataset=train\|eval\|pending\|isolated`. Optional filters include `category`, `review_status=labeled\|reviewed`, `usable=true\|false`, subject or exact ID in `q`, `page` and `page_size`. |
| `GET /api/datasets/threads/{thread_id}` | Retained cleaned messages, final decision, source, review, similarity group, membership and availability. A conversation outside the requested line or assignment scope returns 404. |

The current final human decision selects the category. An active confirmation selects its use. Unresolved disputes have no final label. A standalone platform category correction supplies no License label. A non-License business decision also contributes an **Unclassified** negative to License. Historical platform peers outside the fixed evaluation list stay isolated on the platform side.

Coverage requires usable customer input. Training counts distinct similarity groups for automatic platform categories and Unclassified, and distinct folds for License. Evaluation uses the saved input while it remains enabled, even when original mail has expired. Pending and isolated rows are outside both shares.

For evaluation links, pass `run_id` with optional `result=correct\|incorrect`, `expected` and `predicted`. Only saved platform results are currently available. License report links reserve these parameters and return no rows until License results are stored.

### Console settings

Admins edit a working copy. Processing changes create candidates. Send time, retention and recipient rules take effect independently. See the [settings defaults](../../.env.example).

| Endpoint | Purpose |
| --- | --- |
| `GET /api/settings/classification`, `PUT /api/settings/classification` | Read `active`, `working` and `defaults`. Submit both edited lines together as `workflows`. |
| `GET /api/settings/general`, `PATCH /api/settings/general` | Company domains, send time and four retention periods. Omit unchanged fields. Use null to restore an environment default. |
| `GET /api/settings/groups`, `POST /api/settings/groups`, `PATCH /api/settings/groups/{group_id}` | Read groups or manage their address, List-Id, name and enabled state. Signed-in viewers can also read the group list. |
| `GET /api/categories`, `GET /api/settings/priorities`, `PUT /api/settings/priorities/{category}` | Inspect categories and manage priority defaults. Saved changes leave existing classifications intact. |
| `GET /api/settings/recipient-rules`, `POST /api/settings/recipient-rules`, `PATCH /api/settings/recipient-rules/{rule_id}`, `DELETE /api/settings/recipient-rules/{rule_id}` | Select period, groups, categories, customers, recipients, language, skip-empty behavior and enabled state. Disable rules with issued digests. |
| `GET /api/settings/filters`, `POST /api/settings/filters`, `PATCH /api/settings/filters/{entry_id}`, `DELETE /api/settings/filters/{entry_id}` | Environment entries are read-only. Add allow or block rules for senders and domains. Keywords can only block. |

[Workflow validation](app/pipeline/workflow_config.py) applies independently to `platform` and `license`. `single` uses one model. `fallback` has a second model for failures. `top3` needs a second model able to choose from supplied labels. `vote` needs three distinct models. Configure each line's review set and thresholds separately. Platform fit defaults to 0.70. Use License decision thresholds for the trained model and separate probability thresholds for probability-based providers.

### Effective processing configurations

`pipeline_version` records prompt instructions, category descriptions and cleaning rules. `effective_config` includes the pipeline, classification workflows, mappings, filters, priority, model and evaluation parameters and digest-loop settings. Canonical JSON and SHA-256 identify immutable snapshots. Credentials stay outside the snapshot. Inspect the ID and hash on a result to trace its origin.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/configs` | Inspect active and candidate versions. The first read may initialize the baseline. |
| `GET /api/configs/diff`, `GET /api/configs/history` | Compare current and candidate settings, or pass `base_id` and `target_id` to the diff. Inspect prior decisions. |
| `POST /api/configs/candidates/from-settings` | Capture the working copy and applicable file or environment changes for review. |
| `POST /api/configs/activate` | Submit `baseline_run_id` and `candidate_run_id`. Include `signature` when the gate requires one. |
| `POST /api/configs/rollback`, `POST /api/configs/discard` | Restore a previous `effective_config_id` or drop the candidate. Inspect `unresolved` differences such as environment overrides and rule files. |

The next processing run reads the active version. Old snapshots retain original fields and hashes for audit. The example library and Jev client have been removed. Runtime conversion ignores retired fields and resolves missing workflows to the default trained pair. Keep the required artifact versions available for rollback.

### Independent classifier evaluation

All routes below require an administrator. Configure `CLASSIFICATION_URL` and share the private `/data/model-bundles` directory between the API (writable) and classifier (read-only). Compose configures this volume. Back it up with the database to retain registered models across deployments. On a non-Compose installation set `MODEL_BUNDLE_DIR` on each service to its mount path.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/model-bundles` | Send the raw fitted `.npz` as `application/octet-stream` (up to 256 MiB). Pass `business_line`, `training_export_id`, timezone-aware `trained_at` and optional `expected_sha256` in the query. The response includes the model SHA-256 and `training_verified`. |
| `GET /api/model-bundles` | List versions for `business_line=platform` or `license`, optionally filtered by `training_export_id`. |
| `GET /api/model-evaluations/estimate` | Pass `business_line` to check the dataset version, exclusions, eligible count, classifier configuration and defaults. |
| `POST /api/model-evaluations` | Submit `business_line`, `bundle_id` and the preview's `dataset_version` as JSON. Optionally override `batch_size` (1–1,000) and `concurrency` (1–32). A stale version, empty population or duplicate running job yields HTTP 409. |
| `GET /api/model-evaluations` | List runs by `business_line`, optionally filtered by `bundle_id` and `dataset_version`. |
| `GET /api/model-evaluations/{id}` | Check progress, attempt, batch counts and failure reason. The complete [workflow report](../../Docs/architecture.md#independent-model-evaluation) appears only at completion. |
| `GET /api/model-evaluations/{id}/items` | Page through pinned labels, predictions and exclusions. Filter by `batch_number` or `outcome` (`excluded`, `pending`, `failed` or `succeeded`). |
| `POST /api/model-evaluations/{id}/cancel`, `POST /api/model-evaluations/{id}/resume` | Cancel a running job, or resume unfinished cases after failure, cancellation or an API restart. These actions reuse the pinned configuration and take no body. |

The console's single API process owns the background runner. Restarting it marks running evaluations interrupted. Each completed wave persists its successful predictions. Model evaluations use the local classifier exclusively and never submit release evidence.

### Configuration evaluation and reprocessing

Both release screens split the selection into chunks of `BATCH_SIZE` (default 50, maximum 1,000). Reprocessing and clients that omit `multiple_batches` retain the single-batch limit. `BATCH_CONCURRENCY` limits simultaneous work (default 1, maximum 32). Estimates return `uses_token_budget` for the selected snapshot. A real summary service requires budget for the entire run. Simulated summaries incur no token charge. Check `allowed`, `reason` and the returned job status. A refused job may already be finished in the initial response.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/evaluations/estimate`, `POST /api/evaluations` | Send `target` (`active` or `candidate`), `multiple_batches=true` and the displayed `effective_config_id` in the estimate query and the run's JSON body. A changed configuration returns HTTP 409. |
| `GET /api/evaluations`, `GET /api/evaluations/comparison` | Inspect recorded runs and the comparison of the latest active and candidate runs. |
| `GET /api/reprocess/estimate`, `POST /api/reprocess` | Use `date_from` and `date_to` as query parameters for the estimate and JSON fields for the job. Review changes against the active version. |
| `GET /api/reprocess/proposals`, `POST /api/reprocess/proposals/{proposal_id}/apply`, `POST /api/reprocess/proposals/{proposal_id}/discard` | Inspect field differences, apply a fresh proposal subject to locks, or discard it. |
| `GET /api/batch-jobs`, `GET /api/batch-jobs/{job_id}`, `POST /api/batch-jobs/{job_id}/cancel` | Inspect job progress or request cancellation. |
| `GET /api/metrics/operations`, `GET /api/metrics/trend` | Review operational signals and trends alongside evaluation results. |

Evaluation selects confirmed, enabled cases with usable text. The estimate counts distinct inputs in `conversations` and reports `platform_cases` and `license_cases` separately. Shared inputs run both workflows once. Cases without a platform target skip the platform model and summary. Only workflows that can use a real model need a token budget.

Platform metrics stay on the run and supply the [release gate](../../Docs/architecture.md#console-evaluation-and-release-gate). A completed run can also expose `license_report`, with a five-label matrix, four-class macro F1, error counts, dataset version and the number of shared inputs. A missing report is null. A supplemental report records its own timestamp and leaves the original run and batch counters intact. The comparison adds `license_reference` only when a single F94 classifier matches the archived bundle, and identifies the matching configuration IDs. Only compare License changes across matching dataset versions.

Neither evaluation nor a reprocessing preview changes live classifications or creates License tasks. Individual predictions can survive cancellation. Only completed runs publish scores. Reprocessing requires an explicit application step. A finalized digest stays fixed.

### Mined suggestions

The worker mines active, confirmed training corrections with a 30-day lookback and at least three supporting conversations by default. Filter and category votes require 80% agreement. Held-out samples, withdrawals and inactive revisions cannot supply evidence. `SUGGESTION_LOOKBACK_DAYS`, `SUGGESTION_MIN_SUPPORT` and `SUGGESTION_MIN_AGREEMENT` control those thresholds.

- `domain_filter` proposes a marketing block or allow entry. System notifications do not count as advertising votes.
- `category_hint` suggests a weak sender or domain preference based on repeated corrections.
- `cleaning_rule` suggests a literal disclaimer start from repeated tail removals. Identifiers are checked before reuse.
- `distinction` proposes editable guidance for a confused category pair. Annotation reasons remain separate from instructions.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/suggestions`, `GET /api/suggestions/{suggestion_id}` | Inspect support and evidence references to annotations, confirmations and threads. |
| `POST /api/suggestions/mine` | Run mining now and inspect created, refreshed and stale counts. |
| `POST /api/suggestions/{suggestion_id}/accept` | Recheck evidence, optionally record a note or edit a distinction rule, and prepare candidate changes. |
| `POST /api/suggestions/{suggestion_id}/reject`, `POST /api/suggestions/{suggestion_id}/revoke` | Reject a proposal or revoke an accepted decision. Inspect the resulting working copy and differences before activation. |

Equivalent runs reuse proposal identities. Review outdated evidence and domain conflicts before retrying. Mining uses local rules and never activates changes by itself.

## Conventions

Log records use JSON by default. The response includes `X-Request-ID` for correlation with request logs. Errors carry a code such as `{"error":{"code":"not_found"}}` and optional validation details. The console translates the codes defined in [the error module](app/core/errors.py). Environment variables take precedence over the repository root `.env`.
