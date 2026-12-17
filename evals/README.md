# Evals

| Path | Purpose |
| --- | --- |
| `samples/synthetic/` | Synthetic emails with an expected-results manifest. Used only for pipeline smoke tests, parsing regression, and deterministic rule tests, never as evidence of business accuracy. See its [README](samples/synthetic/README.md). |
| `samples/check_synthetic.py` | Integrity check for the synthetic samples: every file parses and matches the manifest one to one. |
| `parsing/` | Parsing regression cases: raw email plus the expected cleaned result. See its [README](parsing/README.md). |
| `run_eval.py` | Offline scores for a held-out fixture: macro F1, recall, confusion, ad false-kill rate, parsing pass rate. |
| `fixtures/held_out.json` | Synthetic cases used to check those scores. They are not business-accuracy evidence. |
| [`classification/`](classification/README.md) | F94 固定方案。首封分类与追信改判、License 专项复核、独立回放、CPU 模型导出与批量预测。 |
| `classifier_poc.py` | Standalone LLM and GLiNER comparison on the same conversation inputs. |
| `fixtures/classifier_poc_boundary.jsonl` | 52 synthetic English and Chinese cases covering all 13 initial labels, including deliberately misleading subjects and closely related requests. |
| `fixtures/classifier_poc_annotated.jsonl` | 78 additional bilingual synthetic cases with simulated annotation rationale and a confusable category. |

## F94 固定方案

从仓库根目录运行以下命令，用合成分数验证两套决策规则。完整模型、输入格式、训练及部署见[分类实验说明](classification/README.md)。

```sh
docker build -t f94-demo evals/classification
docker run --rm --network none f94-demo
```

## Optional LLM and GLiNER comparisons

The comparison tools below are independent of the two selected classifiers.
For the baseline tests, activate a separate Python environment at the repository root.

```sh
python -m pip install -e "apps/api[dev]" -r evals/requirements-comparison.txt
python -m evals.classifier_poc prepare --manifest evals/fixtures/classifier_poc_boundary.jsonl --kind synthetic --output evals/classification/local/comparison/dataset.json
```

