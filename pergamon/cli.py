"""Agent-First CLI Primitives for Pergamon (`pergamon ...`).

Designed to be invoked deterministically by AI Agents (Antigravity, Claude Code, Codex, Gemini CLI),
returning structured JSON (`--json`) or clean Markdown/Rich tables for human-in-the-loop review.
"""

from __future__ import annotations

from dataclasses import asdict
import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from rich.console import Console
from rich.table import Table

from pergamon import __version__
from pergamon.languages import load_language_pack
from pergamon.pipeline.casting import CastRegistry, Modality
from pergamon.pipeline.casting_cli import render_cast_table
from pergamon.pipeline.ingest import inspect_ebook, ingest_into_workspace
from pergamon.pipeline.lexicon import (
    list_lexicon_terms,
    refresh_lexicon_cache_blocks,
    scan_script_for_candidate_terms,
    set_lexicon_term,
)
from pergamon.pipeline.migrate import import_from_alexandria
from pergamon.pipeline.finalize import finalize_workspace
from pergamon.pipeline.ops import (
    apply_batch_repair,
    get_pipeline_status,
    locate_audio_timestamp,
    render_scene_preview,
    surgical_repair,
)
from pergamon.pipeline.script import build_workspace_script, realign_chapter_index, sync_cast_from_script
from pergamon.pipeline.synthesize import audit_chapter_cache, synthesize_chapter
from pergamon.pipeline.verify import audit_annotated_script
from pergamon.workspace import GITIGNORE_PRESETS, SessionRegistry


def _parse_chapter_list(spec: Optional[str]) -> Optional[List[int]]:
    if not spec:
        return None
    result: List[int] = []
    for part in spec.split(","):
        part = part.strip()
        if ".." in part:
            s, e = part.split("..", 1)
            result.extend(range(int(s), int(e) + 1))
        elif "-" in part:
            s, e = part.split("-", 1)
            result.extend(range(int(s), int(e) + 1))
        elif part:
            result.append(int(part))
    return sorted(set(result))


def cmd_sessions(args: argparse.Namespace, registry: SessionRegistry) -> int:
    console = Console()
    if args.sessions_action == "init":
        preset = "track-all" if getattr(args, "track_all", False) else (
            "track-masters" if getattr(args, "track_masters", False) else getattr(args, "gitignore_preset", "default")
        )
        ws = registry.create_session(
            book_id=args.book_id,
            title=args.title,
            author=args.author,
            language=args.lang,
            source_ebook=args.ebook or "",
            session_id=args.id,
            workdir=Path(args.dir) if args.dir else None,
            audio_dir=Path(args.audio_dir) if args.audio_dir else None,
            inherit_from=getattr(args, "inherit", None),
            gitignore_preset=preset,
        )
        status = ws.get_status()
        if args.json:
            print(json.dumps(asdict(status), ensure_ascii=False, indent=2))
        else:
            console.print(f"[bold green]✓ Initialized session '{status.session_id}'[/bold green] at {status.workdir}")
            if getattr(args, "inherit", None):
                console.print(f"[cyan]🔗 Inherited series continuity from '{args.inherit}'[/cyan]")
        return 0

    if args.sessions_action == "inherit":
        target_session = getattr(args, "session", None) or getattr(args, "id", None)
        if not target_session:
            console.print("[bold red]Error: --session (-s) is required for 'sessions inherit'[/bold red]")
            return 1
        source_id = getattr(args, "from_session", None) or getattr(args, "inherit", None)
        if not source_id:
            console.print("[bold red]Error: --from or --inherit is required for 'sessions inherit'[/bold red]")
            return 1
        target_ws = registry.get_workspace(target_session)
        source_ws = registry.get_workspace(source_id)
        result = target_ws.inherit_from(source_ws)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            console.print(f"[bold green]✓ Inherited continuity into '{result['target_session']}' from '{result['source_session']}'[/bold green]")
            console.print(f"Terms: {result['terms_inherited']} | Cast: {result['entities_inherited']} | Aliases: {result['aliases_inherited']}")
            console.print(f"Git Commit: {result['commit'][:7] if result['commit'] else 'unchanged'}")
        return 0

    statuses = registry.list_sessions()
    if args.json:
        print(json.dumps([asdict(s) for s in statuses], ensure_ascii=False, indent=2))
        return 0

    table = Table(title="📚 Pergamon Parallel Audiobook Sessions", show_lines=True, header_style="bold cyan")
    table.add_column("Session ID", style="bold white")
    table.add_column("Book & Language")
    table.add_column("Live Status")
    table.add_column("Stage")
    table.add_column("Workdir / Audio Dir", style="dim")

    for s in statuses:
        live = (
            f"[bold yellow]⚡ RUNNING (PID {s.active_pid}: {s.active_task})[/bold yellow]"
            if s.is_running
            else "[bold green]🟢 IDLE[/bold green]"
        )
        loc = s.workdir if s.workdir == s.audio_dir else f"git: {s.workdir}\naudio: {s.audio_dir}"
        book_info = f"{s.author} — {s.title} [{s.language}]"
        if s.inherited_from:
            book_info += f"\n[cyan]🔗 from: {s.inherited_from}[/cyan]"
        table.add_row(
            s.session_id,
            book_info,
            live,
            s.current_stage,
            loc,
        )
    console.print(table)
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    report = inspect_ebook(args.ebook)
    if args.json:
        print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
        return 0

    console = Console()
    console.print(f"[bold cyan]📖 Ebook Feasibility Report: {report.title}[/bold cyan] by [italic]{report.author}[/italic]")
    console.print(f"Format: {report.file_format} | Language: {report.detected_language.upper()} | Chapters: {report.chapter_count}")
    console.print(f"Total Words: {report.total_words:,} | Total Chars: {report.total_chars:,} | Approx Duration: [bold green]{report.estimated_duration_hours} hours[/bold green]\n")

    cost_table = Table(title="💰 Projected Production Cost Matrix", show_lines=True, header_style="bold yellow")
    cost_table.add_column("Provider / Model", style="bold white")
    cost_table.add_column("Estimated Cost", style="bold green")
    cost_table.add_column("Rate Description", style="dim")
    for c in report.cost_matrix:
        price_str = "$0.00 (100% Free)" if c.is_offline_free else f"${c.estimated_cost_usd:.2f}"
        cost_table.add_row(f"{c.provider} ({c.model})", price_str, c.rate_description)
    console.print(cost_table)
    return 0


