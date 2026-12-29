"""Unambiguous Russian ё-fication rules and optional full-word stress preprocessing.

Provides:
1. `restore_russian_yo(text)`: fast, zero-dependency restoration of unambiguous Russian `ё`
   across high-frequency vocabulary, `-ённо/-ённый` participles/adverbs (e.g. `недоумённо`),
   prefixed motion/carry verbs (`пришёл`, `произнёс`, `прочёл`), and fixed idioms.
2. `apply_russian_stress(text, mode="homographs", style="acute")`:
   - `mode="off"`: returns text unchanged.
   - `mode="homographs"`: applies contextual Russian homograph rules (`у пУльта`, `кодовый замОк`).
   - `mode="full"`: uses optional `ruaccent` (`RUAccent`) when installed to place stress on every
     multi-syllable word before TTS, falling back cleanly to built-in unambiguous stress rules.
"""

from __future__ import annotations

import re
from typing import Callable, Dict, List, Optional, Tuple, Union

# 100% unambiguous Russian -ённ- participle/adverb stems (never includes е-stems like вынужденн/уверенн/откровенн)
UNAMBIGUOUS_YONN_STEMS: Tuple[str, ...] = (
    "недоуменн",
    "удивленн",
    "изумленн",
    "ошеломленн",
    "смущенн",
    "обреченн",
    "возмущенн",
    "напряженн",
    "приглушенн",
    "потрясенн",
    "удовлетворенн",
    "восхищенн",
    "оживленн",
    "убежденн",
    "утомленн",
    "отстраненн",
    "озлобленн",
    "разъяренн",
    "раскаленн",
    "обнаженн",
    "вооруженн",
    "пораженн",
    "зараженн",
    "искаженн",
    "окруженн",
    "погруженн",
    "приближенн",
    "отдаленн",
    "уничтоженн",
    "сожженн",
    "спасенн",
    "обретенн",
    "завороженн",
    "заряженн",
    "затрудненн",
    "изнуренн",
    "искореженн",
    "истощенн",
    "накаленн",
    "настороженн",
    "облегченн",
    "объединенн",
    "ограниченн",
    "одушевленн",
    "окрыленн",
    "ослепленн",
    "осужденн",
    "отвлеченн",
    "побежденн",
    "поврежденн",
    "подчиненн",
    "посвященн",
    "превращенн",
    "предупрежденн",
    "привлеченн",
    "приведенн",
    "принесенн",
    "принужденн",
    "проведенн",
    "произнесенн",
    "пронзенн",
    "разведенн",
    "разделенн",
    "размещенн",
    "разрешенн",
    "растворенн",
    "рожденн",
    "сбереженн",
    "сведенн",
    "смягченн",
    "совмещенн",
    "сокращенн",
    "сохраненн",
    "сплоченн",
    "увлеченн",
    "удаленн",
    "укрепленн",
    "уменьшенн",
    "устремленн",
    "утонченн",
    "утвержденн",
    "учтенн",
)

# Exact-word / stem unambiguous ё replacements (case-preserving)
UNAMBIGUOUS_YO_EXACT: Dict[str, str] = {
    "еще": "ещё",
    "вдвоем": "вдвоём",
    "втроем": "втроём",
    "вперед": "вперёд",
    "причем": "причём",
    "почем": "почём",
    "пришел": "пришёл",
    "пошел": "пошёл",
    "нашел": "нашёл",
    "ушел": "ушёл",
    "прошел": "прошёл",
    "дошел": "дошёл",
    "вошел": "вошёл",
    "сошел": "сошёл",
    "перешел": "перешёл",
    "обошел": "обошёл",
    "произнес": "произнёс",
    "принес": "принёс",
    "унес": "унёс",
    "нанес": "нанёс",
    "внес": "внёс",
    "перенес": "перенёс",
    "занес": "занёс",
    "прочел": "прочёл",
    "учел": "учёл",
    "счел": "счёл",
    "перевел": "перевёл",
    "привел": "привёл",
    "увел": "увёл",
    "завел": "завёл",
    "провел": "провёл",
    "навел": "навёл",
    "отвел": "отвёл",
    "свел": "свёл",
    "обрел": "обрёл",
    "черт": "чёрт",
    "черта": "чёрта",
    "черту": "чёрту",
    "чертом": "чёртом",
    "черте": "чёрте",
    "черты": "чёрты",
    "щеки": "щёки",
    "щек": "щёк",
    "щекам": "щёкам",
    "щеками": "щёками",
    "щеках": "щёках",
}

