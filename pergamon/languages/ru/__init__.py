"""Russian ('ru' / 'rus') linguistic, prosodic, and morphological language pack.

Features:
- Feminine ordinal chapter headings ('Глава десятая. Долгая дорога домой.')
- Russian em-dash dialogue detection & embedded author-action splitting ('[CHAR] -> [NARRATOR] -> [CHAR]')
- Latin-to-Cyrillic phonetic expansion for acronyms and alphanumeric codes ('GF135X004', 'HB-15', 'CNN')
- Contextual 'ё' restoration ('всё ещё', 'всё равно', 'вот и всё', 'всё ищешь')
- Contextual Russian homograph stress disambiguation ('у пУльта', 'кодовый замОк', 'гулкий хлопОк')
- Participial clause ('деепричастный оборот') cadence preservation after capitalized proper nouns
- Dynamic per-book pronunciation lexicon injection (preserving internal uppercase stress vowels)
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from pergamon.languages.base import DialogueSplitSegment, LanguageMetadata, LanguagePack

_FEMININE_ORDINALS: Dict[int, str] = {
    0: "Пролог",
    1: "первая",
    2: "вторая",
    3: "третья",
    4: "четвертая",
    5: "пятая",
    6: "шестая",
    7: "седьмая",
    8: "восьмая",
    9: "девятая",
    10: "десятая",
    11: "одиннадцатая",
    12: "двенадцатая",
    13: "тринадцатая",
    14: "четырнадцатая",
    15: "пятнадцатая",
    16: "шестнадцатая",
    17: "семнадцатая",
    18: "восемнадцатая",
    19: "девятнадцатая",
    20: "двадцатая",
    30: "тридцатая",
    40: "сороковая",
    50: "пятидесятая",
}

_TENS_CARDINAL: Dict[int, str] = {
    20: "двадцать",
    30: "тридцать",
    40: "сорок",
    50: "пятьдесят",
}

_MASCULINE_YEAR_ORDINALS: Dict[int, str] = {
    1: "первый",
    2: "второй",
    3: "третий",
    4: "четвёртый",
    5: "пятый",
    6: "шестой",
    7: "седьмой",
    8: "восьмой",
    9: "девятый",
    10: "десятый",
    11: "одиннадцатый",
    12: "двенадцатый",
    13: "тринадцатый",
    14: "четырнадцатый",
    15: "пятнадцатый",
    16: "шестнадцатый",
    17: "семнадцатый",
    18: "восемнадцатый",
    19: "девятнадцатый",
    20: "двадцатый",
    30: "тридцатый",
    40: "сороковой",
    50: "пятидесятый",
    60: "шестидесятый",
    70: "семидесятый",
    80: "восьмидесятый",
    90: "девяностый",
}

LATIN_LETTER_NAMES: Dict[str, str] = {
    "A": "А", "B": "Би", "C": "Си", "D": "Ди", "E": "И", "F": "Эф",
    "G": "Джи", "H": "Эйч", "I": "Ай", "J": "Джей", "K": "Кей", "L": "Эль",
    "M": "Эм", "N": "Эн", "O": "О", "P": "Пи", "Q": "Кью", "R": "Эр",
    "S": "Эс", "T": "Ти", "U": "Ю", "V": "Ви", "W": "Дабл-ю", "X": "Икс",
    "Y": "Игрек", "Z": "Зет",
}

KNOWN_LATIN_WORDS: Dict[str, str] = {
    "CNN": "Си-Эн-Эн",
    "BBC": "Би-Би-Си",
    "NASA": "НАСА",
    "FBI": "ФБР",
    "CIA": "ЦРУ",
    "USA": "США",
    "SOS": "СОС",
    "NEW-YORK": "Нью-Йорк",
    "NEW YORK": "Нью-Йорк",
    "TIMES": "Таймс",
    "HOMO": "Хомо",
    "SAPIENS": "Сапиенс",
    "ALS": "А-Эл-Эс",
}

_UNITS = ["", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
_TEENS = [
    "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать",
    "пятнадцать", "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать",
]
_TENS = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"]
_HUNDREDS = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"]
_DIGIT_WORDS = {
    "0": "ноль", "1": "один", "2": "два", "3": "три", "4": "четыре",
    "5": "пять", "6": "шесть", "7": "семь", "8": "восемь", "9": "девять",
}

CYRILLIC_HOMOGLYPHS = str.maketrans({
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "N",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "У": "Y", "Х": "X",
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
})

_CYRILLIC_TRANSLIT: Dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

ALL_TAG_VERBS_REGEX = (
    r"сказал|сказала|ответил|ответила|спросил|спросила|заметил|заметила|"
    r"констатировал|констатировала|повернулся|повернулась|улыбнулся|улыбнулась|"
    r"подумал|подумала|взглянул|взглянула|вздохнул|вздохнула|крикнул|крикнула|"
    r"добавил|добавила|пояснил|пояснила|произнес|произнесла|просиял|просияла|"
    r"хмыкнул|хмыкнула|пожал|пожала|плечами|раздался|раздалась|раздалось|раздались|"
    r"услышал|услышала|донесся|донеслась|донеслось|донеслись|послышался|послышалась|"
    r"голос|шепот|крик|окрик|насмешка|колотил|пробормотал|пробормотала|проворчал|"
    r"проворчала|прохрипел|прохрипела|сообщил|сообщила|обронил|обронила|развел|"
    r"развела|руками|всхлипнул|всхлипнула|рявкнул|рявкнула|фыркнул|фыркнула|"
    r"прошептал|прошептала|воскликнул|воскликнула|отчеканил|отчеканила|вмешался|вмешалась|"
    r"кивнул|кивнула|махнул|махнула|покачал|покачала|обратился|обратилась|собрался|хлопнул|"
    r"приказал|приказала|распорядился|распорядилась|скомандовал|скомандовала|потребовал|потребовала"
)

RUSSIAN_BASE_STRESS_OVERRIDES: List[Tuple[str, Union[str, Callable[[re.Match], str]]]] = [
    (r"\b(у|от|из|со|с|до|для|около|возле|вдоль|недрах|стойку|угол|сторону|районе|дисплеев)\s+пульта\b", r"\1 пУльта"),
    (r"\b(по|к|соответствующему|главному|резервному)\s+пульту\b", r"\1 пУльту"),
    (r"\b(на|в|о|при)\s+пульте\b", r"\1 пУльте"),
    (r"\b(за|перед|над|под)\s+пультом\b", r"\1 пУльтом"),
    (r"\b(с|от|для)\s+пультов\b", r"\1 пУльтов"),
    (r"\b(к|по)\s+пультам\b", r"\1 пУльтам"),
    (r"\b(на|в|при)\s+пультах\b", r"\1 пУльтах"),
    (r"\b(дистанционном|дистанционному|дистанционного)\s+пульте\b", r"\1 пУльте"),
    (r"\bстойка\s+пульта\b", r"стойка пУльта"),
    (r"\bпальцы\s+легли\s+на\s+пульт\b", r"пальцы легли на пУльт"),
    (r"\b(гулкий|громкий|резкий|глухой)\s+хлопок\b", r"\1 хлопОк"),
    (r"\b(кодовый|электронный|магнитный|дверной)\s+замок\b", r"\1 замОк"),
    (r"\b(щелчок|щелчка|от|из)\s+замка\b", r"\1 замкА"),
    (r"\bзаклинило\s+замок\b", r"заклинило замОк"),
]


def num_to_ru_cardinal(n: int) -> str:
    """Convert integer (0-999) to Russian cardinal words."""
    if n == 0:
        return "ноль"
    parts: List[str] = []
    if n >= 100:
        parts.append(_HUNDREDS[n // 100])
        n %= 100
    if 10 <= n <= 19:
        parts.append(_TEENS[n - 10])
    else:
        if n >= 20:
            parts.append(_TENS[n // 10])
            n %= 10
        if n > 0:
            parts.append(_UNITS[n])
    return " ".join(parts)


def year_to_ru_ordinal(year: int) -> str:
    """Convert a 4-digit year (1000..2999) to Russian ordinal words ('две тысячи двести пятидесятый год')."""
    if year == 2000:
        return "двухтысячный год"
    if year == 1000:
        return "тысячный год"
    if not (1000 <= year <= 2999):
        return str(year)

    parts: List[str] = []
    thousands = year // 1000
    rem = year % 1000
    parts.append("тысяча" if thousands == 1 else "две тысячи")

    hundreds = rem // 100
    last_two = rem % 100
    if last_two == 0 and hundreds > 0:
        hundred_ordinals = {
            1: "сотый", 2: "двухсотый", 3: "трёхсотый", 4: "четырёхсотый",
            5: "пятисотый", 6: "шестисотый", 7: "семисотый", 8: "восьмисотый", 9: "девятисотый",
        }
        parts.append(hundred_ordinals[hundreds])
        return " ".join(parts) + " год"

    if hundreds > 0:
        parts.append(_HUNDREDS[hundreds])

    if last_two in _MASCULINE_YEAR_ORDINALS:
        parts.append(_MASCULINE_YEAR_ORDINALS[last_two])
    elif last_two > 20:
        t = (last_two // 10) * 10
        o = last_two % 10
        parts.append(_TENS[t // 10])
        if o in _MASCULINE_YEAR_ORDINALS:
            parts.append(_MASCULINE_YEAR_ORDINALS[o])

    return " ".join(parts) + " год"


def convert_number_part(dig_str: str) -> str:
    """Convert number segment; if it has leading zeroes, spell individual digits."""
    if len(dig_str) > 1 and dig_str.startswith("0"):
        return " ".join(_DIGIT_WORDS[d] for d in dig_str)
    try:
        val = int(dig_str)
        if val < 1000:
            return num_to_ru_cardinal(val)
        return " ".join(_DIGIT_WORDS[d] for d in dig_str)
    except ValueError:
        return dig_str


def expand_latin_token(token: str) -> str:
    """Expand a single alphanumeric token or Latin abbreviation to Russian phonetics."""
    upper = token.upper()
    if upper in KNOWN_LATIN_WORDS:
        return KNOWN_LATIN_WORDS[upper]

    subparts = re.findall(r"[A-Za-z]+|\d+", token)
    if not subparts:
        return token

    if len(subparts) == 1 and subparts[0].isalpha():
        word = subparts[0].upper()
        if len(word) <= 4:
            return "-".join(LATIN_LETTER_NAMES.get(ch, ch) for ch in word)
        return token

    result_parts: List[str] = []
    for part in subparts:
        if part.isalpha():
            if len(part) == 1:
                result_parts.append(LATIN_LETTER_NAMES.get(part.upper(), part))
            else:
                letters = [LATIN_LETTER_NAMES.get(ch, ch) for ch in part.upper()]
                result_parts.append("-".join(letters))
        elif part.isdigit():
            result_parts.append(convert_number_part(part))

    return " ".join(result_parts)


def clean_narr_punct(s: str) -> str:
    """Ensure narrator snippet ends with proper punctuation without double punctuation like ',.'."""
    cleaned = s.strip().rstrip(",;:–—- ")
    if not cleaned.endswith((".", "!", "?", ":")):
        return cleaned + "."
    return cleaned


class RussianLanguagePack(LanguagePack):
    """Encapsulates all Russian-specific dialogue, prosody, and morphological rules."""

    metadata = LanguageMetadata(
        iso639_1="ru",
        iso639_3="rus",
        name="Russian",
        native_name="Русский",
        script="cyrillic",
        max_chunk_chars=300,
    )

    chapter_keywords = ["глава", "часть", "пролог", "эпилог", "раздел", "том", "введение", "заключение"]
    non_numbered_chapter_prefixes = [
        "введение",
        "пролог",
        "заключение",
        "эпилог",
        "послесловие",
        "краткий справочник",
        "справочник",
        "примечания",
        "глоссарий",
    ]
    scene_break_prefixes = ["***", "* * *", "---", "[Документ:", "[Запись:", "[Сводка:"]
    narrator_aliases = {"NARRATOR", "РАССКАЗЧИК", "ПОВЕСТВОВАТЕЛЬ", "АВТОР"}
    dual_conjunctions = (" И ", " AND ")
    unknown_speaker_tags = {"UNKNOWN", "UNKNOWN SPEAKER", "НЕИЗВЕСТНЫЙ"}

    abbreviations = {
        "г.": "город",
        "ул.": "улица",
        "д.": "дом",
        "т.д.": "так далее",
        "и т.п.": "и тому подобное",
        "просп.": "проспект",
        "тов.": "товарищ",
        "руб.": "рублей",
    }

    special_symbols = {
        "&": "и",
        "%": "процентов",
        "°": "градусов",
        "§": "параграф",
    }

    _DIALOGUE_PREFIX_RE = re.compile(r"^\s*[—–−-]\s*")
    _EMBEDDED_ACTION_RE = re.compile(
        r"^(?P<speech1>.+?)\s+[—–-]\s+(?P<action>[а-яё][^—–]+?)\s+[—–-]\s+(?P<speech2>.+)$"
    )

    def format_spoken_chapter_heading(self, chapter_number: int, title: str = "") -> str:
        """Convert chapter number + title into feminine Russian ordinal ('Глава десятая. ...')."""
        clean_title = title.strip().rstrip(".")
        if clean_title:
            clean_title = re.sub(
                r"\b(1\d{3}|2\d{3})\b",
                lambda m: year_to_ru_ordinal(int(m.group(1))),
                clean_title,
            )

        if clean_title and self.is_non_numbered_chapter_title(clean_title):
            return f"{clean_title}."

        if chapter_number == 0:
            base = "Пролог"
        elif chapter_number in _FEMININE_ORDINALS:
            base = f"Глава {_FEMININE_ORDINALS[chapter_number]}"
        else:
            tens = (chapter_number // 10) * 10
            ones = chapter_number % 10
            if tens in _TENS_CARDINAL and ones in _FEMININE_ORDINALS:
                base = f"Глава {_TENS_CARDINAL[tens]} {_FEMININE_ORDINALS[ones]}"
            else:
                base = f"Глава {chapter_number}"

        if clean_title and clean_title.lower().startswith("глава"):
            return f"{clean_title}."
        if clean_title and clean_title.lower() != base.lower():
            return f"{base}. {clean_title}."
        return f"{base}."

    def slugify_title(self, title: str, chapter_number: int = 0) -> str:
        """Convert a Russian or Latin chapter title into a clean ASCII filename slug."""
        clean = title.strip().lower()
        if not clean:
            return f"chapter_{chapter_number:02d}"
        transliterated = "".join(_CYRILLIC_TRANSLIT.get(ch, ch) for ch in clean)
        transliterated = re.sub(r"[^a-z0-9\s_-]", "", transliterated)
        slug = re.sub(r"[\s-]+", "_", transliterated).strip("_")
        return slug[:48] if slug else f"chapter_{chapter_number:02d}"

    def normalize_speaker_tag(
        self, speaker_name: str, character_aliases: Optional[Dict[str, str]] = None
    ) -> str:
        """Normalize speaker name to uppercase, resolving Cyrillic homoglyphs and narrator/character aliases."""
        if not speaker_name:
            return "NARRATOR"
        cleaned = speaker_name.strip()
        upper = cleaned.upper()
        if upper in self.narrator_aliases:
            return "NARRATOR"
        transliterated = cleaned.translate(CYRILLIC_HOMOGLYPHS).upper()
        if transliterated in self.narrator_aliases:
            return "NARRATOR"
        if character_aliases and upper in character_aliases:
            return character_aliases[upper]
        return upper

    def normalize_yo(self, text: str) -> str:
        """Restore contextual 'ё' in Russian homographs, idioms, and common vocabulary, binding tight collocations."""
        if not text:
            return text

        # 1. High-frequency fixed idioms and paired collocations (with non-breaking ties)
        idiom_replacements = [
            (r"\bднем\s+и\s+ночью\b", "днём\u00A0и\u00A0ночью"),
            (r"\bночью\s+и\s+днем\b", "ночью\u00A0и\u00A0днём"),
            (r"\bДнем\s+и\s+ночью\b", "Днём\u00A0и\u00A0ночью"),
            (r"\bНочью\s+и\s+днем\b", "Ночью\u00A0и\u00A0днём"),
            (r"\bни\s+при\s+чем\b", "ни\u00A0при\u00A0чём"),
            (r"\bНи\s+при\s+чем\b", "Ни\u00A0при\u00A0чём"),
            (r"\bкак\s+ни\s+в\s+чем\s+не\s+бывало\b", "как\u00A0ни\u00A0в\u00A0чём\u00A0не\u00A0бывало"),
            (r"\bКак\s+ни\s+в\s+чем\s+не\s+бывало\b", "Как\u00A0ни\u00A0в\u00A0чём\u00A0не\u00A0бывало"),
            (r"\bто\s+и\s+дело\b", "то\u00A0и\u00A0дело"),
            (r"\bТо\s+и\s+дело\b", "То\u00A0и\u00A0дело"),
            (r"\bбок\s+о\s+бок\b", "бок\u00A0о\u00A0бок"),
            (r"\bс\s+глазу\s+на\s+глаз\b", "с\u00A0глазу\u00A0на\u00A0глаз"),
            (r"\bв\s+свой\s+черед\b", "в\u00A0свой\u00A0черёд"),
            (r"\bв\s+свою\s+очередь\b", "в\u00A0свою\u00A0очередь"),
        ]
        for pat, rep in idiom_replacements:
            text = re.sub(pat, rep, text)

        # 2. Particle and adverbial 'ещё'
        text = re.sub(r"\bеще\b", "ещё", text)
        text = re.sub(r"\bЕще\b", "Ещё", text)

        # 3. 'Всё' + verb combinations
        verb_pattern = (
            r"\b(все|Все)\s+(ищешь|ждешь|ждёшь|думаешь|знаешь|пытаешься|сидишь|"
            r"стоишь|летаешь|смотришь|понимаешь|хочешь|делаешь|помнишь|считаешь|идет|идёт)\b"
        )
        text = re.sub(
            verb_pattern,
            lambda m: f"{'Всё' if m.group(1)[0].isupper() else 'всё'} {m.group(2)}",
            text,
            flags=re.IGNORECASE,
        )

        # 4. 'Всё' + comparative or adverb combinations
        adv_pattern = (
            r"\b(все|Все)\s+(ещё|еще|равно|же|-таки|таки|так|время|"
            r"больше|меньше|чаще|дальше|хуже|лучше)\b"
        )
        text = re.sub(
            adv_pattern,
            lambda m: f"{'Всё' if m.group(1)[0].isupper() else 'всё'} {m.group(2)}",
            text,
            flags=re.IGNORECASE,
        )

        # 5. Colloquial closings: 'вот и всё', 'ну и всё'
        text = re.sub(
            r"\b(вот и|ну и)\s+все(?=[.,!?…—\s]|$)",
            r"\1 всё",
            text,
            flags=re.IGNORECASE,
        )

        # 6. High-confidence vocabulary with unambiguous 'ё'
        vocab_yo = [
            (r"\bвдвоем\b", "вдвоём"), (r"\bВдвоем\b", "Вдвоём"),
            (r"\bвтроем\b", "втроём"), (r"\bВтроем\b", "Втроём"),
            (r"\bслез(ами|ах|ы|ам)\b", r"слёз\1"), (r"\bСлез(ами|ах|ы|ам)\b", r"Слёз\1"),
            (r"\bзвездн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"звёздн\1"),
            (r"\bЗвездн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"Звёздн\1"),
            (r"\bтяжел(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"тяжёл\1"),
            (r"\bТяжел(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"Тяжёл\1"),
            (r"\bчерн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"чёрн\1"),
            (r"\bЧерн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"Чёрн\1"),
            (r"\bтемн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"тёмн\1"),
            (r"\bТемн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"Тёмн\1"),
            (r"\bнаемник(а|у|ом|е|и|ов|ам|ами|ах)?\b", r"наёмник\1"),
            (r"\bНаемник(а|у|ом|е|и|ов|ам|ами|ах)?\b", r"Наёмник\1"),
            (r"\bсамолет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"самолёт\1"),
            (r"\bСамолет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"Самолёт\1"),
            (r"\bвертолет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"вертолёт\1"),
            (r"\bВертолет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"Вертолёт\1"),
            (r"\bпулемет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"пулемёт\1"),
            (r"\bПулемет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"Пулемёт\1"),
            (r"\bзвездолет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"звездолёт\1"),
            (r"\bЗвездолет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"Звездолёт\1"),
            (r"\bколес(а|у|ом|е|ами|ах)\b", r"колёс\1"),
            (r"\bКолес(а|у|ом|е|ами|ах)\b", r"Колёс\1"),
            (r"\bвперед\b", "вперёд"), (r"\bВперед\b", "Вперёд"),
            (r"\bнавстречу\b", "навстречу"),
        ]
        for pat, rep in vocab_yo:
            text = re.sub(pat, rep, text)

        return text

    def normalize_latin_and_stress(
        self, text: str, lexicon_path: Optional[Path] = None
    ) -> str:
        """Expand Latin codes to Russian phonetics, restore 'ё', and apply stress rules."""
        if not text:
            return text

        for phrase, rep in [
            ("New-York Times", "«Нью-Йорк Таймс»"),
            ("New York Times", "«Нью-Йорк Таймс»"),
            ("Homo Sapiens", "Хомо Сапиенс"),
            ("homo sapiens", "хомо сапиенс"),
        ]:
            text = text.replace(phrase, rep)

        pattern = r"\b(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\b"
        text = re.sub(pattern, lambda m: expand_latin_token(m.group(0)), text)

        text = self.normalize_yo(text)

        for pat, replacement in RUSSIAN_BASE_STRESS_OVERRIDES:
            text = re.sub(pat, replacement, text, flags=re.IGNORECASE)

        return self.apply_lexicon(text, lexicon_path=lexicon_path, skip_keys=("пульт",))

    def default_audition_sample(self, character_name: str) -> str:
        return f"Тестовая реплика персонажа {character_name}."

    def normalize_prosody_punctuation(
        self, text: str, lexicon_path: Optional[Path] = None
    ) -> str:
        """Normalize typography, Latin codes, 'ё', and stresses for Russian TTS."""
        return self.normalize_latin_and_stress(text.replace("...", "…"), lexicon_path=lexicon_path)

    def is_dialogue_paragraph(self, paragraph: str) -> bool:
        """Check whether a paragraph starts with a Russian dialogue dash."""
        return bool(self._DIALOGUE_PREFIX_RE.match(paragraph))

    def is_third_person_narration(
        self, text: str, known_names: Optional[Sequence[str]] = None
    ) -> bool:
        """Detect if a text line is 3rd-person Russian narration erroneously attributed to a character."""
        t = text.strip()
        if not t:
            return False

        cleaned_lower = re.sub(r'[.,!?…:;«»"“—–-]', " ", t.lower())
        padded_lower = f" {cleaned_lower} "
        has_dialogue_pronoun = any(
            p in padded_lower
            for p in [
                " я ", " меня ", " мне ", " мной ", " мною ", " мой ", " моя ", " мои ",
                " ты ", " тебя ", " тебе ", " тобой ", " тобою ", " твой ", " твоя ", " твои ",
                " вы ", " вас ", " вам ", " вами ", " ваш ", " ваша ", " ваши ",
                " мы ", " нас ", " нам ", " нашими ", " нами ", " наш ", " наша ", " наши ",
            ]
        )
        if has_dialogue_pronoun:
            return False

        default_roles = [
            "Майор", "Капитан", "Полковник", "Сержант", "Лейтенант", "Генерал", "Адмирал",
            "Командор", "Пилот", "Офицер", "Ветеран", "Парень", "Девушка", "Мужчина", "Женщина",
            "Отец", "Мать", "Дед", "Доктор", "Профессор", "Инженер", "Механик", "Оператор",
            "Диспетчер", "Солдат", "Лектор", "Техник", "Оружейник", "Учитель", "Студент", "Человек",
        ]
        if known_names:
            for kn in known_names:
                clean_kn = kn.strip().capitalize()
                if clean_kn and clean_kn not in default_roles:
                    default_roles.append(re.escape(clean_kn))

        name_or_role = r"(?:(?:Сам|Сама|Сами)\s+)?(?:" + "|".join(default_roles) + r")"
        cap_name_or_role = r"(?:(?:Сам|Сама|Сами)\s+)?(?:[А-ЯЁ][а-яё]{2,}|" + "|".join(default_roles) + r")"

        # 1. Begins with Сам/Сама + Character Name
        if re.match(r"^(?:Сам|Сама|Сами)\s+[А-ЯЁ][а-яё]+", t):
            return True
        # 2. Begins with Character Name + "про себя"
        if re.match(r"^[А-ЯЁ][а-яё]+\s+про\s+себя\b", t):
            return True
        # 3. Begins with Character Name + "было"
        if re.match(r"^[А-ЯЁ][а-яё]+\s+было\b", t):
            return True
        # 4. Inverted word order: Prepositional phrase + past tense verb + role/character
        if re.search(
            r"^(?:В|На|Из|К|По|У|Около|Возле|Сквозь|Через)\s+[^,–—]+?\s+[а-яё]+(?:л|ла|ло|ли|лся|лась|лось|лись)\s+"
            + name_or_role
            + r"\b",
            t,
            re.I,
        ):
            return True
        # 5. Introductory clause + Character + past tense verb
        if re.match(
            r"^(?:Почти\s+|Каждый\s+|Впрочем,\s+|Первоначально\s+|Затем\s+|После\s+|В\s+этот\s+момент\s+|Здесь\s+).+?\b"
            + cap_name_or_role
            + r"\b.+?[а-яё]+(?:л|ла|ло|ли|лся|лась|лось|лись)\b",
            t,
        ):
            return True
        # 6. Character name + genitive or action ("взгляд героя метался")
        if re.search(
            r"\b(?:[Уу]|[Вв]згляд|[Гг]лаза|[Рр]ука|[Рр]уки|[Лл]ицо|[Бб]ешенство|[Мм]ысль)\s+"
            + cap_name_or_role
            + r"[а-яё]*\b.+?[а-яё]+(?:л|ла|ло|ли|лся|лась|лось|лись)\b",
            t,
        ):
            return True
        # 7. Begins with capitalized character name/role followed by past-tense verb
        if re.match(
            r"^"
            + cap_name_or_role
            + r"(?:,\s*[^,]+,)*\s+(?:[а-яё]+(?:\s+[а-яё]+)*?\s+)?[а-яё]+(?:л|ла|ло|ли|лся|лась|лось|лись)\b",
            t,
        ):
            if not re.match(
                r"^" + cap_name_or_role + r"[,\s]+(?:ты|вы|подожди|слушай|смотри|гляди|скажи|дай)\b",
                t,
            ):
                return True
        # 8. Third-person pronouns (Он/Она/Они/Тот/Та) with optional adverbs then past tense verbs
        if re.match(
            r"^(?:Он|Она|Они|Тот|Та)\s+(?:[а-яё]+(?:\s+[а-яё]+)*?\s+)?[а-яё]+(?:л|ла|ло|ли|лся|лась|лось|лись)\b",
            t,
        ):
            return True
        # 9. Participle / gerund action start ("Переключив режим...", "Повернув голову...")
        if re.match(r"^[А-ЯЁ][а-яё]+(?:в|вши|вшись|я|ясь)\b.*?\b(?:он|она|они|[А-ЯЁ][а-яё]+)\b", t):
            return True
        # 10. Proper character names / titles + narrative past tense actions
        if re.search(
            r"\b"
            + name_or_role
            + r"\b.*?\b(?:решил|подумал|взглянул|кивнул|заметил|посмотрел|спрыгнул|хлопнул|переглянулись|расхохотались|вытер|пояснил|справился|падал|осваивался|сумел|произнес|соврал|отложил|махнул|не\s+хотел|покрылся|расстроился|усмехнулся|улыбнулся|обрадовался|чувствовал|почувствовал|надеялся|сомневался|вздохнул|поморщился|ждал|ожидал|пришел|увидел|оглядел|понял|уткнулась|был|была|было|были|повернулся|запретили|оказался|вбежал|посасывал|крутанулся|кусал|передал|открыл|схватил|показывая|нравилась|нравился|поклясться)\b",
            t,
            re.I,
        ):
            return True
        # 11. Third-person pronouns + actions, states, or mental verbs
        if re.search(
            r"\b(?:он|она|они|его|ее|ему|ей|им|ими|того|той)\b.*?\b(?:падал|справился|удалось|осваивался|умел|считал|сумел|перевел|произнес|соврал|мечтал|набивает|думал|понимал|знал|помнил|чувствовал|было|была|был|были|стоила|уменьшалась|сражался|рухнуть|расстроился|усмехнулся|радовался|пришел|увидел|понял|собирал|укладывал|запретили|приходило|приходила)\b",
            t,
            re.I,
        ):
            return True
        # 12. External equipment / narrator formulas
        if re.search(
            r"\b(?:стрелок был мертв|динамики донесли|синих точек исчезла|подливает масла в огонь)\b",
            t,
            re.I,
        ):
            return True

        return False

    def split_embedded_author_action(
        self, text: str, speaker: str, narrator_tag: str = "NARRATOR"
    ) -> List[DialogueSplitSegment]:
        """Split Russian embedded author remarks ('[CHAR] -> [NARRATOR] -> [CHAR]')."""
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

    def split_embedded_dialogue_entries(
        self,
        entries: Sequence[Dict[str, Any]],
        character_aliases: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        """Post-process script entries to split embedded Russian author attributions/actions out of dialogue."""
        result: List[Dict[str, Any]] = []
        aliases = character_aliases or {}

        def _infer_speaker(narr_txt: str, current_spk: str) -> str:
            low = narr_txt.lower()
            for alias_key, canonical in aliases.items():
                if alias_key.lower() in low:
                    return canonical
            # Extract capitalized proper noun (excluding sentence-initial participles/gerunds ending in вшись/в/я)
            for m_prop in re.finditer(r"\b([А-ЯЁ][а-яё]{2,15})\b", narr_txt):
                cand = m_prop.group(1)
                cand_low = cand.lower()
                if re.fullmatch(ALL_TAG_VERBS_REGEX, cand_low) or cand_low.endswith(("вшись", "вши", "ясь")):
                    continue
                return aliases.get(cand.upper(), cand.upper())
            # Extract military rank / role noun if present
            m_rank = re.search(
                r"\b(майор|капитан|полковник|генерал|лейтенант|сержант|командор|адмирал|доктор|профессор|офицер)\b",
                low,
            )
            if m_rank:
                rk = m_rank.group(1).upper()
                return aliases.get(rk, rk)
            return current_spk

        for e in entries:
            spk = self.normalize_speaker_tag(e.get("speaker", "NARRATOR"), aliases)
            txt = e.get("text", "")
            instruct = e.get("instruct", "")
            if not isinstance(txt, str):
                result.append(dict(e))
                continue

            txt = re.sub(r"[\u00a0\u202f\u2007\u2060]", " ", txt)
            txt = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", txt)
            txt = re.sub(r" +", " ", txt).strip()
            if not txt:
                continue
            if spk != "NARRATOR":
                txt = re.sub(r"^[–—\-]\s*", "", txt)

            # Colon separating author intro from dialogue
            if ": " in txt and not txt.startswith("http"):
                c_p0, c_p1 = txt.split(": ", 1)
                if re.search(
                    r"\b(?:пояснил|сказал|ответил|спросил|произнес|воскликнул|добавил|прошептал|заметил)\b",
                    c_p0,
                    re.I,
                ):
                    c_p0_punct = c_p0.strip() + ":"
                    char_spk = _infer_speaker(c_p0, spk if spk != "NARRATOR" else "CHARACTER")
                    result.append({"speaker": "NARRATOR", "text": c_p0_punct, "instruct": "Neutral narration."})
                    result.append({"speaker": char_spk, "text": c_p1.strip(), "instruct": instruct or "Direct speech."})
                    continue

            if spk == "NARRATOR":
                # Pattern A1: Author action at start followed by direct speech
                m_act = re.match(
                    r"^[–—\-]?\s*([а-яё]+(?:\s+[а-яё]+)*?\s+(?:капитан|майор|дик|игорь|офицер|он|она)[^.!?]*[.!?])\s+(.+)$",
                    txt,
                    re.I,
                )
                if m_act:
                    narr_part = m_act.group(1).strip()
                    speech_part = re.sub(r"^[–—\-]\s*", "", m_act.group(2)).strip()
                    char_spk = _infer_speaker(narr_part, "CHARACTER")
                    result.append({"speaker": "NARRATOR", "text": narr_part, "instruct": "Neutral narration."})
                    result.append({"speaker": char_spk, "text": speech_part, "instruct": instruct or "Explanatory tone."})
                    continue

                # Pattern A2: Author intro at start followed by dash and dialogue
                m_intro = re.match(r"^(.+?)\s+[–—\-]\s+([А-ЯЁA-Z«\"“].+)$", txt)
                if m_intro:
                    p0, p1 = m_intro.group(1).strip(), m_intro.group(2).strip()
                    if re.search(
                        r"\b(?:хлопнул|повернулся|улыбнулся|кивнул|заметил|взглянул|пояснил|произнес|крикнул|воскликнул|вмешался|обратился|сказал|спросил)\b",
                        p0,
                        re.I,
                    ):
                        char_spk = _infer_speaker(p0, "CHARACTER")
                        result.append({"speaker": "NARRATOR", "text": clean_narr_punct(p0), "instruct": "Neutral narration."})
                        result.append({"speaker": char_spk, "text": p1, "instruct": "Direct speech."})
                        continue

                # Pattern A3: Dialogue line erroneously tagged as NARRATOR starting with dash and 1st/2nd person
                if re.match(r"^[–—\-]\s*", txt):
                    clean_txt = re.sub(r"^[–—\-]\s*", "", txt).strip()
                    if any(
                        p in f" {clean_txt.lower()} "
                        for p in [" я ", " мои ", " мне ", " меня ", " мной ", " ты ", " тебе ", " тебя ", " тобой "]
                    ):
                        prev_spk = result[-1].get("speaker") if result else "CHARACTER"
                        char_spk = prev_spk if prev_spk != "NARRATOR" else "CHARACTER"
                        result.append({"speaker": char_spk, "text": clean_txt, "instruct": instruct or "Direct speech."})
                        continue

                parts = re.split(r"\s+[–—\-]\s+", txt)
                if len(parts) == 3 and txt.strip().startswith(("–", "—", "-", "«", '"', "“")):
                    p0, p1, p2 = parts[0].strip(), parts[1].strip(), parts[2].strip()
                    p0 = re.sub(r"^[–—\-]\s*", "", p0).strip()
                    if re.search(r"\b(?:" + ALL_TAG_VERBS_REGEX + r")\b", p1, re.I):
                        char_spk = _infer_speaker(p1, "CHARACTER")
                        result.append({"speaker": char_spk, "text": p0, "instruct": "Direct speech."})
                        result.append({"speaker": "NARRATOR", "text": clean_narr_punct(p1), "instruct": "Neutral narration."})
                        result.append({"speaker": char_spk, "text": p2, "instruct": "Direct speech."})
                        continue

            if spk != "NARRATOR":
                # Pattern B0: Middle author tag inside dialogue before a dash
                m_mid = re.match(
                    r"^(.+?[.!?])\s+([А-ЯЁ][^–—\n]*?\b(?:просиял|усмехнулся|улыбнулся|вздохнул|покачал|повернулся|помрачнел|насупился|пояснил|ответил|спросил|заметил|подумал|сказал|произнес|крикнул|воскликнул|добавил|пробормотал|прошептал|проворчал|хмыкнул|кивнул|вмешался|возразил|пожал плечами|нахмурился|рассмеялся|захохотал|хохотнул|смутился|осекся)\b[^–—\n]*)\s+[–—\-]\s+([А-ЯЁ«\"“].+)$",
                    txt,
                )
                if m_mid:
                    p1_speech, mid_narr, p2_speech = (
                        m_mid.group(1).strip(),
                        m_mid.group(2).strip(),
                        m_mid.group(3).strip(),
                    )
                    result.append({"speaker": spk, "text": p1_speech, "instruct": instruct})
                    result.append({"speaker": "NARRATOR", "text": clean_narr_punct(mid_narr), "instruct": "Neutral narration."})
                    result.append({"speaker": spk, "text": p2_speech, "instruct": instruct})
                    continue

                parts = re.split(r"\s+[–—\-]\s+", txt)
                if len(parts) >= 3:
                    d1, n, d2 = parts[0].strip(), parts[1].strip(), " – ".join(parts[2:]).strip()
                    if re.search(r"\b(?:" + ALL_TAG_VERBS_REGEX + r")\b", n, re.I):
                        actual_spk = _infer_speaker(n, spk)
                        result.append({"speaker": actual_spk, "text": d1, "instruct": instruct})
                        result.append({"speaker": "NARRATOR", "text": clean_narr_punct(n), "instruct": "Neutral narration."})
                        result.append({"speaker": actual_spk, "text": d2, "instruct": instruct})
                        continue
                elif len(parts) == 2:
                    p0, p1 = parts[0].strip(), parts[1].strip()
                    if re.search(r"\b(?:" + ALL_TAG_VERBS_REGEX + r")\b", p0, re.I) and not any(
                        pr in f" {p0.lower()} " for pr in [" я ", " ты ", " вы "]
                    ):
                        result.append({"speaker": "NARRATOR", "text": clean_narr_punct(p0), "instruct": "Neutral narration."})
                        result.append({"speaker": spk, "text": p1, "instruct": instruct})
                        continue
                    if re.search(r"\b(?:" + ALL_TAG_VERBS_REGEX + r")\b", p1, re.I):
                        actual_spk = _infer_speaker(p1, spk)
                        p0_clean = p0.rstrip(",; ")
                        if not p0_clean.endswith((".", "!", "?")):
                            p0_clean += "."
                        result.append({"speaker": actual_spk, "text": p0_clean, "instruct": instruct})
                        result.append({"speaker": "NARRATOR", "text": clean_narr_punct(p1), "instruct": "Neutral narration."})
                        continue

                m_trail = re.search(r"^(.+?)[,.]?\s+[–—\-]\s+((?:" + ALL_TAG_VERBS_REGEX + r")\b.+)$", txt, re.I)
                if m_trail:
                    d_part = m_trail.group(1).strip()
                    tag_part = m_trail.group(2).strip()
                    actual_spk = _infer_speaker(tag_part, spk)
                    d_part_clean = d_part.rstrip(",; ")
                    if not d_part_clean.endswith((".", "!", "?")):
                        d_part_clean += "."
                    result.append({"speaker": actual_spk, "text": d_part_clean, "instruct": instruct})
                    result.append({"speaker": "NARRATOR", "text": clean_narr_punct(tag_part), "instruct": "Neutral narration."})
                    continue

            result.append({"speaker": spk, "text": txt, "instruct": instruct})
        return result

    def has_third_person_self_mention(self, text: str, speaker_name: str) -> bool:
        """Detect if a character chunk mentions the speaker's own name in 3rd-person narrative context."""
        clean_name = speaker_name.strip()
        if not clean_name or clean_name.upper() in self.narrator_aliases:
            return False
        # Exclude self-introductions ("Меня зовут Иван", "Я — капитан", "Говорит диспетчер")
        if re.search(r"\b(меня зовут|говорит|это я|то есть|это\s+\w+|я\s*[—–-])\b", text, flags=re.IGNORECASE):
            return False
        pattern = rf"\b{re.escape(clean_name)}(?:а|у|ом|е|ой|и|ы)?\b"
        if not re.search(pattern, text, flags=re.IGNORECASE):
            return False
        return self.is_third_person_narration(text, known_names=[clean_name])

    def has_broken_narration_punctuation(self, text: str) -> bool:
        """Detect broken Russian dash/quote splices (e.g. ', – сказал', '——', '– –', '«— »')."""
        t = text.strip()
        if not t:
            return False
        if re.search(r"([—–]{2,}|[—–]\s+[—–]|«\s*[—–]\s*»|,\s*,)", t):
            return True
        if re.search(r",\s+[–—]\s+[а-яё]", t):
            dashes = re.findall(r"(?:^|\s)[–—](?:\s|$)", t)
            if len(dashes) == 1:
                return True
        return False

    def find_mixed_script_tokens(self, text: str) -> List[str]:
        """Return tokens that mix Cyrillic and Latin letters in the same word (e.g. 'дженнings')."""
        if not text:
            return []
        pattern = re.compile(
            r"\b(?=[A-Za-zА-Яа-яЁё]*[А-Яа-яЁё])(?=[A-Za-zА-Яа-яЁё]*[A-Za-z])[A-Za-zА-Яа-яЁё]+\b"
        )
        return pattern.findall(text)

    def strip_honorifics_for_entity_match(self, name: str) -> str:
        """Strip Russian military/civilian titles and fold phonetic vowels for entity parity checks."""
        low = name.strip().lower()
        low = re.sub(
            r"\b(полковник|майор|капитан|лейтенант|сержант|генерал|адмирал|командор|"
            r"доктор|профессор|гражданин|господин|госпожа|товарищ|мистер|миссис|мисс|офицер)\b",
            " ",
            low,
        )
        low = re.sub(r"[^а-яёa-z0-9]+", " ", low).strip()
        return low


def get_language_pack() -> LanguagePack:
    """Factory entrypoint called by pergamon.languages.load_language_pack('ru')."""
    return RussianLanguagePack()

