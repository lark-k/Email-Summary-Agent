# Synthetic samples

**Every email in this directory is synthetic.** The people, companies, addresses
and conversations are made up, all external domains use the reserved `.example`
TLD, and every file carries the header `X-Synthetic-Sample: true`.

Use these samples only for pipeline smoke tests, parsing regression and
deterministic rule tests (grouping, deduplication, threading, filtering). They
are not evidence of business accuracy: never use them to report accuracy, tune
category thresholds or gate a release.

## Layout

| Path | Content |
| --- | --- |
| `customer/` | Customer mail for the 12 business categories (2 to 3 each, including the Quote / Invoice New vs Extend confusion cases), plus Unclassified, an unknown group, a missing `Message-ID` and a multi-group duplicate |
| `threads/` | Multi-message threads: customer mail, internal reply and the customer writing again (`.eml`), and an out-of-order `.mbox` |
| `noise/` | Marketing (bulk headers, blocked domain, sender and keyword), bounces, auto-replies, out-of-office replies and digest loop-backs |
| `manifest.json` | Expected result per message and per thread |

`.eml` files use CRLF line endings as on the wire, and the `.mbox` uses LF like
mailbox exports. `.gitattributes` keeps both byte for byte.

## Manifest

`config` describes the environment the expectations assume: company domain
`example.com`, the `sales`, `support` and `billing` groups with their List-Ids,
the digest sender and loop header, and the allow and block lists.

Each entry in `messages` describes one email (`.mbox` entries add `index`):

| Field | Meaning |
| --- | --- |
| `message_id` | Expected `Message-ID`, or `null` when the header is missing |
| `subject` | Decoded subject |
| `sender_kind` | `customer` or `internal`, from the company domains |
| `business_date` | Local date in `Asia/Shanghai` |
| `groups`, `group_match` | Expected groups and how they matched: `list_id`, `to_cc`, or `null` for the unknown group |
| `filter`, `filter_rule` | `keep`, `marketing`, `system_notification` or `loop`, and the rule that decided it |
| `thread` | Thread key; `null` for loop-backs, which are dropped |
| `duplicate_of` | Another file with the same `Message-ID`, delivered through a different group |
| `features` | What the sample exercises, such as `quoted_history` or `missing_parent` |

Each entry in `threads` has the expected `category` (`null` when all of its mail
is excluded), `status` and `groups`.

The rule names in `filter_rule` are the expected reason codes for the filter
steps. Gmail labels such as SPAM and `CATEGORY_PROMOTIONS` cannot be expressed
in a file and are covered by unit tests instead.

## Integrity check

```powershell
python evals/samples/check_synthetic.py
```

The script uses only the standard library. It checks that every file parses
without defects and is listed in the manifest exactly once (and the other way
round), and that the manifest agrees with the headers: Message-ID, decoded
subject, business date, sender kind, groups, loop detection and filter evidence,
reply chains and thread membership, and coverage of every category, filter rule
and listed feature. CI runs it on every push.

When you add a sample, add its manifest entry in the same change and run the
script.
