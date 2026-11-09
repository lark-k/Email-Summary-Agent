# Evals

| Path | Purpose |
| --- | --- |
| `samples/synthetic/` | Synthetic emails with an expected-results manifest. Used only for pipeline smoke tests, parsing regression, and deterministic rule tests, never as evidence of business accuracy. |
| `parsing/` | Parsing regression cases: raw email plus the expected cleaned result. |
| `run_eval` | Offline evaluation against frozen held-out cases. |

These directories are filled in by later steps.
