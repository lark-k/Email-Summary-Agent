"""Run F94 cloud comparisons on locally gated inputs, with one independent request per case."""

from __future__ import annotations

import argparse
import json
import sqlite3
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from evals.classifier_poc import Prediction, Predictions
from evals.f94_candidates import catalog
from evals.f94_thresholds import CODES, DEFAULT_OUTPUT, DISPATCH, SEED, check_alignment, tune
from evals.poc_data import fingerprint, load_dataset, prepare_dataset, write_json
from evals.poc_models import InferenceError, LLMClassifier, scores_for

from app.core.config import Settings
from app.core.db import create_db_engine, create_session_factory
from app.llm.base import TokenUsage
from app.llm.budget import DbTokenBudget, MemoryTokenBudget

PROMPTS = {
    "fulfillment": (
        "Classify the License action evidenced in this exchange, including fulfillment. A trial "
        "request, delivery of a trial key, or confirmation of an evaluation entitlement is "
        "trial. Extension of an existing license, a renewal request or confirmation that a new "
        "term was issued is renew. A quote or invoice alone without an actual extension request "
        "or confirmed extension is unclassified. Activation instructions included in routine "
        "delivery do not imply activation failure. Use activation for an actual activation "
        "problem, and reset for a requested or confirmed release, reset or device transfer. "
        "Other issues and informational questions are unclassified. Consider both subject and "
        "body; an action may be stated without any question."
    ),
    "plain": "Classify the customer's current request into the five listed categories.",
    "contrast": (
        "Identify the concrete next action requested from the recipient. An expired term with "
        "an explicit extension request is renewal. A request to issue an evaluation entitlement "
        "is trial. Failure to activate or register a current key is activation. Release of an "
        "existing device binding, reset or transfer of access is reset. Distinguish product "
        "errors from activation problems and distinguish a price or paperwork request from "
        "an actual extension request. If there is no actionable request matching the four "
        "license actions, use unclassified. Judge English or Chinese text by the same rules."
    ),
}


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def make_panel(data, folder):
    # Fixed before inspecting real cloud success rates. Case IDs hash the original thread URL.
    tuning = sorted((c for c in data.cases if c.split == "tuning"), key=lambda c: c.case_id)
    clusters = _read(folder / "split.json")["clusters"]
    ids = {c.case_id for c in tuning[:576]}
    base_count = len(ids)
    counts = Counter(c.category for c in tuning if c.case_id in ids)
    used = {clusters[k] for k in ids}
    for label in DISPATCH:
        candidates = sorted(
            (c for c in tuning if c.category == label and c.case_id not in ids),
            key=lambda c: fingerprint([SEED, c.case_id]),
        )
        for case in candidates:
            if counts[label] >= 20:
                break
            cluster = clusters[case.case_id]
            if cluster not in used:
                used.add(cluster)
                ids.add(case.case_id)
                counts[label] += 1
    manifest = {
        "source_dataset_version": data.version,
        "case_ids": sorted(ids),
        "method": "first 576 hashed thread IDs; fixed-seed unique-cluster top-ups to 20",
        "base_count": base_count,
        "support": dict(counts),
        "seed": SEED,
    }
    path = folder / "tuning-panel.json"
    if path.exists():
        if _read(path) != manifest:
            raise ValueError("frozen tuning panel differs")
    else:
        write_json(path, manifest)
    return ids


def synthetic_dataset():
    # Accept only the repository's hand-written test fixture via the synthetic entry point.
    fixture = Path(__file__).with_name("fixtures") / "f94_license_boundary.jsonl"
    with TemporaryDirectory() as directory:
        path = Path(directory) / "catalog.json"
        write_json(path, [c.model_dump() for c in catalog("contrast")])
        return prepare_dataset(fixture, kind="synthetic", catalog=path)