Run these commands from the repository root in a local Python environment with
`apps/api` installed. Install `gliner2[local]==2.2.0` in that environment to run
GLiNER. Use a downloaded, complete checkpoint directory for `--model`, such as
the multilingual Decide model. The LLM uses the project's OpenAI-compatible
settings from the environment and `.env`, including `LLM_BASE_URL`,
`LLM_API_KEY`, and `LLM_MODEL`. It requests JSON mode and validates all scores
locally. Pass `--env-file` to use a different settings file.
[GLiNER2 classification documentation](https://github.com/fastino-ai/GLiNER2/blob/main/tutorial/1-classification.md)

Keep real manifests, scores and frozen inputs in a Git-ignored directory.
The example uses the ignored local mail directory. For cloud inference, use the
provider and mail samples approved under the project's external model policy.

### Prepare the data

Use one JSON object per conversation in the input JSONL. Give each record a
unique `case_id`, a category code and either `subject` plus `text`, or a
`source` path and inclusive 1-based `body_lines` for a Groups export. Set
`thread_id` when it differs from `case_id`. Treat separate messages of the same
conversation as one case.

```powershell
$pocDir = 'evals/samples/demo/mail/poc-review'
python -m evals.classifier_poc prepare --manifest "$pocDir/poc-candidates.jsonl" --source-root 'evals/samples/demo/mail/email-group' --kind exploratory --output "$pocDir/dataset.json"
```

The `exploratory` split is for checking candidate labels and trying the
workflow. To freeze an assessment, set `review_status` to `confirmed` for each
verified row and prepare with `--kind confirmed`. The command cleans and
redacts inputs, rejects repeated conversations and duplicate or near-duplicate
bodies, and takes a deterministic stratified holdout. Singletons stay in
tuning. The default bilingual category catalog comes from the seed migration.
Pass `--catalog` with a JSON array of `code`, `name`, `description` and
`description_zh` objects to freeze a different catalog.

Use `--manifest evals/fixtures/classifier_poc_boundary.jsonl --kind synthetic`
to run the category boundary fixture. The deterministic split gives 39 cases
for tuning and 13 for holdout. Use the synthetic results to check expected
behavior on those scenarios. Report real label accuracy using confirmed mail.

Synthetic fixtures may set `split` to `tuning` or `holdout` on every row.
The annotated fixture prespecifies 52 tuning and 26 holdout cases across the
13 labels. Its annotation fields are reference data for experiments. Dataset
preparation leaves the annotation text out of the model input.

### Run and compare

The example uses the exploratory dataset above. For confirmed data, run the
same commands with `--split tuning` and distinct output filenames.

```powershell
$glinerCheckpoint = $env:GLINER_CHECKPOINT
python -m evals.classifier_poc infer --dataset "$pocDir/dataset.json" --split exploratory --provider llm --output "$pocDir/llm-scores.json"
python -m evals.classifier_poc infer --dataset "$pocDir/dataset.json" --split exploratory --provider gliner --model $glinerCheckpoint --output "$pocDir/gliner-scores.json"
python -m evals.classifier_poc report "$pocDir/llm-scores.json" "$pocDir/gliner-scores.json" --threshold 0.50 --threshold 0.70 --threshold 0.85 --output "$pocDir/report.json"
```

Try LLM prompt variants with `--prompt` pointing to a UTF-8 instructions file,
or override the configured model or temperature. For GLiNER, compare local checkpoints.
If the category descriptions change, prepare a new frozen dataset and run both
models against it. Save each run separately. Threshold changes use the score
files and require no inference.

The report includes the argmax confusion matrix, one-vs-rest ROC-AUC and
support for each category, plus coverage and accuracy among accepted predictions
at each threshold. The macro ROC-AUC uses the categories that have both positive
and negative cases. The thresholded matrix puts low-score and Unclassified
predictions in the review column. For confirmed tuning runs, threshold
selection maximizes accepted accuracy within the `--min-coverage` floor (80%
by default), then prefers higher coverage and a lower threshold.

After selecting model and prompt settings and thresholds on tuning, run
both models on `--split holdout`. Compare their score files with one
`--run-threshold` per file in the same order. The report rejects runs from
different datasets or splits. The dataset hash, model metadata and LLM prompt
hash let you identify the input and settings for each run.

### License 对照实验

`f94_annotations` 读取本地标注工作簿，`f94_thresholds` 固定调参与留出分组、训练线性基线并计算逐类阈值。`f94_candidates` 比较本地 GLiNER 的短描述、对照描述和读出模型。`f94_e5` 提供 E5 对照分数。真实数据需要取得授权，并在实验之间复用相同的输入版本、分组和历史暴露清单。

以下 PowerShell 命令要求 `$env:F94_GROUP_SOURCE` 指向含两份 `*-group-tracker.xlsx` 和对应 Groups 邮件导出的目录。使用新输出目录，避免覆盖历史结果。

```powershell
$out = "evals/classification/local/comparison/license"
python -m evals.f94_thresholds freeze --source $env:F94_GROUP_SOURCE --output-dir $out
python -m evals.f94_thresholds linear --output-dir $out --model linear-word --split tuning
python -m evals.f94_thresholds linear --output-dir $out --model linear-word-char --split tuning
python -m evals.f94_e5 --run-dir $out --checkpoint evals/classification/local/models/multilingual-e5-small --split tuning
```

`f94_cloud_input` 和 `f94_cloud` 仅供获批的云模型对照使用。前者需要运行中的项目 Compose API 读取当前内容限制。后者需要显式配置服务、模型、凭据和预算。`fixtures/f94_license_boundary.jsonl` 含 20 条合成边界用例。云端 `--smoke` 仍会向服务发出请求。固定方案的安装、训练、预测和自动测试均不需要云模型凭据。
