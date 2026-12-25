"""Stage 3 & Pre-Synthesis Quality Gates (`pergamon/pipeline/verify.py`).

Enforces deterministic audiobook production invariants:
1. Zero LLM prompt leaks, JSON schema leaks, or foreign-script mojibake / mixed-script tokens.
2. Zero orphan punctuation-only active chunks (e.g. `"."`, `"—"`, `"»"`).
3. Zero unresolved `UNKNOWN SPEAKER` tags.
4. Zero 3rd-person self-mentions inside character dialogue blocks.
5. Zero adjacent/near-adjacent duplicate or substring-overlapping chunks (`duplicate_overlaps`).
6. Zero unconfigured speakers in `cast.json` (`unconfigured_speakers`) when `cast_registry` is provided.
7. Cast parity checks (`cast_parity_issues`): narrator voice overlaps, mixed-script entity keys,
   and similar-name entities with conflicting voices.
8. Strict forward monotonicity against source chapter texts (`monotonicity_anomalies`).
9. Advisory deep-audit checks (source/EPUB sentence coverage gaps, low source overlap chunks,
   same-chapter non-adjacent duplicates, broken punctuation splices, trapped narrator quotes).
10. Fixed-length in-place tombstoning (`tombstone_chunks`) so removing duplicate/erroneous chunks
    NEVER shifts array offsets or invalidates downstream `audio_cache/` WAV files.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
import xml.etree.ElementTree as ET
import zipfile

from bs4 import BeautifulSoup

from pergamon.languages.base import LanguagePack

BANNED_PROMPT_SUBSTRINGS = (
    "response was cut",
    "system:",
    "assistant:",
    "functioncall",
    "instituct",
    "//---",
    "ти-эйч-и",
)

# Hangul syllables range that appeared as mojibake in Problem 8 ("По-моем멘у")
MOJIBAKE_RE = re.compile(r"[\uAC00-\uD7AF]")
JSON_LEAK_RE = re.compile(
    r'(\{\s*"(?:speaker|text|instruct)"\s*:|"(?:speaker|instruct)"\s*:|```(?:json)?)',
    re.IGNORECASE,
)
NORM_ALNUM_RE = re.compile(r"[^\w]|_", re.UNICODE)
WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+|\n+")


def _clean_norm(s: str) -> str:
    return NORM_ALNUM_RE.sub("", s.lower())


def _norm_words(s: str) -> List[str]:
    return [w.lower().replace("ё", "е") for w in WORD_RE.findall(s)]


def _phonetic_fold(s: str) -> str:
    """Fold minor orthographic variants and doubled letters for fuzzy cast-entity parity matching."""
    folded = s.lower().replace("ё", "е").replace("э", "е").replace("й", "и")
    folded = re.sub(r"(.)\1+", r"\1", folded)
    return re.sub(r"[^a-zа-я0-9]", "", folded)


@dataclass
class ScriptAuditReport:
    """Structured audit report returned by `audit_annotated_script`."""

    total_chunks: int
    active_chunks: int
    tombstoned_chunks: int
    prompt_leaks: List[int] = field(default_factory=list)
    mojibake_chunks: List[int] = field(default_factory=list)
    mixed_script_tokens: List[Dict[str, Any]] = field(default_factory=list)
    json_leak_chunks: List[int] = field(default_factory=list)
    orphan_punctuation_chunks: List[int] = field(default_factory=list)
    unknown_speakers: List[int] = field(default_factory=list)
    self_mentions: List[int] = field(default_factory=list)
    duplicate_overlaps: List[Tuple[int, int]] = field(default_factory=list)
    unconfigured_speakers: List[str] = field(default_factory=list)
    monotonicity_anomalies: List[Dict[str, Any]] = field(default_factory=list)
    # Advisory deep-audit fields (fail `is_strictly_clean`, not default `is_clean`)
    missing_source_sentences: List[Dict[str, Any]] = field(default_factory=list)
    low_source_overlap_chunks: List[Dict[str, Any]] = field(default_factory=list)
    same_chapter_duplicates: List[Dict[str, Any]] = field(default_factory=list)
    weird_punctuation_chunks: List[int] = field(default_factory=list)
    narrator_quoted_dialogue: List[Dict[str, Any]] = field(default_factory=list)
    cast_parity_issues: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def is_clean(self) -> bool:
        return not (
            self.prompt_leaks
            or self.mojibake_chunks
            or self.mixed_script_tokens
            or self.json_leak_chunks
            or self.orphan_punctuation_chunks
            or self.unknown_speakers
            or self.duplicate_overlaps
            or self.unconfigured_speakers
            or self.monotonicity_anomalies
        )

    @property
    def has_advisories(self) -> bool:
        return bool(
            self.missing_source_sentences
            or self.low_source_overlap_chunks
            or self.same_chapter_duplicates
            or self.weird_punctuation_chunks
            or self.narrator_quoted_dialogue
            or self.cast_parity_issues
        )

    @property
    def is_strictly_clean(self) -> bool:
        return self.is_clean and not self.has_advisories


def _is_speaker_configured(
    speaker: str,
    cast_registry: Any,
    chapter_num: int = 0,
    dual_conjunctions: Sequence[str] = (" AND ", " І ", " ТА ", " ET ", " I ", " UND ", " И "),
) -> bool:
    """Return True if speaker (or both parts of a dual speaker) has a configured voice_id."""
    for sep in dual_conjunctions:
        if sep in speaker:
            parts = [p.strip() for p in speaker.split(sep, 1) if p.strip()]
            if len(parts) == 2:
                return all(
                    _is_speaker_configured(p, cast_registry, chapter_num, dual_conjunctions)
                    for p in parts
                )

    try:
        res = cast_registry.resolve(speaker, chapter_num=chapter_num)
    except KeyError:
        return False
    if res.entity_id == "unresolved":
        return False
    return bool(res.voice and res.voice.voice_id)


def check_cast_parity(
    cast_registry: Any,
    language_pack: Optional[LanguagePack] = None,
) -> List[Dict[str, Any]]:
    """Detect cast hygiene issues: narrator voice overlaps, mixed-script keys, and conflicting similar names."""
    issues: List[Dict[str, Any]] = []
    if cast_registry is None:
        return issues

    # 1. Narrator voice overlaps
    for voice_id, speakers in cast_registry.find_voice_overlaps():
        issues.append(
            {
                "kind": "narrator_voice_overlap",
                "voice_id": voice_id,
                "entities": speakers,
                "message": f"Voice '{voice_id}' is shared between NARRATOR and other entities: {speakers}",
            }
        )

    # 2. Mixed-script entity keys / canonical names / aliases
    if language_pack is not None:
        for eid, ent in cast_registry.entities.items():
            bad_tokens = sorted(
                set(
                    language_pack.find_mixed_script_tokens(eid)
                    + language_pack.find_mixed_script_tokens(ent.canonical_name)
                )
            )
            if bad_tokens:
                issues.append(
                    {
                        "kind": "mixed_script_entity",
                        "entity_id": eid,
                        "canonical_name": ent.canonical_name,
                        "tokens": bad_tokens,
                        "message": f"Entity '{eid}' ({ent.canonical_name}) mixes scripts: {bad_tokens}",
                    }
                )
        for alias in getattr(cast_registry, "aliases", []):
            bad_alias = language_pack.find_mixed_script_tokens(alias.surface_tag)
            if bad_alias:
                issues.append(
                    {
                        "kind": "mixed_script_alias",
                        "surface_tag": alias.surface_tag,
                        "entity_id": alias.entity_id,
                        "tokens": bad_alias,
                        "message": f"Alias '{alias.surface_tag}' mixes scripts: {bad_alias}",
                    }
                )

    # 3. Similar-name entities with conflicting voices (e.g. spelling/rank variants of the same character)
    entity_items = list(cast_registry.entities.items())
    for i in range(len(entity_items)):
        eid_a, ent_a = entity_items[i]
        vid_a = (ent_a.voice.voice_id if ent_a.voice else "").strip()
        if not vid_a:
            continue
        raw_a = (
            language_pack.strip_honorifics_for_entity_match(ent_a.canonical_name)
            if language_pack
            else ent_a.canonical_name.lower()
        )
        fold_a = _phonetic_fold(raw_a)
        if len(fold_a) < 5:
            continue
        for j in range(i + 1, len(entity_items)):
            eid_b, ent_b = entity_items[j]
            vid_b = (ent_b.voice.voice_id if ent_b.voice else "").strip()
            if not vid_b or vid_a == vid_b:
                continue
            raw_b = (
                language_pack.strip_honorifics_for_entity_match(ent_b.canonical_name)
                if language_pack
                else ent_b.canonical_name.lower()
            )
            fold_b = _phonetic_fold(raw_b)
            if len(fold_b) < 5:
                continue
            # Also skip distinct characters sharing only a short surname prefix unless very similar overall
            ratio = SequenceMatcher(None, fold_a, fold_b).ratio()
            threshold = 0.82 if min(len(fold_a), len(fold_b)) >= 6 else 0.85
            if ratio >= threshold:
                issues.append(
                    {
                        "kind": "conflicting_similar_name",
                        "entities": [
                            {"entity_id": eid_a, "canonical_name": ent_a.canonical_name, "voice_id": vid_a},
                            {"entity_id": eid_b, "canonical_name": ent_b.canonical_name, "voice_id": vid_b},
                        ],
                        "similarity": round(ratio, 3),
                        "message": (
                            f"Similar entities '{ent_a.canonical_name}' ({vid_a}) and "
                            f"'{ent_b.canonical_name}' ({vid_b}) have conflicting voices (sim={ratio:.2f})"
                        ),
                    }
                )

    return issues


def extract_epub_spine_texts(epub_path: Path) -> List[Tuple[str, str]]:
    """Extract ordered `(href, plain_text)` sections from an EPUB OPF spine using stdlib zipfile + bs4."""
    epub_path = Path(epub_path)
    if not epub_path.exists():
        raise FileNotFoundError(f"EPUB not found: {epub_path}")

    sections: List[Tuple[str, str]] = []
    with zipfile.ZipFile(epub_path, "r") as zf:
        names = set(zf.namelist())
        opf_path: Optional[str] = None
        if "META-INF/container.xml" in names:
            container_xml = ET.fromstring(zf.read("META-INF/container.xml"))
            for elem in container_xml.iter():
                if elem.tag.endswith("rootfile") and elem.attrib.get("full-path"):
                    opf_path = elem.attrib["full-path"]
                    break

        spine_hrefs: List[str] = []
        if opf_path and opf_path in names:
            opf_dir = str(Path(opf_path).parent)
            if opf_dir == ".":
                opf_dir = ""
            opf_xml = ET.fromstring(zf.read(opf_path))
            manifest: Dict[str, str] = {}
            for elem in opf_xml.iter():
                if elem.tag.endswith("item") and elem.attrib.get("id") and elem.attrib.get("href"):
                    href = elem.attrib["href"].split("#", 1)[0]
                    full = f"{opf_dir}/{href}" if opf_dir else href
                    manifest[elem.attrib["id"]] = full
            for elem in opf_xml.iter():
                if elem.tag.endswith("itemref") and elem.attrib.get("idref"):
                    idref = elem.attrib["idref"]
                    if idref in manifest and manifest[idref] in names:
                        spine_hrefs.append(manifest[idref])

        if not spine_hrefs:
            spine_hrefs = sorted(
                n for n in names if n.lower().endswith((".xhtml", ".html", ".htm"))
            )

        for href in spine_hrefs:
            raw_html = zf.read(href).decode("utf-8", errors="ignore")
            soup = BeautifulSoup(raw_html, "html.parser")
            for tag in soup(["script", "style"]):
                tag.decompose()
            text = soup.get_text(separator="\n")
            text = re.sub(r"[ \t\u00a0]+", " ", text)
            text = re.sub(r"\n\s*\n+", "\n", text).strip()
            if text:
                sections.append((href, text))

    return sections


def _load_chapter_source_texts(
    chapter_index: Optional[Sequence[Dict[str, Any]]],
    script: Sequence[Dict[str, Any]],
    source_chapters_dir: Optional[Path] = None,
    epub_path: Optional[Path] = None,
) -> Dict[int, str]:
    """Load source text per chapter number from `source/chapters/chXX.txt` and/or an EPUB file."""
    source_map: Dict[int, str] = {}
    if not chapter_index:
        return source_map

    if source_chapters_dir is not None and Path(source_chapters_dir).exists():
        for ch in chapter_index:
            c_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
            ch_txt = Path(source_chapters_dir) / f"ch{c_num:02d}.txt"
            if ch_txt.exists():
                txt = ch_txt.read_text(encoding="utf-8", errors="ignore").strip()
                if txt:
                    source_map[c_num] = txt

    if epub_path is not None and Path(epub_path).exists():
        missing_chs = [
            ch for ch in chapter_index
            if int(ch.get("chapter_num", ch.get("chapter", 0))) not in source_map
        ]
        if missing_chs:
            sections = extract_epub_spine_texts(Path(epub_path))
            norm_sections = [(href, text, _clean_norm(text)) for href, text in sections]
            # Anchor matching by first_p / opening active chunk / title
            last_sec_idx = -1
            for ch in chapter_index:
                c_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
                if c_num in source_map:
                    continue
                s_idx = int(ch.get("start_idx", 0))
                e_idx = int(ch.get("end_idx", -1))
                anchors: List[str] = []
                fp = _clean_norm(ch.get("first_p") or "")
                if len(fp) >= 20:
                    anchors.append(fp[:40])
                for item in script[s_idx : min(e_idx + 1, s_idx + 8)]:
                    nt = _clean_norm(item.get("text") or "")
                    if len(nt) >= 25:
                        anchors.append(nt[:40])
                        break
                title_norm = _clean_norm(ch.get("title") or "")
                if len(title_norm) >= 8:
                    anchors.append(title_norm[:30])

                matched_idx: Optional[int] = None
                for anc in anchors:
                    for idx_s in range(max(0, last_sec_idx + 1), len(norm_sections)):
                        if anc in norm_sections[idx_s][2]:
                            matched_idx = idx_s
                            break
                    if matched_idx is not None:
                        break
                if matched_idx is not None:
                    source_map[c_num] = norm_sections[matched_idx][1]
                    last_sec_idx = matched_idx

    return source_map


def _check_source_coverage_for_chapter(
    chapter_num: int,
    source_text: str,
    chapter_chunks: Sequence[Tuple[int, Dict[str, Any]]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Compare source chapter text vs. annotated chunks to detect missing sentences & low-overlap chunks."""
    missing_sentences: List[Dict[str, Any]] = []
    low_overlap: List[Dict[str, Any]] = []

    src_words_list = _norm_words(source_text)
    if not src_words_list:
        return missing_sentences, low_overlap
    src_norm = _clean_norm(source_text)
    src_word_set = set(src_words_list)
    src_bigrams = {(src_words_list[i], src_words_list[i + 1]) for i in range(len(src_words_list) - 1)}

    combined_script_text = " ".join((item.get("text") or "") for _, item in chapter_chunks)
    script_words_list = _norm_words(combined_script_text)
    script_word_set = set(script_words_list)
    script_norm = _clean_norm(combined_script_text)

    # 1. Missing source sentences (sentences >= 18 chars & >= 4 words with < 50% word overlap & no substring hit)
    for raw_sent in SENTENCE_SPLIT_RE.split(source_text):
        sent = raw_sent.strip()
        if len(sent) < 18:
            continue
        words = _norm_words(sent)
        if len(words) < 4:
            continue
        sent_norm = _clean_norm(sent)
        if sent_norm and sent_norm[:28] in script_norm:
            continue
        covered = sum(1 for w in words if w in script_word_set)
        cov_ratio = covered / len(words)
        if cov_ratio < 0.5:
            missing_sentences.append(
                {
                    "chapter_num": chapter_num,
                    "coverage": round(cov_ratio, 2),
                    "word_count": len(words),
                    "text_preview": sent[:100],
                }
            )

    # 2. Low source overlap chunks (active chunks >= 40 alnum chars with < 0.45 word overlap against source)
    for g_idx, item in chapter_chunks:
        text = (item.get("text") or "").strip()
        if len(_clean_norm(text)) < 40:
            continue
        c_words = _norm_words(text)
        if len(c_words) < 5:
            continue
        c_norm = _clean_norm(text)
        if c_norm[:32] in src_norm:
            continue
        word_hit = sum(1 for w in c_words if w in src_word_set) / len(c_words)
        bigram_hit = 0.0
        if len(c_words) >= 2:
            c_bgs = [(c_words[i], c_words[i + 1]) for i in range(len(c_words) - 1)]
            bigram_hit = sum(1 for bg in c_bgs if bg in src_bigrams) / len(c_bgs)
        if word_hit < 0.45 and bigram_hit < 0.25:
            low_overlap.append(
                {
                    "chapter_num": chapter_num,
                    "chunk_idx": g_idx,
                    "speaker": item.get("speaker", "NARRATOR"),
                    "word_overlap": round(word_hit, 2),
                    "bigram_overlap": round(bigram_hit, 2),
                    "text_preview": text[:100],
                }
            )

    return missing_sentences, low_overlap


