# 平台业务分类与 License 请求识别

在仓库根目录执行下列命令。两条线分别训练、评测和预测，输出 JSON。离线运行无需业务数据库、Gmail 或外部大模型，不建任务、不发送邮件。接入邮件平台后，两条线都会收到保留的客户来信。下表说明各自的离线实验口径。

| 入口 | 输入 | 输出 |
| --- | --- | --- |
| `license` | 主题、首封和当时可见的回复 | 激活故障、通用重置、免费试用、续期、未分类，以及派发建议 |
| `platform` | 非 License 会话中按时间排列的客户发言 | 首封分类、每次追信后的判定、是否自动处理和是否待审 |

## 两套分类方案

**平台按首封和追信分步判断。** [分类模型](platform/models.py)用多语种 E5 和 Laya 提取语义，结合字词、客户动作和附件等线索。支持向量机与岭回归等模型提供分类分数，逻辑回归单独估计业务匹配度。20 组校准结果取平均，给出 12 个业务类别的概率。首封先检查 0.70 的匹配度门槛，再看类别证据。八类允许自动采纳，其他业务类别需复核或补充证据，未分类单独判定。在线详情显示概率最高的三个业务候选。

后续只看当时已到达的客户发言。待审转自动时，第一名通常至少 50%，咨询、报价和演示需 72%，还需领先至少 15 个百分点。改动已自动采纳的类别需要至少 65%、领先至少 20 个百分点并有新证据。例子中首封被识别为咨询，追加明确的演示请求后可能改判为演示。人工锁定的会话保留人工类别。

**License 按操作请求和前后文判断。** [训练程序](license/train.py)使用本地多语种 E5、词句和业务动作，两组一对其余的逻辑回归分别使用基础与扩展上下文特征。缩放后的决策分等权融合，五个类别一起排序。分数可以为负，不能解读为百分比。只有前两名构成指定组合且当前候选在组合内时才做二选一。续期对未分类的分界是 −0.50，试用对未分类的分界为 0，相等时不改判。接着按回复顺序核对动作，专项复核的两路分数均值大于 0 才支持目标类。参见[判定参数](license/config.json)与[专项复核](license/routing.py)。

