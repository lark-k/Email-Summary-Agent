import json
import tomllib
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors import FileSource, NormalizedMessage
from app.core.config import Settings
from app.models import Exclusion, Message
from app.models.enums import ExclusionKind
from app.pipeline.cleaning import (
    DEFAULT_RULES_FILE,
    CleaningRules,
    CleaningRulesError,
    clean_body,
    clean_messages,
    html_to_text,
    load_cleaning_rules,
)
from app.pipeline.ingest import ingest_messages
from tests.test_threads import at, msg

SYNTHETIC_DIR = Path(__file__).resolve().parents[3] / "evals" / "samples" / "synthetic"
RULES = load_cleaning_rules()


def lines(*parts: str) -> str:
    return "\n".join(parts)


def clean(text: str) -> tuple[str, str | None, tuple[str, ...]]:
    result = clean_body(text, None, RULES)
    return result.text, result.signature, result.removed


def default_data() -> dict[str, Any]:
    return tomllib.loads(DEFAULT_RULES_FILE.read_text(encoding="utf-8"))


class TestRules:
    def test_default_rules_load_once(self) -> None:
        assert load_cleaning_rules() is load_cleaning_rules()
        assert RULES.max_chars == 4000
        assert RULES.truncation_marker == "[truncated]"

    def test_rules_file_can_be_replaced(self, tmp_path: Path) -> None:
        data = DEFAULT_RULES_FILE.read_text(encoding="utf-8").replace(
            "max_chars = 4000", "max_chars = 50"
        )
        path = tmp_path / "rules.toml"
        path.write_text(data, encoding="utf-8")

        assert load_cleaning_rules(path).max_chars == 50

    @pytest.mark.parametrize(
        ("change", "message"),
        [
            (lambda d: d.pop("max_chars"), "missing key max_chars"),
            (lambda d: d["quote"].pop("headers"), "missing key quote.headers"),
            (lambda d: d.update(extra=1), "unknown keys ['extra']"),
            (lambda d: d["signature"].update(typo=1), "unknown keys ['signature.typo']"),
            (
                lambda d: d["quote"]["header_blocks"][0].update(x=1),
                "unknown keys ['quote.header_blocks[0].x']",
            ),
            (lambda d: d["quote"]["headers"].append("("), "quote.headers[8]: invalid pattern"),
            (lambda d: d.update(max_chars=0), "max_chars must be a positive integer"),
            (lambda d: d.update(max_chars=True), "max_chars must be a positive integer"),
            (lambda d: d["disclaimer"].update(starts="x"), "disclaimer.starts must be an array"),
            (lambda d: d.update(quote=[]), "quote must be a table"),
        ],
    )
    def test_invalid_rules_are_rejected(self, change: Any, message: str) -> None:
        data = default_data()
        change(data)
        with pytest.raises(CleaningRulesError, match=message.replace("[", r"\[")):
            CleaningRules.from_mapping(data)

    def test_unreadable_file(self, tmp_path: Path) -> None:
        with pytest.raises(CleaningRulesError):
            load_cleaning_rules(tmp_path / "missing.toml")
        broken = tmp_path / "broken.toml"
        broken.write_text("max_chars = ", encoding="utf-8")
        with pytest.raises(CleaningRulesError):
            load_cleaning_rules(broken)

    def test_settings_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLEANING_RULES_FILE", "")
        assert Settings(_env_file=None).cleaning_rules_file is None
        monkeypatch.setenv("CLEANING_RULES_FILE", "rules/cleaning.toml")
        assert Settings(_env_file=None).cleaning_rules_file == Path("rules/cleaning.toml")


