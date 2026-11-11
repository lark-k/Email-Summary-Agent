"""Digest email strings in `locales/<language>.json`, in the react-i18next format.

Keys are nested objects addressed with dots, values use `{{name}}` placeholders. A key
missing from a translation falls back to English, as in the console.
"""

import json
import re
from functools import cache
from pathlib import Path
from typing import Any

from app.models.enums import DigestLanguage

LOCALES_DIR = Path(__file__).with_name("locales")
FALLBACK = DigestLanguage.EN
PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def load_strings(language: DigestLanguage, directory: Path = LOCALES_DIR) -> dict[str, str]:
    """Flat `dotted.key -> text` map of one locale file."""
    data = json.loads((directory / f"{language.value}.json").read_text(encoding="utf-8"))
    return dict(_flatten(data))


def _flatten(node: dict[str, Any], prefix: str = "") -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for key, value in node.items():
        if isinstance(value, dict):
            pairs.extend(_flatten(value, f"{prefix}{key}."))
        elif isinstance(value, str):
            pairs.append((prefix + key, value))
        else:
            raise ValueError(f"{prefix}{key}: expected text or an object")
    return pairs


@cache
def _strings(language: DigestLanguage) -> dict[str, str]:
    return load_strings(language)


class Translator:
    def __init__(self, language: DigestLanguage) -> None:
        self.language = language

    def __call__(self, key: str, **values: object) -> str:
        text = _strings(self.language).get(key)
        if text is None:
            text = _strings(FALLBACK).get(key)
        if text is None:
            raise KeyError(f"no digest string {key!r}")

        def fill(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in values:
                raise KeyError(f"digest string {key!r} needs {name!r}")
            return str(values[name])

        return PLACEHOLDER.sub(fill, text)