def inputs(folder, split, smoke):
    if smoke:
        data = synthetic_dataset()
        return data, [c for c in data.cases if c.split == split], None
    from evals.f94_cloud_input import current_policy_hash, load_cloud_inputs

    data = load_dataset(folder / "dataset.json")
    if data.kind != "confirmed":
        raise ValueError("cloud comparison requires the confirmed, approved dataset")
    path = folder / f"cloud-inputs-{split}.json"
    gate = load_cloud_inputs(path, data.version, split)
    cases = [c for c in data.cases if c.split == split]
    if set(gate) != {c.case_id for c in cases}:
        raise ValueError("the approved manifest must match the redacted comparison split")
    for c in cases:
        if (c.subject, c.text) != tuple(gate[c.case_id]):
            raise ValueError("the approved payload does not match the redacted comparison dataset")
    policy = _read(path)["policy_hash"]

    def check_policy():
        if current_policy_hash() != policy:
            raise ValueError("external routing policy changed; refresh the input audit")

    check_policy()
    return data, cases, check_policy


def _infer(model, local_usage, case):
    local_usage.tokens = 0
    for attempt in range(3):
        try:
            scores, served = model.infer(case)
            return scores, served, local_usage.tokens
        except InferenceError as exc:
            transient = str(exc).startswith(
                ("LLM HTTP 429", "LLM HTTP 5", "LLM transport", "LLM did not return")
            )
            if not transient or attempt == 2:
                raise
            time.sleep(2**attempt)
    raise AssertionError("retry exhausted")


def _token_budget(settings, smoke):
    tz = ZoneInfo(settings.timezone)
    if smoke:
        return MemoryTokenBudget(settings.llm_daily_token_limit, tz), None
    engine = create_db_engine(settings.database_url)
    return DbTokenBudget(create_session_factory(engine), settings.llm_daily_token_limit, tz), engine


def collect_scores(
    model,
    cases,
    folder,
    configuration,
    *,
    settings,
    smoke,
    workers,
    check_policy,
    name,
    score_codes=CODES,
):
    """Infer one approved case per request, checking policy, budget and immutable cache keys."""
    local_usage = threading.local()
    budget, engine = _token_budget(settings, smoke)

    def usage(response):
        if response.is_success:
            response.read()
            payload = response.json()
            if "usage" not in payload:
                raise InferenceError("provider did not report token usage")
            counts = TokenUsage(
                prompt_tokens=payload["usage"]["prompt_tokens"],
                completion_tokens=payload["usage"]["completion_tokens"],
            )
            budget.record("openai", payload.get("model") or model.model, counts)
            local_usage.tokens += counts.total_tokens

    model.client.event_hooks["request"].append(lambda request: budget.check())
    model.client.event_hooks["response"].append(usage)
    folder.mkdir(exist_ok=True, parents=True)
    cache = sqlite3.connect(folder / "cloud-score-cache.sqlite", timeout=30)
    cache.execute(
        "CREATE TABLE IF NOT EXISTS predictions (config TEXT, case_id TEXT, payload_hash TEXT, "
        "result TEXT, model TEXT, tokens INTEGER, PRIMARY KEY (config, case_id))"
    )
    cached = {
        row[0]: row[1:]
        for row in cache.execute(
            "SELECT case_id,payload_hash,result,model,tokens FROM predictions WHERE config=?",
            (configuration,),
        )
    }
    rows = {}
    pending = []
    for case in cases:
        key = fingerprint([case.subject, case.text])
        if case.case_id in cached:
            saved, result, served, tokens = cached[case.case_id]
            if saved != key:
                raise ValueError("cached prediction input changed")
            rows[case.case_id] = (scores_for(json.loads(result), score_codes), served, tokens)
        else:
            pending.append((case, key))
    started = time.monotonic()
    initial = len(rows)
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for start in range(0, len(pending), workers):
                if check_policy:
                    check_policy()
                batch = pending[start : start + workers]
                futures = [(c, key, pool.submit(_infer, model, local_usage, c)) for c, key in batch]
                # Commit successful siblings even if another request failed.
                failure = None
                for case, key, future in futures:
                    try:
                        scores, served, tokens = future.result()
                    except InferenceError as exc:
                        failure = exc
                        continue
                    rows[case.case_id] = (scores, served, tokens)
                    with cache:
                        cache.execute(
                            "INSERT OR REPLACE INTO predictions VALUES (?,?,?,?,?,?)",
                            (configuration, case.case_id, key, json.dumps(scores), served, tokens),
                        )
                if failure:
                    raise failure
                if start // workers % 5 == 0:
                    print(f"{name}: {len(rows)}/{len(cases)}", flush=True)
    finally:
        cache.close()
        model.close()
        if engine is not None:
            engine.dispose()
    return rows, initial, round(time.monotonic() - started, 2)


