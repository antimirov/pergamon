"""AI Agent-First Operational Primitives (`pergamon/pipeline/ops.py`).

Implements the four missing AI Agent-First ergonomics identified during the architecture review:
1. `get_pipeline_status` (`pergamon status`): State-machine compass, delta uncast speakers,
   delta unverified lexicon terms, cache health, and `recommended_next_command`.
2. `locate_audio_timestamp` (`pergamon locate`): Maps `MM:SS` or `HH:MM:SS` playback timestamps
   directly to exact `block_XXXXX_YYYYY_SPEAKER.wav`, `chunk_idx`, speaker, and text.
3. `surgical_repair` (`pergamon repair`): Atomic `speaker`, `text`, `tombstone`, and `split-action`
   repairs that preserve `len(annotated_script.json)` and purge ONLY the affected WAV block(s).
4. `render_scene_preview` (`pergamon preview`): Multi-voice scene preview generator before committing
   to a full chapter render.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional, Sequence, Tuple
import uuid

from pergamon.languages import load_language_pack
from pergamon.pipeline.casting import CastRegistry
from pergamon.pipeline.lexicon import list_lexicon_terms
from pergamon.pipeline.synthesize import (
    AudioBlockSpec,
    _render_block_with_dual_support,
    assemble_chapter_audio,
    audit_chapter_cache,
    build_chapter_timeline,
    group_consecutive_chunks,
)
from pergamon.pipeline.verify import _is_speaker_configured, audit_annotated_script, tombstone_chunks
from pergamon.workspace import BookWorkspace


def parse_timestamp_to_ms(ts_str: str) -> int:
    """Parse 'MM:SS', 'HH:MM:SS', 'MM:SS.d', or raw seconds into milliseconds."""
    clean = ts_str.strip()
    if not clean:
        raise ValueError("Empty timestamp string")
    parts = clean.split(":")
    if len(parts) == 1:
        return int(round(float(parts[0]) * 1000))
    if len(parts) == 2:
        mins = int(parts[0])
        secs = float(parts[1])
        return int(round((mins * 60 + secs) * 1000))
    if len(parts) == 3:
        hrs = int(parts[0])
        mins = int(parts[1])
        secs = float(parts[2])
        return int(round((hrs * 3600 + mins * 60 + secs) * 1000))
    raise ValueError(f"Invalid timestamp format: '{ts_str}'. Expected MM:SS or HH:MM:SS.")


def _find_chapter_for_chunk(chapters: List[Dict[str, Any]], chunk_idx: int) -> Optional[Dict[str, Any]]:
    for ch in chapters:
        s_idx = int(ch.get("start_idx", 0))
        e_idx = int(ch.get("end_idx", -1))
        if s_idx <= chunk_idx <= e_idx:
            return ch
    return None


def get_pipeline_status(
    workspace: BookWorkspace,
    chapter_num: Optional[int] = None,
) -> Dict[str, Any]:
    """Compute a complete state-machine compass and next-action recommendation for an AI Agent."""
    sess_status = workspace.get_status()
    meta = workspace.load_metadata()
    pack = load_language_pack(meta.language)

    has_script = workspace.script_file.exists()
    has_chapters = workspace.chapters_file.exists()
    script: List[Dict[str, Any]] = []
    chapters: List[Dict[str, Any]] = []

    if has_script:
        try:
            script = json.loads(workspace.script_file.read_text(encoding="utf-8"))
        except Exception:
            script = []
    if has_chapters:
        try:
            chapters = json.loads(workspace.chapters_file.read_text(encoding="utf-8"))
        except Exception:
            chapters = []

    cast_reg = CastRegistry()
    if workspace.cast_file.exists():
        try:
            cast_reg = CastRegistry.from_dict(json.loads(workspace.cast_file.read_text(encoding="utf-8")))
        except Exception:
            cast_reg = CastRegistry()

    # 1. Script & Verification metrics
    if script:
        audit_rep = audit_annotated_script(
            script,
            pack,
            cast_registry=cast_reg,
            chapter_index=chapters if chapters else None,
            source_chapters_dir=(workspace.source_dir / "chapters") if (workspace.source_dir / "chapters").exists() else None,
        )
    else:
        audit_rep = None

    # 2. Lexicon metrics
    all_lex = list_lexicon_terms(workspace, unverified_only=False)
    unverified_lex = [t["term"] for t in all_lex if not t["user_verified"]]

    # 3. Cast metrics
    unvoiced_entities = [
        eid for eid, ent in cast_reg.entities.items() if not (ent.voice and ent.voice.voice_id)
    ]
    voice_overlaps = [
        {"voice_id": vid, "speakers": spks} for vid, spks in cast_reg.find_voice_overlaps()
    ]

    # 4. Chapter-level & book-level cache / master status
    chapters_summary: List[Dict[str, Any]] = []
    chapters_100_cached = 0
    chapters_mastered = 0
    next_incomplete_chapter: Optional[int] = None
    target_chapter_detail: Optional[Dict[str, Any]] = None

    book_prefix = (meta.book_id or "book").replace("-", "_")

    for ch in chapters:
        c_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
        s_idx = int(ch.get("start_idx", 0))
        e_idx = int(ch.get("end_idx", -1))
        ch_title = (ch.get("title") or "").strip()
        slug = ch.get("slug") or pack.slugify_title(ch_title, c_num)
        skip_heading = bool(ch.get("skip_heading", False)) or pack.is_non_numbered_chapter_title(ch_title)

        ch_chunks = script[s_idx : e_idx + 1] if script and e_idx >= s_idx else []
        ch_cache_dir = workspace.audio_cache_dir / f"ch{c_num:02d}"
        cache_audit = audit_chapter_cache(
            chapter_num=c_num,
            chapter_chunks=ch_chunks,
            start_idx=s_idx,
            chapter_cache_dir=ch_cache_dir,
            skip_heading=skip_heading,
            language_pack=pack,
            book_title=meta.title,
        )

        mp3_name = f"{book_prefix}_ch{c_num:02d}_{slug}.mp3"
        out_mp3 = workspace.audio_output_dir / mp3_name
        final_mp3s = list(workspace.final_book_dir.rglob(mp3_name)) if workspace.final_book_dir.exists() else []
        master_exists = out_mp3.exists() or bool(final_mp3s)

        if cache_audit.is_100_percent_cached_and_valid:
            chapters_100_cached += 1
        elif next_incomplete_chapter is None:
            next_incomplete_chapter = c_num

        if master_exists:
            chapters_mastered += 1

        # Find speakers in this chapter that lack a configured voice
        ch_uncast_speakers: List[str] = []
        seen_spks: set[str] = set()
        for item in ch_chunks:
            if not (item.get("text") or "").strip():
                continue
            spk = (item.get("speaker") or "NARRATOR").strip()
            if spk not in seen_spks:
                seen_spks.add(spk)
                if not _is_speaker_configured(spk, cast_reg, chapter_num=c_num):
                    ch_uncast_speakers.append(spk)

        if master_exists and cache_audit.is_100_percent_cached_and_valid:
            ch_state = "MASTERED"
        elif cache_audit.is_100_percent_cached_and_valid:
            ch_state = "CACHED"
        elif not ch_uncast_speakers and (audit_rep and audit_rep.is_clean):
            ch_state = "CAST_READY"
        elif ch_chunks:
            ch_state = "SEGMENTED"
        else:
            ch_state = "RAW"

        info = {
            "chapter_num": c_num,
            "title": ch_title,
            "slug": slug,
            "state": ch_state,
            "total_blocks": cache_audit.total_blocks,
            "cached_blocks": cache_audit.cached_blocks,
            "missing_blocks_count": len(cache_audit.missing_blocks),
            "hardlinked_count": len(cache_audit.hardlinked_files),
            "corrupted_count": len(cache_audit.corrupted_files),
            "duration_mismatches_count": len(cache_audit.duration_mismatches),
            "uncast_speakers": ch_uncast_speakers,
            "estimated_missing_cost_usd": cache_audit.estimated_missing_cost_usd,
            "duration_sec": cache_audit.total_duration_sec,
            "master_mp3_exists": master_exists,
            "master_mp3_path": str(final_mp3s[0]) if final_mp3s else (str(out_mp3) if out_mp3.exists() else ""),
        }
        chapters_summary.append(info)
        if chapter_num is not None and c_num == chapter_num:
            target_chapter_detail = info

    # Determine overall pipeline state & recommended next command
    sid = sess_status.session_id
    if not script:
        overall_state = "RAW"
        rec_cmd = f"pergamon script build -s {sid}"
    elif audit_rep and (audit_rep.prompt_leaks or audit_rep.mojibake_chunks or audit_rep.unknown_speakers or audit_rep.duplicate_overlaps):
        overall_state = "ATTRIBUTED"
        rec_cmd = f"pergamon verify -s {sid} --json"
    elif unverified_lex:
        overall_state = "VERIFIED"
        rec_cmd = f"pergamon lexicon list -s {sid} --unverified"
    elif target_chapter_detail and target_chapter_detail["uncast_speakers"]:
        overall_state = "VERIFIED"
        first_uncast = target_chapter_detail["uncast_speakers"][0]
        rec_cmd = f"pergamon cast audition -s {sid} --entity \"{first_uncast}\" --render"
    elif unvoiced_entities:
        overall_state = "VERIFIED"
        rec_cmd = f"pergamon cast audition -s {sid} --entity \"{unvoiced_entities[0]}\" --render"
    elif target_chapter_detail and target_chapter_detail["state"] != "MASTERED":
        overall_state = target_chapter_detail["state"]
        c_n = target_chapter_detail["chapter_num"]
        if target_chapter_detail["state"] == "CACHED":
            rec_cmd = f"pergamon synthesize -s {sid} --chapter {c_n} --assemble-only"
        else:
            rec_cmd = f"pergamon synthesize -s {sid} --chapter {c_n}"
    elif chapters and chapters_mastered == len(chapters):
        overall_state = "MASTERED"
        rec_cmd = f"pergamon cache-audit -s {sid}"
    elif next_incomplete_chapter is not None:
        overall_state = "CAST_READY"
        rec_cmd = f"pergamon synthesize -s {sid} --chapter {next_incomplete_chapter}"
    else:
        overall_state = "CACHED"
        rec_cmd = f"pergamon synthesize -s {sid} --chapter 0 --assemble-only"

    return {
        "session_id": sid,
        "title": meta.title,
        "author": meta.author,
        "language": meta.language,
        "overall_state": overall_state,
        "is_running": sess_status.is_running,
        "active_task": sess_status.active_task,
        "script": {
            "total_chunks": audit_rep.total_chunks if audit_rep else 0,
            "active_chunks": audit_rep.active_chunks if audit_rep else 0,
            "tombstoned_chunks": audit_rep.tombstoned_chunks if audit_rep else 0,
            "is_clean": audit_rep.is_clean if audit_rep else False,
            "unknown_speakers": len(audit_rep.unknown_speakers) if audit_rep else 0,
            "self_mentions": len(audit_rep.self_mentions) if audit_rep else 0,
            "duplicate_overlaps": len(audit_rep.duplicate_overlaps) if audit_rep else 0,
            "unconfigured_speakers": audit_rep.unconfigured_speakers if audit_rep else [],
        },
        "lexicon": {
            "total_terms": len(all_lex),
            "verified_terms": len(all_lex) - len(unverified_lex),
            "unverified_terms": unverified_lex,
        },
        "cast": {
            "total_entities": len(cast_reg.entities),
            "voiced_entities": len(cast_reg.entities) - len(unvoiced_entities),
            "unvoiced_entities": unvoiced_entities,
            "voice_overlaps": voice_overlaps,
        },
        "progress": {
            "total_chapters": len(chapters),
            "chapters_100_pct_cached": chapters_100_cached,
            "chapters_mastered": chapters_mastered,
            "next_incomplete_chapter": next_incomplete_chapter,
        },
        "chapter_detail": target_chapter_detail,
        "recommended_next_command": rec_cmd,
    }


def locate_audio_timestamp(
    workspace: BookWorkspace,
    chapter_num: int,
    timestamp_str: str,
    max_chars: int = 650,
) -> Dict[str, Any]:
    """Map an audio playback timestamp ('MM:SS' or 'HH:MM:SS') to exact cached WAV block and script chunks."""
    target_ms = parse_timestamp_to_ms(timestamp_str)
    chapters = json.loads(workspace.chapters_file.read_text(encoding="utf-8"))
    ch_entry = next(
        (c for c in chapters if int(c.get("chapter_num", c.get("chapter", -1))) == chapter_num),
        None,
    )
    if ch_entry is None:
        raise ValueError(f"Chapter {chapter_num} not found in {workspace.chapters_file}")

    meta = workspace.load_metadata()
    pack = load_language_pack(meta.language)
    s_idx = int(ch_entry["start_idx"])
    e_idx = int(ch_entry["end_idx"])
    ch_title = (ch_entry.get("title") or "").strip()
    skip_heading = bool(ch_entry.get("skip_heading", False)) or pack.is_non_numbered_chapter_title(ch_title)

    script = json.loads(workspace.script_file.read_text(encoding="utf-8"))
    ch_chunks = script[s_idx : e_idx + 1]
    ch_cache_dir = workspace.audio_cache_dir / f"ch{chapter_num:02d}"

    timeline_path = workspace.audio_output_dir / f"ch{chapter_num:02d}_timeline.json"
    timeline: List[Dict[str, Any]] = []
    if timeline_path.exists():
        try:
            tdata = json.loads(timeline_path.read_text(encoding="utf-8"))
            timeline = tdata.get("entries", [])
        except Exception:
            timeline = []

    if not timeline:
        blocks = group_consecutive_chunks(
            ch_chunks,
            start_idx=s_idx,
            max_chars=max_chars,
            language_pack=pack,
            book_title=meta.title,
        )
        heading_wav = (ch_cache_dir / f"heading_ch{chapter_num:02d}.wav") if (chapter_num > 0 and not skip_heading) else None
        timeline = build_chapter_timeline(
            blocks=blocks,
            cache_dir=ch_cache_dir,
            chapter_num=chapter_num,
            heading_wav=heading_wav,
            language_pack=pack,
            author_name=meta.author,
        )

    if not timeline:
        raise RuntimeError(f"No timeline entries available for Chapter {chapter_num:02d}")

    matched_idx = len(timeline) - 1
    match_kind = "block"
    for i, entry in enumerate(timeline):
        if entry["start_ms"] <= target_ms <= entry["end_ms"]:
            matched_idx = i
            match_kind = entry["type"]
            break
        if target_ms < entry["start_ms"]:
            matched_idx = i
            match_kind = f"pause_before_{entry['type']}"
            break

    hit = timeline[matched_idx]
    wav_path = (ch_cache_dir / hit["cache_filename"]).resolve()
    raw_chunks: List[Dict[str, Any]] = []
    if hit["start_idx"] >= 0 and hit["end_idx"] >= hit["start_idx"]:
        for c_i in range(hit["start_idx"], hit["end_idx"] + 1):
            if 0 <= c_i < len(script):
                raw_chunks.append(
                    {
                        "chunk_idx": c_i,
                        "speaker": script[c_i].get("speaker", "NARRATOR"),
                        "text": script[c_i].get("text", ""),
                        "instruct": script[c_i].get("instruct", ""),
                    }
                )

    prev_entry = timeline[matched_idx - 1] if matched_idx > 0 else None
    next_entry = timeline[matched_idx + 1] if matched_idx + 1 < len(timeline) else None

    return {
        "chapter_num": chapter_num,
        "query_timestamp": timestamp_str,
        "target_ms": target_ms,
        "match_kind": match_kind,
        "cache_filename": hit["cache_filename"],
        "wav_path": str(wav_path),
        "markdown_link": f"[▶️ Listen: {hit['cache_filename']} ({hit['start_time']}–{hit['end_time']})](file://{wav_path})",
        "start_idx": hit["start_idx"],
        "end_idx": hit["end_idx"],
        "speaker": hit["speaker"],
        "text": hit["text"],
        "start_time": hit["start_time"],
        "end_time": hit["end_time"],
        "chunks": raw_chunks,
        "previous_block": (
            {
                "cache_filename": prev_entry["cache_filename"],
                "speaker": prev_entry["speaker"],
                "start_time": prev_entry["start_time"],
                "end_time": prev_entry["end_time"],
            }
            if prev_entry
            else None
        ),
        "next_block": (
            {
                "cache_filename": next_entry["cache_filename"],
                "speaker": next_entry["speaker"],
                "start_time": next_entry["start_time"],
                "end_time": next_entry["end_time"],
            }
            if next_entry
            else None
        ),
    }


def surgical_repair(
    workspace: BookWorkspace,
    action: str,
    chunk_idx: int,
    new_speaker: Optional[str] = None,
    new_text: Optional[str] = None,
    new_instruct: Optional[str] = None,
    max_chars: int = 650,
) -> Dict[str, Any]:
    """Perform an atomic in-place script repair and purge ONLY the affected cached WAV block(s).

    Supported `action` values:
    - `'speaker'`: Change `script[chunk_idx]["speaker"]` to `new_speaker`.
    - `'text'`: Change `script[chunk_idx]["text"]` to `new_text` (and optionally `new_speaker`).
    - `'tombstone'`: Zero out `script[chunk_idx]` in-place (`text = ""`, `instruct = ""`).
    - `'split-action'`: Strip narrative action tags / self-mentions from `script[chunk_idx]` using LanguagePack.
    """
    script = json.loads(workspace.script_file.read_text(encoding="utf-8"))
    orig_len = len(script)
    if not (0 <= chunk_idx < orig_len):
        raise IndexError(f"chunk_idx {chunk_idx} out of range (0..{orig_len - 1})")

    chapters = json.loads(workspace.chapters_file.read_text(encoding="utf-8"))
    ch_entry = _find_chapter_for_chunk(chapters, chunk_idx)
    if ch_entry is None:
        raise ValueError(f"Chunk #{chunk_idx} does not belong to any chapter in {workspace.chapters_file}")

    c_num = int(ch_entry.get("chapter_num", ch_entry.get("chapter", 0)))
    s_idx = int(ch_entry["start_idx"])
    e_idx = int(ch_entry["end_idx"])
    meta = workspace.load_metadata()
    pack = load_language_pack(meta.language)
    ch_cache_dir = workspace.audio_cache_dir / f"ch{c_num:02d}"

    # Snapshot old blocks in this chapter before mutation
    old_blocks = group_consecutive_chunks(
        script[s_idx : e_idx + 1],
        start_idx=s_idx,
        max_chars=max_chars,
        language_pack=pack,
        book_title=meta.title,
    )
    old_map = {b.cache_filename: (b.speaker, b.text) for b in old_blocks}

    before_entry = dict(script[chunk_idx])

    if action == "speaker":
        if not new_speaker:
            raise ValueError("--speaker is required for 'repair speaker'")
        script[chunk_idx]["speaker"] = pack.normalize_speaker_tag(new_speaker)
        if new_instruct is not None:
            script[chunk_idx]["instruct"] = new_instruct
    elif action == "text":
        if new_text is None:
            raise ValueError("--text is required for 'repair text'")
        script[chunk_idx]["text"] = new_text
        if new_speaker:
            script[chunk_idx]["speaker"] = pack.normalize_speaker_tag(new_speaker)
        if new_instruct is not None:
            script[chunk_idx]["instruct"] = new_instruct
    elif action == "tombstone":
        tombstone_chunks(script, [chunk_idx])
    elif action == "split-action":
        sub_entries = pack.split_embedded_dialogue_entries([script[chunk_idx]])
        if len(sub_entries) == 1:
            script[chunk_idx] = sub_entries[0]
        elif len(sub_entries) > 1:
            # Keep only the dialogue parts or primary cleaned part in-place to preserve len(script) == orig_len!
            non_narrator = [e for e in sub_entries if e.get("speaker") != "NARRATOR"]
            if non_narrator and script[chunk_idx].get("speaker") != "NARRATOR":
                script[chunk_idx]["text"] = " ".join(e["text"] for e in non_narrator)
            else:
                script[chunk_idx] = sub_entries[0]
    else:
        raise ValueError(f"Unknown repair action '{action}'")

    assert len(script) == orig_len, "Surgical repair must NEVER alter len(annotated_script.json)!"
    workspace.script_file.write_text(
        json.dumps(script, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    new_blocks = group_consecutive_chunks(
        script[s_idx : e_idx + 1],
        start_idx=s_idx,
        max_chars=max_chars,
        language_pack=pack,
        book_title=meta.title,
    )
    new_map = {b.cache_filename: (b.speaker, b.text) for b in new_blocks}

    purged_files: List[str] = []
    invalidated_blocks: List[str] = []

    # Any old block whose filename disappeared or whose (speaker, text) changed must be purged
    for old_fname, old_val in old_map.items():
        if old_fname not in new_map or new_map[old_fname] != old_val:
            invalidated_blocks.append(old_fname)
            wav_p = ch_cache_dir / old_fname
            if wav_p.exists() or wav_p.is_symlink():
                wav_p.unlink()
                purged_files.append(old_fname)

    # Also check any new block covering chunk_idx whose WAV already existed with stale audio
    for b in new_blocks:
        if b.start_idx <= chunk_idx <= b.end_idx:
            if b.cache_filename not in invalidated_blocks:
                invalidated_blocks.append(b.cache_filename)
            wav_p = ch_cache_dir / b.cache_filename
            if (wav_p.exists() or wav_p.is_symlink()) and b.cache_filename not in purged_files:
                wav_p.unlink()
                purged_files.append(b.cache_filename)

    return {
        "action": action,
        "chunk_idx": chunk_idx,
        "chapter_num": c_num,
        "script_length": len(script),
        "before": before_entry,
        "after": dict(script[chunk_idx]),
        "invalidated_blocks": invalidated_blocks,
        "purged_wav_files": purged_files,
    }


def render_scene_preview(
    workspace: BookWorkspace,
    chapter_num: int,
    max_blocks: int = 6,
    start_block: Optional[int] = None,
    tts_backend: Optional[Any] = None,
    backend_name: str = "auto",
    model: Optional[str] = None,
    stress_mode: str = "homographs",
    stress_style: str = "acute",
    max_chars: int = 650,
) -> Dict[str, Any]:
    """Render a short multi-voice scene preview WAV in `auditions/` before full chapter synthesis."""
    chapters = json.loads(workspace.chapters_file.read_text(encoding="utf-8"))
    ch_entry = next(
        (c for c in chapters if int(c.get("chapter_num", c.get("chapter", -1))) == chapter_num),
        None,
    )
    if ch_entry is None:
        raise ValueError(f"Chapter {chapter_num} not found in {workspace.chapters_file}")

    meta = workspace.load_metadata()
    pack = load_language_pack(meta.language)
    lexicon_path = workspace.lexicon_file if workspace.lexicon_file.exists() else None
    cast_reg = CastRegistry.from_dict(json.loads(workspace.cast_file.read_text(encoding="utf-8")))

    s_idx = int(ch_entry["start_idx"])
    e_idx = int(ch_entry["end_idx"])
    script = json.loads(workspace.script_file.read_text(encoding="utf-8"))
    blocks = group_consecutive_chunks(
        script[s_idx : e_idx + 1],
        start_idx=s_idx,
        max_chars=max_chars,
        language_pack=pack,
        book_title=meta.title,
    )
    if not blocks:
        raise ValueError(f"Chapter {chapter_num} has no speech blocks to preview")

    # Pick a window with dialogue interaction if start_block is not explicitly provided
    chosen_start = start_block if start_block is not None else 0
    if start_block is None and len(blocks) > max_blocks:
        best_start = 0
        best_speakers = 0
        for idx in range(len(blocks) - max_blocks + 1):
            window = blocks[idx : idx + max_blocks]
            distinct = len({b.speaker for b in window})
            if distinct > best_speakers:
                best_speakers = distinct
                best_start = idx
                if distinct >= 3:
                    break
        chosen_start = best_start

    selected_blocks: List[AudioBlockSpec] = blocks[chosen_start : chosen_start + max_blocks]
    ch_cache_dir = workspace.audio_cache_dir / f"ch{chapter_num:02d}"
    ch_cache_dir.mkdir(parents=True, exist_ok=True)

    if tts_backend is None:
        from pergamon.backends.gemini_direct import create_tts_backend
        tts_backend = create_tts_backend(mode=backend_name, workdir=workspace.workdir, model=model)

    newly_rendered = 0
    for b in selected_blocks:
        wav_path = ch_cache_dir / b.cache_filename
        if not wav_path.exists():
            ok = _render_block_with_dual_support(
                b=b,
                chapter_num=chapter_num,
                cast_reg=cast_reg,
                pack=pack,
                lexicon_path=lexicon_path,
                tts_backend=tts_backend,
                wav_path=wav_path,
                stress_mode=stress_mode,
                stress_style=stress_style,
            )
            if not ok or not wav_path.exists():
                raise RuntimeError(f"Failed to render preview block {b.cache_filename}")
            newly_rendered += 1

    preview_audio = assemble_chapter_audio(
        blocks=selected_blocks,
        cache_dir=ch_cache_dir,
        chapter_num=chapter_num,
        heading_wav=None,
        language_pack=pack,
        author_name=meta.author,
    )
    workspace.auditions_dir.mkdir(parents=True, exist_ok=True)
    first_i = selected_blocks[0].start_idx
    last_i = selected_blocks[-1].end_idx
    preview_filename = f"preview_ch{chapter_num:02d}_{first_i:05d}_{last_i:05d}.wav"
    preview_path = (workspace.auditions_dir / preview_filename).resolve()
    preview_audio.export(str(preview_path), format="wav")
    dur_sec = round(len(preview_audio) / 1000.0, 2)

    return {
        "chapter_num": chapter_num,
        "start_block_index": chosen_start,
        "blocks_count": len(selected_blocks),
        "newly_rendered": newly_rendered,
        "duration_sec": dur_sec,
        "preview_path": str(preview_path),
        "markdown_link": f"[▶️ Listen: Scene Preview Ch {chapter_num:02d} ({dur_sec}s)](file://{preview_path})",
        "speakers": sorted({b.speaker for b in selected_blocks}),
        "blocks": [
            {
                "cache_filename": b.cache_filename,
                "speaker": b.speaker,
                "text": b.text[:100],
            }
            for b in selected_blocks
        ],
    }


_SUPPORTED_BATCH_OPS = {"replace_chunk", "split_chunk", "insert_before", "insert_after", "delete_chunk"}


def _extract_op_chunks(op: Dict[str, Any], pack: Any, default_speaker: str = "NARRATOR") -> List[Dict[str, Any]]:
    raw_list: List[Dict[str, Any]] = []
    if isinstance(op.get("chunks"), list):
        raw_list = op["chunks"]
    elif isinstance(op.get("chunk"), dict):
        raw_list = [op["chunk"]]
    elif "text" in op:
        raw_list = [
            {
                "speaker": op.get("speaker", default_speaker),
                "text": op["text"],
                "instruct": op.get("instruct", ""),
            }
        ]
    if not raw_list:
        raise ValueError(f"Op '{op.get('op')}' at index {op.get('index')} must provide non-empty 'chunks' (or 'text').")

    normalized: List[Dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict) or "text" not in item:
            raise ValueError(f"Each chunk in op '{op.get('op')}' at index {op.get('index')} must be a dict with 'text'.")
        spk_raw = (item.get("speaker") or default_speaker).strip()
        normalized.append(
            {
                "speaker": pack.normalize_speaker_tag(spk_raw),
                "text": str(item["text"]),
                "instruct": str(item.get("instruct") or ""),
            }
        )
    return normalized


def _block_active_signature(
    chunks: Sequence[Dict[str, Any]],
    block: AudioBlockSpec,
    global_start_offset: int,
    origin_indices: Optional[Sequence[Optional[int]]] = None,
) -> Optional[Tuple[Tuple[int, str, str], ...]]:
    sig: List[Tuple[int, str, str]] = []
    for g_idx in range(block.start_idx, block.end_idx + 1):
        local_idx = g_idx - global_start_offset
        if local_idx < 0 or local_idx >= len(chunks):
            return None
        item = chunks[local_idx]
        text = (item.get("text") or "").strip()
        if not any(c.isalnum() for c in text):
            continue
        if origin_indices is not None:
            orig = origin_indices[local_idx]
            if orig is None:
                return None
            key_idx = orig
        else:
            key_idx = g_idx
        sig.append((key_idx, (item.get("speaker") or "NARRATOR").strip(), text))
    return tuple(sig) if sig else None


def apply_batch_repair(
    workspace: BookWorkspace,
    ops: Sequence[Dict[str, Any]],
    dry_run: bool = False,
    max_chars: int = 650,
) -> Dict[str, Any]:
    """Mode B: Apply length-changing batch script edits with two-phase safe WAV offset shifting.

    Supported op types:
    - `replace_chunk`: `{"op": "replace_chunk", "index": i, "text": ..., "speaker": ..., "instruct": ...}`
    - `split_chunk`:   `{"op": "split_chunk", "index": i, "chunks": [...]}`
    - `insert_before`: `{"op": "insert_before", "index": i, "chunks": [...]}`
    - `insert_after`:  `{"op": "insert_after", "index": i, "chunks": [...]}`
    - `delete_chunk`:  `{"op": "delete_chunk", "index": i}`
    """
    meta = workspace.load_metadata()
    pack = load_language_pack(meta.language)
    old_script: List[Dict[str, Any]] = json.loads(workspace.script_file.read_text(encoding="utf-8"))
    old_chapters: List[Dict[str, Any]] = json.loads(workspace.chapters_file.read_text(encoding="utf-8"))
    orig_len = len(old_script)

    # 1. Upfront validation
    ops_by_idx: Dict[int, Dict[str, Any]] = {}
    for raw_op in ops:
        if not isinstance(raw_op, dict):
            raise ValueError(f"Batch repair op must be a dict, got {type(raw_op).__name__}")
        op_name = (raw_op.get("op") or "").strip()
        if op_name not in _SUPPORTED_BATCH_OPS:
            raise ValueError(f"Unsupported op '{op_name}'. Expected one of {sorted(_SUPPORTED_BATCH_OPS)}")
        if "index" not in raw_op:
            raise ValueError(f"Batch repair op '{op_name}' is missing required 'index'")
        idx = int(raw_op["index"])
        if not (0 <= idx < orig_len):
            raise IndexError(f"Op '{op_name}' index {idx} out of range (0..{orig_len - 1})")
        if idx in ops_by_idx:
            raise ValueError(f"Duplicate/conflicting batch repair op targeting chunk index {idx}")

        if op_name == "replace_chunk":
            if not any(k in raw_op for k in ("text", "speaker", "instruct")):
                raise ValueError(f"replace_chunk at index {idx} must specify text, speaker, or instruct")
        elif op_name in ("split_chunk", "insert_before", "insert_after"):
            _extract_op_chunks(raw_op, pack, default_speaker=(old_script[idx].get("speaker") or "NARRATOR"))
        ops_by_idx[idx] = raw_op

    # 2. Single forward pass producing new script, origin indices, and rebuilt chapter_index
    new_script: List[Dict[str, Any]] = []
    origin_indices: List[Optional[int]] = []
    new_chapters: List[Dict[str, Any]] = []
    chapters_affected: List[int] = []

    for ch in old_chapters:
        c_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
        old_s = int(ch["start_idx"])
        old_e = int(ch["end_idx"])
        new_s = len(new_script)
        touched = False

        for old_i in range(old_s, old_e + 1):
            cur = dict(old_script[old_i])
            op = ops_by_idx.get(old_i)
            if op is None:
                new_script.append(cur)
                origin_indices.append(old_i)
                continue

            touched = True
            op_name = op["op"].strip()
            default_spk = cur.get("speaker") or "NARRATOR"
            if op_name == "replace_chunk":
                if "speaker" in op and op["speaker"] is not None:
                    cur["speaker"] = pack.normalize_speaker_tag(str(op["speaker"]))
                if "text" in op and op["text"] is not None:
                    cur["text"] = str(op["text"])
                if "instruct" in op and op["instruct"] is not None:
                    cur["instruct"] = str(op["instruct"])
                new_script.append(cur)
                origin_indices.append(None)
            elif op_name == "split_chunk":
                for c in _extract_op_chunks(op, pack, default_speaker=default_spk):
                    new_script.append(c)
                    origin_indices.append(None)
            elif op_name == "insert_before":
                for c in _extract_op_chunks(op, pack, default_speaker=default_spk):
                    new_script.append(c)
                    origin_indices.append(None)
                new_script.append(cur)
                origin_indices.append(old_i)
            elif op_name == "insert_after":
                new_script.append(cur)
                origin_indices.append(old_i)
                for c in _extract_op_chunks(op, pack, default_speaker=default_spk):
                    new_script.append(c)
                    origin_indices.append(None)
            elif op_name == "delete_chunk":
                pass

        new_e = len(new_script) - 1
        if new_e < new_s:
            raise ValueError(f"Batch repair would leave Chapter {c_num:02d} completely empty!")

        updated_ch = dict(ch)
        updated_ch["start_idx"] = new_s
        updated_ch["end_idx"] = new_e
        updated_ch["chunk_count"] = new_e - new_s + 1
        new_chapters.append(updated_ch)
        if touched or new_s != old_s or new_e != old_e:
            chapters_affected.append(c_num)

    # 3. Compute two-phase WAV rename plan per affected chapter
    total_renames = 0
    total_deletes = 0
    total_to_render = 0
    chapter_plans: List[Dict[str, Any]] = []

    for old_ch, new_ch in zip(old_chapters, new_chapters, strict=True):
        c_num = int(new_ch.get("chapter_num", new_ch.get("chapter", 0)))
        if c_num not in chapters_affected:
            continue
        old_s, old_e = int(old_ch["start_idx"]), int(old_ch["end_idx"])
        new_s, new_e = int(new_ch["start_idx"]), int(new_ch["end_idx"])
        ch_cache_dir = workspace.audio_cache_dir / f"ch{c_num:02d}"

        old_blocks = group_consecutive_chunks(
            old_script[old_s : old_e + 1],
            start_idx=old_s,
            max_chars=max_chars,
            language_pack=pack,
            book_title=meta.title,
        )
        new_blocks = group_consecutive_chunks(
            new_script[new_s : new_e + 1],
            start_idx=new_s,
            max_chars=max_chars,
            language_pack=pack,
            book_title=meta.title,
        )

        old_sig_to_file: Dict[Tuple[Tuple[int, str, str], ...], str] = {}
        for ob in old_blocks:
            sig = _block_active_signature(old_script[old_s : old_e + 1], ob, old_s)
            if sig is not None:
                old_sig_to_file[sig] = ob.cache_filename

        renames: List[Tuple[str, str]] = []
        keep_old_names: set[str] = set()
        preserved_new_names: set[str] = set()
        new_block_slice = new_script[new_s : new_e + 1]
        new_origin_slice = origin_indices[new_s : new_e + 1]

        for nb in new_blocks:
            sig = _block_active_signature(new_block_slice, nb, new_s, origin_indices=new_origin_slice)
            if sig is not None and sig in old_sig_to_file:
                old_fname = old_sig_to_file[sig]
                old_path = ch_cache_dir / old_fname
                if old_path.exists() and not old_path.is_symlink():
                    keep_old_names.add(old_fname)
                    preserved_new_names.add(nb.cache_filename)
                    if old_fname != nb.cache_filename:
                        renames.append((old_fname, nb.cache_filename))

        deletes: List[str] = []
        for ob in old_blocks:
            if ob.cache_filename not in keep_old_names:
                old_path = ch_cache_dir / ob.cache_filename
                if old_path.exists() or old_path.is_symlink():
                    deletes.append(ob.cache_filename)

        to_render = [nb.cache_filename for nb in new_blocks if nb.cache_filename not in preserved_new_names]

        total_renames += len(renames)
        total_deletes += len(deletes)
        total_to_render += len(to_render)
        chapter_plans.append(
            {
                "chapter_num": c_num,
                "renames": len(renames),
                "deletes": len(deletes),
                "to_render": len(to_render),
                "to_render_files": to_render,
            }
        )

        if not dry_run and ch_cache_dir.exists():
            # Phase 1: move renamed WAVs into isolated staging dir (atomic rename, preserves st_nlink==1)
            stage_dir = ch_cache_dir / f".repair_stage_{uuid.uuid4().hex[:8]}"
            staged_pairs: List[Tuple[Path, Path]] = []
            try:
                if renames:
                    stage_dir.mkdir(parents=True, exist_ok=True)
                    for old_fname, new_fname in renames:
                        src_p = ch_cache_dir / old_fname
                        tmp_p = stage_dir / new_fname
                        shutil.move(str(src_p), str(tmp_p))
                        staged_pairs.append((tmp_p, ch_cache_dir / new_fname))
                # Delete superseded blocks
                for del_name in deletes:
                    del_p = ch_cache_dir / del_name
                    if del_p.exists() or del_p.is_symlink():
                        del_p.unlink()
                # Phase 2: move staged WAVs into canonical target paths
                for tmp_p, dst_p in staged_pairs:
                    if dst_p.exists() or dst_p.is_symlink():
                        dst_p.unlink()
                    shutil.move(str(tmp_p), str(dst_p))
            finally:
                if stage_dir.exists():
                    try:
                        stage_dir.rmdir()
                    except OSError:
                        pass

            # Remove stale chapter timeline so `locate` reflects updated offsets after re-assembly
            tl_path = workspace.audio_output_dir / f"ch{c_num:02d}_timeline.json"
            if tl_path.exists():
                try:
                    tl_path.unlink()
                except OSError:
                    pass

    if not dry_run:
        workspace.script_file.write_text(
            json.dumps(new_script, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        workspace.chapters_file.write_text(
            json.dumps(new_chapters, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return {
        "dry_run": dry_run,
        "ops_count": len(ops),
        "old_length": orig_len,
        "new_length": len(new_script),
        "delta_chunks": len(new_script) - orig_len,
        "chapters_affected": chapters_affected,
        "wavs_renamed": total_renames,
        "wavs_deleted": total_deletes,
        "wavs_to_render": total_to_render,
        "chapter_plans": chapter_plans,
    }
