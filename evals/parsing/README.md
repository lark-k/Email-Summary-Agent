# Parsing regression cases

Each case under `cases/` is a raw email and the result that parsing and cleaning must give:

- `<name>.eml`: the email exactly as received. `.gitattributes` keeps it byte for byte.
- `<name>.expected.json`: the expected result, matched exactly.

```json
{
  "note": "what the case covers",
  "text": "cleaned body without quotes, signature and disclaimers",
  "signature": "signature block, or null",
  "attachments": ["attachment file names"]
}
```

All four keys are required and unknown keys are rejected. The cases run in CI as part of
`pytest` (`tests/test_parsing_cases.py`) and in their own step, so a change to the cleaning
code or `cleaning_rules.toml` that fixes one format cannot quietly break another.

The first cases are synthetic and marked `X-Synthetic-Sample: true`. Later cases come from
annotations of real mail ("this part should go", "this part should stay").

## Running

From `apps/api` with its environment active:

```powershell
python ../../evals/parsing/run_parsing.py                  # all cases
python ../../evals/parsing/run_parsing.py gb2312_base64_zai_xiedao
python ../../evals/parsing/run_parsing.py --rules my_rules.toml
```

A failing case prints a diff of the expected and the actual value of each field.

## Adding or changing a case

1. Put the email in `cases/<name>.eml`.
2. Run with `--update` to write the current output to `<name>.expected.json`; existing notes
   are kept.
3. Check every field by hand, fix the output in the JSON where the cleaning is wrong (the
   case then fails until the code or the rules are fixed), and fill in the note.
4. Review the change with `git diff`.
