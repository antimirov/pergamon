"""Ukrainian ('uk' / 'ukr') linguistic, prosodic, and dialogue language pack."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Dict, List, Optional

from pergamon.languages.base import DialogueSplitSegment, LanguageMetadata, LanguagePack

_MASCULINE_ORDINALS: Dict[int, str] = {
    0: "Пролог",
    1: "перший",
    2: "другий",
    3: "третій",
    4: "четвертий",
    5: "п'ятий",
    6: "шостий",
    7: "сьомий",
    8: "восьмий",
    9: "дев'ятий",
    10: "десятий",
    11: "одинадцятий",
    12: "дванадцятий",
    13: "тринадцятий",
    14: "чотирнадцятий",
    15: "п'ятнадцятий",
    16: "шістнадцятий",
    17: "сімнадцятий",
    18: "вісімнадцятий",
    19: "дев'ятнадцятий",
    20: "двадцятий",
    30: "тридцятий",
    40: "сороковий",
    50: "п'ятдесятий",
}

_TENS_CARDINAL: Dict[int, str] = {
    20: "двадцять",
    30: "тридцять",
    40: "сорок",
    50: "п'ятдесят",
}

_UK_TRANSLIT: Dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "h", "ґ": "g", "д": "d", "е": "e",
    "є": "ye", "ж": "zh", "з": "z", "и": "y", "і": "i", "ї": "yi", "й": "y",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch",
    "ш": "sh", "щ": "shch", "ь": "", "ю": "yu", "я": "ya",
}


class UkrainianLanguagePack(LanguagePack):
    """Encapsulates Ukrainian dialogue, ordinal headings, apostrophe/prosody, and script rules."""

    metadata = LanguageMetadata(
        iso639_1="uk",
        iso639_3="ukr",
        name="Ukrainian",
        native_name="Українська",
        script="cyrillic",
        max_chunk_chars=300,
    )

    chapter_keywords = ["розділ", "частина", "пролог", "епілог", "том", "вступ", "висновок"]
    non_numbered_chapter_prefixes = [
        "вступ",
        "пролог",
        "висновок",
        "епілог",
        "післямова",
        "довідник",
        "примітки",
        "глосарій",
    ]
    scene_break_prefixes = ["***", "* * *", "---", "[Документ:", "[Запис:", "[Зведення:"]
    narrator_aliases = {"NARRATOR", "ОПОВІДАЧ", "АВТОР"}
    dual_conjunctions = (" І ", " ТА ", " AND ")
    unknown_speaker_tags = {"UNKNOWN", "UNKNOWN SPEAKER", "НЕВІДОМИЙ"}

    abbreviations = {
        "м.": "місто",
        "вул.": "вулиця",
        "буд.": "будинок",
        "просп.": "проспект",
        "т.д.": "так далі",
        "і т.ін.": "і таке інше",
        "р.": "рік",
        "ст.": "століття",
        "ім.": "імені",
    }

    special_symbols = {
        "&": "і",
        "%": "відсотків",
        "°": "градусів",
        "§": "параграф",
    }

    _DIALOGUE_PREFIX_RE = re.compile(r"^\s*[—–−-]\s*")
    _EMBEDDED_ACTION_RE = re.compile(
        r"^(?P<speech1>.+?)\s+[—–-]\s+(?P<action>[а-яіїєґ][^—–]+?)\s+[—–-]\s+(?P<speech2>.+)$"
    )
    _MIXED_SCRIPT_RE = re.compile(
        r"\b(?=[A-Za-zА-Яа-яІіЇїЄєҐґ]*[А-Яа-яІіЇїЄєҐґ])"
        r"(?=[A-Za-zА-Яа-яІіЇїЄєҐґ]*[A-Za-z])[A-Za-zА-Яа-яІіЇїЄєҐґ]+\b"
    )

    def format_spoken_chapter_heading(self, chapter_number: int, title: str = "") -> str:
        """Convert chapter number + title into masculine Ukrainian ordinal ('Розділ десятий. ...')."""
        clean_title = title.strip().rstrip(".")
        if clean_title and self.is_non_numbered_chapter_title(clean_title):
            return f"{clean_title}."

        if chapter_number == 0:
            base = "Пролог"
        elif chapter_number in _MASCULINE_ORDINALS:
            base = f"Розділ {_MASCULINE_ORDINALS[chapter_number]}"
        else:
            tens = (chapter_number // 10) * 10
            ones = chapter_number % 10
            if tens in _TENS_CARDINAL and ones in _MASCULINE_ORDINALS:
                base = f"Розділ {_TENS_CARDINAL[tens]} {_MASCULINE_ORDINALS[ones]}"
            else:
                base = f"Розділ {chapter_number}"

        if clean_title and clean_title.lower().startswith("розділ"):
            return f"{clean_title}."
        if clean_title and clean_title.lower() != base.lower():
            return f"{base}. {clean_title}."
        return f"{base}."

    def slugify_title(self, title: str, chapter_number: int = 0) -> str:
        clean = title.strip().lower().replace("’", "").replace("'", "")
        if not clean:
            return f"chapter_{chapter_number:02d}"
        translit = "".join(_UK_TRANSLIT.get(ch, ch) for ch in clean)
        translit = re.sub(r"[^a-z0-9\s_-]", "", translit)
        slug = re.sub(r"[\s-]+", "_", translit).strip("_")
        return slug[:48] if slug else f"chapter_{chapter_number:02d}"

    def normalize_prosody_punctuation(
        self,
        text: str,
        lexicon_path: Optional[Path] = None,
        stress_mode: str = "homographs",
        stress_style: str = "acute",
    ) -> str:
        normalized = text.replace("...", "…").replace("’", "'")
        for abbr, full in self.abbreviations.items():
            suffix = r"(?!\w)" if abbr[-1].isalnum() else ""
            normalized = re.sub(rf"(?<!\w){re.escape(abbr)}{suffix}", full, normalized)
        for sym, word in self.special_symbols.items():
            normalized = normalized.replace(sym, f" {word} ")
        normalized = re.sub(r" {2,}", " ", normalized)
        normalized = re.sub(r" ([.,!?…;:])", r"\1", normalized).strip()
        return self.apply_lexicon(normalized, lexicon_path=lexicon_path)

    def default_audition_sample(self, character_name: str) -> str:
        return f"Тестова репліка персонажа {character_name}."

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
                text=f"– {m.group('action').strip()} –",
                is_narrator_interjection=True,
            ),
            DialogueSplitSegment(speaker=speaker, text=m.group("speech2").strip(), is_narrator_interjection=False),
        ]

    def has_third_person_self_mention(self, text: str, speaker_name: str) -> bool:
        clean_name = speaker_name.strip()
        if not clean_name or clean_name.upper() in self.narrator_aliases:
            return False
        if re.search(r"\b(мене звати|говорить|це я|тобто)\b", text, flags=re.IGNORECASE):
            return False
        if re.search(r"\b(я|мене|мені|мною|мій|моя|мої|ти|тебе|тобі|ви|вас|вам|ми|нас|нам)\b", text, flags=re.IGNORECASE):
            return False
        return bool(re.search(rf"\b{re.escape(clean_name)}(?:а|у|ом|і|ої|ою|е)?\b", text, flags=re.IGNORECASE))

    def has_broken_narration_punctuation(self, text: str) -> bool:
        t = text.strip()
        if not t:
            return False
        if re.search(r"([—–]{2,}|[—–]\s+[—–]|«\s*[—–]\s*»|,\s*,)", t):
            return True
        if re.search(r",\s+[–—]\s+[а-яіїєґ]", t):
            if len(re.findall(r"(?:^|\s)[–—](?:\s|$)", t)) == 1:
                return True
        return False

    def find_mixed_script_tokens(self, text: str) -> List[str]:
        return self._MIXED_SCRIPT_RE.findall(text) if text else []

    def strip_honorifics_for_entity_match(self, name: str) -> str:
        low = name.strip().lower()
        low = re.sub(
            r"\b(полковник|майор|капітан|лейтенант|сержант|генерал|адмірал|командор|"
            r"лікар|доктор|професор|пан|пані|добродій|товариш|офіцер)\b",
            " ",
            low,
        )
        return re.sub(r"[^а-яіїєґa-z0-9]+", " ", low).strip()


def get_language_pack() -> LanguagePack:
    """Factory entrypoint called by `pergamon.languages.load_language_pack('uk')`."""
    return UkrainianLanguagePack()
