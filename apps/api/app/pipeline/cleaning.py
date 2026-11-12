"""Body cleaning: keep only the new text a sender wrote, for the model and the console.

HTML is converted to text with its paragraph structure. Then, in order: quoted history
is cut at the first quote header, `>` quotes are dropped, disclaimers are removed, and
the signature is split off and kept separately because it often names the customer.
Long bodies are truncated. The patterns live in `cleaning_rules.toml` so they can be
extended without code changes. Attachments are never read; only their names are kept.
"""

import re
import tomllib
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning.isolation import invalidate_confirmations, lock_confirmation_changes
from app.models import Message

DEFAULT_RULES_FILE = Path(__file__).with_name("cleaning_rules.toml")


class CleaningRulesError(ValueError):
    """The cleaning rules file is missing a key, has an unknown one, or a bad pattern."""


@dataclass(frozen=True, slots=True)
class HeaderBlock:
    start: re.Pattern[str]
    confirm: re.Pattern[str]
    within: int


@dataclass(frozen=True, slots=True)
class CleaningRules:
    max_chars: int
    truncation_marker: str
    quote_headers: tuple[re.Pattern[str], ...]
    header_blocks: tuple[HeaderBlock, ...]
    signature_delimiters: tuple[re.Pattern[str], ...]
    sign_offs: tuple[re.Pattern[str], ...]
    max_lines_after_sign_off: int
    max_signature_lines: int
    max_signature_chars: int
    disclaimer_starts: tuple[re.Pattern[str], ...]
    trailing_separators: tuple[re.Pattern[str], ...]

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "CleaningRules":
        """Build from the parsed TOML layout; any missing or unknown key is an error."""
        reader = _Reader(data)
        quote = reader.section("quote")
        signature = reader.section("signature")
        disclaimer = reader.section("disclaimer")
        separators = reader.section("separators")
        blocks: list[HeaderBlock] = []
        for block in quote.sections("header_blocks"):
            blocks.append(
                HeaderBlock(
                    start=block.pattern("start"),
                    confirm=block.pattern("confirm"),
                    within=block.positive_int("within"),
                )
            )
            block.reject_unknown()
        rules = cls(
            max_chars=reader.positive_int("max_chars"),
            truncation_marker=reader.string("truncation_marker"),
            quote_headers=quote.patterns("headers"),
            header_blocks=tuple(blocks),
            signature_delimiters=signature.patterns("delimiters"),
            sign_offs=signature.patterns("sign_offs"),
            max_lines_after_sign_off=signature.positive_int("max_lines_after_sign_off"),
            max_signature_lines=signature.positive_int("max_lines"),
            max_signature_chars=signature.positive_int("max_chars"),
            disclaimer_starts=disclaimer.patterns("starts"),
            trailing_separators=separators.patterns("trailing"),
        )
        for section in (reader, quote, signature, disclaimer, separators):
            section.reject_unknown()
        return rules


class _Reader:
    def __init__(self, data: Mapping[str, Any], path: str = "") -> None:
        self.data = data
        self.path = path
        self.used: set[str] = set()

    def _get(self, key: str) -> Any:
        if key not in self.data:
            raise CleaningRulesError(f"missing key {self.path}{key}")
        self.used.add(key)
        return self.data[key]

    def section(self, key: str) -> "_Reader":
        value = self._get(key)
        if not isinstance(value, Mapping):
            raise CleaningRulesError(f"{self.path}{key} must be a table")
        return _Reader(value, f"{self.path}{key}.")

    def sections(self, key: str) -> list["_Reader"]:
        value = self._get(key)
        if not isinstance(value, list) or not all(isinstance(v, Mapping) for v in value):
            raise CleaningRulesError(f"{self.path}{key} must be an array of tables")
        return [_Reader(v, f"{self.path}{key}[{i}].") for i, v in enumerate(value)]

    def string(self, key: str) -> str:
        value = self._get(key)
        if not isinstance(value, str):
            raise CleaningRulesError(f"{self.path}{key} must be a string")
        return value

    def positive_int(self, key: str) -> int:
        value = self._get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise CleaningRulesError(f"{self.path}{key} must be a positive integer")
        return value

    def pattern(self, key: str) -> re.Pattern[str]:
        return _compile(self.string(key), f"{self.path}{key}")

    def patterns(self, key: str) -> tuple[re.Pattern[str], ...]:
        value = self._get(key)
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise CleaningRulesError(f"{self.path}{key} must be an array of strings")
        return tuple(_compile(v, f"{self.path}{key}[{i}]") for i, v in enumerate(value))

    def reject_unknown(self) -> None:
        unknown = sorted(set(self.data) - self.used)
        if unknown:
            raise CleaningRulesError(f"unknown keys {[self.path + k for k in unknown]}")


