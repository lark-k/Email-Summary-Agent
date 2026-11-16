# Evals

| Path | Purpose |
| --- | --- |
| `samples/synthetic/` | Synthetic emails with an expected-results manifest. Used only for pipeline smoke tests, parsing regression, and deterministic rule tests, never as evidence of business accuracy. See its [README](samples/synthetic/README.md). |
| `samples/check_synthetic.py` | Integrity check for the synthetic samples: every file parses and matches the manifest one to one. |
| `parsing/` | Parsing regression cases: raw email plus the expected cleaned result. See its [README](parsing/README.md). |
| `run_eval.py` | Offline scores for a held-out fixture: macro F1, recall, confusion, ad false-kill rate, parsing pass rate. |
| `fixtures/held_out.json` | Synthetic cases used to check those scores. They are not business-accuracy evidence. |
