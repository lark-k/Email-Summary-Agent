"""Offline batch entry point. The two classifiers have no access to each other's results."""

import argparse
import json
import logging
import sys
from pathlib import Path

REFERENCE = {
    "license": "04509c854ca867c9e53ec92af551a8447ffa472bba904f4e954d037df47d2ca8",
    "platform": "5440ef85f44224785a6963e96edde7d930ec09036352793cc74f04bd1d3b6bba",
}


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--progress", action="store_true", help="write stage counts to stderr")
    commands = parser.add_subparsers(dest="task", required=True)
    examples = commands.add_parser("examples", help="write fictional JSONL examples")
    examples.add_argument("destination", type=Path)
    models = commands.add_parser(
        "models", help="verify, copy or explicitly download pinned checkpoints"
    )
    models.add_argument("root", type=Path)
    models.add_argument("--profile", choices=["license", "platform"], default="platform")
    source = models.add_mutually_exclusive_group()
    source.add_argument(
        "--download",
        action="store_true",
        help="fetch missing public files from the frozen revisions",
    )
    source.add_argument(
        "--source", type=Path, help="copy missing files from another checkpoint root"
    )
    for task in ("demo", "license", "platform"):
        p = commands.add_parser(task)
        p.add_argument("--jobs", type=int, default=1, help="parallel CPU fits (default 1)")
        p.add_argument("--models", type=Path, required=task != "demo", help="local checkpoint root")
        if task == "demo":
            p.add_argument(
                "--task", dest="demo_task", choices=["license", "platform", "both"], default="both"
            )
        else:
            source = p.add_mutually_exclusive_group(required=True)
            source.add_argument("--train", type=Path, help="labelled JSONL")
            source.add_argument("--bundle", type=Path, help="previously exported local model")
            mode = p.add_mutually_exclusive_group()
            mode.add_argument(
                "--export",
                type=Path,
                help="fit all training rows and write a new private NPZ bundle",
            )
            mode.add_argument(
                "--input",
                type=Path,
                help="predict a separate unlabelled JSONL instead of cross-validation",
            )
            mode.add_argument(
                "--check-reference",
                action="store_true",
                help="verify the original ordered cohort against the frozen decisions",
            )
    args = parser.parse_args()
    if getattr(args, "jobs", 1) < 1:
        parser.error("--jobs must be positive")
    if getattr(args, "bundle", None) is not None and args.input is None:
        parser.error("--bundle requires --input")
    if getattr(args, "export", None) is not None and args.export.exists():
        parser.error("--export needs a new output path")
    return args


def main():
    args = arguments()
    if args.progress:
        log = logging.getLogger("evals.classification")
        log.addHandler(logging.StreamHandler())
        log.setLevel(logging.INFO)
    try:
        if args.task == "examples":
            from .demo import examples

            report = examples(args.destination)
        elif args.task == "models":
            from .checkpoints import prepare

            report = prepare(args.root, args.profile, download=args.download, source=args.source)
        elif args.task == "demo":
            from .demo import run

            report = run(args.demo_task, args.models, args.jobs)
        else:
            if args.task == "license":
                from .license.run import run
            else:
                from .platform.run import run
            report = run(
                args.train,
                args.input,
                args.models,
                args.jobs,
                export=args.export,
                bundle=args.bundle,
            )
            if args.check_reference:
                report["matches_reference"] = report["decision_sha256"] == REFERENCE[args.task]
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if report.get("matches_reference", True) else 1
    except (OSError, ValueError, ImportError) as exc:
        print(f"{args.task}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
