"""Stage 2: Deterministic & LLM-Assisted Script Segmentation, JSON Repair, and Speaker Attribution.

Strictly parameterized by `LanguagePack`:
1. `fix_mojibake` & Unicode zero-width/non-breaking space sanitation.
2. `is_isolated_heading` & `split_into_chunks` (preventing orphaned headings across chunk boundaries).
3. `clean_json_string`, `repair_json_array`, and `salvage_json_entries` (5-stage resilient parser
   that strips `<think>` tags, repairs unescaped internal quotes, and rejects CJK hallucinations).
4. `sanitize_entry`: enforces LanguagePack 3rd-person narration guards and speaker normalization.
5. `segment_chapter_text`: deterministic multi-voice or single-speaker segmentation from raw chapter text,
   automatically splitting embedded author stage directions (`[CHAR] -> [NARRATOR] -> [CHAR]`).
6. `build_workspace_script`: synchronizes `annotated_script.json`, `chapter_index.json` (`start_idx`, `end_idx`, `slug`),
   and discovers initial character entities in `cast.json`.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pergamon.languages import load_language_pack
from pergamon.languages.base import LanguagePack
from pergamon.pipeline.casting import (
    CastRegistry,
    CharacterEntity,
    RoleTier,
    VoiceProfile,
    _slugify_id,
    _tier_from_lines,
)
from pergamon.workspace import BookWorkspace

SINGLE_SPEAKER_MAX_CHARS = 500


def fix_mojibake(text: str) -> str:
    """Fix common mojibake characters resulting from CP1252-as-UTF8 decoding."""
    replacements = {
        "â€™": "’",
        "â€˜": "‘",
        "â€œ": "“",
        "â€\x9d": "”",
        "â€?": '"',
        "â€”": "—",
        "â€“": "–",
        "â€¦": "…",
    }
    for bad, good in replacements.items():
        text = text.replace(bad, good)
    # Strip stray Hangul mojibake syllables embedded inside Cyrillic/Latin words (e.g. "По-моем멘у")
    text = re.sub(r"[\uAC00-\uD7AF]+", "", text)
    return text


def is_isolated_heading(para: str) -> bool:
    """Detect chapter titles, section headers, or short title blocks."""
    lines = [line.strip() for line in para.splitlines() if line.strip()]
    if not lines or len(lines) > 3:
        return False
    if len(lines) == 1 and len(lines[0]) < 60:
        if re.match(
            r"^(?:chapter|part|prologue|epilogue|розділ|частина|вступ|висновок|"
            r"chapitre|partie|introduction|conclusion|rozdział|część|wstęp|zakończenie|"
            r"kapitel|teil|einleitung|schluss|глава|часть|пролог|эпилог|введение|заключение|примечани)\b",
            lines[0],
            re.IGNORECASE,
        ):
            return True
    return all(
        len(line) < 60
        and not line.startswith(("-", "–", "—", '"', "“", "„", "«", "»", "[", "..."))
        and not line.endswith((".", "...", "!", "?", "…", ";", ","))
        for line in lines
    )


def split_into_chunks(text: str, max_size: int = 3000) -> List[str]:
    """Split text into chunks at paragraph/sentence boundaries without orphaning headings."""
    paragraphs = re.split(r"\n\s*\n", text)
    chunks: List[str] = []
    current_chunk = ""

    for i, para in enumerate(paragraphs):
        para = para.strip()
        if not para:
            continue

        if is_isolated_heading(para) and current_chunk:
            next_len = len(paragraphs[i + 1].strip()) if i + 1 < len(paragraphs) else 0
            if len(current_chunk) + len(para) + next_len + 4 > max_size:
                chunks.append(current_chunk.strip())
                current_chunk = ""

        if len(current_chunk) + len(para) + 2 > max_size:
            if current_chunk:
                chunks.append(current_chunk.strip())
                current_chunk = ""

            if len(para) > max_size:
                sentences = re.split(r"(?<=[.!?…])\s+", para)
                for sentence in sentences:
                    if len(current_chunk) + len(sentence) + 1 > max_size:
                        if current_chunk:
                            chunks.append(current_chunk.strip())
                        current_chunk = sentence
                    else:
                        current_chunk += " " + sentence if current_chunk else sentence
            else:
                current_chunk = para
        else:
            current_chunk += "\n\n" + para if current_chunk else para

    if current_chunk:
        chunks.append(current_chunk.strip())

    return chunks


def clean_json_string(text: str) -> Optional[str]:
    """Clean thinking tags and markdown blocks, and extract the last valid JSON array from LLM output."""
    if not text:
        return None
    text = re.sub(r"<think>[\s\S]*?</think>", "", text)
    text = re.sub(r"<thinking>[\s\S]*?</thinking>", "", text)
    text = re.sub(r"<reflection>[\s\S]*?</reflection>", "", text)
    text = re.sub(r"<reasoning>[\s\S]*?</reasoning>", "", text)
    text = re.sub(r"<think>[\s\S]*$", "", text)
    text = re.sub(r"<thinking>[\s\S]*$", "", text)

    if "```" in text:
        matches = re.findall(r"```(?:json)?\s*([\s\S]*?)```", text)
        if matches:
            text = matches[-1].strip()

    array_candidates: List[str] = []
    i = 0
    while i < len(text):
        start = text.find("[", i)
        if start == -1:
            break
        bracket_count = 0
        end = -1
        in_string = False
        escape_next = False
        for j, char in enumerate(text[start:], start):
            if escape_next:
                escape_next = False
                continue
            if char == "\\":
                escape_next = True
                continue
            if char == '"' and not escape_next:
                in_string = not in_string
                continue
            if in_string:
                continue
            if char == "[":
                bracket_count += 1
            elif char == "]":
                bracket_count -= 1
                if bracket_count == 0:
                    end = j + 1
                    break
        if end != -1:
            array_candidates.append(text[start:end])
            i = end
        else:
            last_complete = text.rfind("}")
            if last_complete > start:
                array_candidates.append(text[start : last_complete + 1] + "]")
            break

    if not array_candidates:
        return None

    json_text = array_candidates[-1]

    def _fix_control_chars(match: re.Match) -> str:
        s = match.group(0)
        return s.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")

    return re.sub(r'"[^"\\]*(?:\\.[^"\\]*)*"', _fix_control_chars, json_text)


def sanitize_entry(
    entry: Dict[str, Any],
    language_pack: LanguagePack,
    character_aliases: Optional[Dict[str, str]] = None,
    lexicon_path: Optional[Path] = None,
    normalize_prosody: bool = False,
) -> Dict[str, Any]:
    """Normalize speaker and text, converting misattributed 3rd-person narration to NARRATOR."""
    e = dict(entry)
    spk = language_pack.normalize_speaker_tag(str(e.get("speaker", "")), character_aliases)
    txt = e.get("text", "")
    instruct = str(e.get("instruct") or e.get("instructor") or "").strip()
    e.pop("instructor", None)
    e["instruct"] = instruct

    if isinstance(txt, str):
        txt = fix_mojibake(txt)
        txt = re.sub(r"[\u00a0\u202f\u2007\u2060]", " ", txt)
        txt = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", txt)
        txt = re.sub(r" +", " ", txt).strip()
        if normalize_prosody:
            txt = language_pack.normalize_prosody_punctuation(txt, lexicon_path=lexicon_path)

        if spk != "NARRATOR":
            if re.search(r"\b(?:narration|narrator|narrative)\b", instruct, re.IGNORECASE):
                spk = "NARRATOR"
            else:
                clean_t = re.sub(r"^[–—\-]\s*", "", txt)
                if language_pack.is_third_person_narration(clean_t, known_names=[spk]):
                    spk = "NARRATOR"
                    if "tone" in instruct.lower():
                        e["instruct"] = "Neutral, descriptive narration."
                else:
                    txt = clean_t

    e["speaker"] = spk
    e["text"] = txt
    return e


def salvage_json_entries(
    json_text: str,
    language_pack: LanguagePack,
    character_aliases: Optional[Dict[str, str]] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Last resort: extract individual valid entries with regex when JSON array syntax is truncated."""
    entries: List[Dict[str, Any]] = []
    pattern = (
        r'\{\s*"speaker"\s*:\s*"([^"]*)"\s*,\s*"text"\s*:\s*"(.*?)"\s*,\s*"(?:instruct|instructor)"\s*:\s*"(.*?)"\s*\}'
    )
    for match in re.finditer(pattern, json_text, re.DOTALL):
        raw_entry = {
            "speaker": match.group(1).strip(),
            "text": match.group(2).replace('\\"', '"').replace("\\n", "\n").strip(),
            "instruct": match.group(3).replace('\\"', '"').replace("\\n", "\n").strip(),
        }
        entries.append(sanitize_entry(raw_entry, language_pack, character_aliases))

    return language_pack.split_embedded_dialogue_entries(entries, character_aliases) if entries else None


