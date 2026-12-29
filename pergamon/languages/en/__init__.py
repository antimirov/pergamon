"""English ('en' / 'eng') language pack for multi-language parallel session support."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Optional

from pergamon.languages.base import LanguageMetadata, LanguagePack


class EnglishLanguagePack(LanguagePack):
    """Encapsulates English dialogue, heading, and prosody conventions."""

    metadata = LanguageMetadata(
        iso639_1="en",
        iso639_3="eng",
        name="English",
        native_name="English",
        script="latin",
        max_chunk_chars=380,
    )

    chapter_keywords = ["chapter", "part", "prologue", "epilogue", "book", "section"]
    non_numbered_chapter_prefixes = [
        "introduction", "intro", "prologue", "epilogue", "conclusion", "afterword", "glossary", "appendix", "notes"
    ]
    scene_break_prefixes = ["***", "* * *", "---", "[Document:", "[Log:", "[Record:"]
    narrator_aliases = {"NARRATOR", "AUTHOR", "STORYTELLER"}
    dual_conjunctions = (" AND ",)
    unknown_speaker_tags = {"UNKNOWN", "UNKNOWN SPEAKER"}

    abbreviations = {
        "Mr.": "Mister",
        "Mrs.": "Mistress",
        "Dr.": "Doctor",
        "Col.": "Colonel",
        "Lt.": "Lieutenant",
        "Sgt.": "Sergeant",
    }

    _DIALOGUE_QUOTE_RE = re.compile(r'^\s*["“‘]')

    def format_spoken_chapter_heading(self, chapter_number: int, title: str = "") -> str:
        clean_title = title.strip().rstrip(".")
        if clean_title and self.is_non_numbered_chapter_title(clean_title):
            return f"{clean_title}."
        base = "Prologue" if chapter_number == 0 else f"Chapter {chapter_number}"
        if clean_title and clean_title.lower() != base.lower():
            return f"{base}. {clean_title}."
        return f"{base}."

    def normalize_prosody_punctuation(
        self,
        text: str,
        lexicon_path: Optional[Path] = None,
        stress_mode: str = "homographs",
        stress_style: str = "acute",
    ) -> str:
        normalized = text.replace("...", "…")
        for abbr, full in self.abbreviations.items():
            normalized = re.sub(rf"(?<!\w){re.escape(abbr)}", full, normalized)
        return self.apply_lexicon(normalized, lexicon_path=lexicon_path)

    def is_dialogue_paragraph(self, paragraph: str) -> bool:
        return bool(self._DIALOGUE_QUOTE_RE.match(paragraph))

    def has_third_person_self_mention(self, text: str, speaker_name: str) -> bool:
        clean_name = speaker_name.strip()
        if not clean_name or clean_name.upper() in self.narrator_aliases:
            return False
        if re.search(r"\b(my name is|this is|speaking|i am)\b", text, flags=re.IGNORECASE):
            return False
        if re.search(r"\b(i|me|my|mine|we|us|our|you|your)\b", text, flags=re.IGNORECASE):
            return False
        pattern = rf"\b{re.escape(clean_name)}\b"
        return bool(re.search(pattern, text, flags=re.IGNORECASE))

    def strip_honorifics_for_entity_match(self, name: str) -> str:
        low = name.strip().lower()
        low = re.sub(
            r"\b(colonel|col\.?|major|captain|capt\.?|lieutenant|lt\.?|sergeant|sgt\.?|"
            r"general|admiral|commander|doctor|dr\.?|professor|mr\.?|mrs\.?|ms\.?|officer)\b",
            " ",
            low,
        )
        return re.sub(r"[^a-z0-9]+", " ", low).strip()


def get_language_pack() -> LanguagePack:
    return EnglishLanguagePack()

