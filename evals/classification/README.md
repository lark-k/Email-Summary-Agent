# F94 两套离线分类方案

在仓库根目录执行下列命令。两个入口独立训练、独立评估、独立预测，输出 JSON。代码不连接 Gmail、业务数据库或云模型，也不会发送邮件或建立派发任务。

| 入口 | 输入 | 输出 |
| --- | --- | --- |
| `license` | 主题、首封和当时可见的回复 | 激活故障、通用重置、免费试用、续期、未分类，以及派发建议 |
| `platform` | 非 License 会话中按时间排列的客户发言 | 首封分类、每次追信后的判定、是否自动处理和是否待审 |

## 平台在线推理

平台的 [运行镜像](Dockerfile.runtime) 复用原检查点和参数包，默认在分类容器中使用 NVIDIA GPU。离线训练和复验命令继续使用下面的 CPU 环境。切换设备不会重训模型、改写历史评估文件或修改分类门槛。

在仓库根目录准备好 `f94-cpu:20261217` 和 `F94_BUNDLE_DIR` 后，可只刷新分类服务。

```sh
python evals/classification/compose.py --profile classification up -d --build --no-deps classifiers
docker compose logs --tail 15 classifiers
```

启动脚本先用基础镜像检查 Docker 能否分配 GPU。主机没有 NVIDIA 容器运行时，脚本会在创建容器前选用 CPU 构建。直接运行 `docker compose` 默认申请一块 GPU，无驱动的 Docker 引擎可能在启动容器前拒绝该请求。需要固定使用 CPU 时可设置 `F94_DOCKER_DEVICE=cpu`。

服务启动后执行一次 CUDA 运算检查。Laya 使用单精度。量化 E5 先尝试把原始 ONNX 计算图完整放到 GPU。如果需要混用 CPU 和 GPU 才能运行，就将 E5 整体回退到 CPU，避免跨设备拷贝和量化分数偏移。Laya 仍可独立使用 GPU。设备出错时，对应任务用相同模型在 CPU 上重试，重启服务时重新探测。首次请求后的日志分别显示两条线的实际设备。

在 RTX 5060 Laptop GPU 上实测，原版量化 E5 有不支持 CUDA 的算子，日志中会看到 `platform laya cuda e5 CPUExecutionProvider` 和 `license e5 CPUExecutionProvider`。不同设备下分数可能有差异，联调环境提供[只读对照脚本](../../integrations/license-lab/README.md)。

## 在新电脑上运行

需要支持 Linux 容器的 Docker。以下命令按 Linux x86-64、CPU、Python 3.13.6 验证。用 `evals/classification` 作为构建目录，构建所需的源文件由 [白名单](.dockerignore) 控制。

**快速自检**使用合成分数检查两套实际决策规则。无需下载 E5 或 Laya，不能用它衡量业务准确率。

```sh
docker build -t f94-demo evals/classification
docker run --rm --network none f94-demo
docker run --rm --network none --entrypoint python f94-demo -m unittest discover -s evals/classification/tests
```

**完整 CPU 镜像**在构建时安装推理依赖并显式下载固定版本的公开模型。运行时可以断网。下列第二条命令使用虚构的训练集和查询样本完成特征提取、训练及预测，需要几分钟。

```sh
docker build --build-arg PROFILE=platform --build-arg FETCH_MODELS=1 -t f94-cpu evals/classification
docker run --rm --network none f94-cpu demo --models /opt/models --jobs 2
```

只需 License 时将 `PROFILE` 改为 `license`，演示时添加 `--task license`。若已有模型，可省略 `FETCH_MODELS=1`，将经过校验的模型根目录只读挂载到 `/opt/models`。`PROFILE=platform` 同时支持两个命令。默认的 `demo` 镜像只包含数值计算环境。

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

## 从训练到部署

以下演练先生成四个虚构的 JSONL 文件。`examples` 要求目标目录尚未创建。`--export` 训练并写出新文件。`--bundle` 只加载已训练的参数与特征索引，不需要训练集。真实使用时将训练和查询文件替换成获准使用的同格式数据。

```powershell
$work = "$local/examples"
& $py -m evals.classification examples $work
& $py -m evals.classification license --models "$local/models" --train "$work/license-train.jsonl" --export "$work/license.npz"
& $py -m evals.classification license --models "$local/models" --bundle "$work/license.npz" --input "$work/license-input.jsonl"
& $py -m evals.classification platform --models "$local/models" --train "$work/platform-train.jsonl" --export "$work/platform.npz" --jobs 2
& $py -m evals.classification platform --models "$local/models" --bundle "$work/platform.npz" --input "$work/platform-input.jsonl"
```

训练完成后，可以只在目标机放置相应的受控 `.npz`、查询文件和完整镜像。以下示例将本地文件只读挂载到容器。将 `license` 和两个文件名中的 `license` 一起改成 `platform` 即可运行另一条线。

```powershell
$data = (Resolve-Path $work).Path
docker run --rm --network none --mount "type=bind,src=$data,dst=/data,readonly" f94-cpu license --models /opt/models --bundle /data/license.npz --input /data/license-input.jsonl
```

也可用 `--train ... --input ...` 在当前进程完成一次训练与预测。`--jobs` 控制可并行的 CPU 拟合任务数，默认 1。在子命令前加 `--progress` 可将编码和拟合进度写入标准错误流，例如 `python -m evals.classification --progress platform ...`。内存有限时保留默认值。平台的嵌套分组评估会多次训练分类器，比加载已拟合参数预测耗时得多。