def repair_json_array(
    json_text: Optional[str],
    language_pack: LanguagePack,
    character_aliases: Optional[Dict[str, str]] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Attempt to parse and repair common LLM JSON array issues across 5 fallback stages."""
    if not json_text:
        return None

    cleaned = clean_json_string(json_text) or json_text

    def _filter_entries(lst: List[Any]) -> Optional[List[Dict[str, Any]]]:
        filtered = [
            sanitize_entry(item, language_pack, character_aliases)
            for item in lst
            if isinstance(item, dict)
        ]
        return language_pack.split_embedded_dialogue_entries(filtered, character_aliases) if filtered else None

    # Pass 0: Parse as-is
    try:
        res = json.loads(cleaned)
        if isinstance(res, list):
            return _filter_entries(res)
    except json.JSONDecodeError:
        pass

    # Pass 1: Add missing commas between objects
    fixed = re.sub(r"\}\s*\{", "},\n{", cleaned)
    try:
        res = json.loads(fixed)
        if isinstance(res, list):
            return _filter_entries(res)
    except json.JSONDecodeError:
        pass

    # Pass 2: Remove trailing commas before ]
    fixed = re.sub(r",\s*\]", "]", fixed)
    try:
        res = json.loads(fixed)
        if isinstance(res, list):
            return _filter_entries(res)
    except json.JSONDecodeError:
        pass

    # Pass 3: Escape unescaped internal double quotes inside "text": "..."
    def _fix_unescaped_text_quotes(s: str) -> str:
        def _repl(m: re.Match) -> str:
            inner_fixed = re.sub(r'(?<!\\)"', r'\"', m.group(2))
            return m.group(1) + inner_fixed + m.group(3)

        return re.sub(r'("text"\s*:\s*")([\s\S]*?)("\s*,\s*"(?:instruct|instructor)"\s*:)', _repl, s)

    try:
        fixed_quotes = _fix_unescaped_text_quotes(fixed)
        res = json.loads(fixed_quotes)
        if isinstance(res, list):
            return _filter_entries(res)
    except Exception:
        pass

    # Pass 4: Regex extraction
    salvaged = salvage_json_entries(cleaned, language_pack, character_aliases)
    if salvaged:
        return salvaged

    # Pass 5: Truncate at last complete object
    last_complete = cleaned.rfind("},")
    if last_complete > 0:
        try:
            truncated = cleaned[: last_complete + 1] + "]"
            if not truncated.strip().startswith("["):
                truncated = "[" + truncated
            res = json.loads(truncated)
            if isinstance(res, list):
                return _filter_entries(res)
        except json.JSONDecodeError:
            pass

    return None


def segment_chapter_text(
    text: str,
    language_pack: LanguagePack,
    single_speaker: bool = False,
    default_speaker: str = "NARRATOR",
    character_aliases: Optional[Dict[str, str]] = None,
    chapter_title: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Deterministically segment raw chapter text into script entries (`speaker`, `text`, `instruct`)."""
    cleaned_text = fix_mojibake(text or "").strip()
    if not cleaned_text:
        return []

    if single_speaker:
        segments = split_into_chunks(cleaned_text, max_size=SINGLE_SPEAKER_MAX_CHARS)
        return [
            {"speaker": default_speaker, "text": seg, "instruct": "Neutral narration."}
            for seg in segments
            if seg.strip()
        ]

    # Split into paragraphs: preserve blank-line paragraphs and also split lines starting with dialogue markers
    raw_lines = cleaned_text.splitlines()
    paragraphs: List[str] = []
    cur_lines: List[str] = []

    for line in raw_lines:
        sline = line.strip()
        if not sline:
            if cur_lines:
                paragraphs.append(" ".join(cur_lines))
                cur_lines = []
            continue
        if language_pack.is_scene_break(sline) or language_pack.is_dialogue_paragraph(sline):
            if cur_lines:
                paragraphs.append(" ".join(cur_lines))
                cur_lines = []
            paragraphs.append(sline)
        else:
            cur_lines.append(sline)

    if cur_lines:
        paragraphs.append(" ".join(cur_lines))

    raw_entries: List[Dict[str, Any]] = []
    max_chunk = max(300, language_pack.metadata.max_chunk_chars)

    for idx_p, para in enumerate(paragraphs):
        para = para.strip()
        if not para:
            continue
        if idx_p == 0 and chapter_title and para.rstrip(".").lower() == chapter_title.rstrip(".").lower():
            continue
        if language_pack.is_scene_break(para):
            raw_entries.append({"speaker": "NARRATOR", "text": para, "instruct": "Scene break."})
            continue

        if language_pack.is_dialogue_paragraph(para):
            clean_speech = re.sub(r"^\s*[—–−-]\s*", "", para).strip()
            raw_entries.append(
                {
                    "speaker": "CHARACTER",
                    "text": clean_speech,
                    "instruct": "Direct speech.",
                }
            )
        else:
            for chunk in split_into_chunks(para, max_size=max_chunk):
                raw_entries.append(
                    {
                        "speaker": "NARRATOR",
                        "text": chunk,
                        "instruct": "Neutral narration.",
                    }
                )

    split_entries = language_pack.split_embedded_dialogue_entries(raw_entries, character_aliases)
    return [sanitize_entry(e, language_pack, character_aliases) for e in split_entries if e.get("text", "").strip()]


def sync_cast_from_script(
    ws: BookWorkspace,
    script: Sequence[Dict[str, Any]],
    chapters: Sequence[Dict[str, Any]],
) -> CastRegistry:
    """Update `cast.json` with line counts, chapter presence, sample quotes, and newly discovered speakers."""
    cast_reg = CastRegistry()
    if ws.cast_file.exists():
        try:
            cast_reg = CastRegistry.from_dict(json.loads(ws.cast_file.read_text(encoding="utf-8")))
        except Exception:
            cast_reg = CastRegistry()

    if "narrator" not in cast_reg.entities:
        cast_reg.add_entity(
            CharacterEntity(
                entity_id="narrator",
                canonical_name="NARRATOR",
                role_tier=RoleTier.NARRATOR,
                voice=VoiceProfile(voice_id="Algieba", warmth_db=2.5),
            )
        )

    ch_bounds = [
        (int(c.get("chapter_num", c.get("chapter", 0))), int(c["start_idx"]), int(c["end_idx"]))
        for c in chapters
        if "start_idx" in c and "end_idx" in c
    ]

    speaker_lines: Dict[str, int] = {}
    speaker_quotes: Dict[str, List[str]] = {}
    speaker_chapters: Dict[str, set[int]] = {}

    for idx, item in enumerate(script):
        txt = (item.get("text") or "").strip()
        if not txt:
            continue
        spk = (item.get("speaker") or "NARRATOR").strip().upper()
        speaker_lines[spk] = speaker_lines.get(spk, 0) + 1
        quotes = speaker_quotes.setdefault(spk, [])
        if len(quotes) < 3 and 20 <= len(txt) <= 220:
            quotes.append(txt)
        for ch_num, s_i, e_i in ch_bounds:
            if s_i <= idx <= e_i:
                speaker_chapters.setdefault(spk, set()).add(ch_num)
                break

    for spk, count in speaker_lines.items():
        # Check if speaker already resolves in cast_reg
        try:
            resolved = cast_reg.resolve(spk)
            ent = cast_reg.entities[resolved.entity_id]
            ent.line_count = max(ent.line_count, count)
            ent.chapters_present = sorted(set(ent.chapters_present) | speaker_chapters.get(spk, set()))
            for q in speaker_quotes.get(spk, []):
                if q not in ent.sample_quotes and len(ent.sample_quotes) < 5:
                    ent.sample_quotes.append(q)
        except KeyError:
            eid = _slugify_id(spk)
            cast_reg.add_entity(
                CharacterEntity(
                    entity_id=eid,
                    canonical_name=spk,
                    role_tier=_tier_from_lines(spk, count),
                    line_count=count,
                    chapters_present=sorted(speaker_chapters.get(spk, set())),
                    sample_quotes=speaker_quotes.get(spk, []),
                )
            )

    cast_reg.save(ws.cast_file)
    return cast_reg


def build_workspace_script(
    ws: BookWorkspace,
    single_speaker: bool = False,
    default_speaker: str = "NARRATOR",
    chapter_filter: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """Segment raw chapter text files in `source/chapters/` into `annotated_script.json` and update `chapter_index.json`."""
    meta = ws.load_metadata()
    pack = load_language_pack(meta.language)

    if not ws.chapters_file.exists():
        raise FileNotFoundError(f"Missing chapter_index.json at {ws.chapters_file}")

    chapters = json.loads(ws.chapters_file.read_text(encoding="utf-8"))
    existing_script: List[Dict[str, Any]] = []
    if ws.script_file.exists():
        try:
            existing_script = json.loads(ws.script_file.read_text(encoding="utf-8"))
        except Exception:
            existing_script = []

    # Build alias map from existing cast.json if available
    character_aliases: Dict[str, str] = {}
    if ws.cast_file.exists():
        try:
            cast_reg = CastRegistry.from_dict(json.loads(ws.cast_file.read_text(encoding="utf-8")))
            for al in cast_reg.aliases:
                if al.entity_id in cast_reg.entities:
                    character_aliases[al.surface_tag.upper()] = cast_reg.entities[al.entity_id].canonical_name.upper()
        except Exception:
            pass

    new_script: List[Dict[str, Any]] = []
    chapters_dir = ws.source_dir / "chapters"
    segmented_chapters = 0

    for ch in chapters:
        ch_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
        ch_title = (ch.get("title") or f"Chapter {ch_num}").strip()
        raw_file = chapters_dir / f"ch{ch_num:02d}.txt"

        should_process = (chapter_filter is None) or (ch_num in chapter_filter)
        if should_process and raw_file.exists():
            raw_text = raw_file.read_text(encoding="utf-8")
            entries = segment_chapter_text(
                raw_text,
                language_pack=pack,
                single_speaker=single_speaker,
                default_speaker=default_speaker,
                character_aliases=character_aliases,
            )
            if not entries:
                entries = [{"speaker": "NARRATOR", "text": ch_title, "instruct": "Neutral narration."}]
            segmented_chapters += 1
        elif "start_idx" in ch and "end_idx" in ch and existing_script:
            entries = existing_script[int(ch["start_idx"]) : int(ch["end_idx"]) + 1]
        else:
            entries = [{"speaker": "NARRATOR", "text": ch_title, "instruct": "Neutral narration."}]

        s_idx = len(new_script)
        new_script.extend(entries)
        e_idx = len(new_script) - 1

        ch["chapter"] = ch_num
        ch["chapter_num"] = ch_num
        ch["start_idx"] = s_idx
        ch["end_idx"] = e_idx
        ch["chunk_count"] = len(entries)
        if not ch.get("slug"):
            ch["slug"] = pack.slugify_title(ch_title, ch_num)
        if "skip_heading" not in ch:
            ch["skip_heading"] = (ch_num == 0) or pack.is_non_numbered_chapter_title(ch_title)
        if not ch.get("first_p") and entries:
            ch["first_p"] = entries[0].get("text", "")[:60]

    ws.script_file.write_text(json.dumps(new_script, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ws.chapters_file.write_text(json.dumps(chapters, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    cast_reg = sync_cast_from_script(ws, new_script, chapters)

    return {
        "session_id": meta.session_id,
        "chapters_segmented": segmented_chapters,
        "total_chapters": len(chapters),
        "total_chunks": len(new_script),
        "discovered_entities": len(cast_reg.entities),
    }


def realign_chapter_index(
    ws: BookWorkspace,
    epub_path: Optional[Path] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Detect (and optionally repair) chapter boundary shifts against source chapter opening anchors.

    Scans `annotated_script.json` monotonically for each chapter's opening anchor from
    `source/chapters/chXX.txt` (or `epub_path` / `first_p`). When `apply=True`, updates
    `chapter_index.json` monotonically and relocates unchanged boundary WAVs via atomic staging.
    """
    import shutil
    import uuid
    from pergamon.pipeline.verify import _clean_norm, _load_chapter_source_texts

    chapters: List[Dict[str, Any]] = json.loads(ws.chapters_file.read_text(encoding="utf-8"))
    script: List[Dict[str, Any]] = json.loads(ws.script_file.read_text(encoding="utf-8"))
    src_dir = (ws.source_dir / "chapters") if (ws.source_dir / "chapters").exists() else None
    source_texts = _load_chapter_source_texts(
        chapter_index=chapters,
        script=script,
        source_chapters_dir=src_dir,
        epub_path=epub_path,
    )

    norm_chunks = [_clean_norm(item.get("text") or "") for item in script]
    detected_starts: List[int] = []
    search_cursor = 0

    for i, ch in enumerate(chapters):
        c_num = int(ch.get("chapter_num", ch.get("chapter", i)))
        old_s = int(ch.get("start_idx", 0))
        if i == 0:
            detected_starts.append(0)
            search_cursor = 1
            continue

        # Collect candidate anchors from source text first, then `first_p`
        anchors: List[str] = []
        src_txt = source_texts.get(c_num, "")
        if src_txt:
            for line in src_txt.splitlines():
                clean_line = _clean_norm(line)
                if len(clean_line) >= 20:
                    anchors.append(clean_line[:35])
                    if len(anchors) >= 3:
                        break
        fp_norm = _clean_norm(ch.get("first_p") or "")
        if len(fp_norm) >= 18:
            anchors.append(fp_norm[:35])

        matched: Optional[int] = None
        for anc in anchors:
            for idx in range(search_cursor, len(norm_chunks)):
                nt = norm_chunks[idx]
                if not nt:
                    continue
                if anc[:25] in nt or (len(nt) >= 18 and nt[:25] in anc):
                    matched = idx
                    break
            if matched is not None:
                break

        if matched is None:
            matched = max(search_cursor, old_s)
        detected_starts.append(matched)
        search_cursor = matched + 1

    changes: List[Dict[str, Any]] = []
    updated_chapters: List[Dict[str, Any]] = []
    for i, ch in enumerate(chapters):
        c_num = int(ch.get("chapter_num", ch.get("chapter", i)))
        old_s = int(ch.get("start_idx", 0))
        old_e = int(ch.get("end_idx", -1))
        new_s = detected_starts[i]
        new_e = (detected_starts[i + 1] - 1) if (i + 1 < len(chapters)) else (len(script) - 1)
        if new_s != old_s or new_e != old_e:
            changes.append(
                {
                    "chapter_num": c_num,
                    "old_start": old_s,
                    "old_end": old_e,
                    "new_start": new_s,
                    "new_end": new_e,
                    "delta_start": new_s - old_s,
                }
            )
        new_ch = dict(ch)
        new_ch["start_idx"] = new_s
        new_ch["end_idx"] = new_e
        new_ch["chunk_count"] = max(0, new_e - new_s + 1)
        updated_chapters.append(new_ch)

    moved_wavs = 0
    if apply and changes:
        # Relocate any block WAVs whose canonical chunk index moved to a different chapter folder
        stage_dir = ws.audio_cache_dir / f".realign_stage_{uuid.uuid4().hex[:8]}"
        staged: List[Tuple[Path, Path]] = []
        new_owner: Dict[int, int] = {}
        for ch in updated_chapters:
            cn = int(ch.get("chapter_num", ch.get("chapter", 0)))
            for idx in range(int(ch["start_idx"]), int(ch["end_idx"]) + 1):
                new_owner[idx] = cn

        block_re = re.compile(r"^block_(\d{5})_(\d{5})_.+\.wav$")
        try:
            for ch in chapters:
                cn = int(ch.get("chapter_num", ch.get("chapter", 0)))
                ch_dir = ws.audio_cache_dir / f"ch{cn:02d}"
                if not ch_dir.exists():
                    continue
                for wav in sorted(ch_dir.glob("block_*.wav")):
                    m = block_re.match(wav.name)
                    if not m:
                        continue
                    bs, be = int(m.group(1)), int(m.group(2))
                    target_cn = new_owner.get(bs)
                    if target_cn is not None and target_cn == new_owner.get(be) and target_cn != cn:
                        stage_dir.mkdir(parents=True, exist_ok=True)
                        dst_dir = ws.audio_cache_dir / f"ch{target_cn:02d}"
                        dst_dir.mkdir(parents=True, exist_ok=True)
                        tmp_p = stage_dir / f"{cn:02d}_{wav.name}"
                        shutil.move(str(wav), str(tmp_p))
                        staged.append((tmp_p, dst_dir / wav.name))
            for tmp_p, dst_p in staged:
                if dst_p.exists() or dst_p.is_symlink():
                    dst_p.unlink()
                shutil.move(str(tmp_p), str(dst_p))
                moved_wavs += 1
        finally:
            if stage_dir.exists():
                try:
                    stage_dir.rmdir()
                except OSError:
                    pass

        ws.chapters_file.write_text(
            json.dumps(updated_chapters, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return {
        "apply": apply,
        "total_chapters": len(chapters),
        "shifts_detected": len(changes),
        "changes": changes,
        "moved_boundary_wavs": moved_wavs,
    }
