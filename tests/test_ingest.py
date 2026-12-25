from pathlib import Path
import tempfile
import unittest

from pergamon.pipeline.ingest import (
    compute_cost_matrix,
    detect_dominant_language,
    ingest_into_workspace,
    inspect_ebook,
)
from pergamon.workspace import BookWorkspace


class TestEbookIngest(unittest.TestCase):
    def test_language_detection(self) -> None:
        ru_text = "Сергеев на несколько мгновений утратил дар речи."
        en_text = "The quick brown fox jumps over the lazy dog."
        self.assertEqual(detect_dominant_language(ru_text), "ru")
        self.assertEqual(detect_dominant_language(en_text), "en")

    def test_cost_matrix_calculation(self) -> None:
        # A 500,000 char book (~9.5 hours)
        matrix = compute_cost_matrix(500_000, 9.5)
        self.assertEqual(len(matrix), 4)

        gemini = matrix[0]
        self.assertEqual(gemini.provider, "Google Gemini (OpenRouter)")
        self.assertAlmostEqual(gemini.estimated_cost_usd, 5.37, delta=0.1)

        eleven_sub = matrix[1]
        self.assertEqual(eleven_sub.provider, "ElevenLabs (Subscription)")
        self.assertAlmostEqual(eleven_sub.estimated_cost_usd, 12.0)

        eleven_api = matrix[2]
        self.assertEqual(eleven_api.provider, "ElevenLabs (API Pay-as-you-go)")
        self.assertGreater(eleven_api.estimated_cost_usd, 50.0)

        local = matrix[3]
        self.assertEqual(local.estimated_cost_usd, 0.0)
        self.assertTrue(local.is_offline_free)

    def test_inspect_and_ingest_text_book(self) -> None:
        sample_book = """# Операция Одиночество
Дмитрий Воронин

Глава 1. Претендент
Дик Старк стоял у распахнутых створок шлюза. Ветер трепал полы форменной куртки.

Глава 2. Семья
В доме Старков царило непривычное оживление. Отец перекладывал документы.
"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sample_book.txt"
            p.write_text(sample_book, encoding="utf-8")

            report = inspect_ebook(p)
            self.assertEqual(report.title, "Операция Одиночество")
            self.assertEqual(report.author, "Дмитрий Воронин")
            self.assertEqual(report.detected_language, "ru")
            self.assertEqual(report.chapter_count, 2)
            self.assertGreater(report.total_chars, 100)
            self.assertEqual(len(report.chapters), 2)

            # Ingest into a fresh BookWorkspace
            ws_dir = Path(td) / "ws"
            ws = BookWorkspace.initialize(
                workdir=ws_dir,
                book_id="solitude",
                session_id="test-session",
                title=report.title,
                author=report.author,
                language=report.detected_language,
            )
            res = ingest_into_workspace(report, ws)

            self.assertEqual(res["session_id"], "test-session")
            self.assertEqual(res["chapters"], 2)
            self.assertTrue(ws.chapters_file.exists())
            self.assertIsNotNone(res["commit"])

    def test_ingest_cli_with_inherit(self) -> None:
        import json
        from pergamon.cli import main as cli_main
        from pergamon.workspace import SessionRegistry

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg_file = root / "registry.json"
            reg = SessionRegistry(registry_file=reg_file, default_sessions_root=root / "sessions")

            # Book 1
            ws1 = reg.create_session(
                book_id="book1",
                title="Book 1",
                author="Author",
                session_id="book-1",
            )
            lex1 = {"language": "ru", "terms": {"эланиум": {"stressed": "элАниум", "user_verified": True}}}
            ws1.lexicon_file.write_text(json.dumps(lex1), encoding="utf-8")

            # Book 2 text
            book2_file = root / "book2.txt"
            book2_file.write_text("# Book 2\nAuthor\n\nГлава 1. Новое начало\nЭланиум сверкал на солнце.\n", encoding="utf-8")

            ret = cli_main([
                "--registry-file", str(reg_file),
                "ingest", str(book2_file),
                "--id", "book-2",
                "--inherit", "book-1",
                "--dir", str(root / "ws_book2"),
            ])
            self.assertEqual(ret, 0)

            ws2 = reg.get_workspace("book-2")
            lex2 = json.loads(ws2.lexicon_file.read_text(encoding="utf-8"))
            self.assertIn("эланиум", lex2["terms"])
            self.assertEqual(ws2.load_metadata().inherited_from_session, "book-1")


if __name__ == "__main__":
    unittest.main()
