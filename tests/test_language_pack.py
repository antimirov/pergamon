"""Unit tests for dynamic LanguagePack loading (Russian & English) and linguistic rules."""

import unittest

from pergamon.languages import load_language_pack


class TestLanguagePack(unittest.TestCase):
    def test_load_russian_and_english_packs(self) -> None:
        ru = load_language_pack("ru")
        en = load_language_pack("en")
        self.assertEqual(ru.metadata.iso639_1, "ru")
        self.assertEqual(en.metadata.iso639_1, "en")
        self.assertEqual(
            ru.format_spoken_chapter_heading(10, "Долгая дорога домой"),
            "Глава десятая. Долгая дорога домой.",
        )
        self.assertEqual(
            en.format_spoken_chapter_heading(10, "The Long Way Home"),
            "Chapter 10. The Long Way Home.",
        )
        self.assertTrue(ru.is_dialogue_paragraph("— Привет, — сказал он."))
        self.assertTrue(en.is_dialogue_paragraph('"Hello," he said.'))

    def test_russian_latin_yo_and_homograph_stress(self) -> None:
        ru = load_language_pack("ru")
        self.assertEqual(
            ru.normalize_prosody_punctuation("истребитель GF135X004 в секторе HB-15"),
            "истребитель Джи-Эф сто тридцать пять Икс ноль ноль четыре в секторе Эйч-Би пятнадцать",
        )
        self.assertEqual(
            ru.normalize_prosody_punctuation("Ты все еще стоишь у пульта и смотришь на кодовый замок..."),
            "Ты всё ещё стоишь у пУльта и смотришь на кодовый замОк…",
        )

    def test_russian_embedded_author_action_split(self) -> None:
        ru = load_language_pack("ru")
        segments = ru.split_embedded_author_action(
            "Держи. – протянула Анни мужу цилиндрик – Последняя.",
            speaker="АНИ",
        )
        self.assertEqual(len(segments), 3)
        self.assertEqual(segments[0].speaker, "АНИ")
        self.assertEqual(segments[0].text, "Держи.")
        self.assertEqual(segments[1].speaker, "NARRATOR")
        self.assertTrue(segments[1].is_narrator_interjection)
        self.assertEqual(segments[2].speaker, "АНИ")
        self.assertEqual(segments[2].text, "Последняя.")

    def test_russian_third_person_self_mention_guard(self) -> None:
        ru = load_language_pack("ru")
        self.assertTrue(
            ru.has_third_person_self_mention(
                "Однако сейчас Дик чувствовал под ногами мягкую землю.", "ДИК"
            )
        )
        self.assertFalse(
            ru.has_third_person_self_mention(
                "Говорит полковник Рейкер, вызываю эсминец Федерации!", "РЕЙКЕР"
            )
        )
        self.assertFalse(
            ru.has_third_person_self_mention(
                "Ричард Старк... то есть Дик, конечно.", "ДИК"
            )
        )

    def test_russian_12_rule_third_person_narration_detector(self) -> None:
        ru = load_language_pack("ru")
        # Positive 3rd-person cases across grammar rules
        self.assertTrue(ru.is_third_person_narration("Сам Дик не только не расстроился, но и обрадовался."))
        self.assertTrue(ru.is_third_person_narration("Дик про себя усмехнулся."))
        self.assertTrue(ru.is_third_person_narration("Элен было безразлично все происходящее."))
        self.assertTrue(ru.is_third_person_narration("В кают-компанию вбежал диспетчер с вытаращенными глазами."))
        self.assertTrue(ru.is_third_person_narration("Почти к концу третьего часа Дик начал сомневаться."))
        self.assertTrue(ru.is_third_person_narration("Взгляд Дика метался по экранам."))
        self.assertTrue(ru.is_third_person_narration("Дик, понявший замысел командира, занял место пилота."))
        self.assertTrue(ru.is_third_person_narration("Он медленно повернулся к выходу."))
        self.assertTrue(ru.is_third_person_narration("Переключив режим, он увидел цель."))

        # Negative cases (actual 1st/2nd person dialogue or vocative address)
        self.assertFalse(ru.is_third_person_narration("Дик, подожди меня у шлюза!"))
        self.assertFalse(ru.is_third_person_narration("Я видел, как майор вошел в рубку."))
        self.assertFalse(ru.is_third_person_narration("Ваша задача — довести корабль до базы."))

    def test_russian_multi_pattern_dialogue_entries_splitter(self) -> None:
        ru = load_language_pack("ru")
        raw = [
            {
                "speaker": "NARRATOR",
                "text": "Отсмеявшись, Игорь пояснил: А так утят плавать учат.",
                "instruct": "",
            },
            {
                "speaker": "ДИК",
                "text": "Я согласен, – вздохнул майор, поглядывая на часы.",
                "instruct": "Calm tone.",
            },
            {
                "speaker": "СЕРГЕЕВ",
                "text": "А то! Сергеев просиял – Ладно, спасибо, Франсиско.",
                "instruct": "Cheerful.",
            },
        ]
        split = ru.split_embedded_dialogue_entries(raw)
        self.assertEqual(len(split), 7)
        self.assertEqual(split[0]["speaker"], "NARRATOR")
        self.assertEqual(split[0]["text"], "Отсмеявшись, Игорь пояснил:")
        self.assertEqual(split[1]["speaker"], "ИГОРЬ")
        self.assertEqual(split[1]["text"], "А так утят плавать учат.")
        self.assertEqual(split[2]["speaker"], "МАЙОР")
        self.assertEqual(split[2]["text"], "Я согласен.")
        self.assertEqual(split[3]["speaker"], "NARRATOR")
        self.assertEqual(split[3]["text"], "вздохнул майор, поглядывая на часы.")
        self.assertEqual(split[4]["speaker"], "СЕРГЕЕВ")
        self.assertEqual(split[5]["speaker"], "NARRATOR")
        self.assertEqual(split[6]["speaker"], "СЕРГЕЕВ")

    def test_year_expansion_non_numbered_headings_and_homoglyphs(self) -> None:
        ru = load_language_pack("ru")
        self.assertEqual(
            ru.format_spoken_chapter_heading(1, "Абитуриент: 2250"),
            "Глава первая. Абитуриент: две тысячи двести пятидесятый год.",
        )
        self.assertEqual(
            ru.format_spoken_chapter_heading(4, "Сержант: 2254"),
            "Глава четвертая. Сержант: две тысячи двести пятьдесят четвёртый год.",
        )
        self.assertEqual(
            ru.format_spoken_chapter_heading(42, "Заключение"),
            "Заключение.",
        )
        self.assertEqual(
            ru.format_spoken_chapter_heading(43, "Краткий справочник технических терминов"),
            "Краткий справочник технических терминов.",
        )
        # Visual Cyrillic 'Н' + Latin 'ARRATOR' -> 'NARRATOR'
        self.assertEqual(ru.normalize_speaker_tag("НARRATOR"), "NARRATOR")
        self.assertEqual(ru.slugify_title("Долгая дорога домой", 10), "dolgaya_doroga_domoy")
        self.assertTrue(ru.is_scene_break("[Документ: Сводка разведки]"))
        self.assertTrue(ru.is_scene_break("***"))

    def test_russian_yo_collocations_and_idioms(self) -> None:
        ru = load_language_pack("ru")
        self.assertEqual(
            ru.normalize_yo("Они патрулировали пространство днем и ночью."),
            "Они патрулировали пространство днём\u00A0и\u00A0ночью.",
        )
        self.assertEqual(
            ru.normalize_yo("Он остался ни при чем."),
            "Он остался ни\u00A0при\u00A0чём.",
        )
        self.assertEqual(
            ru.normalize_yo("Они шли бок о бок."),
            "Они шли бок\u00A0о\u00A0бок.",
        )
        self.assertEqual(
            ru.normalize_yo("тяжелый наемник вытер слезы"),
            "тяжёлый наёмник вытер слёзы",
        )
        self.assertEqual(
            ru.normalize_yo("мы остались вдвоем на звездном корабле"),
            "мы остались вдвоём на звёздном корабле",
        )

    def test_russian_full_yofication_and_stress_modes(self) -> None:
        ru = load_language_pack("ru")
        # Unambiguous -ённо/-ённый participles and high-frequency ё words
        self.assertEqual(
            ru.normalize_yo("Отец недоуменно и удивленно смотрел, как он пришел и произнес слово."),
            "Отец недоумённо и удивлённо смотрел, как он пришёл и произнёс слово.",
        )
        # Must NOT corrupt е-stems like 'вынужденно' or 'уверенно'
        self.assertEqual(
            ru.normalize_yo("Он вынужденно и уверенно кивнул."),
            "Он вынужденно и уверенно кивнул.",
        )
        # Stress mode: off vs homographs vs full (acute & upper)
        sample = "Отец недоуменно смотрел у пульта на прозрачность."
        out_off = ru.normalize_prosody_punctuation(sample, stress_mode="off")
        self.assertIn("недоумённо", out_off)
        self.assertIn("у пульта", out_off)

        out_hom = ru.normalize_prosody_punctuation(sample, stress_mode="homographs")
        self.assertIn("у пУльта", out_hom)

        out_full_acute = ru.normalize_prosody_punctuation(sample, stress_mode="full", stress_style="acute")
        self.assertIn("смотре́л", out_full_acute)
        self.assertIn("прозра́чность", out_full_acute)

        out_full_upper = ru.normalize_prosody_punctuation(sample, stress_mode="full", stress_style="upper")
        self.assertIn("смотрЕл", out_full_upper)
        self.assertIn("прозрАчность", out_full_upper)


if __name__ == "__main__":
    unittest.main()

