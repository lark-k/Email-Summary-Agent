# Email Summary Agent architecture

English | [简体中文](architecture.zh-CN.md) | [Quick start](../README.md#quick-start)

## System boundaries

The console follows a customer conversation from the first message to a decision, a summary and, where applicable, a License request. The platform answers **what the conversation is about**. The License workflow answers **whether a specific action is requested**. An operator can inspect both predictions, the displayed category, the human decision and the Agent receipt separately.

| Environment | Ingestion and delivery | Classification and summary | External effects |
| --- | --- | --- | --- |
| Fresh local demo | Imported files and local outbox | Keyword decisions and simulated bilingual summary | No mailbox or Agent calls |
| Local models | Same file pipeline | Hash-verified platform and License bundles. The summary provider is independent. | A pending License decision does not by itself connect an Agent |
| [Integration lab](../integrations/license-lab/README.md) | Isolated file data and test users | Both trained models and a simulated summary | Only eligible synthetic cases can lead to approved changes in the test database |
| Workspace deployment | Authorized Gmail collector and sender | Explicitly verified active workflows and approved summary provider | Mailbox acceptance is pending. The lab bridge refuses Gmail traffic. |

## Pipeline

```mermaid
flowchart TD
    Source["Imported files or Gmail"] --> Ingest["Normalize, deduplicate and assign groups"]
    Ingest --> Thread["Assemble conversation and filter each message"]
    Thread -->|Excluded| Excluded["Record exclusion and reason"]
    Thread -->|Kept| Input["Clean customer messages in time order"]
    Input --> Platform["Platform topic and raw probabilities"]
    Input --> License["License intent and decision scores"]
    Platform --> History[("Original predictions")]
    License --> History
    Platform --> Category["Choose displayed category under coordination rules"]
    License -->|Eligible evidence| Category
    License --> Routing["Check intent, review flags and freshness"]
    Routing -->|Uncertain| Review["Human verification"]
    Routing -->|Eligible| Task["Deduplicated local task"]
    Task -->|Lab only| Agent["Agent diagnosis or proposal"]
    Agent -->|Receipt| Console["Console and audit history"]
    Category --> Summary["Bilingual summary and rule-based priority"]
    Summary --> Console
    Summary --> Digest["Daily and weekly digests"]
    History --> Console
    Review --> Console
    Excluded --> Console
```

The API serves the console and starts requested evaluation or reprocessing jobs. A separate worker schedules sync, classification, dispatch where enabled, delivery, suggestion mining and retention. PostgreSQL holds source identities, processing results and audit history. The optional classifier container has no published port, mail credentials or database connection.

## Running without a real mailbox

Use the [root instructions](../README.md#quick-start) to register groups before the first run. Registering a group after a snapshot exists creates a candidate. The initial file demo requires `MAIL_SOURCE=file`, `LLM_PROVIDER=fake` and no classification URL. The offline License result is unclassified. A successful demo checks the plumbing and cannot establish the accuracy of a trained bundle.

For trained inference follow [the classifier setup](../evals/classification/README.md#平台在线推理). On the Compose network the API and worker use `CLASSIFICATION_URL=http://classifiers:8090`. The service validates the requested SHA-256 against `<digest>.npz` or the fallback `platform.npz` / `license.npz` and returns the requested version. Wrong files, missing models and invalid output fail the affected prediction. A CPU fallback changes the device, never the requested model version.

## Real summaries on a server

Keep the platform and License classifiers local. The summary service takes the decided category and writes English and Chinese summaries, a suggested customer name, the request and business signals. Independent bundle scoring stays local. Configuration evaluations and reprocessing run the summary step and can send mail fields to the provider and consume tokens.

1. Configure the API and worker with the same `LLM_PROVIDER=openai`, `LLM_REQUIRE_REAL=true`, `LLM_BASE_URL=https://api.deepseek.com`, `LLM_MODEL=deepseek-flash` and a valid `LLM_API_KEY`. Keep the key outside the repository. Set `LLM_DAILY_TOKEN_LIMIT` to the approved allowance. Real summaries are required by default for Gmail ingestion or delivery. Set the flag explicitly for production file imports.
2. After migrations, run `docker compose run --rm api email-digest check-summary` before starting normal jobs. It reads the active snapshot or fresh deployment defaults without capturing a baseline, reading mail or calling the model. The check and production startup reject missing credentials, simulated summaries and mismatched endpoints. On the official DeepSeek endpoint, older snapshots naming `deepseek-chat` use non-thinking `deepseek-flash` while retaining their stored contents and hashes.
3. Only for a database restored from an offline deployment, finish pending changes and jobs before migration. On the stopped server copy, replace `ID` with the active configuration number reported above and run `docker compose run --rm api email-digest enable-real-summaries --from-config ID`. Both workflows must already use fitted local classifiers. The command changes only summary parameters, records an activation and retains the original snapshot. It never recomputes mail or delivers a digest. Repeat the configuration check.
4. Run `docker compose run --rm api email-digest check-summary --live` and check for `Bilingual summary OK` and the serving model. The request uses one synthetic quote inquiry, follows normal retry and budget rules, and records usage. It reads no stored mail and triggers no delivery or dispatch. An invalid response, exhausted budget or provider error fails the check. Start regular services after verification.

## Ingestion

The file connector reads `.eml` and `.mbox`. It builds threads from `Message-ID`, `In-Reply-To` and `References`. Gmail supplies `threadId`, `historyId`, labels and `internalDate`. Both sources use the same downstream processing. A repeated message is deduplicated and can retain several group memberships. The collector ignores the digest sender and messages bearing `X-Email-Digest-Agent` to prevent loops.

Group matching starts with `List-Id`, then the group addresses in To and Cc. Inspect unknown groups before relying on group-scoped reporting. A new customer message opens or reopens a conversation. Internal senders are recognized by company domain. Their replies update status without adding customer turns. The console distinguishes new, in-progress, replied and reopened conversations.

### Gmail connection configuration and acceptance

1. Enable the Gmail API and choose a collector subscribed to **each email** in every relevant Group. Record the group addresses, actual `List-Id` headers, company domains, time zone, digest sender, approved recipients and a sender mailbox. Prefer separate collector and sender identities.
2. Use separate [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes). The collector requests `https://www.googleapis.com/auth/gmail.readonly` and the sender requests `https://www.googleapis.com/auth/gmail.send`. With `GMAIL_AUTH=service_account`, have a Workspace administrator authorize [domain-wide delegation](https://developers.google.com/identity/protocols/oauth2/service-account#delegatingauthority). Mount the key read-only at `GOOGLE_SERVICE_ACCOUNT_FILE` in each process that needs it. Set `GMAIL_COLLECTOR_USER` and `GMAIL_SENDER_USER`.
3. With `GMAIL_AUTH=oauth`, provision the two accounts' refresh tokens separately, the client credentials and a stable `GOOGLE_TOKEN_KEY` for encryption. Refresh failures require repair. Console sign-in uses its own allowlist of enabled users, company domains, `AUTH_MODE=google`, the registered callback (default `/api/auth/google/callback`), HTTPS and secure cookies. Signing in does not grant mailbox access.
4. In an approved test environment, check group attribution, duplicate handling, time boundaries, restricted content and sender-loop prevention. `email-digest gmail check` requires both `MAIL_SOURCE=gmail` and `EMAIL_SENDER=gmail`. **It makes live permission probes, attempts a test send and exercises history recovery against the database.** Review [the probe](../apps/api/app/connectors/gmail_check.py) and its test destination `digest-agent@example.com` before use. Keep routine delivery off until the sender, negative permission tests and recipients are verified.
5. Use `email-digest gmail status` to monitor sync. Initial listing covers seven days by default. Later syncs use `history.list`. An [expired history ID](https://developers.google.com/workspace/gmail/api/guides/sync) requires relisting. This connector restarts from the last success with 15 minutes of overlap. Check coverage and backfill larger gaps. Page/time limits pause the job for the next sync. Compare redacted Gmail fixtures to local threading and review new, independent business mail before accepting results.

The application does not label, move or delete received Gmail messages. Live mailbox checks and external model calls require separately approved data and credentials.

## Filtering and cleaning

Detect bounces, auto-replies and system notifications separately from marketing. Spam and promotion labels, bulk headers and blocklists can exclude mail. An allowlist bypasses marketing rules only. An exclusion records a reason and can be reviewed or restored. A possible marketing signal on a retained conversation is a separate review flag.

Cleaning converts HTML, removes recognized reply history, signatures and disclaimers, and bounds the text. Attachment contents are not parsed. Both classifiers see retained, non-excluded customer turns in order. Missing cleaning output delays processing. Missing older bodies flag incomplete history. `CLASSIFICATION_MAX_MESSAGES` limits the summary window, while each trained classifier applies its own input rules.

## Classification and priority

### Platform classification from first contact through follow-ups

The [platform model](../evals/classification/platform/models.py) uses a frozen multilingual E5 encoder and Laya alongside lexical, action and attachment cues. Support vector machines and ridge regression provide scores. Logistic regression estimates business fit. The ensemble averages 20 calibrated predictions. The 12 business probabilities sum to 1. Unclassified is a separate decision based on fit and evidence.

| Categories in the initial catalog | Stable codes | Eligible for automatic platform acceptance |
| --- | --- | --- |
| Other desktop and enterprise support | `tech_support_others_desktop`, `tech_support_others_enterprise` | Yes |
| Renewal and new-purchase invoices | `invoice_extend`, `invoice_new` | Yes |
| Renewal and new-purchase quotes | `quote_extend`, `quote_new` | Yes |
| General inquiry and product demo | `inquiry`, `demo` | Yes |
| Reset, activation, other app support and new free trial | `tech_support_reset`, `tech_support_activation`, `tech_support_others_app`, `free_trial_new` | Require other evidence or review |
| Unclassified | `unclassified` | Abstain, with review or sampling |

The catalog and business priorities are editable. Adding a category does not teach the pinned bundle a new output. The console displays up to three leading **original** business probabilities. A later rule can retain an earlier category, abstain or select a coordinated category without reordering those scores.

- **First contact.** The [selected policy](../evals/classification/platform/config.json) uses a 0.70 business-fit threshold plus category-specific evidence. The workflow can tighten acceptance with per-category thresholds or require review. Very low matches use a repeatable 5% audit sample by default. Other insufficient evidence goes to review.
- **Customer replies.** Each [transition](../evals/classification/platform/followup.py) sees only the available prefix. The classifier considers up to ten recent customer turns. A move from review to automatic acceptance needs a lead of at least 15 percentage points and a top score of at least 50% (72% for inquiry, quotes and demo), plus evidence checks. Switching one automatic class to another needs at least 65%, a 20-point lead and corroboration. Simple thanks do not trigger a switch. A weak challenge can retain the prior class, while another conflict after a switch goes to review.
- **Human decisions.** Accepting the current category preserves its scores. Correcting it clears its confidence. A category lock protects it from later automatic changes. Original predictions remain available for comparison.

### License intent and specialist checks

The [License model](../evals/classification/license/train.py) scores five outcomes together using local multilingual E5, wording, action and sequence features. One group of one-vs-rest logistic regressions uses base features and another adds context. Their scaled decisions have equal weight. **These are unbounded decision scores.** A platform probability threshold has no meaning on this scale.

| Intent | Meaning | Example check |
| --- | --- | --- |
| `activation` | An existing key or activation fails | Distinguish a fault from a general installation question. |
| `reset` | Release a device or license binding | A password reset or unspecified target needs review. |
| `trial` | Start a new trial | Check for a later purchase or price-only request. |
| `renew` | Extend an existing entitlement | An invoice or billing ambiguity needs verification. |
| `unclassified` | No clear request for these four actions | No dispatch. This also covers ordinary non-License mail. |

The [routing rules](../evals/classification/license/routing.py) check close pairs only when the base model's top two and the current candidate match the pair. The renewal-versus-unclassified cutoff is −0.50, the trial cutoff is 0, and a tie preserves the decision. The rules then examine reply order and specialist evidence for pricing, technical and billing ambiguities. A specialist supports its target when the mean of its two decision scores exceeds 0. Thresholds, incomplete history and forced review can still prevent dispatch.

### Independent configuration and coordination

Each workflow has its own ordered models, versions, strategy, thresholds and forced-review labels. The console reads and saves these through `/api/settings/classification`. A single model is the default. Fallback calls the second model on failure. Top-three review gives the first model's shortlist to a second, label-configurable model and flags disagreement. Three-model voting requires a majority. A frozen bundle uses its hash and fixed features. Optional local GLiNER and configured language-model workflows have different prerequisites. Probability thresholds for those License workflows are separate from the trained bundle's decision thresholds.

[Coordination](../apps/api/app/pipeline/coordination.py) may map an eligible activation, reset or trial to its exact platform equivalent. Renewal has no unique mapping. Live coordination checks the same message and configuration, complete history, enabled target, thresholds, competing business evidence and outstanding review reasons. A manually reviewed License decision does not automatically rewrite the platform category. The platform category never creates or vetoes a License request.

For example, an explicit new trial can resolve a tentative platform result. A separately supported quote or invoice stays visible. When coordination changes the category, confidence is empty because there is no calibrated probability for the combined decision. The original probabilities remain visible. Coordination can clear a sole insufficient-evidence flag for the resolved category. Independent flags such as possible marketing remain.

The summary client receives the chosen category and the recent customer window. It produces both languages, customer suggestion, request and signals. Priority starts with the category default (medium initially). Optional boosts raise it one level, capped at high. A manual override wins.

### Dispatch, receipts and retries

A failed License call records `failed` for retry. Reasons produce `review`. A clear unclassified decision gives `not_dispatched`. Only a clear actionable intent can create or reuse a `pending` task. A human verifies the latest message and the current License policy before resolving a review. Superseded pending work is held. A new model deployment alone never dispatches old mail.

The worker enables [the lab transport](../apps/api/app/pipeline/dispatch.py) only for file input, file delivery, dev login, the internal lab address and a nonempty token. It checks restrictions, customer assignment, retained messages and request identity. Retries reuse a request key. Replies concerning the same request normally reuse its task. A distinct operation or a clarification can require a fresh check.

The Agent accepts `POST /v1/requests` and exposes receipts at `GET /v1/requests/{request_id}`. The worker scans every 15 seconds and polls outstanding receipts at intervals of at least 20 seconds. Transient errors back off from 10 seconds to 15 minutes. Invalid or conflicting requests require verification. **Dispatched means received.** An Agent can diagnose, request clarification or stage a proposal. A reviewer must explicitly approve a test change. Only the execution receipt confirms completion.

To inspect an existing [lab](../integrations/license-lab/README.md#演示已有结果), open a synthetic request on port 18182, follow its conversation to 18180 and compare the ticket, state and original scores. Follow the detail link back to the proposal. Check the contact, product, authorization, target and requested action before any approval. Viewing a receipt requires no write. Historical replay permits read-only matching.

## Continuous improvement

### What can be annotated

The system stores three distinct records. A `model_prediction` captures a successful platform or License call **before** coordination, summarization or a human edit. It identifies the input message or confirmation, source (`live`, `eval` or `reprocess`), configuration, model version, label, scores, automatic decision and reasons. An `annotation` is one person's revision. An `annotation_decision` identifies the selected revision and review state. A missing historical prediction cannot be reconstructed from the current label.

Different people can independently label the same conversation. A new answer from the same person supersedes their prior vote. Agreement on the value and License designation selects a conclusion. Disagreement remains disputed until adjudicated. The business-label sheet keeps its conclusion separate from both classifiers. For a non-License conversation, preserve its platform category and the subtype of the License negative. Preserve a human's explicit License-unclassified choice separately.

Field corrections can cover group assignment, customer/sender identity, cleaning, exclusion, marketing, category, reply need, priority, summaries and request. A resolved correction updates and locks the affected field. Review changes can restore a baseline. A cleaning or sender correction can invalidate cached processing. Finalized digests remain unchanged. See [annotation APIs](../apps/api/README.md#field-annotations).

### Annotation confirmation and data isolation

Confirming a label for use is a separate action. The [grouping rules](../apps/api/app/learning/grouping_v1.py) compare message and thread identifiers, exact fingerprints, templates with identifiers masked, and similar normalized customer text. Near matches require at least 48 characters and a five-character shingle Jaccard similarity of 0.85 or more. Both lines share the [group assignment](../apps/api/app/learning/partitions.py). Automatic splitting targets about 20% of independent groups per label for evaluation. Existing assignments take precedence. Where feasible, preserve at least 3 License training groups per label across folds and 5 groups per platform label. The resulting conversation counts can differ from a fixed ratio.

- `train` supplies eligible confirmed corrections for suggestion mining and offline training. Administrators can download [per-workflow JSONL](../evals/classification/README.md#jsonl-输入) from **Training & evaluation → Training exports**. The file preserves the opening and the most recent customer turns within `EVAL_MAX_MESSAGES`.
- `eval` freezes input and labels for evaluation. The default limit is three cleaned customer messages and 2,000 characters. Historical import keeps the opening when available. Cases lacking customer text stay isolated and cannot contribute a body-based score. Revoking a confirmation, relabeling or expiring the body does not make a held-out group eligible for training. Permanent fingerprints protect against reintroduction.

The [historical import](../integrations/license-lab/README.md#一次性导入历史人工标注) consolidated 3,846 annotated conversations into 3,480 similarity groups. This is an import snapshot. The following rows overlap and must never be added together.

| Population | Training (with text) | Held out (with text) | Extra isolation |
| --- | ---: | ---: | ---: |
| Platform, 2,839 non-License conversations | 2,252 (1,963) | 521 (492) | 66 |
| License, all 3,846 conversations | 3,053 (2,432) | 793 (678) | 0 |

The platform preserves its fixed list of 521. Other platform conversations in protected groups stay outside both platform partitions. License includes platform cases as negative examples of dispatch. Filtering the database solely by `business_line=license` would omit them. The 678 usable License cases comprise 138 actionable requests and 540 unclassified cases. Inspect `GET /api/annotations/history-import` for import counts and historical baselines. Current reviews can change independently.

### Configuration and rollback

The worker mines eligible training corrections for filter, category, cleaning and wording suggestions. Support defaults to three conversations in 30 days, with 80% agreement where voting applies. Accepting a suggestion affects a candidate. Administrators compare the candidate to the active snapshot before activation.

A `pipeline_version` pins prompts, category descriptions and cleaning rules. An immutable `effective_config` includes that pipeline, both workflows, Group and company mappings, filters, priorities, model settings, evaluation tolerances and digest-loop handling. Credentials remain outside the snapshot. Results reference the ID and content hash. The next processing run uses the newly activated version. Rollback selects a previous snapshot, preserves results and reports working-copy differences it cannot restore, such as environment and file values.

The example library, retrieval jobs, vector updates, example management and Jev client have been retired. No active configuration depends on an example set or a Jev credential. Earlier JSON and hashes remain unchanged. The runtime ignores retired fields and supplies the default trained pair when a snapshot lacks `workflows`. Restoring that snapshot still requires the matching inference service. File mode with a configured service may upgrade untouched demo defaults while preserving explicit edits. Gmail does not perform this local upgrade.

**Before upgrading an old database**, preserve a backup if derived text or membership must be retained. The [migration](../apps/api/app/models/migrations/versions/20261223_04dc32a2eeca_retire_example_library.py) stops for unexpired examples under an active legal hold. Database downgrade recreates empty structures only. The PostgreSQL image still supports older migrations. Frozen model features in private bundles are independent of the retired store.

### Disagreements and training files

The comparison uses each conversation's latest recorded prediction for the workflow, optionally within a selected version. It follows merged mail and confirmation records. Only resolved labels count. Platform decisions supply negative License examples with an explicit `unclassified` target and the platform subtype. A platform-only correction carries no License judgment. Missing predictions leave training eligibility unchanged.

The preview and file share the same selection. Filters narrow the checklist only. `POST /api/datasets/training-exports` accepts a `business_line` of `platform` or `license`. Eligible disagreements appear first, then other eligible rows, in conversation ID order within each group. The file SHA-256 identifies the data version. Each batch retains the selection, file positions and exclusions without copying subjects or bodies. A new download of a previous batch requires the original confirmations, eligible inputs and matching file digest. A batch establishes file membership. Verify actual training use against model records.

### Offline training and evaluation

Use the [training guide](../evals/classification/README.md) for runnable examples. Work on approved training groups only. Keep near duplicates in the same fold. Use cross-validation to choose a configuration, fit the final bundle on the permitted training population, then evaluate a frozen version on a separate holdout. A historical model can have seen conversations later reserved for testing. Check training provenance before claiming independent results.

| Report | Population and denominator | What to compare |
| --- | --- | --- |
| Platform | The opening and the latest decision on the same conversations. Business coverage is the share of true business cases accepted automatically, including mistakes. | Per-class precision, recall and F1 among automatic decisions and on the full population with abstentions counted as unclassified. Show coverage, review load and changes after follow-ups. |
| License | All eligible conversations, including non-License mail. Macro F1 weights the four actionable classes equally. | Correct dispatch, wrong action and missed requests partition actual requests. False dispatch counts an action on an unclassified case. Report that count against all actual negatives. |

For each run, keep the code revision, data and fold versions, sample counts, exclusions, model hashes, rules and output JSON. Plot the per-class results side by side with the baseline, label the denominators and show the main error pairs from authorized case-level data. Keep synthetic checks, cross-validation, frozen holdouts and coordinated category results separate. See the [report template](../evals/classification/README.md#每轮评测报告).

### Independent model evaluation

**Active models** reads the effective configuration. A model needs no training export to appear here. The console shows imported five-fold results only when the workflow and full model SHA-256 match. Historical scores stay outside version rankings and release decisions.

1. In **Training & evaluation → Model evaluation**, administrators select a workflow and register a [fitted bundle](../evals/classification/README.md#登记与评测参数包), its training export and training time. The API computes the file SHA-256. The local classifier checks the task, format, settings and fitted parameters. The embedded training digest must match the export. The console marks the source as admin-declared for older bundles without that digest.
2. Check the population and exclusions before starting. Platform uses its evaluation set. License includes unclassified negatives. A start pins the model, scoring protocol, labels, input hashes, order and batch boundaries. An outdated preview or empty set prevents the run. Only the selected classifier runs. Live decisions stay intact and no summaries or License tasks are generated.
3. Batches run in sequence with per-run controls for size and concurrency (defaults 50 and 1). Each wave saves successful predictions and any failures. An API restart marks running jobs interrupted. Open **Run history** to resume unfinished cases. A changed, withdrawn or restricted input blocks that case. The original selection stays fixed.
4. Once all cases succeed, the [scorer](../apps/api/app/learning/model_scoring.py) aggregates all individual decisions. Platform reports business coverage, automatic F1 and full F1 at first contact and after follow-ups. Full F1 treats abstentions as unclassified. License macro F1 covers the four actionable classes. Negatives contribute to the confusion matrix and false dispatches. Download the JSON for class metrics and matrices with expected labels in rows and predictions in columns. Compare bundles using the same workflow, evaluation set version and scoring protocol.

5. **Versions** uses the most recent completed report per bundle for the same workflow, dataset and scoring protocol. To repeat a previous dataset, choose its version before starting. All original cases must still be available and unchanged. Click a class or confusion cell to inspect its labels, predictions and scores at evaluation time. A restricted conversation cannot be reopened.
6. Pair a platform report with a License report to replay the coordination rules of the displayed configuration. Only identical, still eligible inputs with the same case and confirmation are included. The view lists exclusions, including older reports without the required platform evidence. It runs no inference and does not authorize release.
7. An administrator can propose one registered model from a completed report if no other changes are pending. The selected workflow uses that single model. Its thresholds and review settings, the other workflow and all unrelated configuration are preserved. After the gate and confirmation, the administrator can undo the last model change and verify the restored configuration hash.

### Console evaluation and release gate

1. Estimate the run with `GET /api/evaluations/estimate?target=active` or select `candidate`. The runner selects enabled cases with confirmed evaluation use and usable customer input. A shared case counts once toward progress. For example, 492 platform cases with negative License labels plus 186 License-only cases give 678 inputs. The default `BATCH_SIZE` of 50 gives 14 batches with 28 cases in the last batch. Both release screens pin the displayed `effective_config_id` and request `multiple_batches=true` for the estimate and the run. `BATCH_CONCURRENCY` controls parallel work within a batch. The default single-batch API and reprocessing still limit the whole job to `BATCH_SIZE`.
2. `POST /api/evaluations` runs both classifiers and the configured summary step on platform cases. License-only cases run just the License classifier. The daily budget covers real summaries and any configured external adjudicators. Local License-only cases need no summary tokens. A preview leaves live results and dispatch queues unchanged. Only complete runs publish scores. Individual predictions can survive interruption.
   - The [platform scorer](../apps/api/app/learning/metrics.py) compares coordinated categories with expected labels. It reports a confusion matrix, per-class recall, macro F1 over the union of predicted and expected labels, and the fraction of genuine mail incorrectly marked as ads.
   - The [License scorer](../apps/api/app/learning/history_baselines.py) uses explicit License labels. The matrix and accuracy include unclassified cases. Macro F1 weights activation, reset, trial and renewal equally. Without positive cases, only false positives can be assessed and macro F1 stays blank. The separate `eval_license_report` stores the cohort version, shared count, supplement flag and matrix. A missing historical report stays unavailable. A replay may differ from historical cross-validation in its cohort, inputs and method. The console includes a historical reference only for a single F94 model whose digest matches the archive.
3. `GET /api/evaluations/comparison` compares the latest runs for active and candidate versions. Both must cover the same case IDs and summary model settings, with results from both classifiers. Missing evidence makes the runs incomparable. Under the [gate](../apps/api/app/learning/gate.py), higher ad false positives or an available parsing score below 100% or worse than baseline block release. Missing parsing data is reported as unknown. Run [parsing regressions](../evals/parsing/README.md) separately.
4. Default thresholds require at least 20 cases for each represented expected category and any new category. Sparse data or unavailable macro F1 requires a signature. With enough evidence, the gate fails if macro F1 drops by more than 1 percentage point or recall in a covered class drops by more than 3 points. A License workflow change requires a signature even after a passing platform comparison. Failed or incomparable runs cannot be signed through.

Independent scores live in `model_evaluation`. The gate reads only configuration runs in `eval_run`. Weekly correction and review trends measure operations.

## Daily and weekly digests

Business time uses the source message date in `TIMEZONE` (default `Asia/Shanghai`). The 08:00 daily job covers the preceding calendar day. Monday's weekly report covers the previous Monday through Sunday. The worker syncs and drains pending classification first. A timeout (default 30 minutes) stops the send for investigation and manual retry.

Recipient rules select groups, categories, customers, language and recipients. Daily items show priority, category, customer, subject, summary, request, status and a console link. Weekly reports use stored summaries for volume changes and unanswered high-priority mail. Messages arriving after finalization can appear as late additions. The original To and Cc differ from the delivery recipient list.

The finalized content and rule snapshot are fixed for each period, rule and revision. Retries reuse each recipient's delivery record. An explicit new revision permits another send. File mode writes to an outbox. Gmail acceptance records a message ID without guaranteeing inbox delivery.

## Reliability and access

- [API and worker](../apps/api/README.md) share PostgreSQL through SQLAlchemy. Alembic migrations precede FastAPI and scheduled jobs. APScheduler uses job locks. Check job counts, timings, failures and configured alerts. Eligible job retries back off by 2, 4 and 8 minutes. Fix missing assets, invalid credentials or exhausted budgets before replaying pending work.
- Date-range reprocessing bypasses the conversation cache. Review proposed field changes before applying them. Application checks freshness and respects human locks. A preview neither dispatches License tasks nor resends a finalized digest.
- The [console](../apps/web/README.md) reads stored data. Admins manage settings, reviews, users, approvals and configuration changes. Viewers see permitted conversations and reports. Each department scope intersects its group, category and customer conditions. A user's scopes combine by union. Manual customer assignment precedes exact sender and registered domain matches. Resolve conflicts manually.
- Preview recipients, visible messages and available attachments before forwarding. Delivery can require approval. The bilingual UI stores a signed-in user's preference. English is the default. Switching languages selects a stored summary. Original mail stays in its source language.

## Privacy, retention and audit

Treat incoming text as untrusted data. Restrictions by thread, group, sender or domain block model use and training or evaluation confirmation. Check these rules before exporting. Summary requests may contain subjects, sender information, recent cleaned text and attachment names. Keep original MIME and attachment bytes out of model calls. Approve the provider, location, retention and training terms before sending data externally.

Cleaning and template masking leave identifiable information. Suggestion checks detect email addresses, phones and labeled account and order identifiers. Review subjects, text, notes, keys and filenames separately. Replace identifiers consistently in approved copies. Keep exports, logs and trained artifacts in access-controlled storage. Use HTTPS, secure cookies and encrypted storage and backups. Keep credentials outside Git.

The [retention job](../apps/api/app/learning/retention.py) runs at 04:15 local time. Default limits are 90 days for original and cleaned content including forwarding attachments, 180 for evaluation text, 365 for error details in delivery and job logs and 730 for audit records. Unexpired legal holds protect content. Expired mail can retain metadata, classifications and summaries. Deletion cannot recall sent mail. Use audit records to trace review, configuration, activation, rollback and manual sends.
