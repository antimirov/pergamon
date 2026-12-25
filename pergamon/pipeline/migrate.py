"""Migration Primitives: Import an existing legacy JSON/WAV audiobook project into a Pergamon workspace."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
from typing import Dict, List, Optional

from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn

from pergamon.pipeline.casting import CastRegistry
from pergamon.workspace import BookWorkspace, SessionRegistry


def import_from_alexandria(
    src_dir: Path | str,
    target_workdir: Path | str,
    session_id: Optional[str] = None,
    book_id: Optional[str] = None,
    title: Optional[str] = None,
    author: str = "Unknown Author",
    language: str = "ru",
    source_ebook: str = "",
    known_alias_groups: Optional[Dict[str, List[str]]] = None,
    copy_audio: bool = True,
    registry: Optional[SessionRegistry] = None,
    quiet: bool = False,
) -> BookWorkspace:
    """Import an existing legacy audiobook project (`annotated_script.json`, `chapter_index.json`, `voice_config.json`)."""
    src = Path(src_dir).resolve()
    target = Path(target_workdir).resolve()
    console = Console(stderr=True, quiet=quiet)

    script_src = src / "annotated_script.json"
    chapters_src = src / "chapter_index.json"
    voice_src = src / "voice_config.json"
    lexicon_src = src / "pronunciation_lexicon.json"

    if not script_src.exists():
        raise FileNotFoundError(f"Missing annotated_script.json in {src}")
    if not chapters_src.exists():
        raise FileNotFoundError(f"Missing chapter_index.json in {src}")
    if not voice_src.exists():
        raise FileNotFoundError(f"Missing voice_config.json in {src}")

    resolved_book_id = book_id or src.name.replace("-", "_")
    resolved_session_id = session_id or f"{src.name}-{language}"
    resolved_title = title or src.name

    console.print(f"[bold cyan]📦 Initializing standalone Pergamon workspace at:[/bold cyan] {target}")

    ws = BookWorkspace.initialize(
        workdir=target,
        book_id=resolved_book_id,
        title=resolved_title,
        author=author,
        language=language,
        session_id=resolved_session_id,
        source_ebook=source_ebook,
        audio_dir=target,
    )

    # 1. Copy core script and chapters
    console.print("  [dim]• Copying annotated_script.json and chapter_index.json...[/dim]")
    shutil.copyfile(script_src, ws.script_file)
    shutil.copyfile(chapters_src, ws.chapters_file)

    # 2. Copy lexicon
    if lexicon_src.exists():
        console.print("  [dim]• Copying pronunciation_lexicon.json -> lexicon.json...[/dim]")
        shutil.copyfile(lexicon_src, ws.lexicon_file)

    # 3. Import voice_config.json into CastRegistry -> cast.json
    console.print("  [dim]• Importing voice_config.json into Pergamon CastRegistry...[/dim]")
    legacy_voices = json.loads(voice_src.read_text(encoding="utf-8"))
    script = json.loads(ws.script_file.read_text(encoding="utf-8"))
    chapters = json.loads(ws.chapters_file.read_text(encoding="utf-8"))
    cast_reg = CastRegistry.from_legacy_voice_config(
        legacy_voices,
        script=script,
        chapter_index=chapters,
        known_alias_groups=known_alias_groups,
    )
    cast_reg.save(ws.cast_file)

    # 4. Copy cover artwork if found
    cover_candidates = [src / "cover.png", *sorted(src.rglob("*cover*.png"))]
    for c in cover_candidates:
        if c.is_file():
            shutil.copyfile(c, target / "cover.png")
            console.print(f"  [dim]• Copied {c.name} -> cover.png[/dim]")
            break

    # 5. Copy production log if present
    for log_name in ("PRODUCTION_LOG.md", "README_Russian_book.md"):
        log_src = src / log_name
        if log_src.exists():
            shutil.copyfile(log_src, target / "PRODUCTION_LOG.md")
            console.print(f"  [dim]• Copied {log_name} -> PRODUCTION_LOG.md[/dim]")
            break

    # 6. Copy audio cache with st_nlink == 1 isolation
    audio_src = src / "audio_cache"
    if copy_audio and audio_src.exists():
        console.print("[bold yellow]⚡ Copying audio cache with inode isolation...[/bold yellow]")
        wav_files = list(audio_src.rglob("*.wav"))
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total} blocks"),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("Copying audio blocks...", total=len(wav_files))
            for f in wav_files:
                rel = f.relative_to(audio_src)
                dest = ws.audio_cache_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dest)
                progress.advance(task)
        console.print(f"[bold green]✓ Successfully copied {len(wav_files)} audio blocks to {ws.audio_cache_dir}[/bold green]")

    # 7. Copy finalized master audio if present
    final_book_src = src / "final_book"
    if final_book_src.exists():
        dest_final = target / "final_book"
        dest_final.mkdir(parents=True, exist_ok=True)
        for mp3 in final_book_src.rglob("*.mp3"):
            rel_mp3 = mp3.relative_to(final_book_src)
            d = dest_final / rel_mp3
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(mp3, d)
        console.print("  [dim]• Copied existing master MP3s to final_book/[/dim]")

    # 8. Record Git checkpoint
    commit_sha = ws.checkpoint(
        "import",
        f"Standalone migration of '{resolved_title}' ({len(script)} chunks, {len(chapters)} chapters) from {src}",
    )
    console.print(f"[bold green]✓ Created Git checkpoint on new workspace:[/bold green] {commit_sha[:7]}")

    if registry is not None:
        registry.register_existing(ws, session_id=resolved_session_id)

    return ws