UNAMBIGUOUS_YO_PREFIX_RULES: List[Tuple[str, str]] = [
    (r"\bслез(ами|ах|ы|ам)\b", r"слёз\1"),
    (r"\bзвездн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"звёздн\1"),
    (r"\bтяжел(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"тяжёл\1"),
    (r"\bчерн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"чёрн\1"),
    (r"\bтемн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"тёмн\1"),
    (r"\bжестк(ий|ая|ое|ие|ого|ой|ому|им|их|ую|ом|о)\b", r"жёстк\1"),
    (r"\bчетк(ий|ая|ое|ие|ого|ой|ому|им|их|ую|ом|о)\b", r"чётк\1"),
    (r"\bлегк(ий|ая|ое|ие|ого|ой|ому|им|их|ую|ом|о)\b", r"лёгк\1"),
    (r"\bмертв(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"мёртв\1"),
    (r"\bтверд(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом|о)\b", r"твёрд\1"),
    (r"\bжелт(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"жёлт\1"),
    (r"\bзелен(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"зелён\1"),
    (r"\bтепл(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"тёпл\1"),
    (r"\bвесел(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"весёл\1"),
    (r"\bдалек(ий|ая|ое|ие|ого|ой|ому|им|их|ую|ом)\b", r"далёк\1"),
    (r"\bдешев(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"дешёв\1"),
    (r"\bсерьезн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом|о)\b", r"серьёзн\1"),
    (r"\bнадежн(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом|о)\b", r"надёжн\1"),
    (r"\bчертов(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом|ски|щина)?\b", r"чёртов\1"),
    (r"\bпестр(ый|ая|ое|ые|ого|ой|ому|ым|ых|ую|ом)\b", r"пёстр\1"),
    (r"\bнаемник(а|у|ом|е|и|ов|ам|ами|ах)?\b", r"наёмник\1"),
    (r"\bсамолет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"самолёт\1"),
    (r"\bвертолет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"вертолёт\1"),
    (r"\bпулемет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"пулемёт\1"),
    (r"\bзвездолет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"звездолёт\1"),
    (r"\bколес(а|у|ом|е|ами|ах)\b", r"колёс\1"),
    (r"\bшепот(а|у|ом|е)?\b", r"шёпот\1"),
    (r"\bщелк(нул|нула|нуло|нули|ая|ать|ок|ка|ку|ком|ки)?\b", r"щёлк\1"),
    (r"\bприем(а|у|ом|е|ы|ов|ам|ами|ах|ник|ника|нике|ником)?\b", r"приём\1"),
    (r"\bобъем(а|у|ом|е|ы|ов|ам|ами|ах|ный|ная|ное|ные)?\b", r"объём\1"),
    (r"\bподъем(а|у|ом|е|ы|ов|ам|ами|ах|ник|ника)?\b", r"подъём\1"),
    (r"\bразъем(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"разъём\1"),
    (r"\bполет(а|у|ом|е|ы|ов|ам|ами|ах|ный|ная|ное|ные)?\b", r"полёт\1"),
    (r"\bвзлет(а|у|ом|е|ы|ов|ам|ами|ах|ный|ная|ное|ные)?\b", r"взлёт\1"),
    (r"\bналет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"налёт\1"),
    (r"\bперелет(а|у|ом|е|ы|ов|ам|ами|ах)?\b", r"перелёт\1"),
    (r"\bрасчет(а|у|ом|е|ы|ов|ам|ами|ах|ный|ная|ное|ные)?\b", r"расчёт\1"),
    (r"\bотчет(а|у|ом|е|ы|ов|ам|ами|ах|ный|ная|ное|ные)?\b", r"отчёт\1"),
    (r"\bсчет(а|у|ом|е|ы|ов|ам|ами|ах|чик|чика)?\b", r"счёт\1"),
    (r"\bучет(а|у|ом|е)?\b", r"учёт\1"),
    (r"\bпочет(а|у|ом|е|ный|ная|ное|ные)?\b", r"почёт\1"),
    (r"\bзачет(а|у|ом|е|ы|ов)?\b", r"зачёт\1"),
    (r"\bдернул(а|о|и|ся|ась|ось|ись)?\b", r"дёрнул\1"),
    (r"\bрешетк(а|и|е|у|ой|ою|ам|ами|ах)\b", r"решётк\1"),
    (r"\bприческ(а|и|е|у|ой|ою|ам|ами|ах)\b", r"причёск\1"),
    (r"\bрасческ(а|и|е|у|ой|ою|ам|ами|ах)\b", r"расчёск\1"),
]

_YONN_RE = re.compile(
    r"\b(" + "|".join(UNAMBIGUOUS_YONN_STEMS) + r")([а-яё]+)\b",
    flags=re.IGNORECASE,
)
_EXACT_YO_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(UNAMBIGUOUS_YO_EXACT, key=len, reverse=True)) + r")\b",
    flags=re.IGNORECASE,
)

# Built-in fallback full-stress table for common Russian words when optional `ruaccent` is not installed
_BUILTIN_STRESS_MAP: Dict[str, str] = {
    "недоумённо": "недоумённо",
    "смотрел": "смотре́л",
    "смотрела": "смотре́ла",
    "смотрели": "смотре́ли",
    "сказал": "сказа́л",
    "сказала": "сказа́ла",
    "ответил": "отве́тил",
    "ответила": "отве́тила",
    "спросил": "спроси́л",
    "спросила": "спроси́ла",
    "подумал": "поду́мал",
    "подумала": "поду́мала",
    "повернулся": "поверну́лся",
    "повернулась": "поверну́лась",
    "улыбнулся": "улыбну́лся",
    "улыбнулась": "улыбну́лась",
    "усмехнулся": "усмехну́лся",
    "усмехнулась": "усмехну́лась",
    "вздохнул": "вздохну́л",
    "вздохнула": "вздохну́ла",
    "прошептал": "прошепта́л",
    "прошептала": "прошепта́ла",
    "крикнул": "кри́кнул",
    "крикнула": "кри́кнула",
    "понимаю": "понима́ю",
    "понимаешь": "понима́ешь",
    "понимает": "понима́ет",
    "прозрачность": "прозра́чность",
    "протирая": "протира́я",
    "салфетки": "салфе́тки",
    "шестнадцатый": "шестна́дцатый",
    "полностью": "по́лностью",
    "потеряли": "потеря́ли",
}

_RUACCENT_INSTANCE: Optional[object] = None
_RUACCENT_CHECKED: bool = False


def _preserve_case(orig: str, replacement: str) -> str:
    if orig.isupper():
        return replacement.upper()
    if orig and orig[0].isupper():
        return replacement[0].upper() + replacement[1:]
    return replacement


def _replace_yonn(match: re.Match[str]) -> str:
    stem = match.group(1)
    suffix = match.group(2)
    # Replace the last 'е' (or 'Е') in stem with 'ё' (or 'Ё')
    idx = stem.lower().rfind("е")
    if idx == -1:
        return match.group(0)
    yo_char = "Ё" if stem[idx].isupper() else "ё"
    return stem[:idx] + yo_char + stem[idx + 1 :] + suffix


def restore_russian_yo(text: str) -> str:
    """Restore contextual and unambiguous Russian `ё`, including all `-ённо/-ённый` forms."""
    if not text:
        return text

    # 1. Fixed idioms and paired collocations (with non-breaking ties)
    idiom_replacements = [
        (r"\bднем\s+и\s+ночью\b", "днём\u00A0и\u00A0ночью"),
        (r"\bночью\s+и\s+днем\b", "ночью\u00A0и\u00A0днём"),
        (r"\bДнем\s+и\s+ночью\b", "Днём\u00A0и\u00A0ночью"),
        (r"\bНочью\s+и\s+днем\b", "Ночью\u00A0и\u00A0днём"),
        (r"\bни\s+при\s+чем\b", "ни\u00A0при\u00A0чём"),
        (r"\bНи\s+при\s+чем\b", "Ни\u00A0при\u00A0чём"),
        (r"\bни\s+о\s+чем\b", "ни\u00A0о\u00A0чём"),
        (r"\bНи\s+о\s+чем\b", "Ни\u00A0о\u00A0чём"),
        (r"\bо\s+чем\b", "о\u00A0чём"),
        (r"\bО\s+чем\b", "О\u00A0чём"),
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

    # 2. Contextual 'всё' + verb / comparative / closing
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
    text = re.sub(
        r"\b(вот и|ну и)\s+все(?=[.,!?…—\s]|$)",
        r"\1 всё",
        text,
        flags=re.IGNORECASE,
    )

    # 3. Unambiguous -ённо / -ённый participles & adverbs (e.g. недоумённо)
    text = _YONN_RE.sub(_replace_yonn, text)

    # 4. Exact unambiguous ё words
    text = _EXACT_YO_RE.sub(
        lambda m: _preserve_case(m.group(0), UNAMBIGUOUS_YO_EXACT[m.group(0).lower()]),
        text,
    )

    # 5. Unambiguous prefix/inflection ё rules (case-preserving)
    for pat, rep in UNAMBIGUOUS_YO_PREFIX_RULES:
        def _apply_pref(match: re.Match[str], r_tpl: str = rep) -> str:
            expanded = match.expand(r_tpl)
            return _preserve_case(match.group(0), expanded)

        text = re.sub(pat, _apply_pref, text, flags=re.IGNORECASE)

    return text


def _get_optional_ruaccent():
    """Lazily load optional `ruaccent.RUAccent` if installed in the environment."""
    global _RUACCENT_INSTANCE, _RUACCENT_CHECKED
    if _RUACCENT_CHECKED:
        return _RUACCENT_INSTANCE
    _RUACCENT_CHECKED = True
    try:
        from ruaccent import RUAccent  # type: ignore[import-not-found]

        accentizer = RUAccent()
        accentizer.load(omograph_model_size="turbo", use_dictionary=True)
        _RUACCENT_INSTANCE = accentizer
    except Exception:
        _RUACCENT_INSTANCE = None
    return _RUACCENT_INSTANCE


def _convert_plus_stress(text: str, style: str = "acute") -> str:
    """Convert `ruaccent` `+vowel` notation into combining acute (`\u0301`) or uppercase vowel."""
    if style == "upper":
        return re.sub(r"\+([а-яёА-ЯЁ])", lambda m: m.group(1).upper(), text)
    return re.sub(r"\+([а-яёА-ЯЁ])", lambda m: m.group(1) + "\u0301", text)


def apply_russian_stress(
    text: str,
    homograph_rules: List[Tuple[str, Union[str, Callable[[re.Match[str]], str]]]],
    mode: str = "homographs",
    style: str = "acute",
) -> str:
    """Apply pre-TTS Russian stress preprocessing (`off`, `homographs`, or `full`)."""
    normalized_mode = (mode or "homographs").strip().lower()
    if normalized_mode == "off" or not text:
        return text

    for pat, replacement in homograph_rules:
        text = re.sub(pat, replacement, text, flags=re.IGNORECASE)

    if normalized_mode != "full":
        return text

    accentizer = _get_optional_ruaccent()
    if accentizer is not None:
        try:
            plus_marked = accentizer.process_all(text)
            return _convert_plus_stress(plus_marked, style=style)
        except Exception:
            pass

    # Zero-dependency fallback: mark unambiguous built-in vocabulary with chosen style
    def _mark_word(m: re.Match[str]) -> str:
        word = m.group(0)
        low = word.lower()
        if "\u0301" in word or "ё" in low:
            return word
        stressed = _BUILTIN_STRESS_MAP.get(low)
        if not stressed:
            return word
        if style == "upper":
            stressed = re.sub(r"([а-яё])\u0301", lambda sm: sm.group(1).upper(), stressed)
        return _preserve_case(word, stressed)

    return re.sub(r"\b[А-Яа-яЁё]{4,}\b", _mark_word, text)
