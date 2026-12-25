"""Stage 4: Character Entity Resolution, Persona/Callsign Merging, and Agent-Driven Voice Casting.

Solves the three core multi-voice audiobook casting problems:
1. Identity Resolution & Merging:
   - A character introduced as "Stranger" ("Незнакомец") in Ch 2 who is later revealed as "Bob".
   - Formal/informal/rank variants ("John", "Captain Smith", "Commander Smith", "Coach").
2. Contextual Modality & Acoustic Effects (Same Voice Actor, Different DSP):
   - "Bob Johnson" in person vs. his radio callsign "Eagle" ("Орел" / "Альфа-Лидер") in cockpit dogfights.
   - Both resolve to the exact same canonical `CharacterEntity` (preserving the voice actor, pitch, and speed),
     while the "Eagle" `PersonaAlias` layers a `Modality.RADIO` DSP filter chain on top.
3. Chapter-Scoped Disambiguation:
   - Generic rank/role tags like "МАЙОР" or "СТРАННИК" that refer to one character in Chapter 1
     (Earth Garrison Major) and a completely different character in Chapter 25 (Major Rayker).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Tuple


class Modality(str, Enum):
    """Acoustic delivery modality applied on top of a character's base voice."""

    NORMAL = "normal"
    RADIO = "radio"            # Bandpass 350Hz-3200Hz + comms compression/drive
    INTERCOM = "intercom"      # Ship PA / helmet speaker
    TELEPATHY = "telepathy"    # Internal monologue / subtle stereo reverb
    WHISPER = "whisper"        # Soft close-mic gain lift
    MEGAPHONE = "megaphone"    # Public address / stadium horn


class RoleTier(str, Enum):
    """Importance tier determined by dialogue line count across the book."""

    NARRATOR = "narrator"
    PROTAGONIST = "protagonist"
    MAJOR = "major"
    SUPPORTING = "supporting"
    MINOR = "minor"


@dataclass
class VoiceProfile:
    """Base voice actor assignment and acoustic tuning for a canonical character."""

    backend: str = "openrouter_audio"
    voice_id: str = ""
    pitch_semitones: float = 0.0
    speed: float = 1.0
    warmth_db: float = 0.0
    presence_db: float = 0.0
    default_instruct: str = ""


@dataclass
class DSPOverride:
    """Acoustic effect parameters layered on top of a character's base VoiceProfile."""

    modality: Modality = Modality.NORMAL
    highpass_hz: Optional[int] = None
    lowpass_hz: Optional[int] = None
    gain_db: float = 0.0
    reverb_wet: float = 0.0
    crisp_helmet: bool = False

    @classmethod
    def for_modality(cls, modality: Modality, crisp_helmet: bool = False) -> "DSPOverride":
        if modality == Modality.RADIO:
            return cls(
                modality=Modality.RADIO,
                highpass_hz=480 if crisp_helmet else 350,
                lowpass_hz=2500 if crisp_helmet else 3200,
                gain_db=2.0,
                crisp_helmet=crisp_helmet,
            )
        if modality == Modality.INTERCOM:
            return cls(modality=Modality.INTERCOM, highpass_hz=300, lowpass_hz=3600, gain_db=1.5)
        if modality == Modality.TELEPATHY:
            return cls(modality=Modality.TELEPATHY, reverb_wet=0.25)
        if modality == Modality.WHISPER:
            return cls(modality=Modality.WHISPER, gain_db=3.5)
        if modality == Modality.MEGAPHONE:
            return cls(modality=Modality.MEGAPHONE, highpass_hz=550, lowpass_hz=2800, gain_db=3.0)
        return cls(modality=modality)



@dataclass
class PersonaAlias:
    """Maps a surface speaker tag in the script (e.g. 'EAGLE', 'STRANGER') to a canonical CharacterEntity.

    Supports optional chapter ranges (`chapter_start`, `chapter_end`) so ambiguous tags like
    'МАЙОР' or 'СТРАННИК' can resolve to different canonical characters in different parts of the book.
    """

    surface_tag: str
    entity_id: str
    modality: Modality = Modality.NORMAL
    chapter_start: Optional[int] = None
    chapter_end: Optional[int] = None
    instruct_override: Optional[str] = None
    notes: str = ""

    def matches_chapter(self, chapter_num: Optional[int]) -> bool:
        if chapter_num is None:
            return self.chapter_start is None and self.chapter_end is None
        if self.chapter_start is not None and chapter_num < self.chapter_start:
            return False
        if self.chapter_end is not None and chapter_num > self.chapter_end:
            return False
        return True


