# Email Summary Agent

English | [简体中文](#简体中文)

Email Summary Agent organizes mail sent to Google Groups into customer conversations, filters noise and prepares daily and weekly digests. The platform classifier identifies the business topic. A separate License classifier decides whether the customer has requested a specific action that can be routed to an agent.

[Architecture](Docs/architecture.md) · [Offline training and evaluation](evals/classification/README.md) · [License integration lab](integrations/license-lab/README.md) · [Settings](.env.example)

## Choose a starting point

| Goal | Where to start | Expected result |
| --- | --- | --- |
| Try the console | [Quick start](#quick-start) | File input, deterministic keyword decisions, simulated summaries, local outbox and developer sign-in. No mailbox or model credentials required. |
| Use the selected classifiers | [Local inference](evals/classification/README.md#平台在线推理) | An isolated classifier service loads the verified platform and License bundles. Summaries can stay local with `LLM_PROVIDER=fake`. |
| Deploy real summaries | [Server checks](Docs/architecture.md#real-summaries-on-a-server) | Keep the two classifiers local. Require a real summary service and verify bilingual output with a synthetic quote request. |
| Follow a License request | [Integration lab](integrations/license-lab/README.md) | Separate local data and approvals. The mail console is on port 18180, the test License Server on 18181 and the Agent on 18182. |
| Connect a real mailbox | [Workspace prerequisites](Docs/architecture.md#ingestion) | Gmail ingestion, delivery and Google sign-in have separate settings. Live acceptance is pending. |

## Quick start

Use a fresh checkout and Docker Compose 2.24 or later. From the repository root, copy `.env.example` to `.env` **only if you do not already have one**. Use `cp .env.example .env` in a shell or `Copy-Item .env.example .env` in PowerShell. Keep the file, fake model and development sign-in defaults. Set these four entries for the synthetic mail.

```ini
ALLOWED_DOMAINS=northwind.example
BLOCKED_DOMAINS=promo-blast.example
BLOCKED_SENDERS=newsletter@deals.example
BLOCKED_KEYWORDS=限时特惠,Limited time offer
```

The default host ports are `WEB_PORT=18080`, `API_PORT=18000` and `POSTGRES_PORT=15432`. If needed, configure an approved mirror for `PYTHON_IMAGE`, `NODE_IMAGE` and `NGINX_IMAGE` before building.

On first use, register all groups before the first pipeline run or worker startup. That first run captures the initial processing configuration. Subsequent group edits go into a candidate configuration. Compose starts PostgreSQL and runs migrations as dependencies.

```sh
docker compose build api web
docker compose run --rm api email-digest groups add sales@example.com --list-id sales.example.com --name Sales
docker compose run --rm api email-digest groups add support@example.com --list-id support.example.com --name Support
docker compose run --rm api email-digest groups add billing@example.com --list-id billing.example.com --name Billing
docker compose run --rm api email-digest users add admin@example.com --role admin --name Admin
docker compose run --rm api email-digest run /samples/synthetic
docker compose up -d --wait
```

Open [the console](http://localhost:18080) and sign in as `admin@example.com`. Check [API health](http://localhost:18000/health). The migration container should exit with code 0. The supplied files cover **3–6 November 2026**. On a clean database the above settings give 28 classified conversations and 8 excluded messages. Use the sample dates in the console. These counts check the pipeline. Measuring accuracy requires independently labeled business mail.

Preview the daily digest without sending email. The sample for 5 November contains six conversations.

```sh
docker compose exec api email-digest preview daily --date 2026-11-05 --language zh-CN
docker compose cp api:/app/digest-preview ./digest-preview
```

To test local delivery, confirm `EMAIL_SENDER=file` and add an enabled daily recipient rule in Settings with a synthetic address. The local outbox gets an HTML file and an email file per recipient. Gmail mode sends real mail.

```sh
docker compose exec api email-digest send daily --date 2026-11-05
docker compose cp api:/data/outbox ./outbox
```

Use `docker compose logs --tail 50 worker` to inspect jobs. Stop with `docker compose down` to keep the volumes. After code changes, run `docker compose up -d --build --wait`. To import more mail, use `docker compose exec api email-digest import /samples/synthetic` with the mounted path you need. Import stores messages for the worker. Repeating the same import reuses the stored messages.

## How the two classifiers work

Both workflows read the same cleaned customer messages. The [13 initial platform categories](Docs/architecture.md#platform-classification-from-first-contact-through-follow-ups) and [five License outcomes](Docs/architecture.md#license-intent-and-specialist-checks) answer different questions. The selected models use frozen encoders and separately trained classifiers. The quick start exercises the application with a simpler offline policy.

| Aspect | Platform categorization | License request detection |
| --- | --- | --- |
| Decision | Classify the first customer message, then reconsider on each follow-up until a human locks the category. | Classify the request in context, check later actions and recheck ambiguous cases. |
| Method | Multilingual E5 and Laya features, support vector machines, ridge regression, a logistic business-fit model and calibrated class probabilities. | Multilingual E5 and text features, two equally weighted groups of logistic regressions, pairwise checks and specialist classifiers. |
| Output | Twelve business categories plus Unclassified. The console shows up to three original business probabilities. Eight business categories are eligible for automatic acceptance by the trained platform model. | Activation failure, reset, new trial, renewal or unclassified. Only a clear request for one of the first four can enter dispatch. Scores are decision values. |
| Review | Fit, evidence, score gaps, disagreement, sampling and manual locks affect the decision. | Ambiguous requests such as password resets and renewal invoices need verification. The Agent has a separate approval step for changes. |

For example, a customer may ask both for a renewal and for an invoice. The platform can keep the invoice category while the License request waits for review. An invoice category alone never authorizes renewal. See [coordination and review](Docs/architecture.md#classification-and-priority).

## Training, evaluation and changes

- Reviewers can label the same conversation independently. Predictions, votes and the resolved result remain distinguishable. Both lines share a permanent boundary between training and evaluation groups.
- In **Training & evaluation**, administrators can compare final labels with original predictions by model version. **Training exports** previews the entire workflow, lists exclusions and downloads a JSONL file for `--train`. Use **Export history** to check file positions and data versions.
- [Offline experiments](evals/README.md) cover synthetic checks, grouped cross-validation, model export and replay. Each line has its own labels, denominators and metrics. Keep trained bundles, real mail and experiment outputs private.
- **Model evaluation** shows both active workflows, including bundles deployed without a training export. Open either model to inspect its policy, SHA-256 and any matching historical cross-validation results.
- With local classifiers enabled, register a fitted `.npz` against its training export and start a [resumable evaluation](Docs/architecture.md#independent-model-evaluation). Compare versions on the same data and scoring protocol, inspect individual predictions and replay coordination on shared cases.
- Propose a model from a complete report. The [release gate](Docs/architecture.md#console-evaluation-and-release-gate) separately evaluates both configurations in batches. Confirm activation or restore the previous version from the same page.
- The example library and Jev integration have been retired. Historical configurations can still be inspected and restored. Read the [migration notes](Docs/architecture.md#configuration-and-rollback) before upgrading an older database.

## Service map

| Component | Responsibility |
| --- | --- |
| [API and worker](apps/api/README.md) | FastAPI, PostgreSQL, migrations, scheduled ingestion, classification, review, summaries, delivery and audit. |
| [Web console](apps/web/README.md) | Bilingual React interface, scoped access, conversation details, review queue and configuration management. |
| [Classifiers](evals/classification/README.md) | Separate CPU training and optional local GPU inference. The runtime checks model hashes. |
| [License lab](integrations/license-lab/README.md) | File-only integration, test data, human approval and receipt reconciliation. |

---

## 简体中文

邮件摘要平台按会话整理多个 Google 群组的来信，过滤广告和系统通知，生成中英文摘要、日报和周报。每个会话分别判断客户在咨询哪类业务，以及是否提出了明确的 License 操作请求。

[架构说明](Docs/architecture.zh-CN.md) · [离线训练与评测](evals/classification/README.md) · [License 联调](integrations/license-lab/README.md) · [配置示例](.env.example)

### 选择运行方式

| 目的 | 入口 | 可以验证的内容 |
| --- | --- | --- |
| 体验控制台 | [快速开始](#快速开始) | 从文件收件，按关键词模拟分类，生成模拟摘要，使用本地发件箱和开发登录。无需邮箱或模型密钥。 |
| 使用选定的两套模型 | [本地推理](evals/classification/README.md#平台在线推理) | 独立分类服务加载经过校验的平台和 License 参数包。摘要可继续使用 `LLM_PROVIDER=fake`。 |
| 在服务器启用真实摘要 | [部署与验收](Docs/architecture.zh-CN.md#服务器真实摘要) | 保留两套本地分类器，要求使用真实摘要服务，用合成询价邮件验证中英文输出。 |
| 跟踪 License 请求 | [独立联调环境](integrations/license-lab/README.md) | 本地邮件平台、测试授权服务和 Agent 分别使用端口 18180、18181、18182，数据与审批流程独立。 |
| 接入真实邮箱 | [Workspace 接入条件](Docs/architecture.zh-CN.md#收件与真实邮箱接入) | Gmail 收件、发信和 Google 登录分别配置，真实邮箱验收尚待完成。 |

### 快速开始

使用全新工作目录和 Docker Compose 2.24 或更高版本。在仓库根目录执行 `cp .env.example .env`，PowerShell 可用 `Copy-Item .env.example .env`。已有配置请保留原文件。确认使用文件收发、模拟模型和开发登录，再按合成邮件的规则修改以下四项。

```ini
ALLOWED_DOMAINS=northwind.example
BLOCKED_DOMAINS=promo-blast.example
BLOCKED_SENDERS=newsletter@deals.example
BLOCKED_KEYWORDS=限时特惠,Limited time offer
```

默认宿主机端口为 `WEB_PORT=18080`、`API_PORT=18000`、`POSTGRES_PORT=15432`。构建时如需镜像源，可按配置示例调整 `PYTHON_IMAGE`、`NODE_IMAGE` 和 `NGINX_IMAGE`。

第一次运行时，先登记所有群组和管理员，再处理邮件并启动工作进程。首次处理会保存初始生效配置，之后的群组变更进入候选配置。Compose 会先启动 PostgreSQL 并执行迁移。

```sh
docker compose build api web
docker compose run --rm api email-digest groups add sales@example.com --list-id sales.example.com --name Sales
docker compose run --rm api email-digest groups add support@example.com --list-id support.example.com --name Support
docker compose run --rm api email-digest groups add billing@example.com --list-id billing.example.com --name Billing
docker compose run --rm api email-digest users add admin@example.com --role admin --name Admin
docker compose run --rm api email-digest run /samples/synthetic
docker compose up -d --wait
```

打开[控制台](http://localhost:18080)，用 `admin@example.com` 开发登录。[健康检查](http://localhost:18000/health)应返回成功，迁移容器正常退出码为 0。选择 **2026 年 11 月 3 日至 6 日** 查看样本。按上述设置在空库运行，应有 28 个已分类会话、8 封被排除的邮件。这些数量用于核对流程，业务准确率需另行评测。

预览 11 月 5 日的中文日报，预期包含 6 个会话。以下命令只导出文件。

```sh
docker compose exec api email-digest preview daily --date 2026-11-05 --language zh-CN
docker compose cp api:/app/digest-preview ./digest-preview
```

如需验证本地投递，先确认 `EMAIL_SENDER=file`，在设置中用虚构地址添加一条已启用的日报收件规则。每位收件人对应一个 HTML 文件和一个邮件文件。Gmail 模式会真实发信。

```sh
docker compose exec api email-digest send daily --date 2026-11-05
docker compose cp api:/data/outbox ./outbox
```

用 `docker compose logs --tail 50 worker` 查看任务日志。`docker compose down` 停止服务并保留数据卷，更新代码后用 `docker compose up -d --build --wait` 重建。后续导入可执行 `docker compose exec api email-digest import /samples/synthetic`，按需替换为已挂载的文件路径。导入负责入库，工作进程负责后续处理，重复导入会去重。

### 两条业务线怎样分类

两条线共用清洗后的客户来信，分别使用固定的编码器和离线训练的分类器。[平台 13 类](Docs/architecture.zh-CN.md#平台业务分类从首封到追信)回答客户咨询的业务，[License 五种结果](Docs/architecture.zh-CN.md#license-意图识别与专项复核)回答是否有明确的操作请求。快速开始使用简化的本地演示策略。

| 对比项 | 平台首封分类与追信改判 | License 意图识别与专项复核 |
| --- | --- | --- |
| 判定方式 | 首封分类，客户追信时重新核对，人工锁定后保留类别。 | 五类同时判断，按回复顺序核对客户动作，对容易混淆的请求做专项复核。 |
| 模型 | 多语种 E5 和 Laya 提取语义特征，支持向量机和岭回归计算分类分数，逻辑回归估计业务匹配度，再计算类别概率。 | 多语种 E5 结合文本特征，两组逻辑回归等权融合，再做相近类别比较和专项判断。 |
| 输出 | 12 个业务类别加未分类。界面显示前三候选的原始概率，训练模型允许其中 8 个业务类别自动通过。 | 激活故障、通用重置、免费试用、现有授权续期或未分类。前四类明确请求才可能派发，模型输出为决策分。 |
| 复核 | 综合匹配度、业务证据、候选差距、模型分歧、抽查和人工锁定。 | 密码重置、续期与发票混合诉求等需要核实。涉及实际操作的提案另由 Agent 侧的审批人确认。 |

例如，客户同时询问授权续期和发票，平台可以保留发票类别，License 线则等待人工核实。发票类别本身不会触发续期。详见[双线判定与协调](Docs/architecture.zh-CN.md#分类与优先级)。

### 训练、评测与变更

- 多人可以独立标注同一会话，模型原始预测、各人标注和最终结论分别保留。两条线共用相似分组，测评组永久隔离。
- 管理员可在「训练与测评会话」按参数包版本查看「人工与模型不一致」的会话。进入「训练集导出」核对本业务线的纳入与排除清单，下载供 `--train` 使用的 JSONL。在「导出记录」中可按批次核对文件行号和数据版本。
- [离线实验](evals/README.md)涵盖合成用例、分组交叉验证、模型导出与预测。两条线分别统计标签、样本量和指标。真实邮件、训练参数和实验结果保存在受控目录。
- 在「模型评测」查看平台和 License 当前生效的方案。没有训练导出批次的既有部署也能查看策略、参数包 SHA-256 和匹配的历史交叉验证成绩。
- 启用本地分类服务后，将离线训练的 `.npz` 登记到对应导出批次。[启动评测](Docs/architecture.zh-CN.md#独立模型评测)后自动分批，可断点续跑。可以比较相同测评集、相同评分规则下的版本，按类别查看判错会话，或在共同样本上核对双线协调结果。
- 从完整报告生成单条业务线的候选配置。[上线校验](Docs/architecture.zh-CN.md#控制台评测与上线门禁)会分别对生效和候选配置进行分批评测。管理员确认后可激活，也可在原页回退。
- 样例库和 Jev 已下线，历史配置仍可查看和回退。升级旧库前请阅读[迁移说明](Docs/architecture.zh-CN.md#配置与回退)。

开发入口包括 [API 与工作进程](apps/api/README.md)、[双语管理界面](apps/web/README.md)、[分类服务](evals/classification/README.md)和[独立联调环境](integrations/license-lab/README.md)。
