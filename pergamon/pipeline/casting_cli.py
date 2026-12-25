"""CLI & TUI interactive table and commands for Pergamon Stage 4 (Casting & Entity Resolution)."""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from pergamon.pipeline.casting import CastRegistry, Modality


def render_cast_table(registry: CastRegistry, console: Console | None = None) -> None:
    """Render a Rich studio casting table showing canonical characters, merged aliases, and DSP modalities."""
    if console is None:
        console = Console()

    table = Table(
        title="🎭 Pergamon Casting Studio — Canonical Entities & Merged Personas",
        show_lines=True,
        header_style="bold cyan",
    )
    table.add_column("Entity ID", style="dim")
    table.add_column("Canonical Character", style="bold white")
    table.add_column("Tier / Lines", justify="right")
    table.add_column("Base Voice Actor", style="green")
    table.add_column("Merged Personas / Callsigns / Modality & Scope", style="yellow")

    for eid, entity in sorted(
        registry.entities.items(),
        key=lambda item: (-item[1].line_count, item[0]),
    ):
        entity_aliases = [a for a in registry.aliases if a.entity_id == eid]
        alias_badges = []
        for a in entity_aliases:
            badge = a.surface_tag
            extras = []
            if a.modality != Modality.NORMAL:
                extras.append(f"📻 {a.modality.value}")
            if a.chapter_start is not None or a.chapter_end is not None:
                ch_s = a.chapter_start if a.chapter_start is not None else 0
                ch_e = a.chapter_end if a.chapter_end is not None else "end"
                extras.append(f"ch {ch_s}..{ch_e}")
            if extras:
                badge += f" ({', '.join(extras)})"
            alias_badges.append(badge)

        voice_str = entity.voice.voice_id or "[red]UNASSIGNED[/red]"
        if entity.voice.pitch_semitones:
            voice_str += f" ({entity.voice.pitch_semitones:+.1f}st)"
        if entity.voice.warmth_db:
            voice_str += f" (+{entity.voice.warmth_db:.1f}dB warmth)"

        table.add_row(
            eid,
            f"{entity.canonical_name} [{entity.gender}]",
            f"{entity.role_tier.value}\n({entity.line_count} lines)",
            voice_str,
            "\n".join(alias_badges),
        )

    console.print(table)

    overlaps = registry.find_voice_overlaps()
    if overlaps:
        msg = "\n".join(
            f"• Voice [bold red]{vid}[/bold red] is shared by distinct characters: {', '.join(names)}"
            for vid, names in overlaps
        )
        console.print(Panel(msg, title="⚠️ Voice Actor Overlap Warning", border_style="red"))
    else:
        console.print("[bold green]✓ Zero unintended voice actor overlaps across protected tiers.[/bold green]")