@dataclass
class CharacterEntity:
    """A single canonical character / person in the book, regardless of how many names or callsigns they use."""

    entity_id: str
    canonical_name: str
    gender: str = "unknown"  # 'male', 'female', 'non_human', 'unknown'
    role_tier: RoleTier = RoleTier.MINOR
    description: str = ""
    voice: VoiceProfile = field(default_factory=VoiceProfile)
    line_count: int = 0
    chapters_present: List[int] = field(default_factory=list)
    sample_quotes: List[str] = field(default_factory=list)


@dataclass
class ResolvedVoiceCall:
    """Final resolved voice + DSP instructions for synthesizing a specific script chunk."""

    entity_id: str
    canonical_name: str
    surface_tag: str
    voice: VoiceProfile
    dsp: DSPOverride
    effective_instruct: str


@dataclass
class AuditionSampleLink:
    """Represents a clickable audio audition file for an AI Agent to present in chat."""

    entity_id: str
    canonical_name: str
    option_index: int
    voice_id: str
    pitch_semitones: float
    speed: float
    warmth_db: float
    modality: Modality
    sample_text: str
    wav_path: Path

    def to_markdown_link(self) -> str:
        mod_badge = f", 📻 {self.modality.value}" if self.modality != Modality.NORMAL else ""
        warmth_badge = f", +{self.warmth_db:.1f}dB warmth" if self.warmth_db else ""
        label = (
            f"🔊 Option {self.option_index}: {self.voice_id} "
            f"({self.pitch_semitones:+.1f}st, {self.speed:.2f}x{warmth_badge}{mod_badge})"
        )
        return f"[{label}](file://{self.wav_path.resolve()})"


def _slugify_id(name: str) -> str:
    clean = re.sub(r"[^\w\s-]", "", name.strip().lower())
    return re.sub(r"[\s-]+", "_", clean) or "unknown"


def _tier_from_lines(speaker: str, line_count: int) -> RoleTier:
    if speaker.upper() == "NARRATOR":
        return RoleTier.NARRATOR
    if line_count >= 500:
        return RoleTier.PROTAGONIST
    if line_count >= 100:
        return RoleTier.MAJOR
    if line_count >= 20:
        return RoleTier.SUPPORTING
    return RoleTier.MINOR


