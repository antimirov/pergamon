"""Dynamic runtime loader for Pergamon language packs."""

from __future__ import annotations

import importlib
from typing import Dict, List

from pergamon.languages.base import LanguagePack

_ALIASES: Dict[str, str] = {
    "en": "en",
    "eng": "en",
    "english": "en",
    "uk": "uk",
    "ukr": "uk",
    "ukrainian": "uk",
    "fr": "fr",
    "fra": "fr",
    "fre": "fr",
    "french": "fr",
    "pl": "pl",
    "pol": "pl",
    "polish": "pl",
    "de": "de",
    "deu": "de",
    "ger": "de",
    "german": "de",
    "ru": "ru",
    "rus": "ru",
    "russian": "ru",
}

SUPPORTED_LANGUAGE_CODES: List[str] = ["en", "uk", "fr", "pl", "de", "ru"]


def list_supported_languages() -> List[str]:
    """Return canonical ISO-639-1 codes for bundled language packs."""
    return list(SUPPORTED_LANGUAGE_CODES)


def load_language_pack(lang_code: str) -> LanguagePack:
    """Dynamically import and instantiate a language pack by ISO-639-1/3 code."""
    normalized = _ALIASES.get(lang_code.strip().lower(), lang_code.strip().lower())
    module_name = f"pergamon.languages.{normalized}"
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise ValueError(
            f"Unsupported or missing language pack '{lang_code}' (tried '{module_name}')"
        ) from exc

    if not hasattr(module, "get_language_pack"):
        raise TypeError(f"Language module '{module_name}' must define get_language_pack()")

    pack = module.get_language_pack()
    if not isinstance(pack, LanguagePack):
        raise TypeError(f"get_language_pack() in '{module_name}' did not return a LanguagePack")
    return pack
