import json
from collections import defaultdict
from pathlib import Path

from app.connectors import FileSource, NormalizedMessage
from app.llm import CategoryInput, ClassificationRequest, MessageInput
from app.models.enums import CategoryCode
from app.pipeline.cleaning import clean_body, load_cleaning_rules

SYNTHETIC_DIR = Path(__file__).resolve().parents[3] / "evals" / "samples" / "synthetic"
ALL_CATEGORIES = tuple(CategoryInput(code=code, name=code.value) for code in CategoryCode)


def synthetic_threads(
    categories: tuple[CategoryInput, ...] = ALL_CATEGORIES,
) -> list[tuple[str, CategoryCode, ClassificationRequest]]:
    """Kept customer threads of the synthetic samples, cleaned, with their expected category."""
    manifest = json.loads((SYNTHETIC_DIR / "manifest.json").read_text(encoding="utf-8"))
    entries = {(e["file"], e.get("index")): e for e in manifest["messages"]}
    rules = load_cleaning_rules()
    prefix = SYNTHETIC_DIR.as_posix() + "/"
    by_thread: dict[str, list[NormalizedMessage]] = defaultdict(list)
    for item in FileSource([SYNTHETIC_DIR]).fetch():
        assert isinstance(item, NormalizedMessage)
        path, _, index = item.source_ref.removeprefix(prefix).partition("#")
        entry = entries[(path, int(index) if index else None)]
        customer_mail = entry["sender_kind"] == "customer" and entry["filter"] == "keep"
        if customer_mail and "duplicate_of" not in entry:
            by_thread[entry["thread"]].append(item)

    threads = []
    for key, messages in sorted(by_thread.items()):
        messages.sort(key=lambda m: m.internal_date)
        inputs = []
        for m in messages:
            cleaned = clean_body(m.body_text, m.body_html, rules)
            inputs.append(
                MessageInput(
                    sender_name=m.from_name,
                    sender_address=m.from_address or "unknown@unknown",
                    sent_at=m.internal_date,
                    text=cleaned.text,
                    signature=cleaned.signature,
                    attachments=m.attachment_names,
                )
            )
        req = ClassificationRequest(
            subject=messages[0].subject, messages=tuple(inputs), categories=categories
        )
        threads.append((key, CategoryCode(manifest["threads"][key]["category"]), req))
    return threads