def audit_annotated_script(
    script: Sequence[Dict[str, Any]],
    language_pack: LanguagePack,
    cast_registry: Optional[Any] = None,
    chapter_index: Optional[Sequence[Dict[str, Any]]] = None,
    source_chapters_dir: Optional[Path] = None,
    epub_path: Optional[Path] = None,
    check_source_coverage: bool = True,
) -> ScriptAuditReport:
    """Run deterministic quality gates and deep advisory checks across an annotated script array."""
    total = len(script)
    active = 0
    tombstoned = 0
    prompt_leaks: List[int] = []
    mojibake_chunks: List[int] = []
    mixed_script_tokens: List[Dict[str, Any]] = []
    json_leak_chunks: List[int] = []
    orphan_punctuation_chunks: List[int] = []
    unknown_speakers: List[int] = []
    self_mentions: List[int] = []
    duplicate_overlaps: List[Tuple[int, int]] = []
    unconfigured_set: set[str] = set()
    monotonicity_anomalies: List[Dict[str, Any]] = []
    missing_source_sentences: List[Dict[str, Any]] = []
    low_source_overlap_chunks: List[Dict[str, Any]] = []
    same_chapter_duplicates: List[Dict[str, Any]] = []
    weird_punctuation_chunks: List[int] = []
    narrator_quoted_dialogue: List[Dict[str, Any]] = []

    norm_texts: List[str] = []

    for idx, item in enumerate(script):
        text = (item.get("text") or "").strip()
        speaker = (item.get("speaker") or "NARRATOR").strip()

        if not text:
            tombstoned += 1
            norm_texts.append("")
            continue
        active += 1
        norm_t = _clean_norm(text)
        norm_texts.append(norm_t)

        if not norm_t:
            if not language_pack.is_scene_break(text):
                orphan_punctuation_chunks.append(idx)
            continue

        lower_text = text.lower()
        if any(bad in lower_text for bad in BANNED_PROMPT_SUBSTRINGS):
            prompt_leaks.append(idx)

        if JSON_LEAK_RE.search(text):
            json_leak_chunks.append(idx)

        if MOJIBAKE_RE.search(text):
            mojibake_chunks.append(idx)

        mixed = language_pack.find_mixed_script_tokens(text)
        if mixed:
            mixed_script_tokens.append({"chunk_idx": idx, "tokens": mixed})

        if speaker.upper() in language_pack.unknown_speaker_tags:
            unknown_speakers.append(idx)

        if language_pack.has_third_person_self_mention(text, speaker):
            self_mentions.append(idx)

        if language_pack.has_broken_narration_punctuation(text):
            weird_punctuation_chunks.append(idx)

        if speaker.upper() == "NARRATOR":
            quoted = language_pack.extract_quoted_dialogue_candidates(text)
            if quoted:
                narrator_quoted_dialogue.append(
                    {
                        "chunk_idx": idx,
                        "quotes": quoted[:3],
                        "text_preview": text[:100],
                    }
                )

        if cast_registry is not None and not _is_speaker_configured(
            speaker, cast_registry, dual_conjunctions=language_pack.dual_conjunctions
        ):
            unconfigured_set.add(speaker)

    # Adjacent / near-adjacent duplicate or substring-overlapping chunks (window of 3)
    for i in range(total):
        c_i = norm_texts[i]
        if len(c_i) < 25:
            continue
        for j in range(i + 1, min(i + 4, total)):
            c_j = norm_texts[j]
            if len(c_j) < 25:
                continue
            if c_i == c_j or (c_j in c_i and len(c_j) >= 25):
                duplicate_overlaps.append((i, j))

    # Non-adjacent same-chapter exact duplicates (>= 40 normalized chars)
    if chapter_index is not None:
        for ch in chapter_index:
            c_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
            s_idx = int(ch.get("start_idx", 0))
            e_idx = int(ch.get("end_idx", -1))
            seen_long: Dict[str, int] = {}
            for g_idx in range(s_idx, min(e_idx + 1, total)):
                nt = norm_texts[g_idx]
                if len(nt) < 40:
                    continue
                if nt in seen_long:
                    prev_idx = seen_long[nt]
                    if g_idx - prev_idx >= 4:
                        same_chapter_duplicates.append(
                            {
                                "chapter_num": c_num,
                                "first_idx": prev_idx,
                                "duplicate_idx": g_idx,
                                "text_preview": (script[g_idx].get("text") or "")[:80],
                            }
                        )
                else:
                    seen_long[nt] = g_idx

    # Optional monotonicity & source/EPUB coverage checks
    source_texts = _load_chapter_source_texts(
        chapter_index=chapter_index,
        script=script,
        source_chapters_dir=source_chapters_dir,
        epub_path=epub_path,
    )
    if chapter_index is not None and source_texts:
        for ch in chapter_index:
            c_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
            s_idx = int(ch.get("start_idx", 0))
            e_idx = int(ch.get("end_idx", -1))
            src_text = source_texts.get(c_num, "")
            if not src_text or e_idx < s_idx:
                continue
            clean_src = _clean_norm(src_text)
            if not clean_src:
                continue

            cur_pos = 0
            ch_pairs: List[Tuple[int, Dict[str, Any]]] = []
            for offset, e in enumerate(script[s_idx : e_idx + 1]):
                g_idx = s_idx + offset
                if (e.get("text") or "").strip():
                    ch_pairs.append((g_idx, e))
                norm_t = norm_texts[g_idx] if g_idx < len(norm_texts) else _clean_norm(e.get("text", ""))
                if len(norm_t) < 20:
                    continue
                snip = norm_t[: min(25, len(norm_t))]
                p_fwd = clean_src.find(snip, cur_pos)
                if p_fwd != -1:
                    cur_pos = p_fwd
                else:
                    snip_long = norm_t[: min(30, len(norm_t))]
                    p_any = clean_src.find(snip_long)
                    if p_any != -1:
                        jump_back = cur_pos - p_any
                        if jump_back > 150:
                            second_fwd = clean_src.find(snip[:18], cur_pos)
                            if second_fwd != -1:
                                cur_pos = second_fwd
                            else:
                                monotonicity_anomalies.append(
                                    {
                                        "chapter_num": c_num,
                                        "chunk_idx": g_idx,
                                        "speaker": e.get("speaker", "NARRATOR"),
                                        "jump_back_chars": jump_back,
                                        "text_preview": (e.get("text") or "")[:60],
                                    }
                                )

            if check_source_coverage:
                miss_sents, low_ov = _check_source_coverage_for_chapter(c_num, src_text, ch_pairs)
                missing_source_sentences.extend(miss_sents)
                low_source_overlap_chunks.extend(low_ov)

    cast_parity_issues = (
        check_cast_parity(cast_registry, language_pack=language_pack)
        if cast_registry is not None
        else []
    )

    return ScriptAuditReport(
        total_chunks=total,
        active_chunks=active,
        tombstoned_chunks=tombstoned,
        prompt_leaks=prompt_leaks,
        mojibake_chunks=mojibake_chunks,
        mixed_script_tokens=mixed_script_tokens,
        json_leak_chunks=json_leak_chunks,
        orphan_punctuation_chunks=orphan_punctuation_chunks,
        unknown_speakers=unknown_speakers,
        self_mentions=self_mentions,
        duplicate_overlaps=duplicate_overlaps,
        unconfigured_speakers=sorted(unconfigured_set),
        monotonicity_anomalies=monotonicity_anomalies,
        missing_source_sentences=missing_source_sentences,
        low_source_overlap_chunks=low_source_overlap_chunks,
        same_chapter_duplicates=same_chapter_duplicates,
        weird_punctuation_chunks=weird_punctuation_chunks,
        narrator_quoted_dialogue=narrator_quoted_dialogue,
        cast_parity_issues=cast_parity_issues,
    )


def tombstone_chunks(
    script: List[Dict[str, Any]], indices_to_zero: Sequence[int]
) -> int:
    """Zero out spurious/duplicate chunks in-place while preserving exact `len(script)`."""
    original_len = len(script)
    count = 0
    for idx in indices_to_zero:
        if 0 <= idx < original_len:
            script[idx]["text"] = ""
            script[idx]["instruct"] = ""
            count += 1
    assert len(script) == original_len, "Tombstoning must never alter script array length!"
    return count
