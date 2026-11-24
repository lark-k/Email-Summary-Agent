# Email Summary Agent

English | [简体中文](#简体中文)

An internal AI agent that reads mail sent to several Google Groups, filters out ads and system notifications, classifies each conversation by business category and priority, and emails daily and weekly digests to configurable recipients. A bilingual admin console shows each digest, how each conversation was classified, and who each digest was sent to.

> Status: local mail processing and the improvement loop are implemented. Gmail send and receive, Google sign-in, and Jev classification already have code in the repository. A live mailbox trial and a live Jev run have not started. Synthetic results are regression checks, not business accuracy. See the [architecture](Docs/architecture.md).

## Quick start

Requires Docker with Compose 2.24 or later. Everything runs in containers: `postgres`, `migrate` (applies database migrations and exits), `api`, `worker` and `web`.

1. Create the settings file. The defaults run without any external service: file import, fake model, local outbox and developer sign-in.

   ```bash
   cp .env.example .env
   ```

   For the synthetic samples, set the filter lists they expect in `.env`:

   ```ini
   ALLOWED_DOMAINS=northwind.example
   BLOCKED_DOMAINS=promo-blast.example
   BLOCKED_SENDERS=newsletter@deals.example
   BLOCKED_KEYWORDS=限时特惠,Limited time offer
   ```

   Where Docker Hub cannot be reached, also set `PYTHON_IMAGE`, `NODE_IMAGE` and `NGINX_IMAGE` to a mirror (see `.env.example`).

2. First run only: register the groups and an admin before the worker starts. The first processing configuration is captured from them. Later group changes become a candidate and affect processing only after the evaluation gate and activation. `run` builds the image, starts Postgres and applies migrations first.

   ```bash
   docker compose run --rm api email-digest groups add sales@example.com --list-id sales.example.com --name Sales
   docker compose run --rm api email-digest groups add support@example.com --list-id support.example.com --name Support
   docker compose run --rm api email-digest groups add billing@example.com --list-id billing.example.com --name Billing
   docker compose run --rm api email-digest users add admin@example.com --role admin --name Admin
   ```

3. Start everything:

   ```bash
   docker compose up -d --wait
   ```

   Open the console at <http://localhost:18080> and sign in as `admin@example.com`; no password is needed in developer sign-in. The API answers at <http://localhost:18000/health> and Postgres at `localhost:15432`. Change the ports with `WEB_PORT`, `API_PORT` and `POSTGRES_PORT`.

4. Import the synthetic samples, then restart the worker so it syncs and classifies at once instead of on its next run (within five minutes):

   ```bash
   docker compose exec api email-digest import /samples/synthetic
   docker compose restart worker
   ```

   About a minute later the console lists 28 customer threads, 8 excluded messages and the review queue. The samples are dated 3 to 6 November 2026; pick those days in the overview and the digest pages.

5. Preview a digest. The daily and weekly digest pages show the content in the console. To render the email itself, or to send it to the local outbox once a recipient rule exists (Settings → Recipients):

   ```bash
   docker compose exec api email-digest preview daily --date 2026-11-05 --language zh-CN
   docker compose cp api:/app/digest-preview ./digest-preview
   docker compose exec worker email-digest send daily --date 2026-11-05
   docker compose cp worker:/data/outbox ./outbox
   ```

   The Deliveries page shows each sent digest and opens its HTML.

`docker compose down` stops the services and keeps the data; `docker compose down -v` also deletes the database and the outbox. After pulling new code, run `docker compose up -d --build --wait`; migrations apply on start. The worker logs with `docker compose logs -f worker`, and every job run is listed on the Job log page. To develop outside containers, see [apps/api](apps/api/README.md) and [apps/web](apps/web/README.md).

## Documents

| Document | What it covers |
| --- | --- |
| [Architecture (English)](Docs/architecture.md) | Running without a real mailbox, ingestion, filtering, classification, continuous improvement, digests, console, bilingual behavior, stack, milestones |
| [架构说明（简体中文）](Docs/architecture.zh-CN.md) | Same design, section by section, in Chinese |

## Features

- **Multiple Google Groups.** One dedicated collector mailbox joins every group. Each message is attributed to its group through `List-Id`, and a message sent to several groups is stored once.
- **Classification by conversation.** A Gmail thread counts as one item, however many replies it has. Internal replies mark it as "Replied" and are not counted as new requests.
- **Ad and noise filtering.** Rules catch spam, promotions, bulk mail, bounces, and auto-replies before any model call. Excluded mail is marked, never deleted, and can be restored from the console.
- **Fixed categories with low / medium / high priority.** Priority comes from per-category defaults and manual overrides, not from the model.
- **Daily and weekly digests.** Recipients are configured by group, category, and period, and each rule has its own language.
- **Continuous improvement from annotations.** When parsing or classification is wrong, an admin annotates the correct result. After confirmation, it becomes either a candidate few-shot example or a held-out evaluation case, never both. The system also proposes allow and block list entries, category hints, prompt changes, and cleaning rules. Every global change needs admin confirmation and must pass an evaluation gate.
- **Works before the mailbox is ready.** Ingestion, the model, sending, and sign-in each have a local implementation (file import, fake model, local outbox, dev login), selected by configuration.
- **Admin console.** Overview, daily and weekly digests, conversation detail with annotation, review queue, improvement center, excluded mail, delivery log, job log, and settings.
- **English and Chinese.** English by default, with a language switch in the top-right corner.

## Categories

The initial business categories, plus "Unclassified" for mail that fits none of them:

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

Priorities are not assigned yet. Until they are, every category defaults to medium, and defaults can be changed in Settings without a code change.

## How it works

```mermaid
flowchart LR
  groups[GoogleGroups] --> collector[CollectorMailbox]
  collector --> sync[IncrementalSync]
  sync --> filter[RuleFilters]
  filter --> llm[ClassifyAndSummarize]
  llm --> db[(PostgreSQL)]
  db --> digest[DailyAndWeeklyDigest]
  digest --> email[EmailRecipients]
  db --> console[AdminConsole]
  console -->|"annotations"| improve[ExamplesVersionsEvaluation]
  improve --> llm
```

This is a simplified flow. See [Docs/architecture.md](Docs/architecture.md) for the ordered parsing/threading/cleaning stages, ingestion, filtering rules, model output, continuous improvement, reliability, and internationalization.

## Design choices

- One collector mailbox joins every Google Group. Messages are split by `List-Id`, not by connecting each person's inbox.
- A conversation is one item. Five replies from the same customer are not five summaries.
- Mail that fits none of the business categories is `Unclassified`. Bounces and auto-replies are system notifications, counted apart from ads.
- Priority is low, medium, or high. It comes from the category default or a manual override. Until defaults are chosen, every category is medium. The model does not assign priority.
- Digests go out by email only. WeChat and other chat channels are not part of this phase.
- The admin console is English by default, with `EN` / `中文` in the top-right corner. Each conversation summary is stored in both languages.
- Email bodies are kept for 90 days. Classifications and digests are kept. The system does not label, move, or delete mail in Gmail.
- Improvement comes from annotations, not fine-tuning. An annotation corrects the current conversation immediately; after confirmation it becomes either a few-shot example or a held-out evaluation case, never both. Global changes take effect only after evaluation and admin approval.
- Every classification records an immutable effective-configuration hash covering the pipeline, example set, group/company-domain mappings, filters, priority settings, and model parameters. Activation and rollback apply to that complete snapshot, so examples or blocklist entries cannot remain accidentally active.
- Gmail, the model, sending, and sign-in are interfaces with local implementations, so development does not wait for the mailbox details.

## Tech stack

- Backend: Python 3.12, FastAPI, SQLAlchemy, Alembic, PostgreSQL with pgvector
- Worker: APScheduler in a separate process, with a Postgres advisory lock
- Frontend: React, Vite, Ant Design, react-i18next
- Model: any OpenAI-compatible API; an embedding model is optional
- Deployment: docker compose (`api`, `worker`, `web`, `postgres`)

## Repository layout

```text
apps/
  api/      FastAPI service and worker: connectors (file, Gmail), pipeline, learning
            (annotations, examples, versions, evaluation), digests, delivery, admin API
  web/      Admin console (React + Ant Design, English and Chinese)
evals/      Synthetic samples, parsing regression cases, and the evaluation script
Docs/       Architecture and design documents (English and Chinese)
```

## Configuration switches

| Setting | Local development | Production |
| --- | --- | --- |
| `MAIL_SOURCE` | `file` (import `.eml` / `.mbox`) | `gmail` |
| `LLM_PROVIDER` | `fake` | `openai` (any OpenAI-compatible endpoint) |
| `CLASSIFIER_PROVIDER` | `fake` (keyword probabilities, no network) | `jev` (TypeSafe; `TYPESAFE_API_KEY`) |
| `EMAIL_SENDER` | `file` (write digests to a local folder) | `gmail` |
| `AUTH_MODE` | `dev` (local admin) | `google` |

## Google Workspace prerequisites

These are needed only when switching to the real mailbox (milestone M3):

1. Create a dedicated collector mailbox, for example `digest-collector@your-domain`.
2. Add it to every Google Group to be summarized, with the subscription set to **Each email**, not a digest.
3. Choose a sender mailbox for outgoing digests.
4. Create a Google Cloud service account and enable domain-wide delegation in the Workspace admin console, with only these scopes:
   - `https://www.googleapis.com/auth/gmail.readonly` for the collector mailbox
   - `https://www.googleapis.com/auth/gmail.send` for the sender mailbox
5. Configure Google sign-in for the admin console, restricted to the company domain.

If admin access is not available, use an Internal OAuth app and authorize both the collector and sender accounts (or both scopes on one account).

Keys and credentials are passed in through environment variables or a key file. Never commit them.

## Roadmap

M1 and M2 have passed local acceptance. Gmail send and receive, Google sign-in, and Jev classification already have code. The live mailbox trial and live Jev validation have not started.

- **M1, running locally:** the full pipeline on imported synthetic mail, browsing and annotation in the bilingual console, strict example/holdout isolation, and local digest preview.
- **M2, improvement loop:** suggestion mining, complete effective-configuration snapshots, versioned example sets, regression gates, forced reprocessing with field locks, and parsing fixtures. Synthetic data proves known behavior, not business accuracy. Acceptance: a deliberately broken category description is blocked by the gate; the candidate and the active configuration are compared on one example set; reprocessing bypasses the classification cache, shows the field diff, keeps locked fields, and a full rollback restores the previous content hash.
- **M3, real mailbox:** connect the real mailbox to the Gmail and Google sign-in code already in the repository, split confirmed real samples into disjoint example and held-out sets, write category descriptions, and start daily and weekly digest delivery with formal metrics after the minimum sample size is reached. Live Jev validation still needs an API key.

Out of scope for phase 1: WeChat, Feishu, DingTalk, and Slack delivery (the channel interface is in place for later), automatic replies, writing labels or changes back to Gmail, parsing attachment contents, and model fine-tuning.

---

## 简体中文

一个内部使用的 AI 邮件整理 Agent。它读取发往多个 Google Group 的邮件，过滤广告和系统通知，按会话归入业务类别并标注优先级，再把每日和每周摘要发给配置好的收件人。管理界面支持中英文，可以查看每期摘要、每个会话的分类结果，以及摘要发给了谁。

> 当前状态：本地邮件处理和持续优化已实现。Gmail 收发、Google 登录和 Jev 分类的代码已经具备。真实邮箱试运行和 Jev 实测还没开始。合成结果只验证已知行为，不代表业务准确率。完整方案见 [架构说明](Docs/architecture.zh-CN.md)。

### 快速开始

需要 Docker 和 Compose 2.24 及以上版本。所有服务都在容器里运行：`postgres`、`migrate`（执行数据库迁移后退出）、`api`、`worker` 和 `web`。

1. 创建配置文件。默认配置不依赖任何外部服务：文件导入、模拟模型、本地发件箱、开发登录。

   ```bash
   cp .env.example .env
   ```

   使用合成样本时，在 `.env` 里设置样本对应的过滤名单：

   ```ini
   ALLOWED_DOMAINS=northwind.example
   BLOCKED_DOMAINS=promo-blast.example
   BLOCKED_SENDERS=newsletter@deals.example
   BLOCKED_KEYWORDS=限时特惠,Limited time offer
   ```

   如果访问不了 Docker Hub，再把 `PYTHON_IMAGE`、`NODE_IMAGE`、`NGINX_IMAGE` 设为镜像源（见 `.env.example`）。

2. 仅首次运行：在 worker 启动前登记 Group 和管理员。第一份处理配置从这些数据生成。之后对 Group 的修改进入候选配置，评测通过并激活后才影响处理。`run` 会先构建镜像、启动 Postgres 并执行迁移。

   ```bash
   docker compose run --rm api email-digest groups add sales@example.com --list-id sales.example.com --name Sales
   docker compose run --rm api email-digest groups add support@example.com --list-id support.example.com --name Support
   docker compose run --rm api email-digest groups add billing@example.com --list-id billing.example.com --name Billing
   docker compose run --rm api email-digest users add admin@example.com --role admin --name Admin
   ```

3. 启动全部服务：

   ```bash
   docker compose up -d --wait
   ```

   打开 <http://localhost:18080>，用 `admin@example.com` 登录（开发登录不需要密码）。API 地址是 <http://localhost:18000/health>，Postgres 在 `localhost:15432`。端口可以用 `WEB_PORT`、`API_PORT` 和 `POSTGRES_PORT` 修改。

4. 导入合成样本，然后重启 worker，让它立即同步和分类，不用等下一次定时运行（最长 5 分钟）：

   ```bash
   docker compose exec api email-digest import /samples/synthetic
   docker compose restart worker
   ```

   大约一分钟后，界面里会出现 28 个客户会话、8 封被排除的邮件和待复核队列。样本日期是 2026 年 11 月 3 日到 6 日，在总览和摘要页面选这几天查看。

5. 查看摘要。每日、每周摘要页面可以直接查看内容。如果要渲染邮件本身，或者在配置了收件规则（设置 → 收件人）之后发送到本地发件箱：

   ```bash
   docker compose exec api email-digest preview daily --date 2026-11-05 --language zh-CN
   docker compose cp api:/app/digest-preview ./digest-preview
   docker compose exec worker email-digest send daily --date 2026-11-05
   docker compose cp worker:/data/outbox ./outbox
   ```

   投递记录页面会列出每一份已发送的摘要，并可以打开它的 HTML。

`docker compose down` 停止服务并保留数据；`docker compose down -v` 会同时删除数据库和发件箱。拉取新代码后运行 `docker compose up -d --build --wait`，启动时会自动执行迁移。worker 日志用 `docker compose logs -f worker` 查看，每次任务运行也会显示在任务日志页面。不用容器开发时，见 [apps/api](apps/api/README.md) 和 [apps/web](apps/web/README.md)。

文档：

- [架构说明（简体中文）](Docs/architecture.zh-CN.md)
- [Architecture (English)](Docs/architecture.md)

已经定下的做法：

- 一个专用收集邮箱加入所有 Google Group，按 `List-Id` 区分来源，不连接每个人的邮箱。
- 按会话整理。同一客户来回多封，只算一件事。
- 对不上 12 个类别的归入 `Unclassified`。退信和自动回复算系统通知，和广告分开计数。
- 优先级分低、中、高，来自类别默认值或人工修改。未确定前全部为中。模型不决定优先级。
- 摘要只发邮件。微信和其他聊天渠道不在本期。
- 管理界面默认英文，右上角切换 `EN` / `中文`。每条会话摘要同时保留中英两份。
- 邮件正文保留 90 天，分类结果和摘要长期保留。不在 Gmail 里打标签、移动或删除邮件。
- 靠人工标注持续改进，不做模型微调。标注立即修正当前会话；确认后只能进入 few-shot 样例库或留出评测集中的一边。全局改动必须评测通过并由管理员确认。
- 每条分类记录完整生效配置哈希，覆盖流水线、样例集、Group / 公司域名映射、过滤规则、优先级设置和模型参数。激活和回退针对整个快照，不会残留新样例或黑名单。
- Gmail、模型、发信和登录都是可替换的接口，有本地实现，开发不用等邮箱信息。

里程碑：M1 和 M2 已完成本地验收。Gmail 收发、Google 登录和 Jev 分类的代码已经具备。真实邮箱试运行和 Jev 实测还没开始。

- M1 本地跑通：用合成邮件跑通全流程，界面可浏览和标注，样例与留出集严格隔离，摘要可输出到本地预览。
- M2 优化闭环：建议挖掘、完整生效配置、版本化样例集、回归门禁、带字段锁的强制重跑和解析用例。合成数据只验证已知行为，不代表业务准确率。验收：故意写坏的类别说明会被门禁拦住；候选配置和当前配置在同一套样例上比较；重跑绕过分类缓存、给出字段差异并守住字段锁，完整回退后内容哈希与旧版本一致。
- M3 接入真实邮箱：用已经具备的 Gmail 收发和 Google 登录接入真实邮箱，把确认后的真实样本拆成互不重叠的样例集和留出集，补全类别说明；样本量达标后启用正式指标并开始发送摘要。Jev 实测仍需要 API 密钥。

第一期不做自动回复、附件解析和模型微调。

主要功能：

- **多个 Google Group 收件**：一个专用收集邮箱加入所有 Group，按 `List-Id` 归属；同一封信发到多个 Group 时只存一份。
- **按会话分类**：一个 Gmail 会话只算一件事；内部回复只把状态标为「已回复」。
- **过滤广告和噪音**：规则先拦截垃圾邮件、促销、群发、退信和自动回复，不调用模型；被排除的邮件只标记不删除，可以在界面里恢复。
- **固定类别，低 / 中 / 高优先级**：优先级来自类别默认值和人工修改，不由模型决定；默认值确定前一律为「中」。
- **每日 / 每周摘要**：按 Group、类别和周期配置收件人，每条规则可以单独选语言。
- **标注驱动的持续优化**：解析或分类不准时，管理员标注正确结果。确认后，它只能成为候选 few-shot 样例或留出评测用例中的一种。系统还会根据标注提出黑白名单、类别提示、提示词和清洗规则建议；所有全局改动都要管理员确认并通过评测。
- **邮箱没到位也能开发**：收件、模型、发信、登录都有本地实现（文件导入、模拟模型、本地发件箱、开发登录），用配置切换。
- **管理界面**：总览、每日和每周总结、会话详情与标注、待复核、优化中心、已排除、投递记录、任务日志、设置。
- **中英双语**：默认英文，右上角切换。

配置开关、接入真实邮箱时的 Google Workspace 准备和技术选型，与上方英文部分一致，详见[架构说明](Docs/architecture.zh-CN.md)。
