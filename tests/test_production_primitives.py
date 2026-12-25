"""Unit tests for reverse-engineered Pergamon production primitives:
- Deep verify gates (EPUB coverage, mixed-script, JSON leaks, orphan punct, broken dash, narrator quotes, cast parity)
- Cache audit upgrades (MD5 dups, orphan WAV detection/purge, tiny files, strict CPS)
- Finalize packaging (UTF-8 ID3 validation, full-album SMB-safe sync, parity check, dry-run)
- Mode B apply_batch_repair (two-phase WAV collision-free shift, st_nlink == 1, index rebuild)
- Chapter index realignment
- New CLI subcommands
"""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch
import zipfile

from pydub import AudioSegment

from pergamon.cli import main as cli_main
from pergamon.languages.ru import RussianLanguagePack
from pergamon.pipeline.casting import CastRegistry, CharacterEntity, RoleTier, VoiceProfile
from pergamon.pipeline.finalize import finalize_workspace
from pergamon.pipeline.ops import apply_batch_repair
from pergamon.pipeline.script import realign_chapter_index
from pergamon.pipeline.synthesize import audit_chapter_cache, synthesize_chapter
from pergamon.pipeline.verify import audit_annotated_script, check_cast_parity
from pergamon.workspace import BookWorkspace, SessionRegistry


def _write_wav(path: Path, duration_ms: int = 1500, rate: int = 24000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    AudioSegment.silent(duration=duration_ms, frame_rate=rate).export(str(path), format="wav")


def _write_distinct_wav(path: Path, freq_hz: int = 440, duration_ms: int = 1500) -> None:
    from pydub.generators import Sine

    path.parent.mkdir(parents=True, exist_ok=True)
    Sine(freq_hz).to_audio_segment(duration=duration_ms, volume=-20.0).set_frame_rate(24000).export(
        str(path), format="wav"
    )


def _build_synthetic_epub(path: Path, chapter_html: str) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?><package><manifest>'
            '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            '</manifest><spine><itemref idref="ch1"/></spine></package>',
        )
        zf.writestr("OEBPS/ch1.xhtml", chapter_html)
    return path


def test_verify_hard_blockers_advisories_epub_and_cast_parity(tmp_path: Path):
    pack = RussianLanguagePack()
    epub = _build_synthetic_epub(
        tmp_path / "book.epub",
        "<html><body><h1>Глава первая</h1>"
        "<p>Командир вышел на мостик крейсера ранним утром.</p>"
        "<p>Это важнейшее предложение полностью выпало из сценария озвучки.</p>"
        "</body></html>",
    )
    cast = CastRegistry()
    cast.add_entity(CharacterEntity(entity_id="narrator", canonical_name="NARRATOR", role_tier=RoleTier.NARRATOR, voice=VoiceProfile(voice_id="Algieba")))
    cast.add_entity(CharacterEntity(entity_id="дженнings", canonical_name="дженнings", voice=VoiceProfile(voice_id="Orus")))
    cast.add_entity(CharacterEntity(entity_id="райтэгг", canonical_name="РАЙТЭГГ", voice=VoiceProfile(voice_id="Puck")))
    cast.add_entity(CharacterEntity(entity_id="полковник_райтагг", canonical_name="ПОЛКОВНИК РАЙТАГГ", voice=VoiceProfile(voice_id="Fenrir")))

    script = [
        {"speaker": "NARRATOR", "text": "Командир вышел на мостик крейсера ранним утром."},
        {"speaker": "NARRATOR", "text": "Он прошептал «Немедленно закройте главный шлюз отсека!» и опустил рычаг."},
        {"speaker": "NARRATOR", "text": "Привет, – сказал пилот у двери."},
        {"speaker": "NARRATOR", "text": '{"speaker": "NARRATOR", "text": "leak"}'},
        {"speaker": "NARRATOR", "text": "Опечатка дженнings в имени."},
        {"speaker": "NARRATOR", "text": "..."},
        {"speaker": "NARRATOR", "text": "Абсолютно выдуманный кусок текста про розового слона на далёкой планете."},
        {"speaker": "NARRATOR", "text": "Заполняющий нейтральный абзац один два три четыре пять шесть."},
        {"speaker": "NARRATOR", "text": "Заполняющий нейтральный абзац семь восемь девять десять."},
        {"speaker": "NARRATOR", "text": "Заполняющий нейтральный абзац одиннадцать двенадцать тринадцать."},
        {"speaker": "NARRATOR", "text": "Командир вышел на мостик крейсера ранним утром."},
    ]
    chapters = [{"chapter": 1, "chapter_num": 1, "title": "Глава первая", "start_idx": 0, "end_idx": len(script) - 1}]

    rep = audit_annotated_script(script, pack, cast_registry=cast, chapter_index=chapters, epub_path=epub)
    assert not rep.is_clean
    assert 3 in rep.json_leak_chunks
    assert any(x["chunk_idx"] == 4 for x in rep.mixed_script_tokens)
    assert 5 in rep.orphan_punctuation_chunks
    assert 2 in rep.weird_punctuation_chunks
    assert any(x["chunk_idx"] == 1 for x in rep.narrator_quoted_dialogue)
    assert len(rep.missing_source_sentences) >= 1
    assert any(x["chunk_idx"] == 6 for x in rep.low_source_overlap_chunks)
    assert any(x["duplicate_idx"] == 10 for x in rep.same_chapter_duplicates)

    parity = check_cast_parity(cast, language_pack=pack)
    kinds = {p["kind"] for p in parity}
    assert "mixed_script_entity" in kinds
    assert "conflicting_similar_name" in kinds


