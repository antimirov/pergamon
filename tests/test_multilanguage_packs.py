"""Unit tests for Ukrainian (uk), French (fr), Polish (pl), and German (de) language packs."""

from __future__ import annotations

from pergamon.languages import list_supported_languages, load_language_pack
from pergamon.pipeline.ingest import detect_dominant_language


def test_list_supported_languages():
    assert list_supported_languages() == ["en", "uk", "fr", "pl", "de", "ru"]


def test_ukrainian_language_pack():
    uk = load_language_pack("uk")
    assert uk.metadata.iso639_1 == "uk"
    assert load_language_pack("ukr").metadata.iso639_1 == "uk"
    assert uk.format_spoken_chapter_heading(10, "Довга дорога додому") == "Розділ десятий. Довга дорога додому."
    assert uk.format_spoken_chapter_heading(0, "Пролог") == "Пролог."
    assert uk.slugify_title("Довга дорога додому", 10) == "dovha_doroha_dodomu"
    assert uk.is_dialogue_paragraph("— Привіт, — сказав він.")
    assert uk.normalize_prosody_punctuation("м. Київ, 15%...") == "місто Київ, 15 відсотків…"
    segs = uk.split_embedded_author_action("Тримай. – усміхнулась вона – Останнє.", speaker="ОЛЕНА")
    assert [s.speaker for s in segs] == ["ОЛЕНА", "NARRATOR", "ОЛЕНА"]
    assert uk.find_mixed_script_tokens("офіцer та інженер") == ["офіцer"]
    assert uk.has_broken_narration_punctuation("Привіт, – сказав він.")
    assert uk.strip_honorifics_for_entity_match("Полковник Коваленко") == "коваленко"
    assert uk.has_third_person_self_mention("Тарас мовчки стояв біля вікна.", "ТАРАС")
    assert not uk.has_third_person_self_mention("Мене звати Тарас.", "ТАРАС")
    assert detect_dominant_language("Це довгий український текст із літерами і, ї, є та ґ для перевірки.") == "uk"


def test_french_language_pack():
    fr = load_language_pack("fr")
    assert fr.metadata.iso639_1 == "fr"
    assert load_language_pack("fra").metadata.iso639_1 == "fr"
    assert fr.format_spoken_chapter_heading(10, "Le long chemin du retour") == "Chapitre 10. Le long chemin du retour."
    assert fr.format_spoken_chapter_heading(0, "Prologue") == "Prologue."
    assert fr.slugify_title("Été à Paris — Cœur", 3) == "ete_a_paris_coeur"
    assert fr.is_dialogue_paragraph("« Bonjour ! »")
    assert fr.is_dialogue_paragraph("— Allons-y.")
    norm = fr.normalize_prosody_punctuation("M. Dupont a dit: «Bonjour!» à 12:30.")
    assert "Monsieur Dupont" in norm
    assert "\u00A0:" in norm
    assert "«\u00A0Bonjour\u00A0!\u00A0»" in norm
    assert "12:30" in norm  # Must not split clock timestamps with NBSP
    assert fr.strip_honorifics_for_entity_match("Capitaine Moreau") == "moreau"
    assert fr.has_third_person_self_mention("Jean regardait la mer.", "JEAN")
    assert not fr.has_third_person_self_mention("Je m'appelle Jean.", "JEAN")
    assert detect_dominant_language("C'est une longue journée dans les rues de Paris avec des amis été café.") == "fr"