class TestHtmlToText:
    def test_paragraphs_lists_and_breaks(self) -> None:
        html = (
            "<html><head><style>p { color: red; }</style><title>t</title></head><body>"
            "<p>Hello,</p><p>Our <b>server</b>\n returns <code>HTTP 500</code>.</p>"
            "<ul><li>OS: Ubuntu</li><li>DB: Postgres</li></ul>"
            "<div>Kind regards,<br>Lars<br/>Tailspin</div>"
            "<script>alert(1)</script></body></html>"
        )
        assert html_to_text(html) == lines(
            "Hello,",
            "",
            "Our server returns HTTP 500.",
            "",
            "- OS: Ubuntu",
            "- DB: Postgres",
            "",
            "Kind regards,",
            "Lars",
            "Tailspin",
        )

    def test_entities_and_nbsp(self) -> None:
        assert html_to_text("<p>A&amp;B&nbsp;&lt;x&gt; &#20320;&#22909;</p>") == "A&B <x> 你好"

    def test_blockquote_becomes_quoted_lines(self) -> None:
        html = (
            "<div>Thanks, see below.</div>"
            '<div class="gmail_quote"><div>On Mon, Nov 2 Alice wrote:</div>'
            "<blockquote><p>First</p><blockquote>Nested</blockquote></blockquote></div>"
        )
        assert html_to_text(html) == lines(
            "Thanks, see below.", "On Mon, Nov 2 Alice wrote:", "", "> First", "", "> > Nested"
        )

    def test_pre_keeps_line_breaks(self) -> None:
        assert html_to_text("<pre>a  b\nc</pre>") == lines("a  b", "c")


class TestQuotedHistory:
    @pytest.mark.parametrize(
        "header",
        [
            ["-----Original Message-----", "From: Alice"],
            ["---------- Forwarded message ---------", "From: Alice"],
            ["------------------ 原始邮件 ------------------", "发件人: Alice"],
            ["Begin forwarded message:"],
            ["On Mon, Nov 2, 2026 at 3:00 PM Alice <alice@example.com> wrote:"],
            ["On Mon, Nov 2, 2026 at 11:58 PM Accounts <", "noreply@example.com> wrote:"],
            ["Am 02.11.2026 um 15:00 schrieb Alice Zhang <alice@example.com>:"],
            ["Le lun. 2 nov. 2026 à 15:00, Alice <alice@example.com> a écrit :"],
            ["在 2026年11月2日 15:00，Alice 写道："],
            ["Alice 于 2026年11月2日 15:00 写道："],
            ["From: Alice Zhang <alice@example.com>", "Sent: Monday, November 3", "To: Emma"],
            ["发件人：Alice Zhang <alice@example.com>", "发送时间：2026年9月1日 15:20"],
            ["寄件者: Alice", "日期: 2026年9月1日"],
        ],
    )
    def test_cut_at_quote_header(self, header: list[str]) -> None:
        text, _, removed = clean(lines("请尽快回复。", "", *header, "Old quoted text"))
        assert text == "请尽快回复。"
        assert "quoted_history" in removed

    def test_from_line_without_header_block_is_kept(self) -> None:
        body = lines("Hi,", "From: our side the order is confirmed.", "", "Can you invoice us?")
        assert clean(body)[0] == body

    def test_text_mentioning_wrote_is_kept(self) -> None:
        body = lines("On Monday our CFO wrote: please hurry.", "Can you send the quote?")
        assert clean(body)[0] == body

    def test_quoted_lines_are_dropped_and_mbox_escape_restored(self) -> None:
        text, _, removed = clean(
            lines("> previous", "Answer one", ">> older", "  > indented", ">From the agenda, ok")
        )
        assert text == lines("Answer one", "From the agenda, ok")
        assert "quoted_lines" in removed

    def test_bare_forward_keeps_the_forwarded_mail(self) -> None:
        body = lines(
            "---------- Forwarded message ---------", "From: Alice", "Please quote 5 seats"
        )
        text, _, removed = clean(body)
        assert text == body
        assert "kept_forwarded" in removed


