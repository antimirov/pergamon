"""Stage 6: Final Packaging, UTF-8 ID3 Validation, and SMB-Safe Full-Album Sync (`pergamon/pipeline/finalize.py`).

Production packaging invariants:
- Always validates UTF-8 ID3v2 tags (`artist`, `album_artist`, `album`, `title`, `track`) via `mutagen`
  (with `ffprobe` fallback), checking for missing tags, replacement glyphs (`\\ufffd`), and script sanity.
- Packages `final_book/<dir>/` with chapter MP3s and `cover.png`.
- Always syncs the **full album** (all finalized MP3s + `cover.png`) to any secondary/SMB destination so
  date-suffixed release folders are never left partial after single-chapter re-renders (Problem 32).
- Uses `shutil.copyfile` fallback when `copystat`/`chflags` fail on SMB mounts, normalizes NFC/NFD folder
  names on macOS, and verifies byte-size parity ignoring `.DS_Store`.
"""

from __future__ import annotations

from datetime import datetime
import filecmp
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence
import unicodedata

from mutagen.id3 import APIC, ID3
from mutagen.mp3 import MP3

from pergamon.languages import load_language_pack
from pergamon.workspace import BookWorkspace

REQUIRED_TAGS = ("artist", "album_artist", "album", "title", "track")
CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
LATIN_RE = re.compile(r"[A-Za-z]")
CHAPTER_FILE_RE = re.compile(r"_ch(\d{2})_.+\.mp3$", re.IGNORECASE)


def read_mp3_tags(path: Path) -> Dict[str, str]:
    """Read normalized lowercase ID3 tags using `mutagen` (fallback to `ffprobe`)."""
    tags: Dict[str, str] = {}
    try:
        audio = MP3(str(path), ID3=ID3)
        id3 = audio.tags
        if id3 is not None:
            mapping = {
                "artist": "TPE1",
                "album_artist": "TPE2",
                "album": "TALB",
                "title": "TIT2",
                "track": "TRCK",
                "genre": "TCON",
            }
            for key, frame_id in mapping.items():
                frame = id3.get(frame_id)
                if frame is not None and frame.text:
                    tags[key] = str(frame.text[0])
        if tags:
            return tags
    except Exception:
        pass

    # Fallback to ffprobe
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(path)],
            capture_output=True,
            check=True,
        ).stdout.decode("utf-8", errors="replace")
        raw_tags = json.loads(out).get("format", {}).get("tags", {})
        return {k.lower(): str(v) for k, v in raw_tags.items()}
    except Exception:
        return tags


def verify_mp3_tags(
    path: Path,
    expected_artist: Optional[str] = None,
    expected_album: Optional[str] = None,
    total_chapters: Optional[int] = None,
    script_kind: str = "latin",
    tags: Optional[Dict[str, str]] = None,
) -> List[str]:
    """Return list of ID3 tag problems for `path` (empty list == OK)."""
    problems: List[str] = []
    actual = read_mp3_tags(path) if tags is None else tags
    for key in REQUIRED_TAGS:
        if not actual.get(key):
            problems.append(f"missing tag '{key}'")
    if problems:
        return problems

    if expected_artist and actual["artist"] != expected_artist:
        problems.append(f"artist={actual['artist']!r} (expected {expected_artist!r})")
    if expected_artist and actual["album_artist"] != expected_artist:
        problems.append(f"album_artist={actual['album_artist']!r} (expected {expected_artist!r})")
    if expected_album and actual["album"] != expected_album:
        problems.append(f"album={actual['album']!r} (expected {expected_album!r})")

    title_val = actual["title"]
    if "\ufffd" in title_val:
        problems.append(f"replacement glyph in title: {title_val!r}")
    elif script_kind == "cyrillic" and not CYRILLIC_RE.search(title_val):
        problems.append(f"title missing Cyrillic characters: {title_val!r}")
    elif script_kind == "latin" and not LATIN_RE.search(title_val):
        problems.append(f"title missing Latin characters: {title_val!r}")

    track_val = actual["track"]
    if not re.fullmatch(r"\d+(?:/\d+)?", track_val):
        problems.append(f"invalid track format: {track_val!r}")
    elif total_chapters is not None and "/" in track_val:
        m = CHAPTER_FILE_RE.search(path.name)
        if m:
            expected_track = f"{int(m.group(1)) + 1}/{total_chapters}"
            num_s, tot_s = track_val.split("/", 1)
            if int(tot_s) != total_chapters or int(num_s) != int(m.group(1)) + 1:
                problems.append(f"track={track_val!r} (expected {expected_track!r})")

    return problems