def cmd_ingest(args: argparse.Namespace, registry: SessionRegistry) -> int:
    report = inspect_ebook(args.ebook)
    preset = "track-all" if getattr(args, "track_all", False) else (
        "track-masters" if getattr(args, "track_masters", False) else getattr(args, "gitignore_preset", "default")
    )
    ws = registry.create_session(
        book_id=args.book_id or Path(args.ebook).stem,
        title=report.title,
        author=report.author,
        language=args.lang or report.detected_language,
        source_ebook=str(Path(args.ebook).resolve()),
        session_id=args.id,
        workdir=Path(args.dir) if args.dir else None,
        audio_dir=Path(args.audio_dir) if args.audio_dir else None,
        inherit_from=getattr(args, "inherit", None),
        gitignore_preset=preset,
    )
    res = ingest_into_workspace(report, ws)
    if getattr(args, "inherit", None):
        res["inherited_from"] = args.inherit
    res["gitignore_preset"] = preset
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        console = Console()
        console.print(f"[bold green]✓ Ingested '{res['title']}' into session '{res['session_id']}'[/bold green]")
        if getattr(args, "inherit", None):
            console.print(f"[cyan]🔗 Inherited series continuity from '{args.inherit}'[/cyan]")
        if preset != "default":
            console.print(f"[magenta]🔒 Git Tracking: preset '{preset}' (audio files tracked in Git)[/magenta]")
        console.print(f"Chapters: {res['chapters']} | Est Duration: {res['duration_hours']}h | Git Commit: {res['commit'][:7]}")
    return 0