class TestSignatureAndDisclaimer:
    def test_sign_off_starts_the_signature(self) -> None:
        text, signature, removed = clean(
            lines(
                "Hello,", "", "Please quote 25 seats.", "", "Best regards,", "Mark Ellis", "Contoso"
            )
        )
        assert text == lines("Hello,", "", "Please quote 25 seats.")
        assert signature == lines("Mark Ellis", "Contoso")
        assert "signature" in removed

    @pytest.mark.parametrize(
        "sign_off",
        [
            "Kind regards",
            "Regards,",
            "Thanks!",
            "Thank you,",
            "Cheers",
            "Mit freundlichen Grüßen / Kind regards",
            "此致",
            "谢谢！",
            "顺颂商祺",
        ],
    )
    def test_sign_offs(self, sign_off: str) -> None:
        assert clean(lines("Please quote.", sign_off, "Name"))[0] == "Please quote."

    def test_last_sign_off_wins(self) -> None:
        text, signature, _ = clean(
            lines("Thanks!", "Also include onboarding.", "", "Best regards,", "Bob")
        )
        assert text == lines("Thanks!", "Also include onboarding.")
        assert signature == "Bob"

    def test_stacked_sign_offs(self) -> None:
        text, signature, _ = clean(lines("请重新开票。", "", "此致", "敬礼", "赵敏"))
        assert (text, signature) == ("请重新开票。", "赵敏")
        text, signature, _ = clean(lines("Please quote.", "Thanks,", "Best regards,", "Bob"))
        assert (text, signature) == ("Please quote.", "Bob")

    def test_sign_off_followed_by_a_long_text_is_kept(self) -> None:
        body = lines("Hi,", "Thanks,", *[f"Point {i}." for i in range(11)])
        assert clean(body) == (body, None, ())

    def test_sign_off_without_text_before_is_kept(self) -> None:
        assert clean(lines("Thanks,", "Please call me."))[0] == lines("Thanks,", "Please call me.")

    def test_delimiter_and_sign_off(self) -> None:
        text, signature, _ = clean(
            lines("Please quote.", "", "Kind regards", "", "Jonas", "-- ", "Fabrikam GmbH")
        )
        assert text == "Please quote."
        assert signature == lines("Jonas", "Fabrikam GmbH")

    def test_delimiter_alone(self) -> None:
        text, signature, _ = clean(lines("Please quote.", "--", "Jonas Weber", "Fabrikam"))
        assert (text, signature) == ("Please quote.", lines("Jonas Weber", "Fabrikam"))

    @pytest.mark.parametrize(
        "footer", ["Sent from my iPhone", "Get Outlook for Android", "发自我的华为手机"]
    )
    def test_mobile_footer(self, footer: str) -> None:
        assert clean(lines("App keeps crashing.", "", footer)) == (
            "App keeps crashing.",
            None,
            ("signature",),
        )

    def test_signature_is_capped(self) -> None:
        signature = clean(lines("Quote please.", "Regards,", *[f"line {i}" for i in range(9)]))[1]
        assert signature == lines(*[f"line {i}" for i in range(6)])
        long = clean(lines("Quote please.", "Regards,", "x" * 500))[1]
        assert long == "x" * 300

    def test_disclaimer_paragraph_is_removed(self) -> None:
        text, _, removed = clean(
            lines(
                "Please send the invoice.",
                "",
                "CONFIDENTIALITY NOTICE: This email and any attachments are confidential and",
                "intended solely for the addressee.",
                "",
                "P.S. VAT number unchanged.",
            )
        )
        assert text == lines("Please send the invoice.", "", "P.S. VAT number unchanged.")
        assert "disclaimer" in removed

    def test_disclaimer_inside_the_signature_paragraph(self) -> None:
        text, signature, _ = clean(
            lines(
                "Please quote both lines.",
                "",
                "Thanks,",
                "Emma Wilson",
                "This message may contain confidential information. Do not forward it.",
            )
        )
        assert (text, signature) == ("Please quote both lines.", "Emma Wilson")

    @pytest.mark.parametrize(
        "line",
        [
            "If you are not the intended recipient, please delete this e-mail.",
            "本邮件及其附件含有保密信息，仅供指定收件人使用。",
            "免责声明：本邮件内容不代表本公司立场。",
            "Disclaimer: views are my own.",
        ],
    )
    def test_disclaimer_starts(self, line: str) -> None:
        assert clean(lines("请开发票。", "", line))[0] == "请开发票。"

    def test_customer_mentioning_confidential_is_kept(self) -> None:
        body = "Our pricing is confidential, so please send the quote only to me."
        assert clean(body)[0] == body


