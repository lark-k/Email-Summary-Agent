import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.connectors import FetchErrorCode, FetchFailure, FileSource, NormalizedMessage

SYNTHETIC_DIR = Path(__file__).resolve().parents[3] / "evals" / "samples" / "synthetic"


def eml(subject: str, *, date: str = "Thu, 05 Nov 2026 10:20:00 +0800") -> bytes:
    return (
        f"From: a@x.example\r\nSubject: {subject}\r\nDate: {date}\r\n"
        f"Message-ID: <{subject}@x.example>\r\n\r\nBody of {subject}\r\n"
    ).encode()


def mbox(*messages: bytes) -> bytes:
    return b"".join(
        b"From a@x.example Thu Nov 05 02:20:00 2026\n" + m.replace(b"\r\n", b"\n") + b"\n"
        for m in messages
    )


def fetch(*paths: Path) -> list[NormalizedMessage | FetchFailure]:
    return list(FileSource(paths).fetch())


def refs(items: list[NormalizedMessage | FetchFailure], root: Path) -> list[str]:
    return [i.source_ref.removeprefix(root.as_posix() + "/") for i in items]


class TestPaths:
    def test_single_eml(self, tmp_path: Path) -> None:
        path = tmp_path / "one.eml"
        path.write_bytes(eml("one"))

        [msg] = fetch(path)

        assert isinstance(msg, NormalizedMessage)
        assert msg.source_ref == path.as_posix()
        assert msg.subject == "one"

    def test_mbox_messages_are_referenced_by_index(self, tmp_path: Path) -> None:
        path = tmp_path / "box.mbox"
        path.write_bytes(mbox(eml("first"), eml("second")))

        items = fetch(path)

        assert refs(items, tmp_path) == ["box.mbox#0", "box.mbox#1"]
        assert [i.subject for i in items if isinstance(i, NormalizedMessage)] == [
            "first",
            "second",
        ]

    def test_empty_mbox_yields_nothing(self, tmp_path: Path) -> None:
        path = tmp_path / "empty.mbox"
        path.write_bytes(b"")
        assert fetch(path) == []

    def test_directory_is_searched_recursively_in_stable_order(self, tmp_path: Path) -> None:
        (tmp_path / "b").mkdir()
        (tmp_path / "a" / "deep").mkdir(parents=True)
        (tmp_path / "b" / "2.eml").write_bytes(eml("b2"))
        (tmp_path / "a" / "deep" / "1.EML").write_bytes(eml("a1"))
        (tmp_path / "a" / "box.mbox").write_bytes(mbox(eml("m0")))
        (tmp_path / "README.md").write_text("not mail")
        (tmp_path / "manifest.json").write_text("{}")

        items = fetch(tmp_path)

        assert refs(items, tmp_path) == ["a/box.mbox#0", "a/deep/1.EML", "b/2.eml"]
        assert all(isinstance(i, NormalizedMessage) for i in items)

    def test_paths_are_fetched_in_the_given_order(self, tmp_path: Path) -> None:
        first, second = tmp_path / "z.eml", tmp_path / "a.eml"
        first.write_bytes(eml("z"))
        second.write_bytes(eml("a"))
        assert refs(fetch(first, second), tmp_path) == ["z.eml", "a.eml"]

    def test_accepts_string_paths(self, tmp_path: Path) -> None:
        (tmp_path / "one.eml").write_bytes(eml("one"))
        assert len(list(FileSource([str(tmp_path)]).fetch())) == 1


