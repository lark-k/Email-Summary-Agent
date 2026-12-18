"""E5 views for the selected action and dialogue models."""

from ..common.encoding import LocalE5


def views(row):
    title, first = row["subject"], row["opening"]
    replies = "\n".join(row["replies"])
    return [(title, first), (title, replies[-1200:] + "\n" + first[:1400]), ("", replies[-1850:])]


def embeddings(rows, checkpoint):
    return encode(rows, LocalE5(checkpoint))


def encode(rows, encoder):
    return {
        name: encoder.embed(list(pairs))
        for name, pairs in zip(
            ("body", "thread", "replies"),
            zip(*(views(row) for row in rows), strict=True),
            strict=True,
        )
    }