def test_polish_language_pack():
    pl = load_language_pack("pl")
    assert pl.metadata.iso639_1 == "pl"
    assert load_language_pack("pol").metadata.iso639_1 == "pl"
    assert pl.format_spoken_chapter_heading(10, "Długa droga do domu") == "Rozdział dziesiąty. Długa droga do domu."
    assert pl.format_spoken_chapter_heading(21, "Powrót") == "Rozdział dwudziesty pierwszy. Powrót."
    assert pl.slugify_title("Łódź w żółtym słońcu", 5) == "lodz_w_zoltym_sloncu"
    assert pl.is_dialogue_paragraph("— Cześć! — zawołał.")
    norm = pl.normalize_prosody_punctuation("kpt. Nowak ma 20%...")
    assert "kapitan Nowak" in norm and "procent" in norm
    assert pl.has_broken_narration_punctuation("Cześć, – powiedział.")
    assert pl.strip_honorifics_for_entity_match("Pułkownik Kowalski") == "kowalski"
    assert pl.has_third_person_self_mention("Marek stał przy oknie.", "MAREK")
    assert not pl.has_third_person_self_mention("Nazywam się Marek.", "MAREK")
    assert detect_dominant_language("To jest długi tekst po polsku z wieloma polskimi znakami ą, ć, ę, ł, ń, ś, ź, ż.") == "pl"


def test_german_language_pack():
    de = load_language_pack("de")
    assert de.metadata.iso639_1 == "de"
    assert load_language_pack("deu").metadata.iso639_1 == "de"
    assert de.format_spoken_chapter_heading(10, "Der lange Weg nach Hause") == "Kapitel 10. Der lange Weg nach Hause."
    assert de.format_spoken_chapter_heading(0, "Prolog") == "Prolog."
    assert de.slugify_title("Straße über den Brücken", 7) == "strasse_ueber_den_bruecken"
    assert de.is_dialogue_paragraph("„Guten Morgen!“")
    assert de.is_dialogue_paragraph("»Kommst du mit?«")
    norm = de.normalize_prosody_punctuation("Dr. Müller sagt z.B. 50% & 20€.")
    assert "Doktor Müller" in norm and "zum Beispiel" in norm and "Prozent" in norm and "Euro" in norm
    quoted = de.extract_quoted_dialogue_candidates("Er rief „Wir müssen sofort starten!“ und rannte los.")
    assert quoted == ["Wir müssen sofort starten!"]
    assert de.strip_honorifics_for_entity_match("Hauptmann Weber") == "weber"
    assert de.has_third_person_self_mention("Hans öffnete das schwere Tor.", "HANS")
    assert not de.has_third_person_self_mention("Ich heiße Hans.", "HANS")
    assert detect_dominant_language("Das ist ein großer Text und die Straße ist nicht weit über den Fluss.") == "de"


def test_lexicon_applies_across_non_russian_packs_and_audition_pitch_flag(tmp_path):
    import io
    import json
    from contextlib import redirect_stdout
    from pergamon.cli import main as cli_main
    from pergamon.pipeline.casting import CastRegistry, CharacterEntity, VoiceProfile
    from pergamon.workspace import SessionRegistry

    lex = tmp_path / "lexicon.json"
    lex.write_text(
        json.dumps(
            {
                "terms": {
                    "kaelen": {
                        "pattern": r"\bkaelen\b",
                        "stressed": "KAY-len",
                        "user_verified": True,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    for code in ("en", "uk", "fr", "pl", "de"):
        pack = load_language_pack(code)
        out = pack.normalize_prosody_punctuation("Kaelen arrived.", lexicon_path=lex)
        assert "KAY-len" in out

    # Verify CLI `cast audition --pitch` forwards pitch_semitones and uses language-appropriate fallback
    reg_file = tmp_path / "reg.json"
    reg = SessionRegistry(registry_file=reg_file, default_sessions_root=tmp_path / "sessions")
    ws = reg.create_session("demo", "Demo", "Author", language="uk", session_id="demo-uk")
    cast = CastRegistry()
    cast.add_entity(CharacterEntity(entity_id="taras", canonical_name="ТАРАС", voice=VoiceProfile(voice_id="Orus")))
    cast.save(ws.cast_file)

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli_main([
            "--registry-file", str(reg_file),
            "cast", "audition", "-s", "demo-uk",
            "--entity", "taras", "--voices", "Orus", "--pitch", "-1.5", "--json",
        ])
    assert rc == 0
    items = json.loads(buf.getvalue())
    assert len(items) == 1
    assert "-1.5st" in items[0]["markdown_link"]
    assert "Тестова репліка" in items[0]["sample_text"]
