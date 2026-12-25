"""Unit tests for Stage 1-2: Script Segmentation, JSON Repair, FB2 Ingest, and Lexicon Management."""

from __future__ import annotations

import json
from pathlib import Path
from pydub import AudioSegment

from pergamon.languages.ru import RussianLanguagePack
from pergamon.pipeline.ingest import ingest_into_workspace, inspect_ebook
from pergamon.pipeline.lexicon import (
    list_lexicon_terms,
    refresh_lexicon_cache_blocks,
    scan_script_for_candidate_terms,
    set_lexicon_term,
)
from pergamon.pipeline.script import (
    clean_json_string,
    fix_mojibake,
    is_isolated_heading,
    repair_json_array,
    salvage_json_entries,
    sanitize_entry,
    segment_chapter_text,
)
from pergamon.workspace import BookWorkspace


def _write_wav(path: Path, duration_sec: float = 1.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    seg = AudioSegment.silent(duration=int(duration_sec * 1000), frame_rate=24000)
    seg.export(str(path), format="wav")


def test_script_sanitization_and_json_salvage():
    pack = RussianLanguagePack()
    assert fix_mojibake("По-моем멘у, это странно.") == "По-моему, это странно."
    assert is_isolated_heading("Глава 12.")
    assert is_isolated_heading("ПРОЛОГ")
    assert not is_isolated_heading("Он открыл пролог книги и задумался.")

    # Malformed LLM JSON array recovery
    broken_json = '```json\n[{"speaker": "ДИК", "text": "Привет!", "instruct": "Calm"}, {"speaker": "ЛЕСЛИ", "text": "Идем.", "instruct": "Calm"}\n'
    salvaged = salvage_json_entries(clean_json_string(broken_json) or broken_json, pack)
    assert salvaged is not None and len(salvaged) == 2
    assert salvaged[0]["speaker"] == "ДИК"
    assert salvaged[1]["speaker"] == "ЛЕСЛИ"

    repaired = repair_json_array('[{"speaker": "БОБ", "text": "Готово.", "instruct": "Calm"},]', pack)
    assert repaired is not None and len(repaired) == 1
    assert repaired[0]["speaker"] == "БОБ"

    # Sanitize entry catches 3rd-person narrator self-mention and homoglyph speakers
    entry = sanitize_entry(
        {"speaker": "CЕРГЕЕВ", "text": "Сергеев молча кивнул и отвернулся к экрану.", "instruct": ""},
        pack,
    )
    assert entry is not None
    assert entry["speaker"] == "NARRATOR"


def test_segment_chapter_text_splits_dialogue_and_narration():
    pack = RussianLanguagePack()
    raw_chapter = (
        "Глава 1. Вылет\n\n"
        "Корабль медленно выходил на орбиту Элане.\n\n"
        "— Всем занять места! — скомандовал Снегов. — Включить гейген!\n\n"
        "— Есть включить гейген, — ответил Дик.\n"
    )
    entries = segment_chapter_text(raw_chapter, pack, chapter_title="Глава 1. Вылет")
    speakers = [e["speaker"] for e in entries]
    texts = [e["text"] for e in entries]

    # Isolated chapter heading is stripped; narrative + split dialogue entries remain
    assert all("Глава 1" not in t for t in texts)
    assert "NARRATOR" in speakers
    assert "СНЕГОВ" in speakers
    assert "ДИК" in speakers
    # Author actions ("скомандовал Снегов.", "ответил Дик.") are separated into NARRATOR
    assert any(e["speaker"] == "NARRATOR" and "скомандовал" in e["text"] for e in entries)


def test_fb2_ingest_strips_footnotes_and_populates_script(tmp_path: Path):
    fb2_path = tmp_path / "sample_scifi.fb2"
    fb2_xml = """<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">
  <description>
    <title-info>
      <author><first-name>Дмитрий</first-name><last-name>Воронин</last-name></author>
      <book-title>Звездный Патруль</book-title>
      <lang>ru</lang>
    </title-info>
  </description>
  <body>
    <section>
      <title><p>Пролог</p></title>
      <p>Крейсер вышел на орбиту Бразраара[1].<a type="note" href="#n1">[1]</a></p>
      <empty-line/>
      <p>— Внимание, экипаж! — произнес Снегов.</p>
    </section>
    <section>
      <title><p>Глава 1. Старт</p></title>
      <p>ТАКР включил С-двигатель и ушел в гиперпространство.</p>
    </section>
  </body>
  <body name="notes">
    <section id="n1"><title><p>1</p></title><p>Примечание переводчика.</p></section>
  </body>
</FictionBook>
"""
    fb2_path.write_text(fb2_xml, encoding="utf-8")

    report = inspect_ebook(fb2_path)
    assert report.file_format in (".fb2", "fb2")
    assert report.title == "Звездный Патруль"
    assert report.author == "Дмитрий Воронин"
    assert report.chapter_count == 2

    ws = BookWorkspace.initialize(
        workdir=tmp_path / "ws_fb2",
        book_id="star_patrol",
        title=report.title,
        author=report.author,
        language="ru",
        source_ebook=str(fb2_path),
    )
    res = ingest_into_workspace(report, ws)
    assert res["chapters"] == 2
    assert res["total_chunks"] >= 3

    script = json.loads(ws.script_file.read_text(encoding="utf-8"))
    chapters = json.loads(ws.chapters_file.read_text(encoding="utf-8"))

    # Footnotes [1] must be stripped and <empty-line/> converted to ***
    combined_text = " ".join(c["text"] for c in script)
    assert "[1]" not in combined_text
    assert "Примечание переводчика" not in combined_text
    assert "***" in combined_text

    # Chapter 0 ("Пролог") has skip_heading=True and slug="prolog"
    assert chapters[0]["skip_heading"] is True
    assert chapters[0]["slug"] == "prolog"
    assert chapters[1]["skip_heading"] is False


def test_lexicon_scan_set_and_surgical_cache_refresh(tmp_path: Path):
    ws = BookWorkspace.initialize(
        workdir=tmp_path / "ws_lex",
        book_id="solitude",
        title="Операция «Одиночество»",
        author="Дмитрий Воронин",
        language="ru",
    )
    script = [
        {"speaker": "NARRATOR", "text": "Крейсер вышел к планете Бразраар, где ждал ТАКР."},
        {"speaker": "СНЕГОВ", "text": "Курс на Бразраар, проверить ТАКР и С-двигатель!"},
        {"speaker": "ДИК", "text": "На Бразраар идти опасно, наш ТАКР поврежден."},
        {"speaker": "ЛЕСЛИ", "text": "Обычная фраза без специальных терминов для проверки кэша."},
    ]
    chapters = [{"chapter": 1, "chapter_num": 1, "title": "Вылет", "slug": "departure", "start_idx": 0, "end_idx": 3}]
    ws.script_file.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    ws.chapters_file.write_text(json.dumps(chapters, ensure_ascii=False, indent=2), encoding="utf-8")

    # 1. Scan discovers ТАКР and Бразраар
    candidates = scan_script_for_candidate_terms(ws, min_occurrences=3, save_candidates=True)
    cand_terms = {c["term"] for c in candidates}
    assert "такр" in cand_terms
    assert "бразраар" in cand_terms

    unverified = list_lexicon_terms(ws, unverified_only=True)
    assert len(unverified) >= 2

    # 2. Verify 'бразраар' -> 'БразраАр'
    set_lexicon_term(ws, "бразраар", "БразраАр", category="planets")
    verified_terms = [t for t in list_lexicon_terms(ws) if t["user_verified"]]
    assert any(t["term"] == "бразраар" and t["stressed"] == "БразраАр" for t in verified_terms)

    # 3. Create cached WAV files for all 4 blocks in ch01
    ch01_dir = ws.audio_cache_dir / "ch01"
    b0 = ch01_dir / "block_00000_00000_NARRATOR.wav"
    b1 = ch01_dir / "block_00001_00001_СНЕГОВ.wav"
    b2 = ch01_dir / "block_00002_00002_ДИК.wav"
    b3 = ch01_dir / "block_00003_00003_ЛЕСЛИ.wav"
    for p in (b0, b1, b2, b3):
        _write_wav(p, duration_sec=2.5)

    # 4. Refresh cache for 'бразраар': only b0, b1, b2 should be purged; b3 (ЛЕСЛИ) must remain untouched!
    rep = refresh_lexicon_cache_blocks(ws, terms=["бразраар"], chapters=[1])
    assert rep["purged_wav_files"] == 3
    assert not b0.exists()
    assert not b1.exists()
    assert not b2.exists()
    assert b3.exists()