class TestFailures:
    def test_missing_path(self, tmp_path: Path) -> None:
        [failure] = fetch(tmp_path / "missing.eml")
        assert isinstance(failure, FetchFailure)
        assert failure.code == FetchErrorCode.READ_FAILED

    def test_unsupported_file_given_explicitly(self, tmp_path: Path) -> None:
        path = tmp_path / "notes.txt"
        path.write_text("hello")
        [failure] = fetch(path)
        assert isinstance(failure, FetchFailure)
        assert failure.code == FetchErrorCode.UNSUPPORTED_FILE

    def test_broken_file_does_not_stop_the_batch(self, tmp_path: Path) -> None:
        (tmp_path / "1.eml").write_bytes(eml("one"))
        (tmp_path / "2.eml").write_bytes(b"")
        (tmp_path / "3.eml").write_bytes(b"Subject: no date at all\r\n\r\nBody\r\n")
        (tmp_path / "4.eml").write_bytes(eml("four"))

        items = fetch(tmp_path)

        assert [type(i).__name__ for i in items] == [
            "NormalizedMessage",
            "FetchFailure",
            "FetchFailure",
            "NormalizedMessage",
        ]
        failures = [i for i in items if isinstance(i, FetchFailure)]
        assert refs(failures, tmp_path) == ["2.eml", "3.eml"]
        assert {f.code for f in failures} == {FetchErrorCode.PARSE_FAILED}
        assert "empty message" in failures[0].detail
        assert "no usable Date" in failures[1].detail

    def test_broken_message_inside_mbox(self, tmp_path: Path) -> None:
        path = tmp_path / "box.mbox"
        path.write_bytes(mbox(eml("ok"), b"Subject: no date\r\n\r\nBody\r\n", eml("also ok")))

        items = fetch(path)

        assert refs(items, tmp_path) == ["box.mbox#0", "box.mbox#1", "box.mbox#2"]
        assert isinstance(items[1], FetchFailure)
        assert isinstance(items[2], NormalizedMessage)

    def test_unreadable_file(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        good, bad = tmp_path / "a.eml", tmp_path / "b.eml"
        good.write_bytes(eml("a"))
        bad.write_bytes(eml("b"))
        original = Path.read_bytes

        def read_bytes(self: Path) -> bytes:
            if self.name == "b.eml":
                raise PermissionError("denied")
            return original(self)

        monkeypatch.setattr(Path, "read_bytes", read_bytes)

        items = fetch(tmp_path)

        assert isinstance(items[0], NormalizedMessage)
        assert isinstance(items[1], FetchFailure)
        assert items[1].code == FetchErrorCode.READ_FAILED
        assert "PermissionError" in items[1].detail

    def test_unexpected_parser_error(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def explode(data: bytes, *, source_ref: str) -> NormalizedMessage:
            raise RuntimeError("boom")

        monkeypatch.setattr("app.connectors.file_source.parse_message", explode)
        (tmp_path / "a.eml").write_bytes(eml("a"))

        [failure] = fetch(tmp_path)

        assert isinstance(failure, FetchFailure)
        assert failure.code == FetchErrorCode.PARSE_FAILED
        assert failure.detail == "RuntimeError: boom"


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    return json.loads((SYNTHETIC_DIR / "manifest.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def parsed() -> dict[str, NormalizedMessage | FetchFailure]:
    items = list(FileSource([SYNTHETIC_DIR]).fetch())
    return dict(zip(refs(items, SYNTHETIC_DIR), items, strict=True))


class TestSyntheticSamples:
    """Every synthetic sample parses into the fields its manifest expects."""

    @staticmethod
    def key(entry: dict[str, Any]) -> str:
        return entry["file"] + (f"#{entry['index']}" if "index" in entry else "")

    def test_every_sample_parses(
        self, manifest: dict[str, Any], parsed: dict[str, NormalizedMessage | FetchFailure]
    ) -> None:
        failures = [i for i in parsed.values() if isinstance(i, FetchFailure)]
        assert failures == []
        assert sorted(parsed) == sorted(self.key(e) for e in manifest["messages"])

    def test_fields_match_manifest(
        self, manifest: dict[str, Any], parsed: dict[str, NormalizedMessage | FetchFailure]
    ) -> None:
        tz = ZoneInfo(manifest["config"]["timezone"])
        company = set(manifest["config"]["company_domains"])
        list_ids = {f"<{g['list_id']}>" for g in manifest["config"]["groups"]}

        for entry in manifest["messages"]:
            msg = parsed[self.key(entry)]
            assert isinstance(msg, NormalizedMessage)
            label = self.key(entry)
            features = set(entry["features"])

            assert msg.rfc_message_id == entry["message_id"], label
            assert msg.subject == entry["subject"], label
            assert msg.internal_date.astimezone(tz).date().isoformat() == entry["business_date"]
            assert msg.from_address is not None, label
            domain = msg.from_address.rpartition("@")[2]
            assert (domain in company) == (entry["sender_kind"] == "internal"), label
            assert bool(msg.body_text or msg.body_html), label
            assert (msg.body_text is None) == ("html_only" in features), label
            assert bool(msg.attachment_names) == ("attachment" in features), label
            if entry["group_match"] == "list_id":
                assert set(msg.headers["list-id"]) & list_ids, label

    def test_decoded_details(self, parsed: dict[str, NormalizedMessage | FetchFailure]) -> None:
        gb2312 = parsed["customer/tech_support_reset_2.eml"]
        attachment = parsed["customer/tech_support_activation_2.eml"]
        reply = parsed["threads/invoice_extend_2c.eml"]
        named = parsed["customer/quote_new_2.eml"]
        assert isinstance(gb2312, NormalizedMessage)
        assert isinstance(attachment, NormalizedMessage)
        assert isinstance(reply, NormalizedMessage)
        assert isinstance(named, NormalizedMessage)

        assert gb2312.body_text is not None and "设备" in gb2312.body_text
        assert attachment.attachment_names == ("activation-wizard.png",)
        assert reply.reference_ids == (
            "<invx2a.20261102.1400@tailspin.example>",
            "<reply-invx2b.20261103.1000@example.com>",
        )
        assert named.from_name == "李明"
        assert "\r" not in (reply.body_text or "")