**数据边界**　训练包包含派生的稀疏特征、向量、模型系数和参考标签。即使不含原始正文，也需按训练数据的访问权限管理。使用可信来源的训练包。加载器禁用 pickle，校验任务、格式版本和配置摘要。真实输入、逐条输出、参数包、下载的权重和缓存放在 `local/` 或仓库外，均不随源码分发。

## 向服务器交付已有模型

Git 只提供通用实现、参数、依赖与合成数据。已训练的模型另行受控交付。完整镜像包含 E5 和 Laya，两个 `.npz` 由上面各自的 `--export` 产生。打包时只选择镜像、参数包和运行说明，不要复制训练集、原始邮件、标注表或 `.env`。

1. 在构建机上运行 `docker image save -o f94-cpu.tar f94-cpu`。通过获准的内部渠道把镜像以及 `license.npz`、`platform.npz` 送到目标服务器，核对 SHA-256。
2. 在 Linux x86-64 服务器上执行 `docker image load -i f94-cpu.tar`。把两份参数包放入当前目录的 `models/`，将同格式待预测文件放到 `input/`。容器内运行用户需有只读权限。
3. 用以下命令独立运行两条线。已导入的完整镜像与参数包不依赖服务器上安装 Python、访问互联网或重新训练。

```sh
docker run --rm --network none --read-only --tmpfs /tmp --user "$(id -u):$(id -g)" -v "$PWD/models:/trained:ro" -v "$PWD/input:/input:ro" f94-cpu license --models /opt/models --bundle /trained/license.npz --input /input/license.jsonl
docker run --rm --network none --read-only --tmpfs /tmp --user "$(id -u):$(id -g)" -v "$PWD/models:/trained:ro" -v "$PWD/input:/input:ro" f94-cpu platform --models /opt/models --bundle /trained/platform.npz --input /input/platform.jsonl
```

每条线只加载自己的业务模型。`--export` 使用全部训练数据拟合，五折验证会把每一折的测试会话留出。请用交叉验证核对历史结果，避免在全量拟合后用同一份训练数据计算验收指标。

## JSONL 输入

UTF-8，每行一个会话。输入应已完成归并、去重和脱敏。训练与部署应使用同样的清洗规则。标注和分组字段只用于训练、验证与审计。输出按输入顺序编号，`row` 从 0 开始，不回显正文。示例中的单行只用于展示格式。

### License

```json
{"subject":"Trial","opening":"Can I try this product?","replies":["We need a two-week trial."],"label":"trial","fold":0,"subtype":""}
```

- `subject`、`opening` 是字符串，`replies` 是按时间排列的回复字符串数组，默认空数组。预测时只取这三个字段。
- 训练标签依次为 `activation`、`reset`、`trial`、`renew`、`unclassified`，也接受索引 0–4。`fold` 为预先确定的非负整数，相似会话放在同一折。原实验为 0–4 五折。每类至少覆盖三折，确保内外层训练均含五类。
- `subtype` 是训练负例的业务子类，例如 `Invoice( New)`、`Tech support`、`Inquiry`、`Quote`、`Demo`。未分类发票负例至少覆盖两折，每个训练折都要有账务相关的负例。不能用预测类别代替真实标注。
- 两套逻辑回归等权融合，再做相近类别、回复顺序和专项复核。续期与未分类的分界为 −0.50，专项模型两路分数的均值须大于 0 才支持目标类。详见[固定参数](license/config.json)和[复核逻辑](license/routing.py)。`dispatch` 只表示建议。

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

只有 `--train` 时执行独立交叉验证。下列命令需要有权限的原始归档输入，不能把合成数据当作原实验样本。重新整理数据时保留原始行序、分组编号、折号、抽查键、客户发言顺序及可用字段。使用新数据时去掉 `--check-reference`。

```powershell
& $py -m evals.classification license --models "$local/models" --train "$local/license-train.jsonl" --check-reference
& $py -m evals.classification platform --models "$local/models" --train "$local/platform-train.jsonl" --check-reference
```

| 12 月 17 日的固定方案 | 原实验核对值 |
| --- | --- |
| License 五折 | 3,846 个会话，984 个真实请求。正确派发 905，漏派 65，错派 14，未分类误派 77。四类 Macro F1 为 91.50% |
| 平台首封 | 2,466 个会话，583 个真实业务会话。全部自动 364，业务自动 357，业务覆盖率 61.23% |
| 平台末次未锁定 | 1,530 封客户追信。全部自动 393，业务自动 388，业务覆盖率 66.55%，全程曾进队 507 |

`--check-reference` 同时核对按顺序编码的真实标签与逐项判定的 SHA-256。平台摘要还包含追信顺序、每次改判和入队信息。匹配时退出码为 0，摘要不同为 1，输入或依赖错误为 2。低层浮点计算可能随 CPU 和数值库变化，输出摘要用于发现最终判定变化。

License 使用归档时已有回复，不能据此推算首封效果。平台首封及末次的八类最低自动 F1 均为 82.35%。`automatic_per_class` 只统计自动采用的部分，`full_per_class` 把待审计入漏判。更换分组复测六次时，八类自动 F1 同时达到 80% 的次数为首封 2 次、末次 5 次。这些结果用于离线选型，正式启用仍需独立的新邮件验证。
