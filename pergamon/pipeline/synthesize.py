"""Stage 5: Block Grouping, Inode-Isolated Audio Cache Auditing, and Synthesis Orchestration.

Core grouping and cache-key invariants:
1. `group_consecutive_chunks`:
   - Merges consecutive chunks by the same speaker up to `max_chars=650`.
   - Silently skips tombstoned chunks (`text == ""` or no alphanumeric chars) while keeping
     canonical global start/end indices (`block_{s_idx:05d}_{e_idx:05d}_{speaker}.wav`) intact!
2. `audit_chapter_cache`:
   - Checks `heading_ch{chapter_num:02d}.wav` (for chapters > 0 unless `skip_heading` is set) and every block WAV file.
   - Enforces the strict ban on filesystem hardlinks/symlinks (`st_nlink == 1`).
   - Validates WAV RIFF headers, checks CPS duration vs. text length anomalies (`duration_mismatches`),
     and calculates cache hit rates + estimated TTS API spend.
3. `synthesize_chapter`:
   - Supports dual simultaneous speakers (`"А И Б"` / `"A AND B"`) with 40ms stereo-style choral offset.
   - Acquires/releases workspace lockfile (`.lock.json`) and updates `cache_manifest.json`.
   - Emits `audio_output/chXX_timeline.json` mapping every assembled block to exact `[start_ms, end_ms]` timestamps.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor, as_completed
import gc
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import threading
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import wave

from pydub import AudioSegment

from pergamon.languages import load_language_pack
from pergamon.languages.base import LanguagePack
from pergamon.pipeline.casting import CastRegistry
from pergamon.workspace import BookWorkspace

ALNUM_RE = re.compile(r"[^\W_]", re.UNICODE)


def _format_timestamp_ms(ms: int) -> str:
    total_sec = max(0.0, ms / 1000.0)
    mins = int(total_sec // 60)
    secs = total_sec - (mins * 60)
    return f"{mins:02d}:{secs:04.1f}"


def _is_default_scene_break(text: str, language_pack: Optional[LanguagePack] = None) -> bool:
    if language_pack is not None:
        return language_pack.is_scene_break(text)
    stripped = text.strip()
    return (
        stripped.startswith("[Документ:")
        or stripped.startswith("[Document:")
        or stripped.startswith("***")
        or stripped.startswith("* * *")
    )


@dataclass
class AudioBlockSpec:
    """Canonical specification for a grouped synthesis block within a chapter."""

    start_idx: int
    end_idx: int
    speaker: str
    text: str
    instruct: str
    cache_filename: str


@dataclass
class ChapterCacheAudit:
    """Audit result for a single chapter's `audio_cache/chXX/` directory."""

    chapter_num: int
    total_blocks: int
    cached_blocks: int
    missing_blocks: List[str] = field(default_factory=list)
    hardlinked_files: List[str] = field(default_factory=list)
    corrupted_files: List[str] = field(default_factory=list)
    duration_mismatches: List[str] = field(default_factory=list)
    heading_expected: bool = False
    heading_present: bool = False
    total_duration_sec: float = 0.0
    estimated_missing_cost_usd: float = 0.0
    orphan_files: List[str] = field(default_factory=list)
    duplicate_md5_groups: List[List[str]] = field(default_factory=list)
    tiny_files: List[str] = field(default_factory=list)
    cps_outliers: List[Dict[str, Any]] = field(default_factory=list)
    purged_orphans: List[str] = field(default_factory=list)

    @property
    def is_100_percent_cached_and_valid(self) -> bool:
        heading_ok = (not self.heading_expected) or self.heading_present
        return (
            heading_ok
            and self.cached_blocks == self.total_blocks
            and not self.missing_blocks
            and not self.hardlinked_files
            and not self.corrupted_files
            and not self.duration_mismatches
        )