def test_cache_audit_orphans_md5_tiny_and_strict_cps(tmp_path: Path):
    ch_dir = tmp_path / "ch01"
    chunks = [
        {"speaker": "NARRATOR", "text": "Короткий первый блок для теста дублей и скорости речи."},
        {"speaker": "БОБ", "text": "Второй блок тоже достаточно длинный для проверки CPS и MD5 хеша."},
        {"speaker": "ДИК", "text": "Третий блок."},
    ]
    # Identical WAV bytes -> duplicate MD5 group; 1800ms passes coarse CPS check yet trips strict >26 CPS!
    _write_distinct_wav(ch_dir / "heading_ch01.wav", freq_hz=300, duration_ms=1000)
    _write_distinct_wav(ch_dir / "block_00000_00000_NARRATOR.wav", freq_hz=440, duration_ms=1800)
    (ch_dir / "block_00001_00001_БОБ.wav").write_bytes((ch_dir / "block_00000_00000_NARRATOR.wav").read_bytes())
    _write_wav(ch_dir / "block_00002_00002_ДИК.wav", duration_ms=70)  # valid (>50ms) yet tiny (<4096 bytes)
    _write_wav(ch_dir / "block_99999_99999_OLD.wav", duration_ms=500)  # orphan

    audit = audit_chapter_cache(
        chapter_num=1,
        chapter_chunks=chunks,
        start_idx=0,
        chapter_cache_dir=ch_dir,
        check_md5=True,
        strict_cps_bounds=(6.0, 26.0),
        purge_orphans=True,
    )
    assert audit.orphan_files == ["block_99999_99999_OLD.wav"]
    assert audit.purged_orphans == ["block_99999_99999_OLD.wav"]
    assert not (ch_dir / "block_99999_99999_OLD.wav").exists()
    assert len(audit.duplicate_md5_groups) == 1
    assert "block_00002_00002_ДИК.wav" in audit.tiny_files
    assert any(o["file"] == "block_00000_00000_NARRATOR.wav" for o in audit.cps_outliers)


def test_synthesize_forwards_instruct_and_reports_backend_stats(tmp_path: Path):
    ws = BookWorkspace.initialize(tmp_path / "ws", "bk", "Тест", "Автор", "ru")
    ws.chapters_file.write_text(json.dumps([{"chapter": 1, "chapter_num": 1, "title": "Раз", "start_idx": 0, "end_idx": 0}]), encoding="utf-8")
    ws.script_file.write_text(json.dumps([{"speaker": "ДИК", "text": "Вперёд!", "instruct": "urgent shout"}]), encoding="utf-8")
    cast = CastRegistry()
    cast.add_entity(CharacterEntity(entity_id="narrator", canonical_name="NARRATOR", voice=VoiceProfile(voice_id="Algieba")))
    cast.add_entity(CharacterEntity(entity_id="dik", canonical_name="ДИК", voice=VoiceProfile(voice_id="Enzo")))
    cast.save(ws.cast_file)

    seen_instructs = []

    class InstructMockTTS:
        def render_block(self, text: str, voice: Any, dsp: Any, out_path: Path, instruct: str = "") -> bool:
            seen_instructs.append(instruct)
            _write_wav(Path(out_path), duration_ms=1000)
            return True

        def stats(self) -> dict:
            return {"backend": "mock_gemini", "google_ok": 2, "fallback_ok": 0, "failed": 0}

    res = synthesize_chapter(ws, chapter_num=1, tts_backend=InstructMockTTS())
    assert "urgent shout" in seen_instructs
    assert res["backend_stats"]["google_ok"] == 2


