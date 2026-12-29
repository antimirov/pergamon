"""German ('de' / 'deu') linguistic, prosodic, and dialogue language pack."""

from __future__ import annotations

from pathlib import Path
import re
from typing import List, Optional
import unicodedata

from pergamon.languages.base import LanguageMetadata, LanguagePack


class GermanLanguagePack(LanguagePack):
    """Encapsulates German quotation („…“, »…«), umlaut slugification, headings, and prosody rules."""

    metadata = LanguageMetadata(
        iso639_1="de",
        iso639_3="deu",
        name="German",
        native_name="Deutsch",
        script="latin",
        max_chunk_chars=360,
    )

    chapter_keywords = ["kapitel", "teil", "prolog", "epilog", "einleitung", "schluss"]
    non_numbered_chapter_prefixes = [
        "einleitung",
        "vorwort",
        "prolog",
        "epilog",
        "nachwort",
        "schlusswort",
        "glossar",
        "anhang",
        "anmerkungen",
    ]
    scene_break_prefixes = ["***", "* * *", "---", "[Dokument:", "[Akte:", "[Protokoll:"]
    narrator_aliases = {"NARRATOR", "ERZÄHLER", "ERZAEHLER", "AUTOR"}
    dual_conjunctions = (" UND ", " AND ")
    unknown_speaker_tags = {"UNKNOWN", "UNKNOWN SPEAKER", "UNBEKANNT"}

    abbreviations = {
        "z.B.": "zum Beispiel",
        "d.h.": "das heißt",
        "u.a.": "unter anderem",
        "bzw.": "beziehungsweise",
        "usw.": "und so weiter",
        "ca.": "circa",
        "Hr.": "Herr",
        "Fr.": "Frau",
        "Dr.": "Doktor",
        "Prof.": "Professor",
        "Nr.": "Nummer",
        "Str.": "Straße",
    }

    special_symbols = {
        "&": "und",
        "%": "Prozent",
        "°": "Grad",
        "€": "Euro",
        "§": "Paragraph",
    }

    _DIALOGUE_QUOTE_RE = re.compile(r'^\s*[„»"“]')

    def format_spoken_chapter_heading(self, chapter_number: int, title: str = "") -> str:
        clean_title = title.strip().rstrip(".")
        if clean_title and self.is_non_numbered_chapter_title(clean_title):
            return f"{clean_title}."
        base = "Prolog" if chapter_number == 0 else f"Kapitel {chapter_number}"
        if clean_title and clean_title.lower().startswith("kapitel"):
            return f"{clean_title}."
        if clean_title and clean_title.lower() != base.lower():
            return f"{base}. {clean_title}."
        return f"{base}."

    def slugify_title(self, title: str, chapter_number: int = 0) -> str:
        clean = (
            title.strip()
            .lower()
            .replace("ä", "ae")
            .replace("ö", "oe")
            .replace("ü", "ue")
            .replace("ß", "ss")
        )
        if not clean:
            return f"chapter_{chapter_number:02d}"
        decomposed = unicodedata.normalize("NFKD", clean)
        ascii_only = decomposed.encode("ascii", "ignore").decode("ascii")
        ascii_only = re.sub(r"[^a-z0-9\s_-]", "", ascii_only)
        slug = re.sub(r"[\s-]+", "_", ascii_only).strip("_")
        return slug[:48] if slug else f"chapter_{chapter_number:02d}"

    def normalize_prosody_punctuation(
        self,
        text: str,
        lexicon_path: Optional[Path] = None,
        stress_mode: str = "homographs",
        stress_style: str = "acute",
    ) -> str:
        normalized = text.replace("...", "…")
        for abbr, full in self.abbreviations.items():
            suffix = r"(?!\w)" if abbr[-1].isalnum() else ""
            normalized = re.sub(rf"(?<!\w){re.escape(abbr)}{suffix}", full, normalized)
        for sym, word in self.special_symbols.items():
            normalized = normalized.replace(sym, f" {word} ")
        normalized = re.sub(r" {2,}", " ", normalized)
        normalized = re.sub(r" ([.,!?…;:])", r"\1", normalized).strip()
        return self.apply_lexicon(normalized, lexicon_path=lexicon_path)

    def default_audition_sample(self, character_name: str) -> str:
        return f"Sprechprobe für die Figur {character_name}."

    def is_dialogue_paragraph(self, paragraph: str) -> bool:
        return bool(self._DIALOGUE_QUOTE_RE.match(paragraph))

    def extract_quoted_dialogue_candidates(self, text: str) -> List[str]:
        candidates: List[str] = []
        for pat in (r"„([^“]{10,})“", r"»([^«]{10,})«", r"“([^”]{10,})”", r'"([^"]{10,})"'):
            for match in re.finditer(pat, text):
                span = match.group(1).strip()
                if len(span.split()) >= 2 or span.endswith(("?", "!")):
                    candidates.append(span)
        return candidates

    def has_third_person_self_mention(self, text: str, speaker_name: str) -> bool:
        clean_name = speaker_name.strip()
        if not clean_name or clean_name.upper() in self.narrator_aliases:
            return False
        if re.search(r"\b(ich heiße|hier spricht|das bin ich|am apparat)\b", text, flags=re.IGNORECASE):
            return False
        if re.search(r"\b(ich|mich|mir|mein|meine|du|dich|dir|dein|wir|uns|ihr|euch)\b", text, flags=re.IGNORECASE):
            return False
        return bool(re.search(rf"\b{re.escape(clean_name)}\b", text, flags=re.IGNORECASE))

    def strip_honorifics_for_entity_match(self, name: str) -> str:
        low = name.strip().lower()
        low = re.sub(
            r"\b(oberst|major|hauptmann|leutnant|feldwebel|general|admiral|"
            r"kommandant|doktor|professor|herr|frau|offizier)\b",
            " ",
            low,
        )
        return re.sub(r"[^a-zäöüß0-9]+", " ", low).strip()


def get_language_pack() -> LanguagePack:
    """Factory entrypoint called by `pergamon.languages.load_language_pack('de')`."""
    return GermanLanguagePack()
