"""Unit tests for legacy Alexandria migration into standalone Pergamon workspace."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout

from pergamon.cli import main as cli_main
from pergamon.pipeline.migrate import import_from_alexandria
from pergamon.workspace import SessionRegistry


class TestMigrateAlexandria(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.alexandria_dir = self.root / "alexandria"
        self.alexandria_dir.mkdir()

        # Create mock Alexandria production files
        script = [
            {"index": 0, "speaker": "NARRATOR", "text": "Глава первая.", "instruct": ""},
            {"index": 1, "speaker": "ЛЕСЛИ", "text": "Привет, мир.", "instruct": "whisper"},
        ]
        (self.alexandria_dir / "annotated_script.json").write_text(
            json.dumps(script, ensure_ascii=False), encoding="utf-8"
        )
        chapters = [
            {"chapter": 0, "title": "Пролог", "start_idx": 0, "end_idx": 0},
            {"chapter": 1, "title": "Глава 1", "start_idx": 1, "end_idx": 1},
        ]
        (self.alexandria_dir / "chapter_index.json").write_text(
            json.dumps(chapters, ensure_ascii=False), encoding="utf-8"
        )
        voice_cfg = {
            "NARRATOR": {"voice": "Algieba", "warmth_db": 2.5},
            "ЛЕСЛИ": {"voice": "Zubenelgenubi", "pitch_semitones": -0.3, "speed": 0.95},
        }
        (self.alexandria_dir / "voice_config.json").write_text(
            json.dumps(voice_cfg, ensure_ascii=False), encoding="utf-8"
        )
        lexicon = {"language": "ru", "terms": {"Эрсмен": {"stressed": "ЭрсмЕн"}}}
        (self.alexandria_dir / "pronunciation_lexicon.json").write_text(
            json.dumps(lexicon, ensure_ascii=False), encoding="utf-8"
        )

        # Mock audio cache
        cache_dir = self.alexandria_dir / "audio_cache" / "ch01"
        cache_dir.mkdir(parents=True)
        (cache_dir / "block_0001_лесли.wav").write_bytes(b"RIFFmockwavdata")

        # Mock final_book
        final_dir = self.alexandria_dir / "final_book"
        final_dir.mkdir()
        (final_dir / "01_glava_1.mp3").write_bytes(b"ID3mockmp3data")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_import_from_alexandria_api(self) -> None:
        target_dir = self.root / "standalone_solitude"
        reg = SessionRegistry(registry_file=self.root / "registry.json")

        ws = import_from_alexandria(
            src_dir=self.alexandria_dir,
            target_workdir=target_dir,
            session_id="solitude-ru",
            registry=reg,
        )

        self.assertTrue(ws.project_file.exists())
        self.assertTrue(ws.script_file.exists())
        self.assertTrue(ws.chapters_file.exists())
        self.assertTrue(ws.cast_file.exists())
        self.assertTrue(ws.lexicon_file.exists())

        # Check audio cache inode isolation
        imported_wav = target_dir / "audio_cache" / "ch01" / "block_0001_лесли.wav"
        self.assertTrue(imported_wav.exists())
        self.assertEqual(imported_wav.stat().st_nlink, 1)

        # Check final mp3 copied
        self.assertTrue((target_dir / "final_book" / "01_glava_1.mp3").exists())

        # Check git log has initial import commit
        history = ws.history()
        self.assertTrue(any("Standalone migration" in h for h in history))

    def test_import_alexandria_cli(self) -> None:
        target_dir = self.root / "standalone_cli"
        reg_file = self.root / "registry.json"

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(
                [
                    "--registry-file",
                    str(reg_file),
                    "import-alexandria",
                    "--src",
                    str(self.alexandria_dir),
                    "--dir",
                    str(target_dir),
                    "--id",
                    "solitude-cli",
                    "--json",
                ]
            )
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["session_id"], "solitude-cli")
        self.assertEqual(data["current_stage"], "import")
        self.assertTrue((target_dir / "project.json").exists())