def test_finalize_full_album_sync_and_dry_run(tmp_path: Path):
    ws = BookWorkspace.initialize(tmp_path / "ws_fin", "demo_book", "Цикл: Первая книга", "Дмитрий Тест", "ru")
    chapters = [
        {"chapter": 0, "chapter_num": 0, "title": "Пролог", "slug": "prolog", "start_idx": 0, "end_idx": 0},
        {"chapter": 1, "chapter_num": 1, "title": "Начало", "slug": "nachalo", "start_idx": 1, "end_idx": 1},
    ]
    ws.chapters_file.write_text(json.dumps(chapters, ensure_ascii=False), encoding="utf-8")
    (ws.workdir / "cover.png").write_bytes(b"PNGFAKE")
    ws.audio_output_dir.mkdir(parents=True, exist_ok=True)
    for idx, slug, title in [(0, "prolog", "Пролог."), (1, "nachalo", "Глава первая. Начало.")]:
        mp3_p = ws.audio_output_dir / f"demo_book_ch{idx:02d}_{slug}.mp3"
        AudioSegment.silent(duration=300, frame_rate=24000).export(
            str(mp3_p),
            format="mp3",
            bitrate="64k",
            tags={
                "artist": "Дмитрий Тест",
                "album_artist": "Дмитрий Тест",
                "album": "Первая книга",
                "title": title,
                "track": f"{idx + 1}/2",
                "genre": "Audiobook",
            },
        )

    sec_root = tmp_path / "smb"
    dry = finalize_workspace(ws, secondary_dir=sec_root, date_suffix="2026-12-25", chapters=[1], dry_run=True)
    assert dry["ok"] is True
    assert not sec_root.exists()

    # Even though chapters=[1], secondary sync copies the FULL album (ch00 + ch01 + cover.png)!
    real = finalize_workspace(ws, secondary_dir=sec_root, date_suffix="2026-12-25", chapters=[1], dry_run=False)
    assert real["ok"] is True
    assert real["tag_problem_count"] == 0
    assert real["parity"]["ok"] is True
    sec_files = sorted(p.name for p in Path(real["secondary_dest"]).iterdir())
    assert "demo_book_ch00_prolog.mp3" in sec_files
    assert "demo_book_ch01_nachalo.mp3" in sec_files
    assert "cover.png" in sec_files

    # Test --embed-cover with valid PNG magic bytes -> writes ID3v2 APIC front-cover frame
    from mutagen.id3 import ID3

    png_header = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    (ws.workdir / "cover.png").write_bytes(png_header)
    emb = finalize_workspace(ws, secondary_dir=sec_root, date_suffix="2026-12-25", embed_cover=True, dry_run=False)
    assert emb["ok"] is True
    assert emb["embedded_cover_count"] == 2
    assert emb["parity"]["ok"] is True
    final_mp3 = Path(emb["primary_dest"]) / "demo_book_ch01_nachalo.mp3"
    apics = ID3(str(final_mp3)).getall("APIC")
    assert len(apics) == 1
    assert apics[0].mime == "image/png"
    assert apics[0].data == png_header


