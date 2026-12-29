"""Base protocol and abstract interface for dynamically loaded Pergamon Language Packs."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Sequence


@dataclass
class LanguageMetadata:
    """ISO codes and script conventions for a language pack."""

    iso639_1: str
    iso639_3: str
    name: str
    native_name: str
    script: str
    max_chunk_chars: int = 350


@dataclass
class DialogueSplitSegment:
    """A single segment resulting from splitting embedded author stage directions out of dialogue."""

    speaker: str
    text: str
    is_narrator_interjection: bool = False


class LanguagePack(ABC):
    """Abstract base class for pluggable language packs (e.g., 'ru', 'en')."""

    metadata: LanguageMetadata
    chapter_keywords: List[str] = field(default_factory=list)
    non_numbered_chapter_prefixes: List[str] = field(default_factory=list)
    scene_break_prefixes: List[str] = field(default_factory=lambda: ["***", "* * *", "---"])
    narrator_aliases: set[str] = field(default_factory=lambda: {"NARRATOR"})
    abbreviations: Dict[str, str] = field(default_factory=dict)
    special_symbols: Dict[str, str] = field(default_factory=dict)
    dual_conjunctions: Sequence[str] = (" AND ",)
    unknown_speaker_tags: set[str] = field(default_factory=lambda: {"UNKNOWN", "UNKNOWN SPEAKER"})

    @abstractmethod
    def format_spoken_chapter_heading(self, chapter_number: int, title: str = "") -> str:
        """Convert a numeric chapter header into its natural spoken form."""

    @abstractmethod
    def normalize_prosody_punctuation(
        self,
        text: str,
        lexicon_path: Optional[Path] = None,
        stress_mode: str = "homographs",
        stress_style: str = "acute",
    ) -> str:
        """Apply language-specific punctuation, ё-fication, phonetic, and stress adjustments for natural TTS cadence."""

    @abstractmethod
    def is_dialogue_paragraph(self, paragraph: str) -> bool:
        """Return True if the paragraph begins with or contains direct speech markers."""

    def is_non_numbered_chapter_title(self, title: str) -> bool:
        """Return True if the chapter title represents unnumbered front/back matter (Intro, Epilogue, Glossary)."""
        clean = title.strip().lower().rstrip(".")
        if not clean:
            return False
        return any(clean == kw or clean.startswith(kw + " ") for kw in self.non_numbered_chapter_prefixes)

    def is_scene_break(self, text: str) -> bool:
        """Return True if the text chunk starts with a scene break or document header marker."""
        t = text.strip()
        if not t:
            return False
        return any(t.startswith(prefix) for prefix in self.scene_break_prefixes)

    def slugify_title(self, title: str, chapter_number: int = 0) -> str:
        """Convert a chapter title into a clean ASCII filename slug."""
        clean = re.sub(r"[^\w\s-]", "", title.strip().lower())
        slug = re.sub(r"[\s-]+", "_", clean).strip("_")
        return slug if slug and slug.isascii() else f"chapter_{chapter_number:02d}"

    def normalize_speaker_tag(
        self, speaker_name: str, character_aliases: Optional[Dict[str, str]] = None
    ) -> str:
        """Normalize a raw speaker name to uppercase, resolving narrator and character aliases."""
        if not speaker_name:
            return "NARRATOR"
        upper = speaker_name.strip().upper()
        if upper in self.narrator_aliases:
            return "NARRATOR"
        if character_aliases and upper in character_aliases:
            return character_aliases[upper]
        return upper

    def is_third_person_narration(
        self, text: str, known_names: Optional[Sequence[str]] = None
    ) -> bool:
        """Detect if a text line is third-person narration erroneously attributed to a character."""
        return False

    def split_embedded_author_action(
        self, text: str, speaker: str, narrator_tag: str = "NARRATOR"
    ) -> List[DialogueSplitSegment]:
        """Split embedded author stage directions into `[CHAR] -> [NARRATOR] -> [CHAR]` segments."""
        return [DialogueSplitSegment(speaker=speaker, text=text, is_narrator_interjection=False)]

    def split_embedded_dialogue_entries(
        self,
        entries: Sequence[Dict[str, Any]],
        character_aliases: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        """Post-process script entries to split embedded author attributions/actions out of dialogue."""
        return [dict(e) for e in entries]

    def has_third_person_self_mention(self, text: str, speaker_name: str) -> bool:
        """Detect if a character chunk appears to be 3rd-person narrator prose mentioning the speaker."""
        return False

    def has_broken_narration_punctuation(self, text: str) -> bool:
        """Detect malformed dialogue/narration dash or quote punctuation artifacts."""
        t = text.strip()
        if not t:
            return False
        return bool(re.search(r"([—–]{2,}|,\s*,)", t))

    def extract_quoted_dialogue_candidates(self, text: str) -> List[str]:
        """Extract quoted spans inside narrator prose that may represent trapped direct speech."""
        candidates: List[str] = []
        for pat in (r"«([^»]{10,})»", r"“([^”]{10,})”", r'"([^"]{10,})"'):
            for match in re.finditer(pat, text):
                span = match.group(1).strip()
                if len(span.split()) >= 2 or span.endswith(("?", "!")):
                    candidates.append(span)
        return candidates

    def find_mixed_script_tokens(self, text: str) -> List[str]:
        """Return tokens that unexpectedly mix incompatible writing scripts (e.g. Cyrillic + Latin)."""
        return []

    def strip_honorifics_for_entity_match(self, name: str) -> str:
        """Strip language-specific ranks/titles before fuzzy entity parity comparison."""
        return name.strip().lower()

    def default_audition_sample(self, character_name: str) -> str:
        """Return a language-appropriate fallback audition line when a character has no sample quotes."""
        return f"Voice audition sample for {character_name}."

    def apply_lexicon(
        self,
        text: str,
        lexicon_path: Optional[Path] = None,
        skip_keys: Sequence[str] = (),
    ) -> str:
        """Apply user-verified pronunciation/stress substitutions from `lexicon.json`."""
        if not text or not lexicon_path or not lexicon_path.exists():
            return text
        skip_set = {k.lower() for k in skip_keys}
        data = json.loads(lexicon_path.read_text(encoding="utf-8"))
        for term_key, term_data in data.get("terms", {}).items():
            if term_key.lower() in skip_set:
                continue
            if not term_data.get("user_verified", False):
                continue
            pat = term_data.get("pattern")
            stressed = term_data.get("stressed")
            exact_case = bool(term_data.get("exact_case", False))
            if not (pat and stressed):
                continue

            def _make_rep(s_val: str, is_exact: bool) -> Callable[[re.Match[str]], str]:
                def _rep(m: re.Match[str]) -> str:
                    suffix = m.group(1).lower() if m.groups() and m.group(1) else ""
                    if is_exact:
                        return s_val + suffix
                    cap = m.group(0)[0].isupper()
                    base = (s_val[0].upper() + s_val[1:]) if cap else s_val
                    return base + suffix

                return _rep

            flags = 0 if exact_case else re.IGNORECASE
            text = re.sub(pat, _make_rep(stressed, exact_case), text, flags=flags)
        return text