def _sync_file(src: Path, dst: Path, dry_run: bool = False) -> str:
    if dst.exists():
        try:
            if src.stat().st_size == dst.stat().st_size and filecmp.cmp(str(src), str(dst), shallow=False):
                return "unchanged"
        except OSError:
            pass
    if not dry_run:
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(str(src), str(dst))
        except OSError:
            # SMB mounts on macOS often reject copystat / chflags
            shutil.copyfile(str(src), str(dst))
    return "copied"


def _resolve_secondary_subdir(secondary_root: Path, dir_name: str, dry_run: bool = False) -> Path:
    """Resolve NFC/NFD equivalent directory name on macOS SMB mounts without duplicating folders."""
    target_nfc = unicodedata.normalize("NFC", dir_name)
    if secondary_root.exists():
        for entry in secondary_root.iterdir():
            if entry.is_dir() and unicodedata.normalize("NFC", entry.name) == target_nfc:
                return entry
    actual_name = unicodedata.normalize("NFD", dir_name) if sys.platform == "darwin" else dir_name
    target = secondary_root / actual_name
    if not dry_run:
        target.mkdir(parents=True, exist_ok=True)
    return target


def _verify_expected_parity(expected_sizes: Dict[str, int], secondary_dir: Path) -> Dict[str, Any]:
    if not secondary_dir.exists():
        return {"ok": False, "local_count": len(expected_sizes), "secondary_count": 0, "diffs": ["missing directory"]}

    sec: Dict[str, int] = {}
    for f in secondary_dir.iterdir():
        if f.is_file() and f.name != ".DS_Store" and not f.name.startswith("._"):
            sec[unicodedata.normalize("NFC", f.name)] = f.stat().st_size

    loc = {unicodedata.normalize("NFC", k): v for k, v in expected_sizes.items()}
    diffs: List[str] = []
    for name in sorted(set(loc) | set(sec)):
        if name not in sec:
            diffs.append(f"missing_on_secondary:{name}")
        elif name not in loc:
            diffs.append(f"extra_on_secondary:{name}")
        elif loc[name] != sec[name]:
            diffs.append(f"size_mismatch:{name}({loc[name]}!={sec[name]})")
    return {
        "ok": len(diffs) == 0,
        "local_count": len(loc),
        "secondary_count": len(sec),
        "diffs": diffs,
    }