def test_apply_batch_repair_two_phase_shift_and_inode_isolation(tmp_path: Path):
    ws = BookWorkspace.initialize(tmp_path / "ws_batch", "b", "Книга", "Автор", "ru")
    script = [
        {"speaker": "NARRATOR", "text": "Нулевой абзац главы ноль."},
        {"speaker": "ДИК", "text": "Первый абзац Дика."},
        {"speaker": "БОБ", "text": "Второй абзац Боба."},
        {"speaker": "NARRATOR", "text": "Третий абзац главы один."},
        {"speaker": "ДИК", "text": "Четвертый абзац Дика."},
    ]
    chapters = [
        {"chapter": 0, "chapter_num": 0, "title": "Пролог", "start_idx": 0, "end_idx": 2},
        {"chapter": 1, "chapter_num": 1, "title": "Глава 1", "start_idx": 3, "end_idx": 4},
    ]
    ws.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    ws.chapters_file.write_text(json.dumps(chapters, ensure_ascii=False), encoding="utf-8")
    ws.audio_output_dir.mkdir(parents=True, exist_ok=True)
    tl0 = ws.audio_output_dir / "ch00_timeline.json"
    tl0.write_text("{}", encoding="utf-8")

    # Distinct tones so we verify WAV contents shifted to the exact right new indices!
    _write_distinct_wav(ws.audio_cache_dir / "ch00" / "block_00000_00000_NARRATOR.wav", freq_hz=300)
    _write_distinct_wav(ws.audio_cache_dir / "ch00" / "block_00001_00001_ДИК.wav", freq_hz=500)
    _write_distinct_wav(ws.audio_cache_dir / "ch00" / "block_00002_00002_БОБ.wav", freq_hz=700)
    _write_distinct_wav(ws.audio_cache_dir / "ch01" / "block_00003_00003_NARRATOR.wav", freq_hz=900)
    _write_distinct_wav(ws.audio_cache_dir / "ch01" / "block_00004_00004_ДИК.wav", freq_hz=1100)
    bob_bytes = (ws.audio_cache_dir / "ch00" / "block_00002_00002_БОБ.wav").read_bytes()

    ops = [
        {"op": "insert_after", "index": 0, "chunks": [{"speaker": "АЛИСА", "text": "Вставленная реплика!"}]},
        {"op": "replace_chunk", "index": 3, "text": "Обновленный текст третьей строки."},
    ]
    dry = apply_batch_repair(ws, ops, dry_run=True)
    assert dry["delta_chunks"] == 1
    assert len(json.loads(ws.script_file.read_text(encoding="utf-8"))) == 5

    res = apply_batch_repair(ws, ops, dry_run=False)
    assert res["old_length"] == 5
    assert res["new_length"] == 6
    assert not tl0.exists()

    # Check БОБ shifted 00002 -> 00003 with exact original bytes and st_nlink == 1
    new_bob = ws.audio_cache_dir / "ch00" / "block_00003_00003_БОБ.wav"
    assert new_bob.exists()
    assert new_bob.read_bytes() == bob_bytes
    assert os.lstat(new_bob).st_nlink == 1

    # Replaced chunk 3 (now 4) deleted old WAV and queued for re-render
    assert not (ws.audio_cache_dir / "ch01" / "block_00003_00003_NARRATOR.wav").exists()
    # Unchanged chunk 4 (now 5) in Ch 1 shifted cleanly
    assert (ws.audio_cache_dir / "ch01" / "block_00005_00005_ДИК.wav").exists()

    new_chs = json.loads(ws.chapters_file.read_text(encoding="utf-8"))
    assert new_chs[0]["start_idx"] == 0 and new_chs[0]["end_idx"] == 3
    assert new_chs[1]["start_idx"] == 4 and new_chs[1]["end_idx"] == 5


def test_realign_chapter_index_and_cli_smoke(tmp_path: Path):
    reg_file = tmp_path / "reg.json"
    registry = SessionRegistry(registry_file=reg_file, default_sessions_root=tmp_path / "sessions")
    ws = registry.create_session("b", "Тест", "Автор", "ru", session_id="realign-ru")
    (ws.source_dir / "chapters").mkdir(parents=True, exist_ok=True)
    (ws.source_dir / "chapters" / "ch00.txt").write_text("Вступление очень важное пролог.", encoding="utf-8")
    (ws.source_dir / "chapters" / "ch01.txt").write_text("Утро над космодромом выдалось ясным и морозным.", encoding="utf-8")

    script = [
        {"speaker": "NARRATOR", "text": "Вступление очень важное пролог."},
        {"speaker": "NARRATOR", "text": "Конец пролога."},
        {"speaker": "NARRATOR", "text": "Утро над космодромом выдалось ясным и морозным."},
        {"speaker": "NARRATOR", "text": "Конец первой главы."},
    ]
    # Deliberately shifted wrong boundary (ch01 starts at 1 instead of 2)
    chapters = [
        {"chapter": 0, "chapter_num": 0, "title": "Пролог", "start_idx": 0, "end_idx": 0},
        {"chapter": 1, "chapter_num": 1, "title": "Глава 1", "start_idx": 1, "end_idx": 3},
    ]
    ws.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    ws.chapters_file.write_text(json.dumps(chapters, ensure_ascii=False), encoding="utf-8")
    ws.cast_file.write_text(json.dumps(CastRegistry().to_dict(), ensure_ascii=False), encoding="utf-8")
    _write_wav(ws.audio_cache_dir / "ch01" / "block_00001_00001_NARRATOR.wav", duration_ms=500)

    rep = realign_chapter_index(ws, apply=True)
    assert rep["shifts_detected"] == 2
    assert rep["moved_boundary_wavs"] == 1
    assert (ws.audio_cache_dir / "ch00" / "block_00001_00001_NARRATOR.wav").exists()

    # CLI smoke test for `pergamon voices list --json`
    buf = io.StringIO()
    with (
        patch("pergamon.backends.gemini_direct.list_gemini_voices", return_value={"voices": [{"id": "v1"}]}),
        redirect_stdout(buf),
    ):
        rc = cli_main(["voices", "list", "--lang", "ru-RU", "--json"])
    assert rc == 0
    assert json.loads(buf.getvalue())["voices"][0]["id"] == "v1"

    # CLI smoke test for `pergamon verify --strict --json`
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli_main(["--registry-file", str(reg_file), "verify", "-s", "realign-ru", "--strict", "--json"])
    assert rc == 0
    assert json.loads(buf.getvalue())["is_strictly_clean"] is True
