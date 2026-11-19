import base64
from datetime import UTC, datetime

import pytest

from app.connectors import MessageParseError, parse_message
from app.connectors.mime import decode_bytes, decode_header_value
from app.models.enums import MessageSource

DATE = b"Date: Thu, 05 Nov 2026 10:20:00 +0800"


def eml(*headers: bytes, body: bytes = b"Hello.\r\n") -> bytes:
    return b"\r\n".join(headers) + b"\r\n\r\n" + body


def b_word(text: str, charset: str = "utf-8", codec: str | None = None) -> str:
    encoded = base64.b64encode(text.encode(codec or charset)).decode()
    return f"=?{charset}?B?{encoded}?="


def parse(data: bytes):
    return parse_message(data, source_ref="test.eml")


class TestHeaderDecoding:
    def test_plain_ascii(self) -> None:
        assert decode_header_value("Quote request") == "Quote request"

    def test_folded_value_is_unfolded(self) -> None:
        assert decode_header_value("SAML SSO fails\r\n for enterprise") == (
            "SAML SSO fails for enterprise"
        )

    def test_base64_and_quoted_printable_words(self) -> None:
        assert decode_header_value(b_word("新购报价")) == "新购报价"
        assert decode_header_value("=?utf-8?Q?Caf=C3=A9_menu?=") == "Café menu"

    def test_adjacent_words_join_without_space(self) -> None:
        raw = f"{b_word('安卓手机 App')}\r\n {b_word('登录失败')}"
        assert decode_header_value(raw) == "安卓手机 App登录失败"

    def test_gb2312_label_with_gbk_only_character(self) -> None:
        # 镕 is in GBK but not in GB2312; mislabelled mail is common.
        assert decode_header_value(b_word("朱镕基", "gb2312", "gbk")) == "朱镕基"

    def test_raw_utf8_header(self) -> None:
        raw = "限时特惠".encode().decode("ascii", "surrogateescape")
        assert decode_header_value(raw) == "限时特惠"

    def test_raw_gbk_header_without_declaration(self) -> None:
        raw = "自动回复：休假".encode("gbk").decode("ascii", "surrogateescape")
        assert decode_header_value(raw) == "自动回复：休假"

    def test_raw_text_mixed_with_encoded_word(self) -> None:
        assert decode_header_value(f"回复： {b_word('报价')}") == "回复： 报价"

    def test_unknown_charset_falls_back(self) -> None:
        assert decode_header_value(b_word("报价", "x-unknown", "utf-8")) == "报价"

    def test_broken_base64_keeps_the_raw_text(self) -> None:
        assert decode_header_value("=?utf-8?B?***?=") == "=?utf-8?B?***?="


class TestBodyDecoding:
    def test_declared_charset(self) -> None:
        assert decode_bytes("Grüße".encode("latin-1"), "iso-8859-1") == "Grüße"

    def test_gb2312_label_with_gbk_only_character(self) -> None:
        assert decode_bytes("朱镕基".encode("gbk"), "gb2312") == "朱镕基"

    def test_missing_charset_tries_utf8_then_gb18030(self) -> None:
        assert decode_bytes("你好".encode()) == "你好"
        assert decode_bytes("你好".encode("gbk")) == "你好"

    def test_wrong_declared_charset_falls_back(self) -> None:
        assert decode_bytes("你好".encode(), "us-ascii") == "你好"

    def test_undecodable_bytes_are_replaced(self) -> None:
        assert "\ufffd" in decode_bytes(b"ok \xff\xfe", "utf-8")


