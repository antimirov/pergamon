"""Polish ('pl' / 'pol') linguistic, prosodic, and dialogue language pack."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Dict, List, Optional
import unicodedata

from pergamon.languages.base import DialogueSplitSegment, LanguageMetadata, LanguagePack

_MASCULINE_ORDINALS: Dict[int, str] = {
    0: "Prolog",
    1: "pierwszy",
    2: "drugi",
    3: "trzeci",
    4: "czwarty",
    5: "piąty",
    6: "szósty",
    7: "siódmy",
    8: "ósmy",
    9: "dziewiąty",
    10: "dziesiąty",
    11: "jedenasty",
    12: "dwunasty",
    13: "trzynasty",
    14: "czternasty",
    15: "piętnasty",
    16: "szesnasty",
    17: "siedemnasty",
    18: "osiemnasty",
    19: "dziewiętnasty",
    20: "dwudziesty",
    30: "trzydziesty",
    40: "czterdziesty",
    50: "pięćdziesiąty",
}


class PolishLanguagePack(LanguagePack):
    """Encapsulates Polish dash dialogue, ordinal headings, diacritic slugification, and prosody."""

    metadata = LanguageMetadata(
        iso639_1="pl",
        iso639_3="pol",
        name="Polish",
        native_name="Polski",
        script="latin",
        max_chunk_chars=340,
    )

    chapter_keywords = ["rozdział", "część", "prolog", "epilog", "wstęp", "zakończenie"]
    non_numbered_chapter_prefixes = [
        "wstęp",
        "prolog",
        "epilog",
        "zakończenie",
        "posłowie",
        "słownik",
        "przypisy",
        "aneks",
    ]
    scene_break_prefixes = ["***", "* * *", "---", "[Dokument:", "[Zapis:", "[Raport:"]
    narrator_aliases = {"NARRATOR", "AUTOR"}
    dual_conjunctions = (" I ", " AND ")
    unknown_speaker_tags = {"UNKNOWN", "UNKNOWN SPEAKER", "NIEZNANY"}

    abbreviations = {
        "płk": "pułkownik",
        "mjr": "major",
        "kpt.": "kapitan",
        "por.": "porucznik",
        "sierż.": "sierżant",
        "dr.": "doktor",
        "prof.": "profesor",
        "ul.": "ulica",
        "itd.": "i tak dalej",
        "itp.": "i tym podobne",
        "np.": "na przykład",
        "ok.": "około",
    }

    special_symbols = {
        "&": "i",
        "%": "procent",
        "°": "stopni",
        "§": "paragraf",
    }

    _DIALOGUE_PREFIX_RE = re.compile(r"^\s*[—–−-]\s*")
    _EMBEDDED_ACTION_RE = re.compile(
        r"^(?P<speech1>.+?)\s+[—–-]\s+(?P<action>[a-ząćęłńóśźż][^—–]+?)\s+[—–-]\s+(?P<speech2>.+)$"
    )

    def format_spoken_chapter_heading(self, chapter_number: int, title: str = "") -> str:
        clean_title = title.strip().rstrip(".")
        if clean_title and self.is_non_numbered_chapter_title(clean_title):
            return f"{clean_title}."

        if chapter_number == 0:
            base = "Prolog"
        elif chapter_number in _MASCULINE_ORDINALS:
            base = f"Rozdział {_MASCULINE_ORDINALS[chapter_number]}"
        else:
            tens = (chapter_number // 10) * 10
            ones = chapter_number % 10
            if tens in _MASCULINE_ORDINALS and ones in _MASCULINE_ORDINALS:
                base = f"Rozdział {_MASCULINE_ORDINALS[tens]} {_MASCULINE_ORDINALS[ones]}"
            else:
                base = f"Rozdział {chapter_number}"

        if clean_title and clean_title.lower().startswith("rozdział"):
            return f"{clean_title}."
        if clean_title and clean_title.lower() != base.lower():
            return f"{base}. {clean_title}."
        return f"{base}."

    def slugify_title(self, title: str, chapter_number: int = 0) -> str:
        clean = title.strip().lower().replace("ł", "l")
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
        return f"Próbna kwestia postaci {character_name}."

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
        if re.search(r"\b(nazywam się|tu mówi|to ja|mówi)\b", text, flags=re.IGNORECASE):
            return False
        if re.search(r"\b(ja|mnie|mi|mną|mój|moja|ty|ci|ciebie|tobą|my|nas|wy|was)\b", text, flags=re.IGNORECASE):
            return False
        return bool(re.search(rf"\b{re.escape(clean_name)}\b", text, flags=re.IGNORECASE))

    def has_broken_narration_punctuation(self, text: str) -> bool:
        t = text.strip()
        if not t:
            return False
        if re.search(r"([—–]{2,}|[—–]\s+[—–]|,\s*,)", t):
            return True
        if re.search(r",\s+[–—]\s+[a-ząćęłńóśźż]", t):
            if len(re.findall(r"(?:^|\s)[–—](?:\s|$)", t)) == 1:
                return True
        return False

    def strip_honorifics_for_entity_match(self, name: str) -> str:
        low = name.strip().lower()
        low = re.sub(
            r"\b(pułkownik|major|kapitan|porucznik|sierżant|generał|admirał|"
            r"doktor|profesor|pan|pani|oficer)\b",
            " ",
            low,
        )
        return re.sub(r"[^a-ząćęłńóśźż0-9]+", " ", low).strip()


def get_language_pack() -> LanguagePack:
    """Factory entrypoint called by `pergamon.languages.load_language_pack('pl')`."""
    return PolishLanguagePack()
