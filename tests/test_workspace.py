"""Unit tests for Git-backed BookWorkspace, PID locks, and multi-session SessionRegistry."""

from pathlib import Path
import os
import tempfile
import unittest
import wave

from pergamon.pipeline.synthesize import audit_chapter_cache
from pergamon.workspace import BookWorkspace, SessionRegistry


class TestBookWorkspaceAndRegistry(unittest.TestCase):
    def test_workspace_init_and_git_checkpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ws_path = Path(tmpdir) / "operation_solitude"
            ws = BookWorkspace.initialize(
                workdir=ws_path,
                book_id="operation_solitude",
                title="Операция «Одиночество»",
                author="Дмитрий Воронин",
                language="ru",
                source_ebook="Эрсмены 1 - Операция Одиночество.epub",
            )

            self.assertTrue((ws_path / ".git").exists())
            self.assertTrue(ws.project_file.exists())
            self.assertTrue(ws.lexicon_file.exists())
            self.assertTrue(ws.cast_file.exists())
            self.assertTrue(ws.cache_manifest_file.exists())

            ws.lexicon_file.write_text(
                '{"language": "ru", "terms": {"ЭЛАНИУМ": {"stressed": "элАниум", "user_verified": true}}}\n',
                encoding="utf-8",
            )
            rev = ws.checkpoint("lexicon", "Verified stress for ЭЛАНИУМ -> элАниум")
            self.assertIsNotNone(rev)

            history = ws.history()
            self.assertEqual(len(history), 2)
            self.assertIn("checkpoint(lexicon): Verified stress for ЭЛАНИУМ -> элАниум", history[0])

    def test_parallel_sessions_registry_and_locks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            reg = SessionRegistry(
                registry_file=root / "registry.json",
                default_sessions_root=root / "sessions",
            )

            # Session 1: Russian edition in default root with external audio_dir
            ext_audio = root / "external_drive" / "solitude_audio"
            ws_ru = reg.create_session(
                book_id="operation_solitude",
                title="Операция «Одиночество»",
                author="Дмитрий Воронин",
                language="ru",
                session_id="solitude-ru",
                audio_dir=ext_audio,
            )

            # Session 2: English edition in a custom directory
            custom_en_dir = root / "custom_locations" / "solitude_en_work"
            reg.create_session(
                book_id="operation_solitude",
                title="Operation Solitude",
                author="Dmitry Voronin",
                language="en",
                session_id="solitude-en",
                workdir=custom_en_dir,
            )

            # Acquire live lock on Russian session
            ws_ru.acquire_lock("synthesize", "ch11 block 12/140")

            statuses = reg.list_sessions()
            self.assertEqual(len(statuses), 2)
            by_id = {s.session_id: s for s in statuses}

            self.assertTrue(by_id["solitude-ru"].is_running)
            self.assertEqual(by_id["solitude-ru"].active_task, "synthesize: ch11 block 12/140")
            self.assertEqual(by_id["solitude-ru"].audio_dir, str(ext_audio.resolve()))
            self.assertEqual(by_id["solitude-ru"].ask_gemini_session_prefix, "pergamon-solitude-ru")

            self.assertFalse(by_id["solitude-en"].is_running)
            self.assertEqual(by_id["solitude-en"].workdir, str(custom_en_dir.resolve()))
            self.assertEqual(by_id["solitude-en"].ask_gemini_session_prefix, "pergamon-solitude-en")

            ws_ru.release_lock()
            self.assertFalse(reg.get_workspace("solitude-ru").get_status().is_running)

    def test_intra_cache_hardlink_collision_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ch_dir = Path(tmpdir) / "ch01"
            ch_dir.mkdir()
            chunks = [
                {"speaker": "ЭЛЛА", "text": "Привет!"},
                {"speaker": "ЭЛЕН", "text": "Здравствуй!"},
            ]
            for fname in ("heading_ch01.wav", "block_00010_00010_ЭЛЛА.wav"):
                with wave.open(str(ch_dir / fname), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(24000)
                    wf.writeframes(b"\x00\x00" * 24000)

            # Create an illegal intra-cache hardlink between block 10 and block 11 (Problem 7 scenario)
            os.link(ch_dir / "block_00010_00010_ЭЛЛА.wav", ch_dir / "block_00011_00011_ЭЛЕН.wav")

            audit = audit_chapter_cache(1, chunks, start_idx=10, chapter_cache_dir=ch_dir)
            self.assertFalse(audit.is_100_percent_cached_and_valid)
            self.assertEqual(
                set(audit.hardlinked_files),
                {"block_00010_00010_ЭЛЛА.wav", "block_00011_00011_ЭЛЕН.wav"},
            )

    def test_series_continuity_inheritance(self) -> None:
        import json
        from pergamon.pipeline.casting import CastRegistry, CharacterEntity, PersonaAlias, RoleTier, VoiceProfile

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            reg = SessionRegistry(
                registry_file=root / "registry.json",
                default_sessions_root=root / "sessions",
            )

            # Book 1: Setup solitude-ru with lexicon and cast
            ws1 = reg.create_session(
                book_id="solitude",
                title="Операция «Одиночество»",
                author="Дмитрий Воронин",
                language="ru",
                session_id="solitude-ru",
            )
            lex1 = {
                "version": 1,
                "language": "ru",
                "terms": {
                    "эланиум": {"canonical_form": "эланиум", "stressed": "элАниум", "user_verified": True},
                    "такр": {"canonical_form": "такр", "stressed": "тАкр", "user_verified": True, "exact_case": True},
                },
            }
            ws1.lexicon_file.write_text(json.dumps(lex1, ensure_ascii=False, indent=2), encoding="utf-8")
            ws1.checkpoint("lexicon", "Add verified sci-fi terms")

            cast1 = CastRegistry()
            cast1.add_entity(
                CharacterEntity(
                    entity_id="narrator",
                    canonical_name="NARRATOR",
                    role_tier=RoleTier.NARRATOR,
                    voice=VoiceProfile(voice_id="Algieba", warmth_db=2.5),
                    line_count=5000,
                    chapters_present=[0, 1, 2, 3],
                    sample_quotes=["Вступление автора."],
                ),
                create_default_alias=False,
            )
            cast1.add_entity(
                CharacterEntity(
                    entity_id="игорь",
                    canonical_name="Игорь",
                    gender="male",
                    role_tier=RoleTier.PROTAGONIST,
                    description="Капитан Снегов",
                    voice=VoiceProfile(voice_id="Algenib", pitch_semitones=-1.5),
                    line_count=450,
                    chapters_present=[1, 2, 5],
                    sample_quotes=["По местам стоять!"],
                ),
                create_default_alias=False,
            )
            cast1.add_alias(PersonaAlias(surface_tag="ИГОРЬ", entity_id="игорь"))
            cast1.add_alias(PersonaAlias(surface_tag="ТРЕНЕР", entity_id="игорь", notes="Callsign"))
            cast1.save(ws1.cast_file)
            ws1.checkpoint("cast", "Setup Book 1 cast")

            # Book 2: Create with inherit_from="solitude-ru"
            ws2 = reg.create_session(
                book_id="solitude-2",
                title="Операция «Эрсмены: Возвращение»",
                author="Дмитрий Воронин",
                language="ru",
                session_id="solitude-2-ru",
                inherit_from="solitude-ru",
            )

            # Assert Book 2 inherited lexicon
            lex2 = json.loads(ws2.lexicon_file.read_text(encoding="utf-8"))
            self.assertIn("эланиум", lex2["terms"])
            self.assertEqual(lex2["terms"]["эланиум"]["stressed"], "элАниум")
            self.assertIn("такр", lex2["terms"])
            self.assertEqual(lex2["terms"]["такр"]["stressed"], "тАкр")

            # Assert Book 2 inherited cast
            cast2 = CastRegistry.from_dict(json.loads(ws2.cast_file.read_text(encoding="utf-8")))
            self.assertIn("narrator", cast2.entities)
            self.assertEqual(cast2.entities["narrator"].voice.voice_id, "Algieba")
            self.assertEqual(cast2.entities["narrator"].line_count, 0)
            self.assertEqual(cast2.entities["narrator"].chapters_present, [])

            self.assertIn("игорь", cast2.entities)
            self.assertEqual(cast2.entities["игорь"].voice.voice_id, "Algenib")
            self.assertEqual(cast2.entities["игорь"].voice.pitch_semitones, -1.5)
            self.assertEqual(cast2.entities["игорь"].line_count, 0)
            self.assertEqual(cast2.entities["игорь"].chapters_present, [])
            self.assertEqual(cast2.entities["игорь"].description, "Капитан Снегов")

            # Assert aliases inherited
            resolved = cast2.resolve("ТРЕНЕР")
            self.assertEqual(resolved.entity_id, "игорь")
            self.assertEqual(resolved.voice.voice_id, "Algenib")

            # Assert metadata and status
            status2 = ws2.get_status()
            self.assertEqual(status2.inherited_from, "solitude-ru")

            # Assert git checkpoint
            history2 = ws2.history()
            self.assertTrue(any("checkpoint(inherit)" in h for h in history2))

    def test_cli_sessions_inherit(self) -> None:
        import json
        from pergamon.cli import main as cli_main

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            reg_file = root / "registry.json"
            reg = SessionRegistry(registry_file=reg_file, default_sessions_root=root / "sessions")

            ws1 = reg.create_session(
                book_id="book1",
                title="Book 1",
                author="Author",
                session_id="book-1",
            )
            lex1 = {"language": "ru", "terms": {"слово": {"stressed": "слОво", "user_verified": True}}}
            ws1.lexicon_file.write_text(json.dumps(lex1), encoding="utf-8")

            ws2 = reg.create_session(
                book_id="book2",
                title="Book 2",
                author="Author",
                session_id="book-2",
            )

            ret = cli_main([
                "--registry-file", str(reg_file),
                "sessions", "inherit",
                "-s", "book-2",
                "--from", "book-1",
            ])
            self.assertEqual(ret, 0)

            lex2 = json.loads(ws2.lexicon_file.read_text(encoding="utf-8"))
            self.assertIn("слово", lex2["terms"])

    def test_gitignore_configuration_and_presets(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ws_path = Path(tmpdir) / "test_book"
            ws = BookWorkspace.initialize(
                workdir=ws_path,
                book_id="test_book",
                title="Test Book",
                author="Author",
                gitignore_preset="track-masters",
            )

            status = ws.get_gitignore_status()
            self.assertFalse(status["final_book_ignored"])
            self.assertFalse(status["auditions_ignored"])
            self.assertTrue(status["audio_cache_ignored"])

            # Switch to track-all
            status2 = ws.update_gitignore(preset="track-all")
            self.assertFalse(status2["audio_cache_ignored"])
            self.assertFalse(status2["final_book_ignored"])

            # Switch back to default
            status3 = ws.update_gitignore(preset="default")
            self.assertTrue(status3["audio_cache_ignored"])
            self.assertTrue(status3["final_book_ignored"])

            # Granular toggle
            status4 = ws.update_gitignore(track=["final_book"])
            self.assertFalse(status4["final_book_ignored"])
            self.assertTrue(status4["audio_cache_ignored"])

    def test_cli_gitignore(self) -> None:
        from pergamon.cli import main as cli_main

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            reg_file = root / "registry.json"
            reg = SessionRegistry(registry_file=reg_file, default_sessions_root=root / "sessions")

            ws = reg.create_session(
                book_id="book_git",
                title="Git Book",
                author="Author",
                session_id="book-git",
            )

            # Test CLI update preset
            ret = cli_main([
                "--registry-file", str(reg_file),
                "gitignore",
                "-s", "book-git",
                "--preset", "track-masters",
            ])
            self.assertEqual(ret, 0)
            status = ws.get_gitignore_status()
            self.assertFalse(status["final_book_ignored"])


if __name__ == "__main__":
    unittest.main()