def _find_primary_dest_dir(workspace: BookWorkspace, album_title: str, author: str, out_root: Path) -> Path:
    if out_root.exists():
        for d in sorted(out_root.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                return d
    return out_root / f"{author} - {album_title}"


def embed_cover_art(mp3_path: Path, cover_path: Path) -> bool:
    """Embed `cover_path` (PNG or JPEG) as an ID3v2 front-cover APIC frame in `mp3_path`."""
    raw = cover_path.read_bytes()
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif raw.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    else:
        return False

    audio = MP3(str(mp3_path), ID3=ID3)
    if audio.tags is None:
        audio.add_tags()
    audio.tags.delall("APIC")
    audio.tags.add(
        APIC(
            encoding=3,
            mime=mime,
            type=3,  # Front cover
            desc="Cover",
            data=raw,
        )
    )
    audio.save(v2_version=3)
    return True


def finalize_workspace(
    workspace: BookWorkspace,
    secondary_dir: Optional[Path] = None,
    date_suffix: Optional[str] = None,
    chapters: Optional[Sequence[int]] = None,
    dry_run: bool = False,
    embed_cover: bool = False,
    audio_dir: Optional[Path] = None,
    out_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Validate ID3 metadata, package `final_book/`, and full-album sync to optional secondary drive."""
    meta = workspace.load_metadata()
    pack = load_language_pack(meta.language)
    album_title = meta.title.split(": ", 1)[-1] if ": " in meta.title else meta.title

    total_chapters: Optional[int] = None
    if workspace.chapters_file.exists():
        try:
            total_chapters = len(json.loads(workspace.chapters_file.read_text(encoding="utf-8")))
        except Exception:
            total_chapters = None

    src_audio_dir = Path(audio_dir) if audio_dir else workspace.audio_output_dir
    dest_root = Path(out_root) if out_root else (workspace.workdir / "final_book")
    primary_dest = _find_primary_dest_dir(workspace, album_title, meta.author, dest_root)

    book_prefix = (meta.book_id or "book").replace("-", "_")
    all_mp3s = sorted(src_audio_dir.glob(f"{book_prefix}_ch*.mp3")) if src_audio_dir.exists() else []
    if not all_mp3s and src_audio_dir.exists():
        all_mp3s = sorted(src_audio_dir.glob("*_ch*.mp3"))

    selected_mp3s = list(all_mp3s)
    if chapters is not None:
        wanted = {int(c) for c in chapters}
        selected_mp3s = [
            p for p in all_mp3s
            if (m := CHAPTER_FILE_RE.search(p.name)) and int(m.group(1)) in wanted
        ]

    if not dry_run:
        primary_dest.mkdir(parents=True, exist_ok=True)

    cover_src = workspace.workdir / "cover.png"
    cover_status = "missing"
    if cover_src.exists():
        cover_status = _sync_file(cover_src, primary_dest / "cover.png", dry_run=dry_run)

    tag_problems: List[Dict[str, Any]] = []
    primary_synced = {"copied": 0, "unchanged": 0}
    embedded_cover_count = 0
    total_size_bytes = 0

    for src in selected_mp3s:
        probs = verify_mp3_tags(
            src,
            expected_artist=meta.author,
            expected_album=album_title,
            total_chapters=total_chapters,
            script_kind=pack.metadata.script,
        )
        if probs:
            tag_problems.append({"file": src.name, "problems": probs})
        dst_mp3 = primary_dest / src.name
        status = _sync_file(src, dst_mp3, dry_run=dry_run)
        if embed_cover and cover_src.exists() and not dry_run and dst_mp3.exists():
            if embed_cover_art(dst_mp3, cover_src):
                embedded_cover_count += 1
        primary_synced[status] += 1
        total_size_bytes += (dst_mp3.stat().st_size if (not dry_run and dst_mp3.exists()) else src.stat().st_size)

    # Full-album sync to secondary target (always syncs ALL chapter MP3s + cover.png, never partial!)
    secondary_dest: Optional[Path] = None
    secondary_synced: Optional[Dict[str, int]] = None
    parity: Optional[Dict[str, Any]] = None
    if secondary_dir is not None:
        sec_root = Path(secondary_dir)
        suffix = date_suffix
        if suffix is None:
            suffix = datetime.now().strftime("%Y-%m-%d")
        folder_name = (
            f"{primary_dest.name}_{suffix}"
            if suffix and suffix.lower() != "none"
            else primary_dest.name
        )
        secondary_dest = _resolve_secondary_subdir(sec_root, folder_name, dry_run=dry_run)
        secondary_synced = {"copied": 0, "unchanged": 0}
        # Source of truth for full album: all_mp3s overridden by primary_dest (preserves embedded cover art!)
        full_sources: Dict[str, Path] = {}
        for p in all_mp3s:
            full_sources[p.name] = p
        if primary_dest.exists():
            for p in sorted(primary_dest.glob("*.mp3")):
                full_sources[p.name] = p
        expected_sizes: Dict[str, int] = {}
        for name, src_p in sorted(full_sources.items()):
            st = _sync_file(src_p, secondary_dest / name, dry_run=dry_run)
            secondary_synced[st] += 1
            expected_sizes[name] = src_p.stat().st_size
        cover_for_sec = cover_src if cover_src.exists() else ((primary_dest / "cover.png") if (primary_dest / "cover.png").exists() else None)
        if cover_for_sec is not None:
            _sync_file(cover_for_sec, secondary_dest / "cover.png", dry_run=dry_run)
            expected_sizes["cover.png"] = cover_for_sec.stat().st_size
        if not dry_run:
            parity = _verify_expected_parity(expected_sizes, secondary_dest)
        else:
            parity = {
                "ok": True,
                "local_count": len(expected_sizes),
                "secondary_count": len(expected_sizes),
                "diffs": [],
                "simulated": True,
            }

    return {
        "session_id": meta.session_id,
        "dry_run": dry_run,
        "primary_dest": str(primary_dest),
        "secondary_dest": str(secondary_dest) if secondary_dest else None,
        "mp3_count": len(selected_mp3s),
        "total_size_mb": round(total_size_bytes / (1024 * 1024), 2),
        "cover_status": cover_status,
        "embedded_cover_count": embedded_cover_count,
        "primary_synced": primary_synced,
        "secondary_synced": secondary_synced,
        "tag_problems": tag_problems,
        "tag_problem_count": len(tag_problems),
        "parity": parity,
        "ok": (len(tag_problems) == 0) and (parity is None or parity.get("ok", False)),
    }