def group_consecutive_chunks(
    chapter_chunks: Sequence[Dict[str, Any]],
    start_idx: int,
    max_chars: int = 650,
    language_pack: Optional[LanguagePack] = None,
    book_title: Optional[str] = None,
) -> List[AudioBlockSpec]:
    """Group consecutive chunks by the same speaker up to `max_chars`, preserving canonical offsets."""
    groups: List[AudioBlockSpec] = []
    curr_speaker: str | None = None
    curr_texts: List[str] = []
    curr_indices: List[int] = []
    curr_instruct: str = ""

    clean_book_title = ""
    if book_title:
        short_title = book_title.split(": ", 1)[-1] if ": " in book_title else book_title
        clean_book_title = "".join(c.lower() for c in short_title if c.isalnum())

    for i, item in enumerate(chapter_chunks):
        global_idx = start_idx + i
        speaker = (item.get("speaker") or "NARRATOR").strip()
        text = (item.get("text") or "").strip()
        instruct = (item.get("instruct") or "").strip()

        clean_letters = [c.lower() for c in text if c.isalnum()]
        if not clean_letters:
            continue

        if speaker == "NARRATOR":
            text = text.lstrip(".… \t\n")
            if not text:
                continue

        # Skip isolated running page headers that match the book title
        if global_idx > 1 and clean_book_title and "".join(clean_letters) == clean_book_title:
            continue

        is_break = (
            _is_default_scene_break(text, language_pack)
            or global_idx in (0, 1)
            or (curr_indices and 0 in curr_indices)
            or (curr_indices and 1 in curr_indices)
        )
        can_merge = (
            curr_speaker == speaker
            and not is_break
            and (sum(len(t) for t in curr_texts) + len(text) < max_chars)
        )

        if can_merge:
            curr_texts.append(text)
            curr_indices.append(global_idx)
        else:
            if curr_speaker is not None and curr_indices:
                safe_spk = "".join(c for c in curr_speaker if c.isalnum() or c in ("_", "-"))
                g_start = curr_indices[0]
                g_end = curr_indices[-1]
                groups.append(
                    AudioBlockSpec(
                        start_idx=g_start,
                        end_idx=g_end,
                        speaker=curr_speaker,
                        text=" ".join(curr_texts),
                        instruct=curr_instruct,
                        cache_filename=f"block_{g_start:05d}_{g_end:05d}_{safe_spk}.wav",
                    )
                )
            curr_speaker = speaker
            curr_texts = [text]
            curr_indices = [global_idx]
            curr_instruct = instruct

    if curr_speaker is not None and curr_indices:
        safe_spk = "".join(c for c in curr_speaker if c.isalnum() or c in ("_", "-"))
        g_start = curr_indices[0]
        g_end = curr_indices[-1]
        groups.append(
            AudioBlockSpec(
                start_idx=g_start,
                end_idx=g_end,
                speaker=curr_speaker,
                text=" ".join(curr_texts),
                instruct=curr_instruct,
                cache_filename=f"block_{g_start:05d}_{g_end:05d}_{safe_spk}.wav",
            )
        )

    return groups