class TestCleanBody:
    def test_html_is_used_without_plain_text(self) -> None:
        result = clean_body(" \n", "<p>Hello</p><p>Server down.</p><p>Regards,<br>Lars</p>", RULES)
        assert (result.text, result.signature) == (lines("Hello", "", "Server down."), "Lars")

    def test_plain_text_wins_over_html(self) -> None:
        assert clean_body("Plain", "<p>Html</p>", RULES).text == "Plain"

    def test_no_body(self) -> None:
        assert clean_body(None, None, RULES).text == ""

    def test_whitespace_is_tidied(self) -> None:
        text = clean("\r\n\r\nHello  \r\n\r\n\r\n\r\nWorld\xa0\r\n______________\r\n")[0]
        assert text == lines("Hello", "", "World")

    def test_long_body_is_truncated(self) -> None:
        rules = CleaningRules.from_mapping(default_data() | {"max_chars": 10})
        result = clean_body("0123456789abc", None, rules)
        assert result.text == lines("0123456789", "[truncated]")
        assert result.truncated
        assert not clean_body("0123456789", None, rules).truncated


class TestCleanMessages:
    def test_cleans_kept_messages(self, db_session: Session) -> None:
        body = lines("Please quote.", "", "Best regards,", "Mark", "", "On Mon Alice wrote:", "> x")
        ids = ingest_messages(
            db_session,
            [
                msg("<a@x>", at(2, 10), body_text=body),
                msg("<ad@x>", at(2, 11), body_text="Sale!"),
                msg("<empty@x>", at(2, 12), body_text=None),
            ],
            digest_sender="d@x.y",
        ).message_ids
        db_session.add(Exclusion(message_id=ids[1], kind=ExclusionKind.MARKETING, rule="x"))
        db_session.flush()

        report = clean_messages(db_session, ids, rules=RULES)

        assert (report.cleaned, report.empty) == (2, 1)
        assert report.removed == {"quoted_history": 1, "signature": 1}
        rows = {m.rfc_message_id: m for m in db_session.scalars(select(Message))}
        assert (rows["<a@x>"].cleaned_body, rows["<a@x>"].signature) == ("Please quote.", "Mark")
        assert rows["<a@x>"].body_text == body
        assert rows["<ad@x>"].cleaned_body is None
        assert rows["<empty@x>"].cleaned_body == ""

    def test_cleaned_messages_are_skipped_unless_forced(self, db_session: Session) -> None:
        ids = ingest_messages(
            db_session, [msg("<a@x>", at(2, 10), body_text="Hi")], digest_sender="d@x.y"
        ).message_ids
        clean_messages(db_session, ids, rules=RULES)
        db_session.get_one(Message, ids[0]).body_text = "Changed"

        assert clean_messages(db_session, ids, rules=RULES).cleaned == 0
        assert clean_messages(db_session, ids, rules=RULES, force=True).cleaned == 1
        assert db_session.get_one(Message, ids[0]).cleaned_body == "Changed"
        assert clean_messages(db_session, [], rules=RULES).cleaned == 0


class TestSyntheticSamples:
    QUOTE_MARKERS = ("wrote:", "写道", "Original Message", "发件人：", "\n>")

    def test_quotes_signatures_and_disclaimers_are_removed(self) -> None:
        manifest = json.loads((SYNTHETIC_DIR / "manifest.json").read_text(encoding="utf-8"))
        features = {(e["file"], e.get("index")): set(e["features"]) for e in manifest["messages"]}
        prefix = SYNTHETIC_DIR.as_posix() + "/"
        for item in FileSource([SYNTHETIC_DIR / "customer", SYNTHETIC_DIR / "threads"]).fetch():
            assert isinstance(item, NormalizedMessage)
            ref = item.source_ref.removeprefix(prefix)
            path, _, index = ref.partition("#")
            sample = features[(path, int(index) if index else None)]
            result = clean_body(item.body_text, item.body_html, RULES)

            assert result.text, ref
            if "quoted_history" in sample:
                assert "quoted_history" in result.removed, ref
                assert not any(m in "\n" + result.text for m in self.QUOTE_MARKERS), ref
            if "disclaimer" in sample:
                assert "disclaimer" in result.removed, ref
                assert "confidential" not in result.text.lower(), ref
            if "signature" in sample:
                assert result.signature, ref
