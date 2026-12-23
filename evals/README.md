# Evaluation and training

Start with the [selected platform and License classifiers](classification/README.md). The [architecture](../Docs/architecture.md#offline-training-and-evaluation) describes training eligibility, held-out cases, what the console scores and how to interpret the release gate.

| Path | Purpose |
| --- | --- |
| `samples/synthetic/` | Synthetic emails with an expected-results manifest. Used only for pipeline smoke tests, parsing regression, and deterministic rule tests, never as evidence of business accuracy. See its [README](samples/synthetic/README.md). |
| `samples/check_synthetic.py` | Check that every synthetic file parses and matches the manifest one to one. |
| `parsing/` | Parsing regression cases pair each raw email with the expected cleaned result. See its [README](parsing/README.md). |
| `run_eval.py` | Score a held-out fixture for macro F1, recall, confusion, ad false positives and parsing pass rate. |
| `fixtures/held_out.json` | Synthetic cases used only to check those scores. |
| [`classification/`](classification/README.md) | Platform decisions at first contact and after customer follow-ups, License intent and routing checks, cross-validation, export and batch prediction on CPU. |
| `classifier_poc.py` | Standalone LLM and GLiNER comparison on the same conversation inputs. |
| `fixtures/classifier_poc_boundary.jsonl` | 52 synthetic English and Chinese cases covering all 13 initial labels, including deliberately misleading subjects and closely related requests. |
| `fixtures/classifier_poc_annotated.jsonl` | 78 additional bilingual synthetic cases with simulated annotation rationale and a confusable category. |

## Check the pipeline and the scoring formulas

Activate the [API development environment](../apps/api/README.md) and run these commands from `apps/api`.

```sh
python ../../evals/samples/check_synthetic.py
python ../../evals/parsing/run_parsing.py
python ../../evals/run_eval.py
```

The first command verifies the manifest. The parsing suite compares cleaned messages with the expected results. The scoring fixture supplies **predictions as input**. Its three cases give macro F1 of 0.5556, an ad false-positive rate of 0.3333 and a parsing pass rate of 1.0. Those values check the formulas only.

## Run the two classifiers

From the repository root, run the decision rules on synthetic scores without downloading encoder checkpoints.

```sh
docker build -t mail-classifier-demo evals/classification
docker run --rm --network none mail-classifier-demo
```

For real feature extraction, follow the [CPU training and prediction steps](classification/README.md#训练交叉验证和预测). The two commands use different labels and populations.

- **Platform** uses E5 and Laya, text and action evidence, calibrated category probabilities and a separate business-fit check. Compare first and latest decisions on the same conversations. Report automatic coverage together with per-class quality and review volume.
- **License** combines two groups of one-vs-rest logistic regressions over local E5, text and action features, then applies pairwise checks, reply order and specialist checks. Score four actionable intents against all mail, including unclassified negatives. Report missed, wrong and false dispatch separately.

Review the [JSONL formats](classification/README.md#jsonl-输入) before using an approved training export. Keep similarity groups intact across both lines. Never use permanently isolated cases for threshold selection. Store run metadata, decision hashes and [per-run charts](classification/README.md#每轮评测报告) with the data owner. The console supports [independent model evaluation](../Docs/architecture.md#independent-model-evaluation) for both lines. The separate release gate scores the coordinated platform category.

## Optional LLM and GLiNER comparisons

The comparison tools below are independent of the two selected classifiers.
From the repository root, activate a separate Python 3.12 environment. Install the API and [comparison dependencies](requirements-comparison.txt) together. The latter supply ONNX Runtime, tokenizers and the numerical packages used by the optional historical License helpers. Installing the API alone omits those packages.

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
The exploratory example below uses the ignored local mail directory. For cloud inference, use the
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

### Historical License comparisons

The standalone experiments in [this directory](./) read authorized tracking workbooks, freeze tuning and holdout groups, and compare linear text features, local GLiNER variants and E5. Reuse the same frozen data, groups and record of prior exposure for all comparisons. These helpers are separate from the selected two-workflow training commands.

Use the comparison environment prepared above. The following optional PowerShell example locates the License threshold and E5 modules by purpose. Set `GROUP_SOURCE` to the authorized directory with both `*-group-tracker.xlsx` files and their matching Groups exports. Use a new output directory each time.

```powershell
$thresholds = (Get-ChildItem evals -Filter "*_thresholds.py" | Where-Object { $_.Name -notlike "*_platform_*" }).BaseName
$encoder = (Get-Item -Path "evals/*_e5.py").BaseName
$out = "evals/classification/local/comparison/license-$(Get-Date -Format yyyyMMdd-HHmmss)"
python -m "evals.$thresholds" freeze --source $env:GROUP_SOURCE --output-dir $out
python -m "evals.$thresholds" linear --output-dir $out --model linear-word --split tuning
python -m "evals.$thresholds" linear --output-dir $out --model linear-word-char --split tuning
python -m "evals.$encoder" --run-dir $out --checkpoint evals/classification/local/models/multilingual-e5-small --split tuning
```

Cloud comparisons require separate approval. Their input preparation consults the running Compose API for content restrictions. Configure the provider, model, credentials and budget explicitly. The [fixtures directory](fixtures/) includes 20 synthetic License boundary cases. A cloud smoke test still sends a real request. The selected classifiers train, predict and run tests without cloud credentials.