def _inspect_wav_file(path: Path, duplicate_inodes: set[Tuple[int, int]] | None = None) -> Tuple[bool, bool, float]:
    """Return `(is_valid_wav, is_hardlinked_or_symlinked, duration_sec)`."""
    if not path.exists() and not path.is_symlink():
        return False, False, 0.0
    st = os.lstat(path)
    inode_key = (st.st_dev, st.st_ino)
    is_linked = path.is_symlink() or (duplicate_inodes is not None and inode_key in duplicate_inodes)
    if path.is_symlink() and not path.exists():
        return False, True, 0.0
    if st.st_size <= 100:
        return False, is_linked, 0.0
    try:
        with wave.open(str(path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            duration = (frames / float(rate)) if rate > 0 else 0.0
            return (duration > 0.05), is_linked, duration
    except Exception:
        return False, is_linked, 0.0


def _find_active_duplicate_inodes(active_paths: Sequence[Path]) -> set[Tuple[int, int]]:
    """Find any `(st_dev, st_ino)` shared by 2 or more active block WAV files in a chapter."""
    counts: Dict[Tuple[int, int], int] = {}
    for wav_file in active_paths:
        if not wav_file.exists():
            continue
        try:
            st = os.lstat(wav_file)
            key = (st.st_dev, st.st_ino)
            counts[key] = counts.get(key, 0) + 1
        except OSError:
            continue
    return {k for k, v in counts.items() if v > 1}


def _md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _call_render_block(
    tts_backend: Any,
    text: str,
    voice: Any,
    dsp: Any,
    out_path: Path,
    instruct: str = "",
) -> bool:
    """Invoke `tts_backend.render_block`, forwarding `instruct` only when supported."""
    try:
        sig = inspect.signature(tts_backend.render_block)
        accepts_instruct = (
            "instruct" in sig.parameters
            or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        )
    except (TypeError, ValueError):
        accepts_instruct = False
    if accepts_instruct:
        return bool(tts_backend.render_block(text=text, voice=voice, dsp=dsp, out_path=out_path, instruct=instruct))
    return bool(tts_backend.render_block(text=text, voice=voice, dsp=dsp, out_path=out_path))


def audit_chapter_cache(
    chapter_num: int,
    chapter_chunks: Sequence[Dict[str, Any]],
    start_idx: int,
    chapter_cache_dir: Path,
    max_chars: int = 650,
    skip_heading: bool = False,
    check_cps: bool = True,
    language_pack: Optional[LanguagePack] = None,
    book_title: Optional[str] = None,
    check_md5: bool = False,
    check_orphans: bool = True,
    strict_cps_bounds: Optional[Tuple[float, float]] = None,
    purge_orphans: bool = False,
) -> ChapterCacheAudit:
    """Audit all expected block WAVs and `heading_chXX.wav` in `audio_cache/chXX/`."""
    blocks = group_consecutive_chunks(
        chapter_chunks,
        start_idx=start_idx,
        max_chars=max_chars,
        language_pack=language_pack,
        book_title=book_title,
    )
    heading_expected = (chapter_num > 0) and (not skip_heading)
    expected_names: set[str] = {b.cache_filename for b in blocks}
    if heading_expected:
        expected_names.add(f"heading_ch{chapter_num:02d}.wav")
    active_paths: List[Path] = [chapter_cache_dir / b.cache_filename for b in blocks]
    if heading_expected:
        active_paths.insert(0, chapter_cache_dir / f"heading_ch{chapter_num:02d}.wav")
    duplicate_inodes = _find_active_duplicate_inodes(active_paths)
    heading_present = False
    hardlinked: List[str] = []
    corrupted: List[str] = []
    duration_mismatches: List[str] = []
    missing: List[str] = []
    orphan_files: List[str] = []
    purged_orphans: List[str] = []
    tiny_files: List[str] = []
    cps_outliers: List[Dict[str, Any]] = []
    md5_map: Dict[str, List[str]] = {}
    cached_count = 0
    total_dur = 0.0
    missing_chars = 0

    if heading_expected:
        heading_path = chapter_cache_dir / f"heading_ch{chapter_num:02d}.wav"
        valid, linked, dur = _inspect_wav_file(heading_path, duplicate_inodes)
        if linked:
            hardlinked.append(heading_path.name)
        if valid:
            heading_present = True
            total_dur += dur
            if heading_path.stat().st_size < 4096:
                tiny_files.append(heading_path.name)
            if check_md5:
                md5_map.setdefault(_md5_file(heading_path), []).append(heading_path.name)
        elif heading_path.exists():
            corrupted.append(heading_path.name)

    for b in blocks:
        wav_path = chapter_cache_dir / b.cache_filename
        if not wav_path.exists() and not wav_path.is_symlink():
            missing.append(b.cache_filename)
            missing_chars += len(b.text)
            continue
        valid, linked, dur = _inspect_wav_file(wav_path, duplicate_inodes)
        if linked:
            hardlinked.append(b.cache_filename)
        if not valid:
            corrupted.append(b.cache_filename)
            missing_chars += len(b.text)
        else:
            alnum_count = len(ALNUM_RE.findall(b.text))
            if alnum_count >= 4 and wav_path.stat().st_size < 4096:
                tiny_files.append(b.cache_filename)
            if check_md5:
                md5_map.setdefault(_md5_file(wav_path), []).append(b.cache_filename)
            if check_cps:
                if alnum_count >= 10:
                    est_sec = max(0.8, len(b.text) / 14.0)
                    if dur < est_sec * 0.35 or (dur > est_sec * 4.0 and dur > 5.0):
                        duration_mismatches.append(b.cache_filename)
                        missing_chars += len(b.text)
                        continue
            if strict_cps_bounds is not None and len(b.text) >= 40 and dur > 0:
                cps = len(b.text) / dur
                lo, hi = strict_cps_bounds
                if cps < lo or cps > hi:
                    cps_outliers.append(
                        {
                            "file": b.cache_filename,
                            "cps": round(cps, 2),
                            "chars": len(b.text),
                            "duration_sec": round(dur, 2),
                        }
                    )
            cached_count += 1
            total_dur += dur

    # Orphan WAV detection / optional purge
    if (check_orphans or purge_orphans) and chapter_cache_dir.exists():
        for entry in sorted(chapter_cache_dir.iterdir()):
            if entry.is_file() or entry.is_symlink():
                if entry.name.endswith(".wav") and entry.name not in expected_names:
                    orphan_files.append(entry.name)
                    if purge_orphans:
                        try:
                            entry.unlink()
                            purged_orphans.append(entry.name)
                        except OSError:
                            pass

    duplicate_md5_groups = [sorted(names) for names in md5_map.values() if len(names) > 1] if check_md5 else []

    # Empirical OpenRouter Gemini Flash TTS cost: ~$4.63 for 8.2 hours (~$0.000157 per second of audio, or ~14 chars/sec)
    est_missing_sec = missing_chars / 14.0
    est_cost = round(est_missing_sec * (4.63 / (8.2 * 3600.0)), 4)

    return ChapterCacheAudit(
        chapter_num=chapter_num,
        total_blocks=len(blocks),
        cached_blocks=cached_count,
        missing_blocks=missing,
        hardlinked_files=hardlinked,
        corrupted_files=corrupted,
        duration_mismatches=duration_mismatches,
        heading_expected=heading_expected,
        heading_present=heading_present,
        total_duration_sec=round(total_dur, 2),
        estimated_missing_cost_usd=est_cost,
        orphan_files=orphan_files,
        duplicate_md5_groups=duplicate_md5_groups,
        tiny_files=tiny_files,
        cps_outliers=cps_outliers,
        purged_orphans=purged_orphans,
    )


# Studio pacing constants (in milliseconds) matching professional audiobook production:
OPENING_PRE_PAUSE_MS = 1500        # Silence before book begins (prologue / ch00)
TITLE_POST_PAUSE_MS = 2500         # Dramatic pause after book title / author
CHAPTER_PRE_PAUSE_MS = 1200        # Silence before chapter title announcement
CHAPTER_POST_PAUSE_MS = 1800       # Dramatic pause after chapter title before narration starts
DIALOGUE_SPEAKER_CHANGE_MS = 400   # Pause between different speakers in dialogue
SAME_SPEAKER_PAUSE_MS = 250        # Pause when same speaker continues across blocks
PARAGRAPH_PAUSE_MS = 650           # Pause between narrative paragraphs or dialogue/narration transitions
SCENE_BREAK_PAUSE_MS = 1200        # Pause on document headers or major scene cuts (***)
CHAPTER_END_PAUSE_MS = 2500        # Trailing silence at the end of a chapter


def _compute_inter_block_pause_ms(
    block: AudioBlockSpec,
    prev_spk: Optional[str],
    prev_text: str,
    chapter_num: int,
    has_heading: bool,
    language_pack: Optional[LanguagePack] = None,
    author_name: str = "",
) -> int:
    """Compute exact studio pause in milliseconds before `block`."""
    if prev_spk is None:
        if not has_heading and chapter_num != 0:
            return DIALOGUE_SPEAKER_CHANGE_MS
        return 0

    if block.start_idx == 1 and (
        chapter_num == 0 or (author_name and prev_text.startswith(author_name))
    ):
        return TITLE_POST_PAUSE_MS
    if _is_default_scene_break(block.text, language_pack):
        return SCENE_BREAK_PAUSE_MS
    if block.speaker == prev_spk and block.speaker != "NARRATOR":
        return SAME_SPEAKER_PAUSE_MS
    if block.speaker != "NARRATOR" and prev_spk != "NARRATOR":
        return DIALOGUE_SPEAKER_CHANGE_MS
    return PARAGRAPH_PAUSE_MS


def build_chapter_timeline(
    blocks: Sequence[AudioBlockSpec],
    cache_dir: Path,
    chapter_num: int,
    heading_wav: Optional[Path] = None,
    language_pack: Optional[LanguagePack] = None,
    author_name: str = "",
) -> List[Dict[str, Any]]:
    """Compute exact `[start_ms, end_ms]` timeline of a chapter from WAV headers and studio pause rules."""
    timeline: List[Dict[str, Any]] = []
    cursor_ms = OPENING_PRE_PAUSE_MS if chapter_num == 0 else 0
    has_heading = bool(heading_wav and heading_wav.exists())

    if has_heading and heading_wav is not None:
        cursor_ms += CHAPTER_PRE_PAUSE_MS
        _, _, h_dur = _inspect_wav_file(heading_wav)
        h_ms = int(round(h_dur * 1000))
        timeline.append(
            {
                "type": "heading",
                "cache_filename": heading_wav.name,
                "start_idx": -1,
                "end_idx": -1,
                "speaker": "NARRATOR",
                "text": f"Heading Ch {chapter_num:02d}",
                "start_ms": cursor_ms,
                "end_ms": cursor_ms + h_ms,
                "start_time": _format_timestamp_ms(cursor_ms),
                "end_time": _format_timestamp_ms(cursor_ms + h_ms),
            }
        )
        cursor_ms += h_ms + CHAPTER_POST_PAUSE_MS

    prev_spk: Optional[str] = None
    prev_text = ""

    for b in blocks:
        pause_ms = _compute_inter_block_pause_ms(
            block=b,
            prev_spk=prev_spk,
            prev_text=prev_text,
            chapter_num=chapter_num,
            has_heading=has_heading,
            language_pack=language_pack,
            author_name=author_name,
        )
        cursor_ms += pause_ms

        wav_path = cache_dir / b.cache_filename
        _, _, dur_sec = _inspect_wav_file(wav_path)
        dur_ms = int(round(dur_sec * 1000))
        start_ms = cursor_ms
        end_ms = cursor_ms + dur_ms
        timeline.append(
            {
                "type": "block",
                "cache_filename": b.cache_filename,
                "start_idx": b.start_idx,
                "end_idx": b.end_idx,
                "speaker": b.speaker,
                "text": b.text,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "start_time": _format_timestamp_ms(start_ms),
                "end_time": _format_timestamp_ms(end_ms),
            }
        )
        cursor_ms = end_ms
        prev_spk = b.speaker
        prev_text = b.text

    return timeline


def assemble_chapter_audio(
    blocks: Sequence[AudioBlockSpec],
    cache_dir: Path,
    chapter_num: int,
    heading_wav: Optional[Path] = None,
    language_pack: Optional[LanguagePack] = None,
    author_name: str = "",
) -> AudioSegment:
    """Assemble audio blocks with precise studio pauses matching professional production."""
    combined = AudioSegment.empty()

    if chapter_num == 0:
        combined += AudioSegment.silent(duration=OPENING_PRE_PAUSE_MS)

    has_heading = bool(heading_wav and heading_wav.exists())
    if has_heading and heading_wav is not None:
        combined += AudioSegment.silent(duration=CHAPTER_PRE_PAUSE_MS)
        combined += AudioSegment.from_file(str(heading_wav))
        combined += AudioSegment.silent(duration=CHAPTER_POST_PAUSE_MS)

    prev_spk: Optional[str] = None
    prev_text = ""

    for b in blocks:
        wav_path = cache_dir / b.cache_filename
        if not wav_path.exists():
            raise FileNotFoundError(f"Missing cached audio block: {wav_path}")
        seg = AudioSegment.from_file(str(wav_path))
        pause_ms = _compute_inter_block_pause_ms(
            block=b,
            prev_spk=prev_spk,
            prev_text=prev_text,
            chapter_num=chapter_num,
            has_heading=has_heading,
            language_pack=language_pack,
            author_name=author_name,
        )
        if pause_ms > 0:
            combined += AudioSegment.silent(duration=pause_ms)

        combined += seg
        prev_spk = b.speaker
        prev_text = b.text

    combined += AudioSegment.silent(duration=CHAPTER_END_PAUSE_MS)
    return combined


def _render_block_with_dual_support(
    b: AudioBlockSpec,
    chapter_num: int,
    cast_reg: CastRegistry,
    pack: LanguagePack,
    lexicon_path: Optional[Path],
    tts_backend: Any,
    wav_path: Path,
    stress_mode: str = "homographs",
    stress_style: str = "acute",
) -> bool:
    """Render either a single speaker block or a dual simultaneous speaker block ('A И B' / 'A AND B')."""
    norm_text = pack.normalize_prosody_punctuation(
        b.text,
        lexicon_path=lexicon_path,
        stress_mode=stress_mode,
        stress_style=stress_style,
    )
    speaker = b.speaker.strip()

    dual_sep: Optional[str] = None
    for candidate_sep in pack.dual_conjunctions:
        if candidate_sep in speaker:
            dual_sep = candidate_sep
            break

    if dual_sep is not None:
        parts = [p.strip() for p in speaker.split(dual_sep, 1) if p.strip()]
        if len(parts) == 2:
            res1 = cast_reg.resolve(parts[0], chapter_num=chapter_num, chunk_instruct=b.instruct)
            res2 = cast_reg.resolve(parts[1], chapter_num=chapter_num, chunk_instruct=b.instruct)
            tmp1 = wav_path.with_name(f".{wav_path.stem}_dual1.wav")
            tmp2 = wav_path.with_name(f".{wav_path.stem}_dual2.wav")
            try:
                ok1 = _call_render_block(
                    tts_backend, norm_text, res1.voice, res1.dsp, tmp1, instruct=res1.effective_instruct
                )
                ok2 = _call_render_block(
                    tts_backend, norm_text, res2.voice, res2.dsp, tmp2, instruct=res2.effective_instruct
                )
                if not (ok1 and ok2 and tmp1.exists() and tmp2.exists()):
                    return False
                seg1 = AudioSegment.from_file(str(tmp1))
                seg2 = AudioSegment.from_file(str(tmp2)) - 1.5
                offset_ms = 40
                total_len = max(len(seg1), len(seg2) + offset_ms)
                base = AudioSegment.silent(duration=total_len, frame_rate=seg1.frame_rate)
                mixed = base.overlay(seg1, position=0).overlay(seg2, position=offset_ms)
                mixed.export(str(wav_path), format="wav")
                return True
            finally:
                for p in (tmp1, tmp2):
                    if p.exists():
                        try:
                            p.unlink()
                        except OSError:
                            pass

    res = cast_reg.resolve(speaker, chapter_num=chapter_num, chunk_instruct=b.instruct)
    return _call_render_block(
        tts_backend, norm_text, res.voice, res.dsp, wav_path, instruct=res.effective_instruct
    )


def synthesize_chapter(
    workspace: BookWorkspace,
    chapter_num: int,
    concurrency: int = 4,
    assemble_only: bool = False,
    max_chars: int = 650,
    tts_backend: Optional[Any] = None,
    backend_name: str = "auto",
    model: Optional[str] = None,
    stress_mode: str = "homographs",
    stress_style: str = "acute",
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> Dict[str, Any]:
    """Render and assemble a complete chapter into a studio MP3 master.

    1. Acquires session lockfile (`.lock.json`).
    2. Validates chapter index and groups canonical chunks into speech blocks.
    3. Synthesizes chapter heading (if ch > 0 and not `skip_heading`) with solemn narrator delivery.
    4. Concurrently renders missing/corrupted block WAVs (including dual speakers) using active TTS backend.
    5. Audits `audio_cache/chXX/` ensuring 100% cache hit, zero hardlinks, and valid CPS durations.
    6. Assembles WAVs with studio pauses into `audio_output/*.mp3` and emits `chXX_timeline.json`.
    7. Tags ID3v2 metadata, updates `cache_manifest.json`, and syncs master MP3 + `cover.png` to `final_book/`.
    """
    if not workspace.chapters_file.exists():
        raise FileNotFoundError(f"Missing chapter index at {workspace.chapters_file}")
    chapters = json.loads(workspace.chapters_file.read_text(encoding="utf-8"))
    ch_entry = next(
        (c for c in chapters if int(c.get("chapter_num", c.get("chapter", -1))) == chapter_num),
        None,
    )
    if ch_entry is None:
        raise ValueError(f"Chapter {chapter_num} not found in {workspace.chapters_file}")

    workspace.acquire_lock("synthesize", f"Chapter {chapter_num:02d}")
    try:
        start_idx = int(ch_entry["start_idx"])
        end_idx = int(ch_entry["end_idx"])
        ch_title = (ch_entry.get("title") or "").strip()

        meta = workspace.load_metadata()
        pack = load_language_pack(meta.language)
        lexicon_path = workspace.lexicon_file if workspace.lexicon_file.exists() else None
        cast_reg = CastRegistry.from_dict(json.loads(workspace.cast_file.read_text(encoding="utf-8")))

        script = json.loads(workspace.script_file.read_text(encoding="utf-8"))
        ch_chunks = script[start_idx : end_idx + 1]
        blocks = group_consecutive_chunks(
            ch_chunks,
            start_idx=start_idx,
            max_chars=max_chars,
            language_pack=pack,
            book_title=meta.title,
        )

        ch_cache_dir = workspace.audio_cache_dir / f"ch{chapter_num:02d}"
        ch_cache_dir.mkdir(parents=True, exist_ok=True)

        if tts_backend is None:
            from pergamon.backends.gemini_direct import create_tts_backend
            tts_backend = create_tts_backend(mode=backend_name, workdir=workspace.workdir, model=model)

        skip_heading = bool(ch_entry.get("skip_heading", False)) or pack.is_non_numbered_chapter_title(ch_title)

        # 1. Heading audio (for chapters > 0 unless skip_heading is True)
        heading_wav: Optional[Path] = None
        heading_text = ""
        if chapter_num > 0 and not skip_heading:
            heading_text = pack.format_spoken_chapter_heading(chapter_num, ch_title)
            heading_wav = ch_cache_dir / f"heading_ch{chapter_num:02d}.wav"
            valid, linked, _ = _inspect_wav_file(heading_wav)
            if (not valid or linked) and not assemble_only:
                if linked and heading_wav.exists():
                    heading_wav.unlink()
                narrator_call = cast_reg.resolve("NARRATOR", chapter_num=chapter_num)
                ok = _call_render_block(
                    tts_backend,
                    heading_text,
                    narrator_call.voice,
                    narrator_call.dsp,
                    heading_wav,
                    instruct=narrator_call.effective_instruct,
                )
                if not ok or not heading_wav.exists():
                    raise RuntimeError(f"Failed to synthesize chapter heading: {heading_text}")

        # 2. Identify missing or invalid blocks
        duplicate_inodes = _find_active_duplicate_inodes([ch_cache_dir / b.cache_filename for b in blocks])
        missing_blocks: List[AudioBlockSpec] = []
        for b in blocks:
            wav_path = ch_cache_dir / b.cache_filename
            valid, linked, dur = _inspect_wav_file(wav_path, duplicate_inodes)
            cps_bad = False
            if valid:
                alnum_count = len(ALNUM_RE.findall(b.text))
                if alnum_count >= 10:
                    est_sec = max(0.8, len(b.text) / 14.0)
                    if dur < est_sec * 0.35 or (dur > est_sec * 4.0 and dur > 5.0):
                        cps_bad = True
            if not valid or linked or cps_bad:
                missing_blocks.append(b)

        if missing_blocks and assemble_only:
            raise RuntimeError(
                f"Cannot assemble Chapter {chapter_num}: {len(missing_blocks)} blocks missing or invalid with --assemble-only"
            )

        # 3. Concurrently render missing blocks
        if missing_blocks:
            total_missing = len(missing_blocks)
            completed_count = 0
            lock = threading.Lock()

            def _worker(b: AudioBlockSpec) -> Tuple[str, bool, Optional[str]]:
                nonlocal completed_count
                wav_path = ch_cache_dir / b.cache_filename
                if wav_path.is_symlink() or (wav_path.exists() and os.lstat(wav_path).st_nlink > 1):
                    try:
                        wav_path.unlink()
                    except OSError:
                        pass

                try:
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
                    with lock:
                        completed_count += 1
                        if progress_callback:
                            progress_callback(completed_count, total_missing, b.cache_filename)
                    if ok and wav_path.exists():
                        return (b.cache_filename, True, None)
                    return (b.cache_filename, False, "TTS backend failed to produce valid audio")
                except Exception as e:
                    with lock:
                        completed_count += 1
                        if progress_callback:
                            progress_callback(completed_count, total_missing, b.cache_filename)
                    return (b.cache_filename, False, str(e))

            workers = max(1, min(concurrency, len(missing_blocks)))
            errors: List[str] = []
            with ThreadPoolExecutor(max_workers=workers) as executor:
                future_to_block = {executor.submit(_worker, b): b for b in missing_blocks}
                for fut in as_completed(future_to_block):
                    fname, ok, err = fut.result()
                    if not ok:
                        errors.append(f"{fname}: {err}")

            if errors:
                raise RuntimeError(
                    f"Failed to synthesize {len(errors)} blocks in Chapter {chapter_num}:\n" + "\n".join(errors[:10])
                )

        # 4. Strict audit verification
        audit = audit_chapter_cache(
            chapter_num=chapter_num,
            chapter_chunks=ch_chunks,
            start_idx=start_idx,
            chapter_cache_dir=ch_cache_dir,
            max_chars=max_chars,
            skip_heading=skip_heading,
            language_pack=pack,
            book_title=meta.title,
        )
        if not audit.is_100_percent_cached_and_valid:
            raise RuntimeError(
                f"Chapter {chapter_num} failed cache audit: {len(audit.missing_blocks)} missing, "
                f"{len(audit.hardlinked_files)} hardlinks, {len(audit.corrupted_files)} corrupted, "
                f"{len(audit.duration_mismatches)} duration mismatches"
            )

        # 5. Assemble into audio_output/*.mp3 and write chXX_timeline.json
        workspace.audio_output_dir.mkdir(parents=True, exist_ok=True)
        slug = ch_entry.get("slug") or pack.slugify_title(ch_title, chapter_num)
        book_prefix = (meta.book_id or "book").replace("-", "_")
        mp3_filename = f"{book_prefix}_ch{chapter_num:02d}_{slug}.mp3"
        out_mp3_path = workspace.audio_output_dir / mp3_filename
        timeline_path = workspace.audio_output_dir / f"ch{chapter_num:02d}_timeline.json"

        timeline = build_chapter_timeline(
            blocks=blocks,
            cache_dir=ch_cache_dir,
            chapter_num=chapter_num,
            heading_wav=heading_wav,
            language_pack=pack,
            author_name=meta.author,
        )
        timeline_path.write_text(
            json.dumps(
                {
                    "chapter_num": chapter_num,
                    "title": ch_title,
                    "slug": slug,
                    "mp3_filename": mp3_filename,
                    "entries": timeline,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        assembled_audio = assemble_chapter_audio(
            blocks=blocks,
            cache_dir=ch_cache_dir,
            chapter_num=chapter_num,
            heading_wav=heading_wav,
            language_pack=pack,
            author_name=meta.author,
        )

        total_chapters = len(chapters)
        album_title = meta.title.split(": ", 1)[-1] if ": " in meta.title else meta.title
        tag_title = heading_text if heading_text else (ch_title or pack.format_spoken_chapter_heading(chapter_num))
        tags = {
            "artist": meta.author,
            "album_artist": meta.author,
            "album": album_title,
            "title": tag_title,
            "track": f"{chapter_num + 1}/{total_chapters}",
            "genre": "Audiobook",
        }

        assembled_audio.export(str(out_mp3_path), format="mp3", bitrate="192k", tags=tags)
        duration_sec = len(assembled_audio) / 1000.0
        size_bytes = out_mp3_path.stat().st_size
        del assembled_audio
        gc.collect()

        # 6. Update cache_manifest.json
        manifest: Dict[str, Any] = {"chapters": {}, "blocks": {}}
        if workspace.cache_manifest_file.exists():
            try:
                manifest = json.loads(workspace.cache_manifest_file.read_text(encoding="utf-8"))
            except Exception:
                manifest = {"chapters": {}, "blocks": {}}
        manifest.setdefault("chapters", {})[str(chapter_num)] = {
            "chapter_num": chapter_num,
            "slug": slug,
            "total_blocks": len(blocks),
            "duration_sec": round(duration_sec, 2),
            "mp3_filename": mp3_filename,
        }
        workspace.cache_manifest_file.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        # 7. Final book distribution sync
        final_root = workspace.workdir / "final_book"
        dest_dir: Optional[Path] = None
        if final_root.exists():
            for d in final_root.iterdir():
                if d.is_dir() and not d.name.startswith("."):
                    dest_dir = d
                    break
        if dest_dir is None:
            dest_dir = final_root / f"{meta.author} - {album_title}"
            dest_dir.mkdir(parents=True, exist_ok=True)

        final_mp3_path = dest_dir / mp3_filename
        shutil.copyfile(out_mp3_path, final_mp3_path)

        # Copy cover.png to final_book folder if available
        cover_src = workspace.workdir / "cover.png"
        if cover_src.exists():
            final_cover = dest_dir / "cover.png"
            if not final_cover.exists() or final_cover.stat().st_size != cover_src.stat().st_size:
                shutil.copyfile(cover_src, final_cover)

        result: Dict[str, Any] = {
            "chapter_num": chapter_num,
            "title": ch_title,
            "slug": slug,
            "heading": tag_title,
            "total_blocks": len(blocks),
            "newly_rendered": len(missing_blocks),
            "duration_sec": round(duration_sec, 2),
            "size_mb": round(size_bytes / (1024 * 1024), 2),
            "audio_output_path": str(out_mp3_path),
            "timeline_path": str(timeline_path),
            "final_book_path": str(final_mp3_path),
            "tags": tags,
        }
        if hasattr(tts_backend, "stats") and callable(tts_backend.stats):
            result["backend_stats"] = tts_backend.stats()
        return result
    finally:
        workspace.release_lock()