class TestParseMessage:
    def test_plain_message(self) -> None:
        msg = parse(
            eml(
                b'From: "Lucas Moreau" <Lucas.Moreau@Stark.Example>',
                b'To: "Alice Zhang" <alice.zhang@example.com>, sales@example.com',
                b"Cc: support@example.com",
                b"Subject: Product demo",
                DATE,
                b"Message-ID: <demo1@stark.example>",
                b"In-Reply-To: <p1@stark.example>",
                b"References: <p0@stark.example>\r\n <p1@stark.example>",
                b"List-Id: Sales <sales.example.com>",
                b"Received: from mx.example.com by mx2; Thu, 05 Nov 2026 02:20:05 +0000",
                b"X-Synthetic-Sample: true",
                b"Content-Type: text/plain; charset=utf-8",
                body=b"Line one\r\nLine two\r\n",
            )
        )
        assert msg.source == MessageSource.FILE
        assert msg.source_ref == "test.eml"
        assert msg.rfc_message_id == "<demo1@stark.example>"
        assert msg.in_reply_to == "<p1@stark.example>"
        assert msg.reference_ids == ("<p0@stark.example>", "<p1@stark.example>")
        assert msg.subject == "Product demo"
        assert msg.from_address == "lucas.moreau@stark.example"
        assert msg.from_name == "Lucas Moreau"
        assert msg.to_addresses == ("alice.zhang@example.com", "sales@example.com")
        assert msg.cc_addresses == ("support@example.com",)
        assert msg.sent_at == datetime(2026, 11, 5, 2, 20, tzinfo=UTC)
        assert msg.internal_date == msg.sent_at
        assert msg.body_text == "Line one\nLine two\n"
        assert msg.body_html is None
        assert msg.attachment_names == ()
        assert msg.gmail is None

    def test_only_rule_headers_are_kept(self) -> None:
        msg = parse(
            eml(
                b"From: a@x.example",
                DATE,
                b"List-Id: <sales.example.com>",
                b"Precedence: bulk",
                b"List-Unsubscribe: <mailto:u@x.example>",
                b"Auto-Submitted: auto-replied",
                b"X-Email-Digest-Agent: digest",
                b"Received: from a by b; Thu, 05 Nov 2026 02:20:05 +0000",
                b"X-Synthetic-Sample: true",
            )
        )
        assert msg.headers == {
            "list-id": ("<sales.example.com>",),
            "list-unsubscribe": ("<mailto:u@x.example>",),
            "precedence": ("bulk",),
            "auto-submitted": ("auto-replied",),
            "x-email-digest-agent": ("digest",),
        }

    def test_encoded_sender_name_and_comma_in_display_name(self) -> None:
        msg = parse(
            eml(
                f"From: {b_word('李明')} <li.ming@hengda.example>".encode(),
                b'To: "Zhang, San" <zhang.san@example.com>, undisclosed-recipients:;',
                DATE,
            )
        )
        assert msg.from_name == "李明"
        assert msg.from_address == "li.ming@hengda.example"
        assert msg.to_addresses == ("zhang.san@example.com",)

    def test_sender_without_name(self) -> None:
        msg = parse(eml(b"From: liu.fang@lianhua.example", DATE))
        assert msg.from_address == "liu.fang@lianhua.example"
        assert msg.from_name is None

    def test_missing_optional_headers(self) -> None:
        msg = parse(eml(DATE))
        assert msg.subject is None
        assert msg.from_address is None
        assert msg.rfc_message_id is None
        assert msg.reference_ids == ()

    def test_base64_gb2312_body(self) -> None:
        body = base64.b64encode("朱镕基先生您好".encode("gbk")) + b"\r\n"
        msg = parse(
            eml(
                DATE,
                b"Content-Type: text/plain; charset=gb2312",
                b"Content-Transfer-Encoding: base64",
                body=body,
            )
        )
        assert msg.body_text == "朱镕基先生您好"

    def test_quoted_printable_body(self) -> None:
        msg = parse(
            eml(
                DATE,
                b"Content-Type: text/plain; charset=utf-8",
                b"Content-Transfer-Encoding: quoted-printable",
                body=b"=E8=80=81=E5=B8=88=E6=82=A8=E5=A5=BD=EF=BC=9A soft=\r\nbreak\r\n",
            )
        )
        assert msg.body_text == "老师您好： softbreak\n"

    def test_broken_base64_body_does_not_fail(self) -> None:
        msg = parse(
            eml(
                DATE,
                b"Content-Type: text/plain; charset=utf-8",
                b"Content-Transfer-Encoding: base64",
                body=b"SGVsbG8*** not base64 !!\r\n",
            )
        )
        assert msg.body_text is not None

    def test_multipart_alternative(self) -> None:
        body = (
            b"--b\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nPlain\r\n"
            b"--b\r\nContent-Type: text/html; charset=utf-8\r\n\r\n<p>Html</p>\r\n"
            b"--b--\r\n"
        )
        msg = parse(eml(DATE, b'Content-Type: multipart/alternative; boundary="b"', body=body))
        assert msg.body_text == "Plain"
        assert msg.body_html == "<p>Html</p>"

    def test_html_only(self) -> None:
        msg = parse(eml(DATE, b"Content-Type: text/html; charset=utf-8", body=b"<p>Hi</p>\r\n"))
        assert msg.body_text is None
        assert msg.body_html == "<p>Hi</p>\n"

    def test_attachment_names(self) -> None:
        body = (
            b"--m\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nSee attached.\r\n"
            b"--m\r\nContent-Type: application/pdf\r\n"
            b"Content-Disposition: attachment; filename*=utf-8''%E6%8A%A5%E4%BB%B7.pdf\r\n"
            b"Content-Transfer-Encoding: base64\r\n\r\nJVBERg==\r\n"
            b"--m\r\nContent-Type: image/png\r\n"
            b'Content-Disposition: attachment; filename="'
            + b_word("截图.png").encode()
            + b'"\r\nContent-Transfer-Encoding: base64\r\n\r\niVBORw==\r\n'
            b"--m\r\nContent-Type: image/png\r\nContent-ID: <logo>\r\n"
            b'Content-Disposition: inline; filename="logo.png"\r\n'
            b"Content-Transfer-Encoding: base64\r\n\r\niVBORw==\r\n"
            b"--m--\r\n"
        )
        data = eml(DATE, b'Content-Type: multipart/mixed; boundary="m"', body=body)
        msg = parse(data)
        assert msg.body_text == "See attached."
        assert msg.raw_source == data
        assert msg.attachment_names == ("报价.pdf", "截图.png", "logo.png")
        assert [item.content for item in msg.attachments] == [
            base64.b64decode(b"JVBERg=="),
            base64.b64decode(b"iVBORw=="),
            base64.b64decode(b"iVBORw=="),
        ]
        assert msg.attachments[0].content_type == "application/pdf"

    def test_forwarded_message_is_not_the_body(self) -> None:
        body = (
            b"--m\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nFYI\r\n"
            b"--m\r\nContent-Type: message/rfc822\r\n\r\n"
            b"Subject: inner\r\nContent-Type: text/plain\r\n\r\nInner body\r\n"
            b"--m--\r\n"
        )
        msg = parse(eml(DATE, b'Content-Type: multipart/mixed; boundary="m"', body=body))
        assert msg.body_text == "FYI"

    def test_delivery_report(self) -> None:
        body = (
            b"--r\r\nContent-Type: text/plain\r\n\r\nUser unknown.\r\n"
            b"--r\r\nContent-Type: message/delivery-status\r\n\r\nAction: failed\r\n"
            b"--r--\r\n"
        )
        msg = parse(
            eml(
                b"From: MAILER-DAEMON@mx.globex.example",
                DATE,
                b"Content-Type: multipart/report; report-type=delivery-status; boundary=r",
                body=body,
            )
        )
        assert msg.body_text == "User unknown."
        assert msg.headers["content-type"][0].startswith("multipart/report")
        assert msg.attachment_names == ()