def cmd_status(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = registry.get_workspace(args.session)
    st = get_pipeline_status(ws, chapter_num=args.chapter)
    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0

    console = Console()
    console.print(f"[bold cyan]🧭 Pergamon Pipeline Compass: {st['session_id']}[/bold cyan] ({st['author']} — {st['title']})")
    console.print(
        f"Overall State: [bold green]{st['overall_state']}[/bold green] | "
        f"Chapters Mastered: {st['progress']['chapters_mastered']}/{st['progress']['total_chapters']} | "
        f"100% Cached: {st['progress']['chapters_100_pct_cached']}/{st['progress']['total_chapters']}"
    )
    console.print(
        f"Script: {st['script']['active_chunks']} active / {st['script']['tombstoned_chunks']} tombstoned "
        f"(clean={st['script']['is_clean']}) | "
        f"Lexicon: {st['lexicon']['verified_terms']}/{st['lexicon']['total_terms']} verified | "
        f"Cast: {st['cast']['voiced_entities']}/{st['cast']['total_entities']} voiced"
    )
    if st.get("chapter_detail"):
        cd = st["chapter_detail"]
        console.print(
            f"Chapter {cd['chapter_num']:02d} ({cd['title']}): state=[bold]{cd['state']}[/bold], "
            f"blocks={cd['cached_blocks']}/{cd['total_blocks']}, uncast={cd['uncast_speakers']}"
        )
    console.print(f"\n[bold yellow]👉 Recommended Next Command:[/bold yellow] [white]{st['recommended_next_command']}[/white]")
    return 0


def cmd_script(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = registry.get_workspace(args.session)
    if args.script_action == "sync-cast":
        script = json.loads(ws.script_file.read_text(encoding="utf-8"))
        chapters = json.loads(ws.chapters_file.read_text(encoding="utf-8"))
        cast_reg = sync_cast_from_script(ws, script, chapters)
        commit = ws.checkpoint("script", f"Synchronized cast.json ({len(cast_reg.entities)} entities) from annotated_script.json")
        res = {"entities": len(cast_reg.entities), "aliases": len(cast_reg.aliases), "commit": commit or ""}
    elif args.script_action == "realign-index":
        epub_p = Path(args.epub) if getattr(args, "epub", None) else None
        res = realign_chapter_index(ws, epub_path=epub_p, apply=bool(getattr(args, "apply", False)))
        if getattr(args, "apply", False) and res["shifts_detected"] > 0:
            res["commit"] = ws.checkpoint("script", f"Realigned {res['shifts_detected']} chapter index boundaries") or ""
    else:
        res = build_workspace_script(ws)
        commit = ws.checkpoint("script", f"Segmented {res['total_chapters']} chapters into {res['total_chunks']} chunks")
        res["commit"] = commit or ""

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"Script action '{args.script_action}' completed: {res}")
    return 0


def cmd_lexicon(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = registry.get_workspace(args.session)
    console = Console()

    if args.lexicon_action == "scan":
        cands = scan_script_for_candidate_terms(
            ws,
            min_occurrences=args.min_occurrences,
            save_candidates=args.save,
        )
        if args.json:
            print(json.dumps(cands, ensure_ascii=False, indent=2))
        else:
            console.print(f"[bold cyan]🔍 Discovered {len(cands)} candidate domain/sci-fi terms:[/bold cyan]")
            for c in cands:
                console.print(f"- [bold]{c['canonical_form']}[/bold] ({c['category']}, {c['occurrences']}x): {c['context']}")
        return 0

    if args.lexicon_action == "set":
        if not args.term or not args.stressed:
            console.print("[bold red]Error: --term and --stressed are required for 'lexicon set'[/bold red]")
            return 1
        entry = set_lexicon_term(
            ws,
            term_key=args.term,
            stressed_form=args.stressed,
            category=args.category or "user-defined",
            pattern=args.pattern,
            exact_case=bool(args.exact_case),
            notes=args.notes,
            user_verified=True,
        )
        commit = ws.checkpoint("lexicon", f"Verified pronunciation '{entry['term']}' -> '{entry['stressed']}'")
        entry["commit"] = commit or ""
        if args.json:
            print(json.dumps(entry, ensure_ascii=False, indent=2))
        else:
            console.print(f"[bold green]✓ Verified lexicon term '{entry['term']}' -> '{entry['stressed']}'[/bold green]")
        return 0

    if args.lexicon_action == "refresh":
        term_list = [t.strip() for t in args.terms.split(",") if t.strip()] if args.terms else None
        ch_list = _parse_chapter_list(args.chapters)
        rep = refresh_lexicon_cache_blocks(
            ws,
            terms=term_list,
            chapters=ch_list,
            dry_run=bool(args.dry_run),
        )
        if args.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            mode = "DRY RUN" if rep["dry_run"] else "REFRESHED"
            console.print(
                f"[bold green]✓ Lexicon Cache {mode}:[/bold green] "
                f"{rep['total_blocks_matched']} blocks matched across chapters {rep['affected_chapters']}, "
                f"{rep['purged_wav_files']} WAV files purged."
            )
        return 0

    terms = list_lexicon_terms(ws, unverified_only=bool(args.unverified))
    if args.json:
        print(json.dumps(terms, ensure_ascii=False, indent=2))
    else:
        title = "Unverified Pronunciation Terms" if args.unverified else "Pronunciation Lexicon"
        table = Table(title=f"🗣️ {title} ({len(terms)})", show_lines=True, header_style="bold cyan")
        table.add_column("Term", style="bold white")
        table.add_column("Stressed", style="bold green")
        table.add_column("Category")
        table.add_column("Verified")
        table.add_column("Sample Context", style="dim")
        for t in terms:
            table.add_row(
                t["canonical_form"],
                t["stressed"],
                t["category"],
                "✓" if t["user_verified"] else "⏳ Pending",
                t["context"],
            )
        console.print(table)
    return 0


def cmd_verify(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = registry.get_workspace(args.session)
    meta = ws.load_metadata()
    pack = load_language_pack(meta.language)
    script = json.loads(ws.script_file.read_text(encoding="utf-8"))
    cast_reg = None
    if ws.cast_file.exists() and getattr(args, "check_cast", False):
        cast_reg = CastRegistry.from_dict(json.loads(ws.cast_file.read_text(encoding="utf-8")))
    chapters = json.loads(ws.chapters_file.read_text(encoding="utf-8")) if ws.chapters_file.exists() else None
    src_ch_dir = (ws.source_dir / "chapters") if (ws.source_dir / "chapters").exists() else None
    epub_p = Path(args.epub) if getattr(args, "epub", None) else None

    report = audit_annotated_script(
        script,
        pack,
        cast_registry=cast_reg,
        chapter_index=chapters,
        source_chapters_dir=src_ch_dir,
        epub_path=epub_p,
    )
    strict = bool(getattr(args, "strict", False))
    passed = report.is_strictly_clean if strict else report.is_clean
    if args.json:
        print(
            json.dumps(
                {
                    **asdict(report),
                    "is_clean": report.is_clean,
                    "has_advisories": report.has_advisories,
                    "is_strictly_clean": report.is_strictly_clean,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(
            f"Script Audit ({meta.session_id}): total={report.total_chunks}, "
            f"active={report.active_chunks}, tombstoned={report.tombstoned_chunks}, "
            f"dups={len(report.duplicate_overlaps)}, mixed_script={len(report.mixed_script_tokens)}, "
            f"json_leaks={len(report.json_leak_chunks)}, orphan_punct={len(report.orphan_punctuation_chunks)}, "
            f"missing_src={len(report.missing_source_sentences)}, low_ov={len(report.low_source_overlap_chunks)}, "
            f"weird_punct={len(report.weird_punctuation_chunks)}, narr_quotes={len(report.narrator_quoted_dialogue)}, "
            f"cast_parity={len(report.cast_parity_issues)}, clean={report.is_clean}, strict_clean={report.is_strictly_clean}"
        )
    return 0 if passed else 1


def cmd_cast(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = registry.get_workspace(args.session)
    cast_reg = CastRegistry.from_dict(json.loads(ws.cast_file.read_text(encoding="utf-8")))

    if args.cast_action == "merge":
        ch_range = None
        if args.chapters:
            s_ch, e_ch = args.chapters.split(":", 1)
            ch_range = (int(s_ch), int(e_ch))
        cast_reg.merge_entities(
            source_entity_id=args.source,
            target_entity_id=args.target,
            modality=Modality(args.modality),
            chapter_range=ch_range,
            notes=args.notes or "",
        )
        cast_reg.save(ws.cast_file)
        ws.checkpoint("cast", f"Merged '{args.source}' -> '{args.target}' (modality={args.modality})")
        print(f"Merged '{args.source}' -> '{args.target}'")
        return 0

    if args.cast_action == "assign":
        if not args.entity or not args.voice:
            print("Error: --entity and --voice are required for 'cast assign'")
            return 1
        ent = cast_reg.assign_voice(
            entity_id=args.entity,
            voice_id=args.voice,
            pitch_semitones=args.pitch,
            speed=args.speed,
            warmth_db=args.warmth,
            presence_db=args.presence,
            instruct=args.instruct,
            gender=args.gender,
            description=args.notes,
        )
        cast_reg.save(ws.cast_file)
        commit = ws.checkpoint(
            "cast",
            f"Assigned voice '{ent.voice.voice_id}' (pitch={ent.voice.pitch_semitones:+.1f}st, speed={ent.voice.speed:.2f}x) to '{ent.canonical_name}'",
        )
        res = {
            "entity_id": ent.entity_id,
            "canonical_name": ent.canonical_name,
            "voice": asdict(ent.voice),
            "commit": commit or "",
        }
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Assigned {ent.voice.voice_id} to {ent.canonical_name} ({ent.entity_id})")
        return 0

    if args.cast_action == "audition":
        voices: List[Dict[str, Any]] = []
        for v in args.voices.split(","):
            v = v.strip()
            if not v:
                continue
            item: Dict[str, Any] = {"voice_id": v}
            if args.pitch is not None:
                item["pitch_semitones"] = args.pitch
            if args.speed is not None:
                item["speed"] = args.speed
            if args.warmth is not None:
                item["warmth_db"] = args.warmth
            if args.presence is not None:
                item["presence_db"] = args.presence
            voices.append(item)

        meta = ws.load_metadata()
        pack = load_language_pack(meta.language)
        lexicon_path = ws.lexicon_file if ws.lexicon_file.exists() else None
        tts_backend = None
        if getattr(args, "render", False):
            from pergamon.backends.gemini_direct import create_tts_backend
            tts_backend = create_tts_backend(
                mode=getattr(args, "backend", "auto"),
                workdir=ws.workdir,
                model=getattr(args, "model", None),
            )

        links = cast_reg.build_audition_plan(
            args.entity,
            voices,
            ws.auditions_dir,
            render=bool(getattr(args, "render", False)),
            tts_backend=tts_backend,
            language_pack=pack,
            lexicon_path=lexicon_path,
        )
        if args.json:
            print(
                json.dumps(
                    [
                        {
                            "option": link.option_index,
                            "voice_id": link.voice_id,
                            "markdown_link": link.to_markdown_link(),
                            "wav_path": str(link.wav_path),
                            "sample_text": link.sample_text,
                        }
                        for link in links
                    ],
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            for link in links:
                print(f"- {link.to_markdown_link()}")
        return 0

    if args.json:
        print(json.dumps(cast_reg.to_dict(), ensure_ascii=False, indent=2))
    else:
        render_cast_table(cast_reg)
    return 0


def cmd_locate(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = registry.get_workspace(args.session)
    res = locate_audio_timestamp(ws, chapter_num=int(args.chapter), timestamp_str=args.at)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        console = Console()
        console.print(
            f"[bold cyan]🎯 Located Ch {res['chapter_num']:02d} @ {res['query_timestamp']}[/bold cyan] -> "
            f"[bold white]{res['cache_filename']}[/bold white] ({res['start_time']}–{res['end_time']})"
        )
        console.print(f"Speaker: [bold green]{res['speaker']}[/bold green] | Chunks: #{res['start_idx']}..#{res['end_idx']}")
        console.print(f"Text: «{res['text']}»")
        console.print(f"Audio: {res['markdown_link']}")
    return 0


def cmd_repair(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = registry.get_workspace(args.session)
    if args.repair_action == "apply-batch":
        if not getattr(args, "plan", None):
            print("Error: --plan <fixes.json> is required for 'repair apply-batch'")
            return 1
        plan_ops = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        if not isinstance(plan_ops, list):
            print("Error: repair plan JSON must be a list of operation dicts")
            return 1
        res = apply_batch_repair(ws, plan_ops, dry_run=bool(getattr(args, "dry_run", False)))
        if not getattr(args, "dry_run", False):
            commit = ws.checkpoint(
                "repair",
                f"Batch repair ({res['ops_count']} ops, delta={res['delta_chunks']:+d} chunks, "
                f"renamed={res['wavs_renamed']}, deleted={res['wavs_deleted']})",
            )
            res["commit"] = commit or ""
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            console = Console()
            mode = "DRY RUN" if res["dry_run"] else "APPLIED"
            console.print(
                f"[bold green]✓ Batch repair {mode}:[/bold green] {res['ops_count']} ops "
                f"({res['old_length']} → {res['new_length']}, Δ{res['delta_chunks']:+d}) | "
                f"WAVs renamed={res['wavs_renamed']}, deleted={res['wavs_deleted']}, to_render={res['wavs_to_render']}"
            )
        return 0

    if args.chunk is None:
        print(f"Error: --chunk is required for 'repair {args.repair_action}'")
        return 1

    res = surgical_repair(
        ws,
        action=args.repair_action,
        chunk_idx=int(args.chunk),
        new_speaker=args.speaker,
        new_text=args.text,
        new_instruct=args.instruct,
    )
    commit = ws.checkpoint(
        "repair",
        f"Surgical {args.repair_action} repair on chunk #{args.chunk} in Ch {res['chapter_num']:02d} "
        f"(purged {len(res['purged_wav_files'])} WAVs)",
    )
    res["commit"] = commit or ""
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        console = Console()
        console.print(
            f"[bold green]✓ Surgical '{args.repair_action}' repair applied to Chunk #{res['chunk_idx']} "
            f"(Ch {res['chapter_num']:02d})[/bold green]"
        )
        console.print(f"Purged stale WAVs: {res['purged_wav_files']}")
    return 0


def cmd_preview(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = registry.get_workspace(args.session)
    res = render_scene_preview(
        ws,
        chapter_num=int(args.chapter),
        max_blocks=int(args.blocks or 6),
        start_block=args.start_block,
        backend_name=getattr(args, "backend", "auto"),
        model=getattr(args, "model", None),
        stress_mode=getattr(args, "stress_mode", "homographs"),
        stress_style=getattr(args, "stress_style", "acute"),
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        console = Console()
        console.print(f"[bold green]✓ Rendered Scene Preview for Chapter {res['chapter_num']:02d}[/bold green]")
        console.print(f"Speakers: {', '.join(res['speakers'])} | Duration: {res['duration_sec']}s")
        console.print(res["markdown_link"])
    return 0


def cmd_cache_audit(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = registry.get_workspace(args.session)
    meta = ws.load_metadata()
    pack = load_language_pack(meta.language)
    script = json.loads(ws.script_file.read_text(encoding="utf-8"))
    chapters = json.loads(ws.chapters_file.read_text(encoding="utf-8"))
    filter_chs = _parse_chapter_list(args.chapters)
    check_md5 = bool(getattr(args, "check_md5", False))
    purge_orphans = bool(getattr(args, "purge_orphans", False))
    strict_cps = (6.0, 26.0) if bool(getattr(args, "strict_cps", False)) else None

    audits = []
    for ch in chapters:
        ch_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
        if filter_chs is not None and ch_num not in filter_chs:
            continue
        s_idx = int(ch["start_idx"])
        e_idx = int(ch["end_idx"])
        ch_title = (ch.get("title") or "").strip()
        skip_heading = bool(ch.get("skip_heading", False)) or pack.is_non_numbered_chapter_title(ch_title)
        ch_chunks = script[s_idx : e_idx + 1]
        ch_dir = ws.audio_cache_dir / f"ch{ch_num:02d}"
        audits.append(
            audit_chapter_cache(
                ch_num,
                ch_chunks,
                s_idx,
                ch_dir,
                skip_heading=skip_heading,
                language_pack=pack,
                book_title=meta.title,
                check_md5=check_md5,
                purge_orphans=purge_orphans,
                strict_cps_bounds=strict_cps,
            )
        )

    if args.json:
        print(
            json.dumps(
                [
                    {
                        **asdict(a),
                        "is_100_percent_cached_and_valid": a.is_100_percent_cached_and_valid,
                    }
                    for a in audits
                ],
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for a in audits:
            extras = []
            if a.orphan_files:
                extras.append(f"orphans={len(a.orphan_files)}")
            if a.duplicate_md5_groups:
                extras.append(f"dup_md5={len(a.duplicate_md5_groups)}")
            if a.tiny_files:
                extras.append(f"tiny={len(a.tiny_files)}")
            if a.cps_outliers:
                extras.append(f"cps_outliers={len(a.cps_outliers)}")
            extra_str = (" | " + ", ".join(extras)) if extras else ""
            status = "✓ 100% CACHED" if a.is_100_percent_cached_and_valid else f"⚠ {len(a.missing_blocks)} missing"
            print(
                f"Ch {a.chapter_num:02d}: {a.cached_blocks}/{a.total_blocks} blocks "
                f"({a.total_duration_sec / 60.0:.1f} min) [{status}]{extra_str}"
            )
    return 0


def cmd_voices(args: argparse.Namespace) -> int:
    from pergamon.backends.gemini_direct import list_gemini_voices

    langs = [x.strip() for x in args.lang.split(",") if x.strip()] if getattr(args, "lang", None) else None
    ctxs = [x.strip() for x in args.context.split(",") if x.strip()] if getattr(args, "context", None) else None
    vtypes = [x.strip() for x in args.type.split(",") if x.strip()] if getattr(args, "type", None) else None
    data = list_gemini_voices(
        language_code=langs,
        gender=getattr(args, "gender", None),
        pitch=getattr(args, "pitch", None),
        contexts=ctxs,
        voice_type=vtypes,
        search=getattr(args, "search", None),
        page_size=getattr(args, "page_size", None),
    )
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    voices = data.get("voices", [])
    table = Table(title=f"🎙️ Gemini Extended Voice Library ({len(voices)})", show_lines=False, header_style="bold cyan")
    table.add_column("ID / Name", style="bold white")
    table.add_column("Display Name")
    table.add_column("Type")
    table.add_column("Gender")
    table.add_column("Language")
    for v in voices:
        table.add_row(
            str(v.get("id") or v.get("name") or ""),
            str(v.get("display_name") or ""),
            str(v.get("type") or ""),
            str(v.get("gender") or ""),
            str(v.get("language_code") or ""),
        )
    Console().print(table)
    return 0


def cmd_finalize(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = registry.get_workspace(args.session)
    ch_list = _parse_chapter_list(getattr(args, "chapters", None))
    sec_dir = Path(args.secondary_dir) if getattr(args, "secondary_dir", None) else None
    res = finalize_workspace(
        ws,
        secondary_dir=sec_dir,
        date_suffix=getattr(args, "date_suffix", None),
        chapters=ch_list,
        dry_run=bool(getattr(args, "dry_run", False)),
        embed_cover=bool(getattr(args, "embed_cover", False)),
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        console = Console()
        mode = "DRY RUN" if res["dry_run"] else "FINALIZED"
        console.print(
            f"[bold green]✓ {mode} '{res['session_id']}':[/bold green] "
            f"{res['mp3_count']} MP3s ({res['total_size_mb']} MB), cover={res['cover_status']}, "
            f"tag_problems={res['tag_problem_count']}"
        )
        if res["secondary_dest"]:
            p_info = res["parity"] or {}
            console.print(
                f"Secondary sync -> {res['secondary_dest']} "
                f"(parity_ok={p_info.get('ok')}, local={p_info.get('local_count')}, sec={p_info.get('secondary_count')})"
            )
    return 0 if res["ok"] else 1


def cmd_import_alexandria(args: argparse.Namespace, registry: SessionRegistry) -> int:
    ws = import_from_alexandria(
        src_dir=args.src,
        target_workdir=args.dir,
        session_id=args.id,
        book_id=getattr(args, "book_id", None),
        title=getattr(args, "title", None),
        author=getattr(args, "author", None) or "Unknown Author",
        language=getattr(args, "lang", None) or "ru",
        copy_audio=not args.no_audio,
        registry=registry,
        quiet=args.json,
    )
    status = ws.get_status()
    if args.json:
        print(json.dumps(asdict(status), ensure_ascii=False, indent=2))
    else:
        console = Console()
        console.print(f"[bold green]✓ Successfully imported '{status.title}' into session '{status.session_id}'[/bold green]")
        console.print(f"Workdir: {status.workdir}")
    return 0


def cmd_gitignore(args: argparse.Namespace, registry: SessionRegistry) -> int:
    console = Console()
    ws = registry.get_workspace(args.session)

    if args.preset or args.track or args.ignore:
        track_list = [c.strip() for c in args.track.split(",")] if args.track else None
        ignore_list = [c.strip() for c in args.ignore.split(",")] if args.ignore else None
        status = ws.update_gitignore(preset=args.preset, track=track_list, ignore=ignore_list)
        if args.json:
            print(json.dumps(status, ensure_ascii=False, indent=2))
            return 0
        console.print(f"[bold green]✓ Updated .gitignore for '{args.session}'[/bold green]")
        if status.get("commit"):
            console.print(f"Git Commit: {status['commit'][:7]}")
    else:
        status = ws.get_gitignore_status()
        if args.json:
            print(json.dumps(status, ensure_ascii=False, indent=2))
            return 0

    table = Table(
        title=f"🔒 Git Tracking & .gitignore Status: {args.session}",
        show_lines=True,
        header_style="bold cyan",
    )
    table.add_column("Category", style="bold white")
    table.add_column("Description", style="dim")
    table.add_column("Status in Git")

    categories = [
        ("final_book/", "Master MP3 release albums with cover & ID3 tags", not status["final_book_ignored"]),
        ("auditions/", "Character voice audition sample WAVs", not status["auditions_ignored"]),
        ("audio_cache/", "Granular per-chunk raw WAV blocks (10-30 GB)", not status["audio_cache_ignored"]),
        ("audio_output/", "Intermediate chapter MP3 assembly renders", not status["audio_output_ignored"]),
    ]

    for cat, desc, is_tracked in categories:
        status_badge = (
            "[bold green]💾 TRACKED IN GIT (Safe / Version-Controlled)[/bold green]"
            if is_tracked
            else "[dim yellow]⚡ IGNORED (.gitignore, tracked via cache_manifest.json)[/dim yellow]"
        )
        table.add_row(cat, desc, status_badge)

    console.print(table)
    return 0


def cmd_synthesize(args: argparse.Namespace, registry: SessionRegistry) -> int:
    console = Console()
    ws = registry.get_workspace(args.session)
    concurrency = int(args.concurrency or 4)
    assemble_only = bool(args.assemble_only)

    ch_list: List[int] = []
    if getattr(args, "chapters", None):
        ch_list = _parse_chapter_list(args.chapters) or []
    elif getattr(args, "chapter", None) is not None:
        ch_list = [int(args.chapter)]
    else:
        console.print("[bold red]Error: Either --chapter or --chapters is required for 'synthesize'[/bold red]")
        return 1

    results: List[Dict[str, Any]] = []
    failures: List[Dict[str, Any]] = []

    for ch_num in ch_list:
        if not args.json:
            console.print(f"[bold cyan]🎙️ Pergamon Synthesizing Chapter {ch_num:02d}...[/bold cyan]")
            if assemble_only:
                console.print("[yellow]Mode: assemble-only (re-assembling MP3 master from audio_cache)[/yellow]")

        def progress(done: int, total: int, filename: str) -> None:
            if not args.json:
                pct = int((done / total) * 100) if total > 0 else 100
                console.print(f"  [dim cyan]TTS [[{done}/{total}] {pct}%][/dim cyan] Rendered {filename}")

        try:
            res = synthesize_chapter(
                workspace=ws,
                chapter_num=ch_num,
                concurrency=concurrency,
                assemble_only=assemble_only,
                backend_name=getattr(args, "backend", "auto"),
                model=getattr(args, "model", None),
                stress_mode=getattr(args, "stress_mode", "homographs"),
                stress_style=getattr(args, "stress_style", "acute"),
                progress_callback=progress,
            )
            if getattr(args, "checkpoint", True):
                ws.checkpoint(
                    stage="synthesize",
                    message=f"Render Chapter {ch_num:02d} ({res['total_blocks']} blocks, {res['duration_sec']/60:.1f}m)",
                )
            results.append(res)
            if not args.json:
                console.print(f"\n[bold green]✓ Chapter {ch_num:02d} Synthesized & Assembled Successfully![/bold green]")
                console.print(f"Heading: [bold white]{res['heading']}[/bold white]")
                console.print(f"Blocks: {res['total_blocks']} (newly rendered: {res['newly_rendered']})")
                if res.get("backend_stats"):
                    bs = res["backend_stats"]
                    console.print(
                        f"Backend ({bs['backend']}): google={bs['google_ok']}, "
                        f"fallback={bs['fallback_ok']}, failed={bs['failed']}"
                    )
                console.print(f"Duration: [bold green]{res['duration_sec'] / 60.0:.2f} min[/bold green] ({res['duration_sec']}s), Size: {res['size_mb']} MB")
                console.print(f"Final Book Master: [bold cyan]{res['final_book_path']}[/bold cyan]")
        except Exception as e:
            failures.append({"chapter_num": ch_num, "error": str(e)})
            if not args.json:
                console.print(f"[bold red]✗ Failed Chapter {ch_num:02d}: {e}[/bold red]")

    if args.json:
        payload = results[0] if (len(ch_list) == 1 and results) else {"completed": results, "failed": failures}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if not failures else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pergamon",
        description="Pergamon: Agent-Native Multi-Voice Ebook-to-Audiobook Production Kit.",
    )
    parser.add_argument("--version", action="version", version=f"pergamon {__version__}")
    parser.add_argument(
        "--lang",
        default="en",
        help="Language pack code to load dynamically ('en', 'uk', 'fr', 'pl', 'de', 'ru'). Default: en",
    )
    parser.add_argument(
        "--registry-file",
        help="Optional override path for sessions registry JSON.",
    )

    subparsers = parser.add_subparsers(dest="command")

    # 0. `pergamon inspect`
    sp_inspect = subparsers.add_parser("inspect", help="Inspect ebook feasibility, chapters, word count & projected cost")
    sp_inspect.add_argument("ebook", help="Path to source ebook (.epub, .fb2, .txt, .md, .html)")
    sp_inspect.add_argument("--json", action="store_true", help="Output structured JSON for AI Agents")

    # 1. `pergamon ingest`
    sp_ingest = subparsers.add_parser("ingest", help="Ingest ebook into a Git-backed BookWorkspace session")
    sp_ingest.add_argument("ebook", help="Path to source ebook (.epub, .fb2, .txt, .md, .html)")
    sp_ingest.add_argument("--id", help="Session ID (default: slugified title/filename)")
    sp_ingest.add_argument("--book-id", help="Book identifier slug")
    sp_ingest.add_argument("--lang", help="Override detected language ('en', 'uk', 'fr', 'pl', 'de', 'ru')")
    sp_ingest.add_argument("--dir", help="Custom workspace directory path")
    sp_ingest.add_argument("--audio-dir", help="Custom audio cache/output directory path")
    sp_ingest.add_argument("--inherit", help="Session ID or directory of previous book to inherit cast and lexicon from")
    sp_ingest.add_argument(
        "--gitignore-preset",
        default="default",
        choices=list(GITIGNORE_PRESETS.keys()),
        help="Git tracking preset for audio (default: lean, track-masters: tracks MP3s, track-all: tracks everything)",
    )
    sp_ingest.add_argument("--track-masters", action="store_true", help="Track final_book MP3 masters and auditions in Git")
    sp_ingest.add_argument("--track-all", action="store_true", help="Track ALL audio (cache WAVs, masters) in local Git")
    sp_ingest.add_argument("--json", action="store_true", help="Output structured JSON for AI Agents")

    # 2. `pergamon sessions`
    sp_sessions = subparsers.add_parser("sessions", help="List, initialize, or inherit continuity across parallel book sessions")
    sp_sessions.add_argument("sessions_action", nargs="?", default="list", choices=["list", "init", "inherit"])
    sp_sessions.add_argument("-s", "--session", help="Target session ID or workdir path (for 'inherit')")
    sp_sessions.add_argument("--from", dest="from_session", help="Source session ID or workdir path to inherit from")
    sp_sessions.add_argument("--inherit", help="Source session ID or directory to inherit from")
    sp_sessions.add_argument("--id", help="Short session ID (e.g. 'my-book-en')")
    sp_sessions.add_argument("--book-id", default="book", help="Book identifier slug")
    sp_sessions.add_argument("--title", default="Untitled", help="Book title")
    sp_sessions.add_argument("--author", default="Unknown", help="Book author")
    sp_sessions.add_argument("--lang", default="en", help="Language code ('en', 'uk', 'fr', 'pl', 'de', 'ru')")
    sp_sessions.add_argument("--ebook", help="Source ebook file path")
    sp_sessions.add_argument("--dir", help="Custom workdir path")
    sp_sessions.add_argument("--audio-dir", help="Optional custom audio cache/output directory")
    sp_sessions.add_argument(
        "--gitignore-preset",
        default="default",
        choices=list(GITIGNORE_PRESETS.keys()),
        help="Git tracking preset for audio (default: lean, track-masters: tracks MP3s, track-all: tracks everything)",
    )
    sp_sessions.add_argument("--track-masters", action="store_true", help="Track final_book MP3 masters and auditions in Git")
    sp_sessions.add_argument("--track-all", action="store_true", help="Track ALL audio (cache WAVs, masters) in local Git")
    sp_sessions.add_argument("--json", action="store_true", help="Output structured JSON for AI Agents")

    # 3. `pergamon status`
    sp_status = subparsers.add_parser("status", help="State-machine compass and recommended next command for AI Agents")
    sp_status.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_status.add_argument("--chapter", type=int, help="Optional chapter number to inspect in detail")
    sp_status.add_argument("--json", action="store_true", help="Output structured JSON")

    # 4. `pergamon script`
    sp_script = subparsers.add_parser("script", help="Build, realign, or synchronize annotated_script.json and cast.json")
    sp_script.add_argument("script_action", nargs="?", default="build", choices=["build", "sync-cast", "realign-index"])
    sp_script.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_script.add_argument("--epub", help="Optional EPUB path for source-anchor chapter realignment")
    sp_script.add_argument("--apply", action="store_true", help="Apply realign-index boundary updates and move boundary WAVs")
    sp_script.add_argument("--json", action="store_true", help="Output structured JSON")

    # 5. `pergamon lexicon`
    sp_lex = subparsers.add_parser("lexicon", help="Manage domain/sci-fi pronunciation lexicon and surgical cache invalidation")
    sp_lex.add_argument("lexicon_action", nargs="?", default="list", choices=["list", "scan", "set", "refresh"])
    sp_lex.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_lex.add_argument("--unverified", action="store_true", help="Only list unverified candidate terms")
    sp_lex.add_argument("--min-occurrences", type=int, default=3, help="Minimum occurrences for candidate scan")
    sp_lex.add_argument("--save", action="store_true", help="Save discovered candidates into lexicon.json")
    sp_lex.add_argument("--term", help="Canonical term key to verify/set")
    sp_lex.add_argument("--stressed", help="Stressed phonetic replacement (e.g. 'замОк' or 'тАкр')")
    sp_lex.add_argument("--category", default="user-defined", help="Term category")
    sp_lex.add_argument("--pattern", help="Optional custom regex pattern")
    sp_lex.add_argument("--exact-case", action="store_true", help="Match case-sensitively (for acronyms like ТАКР)")
    sp_lex.add_argument("--notes", help="Pronunciation notes")
    sp_lex.add_argument("--terms", help="Comma-separated terms to refresh in cache")
    sp_lex.add_argument("--chapters", help="Chapter range e.g. '0..10' for cache refresh")
    sp_lex.add_argument("--dry-run", action="store_true", help="Preview affected cache blocks without deleting")
    sp_lex.add_argument("--json", action="store_true", help="Output structured JSON")

    # 6. `pergamon verify`
    sp_verify = subparsers.add_parser("verify", help="Run deterministic quality gates on annotated_script.json")
    sp_verify.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_verify.add_argument("--check-cast", action="store_true", help="Also verify cast coverage and parity")
    sp_verify.add_argument("--epub", help="Optional EPUB path for source coverage & monotonicity checks")
    sp_verify.add_argument("--strict", action="store_true", help="Treat advisory deep-audit findings as failures")
    sp_verify.add_argument("--json", action="store_true", help="Output structured JSON")

    # 7. `pergamon cast`
    sp_cast = subparsers.add_parser("cast", help="Inspect cast, merge personas/callsigns, assign voices, or build audition links")
    sp_cast.add_argument("cast_action", nargs="?", default="summary", choices=["summary", "merge", "audition", "assign"])
    sp_cast.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_cast.add_argument("--source", help="Source entity_id to merge from")
    sp_cast.add_argument("--target", help="Target canonical entity_id to merge into")
    sp_cast.add_argument("--modality", default="normal", choices=[m.value for m in Modality])
    sp_cast.add_argument("--chapters", help="Optional chapter scope 'start:end' (e.g. '25:26')")
    sp_cast.add_argument("--notes", help="Merge rationale or character description")
    sp_cast.add_argument("--entity", help="Entity ID or speaker tag for voice auditioning / assignment")
    sp_cast.add_argument("--voices", default="Algieba,Algenib,Enceladus", help="Comma-separated candidate voices")
    sp_cast.add_argument("--voice", help="Voice ID to assign (for 'cast assign')")
    sp_cast.add_argument("--pitch", type=float, help="Pitch shift in semitones (e.g. -0.5)")
    sp_cast.add_argument("--speed", type=float, help="Playback speed multiplier (e.g. 1.05)")
    sp_cast.add_argument("--warmth", type=float, help="Analog broadcast warmth in dB (e.g. 2.5)")
    sp_cast.add_argument("--presence", type=float, help="Mid-high vocal presence boost in dB")
    sp_cast.add_argument("--instruct", help="Default emotional delivery instruction")
    sp_cast.add_argument("--gender", help="Character gender ('male', 'female')")
    sp_cast.add_argument("--render", action="store_true", help="Synthesize actual audition WAV files via TTS backend")
    sp_cast.add_argument("--backend", default="auto", choices=["auto", "gemini_direct", "openrouter_audio"], help="TTS backend")
    sp_cast.add_argument("--model", help="Optional TTS model override")
    sp_cast.add_argument("--json", action="store_true", help="Output structured JSON")

    # 8. `pergamon locate`
    sp_locate = subparsers.add_parser("locate", help="Map MM:SS playback timestamp to exact cached WAV block and script chunk")
    sp_locate.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_locate.add_argument("--chapter", type=int, required=True, help="Chapter number")
    sp_locate.add_argument("--at", required=True, help="Timestamp in MM:SS or HH:MM:SS format (e.g. '14:22')")
    sp_locate.add_argument("--json", action="store_true", help="Output structured JSON")

    # 9. `pergamon repair`
    sp_repair = subparsers.add_parser("repair", help="Atomic Mode A / Mode B script repair and safe WAV cache management")
    sp_repair.add_argument("repair_action", choices=["speaker", "text", "tombstone", "split-action", "apply-batch"], help="Repair action")
    sp_repair.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_repair.add_argument("--chunk", type=int, help="Canonical chunk index in annotated_script.json (Mode A)")
    sp_repair.add_argument("--speaker", help="New speaker tag")
    sp_repair.add_argument("--text", help="New chunk text")
    sp_repair.add_argument("--instruct", help="New delivery instruction")
    sp_repair.add_argument("--plan", help="Path to JSON array of Mode B batch repair ops (for apply-batch)")
    sp_repair.add_argument("--dry-run", action="store_true", help="Preview batch repair plan without mutating files")
    sp_repair.add_argument("--json", action="store_true", help="Output structured JSON")

    # 10. `pergamon preview`
    sp_preview = subparsers.add_parser("preview", help="Render a short multi-voice scene preview WAV in auditions/")
    sp_preview.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_preview.add_argument("--chapter", type=int, required=True, help="Chapter number")
    sp_preview.add_argument("--blocks", type=int, default=6, help="Number of consecutive blocks to include (default: 6)")
    sp_preview.add_argument("--start-block", type=int, help="Optional starting block index within the chapter")
    sp_preview.add_argument("--backend", default="auto", choices=["auto", "gemini_direct", "openrouter_audio"], help="TTS backend")
    sp_preview.add_argument("--model", help="Optional TTS model override")
    sp_preview.add_argument("--stress-mode", default="homographs", choices=["off", "homographs", "full"], help="Pre-TTS stress preprocessing mode")
    sp_preview.add_argument("--stress-style", default="acute", choices=["acute", "upper"], help="Stress marker notation for full stress mode")
    sp_preview.add_argument("--json", action="store_true", help="Output structured JSON")

    # 11. `pergamon cache-audit`
    sp_cache = subparsers.add_parser("cache-audit", help="Audit audio_cache WAV integrity, inodes, MD5 dups, orphans, CPS duration, and cost")
    sp_cache.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_cache.add_argument("--chapters", help="Chapter range e.g. '0..10' or '0,1,2'")
    sp_cache.add_argument("--check-md5", action="store_true", help="Detect byte-identical duplicate WAVs via MD5")
    sp_cache.add_argument("--purge-orphans", action="store_true", help="Delete unreferenced orphan WAV files in chapter cache dirs")
    sp_cache.add_argument("--strict-cps", action="store_true", help="Flag blocks >=40 chars outside 6.0–26.0 chars/sec")
    sp_cache.add_argument("--json", action="store_true", help="Output structured JSON")

    # 12. `pergamon import-alexandria`
    sp_import = subparsers.add_parser(
        "import-alexandria",
        help="Import legacy Alexandria audiobook project into standalone BookWorkspace",
    )
    sp_import.add_argument("--src", required=True, help="Source legacy audiobook directory")
    sp_import.add_argument("--dir", required=True, help="Target standalone workspace directory")
    sp_import.add_argument("--id", default=None, help="Session ID (default: derived from source directory name)")
    sp_import.add_argument("--book-id", default=None, help="Book identifier slug")
    sp_import.add_argument("--title", default=None, help="Book title")
    sp_import.add_argument("--author", default="Unknown Author", help="Book author")
    sp_import.add_argument("--lang", default="en", help="Language code ('en', 'uk', 'fr', 'pl', 'de', 'ru')")
    sp_import.add_argument("--no-audio", action="store_true", help="Skip copying heavy audio_cache WAV files")
    sp_import.add_argument("--json", action="store_true", help="Output structured JSON")

    # 13. `pergamon gitignore`
    sp_gitignore = subparsers.add_parser("gitignore", help="Inspect or configure Git tracking for audio categories")
    sp_gitignore.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_gitignore.add_argument("--show", action="store_true", help="Display current tracking status")
    sp_gitignore.add_argument("--preset", choices=list(GITIGNORE_PRESETS.keys()), help="Apply predefined tracking preset")
    sp_gitignore.add_argument("--track", help="Comma-separated categories to track in Git (e.g. 'final_book,auditions')")
    sp_gitignore.add_argument("--ignore", help="Comma-separated categories to ignore from Git (e.g. 'audio_cache')")
    sp_gitignore.add_argument("--json", action="store_true", help="Output structured JSON")

    # 14. `pergamon synthesize`
    sp_synthesize = subparsers.add_parser("synthesize", help="Synthesize and assemble chapter audio into studio MP3 master")
    sp_synthesize.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_synthesize.add_argument("--chapter", type=int, help="Single chapter number to synthesize (e.g. 11)")
    sp_synthesize.add_argument("--chapters", help="Batch chapter range e.g. '11..15' or '11,12'")
    sp_synthesize.add_argument("--concurrency", type=int, default=4, help="Concurrent TTS workers (default: 4)")
    sp_synthesize.add_argument("--assemble-only", action="store_true", help="Only assemble MP3 from existing cache without generating audio")
    sp_synthesize.add_argument("--backend", default="auto", choices=["auto", "gemini_direct", "openrouter_audio"], help="TTS backend (default: auto)")
    sp_synthesize.add_argument("--model", help="Optional TTS model override")
    sp_synthesize.add_argument("--stress-mode", default="homographs", choices=["off", "homographs", "full"], help="Pre-TTS stress preprocessing mode (default: homographs)")
    sp_synthesize.add_argument("--stress-style", default="acute", choices=["acute", "upper"], help="Stress marker notation for full stress mode (default: acute)")
    sp_synthesize.add_argument("--no-checkpoint", dest="checkpoint", action="store_false", help="Do not create git checkpoint commit")
    sp_synthesize.add_argument("--json", action="store_true", help="Output structured JSON")

    # 15. `pergamon voices`
    sp_voices = subparsers.add_parser("voices", help="Browse and filter the Gemini Extended Voice Library")
    sp_voices.add_argument("voices_action", nargs="?", default="list", choices=["list"])
    sp_voices.add_argument("--lang", dest="lang", help="Comma-separated language codes (e.g. 'ru-RU,en-US')")
    sp_voices.add_argument("--gender", help="Filter by gender ('male', 'female')")
    sp_voices.add_argument("--pitch", help="Filter by pitch")
    sp_voices.add_argument("--context", help="Comma-separated contexts filter")
    sp_voices.add_argument("--type", help="Comma-separated voice types ('prebuilt,prompted,replicated')")
    sp_voices.add_argument("--search", help="Keyword search query")
    sp_voices.add_argument("--page-size", type=int, help="Maximum voices per page")
    sp_voices.add_argument("--json", action="store_true", help="Output structured JSON")

    # 16. `pergamon finalize`
    sp_finalize = subparsers.add_parser("finalize", help="Validate UTF-8 ID3 tags, package final_book/, and full-album sync to secondary drive")
    sp_finalize.add_argument("-s", "--session", required=True, help="Session ID or workdir path")
    sp_finalize.add_argument("--secondary-dir", help="Optional secondary/SMB root directory for date-suffixed full-album copy")
    sp_finalize.add_argument("--date-suffix", help="Optional suffix (YYYY-MM-DD or 'none' to omit date suffix)")
    sp_finalize.add_argument("--chapters", help="Optional subset of chapters to validate/copy to primary (secondary always syncs full album)")
    sp_finalize.add_argument("--embed-cover", action="store_true", help="Embed cover.png as ID3v2 APIC front-cover artwork inside each finalized MP3")
    sp_finalize.add_argument("--dry-run", action="store_true", help="Validate and simulate sync without writing files")
    sp_finalize.add_argument("--json", action="store_true", help="Output structured JSON")

    args = parser.parse_args(argv)
    registry = SessionRegistry(
        registry_file=Path(args.registry_file) if args.registry_file else None
    )

    if args.command == "inspect":
        return cmd_inspect(args)
    if args.command == "ingest":
        return cmd_ingest(args, registry)
    if args.command == "sessions":
        return cmd_sessions(args, registry)
    if args.command == "status":
        return cmd_status(args, registry)
    if args.command == "script":
        return cmd_script(args, registry)
    if args.command == "lexicon":
        return cmd_lexicon(args, registry)
    if args.command == "verify":
        return cmd_verify(args, registry)
    if args.command == "cast":
        return cmd_cast(args, registry)
    if args.command == "locate":
        return cmd_locate(args, registry)
    if args.command == "repair":
        return cmd_repair(args, registry)
    if args.command == "preview":
        return cmd_preview(args, registry)
    if args.command == "cache-audit":
        return cmd_cache_audit(args, registry)
    if args.command == "import-alexandria":
        return cmd_import_alexandria(args, registry)
    if args.command == "gitignore":
        return cmd_gitignore(args, registry)
    if args.command == "synthesize":
        return cmd_synthesize(args, registry)
    if args.command == "voices":
        return cmd_voices(args)
    if args.command == "finalize":
        return cmd_finalize(args, registry)

    pack = load_language_pack(args.lang)
    print(
        f"Pergamon v{__version__} | Loaded language pack: "
        f"{pack.metadata.name} ({pack.metadata.native_name}, {pack.metadata.iso639_1})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
