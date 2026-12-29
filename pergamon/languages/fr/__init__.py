"""French ('fr' / 'fra') linguistic, prosodic, and dialogue language pack."""

from __future__ import annotations

from pathlib import Path
import re
from typing import List, Optional
import unicodedata

from pergamon.languages.base import DialogueSplitSegment, LanguageMetadata, LanguagePack


class FrenchLanguagePack(LanguagePack):
    """Encapsulates French guillemet/dash dialogue, spacing, headings, and prosody rules."""

    metadata = LanguageMetadata(
        iso639_1="fr",
        iso639_3="fra",
        name="French",
        native_name="Français",
        script="latin",
        max_chunk_chars=360,
    )

    chapter_keywords = ["chapitre", "partie", "prologue", "épilogue", "introduction", "conclusion"]
    non_numbered_chapter_prefixes = [
        "introduction",
        "prologue",
        "épilogue",
        "epilogue",
        "conclusion",
        "postface",
        "glossaire",
        "annexe",
        "notes",
    ]
    scene_break_prefixes = ["***", "* * *", "---", "[Document :", "[Document:", "[Journal :"]
    narrator_aliases = {"NARRATOR", "NARRATEUR", "AUTEUR"}
    dual_conjunctions = (" ET ", " AND ")
    unknown_speaker_tags = {"UNKNOWN", "UNKNOWN SPEAKER", "INCONNU"}

    abbreviations = {
        "M.": "Monsieur",
        "Mme": "Madame",
        "Mlle": "Mademoiselle",
        "Dr.": "Docteur",
        "Pr.": "Professeur",
        "Col.": "Colonel",
        "Lt.": "Lieutenant",
        "Sgt.": "Sergent",
        "bd.": "boulevard",
        "av.": "avenue",
    }

    special_symbols = {
        "&": "et",
        "%": "pour cent",
        "°": "degrés",
        "€": "euros",
        "§": "paragraphe",
    }

    _DIALOGUE_PREFIX_RE = re.compile(r"^\s*(?:[—–−-]\s*|«)")
    _EMBEDDED_ACTION_RE = re.compile(
        r"^(?P<speech1>.+?)\s*[—–-]\s*(?P<action>[a-zàâçéèêëîïôùûüÿœæ][^—–]+?)\s*[—–-]\s*(?P<speech2>.+)$"
    )

    def format_spoken_chapter_heading(self, chapter_number: int, title: str = "") -> str:
        clean_title = title.strip().rstrip(".")
        if clean_title and self.is_non_numbered_chapter_title(clean_title):
            return f"{clean_title}."
        base = "Prologue" if chapter_number == 0 else f"Chapitre {chapter_number}"
        if clean_title and clean_title.lower().startswith("chapitre"):
            return f"{clean_title}."
        if clean_title and clean_title.lower() != base.lower():
            return f"{base}. {clean_title}."
        return f"{base}."

    def slugify_title(self, title: str, chapter_number: int = 0) -> str:
        clean = title.strip().lower().replace("œ", "oe").replace("æ", "ae")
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
        # French typography: ensure non-breaking space before double punctuation & inside guillemets
        # Avoid breaking timestamps like 12:30 or URLs like https://
        normalized = re.sub(r"(?<!\d)\s*([;:!?])(?!//|\d)", "\u00A0\\1", normalized)
        normalized = re.sub(r"«\s*", "«\u00A0", normalized)
        normalized = re.sub(r"\s*»", "\u00A0»", normalized)
        normalized = re.sub(r" {2,}", " ", normalized)
        normalized = re.sub(r" ([.,…])", r"\1", normalized).strip()
        return self.apply_lexicon(normalized, lexicon_path=lexicon_path)

    def default_audition_sample(self, character_name: str) -> str:
        return f"Réplique d'essai pour le personnage {character_name}."

    def is_dialogue_paragraph(self, paragraph: str) -> bool:
        return bool(self._DIALOGUE_PREFIX_RE.match(paragraph))

    def split_embedded_author_action(
        self, text: str, speaker: str, narrator_tag: str = "NARRATOR"
    ) -> List[DialogueSplitSegment]:
        m = self._EMBEDDED_ACTION_RE.match(text.strip())
        if not m:
            return [DialogueSplitSegment(speaker=speaker, text=text, is_narrator_interjection=False)]
        return [
            DialogueSplitSegment(speaker=speaker, text=m.group("speech1").strip(), is_narrator_interjection=False),
            DialogueSplitSegment(
                speaker=narrator_tag,
                text=f"— {m.group('action').strip()} —",
                is_narrator_interjection=True,
            ),
            DialogueSplitSegment(speaker=speaker, text=m.group("speech2").strip(), is_narrator_interjection=False),
        ]

    def has_third_person_self_mention(self, text: str, speaker_name: str) -> bool:
        clean_name = speaker_name.strip()
        if not clean_name or clean_name.upper() in self.narrator_aliases:
            return False
        if re.search(r"\b(je m'appelle|c'est moi|ici|à l'appareil)\b", text, flags=re.IGNORECASE):
            return False
        if re.search(r"\b(je|me|moi|mon|ma|mes|tu|te|toi|nous|vous)\b", text, flags=re.IGNORECASE):
            return False
        return bool(re.search(rf"\b{re.escape(clean_name)}\b", text, flags=re.IGNORECASE))

    def has_broken_narration_punctuation(self, text: str) -> bool:
        t = text.strip()
        if not t:
            return False
        return bool(re.search(r"([—–]{2,}|«\s*[—–]\s*»|,\s*,)", t))

    def strip_honorifics_for_entity_match(self, name: str) -> str:
        low = name.strip().lower()
        low = re.sub(
            r"\b(colonel|major|capitaine|lieutenant|sergent|général|general|amiral|"
            r"commandant|docteur|professeur|monsieur|madame|mademoiselle|officier)\b",
            " ",
            low,
        )
        return re.sub(r"[^a-zàâçéèêëîïôùûüÿœæ0-9]+", " ", low).strip()


def get_language_pack() -> LanguagePack:
    """Factory entrypoint called by `pergamon.languages.load_language_pack('fr')`."""
    return FrenchLanguagePack()