例如，重置密码不等同于解除设备绑定。发票类会话也可能另有续期诉求。平台归类和 License 派发分别检查，离线输出的 `dispatch` 只是建议。[线上判定与协调](../../Docs/architecture.zh-CN.md#分类与优先级)还会检查版本、上下文、人工复核及任务状态。

## 在新电脑上运行

需要支持 Linux 容器的 Docker。以下命令按 Linux x86-64、CPU、Python 3.13.6 验证。用 `evals/classification` 作为构建目录，构建所需的源文件由 [白名单](.dockerignore) 控制。

**快速自检**用合成分数检查决策规则，无需下载 E5 或 Laya。它不能衡量业务准确率。

```sh
docker build -t mail-classifier-demo evals/classification
docker run --rm --network none mail-classifier-demo
docker run --rm --network none --entrypoint python mail-classifier-demo -m unittest discover -s evals/classification/tests
```

**完整 CPU 镜像**在构建时安装推理依赖并下载固定版本的公开模型，运行时可断网。以下 PowerShell 命令从[根目录 Compose 配置](../../compose.yaml)读取分类服务指定的基础镜像名。若已导入同版本的可信镜像，跳过构建。不要用演示镜像替换基础镜像。

```powershell
$image = (docker compose --profile classification config --format json | ConvertFrom-Json).services.classifiers.build.args.BASE_IMAGE
docker build --build-arg PROFILE=platform --build-arg FETCH_MODELS=1 -t $image evals/classification
docker run --rm --network none $image models /opt/models
docker run --rm --network none $image demo --models /opt/models --jobs 2
```

最后一条命令使用虚构数据完成特征提取、训练及预测。只需 License 时请给镜像另取名称，将 `PROFILE` 改为 `license` 并在演示时添加 `--task license`。已有校验过的检查点时可省略 `FETCH_MODELS=1`，在执行离线命令时将对应目录只读挂载到 `/opt/models`。平台在线运行需要包含两套检查点的完整镜像。

### 本地 Python 环境

使用单独的 Python 3.13 环境。PowerShell 示例使用仓库内已被忽略的 `local/` 目录。Linux 可激活虚拟环境并将 `& $py` 换成 `python`。Linux 上建议先从 PyTorch CPU 源安装匹配的 CPU wheel，或直接使用上面的 Docker 镜像。

```powershell
$local = "evals/classification/local"
python -m venv "$local/venv"
$py = "$local/venv/Scripts/python.exe"
& $py -m pip install -r evals/classification/requirements-platform.txt
& $py -m evals.classification models "$local/models" --download
& $py -m evals.classification models "$local/models"
& $py -m unittest discover -s evals/classification/tests
```

轻量测试用 `requirements.txt`。只运行 License 时可用 `requirements-e5.txt` 并在准备模型时加 `--profile license`。`models` 默认只校验，如需从另一台机器复制，可使用 `models "$local/models" --source <已有模型根目录>`。校验失败时会报错，已有的不同版本文件不会被覆盖。

[模型清单](checkpoints.json) 给出仓库、版本、文件大小与 SHA-256。E5 使用 `multilingual-e5-small` 的 ONNX 量化模型和分词器。平台另需 `laya-multilingual` 的本地编码器配置、分词器及权重。首次准备共约 814 MB。原实验将 Laya 分词器的两个额外标记从列表映射为 `extra_0` 和 `extra_1`。准备命令先验证上游原件，转换后再次验证归档摘要。预测只读本地文件。

## 训练、交叉验证和预测

以下两种运行方法任选其一。`examples` 要求全新目录，并生成四个虚构的 JSONL 文件，分别包含 35 个 License 训练会话、80 个平台训练会话和每条线两个查询。真实训练前先核对[标注用途和分组](../../Docs/architecture.zh-CN.md#用途确认与数据隔离)。系统的训练导出需按下方输入格式转换。禁止将测评组用于训练、调阈值或构造相似特征。

### 使用完整 CPU 镜像

在已设置 `$image` 的 PowerShell 中，为每轮选择一个新目录。容器内计算过程断网，检查点只读，结果保存在本机。Windows 上若重定向生成 UTF-16，请用 PowerShell 7 或将文件另存为 UTF-8 再供其他程序读取。

```powershell
$work = "evals/classification/local/run-$(Get-Date -Format yyyyMMdd-HHmmss)"
$data = (New-Item -ItemType Directory -Path $work -ErrorAction Stop).FullName
$runArgs = @("run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--mount", "type=bind,src=$data,dst=/runs", $image)
docker @runArgs examples /runs/synthetic
foreach ($task in "license", "platform") {
    docker @runArgs --progress $task --models /opt/models --train "/runs/synthetic/$task-train.jsonl" --jobs 2 > "$work/$task-cv.json"
    if ($LASTEXITCODE) { throw "Validation failed for $task" }
    docker @runArgs $task --models /opt/models --train "/runs/synthetic/$task-train.jsonl" --export "/runs/$task.npz" --jobs 2
    if ($LASTEXITCODE) { throw "Export failed for $task" }
    docker @runArgs $task --models /opt/models --bundle "/runs/$task.npz" --input "/runs/synthetic/$task-input.jsonl" > "$work/$task-predict.json"
    if ($LASTEXITCODE) { throw "Prediction failed for $task" }
}
```

### 使用本地 Python

先完成上面的 Python 环境和检查点准备。两条线分别运行，默认一个并行任务。使用新目录防止覆盖上次结果。

```powershell
$work = "$local/run-$(Get-Date -Format yyyyMMdd-HHmmss)"
& $py -m evals.classification examples $work
foreach ($task in "license", "platform") {
    & $py -m evals.classification --progress $task --models "$local/models" --train "$work/$task-train.jsonl" --jobs 2 > "$work/$task-cv.json"
    if ($LASTEXITCODE) { throw "Validation failed for $task" }
    & $py -m evals.classification $task --models "$local/models" --train "$work/$task-train.jsonl" --export "$work/$task.npz" --jobs 2
    if ($LASTEXITCODE) { throw "Export failed for $task" }
    & $py -m evals.classification $task --models "$local/models" --bundle "$work/$task.npz" --input "$work/$task-input.jsonl" > "$work/$task-predict.json"
    if ($LASTEXITCODE) { throw "Prediction failed for $task" }
}
```

| 参数组合 | 作用 | 核对方法 |
| --- | --- | --- |
| `--train` | 按折留出训练组内的验证样本，输出交叉验证指标 | 查看 `*-cv.json` 的 `count`、各类指标和判定摘要。平台嵌套分组拟合可能需要较长时间。 |
| `--train --export` | 用全部获准的训练行拟合并写出新的私有参数包 | 核对任务和文件哈希。输出路径必须不存在。 |
| `--bundle --input` | 加载参数和特征索引，按输入顺序预测 | 两份 `*-predict.json` 中的 `predictions` 各有两行。独立测评还需与保留的真实标签逐条对照。 |
| `--train --input` | 在同一进程训练并预测独立输入 | 不产生可供后续运行加载的参数包。 |

`--jobs` 控制并行拟合数量，内存有限时用 1。`--progress` 必须在子命令前，进度写入标准错误流。

**数据边界**

训练包包含派生的稀疏特征、向量、模型系数和参考标签。即使不含原始正文，也需按训练数据的访问权限管理。使用可信来源的训练包。加载器禁用 pickle，校验任务、格式版本和配置摘要。真实输入、逐条输出、参数包、下载的权重和缓存放在 `local/` 或仓库外，均不随源码分发。

## 登记与评测参数包

使用下方的本地分类服务。管理员在「训练与测评会话 → 训练集导出」选择业务线，下载 JSONL，按上面的 `--train --export` 示例训练。保留原文件的字节内容。当前训练程序在读取时计算 SHA-256，写入包内的 `training_sha256`，改动换行或重新序列化也会改变摘要。使用旧版训练程序生成的包可能没有该字段，此时需人工核对训练来源。

在「模型评测」上传同一业务线的 `.npz`（最大 256 MiB），选择对应的导出批次，确认训练时间。文件本身的 SHA-256 标识参数包版本。登记成功后可[一键分批评测并下载报告](../../Docs/architecture.zh-CN.md#独立模型评测)。登记和评测均不会切换线上版本。

Compose 将登记的参数包保存在私有卷 `model-bundles`，API 可写，分类容器只读。独立评测按完整文件摘要查找登记包。通过「模型评测」切换的版本会在配置中标记 `registered: true`，上线校验和线上推理也会按摘要读取该卷。原部署继续使用 `/trained`。两处分别缓存、校验，缺失时不会相互替代。

迁移到服务器时，一起迁移 PostgreSQL、`model-bundles` 和 `F94_BUNDLE_DIR` 指向的原部署文件，保留回退所需的版本。运行数据库迁移，同步升级 API、工作进程、分类服务和网页。模型方案来自数据库中的生效配置。历史五折结果来自已导入的实验记录，按业务线和完整参数包 SHA-256 匹配。只有模型文件的新数据库不会自动产生这些成绩。

## 平台在线推理

邮件平台的[运行镜像](Dockerfile.runtime)复用完整 CPU 镜像和受控参数包。先完成[根目录快速开始](../../README.md#快速开始)中的基础配置，准备完整镜像，再核对以下条件。

1. 在仓库根目录的 `evals/classification/local/trained/` 放入获准使用的 `platform.npz` 和 `license.npz`。按[默认版本](../../apps/api/app/pipeline/workflow_config.py)或实际生效配置，逐项核对文件的完整 SHA-256。服务优先找以版本哈希命名的 `.npz`，再找同名业务线文件。可保留多个哈希版本以便比较和回退。不要把演练产生的参数包当作默认版本。
2. 在根目录 `.env` 中设置 `COMPOSE_PROFILES=classification` 和 `CLASSIFICATION_URL=http://classifiers:8090`。摘要可继续用 `LLM_PROVIDER=fake`。已有环境应核对当前和候选版本，首次接入服务时未改动的文件演示默认值可切换为已训练模型。自定义配置需在控制台单独审核。
3. 按下方命令从根目录启动。API 和工作进程都需要可达的分类地址。只有检查点、参数包或推理代码变化且地址已配置时，才适合用 `python evals/classification/compose.py --profile classification up -d --build --no-deps classifiers` 单独刷新服务。

```sh
python evals/classification/compose.py up -d --build --wait
docker compose logs --tail 15 classifiers
```

[启动脚本](compose.py)先检查 Docker 能否分配 GPU。无法使用 NVIDIA 容器运行时时，脚本在创建容器前选择 CPU 构建。直接运行 `docker compose` 默认申请一块 GPU。需要指定设备或更换模型挂载目录时，见[分类服务配置](../../compose.yaml)中的 `extends` 和 `volumes`。控制台看到某一条线失败时，先检查服务地址、只读挂载、文件哈希、模型依赖和日志，再重试。服务成功启动后仍要通过一次预测验证版本。

服务启动时检查 CUDA。Laya 使用 IEEE 单精度。原始 E5 计算图面向 CPU，当前 CUDA 执行器无法直接运行其中的动态量化和混合整数矩阵乘法。GPU 镜像在构建时从已校验的原件[生成兼容图](cuda_e5.py)，并校验生成文件的 SHA-256。转换工具仅在构建时安装。原始检查点、分词、参数包和离线实验命令保持不变。

- E5 保留原有量化、归一化和激活函数。GPU 执行全部 96 个矩阵乘法，关闭 TF32。静态权重逐列检查整数累加上界，动态注意力使用双精度，最后在原来的转换位置舍入。
- 首次加载时核对执行器分配，并用短输入和 384 个 token 的长输入逐值比对 CPU 输出。设备不可用、分配不符或比对失败时使用原始 CPU 图。推理时遇到 CUDA 故障，对应任务用相同参数包在 CPU 上重试。
- 两条线首次成功预测后，日志应分别显示 `platform laya cuda e5 CUDAExecutionProvider` 和 `license e5 CUDAExecutionProvider`。这表示矩阵乘法使用 GPU，数值敏感步骤仍由 CPU 处理。跨设备传输有开销，实际耗时随输入变化。可用[联调只读对照脚本](../../integrations/license-lab/README.md)复核判定和分数。

## 向服务器交付已有模型

Git 提供通用实现、参数、依赖与合成数据。已训练的模型另行受控交付。打包时只选择完整镜像、获准使用的参数包和运行说明。不要复制训练集、原始邮件、标注表或 `.env`。

1. 在构建机 PowerShell 中使用上面的 `$image`，执行 `docker image tag $image mail-classifiers:cpu`，再执行 `docker image save -o ../mail-classifiers.tar mail-classifiers:cpu`。把归档、`license.npz`、`platform.npz` 经获准渠道送至目标服务器并校验 SHA-256。归档保存在仓库外。
2. 在 Linux x86-64 服务器上执行 `docker image load -i mail-classifiers.tar`。把两个参数包放入 `models/`，将同格式待预测文件放入 `input/`，允许容器内用户只读访问。
3. 直接运行下列命令，无需在宿主机安装 Python、联网或重新训练。若要用于在线服务，还要将完整镜像标记为目标服务指定的基础镜像名。

```sh
docker run --rm --network none --read-only --tmpfs /tmp --user "$(id -u):$(id -g)" -v "$PWD/models:/trained:ro" -v "$PWD/input:/input:ro" mail-classifiers:cpu license --models /opt/models --bundle /trained/license.npz --input /input/license.jsonl
docker run --rm --network none --read-only --tmpfs /tmp --user "$(id -u):$(id -g)" -v "$PWD/models:/trained:ro" -v "$PWD/input:/input:ro" mail-classifiers:cpu platform --models /opt/models --bundle /trained/platform.npz --input /input/platform.jsonl
```

## JSONL 输入

UTF-8，每行一个会话。输入应已完成归并、去重和脱敏。训练与部署应使用同样的清洗规则。标注和分组字段只用于训练、验证与审计。输出按输入顺序编号，`row` 从 0 开始，不回显正文。示例中的单行只用于展示格式。

管理员可在控制台「训练与测评会话 → 训练集导出」切换平台和 License。先核对可导出数、优先纳入数和排除原因，再下载 JSONL。下载范围始终是该业务线全部符合条件的会话。训练前核对下方各类的分组、训练折和子类要求。文件包含主题和清洗后的客户正文，请在受控环境核对脱敏要求。

将训练文件路径传给相应业务线的 `--train`。文件中的 `key` 是会话编号字符串，`group` 为相似组号。带 `-manifest.jsonl` 后缀的文件供核对批次使用，其中 `position` 从 1 开始，对应训练文件的实际行号。被排除的会话没有行号，`reason` 给出原因。清单中的 `data_version` 可与训练文件的 SHA-256 核对。

### License

```json
{"subject":"Trial","opening":"Can I try this product?","replies":["We need a two-week trial."],"label":"trial","fold":0,"subtype":""}
```

- `subject`、`opening` 是字符串，`replies` 是按时间排列的回复字符串数组，默认空数组。预测时只取这三个字段。
- 训练标签依次为 `activation`、`reset`、`trial`、`renew`、`unclassified`，也接受索引 0–4。`fold` 为预先确定的非负整数，相似会话放在同一折。原实验为 0–4 五折。每类至少覆盖三折，确保内外层训练均含五类。
- `subtype` 是训练负例的业务子类，例如 `Invoice( New)`、`Tech support`、`Inquiry`、`Quote`、`Demo`。未分类发票负例至少覆盖两折，每个训练折都要有账务相关的负例。不能用预测类别代替真实标注。

### 平台

```json
{"key":"example-1","subject":"Product question","messages":[{"opening":"Do you support PDF?"},{"opening":"Please schedule a demo."}],"label":"demo","group":3}
```

- `key` 必须稳定且在输入内唯一，仅用于可重复抽查。`messages` 按时间从早到晚提供客户发言，每条含 `opening`。内部人员和系统回复不触发改判。`locked: true` 表示人工已确认，预测输出保持锁定，不返回新类别。
- 可选字段有 `body`（清洗后的较长正文）、`mode`（`expanded`、`preview` 或 `subject_only`）、`attachments`（附件类型标记数组）、`routing`（收件路径标记数组）、`quoted` 和 `previous`（脱敏后的引用内容）。复核历史结果时须保留归档时可见的这些信息。不要传入原始附件、邮箱地址或未来消息。
- 每次追信只看当时已到达的最近十条客户发言。拼接超过 1,930 个字符时取前 400 与末尾 1,500，再检查签名及引用边界。当前一条消息的证据独立计算。
- `group` 为非负的相似会话组编号。训练按组分五折，标签取[分类表](platform/settings.py)的 13 个代码或索引 0–12。八个自动类别及 `unclassified` 每类至少五个不同组，且各内层训练集须有业务与非业务样本。260 条随附虚构例子仅参与辅助训练。
- 自动类别为桌面与企业技术支持、续费与新购发票、一般咨询、续费与新购报价、演示。其他类别保留复核。`first` 和 `latest` 是候选类别，是否自动采用分别看 `first_automatic` 和 `automatic`。`review` 表示当前待审，`ever_queued` 表示历次是否进入复核队列。低匹配样本按固定规则抽查 5%。
- `updates[].reason` 的 2、4、5、6、7、8、9 分别表示仍待判、升级自动、维持自动、保留前判、转回人工、自动改判、人工锁定。见[准入参数](platform/config.json)和[追信状态转换](platform/followup.py)。

## 复验原实验

单独指定 `--train` 时执行交叉验证。下列命令需要有权限的原始归档输入，不能把合成数据当作原实验样本。重新整理数据时保留原始行序、分组编号、折号、抽查键、客户发言顺序及可用字段。使用新数据时去掉 `--check-reference`。

```powershell
& $py -m evals.classification license --models "$local/models" --train "$local/license-train.jsonl" --check-reference
& $py -m evals.classification platform --models "$local/models" --train "$local/platform-train.jsonl" --check-reference
```

| 2026 年 12 月 17 日的固定方案 | 历史复验值 |
| --- | --- |
| License 分层五折 | 3,846 个会话，984 个真实请求。正确派发 905，漏派 65，错派 14，未分类误派 77。四类宏平均 F1 为 91.50% |
| 平台首封 | 2,466 个会话，583 个真实业务会话。全部自动 364，业务自动 357，业务覆盖率 61.23% |
| 平台末次未锁定 | 1,530 封客户追信。全部自动 393，业务自动 388，业务覆盖率 66.55%，全程曾进队 507 |

`--check-reference` 同时核对按顺序编码的真实标签与逐项判定的 SHA-256。平台摘要还包含追信顺序、每次改判和入队信息。匹配时退出码为 0，摘要不同为 1，输入或依赖错误为 2。低层浮点计算可能随 CPU 和数值库变化，输出摘要用于发现最终判定变化。

License 使用归档时已有回复，不能据此推算首封效果。平台首封及末次的八类最低自动 F1 均为 82.35%。`automatic_per_class` 只统计自动采用的部分，`full_per_class` 把待审计入漏判。更换分组复测六次时，八类自动 F1 同时达到 80% 的次数为首封 2 次、末次 5 次。这些结果用于离线选型，正式启用仍需独立的新邮件验证。

## 每轮评测报告

先明确这轮用的是合成检查、训练组交叉验证，还是独立的冻结测评集。历史模型可能用过后来划入测评集的会话。无法排除重叠时，只报告回放结果。上述历史实验和[导入时的固定划分](../../Docs/architecture.zh-CN.md#用途确认与数据隔离)适用范围不同。历史 License 分层五折与相似组整组留出的对照成绩也要分开。

1. 每轮保留数据版本、分组和折号、语言与标签分布、可用及排除数、清洗规则、代码版本、每个参数包的 SHA-256、阈值、设备、用时和原始结果。对比前先确认会话集合、可见消息时间点和标签口径一致。
2. 对照[评分实现](common/results.py)记录每类真实数 `support`、预测数 `predicted` 和正确数 `correct`。精确率为正确数除以预测数，召回率为正确数除以真实数，F1 为两倍正确数除以真实数与预测数之和。脚本在分母为零时给 0，图表中同时标明样本量，区分没有样本与有样本却全部判错。
3. 合并多份互斥结果时，先按会话去重，检查缺失与失败，再汇总各类的计数并重算精确率、召回率和 F1。各批 F1 的算术平均会受批次大小和类别构成影响。CLI 的交叉验证报告汇总各折留出预测。控制台按配置分批运行，全部完成后分别统计两条线的结果。

| 图表 | 数据和读法 |
| --- | --- |
| 平台首封与末次并列柱图 | 比较 `first`、`latest` 的 `business_automatic / business`。覆盖率包含自动判错的业务会话。另列全部自动数、`updates` 追信次数和 `ever_queued` 曾经入队的会话数。 |
| 平台八类指标图 | 分别绘制 `automatic_per_class` 和 `full_per_class` 的精确率、召回率与 F1。前者只看自动采纳的子集，后者把暂未采纳计作未分类。 |
| License 四类指标和派发结果图 | 展示 `per_class` 和四类等权的 `macro_f1`。把真实请求拆成 `correct_dispatch`、`missed`、`wrong_class`。误派率另算 `false_dispatch / (count - license)`。 |
| 混淆矩阵与版本趋势 | 每行对应真实类别，每列对应预测类别，平台送审单列。需要逐条配对的期望和预测，只有汇总指标时不能还原矩阵。同一批数据、同一业务线才画版本趋势，协调后的类别单独展示。 |

下图以历史复验为例。每行满格代表该行分母的 100%，精确值见右侧。

```text
平台 · 真实业务会话中自动采纳的比例
首封    ████████████▎         357 / 583    61.23%
末次    █████████████▎        388 / 583    66.55%

License · 真实请求的去向
派对    ██████████████████▍   905 / 984    91.97%
漏派    █▎                     65 / 984     6.61%
错类    ▎                      14 / 984     1.42%

License · 未分类会话中被误派的比例
误派    ▌                      77 / 2862    2.69%
```

图后简述变化和下一轮要验证的问题。例如，平台末次比首封多自动采纳 31 个真实业务会话，需同时复查改判错误及入队数。License 的派对比例和四类宏平均 F1 使用不同分母。报告只放汇总与脱敏标识，逐条证据留在受控环境。