class TestDates:
    def test_unknown_offset_means_utc(self) -> None:
        msg = parse(eml(b"Date: Thu, 05 Nov 2026 10:20:00 -0000"))
        assert msg.internal_date == datetime(2026, 11, 5, 10, 20, tzinfo=UTC)

    def test_missing_date_uses_topmost_received(self) -> None:
        msg = parse(
            eml(
                b"Received: from b by c;\r\n Thu, 05 Nov 2026 10:00:00 +0800",
                b"Received: from a by b; Thu, 05 Nov 2026 09:59:00 +0800",
            )
        )
        assert msg.sent_at is None
        assert msg.internal_date == datetime(2026, 11, 5, 2, 0, tzinfo=UTC)

    def test_unparseable_date_uses_received(self) -> None:
        msg = parse(
            eml(
                b"Date: sometime last week",
                b"Received: from a by b; Thu, 05 Nov 2026 10:00:00 +0800",
            )
        )
        assert msg.sent_at is None
        assert msg.internal_date == datetime(2026, 11, 5, 2, 0, tzinfo=UTC)

    def test_no_usable_date_fails(self) -> None:
        with pytest.raises(MessageParseError, match="no usable Date"):
            parse(eml(b"Subject: hi", b"Date: not a date"))

    @pytest.mark.parametrize("data", [b"", b"\r\n\r\n  "])
    def test_empty_message_fails(self, data: bytes) -> None:
        with pytest.raises(MessageParseError, match="empty"):
            parse(data)
