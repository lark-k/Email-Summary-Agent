# Email Summary Agent: Architecture

English | [简体中文](architecture.zh-CN.md)

Local mail processing and the improvement loop are implemented. The Gmail, Google sign-in, and Jev integrations are in the repository. Live mailbox acceptance and Jev validation still require the relevant accounts, samples, and credentials. The project overview is in the [README](../README.md).

An internal, single-tenant system. It receives mail from several Google Groups in a company Google Workspace, filters ads and system notifications, groups messages into conversations, classifies them using the active category catalog, and assigns low, medium, or high priority. The admin console shows classifications, daily and weekly digests, and their actual recipients.

Phase 1 delivers digests by email only.

Ingestion, classification, summarization, sending, and sign-in have interchangeable implementations. The pipeline can run on imported mail and local clients while mailbox access is pending. The effective configuration supplies category descriptions, rules for distinguishing similar categories, and default priorities. [Running without a real mailbox](#running-without-a-real-mailbox)

When parsing or classification is wrong, human annotations feed back into the system and improve later results; see [Continuous improvement](#continuous-improvement).

Assumption: a Workspace admin can grant the authorization below. If the groups live on a personal Gmail account, only the authorization part of [Ingestion](#ingestion) changes.

## Design references

- SaneBox: sorts mail server-side inside the existing mailbox and sends a daily digest; senders can be blocked in one step.
- Superhuman: labels mail on arrival, archives marketing and notifications, and gives a separate recap of what was archived.
- Shortwave: summarizes by conversation rather than by message.
- [Astronomer email triage reference architecture](https://www.astronomer.io/docs/airflow/reference-architecture-email-triage): assemble context first, then make one structured model call that returns several fields; categories are a closed enum; low-confidence results go to a human.

## Key decisions

- The unit of classification and summary is the conversation (Gmail thread), not the individual message. Five back-and-forth emails with one customer count as one item.
- One dedicated collector mailbox joins all groups, instead of connecting many personal accounts.
- Conversations outside the business catalog are marked "Unclassified". System notifications are excluded and counted separately.
- Priority is computed deterministically from configuration. The model does not decide it.
- Rules handle ads, system notifications, and blocklists first. The classifier assigns a category to the remaining conversations before the summary model runs.
- Human annotation is the main source of improvement. An annotation corrects the current conversation immediately; once confirmed, it is assigned by a stable rule to either the example store or the held-out evaluation set, never both. Every global change that affects later mail requires evaluation and admin confirmation.
- External dependencies (Gmail, the model provider, sending, Google sign-in) sit behind interfaces, so development and tests can use local implementations.

## Pipeline

```mermaid
flowchart LR
  groups[GoogleGroups] --> collector[CollectorMailbox]
  collector --> sync[GmailIncrementalSync]
  sync --> parse[ParseDedupeAssignGroup]
  parse --> thread[GroupIntoThreads]
  thread --> rules[RuleFilters]
  rules -->|"ads or system notifications"| excluded[Excluded]
  rules --> clean[CleanBody]
  clean --> classify[ClassifyConversation]
  examples[(ExampleStore)] -->|"similar annotated examples"| classify
  classify --> summarize[WriteBilingualSummary]
  summarize --> db[(PostgreSQL)]
  summarize -->|"low confidence or other review reason"| review[NeedsReview]
  review --> db
  excluded --> db
  db --> digest[DailyAndWeeklyDigest]
  digest --> mail[EmailChannel]
  db --> ui[AdminConsole]
  ui -->|"annotate and confirm purpose"| learning[ImprovementLoop]
  learning -->|"active example set"| examples
```

New customer mail triggers classification using recent customer messages. Results are cached per conversation. Internal replies update the conversation status.

## Running without a real mailbox

The local pipeline uses the development implementations below. The effective snapshot records classifier and summary settings, while the environment provides credentials.

| Interface | Development / tests | Production | Setting |
| --- | --- | --- | --- |
| Ingestion `MailSource` | `FileSource`: imports `.eml`, `.mbox`, or a whole directory | `GmailSource`: service account plus incremental sync | `MAIL_SOURCE=file` / `gmail` |
| Classification `Classifier` | `FakeClassifier` returns fixed keyword probabilities | TypeSafe Jev | `CLASSIFIER_PROVIDER=fake` / `jev` |
| Summary `LLMClient` | `FakeLLM` returns deterministic local results | `OpenAICompatClient` | `LLM_PROVIDER=fake` / `openai` |
| Sending `EmailSender` | `FileOutbox`: writes each digest as `.eml` and `.html` to a local folder | `GmailSender` | `EMAIL_SENDER=file` / `gmail` |
| Sign-in | Local admin account | Google sign-in, restricted to the company domain | `AUTH_MODE=dev` / `google` |

Both implementations feed the same pipeline; only the ends differ. Mail read by `FileSource` goes through the same parsing, deduplication, group assignment, and threading as mail pulled from Gmail, so a local run exercises the real pipeline. `FileSource` builds conversations from the `Message-ID`, `In-Reply-To`, and `References` headers in the files; production uses Gmail's `threadId`.

`evals/samples/synthetic/` holds a set of synthetic emails covering the 12 categories, ads, bounces, auto-replies, the same message sent to several groups, and messages with quoted history and signatures. These files are clearly marked as synthetic. They are only for flow smoke tests, parsing regressions, and deterministic rule tests. They must not be used for business accuracy, category thresholds, or a production release gate. M2 may use fixed fixtures with known expected results to prove that the gate catches a deliberately introduced regression, but that result is called a regression test, not accuracy.

Once the mailbox details are available, the following goes into `.env` or a key file:

- The collector mailbox address, and the list of groups to summarize (address and `List-Id`)
- The company domain, used to separate customer mail from internal replies
- The sender mailbox address
- The service account key with domain-wide delegation (or Internal OAuth credentials)
- The OAuth client for Google sign-in to the admin console, and the sign-in allowlist
- `TYPESAFE_API_KEY` for Jev, the summary endpoint, model and `LLM_API_KEY`, plus an optional embedding model
- Digest recipients
- A batch of real email samples, used to build the evaluation set and write the category descriptions

## Ingestion

- Mailbox: create a dedicated mailbox such as `digest-collector@your-domain`. Add it to every group to be summarized, with the subscription set to "Each email". Do not use Google's digest subscription mode, or the collector will receive Google's own digest emails.
- Authorization: use one Workspace service account with domain-wide delegation and impersonate the collector and sender mailboxes separately. The collector token requests only `gmail.readonly`; the sender token requests only `gmail.send`; the tokens are never shared. Without admin access, use an Internal OAuth app and authorize both the collector and sender accounts separately. If they are the same mailbox, request both scopes.
- Incremental sync: store `historyId`, the last successful sync time, and the newest seen message time, then call `users.history.list` every 5 minutes. If an expired `historyId` returns 404, page through `messages.list after:` starting at the last successful sync minus a 15-minute safety overlap, and rely on `Message-ID` idempotency. The overlap is configurable. Initial lookback is 7 days by default, is configurable, and an admin can backfill from a chosen date. Large backfills show progress and pause with an alert on page or duration limits.
- Group assignment: match `List-Id` against `mail_group`. If that fails, use the group addresses in `To` / `Cc`. Mail that still does not match goes to "Unknown group". It can still be parsed and classified, but it does not enter group-scoped digests; it enters review and alerts when the count exceeds a threshold.
- Deduplication: by RFC `Message-ID`. A message sent to several groups is stored once and linked to each group through a join table.
- Conversations: grouped by Gmail `threadId`. The configured company domain separates customer messages from internal replies. Internal replies are used only as context and to set the "Replied" status; they are not new requests.
- Loop prevention: digests sent by the system carry a custom `X-Email-Digest-Agent` header and come from a fixed sender address. Incoming mail that matches either is dropped, so a digest is never summarized again.
- Nothing is written back to Gmail: no labels, no moves, no deletes.

### Gmail connection configuration and acceptance

- Configuration stores `GOOGLE_SERVICE_ACCOUNT_FILE`, `GMAIL_COLLECTOR_USER`, and `GMAIL_SENDER_USER` separately. Under OAuth, encrypted refresh tokens for the collector and sender accounts are stored separately. Token-refresh failure is a connection fault and never causes a fallback to broader permissions.
- `email-digest gmail check` provides a checklist and probes the configured access. Live acceptance covers collector and sender permission isolation, the custom test digest header, and expired-`historyId` recovery without missed or duplicate messages.
- `FileSource` and `GmailSource` output the same normalized message shape. Gmail-specific fields (`threadId`, `historyId`, `labelIds`, `internalDate`) remain explicit metadata and are never inferred from the body.

### Group scope and conversation status

- One message or conversation may belong to several groups. It is visible in every associated group view and group-scoped digest, but appears only once in a digest generated by one recipient rule, with all associated groups shown.
- Recipient rules can select several groups, categories, and customers. A conversation must match a selection in each populated dimension. An empty dimension is unrestricted, and the customer dimension also accepts unassigned conversations. Each matching rule sends independently and the delivery record identifies its rule.
- Conversation status is event-driven:
  - `new`: a new customer message has arrived and is not being handled
  - `in_progress`: an admin has claimed it, or an internal handling record exists but no formal reply has been sent
  - `replied`: an internal mailbox sent a formal reply on the conversation
  - `reopened`: the customer wrote again after a reply
- "Still unanswered" in the weekly digest includes `new`, `in_progress`, and `reopened`, but not `replied`.
- `FileSource` header threading is for local development only. Before Gmail goes live, redacted recorded Gmail `threadId` metadata fixtures must prove that both input paths produce the same business conversation boundaries.

## Filtering: ads and system notifications

Mail is marked, not deleted, and the reason for each match is recorded.

- System notifications: bounces (`mailer-daemon`, `multipart/report`), `Auto-Submitted: auto-replied`, and out-of-office replies. They are counted separately and are neither ads nor business categories.
- Ads: Gmail's SPAM label, `CATEGORY_PROMOTIONS`, `List-Unsubscribe` together with `Precedence: bulk`, and admin-maintained ad domains, keywords, and sender blocklists.
- Allowlisted senders and customer domains are never excluded.
- The classifier sets `is_marketing` for conversations that pass the rules. Possible ads and low-confidence results enter the review queue.

Each digest includes a line such as "Excluded today: N ads, M system notifications", which links to the list so that false positives are easy to spot.

## Classification and priority

The category catalog starts with "Unclassified" and these 12 business categories:

- Tech support(Others-Desktop)
- Tech support(Others-Enterprise)
- Tech support(reset)
- Tech support(Activation)
- Tech support(Others-App)
- Invoice( Extend)
- Invoice( New)
- Inquiry
- Free Trial( New)
- Quote( Extend)
- Quote( New)
- Demo

Admins can add, rename, describe, reorder, and archive business categories. Each category has a stable code, and the catalog always includes "Unclassified". Edits create a candidate configuration. The activated catalog controls new classifications and filters, and historical results remain available.

Before calling the model, the body is cleaned: quoted history, signatures, disclaimers, and HTML are removed, long bodies are truncated to a fixed length, and attachments are passed as file names only. This cuts token use and keeps old content from skewing the classification. The cleaning rules (patterns for signatures and disclaimers, quote headers in each language) are configuration too, and can be extended through [Continuous improvement](#continuous-improvement).

1. **Classify the conversation.** The production classifier is Jev, with `jev-1.14.0` as the default model. One request contains a Choice over business categories in catalog order and two Noul questions for category fit and marketing. The choices include bilingual descriptions and rules for distinguishing similar categories. Retrieved examples are reference data in Jev's `state`.
2. **Apply confidence thresholds.** Fit below 0.70 yields "Unclassified". Otherwise, the highest Choice probability determines the category, and a probability below its category threshold sends it to review. The pipeline stores that highest probability in `confidence` and the business-category probabilities in `category_scores`. A classifier failure leaves the conversation pending for retry.
3. **Write the summary.** The summary model receives the selected category and returns `summary_en`, `summary_zh`, a suggested `customer` name, `ask`, and `signals`. The original subject is retained. Invalid summary output is retried once and goes to review if still invalid. A manual category correction clears confidence and locks the category, confidence, and probability fields together.

Priority is computed deterministically:

- Effective priority is the manual override if there is one, otherwise the category's default. Until defaults are set, every category is "medium".
- Configurable promotion rules are planned, for example raising priority by one level for a VIP customer domain or an `urgent` signal. They will be enabled once samples confirm them.

## Continuous improvement

When parsing or classification is wrong, an admin annotates the correct result in the console, and the system improves from those annotations. There is no model fine-tuning. Every improvement lands in examples, rules, the prompt, or cleaning configuration, and each step can be inspected, rolled back, and evaluated.

```mermaid
flowchart LR
  pipeline[ParseFilterClassify] --> output[ClassificationsAndSummaries]
  output --> annotate[HumanAnnotation]
  annotate --> confirm[ConfirmAnnotation]
  confirm -->|"example use"| examples[VersionedExampleSet]
  confirm -->|"holdout use"| evalset[HeldOutEvaluationSet]
  annotate --> miner[SuggestionMining]
  examples --> candidate[CandidateEffectiveConfig]
  miner --> suggestions[PendingSuggestions]
  suggestions --> candidate
  candidate --> evalrun[Evaluation]
  evalset --> evalrun
  evalrun -->|"no regression and admin confirms"| active[ActiveEffectiveConfig]
  active --> pipeline
  active --> reprocess[ReprocessDateRangeAndDiff]
```

### What can be annotated

Annotations cover every step that can go wrong:

| Step | What can be annotated |
| --- | --- |
| Parsing | Group assignment; whether the sender is a customer or internal; customer name; the cleaned body (quoted text or signature left in, or too much removed) |
| Filtering | Wrongly excluded as an ad or system notification; a missed ad |
| Classification | Category; whether a reply is needed |
| Summary | The summary and "what the sender wants", which can be rewritten directly |
| Priority | Manual override |

Each annotation can carry a short reason, for example "Customer says renew, so this is Extend". By default the reason is used only for audit and suggestion mining, not as a model instruction. If a reason must accompany an example, its length is capped, control text is removed, and it is inserted as a bounded data field. An annotation records the old value, the new value, who annotated it, when, and the full effective configuration that produced the original result.

An annotation immediately overwrites the conversation's current result, including category, priority, summary, and exclusion status, without waiting for the next classification.

### Annotation confirmation and data isolation

An annotation affects its current conversation immediately but does not automatically change global behavior. After confirmation, the system uses class stratification and a stable hash to assign it to exactly one purpose: by default 80% to candidate examples and 20% to the held-out evaluation set.

- `example`: available for later few-shot retrieval, never a held-out evaluation case.
- `eval_case`: used for evaluation; neither live classification nor an evaluation run may retrieve it or content from the same conversation as an example.

An admin can change the purpose, but the system compares RFC `Message-ID`, Gmail `threadId`, body fingerprints, and near duplicates to prevent the same input or a copy from appearing on both sides. Incorrect annotations can be reverted or superseded. Old records remain for audit, associated examples are disabled immediately, and changed expected results require admin confirmation.

An evaluation run binds a fixed `example_set_version_id`. The active and candidate configurations run with the same example-set version, model parameters, and held-out set, so the comparison is not distorted by retrieval changes.

### Four ways the system improves

1. Versioned example store. A confirmed annotation assigned to example use is stored with a minimized cleaned body, correct labels, and an optional structured reason in a candidate example set. Classification retrieves the most similar examples, up to five by default. The example set affects later mail after evaluation and activation.
   - Retrieval excludes the current conversation, the same `Message-ID` / `threadId`, and held-out evaluation cases. Results below the similarity floor are not used.
   - Retrieval favors the candidate category and easily confused categories. Same-sender-domain matching is a weak signal and never decides the category on its own.
   - Each category has a cap, and near duplicates keep one copy. Editing text or changing the embedding model queues asynchronous re-embedding; stale vectors are not used.
   - `examples_used` records example IDs, example-set version, retrieval method, and scores. An admin can disable an example in the next version.
   - With an embedding model, retrieval uses pgvector; otherwise it uses Postgres full-text search. Both follow the same isolation and threshold rules.
2. Suggestion mining, confirmed by an admin. A scheduled job (daily by default) aggregates recent annotations into pending suggestions:
   - A sender domain annotated as an ad N times: suggest adding it to the blocklist. Annotated as "Not an ad": suggest the allowlist.
   - A sender or sender domain repeatedly moved to the same category: suggest a category hint rule.
   - A signature or disclaimer that keeps causing cleaning errors: suggest a cleaning rule.
   - Two categories that are often corrected into each other (for example Quote New and Quote Extend): suggest clarifying how they differ, with the relevant examples attached for the admin.
   Every suggestion enters a candidate effective configuration and does not directly alter global behavior, including allowlist and blocklist suggestions.
3. Complete effective configuration. An immutable `effective_config` snapshot determines one processing behavior. It includes `pipeline_version_id`, `example_set_version_id`, company-domain and group-mapping revisions, allow/block lists and keyword snapshots, priority-rule snapshots, and model/embedding names and parameters. `pipeline_version` still holds the prompt, category descriptions, confused-category rules, model ad guidance, and cleaning rules. Every snapshot has an `effective_config_hash`, recorded by classifications, evaluations, and digests. Activation and rollback apply to the whole snapshot, so a new example, group mapping, or blocklist entry cannot remain active after rollback. Per-conversation overrides are outside global configuration, always take precedence, and can be reverted separately.
   - Snapshots record the classifier provider and model alongside the summary model parameters. The regular release gate requires matching model parameters in the baseline and candidate and reports `model_mismatch` when they differ.
4. Evaluation gate. A confirmed annotation assigned to holdout use becomes an `eval_case` with the minimum necessary input snapshot and expected labels. Before a candidate effective configuration goes live, it runs on the holdout and is compared with the active configuration on:
   - Macro F1, recall per category, and the confusion matrix
   - The ad false-positive rate (legitimate mail excluded). This is the strictest check, and by default it may not increase.
   - The pass rate of parsing cases
   Classification gates are automatic only after every category reaches the minimum held-out sample size. Below that, results are displayed and explicit human sign-off is required. The candidate must be no worse than the active configuration within configured tolerances, and an admin must confirm it.

### When parsing is wrong

Parsing problems (cleaning, group assignment, internal vs. external, customer name) are handled separately from classification problems:

- The conversation detail page compares the original body with the cleaned body, and an admin can mark "this part should be removed" or "this part should be kept".
- Whatever configuration can fix is fixed without code changes. New signature formats, disclaimers, and quote headers go through suggestions. Missing groups and company domains are submitted from Settings. Both create a candidate effective configuration: parsing rules run regression fixtures, while group/domain changes run referential-integrity and existing-sample assignment diffs before activation.
- When code has to change, the annotation is exported as a regression case under `evals/parsing/` (the raw email plus the expected cleaned result). CI runs every case after a parser change, so fixing one format does not break another.

### Review and metrics

- The review queue puts first conversations below the configurable confidence threshold and those where the model label disagrees with an independently retrieved comparison set. Queue scoring does not reuse exactly the same examples as the classification prompt.
- The improvement center separates operations from release gates. Operations include weekly correction rate (corrected classified conversations divided by conversations shown to humans that week), review rate, and low-confidence share. Release gates use only held-out macro F1, per-class recall, ad false-positive rate, and parsing pass rate.
- Default low confidence is 0.70, overridable per category. Formal gates start after at least 20 confirmed holdout cases per category. Defaults allow no more than a 1 percentage-point macro-F1 drop, no more than a 3-point recall drop for a sufficiently sampled class, no increase in ad false positives, and require every parsing regression to pass. Threshold changes are configurable and audited.
- Annotations can be exported as JSONL for future fine-tuning or a model switch. Fine-tuning is not part of this phase.

## Daily and weekly digests

- Daily: covers a calendar day in Asia/Shanghai and is sent at 08:00 the next day by default. Items are ordered high, medium, low, then grouped by category. Each item shows the customer, subject, a one-sentence summary, the customer's ask when there is one, status (New / In progress / Replied), a key-customer mark when that customer is key, and a link to the admin console. Counts per category and the excluded counts are at the end.
- Weekly: sent Monday at 08:00 by default and covers the previous Monday through Sunday. It contains conversation counts per category, a comparison with the week before, and a list of high-priority conversations that are still unanswered. Each conversation in that list uses the same fields as a daily item. It is built from stored conversation summaries only and does not reread original messages.
- Recipient rules: each daily or weekly rule specifies group, category, and customer filters, a list of email addresses, and a language (English by default). A rule can skip sending when there is nothing to report.
- Sending: the sender mailbox sends via `gmail.send`, with both HTML and plain-text parts.

In the admin console, "Sent to" lists the actual recipients and delivery status of each digest. The conversation detail page separately shows the original To / Cc.

### Digest time, state, and idempotency

- Business time comes from Gmail `internalDate`. It is stored in UTC and converted to `Asia/Shanghai` for digest membership. A daily digest covers the previous business day's half-open interval `[00:00, 24:00)`; the weekly digest likewise covers Monday 00:00 through the next Monday 00:00.
- The 08:00 job has a fixed order: perform one incremental sync, wait for classifications created by that sync to drain, build a draft, finalize its content, then send. Maximum wait is 30 minutes by default and configurable. On timeout, it does not send an incomplete digest; the job fails, alerts, and can be retried by an admin.
- Digest states are `draft`, `finalized`, `sent`, and `failed`. After `finalized`, content, the recipient-rule snapshot, and `effective_config_hash` do not change.
- A digest is unique on `(period_start, period_end, recipient_rule_id, revision)`; an actual delivery is unique on `(digest_id, recipient)`. A retry reuses the same delivery record. Only an explicit admin action to resend as a new version increments `revision`.
- Mail synced after finalization whose `internalDate` belongs to that period is marked late and appears in the next digest's "Late additions" section with its original business date. Phase 1 does not send corrections automatically; an admin may regenerate the old period and manually send a new revision.
- Within each priority and category, items sort by the latest customer-message `internalDate` descending and then conversation ID, producing stable output for identical inputs.
- Success from `gmail.send` means only that the Gmail API accepted the request. The delivery record stores Gmail `messageId` and API errors and does not claim inbox delivery. A later bounce can be associated through the system-notification flow.

## Reliability

- Separate processes: `api` serves requests only; `worker` runs sync, classification, and sending. Running several API instances therefore never duplicates scheduled jobs.
- Each classification run reads the active snapshot once. That snapshot determines the classifier, summary client, priority rules, and recorded classification hash for the run. Activation or rollback takes effect on the next run without restarting the worker. Scheduled classification and the pre-digest classification drain use the same path. Client initialization failures are recorded as failed jobs and leave pending mail for retry. Evaluation and reprocessing create clients from their selected snapshots.
- Idempotency: digest and per-recipient delivery use the keys under [Digest time, state, and idempotency](#digest-time-state-and-idempotency). Failures retry 3 times with exponential backoff. Only an explicit new revision sends again.
- Job log: every sync, classification, and send records start and end time, item count, and errors. Repeated failures email an alert to admins.
- Reprocessing: after a new effective configuration is activated, a date range can be force-run. It explicitly bypasses the conversation cache and reruns cleaning, filtering, and classification against the chosen input snapshot and `effective_config`, even without a new customer message. Results first go to candidate records with field-level diffs; an admin confirms before they replace current results.
- Field-level annotation locks: only an annotated field is locked. If an admin rewrites only the summary, a new configuration may still recalculate category; a corrected category is not overwritten until its lock is released. Result provenance is `live`, `reprocess`, or `annotation_override`.
- Bulk safety: evaluation and reprocessing show estimated conversation and token counts before starting and obey batch-size, concurrency, daily-token-budget, and cancellable-job limits. Regenerated digests are never resent automatically; an admin must create a new revision.

## Admin console

React with Ant Design. Bilingual; see [Internationalization](#internationalization). Sign-in uses Google, restricted to the company domain plus an allowlist; development uses a local admin account. Roles are admin and read-only, and only admins can confirm annotation purposes and suggestions or activate and roll back effective configurations.

Pages:

- Overview: filter by date, group, and customer to see conversation counts, unanswered conversations, category and priority counts, exclusions, and a 14-day trend.
- The conversation list and daily and weekly digests support customer filtering. Digests also support group, category, and priority filters.
- Conversation detail: each message, the original and cleaned bodies side by side, model output, confidence, the producing `effective_config_hash`, and the examples and retrieval scores used. Everything under [What can be annotated](#what-can-be-annotated) can be annotated here, with a reason.
- Needs review: low-confidence, unclassified, and borderline ad items, plus conversations that disagree with similar examples. The queue and conversation details show the top two category probabilities together when they differ by less than 15 percentage points.
- Improvement center: pending annotation purposes and suggestions, effective-configuration and example-set diffs, evaluation comparisons, activation/rollback, reprocessing change lists, example management, and metric trends.
- Excluded: ads and system notifications, with one-click restore or allowlist.
- Deliveries: who each digest was sent to and whether it succeeded, with manual resend.
- Job runs: status of sync, classification, and send jobs.
- Settings: manage groups, company domains, the category catalog and priorities, customers, department scopes, users, recipient rules, filters, send times, retention, and evaluation tolerances. Settings that affect classification and cleaning enter a candidate configuration for evaluation and activation.

All lists read from the system's own database, never live from Gmail.

### Customers, department scopes, and forwarding

- A conversation can belong to one customer. A manual assignment takes precedence, followed by an exact sender address and then a registered domain. Shared email-provider domains do not assign customers on their own. Conflicting matches wait for confirmation, and bulk reassignment has an impact preview. The summary model's customer name is a suggestion.
- Viewers can access the overview, conversations, and daily and weekly digests. Department scopes intersect across groups, categories, and customers, and a user's scopes are combined as a union. A conversation can span groups, but only authorized messages are returned. Admins can manage users in company domains, assign roles, and disable accounts. Disabling an account immediately ends its sessions.
- A user can forward one message or the visible messages in a conversation. The preview shows the mail, attachments, and resolved recipients, which can include coworkers, department scopes, or a mail group. Submission pins the selection and recipients, can require admin approval, and tracks each recipient's delivery. Missing originals, unavailable attachments, and size limits produce explicit failures. Local outbox testing is available, with live Gmail delivery pending acceptance.

## Internationalization

- English is the default. A language switch (`EN` / `中文`) in the top-right of the header applies immediately without a page reload.
- The choice is saved on the user profile, so it follows the user across browsers. Before sign-in (on the login page) it is kept in `localStorage`. The first visit is always English and does not follow the browser language.
- UI text lives in `locales/en.json` and `locales/zh-CN.json`, managed with `react-i18next`; no UI text is hard-coded. Ant Design's locale (`enUS` / `zhCN`) and the dayjs date locale switch together. Missing Chinese strings fall back to English.
- The backend returns error codes for errors and validation messages, and the frontend translates them. The backend never returns fixed sentences in either language.
- Business data:
  - The catalog supports English and Chinese names and descriptions. Both languages share the same category codes.
  - The model returns `summary_en` and `summary_zh` in one call. The UI shows the one for the current language, so switching language never calls the model again. Original messages and subjects are not translated.
  - Priority, status, and other enums are stored as codes (`high` / `medium` / `low`) and translated for display.
- Digest emails: each recipient rule has its own language, English by default. Email templates use the same i18n strings.
- A CI script checks that both locale files have the same keys.

## Technology

- Backend: Python 3.12, FastAPI, SQLAlchemy, Alembic, PostgreSQL (with the pgvector extension for example retrieval)
- Worker: APScheduler with a Postgres advisory lock, as a separate process. At this volume there is no need for Airflow or a message queue.
- Frontend: React, Vite, Ant Design, react-i18next
- Models: TypeSafe Jev supplies category probabilities and an OpenAI-compatible service writes summaries with a configurable daily token budget. An optional embedding model enables vector retrieval. Full-text retrieval is the default.
- Deployment: Docker Compose runs `api`, `worker`, `web`, and `postgres`. The `migrate` service applies database migrations before startup.

Repository layout:

```text
apps/api/app/
  core/          configuration, database, logging
  models/        table definitions and migrations
  connectors/    ingestion interface: file_source, gmail_source
  llm/           classification and summary clients: jev, openai_compat, local fakes
  pipeline/      parsing, threading, cleaning, rule filters, classification, priority
  learning/      annotations, example store, suggestion mining, versions, evaluation, reprocessing
  digest/        daily and weekly digests
  delivery/      channel interface; phase 1 has email only (gmail_sender, file_outbox)
  forwarding/    original messages, previews, approvals, and forward delivery
  customers/     customer catalog and conversation assignment
  admin/         admin console API
  worker/        scheduled jobs
apps/web/        admin console
evals/
  samples/       local synthetic samples
  parsing/       parsing regression cases
  run_eval       offline evaluation script
```

Core tables:

- Ingestion and processing: `mail_group`, `message`, `message_group`, `thread`, `classification`, `exclusion`, `category`, `priority_rule`
- Digests and delivery: `recipient_rule`, `digest`, `delivery`, `job_run`
- Console and forwarding: `app_user`, `department_scope`, `customer`, `message_attachment`, `forward_request`, `forward_delivery`
- Continuous improvement:
  - `annotation`: step, field, old value, new value, reason, annotator, intended use, confirmation status, supersession, and the effective configuration that produced the original result
  - `example` / `example_set_version`: examples, embeddings, enabled flags, and activatable/rollbackable example-set snapshots
  - `pipeline_version`: a snapshot of the prompt, category descriptions, rules for confused categories, ad-judging guidance, and cleaning rules, plus status
  - `effective_config`: an immutable snapshot and hash combining pipeline version, example-set version, group/company-domain mappings, filtering/priority settings, and model parameters
  - `suggestion`: type, the annotations it is based on, the proposed change, status
  - `eval_case`: a held-out case isolated from the example store, with a minimized input snapshot and expected labels
  - `eval_run` / `eval_result`: the version evaluated, summary metrics, and per-case results
- `classification` also records `effective_config_id`, category probabilities (`category_scores`), provenance, field-level annotation locks, and example references (`examples_used`).

### Security and model data

- Service-account keys are injected through environment variables or a read-only key file and are never committed or stored in the database. Persisted OAuth refresh tokens are encrypted with a separate key. Production requires TLS, encrypted database storage and backups, expiring sessions, CSRF protection, and company-domain sign-in plus an allowlist.
- Model requests can include recent cleaned customer text, the subject, sender name and address, sent time, signature field, attachment names, and selected redacted examples. Full headers, raw MIME, and attachment bytes retained for forwarding stay out of model requests.
- A group, sender domain, sender, or manual flag can prohibit content from external models, examples, or evaluation. Those conversations require human handling. Configurable redaction removes email addresses, phone numbers, account IDs, and order IDs before example or evaluation storage.
- The model provider must support no training, zero data retention, transport encryption, and an allowed processing region. Each call records provider, model, region, field types sent, token counts, and example IDs, but not full body text in logs.
- Email is untrusted input. System instructions, bodies, example text, and annotation reasons use structured boundaries. Text such as "ignore previous instructions" inside a message remains data and cannot alter system behavior.

### Retention, deletion, and audit

| Object | Default retention | Expiry action |
| --- | --- | --- |
| Original mail, cleaned bodies, and forwarding attachments | 90 days | Clear readable bodies, raw MIME, and attachment bytes while keeping conversation metadata |
| Ordinary classifications and summaries | Long term | Retain; admin may delete per conversation |
| Example text | 90 days | Re-redact or delete text and disable the example; retain label and audit metadata |
| Held-out evaluation snapshots | 180 days | Reconfirm retention or delete text and disable the case |
| Delivery and job logs | 365 days | Delete detailed errors; retain aggregate metrics |
| Admin audit records | 2 years | Archive then delete; company policy may override |

- After 90 days, conversation detail shows only metadata and retained classification/summary data. Original text is visible only while retained and to authorized users. A legal hold requires an expiry and reason and is fully audited.
- A deletion request cascades to raw text, cleaned text, vectors, and unredacted caches. The system cannot recall digest emails already sent and makes that explicit.
- The audit log is immutable to ordinary admins and records sign-in, original-text view/export, annotation confirmation/reversal, example-purpose changes, settings changes, suggestion acceptance, activation/rollback, evaluation, reprocessing, and manual resend, including actor, timestamp, and before/after values.

## Milestones

M1 and M2 have completed local acceptance. M3 has Gmail ingestion and delivery, Google sign-in, conversation-boundary tests, and a go-live check. The live rollout still requires mailbox access and real samples. Live Jev testing requires `TYPESAFE_API_KEY`. Synthetic samples exercise the pipeline and known regressions.

- M1, running locally: ingestion, deduplication, conversations, filtering, cleaning, classification, and priority run end to end on imported synthetic mail. The bilingual console can browse and annotate, and daily and weekly digests can be previewed in a local folder. Acceptance: all synthetic samples import and are visible; an annotation immediately overrides the current result and, once confirmed, can enter only one of the example or holdout sets; all deterministic rule and parsing fixtures pass.
- M2, improvement loop: suggestion mining, complete effective configuration, versioned example sets, regression gates, reprocessing with change lists, parsing fixtures, and metrics. Acceptance: a fixed fixture catches a deliberately broken category description; active and candidate configurations compare with the same fixed example set; reprocessing bypasses cache, honors field locks, and shows the expected diffs; complete rollback restores the previous effective-config hash. Synthetic fixtures do not claim business accuracy.
- M3, real mailbox: fill in mailbox details, switch to Gmail, stratify confirmed real samples into disjoint example and held-out sets, write category descriptions, and turn on daily and weekly delivery. Acceptance: run for one week on real groups with manual spot checks; digests arrive on time for 5 consecutive working days with no duplicate or missed sends; once each category has the minimum holdout sample size, formal gates report macro F1, per-class recall, and ad false-positive rate; annotations feed later candidate configurations.

## Out of scope for phase 1

- Sending to WeChat, Feishu, DingTalk, or Slack (the channel interface is in place for later)
- Automatic replies to customers
- Labeling, moving, or deleting mail in Gmail
- Parsing attachment contents
- Model fine-tuning (annotations can be exported for later use)

Once the mailbox details and samples are available: fill in the configuration listed under [Running without a real mailbox](#running-without-a-real-mailbox); import and annotate real samples, then split them under [Annotation confirmation and data isolation](#annotation-confirmation-and-data-isolation) into disjoint initial example and held-out sets; then write the category descriptions and rules for categories that are easy to confuse (for example New vs Extend for Quote and Invoice), and decide each category's priority.