class CastRegistry:
    """Manages canonical characters, persona merges, radio/modality aliases, and voice overlap checks."""

    def __init__(self) -> None:
        self.entities: Dict[str, CharacterEntity] = {}
        self.aliases: List[PersonaAlias] = []

    def add_entity(self, entity: CharacterEntity, create_default_alias: bool = True) -> None:
        """Register a canonical character entity and an optional default self-alias."""
        self.entities[entity.entity_id] = entity
        if create_default_alias:
            self.add_alias(
                PersonaAlias(
                    surface_tag=entity.canonical_name.upper(),
                    entity_id=entity.entity_id,
                    modality=Modality.NORMAL,
                )
            )

    def add_alias(self, alias: PersonaAlias) -> None:
        """Bind a surface tag (e.g. 'EAGLE', 'STRANGER') to an existing CharacterEntity."""
        if alias.entity_id not in self.entities:
            raise KeyError(f"Cannot bind alias '{alias.surface_tag}' to unknown entity '{alias.entity_id}'")
        normalized_tag = alias.surface_tag.strip().upper()
        alias.surface_tag = normalized_tag
        self.aliases = [
            a for a in self.aliases
            if not (
                a.surface_tag == normalized_tag
                and a.chapter_start == alias.chapter_start
                and a.chapter_end == alias.chapter_end
            )
        ]
        self.aliases.append(alias)

    def merge_entities(
        self,
        source_entity_id: str,
        target_entity_id: str,
        modality: Modality = Modality.NORMAL,
        chapter_range: Optional[Tuple[int, int]] = None,
        notes: str = "",
    ) -> None:
        """Merge `source_entity_id` (e.g. 'stranger' or 'eagle') into `target_entity_id` (e.g. 'bob_johnson')."""
        if source_entity_id not in self.entities:
            raise KeyError(f"Unknown source entity: {source_entity_id}")
        if target_entity_id not in self.entities:
            raise KeyError(f"Unknown target entity: {target_entity_id}")

        source = self.entities[source_entity_id]
        target = self.entities[target_entity_id]

        if chapter_range is None:
            target.line_count += source.line_count
            target.chapters_present = sorted(set(target.chapters_present) | set(source.chapters_present))
            for q in source.sample_quotes:
                if q not in target.sample_quotes and len(target.sample_quotes) < 5:
                    target.sample_quotes.append(q)

            for alias in self.aliases:
                if alias.entity_id == source_entity_id:
                    alias.entity_id = target_entity_id
                    if modality != Modality.NORMAL:
                        alias.modality = modality
                    if notes:
                        alias.notes = notes
            del self.entities[source_entity_id]
        else:
            ch_start, ch_end = chapter_range
            self.add_alias(
                PersonaAlias(
                    surface_tag=source.canonical_name.upper(),
                    entity_id=target_entity_id,
                    modality=modality,
                    chapter_start=ch_start,
                    chapter_end=ch_end,
                    notes=notes,
                )
            )

    def resolve(
        self, surface_tag: str, chapter_num: Optional[int] = None, chunk_instruct: str = ""
    ) -> ResolvedVoiceCall:
        """Resolve a script speaker tag + chapter number to the canonical character's voice + DSP effects."""
        tag = surface_tag.strip().upper()

        scoped_matches: List[PersonaAlias] = []
        global_matches: List[PersonaAlias] = []

        for alias in self.aliases:
            if alias.surface_tag == tag and alias.matches_chapter(chapter_num):
                if alias.chapter_start is not None or alias.chapter_end is not None:
                    scoped_matches.append(alias)
                else:
                    global_matches.append(alias)

        chosen_alias = scoped_matches[0] if scoped_matches else (global_matches[0] if global_matches else None)
        if chosen_alias is None:
            raise KeyError(f"Unresolved speaker tag '{surface_tag}' (chapter={chapter_num})")

        entity = self.entities[chosen_alias.entity_id]
        dsp = DSPOverride.for_modality(chosen_alias.modality)
        parts = [p for p in (entity.voice.default_instruct, chosen_alias.instruct_override, chunk_instruct) if p]
        return ResolvedVoiceCall(
            entity_id=entity.entity_id,
            canonical_name=entity.canonical_name,
            surface_tag=tag,
            voice=entity.voice,
            dsp=dsp,
            effective_instruct=" ".join(parts),
        )

    def find_voice_overlaps(self, protected_tiers: Optional[Set[RoleTier]] = None) -> List[Tuple[str, List[str]]]:
        """Detect multiple canonical entities sharing the same base voice_id."""
        if protected_tiers is None:
            protected_tiers = {RoleTier.NARRATOR}

        by_voice: Dict[str, List[CharacterEntity]] = {}
        for entity in self.entities.values():
            vid = entity.voice.voice_id.strip()
            if vid:
                by_voice.setdefault(vid, []).append(entity)

        overlaps: List[Tuple[str, List[str]]] = []
        for vid, group in by_voice.items():
            if len(group) > 1 and any(e.role_tier in protected_tiers for e in group):
                overlaps.append((vid, [e.canonical_name for e in group]))
        return overlaps

    def assign_voice(
        self,
        entity_id: str,
        voice_id: str,
        pitch_semitones: Optional[float] = None,
        speed: Optional[float] = None,
        warmth_db: Optional[float] = None,
        presence_db: Optional[float] = None,
        instruct: Optional[str] = None,
        gender: Optional[str] = None,
        description: Optional[str] = None,
    ) -> CharacterEntity:
        """Assign or update the voice actor and acoustic parameters for a canonical character entity."""
        target_id = entity_id
        if target_id not in self.entities:
            resolved = self.resolve(entity_id)
            target_id = resolved.entity_id
        entity = self.entities[target_id]
        entity.voice.voice_id = voice_id.strip()
        if pitch_semitones is not None:
            entity.voice.pitch_semitones = float(pitch_semitones)
        if speed is not None:
            entity.voice.speed = float(speed)
        if warmth_db is not None:
            entity.voice.warmth_db = float(warmth_db)
        if presence_db is not None:
            entity.voice.presence_db = float(presence_db)
        if instruct is not None:
            entity.voice.default_instruct = instruct.strip()
        if gender is not None:
            entity.gender = gender.strip()
        if description is not None:
            entity.description = description.strip()
        return entity

    def build_audition_plan(
        self,
        entity_id: str,
        candidate_voices: List[Dict[str, Any]],
        auditions_dir: Path,
        render: bool = False,
        tts_backend: Optional[Any] = None,
        language_pack: Optional[Any] = None,
        lexicon_path: Optional[Path] = None,
    ) -> List[AuditionSampleLink]:
        """Prepare deterministic audition file paths, optionally render WAVs, and return clickable links."""
        if entity_id not in self.entities:
            raise KeyError(f"Unknown entity_id: {entity_id}")
        entity = self.entities[entity_id]
        fallback_sample = (
            language_pack.default_audition_sample(entity.canonical_name)
            if language_pack is not None
            else f"Voice audition sample for {entity.canonical_name}."
        )
        sample_text = entity.sample_quotes[0] if entity.sample_quotes else fallback_sample
        norm_text = (
            language_pack.normalize_prosody_punctuation(sample_text, lexicon_path=lexicon_path)
            if language_pack is not None
            else sample_text
        )
        auditions_dir = Path(auditions_dir).resolve()
        auditions_dir.mkdir(parents=True, exist_ok=True)

        links: List[AuditionSampleLink] = []
        for idx, cand in enumerate(candidate_voices, start=1):
            vid = cand["voice_id"]
            pitch = float(cand.get("pitch_semitones", entity.voice.pitch_semitones))
            speed = float(cand.get("speed", entity.voice.speed))
            warmth = float(cand.get("warmth_db", entity.voice.warmth_db))
            presence = float(cand.get("presence_db", entity.voice.presence_db))
            modality = Modality(cand.get("modality", Modality.NORMAL.value))
            filename = f"{entity_id}_{idx:02d}_{vid}_{modality.value}.wav"
            wav_path = auditions_dir / filename
            if render and tts_backend is not None:
                vprof = VoiceProfile(
                    backend=entity.voice.backend,
                    voice_id=vid,
                    pitch_semitones=pitch,
                    speed=speed,
                    warmth_db=warmth,
                    presence_db=presence,
                    default_instruct=entity.voice.default_instruct,
                )
                dsp = DSPOverride.for_modality(modality)
                tts_backend.render_block(text=norm_text, voice=vprof, dsp=dsp, out_path=wav_path)
            links.append(
                AuditionSampleLink(
                    entity_id=entity_id,
                    canonical_name=entity.canonical_name,
                    option_index=idx,
                    voice_id=vid,
                    pitch_semitones=pitch,
                    speed=speed,
                    warmth_db=warmth,
                    modality=modality,
                    sample_text=sample_text,
                    wav_path=wav_path,
                )
            )
        return links

    @classmethod
    def from_legacy_voice_config(
        cls,
        legacy_config: Dict[str, Dict[str, Any]],
        script: Optional[List[Dict[str, Any]]] = None,
        chapter_index: Optional[List[Dict[str, Any]]] = None,
        known_alias_groups: Optional[Dict[str, List[str]]] = None,
    ) -> "CastRegistry":
        """Convert a legacy `voice_config.json` into a structured `CastRegistry`.

        Automatically calculates line counts, chapter presence, and sample quotes from `script`,
        and merges any caller-provided `known_alias_groups`.
        """
        registry = cls()

        speaker_lines: Dict[str, int] = {}
        speaker_quotes: Dict[str, List[str]] = {}
        speaker_chapters: Dict[str, Set[int]] = {}

        if script:
            ch_bounds: List[Tuple[int, int, int]] = []
            if chapter_index:
                for ch in chapter_index:
                    c_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
                    ch_bounds.append((c_num, int(ch["start_idx"]), int(ch["end_idx"])))

            for idx, item in enumerate(script):
                txt = (item.get("text") or "").strip()
                if not txt:
                    continue
                spk = (item.get("speaker") or "NARRATOR").strip().upper()
                speaker_lines[spk] = speaker_lines.get(spk, 0) + 1
                quotes = speaker_quotes.setdefault(spk, [])
                if len(quotes) < 3 and 30 <= len(txt) <= 220:
                    quotes.append(txt)
                for ch_num, s_i, e_i in ch_bounds:
                    if s_i <= idx <= e_i:
                        speaker_chapters.setdefault(spk, set()).add(ch_num)
                        break

        default_groups = known_alias_groups or {}
        alias_to_primary: Dict[str, str] = {}
        for primary, aliases in default_groups.items():
            for al in aliases:
                alias_to_primary[al.upper()] = primary.upper()

        # First pass: create primary entities
        for raw_tag, cfg in legacy_config.items():
            if not isinstance(cfg, dict):
                continue
            tag = raw_tag.strip().upper()
            if tag in alias_to_primary:
                continue
            eid = _slugify_id(tag)
            if eid in registry.entities:
                # Do not let duplicate/alias keys (e.g. title-cased "Дик") overwrite primary entity ("ДИК")
                continue
            lines = speaker_lines.get(tag, 0)
            modality = Modality.RADIO if cfg.get("radio") else Modality.NORMAL
            entity = CharacterEntity(
                entity_id=eid,
                canonical_name=raw_tag.strip(),
                gender=cfg.get("gender", "unknown"),
                role_tier=_tier_from_lines(tag, lines),
                description=cfg.get("description", ""),
                voice=VoiceProfile(
                    backend="openrouter_audio",
                    voice_id=cfg.get("voice", ""),
                    pitch_semitones=float(cfg.get("pitch_semitones", 0.0)),
                    speed=float(cfg.get("speed", 1.0)),
                    warmth_db=float(cfg.get("warmth_db", 0.0)),
                    presence_db=float(cfg.get("presence_db", 0.0)),
                    default_instruct=cfg.get("instruct", ""),
                ),
                line_count=lines,
                chapters_present=sorted(speaker_chapters.get(tag, set())),
                sample_quotes=speaker_quotes.get(tag, []),
            )
            registry.add_entity(entity, create_default_alias=False)
            registry.add_alias(
                PersonaAlias(
                    surface_tag=tag,
                    entity_id=eid,
                    modality=modality,
                )
            )

        # Second pass: attach aliases to their primary entities
        for raw_tag, cfg in legacy_config.items():
            tag = raw_tag.strip().upper()
            if tag not in alias_to_primary:
                continue
            primary_tag = alias_to_primary[tag]
            primary_eid = _slugify_id(primary_tag)
            if primary_eid not in registry.entities:
                continue
            modality = Modality.RADIO if cfg.get("radio") else Modality.NORMAL
            registry.add_alias(
                PersonaAlias(
                    surface_tag=tag,
                    entity_id=primary_eid,
                    modality=modality,
                    notes=f"Merged alias of {primary_tag}",
                )
            )
            target = registry.entities[primary_eid]
            target.line_count += speaker_lines.get(tag, 0)
            target.chapters_present = sorted(set(target.chapters_present) | speaker_chapters.get(tag, set()))
            target.role_tier = _tier_from_lines(primary_tag, target.line_count)

        return registry

    def to_dict(self) -> dict:
        return {
            "entities": {
                eid: {
                    "canonical_name": e.canonical_name,
                    "gender": e.gender,
                    "role_tier": e.role_tier.value,
                    "description": e.description,
                    "line_count": e.line_count,
                    "chapters_present": e.chapters_present,
                    "sample_quotes": e.sample_quotes,
                    "voice": {
                        "backend": e.voice.backend,
                        "voice_id": e.voice.voice_id,
                        "pitch_semitones": e.voice.pitch_semitones,
                        "speed": e.voice.speed,
                        "warmth_db": e.voice.warmth_db,
                        "presence_db": e.voice.presence_db,
                        "default_instruct": e.voice.default_instruct,
                    },
                }
                for eid, e in self.entities.items()
            },
            "aliases": [
                {
                    "surface_tag": a.surface_tag,
                    "entity_id": a.entity_id,
                    "modality": a.modality.value,
                    "chapter_start": a.chapter_start,
                    "chapter_end": a.chapter_end,
                    "instruct_override": a.instruct_override,
                    "notes": a.notes,
                }
                for a in self.aliases
            ],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CastRegistry":
        registry = cls()
        for eid, edata in data.get("entities", {}).items():
            vdata = edata.get("voice", {})
            entity = CharacterEntity(
                entity_id=eid,
                canonical_name=edata["canonical_name"],
                gender=edata.get("gender", "unknown"),
                role_tier=RoleTier(edata.get("role_tier", RoleTier.MINOR.value)),
                description=edata.get("description", ""),
                line_count=int(edata.get("line_count", 0)),
                chapters_present=list(edata.get("chapters_present", [])),
                sample_quotes=list(edata.get("sample_quotes", [])),
                voice=VoiceProfile(
                    backend=vdata.get("backend", "openrouter_audio"),
                    voice_id=vdata.get("voice_id", ""),
                    pitch_semitones=float(vdata.get("pitch_semitones", 0.0)),
                    speed=float(vdata.get("speed", 1.0)),
                    warmth_db=float(vdata.get("warmth_db", 0.0)),
                    presence_db=float(vdata.get("presence_db", 0.0)),
                    default_instruct=vdata.get("default_instruct", ""),
                ),
            )
            registry.add_entity(entity, create_default_alias=False)

        for adata in data.get("aliases", []):
            registry.add_alias(
                PersonaAlias(
                    surface_tag=adata["surface_tag"],
                    entity_id=adata["entity_id"],
                    modality=Modality(adata.get("modality", Modality.NORMAL.value)),
                    chapter_start=adata.get("chapter_start"),
                    chapter_end=adata.get("chapter_end"),
                    instruct_override=adata.get("instruct_override"),
                    notes=adata.get("notes", ""),
                )
            )
        return registry

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