def _compile(pattern: str, where: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        raise CleaningRulesError(f"{where}: invalid pattern ({exc})") from exc


def load_cleaning_rules(path: Path | None = None) -> CleaningRules:
    """Rules from `path`, or the bundled defaults. The default file is read once."""
    if path is None:
        return _default_rules()
    return _load(path)


@lru_cache(maxsize=1)
def _default_rules() -> CleaningRules:
    return _load(DEFAULT_RULES_FILE)


def _load(path: Path) -> CleaningRules:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise CleaningRulesError(f"{path}: {exc}") from exc
    return CleaningRules.from_mapping(data)


class _HTMLText(HTMLParser):
    """Text with paragraph breaks; `<blockquote>` content comes out as `>` lines."""

    PARAGRAPH = frozenset(
        {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table", "blockquote", "pre"}
    )
    LINE = frozenset({"br", "div", "li", "tr", "hr", "section", "article", "header", "footer"})
    SKIP = frozenset({"script", "style", "head", "title", "template"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self.current: list[str] = []
        self.skip = 0
        self.quote = 0
        self.pre = 0

    def _break(self, blank: bool) -> None:
        text = "".join(self.current).strip()
        self.current = []
        if text:
            self.lines.append("> " * self.quote + text)
        if blank and self.lines and self.lines[-1] != "":
            self.lines.append("")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.PARAGRAPH or tag in self.LINE:
            self._break(blank=tag in self.PARAGRAPH)
        if tag == "blockquote":
            self.quote += 1
        elif tag == "pre":
            self.pre += 1
        elif tag == "li":
            self.current.append("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if tag in self.PARAGRAPH or tag in self.LINE:
            self._break(blank=tag in self.PARAGRAPH)
        if tag == "blockquote":
            self.quote = max(0, self.quote - 1)
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)

    def handle_data(self, data: str) -> None:
        if self.skip:
            return
        if self.pre:
            *done, rest = data.split("\n")
            for part in done:
                self.current.append(part)
                self._break(blank=False)
            self.current.append(rest)
        else:
            self.current.append(re.sub(r"\s+", " ", data))

    def text(self) -> str:
        self._break(blank=False)
        return "\n".join(self.lines).strip()


def html_to_text(html: str) -> str:
    parser = _HTMLText()
    parser.feed(html)
    parser.close()
    return parser.text()


@dataclass(frozen=True, slots=True)
class CleanedBody:
    text: str
    signature: str | None
    # What was removed, e.g. `quoted_history`, `signature`; for tests and reports.
    removed: tuple[str, ...] = ()

    @property
    def truncated(self) -> bool:
        return "truncated" in self.removed


_MBOX_FROM = re.compile(r"^>(>*From )")
_BLANK_RUNS = re.compile(r"\n{3,}")


def _matches(patterns: Iterable[re.Pattern[str]], line: str) -> bool:
    return any(p.search(line) for p in patterns)


def _quote_start(lines: list[str], rules: CleaningRules) -> int | None:
    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            continue
        if _matches(rules.quote_headers, line):
            return i
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        # Join only for a wrapped header, not when the next line is a header on its own.
        if (
            nxt
            and not _matches(rules.quote_headers, nxt)
            and _matches(rules.quote_headers, f"{line} {nxt}")
        ):
            return i
        for block in rules.header_blocks:
            if block.start.search(line) and any(
                block.confirm.search(nxt.strip()) for nxt in lines[i + 1 : i + 1 + block.within]
            ):
                return i
    return None


def _drop_disclaimers(lines: list[str], rules: CleaningRules) -> tuple[list[str], bool]:
    kept: list[str] = []
    dropping = False
    found = False
    for raw in lines:
        line = raw.strip()
        if not line:
            dropping = False
        elif not dropping and _matches(rules.disclaimer_starts, line):
            dropping = found = True
        if not dropping:
            kept.append(raw)
    return kept, found


def _signature_start(lines: list[str], rules: CleaningRules) -> int | None:
    """The last sign-off before the delimiter, else the delimiter; text must precede it.

    Sign-offs on the lines right above it, like 此致 above 敬礼, belong to the signature.
    """
    filled = [bool(line.strip()) for line in lines]
    delimiter = next(
        (
            i
            for i, raw in enumerate(lines)
            if any(filled[:i]) and _matches(rules.signature_delimiters, raw.strip())
        ),
        None,
    )
    end = len(lines) if delimiter is None else delimiter
    for i in range(end - 1, -1, -1):
        if not filled[i] or not _matches(rules.sign_offs, lines[i].strip()):
            continue
        if any(filled[:i]) and sum(filled[i + 1 : end]) <= rules.max_lines_after_sign_off:
            while (
                i > 0 and any(filled[: i - 1]) and _matches(rules.sign_offs, lines[i - 1].strip())
            ):
                i -= 1
            return i
    return delimiter


def _signature_block(lines: list[str], rules: CleaningRules) -> str | None:
    kept: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line or _matches(rules.signature_delimiters, line):
            continue
        if _matches(rules.sign_offs, line) and not kept:
            continue
        kept.append(line)
        if len(kept) == rules.max_signature_lines:
            break
    block = "\n".join(kept)[: rules.max_signature_chars].strip()
    return block or None


def _tidy(lines: list[str], rules: CleaningRules) -> str:
    while lines and (
        not lines[-1].strip() or _matches(rules.trailing_separators, lines[-1].strip())
    ):
        lines.pop()
    text = "\n".join(line.rstrip() for line in lines)
    return _BLANK_RUNS.sub("\n\n", text).strip()


def clean_body(text: str | None, html: str | None, rules: CleaningRules) -> CleanedBody:
    """Clean the plain-text body, or the HTML body converted to text when there is none."""
    source = text if text and text.strip() else (html_to_text(html) if html else "")
    source = source.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = source.split("\n")
    removed: list[str] = []

    start = _quote_start(lines, rules)
    if start is not None:
        new_text = lines[:start]
        if any(line.strip() for line in new_text):
            lines = new_text
            removed.append("quoted_history")
        else:
            # A bare forward: the quoted mail is the request, so keep it.
            removed.append("kept_forwarded")

    unquoted: list[str] = []
    for line in lines:
        line = _MBOX_FROM.sub(r"\1", line)
        if line.lstrip().startswith(">"):
            continue
        unquoted.append(line)
    if len(unquoted) != len(lines):
        removed.append("quoted_lines")
    lines = unquoted

    lines, had_disclaimer = _drop_disclaimers(lines, rules)
    if had_disclaimer:
        removed.append("disclaimer")

    signature = None
    sig_start = _signature_start(lines, rules)
    if sig_start is not None:
        signature = _signature_block(lines[sig_start:], rules)
        lines = lines[:sig_start]
        removed.append("signature")

    cleaned = _tidy(lines, rules)
    if len(cleaned) > rules.max_chars:
        cleaned = cleaned[: rules.max_chars].rstrip() + "\n" + rules.truncation_marker
        removed.append("truncated")
    return CleanedBody(cleaned, signature, tuple(removed))


@dataclass(slots=True)
class CleaningReport:
    cleaned: int = 0
    # How often each part was removed, e.g. `quoted_history`.
    removed: Counter[str] = field(default_factory=Counter)
    # Messages with no text left at all.
    empty: int = 0


def clean_messages(
    session: Session, message_ids: Iterable[int], *, rules: CleaningRules, force: bool = False
) -> CleaningReport:
    """Clean the given kept messages. Already cleaned ones are skipped unless `force`.

    Excluded mail is not cleaned: it never reaches the model. The caller owns the
    transaction.
    """
    report = CleaningReport()
    ids = list(dict.fromkeys(message_ids))
    if not ids:
        return report
    lock_confirmation_changes(session)
    changed_threads: set[int] = set()
    query = select(Message).where(Message.id.in_(ids), ~Message.exclusion.has())
    if not force:
        query = query.where(Message.cleaned_body.is_(None))
    for message in session.scalars(
        query.order_by(Message.id).with_for_update().execution_options(populate_existing=True)
    ):
        if "cleaned_body" in message.locked_fields:
            continue
        result = clean_body(message.body_text, message.body_html, rules)
        if result.text != message.cleaned_body and message.thread_id is not None:
            changed_threads.add(message.thread_id)
        message.cleaned_body = result.text
        message.signature = result.signature
        report.cleaned += 1
        report.removed.update(result.removed)
        if not result.text:
            report.empty += 1
    session.flush()
    invalidate_confirmations(session, changed_threads, reason="input_changed")
    return report
