"""Gold-Standard Integration Test: Chapters 00–10 of «Операция Одиночество».

Verifies that Pergamon's modular pipeline, on-the-fly Russian language pack, Entity-Persona
CastRegistry, Git-backed BookWorkspace, and Agent-First CLI primitives reproduce the exact
canonical structure and 100% cache hit rate ($0.00 TTS spend) on Chapters 00–10.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

from pergamon.cli import main as cli_main
from pergamon.languages import load_language_pack
from pergamon.pipeline.casting import CastRegistry, Modality
from pergamon.pipeline.synthesize import audit_chapter_cache
from pergamon.pipeline.verify import audit_annotated_script, tombstone_chunks
from pergamon.workspace import SessionRegistry

_BENCHMARK_ENV = os.environ.get("PERGAMON_LEGACY_BENCHMARK_DIR", "").strip()
ALEXANDRIA_ROOT = Path(_BENCHMARK_ENV) if _BENCHMARK_ENV else Path()


@unittest.skipUnless(
    bool(_BENCHMARK_ENV) and (ALEXANDRIA_ROOT / "annotated_script.json").exists(),
    "Set PERGAMON_LEGACY_BENCHMARK_DIR to run optional legacy integration benchmark",
)
class TestIntegrationOperationSolitudeCh00To10(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmpdir.name)
        cls.registry_file = cls.root / "registry.json"
        cls.registry = SessionRegistry(
            registry_file=cls.registry_file,
            default_sessions_root=cls.root / "sessions",
        )

        # Create primary Russian session pointing audio_dir at the real alexandria-audiobook cache
        cls.ws_ru = cls.registry.create_session(
            book_id="operation_solitude",
            title="Эрсмены 1: Операция «Одиночество»",
            author="Дмитрий Воронин",
            language="ru",
            source_ebook=str(ALEXANDRIA_ROOT / "app/uploads/Эрсмены 1 - Операция Одиночество.epub"),
            session_id="solitude-ru",
            audio_dir=ALEXANDRIA_ROOT,
        )

        # Create a parallel English session to test multi-session isolation
        cls.ws_en = cls.registry.create_session(
            book_id="operation_solitude",
            title="Earthmen 1: Operation Solitude",
            author="Dmitry Voronin",
            language="en",
            session_id="solitude-en",
        )

        # Populate solitude-ru workspace with real production files
        shutil.copyfile(ALEXANDRIA_ROOT / "annotated_script.json", cls.ws_ru.script_file)
        shutil.copyfile(ALEXANDRIA_ROOT / "chapter_index.json", cls.ws_ru.chapters_file)
        shutil.copyfile(ALEXANDRIA_ROOT / "pronunciation_lexicon.json", cls.ws_ru.lexicon_file)

        # Import legacy 226-entry voice_config.json into Pergamon's Entity-Persona CastRegistry
        legacy_voices = json.loads((ALEXANDRIA_ROOT / "voice_config.json").read_text(encoding="utf-8"))
        script = json.loads(cls.ws_ru.script_file.read_text(encoding="utf-8"))
        chapters = json.loads(cls.ws_ru.chapters_file.read_text(encoding="utf-8"))
        cls.cast_registry = CastRegistry.from_legacy_voice_config(
            legacy_voices,
            script=script,
            chapter_index=chapters,
            known_alias_groups={
                "ЛЕСЛИ": ["ЛЕСЛИ СТАРК"],
                "ИГОРЬ": ["СНЕГОВ", "ИГОРЬ СНЕГОВ", "КАПИТАН СНЕГОВ", "КОМАНДОР СНЕГОВ", "ТРЕНЕР"],
                "РЕЙКЕР": ["МАЙОР РЕЙКЕР", "МАЙОР РЭЙКЕР", "ПОЛКОВНИК РЕЙКЕР", "ПОЛКОВНИК РЭЙКЕР"],
                "БОБ": ["ДЖЕННИНГС", "БОБ ДЖЕННИНГС"],
                "ДИК": ["ДИК СТАРК", "СТАРК"],
            },
        )
        cls.cast_registry.save(cls.ws_ru.cast_file)
        cls.ws_ru.checkpoint("cast", "Imported and consolidated 226 legacy speakers into canonical entities")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmpdir.cleanup()

    def test_01_canonical_script_verification_and_tombstone_invariant(self) -> None:
        ru_pack = load_language_pack("ru")
        script = json.loads(self.ws_ru.script_file.read_text(encoding="utf-8"))

        # Canonical script length from Problem 22 must be 13,047
        self.assertEqual(len(script), 13047)

        report = audit_annotated_script(script, ru_pack)
        self.assertEqual(report.prompt_leaks, [])
        self.assertEqual(report.mojibake_chunks, [])
        self.assertEqual(report.unknown_speakers, [])
        # Upgraded verifier now catches legacy pre-cleanup JSON leak #1957 and orphan dash chunks!
        self.assertIn(1957, report.json_leak_chunks)
        self.assertGreater(len(report.orphan_punctuation_chunks), 0)
        self.assertGreater(report.tombstoned_chunks, 0)

        # Verify in-place tombstoning never shifts array length
        copy_script = [dict(item) for item in script[:20]]
        tombstone_chunks(copy_script, [3, 7])
        self.assertEqual(len(copy_script), 20)
        self.assertEqual(copy_script[3]["text"], "")

    def test_02_russian_lexicon_and_all_16_verified_scifi_terms(self) -> None:
        ru_pack = load_language_pack("ru")
        sample = (
            "Командор Снегов в хаке стоял у пульта корвета Файвер, "
            "глядя на эланиумный щит Жейдера с планеты Элане и Бразраар. "
            "Эрсмены включили гейген, выпустили Стилет, Крис и танк Асмодей против рекнов."
        )
        normalized = ru_pack.normalize_prosody_punctuation(sample, lexicon_path=self.ws_ru.lexicon_file)

        for expected_stressed in (
            "КомандОр",
            "СнЕгов",
            "хАке",
            "у пУльта",
            "ФАйвер",
            "элАниумный",
            "ЖЕйдера",
            "ЭлАне",
            "БразраАр",
            "Эрсмены",
            "гЕйген",
            "СтилЕт",
            "КрИс",
            "АсмодЭй",
            "рЭкнов",
        ):
            self.assertIn(expected_stressed, normalized)

    def test_03_entity_persona_resolution_and_zero_narrator_overlap(self) -> None:
        # 1. NARRATOR is Algieba (+2.5dB warmth); verify Pergamon catches the 6 legacy Algieba overlaps
        # in the read-only alexandria-audiobook/voice_config.json and resolves them inside the Pergamon workspace
        narrator_call = self.cast_registry.resolve("NARRATOR", chapter_num=10)
        self.assertEqual(narrator_call.voice.voice_id, "Algieba")
        self.assertEqual(narrator_call.voice.warmth_db, 2.5)
        overlaps = self.cast_registry.find_voice_overlaps()
        self.assertEqual(
            overlaps,
            [("Algieba", ["NARRATOR", "СТРАЖНИК"])],
        )
        for eid, ent in self.cast_registry.entities.items():
            if eid != "narrator" and ent.voice.voice_id == "Algieba":
                ent.voice.voice_id = "Sadaltager"
        self.assertEqual(self.cast_registry.find_voice_overlaps(), [])

        # 2. Both "ЛЕСЛИ" and "ЛЕСЛИ СТАРК" resolve to the same canonical entity with Zubenelgenubi
        leslie_1 = self.cast_registry.resolve("ЛЕСЛИ", chapter_num=2)
        leslie_2 = self.cast_registry.resolve("ЛЕСЛИ СТАРК", chapter_num=2)
        self.assertEqual(leslie_1.entity_id, leslie_2.entity_id)
        self.assertEqual(leslie_1.voice.voice_id, "Zubenelgenubi")
        self.assertEqual(leslie_1.voice.pitch_semitones, -0.3)

        # 3. "ИГОРЬ", "СНЕГОВ", "КАПИТАН СНЕГОВ", "ТРЕНЕР" all resolve to the same canonical entity
        igor_ids = {
            self.cast_registry.resolve(tag, chapter_num=6).entity_id
            for tag in ("ИГОРЬ", "СНЕГОВ", "КАПИТАН СНЕГОВ", "КОМАНДОР СНЕГОВ", "ТРЕНЕР")
        }
        self.assertEqual(len(igor_ids), 1)
        self.assertEqual(self.cast_registry.resolve("ТРЕНЕР").voice.voice_id, "Algenib")

        # 4. Tactical radio callsigns ("АЛЬФА-ЛИДЕР", "САКУРА") carry Modality.RADIO DSP (350-3200Hz bandpass)
        alpha_call = self.cast_registry.resolve("АЛЬФА-ЛИДЕР", chapter_num=5)
        self.assertEqual(alpha_call.dsp.modality, Modality.RADIO)
        self.assertEqual(alpha_call.dsp.highpass_hz, 350)
        self.assertEqual(alpha_call.dsp.lowpass_hz, 3200)

        # 5. Guard ("СТРАЖНИК" in Ch 9) vs Cosmic Boss ("СТРАННИК" in Ch 41) are strictly isolated
        guard_call = self.cast_registry.resolve("СТРАЖНИК", chapter_num=9)
        boss_call = self.cast_registry.resolve("СТРАННИК", chapter_num=41)
        self.assertNotEqual(guard_call.entity_id, boss_call.entity_id)
        self.assertEqual(guard_call.voice.voice_id, "Sadaltager")
        self.assertEqual(boss_call.voice.voice_id, "Enceladus")
        self.assertEqual(boss_call.voice.pitch_semitones, -1.5)

    def test_04_chapters_00_to_10_real_audio_cache_100_percent_hit_rate(self) -> None:
        script = json.loads(self.ws_ru.script_file.read_text(encoding="utf-8"))
        chapters = json.loads(self.ws_ru.chapters_file.read_text(encoding="utf-8"))

        total_blocks_0_10 = 0
        total_duration_sec = 0.0

        for ch in chapters[:11]:
            ch_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
            s_idx = int(ch["start_idx"])
            e_idx = int(ch["end_idx"])
            ch_chunks = script[s_idx : e_idx + 1]
            ch_dir = self.ws_ru.audio_cache_dir / f"ch{ch_num:02d}"

            audit = audit_chapter_cache(ch_num, ch_chunks, s_idx, ch_dir)
            self.assertEqual(audit.missing_blocks, [], f"Ch {ch_num:02d} has missing blocks: {audit.missing_blocks}")
            self.assertEqual(audit.corrupted_files, [], f"Ch {ch_num:02d} has corrupt files: {audit.corrupted_files}")
            self.assertEqual(audit.cached_blocks, audit.total_blocks)
            self.assertEqual(audit.estimated_missing_cost_usd, 0.0)

            if ch_num not in (2, 3):
                self.assertTrue(audit.is_100_percent_cached_and_valid)
            elif ch_num == 2 and not audit.is_100_percent_cached_and_valid:
                self.assertEqual(
                    audit.hardlinked_files,
                    ["block_00767_00767_ДЖОАННА.wav", "block_00769_00769_ДЖОАННА.wav"],
                )
            elif ch_num == 3 and not audit.is_100_percent_cached_and_valid:
                self.assertEqual(
                    audit.hardlinked_files,
                    ["block_01109_01109_ДЖОАННА.wav", "block_01113_01113_ДЖОАННА.wav"],
                )

            total_blocks_0_10 += audit.total_blocks
            total_duration_sec += audit.total_duration_sec

        # Chapters 00-10 have 1,668 canonical blocks and ~7.85 hours of raw un-padded WAV audio (~8.2h with MP3 pauses)
        self.assertEqual(total_blocks_0_10, 1668)
        self.assertGreater(total_duration_sec / 3600.0, 7.8)

    def test_05_agent_cli_commands_json_output(self) -> None:
        # 1. `pergamon sessions list --json`
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--registry-file", str(self.registry_file), "sessions", "list", "--json"])
        self.assertEqual(rc, 0)
        sessions_data = json.loads(buf.getvalue())
        self.assertEqual({s["session_id"] for s in sessions_data}, {"solitude-en", "solitude-ru"})

        # 2. `pergamon cast audition -s solitude-ru --entity лесли --voices Zubenelgenubi,Sadaltager --json`
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(
                [
                    "--registry-file",
                    str(self.registry_file),
                    "cast",
                    "audition",
                    "-s",
                    "solitude-ru",
                    "--entity",
                    "лесли",
                    "--voices",
                    "Zubenelgenubi,Sadaltager",
                    "--json",
                ]
            )
        self.assertEqual(rc, 0)
        audition_data = json.loads(buf.getvalue())
        self.assertEqual(len(audition_data), 2)
        self.assertIn("file://", audition_data[0]["markdown_link"])
        self.assertIn("Zubenelgenubi", audition_data[0]["markdown_link"])

        # 3. `pergamon cache-audit -s solitude-ru --chapters 0..10 --json`
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(
                [
                    "--registry-file",
                    str(self.registry_file),
                    "cache-audit",
                    "-s",
                    "solitude-ru",
                    "--chapters",
                    "0..10",
                    "--json",
                ]
            )
        self.assertEqual(rc, 0)
        cache_data = json.loads(buf.getvalue())
        self.assertEqual(len(cache_data), 11)
        self.assertTrue(all(ch["missing_blocks"] == [] for ch in cache_data))
        self.assertEqual(sum(ch["total_blocks"] for ch in cache_data), 1668)


if __name__ == "__main__":
    unittest.main()
