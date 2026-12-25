"""Ebook Ingestion & Structural Inspection Primitives for Pergamon (`pergamon inspect / ingest`).

Extracts canonical chapters, word/character metrics, language detection, cover artwork,
and estimates listening duration and TTS billing cost matrix before any API calls are made.
Supports `.epub`, `.fb2` (FictionBook XML), `.txt`, `.md`, and `.html`.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple
import warnings

from bs4 import BeautifulSoup

from pergamon.languages import load_language_pack
from pergamon.workspace import BookWorkspace


@dataclass
class CostEstimate:
    provider: str
    model: str
    estimated_cost_usd: float
    rate_description: str
    is_offline_free: bool = False


@dataclass
class ChapterSummary:
    chapter_num: int
    title: str
    char_count: int
    word_count: int
    estimated_minutes: float
    slug: str = ""


@dataclass
class EbookInspectionReport:
    file_path: str
    file_format: str
    title: str
    author: str
    detected_language: str
    total_chars: int
    total_words: int
    chapter_count: int
    estimated_duration_hours: float
    has_cover: bool = False
    chapters: List[ChapterSummary] = field(default_factory=list)
    cost_matrix: List[CostEstimate] = field(default_factory=list)


# Words/Chars per minute speaking rate baselines
CHARS_PER_MINUTE_RU = 880.0
CHARS_PER_MINUTE_EN = 920.0

_FRONT_BACK_MATTER_KEYWORDS = (
    "table of contents",
    "contents",
    "copyright",
    "all rights reserved",
    "acknowledgments",
    "acknowledgements",
    "about the author",
    "оглавление",
    "содержание",
    "все права защищены",
)


def detect_dominant_language(text: str) -> str:
    """Detect likely language pack code from script and diacritic frequency."""
    cyrillic_chars = len(re.findall(r"[\u0400-\u04FF]", text))
    latin_chars = len(re.findall(r"[a-zA-Z]", text))
    if cyrillic_chars > latin_chars:
        uk_specific = len(re.findall(r"[іїєґІЇЄҐ]", text))
        if uk_specific >= 2 or (cyrillic_chars > 0 and uk_specific / cyrillic_chars > 0.015):
            return "uk"
        return "ru"
    if latin_chars == 0:
        return "en"
    pl_chars = len(re.findall(r"[ąćęłńśźżĄĆĘŁŃŚŹŻ]", text))
    if pl_chars >= 2 and pl_chars / max(1, latin_chars) > 0.008:
        return "pl"
    de_chars = len(re.findall(r"[äßöüÄÖÜ]", text))
    if de_chars >= 2 and (
        "ß" in text
        or len(re.findall(r"\b(?:und|der|die|das|nicht|ein|eine|ist)\b", text, re.I)) >= 2
    ):
        return "de"
    fr_chars = len(re.findall(r"[àâçéèêëîïôùûüÿœæÀÂÇÉÈÊËÎÏÔÙÛÜŸŒÆ]", text))
    if fr_chars >= 2 and len(re.findall(r"\b(?:les|des|une|dans|pour|est|avec|que)\b", text, re.I)) >= 2:
        return "fr"
    return "en"


def compute_cost_matrix(total_chars: int, duration_hours: float) -> List[CostEstimate]:
    """Calculate projected production cost across cloud and local engines."""
    gemini_rate_per_hour = 0.565
    gemini_cost = round(duration_hours * gemini_rate_per_hour, 2)

    months_needed = max(1, int((total_chars / 1_000_000.0) + 0.99))
    sub_cost = 12.0 + (months_needed - 1) * 24.0
    eleven_api_cost = round((total_chars / 1000.0) * 0.18, 2)

    return [
        CostEstimate(
            provider="Google Gemini (OpenRouter)",
            model="gemini-3.8-flash-tts",
            estimated_cost_usd=gemini_cost,
            rate_description="~$0.565 / audio hour (~$0.011 / 1k text chars, empirical metering)",
            is_offline_free=False,
        ),
        CostEstimate(
            provider="ElevenLabs (Subscription)",
            model="Creator/Pro tier (1M chars/mo)",
            estimated_cost_usd=float(sub_cost),
            rate_description=f"~€11 first month promo, then €22/mo ({months_needed} mo quota needed for {total_chars:,} chars)",
            is_offline_free=False,
        ),
        CostEstimate(
            provider="ElevenLabs (API Pay-as-you-go)",
            model="eleven_multilingual_v2",
            estimated_cost_usd=eleven_api_cost,
            rate_description="~$0.18 / 1k chars on-demand API without monthly quota caps",
            is_offline_free=False,
        ),
        CostEstimate(
            provider="Local Offline TTS",
            model="Kokoro / Piper / Qwen3-TTS",
            estimated_cost_usd=0.00,
            rate_description="100% Free / Local GPU/NPU",
            is_offline_free=True,
        ),
    ]


def _clean_footnote_markers(text: str) -> str:
    """Strip inline numeric footnote markers like '[1]', '[23]' without touching '[Документ: ...]'."""
    return re.sub(r"\[\d{1,3}\]", "", text)


def _extract_text_and_chapters_from_txt(
    text: str, lang: str
) -> Tuple[str, str, List[Tuple[str, str]], Optional[bytes]]:
    """Extract chapters from plain text or Markdown based on language headings."""
    lines = text.splitlines()

    title = "Untitled Book"
    author = "Unknown Author"
    non_empty = [line.strip() for line in lines[:15] if line.strip()]
    if len(non_empty) >= 2:
        title = non_empty[0].strip("# ")
        author = non_empty[1].strip("# ")

    heading_words = {
        "uk": r"Розділ|Частина|Пролог|Епілог|Вступ|Висновок",
        "fr": r"Chapitre|Partie|Prologue|Épilogue|Introduction|Conclusion",
        "pl": r"Rozdział|Część|Prolog|Epilog|Wstęp|Zakończenie",
        "de": r"Kapitel|Teil|Prolog|Epilog|Einleitung|Schlusswort|Nachwort",
        "ru": r"Глава|Часть|Пролог|Эпилог|Введение|Заключение",
    }.get(lang, r"Chapter|Part|Prologue|Epilogue|Introduction|Conclusion")
    ch_regex = re.compile(
        rf"^(?:#+\s*)?(?:{heading_words})(?:\s+[\dIVXLCDMivxlcdm\w]+)?(?:\.|\:|\s+|$)(.*)$",
        re.I,
    )

    chapters: List[Tuple[str, str]] = []
    current_title = "Intro"
    current_lines: List[str] = []

    for line in lines:
        m = ch_regex.match(line.strip())
        if m:
            if current_lines:
                body = _clean_footnote_markers("\n".join(current_lines).strip())
                if current_title != "Intro" or len(body.split()) > 40:
                    chapters.append((current_title, body))
                current_lines = []
            current_title = line.strip().strip("# ")
        else:
            current_lines.append(line)

    if current_lines:
        body = _clean_footnote_markers("\n".join(current_lines).strip())
        if current_title != "Intro" or len(body.split()) > 40:
            chapters.append((current_title, body))

    return title, author, chapters, None


def _extract_from_epub(epub_path: Path) -> Tuple[str, str, List[Tuple[str, str]], Optional[bytes]]:
    """Parse EPUB container, extract structured chapters, strip footnotes, preserve scene breaks, and extract cover."""
    import ebooklib
    from ebooklib import epub

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        book = epub.read_epub(str(epub_path))

    title_meta = book.get_metadata("DC", "title")
    title = title_meta[0][0] if title_meta else epub_path.stem
    author_meta = book.get_metadata("DC", "creator")
    author = author_meta[0][0] if author_meta else "Unknown Author"

    # Extract cover image bytes if available
    cover_bytes: Optional[bytes] = None
    for item in book.get_items():
        itype = item.get_type()
        iname = (item.get_name() or "").lower()
        if itype == getattr(ebooklib, "ITEM_COVER", 10) or (
            itype == ebooklib.ITEM_IMAGE and "cover" in iname
        ):
            content = item.get_content()
            if content and len(content) > 100:
                cover_bytes = content
                break

    chapters: List[Tuple[str, str]] = []
    ch_idx = 1
    for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
        soup = BeautifulSoup(item.get_content(), "html.parser")
        for tag in soup(["script", "style", "head", "sup", "aside"]):
            tag.decompose()
        for a_tag in soup.find_all("a"):
            if a_tag.get("epub:type") == "noteref" or a_tag.get("type") == "note" or re.match(r"^\[\d+\]$", a_tag.get_text().strip()):
                a_tag.decompose()
        for hr in soup.find_all("hr"):
            hr.replace_with(soup.new_string("\n\n***\n\n"))

        heading = soup.find(["h1", "h2", "h3"])
        ch_title = heading.get_text().strip() if heading else f"Chapter {ch_idx}"

        paragraphs: List[str] = []
        for elem in soup.find_all(["p", "div"]):
            if elem.name == "div" and elem.find(["p", "div"]):
                continue
            txt = _clean_footnote_markers(elem.get_text().strip())
            if txt:
                paragraphs.append(txt)

        body = "\n\n".join(paragraphs) if paragraphs else _clean_footnote_markers(soup.get_text("\n\n").strip())
        low_title = ch_title.lower()
        low_body = body[:400].lower()
        if len(body.split()) < 80 and any(k in low_title or k in low_body for k in _FRONT_BACK_MATTER_KEYWORDS):
            continue
        if len(body) > 100:
            chapters.append((ch_title, body))
            ch_idx += 1

    return str(title), str(author), chapters, cover_bytes


def _extract_from_fb2(fb2_path: Path) -> Tuple[str, str, List[Tuple[str, str]], Optional[bytes]]:
    """Parse FictionBook (.fb2) XML, extract metadata, chapters, scene breaks, and base64 cover art."""
    raw_bytes = fb2_path.read_bytes()
    # Detect encoding from XML prolog or fallback to utf-8 / windows-1251
    prolog = raw_bytes[:250].decode("ascii", errors="ignore")
    enc_match = re.search(r'encoding=["\']([^"\']+)["\']', prolog, re.I)
    encoding = enc_match.group(1) if enc_match else "utf-8"
    try:
        xml_text = raw_bytes.decode(encoding)
    except Exception:
        xml_text = raw_bytes.decode("utf-8", errors="ignore")

    import warnings
    from bs4 import XMLParsedAsHTMLWarning
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(xml_text, "html.parser")

    title_tag = soup.find("book-title")
    title = title_tag.get_text().strip() if title_tag else fb2_path.stem

    author = "Unknown Author"
    author_tag = soup.find("author")
    if author_tag:
        first = author_tag.find("first-name")
        last = author_tag.find("last-name")
        parts = [p.get_text().strip() for p in (first, last) if p and p.get_text().strip()]
        if parts:
            author = " ".join(parts)

    # Extract binary cover image if present
    cover_bytes: Optional[bytes] = None
    binary_tag = soup.find("binary")
    if binary_tag and binary_tag.get_text().strip():
        try:
            cover_bytes = base64.b64decode(binary_tag.get_text().strip())
        except Exception:
            cover_bytes = None

    # Strip footnote links
    for a_tag in soup.find_all("a"):
        if a_tag.get("type") == "note" or re.match(r"^\[?\d+\]?$", a_tag.get_text().strip()):
            a_tag.decompose()

    chapters: List[Tuple[str, str]] = []
    bodies = [b for b in soup.find_all("body") if b.get("name") != "notes"]
    main_body = bodies[0] if bodies else soup

    sections = main_body.find_all("section", recursive=False) or main_body.find_all("section")
    ch_idx = 1
    for sec in sections:
        # Skip parent container sections that only wrap nested sections
        if sec.find("section"):
            continue
        title_elem = sec.find("title")
        raw_t = re.sub(r"<[^>]+>", " ", title_elem.get_text()) if title_elem else f"Chapter {ch_idx}"
        ch_title = " ".join(raw_t.split()) if raw_t.strip() else f"Chapter {ch_idx}"
        if title_elem:
            title_elem.decompose()

        paras: List[str] = []
        for child in sec.find_all(["p", "subtitle", "empty-line"]):
            if child.name == "empty-line":
                if paras and paras[-1] != "***":
                    paras.append("***")
            elif child.name == "subtitle":
                sub_t = _clean_footnote_markers(child.get_text().strip())
                paras.append(sub_t if sub_t else "***")
            else:
                p_t = _clean_footnote_markers(child.get_text().strip())
                if p_t:
                    paras.append(p_t)

        body = "\n\n".join(paras).strip()
        if len(body) > 40:
            chapters.append((ch_title, body))
            ch_idx += 1

    return title, author, chapters, cover_bytes


def _extract_ebook(path: Path) -> Tuple[str, str, str, List[Tuple[str, str]], Optional[bytes]]:
    """Unified extractor returning `(title, author, detected_lang, raw_chapters, cover_bytes)`."""
    ext = path.suffix.lower()
    if ext == ".epub":
        title, author, raw_chapters, cover_bytes = _extract_from_epub(path)
    elif ext == ".fb2":
        title, author, raw_chapters, cover_bytes = _extract_from_fb2(path)
    else:
        content = path.read_text(encoding="utf-8", errors="ignore")
        lang_probe = detect_dominant_language(content[:5000])
        title, author, raw_chapters, cover_bytes = _extract_text_and_chapters_from_txt(content, lang_probe)

    all_text = " ".join(body for _, body in raw_chapters)
    detected_lang = detect_dominant_language(all_text or title)
    return title, author, detected_lang, raw_chapters, cover_bytes


def inspect_ebook(path: Path | str) -> EbookInspectionReport:
    """Inspect any ebook file (.epub, .fb2, .txt, .md, .html) and generate feasibility report."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Ebook file not found: {p}")

    ext = p.suffix.lower()
    title, author, detected_lang, raw_chapters, cover_bytes = _extract_ebook(p)
    pack = load_language_pack(detected_lang)

    total_chars = sum(len(body) for _, body in raw_chapters)
    total_words = sum(len(body.split()) for _, body in raw_chapters)

    chars_per_min = CHARS_PER_MINUTE_RU if detected_lang == "ru" else CHARS_PER_MINUTE_EN
    est_duration_minutes = total_chars / chars_per_min
    est_duration_hours = round(est_duration_minutes / 60.0, 2)

    chapter_summaries: List[ChapterSummary] = []
    for idx, (ch_title, body) in enumerate(raw_chapters, 1):
        c_chars = len(body)
        c_words = len(body.split())
        c_mins = round(c_chars / chars_per_min, 1)
        chapter_summaries.append(
            ChapterSummary(
                chapter_num=idx,
                title=ch_title,
                char_count=c_chars,
                word_count=c_words,
                estimated_minutes=c_mins,
                slug=pack.slugify_title(ch_title, idx),
            )
        )

    cost_matrix = compute_cost_matrix(total_chars, est_duration_hours)

    return EbookInspectionReport(
        file_path=str(p.resolve()),
        file_format=ext,
        title=title,
        author=author,
        detected_language=detected_lang,
        total_chars=total_chars,
        total_words=total_words,
        chapter_count=len(raw_chapters),
        estimated_duration_hours=est_duration_hours,
        has_cover=cover_bytes is not None,
        chapters=chapter_summaries,
        cost_matrix=cost_matrix,
    )


