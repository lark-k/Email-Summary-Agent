"""`FileSource`: import local `.eml` files, `.mbox` files and directories of them."""

import mailbox
from collections.abc import Iterable, Iterator
from pathlib import Path

from app.connectors.base import FetchErrorCode, FetchFailure, MailSource, NormalizedMessage
from app.connectors.mime import parse_message
from app.models.enums import MessageSource

EML_SUFFIX = ".eml"
MBOX_SUFFIX = ".mbox"
SUPPORTED_SUFFIXES = (EML_SUFFIX, MBOX_SUFFIX)

Fetched = NormalizedMessage | FetchFailure


class FileSource(MailSource):
    """Yields every message under the given paths; directories are searched recursively.

    Messages inside an mbox get the reference `path#index`, counting from 0.
    """

    kind = MessageSource.FILE

    def __init__(self, paths: Iterable[str | Path]) -> None:
        self.paths = [Path(p) for p in paths]

    def fetch(self) -> Iterator[Fetched]:
        for path in self.paths:
            if path.is_dir():
                files = (
                    p
                    for p in path.rglob("*")
                    if p.is_file() and p.suffix.lower() in SUPPORTED_SUFFIXES
                )
                for file in sorted(files, key=lambda p: p.relative_to(path).as_posix()):
                    yield from self._fetch_file(file)
            elif path.is_file():
                if path.suffix.lower() in SUPPORTED_SUFFIXES:
                    yield from self._fetch_file(path)
                else:
                    yield _failure(path.as_posix(), FetchErrorCode.UNSUPPORTED_FILE, path.suffix)
            else:
                yield _failure(path.as_posix(), FetchErrorCode.READ_FAILED, "path not found")

    def _fetch_file(self, path: Path) -> Iterator[Fetched]:
        if path.suffix.lower() == MBOX_SUFFIX:
            yield from self._fetch_mbox(path)
            return
        ref = path.as_posix()
        try:
            data = path.read_bytes()
        except OSError as exc:
            yield _failure(ref, FetchErrorCode.READ_FAILED, _describe(exc))
            return
        yield _parse(data, ref)

    def _fetch_mbox(self, path: Path) -> Iterator[Fetched]:
        ref = path.as_posix()
        try:
            box = mailbox.mbox(path, create=False)
        except (OSError, mailbox.Error) as exc:
            yield _failure(ref, FetchErrorCode.READ_FAILED, _describe(exc))
            return
        try:
            for index, key in enumerate(box.iterkeys()):
                item_ref = f"{ref}#{index}"
                try:
                    data = box.get_bytes(key)
                except (OSError, mailbox.Error) as exc:
                    yield _failure(item_ref, FetchErrorCode.READ_FAILED, _describe(exc))
                    continue
                yield _parse(data, item_ref)
        except (OSError, mailbox.Error) as exc:
            yield _failure(ref, FetchErrorCode.READ_FAILED, _describe(exc))
        finally:
            box.close()


def _parse(data: bytes, ref: str) -> Fetched:
    try:
        return parse_message(data, source_ref=ref)
    # Besides MessageParseError and ValidationError, one malformed message can trip
    # unexpected errors deep in the email package; it must not abort the import.
    except Exception as exc:
        return _failure(ref, FetchErrorCode.PARSE_FAILED, _describe(exc))


def _failure(ref: str, code: FetchErrorCode, detail: str) -> FetchFailure:
    return FetchFailure(source_ref=ref, code=code, detail=detail)


def _describe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"