def score(args):
    folder = args.run_dir / ("synthetic" if args.smoke else "cloud")
    data, cases, check_policy = inputs(folder, args.split, args.smoke)
    if not cases:
        raise ValueError("the audited split is empty")
    settings = Settings(_env_file=args.env_file)
    model = LLMClassifier(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        api_key=settings.llm_api_key.get_secret_value() if settings.llm_api_key else None,
        region=settings.llm_region,
        temperature=0,
        max_tokens=256,
        timeout=settings.llm_timeout_seconds,
        categories=catalog("contrast"),
        instructions=PROMPTS[args.variant],
    )
    if model.host != "api.deepseek.com":
        model.close()
        raise ValueError("this experiment is configured for the approved DeepSeek endpoint")
    name = f"deepseek-{args.variant}"
    run = {
        **model.metadata,
        "variant": args.variant,
        "candidate": name,
        "catalog": [c.model_dump() for c in catalog("contrast")],
        "instructions": PROMPTS[args.variant],
        "input_scope": "one case per request",
    }
    configuration = fingerprint([run, data.version, args.split])
    if args.panel:
        panel_ids = make_panel(data, folder)
        run["tuning_panel_sha256"] = fingerprint(sorted(panel_ids))
        if args.split == "tuning":
            cases = [c for c in cases if c.case_id in panel_ids]
    if args.split == "holdout" and not args.smoke:
        frozen = _read(args.frozen)
        if (
            frozen["dataset_version"] != data.version
            or frozen["run"] != run
            or frozen["split"] != "tuning"
        ):
            model.close()
            raise ValueError("frozen tuning configuration does not match this holdout candidate")
    rows, initial, elapsed = collect_scores(
        model,
        cases,
        folder,
        configuration,
        settings=settings,
        smoke=args.smoke,
        workers=args.workers,
        check_policy=check_policy,
        name=name,
    )
    predictions = Predictions(
        dataset_version=data.version,
        kind=data.kind,
        split=args.split,
        catalog=list(CODES),
        run=run,
        cases=[
            Prediction(
                case_id=c.case_id,
                expected=c.category,
                scores=rows[c.case_id][0],
                served_by=rows[c.case_id][1],
            )
            for c in cases
        ],
    )
    if args.panel and args.split == "tuning":
        expected = {c.case_id: c.category for c in cases}
        if {r.case_id: r.expected for r in predictions.cases} != expected or set(
            expected
        ) != panel_ids:
            raise ValueError("predictions are incomplete for the frozen tuning panel")
    else:
        check_alignment(data, predictions)
    prefix = f"{name}-{args.split}"
    write_json(folder / f"{prefix}-scores.json", predictions.model_dump(mode="json"))
    if args.panel and args.split == "tuning":
        write_json(folder / f"{prefix}-accuracy.json", tune(predictions, objective="accuracy"))
    stats = {
        "total_cases": len(rows),
        "initially_cached": initial,
        "provider_reported_tokens_for_cached_and_new_successful_cases": sum(
            v[2] for v in rows.values()
        ),
        "served_by": sorted({v[1] for v in rows.values()}),
        "elapsed_seconds_this_invocation": elapsed,
    }
    write_json(folder / f"{prefix}-usage.json", stats)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--variant", choices=tuple(PROMPTS), required=True)
    parser.add_argument("--split", choices=("tuning", "holdout"), default="tuning")
    parser.add_argument(
        "--smoke", action="store_true", help="use only the tracked synthetic fixture"
    )
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--panel", action="store_true", help="use the frozen real tuning panel")
    parser.add_argument("--frozen", type=Path)
    args = parser.parse_args()
    if not 1 <= args.workers <= 32:
        parser.error("workers must be in [1, 32]")
    if args.split == "holdout" and not args.smoke and not args.frozen:
        parser.error("frozen tuning report required for real holdout")
    print(json.dumps(score(args), indent=2))


if __name__ == "__main__":
    main()