def ingest_into_workspace(
    inspection: EbookInspectionReport,
    ws: BookWorkspace,
    raw_chapter_bodies: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Ingest inspected ebook into a Git-backed BookWorkspace, persisting chapter texts and initial script."""
    import json
    from pergamon.pipeline.script import build_workspace_script

    pack = load_language_pack(inspection.detected_language)
    chapters_dir = ws.source_dir / "chapters"
    chapters_dir.mkdir(parents=True, exist_ok=True)

    # Extract raw chapter texts and cover if source file exists
    extracted_bodies: List[str] = list(raw_chapter_bodies) if raw_chapter_bodies else []
    cover_bytes: Optional[bytes] = None
    src_path = Path(inspection.file_path)
    if not extracted_bodies and src_path.exists():
        _, _, _, raw_chapters, cover_bytes = _extract_ebook(src_path)
        extracted_bodies = [body for _, body in raw_chapters]

    if cover_bytes and not (ws.workdir / "cover.png").exists():
        (ws.workdir / "cover.png").write_bytes(cover_bytes)

    chapter_index_data = []
    for i, ch in enumerate(inspection.chapters):
        raw_body = extracted_bodies[i] if i < len(extracted_bodies) else ch.title
        raw_file = chapters_dir / f"ch{ch.chapter_num:02d}.txt"
        raw_file.write_text(raw_body, encoding="utf-8")

        slug = ch.slug or pack.slugify_title(ch.title, ch.chapter_num)
        chapter_index_data.append(
            {
                "chapter": ch.chapter_num,
                "chapter_num": ch.chapter_num,
                "title": ch.title,
                "slug": slug,
                "skip_heading": (ch.chapter_num == 0) or pack.is_non_numbered_chapter_title(ch.title),
                "source_file": f"source/chapters/ch{ch.chapter_num:02d}.txt",
                "char_count": ch.char_count,
                "word_count": ch.word_count,
                "estimated_minutes": ch.estimated_minutes,
            }
        )

    ws.chapters_file.write_text(
        json.dumps(chapter_index_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # Update metadata first so build_workspace_script reads the right language
    meta = ws.load_metadata()
    meta.title = inspection.title
    meta.author = inspection.author
    meta.language = inspection.detected_language
    meta.source_ebook = inspection.file_path
    meta.total_chapters = inspection.chapter_count
    ws.save_metadata(meta)

    # Build initial canonical annotated_script.json and populate start_idx / end_idx in chapter_index.json
    script_summary = build_workspace_script(ws)

    commit_sha = ws.checkpoint(
        "ingest",
        f"Ingested '{inspection.title}' ({inspection.chapter_count} chapters, "
        f"{script_summary['total_chunks']} chunks, {inspection.total_chars} chars, {inspection.estimated_duration_hours}h)",
    )

    return {
        "session_id": meta.session_id,
        "title": inspection.title,
        "author": inspection.author,
        "language": inspection.detected_language,
        "chapters": inspection.chapter_count,
        "total_chunks": script_summary["total_chunks"],
        "duration_hours": inspection.estimated_duration_hours,
        "commit": commit_sha,
    }
